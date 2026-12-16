"""Versioned Metrics Registry: deterministic computations from CSDM rows."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Optional

from alan_platform.tenancy import ActorContext, TenantViolation
from data.csdm.schema import CANONICAL_ENTITY_NAMES
from data.csdm.semantic import SMALL_CELL_THRESHOLD


class UndefinedMetricError(KeyError):
    def __init__(self, metric_id: str) -> None:
        super().__init__(metric_id)
        self.metric_id = metric_id


@dataclass(frozen=True)
class MetricDefinition:
    metric_id: str
    version: str
    title: str
    definition: str
    unit: str
    aggregation: str
    required_entities: tuple[str, ...]
    published_only: bool = False

    def __post_init__(self) -> None:
        if not self.metric_id or not self.version or not self.definition:
            raise ValueError("metric definition requires id, version and definition")
        unknown = set(self.required_entities) - CANONICAL_ENTITY_NAMES
        if unknown:
            raise ValueError(f"unknown CSDM entities: {sorted(unknown)}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_id": self.metric_id,
            "version": self.version,
            "title": self.title,
            "definition": self.definition,
            "unit": self.unit,
            "aggregation": self.aggregation,
            "required_entities": list(self.required_entities),
            "published_only": self.published_only,
        }


@dataclass(frozen=True)
class MetricScope:
    grade: Optional[str] = None
    grades: Optional[tuple[str, ...]] = None
    section_id: Optional[str] = None
    subject: Optional[str] = None
    assessment_id: Optional[str] = None
    week_start: Optional[int] = None
    week_end: Optional[int] = None
    subgroup: Optional[str] = None
    student_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "grade": self.grade,
            "grades": list(self.grades) if self.grades is not None else None,
            "section_id": self.section_id,
            "subject": self.subject,
            "assessment_id": self.assessment_id,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "subgroup": self.subgroup,
            "student_id": self.student_id,
        }


@dataclass(frozen=True)
class MetricResult:
    metric_id: str
    metric_version: str
    definition: MetricDefinition
    value: Any
    unit: str
    numerator: Optional[float]
    denominator: Optional[float]
    sample_size: Optional[int]
    suppressed: bool
    reason: Optional[str]
    scope: dict[str, Any]
    calculation: str
    query_plan: dict[str, Any]
    aggregate_descriptor: dict[str, Any]
    caveats: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_id": self.metric_id,
            "metric_version": self.metric_version,
            "definition": self.definition.to_dict(),
            "value": None if self.suppressed else self.value,
            "unit": self.unit,
            "numerator": None if self.suppressed else self.numerator,
            "denominator": None if self.suppressed else self.denominator,
            "sample_size": None if self.suppressed else self.sample_size,
            "suppressed": self.suppressed,
            "reason": self.reason,
            "scope": self.scope,
            "calculation": self.calculation,
            "caveats": list(self.caveats),
        }


ATTENDANCE_RATE = MetricDefinition(
    metric_id="attendance_rate",
    version="1.0",
    title="Attendance rate",
    definition=(
        "Present (P or L) attendance events divided by expected marked "
        "sessions (P, L or A), excluding excused (E) and holiday (H) codes "
        "and unmarked sessions."
    ),
    unit="percent",
    aggregation="mean_rate",
    required_entities=("AttendanceEvent", "AttendanceSession", "Student"),
)

EFFECTIVE_ABSENCE_DAYS = MetricDefinition(
    metric_id="effective_absence_days",
    version="1.0",
    title="Effective absence days",
    definition=(
        "Distinct school days with an unexcused absence code (A), excluding "
        "excused (E) and holiday (H) days; per student when a student scope "
        "is set, otherwise the mean per student in the cohort."
    ),
    unit="days",
    aggregation="mean_per_student_or_student_value",
    required_entities=("AttendanceEvent", "AttendanceSession", "Student"),
)

AVG_ASSESSMENT_SCORE = MetricDefinition(
    metric_id="avg_assessment_score",
    version="1.0",
    title="Average assessment score",
    definition=(
        "Average percentage score across published assessments only, "
        "weighted by each assessment's maximum score; unpublished "
        "assessments and missing scores are excluded."
    ),
    unit="percent",
    aggregation="score_weighted_mean",
    required_entities=("Assessment", "Grade", "Student"),
    published_only=True,
)

CLINIC_VISIT_COUNT = MetricDefinition(
    metric_id="clinic_visit_count",
    version="1.0",
    title="Clinic visit count",
    definition=(
        "Number of clinic visits in scope; suppressed when fewer than the "
        "small-cell threshold of distinct students contribute."
    ),
    unit="visits",
    aggregation="count",
    required_entities=("ClinicVisit", "Student"),
)

DEFAULT_DEFINITIONS: tuple[MetricDefinition, ...] = (
    ATTENDANCE_RATE,
    EFFECTIVE_ABSENCE_DAYS,
    AVG_ASSESSMENT_SCORE,
    CLINIC_VISIT_COUNT,
)


class MetricsRegistry:
    def __init__(self, definitions: tuple[MetricDefinition, ...] = DEFAULT_DEFINITIONS) -> None:
        self._definitions: dict[str, MetricDefinition] = {}
        for definition in definitions:
            if definition.metric_id in self._definitions:
                raise ValueError(f"duplicate metric definition: {definition.metric_id}")
            self._definitions[definition.metric_id] = definition

    def definitions(self) -> tuple[MetricDefinition, ...]:
        return tuple(
            self._definitions[k] for k in sorted(self._definitions)
        )

    def definition(self, metric_id: str) -> MetricDefinition:
        try:
            return self._definitions[metric_id]
        except KeyError as exc:
            raise UndefinedMetricError(metric_id) from exc

    def compute(
        self,
        metric_id: str,
        dataset: Any,
        *,
        actor: ActorContext,
        scope: Optional[MetricScope] = None,
        small_cell_threshold: int = SMALL_CELL_THRESHOLD,
    ) -> MetricResult:
        definition = self.definition(metric_id)
        scope = scope or MetricScope()
        if dataset.group_id != actor.group_id:
            raise TenantViolation("dataset group does not match actor group")
        if actor.school_id not in dataset.school_ids():
            raise TenantViolation("actor school is not in this dataset")
        school_id = actor.school_id
        students = self._filter_students(dataset, actor, scope)
        query_plan = {
            "metric_id": metric_id,
            "metric_version": definition.version,
            "group_id": actor.group_id,
            "school_id": school_id,
            "scope": scope.to_dict(),
            "small_cell_threshold": small_cell_threshold,
        }
        if metric_id == "attendance_rate":
            return self._attendance_rate(
                dataset, definition, students, actor, scope, query_plan,
                small_cell_threshold,
            )
        if metric_id == "effective_absence_days":
            return self._effective_absence_days(
                dataset, definition, students, actor, scope, query_plan,
                small_cell_threshold,
            )
        if metric_id == "avg_assessment_score":
            return self._avg_assessment_score(
                dataset, definition, students, actor, scope, query_plan,
                small_cell_threshold,
            )
        if metric_id == "clinic_visit_count":
            return self._clinic_visit_count(
                dataset, definition, students, actor, scope, query_plan,
                small_cell_threshold,
            )
        raise UndefinedMetricError(metric_id)

    def _filter_students(self, dataset: Any, actor: ActorContext, scope: MetricScope) -> list[Any]:
        out = []
        for student in sorted(dataset.students, key=lambda s: s.student_id):
            if student.group_id != actor.group_id or student.school_id != actor.school_id:
                continue
            if not student.active:
                continue
            if scope.grade is not None and student.grade != scope.grade:
                continue
            if scope.grades is not None and student.grade not in scope.grades:
                continue
            if scope.section_id is not None and student.section_id != scope.section_id:
                continue
            if scope.student_id is not None and student.student_id != scope.student_id:
                continue
            if scope.subgroup is not None and scope.subgroup not in student.flags:
                continue
            out.append(student)
        return out

    def _filter_sessions(self, dataset: Any, actor: ActorContext, scope: MetricScope) -> list[Any]:
        out = []
        for session in sorted(dataset.sessions, key=lambda s: s.session_id):
            if session.group_id != actor.group_id or session.school_id != actor.school_id:
                continue
            if scope.section_id is not None and session.section_id != scope.section_id:
                continue
            if scope.grade is not None:
                # grade is carried by students; session filter applied via section map below
                pass
            if scope.week_start is not None and session.week < scope.week_start:
                continue
            if scope.week_end is not None and session.week > scope.week_end:
                continue
            out.append(session)
        return out

    def _suppressed_result(
        self,
        definition: MetricDefinition,
        *,
        reason: str,
        scope: MetricScope,
        query_plan: dict[str, Any],
        aggregate_descriptor: dict[str, Any],
        sample_size: Optional[int],
        calculation: str,
        numerator: Optional[float] = None,
        denominator: Optional[float] = None,
        caveats: tuple[str, ...] = (),
    ) -> MetricResult:
        return MetricResult(
            metric_id=definition.metric_id,
            metric_version=definition.version,
            definition=definition,
            value=None,
            unit=definition.unit,
            numerator=numerator,
            denominator=denominator,
            sample_size=sample_size,
            suppressed=True,
            reason=reason,
            scope=scope.to_dict(),
            calculation=calculation,
            query_plan=query_plan,
            aggregate_descriptor=aggregate_descriptor,
            caveats=caveats,
        )

    def _attendance_rate(
        self,
        dataset: Any,
        definition: MetricDefinition,
        students: list[Any],
        actor: ActorContext,
        scope: MetricScope,
        query_plan: dict[str, Any],
        threshold: int,
    ) -> MetricResult:
        student_ids = {s.student_id for s in students}
        sections = {
            s.section_id
            for s in dataset.sections
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and (scope.grade is None or s.grade == scope.grade)
            and (scope.grades is None or s.grade in scope.grades)
        }
        sessions = {
            s.session_id
            for s in dataset.sessions
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.section_id in sections
            and (scope.section_id is None or s.section_id == scope.section_id)
            and (scope.week_start is None or s.week >= scope.week_start)
            and (scope.week_end is None or s.week <= scope.week_end)
            and s.marked
        }
        relevant = [
            e
            for e in sorted(dataset.attendance_events, key=lambda e: e.event_id)
            if e.group_id == actor.group_id
            and e.school_id == actor.school_id
            and e.student_id in student_ids
            and e.session_id in sessions
            and e.code in ("P", "L", "A")
        ]
        contributing = {e.student_id for e in relevant}
        calculation = "rate = round(100 * (P_or_L_events) / (P_L_or_A_events), 2)"
        aggregate_descriptor = {
            "event_ids": [e.event_id for e in relevant],
            "count": len(relevant),
        }
        is_individual = scope.student_id is not None
        if not is_individual and len(contributing) < threshold:
            return self._suppressed_result(
                definition,
                reason="small_cell_suppression" if contributing else "no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=None if contributing else 0,
                calculation=calculation,
            )
        numerator = sum(1 for e in relevant if e.code in ("P", "L"))
        denominator = len(relevant)
        if denominator == 0:
            return self._suppressed_result(
                definition,
                reason="no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=len(contributing),
                calculation=calculation,
            )
        value = round(100.0 * numerator / denominator, 2)
        return MetricResult(
            metric_id=definition.metric_id,
            metric_version=definition.version,
            definition=definition,
            value=value,
            unit=definition.unit,
            numerator=float(numerator),
            denominator=float(denominator),
            sample_size=len(contributing),
            suppressed=False,
            reason=None,
            scope=scope.to_dict(),
            calculation=calculation,
            query_plan=query_plan,
            aggregate_descriptor=aggregate_descriptor,
        )

    def _effective_absence_days(
        self,
        dataset: Any,
        definition: MetricDefinition,
        students: list[Any],
        actor: ActorContext,
        scope: MetricScope,
        query_plan: dict[str, Any],
        threshold: int,
    ) -> MetricResult:
        student_ids = {s.student_id for s in students}
        sections = {
            s.section_id
            for s in dataset.sections
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and (scope.grade is None or s.grade == scope.grade)
            and (scope.grades is None or s.grade in scope.grades)
        }
        sessions = {
            s.session_id
            for s in dataset.sessions
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.section_id in sections
            and (scope.section_id is None or s.section_id == scope.section_id)
            and (scope.week_start is None or s.week >= scope.week_start)
            and (scope.week_end is None or s.week <= scope.week_end)
        }
        days_by_student: dict[str, set[str]] = {sid: set() for sid in student_ids}
        absent_events = []
        for e in sorted(dataset.attendance_events, key=lambda e: e.event_id):
            if (
                e.group_id == actor.group_id
                and e.school_id == actor.school_id
                and e.student_id in student_ids
                and e.session_id in sessions
                and e.code == "A"
            ):
                days_by_student[e.student_id].add(e.session_date)
                absent_events.append(e)
        calculation = (
            "distinct_dates_with_A_code per student, excluding E/H; "
            "cohort value = round(mean(student_values), 2)"
        )
        aggregate_descriptor = {
            "event_ids": [e.event_id for e in absent_events],
            "student_ids": sorted(student_ids),
        }
        if not students:
            return self._suppressed_result(
                definition,
                reason="no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=0,
                calculation=calculation,
            )
        if scope.student_id is not None:
            value = len(days_by_student.get(scope.student_id, set()))
            return MetricResult(
                metric_id=definition.metric_id,
                metric_version=definition.version,
                definition=definition,
                value=value,
                unit=definition.unit,
                numerator=float(value),
                denominator=1.0,
                sample_size=1,
                suppressed=False,
                reason=None,
                scope=scope.to_dict(),
                calculation=calculation,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
            )
        if len(students) < threshold:
            return self._suppressed_result(
                definition,
                reason="small_cell_suppression",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=None,
                calculation=calculation,
            )
        values = [len(days_by_student[s.student_id]) for s in students]
        mean = round(sum(values) / len(values), 2)
        return MetricResult(
            metric_id=definition.metric_id,
            metric_version=definition.version,
            definition=definition,
            value=mean,
            unit=definition.unit,
            numerator=float(sum(values)),
            denominator=float(len(values)),
            sample_size=len(values),
            suppressed=False,
            reason=None,
            scope=scope.to_dict(),
            calculation=calculation,
            query_plan=query_plan,
            aggregate_descriptor=aggregate_descriptor,
        )

    def _avg_assessment_score(
        self,
        dataset: Any,
        definition: MetricDefinition,
        students: list[Any],
        actor: ActorContext,
        scope: MetricScope,
        query_plan: dict[str, Any],
        threshold: int,
    ) -> MetricResult:
        student_ids = {s.student_id for s in students}
        sections = {
            s.section_id
            for s in dataset.sections
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and (scope.grade is None or s.grade == scope.grade)
            and (scope.grades is None or s.grade in scope.grades)
        }
        assessments = {
            a.assessment_id: a
            for a in dataset.assessments
            if a.group_id == actor.group_id
            and a.school_id == actor.school_id
            and a.published
            and (scope.grade is None or a.grade == scope.grade)
            and (scope.grades is None or a.grade in scope.grades)
            and (scope.subject is None or a.subject == scope.subject)
            and (scope.assessment_id is None or a.assessment_id == scope.assessment_id)
        }
        relevant = [
            g
            for g in sorted(dataset.grades, key=lambda g: g.grade_id)
            if g.group_id == actor.group_id
            and g.school_id == actor.school_id
            and g.student_id in student_ids
            and g.section_id in sections
            and g.assessment_id in assessments
            and (scope.section_id is None or g.section_id == scope.section_id)
            and g.score is not None
        ]
        contributing = {g.student_id for g in relevant}
        calculation = (
            "rate = round(100 * sum(score) / sum(assessment.max_score), 2); "
            "published assessments with non-missing scores only"
        )
        aggregate_descriptor = {
            "grade_ids": [g.grade_id for g in relevant],
            "assessment_ids": sorted(assessments),
        }
        is_individual = scope.student_id is not None
        if not is_individual and len(contributing) < threshold:
            return self._suppressed_result(
                definition,
                reason="small_cell_suppression" if contributing else "no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=None if contributing else 0,
                calculation=calculation,
            )
        if not relevant:
            return self._suppressed_result(
                definition,
                reason="no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=0,
                calculation=calculation,
            )
        numerator = sum(float(g.score or 0.0) for g in relevant)
        denominator = sum(
            float(assessments[g.assessment_id].max_score) for g in relevant
        )
        if denominator <= 0:
            return self._suppressed_result(
                definition,
                reason="no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=len(contributing),
                calculation=calculation,
            )
        value = round(100.0 * numerator / denominator, 2)
        return MetricResult(
            metric_id=definition.metric_id,
            metric_version=definition.version,
            definition=definition,
            value=value,
            unit=definition.unit,
            numerator=float(numerator),
            denominator=float(denominator),
            sample_size=len(contributing),
            suppressed=False,
            reason=None,
            scope=scope.to_dict(),
            calculation=calculation,
            query_plan=query_plan,
            aggregate_descriptor=aggregate_descriptor,
        )

    def _clinic_visit_count(
        self,
        dataset: Any,
        definition: MetricDefinition,
        students: list[Any],
        actor: ActorContext,
        scope: MetricScope,
        query_plan: dict[str, Any],
        threshold: int,
    ) -> MetricResult:
        student_ids = {s.student_id for s in students}
        sections = {
            s.section_id
            for s in dataset.sections
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and (scope.grade is None or s.grade == scope.grade)
            and (scope.grades is None or s.grade in scope.grades)
        }
        visits = [
            v
            for v in sorted(dataset.clinic_visits, key=lambda v: v.visit_id)
            if v.group_id == actor.group_id
            and v.school_id == actor.school_id
            and v.student_id in student_ids
            and v.section_id in sections
            and (scope.section_id is None or v.section_id == scope.section_id)
            and (scope.week_start is None or v.week >= scope.week_start)
            and (scope.week_end is None or v.week <= scope.week_end)
        ]
        contributing = {v.student_id for v in visits}
        calculation = "value = count(clinic visits in scope)"
        aggregate_descriptor = {
            "visit_ids": [v.visit_id for v in visits],
            "count": len(visits),
        }
        if not visits:
            return self._suppressed_result(
                definition,
                reason="no_data",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=0,
                calculation=calculation,
            )
        is_individual = scope.student_id is not None
        if not is_individual and len(contributing) < threshold:
            return self._suppressed_result(
                definition,
                reason="small_cell_suppression",
                scope=scope,
                query_plan=query_plan,
                aggregate_descriptor=aggregate_descriptor,
                sample_size=None,
                calculation=calculation,
            )
        return MetricResult(
            metric_id=definition.metric_id,
            metric_version=definition.version,
            definition=definition,
            value=len(visits),
            unit=definition.unit,
            numerator=float(len(visits)),
            denominator=1.0,
            sample_size=len(contributing),
            suppressed=False,
            reason=None,
            scope=scope.to_dict(),
            calculation=calculation,
            query_plan=query_plan,
            aggregate_descriptor=aggregate_descriptor,
        )


def default_registry() -> MetricsRegistry:
    return MetricsRegistry()
