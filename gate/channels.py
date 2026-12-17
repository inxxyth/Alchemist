"""P2.5 staff approval channels (mobile web, Teams, WhatsApp) over the same Gate.

Channels only render cards, bind decisions to the exact content hash and call
ApprovalService; they never bypass policy, dual control, tenancy or audit.
Notification delivery is separate from approval and honours quiet hours with an
explicit audited bypass for high-stakes/urgent items.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional
from zoneinfo import ZoneInfo

from alan_platform.tenancy import ActorContext, TenantViolation
from gate.action_classifier import actor_is_authorised_approver
from gate.approvals import (
    Approval,
    ApprovalService,
    ContentHashMismatch,
    GateError,
)

STAFF_CHANNEL_KINDS = ("mobile_web", "teams", "whatsapp")


class ChannelError(GateError):
    """Invalid channel operation or callback."""


class ChannelCallbackError(ChannelError):
    """Signed callback failed verification or was replayed."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


class ChannelCallbackVerifier:
    """HMAC-signed, time-boxed, replay-protected callback verifier for staff channels."""

    def __init__(
        self,
        *,
        secret: str,
        clock: Callable[[], datetime] = _utcnow,
        max_age_seconds: int = 300,
    ) -> None:
        if not secret:
            raise ChannelError("callback signing secret is required", code="INVALID_INPUT")
        if max_age_seconds < 1:
            raise ChannelError("max_age_seconds must be >= 1", code="INVALID_INPUT")
        self._secret = secret.encode("utf-8")
        self._clock = clock
        self._max_age = max_age_seconds
        self._seen_nonces: set[tuple[str, str]] = set()

    def _expected(self, actor_id: str, payload: Mapping[str, Any]) -> str:
        message = actor_id + "|" + _canonical(dict(payload))
        return hmac.new(self._secret, message.encode("utf-8"), hashlib.sha256).hexdigest()

    def sign(self, actor_id: str, payload: Mapping[str, Any]) -> str:
        return self._expected(actor_id, payload)

    def verify(
        self,
        actor_id: str,
        payload: Mapping[str, Any],
        signature: str,
        *,
        now: Optional[datetime] = None,
    ) -> None:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ChannelCallbackError("clock must be timezone-aware", code="INVALID_INPUT")
        for key in ("approval_id", "decision", "content_hash", "nonce", "ts"):
            if key not in payload:
                raise ChannelCallbackError(
                    f"callback missing {key}", code="CALLBACK_INVALID"
                )
        expected = self._expected(actor_id, payload)
        if not hmac.compare_digest(expected, str(signature)):
            raise ChannelCallbackError("callback signature mismatch", code="CALLBACK_INVALID")
        try:
            sent_at = datetime.fromtimestamp(int(payload["ts"]), tz=timezone.utc)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ChannelCallbackError("callback timestamp invalid", code="CALLBACK_INVALID") from exc
        age = abs((ts - sent_at).total_seconds())
        if age > self._max_age:
            raise ChannelCallbackError("callback expired", code="CALLBACK_EXPIRED")
        scope = (actor_id, str(payload["nonce"]))
        if scope in self._seen_nonces:
            raise ChannelCallbackError("callback nonce replay detected", code="CALLBACK_REPLAY")
        self._seen_nonces.add(scope)


