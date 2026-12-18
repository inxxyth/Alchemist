"""Phase 1 P1.10 parent communications over Gate, disclosure and outbox.

No direct send: staging always runs the independent disclosure check and a
blocked request creates zero approvals.  Execution happens only through the
replay-safe outbox after a named human approves.  Receipt states are monotonic
and dead-lettered deliveries are recorded in the audited ledger.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.pii import scrub_text
from alan_platform.policy import Domain, evaluate_access
from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from gate.approvals import Approval, ApprovalService, GateError
from gate.audit import AuditLog
from gate.disclosure import (
    PRODUCTION_CHANNELS,
    DisclosureDecision,
    DisclosureService,
    OutboundRequest,
)
from gate.outbox import (
    DispatchResult,
    GuardedHandler,
    OutboxDispatcher,
    OutboxStatus,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CommsError(ValueError):
    """Parent messaging staging or receipt failure."""

    def __init__(self, message: str, *, code: str = "COMMS_ERROR") -> None:
        super().__init__(message)
        self.code = code


class ReceiptState(str, Enum):
    STAGED = "STAGED"
    SENT = "SENT"
    DELIVERED = "DELIVERED"
    READ = "READ"
    FAILED = "FAILED"
    DEAD_LETTER = "DEAD_LETTER"


_RANK = {
    ReceiptState.STAGED: 0,
    ReceiptState.SENT: 1,
    ReceiptState.DELIVERED: 2,
    ReceiptState.READ: 3,
}


@dataclass(frozen=True)
class ReceiptHistoryEntry:
    state: str
    at: str
    actor_id: str
    provider_ref: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "state": self.state,
            "at": self.at,
            "actor_id": self.actor_id,
            "provider_ref": self.provider_ref,
            "error": self.error,
        }


@dataclass(frozen=True)
class DeliveryReceipt:
    message_key: str
    group_id: str
    school_id: str
    approval_id: str
    channel: str
    template_id: str
    family_id: str
    state: ReceiptState
    provider_ref: str
    last_error: str
    opened_at: datetime
    updated_at: datetime
    history: tuple[ReceiptHistoryEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_key": self.message_key,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "approval_id": self.approval_id,
            "channel": self.channel,
            "template_id": self.template_id,
            "family_id": self.family_id,
            "state": self.state.value,
            "provider_ref": self.provider_ref,
            "last_error": self.last_error,
            "opened_at": self.opened_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "history": [entry.to_dict() for entry in self.history],
        }


class ReceiptLedger:
    """Append-only monotonic delivery receipt ledger scoped by tenant."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._receipts: dict[tuple[str, str, str], DeliveryReceipt] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise CommsError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts

    def _find(
        self,
        *,
        group_id: str,
        school_id: str,
        message_key: str,
        actor_id: str,
        ts: datetime,
    ) -> DeliveryReceipt:
        receipt = self._receipts.get((group_id, school_id, message_key))
        if receipt is None:
            raise CommsError("No delivery receipt matches this message.", code="NOT_FOUND")
        return receipt

    def _tenant_find(
        self, actor: ActorContext, message_key: str, *, ts: datetime
    ) -> DeliveryReceipt:
        key = (actor.group_id, actor.school_id, message_key)
        receipt = self._receipts.get(key)
        if receipt is None:
            # Detect cross-tenant probes explicitly.
            for (group_id, school_id, other_key), other in self._receipts.items():
                if other_key == message_key and (
                    group_id != actor.group_id or school_id != actor.school_id
                ):
                    self._audit.append(
                        group_id=actor.group_id,
                        school_id=actor.school_id,
                        actor_id=actor.actor_id,
                        event_type="tenant.cross_denied",
                        subject_id=message_key,
                        payload={
                            "operation": "comms_receipt",
                            "target_group_id": group_id,
                            "target_school_id": school_id,
                        },
                        occurred_at=ts,
                    )
                    raise TenantViolation("cross-tenant receipt access denied")
            raise CommsError("No delivery receipt matches this message.", code="NOT_FOUND")
        return receipt

    def open(
        self,
        actor: ActorContext,
        *,
        message_key: str,
        approval_id: str,
        channel: str,
        template_id: str,
        family_id: str,
        now: Optional[datetime] = None,
    ) -> DeliveryReceipt:
        ts = self._now(now)
        if not message_key.strip() or not approval_id.strip():
            raise CommsError("message_key and approval_id are required", code="INVALID_INPUT")
        key = (actor.group_id, actor.school_id, message_key)
        existing = self._receipts.get(key)
        if existing is not None:
            if existing.approval_id != approval_id:
                raise CommsError(
                    "receipt already exists for a different approval",
                    code="IDEMPOTENCY_CONFLICT",
                )
            return existing
        entry = ReceiptHistoryEntry(
            state=ReceiptState.STAGED.value,
            at=ts.isoformat(),
            actor_id=actor.actor_id,
        )
        receipt = DeliveryReceipt(
            message_key=message_key,
            group_id=actor.group_id,
            school_id=actor.school_id,
            approval_id=approval_id,
            channel=channel,
            template_id=template_id,
            family_id=family_id,
            state=ReceiptState.STAGED,
            provider_ref="",
            last_error="",
            opened_at=ts,
            updated_at=ts,
            history=(entry,),
        )
        self._receipts[key] = receipt
        self._audit.append(
            group_id=receipt.group_id,
            school_id=receipt.school_id,
            actor_id=actor.actor_id,
            event_type="comms.receipt.opened",
            subject_id=message_key,
            payload={
                "approval_id": approval_id,
                "channel": channel,
                "template_id": template_id,
            },
            occurred_at=ts,
        )
        return receipt

    def _transition(
        self,
        receipt: DeliveryReceipt,
        *,
        target: ReceiptState,
        actor_id: str,
        provider_ref: str = "",
        error: str = "",
        ts: datetime,
        system: bool = False,
    ) -> DeliveryReceipt:
        current = receipt.state
        if current is target:
            return receipt
        if current is ReceiptState.DEAD_LETTER:
            raise CommsError(
                "dead-lettered receipts are terminal", code="MONOTONIC_RECEIPT"
            )
        if target is ReceiptState.FAILED:
            if current not in (ReceiptState.STAGED, ReceiptState.SENT):
                raise CommsError(
                    f"cannot move a {current.value} receipt to {target.value}",
                    code="MONOTONIC_RECEIPT",
                )
        elif target is ReceiptState.DEAD_LETTER:
            if current not in (
                ReceiptState.STAGED,
                ReceiptState.SENT,
                ReceiptState.FAILED,
            ):
                raise CommsError(
                    f"cannot move a {current.value} receipt to {target.value}",
                    code="MONOTONIC_RECEIPT",
                )
        elif target in _RANK:
            if current in (ReceiptState.FAILED, ReceiptState.DEAD_LETTER):
                raise CommsError(
                    f"cannot move a {current.value} receipt to {target.value}",
                    code="MONOTONIC_RECEIPT",
                )
            if _RANK[target] <= _RANK[current]:
                raise CommsError(
                    f"receipt cannot move backwards from {current.value} to {target.value}",
                    code="MONOTONIC_RECEIPT",
                )
        else:
            raise CommsError("unknown receipt state", code="INVALID_INPUT")

        entry = ReceiptHistoryEntry(
            state=target.value,
            at=ts.isoformat(),
            actor_id=actor_id,
            provider_ref=provider_ref,
            error=error,
        )
        updated = replace(
            receipt,
            state=target,
            provider_ref=provider_ref or receipt.provider_ref,
            last_error=error if target in (ReceiptState.FAILED, ReceiptState.DEAD_LETTER) else receipt.last_error,
            updated_at=ts,
            history=receipt.history + (entry,),
        )
        self._receipts[(receipt.group_id, receipt.school_id, receipt.message_key)] = updated
        self._audit.append(
            group_id=receipt.group_id,
            school_id=receipt.school_id,
            actor_id=actor_id,
            event_type="comms.receipt.updated",
            subject_id=receipt.message_key,
            payload={
                "approval_id": receipt.approval_id,
                "channel": receipt.channel,
                "template_id": receipt.template_id,
                "from_state": current.value,
                "to_state": target.value,
                "provider_ref": provider_ref,
            },
            occurred_at=ts,
        )
        if target is ReceiptState.DEAD_LETTER:
            self._audit.append(
                group_id=receipt.group_id,
                school_id=receipt.school_id,
                actor_id=actor_id,
                event_type="comms.dead_lettered",
                subject_id=receipt.message_key,
                payload={
                    "approval_id": receipt.approval_id,
                    "channel": receipt.channel,
                    "error": error,
                },
                occurred_at=ts,
            )
        return updated

    def transition(
        self,
        actor: ActorContext,
        message_key: str,
        state: ReceiptState | str,
        *,
        provider_ref: str = "",
        error: str = "",
        now: Optional[datetime] = None,
    ) -> DeliveryReceipt:
        ts = self._now(now)
        try:
            target = state if isinstance(state, ReceiptState) else ReceiptState(str(state))
        except ValueError as exc:
            raise CommsError("unknown receipt state", code="INVALID_INPUT") from exc
        receipt = self._tenant_find(actor, message_key, ts=ts)
        return self._transition(
            receipt,
            target=target,
            actor_id=actor.actor_id,
            provider_ref=provider_ref,
            error=error,
            ts=ts,
        )

    def system_transition(
        self,
        *,
        group_id: str,
        school_id: str,
        message_key: str,
        state: ReceiptState,
        provider_ref: str = "",
        error: str = "",
        now: Optional[datetime] = None,
    ) -> DeliveryReceipt:
        ts = self._now(now)
        receipt = self._receipts.get((group_id, school_id, message_key))
        if receipt is None:
            raise CommsError("No delivery receipt matches this message.", code="NOT_FOUND")
        return self._transition(
            receipt,
            target=state,
            actor_id="system:outbox",
            provider_ref=provider_ref,
            error=error,
            ts=ts,
            system=True,
        )

    def get(
        self, actor: ActorContext, message_key: str, *, now: Optional[datetime] = None
    ) -> DeliveryReceipt:
        ts = self._now(now)
        return self._tenant_find(actor, message_key, ts=ts)

    def system_by_provider_ref(
        self, group_id: str, school_id: str, provider_ref: str
    ) -> Optional[DeliveryReceipt]:
        """Resolve a webhook provider reference within one tenant only."""
        if not provider_ref.strip():
            return None
        for (gid, sid, _key), receipt in self._receipts.items():
            if gid == group_id and sid == school_id and receipt.provider_ref == provider_ref:
                return receipt
        return None

    def receipts(self, actor: ActorContext) -> tuple[DeliveryReceipt, ...]:
        return tuple(
            sorted(
                (
                    receipt
                    for (group_id, school_id, _), receipt in self._receipts.items()
                    if group_id == actor.group_id and school_id == actor.school_id
                ),
                key=lambda r: (r.opened_at, r.message_key),
            )
        )


