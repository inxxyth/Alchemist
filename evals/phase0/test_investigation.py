"""P0.7 — CSDM metrics, DQ preflight, deterministic investigation artifact."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from alan_platform.tenancy import TenantViolation
from data.csdm.metrics import (
    MetricScope,
    UndefinedMetricError,
    default_registry,
)
from domain_engines.investigation.artifact import (
    ArtifactVerificationError,
    assert_artifact_valid,
    verify_artifact,
)
from domain_engines.investigation.engine import (
    InvestigationEngine,
    query_metric_or_refusal,
    stage_artifact_actions,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.approvals import ApprovalStatus


def _attendance_artifact(dataset, actor):
    engine = InvestigationEngine()
    return engine.investigate(
        actor,
        dataset,
        topic="attendance",
        scope={"grade": "8", "subgroups": ["support_plan"]},
        now=AS_OF,
    )


def _assessment_artifact(dataset, actor):
    engine = InvestigationEngine()
    return engine.investigate(
        actor,
        dataset,
        topic="assessment",
        scope={"grade": "8", "subject": "Mathematics", "subgroups": ["support_plan"]},
        now=AS_OF,
    )


def test_attendance_investigation_artifact_is_verified_and_generic():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    result = _attendance_artifact(dataset, actor)
    assert result.ok and result.refusal is None
    artifact = result.artifact
    assert artifact is not None
    assert artifact.topic == "attendance"
    assert verify_artifact(artifact) == ()
    assert_artifact_valid(artifact)
    assert artifact.version == "1.0"
    assert artifact.status == "complete"
    assert artifact.trigger_source == "human_question"
    assert artifact.evidence_ledger
    assert all(item.query_plan_hash and item.row_range_or_aggregate_hash for item in artifact.evidence_ledger)
    assert all(item.access_check["tenant_match"] is True for item in artifact.evidence_ledger)
    assert artifact.metric_definitions
    assert artifact.follow_up["metric_id"] == "attendance_rate"
    assert artifact.follow_up["recheck_after_days"] == 14
    assert artifact.follow_up["status"] == "proposed_subscription"

    kinds = [d.kind for d in artifact.decompositions]
    assert kinds == ["kpi_tiles", "driver_bars", "trend_vs_control"]
    kpi = artifact.decompositions[0].data["tiles"]
    assert [tile["label"] for tile in kpi][0].startswith("Grade 8 attendance")
    current_tile = kpi[0]
    baseline_tile = kpi[1]
    delta_tile = kpi[2]
    assert current_tile["value"] < baseline_tile["value"]
    assert delta_tile["value"] < 0
    assert delta_tile["evidence_id"] in {i.evidence_id for i in artifact.evidence_ledger}

    bars = {bar["label"]: bar for bar in artifact.decompositions[1].data["bars"]}
    assert {"8A", "8B", "8C"}.issubset(bars)
    assert bars["8B"]["value"] < 0 and bars["8B"]["value"] < bars["8A"]["value"]
    assert bars["8A"]["value"] > -1.0
    assert bars["8C"]["value"] > -1.0
    subgroup_bar = bars["Subgroup: support_plan"]
    assert subgroup_bar["suppressed"] is True
    assert subgroup_bar["value"] is None
    assert subgroup_bar["evidence_id"] is None
    assert any("suppression" in c.lower() for c in artifact.caveats)
    # No suppressed subgroup evidence leaked to the ledger.
    assert all(
        item.source_scope.get("subgroup") != "support_plan"
        for item in artifact.evidence_ledger
    )

    points = artifact.decompositions[2].data["points"]
    assert len(points) == 8
    assert all(point["value"] is not None and point["control_value"] is not None for point in points)
    assert any(point["value"] < point["control_value"] for point in points)

    assert [h.rank for h in artifact.hypotheses] == list(
        range(1, len(artifact.hypotheses) + 1)
    )
    assert all(h.evidence_grade in ("A", "B", "C") for h in artifact.hypotheses)
    assert all(h.evidence_ids for h in artifact.hypotheses)
    assert any("clinic" in h.statement.lower() for h in artifact.hypotheses)
    assert any("attendance decreased" in h.statement.lower() for h in artifact.hypotheses)

    assert all(f.evidence_ids for f in artifact.findings)
    headline = next(f for f in artifact.findings if f.id == "headline")
    assert "Grade 8" in headline.text
    assert "percentage points" in headline.text
    assert any(f["code"] == "UNMARKED_SESSIONS" for f in artifact.data_quality)
    assert any("unmarked" in c.lower() for c in artifact.caveats)
    assert all(a.autonomy_level in ("L2", "L3") for a in artifact.actions)
    assert all(a.evidence_ids for a in artifact.actions)
    assert len(artifact.actions) >= 2


def test_assessment_investigation_artifact_uses_same_schema_and_published_only():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    result = _assessment_artifact(dataset, actor)
    assert result.ok and result.refusal is None
    artifact = result.artifact
    assert artifact is not None
    assert artifact.topic == "assessment"
    assert verify_artifact(artifact) == ()
    kinds = [d.kind for d in artifact.decompositions]
    assert kinds == ["kpi_tiles", "driver_bars", "trend_vs_control"]

    tiles = artifact.decompositions[0].data["tiles"]
    assert tiles[0]["value"] < tiles[1]["value"]
    assert tiles[2]["value"] < 0
    bars = {bar["label"]: bar for bar in artifact.decompositions[1].data["bars"]}
    assert bars["8A"]["value"] > -1.0
    assert bars["8B"]["value"] < -5.0
    assert bars["8C"]["value"] < -3.0
    assert bars["Subgroup: support_plan"]["suppressed"] is True
    assert bars["Subgroup: support_plan"]["value"] is None

    points = artifact.decompositions[2].data["points"]
    assert [p["label"] for p in points] == ["8A", "8B", "8C"]
    assert all(p["value"] is not None and p["control_value"] is not None for p in points)

    assert any("rubric" in h.statement.lower() or "assessment" in h.statement.lower() for h in artifact.hypotheses)
    grades = {h.evidence_grade for h in artifact.hypotheses}
    assert "A" in grades or "B" in grades
    assert "C" in grades
    assert any(
        f["code"] == "MISSING_GRADES" for f in artifact.data_quality
    )
    assert any(
        f["code"] == "UNPUBLISHED_ASSESSMENT" for f in artifact.data_quality
    )
    assert any("missing" in c.lower() for c in artifact.caveats)
    # Unpublished assessment never enters the evidence ledger query plans.
    serialised_plans = " ".join(
        str(item.to_dict()["calculation"]) + str(item.source_scope)
        for item in artifact.evidence_ledger
    )
    assert "u6-unpub" not in serialised_plans
    assert all(item.metric_id in {"avg_assessment_score"} for item in artifact.evidence_ledger)
    assert all(item.metric_version == "1.0" for item in artifact.evidence_ledger)

    action_types = {a.action_type for a in artifact.actions}
    assert "grade_moderation_review" in action_types
    assert "gradebook_data_backfill" in action_types
    backfill = next(a for a in artifact.actions if a.action_type == "gradebook_data_backfill")
    assert backfill.action_class == "RECORD_WRITE"
    assert backfill.autonomy_level == "L3"


def test_artifact_verifier_rejects_fabricated_or_uncited_claims():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    artifact = _attendance_artifact(dataset, actor).artifact
    assert artifact is not None
    assert verify_artifact(artifact) == ()

    kpi = artifact.decompositions[0]
    tampered_tiles = [dict(t) for t in kpi.data["tiles"]]
    tampered_tiles[2]["value"] = tampered_tiles[2]["value"] - 99.0
    tampered_kpi = replace(kpi, data={"tiles": tampered_tiles})
    tampered = replace(
        artifact,
        decompositions=(tampered_kpi,) + artifact.decompositions[1:],
    )
    issues = verify_artifact(tampered)
    assert issues and any("claims" in issue for issue in issues)
    with pytest.raises(ArtifactVerificationError):
        assert_artifact_valid(tampered)

    # Numeric finding without citations is rejected.
    headline = artifact.findings[0]
    uncited = replace(
        artifact,
        findings=(replace(headline, evidence_ids=()),) + artifact.findings[1:],
    )
    issues = verify_artifact(uncited)
    assert any("numeric text without evidence" in issue for issue in issues)

    # Unknown evidence reference is rejected.
    bad_ref = replace(
        artifact,
        hypotheses=(replace(artifact.hypotheses[0], evidence_ids=("ev_999999",)),)
        + artifact.hypotheses[1:],
    )
    issues = verify_artifact(bad_ref)
    assert any("unknown evidence" in issue for issue in issues)

    # Suppressed cell must not expose a value.
    driver = artifact.decompositions[1]
    bars = [dict(b) for b in driver.data["bars"]]
    for bar in bars:
        if bar.get("suppressed"):
            bar["value"] = 50.0
    bad_driver = replace(driver, data={"bars": bars})
    issues = verify_artifact(
        replace(artifact, decompositions=(artifact.decompositions[0], bad_driver) + artifact.decompositions[2:])
    )
    assert any("suppressed cell" in issue for issue in issues)


def test_actions_stage_only_through_gate_and_never_execute():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    artifact = _attendance_artifact(dataset, actor).artifact
    assert artifact is not None
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    staged = stage_artifact_actions(
        artifact,
        actor,
        approvals,
        expires_at=AS_OF + timedelta(hours=6),
        now=AS_OF,
    )
    assert len(staged) == len(artifact.actions)
    assert all(a.status is ApprovalStatus.PENDING_HUMAN_APPROVAL for a in staged)
    assert all(a.approval_token is None for a in staged)
    assert all(
        a.action_type == action.action_type
        and a.evidence_ids == action.evidence_ids
        and a.recommendation == action.title
        for a, action in zip(staged, artifact.actions)
    )
    assert audit.count("approval.staged") == len(staged)
    assert audit.count("action.executed") == 0
    assert dispatcher.records(actor) == ()
    again = stage_artifact_actions(
        artifact,
        actor,
        approvals,
        expires_at=AS_OF + timedelta(hours=6),
        now=AS_OF,
    )
    assert [a.id for a in again] == [a.id for a in staged]
    assert audit.count("approval.staged") == len(staged)

    # Assessment actions also stage behind Gate, including RECORD_WRITE L3.
    assessment = _assessment_artifact(dataset, actor).artifact
    assert assessment is not None
    staged_assessment = stage_artifact_actions(
        assessment,
        actor,
        approvals,
        expires_at=AS_OF + timedelta(hours=6),
        now=AS_OF,
    )
    assert len(staged_assessment) == len(assessment.actions)
    assert all(a.status is ApprovalStatus.PENDING_HUMAN_APPROVAL for a in staged_assessment)
    backfill = next(
        a for a in staged_assessment if a.action_type == "gradebook_data_backfill"
    )
    assert backfill.action_class.value == "RECORD_WRITE"
    assert backfill.autonomy_level.name == "L3"
    assert backfill.approval_token is None


def test_stale_data_and_insufficient_data_refuse_with_plain_english():
    dataset = generate()
    engine = InvestigationEngine()
    beta = make_actor(school_key="beta", roles=("principal",))
    stale = engine.investigate(
        beta,
        dataset,
        topic="attendance",
        scope={"grade": "7"},
        now=AS_OF,
    )
    assert stale.artifact is None
    assert stale.refusal is not None
    assert stale.refusal.code == "STALE_DATA"
    assert "STALE_DATA" not in stale.refusal.message
    assert "stale" in stale.refusal.message.lower()
    assert "refresh" in stale.refusal.message.lower()
    assert stale.refusal.missing and stale.refusal.next_steps
    assert is_not_bare(stale.refusal.message)

    alpha = make_actor(roles=("principal",))
    no_scope = engine.investigate(
        alpha, dataset, topic="attendance", scope={}, now=AS_OF
    )
    assert no_scope.refusal is not None and no_scope.refusal.code == "INSUFFICIENT_DATA"
    assert no_scope.artifact is None
    assert "INSUFFICIENT_DATA" not in no_scope.refusal.message

    empty_scope = engine.investigate(
        alpha, dataset, topic="attendance", scope={"grade": "12"}, now=AS_OF
    )
    assert empty_scope.refusal is not None
    assert empty_scope.refusal.code == "INSUFFICIENT_DATA"
    assert empty_scope.artifact is None
    assert empty_scope.refusal.missing and empty_scope.refusal.next_steps

    unknown_subject = engine.investigate(
        alpha,
        dataset,
        topic="assessment",
        scope={"grade": "8", "subject": "Astronomy"},
        now=AS_OF,
    )
    assert unknown_subject.refusal is not None
    assert unknown_subject.refusal.code == "INSUFFICIENT_DATA"
    assert unknown_subject.artifact is None

    missing_baseline = engine.investigate(
        alpha,
        dataset,
        topic="assessment",
        scope={"grade": "7", "subject": "Mathematics"},
        now=AS_OF,
    )
    assert missing_baseline.refusal is not None
    assert missing_baseline.refusal.code == "INSUFFICIENT_DATA"
    assert "INSUFFICIENT_DATA" not in missing_baseline.refusal.message


def is_not_bare(text: str) -> bool:
    from agent_core.refusal import is_bare_machine_code

    return not is_bare_machine_code(text)


def test_undefined_metric_refusal_and_tenant_isolation():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    registry = default_registry()
    with pytest.raises(UndefinedMetricError):
        registry.definition("metric_not_defined")
    result, refusal = query_metric_or_refusal(
        registry, "metric_not_defined", dataset, actor, MetricScope(grade="8")
    )
    assert result is None
    assert refusal is not None
    assert refusal.code == "UNDEFINED_METRIC"
    assert "UNDEFINED_METRIC" not in refusal.message
    assert refusal.missing and refusal.next_steps

    outsider = make_actor(roles=("principal",), group_id="other-group")
    engine = InvestigationEngine()
    with pytest.raises(TenantViolation):
        engine.investigate(
            outsider,
            dataset,
            topic="attendance",
            scope={"grade": "8"},
            now=AS_OF,
        )
    with pytest.raises(TenantViolation):
        registry.compute(
            "attendance_rate",
            dataset,
            actor=outsider,
            scope=MetricScope(grade="8"),
        )


def test_attendance_improvement_does_not_report_a_section_decline():
    from bench.render_demo.scenarios import seed_erp
    from bench.workspace_bridge import workspace_dataset_from_erp

    dataset = workspace_dataset_from_erp(seed_erp(), synced_at=AS_OF)
    result = InvestigationEngine().investigate(
        make_actor(roles=("principal",)),
        dataset,
        topic="attendance",
        scope={"grade": "8", "baseline_weeks": [1, 4], "current_weeks": [6, 8]},
        now=AS_OF,
    )
    assert result.ok and result.artifact is not None
    artifact = result.artifact
    assert artifact.decompositions[0].data["tiles"][2]["value"] > 0
    assert not any("attendance decreased" in item.statement.lower() for item in artifact.hypotheses)
    section = next(item for item in artifact.findings if item.id == "worst_section")
    assert "decline" not in section.text and "+" in section.text