class StaffApprovalChannel:
    """A staff-facing channel that renders and decides approvals via ApprovalService."""

    def __init__(
        self,
        *,
        approvals: ApprovalService,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        channel: str = "mobile_web",
        callback_verifier: Optional[ChannelCallbackVerifier] = None,
    ) -> None:
        if channel not in STAFF_CHANNEL_KINDS:
            raise ChannelError(f"unknown staff channel: {channel!r}", code="INVALID_INPUT")
        self._approvals = approvals
        self._audit = audit
        self._clock = clock
        self._channel = channel
        self._verifier = callback_verifier

    @property
    def channel(self) -> str:
        return self._channel

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ChannelError("channel clock must be timezone-aware", code="INVALID_INPUT")
        return ts

    @staticmethod
    def _card(approval: Approval, channel: str) -> dict[str, Any]:
        return {
            "approval_id": approval.id,
            "group_id": approval.group_id,
            "school_id": approval.school_id,
            "action_type": approval.action_type,
            "action_class": approval.action_class.value,
            "autonomy_level": approval.autonomy_level.name,
            "destination": approval.destination,
            "recipients_count": len(approval.recipients),
            "content_hash": approval.content_hash,
            "status": approval.status.value,
            "expires_at": approval.expires_at.isoformat(),
            "requires_dual_approval": approval.requires_dual_approval,
            "approver_ids": list(approval.approver_ids),
            "required_approver_roles": list(approval.required_approver_roles),
            "evidence_count": len(approval.evidence_ids),
            "recommendation": approval.recommendation,
            "risk_notes": list(approval.risk_notes),
            "channel": channel,
            "decision_note": (
                "Approving binds to this exact content hash; reject/request-changes "
                "also require the matching hash."
            ),
        }

    def render_pending(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        if actor.actor_type != "staff":
            return ()
        cards: list[dict[str, Any]] = []
        for approval in self._approvals.list_pending(actor):
            if not actor_is_authorised_approver(
                actor,
                action_type=approval.action_type,
                action_class=approval.action_class,
            ):
                continue
            cards.append(self._card(approval, self._channel))
        cards.sort(key=lambda c: (-c["autonomy_level"].count("L"), c["approval_id"]))
        return tuple(cards)

    def show_card(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if actor.actor_type != "staff":
            raise ChannelError("only staff can view approval cards", code="AUTHORIZATION_DENIED")
        approval = self._approvals.get(actor, approval_id)
        return self._card(approval, self._channel)

    def _audit_decision(
        self,
        *,
        actor: ActorContext,
        approval: Approval,
        decision: str,
        content_hash: str,
        reason: str,
        ts: datetime,
    ) -> None:
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=actor.actor_id,
            event_type="approval.channel_decision",
            subject_id=approval.id,
            payload={
                "channel": self._channel,
                "decision": decision,
                "content_hash": content_hash,
                "reason": reason,
                "status": approval.status.value,
                "approver_ids": list(approval.approver_ids),
                "requires_dual_approval": approval.requires_dual_approval,
            },
            occurred_at=ts,
        )

    def approve(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        expected_content_hash: str,
        reason: str = "",
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise ChannelError("only staff can approve actions", code="AUTHORIZATION_DENIED")
        approval = self._approvals.approve(
            actor,
            approval_id,
            reason=reason,
            expected_content_hash=expected_content_hash,
            now=ts,
        )
        self._audit_decision(
            actor=actor,
            approval=approval,
            decision="approve",
            content_hash=expected_content_hash,
            reason=reason,
            ts=ts,
        )
        return approval

    def _require_hash(
        self,
        actor: ActorContext,
        approval_id: str,
        expected_content_hash: str,
        *,
        now: Optional[datetime],
    ) -> Approval:
        approval = self._approvals.get(actor, approval_id)
        if approval.content_hash != expected_content_hash:
            raise ContentHashMismatch("approver saw different content hash")
        return approval

    def reject(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        expected_content_hash: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise ChannelError("only staff can reject actions", code="AUTHORIZATION_DENIED")
        self._require_hash(actor, approval_id, expected_content_hash, now=ts)
        approval = self._approvals.reject(actor, approval_id, reason=reason, now=ts)
        self._audit_decision(
            actor=actor,
            approval=approval,
            decision="reject",
            content_hash=expected_content_hash,
            reason=reason,
            ts=ts,
        )
        return approval

    def request_changes(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        expected_content_hash: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise ChannelError(
                "only staff can request changes", code="AUTHORIZATION_DENIED"
            )
        self._require_hash(actor, approval_id, expected_content_hash, now=ts)
        approval = self._approvals.request_changes(
            actor, approval_id, reason=reason, now=ts
        )
        self._audit_decision(
            actor=actor,
            approval=approval,
            decision="request_changes",
            content_hash=expected_content_hash,
            reason=reason,
            ts=ts,
        )
        return approval

    def apply_callback(
        self,
        actor: ActorContext,
        payload: Mapping[str, Any],
        signature: str,
        *,
        reason: str = "",
        now: Optional[datetime] = None,
    ) -> Approval:
        if self._verifier is None:
            raise ChannelCallbackError(
                "signed callbacks are not configured for this channel",
                code="CALLBACK_INVALID",
            )
        ts = self._now(now)
        self._verifier.verify(actor.actor_id, payload, signature, now=ts)
        decision = str(payload.get("decision", ""))
        approval_id = str(payload.get("approval_id", ""))
        content_hash = str(payload.get("content_hash", ""))
        if decision == "approve":
            return self.approve(
                actor,
                approval_id,
                expected_content_hash=content_hash,
                reason=reason,
                now=ts,
            )
        if decision == "reject":
            return self.reject(
                actor,
                approval_id,
                expected_content_hash=content_hash,
                reason=reason or "rejected via channel",
                now=ts,
            )
        if decision == "request_changes":
            return self.request_changes(
                actor,
                approval_id,
                expected_content_hash=content_hash,
                reason=reason or "changes requested via channel",
                now=ts,
            )
        raise ChannelCallbackError(
            f"unknown callback decision: {decision!r}", code="CALLBACK_INVALID"
        )

    def decision_log(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> tuple[dict[str, Any], ...]:
        ts = self._now(now)
        # Tenant/access check through the Gate (raises on cross-tenant).
        self._approvals.get(actor, approval_id)
        entries: list[dict[str, Any]] = []
        for event in self._audit.events():
            if event.group_id != actor.group_id or event.school_id != actor.school_id:
                continue
            if event.subject_id != approval_id:
                continue
            if not (
                event.event_type.startswith("approval.")
                or event.event_type.startswith("outbox.")
                or event.event_type.startswith("channel.")
            ):
                continue
            entries.append(
                {
                    "seq": event.seq,
                    "event_type": event.event_type,
                    "actor_id": event.actor_id,
                    "occurred_at": event.occurred_at.isoformat(),
                    "payload": event.payload,
                }
            )
        return tuple(entries)


@dataclass(frozen=True)
class NotificationDelivery:
    approval_id: str
    channel: str
    priority_score: float
    why_visible: str
    disposition: str
    content_hash: str
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "channel": self.channel,
            "priority_score": self.priority_score,
            "why_visible": self.why_visible,
            "disposition": self.disposition,
            "content_hash": self.content_hash,
            "at": self.at,
        }


class ApprovalNotificationService:
    """Adaptive priority notifications with quiet hours and explicit urgent bypass."""

    _CLASS_BASE = {
        "HIGH_STAKES": 100.0,
        "ADMIN": 95.0,
        "EXTERNAL_SEND": 80.0,
        "RECORD_WRITE": 75.0,
        "INTERNAL_WRITE": 60.0,
        "DRAFT_INTERNAL": 50.0,
    }

    def __init__(
        self,
        *,
        approvals: ApprovalService,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        quiet_start_hour: int = 20,
        quiet_end_hour: int = 7,
    ) -> None:
        if not 0 <= quiet_start_hour <= 23 or not 0 <= quiet_end_hour <= 23:
            raise ChannelError("quiet hours must be 0-23", code="INVALID_INPUT")
        self._approvals = approvals
        self._audit = audit
        self._clock = clock
        self._quiet_start = quiet_start_hour
        self._quiet_end = quiet_end_hour

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ChannelError("clock must be timezone-aware", code="INVALID_INPUT")
        return ts

    def _in_quiet_hours(self, ts: datetime, timezone_name: str) -> bool:
        local = ts.astimezone(ZoneInfo(timezone_name)).time()
        start, end = self._quiet_start, self._quiet_end
        if start == end:
            return False
        from datetime import time as _time

        s, e = _time(start, 0), _time(end, 0)
        if s < e:
            return s <= local < e
        return local >= s or local < e

    def _score(self, approval: Approval, ts: datetime) -> tuple[float, str]:
        base = self._CLASS_BASE.get(approval.action_class.value, 40.0)
        autonomy = float(approval.autonomy_level.value) * 2.0
        evidence = min(10.0, float(len(approval.evidence_ids)))
        hours_left = max(0.0, (approval.expires_at - ts).total_seconds() / 3600.0)
        expiry_bonus = 15.0 if hours_left <= 4.0 else 5.0 if hours_left <= 12.0 else 0.0
        score = round(base + autonomy + evidence + expiry_bonus, 2)
        why = (
            f"Action class {approval.action_class.value}, autonomy "
            f"{approval.autonomy_level.name}, {len(approval.evidence_ids)} evidence "
            f"items, expires in {round(hours_left, 1)} hours."
        )
        return score, why

    def pending_notifications(
        self,
        actor: ActorContext,
        *,
        now: Optional[datetime] = None,
        urgent_bypass_reason: str = "",
        channel: str = "mobile_web",
    ) -> tuple[NotificationDelivery, ...]:
        ts = self._now(now)
        if actor.actor_type != "staff":
            return ()
        pending = [
            approval
            for approval in self._approvals.list_pending(actor)
            if actor_is_authorised_approver(
                actor,
                action_type=approval.action_type,
                action_class=approval.action_class,
            )
        ]
        scored = []
        for approval in pending:
            score, why = self._score(approval, ts)
            scored.append((score, why, approval))
        scored.sort(key=lambda row: (-row[0], row[2].id))
        in_quiet = self._in_quiet_hours(ts, actor.timezone)
        deliveries: list[NotificationDelivery] = []
        for score, why, approval in scored:
            urgent = approval.action_class.value in ("HIGH_STAKES", "ADMIN")
            if in_quiet:
                if urgent and urgent_bypass_reason.strip():
                    disposition = "delivered_urgent_bypass"
                    self._audit.append(
                        group_id=approval.group_id,
                        school_id=approval.school_id,
                        actor_id=actor.actor_id,
                        event_type="approval.notify.quiet_hours_bypass",
                        subject_id=approval.id,
                        payload={
                            "reason": urgent_bypass_reason.strip(),
                            "channel": channel,
                            "action_class": approval.action_class.value,
                        },
                        occurred_at=ts,
                    )
                else:
                    disposition = "held_quiet_hours"
            else:
                disposition = "delivered"
            delivery = NotificationDelivery(
                approval_id=approval.id,
                channel=channel,
                priority_score=score,
                why_visible=why,
                disposition=disposition,
                content_hash=approval.content_hash,
                at=ts.isoformat(),
            )
            deliveries.append(delivery)
            self._audit.append(
                group_id=approval.group_id,
                school_id=approval.school_id,
                actor_id=actor.actor_id,
                event_type="approval.notified",
                subject_id=approval.id,
                payload={
                    "channel": channel,
                    "priority_score": score,
                    "disposition": disposition,
                    "why": why,
                },
                occurred_at=ts,
            )
        return tuple(deliveries)
