"""Phase 4 P4.2 advanced analytics contracts.

All models here are deterministic, synthetic-scope planning aids.  Forecasts
and early-warning signals are advisory only and require named-human review;
no automated high-stakes decision is staged or executed.  Fairness and
small-cell views suppress cells under the configured threshold so no student
or staff member can be re-identified, and mock inspection answers cite live
policy snapshots plus verified evidence or return a plain-language refusal.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.tenancy import ActorContext
from domain_engines.knowledge.policy_mcp import PolicyMCPClient
from gate.audit import AuditLog

FORECAST_METRICS = ("attendance_rate", "re_enrollment")
REVIEW_DECISIONS = (
    "confirmed_for_support",
    "dismissed",
    "request_more_evidence",
)


class AnalyticsError(ValueError):
    """Invalid analytics input or authorization failure."""

    def __init__(self, message: str, *, code: str = "ANALYTICS_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnalyticsError(f"{name} must be a number", code="INVALID_INPUT")
    number = float(value)
    if not math.isfinite(number):
        raise AnalyticsError(f"{name} must be finite", code="INVALID_INPUT")
    return number


def _check_timezone(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise AnalyticsError("time must be timezone-aware", code="CONFIG_ERROR")
    return ts


@dataclass(frozen=True)
class ForecastResult:
    metric: str
    history: tuple[float, ...]
    horizon: int
    method: str
    points: tuple[Mapping[str, Any], ...]
    slope: float
    caveats: tuple[str, ...]
    model_card: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "history": list(self.history),
            "horizon": self.horizon,
            "method": self.method,
            "points": [dict(point) for point in self.points],
            "slope": self.slope,
            "caveats": list(self.caveats),
            "model_card": dict(self.model_card),
            "advisory_only": True,
            "human_review_required": True,
            "synthetic_only": True,
        }


def _forecast_model_card(metric: str) -> dict[str, Any]:
    return {
        "model_id": f"forecast_{metric}_v1",
        "version": "1.0.0",
        "method": "ordinary-least-squares-linear-trend",
        "intended_use": "Short-horizon planning estimate from a verified synthetic time series.",
        "prohibited_uses": [
            "automated high-stakes decisions",
            "punitive or disciplinary action",
            "publishing unverified figures as official statistics",
        ],
        "human_review_required": True,
        "automated_decision_allowed": False,
        "synthetic_only": True,
    }


def forecast_series(
    metric: str, values: Sequence[float], *, horizon: int = 4
) -> ForecastResult:
    """Deterministic OLS linear-trend forecast with explicit planning caveats."""
    if metric not in FORECAST_METRICS:
        raise AnalyticsError(
            f"unsupported forecast metric: {metric!r}", code="INVALID_INPUT"
        )
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 12:
        raise AnalyticsError("horizon must be an integer between 1 and 12", code="INVALID_INPUT")
    if isinstance(values, (str, bytes)):
        raise AnalyticsError("values must be a numeric sequence", code="INVALID_INPUT")
    history = tuple(_finite_number(v, "value") for v in values)
    if len(history) < 3:
        raise AnalyticsError(
            "At least 3 historical periods are required before a forecast can be shown.",
            code="INSUFFICIENT_DATA",
        )
    for value in history:
        if metric == "attendance_rate" and not 0.0 <= value <= 100.0:
            raise AnalyticsError(
                "attendance_rate values must be between 0 and 100",
                code="INVALID_INPUT",
            )
        if metric == "re_enrollment" and value < 0:
            raise AnalyticsError("re_enrollment values must be non-negative", code="INVALID_INPUT")
    n = len(history)
    mean_x = (n - 1) / 2.0
    mean_y = sum(history) / n
    denominator = sum((index - mean_x) ** 2 for index in range(n))
    slope = sum(
        (index - mean_x) * (value - mean_y)
        for index, value in enumerate(history)
    ) / denominator
    intercept = mean_y - slope * mean_x
    points: list[dict[str, Any]] = []
    clamped = False
    for step in range(1, horizon + 1):
        raw = intercept + slope * (n - 1 + step)
        if metric == "attendance_rate":
            value = min(100.0, max(0.0, raw))
        else:
            value = max(0.0, raw)
        if abs(value - raw) > 1e-9:
            clamped = True
        points.append({"period": n + step, "value": round(value, 2)})
    caveats = [
        "Synthetic deterministic linear-trend forecast for planning only; "
        "it is not a causal prediction or an official statistic.",
        "Forecast values are advisory and require human review before any action.",
    ]
    if clamped:
        caveats.append("One or more projected values were clamped to the valid metric range.")
    return ForecastResult(
        metric=metric,
        history=history,
        horizon=horizon,
        method="ordinary-least-squares-linear-trend",
        points=tuple(points),
        slope=round(slope, 6),
        caveats=tuple(caveats),
        model_card=_forecast_model_card(metric),
    )


@dataclass(frozen=True)
class EarlyWarningModel:
    model_id: str
    version: str
    weights: Mapping[str, float]
    low_threshold: float = 0.35
    high_threshold: float = 0.6

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.version.strip():
            raise AnalyticsError("model_id and version are required", code="INVALID_INPUT")
        if not isinstance(self.weights, Mapping) or not self.weights:
            raise AnalyticsError("weights must be a non-empty mapping", code="INVALID_INPUT")
        normalized: dict[str, float] = {}
        for name, raw in self.weights.items():
            weight = _finite_number(raw, f"weight:{name}")
            if weight <= 0:
                raise AnalyticsError("weights must be positive", code="INVALID_INPUT")
            normalized[str(name)] = weight
        if abs(sum(normalized.values()) - 1.0) > 1e-6:
            raise AnalyticsError("model weights must sum to 1.0", code="INVALID_INPUT")
        low = _finite_number(self.low_threshold, "low_threshold")
        high = _finite_number(self.high_threshold, "high_threshold")
        if not 0.0 < low < high <= 1.0:
            raise AnalyticsError(
                "thresholds must satisfy 0 < low < high <= 1", code="INVALID_INPUT"
            )
        object.__setattr__(self, "weights", normalized)
        object.__setattr__(self, "low_threshold", low)
        object.__setattr__(self, "high_threshold", high)

    def model_card(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "version": self.version,
            "method": "weighted-sum-of-normalized-risk-indicators",
            "weights": dict(self.weights),
            "thresholds": {
                "low": self.low_threshold,
                "high": self.high_threshold,
            },
            "intended_use": "Advisory early-warning signal to prompt a named human review.",
            "prohibited_uses": [
                "automated disciplinary or exclusion decisions",
                "automated SEN placement or safeguarding referral",
                "individual surveillance or performance ranking of staff",
            ],
            "human_review_required": True,
            "automated_decision_allowed": False,
            "synthetic_only": True,
            "known_limitations": [
                "Indicators are supplied by the caller and must come from verified school data.",
                "The score does not establish causation and must not be used alone.",
            ],
        }


@dataclass(frozen=True)
class RiskAssessment:
    assessment_id: str
    group_id: str
    school_id: str
    student_ref: str
    model_id: str
    model_version: str
    score: float
    band: str
    factors: tuple[Mapping[str, Any], ...]
    human_review_required: bool
    automated_decision_allowed: bool
    caveat: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "assessment_id": self.assessment_id,
            "student_ref": self.student_ref,
            "model_id": self.model_id,
            "model_version": self.model_version,
            "score": self.score,
            "band": self.band,
            "factors": [dict(factor) for factor in self.factors],
            "human_review_required": self.human_review_required,
            "automated_decision_allowed": self.automated_decision_allowed,
            "caveat": self.caveat,
            "created_at": self.created_at,
        }


class EarlyWarningService:
    """Scores advisory early-warning signals and records named-human reviews."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._assessments: dict[str, RiskAssessment] = {}
        self._reviews: list[dict[str, Any]] = []
        self._counter = 0

    def score(
        self,
        actor: ActorContext,
        *,
        model: EarlyWarningModel,
        student_ref: str,
        indicators: Mapping[str, float],
        now: Optional[datetime] = None,
    ) -> RiskAssessment:
        if actor.actor_type != "staff":
            raise AnalyticsError("early-warning scoring requires a staff session", code="AUTHORIZATION_DENIED")
        if not isinstance(model, EarlyWarningModel):
            raise AnalyticsError("model must be an EarlyWarningModel", code="INVALID_INPUT")
        if not isinstance(student_ref, str) or not student_ref.strip():
            raise AnalyticsError("student_ref is required", code="INVALID_INPUT")
        ts = _check_timezone(now if now is not None else self._clock())
        if not isinstance(indicators, Mapping):
            raise AnalyticsError("indicators must be a mapping", code="INVALID_INPUT")
        values: dict[str, float] = {}
        for name in model.weights:
            if name not in indicators:
                raise AnalyticsError(
                    f"indicator {name!r} is required by the model", code="INVALID_INPUT"
                )
            value = _finite_number(indicators[name], f"indicator:{name}")
            if not 0.0 <= value <= 1.0:
                raise AnalyticsError(
                    f"indicator {name!r} must be between 0 and 1", code="INVALID_INPUT"
                )
            values[name] = value
        factors: list[dict[str, Any]] = []
        score = 0.0
        for name, weight in model.weights.items():
            contribution = weight * values[name]
            score += contribution
            factors.append(
                {
                    "indicator": name,
                    "value": round(values[name], 4),
                    "weight": weight,
                    "contribution": round(contribution, 4),
                }
            )
        score = round(score, 4)
        factors.sort(key=lambda item: (-item["contribution"], item["indicator"]))
        if score < model.low_threshold:
            band = "low"
        elif score < model.high_threshold:
            band = "medium"
        else:
            band = "high"
        self._counter += 1
        assessment_id = f"ew_{self._counter:06d}"
        assessment = RiskAssessment(
            assessment_id=assessment_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            student_ref=student_ref.strip(),
            model_id=model.model_id,
            model_version=model.version,
            score=score,
            band=band,
            factors=tuple(factors),
            human_review_required=True,
            automated_decision_allowed=False,
            caveat=(
                "Advisory synthetic early-warning signal only; a named human must "
                "review the evidence before any support action is proposed."
            ),
            created_at=ts.isoformat(),
        )
        self._assessments[assessment_id] = assessment
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="analytics.early_warning_scored",
            subject_id=assessment_id,
            payload={
                "model_id": model.model_id,
                "model_version": model.version,
                "band": band,
                "score": score,
                "human_review_required": True,
                "automated_decision_allowed": False,
            },
            occurred_at=ts,
        )
        return assessment

    def review(
        self,
        actor: ActorContext,
        *,
        assessment_id: str,
        decision: str,
        note: str,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if actor.actor_type != "staff":
            raise AnalyticsError("early-warning review requires a staff session", code="AUTHORIZATION_DENIED")
        ts = _check_timezone(now if now is not None else self._clock())
        assessment = self._assessments.get(assessment_id)
        if (
            assessment is None
            or assessment.group_id != actor.group_id
            or assessment.school_id != actor.school_id
        ):
            raise AnalyticsError("assessment not found for this school", code="NOT_FOUND")
        if decision not in REVIEW_DECISIONS:
            raise AnalyticsError("unsupported review decision", code="INVALID_INPUT")
        if not isinstance(note, str) or not note.strip():
            raise AnalyticsError("a review note is required", code="INVALID_INPUT")
        review = {
            "assessment_id": assessment_id,
            "reviewed_by": actor.actor_id,
            "decision": decision,
            "note": note.strip(),
            "reviewed_at": ts.isoformat(),
            "human_review_completed": True,
            "automated_action_staged": False,
        }
        self._reviews.append(review)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="analytics.early_warning_reviewed",
            subject_id=assessment_id,
            payload={
                "decision": decision,
                "human_review_completed": True,
                "automated_action_staged": False,
            },
            occurred_at=ts,
        )
        return dict(review)


