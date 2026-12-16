"""Phase 1 P1.5 — data pipeline, Data Health and governed views."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.policy import Domain
from alan_platform.tenancy import ActorContext, BreakGlassGrant, TenantViolation
from data.csdm.governed import GovernedViewService
from data.csdm.quality import preflight
from data.pipeline.pipeline import DataHealth, DataPipeline, assess_data_health
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF, generate


def test_pipeline_ingest_is_idempotent_watermarked_and_immutable():
    clock = Clock(AS_OF)
    pipeline = DataPipeline(clock=clock)
    actor = make_actor(roles=("it_admin",))
    pipeline.register_source(
        actor,
        source_id="sis-synthetic",
        tier=3,
        schema={"students": ("id", "name", "updated_at")},
    )
    first = {
        "students": [
            {"id": "syn-1", "name": "Synthetic Student One", "updated_at": "2026-12-10T10:00:00+04:00"},
            {"id": "syn-2", "name": "Synthetic Student Two", "updated_at": "2026-12-10T10:05:00+04:00"},
        ]
    }
    report = pipeline.ingest(actor, "sis-synthetic", first, now=AS_OF)
    assert report.revision == 1
    assert report.watermark == "rev-0001"
    assert report.rows_upserted == 2
    assert report.rows_skipped == 0
    assert report.drift_fields == ()
    assert report.claims_blocked is False
    assert report.freshness_hours == 0.0

    again = pipeline.ingest(actor, "sis-synthetic", first, now=AS_OF + timedelta(minutes=30))
    assert again.revision == 1
    assert again.watermark == "rev-0001"
    assert again.rows_upserted == 0
    assert again.rows_skipped == 2
    assert again.freshness_hours == 0.5

    changed = {
        "students": [
            {"id": "syn-1", "name": "Synthetic Student One", "updated_at": "2026-12-10T11:00:00+04:00"},
            {"id": "syn-2", "name": "Synthetic Student Two", "updated_at": "2026-12-10T10:05:00+04:00"},
        ]
    }
    third = pipeline.ingest(actor, "sis-synthetic", changed, now=AS_OF + timedelta(hours=1))
    assert third.revision == 2
    assert third.watermark == "rev-0002"
    assert third.rows_upserted == 1
    assert third.rows_skipped == 1
    assert third.freshness_hours == 0.0
    # Bronze history is append-only (three immutable batches, latest two revisions).
    assert pipeline.batch_count(actor, "sis-synthetic") == 3
    stored = pipeline.current_rows(actor, "sis-synthetic", "students")
    assert len(stored) == 2
    assert next(r for r in stored if r["id"] == "syn-1")["updated_at"] == "2026-12-10T11:00:00+04:00"

    other = make_actor(school_key="beta", roles=("it_admin",))
    with pytest.raises(TenantViolation):
        pipeline.ingest(other, "sis-synthetic", first, now=AS_OF)


def test_schema_drift_blocks_claims_and_degrades_health():
    clock = Clock(AS_OF)
    pipeline = DataPipeline(clock=clock)
    actor = make_actor(roles=("it_admin",))
    pipeline.register_source(
        actor,
        source_id="sis-synthetic",
        tier=3,
        schema={"students": ("id", "name", "updated_at")},
    )
    drifted = {
        "students": [
            {
                "id": "syn-1",
                "name": "Synthetic Student One",
                "updated_at": "2026-12-10T10:00:00+04:00",
                "unexpected_field": "drift",
            }
        ]
    }
    report = pipeline.ingest(actor, "sis-synthetic", drifted, now=AS_OF)
    assert report.drift_fields == ("students.unexpected_field",)
    assert report.claims_blocked is True
    assert report.data_health.score < 100
    assert "schema drift" in " ".join(report.data_health.reasons).lower()
    assert report.data_health.remediation
    assert report.remediation


def test_data_health_assessment_from_preflight_findings():
    dataset = generate()
    actor = make_actor(school_key="beta", roles=("principal",))
    report = preflight(dataset, actor=actor, now=AS_OF)
    health = assess_data_health(report)
    assert isinstance(health, DataHealth)
    assert 0 <= health.score < 100
    assert health.grade in ("degraded", "needs_attention")
    assert health.reasons
    assert health.remediation
    clean = preflight(
        dataset, actor=make_actor(school_key="alpha", roles=("principal",)), now=AS_OF
    )
    # Even the alpha fixture exposes its known gaps; score must stay bounded.
    alpha_health = assess_data_health(clean)
    assert 0 <= alpha_health.score <= 100
    assert alpha_health.score < 100 if clean.findings else True


def test_governed_views_apply_masks_pseudonymisation_and_denials():
    actor = make_actor(roles=("teacher",))
    service = GovernedViewService(
        actor=actor,
        # tenant comes from actor; school check uses actor.school_id
    )
    clinic_record = {
        "id": "syn-clinic-1",
        "student_id": "syn-stu-001",
        "student_name": "Synthetic Student",
        "clinical_detail": "private clinic note",
        "date": "2026-12-01",
    }
    result = service.records(Domain.CLINIC, [clinic_record])
    assert result.allowed is True
    assert result.audit_required is True
    assert result.records[0]["clinical_detail"] == "[masked]"
    assert result.records[0]["student_name"] == "[masked]"
    assert result.records[0]["date"] == "2026-12-01"
    assert "private clinic note" not in str(result.records)

    finance = service.records(Domain.FINANCE, [{"id": "fee-1", "amount": 100}])
    assert finance.allowed is False
    assert finance.records == ()
    assert any(o.kind == "deny" for o in finance.decision.obligations)

    nurse = GovernedViewService(actor=make_actor(roles=("nurse",)))
    full = nurse.records(Domain.CLINIC, [clinic_record])
    assert full.allowed is True
    assert full.records[0]["clinical_detail"] == "private clinic note"
    assert "field_encryption" in [o.kind for o in full.decision.obligations]

    auditor = GovernedViewService(actor=make_actor(roles=("auditor",)))
    pseudo = auditor.records(Domain.STUDENT, [{"id": "s1", "student_name": "Synthetic Student"}])
    assert pseudo.allowed is True
    assert pseudo.records[0]["student_name"].startswith("pseudo_")
    assert "Synthetic Student" not in str(pseudo.records)

    cross = service.records(
        Domain.STUDENT,
        [{"id": "s1"}],
        resource_school_id="syn-school-beta",
    )
    assert cross.allowed is False
    assert any(o.detail == "denied_cross_tenant" for o in cross.decision.obligations)


def test_governed_aggregate_suppresses_small_cells_and_break_glass_detail():
    service = GovernedViewService(actor=make_actor(roles=("attendance_officer",)))
    small = service.aggregate(Domain.GRADES, value=88.5, count=4, unit="%")
    assert small.allowed is True
    assert small.cell.suppressed is True
    assert small.cell.value is None
    assert small.cell.reason == "small_cell_suppression"
    ok = service.aggregate(Domain.GRADES, value=88.5, count=5, unit="%")
    assert ok.cell.suppressed is False
    assert ok.cell.value == 88.5
    zero = service.aggregate(Domain.GRADES, value=0, count=0)
    assert zero.cell.suppressed is True
    assert zero.cell.reason == "no_data"

    base = make_actor(roles=("principal",))
    principal = ActorContext(
        actor_id=base.actor_id,
        actor_type=base.actor_type,
        role_ids=base.role_ids,
        group_id=base.group_id,
        school_id=base.school_id,
        scopes=base.scopes,
        session_id=base.session_id,
        break_glass=BreakGlassGrant(
            reason="Urgent welfare review",
            granted_by="syn-actor-dpo",
            expires_at=AS_OF + timedelta(hours=1),
            mfa_verified=True,
            dpo_notified=True,
        ),
    )
    detail = GovernedViewService(actor=principal).records(
        Domain.CLINIC,
        [{"id": "c1", "clinical_detail": "restricted detail"}],
        needs_detail=True,
        now=AS_OF,
    )
    assert detail.allowed is True
    assert detail.records[0]["clinical_detail"] == "restricted detail"
    assert "notify_dpo" in [o.kind for o in detail.decision.obligations]
    assert detail.break_glass_used is True
