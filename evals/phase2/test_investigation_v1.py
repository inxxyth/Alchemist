"""P2.2 — investigation engine v1, reusable patterns, persistence and Gate staging."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.investigation.artifact import verify_artifact
from domain_engines.investigation.v1 import (
    BANNED_STIGMATISING_TERMS,
    InvestigationPattern,
    InvestigationQuery,
    InvestigationRepository,
    InvestigationServiceV1,
    StigmatisingLabelError,
    assert_no_stigmatising_labels,
    detect_change_point,
    linear_forecast,
    mean_confidence_interval,
    replay_hash,
    wilson_interval,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.approvals import ApprovalStatus


def _service(clock):
    audit, approvals, dispatcher = gate_stack(clock)
    repo = InvestigationRepository(audit=audit, clock=clock)
    service = InvestigationServiceV1(audit=audit, repository=repo, clock=clock)
    return service, repo, audit, approvals, dispatcher


def test_statistical_helpers_are_deterministic_and_bounded():
    ci = wilson_interval(80, 100)
    assert 0.0 <= ci[0] < 0.8 < ci[1] <= 1.0
    assert wilson_interval(80, 100) == ci
    mean_ci = mean_confidence_interval([10.0, 12.0, 11.0, 13.0])
    assert mean_ci["mean"] == 11.5
    assert mean_ci["sample_size"] == 4
    assert mean_ci["ci_low"] <= mean_ci["mean"] <= mean_ci["ci_high"]
    forecast = linear_forecast([10.0, 12.0, 14.0], periods=2)
    assert [round(v, 2) for v in forecast] == [16.0, 18.0]
    assert detect_change_point([90.0, 90.0, 90.0, 70.0, 70.0, 70.0]) == 3
    assert detect_change_point([80.0, 81.0]) is None
    for term in BANNED_STIGMATISING_TERMS:
        with pytest.raises(StigmatisingLabelError):
            assert_no_stigmatising_labels(f"This is a {term} student")
    assert_no_stigmatising_labels("Attendance changed in section 8B.")


def test_golden_attendance_and_assessment_reconcile_to_synthetic_truth():
    dataset = generate()
    clock = Clock(AS_OF)
    service, repo, audit, approvals, dispatcher = _service(clock)
    actor = make_actor(roles=("principal",))

    attendance_query = InvestigationQuery(
        topic="attendance",
        scope={"grade": "8", "subgroups": ["support_plan"]},
        pattern=InvestigationPattern.TREND_CHANGE_POINT.value,
        comparator="control_grades",
    )
    result = service.investigate(actor, dataset, attendance_query, now=clock())
    assert result.ok and result.refusal is None and result.record is not None
    record = result.record
    assert record.schema_version == "1.0"
    assert record.pattern == "trend_change_point"
    assert record.comparator == "control_grades"
    assert verify_artifact(record.artifact) == ()
    assert repo.verify_replay(actor, record.record_id) is True
    assert record.replay_hash == replay_hash(
        record.artifact, record.statistical_checks, record.comparator
    )

    # Independent synthetic-truth reconciliation for grade 8 attendance weeks 6-8.
    grade8_students = {
        s.student_id
        for s in dataset.students
        if s.group_id == actor.group_id
        and s.school_id == actor.school_id
        and s.active
        and s.grade == "8"
    }
    marked_sessions = {
        s.session_id
        for s in dataset.sessions
        if s.group_id == actor.group_id
        and s.school_id == actor.school_id
        and s.section_id.startswith("syn-sec-alpha-8")
        and 6 <= s.week <= 8
        and s.marked
    }
    relevant = [
        e
        for e in dataset.attendance_events
        if e.group_id == actor.group_id
        and e.school_id == actor.school_id
        and e.student_id in grade8_students
        and e.session_id in marked_sessions
        and e.code in ("P", "L", "A")
    ]
    expected_rate = round(
        100.0 * sum(1 for e in relevant if e.code in ("P", "L")) / len(relevant), 2
    )
    current_items = [
        item
        for item in record.artifact.evidence_ledger
        if item.metric_id == "attendance_rate"
        and item.source_scope.get("grade") == "8"
        and item.source_scope.get("week_start") == 6
        and item.source_scope.get("week_end") == 8
    ]
    assert current_items and current_items[0].value == expected_rate
    assert current_items[0].query_plan_hash and current_items[0].row_range_or_aggregate_hash
    assert current_items[0].access_check["tenant_match"] is True
    # Every figure-bearing finding/hypothesis references evidence.
    for finding in record.artifact.findings:
        if any(ch.isdigit() for ch in finding.text):
            assert finding.evidence_ids
    for hypothesis in record.artifact.hypotheses:
        if any(ch.isdigit() for ch in hypothesis.statement):
            assert hypothesis.evidence_ids
    assert any(c.kind == "trend_change_point" for c in record.statistical_checks)
    assert all(c.sample_size >= 5 for c in record.statistical_checks)
    # Small-cell subgroup was suppressed with no leaked evidence.
    assert all(
        item.source_scope.get("subgroup") != "support_plan"
        for item in record.artifact.evidence_ledger
    )

    assessment_query = InvestigationQuery(
        topic="assessment",
        scope={"grade": "8", "subject": "Mathematics", "subgroups": ["support_plan"]},
        pattern=InvestigationPattern.COHORT_CONTROL.value,
        comparator="control_subject",
    )
    assessment = service.investigate(actor, dataset, assessment_query, now=clock())
    assert assessment.ok and assessment.record is not None
    a_rec = assessment.record
    assert verify_artifact(a_rec.artifact) == ()
    assert a_rec.topic == "assessment" and a_rec.pattern == "cohort_control"
    assert any(c.kind in ("cohort_control", "summary") for c in a_rec.statistical_checks)
    assert all(
        (c.ci_low is None or c.ci_low <= c.ci_high)
        for c in a_rec.statistical_checks
    )

    # Multiple investigations are listed/opened concurrently without overwriting.
    records = repo.list(actor)
    assert len(records) == 2
    assert {r.record_id for r in records} == {record.record_id, a_rec.record_id}
    opened = repo.open(actor, record.record_id)
    assert opened.artifact.artifact_id == record.artifact.artifact_id
    # Actions are staged only through the Gate; nothing is executed.
    staged = service.stage_actions(
        record,
        actor,
        approvals,
        expires_at=AS_OF + timedelta(hours=4),
        now=clock(),
    )
    assert staged and all(a.status is ApprovalStatus.PENDING_HUMAN_APPROVAL for a in staged)
    assert dispatcher.records(actor) == ()
    event_types = [e.event_type for e in audit.events()]
    assert "investigation.created" in event_types
    assert "investigation.actions_staged" in event_types


def test_clinic_finance_admissions_topics_support_patterns_and_refusals():
    dataset = generate()
    with_funnel = replace(
        dataset,
        markers={
            **dataset.markers,
            "admissions_funnel": {
                "enquiry": 40,
                "tour": 24,
                "application": 18,
                "offer": 8,
                "enrolled": 7,
            },
        },
    )
    clock = Clock(AS_OF)
    service, repo, audit, approvals, _ = _service(clock)
    actor = make_actor(roles=("principal",))

    clinic = service.investigate(
        actor,
        dataset,
        InvestigationQuery(
            topic="clinic",
            scope={},
            pattern=InvestigationPattern.EXCEPTION_LIST.value,
        ),
        now=clock(),
    )
    assert clinic.ok and clinic.record is not None
    clinic_rec = clinic.record
    assert verify_artifact(clinic_rec.artifact) == ()
    expected_visits = len(
        [v for v in dataset.clinic_visits if v.school_id == actor.school_id]
    )
    kpi = clinic_rec.artifact.decompositions[0].data["tiles"]
    assert any(t["value"] == expected_visits for t in kpi)
    assert all(
        "clinic_note" not in str(item.source_scope)
        and "student_name" not in str(item.source_scope)
        for item in clinic_rec.artifact.evidence_ledger
    )
    # Missing data / small-cell scope gives a justified refusal, not a chart.
    empty_clinic = service.investigate(
        actor,
        dataset,
        InvestigationQuery(
            topic="clinic",
            scope={"section_id": "syn-sec-alpha-9a"},
            pattern=InvestigationPattern.EXCEPTION_LIST.value,
        ),
        now=clock(),
    )
    assert empty_clinic.record is None and empty_clinic.refusal is not None
    assert empty_clinic.refusal.status == "refused"
    assert empty_clinic.refusal.code == "INSUFFICIENT_DATA"
    assert "INSUFFICIENT_DATA" not in empty_clinic.refusal.message

    finance = service.investigate(
        actor,
        dataset,
        InvestigationQuery(
            topic="finance",
            scope={},
            pattern=InvestigationPattern.FORECAST.value,
        ),
        now=clock(),
    )
    assert finance.ok and finance.record is not None
    fin_rec = finance.record
    assert verify_artifact(fin_rec.artifact) == ()
    overdue = [
        inv
        for inv in dataset.fee_invoices
        if inv.school_id == actor.school_id and inv.status == "overdue"
    ]
    tiles = fin_rec.artifact.decompositions[0].data["tiles"]
    assert any(t["value"] == len(overdue) for t in tiles)
    assert any(
        t["value"] == round(sum(float(i.amount_aed) for i in overdue), 2)
        for t in tiles
    )
    assert any(check.kind == "forecast" for check in fin_rec.statistical_checks)

    admissions = service.investigate(
        actor,
        with_funnel,
        InvestigationQuery(
            topic="admissions",
            scope={},
            pattern=InvestigationPattern.FUNNEL.value,
        ),
        now=clock(),
    )
    assert admissions.ok and admissions.record is not None
    assert verify_artifact(admissions.record.artifact) == ()
    assert admissions.record.pattern == "funnel"
    missing_funnel = service.investigate(
        actor,
        dataset,
        InvestigationQuery(
            topic="admissions",
            scope={},
            pattern=InvestigationPattern.FUNNEL.value,
        ),
        now=clock(),
    )
    assert missing_funnel.record is None and missing_funnel.refusal is not None
    assert missing_funnel.refusal.code == "INSUFFICIENT_DATA"
    assert "INSUFFICIENT_DATA" not in missing_funnel.refusal.message

    # Unsupported topic / invalid pattern are justified refusals.
    bad = service.investigate(
        actor,
        dataset,
        InvestigationQuery(topic="timetable", scope={}),
        now=clock(),
    )
    assert bad.refusal is not None and bad.refusal.code == "INSUFFICIENT_DATA"
    with pytest.raises(ValueError):
        InvestigationQuery(topic="attendance", scope={}, pattern="magic")


def test_dq_first_stale_data_refusal_and_repository_isolation_and_followup():
    dataset = generate()
    stale_sync = tuple(
        replace(s, last_success_at=AS_OF - timedelta(hours=48))
        if s.school_id == "syn-school-alpha" and s.dataset == "attendance"
        else s
        for s in dataset.sync_status
    )
    stale_dataset = replace(dataset, sync_status=stale_sync)
    clock = Clock(AS_OF)
    service, repo, audit, _, _ = _service(clock)
    actor = make_actor(roles=("principal",))
    result = service.investigate(
        actor,
        stale_dataset,
        InvestigationQuery(
            topic="attendance",
            scope={"grade": "8"},
            pattern=InvestigationPattern.TREND_CHANGE_POINT.value,
        ),
        now=clock(),
    )
    assert result.record is None and result.refusal is not None
    assert result.refusal.code == "STALE_DATA"
    assert "STALE_DATA" not in result.refusal.message
    assert repo.list(actor) == ()

    # Create a record then verify tenant isolation, replay verification and follow-up.
    ok = service.investigate(
        actor,
        dataset,
        InvestigationQuery(
            topic="clinic",
            scope={},
            pattern=InvestigationPattern.ROOT_CAUSE_CASE_FILE.value,
        ),
        now=clock(),
    )
    assert ok.ok and ok.record is not None
    record = ok.record
    assert repo.verify_replay(actor, record.record_id) is True
    beta = make_actor(school_key="beta", roles=("principal",))
    assert repo.list(beta) == ()
    with pytest.raises(TenantViolation):
        repo.open(beta, record.record_id)
    # Follow-up subscription becomes due deterministically.
    assert repo.follow_up_due(actor, clock()) == ()
    due_at = clock() + timedelta(days=record.follow_up_subscription["recheck_after_days"] + 1)
    due = repo.follow_up_due(actor, due_at)
    assert [r.record_id for r in due] == [record.record_id]
    assert record.follow_up_subscription["status"] == "proposed_subscription"
    # Audit contains tenant denial for cross-tenant access attempt.
    assert any(e.event_type == "tenant.cross_denied" for e in audit.events())