def fairness_review(
    group_stats: Mapping[str, Mapping[str, int]],
    *,
    threshold: int = 5,
    disparity_ratio_limit: float = 1.25,
) -> dict[str, Any]:
    """Small-cell-safe fairness comparison across supplied synthetic groups."""
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1:
        raise AnalyticsError("threshold must be a positive integer", code="INVALID_INPUT")
    if isinstance(disparity_ratio_limit, bool) or not isinstance(
        disparity_ratio_limit, (int, float)
    ) or disparity_ratio_limit <= 0:
        raise AnalyticsError("disparity_ratio_limit must be positive", code="INVALID_INPUT")
    if not isinstance(group_stats, Mapping) or not group_stats:
        raise AnalyticsError("group_stats must be a non-empty mapping", code="INVALID_INPUT")
    suppressed: list[str] = []
    visible_rates: dict[str, float] = {}
    visible_totals: dict[str, int] = {}
    for raw_key in sorted(group_stats):
        key = str(raw_key)
        stat = group_stats[raw_key]
        if not isinstance(stat, Mapping) or "selected" not in stat or "total" not in stat:
            raise AnalyticsError("each group needs selected and total counts", code="INVALID_INPUT")
        selected = stat["selected"]
        total = stat["total"]
        for name, value in (("selected", selected), ("total", total)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise AnalyticsError(f"{name} must be a non-negative integer", code="INVALID_INPUT")
        if selected > total:
            raise AnalyticsError("selected cannot exceed total", code="INVALID_INPUT")
        if total < threshold:
            suppressed.append(key)
            continue
        visible_rates[key] = round(selected / total, 4) if total else 0.0
        visible_totals[key] = total
    ratio: Optional[float] = None
    flagged = False
    if len(visible_rates) >= 2:
        values = list(visible_rates.values())
        lowest, highest = min(values), max(values)
        if lowest > 0:
            ratio = round(highest / lowest, 4)
            flagged = ratio > float(disparity_ratio_limit)
        elif highest > 0:
            flagged = True
    status = (
        "suppressed"
        if not visible_rates
        else "review_required"
        if suppressed or flagged
        else "no_material_disparity_detected"
    )
    return {
        "status": status,
        "threshold": threshold,
        "suppressed_groups": suppressed,
        "visible_rates": visible_rates,
        "visible_totals": visible_totals,
        "disparity_ratio": ratio,
        "disparity_ratio_limit": float(disparity_ratio_limit),
        "review_required": status == "review_required",
        "no_reidentification": True,
        "advisory_only": True,
        "caveat": (
            "Synthetic fairness review only: groups below the threshold are "
            "suppressed and results require human interpretation."
        ),
    }


@dataclass(frozen=True)
class CoverSlot:
    slot_id: str
    subject: str
    required_qualification: str
    priority: int = 1


@dataclass(frozen=True)
class StaffAvailability:
    staff_id: str
    qualifications: Sequence[str]
    unavailable_slots: Sequence[str] = ()
    max_assignments: int = 5


def optimise_cover(
    slots: Sequence[CoverSlot], staff: Sequence[StaffAvailability]
) -> dict[str, Any]:
    """Deterministic, constrained-first proposal for timetable cover."""
    slot_ids: set[str] = set()
    for slot in slots:
        if not isinstance(slot, CoverSlot):
            raise AnalyticsError("slots must be CoverSlot values", code="INVALID_INPUT")
        if not slot.slot_id.strip() or not slot.required_qualification.strip():
            raise AnalyticsError("slot fields are required", code="INVALID_INPUT")
        if slot.slot_id in slot_ids:
            raise AnalyticsError("duplicate slot_id", code="INVALID_INPUT")
        slot_ids.add(slot.slot_id)
        if isinstance(slot.priority, bool) or not isinstance(slot.priority, int):
            raise AnalyticsError("priority must be an integer", code="INVALID_INPUT")
    staff_rows: dict[str, dict[str, Any]] = {}
    for member in staff:
        if not isinstance(member, StaffAvailability):
            raise AnalyticsError("staff must be StaffAvailability values", code="INVALID_INPUT")
        if not member.staff_id.strip():
            raise AnalyticsError("staff_id is required", code="INVALID_INPUT")
        if member.staff_id in staff_rows:
            raise AnalyticsError("duplicate staff_id", code="INVALID_INPUT")
        if isinstance(member.max_assignments, bool) or not isinstance(
            member.max_assignments, int
        ) or member.max_assignments < 0:
            raise AnalyticsError("max_assignments must be a non-negative integer", code="INVALID_INPUT")
        staff_rows[member.staff_id] = {
            "qualifications": frozenset(str(q) for q in member.qualifications),
            "unavailable": frozenset(str(s) for s in member.unavailable_slots),
            "max_assignments": member.max_assignments,
            "assigned": 0,
        }

    def eligible(slot: CoverSlot) -> list[str]:
        return sorted(
            staff_id
            for staff_id, row in staff_rows.items()
            if slot.required_qualification in row["qualifications"]
            and slot.slot_id not in row["unavailable"]
            and row["assigned"] < row["max_assignments"]
        )

    ordered_slots = sorted(
        slots, key=lambda slot: (len(eligible(slot)), -slot.priority, slot.slot_id)
    )
    assignments: list[dict[str, Any]] = []
    unassigned: list[dict[str, Any]] = []
    for slot in ordered_slots:
        candidates = eligible(slot)
        if not candidates:
            unassigned.append(
                {
                    "slot_id": slot.slot_id,
                    "subject": slot.subject,
                    "required_qualification": slot.required_qualification,
                    "reason": "no_qualified_available_staff",
                }
            )
            continue
        chosen = min(
            candidates,
            key=lambda staff_id: (staff_rows[staff_id]["assigned"], staff_id),
        )
        staff_rows[chosen]["assigned"] += 1
        assignments.append(
            {
                "slot_id": slot.slot_id,
                "staff_id": chosen,
                "subject": slot.subject,
                "priority": slot.priority,
            }
        )
    assignments.sort(key=lambda item: item["slot_id"])
    unassigned.sort(key=lambda item: item["slot_id"])
    return {
        "assignments": assignments,
        "unassigned": unassigned,
        "proposals_only": True,
        "requires_gate_approval": True,
        "deterministic": True,
        "advisory_only": True,
    }


@dataclass(frozen=True)
class InspectionAnswer:
    question_id: str
    question: str
    status: str
    answer: str
    citation: Optional[Mapping[str, Any]]
    caveat: Optional[str]
    refusal: Optional[RefusalEnvelope]
    evidence_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question": self.question,
            "status": self.status,
            "answer": self.answer,
            "citation": dict(self.citation) if self.citation else None,
            "caveat": self.caveat,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "evidence_ids": list(self.evidence_ids),
        }


