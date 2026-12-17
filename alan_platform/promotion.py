"""P2.8 shadow-to-L3 autonomy promotion gates, audit and ROI pilot scorecard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.roi import ROILedger
from alan_platform.tenancy import ActorContext, TenantViolation


class PromotionError(ValueError):
    """Promotion request is not eligible or malformed."""


class PromotionApprovalRequired(PermissionError):
    """L3 promotion requires a named-human approval through the Gate."""


class PromotionInvariantError(PromotionError):
    """Shadow evidence or promotion state violated an invariant."""


@dataclass(frozen=True)
class PromotionThresholds:
    min_shadow_runs: int = 10
    min_precision: float = 0.9
    min_recall: float = 0.8
    min_accuracy: float = 0.9
    min_evidence_citation_rate: float = 1.0
    min_acceptance_rate: float = 0.7
    min_follow_up_success_rate: float = 0.5
    max_noise_rate: float = 0.1
    require_zero_unapproved_writes: bool = True

    def __post_init__(self) -> None:
        if self.min_shadow_runs < 1:
            raise PromotionError("min_shadow_runs must be >= 1")
        for name in (
            "min_precision",
            "min_recall",
            "min_accuracy",
            "min_evidence_citation_rate",
            "min_acceptance_rate",
            "min_follow_up_success_rate",
            "max_noise_rate",
        ):
            value = float(getattr(self, name))
            if not 0.0 <= value <= 1.0:
                raise PromotionError(f"{name} must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_shadow_runs": self.min_shadow_runs,
            "min_precision": self.min_precision,
            "min_recall": self.min_recall,
            "min_accuracy": self.min_accuracy,
            "min_evidence_citation_rate": self.min_evidence_citation_rate,
            "min_acceptance_rate": self.min_acceptance_rate,
            "min_follow_up_success_rate": self.min_follow_up_success_rate,
            "max_noise_rate": self.max_noise_rate,
            "require_zero_unapproved_writes": self.require_zero_unapproved_writes,
        }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ShadowDecisionRecord:
    record_id: str
    group_id: str
    school_id: str
    workflow_id: str
    skill_id: str
    predicted_positive: bool
    actual_positive: bool
    evidence_cited: bool
    unapproved_writes: int
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "workflow_id": self.workflow_id,
            "skill_id": self.skill_id,
            "predicted_positive": self.predicted_positive,
            "actual_positive": self.actual_positive,
            "evidence_cited": self.evidence_cited,
            "unapproved_writes": self.unapproved_writes,
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class ShadowMetrics:
    workflow_id: str
    skill_id: str
    total_runs: int
    true_positive: int
    false_positive: int
    true_negative: int
    false_negative: int
    precision: float
    recall: float
    accuracy: float
    noise_rate: float
    evidence_citation_rate: float
    unapproved_writes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "skill_id": self.skill_id,
            "total_runs": self.total_runs,
            "true_positive": self.true_positive,
            "false_positive": self.false_positive,
            "true_negative": self.true_negative,
            "false_negative": self.false_negative,
            "precision": self.precision,
            "recall": self.recall,
            "accuracy": self.accuracy,
            "noise_rate": self.noise_rate,
            "evidence_citation_rate": self.evidence_citation_rate,
            "unapproved_writes": self.unapproved_writes,
        }


class ShadowEvidenceService:
    """Stores shadow-mode decisions and computes precision/recall/noise metrics."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._records: list[ShadowDecisionRecord] = []
        self._counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise PromotionError("shadow clock must be timezone-aware")
        return ts

    def record_shadow_run(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
        predicted_positive: bool,
        actual_positive: bool,
        evidence_cited: bool,
        unapproved_writes: int = 0,
        now: Optional[datetime] = None,
    ) -> ShadowDecisionRecord:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can record shadow runs")
        if not workflow_id.strip() or not skill_id.strip():
            raise PromotionError("workflow_id and skill_id are required")
        for name, value in (
            ("predicted_positive", predicted_positive),
            ("actual_positive", actual_positive),
            ("evidence_cited", evidence_cited),
        ):
            if not isinstance(value, bool):
                raise PromotionError(f"{name} must be boolean")
        if not isinstance(unapproved_writes, int) or isinstance(unapproved_writes, bool):
            raise PromotionError("unapproved_writes must be an integer")
        if unapproved_writes != 0:
            raise PromotionInvariantError(
                "shadow evidence must record zero unapproved writes"
            )
        self._counter += 1
        record = ShadowDecisionRecord(
            record_id=f"shd_{self._counter:06d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            workflow_id=workflow_id.strip(),
            skill_id=skill_id.strip(),
            predicted_positive=predicted_positive,
            actual_positive=actual_positive,
            evidence_cited=evidence_cited,
            unapproved_writes=0,
            recorded_at=ts.isoformat(),
        )
        self._records.append(record)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="promotion.shadow_recorded",
            subject_id=record.record_id,
            payload={
                "workflow_id": record.workflow_id,
                "skill_id": record.skill_id,
                "predicted_positive": record.predicted_positive,
                "actual_positive": record.actual_positive,
                "evidence_cited": record.evidence_cited,
                "unapproved_writes": 0,
            },
            occurred_at=ts,
        )
        return record

    def records(
        self,
        actor: ActorContext,
        *,
        workflow_id: Optional[str] = None,
        skill_id: Optional[str] = None,
    ) -> tuple[ShadowDecisionRecord, ...]:
        return tuple(
            r
            for r in self._records
            if r.group_id == actor.group_id
            and r.school_id == actor.school_id
            and (workflow_id is None or r.workflow_id == workflow_id)
            and (skill_id is None or r.skill_id == skill_id)
        )

    def metrics(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
    ) -> ShadowMetrics:
        rows = self.records(actor, workflow_id=workflow_id, skill_id=skill_id)
        tp = sum(1 for r in rows if r.predicted_positive and r.actual_positive)
        fp = sum(1 for r in rows if r.predicted_positive and not r.actual_positive)
        tn = sum(1 for r in rows if not r.predicted_positive and not r.actual_positive)
        fn = sum(1 for r in rows if not r.predicted_positive and r.actual_positive)
        total = len(rows)
        predicted = tp + fp
        actual_pos = tp + fn
        precision = round(tp / predicted, 4) if predicted else 1.0
        recall = round(tp / actual_pos, 4) if actual_pos else 1.0
        accuracy = round((tp + tn) / total, 4) if total else 0.0
        noise_rate = round(fp / total, 4) if total else 0.0
        citation_rate = (
            round(sum(1 for r in rows if r.evidence_cited) / total, 4)
            if total
            else 0.0
        )
        return ShadowMetrics(
            workflow_id=workflow_id,
            skill_id=skill_id,
            total_runs=total,
            true_positive=tp,
            false_positive=fp,
            true_negative=tn,
            false_negative=fn,
            precision=precision,
            recall=recall,
            accuracy=accuracy,
            noise_rate=noise_rate,
            evidence_citation_rate=citation_rate,
            unapproved_writes=sum(r.unapproved_writes for r in rows),
        )

    def trust_score(
        self,
        metrics: ShadowMetrics,
        *,
        acceptance_rate: float = 0.0,
    ) -> float:
        """Advisory 0-100 trust score; it never replaces human approval."""
        components = (
            0.35 * metrics.accuracy
            + 0.25 * metrics.precision
            + 0.20 * metrics.recall
            + 0.10 * metrics.evidence_citation_rate
            + 0.10 * max(0.0, min(1.0, acceptance_rate))
        )
        if metrics.unapproved_writes:
            components *= 0.5
        return round(components * 100.0, 2)


