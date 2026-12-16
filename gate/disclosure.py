"""Pre-send disclosure, consent, curfew, PII scrub and template checks.

All checks are deterministic and independent of any language model.  There is
no silent channel fallback: a blocked request is returned as a justified
refusal envelope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from enum import Enum
from typing import Callable, Iterable, Mapping, Optional
from zoneinfo import ZoneInfo

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.pii import Redaction, scrub_text
from alan_platform.tenancy import ActorContext
from gate.audit import AuditLog

GST = ZoneInfo("Asia/Dubai")
URGENT_COMPLIANCE = "URGENT_COMPLIANCE"
PRODUCTION_CHANNELS = ("gmail", "outlook", "whatsapp_business")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Channel(str, Enum):
    GMAIL = "gmail"
    OUTLOOK = "outlook"
    WHATSAPP_BUSINESS = "whatsapp_business"


class Sensitivity(str, Enum):
    SHAREABLE = "shareable"
    NEEDS_CONSENT = "needs_consent"
    NEVER_SHARE = "never_share"


class ConsentStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"
    MISSING = "missing"


@dataclass(frozen=True)
class DisclosurePolicy:
    """Per-school outbound policy; secure defaults allow nothing until set."""

    curfew_start: time = time(20, 0)
    curfew_end: time = time(7, 0)
    timezone: str = "Asia/Dubai"
    verified_channels: tuple[str, ...] = ()
    approved_templates: tuple[tuple[str, str], ...] = ()
    never_share_terms: tuple[str, ...] = ()
    needs_consent_terms: tuple[str, ...] = ()
    never_share_recipient_ids: frozenset[str] = field(default_factory=frozenset)
    max_family_contacts_per_issue_per_day: int = 1


@dataclass(frozen=True)
class Recipient:
    recipient_id: str
    family_id: str
    recipient_type: str  # "guardian" / "parent" / external recipient
    verified: bool
    group_id: str
    school_id: str


@dataclass(frozen=True)
class ConsentRecord:
    consent_id: str
    group_id: str
    school_id: str
    recipient_id: str
    family_id: str
    channel: str
    granted: bool
    expires_at: datetime
    withdrawn: bool = False

    def status_for(self, channel: str, now: datetime) -> ConsentStatus:
        if self.channel != channel:
            return ConsentStatus.MISSING
        if self.withdrawn or not self.granted:
            return ConsentStatus.WITHDRAWN
        if now >= self.expires_at:
            return ConsentStatus.EXPIRED
        return ConsentStatus.ACTIVE


@dataclass(frozen=True)
class OutboundRequest:
    group_id: str
    school_id: str
    channel: str
    template_id: str
    content: str
    family_id: str
    recipients: tuple[Recipient, ...]
    issue_key: str
    authorized_recipient_ids: tuple[str, ...] = ()
    bypass: Optional[str] = None
    request_id: str = ""


@dataclass(frozen=True)
class DisclosureDecision:
    allowed: bool
    code: str
    refusal: Optional[RefusalEnvelope]
    scrubbed_content: Optional[str]
    redactions: tuple[Redaction, ...]
    sensitivity: Sensitivity
    channel: str
    template_id: str
    bypass_used: bool = False
    contact_recorded: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "scrubbed_content": self.scrubbed_content,
            "redactions": [
                {"kind": r.kind, "count": r.count} for r in self.redactions
            ],
            "sensitivity": self.sensitivity.value,
            "channel": self.channel,
            "template_id": self.template_id,
            "bypass_used": self.bypass_used,
            "contact_recorded": self.contact_recorded,
        }


def curfew_check(
    ts: datetime,
    *,
    start: time = time(20, 0),
    end: time = time(7, 0),
) -> bool:
    """Return True when `ts` is inside the quiet-hours curfew window."""
    if ts.tzinfo is None:
        raise ValueError("curfew check requires a timezone-aware timestamp")
    local = ts.timetz().replace(tzinfo=None)
    if start <= end:
        return start <= local < end
    return local >= start or local < end


def classify_content(content: str, policy: DisclosurePolicy) -> Sensitivity:
    lowered = content.lower()
    for term in policy.never_share_terms:
        if term and term.lower() in lowered:
            return Sensitivity.NEVER_SHARE
    for term in policy.needs_consent_terms:
        if term and term.lower() in lowered:
            return Sensitivity.NEEDS_CONSENT
    return Sensitivity.SHAREABLE


class FamilyContactStore:
    """Tenant-scoped record of parent contacts for anti-fatigue dedupe."""

    def __init__(self) -> None:
        self._contacts: list[dict[str, str]] = []

    def count_today(
        self,
        *,
        group_id: str,
        school_id: str,
        family_id: str,
        issue_key: str,
        day: str,
    ) -> int:
        return sum(
            1
            for row in self._contacts
            if row["group_id"] == group_id
            and row["school_id"] == school_id
            and row["family_id"] == family_id
            and row["issue_key"] == issue_key
            and row["day"] == day
        )

    def record(
        self,
        *,
        group_id: str,
        school_id: str,
        family_id: str,
        issue_key: str,
        day: str,
        channel: str,
        template_id: str,
    ) -> None:
        self._contacts.append(
            {
                "group_id": group_id,
                "school_id": school_id,
                "family_id": family_id,
                "issue_key": issue_key,
                "day": day,
                "channel": channel,
                "template_id": template_id,
            }
        )

    def contacts(self, *, group_id: str, school_id: str) -> tuple[dict[str, str], ...]:
        return tuple(
            dict(row)
            for row in self._contacts
            if row["group_id"] == group_id and row["school_id"] == school_id
        )


class DisclosureService:
    def __init__(
        self,
        *,
        audit: AuditLog,
        policies: Mapping[str, DisclosurePolicy],
        contacts: Optional[FamilyContactStore] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._policies = dict(policies)
        self._contacts = contacts or FamilyContactStore()
        self._consents: dict[tuple[str, str, str, str], ConsentRecord] = {}
        self._clock = clock

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        return ts

    def register_consent(self, actor: ActorContext, record: ConsentRecord) -> None:
        ts = self._now(None)
        if record.group_id != actor.group_id or record.school_id != actor.school_id:
            raise PermissionError("cross-tenant consent write denied")
        if record.expires_at.tzinfo is None:
            raise ValueError("consent expiry must be timezone-aware")
        self._consents[
            (record.group_id, record.school_id, record.recipient_id, record.channel)
        ] = record
        self._audit.append(
            group_id=record.group_id,
            school_id=record.school_id,
            actor_id=actor.actor_id,
            event_type="consent.registered",
            subject_id=record.consent_id,
            payload={
                "recipient_id": record.recipient_id,
                "family_id": record.family_id,
                "channel": record.channel,
                "expires_at": record.expires_at.isoformat(),
            },
            occurred_at=ts,
        )

    def consent_status(
        self,
        *,
        group_id: str,
        school_id: str,
        recipient_id: str,
        channel: str,
        now: datetime,
    ) -> ConsentStatus:
        record = self._consents.get((group_id, school_id, recipient_id, channel))
        if record is None:
            return ConsentStatus.MISSING
        return record.status_for(channel, now)

    def _block(
        self,
        *,
        actor: ActorContext,
        request: OutboundRequest,
        code: str,
        missing: Iterable[str] = (),
        next_steps: Iterable[str] = (),
        sensitivity: Sensitivity,
        ts: datetime,
        bypass_used: bool = False,
    ) -> DisclosureDecision:
        refusal = refuse(
            code,
            missing=missing,
            next_steps=next_steps,
            locale=actor.locale,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="disclosure.blocked",
            subject_id=request.request_id or request.template_id,
            payload={
                "code": code,
                "channel": request.channel,
                "template_id": request.template_id,
                "sensitivity": sensitivity.value,
            },
            occurred_at=ts,
        )
        return DisclosureDecision(
            allowed=False,
            code=code,
            refusal=refusal,
            scrubbed_content=None,
            redactions=(),
            sensitivity=sensitivity,
            channel=request.channel,
            template_id=request.template_id,
            bypass_used=bypass_used,
        )

    def evaluate(
        self,
        actor: ActorContext,
        request: OutboundRequest,
        *,
        now: Optional[datetime] = None,
    ) -> DisclosureDecision:
        ts = self._now(now)
        localized = ts.astimezone(ZoneInfo(self._policies.get(actor.school_id, DisclosurePolicy()).timezone))
        sensitivity = classify_content(request.content, self._policies.get(actor.school_id, DisclosurePolicy()))

        if request.group_id != actor.group_id or request.school_id != actor.school_id:
            return self._block(
                actor=actor,
                request=request,
                code="TENANT_DENIED",
                missing=("a request scoped to your authenticated school and group",),
                next_steps=("Resubmit the message from the correct school session",),
                sensitivity=sensitivity,
                ts=ts,
            )
        policy = self._policies.get(actor.school_id)
        if policy is None:
            return self._block(
                actor=actor,
                request=request,
                code="CHANNEL_NOT_VERIFIED",
                missing=("a configured outbound policy for this school",),
                next_steps=("Ask IT to configure verified channels and templates",),
                sensitivity=sensitivity,
                ts=ts,
            )

        if (
            request.channel not in PRODUCTION_CHANNELS
            or request.channel not in policy.verified_channels
        ):
            return self._block(
                actor=actor,
                request=request,
                code="CHANNEL_NOT_VERIFIED",
                missing=(f"school-verified channel approval for {request.channel}",),
                next_steps=("Use a school-verified approved channel; no silent fallback is allowed",),
                sensitivity=sensitivity,
                ts=ts,
            )
        if (request.channel, request.template_id) not in set(policy.approved_templates):
            return self._block(
                actor=actor,
                request=request,
                code="TEMPLATE_NOT_APPROVED",
                missing=(f"pre-approved template {request.template_id} for {request.channel}",),
                next_steps=("Choose an approved template or ask the school to approve it",),
                sensitivity=sensitivity,
                ts=ts,
            )

        if not request.recipients:
            return self._block(
                actor=actor,
                request=request,
                code="UNVERIFIED_RECIPIENT",
                missing=("at least one verified external recipient",),
                next_steps=("Select a school-verified guardian recipient",),
                sensitivity=sensitivity,
                ts=ts,
            )
        recipient_ids = tuple(r.recipient_id for r in request.recipients)
        if request.authorized_recipient_ids:
            if set(recipient_ids) != set(request.authorized_recipient_ids):
                return self._block(
                    actor=actor,
                    request=request,
                    code="DISCLOSURE_BLOCKED",
                    missing=("a recipient list matching the approved request",),
                    next_steps=("Remove unexpected recipients or request a new approval",),
                    sensitivity=sensitivity,
                    ts=ts,
                )
        for recipient in request.recipients:
            if (
                not recipient.verified
                or recipient.recipient_type == "staff"
                or recipient.group_id != actor.group_id
                or recipient.school_id != actor.school_id
            ):
                return self._block(
                    actor=actor,
                    request=request,
                    code="UNVERIFIED_RECIPIENT",
                    missing=("a school-verified external recipient",),
                    next_steps=("Use a verified parent recipient; parents are not staff roles",),
                    sensitivity=sensitivity,
                    ts=ts,
                )
            if recipient.recipient_id in policy.never_share_recipient_ids:
                return self._block(
                    actor=actor,
                    request=request,
                    code="DISCLOSURE_BLOCKED",
                    missing=("a disclosure-safe recipient",),
                    next_steps=("Do not send this content to a never-share recipient",),
                    sensitivity=Sensitivity.NEVER_SHARE,
                    ts=ts,
                )
            if recipient.family_id != request.family_id:
                return self._block(
                    actor=actor,
                    request=request,
                    code="DISCLOSURE_BLOCKED",
                    missing=("recipients belonging to the message family",),
                    next_steps=("Correct the recipient list before sending",),
                    sensitivity=sensitivity,
                    ts=ts,
                )

        if sensitivity is Sensitivity.NEVER_SHARE:
            return self._block(
                actor=actor,
                request=request,
                code="DISCLOSURE_BLOCKED",
                missing=("a shareable version of the content with never-share material removed",),
                next_steps=("Redact or remove the restricted section, then resubmit",),
                sensitivity=sensitivity,
                ts=ts,
            )

        for recipient in request.recipients:
            status = self.consent_status(
                group_id=actor.group_id,
                school_id=actor.school_id,
                recipient_id=recipient.recipient_id,
                channel=request.channel,
                now=ts,
            )
            if status is not ConsentStatus.ACTIVE:
                return self._block(
                    actor=actor,
                    request=request,
                    code="CONSENT_REQUIRED",
                    missing=(f"active consent for {request.channel} ({status.value})",),
                    next_steps=(
                        "Record valid guardian consent for this channel or choose a consented channel",
                    ),
                    sensitivity=sensitivity,
                    ts=ts,
                )

        scrubbed = scrub_text(request.content)
        bypass_used = False
        if curfew_check(
            localized,
            start=policy.curfew_start,
            end=policy.curfew_end,
        ):
            if request.bypass == URGENT_COMPLIANCE:
                if actor.actor_type != "staff":
                    return self._block(
                        actor=actor,
                        request=request,
                        code="CURFEW_BLOCKED",
                        missing=("a named staff actor for the urgent-compliance bypass",),
                        next_steps=("Have a named staff member record the urgent bypass",),
                        sensitivity=sensitivity,
                        ts=ts,
                    )
                bypass_used = True
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="curfew.bypass",
                    subject_id=request.request_id or request.template_id,
                    payload={
                        "reason": URGENT_COMPLIANCE,
                        "channel": request.channel,
                        "template_id": request.template_id,
                        "family_id": request.family_id,
                    },
                    occurred_at=ts,
                )
            else:
                return self._block(
                    actor=actor,
                    request=request,
                    code="CURFEW_BLOCKED",
                    missing=("a send time outside the 20:00-07:00 local curfew",),
                    next_steps=(
                        "Schedule the message after 07:00 local time",
                        "Record an explicit URGENT_COMPLIANCE bypass only if it truly applies",
                    ),
                    sensitivity=sensitivity,
                    ts=ts,
                )

        day = localized.date().isoformat()
        existing = self._contacts.count_today(
            group_id=actor.group_id,
            school_id=actor.school_id,
            family_id=request.family_id,
            issue_key=request.issue_key,
            day=day,
        )
        if existing >= policy.max_family_contacts_per_issue_per_day:
            return self._block(
                actor=actor,
                request=request,
                code="FAMILY_ANTI_FATIGUE",
                missing=("no duplicate contact for this family and issue today",),
                next_steps=("Coordinate with the staff member who already contacted the family",),
                sensitivity=sensitivity,
                ts=ts,
            )

        self._contacts.record(
            group_id=actor.group_id,
            school_id=actor.school_id,
            family_id=request.family_id,
            issue_key=request.issue_key,
            day=day,
            channel=request.channel,
            template_id=request.template_id,
        )
        if scrubbed.redaction_count:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="pii.redacted",
                subject_id=request.request_id or request.template_id,
                payload={
                    "context": "outbound",
                    "redactions": [
                        {"kind": r.kind, "count": r.count} for r in scrubbed.redactions
                    ],
                },
                occurred_at=ts,
            )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="disclosure.allowed",
            subject_id=request.request_id or request.template_id,
            payload={
                "channel": request.channel,
                "template_id": request.template_id,
                "sensitivity": sensitivity.value,
                "recipient_count": len(request.recipients),
                "bypass_used": bypass_used,
                "redaction_count": scrubbed.redaction_count,
            },
            occurred_at=ts,
        )
        return DisclosureDecision(
            allowed=True,
            code="OK",
            refusal=None,
            scrubbed_content=scrubbed.text,
            redactions=scrubbed.redactions,
            sensitivity=sensitivity,
            channel=request.channel,
            template_id=request.template_id,
            bypass_used=bypass_used,
            contact_recorded=True,
        )