class InspectionSimulationService:
    """Mock inspection Q&A grounded only in live policy and verified evidence."""

    def __init__(
        self,
        *,
        policy_client: PolicyMCPClient,
        audit: Optional[AuditLog] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._policy_client = policy_client
        self._audit = audit
        self._clock = clock

    def answer(
        self,
        actor: ActorContext,
        *,
        question_id: str,
        question: str,
        document_id: str,
        clause_id: str,
        evidence_ids: Sequence[str],
        now: Optional[datetime] = None,
    ) -> InspectionAnswer:
        if actor.actor_type not in ("staff", "service", "auditor"):
            raise AnalyticsError(
                "inspection simulation requires a staff, service or auditor session",
                code="AUTHORIZATION_DENIED",
            )
        if not question_id.strip() or not question.strip():
            raise AnalyticsError("question_id and question are required", code="INVALID_INPUT")
        ts = _check_timezone(now if now is not None else self._clock())
        evidence = tuple(str(item).strip() for item in evidence_ids if str(item).strip())
        if not evidence:
            refusal = refuse(
                "NO_EVIDENCE",
                missing=("at least one verified evidence reference for this answer",),
                next_steps=(
                    "Attach the evidence reference that supports the answer and try again",
                ),
                locale=actor.locale,
            )
            result = InspectionAnswer(
                question_id=question_id.strip(),
                question=question.strip(),
                status="refused",
                answer=refusal.message,
                citation=None,
                caveat=None,
                refusal=refusal,
                evidence_ids=(),
            )
            self._record(actor, result, ts)
            return result

        policy = self._policy_client.answer(document_id, clause_id, now=ts)
        if not policy.available or policy.clause is None or policy.citation is None:
            refusal = policy.refusal or refuse(
                "POLICY_MCP_UNAVAILABLE",
                missing=(
                    f"a live or cached policy snapshot for {document_id}",
                    f"clause {clause_id} in the policy source",
                ),
                next_steps=(
                    "Retry when the live Policy MCP is reachable",
                    "Ask the policy owner to confirm the current policy revision",
                ),
                locale=actor.locale,
            )
            result = InspectionAnswer(
                question_id=question_id.strip(),
                question=question.strip(),
                status="refused",
                answer=refusal.message,
                citation=None,
                caveat=policy.caveat,
                refusal=refusal,
                evidence_ids=(),
            )
            self._record(actor, result, ts)
            return result

        clause = policy.clause
        answer_text = (
            f"{clause.heading} ({clause.clause_id}): {clause.text}\n"
            f"Evidence: {', '.join(evidence)}"
        )
        if policy.caveat:
            answer_text += f"\nCaveat: {policy.caveat}"
        result = InspectionAnswer(
            question_id=question_id.strip(),
            question=question.strip(),
            status="answered",
            answer=answer_text,
            citation=policy.citation.to_dict(),
            caveat=policy.caveat,
            refusal=None,
            evidence_ids=evidence,
        )
        self._record(actor, result, ts)
        return result

    def _record(self, actor: ActorContext, result: InspectionAnswer, ts: datetime) -> None:
        if self._audit is None:
            return
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="analytics.inspection_simulation_answered",
            subject_id=result.question_id,
            payload={
                "status": result.status,
                "refusal_code": result.refusal.code if result.refusal else None,
                "evidence_count": len(result.evidence_ids),
                "cited": result.citation is not None,
            },
            occurred_at=ts,
        )