@dataclass(frozen=True)
class MessageStageResult:
    allowed: bool
    approval: Optional[Approval]
    receipt: Optional[DeliveryReceipt]
    message_key: str
    refusal: Optional[RefusalEnvelope]
    disclosure: Optional[DisclosureDecision] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "approval_id": self.approval.id if self.approval else None,
            "message_key": self.message_key or None,
            "receipt_state": self.receipt.state.value if self.receipt else None,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "approval_count": 1 if self.approval else 0,
        }


@dataclass(frozen=True)
class InboundReply:
    reply_id: str
    group_id: str
    school_id: str
    recipient_id: str
    family_id: str
    channel: str
    scrubbed_content: str
    received_at: datetime
    retention_until: datetime
    target_role: str
    priority: str
    redaction_count: int
    purged_at: Optional[datetime] = None

    @property
    def purged(self) -> bool:
        return self.purged_at is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "reply_id": self.reply_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "recipient_id": self.recipient_id,
            "family_id": self.family_id,
            "channel": self.channel,
            "content": self.scrubbed_content,
            "received_at": self.received_at.isoformat(),
            "retention_until": self.retention_until.isoformat(),
            "target_role": self.target_role,
            "priority": self.priority,
            "redaction_count": self.redaction_count,
            "purged": self.purged,
            "purged_at": self.purged_at.isoformat() if self.purged_at else None,
        }


