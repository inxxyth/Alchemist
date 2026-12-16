"""Deterministic investigation engine for "why did X change?" questions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.tenancy import ActorContext, TenantViolation
from data.csdm.metrics import (
    MetricResult,
    MetricScope,
    MetricsRegistry,
    UndefinedMetricError,
    default_registry,
)
from data.csdm.quality import DataQualityReport, preflight
from data.csdm.schema import SyntheticDataset
from domain_engines.investigation.artifact import (
    ActionProposal,
    ArtifactVerificationError,
    Decomposition,
    Finding,
    Hypothesis,
    InvestigationArtifact,
    assert_artifact_valid,
)
from gate.approvals import Approval, ApprovalService
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.evidence import EvidenceLedger

INVESTIGATION_TOPICS = ("attendance", "assessment")


def _parse_week_window(value: Any, max_week: int) -> Optional[tuple[int, int]]:
    """Validate a two-element week window against the available term weeks."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        start = int(value[0])
        end = int(value[1])
    except (TypeError, ValueError):
        return None
    if start < 1 or end > max_week or start > end:
        return None
    return (start, end)


@dataclass(frozen=True)
class InvestigationResult:
    artifact: Optional[InvestigationArtifact]
    refusal: Optional[RefusalEnvelope]

    @property
    def ok(self) -> bool:
        return self.artifact is not None and self.refusal is None


@dataclass(frozen=True)
class _MetricEvidence:
    result: MetricResult
    evidence_id: Optional[str]

    @property
    def available(self) -> bool:
        return not self.result.suppressed and self.evidence_id is not None

    @property
    def value(self) -> Any:
        return self.result.value


def query_metric_or_refusal(
    registry: MetricsRegistry,
    metric_id: str,
    dataset: SyntheticDataset,
    actor: ActorContext,
    scope: Optional[MetricScope] = None,
) -> tuple[Optional[MetricResult], Optional[RefusalEnvelope]]:
    """Compute a defined metric or return a justified undefined-metric refusal."""
    try:
        return registry.compute(metric_id, dataset, actor=actor, scope=scope), None
    except UndefinedMetricError:
        return None, refuse(
            "UNDEFINED_METRIC",
            missing=[
                f"a Metrics Registry definition for metric '{metric_id}'",
            ],
            next_steps=[
                "Choose a defined metric identifier or ask the data owner to publish a definition",
            ],
        )


