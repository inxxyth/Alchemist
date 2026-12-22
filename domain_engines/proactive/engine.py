"""P2.1 proactive engine: rhythm config, triggers, sentinels, priority, push and case loop.

Everything here is deterministic and read-only over CSDM projections.  Sentinels
only emit Signals; no sentinel writes, approves or sends anything.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alan_platform.tenancy import ActorContext, TenantViolation, ensure_tenant
from domain_engines.proactive.rhythm import SchoolRhythm


class ProactiveError(ValueError):
    """Invalid proactive configuration, signal or transition."""


class CaseTransitionError(ProactiveError):
    """Closed-loop case transition is not allowed or lacks proof."""


RHYTHM_KINDS = (
    "term",
    "exam",
    "report_cycle",
    "parent_evening",
    "fee_deadline",
    "re_enrollment",
    "admissions_cycle",
    "inspection",
    "ramadan_short_day",
    "holiday",
    "policy_review",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_iso(value: date | datetime | str, field: str) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ProactiveError(f"invalid {field}: {value!r}") from exc
    raise ProactiveError(f"{field} must be a date or ISO date string")


@dataclass(frozen=True)
class RhythmWindow:
    kind: str
    label: str
    start_date: str
    end_date: Optional[str] = None
    metadata: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.kind not in RHYTHM_KINDS:
            raise ProactiveError(f"unknown rhythm window kind: {self.kind!r}")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ProactiveError("rhythm window label is required")
        start = _as_iso(self.start_date, "start_date")
        end = _as_iso(self.end_date, "end_date") if self.end_date is not None else start
        if end < start:
            raise ProactiveError("rhythm window end_date must not precede start_date")
        object.__setattr__(self, "start_date", start)
        object.__setattr__(self, "end_date", end)
        if self.metadata is None:
            object.__setattr__(self, "metadata", {})

    def contains(self, day: str) -> bool:
        return self.start_date <= day <= (self.end_date or self.start_date)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class SchoolCalendarConfig:
    group_id: str
    school_id: str
    timezone: str = "Asia/Dubai"
    academic_year: str = ""
    school_days: tuple[int, ...] = (0, 1, 2, 3, 4)
    holidays: frozenset[str] = frozenset()
    short_days: frozenset[str] = frozenset()
    windows: tuple[RhythmWindow, ...] = ()

    def __post_init__(self) -> None:
        if not self.group_id.strip() or not self.school_id.strip():
            raise ProactiveError("group_id and school_id are required")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ProactiveError(f"unknown timezone: {self.timezone!r}") from exc
        if isinstance(self.school_days, (str, bytes)) or not self.school_days:
            raise ProactiveError("school_days must be a non-empty sequence")
        days: list[int] = []
        for value in self.school_days:
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 6:
                raise ProactiveError("school_days values must be 0-6 (Monday=0)")
            if value in days:
                raise ProactiveError("school_days must not contain duplicates")
            days.append(value)
        object.__setattr__(self, "school_days", tuple(sorted(days)))
        if isinstance(self.holidays, (str, bytes)):
            raise ProactiveError("holidays must be a collection of ISO dates")
        object.__setattr__(
            self, "holidays", frozenset(_as_iso(v, "holiday") for v in self.holidays)
        )
        if isinstance(self.short_days, (str, bytes)):
            raise ProactiveError("short_days must be a collection of ISO dates")
        object.__setattr__(
            self, "short_days", frozenset(_as_iso(v, "short_day") for v in self.short_days)
        )
        if not isinstance(self.windows, tuple):
            object.__setattr__(self, "windows", tuple(self.windows))
        for window in self.windows:
            if not isinstance(window, RhythmWindow):
                raise ProactiveError("windows must contain RhythmWindow entries")

    def local_date(self, timestamp: datetime) -> date:
        if timestamp.tzinfo is None:
            raise ProactiveError("timestamp must be timezone-aware")
        return timestamp.astimezone(ZoneInfo(self.timezone)).date()

    def _as_date(self, value: date | datetime | str) -> date:
        if isinstance(value, datetime):
            return self.local_date(value)
        if isinstance(value, date):
            return value
        return date.fromisoformat(_as_iso(value, "date"))

    def _term_windows(self) -> tuple[RhythmWindow, ...]:
        return tuple(w for w in self.windows if w.kind == "term")

    def is_school_day(self, value: date | datetime | str) -> bool:
        day = self._as_date(value)
        if day.weekday() not in self.school_days:
            return False
        if day.isoformat() in self.holidays:
            return False
        terms = self._term_windows()
        if terms and not any(w.contains(day.isoformat()) for w in terms):
            return False
        return True

    def is_short_day(self, value: date | datetime | str) -> bool:
        day = self._as_date(value).isoformat()
        if day in self.short_days:
            return True
        return any(
            w.kind == "ramadan_short_day" and w.contains(day) for w in self.windows
        )

    def active_windows(
        self, value: date | datetime | str, *, kind: Optional[str] = None
    ) -> tuple[RhythmWindow, ...]:
        day = self._as_date(value).isoformat()
        out = [
            w
            for w in self.windows
            if w.contains(day) and (kind is None or w.kind == kind)
        ]
        return tuple(sorted(out, key=lambda w: (w.start_date, w.end_date or "", w.kind, w.label)))

    def windows_starting_on(
        self, value: date | datetime | str
    ) -> tuple[RhythmWindow, ...]:
        day = self._as_date(value).isoformat()
        out = [w for w in self.windows if w.start_date == day]
        return tuple(sorted(out, key=lambda w: (w.kind, w.label)))

    def upcoming_windows(
        self, start: date | datetime | str, *, days: int = 14
    ) -> tuple[RhythmWindow, ...]:
        if days < 0:
            raise ProactiveError("days must be non-negative")
        first = self._as_date(start)
        last = (first + timedelta(days=days)).isoformat()
        first_iso = first.isoformat()
        out = [
            w
            for w in self.windows
            if (w.end_date or w.start_date) >= first_iso and w.start_date <= last
        ]
        return tuple(sorted(out, key=lambda w: (w.start_date, w.end_date or "", w.kind, w.label)))

    def to_school_rhythm(self) -> SchoolRhythm:
        terms = self._term_windows()
        term_start = min((date.fromisoformat(w.start_date) for w in terms), default=None)
        term_end = max(
            (date.fromisoformat(w.end_date or w.start_date) for w in terms), default=None
        )
        return SchoolRhythm(
            group_id=self.group_id,
            school_id=self.school_id,
            timezone=self.timezone,
            school_days=self.school_days,
            term_start=term_start,
            term_end=term_end,
            holidays=self.holidays,
        )


@dataclass(frozen=True)
class TriggerEvent:
    trigger_id: str
    group_id: str
    school_id: str
    event_type: str
    kind: str
    dedupe_key: str
    occurred_at: str
    payload: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "event_type": self.event_type,
            "kind": self.kind,
            "dedupe_key": self.dedupe_key,
            "occurred_at": self.occurred_at,
            "payload": dict(self.payload),
        }


class TriggerFramework:
    """Schedule and event trigger framework with tenant-safe dedupe."""

    def __init__(
        self,
        *,
        calendar: SchoolCalendarConfig,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._calendar = calendar
        self._audit = audit
        self._clock = clock
        self._seen: dict[tuple[str, str, str], TriggerEvent] = {}
        self._counter = 0

    def _emit(
        self,
        *,
        event_type: str,
        kind: str,
        dedupe_key: str,
        occurred_at: datetime,
        payload: Mapping[str, Any],
        actor_id: str = "system:proactive-trigger",
    ) -> TriggerEvent:
        if occurred_at.tzinfo is None:
            raise ProactiveError("trigger occurred_at must be timezone-aware")
        scope = (self._calendar.group_id, self._calendar.school_id, dedupe_key)
        if scope in self._seen:
            return self._seen[scope]
        self._counter += 1
        event = TriggerEvent(
            trigger_id=f"trg_{self._counter:06d}",
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
            event_type=event_type,
            kind=kind,
            dedupe_key=dedupe_key,
            occurred_at=occurred_at.isoformat(),
            payload=dict(payload),
        )
        self._seen[scope] = event
        self._audit.append(
            group_id=self._calendar.group_id,
            school_id=self._calendar.school_id,
            actor_id=actor_id,
            event_type="proactive.trigger.fired",
            subject_id=event.trigger_id,
            payload={
                "event_type": event_type,
                "kind": kind,
                "dedupe_key": dedupe_key,
                "payload": dict(payload),
            },
            occurred_at=occurred_at,
        )
        return event

    def due_triggers(self, now: Optional[datetime] = None) -> tuple[TriggerEvent, ...]:
        ts = now if now is not None else self._clock()
        local_day = self._calendar.local_date(ts)
        events: list[TriggerEvent] = []
        for window in self._calendar.windows_starting_on(local_day):
            key = f"schedule:{window.kind}:{window.start_date}:{window.label}"
            scope = (self._calendar.group_id, self._calendar.school_id, key)
            if scope in self._seen:
                continue
            events.append(
                self._emit(
                    event_type="schedule",
                    kind=window.kind,
                    dedupe_key=key,
                    occurred_at=ts,
                    payload={
                        "label": window.label,
                        "start_date": window.start_date,
                        "end_date": window.end_date or window.start_date,
                        **dict(window.metadata),
                    },
                )
            )
        return tuple(events)

    def emit_event(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        dedupe_key: str,
        occurred_at: Optional[datetime] = None,
        actor_id: str = "system:proactive-trigger",
    ) -> TriggerEvent:
        if not event_type.strip() or not dedupe_key.strip():
            raise ProactiveError("event_type and dedupe_key are required")
        ts = occurred_at if occurred_at is not None else self._clock()
        return self._emit(
            event_type=event_type,
            kind=event_type,
            dedupe_key=dedupe_key,
            occurred_at=ts,
            payload=payload,
            actor_id=actor_id,
        )


@dataclass(frozen=True)
class SentinelSignal:
    signal_id: str
    sentinel_id: str
    group_id: str
    school_id: str
    role_ids: tuple[str, ...]
    title: str
    summary: str
    why_seeing_this: str
    source_type: str
    source_id: str
    impact: float
    urgency: float
    role_relevance: float
    confidence: float
    actionability: float
    effort: float
    noise_risk: float
    created_at: str
    section_id: Optional[str] = None
    family_id: Optional[str] = None
    urgent: bool = False
    evidence_refs: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in (
            "signal_id",
            "sentinel_id",
            "group_id",
            "school_id",
            "title",
            "summary",
            "why_seeing_this",
            "source_type",
            "source_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ProactiveError(f"signal {name} is required")
        if not self.role_ids:
            raise ProactiveError("signal must target at least one role")
        for name in ("impact", "urgency", "role_relevance", "confidence", "actionability"):
            value = float(getattr(self, name))
            if not 0.0 <= value <= 1.0:
                raise ProactiveError(f"signal {name} must be between 0 and 1")
        for name in ("effort", "noise_risk"):
            value = float(getattr(self, name))
            if not 0.0 < value <= 1.0:
                raise ProactiveError(f"signal {name} must be >0 and <=1")
        if isinstance(self.role_ids, (str, bytes)):
            raise ProactiveError("role_ids must be a sequence")
        object.__setattr__(self, "role_ids", tuple(self.role_ids))

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "sentinel_id": self.sentinel_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "role_ids": list(self.role_ids),
            "section_id": self.section_id,
            "family_id": self.family_id,
            "title": self.title,
            "summary": self.summary,
            "why_seeing_this": self.why_seeing_this,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "impact": self.impact,
            "urgency": self.urgency,
            "role_relevance": self.role_relevance,
            "confidence": self.confidence,
            "actionability": self.actionability,
            "effort": self.effort,
            "noise_risk": self.noise_risk,
            "urgent": self.urgent,
            "evidence_refs": list(self.evidence_refs),
            "labels": list(self.labels),
            "created_at": self.created_at,
        }


def _validate_sentinel_tenant(
    dataset: Any,
    *,
    actor: ActorContext,
    calendar: SchoolCalendarConfig,
) -> None:
    ensure_tenant(actor, group_id=calendar.group_id, school_id=calendar.school_id)
    if getattr(dataset, "group_id", None) != actor.group_id:
        raise TenantViolation("dataset group does not match sentinel actor")
    if actor.school_id not in dataset.school_ids():
        raise TenantViolation("actor school is not in sentinel dataset")


class _BaseSentinel:
    sentinel_id = "base"

    def evaluate(
        self,
        dataset: Any,
        *,
        actor: ActorContext,
        calendar: SchoolCalendarConfig,
        now: datetime,
    ) -> tuple[SentinelSignal, ...]:
        if now.tzinfo is None:
            raise ProactiveError("sentinel now must be timezone-aware")
        _validate_sentinel_tenant(dataset, actor=actor, calendar=calendar)
        signals = list(self._emit(dataset, actor=actor, calendar=calendar, now=now))
        signals.sort(key=lambda s: s.signal_id)
        return tuple(signals)

    def _emit(
        self,
        dataset: Any,
        *,
        actor: ActorContext,
        calendar: SchoolCalendarConfig,
        now: datetime,
    ) -> Iterable[SentinelSignal]:
        raise NotImplementedError

    def _base(
        self,
        *,
        signal_id: str,
        actor: ActorContext,
        title: str,
        summary: str,
        why: str,
        source_type: str,
        source_id: str,
        role_ids: Sequence[str],
        created_at: datetime,
        **kwargs: Any,
    ) -> SentinelSignal:
        return SentinelSignal(
            signal_id=signal_id,
            sentinel_id=self.sentinel_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            role_ids=tuple(role_ids),
            title=title,
            summary=summary,
            why_seeing_this=why,
            source_type=source_type,
            source_id=source_id,
            created_at=created_at.isoformat(),
            **kwargs,
        )


class AttendanceSentinel(_BaseSentinel):
    sentinel_id = "attendance"

    def __init__(self, *, threshold: int = 3, urgent_threshold: int = 10) -> None:
        if threshold < 1:
            raise ProactiveError("attendance threshold must be >= 1")
        self._threshold = threshold
        self._urgent_threshold = urgent_threshold

    def _emit(self, dataset, *, actor, calendar, now):
        absences: dict[str, set[str]] = {}
        for event in sorted(dataset.attendance_events, key=lambda e: e.event_id):
            if (
                event.group_id != actor.group_id
                or event.school_id != actor.school_id
                or event.code != "A"
            ):
                continue
            absences.setdefault(event.student_id, set()).add(event.session_date)
        students = {
            s.student_id: s
            for s in dataset.students
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.active
        }
        sections = {
            s.section_id: s.label
            for s in dataset.sections
            if s.group_id == actor.group_id and s.school_id == actor.school_id
        }
        for student_id in sorted(absences):
            days = len(absences[student_id])
            if days < self._threshold or student_id not in students:
                continue
            student = students[student_id]
            label = sections.get(student.section_id, student.section_id)
            urgent = days >= self._urgent_threshold
            yield self._base(
                signal_id=f"sig-attendance-ladder-{student_id}",
                actor=actor,
                title=f"Attendance ladder check for student in {label}",
                summary=f"{days} distinct unexcused absence days recorded in the term.",
                why=(
                    f"Computed from {days} distinct absence dates for student "
                    f"{student_id} in section {label}; ladder threshold is "
                    f"{self._threshold} days."
                ),
                source_type="attendance_ladder",
                source_id=f"{student_id}:{label}",
                role_ids=("attendance_officer", "head_of_year", "principal"),
                section_id=student.section_id,
                family_id=student.family_id,
                urgent=urgent,
                impact=min(1.0, days / 10.0),
                urgency=min(1.0, days / 6.0),
                role_relevance=0.95,
                confidence=1.0,
                actionability=0.8,
                effort=0.3,
                noise_risk=0.15,
                evidence_refs=(f"attendance:{student_id}:{days}",),
                created_at=now,
                labels=("attendance_ladder",),
            )


class AcademicSentinel(_BaseSentinel):
    sentinel_id = "academic"

    def __init__(self, *, drop_threshold: float = 10.0, small_cell_threshold: int = 5) -> None:
        if drop_threshold <= 0:
            raise ProactiveError("drop_threshold must be > 0")
        self._drop = drop_threshold
        self._small_cell = small_cell_threshold

    def _emit(self, dataset, *, actor, calendar, now):
        published = {
            a.assessment_id: a
            for a in dataset.assessments
            if a.group_id == actor.group_id
            and a.school_id == actor.school_id
            and a.published
        }
        assessment_order = {
            a.assessment_id: idx
            for idx, a in enumerate(
                sorted(
                    (a for a in dataset.assessments if a.group_id == actor.group_id and a.school_id == actor.school_id),
                    key=lambda a: a.assessment_id,
                )
            )
        }
        students = {
            s.student_id: s
            for s in dataset.students
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.active
        }
        by_key: dict[tuple[str, str, str], dict[str, list[float]]] = {}
        for grade in dataset.grades:
            if grade.group_id != actor.group_id or grade.school_id != actor.school_id:
                continue
            assessment = published.get(grade.assessment_id)
            student = students.get(grade.student_id)
            if assessment is None or student is None:
                continue
            if grade.score is None or grade.max_score <= 0:
                continue
            pct = 100.0 * float(grade.score) / float(grade.max_score)
            by_key.setdefault(
                (assessment.grade, assessment.subject, student.section_id), {}
            ).setdefault(assessment.assessment_id, []).append(pct)
        sections = {
            s.section_id: s
            for s in dataset.sections
            if s.group_id == actor.group_id and s.school_id == actor.school_id
        }
        for key in sorted(by_key):
            grade_label, subject, section_id = key
            per_assessment = by_key[key]
            ordered = sorted(
                per_assessment,
                key=lambda aid: (assessment_order.get(aid, 0), aid),
            )
            if len(ordered) < 2:
                continue
            prev_id, latest_id = ordered[-2], ordered[-1]
            prev_scores = per_assessment[prev_id]
            latest_scores = per_assessment[latest_id]
            if len(latest_scores) < self._small_cell or len(prev_scores) < self._small_cell:
                continue
            prev_avg = sum(prev_scores) / len(prev_scores)
            latest_avg = sum(latest_scores) / len(latest_scores)
            drop = round(prev_avg - latest_avg, 2)
            if drop < self._drop:
                continue
            section = sections.get(section_id)
            label = section.label if section is not None else section_id
            yield self._base(
                signal_id=f"sig-academic-drop-{grade_label}-{subject}-{section_id}",
                actor=actor,
                title=f"Published score drop in {label} {subject}",
                summary=(
                    f"Section average fell by {drop} percentage points between "
                    f"two published assessments ({len(latest_scores)} students)."
                ),
                why=(
                    f"Computed from {len(latest_scores)} published scores in "
                    f"{label} {subject}; previous average {round(prev_avg, 2)} and "
                    f"latest average {round(latest_avg, 2)}; threshold {self._drop} points."
                ),
                source_type="assessment_drop",
                source_id=f"{latest_id}:{section_id}",
                role_ids=("principal", "deputy", "head_of_academic", "head_of_year", "teacher"),
                section_id=section_id,
                urgent=False,
                impact=min(1.0, drop / 25.0),
                urgency=0.55,
                role_relevance=0.9,
                confidence=0.85,
                actionability=0.7,
                effort=0.35,
                noise_risk=0.2,
                evidence_refs=(f"assessment:{prev_id}", f"assessment:{latest_id}"),
                created_at=now,
                labels=("academic_drop",),
            )


class ClinicSentinel(_BaseSentinel):
    sentinel_id = "clinic"

    def __init__(
        self,
        *,
        consent_expiry_days: int = 30,
        cluster_threshold: int = 5,
        small_cell_threshold: int = 5,
    ) -> None:
        self._consent_days = consent_expiry_days
        self._cluster_threshold = cluster_threshold
        self._small_cell = small_cell_threshold

    def _emit(self, dataset, *, actor, calendar, now):
        for consent in sorted(dataset.consents, key=lambda c: c.consent_id):
            if consent.group_id != actor.group_id or consent.school_id != actor.school_id:
                continue
            if consent.withdrawn:
                status = "withdrawn"
            else:
                days_left = (consent.expires_at - now).total_seconds() / 86400.0
                if days_left > self._consent_days:
                    continue
                status = "expired" if days_left <= 0 else f"expires_in_{int(days_left)}_days"
            yield self._base(
                signal_id=f"sig-clinic-consent-{consent.consent_id}",
                actor=actor,
                title="Clinic consent needs review",
                summary=(
                    f"Consent record for family {consent.family_id} is {status}; "
                    "no clinical detail is included in this signal."
                ),
                why=(
                    f"Read from consent ledger record {consent.consent_id} for "
                    "this school; clinic renewal workflow is due."
                ),
                source_type="consent_record",
                source_id=consent.consent_id,
                role_ids=("nurse", "head_of_clinic", "senco"),
                family_id=consent.family_id,
                urgent=False,
                impact=0.6,
                urgency=0.8,
                role_relevance=0.95,
                confidence=1.0,
                actionability=0.85,
                effort=0.25,
                noise_risk=0.1,
                evidence_refs=(consent.consent_id,),
                created_at=now,
                labels=("consent_expiry",),
            )
        visits_by_section: dict[str, dict[str, int]] = {}
        for visit in dataset.clinic_visits:
            if visit.group_id != actor.group_id or visit.school_id != actor.school_id:
                continue
            visits_by_section.setdefault(visit.section_id, {})
            visits_by_section[visit.section_id][visit.student_id] = (
                visits_by_section[visit.section_id].get(visit.student_id, 0) + 1
            )
        for section_id in sorted(visits_by_section):
            counts = visits_by_section[section_id]
            total = sum(counts.values())
            distinct = len(counts)
            if distinct < self._small_cell or total < self._cluster_threshold:
                continue
            yield self._base(
                signal_id=f"sig-clinic-cluster-{section_id}",
                actor=actor,
                title="Clinic visits cluster in one section",
                summary=(
                    f"{total} visits by {distinct} students were recorded in "
                    "this section; individual clinical details are masked."
                ),
                why=(
                    f"Computed from {total} clinic visits covering {distinct} "
                    f"distinct students in section {section_id}; small-cell "
                    f"threshold is {self._small_cell}."
                ),
                source_type="clinic_cluster",
                source_id=f"clinic_cluster:{section_id}",
                role_ids=("nurse", "head_of_clinic", "principal"),
                section_id=section_id,
                urgent=False,
                impact=0.7,
                urgency=0.75,
                role_relevance=0.9,
                confidence=0.8,
                actionability=0.65,
                effort=0.4,
                noise_risk=0.3,
                evidence_refs=(f"clinic_cluster:{section_id}:{total}",),
                created_at=now,
                labels=("clinic_cluster",),
            )


class AdmissionsSentinel(_BaseSentinel):
    sentinel_id = "admissions"

    def __init__(
        self,
        *,
        conversion_threshold: float = 0.5,
        small_cell_threshold: int = 5,
    ) -> None:
        if not 0.0 < conversion_threshold <= 1.0:
            raise ProactiveError("conversion_threshold must be in (0, 1]")
        self._threshold = conversion_threshold
        self._small_cell = small_cell_threshold

    def _emit(self, dataset, *, actor, calendar, now):
        markers = dataset.markers if isinstance(dataset.markers, Mapping) else {}
        funnel = markers.get("admissions_funnel")
        if not isinstance(funnel, Mapping) or not funnel:
            return ()
        stages = [str(k) for k in funnel.keys()]
        for idx in range(1, len(stages)):
            prev_stage, stage = stages[idx - 1], stages[idx]
            try:
                prev_count = int(funnel[prev_stage])
                count = int(funnel[stage])
            except (TypeError, ValueError):
                continue
            if prev_count < self._small_cell or count < self._small_cell:
                continue
            conversion = count / prev_count if prev_count else 0.0
            if conversion >= self._threshold:
                continue
            yield self._base(
                signal_id=f"sig-admissions-drop-{stage}",
                actor=actor,
                title=f"Admissions conversion drop from {prev_stage} to {stage}",
                summary=(
                    f"{count} of {prev_count} progressed "
                    f"({round(conversion * 100, 1)}%), below the configured threshold."
                ),
                why=(
                    "Read from the admissions funnel projection for this school; "
                    f"stage counts meet small-cell threshold {self._small_cell}; "
                    f"threshold is {self._threshold}."
                ),
                source_type="admissions_funnel",
                source_id=f"admissions_funnel:{stage}",
                role_ids=("admissions", "registrar", "principal"),
                urgent=False,
                impact=0.65,
                urgency=0.6,
                role_relevance=0.9,
                confidence=0.85,
                actionability=0.7,
                effort=0.35,
                noise_risk=0.2,
                evidence_refs=(
                    f"admissions_funnel:{prev_stage}:{prev_count}",
                    f"admissions_funnel:{stage}:{count}",
                ),
                created_at=now,
                labels=("admissions_conversion",),
            )


class FinanceSentinel(_BaseSentinel):
    sentinel_id = "finance"

    def __init__(self, *, minimum_overdue: int = 5) -> None:
        if minimum_overdue < 1:
            raise ProactiveError("minimum_overdue must be >= 1")
        self._minimum = minimum_overdue

    def _emit(self, dataset, *, actor, calendar, now):
        overdue = [
            inv
            for inv in dataset.fee_invoices
            if inv.group_id == actor.group_id
            and inv.school_id == actor.school_id
            and inv.status == "overdue"
        ]
        if len(overdue) < self._minimum:
            return ()
        total = round(sum(float(inv.amount_aed) for inv in overdue), 2)
        families = len({inv.family_id for inv in overdue})
        yield self._base(
            signal_id="sig-finance-overdue-aging",
            actor=actor,
            title="Overdue fee invoices need follow-up",
            summary=(
                f"{len(overdue)} overdue invoices across {families} families "
                f"totalling AED {total}."
            ),
            why=(
                f"Computed from {len(overdue)} overdue fee invoice rows for this "
                f"school; aggregate only with minimum cell size {self._minimum}."
            ),
            source_type="fee_aging",
            source_id="fee_aging:overdue",
            role_ids=("bursar", "finance", "principal"),
            urgent=False,
            impact=min(1.0, len(overdue) / 20.0),
            urgency=0.55,
            role_relevance=0.9,
            confidence=0.95,
            actionability=0.7,
            effort=0.4,
            noise_risk=0.15,
            evidence_refs=(f"fee_aging:overdue:{len(overdue)}",),
            created_at=now,
            labels=("fee_overdue",),
        )


@dataclass(frozen=True)
class RankedSignal:
    signal: SentinelSignal
    score: float
    bucket: str

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.signal.to_dict(),
            "priority_score": self.score,
            "bucket": self.bucket,
        }


class PriorityEngine:
    """Formula: (Impact x Urgency x RoleRelevance x Confidence x Actionability) / (Effort + NoiseRisk)."""

    DECIDE_NOW = 5.0
    REVIEW_TODAY = 2.0
    FYI = 0.5

    @staticmethod
    def score(signal: SentinelSignal) -> float:
        numerator = (
            signal.impact
            * signal.urgency
            * signal.role_relevance
            * signal.confidence
            * signal.actionability
        )
        denominator = signal.effort + signal.noise_risk
        if denominator <= 0:
            raise ProactiveError("effort + noise_risk must be positive")
        return round(numerator / denominator, 4)

    def bucket_for(self, score: float) -> str:
        if score >= self.DECIDE_NOW:
            return "DECIDE_NOW"
        if score >= self.REVIEW_TODAY:
            return "REVIEW_TODAY"
        if score >= self.FYI:
            return "FYI"
        return "WATCHING"

    def rank(self, signal: SentinelSignal) -> RankedSignal:
        score = self.score(signal)
        return RankedSignal(signal=signal, score=score, bucket=self.bucket_for(score))

    def rank_all(self, signals: Iterable[SentinelSignal]) -> tuple[RankedSignal, ...]:
        ranked = [self.rank(s) for s in signals]
        ranked.sort(key=lambda r: (-r.score, r.signal.signal_id))
        return tuple(ranked)


@dataclass(frozen=True)
class PushPolicy:
    max_push_per_role_per_day: int = 3
    max_per_family_per_day: int = 1
    quiet_start_hour: int = 20
    quiet_end_hour: int = 7
    precision_threshold: float = 0.8
    recall_threshold: float = 0.5

    def __post_init__(self) -> None:
        if self.max_push_per_role_per_day < 1:
            raise ProactiveError("max_push_per_role_per_day must be >= 1")
        if self.max_per_family_per_day < 1:
            raise ProactiveError("max_per_family_per_day must be >= 1")
        if not 0 <= self.quiet_start_hour <= 23 or not 0 <= self.quiet_end_hour <= 23:
            raise ProactiveError("quiet hours must be 0-23")


@dataclass(frozen=True)
class DeliveryRecord:
    signal_id: str
    sentinel_id: str
    disposition: str
    roles_pushed: tuple[str, ...]
    roles_digested: tuple[str, ...]
    reason: str
    at: str
    local_date: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "sentinel_id": self.sentinel_id,
            "disposition": self.disposition,
            "roles_pushed": list(self.roles_pushed),
            "roles_digested": list(self.roles_digested),
            "reason": self.reason,
            "at": self.at,
            "local_date": self.local_date,
        }


@dataclass(frozen=True)
class FeedbackRecord:
    feedback_id: str
    signal_id: str
    actor_id: str
    action: str
    note: str
    at: str
    snoozed_until: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "signal_id": self.signal_id,
            "actor_id": self.actor_id,
            "action": self.action,
            "note": self.note,
            "at": self.at,
            "snoozed_until": self.snoozed_until,
        }


@dataclass(frozen=True)
class SentinelMetrics:
    sentinel_id: str
    precision: float
    recall: float
    predicted: int
    labelled: int
    throttled: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentinel_id": self.sentinel_id,
            "precision": self.precision,
            "recall": self.recall,
            "predicted": self.predicted,
            "labelled": self.labelled,
            "throttled": self.throttled,
        }


class SignalPushService:
    """Push budget, digest bundling, quiet hours, anti-fatigue, feedback and telemetry."""

    def __init__(
        self,
        *,
        audit: Any,
        calendar: SchoolCalendarConfig,
        clock: Callable[[], datetime] = _utcnow,
        policy: Optional[PushPolicy] = None,
    ) -> None:
        self._audit = audit
        self._calendar = calendar
        self._clock = clock
        self._policy = policy or PushPolicy()
        self._signals: dict[str, SentinelSignal] = {}
        self._deliveries: list[DeliveryRecord] = []
        self._digest: list[tuple[ActorContext, RankedSignal]] = []
        self._role_push_counts: dict[tuple[str, str, str], int] = {}
        self._family_push_counts: dict[tuple[str, str, str], int] = {}
        self._snoozed: dict[str, datetime] = {}
        self._feedback: list[FeedbackRecord] = []
        self._feedback_counter = 0
        self._metrics: dict[str, SentinelMetrics] = {}
        self._throttled: set[str] = set()

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ProactiveError("now must be timezone-aware")
        return ts

    def in_quiet_hours(self, now: datetime) -> bool:
        local = now.astimezone(ZoneInfo(self._calendar.timezone)).time()
        start = time(self._policy.quiet_start_hour, 0)
        end = time(self._policy.quiet_end_hour, 0)
        if start == end:
            return False
        if start < end:
            return start <= local < end
        return local >= start or local < end

    def _record(
        self,
        *,
        ranked: RankedSignal,
        disposition: str,
        roles_pushed: Sequence[str],
        roles_digested: Sequence[str],
        reason: str,
        ts: datetime,
        actor: ActorContext,
        digest: bool = False,
    ) -> DeliveryRecord:
        local_date = self._calendar.local_date(ts).isoformat()
        record = DeliveryRecord(
            signal_id=ranked.signal.signal_id,
            sentinel_id=ranked.signal.sentinel_id,
            disposition=disposition,
            roles_pushed=tuple(roles_pushed),
            roles_digested=tuple(roles_digested),
            reason=reason,
            at=ts.isoformat(),
            local_date=local_date,
        )
        self._deliveries.append(record)
        if digest:
            self._digest.append((actor, ranked))
        self._audit.append(
            group_id=ranked.signal.group_id,
            school_id=ranked.signal.school_id,
            actor_id="system:proactive-push",
            event_type="proactive.push.digest" if digest else "proactive.signal.dispatched",
            subject_id=ranked.signal.signal_id,
            payload={
                "sentinel_id": ranked.signal.sentinel_id,
                "priority_score": ranked.score,
                "bucket": ranked.bucket,
                "disposition": disposition,
                "roles_pushed": list(roles_pushed),
                "roles_digested": list(roles_digested),
                "reason": reason,
            },
            occurred_at=ts,
        )
        return record

    def submit(
        self,
        actor: ActorContext,
        ranked: RankedSignal,
        *,
        now: Optional[datetime] = None,
        urgent_bypass_reason: str = "",
    ) -> DeliveryRecord:
        ts = self._now(now)
        ensure_tenant(actor, group_id=self._calendar.group_id, school_id=self._calendar.school_id)
        signal = ranked.signal
        ensure_tenant(actor, group_id=signal.group_id, school_id=signal.school_id)
        self._signals[signal.signal_id] = signal
        local_date = self._calendar.local_date(ts).isoformat()
        snooze_until = self._snoozed.get(signal.signal_id)
        if snooze_until is not None and ts < snooze_until:
            return self._record(
                ranked=ranked,
                disposition="snoozed",
                roles_pushed=(),
                roles_digested=signal.role_ids,
                reason="actor snoozed this signal",
                ts=ts,
                actor=actor,
                digest=True,
            )
        if signal.sentinel_id in self._throttled:
            return self._record(
                ranked=ranked,
                disposition="throttled_sentinel",
                roles_pushed=(),
                roles_digested=(),
                reason="sentinel below precision/recall threshold; shadow only",
                ts=ts,
                actor=actor,
            )
        in_quiet = self.in_quiet_hours(ts)
        if in_quiet:
            if signal.urgent and urgent_bypass_reason.strip():
                self._audit.append(
                    group_id=signal.group_id,
                    school_id=signal.school_id,
                    actor_id=actor.actor_id,
                    event_type="proactive.quiet_hours_bypass",
                    subject_id=signal.signal_id,
                    payload={
                        "reason": urgent_bypass_reason.strip(),
                        "local_date": local_date,
                        "sentinel_id": signal.sentinel_id,
                    },
                    occurred_at=ts,
                )
            else:
                return self._record(
                    ranked=ranked,
                    disposition="held_quiet_hours",
                    roles_pushed=(),
                    roles_digested=signal.role_ids,
                    reason="quiet hours; no explicit urgent bypass",
                    ts=ts,
                    actor=actor,
                    digest=True,
                )
        if signal.family_id:
            family_key = (signal.school_id, signal.family_id, local_date)
            if self._family_push_counts.get(family_key, 0) >= self._policy.max_per_family_per_day:
                return self._record(
                    ranked=ranked,
                    disposition="family_anti_fatigue",
                    roles_pushed=(),
                    roles_digested=signal.role_ids,
                    reason="family daily contact limit reached",
                    ts=ts,
                    actor=actor,
                    digest=True,
                )
        roles_pushed: list[str] = []
        roles_digested: list[str] = []
        for role in signal.role_ids:
            key = (signal.school_id, role, local_date)
            if self._role_push_counts.get(key, 0) < self._policy.max_push_per_role_per_day:
                roles_pushed.append(role)
            else:
                roles_digested.append(role)
        if not roles_pushed:
            return self._record(
                ranked=ranked,
                disposition="digest_bundled",
                roles_pushed=(),
                roles_digested=signal.role_ids,
                reason="daily push budget reached; bundled into digest",
                ts=ts,
                actor=actor,
                digest=True,
            )
        for role in roles_pushed:
            key = (signal.school_id, role, local_date)
            self._role_push_counts[key] = self._role_push_counts.get(key, 0) + 1
        if signal.family_id:
            family_key = (signal.school_id, signal.family_id, local_date)
            self._family_push_counts[family_key] = (
                self._family_push_counts.get(family_key, 0) + 1
            )
        disposition = "pushed" if not roles_digested else "pushed_with_partial_digest"
        return self._record(
            ranked=ranked,
            disposition=disposition,
            roles_pushed=roles_pushed,
            roles_digested=roles_digested,
            reason="within push budget",
            ts=ts,
            actor=actor,
            digest=bool(roles_digested),
        )

    def digest_for(
        self, actor: ActorContext, role: str, *, local_date: str
    ) -> tuple[RankedSignal, ...]:
        ensure_tenant(actor, group_id=self._calendar.group_id, school_id=self._calendar.school_id)
        out: list[RankedSignal] = []
        seen: set[str] = set()
        for _delivered_actor, ranked in self._digest:
            signal = ranked.signal
            if signal.group_id != actor.group_id or signal.school_id != actor.school_id:
                continue
            if role not in signal.role_ids and "all_staff" not in signal.role_ids:
                continue
            matching = any(
                d.signal_id == signal.signal_id and d.local_date == local_date
                for d in self._deliveries
            )
            if not matching or signal.signal_id in seen:
                continue
            seen.add(signal.signal_id)
            out.append(ranked)
        out.sort(key=lambda r: (-r.score, r.signal.signal_id))
        return tuple(out)

    def feedback(
        self,
        actor: ActorContext,
        signal_id: str,
        action: str,
        *,
        note: str = "",
        snooze_hours: int = 24,
        now: Optional[datetime] = None,
    ) -> FeedbackRecord:
        ts = self._now(now)
        if action not in ("accept", "dismiss", "snooze", "correct"):
            raise ProactiveError(f"unknown feedback action: {action!r}")
        if snooze_hours < 1:
            raise ProactiveError("snooze_hours must be >= 1")
        signal = self._signals.get(signal_id)
        if signal is None:
            raise ProactiveError(f"unknown signal: {signal_id}")
        if signal.group_id != actor.group_id or signal.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=signal_id,
                payload={"why": "feedback cross-tenant attempt"},
                occurred_at=ts,
            )
            raise TenantViolation("cross-tenant feedback denied")
        if actor.actor_type != "staff":
            raise ProactiveError("only staff can give signal feedback")
        if (
            actor.role_ids
            and "all_staff" not in signal.role_ids
            and not any(r in actor.role_ids for r in signal.role_ids)
        ):
            raise PermissionError("signal is not addressed to this role")
        snoozed_until: Optional[datetime] = None
        if action == "snooze":
            snoozed_until = ts + timedelta(hours=snooze_hours)
            self._snoozed[signal_id] = snoozed_until
        self._feedback_counter += 1
        record = FeedbackRecord(
            feedback_id=f"fbk_{self._feedback_counter:06d}",
            signal_id=signal_id,
            actor_id=actor.actor_id,
            action=action,
            note=note,
            at=ts.isoformat(),
            snoozed_until=snoozed_until.isoformat() if snoozed_until else None,
        )
        self._feedback.append(record)
        self._audit.append(
            group_id=signal.group_id,
            school_id=signal.school_id,
            actor_id=actor.actor_id,
            event_type="proactive.feedback",
            subject_id=signal_id,
            payload={"action": action, "note": note},
            occurred_at=ts,
        )
        return record

    def evaluate_sentinel(
        self,
        sentinel_id: str,
        *,
        predicted: Sequence[str],
        labelled: Sequence[str],
    ) -> SentinelMetrics:
        if not sentinel_id.strip():
            raise ProactiveError("sentinel_id is required")
        predicted_set = set(predicted)
        labelled_set = set(labelled)
        tp = len(predicted_set & labelled_set)
        precision = (tp / len(predicted_set)) if predicted_set else 1.0
        recall = (tp / len(labelled_set)) if labelled_set else 1.0
        throttled = (
            precision < self._policy.precision_threshold
            or recall < self._policy.recall_threshold
        )
        metrics = SentinelMetrics(
            sentinel_id=sentinel_id,
            precision=round(precision, 4),
            recall=round(recall, 4),
            predicted=len(predicted_set),
            labelled=len(labelled_set),
            throttled=throttled,
        )
        self._metrics[sentinel_id] = metrics
        if throttled:
            self._throttled.add(sentinel_id)
        else:
            self._throttled.discard(sentinel_id)
        return metrics

    def is_throttled(self, sentinel_id: str) -> bool:
        return sentinel_id in self._throttled

    def report(self) -> dict[str, Any]:
        dispositions: dict[str, int] = {}
        for record in self._deliveries:
            dispositions[record.disposition] = dispositions.get(record.disposition, 0) + 1
        feedback_counts = {name: 0 for name in ("accept", "dismiss", "snooze", "correct")}
        for item in self._feedback:
            feedback_counts[item.action] += 1
        return {
            "total_signals": len(self._deliveries),
            "dispositions": dispositions,
            "feedback": feedback_counts,
            "sentinel_metrics": {
                k: v.to_dict() for k, v in sorted(self._metrics.items())
            },
            "throttled_sentinels": sorted(self._throttled),
        }


class CaseState(str, Enum):
    SIGNAL = "SIGNAL"
    INVESTIGATE = "INVESTIGATE"
    RECOMMEND = "RECOMMEND"
    OWNER_TASK = "OWNER_TASK"
    APPROVAL = "APPROVAL"
    EXECUTE = "EXECUTE"
    VERIFY = "VERIFY"
    FOLLOW_UP = "FOLLOW_UP"
    CLOSED = "CLOSED"
    LEARNED = "LEARNED"


_ALLOWED_TRANSITIONS: dict[CaseState, frozenset[CaseState]] = {
    CaseState.SIGNAL: frozenset({CaseState.INVESTIGATE}),
    CaseState.INVESTIGATE: frozenset({CaseState.RECOMMEND}),
    CaseState.RECOMMEND: frozenset({CaseState.OWNER_TASK, CaseState.APPROVAL}),
    CaseState.OWNER_TASK: frozenset({CaseState.EXECUTE}),
    CaseState.APPROVAL: frozenset({CaseState.EXECUTE}),
    CaseState.EXECUTE: frozenset({CaseState.VERIFY}),
    CaseState.VERIFY: frozenset({CaseState.FOLLOW_UP}),
    CaseState.FOLLOW_UP: frozenset({CaseState.CLOSED}),
    CaseState.CLOSED: frozenset({CaseState.LEARNED}),
    CaseState.LEARNED: frozenset(),
}

TERMINAL_CASE_STATES = frozenset({CaseState.CLOSED, CaseState.LEARNED})
ESCALATION_ROLE = "principal"


@dataclass(frozen=True)
class CaseDecision:
    state: str
    actor_id: str
    at: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "actor_id": self.actor_id,
            "at": self.at,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class CaseRecord:
    case_id: str
    thread_id: str
    group_id: str
    school_id: str
    signal_id: str
    title: str
    state: CaseState
    owner_role: str
    owner_actor_id: str
    approval_id: Optional[str]
    outbox_id: Optional[str]
    evidence_ids: tuple[str, ...]
    outcome: str
    sla_due_at: str
    follow_up_due_at: Optional[str]
    escalation_level: int
    created_at: str
    updated_at: str
    decisions: tuple[CaseDecision, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "thread_id": self.thread_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "signal_id": self.signal_id,
            "title": self.title,
            "state": self.state.value,
            "owner_role": self.owner_role,
            "owner_actor_id": self.owner_actor_id,
            "approval_id": self.approval_id,
            "outbox_id": self.outbox_id,
            "evidence_ids": list(self.evidence_ids),
            "outcome": self.outcome,
            "sla_due_at": self.sla_due_at,
            "follow_up_due_at": self.follow_up_due_at,
            "escalation_level": self.escalation_level,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "decisions": [d.to_dict() for d in self.decisions],
        }


@dataclass(frozen=True)
class LearningProposal:
    proposal_id: str
    case_id: str
    group_id: str
    school_id: str
    note: str
    status: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "case_id": self.case_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "note": self.note,
            "status": self.status,
            "created_at": self.created_at,
        }


class CaseLoopService:
    """Signal -> Investigate -> Recommend -> Owner task/Approval -> Execute -> Verify -> Follow up -> Close -> Learn."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        approvals: Any = None,
        dispatcher: Any = None,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._approvals = approvals
        self._dispatcher = dispatcher
        self._cases: dict[str, CaseRecord] = {}
        self._order: list[str] = []
        self._proposals: list[LearningProposal] = []
        self._counter = 0

    def restore(self, records: "Sequence[CaseRecord]") -> None:
        """Load persisted cases into this loop without emitting new events.

        Used by durable workers/servers so case identifiers continue after a
        restart and existing decisions remain visible to human transitions.
        """
        for record in records:
            if not isinstance(record, CaseRecord):
                raise ProactiveError("case restore requires CaseRecord values")
            if not record.case_id or not record.group_id or not record.school_id:
                raise ProactiveError("stored case is missing its tenant or id")
            existing = self._cases.get(record.case_id)
            if existing is not None:
                if existing.group_id != record.group_id or existing.school_id != record.school_id:
                    raise ProactiveError("case id belongs to another tenant")
                continue
            self._cases[record.case_id] = record
            self._order.append(record.case_id)
            suffix = record.case_id.rsplit("_", 1)[-1]
            if suffix.isdigit():
                self._counter = max(self._counter, int(suffix))

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ProactiveError("case clock must be timezone-aware")
        return ts

    def open_case(
        self,
        actor: ActorContext,
        signal: SentinelSignal,
        *,
        owner_role: str,
        owner_actor_id: Optional[str],
        sla_due_at: datetime,
        now: Optional[datetime] = None,
    ) -> CaseRecord:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise ProactiveError("only staff or service can open a case")
        if not owner_role.strip() or not owner_actor_id or not owner_actor_id.strip():
            raise ValueError("no orphan tasks: owner_role and owner_actor_id are required")
        if sla_due_at.tzinfo is None:
            raise ProactiveError("sla_due_at must be timezone-aware")
        if sla_due_at <= ts:
            raise ValueError("sla_due_at must be in the future")
        if signal.group_id != actor.group_id or signal.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=signal.signal_id,
                payload={"why": "case open cross-tenant signal"},
                occurred_at=ts,
            )
            raise TenantViolation("case signal belongs to another tenant")
        self._counter += 1
        scope = sha256(json.dumps([actor.group_id, actor.school_id, signal.signal_id]).encode()).hexdigest()[:24]
        case_id = f"case_{scope}_{self._counter:06d}"
        record = CaseRecord(
            case_id=case_id,
            thread_id=f"thread_{case_id}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            signal_id=signal.signal_id,
            title=signal.title,
            state=CaseState.SIGNAL,
            owner_role=owner_role.strip(),
            owner_actor_id=owner_actor_id.strip(),
            approval_id=None,
            outbox_id=None,
            evidence_ids=tuple(signal.evidence_refs),
            outcome="",
            sla_due_at=sla_due_at.isoformat(),
            follow_up_due_at=None,
            escalation_level=0,
            created_at=ts.isoformat(),
            updated_at=ts.isoformat(),
            decisions=(),
        )
        self._cases[case_id] = record
        self._order.append(case_id)
        self._audit.append(
            group_id=record.group_id,
            school_id=record.school_id,
            actor_id=actor.actor_id,
            event_type="case.opened",
            subject_id=case_id,
            payload={
                "signal_id": signal.signal_id,
                "owner_role": record.owner_role,
                "owner_actor_id": record.owner_actor_id,
                "sla_due_at": record.sla_due_at,
                "thread_id": record.thread_id,
            },
            occurred_at=ts,
        )
        return record

    def _tenant_case(self, actor: ActorContext, case_id: str, *, ts: datetime) -> CaseRecord:
        if actor.actor_type != "staff":
            raise ProactiveError("only staff can access cases")
        record = self._cases.get(case_id)
        if record is None:
            raise KeyError(f"unknown case: {case_id}")
        if record.group_id != actor.group_id or record.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=case_id,
                payload={"why": "case cross-tenant access"},
                occurred_at=ts,
            )
            raise TenantViolation("cross-tenant case access denied")
        return record

    def get_case(
        self, actor: ActorContext, case_id: str, *, now: Optional[datetime] = None
    ) -> CaseRecord:
        return self._tenant_case(actor, case_id, ts=self._now(now))

    def list_cases(self, actor: ActorContext) -> tuple[CaseRecord, ...]:
        if actor.actor_type != "staff":
            return ()
        return tuple(
            self._cases[cid]
            for cid in self._order
            if self._cases[cid].group_id == actor.group_id
            and self._cases[cid].school_id == actor.school_id
        )

    def _outbox_succeeded(
        self, actor: ActorContext, approval_id: str, outbox_id: Optional[str]
    ) -> tuple[bool, Optional[str]]:
        if self._dispatcher is None:
            return False, "outbox dispatcher is not configured"
        records = self._dispatcher.records(actor)
        for record in records:
            if record.approval_id != approval_id:
                continue
            if outbox_id is not None and record.id != outbox_id:
                continue
            if record.status.value == "SUCCEEDED":
                return True, record.id
        return False, "no succeeded outbox record for this approval"

    def transition(
        self,
        actor: ActorContext,
        case_id: str,
        to_state: CaseState,
        *,
        detail: str = "",
        now: Optional[datetime] = None,
        owner_role: Optional[str] = None,
        owner_actor_id: Optional[str] = None,
        approval_id: Optional[str] = None,
        outbox_id: Optional[str] = None,
        evidence_ids: Sequence[str] = (),
        outcome: str = "",
        verified: bool = False,
        follow_up_due_at: Optional[datetime] = None,
        learning_note: str = "",
    ) -> CaseRecord:
        ts = self._now(now)
        state = to_state if isinstance(to_state, CaseState) else CaseState(to_state)
        record = self._tenant_case(actor, case_id, ts=ts)
        if state not in _ALLOWED_TRANSITIONS[record.state]:
            raise CaseTransitionError(
                f"case {case_id} cannot move from {record.state.value} to {state.value}"
            )
        updates: dict[str, Any] = {}
        if state is CaseState.OWNER_TASK:
            if not (
                owner_role
                and owner_role.strip()
                and owner_actor_id
                and owner_actor_id.strip()
            ):
                raise CaseTransitionError(
                    "no orphan tasks: owner_role and owner_actor_id are required"
                )
            updates["owner_role"] = owner_role.strip()
            updates["owner_actor_id"] = owner_actor_id.strip()
        if state is CaseState.APPROVAL:
            if not approval_id or not approval_id.strip():
                raise CaseTransitionError("approval state requires approval_id")
            if self._approvals is not None:
                try:
                    approval = self._approvals.get(actor, approval_id)
                except Exception as exc:
                    raise CaseTransitionError(
                        f"unknown or inaccessible approval: {approval_id}"
                    ) from exc
                if (
                    approval.group_id != record.group_id
                    or approval.school_id != record.school_id
                ):
                    raise CaseTransitionError("approval belongs to another tenant")
            updates["approval_id"] = approval_id
        if state is CaseState.EXECUTE:
            if record.state is CaseState.APPROVAL:
                if self._approvals is None or self._dispatcher is None:
                    raise CaseTransitionError("approval execution requires Gate and outbox")
                approval = self._approvals.get(actor, record.approval_id or approval_id or "")
                if approval.status.value != "APPROVED":
                    raise CaseTransitionError("approval is not APPROVED")
                ok, outbox_ref = self._outbox_succeeded(actor, approval.id, outbox_id)
                if not ok or outbox_ref is None:
                    raise CaseTransitionError(
                        "outbox proof missing: " + (outbox_ref or "no record")
                    )
                updates["outbox_id"] = outbox_ref
            else:
                if outbox_id:
                    updates["outbox_id"] = outbox_id
                if not (detail.strip() or outcome.strip()):
                    raise CaseTransitionError(
                        "owner task execution requires a completion detail"
                    )
        if state is CaseState.VERIFY:
            if not outcome.strip() or not verified:
                raise CaseTransitionError("verify requires a verified outcome")
            updates["outcome"] = outcome.strip()
        if state is CaseState.FOLLOW_UP:
            if follow_up_due_at is None or follow_up_due_at.tzinfo is None:
                raise CaseTransitionError("follow-up requires a timezone-aware due date")
            if follow_up_due_at <= ts:
                raise CaseTransitionError("follow-up due date must be in the future")
            updates["follow_up_due_at"] = follow_up_due_at.isoformat()
        if state is CaseState.LEARNED:
            if not learning_note.strip():
                raise CaseTransitionError("learning step requires a learning note")
        if evidence_ids:
            merged = list(record.evidence_ids)
            for eid in evidence_ids:
                if eid not in merged:
                    merged.append(eid)
            updates["evidence_ids"] = tuple(merged)
        decision = CaseDecision(
            state=state.value,
            actor_id=actor.actor_id,
            at=ts.isoformat(),
            detail=detail or state.value,
        )
        updated = replace(
            record,
            state=state,
            updated_at=ts.isoformat(),
            decisions=record.decisions + (decision,),
            **updates,
        )
        self._cases[case_id] = updated
        self._audit.append(
            group_id=updated.group_id,
            school_id=updated.school_id,
            actor_id=actor.actor_id,
            event_type="case.transitioned",
            subject_id=case_id,
            payload={
                "from": record.state.value,
                "to": state.value,
                "detail": decision.detail,
                "approval_id": updated.approval_id,
                "outbox_id": updated.outbox_id,
            },
            occurred_at=ts,
        )
        if state is CaseState.LEARNED:
            self._proposals.append(
                LearningProposal(
                    proposal_id=f"lrn_{len(self._proposals) + 1:06d}",
                    case_id=case_id,
                    group_id=updated.group_id,
                    school_id=updated.school_id,
                    note=learning_note.strip(),
                    status="proposed",
                    created_at=ts.isoformat(),
                )
            )
            self._audit.append(
                group_id=updated.group_id,
                school_id=updated.school_id,
                actor_id=actor.actor_id,
                event_type="case.learned",
                subject_id=case_id,
                payload={"learning_note": learning_note.strip()},
                occurred_at=ts,
            )
        return updated

    def learning_proposals(self, actor: ActorContext) -> tuple[LearningProposal, ...]:
        return tuple(
            p
            for p in self._proposals
            if p.group_id == actor.group_id and p.school_id == actor.school_id
        )

    def sweep_sla(self, *, now: Optional[datetime] = None) -> tuple[CaseRecord, ...]:
        ts = self._now(now)
        escalated: list[CaseRecord] = []
        for case_id in self._order:
            record = self._cases[case_id]
            if record.state in TERMINAL_CASE_STATES:
                continue
            if not record.sla_due_at or not record.sla_due_at.strip():
                # Legacy or un-scheduled cases have no SLA to breach.
                continue
            try:
                due = datetime.fromisoformat(record.sla_due_at)
            except ValueError:
                continue
            if due.tzinfo is None:
                continue
            if ts < due:
                continue
            if record.escalation_level >= 3:
                continue
            decision = CaseDecision(
                state=record.state.value,
                actor_id="system:case-loop",
                at=ts.isoformat(),
                detail=f"SLA escalated to {ESCALATION_ROLE}",
            )
            updated = replace(
                record,
                owner_role=ESCALATION_ROLE,
                owner_actor_id=f"role:{ESCALATION_ROLE}",
                escalation_level=record.escalation_level + 1,
                sla_due_at=(ts + timedelta(days=1)).isoformat(),
                updated_at=ts.isoformat(),
                decisions=record.decisions + (decision,),
            )
            self._cases[case_id] = updated
            self._audit.append(
                group_id=updated.group_id,
                school_id=updated.school_id,
                actor_id="system:case-loop",
                event_type="case.sla_escalated",
                subject_id=case_id,
                payload={
                    "previous_owner_role": record.owner_role,
                    "new_owner_role": ESCALATION_ROLE,
                    "escalation_level": updated.escalation_level,
                    "state": updated.state.value,
                },
                occurred_at=ts,
            )
            escalated.append(updated)
        return tuple(escalated)
