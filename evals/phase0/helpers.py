"""Shared deterministic helpers for Phase 0 tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

from alan_platform.tenancy import ActorContext
from gate.approvals import ApprovalService
from gate.audit import AuditLog
from gate.disclosure import (
    ConsentRecord,
    DisclosurePolicy,
    DisclosureService,
    Recipient,
)
from gate.outbox import GuardedHandler, OutboxDispatcher

GST = ZoneInfo("Asia/Dubai")
SECRET = "phase0-synthetic-signing-secret-32-bytes"


class Clock:
    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None:
            raise ValueError("clock start must be aware")
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: Any) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def make_actor(
    *,
    school_key: str = "alpha",
    roles: tuple[str, ...] = ("principal",),
    scopes: Optional[tuple[str, ...]] = None,
    actor_id: Optional[str] = None,
    actor_type: str = "staff",
    group_id: str = "syn-group-001",
    role_slug: Optional[str] = None,
) -> ActorContext:
    school_id = f"syn-school-{school_key}" if school_key in ("alpha", "beta") else school_key
    if scopes is None:
        if "teacher" in roles and role_slug:
            scopes = (f"section:{role_slug}",)
        elif "teacher" in roles:
            scopes = (f"section:syn-sec-{school_key}-8b",)
        else:
            scopes = (f"school:{school_id}",)
    slug = role_slug or roles[0]
    return ActorContext(
        actor_id=actor_id or f"syn-actor-{school_key}-{slug}",
        actor_type=actor_type,
        role_ids=tuple(roles),
        group_id=group_id,
        school_id=school_id,
        scopes=tuple(scopes),
        session_id=f"syn-session-{school_key}-{slug}",
    )


def gate_stack(clock: Callable[[], datetime] | Clock) -> tuple[AuditLog, ApprovalService, OutboxDispatcher]:
    audit = AuditLog(clock=clock)
    approvals = ApprovalService(audit=audit, signing_secret=SECRET, clock=clock)
    dispatcher = OutboxDispatcher(
        approvals=approvals,
        audit=audit,
        signing_secret=SECRET,
        clock=clock,
    )
    return audit, approvals, dispatcher


class RecordingHandler(GuardedHandler):
    def __init__(self, name: str = "attendance_letter", *, fail_times: int = 0) -> None:
        self.name = name
        self.calls: list[dict[str, Any]] = []
        self.fail_times = fail_times

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        self.calls.append({"payload": dict(payload), "dry_run": dry_run})
        if dry_run:
            return {"would_execute": True, "action": self.name}
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("synthetic transient failure")
        return {"executed": True, "reference": f"ref-{len(self.calls)}"}


def recipient_for(
    dataset: Any,
    *,
    school_key: str = "alpha",
    family_index: int = 2,
) -> tuple[Recipient, str]:
    school_id = f"syn-school-{school_key}"
    families = sorted(
        (f for f in dataset.families if f.school_id == school_id),
        key=lambda f: f.family_id,
    )
    family = families[family_index]
    guardian_id = family.guardian_ids[0]
    return (
        Recipient(
            recipient_id=guardian_id,
            family_id=family.family_id,
            recipient_type="guardian",
            verified=True,
            group_id=dataset.group_id,
            school_id=school_id,
        ),
        family.family_id,
    )


def active_consent(
    dataset: Any,
    *,
    actor: ActorContext,
    recipient: Recipient,
    channel: str = "gmail",
    consent_id: str = "con-test-0001",
) -> ConsentRecord:
    return ConsentRecord(
        consent_id=consent_id,
        group_id=actor.group_id,
        school_id=actor.school_id,
        recipient_id=recipient.recipient_id,
        family_id=recipient.family_id,
        channel=channel,
        granted=True,
        expires_at=datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc),
        withdrawn=False,
    )


def disclosure_policy(**overrides: Any) -> DisclosurePolicy:
    defaults: dict[str, Any] = {
        "verified_channels": ("gmail", "outlook", "whatsapp_business"),
        "approved_templates": (
            ("gmail", "attendance_notice"),
            ("whatsapp_business", "attendance_notice"),
        ),
        "never_share_terms": ("safeguarding",),
        "needs_consent_terms": ("clinic",),
    }
    defaults.update(overrides)
    return DisclosurePolicy(**defaults)


def disclosure_service(
    audit: AuditLog,
    *,
    school_id: str = "syn-school-alpha",
    clock: Clock,
) -> DisclosureService:
    return DisclosureService(
        audit=audit,
        policies={school_id: disclosure_policy()},
        clock=clock,
    )