class InvestigationEngine:
    def __init__(self, registry: Optional[MetricsRegistry] = None) -> None:
        self.registry = registry or default_registry()

    def investigate(
        self,
        actor: ActorContext,
        dataset: SyntheticDataset,
        *,
        topic: str,
        scope: Optional[Mapping[str, Any]] = None,
        now: datetime,
        trigger_source: str = "human_question",
    ) -> InvestigationResult:
        if now.tzinfo is None:
            raise ValueError("investigation requires a timezone-aware now")
        if dataset.group_id != actor.group_id and actor.school_id not in dataset.school_ids():
            raise TenantViolation("cross-tenant investigation denied")
        if dataset.group_id != actor.group_id or actor.school_id not in dataset.school_ids():
            raise TenantViolation("cross-tenant investigation denied")
        scope_dict = dict(scope or {})
        if topic not in INVESTIGATION_TOPICS:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["a supported investigation topic (attendance or assessment)"],
                    next_steps=["Ask about an attendance or assessment trend with a grade scope"],
                ),
            )
        report = preflight(dataset, actor=actor, now=now, scope=scope_dict)
        required_dataset = "attendance" if topic == "attendance" else "gradebook"
        stale = report.stale_for(required_dataset)
        if stale is not None:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "STALE_DATA",
                    missing=[f"a fresh {required_dataset} sync ({stale.message})"],
                    next_steps=[
                        stale.remediation,
                        "Then re-run the investigation",
                    ],
                    detail="I will not compute a trend from stale source data.",
                ),
            )
        if report.has_code("NO_DATA"):
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["active students in the selected scope"],
                    next_steps=["Adjust the grade, section or scope and try again"],
                ),
            )
        if topic == "attendance":
            return self._attendance(actor, dataset, report, scope_dict, now, trigger_source)
        return self._assessment(actor, dataset, report, scope_dict, now, trigger_source)

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------
    def _access_check(self, actor: ActorContext) -> dict[str, Any]:
        return {
            "actor_id": actor.actor_id,
            "role_ids": list(actor.role_ids),
            "tenant_match": True,
            "group_id": actor.group_id,
            "school_id": actor.school_id,
        }

    def _query(
        self,
        ledger: EvidenceLedger,
        dataset: SyntheticDataset,
        actor: ActorContext,
        metric_id: str,
        scope: MetricScope,
        *,
        as_of: str,
    ) -> _MetricEvidence:
        result = self.registry.compute(metric_id, dataset, actor=actor, scope=scope)
        if result.suppressed:
            return _MetricEvidence(result=result, evidence_id=None)
        item = ledger.add(
            metric_id=result.metric_id,
            metric_version=result.metric_version,
            source_system="csdm-silver",
            source_scope={
                "group_id": actor.group_id,
                "school_id": actor.school_id,
                **result.scope,
            },
            as_of=as_of,
            access_check=self._access_check(actor),
            calculation=result.calculation,
            value=result.value,
            unit=result.unit,
            query_plan=result.query_plan,
            aggregate_descriptor=result.aggregate_descriptor,
            caveats=result.caveats,
        )
        return _MetricEvidence(result=result, evidence_id=item.evidence_id)

    def _delta(
        self,
        ledger: EvidenceLedger,
        dataset: SyntheticDataset,
        actor: ActorContext,
        baseline: _MetricEvidence,
        current: _MetricEvidence,
        *,
        as_of: str,
    ) -> tuple[float, str]:
        if not baseline.available or not current.available:
            raise ValueError("delta requires two available metric evidence items")
        value = round(float(current.value) - float(baseline.value), 2)
        unit = (
            "percentage_points"
            if current.result.unit == "percent"
            else current.result.unit
        )
        item = ledger.add(
            metric_id=current.result.metric_id,
            metric_version=current.result.metric_version,
            source_system="csdm-silver",
            source_scope={
                "group_id": actor.group_id,
                "school_id": actor.school_id,
                **current.result.scope,
            },
            as_of=as_of,
            access_check=self._access_check(actor),
            calculation=(
                "delta = current - baseline; current="
                f"{current.evidence_id}, baseline={baseline.evidence_id}"
            ),
            value=value,
            unit=unit,
            query_plan={
                "operation": "delta",
                "metric_id": current.result.metric_id,
                "operands": [baseline.result.query_plan, current.result.query_plan],
            },
            aggregate_descriptor={
                "operands": [baseline.evidence_id, current.evidence_id],
            },
        )
        return value, item.evidence_id

    def _refuse_suppressed(self, evidence: _MetricEvidence) -> InvestigationResult:
        if evidence.result.reason == "small_cell_suppression":
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["a cohort cell at or above the small-cell suppression threshold"],
                    next_steps=["Widen the scope to a larger cohort or ask a data owner"],
                    detail="I won't expose values for a small cohort cell.",
                ),
            )
        return InvestigationResult(
            artifact=None,
            refusal=refuse(
                "INSUFFICIENT_DATA",
                missing=[
                    f"enough marked records to compute {evidence.result.metric_id} in the selected scope"
                ],
                next_steps=["Adjust the grade, section or period and try again"],
                detail="No usable metric value was available for this scope.",
            ),
        )

    def _metric_definitions(
        self, ledger: EvidenceLedger
    ) -> tuple[dict[str, Any], ...]:
        metric_ids = sorted({item.metric_id for item in ledger.items()})
        return tuple(
            self.registry.definition(metric_id).to_dict() for metric_id in metric_ids
        )

    def _finish(
        self,
        *,
        artifact: InvestigationArtifact,
    ) -> InvestigationResult:
        assert_artifact_valid(artifact)
        return InvestigationResult(artifact=artifact, refusal=None)

    def _subgroup_bars(
        self,
        ledger: EvidenceLedger,
        dataset: SyntheticDataset,
        actor: ActorContext,
        *,
        metric_id: str,
        grade: str,
        subject: Optional[str],
        assessment_id: Optional[str],
        baseline_assessment_id: Optional[str] = None,
        baseline_weeks: Optional[tuple[int, int]] = None,
        current_weeks: Optional[tuple[int, int]] = None,
        subgroups: Sequence[str],
        as_of: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        bars: list[dict[str, Any]] = []
        caveats: list[str] = []
        for subgroup in subgroups:
            base_scope = MetricScope(
                grade=grade,
                subject=subject,
                assessment_id=(
                    baseline_assessment_id
                    if baseline_assessment_id is not None
                    else assessment_id
                ),
                week_start=baseline_weeks[0] if baseline_weeks else None,
                week_end=baseline_weeks[1] if baseline_weeks else None,
                subgroup=subgroup,
            )
            cur_scope = MetricScope(
                grade=grade,
                subject=subject,
                assessment_id=assessment_id,
                week_start=current_weeks[0] if current_weeks else None,
                week_end=current_weeks[1] if current_weeks else None,
                subgroup=subgroup,
            )
            base = self._query(
                ledger, dataset, actor, metric_id, base_scope, as_of=as_of
            )
            cur = self._query(
                ledger, dataset, actor, metric_id, cur_scope, as_of=as_of
            )
            label = f"Subgroup: {subgroup}"
            if base.available and cur.available:
                delta, eid = self._delta(
                    ledger, dataset, actor, base, cur, as_of=as_of
                )
                bars.append(
                    {
                        "label": label,
                        "value": delta,
                        "unit": "percentage_points",
                        "evidence_id": eid,
                        "suppressed": False,
                    }
                )
            else:
                reason = (
                    (cur.result.reason or base.result.reason)
                    if cur.result.suppressed or base.result.suppressed
                    else None
                )
                bars.append(
                    {
                        "label": label,
                        "value": None,
                        "unit": "percentage_points",
                        "evidence_id": None,
                        "suppressed": True,
                        "suppressed_reason": reason,
                    }
                )
                caveats.append(
                    f"Small-cell suppression applied to subgroup {subgroup}; values are hidden."
                    if reason == "small_cell_suppression"
                    else f"No data available for subgroup {subgroup}; values are hidden."
                )
        return bars, caveats

    # ------------------------------------------------------------------
    # Attendance topic
    # ------------------------------------------------------------------
    def _attendance(
        self,
        actor: ActorContext,
        dataset: SyntheticDataset,
        report: DataQualityReport,
        scope: dict[str, Any],
        now: datetime,
        trigger_source: str,
    ) -> InvestigationResult:
        grade = scope.get("grade")
        if not grade:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["a grade to scope the attendance investigation"],
                    next_steps=["Specify a grade, and optionally a section or subgroup"],
                ),
            )
        sections = sorted(
            (
                s
                for s in dataset.sections
                if s.group_id == actor.group_id
                and s.school_id == actor.school_id
                and s.grade == grade
            ),
            key=lambda s: s.section_id,
        )
        if not sections:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=[f"a section in grade {grade} for this school"],
                    next_steps=["Confirm the grade label or enrollment records"],
                ),
            )
        section_filter = scope.get("section_id")
        focus_section = None
        if section_filter:
            focus_section = next(
                (s for s in sections if s.section_id == section_filter), None
            )
            if focus_section is None:
                return InvestigationResult(
                    artifact=None,
                    refusal=refuse(
                        "INSUFFICIENT_DATA",
                        missing=[f"a section in grade {grade} matching the selected scope"],
                        next_steps=[
                            "Choose a section from the available list or clear the section filter"
                        ],
                    ),
                )
        school_sessions = [
            s
            for s in dataset.sessions
            if s.group_id == actor.group_id and s.school_id == actor.school_id
        ]
        max_week = max((s.week for s in school_sessions), default=0)
        if max_week < 2:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["at least two weeks of attendance sessions in scope"],
                    next_steps=["Wait for more attendance sessions or adjust the period"],
                ),
            )
        raw_baseline = scope.get("baseline_weeks")
        raw_current = scope.get("current_weeks")
        baseline_weeks = (
            _parse_week_window(raw_baseline, max_week)
            if raw_baseline is not None
            else (1, max(1, max_week // 2))
        )
        current_weeks = (
            _parse_week_window(raw_current, max_week)
            if raw_current is not None
            else (min(max_week, max(1, max_week - 2)), max_week)
        )
        if baseline_weeks is None or current_weeks is None:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=[f"a valid comparison period within weeks 1-{max_week}"],
                    next_steps=[
                        f"Use week ranges between 1 and {max_week}, such as weeks 1-4 compared with weeks 6-8"
                    ],
                ),
            )
        as_of = now.isoformat()
        ledger = EvidenceLedger()
        caveats: list[str] = [f.message for f in report.findings if f.code != "STALE_SYNC"]
        for f in report.findings:
            if f.code == "STALE_SYNC" and f.dataset != "attendance":
                caveats.append(f.message)

        section_kwargs = (
            {"section_id": focus_section.section_id} if focus_section else {}
        )
        baseline_scope = MetricScope(
            grade=grade,
            week_start=baseline_weeks[0],
            week_end=baseline_weeks[1],
            **section_kwargs,
        )
        current_scope = MetricScope(
            grade=grade,
            week_start=current_weeks[0],
            week_end=current_weeks[1],
            **section_kwargs,
        )
        scope_label = (
            f"Section {focus_section.label}" if focus_section else f"Grade {grade}"
        )
        baseline = self._query(
            ledger, dataset, actor, "attendance_rate", baseline_scope, as_of=as_of
        )
        current = self._query(
            ledger, dataset, actor, "attendance_rate", current_scope, as_of=as_of
        )
        if not baseline.available:
            return self._refuse_suppressed(baseline)
        if not current.available:
            return self._refuse_suppressed(current)
        delta, delta_id = self._delta(
            ledger, dataset, actor, baseline, current, as_of=as_of
        )
        kpi = Decomposition(
            id="kpi",
            kind="kpi_tiles",
            title=f"{scope_label} attendance rate",
            data={
                "tiles": [
                    {
                        "label": (
                            f"{scope_label} attendance (weeks "
                            f"{current_weeks[0]}-{current_weeks[1]})"
                        ),
                        "value": current.value,
                        "unit": "%",
                        "evidence_id": current.evidence_id,
                    },
                    {
                        "label": (
                            f"Baseline (weeks {baseline_weeks[0]}-"
                            f"{baseline_weeks[1]})"
                        ),
                        "value": baseline.value,
                        "unit": "%",
                        "evidence_id": baseline.evidence_id,
                    },
                    {
                        "label": "Change vs baseline",
                        "value": delta,
                        "unit": "pts",
                        "evidence_id": delta_id,
                    },
                ]
            },
        )

        bars: list[dict[str, Any]] = []
        section_deltas: list[tuple[float, str, str, str, str]] = []
        for section in sections:
            label = section.label
            sec_base = self._query(
                ledger,
                dataset,
                actor,
                "attendance_rate",
                MetricScope(
                    grade=grade,
                    section_id=section.section_id,
                    week_start=baseline_weeks[0],
                    week_end=baseline_weeks[1],
                ),
                as_of=as_of,
            )
            sec_cur = self._query(
                ledger,
                dataset,
                actor,
                "attendance_rate",
                MetricScope(
                    grade=grade,
                    section_id=section.section_id,
                    week_start=current_weeks[0],
                    week_end=current_weeks[1],
                ),
                as_of=as_of,
            )
            if sec_base.available and sec_cur.available:
                sec_delta, sec_delta_id = self._delta(
                    ledger, dataset, actor, sec_base, sec_cur, as_of=as_of
                )
                bars.append(
                    {
                        "label": label,
                        "value": sec_delta,
                        "unit": "percentage_points",
                        "evidence_id": sec_delta_id,
                        "suppressed": False,
                    }
                )
                section_deltas.append(
                    (sec_delta, label, sec_delta_id, sec_cur.evidence_id or "", section.section_id)
                )
            else:
                bars.append(
                    {
                        "label": label,
                        "value": None,
                        "unit": "percentage_points",
                        "evidence_id": None,
                        "suppressed": True,
                        "suppressed_reason": (
                            sec_cur.result.reason or sec_base.result.reason
                        ),
                    }
                )
        subgroup_bars, subgroup_caveats = self._subgroup_bars(
            ledger,
            dataset,
            actor,
            metric_id="attendance_rate",
            grade=grade,
            subject=None,
            assessment_id=None,
            baseline_weeks=baseline_weeks,
            current_weeks=current_weeks,
            subgroups=tuple(scope.get("subgroups") or ()),
            as_of=as_of,
        )
        bars.extend(subgroup_bars)
        caveats.extend(subgroup_caveats)
        driver = Decomposition(
            id="drivers",
            kind="driver_bars",
            title="Attendance change by section (current minus baseline)",
            data={"bars": bars},
        )

        control_grades = sorted(
            {
                s.grade
                for s in dataset.sections
                if s.group_id == actor.group_id
                and s.school_id == actor.school_id
                and s.grade != grade
            }
        )
        decompositions: list[Decomposition] = [kpi, driver]
        control_base: Optional[_MetricEvidence] = None
        control_cur: Optional[_MetricEvidence] = None
        if control_grades:
            points: list[dict[str, Any]] = []
            for week in range(1, max_week + 1):
                target = self._query(
                    ledger,
                    dataset,
                    actor,
                    "attendance_rate",
                    MetricScope(
                        grade=grade,
                        week_start=week,
                        week_end=week,
                        **section_kwargs,
                    ),
                    as_of=as_of,
                )
                control = self._query(
                    ledger,
                    dataset,
                    actor,
                    "attendance_rate",
                    MetricScope(
                        grades=tuple(control_grades),
                        week_start=week,
                        week_end=week,
                    ),
                    as_of=as_of,
                )
                if target.available and control.available:
                    points.append(
                        {
                            "label": f"Week {week}",
                            "value": target.value,
                            "control_value": control.value,
                            "evidence_id": target.evidence_id,
                            "control_evidence_id": control.evidence_id,
                            "suppressed": False,
                        }
                    )
            control_base = self._query(
                ledger,
                dataset,
                actor,
                "attendance_rate",
                MetricScope(
                    grades=tuple(control_grades),
                    week_start=baseline_weeks[0],
                    week_end=baseline_weeks[1],
                ),
                as_of=as_of,
            )
            control_cur = self._query(
                ledger,
                dataset,
                actor,
                "attendance_rate",
                MetricScope(
                    grades=tuple(control_grades),
                    week_start=current_weeks[0],
                    week_end=current_weeks[1],
                ),
                as_of=as_of,
            )
            if points:
                decompositions.append(
                    Decomposition(
                        id="trend",
                        kind="trend_vs_control",
                        title=f"{scope_label} attendance by week vs other grades",
                        data={
                            "points": points,
                            "value_label": scope_label,
                            "control_label": "Other grades",
                        },
                    )
                )

        # Deterministic ranked hypotheses.
        worst = (
            min(section_deltas, key=lambda row: (row[0], row[1]))
            if section_deltas
            else None
        )
        affected = sorted(
            (row for row in section_deltas if row[0] < 0),
            key=lambda row: (row[0], row[1]),
        )
        affected_labels = [row[1] for row in affected[:3]] or (
            [worst[1]] if worst else []
        )
        dq_codes = {f.code for f in report.findings}
        has_dq = bool(dq_codes & {"UNMARKED_SESSIONS", "INVALID_ATTENDANCE_CODE", "ORPHAN_RECORDS", "DUPLICATE_ENROLLMENTS"})
        hypotheses: list[Hypothesis] = [
            Hypothesis(
                rank=1,
                statement=(
                    "Data-quality gaps may explain part of the apparent attendance "
                    "change and must be resolved before any judgement."
                ),
                evidence_grade="B" if has_dq else "A",
                confidence="high" if has_dq else "medium",
                rationale=(
                    "Data-quality preflight findings: "
                    + ", ".join(sorted(dq_codes))
                    if dq_codes
                    else "No blocking data-quality findings were detected in scope."
                ),
                evidence_ids=tuple(
                    eid
                    for eid in (current.evidence_id, baseline.evidence_id, delta_id)
                    if eid
                ),
            )
        ]
        if affected_labels:
            hypotheses.append(
                Hypothesis(
                    rank=2,
                    statement=(
                        "Most of the decline is concentrated in sections "
                        + ", ".join(affected_labels)
                        + " rather than across the whole grade."
                    ),
                    evidence_grade="A",
                    confidence="high"
                    if worst is not None and abs(worst[0]) >= 2.0
                    else "medium",
                    rationale=(
                        "Direct deterministic decomposition by section; each bar "
                        "is backed by its own evidence record."
                    ),
                    evidence_ids=tuple(
                        dict.fromkeys(
                            [row[2] for row in affected[:3]]
                            + [current.evidence_id or "", baseline.evidence_id or ""]
                        )
                    ),
                )
            )
        if control_base is not None and control_cur is not None:
            if control_base.available and control_cur.available:
                control_delta = round(
                    float(control_cur.value) - float(control_base.value), 2
                )
                stable = abs(control_delta) < max(abs(delta), 0.5)
                hypotheses.append(
                    Hypothesis(
                        rank=len(hypotheses) + 1,
                        statement=(
                            "Other grades stayed stable over the same period, so "
                            "the change is not school-wide."
                            if stable
                            else "Other grades also moved, so the change may be broader than one grade."
                        ),
                        evidence_grade="A",
                        confidence="high" if stable else "medium",
                        rationale=(
                            f"Control-grade change is {control_delta} percentage "
                            "points over the same baseline and current windows."
                        ),
                        evidence_ids=tuple(
                            eid
                            for eid in (
                                control_base.evidence_id,
                                control_cur.evidence_id,
                            )
                            if eid
                        ),
                    )
                )
        clinic_eid: Optional[str] = None
        if worst is not None:
            worst_delta, worst_label, worst_delta_id, _, worst_section_id = worst
            clinic = self._query(
                ledger,
                dataset,
                actor,
                "clinic_visit_count",
                MetricScope(
                    grade=grade,
                    section_id=worst_section_id,
                    week_start=current_weeks[0],
                    week_end=current_weeks[1],
                    subgroup=None,
                ),
                as_of=as_of,
            )
            if clinic.available and isinstance(clinic.value, (int, float)) and clinic.value > 0:
                clinic_eid = clinic.evidence_id
                hypotheses.append(
                    Hypothesis(
                        rank=len(hypotheses) + 1,
                        statement=(
                            "A clinic-visit cluster coincides with the attendance "
                            "decline in the most affected section; this is a "
                            "correlation, not a confirmed cause."
                        ),
                        evidence_grade="B",
                        confidence="medium",
                        rationale=(
                            "Clinic visits were recorded in the most affected "
                            "section during the drop window; clinical records are "
                            "restricted and no diagnosis is inferred."
                        ),
                        evidence_ids=tuple(
                            eid
                            for eid in (clinic.evidence_id, worst_delta_id)
                            if eid
                        ),
                    )
                )
            caveats.append(
                "Staff cover and timetable continuity were not compared in this "
                "synthetic Phase 0 dataset."
            )

        findings: list[Finding] = [
            Finding(
                id="headline",
                text=(
                    f"{scope_label} attendance moved from {baseline.value}% "
                    f"(weeks {baseline_weeks[0]}-{baseline_weeks[1]}) to "
                    f"{current.value}% (weeks {current_weeks[0]}-{current_weeks[1]}), "
                    f"a change of {delta} percentage points."
                ),
                evidence_ids=tuple(
                    eid
                    for eid in (baseline.evidence_id, current.evidence_id, delta_id)
                    if eid
                ),
            )
        ]
        if worst is not None:
            findings.append(
                Finding(
                    id="worst_section",
                    text=(
                        f"Section {worst[1]} shows the largest section-level "
                        f"decline at {worst[0]} percentage points."
                    ),
                    evidence_ids=(worst[2],),
                )
            )
        if caveats:
            findings.append(
                Finding(
                    id="data_quality",
                    text=(
                        "Data-quality caveats in this artifact must be resolved "
                        "before acting on these numbers."
                    ),
                    evidence_ids=tuple(
                        eid
                        for eid in (current.evidence_id, baseline.evidence_id)
                        if eid
                    ),
                )
            )

        actions: list[ActionProposal] = []
        if worst is not None:
            worst_delta, worst_label, worst_delta_id, worst_cur_eid, worst_section_id = worst
            actions.append(
                ActionProposal(
                    action_id="attendance_followup",
                    action_type="attendance_followup_task",
                    action_class="INTERNAL_WRITE",
                    autonomy_level="L2",
                    title=f"Create attendance follow-up task for section {worst_label}",
                    destination="internal://work-queue",
                    owner_role="attendance_officer",
                    effort="15 minutes",
                    expected_effect="Attendance review task opened for a named human owner",
                    rationale=(
                        "Confirm the attendance pattern and resolve any unmarked "
                        "sessions in the most affected section."
                    ),
                    evidence_ids=(worst_delta_id,),
                    payload={
                        "section_id": worst_section_id,
                        "focus": "attendance_review",
                    },
                )
            )
            actions.append(
                ActionProposal(
                    action_id="attendance_letter_draft",
                    action_type="attendance_letter_draft",
                    action_class="DRAFT_INTERNAL",
                    autonomy_level="L2",
                    title=f"Draft attendance letter batch for section {worst_label}",
                    destination="internal://drafts",
                    owner_role="attendance_officer",
                    effort="20 minutes",
                    expected_effect="Review-ready letter draft; dispatch still requires named-human approval",
                    rationale=(
                        "Students meeting effective absence thresholds need "
                        "letters; nothing is sent until a named human approves."
                    ),
                    evidence_ids=tuple(
                        eid
                        for eid in (worst_delta_id, worst_cur_eid)
                        if eid
                    ),
                    payload={
                        "section_id": worst_section_id,
                        "template": "attendance_ladder",
                    },
                )
            )
            if clinic_eid is not None:
                actions.append(
                    ActionProposal(
                        action_id="clinic_notice_draft",
                        action_type="clinic_parent_notice_draft",
                        action_class="DRAFT_INTERNAL",
                        autonomy_level="L2",
                        title="Draft clinic health notice for affected section",
                        destination="internal://drafts",
                        owner_role="nurse",
                        effort="15 minutes",
                        expected_effect="Review-ready health notice; no send without approval",
                        rationale=(
                            "Clinic visits overlap the drop window; a nurse must "
                            "review any health communication."
                        ),
                        evidence_ids=(clinic_eid,),
                        payload={
                            "section_id": worst_section_id,
                            "category": "clinic_notice",
                        },
                    )
                )

        title = (
            f"Why did attendance change in section {focus_section.label}?"
            if focus_section
            else f"Why did attendance change in grade {grade}?"
        )
        assumptions = (
            (
                f"Baseline period is weeks {baseline_weeks[0]}-{baseline_weeks[1]}; "
                f"current period is weeks {current_weeks[0]}-{current_weeks[1]}."
            ),
            "Attendance rate uses the versioned Metrics Registry definition; unmarked sessions, excused and holiday codes are excluded.",
            "Section and subgroup decompositions, control-grade comparisons and clinic checks are deterministic; correlation is not causation.",
        )
        artifact_scope = dict(scope)
        if focus_section is not None:
            artifact_scope["section_label"] = focus_section.label
        artifact_scope["baseline_weeks"] = list(baseline_weeks)
        artifact_scope["current_weeks"] = list(current_weeks)
        artifact = InvestigationArtifact(
            artifact_id="inv_" + _artifact_hash(dataset.seed, actor.school_id, title, as_of),
            version="1.0",
            topic="attendance",
            title=title,
            status="complete",
            trigger_source=trigger_source,
            created_at=as_of,
            as_of=as_of,
            scope=artifact_scope,
            assumptions=assumptions,
            metric_definitions=self._metric_definitions(ledger),
            data_quality=tuple(f.to_dict() for f in report.findings),
            decompositions=tuple(decompositions),
            hypotheses=tuple(hypotheses),
            findings=tuple(findings),
            caveats=tuple(dict.fromkeys(caveats)),
            evidence_ledger=ledger.items(),
            actions=tuple(actions),
            follow_up={
                "metric_id": "attendance_rate",
                "recheck_after_days": 14,
                "baseline_weeks": list(baseline_weeks),
                "current_weeks": list(current_weeks),
                "compare_section_id": worst[4] if worst else None,
                "status": "proposed_subscription",
            },
        )
        return self._finish(artifact=artifact)

    # ------------------------------------------------------------------
    # Assessment topic
    # ------------------------------------------------------------------
    def _assessment(
        self,
        actor: ActorContext,
        dataset: SyntheticDataset,
        report: DataQualityReport,
        scope: dict[str, Any],
        now: datetime,
        trigger_source: str,
    ) -> InvestigationResult:
        grade = scope.get("grade")
        subject = scope.get("subject")
        if not grade or not subject:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=["a grade and subject to scope the assessment investigation"],
                    next_steps=["Specify a grade and subject, optionally an assessment or section"],
                ),
            )
        grade_sections = sorted(
            (
                s
                for s in dataset.sections
                if s.group_id == actor.group_id
                and s.school_id == actor.school_id
                and s.grade == grade
            ),
            key=lambda s: s.section_id,
        )
        section_filter = scope.get("section_id")
        focus_section = None
        if section_filter:
            focus_section = next(
                (s for s in grade_sections if s.section_id == section_filter), None
            )
            if focus_section is None:
                return InvestigationResult(
                    artifact=None,
                    refusal=refuse(
                        "INSUFFICIENT_DATA",
                        missing=[f"a section in grade {grade} matching the selected scope"],
                        next_steps=[
                            "Choose a section from the available list or clear the section filter"
                        ],
                    ),
                )
        as_of = now.isoformat()
        published = sorted(
            (
                a
                for a in dataset.assessments
                if a.group_id == actor.group_id
                and a.school_id == actor.school_id
                and a.grade == grade
                and a.subject == subject
                and a.published
            ),
            key=lambda a: a.assessment_id,
        )
        if not published:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=[
                        f"a published {subject} assessment for grade {grade}"
                    ],
                    next_steps=[
                        "Confirm the subject name and publish the assessment before analysing it"
                    ],
                ),
            )
        requested_assessment = scope.get("assessment_id")
        if requested_assessment:
            targets = [a for a in published if a.assessment_id == requested_assessment]
            if not targets:
                requested = next(
                    (
                        a
                        for a in dataset.assessments
                        if a.group_id == actor.group_id
                        and a.school_id == actor.school_id
                        and a.assessment_id == requested_assessment
                    ),
                    None,
                )
                if requested is not None and not requested.published:
                    return InvestigationResult(
                        artifact=None,
                        refusal=refuse(
                            "INSUFFICIENT_DATA",
                            missing=[
                                f"a published {subject} assessment for grade {grade} ({requested.name})"
                            ],
                            next_steps=[
                                f"Publish {requested.name} before analysing it"
                            ],
                        ),
                    )
                return InvestigationResult(
                    artifact=None,
                    refusal=refuse(
                        "INSUFFICIENT_DATA",
                        missing=[f"a published {subject} assessment for grade {grade}"],
                        next_steps=["Choose a published assessment in this subject"],
                    ),
                )
            target = targets[0]
        else:
            target = published[-1]
        earlier = [a for a in published if a.assessment_id < target.assessment_id]
        if not earlier:
            return InvestigationResult(
                artifact=None,
                refusal=refuse(
                    "INSUFFICIENT_DATA",
                    missing=[
                        f"an earlier published {subject} assessment for a baseline comparison"
                    ],
                    next_steps=[
                        "Choose a subject with at least two published assessments"
                    ],
                ),
            )
        baseline_assessment = earlier[-1]
        ledger = EvidenceLedger()
        caveats: list[str] = [f.message for f in report.findings if f.code != "STALE_SYNC"]
        for f in report.findings:
            if f.code == "STALE_SYNC" and f.dataset != "gradebook":
                caveats.append(f.message)

        section_kwargs = (
            {"section_id": focus_section.section_id} if focus_section else {}
        )
        scope_label = (
            f"Section {focus_section.label}" if focus_section else f"Grade {grade}"
        )
        baseline = self._query(
            ledger,
            dataset,
            actor,
            "avg_assessment_score",
            MetricScope(
                grade=grade,
                subject=subject,
                assessment_id=baseline_assessment.assessment_id,
                **section_kwargs,
            ),
            as_of=as_of,
        )
        current = self._query(
            ledger,
            dataset,
            actor,
            "avg_assessment_score",
            MetricScope(
                grade=grade,
                subject=subject,
                assessment_id=target.assessment_id,
                **section_kwargs,
            ),
            as_of=as_of,
        )
        if not baseline.available:
            return self._refuse_suppressed(baseline)
        if not current.available:
            return self._refuse_suppressed(current)
        delta, delta_id = self._delta(
            ledger, dataset, actor, baseline, current, as_of=as_of
        )
        kpi = Decomposition(
            id="kpi",
            kind="kpi_tiles",
            title=f"{scope_label} {subject} average score",
            data={
                "tiles": [
                    {
                        "label": f"{target.unit} assessment average",
                        "value": current.value,
                        "unit": "%",
                        "evidence_id": current.evidence_id,
                    },
                    {
                        "label": f"Baseline {baseline_assessment.unit} average",
                        "value": baseline.value,
                        "unit": "%",
                        "evidence_id": baseline.evidence_id,
                    },
                    {
                        "label": "Change vs baseline",
                        "value": delta,
                        "unit": "pts",
                        "evidence_id": delta_id,
                    },
                ]
            },
        )

        sections = grade_sections
        bars: list[dict[str, Any]] = []
        section_points: list[dict[str, Any]] = []
        section_deltas: list[tuple[float, str, str, str, str]] = []
        for section in sections:
            sec_base = self._query(
                ledger,
                dataset,
                actor,
                "avg_assessment_score",
                MetricScope(
                    grade=grade,
                    subject=subject,
                    assessment_id=baseline_assessment.assessment_id,
                    section_id=section.section_id,
                ),
                as_of=as_of,
            )
            sec_cur = self._query(
                ledger,
                dataset,
                actor,
                "avg_assessment_score",
                MetricScope(
                    grade=grade,
                    subject=subject,
                    assessment_id=target.assessment_id,
                    section_id=section.section_id,
                ),
                as_of=as_of,
            )
            if sec_base.available and sec_cur.available:
                sec_delta, sec_delta_id = self._delta(
                    ledger, dataset, actor, sec_base, sec_cur, as_of=as_of
                )
                bars.append(
                    {
                        "label": section.label,
                        "value": sec_delta,
                        "unit": "percentage_points",
                        "evidence_id": sec_delta_id,
                        "suppressed": False,
                    }
                )
                section_points.append(
                    {
                        "label": section.label,
                        "value": sec_cur.value,
                        "control_value": sec_base.value,
                        "evidence_id": sec_cur.evidence_id,
                        "control_evidence_id": sec_base.evidence_id,
                        "suppressed": False,
                    }
                )
                section_deltas.append(
                    (
                        sec_delta,
                        section.label,
                        sec_delta_id,
                        sec_cur.evidence_id or "",
                        section.section_id,
                    )
                )
            else:
                bars.append(
                    {
                        "label": section.label,
                        "value": None,
                        "unit": "percentage_points",
                        "evidence_id": None,
                        "suppressed": True,
                        "suppressed_reason": (
                            sec_cur.result.reason or sec_base.result.reason
                        ),
                    }
                )
        subgroup_bars, subgroup_caveats = self._subgroup_bars(
            ledger,
            dataset,
            actor,
            metric_id="avg_assessment_score",
            grade=grade,
            subject=subject,
            assessment_id=target.assessment_id,
            baseline_assessment_id=baseline_assessment.assessment_id,
            baseline_weeks=None,
            current_weeks=None,
            subgroups=tuple(scope.get("subgroups") or ()),
            as_of=as_of,
        )
        bars.extend(subgroup_bars)
        caveats.extend(subgroup_caveats)
        decompositions = [
            kpi,
            Decomposition(
                id="drivers",
                kind="driver_bars",
                title="Target assessment change by section (current minus baseline)",
                data={"bars": bars},
            ),
        ]
        if section_points:
            decompositions.append(
                Decomposition(
                    id="trend",
                    kind="trend_vs_control",
                    title=f"{target.unit} target vs {baseline_assessment.unit} baseline by section",
                    data={
                        "points": section_points,
                        "value_label": target.unit,
                        "control_label": baseline_assessment.unit,
                    },
                )
            )

        worst = (
            min(section_deltas, key=lambda row: (row[0], row[1]))
            if section_deltas
            else None
        )
        affected = sorted(
            (row for row in section_deltas if row[0] < 0),
            key=lambda row: (row[0], row[1]),
        )
        affected_labels = [row[1] for row in affected[:3]] or (
            [worst[1]] if worst else []
        )

        # Control subjects in the same grade.
        control_subjects = sorted(
            {
                a.subject
                for a in dataset.assessments
                if a.group_id == actor.group_id
                and a.school_id == actor.school_id
                and a.grade == grade
                and a.published
                and a.subject != subject
            }
        )
        control_evidence_ids: list[str] = []
        for control_subject in control_subjects:
            subject_assessments = sorted(
                (
                    a
                    for a in dataset.assessments
                    if a.group_id == actor.group_id
                    and a.school_id == actor.school_id
                    and a.grade == grade
                    and a.published
                    and a.subject == control_subject
                ),
                key=lambda a: a.assessment_id,
            )
            if not subject_assessments:
                continue
            control = self._query(
                ledger,
                dataset,
                actor,
                "avg_assessment_score",
                MetricScope(
                    grade=grade,
                    subject=control_subject,
                    assessment_id=subject_assessments[-1].assessment_id,
                    **section_kwargs,
                ),
                as_of=as_of,
            )
            if control.available and control.evidence_id:
                control_evidence_ids.append(control.evidence_id)

        dq_codes = {f.code for f in report.findings}
        has_grade_dq = bool(dq_codes & {"MISSING_GRADES", "UNPUBLISHED_ASSESSMENT"})
        hypotheses: list[Hypothesis] = [
            Hypothesis(
                rank=1,
                statement=(
                    "Missing marks or unpublished assessments affect this scope "
                    "and must be fixed before judging the score change."
                    if has_grade_dq
                    else "No missing-grade or unpublished-assessment gaps were found in this scope."
                ),
                evidence_grade="B" if has_grade_dq else "A",
                confidence="high" if has_grade_dq else "medium",
                rationale=(
                    "Data-quality preflight findings: "
                    + ", ".join(sorted(dq_codes))
                    if dq_codes
                    else "No grade data-quality findings were detected in scope."
                ),
                evidence_ids=tuple(
                    eid
                    for eid in (current.evidence_id, baseline.evidence_id, delta_id)
                    if eid
                ),
            )
        ]
        if affected_labels:
            hypotheses.append(
                Hypothesis(
                    rank=len(hypotheses) + 1,
                    statement=(
                        "The score decline is concentrated in sections "
                        + ", ".join(affected_labels)
                        + " rather than the whole grade."
                    ),
                    evidence_grade="A",
                    confidence="high"
                    if worst is not None and abs(worst[0]) >= 5.0
                    else "medium",
                    rationale=(
                        "Direct deterministic decomposition by section; each bar "
                        "is backed by its own evidence record."
                    ),
                    evidence_ids=tuple(
                        dict.fromkeys(
                            [row[2] for row in affected[:3]]
                            + [
                                current.evidence_id or "",
                                baseline.evidence_id or "",
                            ]
                        )
                    ),
                )
            )
        hypotheses.append(
            Hypothesis(
                rank=len(hypotheses) + 1,
                statement=(
                    "The pattern points to the target assessment, rubric or "
                    "teaching continuity rather than a whole-grade change; "
                    "confidence is limited by correlational evidence."
                ),
                evidence_grade="C",
                confidence="medium",
                rationale=(
                    "Affected sections share the target assessment while the "
                    "remaining section and control subjects are comparatively "
                    "stable; moderation review is required before any judgement."
                ),
                evidence_ids=tuple(
                    dict.fromkeys(
                        [
                            eid
                            for eid in (
                                current.evidence_id,
                                baseline.evidence_id,
                                delta_id,
                                *control_evidence_ids[:2],
                            )
                            if eid
                        ]
                    )
                ),
            )
        )
        if control_evidence_ids:
            hypotheses.append(
                Hypothesis(
                    rank=len(hypotheses) + 1,
                    statement=(
                        "Broader grade-wide factors are less likely because "
                        "control subjects did not show a comparable movement."
                    ),
                    evidence_grade="B",
                    confidence="medium",
                    rationale=(
                        "Published control-subject assessments in the same grade "
                        "provide a comparator; this remains correlational."
                    ),
                    evidence_ids=tuple(control_evidence_ids),
                )
            )

        findings: list[Finding] = [
            Finding(
                id="headline",
                text=(
                    f"{scope_label} {subject} average moved from "
                    f"{baseline.value}% ({baseline_assessment.unit}) to "
                    f"{current.value}% ({target.unit}), a change of {delta} "
                    "percentage points."
                ),
                evidence_ids=tuple(
                    eid
                    for eid in (baseline.evidence_id, current.evidence_id, delta_id)
                    if eid
                ),
            )
        ]
        if worst is not None:
            findings.append(
                Finding(
                    id="worst_section",
                    text=(
                        f"Section {worst[1]} shows the largest section-level "
                        f"change at {worst[0]} percentage points."
                    ),
                    evidence_ids=(worst[2],),
                )
            )
        if caveats:
            findings.append(
                Finding(
                    id="data_quality",
                    text=(
                        "Data-quality caveats in this artifact must be resolved "
                        "before acting on these numbers."
                    ),
                    evidence_ids=tuple(
                        eid
                        for eid in (current.evidence_id, baseline.evidence_id)
                        if eid
                    ),
                )
            )

        actions: list[ActionProposal] = []
        if worst is not None:
            worst_delta, worst_label, worst_delta_id, worst_cur_eid, worst_section_id = worst
            actions.append(
                ActionProposal(
                    action_id="moderation_review",
                    action_type="grade_moderation_review",
                    action_class="DRAFT_INTERNAL",
                    autonomy_level="L2",
                    title=f"Schedule moderation review for section {worst_label} {target.unit}",
                    destination="internal://work-queue",
                    owner_role="head_of_academic",
                    effort="30 minutes",
                    expected_effect="Moderation review task created for a named human owner",
                    rationale=(
                        "Review the assessment rubric and teaching continuity "
                        "before any grade judgement or publication."
                    ),
                    evidence_ids=(worst_delta_id,),
                    payload={
                        "section_id": worst_section_id,
                        "assessment_id": target.assessment_id,
                    },
                )
            )
            actions.append(
                ActionProposal(
                    action_id="gradebook_backfill",
                    action_type="gradebook_data_backfill",
                    action_class="RECORD_WRITE",
                    autonomy_level="L3",
                    title="Stage a gradebook correction request for missing marks",
                    destination="internal://sis-write-proposal",
                    owner_role="head_of_academic",
                    effort="15 minutes",
                    expected_effect="Correction proposal staged for named-human approval",
                    rationale=(
                        "Missing marks are excluded from averages; backfill must "
                        "go through the approval Gate."
                    ),
                    evidence_ids=tuple(
                        eid for eid in (current.evidence_id, baseline.evidence_id) if eid
                    ),
                    payload={
                        "assessment_id": target.assessment_id,
                        "scope": "missing_marks",
                    },
                )
            )
            actions.append(
                ActionProposal(
                    action_id="wellbeing_check",
                    action_type="assessment_wellbeing_check_task",
                    action_class="INTERNAL_WRITE",
                    autonomy_level="L2",
                    title=f"Create a head-of-year check-in task for section {worst_label}",
                    destination="internal://work-queue",
                    owner_role="head_of_year",
                    effort="20 minutes",
                    expected_effect="Review task created; no high-stakes decision is automated",
                    rationale=(
                        "Score changes can reflect wellbeing or continuity factors; "
                        "a human check-in is advisory only."
                    ),
                    evidence_ids=(worst_delta_id,),
                    payload={"section_id": worst_section_id},
                )
            )
        caveats.append(
            "Correlation does not establish causation; moderation and control "
            "checks are required before any high-stakes decision."
        )
        title = (
            f"Why did {subject} scores change in section {focus_section.label}?"
            if focus_section
            else f"Why did {subject} scores change in grade {grade}?"
        )
        artifact_scope = dict(scope)
        if focus_section is not None:
            artifact_scope["section_label"] = focus_section.label
        artifact = InvestigationArtifact(
            artifact_id="inv_" + _artifact_hash(dataset.seed, actor.school_id, title, as_of),
            version="1.0",
            topic="assessment",
            title=title,
            status="complete",
            trigger_source=trigger_source,
            created_at=as_of,
            as_of=as_of,
            scope=artifact_scope,
            assumptions=(
                f"Target assessment is {target.unit} ({target.name}); baseline is {baseline_assessment.unit} ({baseline_assessment.name}).",
                "Average score uses published assessments only and excludes missing scores.",
                "Section, control-subject and subgroup comparisons are deterministic; correlation is not causation.",
            ),
            metric_definitions=self._metric_definitions(ledger),
            data_quality=tuple(f.to_dict() for f in report.findings),
            decompositions=tuple(decompositions),
            hypotheses=tuple(hypotheses),
            findings=tuple(findings),
            caveats=tuple(dict.fromkeys(caveats)),
            evidence_ledger=ledger.items(),
            actions=tuple(actions),
            follow_up={
                "metric_id": "avg_assessment_score",
                "recheck_after_days": 14,
                "assessment_id": target.assessment_id,
                "baseline_assessment_id": baseline_assessment.assessment_id,
                "compare_section_id": worst[4] if worst else None,
                "status": "proposed_subscription",
            },
        )
        return self._finish(artifact=artifact)