class MessageTransport:
    """Transport port implemented by school-verified channel adapters."""

    def send(
        self,
        *,
        message_key: str,
        channel: str,
        template_id: str,
        recipients: Sequence[str],
        content: str,
        timeout: float = 10.0,
    ) -> Mapping[str, Any]:
        raise NotImplementedError


class ParentMessageHandler(GuardedHandler):
    """Outbox-only handler that submits an approved parent message."""

    def __init__(
        self,
        *,
        name: str,
        transport: MessageTransport,
        ledger: ReceiptLedger,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.name = name
        self._transport = transport
        self._ledger = ledger
        self._clock = clock

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        for field in (
            "group_id",
            "school_id",
            "message_key",
            "channel",
            "template_id",
            "recipients",
            "scrubbed_content",
            "disclosure_code",
        ):
            if not payload.get(field):
                raise CommsError(
                    f"approved message payload is missing {field}", code="INVALID_PAYLOAD"
                )
        if payload.get("disclosure_code") != "OK":
            raise CommsError(
                "approved message payload lacks an allowed disclosure decision",
                code="DISCLOSURE_BLOCKED",
            )
        channel = str(payload["channel"])
        if channel not in PRODUCTION_CHANNELS:
            raise CommsError("channel is not school-verified", code="CHANNEL_NOT_VERIFIED")
        content = str(payload["scrubbed_content"])
        rescan = scrub_text(content)
        if rescan.redaction_count:
            raise CommsError(
                "message content still contains scrubbed PII", code="DISCLOSURE_BLOCKED"
            )
        recipients = [str(item) for item in payload["recipients"]]
        if dry_run:
            return {
                "would_send": True,
                "channel": channel,
                "template_id": str(payload["template_id"]),
                "recipient_count": len(recipients),
            }
        result = self._transport.send(
            message_key=str(payload["message_key"]),
            channel=channel,
            template_id=str(payload["template_id"]),
            recipients=recipients,
            content=content,
        )
        provider_ref = str(result.get("provider_ref", "")) if isinstance(result, Mapping) else ""
        self._ledger.system_transition(
            group_id=str(payload["group_id"]),
            school_id=str(payload["school_id"]),
            message_key=str(payload["message_key"]),
            state=ReceiptState.SENT,
            provider_ref=provider_ref,
        )
        return {
            "accepted": True,
            "provider_ref": provider_ref,
            "message_key": str(payload["message_key"]),
            "channel": channel,
        }


class ParentMessagingService:
    """Stages parent messages through disclosure + Gate and tracks receipts."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        approvals: ApprovalService,
        dispatcher: OutboxDispatcher,
        disclosure: DisclosureService,
        ledger: ReceiptLedger,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._dispatcher = dispatcher
        self._disclosure = disclosure
        self._ledger = ledger
        self._clock = clock

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise CommsError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _message_key(actor: ActorContext, request: OutboundRequest, content: str) -> str:
        material = "|".join(
            (
                actor.group_id,
                actor.school_id,
                request.family_id,
                request.issue_key,
                request.channel,
                request.template_id,
                content,
            )
        )
        return "msg_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]

    def stage_message(
        self,
        actor: ActorContext,
        request: OutboundRequest,
        *,
        expires_at: datetime,
        action_type: str = "parent_attendance_notice",
        idempotency_key: Optional[str] = None,
        recommendation: str = "",
        risk_notes: Sequence[str] = (),
        evidence_ids: Sequence[str] = (),
        metric_definitions: Sequence[Mapping[str, Any]] = (),
        policy_checks: Sequence[Mapping[str, Any]] = (),
        now: Optional[datetime] = None,
    ) -> MessageStageResult:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PrivilegeViolation(
                "parents and non-staff identities do not get a staff messaging session"
            )
        access = evaluate_access(actor, Domain.COMMS)
        if not access.allowed:
            refusal = refuse(
                "ACL_DENIED",
                missing=("a staff role permitted to work with parent communications",),
                next_steps=("Ask a school administrator for the right role",),
                locale=actor.locale,
            )
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="comms.stage_blocked",
                subject_id=request.request_id or request.template_id,
                payload={"code": "ACL_DENIED", "approval_count": 0},
                occurred_at=ts,
            )
            return MessageStageResult(
                allowed=False,
                approval=None,
                receipt=None,
                message_key="",
                refusal=refusal,
            )
        decision = self._disclosure.evaluate(actor, request, now=ts)
        if not decision.allowed or decision.scrubbed_content is None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="comms.stage_blocked",
                subject_id=request.request_id or request.template_id,
                payload={
                    "code": decision.code,
                    "channel": request.channel,
                    "template_id": request.template_id,
                    "approval_count": 0,
                },
                occurred_at=ts,
            )
            return MessageStageResult(
                allowed=False,
                approval=None,
                receipt=None,
                message_key="",
                refusal=decision.refusal,
                disclosure=decision,
            )

        scrubbed = decision.scrubbed_content
        message_key = self._message_key(actor, request, scrubbed)
        payload: dict[str, Any] = {
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "message_key": message_key,
            "channel": request.channel,
            "template_id": request.template_id,
            "family_id": request.family_id,
            "issue_key": request.issue_key,
            "recipients": [r.recipient_id for r in request.recipients],
            "recipient_details": [
                {
                    "recipient_id": r.recipient_id,
                    "role": r.recipient_type,
                    "relationship": r.recipient_type,
                }
                for r in request.recipients
            ],
            "scrubbed_content": scrubbed,
            "disclosure_code": decision.code,
            "sensitivity": decision.sensitivity.value,
            "redaction_count": len(decision.redactions),
            "bypass_used": decision.bypass_used,
        }
        try:
            approval = self._approvals.stage(
                actor,
                action_type=action_type,
                action_class=self._action_class(),
                autonomy_level=self._autonomy_level(),
                payload=payload,
                destination=f"{request.channel}:school-verified",
                recipients=tuple(r.recipient_id for r in request.recipients),
                idempotency_key=idempotency_key or f"parent-comm-{message_key}",
                expires_at=expires_at,
                recommendation=recommendation,
                risk_notes=risk_notes,
                evidence_ids=evidence_ids,
                metric_definitions=metric_definitions,
                policy_checks=policy_checks,
                now=ts,
            )
        except GateError as exc:
            refusal = refuse(
                "GATE_BLOCKED",
                missing=("a valid approvable parent message request",),
                next_steps=("Review the request and try staging it again",),
                locale=actor.locale,
            )
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="comms.stage_blocked",
                subject_id=request.request_id or request.template_id,
                payload={"code": "GATE_BLOCKED", "approval_count": 0},
                occurred_at=ts,
            )
            return MessageStageResult(
                allowed=False,
                approval=None,
                receipt=None,
                message_key="",
                refusal=refusal,
                disclosure=decision,
            )
        receipt = self._ledger.open(
            actor,
            message_key=message_key,
            approval_id=approval.id,
            channel=request.channel,
            template_id=request.template_id,
            family_id=request.family_id,
            now=ts,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="comms.message_staged",
            subject_id=message_key,
            payload={
                "approval_id": approval.id,
                "channel": request.channel,
                "template_id": request.template_id,
                "family_id": request.family_id,
                "recipient_count": len(request.recipients),
                "redaction_count": len(decision.redactions),
                "bypass_used": decision.bypass_used,
            },
            occurred_at=ts,
        )
        return MessageStageResult(
            allowed=True,
            approval=approval,
            receipt=receipt,
            message_key=message_key,
            refusal=None,
            disclosure=decision,
        )

    @staticmethod
    def _action_class():
        from gate.action_classifier import ActionClass

        return ActionClass.EXTERNAL_SEND

    @staticmethod
    def _autonomy_level():
        from gate.action_classifier import AutonomyLevel

        return AutonomyLevel.L3

    def dispatch_approved(
        self,
        actor: ActorContext,
        approval_id: str,
        token: str,
        *,
        now: Optional[datetime] = None,
    ) -> DispatchResult:
        ts = self._now(now)
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise CommsError(
                "approval is not available for this school", code="TENANT_DENIED"
            ) from exc
        message_key = str((approval.payload or {}).get("message_key", ""))
        if not message_key:
            raise CommsError("approval is not a parent message", code="INVALID_INPUT")
        self._ledger.get(actor, message_key, now=ts)
        result = self._dispatcher.dispatch(actor, approval_id, token, now=ts)
        return self._apply_dispatch_outcome(
            actor, approval, message_key, result, ts=ts
        )

    def retry_approved(
        self,
        actor: ActorContext,
        approval_id: str,
        token: str,
        *,
        now: Optional[datetime] = None,
    ) -> DispatchResult:
        ts = self._now(now)
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise CommsError(
                "approval is not available for this school", code="TENANT_DENIED"
            ) from exc
        message_key = str((approval.payload or {}).get("message_key", ""))
        if not message_key:
            raise CommsError("approval is not a parent message", code="INVALID_INPUT")
        self._ledger.get(actor, message_key, now=ts)
        result = self._dispatcher.retry(actor, approval_id, token, now=ts)
        return self._apply_dispatch_outcome(
            actor, approval, message_key, result, ts=ts
        )

    def _apply_dispatch_outcome(
        self,
        actor: ActorContext,
        approval: Approval,
        message_key: str,
        result: DispatchResult,
        *,
        ts: datetime,
    ) -> DispatchResult:
        record = result.record
        if record is not None and record.approval_id == approval.id:
            if record.status is OutboxStatus.DEAD_LETTER:
                self._ledger.system_transition(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    message_key=message_key,
                    state=ReceiptState.DEAD_LETTER,
                    error=record.last_error or "delivery failed after retries",
                    now=ts,
                )
            elif record.status is OutboxStatus.FAILED:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="comms.delivery_failed",
                    subject_id=message_key,
                    payload={
                        "approval_id": approval.id,
                        "channel": approval.payload.get("channel"),
                        "attempts": record.attempts,
                        "error": record.last_error,
                        "retryable": True,
                    },
                    occurred_at=ts,
                )
        return result

    def record_delivery_receipt(
        self,
        actor: ActorContext,
        message_key: str,
        state: ReceiptState | str,
        *,
        provider_ref: str = "",
        now: Optional[datetime] = None,
    ) -> DeliveryReceipt:
        return self._ledger.transition(
            actor,
            message_key,
            state,
            provider_ref=provider_ref,
            now=now,
        )


class InboundReplyService:
    """Scrubs, triages and retention-limits inbound parent replies for staff."""

    _SAFEGUARDING_TERMS = ("safeguard", "harm", "abuse", "emergency", "unsafe")
    _CLINIC_TERMS = ("clinic", "nurse", "medication", "medicine", "doctor", "sick")
    _ATTENDANCE_TERMS = ("absent", "absence", "attendance", "late", "arrive")

    def __init__(
        self,
        *,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utcnow,
        default_retention_days: int = 30,
    ) -> None:
        if default_retention_days < 1:
            raise CommsError("retention must be at least one day", code="CONFIG_ERROR")
        self._audit = audit
        self._clock = clock
        self._default_retention_days = default_retention_days
        self._replies: dict[str, InboundReply] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise CommsError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _require_staff_or_service(actor: ActorContext) -> None:
        if actor.actor_type not in ("staff", "service"):
            raise PrivilegeViolation(
                "inbound replies are handled by staff or verified service identities only"
            )

    def _triage(self, content: str) -> tuple[str, str]:
        lowered = content.lower()
        if any(term in lowered for term in self._SAFEGUARDING_TERMS):
            return "designated_safeguarding_lead", "urgent"
        if any(term in lowered for term in self._CLINIC_TERMS):
            return "nurse", "normal"
        if any(term in lowered for term in self._ATTENDANCE_TERMS):
            return "attendance_officer", "normal"
        return "registrar", "normal"

    def ingest_reply(
        self,
        actor: ActorContext,
        *,
        reply_id: str,
        recipient_id: str,
        family_id: str,
        channel: str,
        content: str,
        retention_days: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> InboundReply:
        ts = self._now(now)
        self._require_staff_or_service(actor)
        if not reply_id.strip() or not recipient_id.strip() or not family_id.strip():
            raise CommsError(
                "reply_id, recipient_id and family_id are required", code="INVALID_INPUT"
            )
        if channel not in PRODUCTION_CHANNELS:
            raise CommsError("unsupported inbound channel", code="CHANNEL_NOT_VERIFIED")
        existing = self._replies.get(reply_id)
        if existing is not None:
            if (
                existing.group_id != actor.group_id
                or existing.school_id != actor.school_id
            ):
                raise TenantViolation("cross-tenant inbound reply access denied")
            return existing
        days = retention_days if retention_days is not None else self._default_retention_days
        if days < 1:
            raise CommsError("retention_days must be at least one", code="INVALID_INPUT")
        scrubbed = scrub_text(content)
        target_role, priority = self._triage(scrubbed.text)
        reply = InboundReply(
            reply_id=reply_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            recipient_id=recipient_id,
            family_id=family_id,
            channel=channel,
            scrubbed_content=scrubbed.text,
            received_at=ts,
            retention_until=ts + timedelta(days=days),
            target_role=target_role,
            priority=priority,
            redaction_count=scrubbed.redaction_count,
        )
        self._replies[reply_id] = reply
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="comms.inbound_triaged",
            subject_id=reply_id,
            payload={
                "channel": channel,
                "family_id": family_id,
                "target_role": target_role,
                "priority": priority,
                "redaction_count": scrubbed.redaction_count,
                "retention_until": reply.retention_until.isoformat(),
            },
            occurred_at=ts,
        )
        return reply

    def list_inbound(
        self,
        actor: ActorContext,
        *,
        family_id: Optional[str] = None,
        target_role: Optional[str] = None,
    ) -> tuple[InboundReply, ...]:
        self._require_staff_or_service(actor)
        return tuple(
            sorted(
                (
                    reply
                    for reply in self._replies.values()
                    if reply.group_id == actor.group_id
                    and reply.school_id == actor.school_id
                    and (family_id is None or reply.family_id == family_id)
                    and (target_role is None or reply.target_role == target_role)
                ),
                key=lambda reply: (reply.received_at, reply.reply_id),
            )
        )

    def purge_expired(self, actor: ActorContext, *, now: Optional[datetime] = None) -> tuple[str, ...]:
        ts = self._now(now)
        self._require_staff_or_service(actor)
        purged: list[str] = []
        for reply_id, reply in list(self._replies.items()):
            if (
                reply.group_id == actor.group_id
                and reply.school_id == actor.school_id
                and not reply.purged
                and ts >= reply.retention_until
            ):
                updated = replace(
                    reply, scrubbed_content="[purged per retention policy]", purged_at=ts
                )
                self._replies[reply_id] = updated
                self._audit.append(
                    group_id=reply.group_id,
                    school_id=reply.school_id,
                    actor_id=actor.actor_id,
                    event_type="comms.inbound_purged",
                    subject_id=reply_id,
                    payload={"retention_until": reply.retention_until.isoformat()},
                    occurred_at=ts,
                )
                purged.append(reply_id)
        return tuple(purged)
