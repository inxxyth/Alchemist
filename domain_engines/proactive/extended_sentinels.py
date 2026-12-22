"""P5.19 — remaining five sentinels and the unified proactive pipeline.

The original Phase 2 proactive engine ships five sentinels (Attendance,
Academic, Clinic, Admissions, Finance).  This module adds the remaining five
blueprint sentinels and a single registry/pipeline that wires all ten through
triggers -> sentinel evaluation -> priority scoring -> push policy ->
Today cards -> case loop.

Every sentinel here is read-only over the synthetic CSDM projection (plus
labelled scenario markers in ``SyntheticDataset.markers``).  Sentinels never
write, approve, send or execute anything.  Wellbeing/safeguarding is advisory
and human-led only: no automated decision or action is ever produced.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from alan_platform.policy import Domain, evaluate_access
from alan_platform.tenancy import ActorContext, TenantViolation, ensure_tenant
from domain_engines.proactive.engine import (
    AcademicSentinel,
    AdmissionsSentinel,
    AttendanceSentinel,
    CaseLoopService,
    CaseRecord,
    CaseState,
    ClinicSentinel,
    DeliveryRecord,
    FinanceSentinel,
    PriorityEngine,
    ProactiveError,
    PushPolicy,
    RankedSignal,
    SentinelSignal,
    SignalPushService,
    TriggerEvent,
    TriggerFramework,
    _BaseSentinel,
)
from domain_engines.proactive.today import (
    Signal as TodaySignal,
    Task as TodayTask,
    TodayService,
    TodayView,
)

__all__ = [
    "BacklogItem",
    "ComplianceSentinel",
    "DataHealthSentinel",
    "Handoff",
    "ProactivePipeline",
    "PipelineRun",
    "SENTINEL_IDS",
    "SentinelFeedbackTelemetry",
    "SentinelRegistry",
    "SentinelSpec",
    "StaffingSentinel",
    "TimetableOpsSentinel",
    "WellbeingSafeguardingSentinel",
    "build_default_registry",
    "data_health_claim_caveat",
]

SENTINEL_IDS = (
    "attendance",
    "academic",
    "clinic",
    "admissions",
    "finance",
    "wellbeing_safeguarding",
    "staffing",
    "timetable_ops",
    "compliance",
    "data_health",
)

_WELLBEING_INDICATORS = frozenset(
    {
        "attendance",
        "behaviour",
        "clinic",
        "counselling",
        "counselor_flag",
        "family_contact",
    }
)
_CLOSED_COMPLIANCE_STATUSES = frozenset({"done", "resolved", "closed", "cancelled"})
_HUMAN_LED_ROLES = ("designated_safeguarding_lead", "counselor")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _marker_rows(
    dataset: Any,
    key: str,
    *,
    actor: ActorContext,
) -> tuple[Mapping[str, Any], ...]:
    """Return deterministic tenant-scoped marker rows.

    Marker rows must carry an explicit ``school_id`` matching the actor's
    authenticated school.  Missing/mismatched school IDs fail closed so a
    scenario cannot leak across tenants.
    """
    markers = dataset.markers if isinstance(dataset.markers, Mapping) else {}
    rows = markers.get(key)
    if not isinstance(rows, (list, tuple)):
        return ()
    out: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if row.get("school_id") != actor.school_id:
            continue
        if "group_id" in row and row.get("group_id") != actor.group_id:
            continue
        out.append(row)
    return tuple(out)


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _row_ref(row: Mapping[str, Any], *names: str, fallback: str) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return fallback


def _overlap_minutes(start: str, end: str) -> Optional[tuple[int, int]]:
    try:
        sh, sm = (int(part) for part in start.split(":"))
        eh, em = (int(part) for part in end.split(":"))
    except (ValueError, AttributeError):
        return None
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
        return None
    first = sh * 60 + sm
    second = eh * 60 + em
    if second <= first:
        return None
    return first, second


class WellbeingSafeguardingSentinel(_BaseSentinel):
    """Advisory, human-led safeguarding handoff. No automated decisions."""

    sentinel_id = "wellbeing_safeguarding"

    def __init__(self, *, minimum_indicators: int = 2) -> None:
        if minimum_indicators < 1:
            raise ProactiveError("minimum_indicators must be >= 1")
        self._minimum = minimum_indicators

    def _emit(self, dataset, *, actor, calendar, now):
        rows = _marker_rows(dataset, "wellbeing_reviews", actor=actor)
        if not rows:
            return
        decision = evaluate_access(
            actor,
            Domain.COUNSELING,
            resource_school_id=actor.school_id,
            resource_group_id=actor.group_id,
            needs_detail=False,
            now=now,
        )
        # D4 / unauthorised-role suppression: a role without counseling access
        # receives no student-level detail at all (not even an aggregate that
        # could re-identify a small group).
        if not decision.allowed:
            return
        qualifying: list[tuple[str, Mapping[str, Any], tuple[str, ...]]] = []
        for idx, row in enumerate(
            sorted(rows, key=lambda r: _row_ref(r, "review_id", "student_id", fallback=""))
        ):
            review_id = _row_ref(
                row, "review_id", "student_id", fallback=f"row-{idx + 1}"
            )
            raw = row.get("indicators")
            if not isinstance(raw, (list, tuple)):
                raw = []
            indicators = tuple(
                sorted(
                    {
                        str(item).strip()
                        for item in raw
                        if str(item).strip() in _WELLBEING_INDICATORS
                    }
                )
            )
            if len(indicators) < self._minimum:
                continue
            qualifying.append((review_id, row, indicators))
        if not qualifying:
            return
        if decision.level not in ("full", "cohort"):
            # Masked/aggregate roles see only a count, with no student or
            # section identifiers, no free text and no D4 fields.
            count = len(qualifying)
            yield self._base(
                signal_id="sig-wellbeing-review-masked",
                actor=actor,
                title="Wellbeing review items awaiting human-led triage",
                summary=(
                    f"{count} wellbeing review item(s) are queued for "
                    "designated safeguarding lead or counsellor review. "
                    "Advisory only; details are masked for your role and no "
                    "automated decision is made."
                ),
                why=(
                    f"Computed from {count} synthetic wellbeing review record(s) "
                    f"for this school; your role access level is {decision.level} "
                    "so student identifiers and special-category detail are suppressed."
                ),
                source_type="wellbeing_review_aggregate",
                source_id="wellbeing_reviews",
                role_ids=_HUMAN_LED_ROLES,
                urgent=False,
                impact=0.7,
                urgency=0.75,
                role_relevance=0.85,
                confidence=0.8,
                actionability=0.6,
                effort=0.25,
                noise_risk=0.05,
                evidence_refs=(f"wellbeing_reviews:count:{count}",),
                created_at=now,
                labels=(
                    "human_led",
                    "advisory_only",
                    "no_automated_decision",
                    "d4_masked_for_role",
                ),
            )
            return
        for review_id, row, indicators in qualifying:
            section_id = row.get("section_id")
            if section_id is not None:
                section_id = str(section_id)
            yield self._base(
                signal_id=f"sig-wellbeing-review-{review_id}",
                actor=actor,
                title="Wellbeing review handoff for human-led assessment",
                summary=(
                    f"{len(indicators)} converging indicator categories recorded; "
                    "routed to the designated safeguarding lead or counsellor "
                    "for human-led review. Advisory only; no automated decision "
                    "or action is taken."
                ),
                why=(
                    f"Read from synthetic wellbeing review record {review_id} "
                    f"for this school; {len(indicators)} indicator categories "
                    f"meet the minimum of {self._minimum}; your role access "
                    f"level is {decision.level}."
                ),
                source_type="wellbeing_review",
                source_id=f"wellbeing_review:{review_id}",
                role_ids=_HUMAN_LED_ROLES,
                section_id=section_id,
                urgent=False,
                impact=0.9,
                urgency=1.0,
                role_relevance=1.0,
                confidence=0.9,
                actionability=0.9,
                effort=0.15,
                noise_risk=0.05,
                evidence_refs=(f"wellbeing_review:{review_id}",),
                created_at=now,
                labels=(
                    "human_led",
                    "advisory_only",
                    "no_automated_decision",
                    "safeguarding_review",
                ),
            )


class StaffingSentinel(_BaseSentinel):
    """Watches absence/cover gaps, visa/document expiry and workload."""

    sentinel_id = "staffing"

    def __init__(
        self,
        *,
        visa_expiry_days: int = 30,
        workload_hours_threshold: float = 30.0,
    ) -> None:
        if visa_expiry_days < 0:
            raise ProactiveError("visa_expiry_days must be >= 0")
        if workload_hours_threshold <= 0:
            raise ProactiveError("workload_hours_threshold must be > 0")
        self._visa_days = visa_expiry_days
        self._workload_threshold = workload_hours_threshold

    def _emit(self, dataset, *, actor, calendar, now):
        local_day = calendar.local_date(now)
        rows = _marker_rows(dataset, "staffing_items", actor=actor)
        for idx, row in enumerate(
            sorted(rows, key=lambda r: _row_ref(r, "item_id", "staff_id", fallback=""))
        ):
            if str(row.get("status", "")).lower() in _CLOSED_COMPLIANCE_STATUSES:
                continue
            kind = str(row.get("kind", "")).strip().lower()
            item_id = _row_ref(
                row,
                "item_id",
                "staff_id",
                fallback=f"staffing-{idx + 1}",
            )
            staff_id = str(row.get("staff_id") or "staff")
            section_id = row.get("section_id")
            if section_id is not None:
                section_id = str(section_id)
            if kind in ("absence", "cover_gap", "unassigned_cover"):
                lessons = _as_int(
                    row.get("lessons_unassigned", row.get("lessons", 1)), 1
                )
                if kind == "unassigned_cover" and lessons <= 0:
                    continue
                day = str(row.get("date") or local_day.isoformat())
                yield self._base(
                    signal_id=f"sig-staffing-{kind}-{item_id}",
                    actor=actor,
                    title=(
                        "Unassigned cover lesson needs a deputy review"
                        if lessons > 0
                        else "Staff absence needs cover review"
                    ),
                    summary=(
                        f"{lessons} cover lesson(s) are unassigned for {staff_id} "
                        f"on {day}; draft a cover plan for named staff review. "
                        "No timetable or cover write is performed automatically."
                    ),
                    why=(
                        f"Read from staffing item {item_id} for this school; "
                        f"kind={kind}; cover gap threshold is any unassigned lesson."
                    ),
                    source_type="staffing_cover",
                    source_id=f"staffing:{item_id}",
                    role_ids=("deputy", "principal", "hr"),
                    section_id=section_id,
                    urgent=False,
                    impact=0.8,
                    urgency=0.95,
                    role_relevance=0.95,
                    confidence=0.95,
                    actionability=0.85,
                    effort=0.25,
                    noise_risk=0.1,
                    evidence_refs=(f"staffing:{item_id}",),
                    created_at=now,
                    labels=("staffing", "cover_gap", "advisory_route"),
                )
            elif kind in ("visa_expiry", "document_expiry"):
                expires_on = _as_date(row.get("expires_on"))
                if expires_on is not None:
                    days_until = (expires_on - local_day).days
                else:
                    days_until = _as_int(row.get("days_until"), 9999)
                if days_until > self._visa_days:
                    continue
                state = "expired" if days_until < 0 else f"expires in {days_until} day(s)"
                yield self._base(
                    signal_id=f"sig-staffing-{kind}-{item_id}",
                    actor=actor,
                    title="Staff visa/document expiry needs HR review",
                    summary=(
                        f"Document for {staff_id} {state}; HR should verify the "
                        "record and stage any renewal through the approval gate."
                    ),
                    why=(
                        f"Read from staffing item {item_id} for this school; "
                        f"{kind} window is {self._visa_days} day(s); "
                        f"computed {days_until} day(s) remaining."
                    ),
                    source_type="staffing_document_expiry",
                    source_id=f"staffing:{item_id}",
                    role_ids=("hr", "principal", "deputy"),
                    section_id=section_id,
                    urgent=days_until <= 7,
                    impact=0.75,
                    urgency=0.9 if days_until <= 7 else 0.7,
                    role_relevance=0.95,
                    confidence=1.0,
                    actionability=0.8,
                    effort=0.25,
                    noise_risk=0.1,
                    evidence_refs=(f"staffing:{item_id}",),
                    created_at=now,
                    labels=("staffing", kind),
                )
            elif kind == "workload":
                weekly_hours = _as_float(row.get("weekly_hours", row.get("hours", 0.0)))
                if weekly_hours <= self._workload_threshold:
                    continue
                over = round(weekly_hours - self._workload_threshold, 1)
                yield self._base(
                    signal_id=f"sig-staffing-workload-{item_id}",
                    actor=actor,
                    title="Staff workload allocation above configured threshold",
                    summary=(
                        f"{staff_id} is allocated {weekly_hours} hours this week, "
                        f"{over} hours over the configured threshold; review "
                        "allocation options with the deputy."
                    ),
                    why=(
                        f"Read from staffing item {item_id} for this school; "
                        f"weekly hours {weekly_hours} exceed threshold "
                        f"{self._workload_threshold}."
                    ),
                    source_type="staffing_workload",
                    source_id=f"staffing:{item_id}",
                    role_ids=("hr", "deputy", "principal"),
                    section_id=section_id,
                    urgent=False,
                    impact=0.55,
                    urgency=0.5,
                    role_relevance=0.85,
                    confidence=0.9,
                    actionability=0.65,
                    effort=0.35,
                    noise_risk=0.2,
                    evidence_refs=(f"staffing:{item_id}",),
                    created_at=now,
                    labels=("staffing", "workload"),
                )


class TimetableOpsSentinel(_BaseSentinel):
    """Watches room/exam/transport/event clashes from deterministic scenarios."""

    sentinel_id = "timetable_ops"

    def __init__(self, *, transport_delay_threshold_minutes: int = 15) -> None:
        if transport_delay_threshold_minutes < 1:
            raise ProactiveError("transport_delay_threshold_minutes must be >= 1")
        self._transport_threshold = transport_delay_threshold_minutes

    def _emit(self, dataset, *, actor, calendar, now):
        entries = _marker_rows(dataset, "timetable_entries", actor=actor)
        parsed: list[tuple[str, str, str, int, int]] = []
        for idx, row in enumerate(
            sorted(entries, key=lambda r: _row_ref(r, "entry_id", fallback=""))
        ):
            entry_id = _row_ref(row, "entry_id", fallback=f"entry-{idx + 1}")
            day = str(row.get("date") or "")
            room = str(row.get("room") or "")
            slot = _overlap_minutes(str(row.get("start") or ""), str(row.get("end") or ""))
            if not day or not room or slot is None:
                continue
            parsed.append((entry_id, day, room, slot[0], slot[1]))
        parsed.sort(key=lambda item: (item[1], item[2], item[0]))
        for i, left in enumerate(parsed):
            for right in parsed[i + 1 :]:
                if left[1] != right[1] or left[2] != right[2]:
                    continue
                if left[3] < right[4] and right[3] < left[4]:
                    day, room = left[1], left[2]
                    yield self._base(
                        signal_id=(
                            f"sig-timetable-room-clash-{day}-{room}-"
                            f"{left[0]}-{right[0]}"
                        ),
                        actor=actor,
                        title=f"Room clash in {room} on {day}",
                        summary=(
                            f"Two timetable entries overlap in {room}; the exams "
                            "or operations officer should review and propose a "
                            "change. No timetable write is performed automatically."
                        ),
                        why=(
                            f"Computed from timetable entries {left[0]} and "
                            f"{right[0]} for this school on {day} in {room}; "
                            "their time intervals overlap."
                        ),
                        source_type="timetable_room_clash",
                        source_id=(
                            f"room_clash:{day}:{room}:{left[0]}:{right[0]}"
                        ),
                        role_ids=(
                            "exams_officer",
                            "operations",
                            "deputy",
                            "principal",
                        ),
                        urgent=False,
                        impact=0.7,
                        urgency=0.8,
                        role_relevance=0.9,
                        confidence=0.95,
                        actionability=0.85,
                        effort=0.3,
                        noise_risk=0.1,
                        evidence_refs=(
                            f"timetable_entry:{left[0]}",
                            f"timetable_entry:{right[0]}",
                        ),
                        created_at=now,
                        labels=("timetable_ops", "room_clash", "advisory_fix"),
                    )

        ops_rows = _marker_rows(dataset, "ops_events", actor=actor)
        for idx, row in enumerate(
            sorted(ops_rows, key=lambda r: _row_ref(r, "item_id", fallback=""))
        ):
            if str(row.get("status", "")).lower() in _CLOSED_COMPLIANCE_STATUSES:
                continue
            if bool(row.get("resolved")):
                continue
            kind = str(row.get("kind", "")).strip().lower()
            item_id = _row_ref(row, "item_id", fallback=f"ops-{idx + 1}")
            day = str(row.get("date") or "")
            if kind == "transport_delay":
                minutes = _as_int(row.get("delay_minutes", row.get("minutes", 0)), 0)
                if minutes < self._transport_threshold:
                    continue
                route = str(row.get("route") or "synthetic-route")
                title = f"Transport delay on route {route}"
                summary = (
                    f"Route {route} is delayed by {minutes} minutes on {day}; "
                    "operations should notify the deputy and review arrival plans."
                )
                why = (
                    f"Read from ops event {item_id} for this school; delay "
                    f"{minutes} minutes meets threshold "
                    f"{self._transport_threshold}."
                )
                labels = ("timetable_ops", "transport_delay")
                impact, urgency = 0.65, 0.85
            elif kind in ("exam_clash", "room_clash"):
                title = f"Exam scheduling clash on {day or 'the scheduled date'}"
                summary = (
                    "An exam scheduling clash was recorded; the exams officer "
                    "should review and propose an alternative. No scheduling "
                    "write is performed automatically."
                )
                why = (
                    f"Read from ops event {item_id} for this school; kind={kind}."
                )
                labels = ("timetable_ops", "exam_clash")
                impact, urgency = 0.75, 0.85
            elif kind == "event_logistics":
                event_name = str(row.get("event") or "school event")
                title = f"Event logistics check for {event_name}"
                summary = (
                    f"Logistics item recorded for {event_name} on {day}; review "
                    "venue, transport and staffing needs."
                )
                why = (
                    f"Read from ops event {item_id} for this school; "
                    "kind=event_logistics."
                )
                labels = ("timetable_ops", "event_logistics")
                impact, urgency = 0.55, 0.6
            else:
                continue
            yield self._base(
                signal_id=f"sig-timetable-ops-{kind}-{item_id}",
                actor=actor,
                title=title,
                summary=summary,
                why=why,
                source_type="timetable_ops_event",
                source_id=f"ops_event:{item_id}",
                role_ids=(
                    "exams_officer",
                    "operations",
                    "deputy",
                    "principal",
                ),
                urgent=False,
                impact=impact,
                urgency=urgency,
                role_relevance=0.9,
                confidence=0.9,
                actionability=0.8,
                effort=0.3,
                noise_risk=0.1,
                evidence_refs=(f"ops_event:{item_id}",),
                created_at=now,
                labels=labels,
            )


class ComplianceSentinel(_BaseSentinel):
    """Watches policy updates, inspection, reporting and retention deadlines.

    When a policy source or clause is unavailable this sentinel emits a
    caveat/refusal signal and never cites an invented clause.
    """

    sentinel_id = "compliance"

    def __init__(self, *, horizon_days: int = 14) -> None:
        if horizon_days < 0:
            raise ProactiveError("horizon_days must be >= 0")
        self._horizon_days = horizon_days

    def _emit(self, dataset, *, actor, calendar, now):
        local_day = calendar.local_date(now)
        last_day = local_day + timedelta(days=self._horizon_days)
        rows = _marker_rows(dataset, "compliance_items", actor=actor)
        fixtures: dict[str, list[Any]] = {}
        for fixture in getattr(dataset, "policy_fixtures", ()) or ():
            fixtures.setdefault(str(fixture.document_id), []).append(fixture)
        latest_fixture: dict[str, Any] = {}
        for document_id, items in fixtures.items():
            latest_fixture[document_id] = sorted(
                items,
                key=lambda f: (str(f.effective_date), str(f.revision)),
            )[-1]
        for idx, row in enumerate(
            sorted(rows, key=lambda r: _row_ref(r, "item_id", fallback=""))
        ):
            if str(row.get("status", "")).lower() in _CLOSED_COMPLIANCE_STATUSES:
                continue
            item_id = _row_ref(row, "item_id", fallback=f"compliance-{idx + 1}")
            kind = str(row.get("kind", "")).strip().lower()
            due_on = _as_date(row.get("due_date"))
            if due_on is not None and due_on > last_day:
                continue
            title_text = str(row.get("title") or f"{kind or 'compliance'} item")
            requires_policy = (
                kind == "policy_update"
                or bool(row.get("policy_document_id"))
                or bool(row.get("clause_id"))
                or bool(row.get("claimed_clause"))
            )
            base_kwargs = dict(
                actor=actor,
                title=f"Compliance review: {title_text}",
                summary="",
                why="",
                source_type="compliance_item",
                source_id=f"compliance:{item_id}",
                role_ids=("principal", "compliance_officer", "dpo", "deputy"),
                urgent=False,
                impact=0.8,
                urgency=0.85,
                role_relevance=0.95,
                confidence=0.9,
                actionability=0.75,
                effort=0.3,
                noise_risk=0.1,
                evidence_refs=(f"compliance_item:{item_id}",),
                created_at=now,
            )
            if requires_policy:
                document_id = str(
                    row.get("policy_document_id") or row.get("document_id") or ""
                ).strip()
                fixture = latest_fixture.get(document_id) if document_id else None
                clause_id = str(row.get("clause_id") or "").strip()
                if fixture is None:
                    missing_kwargs = dict(base_kwargs)
                    missing_kwargs.update(
                        title=f"Compliance item needs manual source check: {title_text}",
                        summary=(
                            "The policy source for this item is unavailable, so "
                            "no policy clause is cited. Restore the policy source "
                            "or review the item manually before acting."
                        ),
                        why=(
                            f"Read from compliance item {item_id} for this school; "
                            "policy source lookup found no matching document, so "
                            "the sentinel emits a caveat instead of a clause."
                        ),
                        labels=(
                            "compliance",
                            kind or "policy_update",
                            "policy_source_unavailable",
                            "caveat",
                            "no_invented_clause",
                            "refusal_no_policy_source",
                        ),
                    )
                    yield self._base(
                        signal_id=f"sig-compliance-policy-source-missing-{item_id}",
                        **missing_kwargs,
                    )
                    continue
                clauses = {
                    str(clause.get("clause_id")): clause
                    for clause in (fixture.clauses or ())
                    if isinstance(clause, Mapping) and clause.get("clause_id")
                }
                if clause_id and clause_id not in clauses:
                    clause_kwargs = dict(base_kwargs)
                    clause_kwargs.update(
                        title=f"Compliance clause check failed: {title_text}",
                        summary=(
                            f"The requested clause is not present in revision "
                            f"{fixture.revision} of the available policy source; "
                            "no clause is cited. Review the source manually."
                        ),
                        why=(
                            f"Read from compliance item {item_id} for this school; "
                            f"policy source {fixture.document_id} revision "
                            f"{fixture.revision} was checked and the requested "
                            "clause was not found."
                        ),
                        labels=(
                            "compliance",
                            kind or "policy_update",
                            "clause_not_found",
                            "caveat",
                            "no_invented_clause",
                        ),
                    )
                    yield self._base(
                        signal_id=f"sig-compliance-clause-missing-{item_id}",
                        **clause_kwargs,
                    )
                    continue
                summary = (
                    f"Policy source {fixture.document_id} revision "
                    f"{fixture.revision} is available and due by "
                    f"{due_on.isoformat() if due_on else 'the configured window'}."
                )
                refs = [f"compliance_item:{item_id}", f"policy:{fixture.document_id}:{fixture.revision}"]
                if clause_id:
                    summary = (
                        f"Policy source {fixture.document_id} revision "
                        f"{fixture.revision} contains clause {clause_id}; review "
                        f"by {due_on.isoformat() if due_on else 'the configured window'}."
                    )
                    refs.append(
                        f"clause:{fixture.document_id}:{fixture.revision}:{clause_id}"
                    )
                yield self._base(
                    signal_id=f"sig-compliance-{kind or 'policy'}-{item_id}",
                    actor=actor,
                    title=f"Compliance review: {title_text}",
                    summary=summary,
                    why=(
                        f"Read from compliance item {item_id} for this school; "
                        f"verified against synthetic policy fixture "
                        f"{fixture.document_id} revision {fixture.revision}; "
                        f"due within {self._horizon_days} day window."
                    ),
                    source_type="compliance_item",
                    source_id=f"compliance:{item_id}",
                    role_ids=base_kwargs["role_ids"],
                    urgent=False,
                    impact=base_kwargs["impact"],
                    urgency=base_kwargs["urgency"],
                    role_relevance=base_kwargs["role_relevance"],
                    confidence=base_kwargs["confidence"],
                    actionability=base_kwargs["actionability"],
                    effort=base_kwargs["effort"],
                    noise_risk=base_kwargs["noise_risk"],
                    evidence_refs=tuple(refs),
                    created_at=now,
                    labels=("compliance", kind or "policy_update", "policy_source_verified"),
                )
                continue
            due_label = due_on.isoformat() if due_on else "the configured window"
            yield self._base(
                signal_id=f"sig-compliance-{kind or 'deadline'}-{item_id}",
                actor=actor,
                title=f"Compliance review: {title_text}",
                summary=(
                    f"{title_text} is due by {due_label}; assign the compliance "
                    "owner task. No policy clause is cited for this item."
                ),
                why=(
                    f"Read from compliance item {item_id} for this school; "
                    f"kind={kind or 'deadline'}; due within {self._horizon_days} "
                    "day window."
                ),
                source_type="compliance_item",
                source_id=f"compliance:{item_id}",
                role_ids=("principal", "compliance_officer", "dpo", "deputy"),
                urgent=False,
                impact=0.8,
                urgency=0.85,
                role_relevance=0.95,
                confidence=0.9,
                actionability=0.75,
                effort=0.3,
                noise_risk=0.1,
                evidence_refs=(f"compliance_item:{item_id}",),
                created_at=now,
                labels=("compliance", kind or "deadline"),
            )


class DataHealthSentinel(_BaseSentinel):
    """Watches sync failure, freshness, mapping drift and missing fields.

    Signals carry a ``claims_blocked`` label plus a dataset-specific
    ``blocks:<dataset>`` label so downstream answers can present a caveat or
    refusal instead of making an unverified claim.
    """

    sentinel_id = "data_health"

    def __init__(self, *, freshness_max_hours: float = 6.0) -> None:
        if freshness_max_hours <= 0:
            raise ProactiveError("freshness_max_hours must be > 0")
        self._freshness = freshness_max_hours

    def _emit(self, dataset, *, actor, calendar, now):
        for sync in sorted(
            dataset.sync_status,
            key=lambda s: (s.school_id, s.dataset, s.source_system),
        ):
            if sync.group_id != actor.group_id or sync.school_id != actor.school_id:
                continue
            age_hours = (now - sync.last_success_at).total_seconds() / 3600.0
            if age_hours <= self._freshness:
                continue
            rounded = round(age_hours, 1)
            yield self._base(
                signal_id=(
                    f"sig-datahealth-stale-{sync.source_system}-{sync.dataset}"
                ),
                actor=actor,
                title=f"Data sync stale: {sync.dataset}",
                summary=(
                    f"The {sync.dataset} sync from {sync.source_system} is "
                    f"{rounded} hours stale; claims that depend on "
                    f"{sync.dataset} are blocked with a caveat until refreshed."
                ),
                why=(
                    f"Computed from sync status {sync.source_system}/{sync.dataset} "
                    f"for this school; last success watermark {sync.watermark} "
                    f"is {rounded}h old vs freshness limit {self._freshness}h."
                ),
                source_type="data_health_stale",
                source_id=(
                    f"sync_stale:{sync.source_system}:{sync.dataset}:{sync.watermark}"
                ),
                role_ids=("it_admin", "principal", "deputy"),
                urgent=False,
                impact=0.75,
                urgency=0.85,
                role_relevance=0.95,
                confidence=1.0,
                actionability=0.8,
                effort=0.25,
                noise_risk=0.1,
                evidence_refs=(
                    f"sync:{sync.source_system}:{sync.dataset}:{sync.watermark}",
                ),
                created_at=now,
                labels=(
                    "data_health",
                    "stale_sync",
                    "claims_blocked",
                    f"blocks:{sync.dataset}",
                    "caveat",
                ),
            )

        for idx, row in enumerate(
            sorted(
                _marker_rows(dataset, "sync_failures", actor=actor),
                key=lambda r: _row_ref(r, "failure_id", fallback=""),
            )
        ):
            failure_id = _row_ref(
                row,
                "failure_id",
                fallback=f"{row.get('source_system', 'sync')}:{row.get('dataset', 'data')}:{idx + 1}",
            )
            source_system = str(row.get("source_system") or "synthetic-sis")
            data_name = str(row.get("dataset") or "unspecified")
            error_code = str(row.get("error_code") or "SYNC_FAILED")
            yield self._base(
                signal_id=f"sig-datahealth-failure-{failure_id}",
                actor=actor,
                title=f"Data sync failed: {data_name}",
                summary=(
                    f"The {data_name} sync from {source_system} failed with code "
                    f"{error_code}; claims that depend on {data_name} are blocked "
                    "with a caveat until the sync succeeds."
                ),
                why=(
                    f"Read from sync failure record {failure_id} for this school; "
                    f"source={source_system}; dataset={data_name}."
                ),
                source_type="data_health_sync_failure",
                source_id=(
                    f"sync_failure:{source_system}:{data_name}:{failure_id}"
                ),
                role_ids=("it_admin", "principal", "deputy"),
                urgent=False,
                impact=0.8,
                urgency=0.9,
                role_relevance=0.95,
                confidence=1.0,
                actionability=0.85,
                effort=0.25,
                noise_risk=0.1,
                evidence_refs=(f"sync_failure:{failure_id}",),
                created_at=now,
                labels=(
                    "data_health",
                    "sync_failure",
                    "claims_blocked",
                    f"blocks:{data_name}",
                    "caveat",
                ),
            )

        for idx, row in enumerate(
            sorted(
                _marker_rows(dataset, "mapping_drift", actor=actor),
                key=lambda r: _row_ref(r, "drift_id", fallback=""),
            )
        ):
            drift_id = _row_ref(row, "drift_id", fallback=f"drift-{idx + 1}")
            data_name = str(row.get("dataset") or "unspecified")
            field_name = str(row.get("field") or "unknown-field")
            yield self._base(
                signal_id=f"sig-datahealth-mapping-drift-{drift_id}",
                actor=actor,
                title=f"Mapping drift detected: {data_name}",
                summary=(
                    f"Mapping drift was detected on field {field_name} in "
                    f"{data_name}; claims that depend on {data_name} are blocked "
                    "with a caveat until the mapping is reconciled."
                ),
                why=(
                    f"Read from mapping drift record {drift_id} for this school; "
                    f"dataset={data_name}; field={field_name}."
                ),
                source_type="data_health_mapping_drift",
                source_id=f"mapping_drift:{data_name}:{drift_id}",
                role_ids=("it_admin", "principal", "deputy"),
                urgent=False,
                impact=0.65,
                urgency=0.7,
                role_relevance=0.9,
                confidence=0.95,
                actionability=0.75,
                effort=0.3,
                noise_risk=0.1,
                evidence_refs=(f"mapping_drift:{drift_id}",),
                created_at=now,
                labels=(
                    "data_health",
                    "mapping_drift",
                    "claims_blocked",
                    f"blocks:{data_name}",
                    "caveat",
                ),
            )

        for idx, row in enumerate(
            sorted(
                _marker_rows(dataset, "missing_fields", actor=actor),
                key=lambda r: _row_ref(r, "issue_id", fallback=""),
            )
        ):
            issue_id = _row_ref(row, "issue_id", fallback=f"missing-{idx + 1}")
            data_name = str(row.get("dataset") or "unspecified")
            entity = str(row.get("entity") or "record")
            field_name = str(row.get("field") or "unknown-field")
            missing_count = _as_int(
                row.get("missing_count", row.get("count", 0)), 0
            )
            if missing_count <= 0:
                continue
            yield self._base(
                signal_id=f"sig-datahealth-missing-fields-{issue_id}",
                actor=actor,
                title=f"Missing fields detected: {data_name}",
                summary=(
                    f"{missing_count} {entity} record(s) are missing field "
                    f"{field_name} in {data_name}; claims that depend on "
                    f"{data_name} are blocked with a caveat until repaired."
                ),
                why=(
                    f"Read from missing-field record {issue_id} for this school; "
                    f"dataset={data_name}; entity={entity}; field={field_name}."
                ),
                source_type="data_health_missing_fields",
                source_id=f"missing_fields:{data_name}:{issue_id}",
                role_ids=("it_admin", "principal", "deputy"),
                urgent=False,
                impact=0.6,
                urgency=0.65,
                role_relevance=0.9,
                confidence=1.0,
                actionability=0.7,
                effort=0.3,
                noise_risk=0.1,
                evidence_refs=(f"missing_fields:{issue_id}",),
                created_at=now,
                labels=(
                    "data_health",
                    "missing_fields",
                    "claims_blocked",
                    f"blocks:{data_name}",
                    "caveat",
                ),
            )


def data_health_claim_caveat(
    signals: Iterable[SentinelSignal], *, dataset: str
) -> Optional[str]:
    """Return the caveat that blocks claims about ``dataset``, if any."""
    matching = sorted(
        {
            signal.source_id
            for signal in signals
            if signal.sentinel_id == "data_health"
            and f"blocks:{dataset}" in signal.labels
        }
    )
    if not matching:
        return None
    return (
        f"Claims that depend on {dataset} are blocked with a caveat because "
        f"Data Health reported an issue for {dataset} ({', '.join(matching)})."
    )


@dataclass(frozen=True)
class SentinelSpec:
    sentinel_id: str
    sentinel: Any
    owner_role: str
    sla_hours: int = 24
    follow_up_days: int = 7
    noise_budget_per_day: int = 20
    human_led: bool = False

    def __post_init__(self) -> None:
        if not self.sentinel_id.strip() or not self.owner_role.strip():
            raise ProactiveError("sentinel spec requires sentinel_id and owner_role")
        if self.sla_hours < 1:
            raise ProactiveError("sla_hours must be >= 1")
        if self.follow_up_days < 1:
            raise ProactiveError("follow_up_days must be >= 1")
        if self.noise_budget_per_day < 1:
            raise ProactiveError("noise_budget_per_day must be >= 1")
        if getattr(self.sentinel, "sentinel_id", None) != self.sentinel_id:
            raise ProactiveError(
                f"sentinel_id mismatch for {self.sentinel_id!r}"
            )


class SentinelRegistry:
    """Single registry for all ten proactive sentinels."""

    def __init__(self, specs: Iterable[SentinelSpec] = ()) -> None:
        self._specs: dict[str, SentinelSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: SentinelSpec) -> None:
        if spec.sentinel_id in self._specs:
            raise ProactiveError(f"duplicate sentinel registration: {spec.sentinel_id}")
        self._specs[spec.sentinel_id] = spec

    def __len__(self) -> int:
        return len(self._specs)

    def __iter__(self):
        return iter(self._specs.values())

    @property
    def sentinel_ids(self) -> tuple[str, ...]:
        return tuple(self._specs.keys())

    def spec(self, sentinel_id: str) -> SentinelSpec:
        try:
            return self._specs[sentinel_id]
        except KeyError as exc:
            raise ProactiveError(f"unknown sentinel: {sentinel_id!r}") from exc

    def sentinel(self, sentinel_id: str) -> Any:
        return self.spec(sentinel_id).sentinel

    def evaluate_all(
        self,
        dataset: Any,
        *,
        actor: ActorContext,
        calendar: Any,
        now: datetime,
    ) -> tuple[SentinelSignal, ...]:
        signals: list[SentinelSignal] = []
        for spec in self._specs.values():
            signals.extend(
                spec.sentinel.evaluate(
                    dataset, actor=actor, calendar=calendar, now=now
                )
            )
        signals.sort(key=lambda s: (s.signal_id, s.sentinel_id))
        return tuple(signals)


def build_default_registry() -> SentinelRegistry:
    """Registry with the five existing sentinels and the five P5.19 sentinels."""
    specs = (
        SentinelSpec(
            "attendance",
            AttendanceSentinel(),
            owner_role="attendance_officer",
            sla_hours=24,
            follow_up_days=7,
        ),
        SentinelSpec(
            "academic",
            AcademicSentinel(),
            owner_role="head_of_year",
            sla_hours=48,
            follow_up_days=14,
        ),
        SentinelSpec(
            "clinic",
            ClinicSentinel(),
            owner_role="nurse",
            sla_hours=12,
            follow_up_days=7,
        ),
        SentinelSpec(
            "admissions",
            AdmissionsSentinel(),
            owner_role="admissions",
            sla_hours=24,
            follow_up_days=7,
        ),
        SentinelSpec(
            "finance",
            FinanceSentinel(),
            owner_role="bursar",
            sla_hours=48,
            follow_up_days=14,
        ),
        SentinelSpec(
            "wellbeing_safeguarding",
            WellbeingSafeguardingSentinel(),
            owner_role="designated_safeguarding_lead",
            sla_hours=4,
            follow_up_days=7,
            human_led=True,
        ),
        SentinelSpec(
            "staffing",
            StaffingSentinel(),
            owner_role="deputy",
            sla_hours=12,
            follow_up_days=7,
        ),
        SentinelSpec(
            "timetable_ops",
            TimetableOpsSentinel(),
            owner_role="exams_officer",
            sla_hours=24,
            follow_up_days=7,
        ),
        SentinelSpec(
            "compliance",
            ComplianceSentinel(),
            owner_role="compliance_officer",
            sla_hours=72,
            follow_up_days=14,
        ),
        SentinelSpec(
            "data_health",
            DataHealthSentinel(),
            owner_role="it_admin",
            sla_hours=8,
            follow_up_days=7,
        ),
    )
    return SentinelRegistry(specs)


@dataclass(frozen=True)
class BacklogItem:
    backlog_id: str
    group_id: str
    school_id: str
    signal_id: str
    sentinel_id: str
    dedupe_key: str
    disposition: str
    reason: str
    enqueued_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "backlog_id": self.backlog_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "signal_id": self.signal_id,
            "sentinel_id": self.sentinel_id,
            "dedupe_key": self.dedupe_key,
            "disposition": self.disposition,
            "reason": self.reason,
            "enqueued_at": self.enqueued_at,
        }


@dataclass(frozen=True)
class Handoff:
    handoff_id: str
    case_id: str
    thread_id: str
    signal_id: str
    sentinel_id: str
    group_id: str
    school_id: str
    owner_role: str
    owner_actor_id: str
    sla_due_at: str
    follow_up_days: int
    human_led: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "handoff_id": self.handoff_id,
            "case_id": self.case_id,
            "thread_id": self.thread_id,
            "signal_id": self.signal_id,
            "sentinel_id": self.sentinel_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "owner_role": self.owner_role,
            "owner_actor_id": self.owner_actor_id,
            "sla_due_at": self.sla_due_at,
            "follow_up_days": self.follow_up_days,
            "human_led": self.human_led,
        }


@dataclass
class SentinelFeedbackTelemetry:
    sentinel_id: str
    accept: int = 0
    dismiss: int = 0
    snooze: int = 0
    correct: int = 0

    def record(self, action: str) -> None:
        if action == "accept":
            self.accept += 1
        elif action == "dismiss":
            self.dismiss += 1
        elif action == "snooze":
            self.snooze += 1
        elif action == "correct":
            self.correct += 1
        else:
            raise ProactiveError(f"unknown feedback action: {action!r}")

    def to_dict(self) -> dict[str, Any]:
        total = self.accept + self.dismiss + self.snooze + self.correct
        decided = self.accept + self.dismiss
        return {
            "sentinel_id": self.sentinel_id,
            "total": total,
            "accept": self.accept,
            "dismiss": self.dismiss,
            "snooze": self.snooze,
            "correct": self.correct,
            "acceptance_rate": round(self.accept / decided, 4) if decided else None,
        }


@dataclass(frozen=True)
class PipelineRun:
    group_id: str
    school_id: str
    actor_id: str
    generated_at: str
    triggers: tuple[TriggerEvent, ...]
    signals: tuple[SentinelSignal, ...]
    ranked: tuple[RankedSignal, ...]
    deliveries: tuple[DeliveryRecord, ...]
    today: TodayView
    cases: tuple[CaseRecord, ...]
    tasks: tuple[TodayTask, ...]
    handoffs: tuple[Handoff, ...]
    backlog: tuple[BacklogItem, ...]
    duplicates: int
    suppressed: int
    today_signals: tuple[TodaySignal, ...] = ()


class ProactivePipeline:
    """Unified ten-sentinel pipeline.

    Flow: rhythm triggers -> read-only sentinel evaluation -> dedupe/noise
    budget -> priority scoring -> push policy (budget, quiet hours, family
    anti-fatigue, throttling) -> Today cards -> case loop handoff with owner,
    SLA and follow-up.  Suppressed signals are queued in the backlog ledger;
    nothing is silently dropped and no approval/outbound action is executed.
    """

    def __init__(
        self,
        *,
        dataset: Any,
        calendar: Any,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        policy: Optional[PushPolicy] = None,
        registry: Optional[SentinelRegistry] = None,
        approvals: Any = None,
        dispatcher: Any = None,
        priority: Optional[PriorityEngine] = None,
        trigger_framework: Optional[TriggerFramework] = None,
        noise_budgets: Optional[Mapping[str, int]] = None,
        tenant_scoped_signals: bool = False,
    ) -> None:
        self._dataset = dataset
        self._tenant_scoped_signals = tenant_scoped_signals
        self._calendar = calendar
        self._audit = audit
        self._clock = clock
        self._policy = policy or PushPolicy()
        self._registry = registry or build_default_registry()
        self._approvals = approvals
        self._priority = priority or PriorityEngine()
        self._push = SignalPushService(
            audit=audit,
            calendar=calendar,
            clock=clock,
            policy=self._policy,
        )
        self._cases = CaseLoopService(
            audit=audit,
            clock=clock,
            approvals=approvals,
            dispatcher=dispatcher,
        )
        self._triggers = trigger_framework or TriggerFramework(
            calendar=calendar, audit=audit, clock=clock
        )
        self._noise_overrides = dict(noise_budgets or {})
        self._seen: dict[tuple[str, str, str], str] = {}
        self._backlog: list[BacklogItem] = []
        self._backlog_counter = 0
        self._handoffs: list[Handoff] = []
        self._tasks: list[TodayTask] = []
        self._signal_sentinel: dict[tuple[str, str, str], str] = {}
        self._seen_signal_sensitive: dict[str, tuple[str, str]] = {}
        self._telemetry: dict[tuple[str, str, str], SentinelFeedbackTelemetry] = {}
        self._sentinel_day_counts: dict[tuple[str, str, str], int] = {}

    @property
    def registry(self) -> SentinelRegistry:
        return self._registry

    @property
    def case_service(self) -> CaseLoopService:
        return self._cases

    @property
    def push_service(self) -> SignalPushService:
        return self._push

    @property
    def trigger_framework(self) -> TriggerFramework:
        return self._triggers

    def restore_signals(
        self, entries: Iterable[tuple[str, SentinelSignal]]
    ) -> None:
        """Restore dedupe, signal ownership and daily noise counters."""
        day_counts: dict[tuple[str, str, str], int] = {}
        for dedupe_key, signal in entries:
            if not isinstance(signal, SentinelSignal):
                raise ProactiveError("signal restore requires SentinelSignal values")
            if not isinstance(dedupe_key, str) or not dedupe_key.strip():
                raise ProactiveError("restored signal needs a dedupe key")
            if signal.group_id != self._calendar.group_id or signal.school_id != self._calendar.school_id:
                raise ProactiveError("restored signal belongs to another tenant")
            scope = (signal.group_id, signal.school_id, dedupe_key)
            self._seen.setdefault(scope, signal.signal_id)
            self._signal_sentinel.setdefault(
                (signal.group_id, signal.school_id, signal.signal_id),
                signal.sentinel_id,
            )
            try:
                created = datetime.fromisoformat(signal.created_at)
            except (TypeError, ValueError) as exc:
                raise ProactiveError("restored signal created_at is invalid") from exc
            if created.tzinfo is None:
                raise ProactiveError("restored signal created_at must be timezone-aware")
            local_date = self._calendar.local_date(created).isoformat()
            budget_key = (signal.school_id, signal.sentinel_id, local_date)
            day_counts[budget_key] = day_counts.get(budget_key, 0) + 1
        for budget_key, count in day_counts.items():
            self._sentinel_day_counts[budget_key] = max(
                self._sentinel_day_counts.get(budget_key, 0), count
            )

    def restore_cases(self, records: Sequence[CaseRecord]) -> None:
        for record in records:
            if not isinstance(record, CaseRecord):
                raise ProactiveError("case restore requires CaseRecord values")
            if (
                record.group_id != self._calendar.group_id
                or record.school_id != self._calendar.school_id
            ):
                raise ProactiveError("restored case belongs to another tenant")
        self._cases.restore(records)

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ProactiveError("pipeline now must be timezone-aware")
        return ts

    def _noise_budget(self, sentinel_id: str) -> int:
        if sentinel_id in self._noise_overrides:
            value = self._noise_overrides[sentinel_id]
            if value < 0:
                raise ProactiveError("noise budget must be >= 0")
            return value
        return self._registry.spec(sentinel_id).noise_budget_per_day

    def _queue_backlog(
        self,
        *,
        signal: SentinelSignal,
        dedupe_key: str,
        disposition: str,
        reason: str,
        ts: datetime,
    ) -> BacklogItem:
        self._backlog_counter += 1
        item = BacklogItem(
            backlog_id=f"bkl_{self._backlog_counter:06d}",
            group_id=signal.group_id,
            school_id=signal.school_id,
            signal_id=signal.signal_id,
            sentinel_id=signal.sentinel_id,
            dedupe_key=dedupe_key,
            disposition=disposition,
            reason=reason,
            enqueued_at=ts.isoformat(),
        )
        self._backlog.append(item)
        self._audit.append(
            group_id=signal.group_id,
            school_id=signal.school_id,
            actor_id="system:proactive-pipeline",
            event_type="proactive.signal.queued",
            subject_id=signal.signal_id,
            payload={
                "sentinel_id": signal.sentinel_id,
                "dedupe_key": dedupe_key,
                "disposition": disposition,
                "reason": reason,
            },
            occurred_at=ts,
        )
        return item

    def _resolve_owner_actor(self, actor: ActorContext, owner_role: str) -> str:
        staff = sorted(
            (
                member
                for member in self._dataset.staff
                if member.group_id == actor.group_id
                and member.school_id == actor.school_id
                and owner_role in member.role_ids
            ),
            key=lambda member: member.staff_id,
        )
        if staff:
            return staff[0].staff_id
        return f"role:{owner_role}"

    def _to_today_signal(
        self, ranked: RankedSignal, *, now: datetime
    ) -> TodaySignal:
        signal = ranked.signal
        return TodaySignal(
            signal_id=signal.signal_id,
            group_id=signal.group_id,
            school_id=signal.school_id,
            role_ids=signal.role_ids,
            section_id=signal.section_id,
            bucket=ranked.bucket,
            title=signal.title,
            summary=signal.summary,
            why_seeing_this=signal.why_seeing_this,
            source_type=signal.source_type,
            source_id=signal.source_id,
            priority_score=ranked.score,
            created_at=signal.created_at or now.isoformat(),
        )

    def run(
        self,
        actor: ActorContext,
        *,
        now: Optional[datetime] = None,
    ) -> PipelineRun:
        ts = self._now(now)
        ensure_tenant(
            actor,
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
        )
        if getattr(self._dataset, "group_id", None) != actor.group_id:
            raise TenantViolation("dataset group does not match pipeline actor")
        if actor.school_id not in self._dataset.school_ids():
            raise TenantViolation("actor school is not in pipeline dataset")

        triggers = self._triggers.due_triggers(ts)
        raw_signals = self._registry.evaluate_all(
            self._dataset, actor=actor, calendar=self._calendar, now=ts
        )

        local_date = self._calendar.local_date(ts).isoformat()
        unique_signals: list[SentinelSignal] = []
        ranked_signals: list[RankedSignal] = []
        deliveries: list[DeliveryRecord] = []
        today_signals: list[TodaySignal] = []
        cases: list[CaseRecord] = []
        tasks: list[TodayTask] = []
        handoffs: list[Handoff] = []
        run_backlog: list[BacklogItem] = []
        duplicates = 0
        suppressed = 0

        tenant_key = sha256(json.dumps([actor.group_id, actor.school_id]).encode()).hexdigest()[:24]
        for signal in raw_signals:
            ensure_tenant(
                actor, group_id=signal.group_id, school_id=signal.school_id
            )
            if self._tenant_scoped_signals:
                signal = replace(signal, signal_id=f"{signal.signal_id}:{tenant_key}")
            dedupe_key = (
                f"{signal.sentinel_id}:{signal.source_type}:{signal.source_id}"
            )
            scope = (signal.group_id, signal.school_id, dedupe_key)
            if scope in self._seen:
                duplicates += 1
                item = self._queue_backlog(
                    signal=signal,
                    dedupe_key=dedupe_key,
                    disposition="duplicate_suppressed",
                    reason=(
                        f"duplicate of previously emitted signal "
                        f"{self._seen[scope]}"
                    ),
                    ts=ts,
                )
                run_backlog.append(item)
                self._audit.append(
                    group_id=signal.group_id,
                    school_id=signal.school_id,
                    actor_id=actor.actor_id,
                    event_type="proactive.signal.deduped",
                    subject_id=signal.signal_id,
                    payload={
                        "sentinel_id": signal.sentinel_id,
                        "dedupe_key": dedupe_key,
                        "original_signal_id": self._seen[scope],
                    },
                    occurred_at=ts,
                )
                continue
            self._seen[scope] = signal.signal_id
            self._signal_sentinel[
                (signal.group_id, signal.school_id, signal.signal_id)
            ] = signal.sentinel_id
            unique_signals.append(signal)

            budget = self._noise_budget(signal.sentinel_id)
            budget_key = (signal.school_id, signal.sentinel_id, local_date)
            used = self._sentinel_day_counts.get(budget_key, 0)
            if used >= budget:
                suppressed += 1
                item = self._queue_backlog(
                    signal=signal,
                    dedupe_key=dedupe_key,
                    disposition="noise_budget_suppressed",
                    reason=(
                        f"sentinel noise budget {budget}/day reached for "
                        f"{signal.sentinel_id}"
                    ),
                    ts=ts,
                )
                run_backlog.append(item)
                continue
            self._sentinel_day_counts[budget_key] = used + 1

            ranked = self._priority.rank(signal)
            ranked_signals.append(ranked)
            delivery = self._push.submit(actor, ranked, now=ts)
            deliveries.append(delivery)

            if delivery.disposition != "pushed":
                item = self._queue_backlog(
                    signal=signal,
                    dedupe_key=dedupe_key,
                    disposition=delivery.disposition,
                    reason=delivery.reason,
                    ts=ts,
                )
                run_backlog.append(item)
            if delivery.disposition in (
                "held_quiet_hours",
                "digest_bundled",
                "family_anti_fatigue",
                "snoozed",
                "throttled_sentinel",
                "pushed_with_partial_digest",
            ):
                suppressed += 1 if delivery.disposition != "pushed_with_partial_digest" else 0

            if delivery.disposition == "throttled_sentinel":
                # Shadow-only while below precision/recall threshold.
                continue

            today_signals.append(self._to_today_signal(ranked, now=ts))
            spec = self._registry.spec(signal.sentinel_id)
            owner_actor_id = self._resolve_owner_actor(actor, spec.owner_role)
            sla_due_at = ts + timedelta(hours=spec.sla_hours)
            case = self._cases.open_case(
                actor,
                signal,
                owner_role=spec.owner_role,
                owner_actor_id=owner_actor_id,
                sla_due_at=sla_due_at,
                now=ts,
            )
            cases.append(case)
            due_date = self._calendar.local_date(sla_due_at).isoformat()
            task = TodayTask(
                task_id=f"task-{case.case_id}",
                group_id=signal.group_id,
                school_id=signal.school_id,
                title=signal.title,
                owner_role=spec.owner_role,
                owner_actor_id=owner_actor_id,
                status="OPEN",
                due_date=due_date,
                source_type=signal.source_type,
                source_id=signal.source_id,
                section_id=signal.section_id,
                evidence_ids=signal.evidence_refs,
                created_at=ts.isoformat(),
            )
            tasks.append(task)
            self._tasks.append(task)
            handoff = Handoff(
                handoff_id=f"handoff-{case.case_id}",
                case_id=case.case_id,
                thread_id=case.thread_id,
                signal_id=signal.signal_id,
                sentinel_id=signal.sentinel_id,
                group_id=signal.group_id,
                school_id=signal.school_id,
                owner_role=spec.owner_role,
                owner_actor_id=owner_actor_id,
                sla_due_at=case.sla_due_at,
                follow_up_days=spec.follow_up_days,
                human_led=spec.human_led,
            )
            handoffs.append(handoff)
            self._handoffs.append(handoff)
            self._audit.append(
                group_id=signal.group_id,
                school_id=signal.school_id,
                actor_id=actor.actor_id,
                event_type="proactive.handoff.created",
                subject_id=handoff.handoff_id,
                payload={
                    "signal_id": signal.signal_id,
                    "case_id": case.case_id,
                    "owner_role": spec.owner_role,
                    "owner_actor_id": owner_actor_id,
                    "sla_due_at": case.sla_due_at,
                    "follow_up_days": spec.follow_up_days,
                    "human_led": spec.human_led,
                },
                occurred_at=ts,
            )

        ranked_signals.sort(key=lambda item: (-item.score, item.signal.signal_id))
        today_service = TodayService(
            signals=tuple(today_signals),
            approvals=self._approvals,
            tasks=tuple(tasks),
            clock=self._clock,
            rhythm=self._calendar.to_school_rhythm(),
        )
        today_view = today_service.build(actor, now=ts)
        return PipelineRun(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            generated_at=ts.isoformat(),
            triggers=tuple(triggers),
            signals=tuple(unique_signals),
            ranked=tuple(ranked_signals),
            deliveries=tuple(deliveries),
            today=today_view,
            cases=tuple(cases),
            tasks=tuple(tasks),
            handoffs=tuple(handoffs),
            backlog=tuple(run_backlog),
            duplicates=duplicates,
            suppressed=suppressed,
            today_signals=tuple(today_signals),
        )

    def feedback(
        self,
        actor: ActorContext,
        signal_id: str,
        action: str,
        *,
        note: str = "",
        snooze_hours: int = 24,
        now: Optional[datetime] = None,
    ) -> Any:
        ts = self._now(now)
        ensure_tenant(
            actor,
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
        )
        key = (actor.group_id, actor.school_id, signal_id)
        if key not in self._signal_sentinel:
            for group_id, school_id, existing_id in self._signal_sentinel:
                if existing_id != signal_id:
                    continue
                if group_id != actor.group_id or school_id != actor.school_id:
                    self._audit.append(
                        group_id=actor.group_id,
                        school_id=actor.school_id,
                        actor_id=actor.actor_id,
                        event_type="tenant.cross_denied",
                        subject_id=signal_id,
                        payload={"why": "pipeline feedback cross-tenant attempt"},
                        occurred_at=ts,
                    )
                    raise TenantViolation("cross-tenant feedback denied")
            raise ProactiveError(f"unknown signal: {signal_id}")
        record = self._push.feedback(
            actor,
            signal_id,
            action,
            note=note,
            snooze_hours=snooze_hours,
            now=ts,
        )
        sentinel_id = self._signal_sentinel[key]
        telemetry_key = (actor.group_id, actor.school_id, sentinel_id)
        telemetry = self._telemetry.get(telemetry_key)
        if telemetry is None:
            telemetry = SentinelFeedbackTelemetry(sentinel_id=sentinel_id)
            self._telemetry[telemetry_key] = telemetry
        telemetry.record(record.action)
        return record

    def evaluate_golden(
        self,
        sentinel_id: str,
        *,
        predicted: Sequence[str],
        labelled: Sequence[str],
    ) -> Any:
        self._registry.spec(sentinel_id)
        return self._push.evaluate_sentinel(
            sentinel_id, predicted=predicted, labelled=labelled
        )

    def queued_signals(self, actor: ActorContext) -> tuple[BacklogItem, ...]:
        ensure_tenant(
            actor,
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
        )
        return tuple(
            item
            for item in self._backlog
            if item.group_id == actor.group_id
            and item.school_id == actor.school_id
        )

    def list_cases(self, actor: ActorContext) -> tuple[CaseRecord, ...]:
        return self._cases.list_cases(actor)

    def sweep_sla(self, *, now: Optional[datetime] = None) -> tuple[CaseRecord, ...]:
        return self._cases.sweep_sla(now=self._now(now))

    def report(self, actor: ActorContext) -> dict[str, Any]:
        ensure_tenant(
            actor,
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
        )
        push_report = self._push.report()
        feedback = {
            sentinel_id: telemetry.to_dict()
            for (group_id, school_id, sentinel_id), telemetry in sorted(
                self._telemetry.items()
            )
            if group_id == actor.group_id and school_id == actor.school_id
        }
        handoffs = [
            handoff.to_dict()
            for handoff in self._handoffs
            if handoff.group_id == actor.group_id
            and handoff.school_id == actor.school_id
        ]
        backlog = [
            item.to_dict()
            for item in self._backlog
            if item.group_id == actor.group_id
            and item.school_id == actor.school_id
        ]
        return {
            "push": push_report,
            "sentinel_metrics": push_report.get("sentinel_metrics", {}),
            "feedback_telemetry": feedback,
            "handoffs": handoffs,
            "backlog": backlog,
            "cases": [
                record.to_dict() for record in self._cases.list_cases(actor)
            ],
        }
