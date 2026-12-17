"""P2.8 — shadow to L3 promotion thresholds, audit, ROI and pilot scorecard."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.promotion import (
    PromotionApprovalRequired,
    PromotionError,
    PromotionGate,
    PromotionInvariantError,
    PromotionThresholds,
    ShadowEvidenceService,
)
from alan_platform.roi import ROILedger
from alan_platform.tenancy import TenantViolation
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import ActionClass, AutonomyLevel


def _stack():
    clock = Clock(AS_OF)
    audit, approvals, _dispatcher = gate_stack(clock)
    shadow = ShadowEvidenceService(audit=audit, clock=clock)
    roi = ROILedger(audit=audit, clock=clock)
    thresholds = PromotionThresholds(
        min_shadow_runs=10,
        min_precision=0.9,
        min_recall=0.8,
        min_accuracy=0.9,
        min_evidence_citation_rate=1.0,
        min_acceptance_rate=0.7,
        min_follow_up_success_rate=0.5,
        max_noise_rate=0.1,
        require_zero_unapproved_writes=True,
    )
    gate = PromotionGate(
        audit=audit, shadow=shadow, roi=roi, thresholds=thresholds, clock=clock
    )
    return clock, audit, approvals, shadow, roi, gate


def _record_roi(roi, actor, *, workflow_id, skill_id, count=10, now=AS_OF, follow_up="resolved"):
    for idx in range(count):
        acceptance = "accepted" if idx < count - 2 else ("edited" if idx == count - 2 else "rejected")
        roi.record_outcome(
            actor,
            workflow_id=workflow_id,
            skill_id=skill_id,
            task_closed=True,
            minutes_saved=30.0,
            acceptance=acceptance,
            follow_up_outcome=follow_up if idx < count - 2 else "needs_review",
            now=now + timedelta(minutes=idx),
        )


def _approve_promotion(approvals, actor, *, workflow_id, skill_id, key, now):
    approval = approvals.stage(
        actor,
        action_type="promotion_to_l3",
        action_class=ActionClass.INTERNAL_WRITE,
        autonomy_level=AutonomyLevel.L2,
        payload={"workflow_id": workflow_id, "skill_id": skill_id},
        destination="internal:autonomy",
        recipients=(),
        idempotency_key=key,
        expires_at=now + timedelta(hours=4),
        recommendation="Promote workflow from shadow to L3 after threshold review",
        now=now,
    )
    return approvals.approve(actor, approval.id, reason="thresholds verified", now=now)


def test_shadow_metrics_thresholds_trust_score_and_zero_unapproved_writes():
    clock, audit, approvals, shadow, roi, gate = _stack()
    actor = make_actor(roles=("principal",))
    workflow = "attendance.brief"
    skill = "attendance.daily_brief"
    # 8 TP, 1 FP, 1 TN -> precision 0.8? no: 8/9 = 0.8889 below 0.9.
    for idx in range(10):
        if idx < 8:
            predicted, actual = True, True
        elif idx == 8:
            predicted, actual = True, False
        else:
            predicted, actual = False, False
        shadow.record_shadow_run(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            predicted_positive=predicted,
            actual_positive=actual,
            evidence_cited=True,
            now=clock(),
        )
    _record_roi(roi, actor, workflow_id=workflow, skill_id=skill, count=10)
    decision = gate.evaluate(actor, workflow_id=workflow, skill_id=skill, now=clock())
    metrics = decision.shadow_metrics
    assert metrics.total_runs == 10
    assert metrics.true_positive == 8 and metrics.false_positive == 1
    assert metrics.true_negative == 1 and metrics.false_negative == 0
    assert metrics.precision == round(8 / 9, 4)
    assert metrics.recall == 1.0
    assert metrics.accuracy == 0.9
    assert metrics.noise_rate == 0.1
    assert metrics.evidence_citation_rate == 1.0
    assert metrics.unapproved_writes == 0
    assert decision.eligible is False
    assert "PRECISION_BELOW_THRESHOLD" in decision.blockers
    assert 0.0 < decision.trust_score <= 100.0
    assert decision.roi_summary["acceptance_rate"] == 0.8
    assert decision.roi_summary["follow_up_success_rate"] == 0.8
    assert any(e.event_type == "promotion.evaluated" for e in audit.events())

    # One more correct shadow decision meets all thresholds.
    shadow.record_shadow_run(
        actor,
        workflow_id=workflow,
        skill_id=skill,
        predicted_positive=True,
        actual_positive=True,
        evidence_cited=True,
        now=clock(),
    )
    good = gate.evaluate(actor, workflow_id=workflow, skill_id=skill, now=clock())
    assert good.shadow_metrics.total_runs == 11
    assert good.shadow_metrics.precision == 0.9
    assert good.eligible is True and good.blockers == ()
    assert good.trust_score > decision.trust_score

    # Nonzero unapproved writes are rejected outright by shadow evidence.
    before = len(shadow.records(actor))
    with pytest.raises(PromotionInvariantError):
        shadow.record_shadow_run(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            predicted_positive=True,
            actual_positive=True,
            evidence_cited=True,
            unapproved_writes=1,
            now=clock(),
        )
    assert len(shadow.records(actor)) == before

    # Missing evidence citations block promotion.
    for idx in range(10):
        shadow.record_shadow_run(
            actor,
            workflow_id="grades.anomaly",
            skill_id="grades.anomaly_why",
            predicted_positive=True,
            actual_positive=True,
            evidence_cited=idx != 9,
            now=clock(),
        )
    no_roi = gate.evaluate(actor, workflow_id="grades.anomaly", skill_id="grades.anomaly_why", now=clock())
    assert no_roi.eligible is False
    assert "EVIDENCE_CITATION_BELOW_THRESHOLD" in no_roi.blockers
    assert "NO_ROI_OUTCOMES" in no_roi.blockers

    # Tenant isolation for metrics.
    beta = make_actor(school_key="beta", roles=("principal",))
    beta_metrics = shadow.metrics(beta, workflow_id=workflow, skill_id=skill)
    assert beta_metrics.total_runs == 0
    assert shadow.records(beta) == ()
    with pytest.raises(PermissionError):
        gate.evaluate(make_actor(actor_type="external_recipient", roles=("principal",)), workflow_id=workflow, skill_id=skill)


def test_l3_promotion_requires_thresholds_named_human_approval_audit_rollback_and_scorecard():
    clock, audit, approvals, shadow, roi, gate = _stack()
    actor = make_actor(roles=("principal",))
    beta = make_actor(school_key="beta", roles=("principal",))
    workflow = "attendance.brief"
    skill = "attendance.daily_brief"
    for idx in range(10):
        shadow.record_shadow_run(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            predicted_positive=idx < 8,
            actual_positive=idx < 8,
            evidence_cited=True,
            now=clock(),
        )
    _record_roi(roi, actor, workflow_id=workflow, skill_id=skill, count=10)
    decision = gate.evaluate(actor, workflow_id=workflow, skill_id=skill, now=clock())
    assert decision.eligible is True
    assert gate.current_level(actor, workflow, skill) == "shadow"

    # Blocked promotions fail before any Gate approval is consumed.
    with pytest.raises(PromotionError):
        gate.promote(
            actor,
            workflow_id="grades.anomaly",
            skill_id="grades.anomaly_why",
            note="not enough evidence",
            now=clock(),
        )
    # Eligible workflow still requires named-human approval from the Gate.
    with pytest.raises(PromotionApprovalRequired):
        gate.promote(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            note="eligible but no approval",
            now=clock(),
        )
    wrong = _approve_promotion(
        approvals,
        actor,
        workflow_id="other.workflow",
        skill_id=skill,
        key="promo-wrong",
        now=clock(),
    )
    with pytest.raises(PromotionError):
        gate.promote(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            approval_id=wrong.id,
            approvals=approvals,
            note="wrong approval",
            now=clock(),
        )
    approval = _approve_promotion(
        approvals,
        actor,
        workflow_id=workflow,
        skill_id=skill,
        key="promo-correct",
        now=clock(),
    )
    result = gate.promote(
        actor,
        workflow_id=workflow,
        skill_id=skill,
        approval_id=approval.id,
        approvals=approvals,
        note="shadow metrics and ROI met thresholds",
        now=clock(),
    )
    assert result.level == "L3"
    assert result.approval_id == approval.id
    assert result.promoted_by == actor.actor_id
    assert result.unapproved_writes == 0
    assert result.metrics["shadow"]["accuracy"] == 1.0
    assert result.metrics["roi"]["tasks_closed"] == 10
    assert gate.current_level(actor, workflow, skill) == "L3"
    assert len(gate.promotions(actor)) == 1
    assert gate.promotions(beta) == ()
    l3_events = [e for e in audit.events() if e.event_type == "promotion.l3_granted"]
    assert l3_events
    assert l3_events[-1].payload["zero_unapproved_writes"] is True
    assert l3_events[-1].payload["approval_id"] == approval.id
    with pytest.raises(PromotionError):
        gate.promote(
            actor,
            workflow_id=workflow,
            skill_id=skill,
            approval_id=approval.id,
            approvals=approvals,
            note="duplicate",
            now=clock(),
        )

    # Pilot scorecard reports measured ROI/trust and does not fabricate commercial metrics.
    scorecard = gate.scorecard(actor, year=2026, month=12, workflow_id=workflow, now=clock())
    assert scorecard["period"] == "2026-12"
    assert scorecard["roi"]["tasks_closed"] == 10
    assert scorecard["roi"]["time_saved_hours"] == 5.0
    assert scorecard["roi"]["acceptance"]["acceptance_rate"] == 0.8
    assert scorecard["roi"]["follow_up_outcomes"] == {"needs_review": 2, "resolved": 8}
    assert scorecard["roi"]["unapproved_writes"] == 0
    assert scorecard["trust"]["zero_unapproved_writes"] is True
    assert scorecard["shadow_metrics"][0]["workflow_id"] == workflow
    assert len(scorecard["promotions_to_l3"]) == 1
    assert scorecard["zero_unapproved_writes_confirmed"] is True
    assert scorecard["status"] == "ready_for_owner_review"
    assert "owner-reported" in scorecard["business_criteria_note"]
    assert "paid_schools" not in scorecard
    assert "zero unapproved writes=True" in scorecard["human_readable"]
    assert any(e.event_type == "promotion.scorecard_built" for e in audit.events())
    # Cross-tenant scorecard sees nothing from this tenant.
    beta_card = gate.scorecard(beta, year=2026, month=12, now=clock())
    assert beta_card["roi"]["outcomes"] == 0
    assert beta_card["promotions_to_l3"] == []
    assert beta_card["shadow_metrics"] == []

    # Promotion rollback returns the workflow to shadow with an audited reason.
    with pytest.raises(PermissionError):
        gate.revoke_promotion(
            make_actor(roles=("teacher",)),
            workflow_id=workflow,
            skill_id=skill,
            reason="try",
            now=clock(),
        )
    with pytest.raises(PromotionError):
        gate.revoke_promotion(
            actor, workflow_id=workflow, skill_id=skill, reason="", now=clock()
        )
    gate.revoke_promotion(
        actor,
        workflow_id=workflow,
        skill_id=skill,
        reason="monitoring concern",
        now=clock(),
    )
    assert gate.current_level(actor, workflow, skill) == "shadow"
    assert gate.promotions(actor) == ()
    rolled = [e for e in audit.events() if e.event_type == "promotion.rolled_back"]
    assert rolled and rolled[-1].payload["reason"] == "monitoring concern"
