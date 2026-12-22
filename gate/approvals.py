"""Approval staging, content-hash binding and signed approval tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext
from gate.action_classifier import (
    GMAIL_REPLY_DRAFT,
    CONNECTOR_REPLIES,
    ActionClass,
    ActionProposal,
    AutonomyLevel,
    RequestOrigin,
    actor_is_authorised_approver,
    classify_action,
)
from gate.audit import AuditLog


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class GateError(Exception):
    """Typed Gate failure; code is a stable machine identifier."""

    def __init__(self, message: str, *, code: str = "GATE_BLOCKED") -> None:
        super().__init__(message)
        self.code = code


class ApprovalNotFound(GateError):
    def __init__(self, approval_id: str) -> None:
        super().__init__(f"approval not found: {approval_id}", code="NOT_FOUND")


class ApprovalExpired(GateError):
    def __init__(self, approval_id: str) -> None:
        super().__init__(f"approval expired: {approval_id}", code="EXPIRED")


class ContentHashMismatch(GateError):
    def __init__(self, message: str = "approval content hash mismatch") -> None:
        super().__init__(message, code="CONTENT_HASH_MISMATCH")


class TokenError(GateError):
    def __init__(self, message: str, *, code: str = "TOKEN_INVALID") -> None:
        super().__init__(message, code=code)


class ApprovalStatus(str, Enum):
    DRAFT = "DRAFT"
    PENDING_HUMAN_APPROVAL = "PENDING_HUMAN_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    EXPIRED = "EXPIRED"


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def compute_content_hash(
    *,
    action_type: str,
    payload: Mapping[str, Any],
    destination: str,
    recipients: Sequence[str],
) -> str:
    canonical = canonical_json(
        {
            "action_type": action_type,
            "payload": dict(payload),
            "destination": destination,
            "recipients": list(recipients),
        }
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _secret_bytes(secret: str | bytes) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if len(raw) < 16:
        raise GateError("signing secret must be at least 16 bytes", code="CONFIG_ERROR")
    return raw


def issue_approval_token(
    secret: str | bytes,
    approval: "Approval",
    *,
    issued_at: datetime,
) -> str:
    key = _secret_bytes(secret)
    if approval.status is not ApprovalStatus.APPROVED:
        raise GateError("approval is not approved", code="NOT_APPROVED")
    expected_hash = compute_content_hash(
        action_type=approval.action_type,
        payload=approval.payload,
        destination=approval.destination,
        recipients=approval.recipients,
    )
    if expected_hash != approval.content_hash:
        raise ContentHashMismatch()
    if approval.expires_at.tzinfo is None or issued_at.tzinfo is None:
        raise GateError("token timestamps must be timezone-aware", code="INVALID_TOKEN")
    claims = {
        "approval_id": approval.id,
        "group_id": approval.group_id,
        "school_id": approval.school_id,
        "content_hash": approval.content_hash,
        "idempotency_key": approval.idempotency_key,
        "action_type": approval.action_type,
        "iat": int(issued_at.timestamp()),
        "exp": int(approval.expires_at.timestamp()),
    }
    payload = _b64encode(canonical_json(claims).encode("utf-8"))
    signature = hmac.new(key, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


@dataclass(frozen=True)
class ApprovalTokenClaims:
    approval_id: str
    group_id: str
    school_id: str
    content_hash: str
    idempotency_key: str
    action_type: str
    issued_at: int
    expires_at: int


def verify_approval_token(
    secret: str | bytes,
    token: str,
    *,
    now: datetime,
) -> ApprovalTokenClaims:
    if not isinstance(token, str) or token.count(".") != 1:
        raise TokenError("malformed approval token")
    payload, signature = token.split(".", 1)
    key = _secret_bytes(secret)
    expected = hmac.new(key, payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise TokenError("approval token signature is invalid")
    try:
        claims = json.loads(_b64decode(payload).decode("utf-8"))
    except Exception as exc:  # malformed base64/json is a token failure
        raise TokenError("approval token payload is malformed") from exc
    required = {
        "approval_id",
        "group_id",
        "school_id",
        "content_hash",
        "idempotency_key",
        "action_type",
        "iat",
        "exp",
    }
    if not isinstance(claims, dict) or not required.issubset(claims):
        raise TokenError("approval token claims are incomplete")
    exp = claims["exp"]
    if not isinstance(exp, int) or now.tzinfo is None:
        raise TokenError("approval token expiry is invalid")
    if int(now.timestamp()) >= exp:
        raise TokenError("approval token has expired", code="TOKEN_EXPIRED")
    return ApprovalTokenClaims(
        approval_id=str(claims["approval_id"]),
        group_id=str(claims["group_id"]),
        school_id=str(claims["school_id"]),
        content_hash=str(claims["content_hash"]),
        idempotency_key=str(claims["idempotency_key"]),
        action_type=str(claims["action_type"]),
        issued_at=int(claims["iat"]),
        expires_at=exp,
    )


@dataclass
class Approval:
    id: str
    group_id: str
    school_id: str
    action_type: str
    action_class: ActionClass
    autonomy_level: AutonomyLevel
    proposer_actor_id: str
    payload: dict[str, Any]
    content_hash: str
    destination: str
    recipients: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    metric_definitions: tuple[dict[str, Any], ...]
    policy_checks: tuple[dict[str, Any], ...]
    recommendation: str
    risk_notes: tuple[str, ...]
    expires_at: datetime
    status: ApprovalStatus
    approver_ids: list[str] = field(default_factory=list)
    decision_reason: str = ""
    decision_at: Optional[datetime] = None
    approval_token: Optional[str] = None
    idempotency_key: str = ""
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    version: int = 1
    requires_dual_approval: bool = False
    required_approver_roles: tuple[str, ...] = ()

    def current_hash(self) -> str:
        return compute_content_hash(
            action_type=self.action_type,
            payload=self.payload,
            destination=self.destination,
            recipients=self.recipients,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "action_type": self.action_type,
            "action_class": self.action_class.value,
            "autonomy_level": self.autonomy_level.name,
            "proposer_actor_id": self.proposer_actor_id,
            "payload": self.payload,
            "content_hash": self.content_hash,
            "destination": self.destination,
            "recipients": list(self.recipients),
            "evidence_ids": list(self.evidence_ids),
            "metric_definitions": [dict(m) for m in self.metric_definitions],
            "policy_checks": [dict(p) for p in self.policy_checks],
            "recommendation": self.recommendation,
            "risk_notes": list(self.risk_notes),
            "expires_at": self.expires_at.isoformat(),
            "status": self.status.value,
            "approver_ids": list(self.approver_ids),
            "decision_reason": self.decision_reason,
            "decision_at": self.decision_at.isoformat() if self.decision_at else None,
            "approval_token": self.approval_token,
            "idempotency_key": self.idempotency_key,
            "version": self.version,
            "requires_dual_approval": self.requires_dual_approval,
            "required_approver_roles": list(self.required_approver_roles),
        }


class ApprovalService:
    """Stages approvals and records named-human decisions with audit rows."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        signing_secret: str | bytes,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._secret = signing_secret
        _secret_bytes(self._secret)
        self._clock = clock
        self._approvals: dict[str, Approval] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise GateError("clock must return timezone-aware datetime", code="CONFIG_ERROR")
        return ts

    def _tenant_check(
        self,
        actor: ActorContext,
        approval: Approval,
        *,
        now: datetime,
    ) -> None:
        if actor.group_id != approval.group_id or actor.school_id != approval.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=approval.id,
                payload={
                    "operation": "approval",
                    "target_group_id": approval.group_id,
                    "target_school_id": approval.school_id,
                },
                occurred_at=now,
            )
            raise GateError(
                "cross-tenant approval access denied", code="TENANT_DENIED"
            )
        if not self._approval_visible(actor, approval):
            raise ApprovalNotFound(approval.id)

    @staticmethod
    def _approval_visible(actor: ActorContext, approval: Approval) -> bool:
        return (
            approval.action_type not in CONNECTOR_REPLIES | {GMAIL_REPLY_DRAFT}
            or actor.actor_type == "service"
            or (
                actor.actor_type == "staff"
                and actor.has_scope(f"school:{actor.school_id}")
                and actor.has_role(*approval.required_approver_roles)
            )
        )

    def _find(self, approval_id: str) -> Approval:
        approval = self._approvals.get(approval_id)
        if approval is None:
            raise ApprovalNotFound(approval_id)
        return approval

    def stage(
        self,
        proposer: ActorContext,
        *,
        action_type: str,
        action_class: ActionClass,
        autonomy_level: AutonomyLevel,
        payload: Mapping[str, Any],
        destination: str,
        recipients: Sequence[str],
        idempotency_key: str,
        expires_at: datetime,
        recommendation: str = "",
        risk_notes: Sequence[str] = (),
        evidence_ids: Sequence[str] = (),
        metric_definitions: Sequence[Mapping[str, Any]] = (),
        policy_checks: Sequence[Mapping[str, Any]] = (),
        request_origin: RequestOrigin = RequestOrigin.HUMAN_SESSION,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if proposer.actor_type not in ("staff", "service"):
            raise GateError(
                "only staff or service identities can propose actions",
                code="AUTHORIZATION_DENIED",
            )
        if request_origin is RequestOrigin.CONNECTOR_EVENT and proposer.actor_type != "service":
            raise GateError("connector events require a service identity", code="AUTHORIZATION_DENIED")
        if action_type in CONNECTOR_REPLIES | {GMAIL_REPLY_DRAFT} and tuple(recipients) != (payload.get("reply_to"),):
            raise GateError("Reply recipient must match the staged recipient", code="INVALID_INPUT")
        if not idempotency_key or not action_type or not destination:
            raise GateError(
                "action_type, destination and idempotency_key are required",
                code="INVALID_INPUT",
            )
        if expires_at.tzinfo is None:
            raise GateError("expires_at must be timezone-aware", code="INVALID_INPUT")
        if expires_at <= ts:
            raise GateError("expires_at must be in the future", code="INVALID_INPUT")
        try:
            action_class = ActionClass(action_class)
            autonomy_level = AutonomyLevel(autonomy_level)
        except ValueError as exc:
            raise GateError(f"invalid action class or autonomy: {exc}", code="INVALID_INPUT") from exc
        decision = classify_action(
            ActionProposal(
                action_type=action_type,
                action_class=action_class,
                autonomy_level=autonomy_level,
                destination=destination,
                recipients=tuple(recipients),
            ),
            request_origin=request_origin,
        )
        if not decision.allowed:
            self._audit.append(
                group_id=proposer.group_id,
                school_id=proposer.school_id,
                actor_id=proposer.actor_id,
                event_type="action.classifier_denied",
                subject_id=action_type,
                payload={"code": decision.code, "reason": decision.reason},
                occurred_at=ts,
            )
            raise GateError(decision.reason, code=decision.code)
        if not decision.requires_approval:
            raise GateError(
                "read/analyse actions do not need Gate staging",
                code="APPROVAL_NOT_REQUIRED",
            )

        idem_scope = (proposer.group_id, proposer.school_id, idempotency_key)
        existing_id = self._idempotency.get(idem_scope)
        if existing_id is not None:
            existing = self._approvals[existing_id]
            if existing.current_hash() != compute_content_hash(
                action_type=action_type,
                payload=payload,
                destination=destination,
                recipients=tuple(recipients),
            ):
                raise GateError(
                    "idempotency key already used for different content",
                    code="IDEMPOTENCY_CONFLICT",
                )
            return existing

        normalized_payload = json.loads(
            json.dumps(dict(payload), sort_keys=True, default=str)
        )
        content_hash = compute_content_hash(
            action_type=action_type,
            payload=normalized_payload,
            destination=destination,
            recipients=tuple(recipients),
        )
        self._counter += 1
        approval_id = f"apr_{self._counter:06d}"
        approval = Approval(
            id=approval_id,
            group_id=proposer.group_id,
            school_id=proposer.school_id,
            action_type=action_type,
            action_class=action_class,
            autonomy_level=autonomy_level,
            proposer_actor_id=proposer.actor_id,
            payload=normalized_payload,
            content_hash=content_hash,
            destination=destination,
            recipients=tuple(recipients),
            evidence_ids=tuple(evidence_ids),
            metric_definitions=tuple(dict(m) for m in metric_definitions),
            policy_checks=tuple(dict(p) for p in policy_checks),
            recommendation=recommendation,
            risk_notes=tuple(risk_notes),
            expires_at=expires_at,
            status=ApprovalStatus.PENDING_HUMAN_APPROVAL,
            idempotency_key=idempotency_key,
            created_at=ts,
            updated_at=ts,
            requires_dual_approval=decision.requires_dual_approval,
            required_approver_roles=decision.required_approver_roles,
        )
        self._approvals[approval_id] = approval
        self._idempotency[idem_scope] = approval_id
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=proposer.actor_id,
            event_type="approval.staged",
            subject_id=approval.id,
            payload={
                "action_type": action_type,
                "action_class": action_class.value,
                "autonomy_level": autonomy_level.name,
                "content_hash": content_hash,
                "idempotency_key": idempotency_key,
                "requires_dual_approval": decision.requires_dual_approval,
            },
            occurred_at=ts,
        )
        return approval

    def _expire_if_due(
        self, approval: Approval, *, now: datetime, actor: ActorContext
    ) -> None:
        if (
            approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
            and now >= approval.expires_at
        ):
            approval.status = ApprovalStatus.EXPIRED
            approval.updated_at = now
            self._audit.append(
                group_id=approval.group_id,
                school_id=approval.school_id,
                actor_id=actor.actor_id,
                event_type="approval.expired",
                subject_id=approval.id,
                payload={"expires_at": approval.expires_at.isoformat()},
                occurred_at=now,
            )
            raise ApprovalExpired(approval.id)

    def _require_approver(
        self, approver: ActorContext, approval: Approval, *, now: datetime
    ) -> None:
        if approver.actor_type != "staff":
            self._audit.append(
                group_id=approver.group_id,
                school_id=approver.school_id,
                actor_id=approver.actor_id,
                event_type="approval.denied",
                subject_id=approval.id,
                payload={"reason": "approver is not a named staff member"},
                occurred_at=now,
            )
            raise GateError(
                "approver must be a named staff member", code="AUTHORIZATION_DENIED"
            )
        if not actor_is_authorised_approver(
            approver,
            action_type=approval.action_type,
            action_class=approval.action_class,
        ):
            self._audit.append(
                group_id=approver.group_id,
                school_id=approver.school_id,
                actor_id=approver.actor_id,
                event_type="approval.denied",
                subject_id=approval.id,
                payload={"reason": "approver role lacks authority"},
                occurred_at=now,
            )
            raise GateError(
                "approver role is not authorised for this action",
                code="AUTHORIZATION_DENIED",
            )

    def get(self, actor: ActorContext, approval_id: str) -> Approval:
        ts = self._now()
        approval = self._find(approval_id)
        self._tenant_check(actor, approval, now=ts)
        self._expire_if_due(approval, now=ts, actor=actor)
        return approval

    def has_staged(self, actor: ActorContext, idempotency_key: str) -> bool:
        return (actor.group_id, actor.school_id, idempotency_key) in self._idempotency

    def list_pending(self, actor: ActorContext) -> tuple[Approval, ...]:
        ts = self._now()
        out: list[Approval] = []
        for approval in self._approvals.values():
            if (
                approval.group_id == actor.group_id
                and approval.school_id == actor.school_id
                and approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
                and self._approval_visible(actor, approval)
            ):
                if ts >= approval.expires_at:
                    approval.status = ApprovalStatus.EXPIRED
                    approval.updated_at = ts
                    self._audit.append(
                        group_id=approval.group_id,
                        school_id=approval.school_id,
                        actor_id=actor.actor_id,
                        event_type="approval.expired",
                        subject_id=approval.id,
                        payload={"expires_at": approval.expires_at.isoformat()},
                        occurred_at=ts,
                    )
                    continue
                out.append(approval)
        return tuple(sorted(out, key=lambda a: a.id))

    def list_all(self, actor: ActorContext) -> tuple[Approval, ...]:
        """Return all approvals for the actor's tenant, expiring overdue pending rows."""
        ts = self._now()
        out: list[Approval] = []
        for approval in sorted(self._approvals.values(), key=lambda a: a.id):
            if (
                approval.group_id != actor.group_id
                or approval.school_id != actor.school_id
                or not self._approval_visible(actor, approval)
            ):
                continue
            if (
                approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
                and ts >= approval.expires_at
            ):
                approval.status = ApprovalStatus.EXPIRED
                approval.updated_at = ts
                self._audit.append(
                    group_id=approval.group_id,
                    school_id=approval.school_id,
                    actor_id=actor.actor_id,
                    event_type="approval.expired",
                    subject_id=approval.id,
                    payload={"expires_at": approval.expires_at.isoformat()},
                    occurred_at=ts,
                )
            out.append(approval)
        return tuple(out)

    def approve(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str = "",
        expected_content_hash: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        approval = self._find(approval_id)
        self._tenant_check(approver, approval, now=ts)
        self._expire_if_due(approval, now=ts, actor=approver)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise GateError(
                f"approval is not pending (status={approval.status.value})",
                code="INVALID_STATE",
            )
        recomputed = approval.current_hash()
        if recomputed != approval.content_hash:
            self._audit.append(
                group_id=approval.group_id,
                school_id=approval.school_id,
                actor_id=approver.actor_id,
                event_type="approval.tampered",
                subject_id=approval.id,
                payload={"stored": approval.content_hash, "recomputed": recomputed},
                occurred_at=ts,
            )
            raise ContentHashMismatch("approval content changed after staging")
        if expected_content_hash is not None and expected_content_hash != approval.content_hash:
            raise ContentHashMismatch("approver saw different content hash")
        self._require_approver(approver, approval, now=ts)
        if approval.requires_dual_approval and approver.actor_id in approval.approver_ids:
            raise GateError(
                "dual control requires a second distinct named approver",
                code="DUAL_CONTROL_REQUIRED",
            )
        approval.approver_ids.append(approver.actor_id)
        approval.updated_at = ts
        if approval.requires_dual_approval and len(approval.approver_ids) < 2:
            self._audit.append(
                group_id=approval.group_id,
                school_id=approval.school_id,
                actor_id=approver.actor_id,
                event_type="approval.partial_approval",
                subject_id=approval.id,
                payload={
                    "approver_count": len(approval.approver_ids),
                    "required": 2,
                },
                occurred_at=ts,
            )
            return approval
        approval.status = ApprovalStatus.APPROVED
        approval.decision_reason = reason
        approval.decision_at = ts
        approval.approval_token = issue_approval_token(
            self._secret, approval, issued_at=ts
        )
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=approver.actor_id,
            event_type="approval.approved",
            subject_id=approval.id,
            payload={
                "reason": reason,
                "approver_ids": list(approval.approver_ids),
                "content_hash": approval.content_hash,
                "requires_dual_approval": approval.requires_dual_approval,
            },
            occurred_at=ts,
        )
        return approval

    def reject(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if not reason.strip():
            raise GateError("rejection requires a reason", code="INVALID_INPUT")
        approval = self._find(approval_id)
        self._tenant_check(approver, approval, now=ts)
        self._expire_if_due(approval, now=ts, actor=approver)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise GateError(
                f"approval is not pending (status={approval.status.value})",
                code="INVALID_STATE",
            )
        self._require_approver(approver, approval, now=ts)
        approval.status = ApprovalStatus.REJECTED
        approval.decision_reason = reason
        approval.decision_at = ts
        approval.approver_ids.append(approver.actor_id)
        approval.approval_token = None
        approval.updated_at = ts
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=approver.actor_id,
            event_type="approval.rejected",
            subject_id=approval.id,
            payload={"reason": reason},
            occurred_at=ts,
        )
        return approval

    def request_changes(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if not reason.strip():
            raise GateError("request-changes requires a reason", code="INVALID_INPUT")
        approval = self._find(approval_id)
        self._tenant_check(approver, approval, now=ts)
        self._expire_if_due(approval, now=ts, actor=approver)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise GateError(
                f"approval is not pending (status={approval.status.value})",
                code="INVALID_STATE",
            )
        self._require_approver(approver, approval, now=ts)
        approval.status = ApprovalStatus.CHANGES_REQUESTED
        approval.decision_reason = reason
        approval.decision_at = ts
        approval.approver_ids.append(approver.actor_id)
        approval.approval_token = None
        approval.updated_at = ts
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=approver.actor_id,
            event_type="approval.changes_requested",
            subject_id=approval.id,
            payload={"reason": reason},
            occurred_at=ts,
        )
        return approval

    def edit_content(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        destination: Optional[str] = None,
        recipients: Optional[Sequence[str]] = None,
        now: Optional[datetime] = None,
    ) -> Approval:
        """Any edit invalidates prior approval and returns the item to draft."""
        ts = self._now(now)
        approval = self._find(approval_id)
        self._tenant_check(actor, approval, now=ts)
        if approval.status not in (
            ApprovalStatus.PENDING_HUMAN_APPROVAL,
            ApprovalStatus.APPROVED,
            ApprovalStatus.REJECTED,
            ApprovalStatus.CHANGES_REQUESTED,
            ApprovalStatus.EXPIRED,
            ApprovalStatus.DRAFT,
        ):
            raise GateError("cannot edit approval in current state", code="INVALID_STATE")
        old_status = approval.status.value
        if approval.action_type in CONNECTOR_REPLIES:
            route_changed = (destination is not None and destination != approval.destination) or (
                recipients is not None and tuple(recipients) != approval.recipients
            )
            if payload is not None:
                route_changed = route_changed or (
                    {key: value for key, value in payload.items() if key != "body"}
                    != {key: value for key, value in approval.payload.items() if key != "body"}
                )
            if route_changed:
                raise GateError("A connector reply must stay in its original conversation", code="INVALID_INPUT")
        if payload is not None:
            approval.payload = json.loads(
                json.dumps(dict(payload), sort_keys=True, default=str)
            )
        if destination is not None:
            approval.destination = destination
        if recipients is not None:
            approval.recipients = tuple(recipients)
        approval.content_hash = approval.current_hash()
        approval.status = ApprovalStatus.DRAFT
        approval.approver_ids = []
        approval.decision_reason = ""
        approval.decision_at = None
        approval.approval_token = None
        approval.version += 1
        approval.updated_at = ts
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=actor.actor_id,
            event_type="approval.invalidated" if old_status == "APPROVED" else "approval.edited",
            subject_id=approval.id,
            payload={
                "previous_status": old_status,
                "new_status": approval.status.value,
                "content_hash": approval.content_hash,
                "version": approval.version,
            },
            occurred_at=ts,
        )
        return approval

    def restage_draft(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        approval = self._find(approval_id)
        self._tenant_check(actor, approval, now=ts)
        if approval.status is not ApprovalStatus.DRAFT:
            raise GateError("only draft approvals can be restaged", code="INVALID_STATE")
        if expires_at.tzinfo is None or expires_at <= ts:
            raise GateError("expires_at must be a future aware time", code="INVALID_INPUT")
        approval.expires_at = expires_at
        approval.status = ApprovalStatus.PENDING_HUMAN_APPROVAL
        approval.updated_at = ts
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=actor.actor_id,
            event_type="approval.restaged",
            subject_id=approval.id,
            payload={"content_hash": approval.content_hash, "version": approval.version},
            occurred_at=ts,
        )
        return approval