@dataclass(frozen=True)
class PromotionDecision:
    workflow_id: str
    skill_id: str
    eligible: bool
    blockers: tuple[str, ...]
    shadow_metrics: ShadowMetrics
    roi_summary: Mapping[str, Any]
    trust_score: float
    thresholds: PromotionThresholds
    evaluated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "skill_id": self.skill_id,
            "eligible": self.eligible,
            "blockers": list(self.blockers),
            "shadow_metrics": self.shadow_metrics.to_dict(),
            "roi_summary": dict(self.roi_summary),
            "trust_score": self.trust_score,
            "thresholds": self.thresholds.to_dict(),
            "evaluated_at": self.evaluated_at,
        }


@dataclass(frozen=True)
class PromotionResult:
    group_id: str
    school_id: str
    workflow_id: str
    skill_id: str
    level: str
    promoted_by: str
    approval_id: str
    promoted_at: str
    thresholds: Mapping[str, Any]
    metrics: Mapping[str, Any]
    trust_score: float
    unapproved_writes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "workflow_id": self.workflow_id,
            "skill_id": self.skill_id,
            "level": self.level,
            "promoted_by": self.promoted_by,
            "approval_id": self.approval_id,
            "promoted_at": self.promoted_at,
            "thresholds": dict(self.thresholds),
            "metrics": dict(self.metrics),
            "trust_score": self.trust_score,
            "unapproved_writes": self.unapproved_writes,
        }