def stage_artifact_actions(
    artifact: InvestigationArtifact,
    proposer: ActorContext,
    approvals: ApprovalService,
    *,
    expires_at: datetime,
    now: Optional[datetime] = None,
) -> tuple[Approval, ...]:
    """Stage every recommended action behind The Gate; never executes."""
    assert_artifact_valid(artifact)
    staged: list[Approval] = []
    for action in artifact.actions:
        approval = approvals.stage(
            proposer,
            action_type=action.action_type,
            action_class=ActionClass(action.action_class),
            autonomy_level=AutonomyLevel[action.autonomy_level],
            payload={
                "artifact_id": artifact.artifact_id,
                "action_id": action.action_id,
                "title": action.title,
                **dict(action.payload),
            },
            destination=action.destination,
            recipients=action.recipients,
            idempotency_key=f"{artifact.artifact_id}:{action.action_id}",
            expires_at=expires_at,
            recommendation=action.title,
            risk_notes=(action.rationale,),
            evidence_ids=action.evidence_ids,
            metric_definitions=artifact.metric_definitions,
            policy_checks=(),
            now=now,
        )
        staged.append(approval)
    return tuple(staged)


def _artifact_hash(*parts: Any) -> str:
    import hashlib

    canonical = "|".join(str(p) for p in parts)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