class PromotionGate:
    """Shadow -> L3 promotion gated by measured thresholds and named human approval."""

    def __init__(
        self,
        *,
        audit: Any,
        shadow: ShadowEvidenceService,
        roi: ROILedger,
        thresholds: Optional[PromotionThresholds] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._shadow = shadow
        self._roi = roi
        self._thresholds = thresholds or PromotionThresholds()
        self._clock = clock
        self._levels: dict[tuple[str, str, str, str], str] = {}
        self._promotions: list[PromotionResult] = []

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise PromotionError("promotion clock must be timezone-aware")
        return ts

    @staticmethod
    def _roi_summary(rows: Sequence[Any]) -> dict[str, Any]:
        total = len(rows)
        accepted = sum(1 for r in rows if r.acceptance == "accepted")
        tasks_closed = sum(1 for r in rows if r.task_closed)
        minutes = sum(r.minutes_saved for r in rows)
        positive = sum(
            1
            for r in rows
            if r.follow_up_outcome in ("improved", "resolved", "closed_positive")
        )
        return {
            "outcomes": total,
            "tasks_closed": tasks_closed,
            "minutes_saved": round(minutes, 2),
            "time_saved_hours": round(minutes / 60.0, 2),
            "acceptance_rate": round(accepted / total, 4) if total else 0.0,
            "follow_up_success_rate": round(positive / total, 4) if total else 0.0,
            "follow_up_outcomes": sorted({r.follow_up_outcome for r in rows}),
            "unapproved_writes": sum(r.unapproved_writes for r in rows),
        }

    def evaluate(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
        now: Optional[datetime] = None,
    ) -> PromotionDecision:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can evaluate promotions")
        metrics = self._shadow.metrics(
            actor, workflow_id=workflow_id, skill_id=skill_id
        )
        roi_rows = [
            o
            for o in self._roi.outcomes(actor)
            if o.workflow_id == workflow_id and o.skill_id == skill_id
        ]
        roi_summary = self._roi_summary(roi_rows)
        thresholds = self._thresholds
        blockers: list[str] = []
        if metrics.total_runs < thresholds.min_shadow_runs:
            blockers.append("INSUFFICIENT_SHADOW_EVIDENCE")
        if metrics.precision < thresholds.min_precision:
            blockers.append("PRECISION_BELOW_THRESHOLD")
        if metrics.recall < thresholds.min_recall:
            blockers.append("RECALL_BELOW_THRESHOLD")
        if metrics.accuracy < thresholds.min_accuracy:
            blockers.append("ACCURACY_BELOW_THRESHOLD")
        if metrics.noise_rate > thresholds.max_noise_rate:
            blockers.append("NOISE_ABOVE_BUDGET")
        if metrics.evidence_citation_rate < thresholds.min_evidence_citation_rate:
            blockers.append("EVIDENCE_CITATION_BELOW_THRESHOLD")
        if roi_summary["outcomes"] == 0:
            blockers.append("NO_ROI_OUTCOMES")
        elif roi_summary["acceptance_rate"] < thresholds.min_acceptance_rate:
            blockers.append("ACCEPTANCE_BELOW_THRESHOLD")
        if (
            roi_summary["outcomes"] > 0
            and roi_summary["follow_up_success_rate"]
            < thresholds.min_follow_up_success_rate
        ):
            blockers.append("FOLLOW_UP_SUCCESS_BELOW_THRESHOLD")
        if thresholds.require_zero_unapproved_writes and (
            metrics.unapproved_writes != 0 or roi_summary["unapproved_writes"] != 0
        ):
            blockers.append("UNAPPROVED_WRITES_PRESENT")
        trust = self._shadow.trust_score(
            metrics, acceptance_rate=roi_summary["acceptance_rate"]
        )
        decision = PromotionDecision(
            workflow_id=workflow_id,
            skill_id=skill_id,
            eligible=not blockers,
            blockers=tuple(blockers),
            shadow_metrics=metrics,
            roi_summary=roi_summary,
            trust_score=trust,
            thresholds=thresholds,
            evaluated_at=ts.isoformat(),
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="promotion.evaluated",
            subject_id=f"{workflow_id}:{skill_id}",
            payload={
                "eligible": decision.eligible,
                "blockers": list(blockers),
                "trust_score": trust,
                "shadow_metrics": metrics.to_dict(),
                "roi_summary": roi_summary,
            },
            occurred_at=ts,
        )
        return decision

    def current_level(
        self, actor: ActorContext, workflow_id: str, skill_id: str
    ) -> str:
        return self._levels.get(
            (actor.group_id, actor.school_id, workflow_id, skill_id), "shadow"
        )

    def promote(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
        approval_id: Optional[str] = None,
        approvals: Any = None,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> PromotionResult:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids
            for r in ("principal", "deputy", "head_of_academic", "it_admin")
        ):
            raise PermissionError("L3 promotion requires a named human authority")
        if not note.strip():
            raise PromotionError("promotion requires a human review note")
        key = (actor.group_id, actor.school_id, workflow_id, skill_id)
        if self._levels.get(key) == "L3":
            raise PromotionError("workflow/skill is already promoted to L3")
        decision = self.evaluate(
            actor, workflow_id=workflow_id, skill_id=skill_id, now=ts
        )
        if not decision.eligible:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="promotion.blocked",
                subject_id=f"{workflow_id}:{skill_id}",
                payload={"blockers": list(decision.blockers)},
                occurred_at=ts,
            )
            raise PromotionError(
                "promotion blocked by thresholds: " + ", ".join(decision.blockers)
            )
        if approvals is None or not approval_id:
            raise PromotionApprovalRequired(
                "L3 promotion requires a named-human approved Gate approval"
            )
        try:
            approval = approvals.get(actor, approval_id)
        except Exception as exc:
            raise PromotionApprovalRequired(
                "promotion approval was not found or is not accessible"
            ) from exc
        if approval.status.value != "APPROVED":
            raise PromotionApprovalRequired("promotion approval is not APPROVED")
        if approval.action_type != "promotion_to_l3":
            raise PromotionError("approval action_type must be promotion_to_l3")
        payload = dict(approval.payload or {})
        if payload.get("workflow_id") != workflow_id or payload.get("skill_id") != skill_id:
            raise PromotionError("promotion approval does not match workflow/skill")
        if decision.shadow_metrics.unapproved_writes != 0 or decision.roi_summary["unapproved_writes"] != 0:
            raise PromotionInvariantError("promotion requires zero unapproved writes")
        result = PromotionResult(
            group_id=actor.group_id,
            school_id=actor.school_id,
            workflow_id=workflow_id,
            skill_id=skill_id,
            level="L3",
            promoted_by=actor.actor_id,
            approval_id=approval.id,
            promoted_at=ts.isoformat(),
            thresholds=decision.thresholds.to_dict(),
            metrics={
                "shadow": decision.shadow_metrics.to_dict(),
                "roi": dict(decision.roi_summary),
            },
            trust_score=decision.trust_score,
            unapproved_writes=0,
        )
        self._levels[key] = "L3"
        self._promotions.append(result)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="promotion.l3_granted",
            subject_id=f"{workflow_id}:{skill_id}",
            payload={
                "workflow_id": workflow_id,
                "skill_id": skill_id,
                "approval_id": approval.id,
                "trust_score": decision.trust_score,
                "zero_unapproved_writes": True,
                "thresholds": decision.thresholds.to_dict(),
                "metrics": result.metrics,
                "note": note.strip(),
            },
            occurred_at=ts,
        )
        return result

    def revoke_promotion(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> None:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids for r in ("principal", "deputy", "head_of_academic", "it_admin")
        ):
            raise PermissionError("promotion rollback requires a named human authority")
        if not reason.strip():
            raise PromotionError("promotion rollback requires a reason")
        key = (actor.group_id, actor.school_id, workflow_id, skill_id)
        if self._levels.get(key) != "L3":
            raise PromotionError("workflow/skill is not currently at L3")
        self._levels[key] = "shadow"
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="promotion.rolled_back",
            subject_id=f"{workflow_id}:{skill_id}",
            payload={"reason": reason.strip(), "level": "shadow"},
            occurred_at=ts,
        )

    def promotions(self, actor: ActorContext) -> tuple[PromotionResult, ...]:
        return tuple(
            p
            for p in self._promotions
            if p.group_id == actor.group_id
            and p.school_id == actor.school_id
            and p.level == "L3"
            and self._levels.get(
                (p.group_id, p.school_id, p.workflow_id, p.skill_id)
            )
            == "L3"
        )

    def scorecard(
        self,
        actor: ActorContext,
        *,
        year: int,
        month: int,
        workflow_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids for r in ("principal", "deputy", "dpo", "it_admin")
        ):
            raise PermissionError("pilot scorecard requires a leadership or DPO role")
        report = self._roi.monthly_roi_trust_report(actor, year, month)
        shadow_rows = [
            r
            for r in self._shadow.records(actor, workflow_id=workflow_id)
        ]
        pairs = sorted({(r.workflow_id, r.skill_id) for r in shadow_rows})
        shadow_metrics = [
            self._shadow.metrics(actor, workflow_id=wf, skill_id=sk).to_dict()
            for wf, sk in pairs
        ]
        tenant_promotions = [
            p
            for p in self._promotions
            if p.group_id == actor.group_id
            and p.school_id == actor.school_id
            and p.level == "L3"
            and self._levels.get(
                (p.group_id, p.school_id, p.workflow_id, p.skill_id)
            )
            == "L3"
            and (workflow_id is None or p.workflow_id == workflow_id)
        ]
        zero_writes = (
            report["trust"]["zero_unapproved_writes"]
            and all(m["unapproved_writes"] == 0 for m in shadow_metrics)
        )
        scorecard = {
            "period": report["period"],
            "generated_at": ts.isoformat(),
            "roi": report["roi"],
            "trust": report["trust"],
            "shadow_metrics": shadow_metrics,
            "promotions_to_l3": [p.to_dict() for p in tenant_promotions],
            "thresholds": self._thresholds.to_dict(),
            "zero_unapproved_writes_confirmed": zero_writes,
            "human_readable": report["human_readable"],
            "business_criteria_note": (
                "Commercial exit criteria (paid schools, revenue, contracts) are "
                "owner-reported and are not fabricated by coding agents or this scorecard."
            ),
            "status": "ready_for_owner_review" if zero_writes else "blocked",
        }
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="promotion.scorecard_built",
            subject_id=report["period"],
            payload={
                "period": report["period"],
                "zero_unapproved_writes_confirmed": zero_writes,
                "promotions_to_l3": len(tenant_promotions),
                "status": scorecard["status"],
            },
            occurred_at=ts,
        )
        return scorecard
