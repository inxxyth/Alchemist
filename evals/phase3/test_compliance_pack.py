"""P3.4 — security/compliance pack, DR drills, retention and audit export."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from alan_platform.compliance import (
    AuditExportService,
    ComplianceError,
    DrDrillService,
    RetentionService,
    SecurityProgramme,
    breach_notification_runbook,
    build_dpia_pack,
    compliance_pack,
    incident_response_runbook,
    readiness_checklist,
    subprocessor_list,
)
from alan_platform.tenancy import TenantViolation
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def test_compliance_pack_is_honest_about_uncertified_status():
    pack = compliance_pack()
    assert pack["certification_status"] == "not_certified"
    assert pack["dpia"]["status"] == "synthetic-template"
    assert pack["dpia"]["requires_dpo_review"] is True
    assert len(pack["dpia"]["processing_activities"]) >= 3
    assert "risk_register" in pack["dpia"]
    assert pack["subprocessors"]["status"] == "synthetic-template"
    assert any(s["name"] == "OpenRouter" for s in pack["subprocessors"]["subprocessors"])
    readme = readiness_checklist()
    assert readme["certification_status"] == "not_certified"
    assert "no iso 27001" in readme["certification_claim"].lower()
    statuses = {item["control"]: item["status"] for item in readme["items"]}
    assert statuses["independent_pen_test"] == "external_pending"
    assert statuses["iso27001_or_soc2_audit"] == "external_pending"
    assert incident_response_runbook()["kill_switch_required"] is True
    assert breach_notification_runbook()["regulator_notification_target_hours"] == 72
    assert build_dpia_pack()["status"] == "synthetic-template"
    assert subprocessor_list()["dpa_template_sections"]


def test_security_findings_require_remediation_or_owner_risk_acceptance():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    programme = SecurityProgramme(audit=audit, clock=clock)
    admin = make_actor(roles=("it_admin",))
    owner = make_actor(roles=("principal",), actor_id="syn-owner")
    engineer = make_actor(roles=("teacher",), actor_id="syn-teacher")

    with pytest.raises(ComplianceError):
        programme.record_finding(engineer, severity="P0", area="gate", title="synthetic")
    finding = programme.record_finding(
        admin, severity="P0", area="gate", title="synthetic approval bypass probe", now=clock()
    )
    procedure = programme.record_finding(admin, severity="P3", area="docs", title="synthetic typo", now=clock())
    summary = programme.summary(admin, now=clock())
    assert summary["release_ready"] is False
    assert summary["release_blockers"] == [finding.finding_id]
    with pytest.raises(ComplianceError):
        programme.accept_risk(
            engineer,
            finding_id=finding.finding_id,
            reason="not allowed",
            expires_at=clock() + timedelta(days=10),
            now=clock(),
        )
    programme.accept_risk(
        owner,
        finding_id=finding.finding_id,
        reason="synthetic compensating control accepted by owner",
        expires_at=clock() + timedelta(days=30),
        now=clock(),
    )
    assert programme.summary(admin, now=clock())["release_ready"] is True
    # Expired acceptance becomes an open blocker again.
    later = clock() + timedelta(days=31)
    assert programme.summary(admin, now=later)["release_ready"] is False
    programme.close_finding(
        admin,
        finding_id=finding.finding_id,
        remediation="added regression test",
        evidence_ref="evals/phase3/test_compliance_pack.py",
        now=clock(),
    )
    closed = programme.close_finding(
        admin,
        finding_id=procedure.finding_id,
        remediation="fixed wording",
        evidence_ref="docs/planning/alan/evidence/phase-3.md",
        now=clock(),
    )
    assert closed.status == "closed"
    assert programme.summary(admin, now=later)["release_ready"] is True
    events = {event.event_type for event in audit.for_tenant(admin.group_id, admin.school_id)}
    assert {
        "security.finding_recorded",
        "security.finding_closed",
        "security.risk_accepted",
    } <= events


def test_dr_backup_restore_retention_and_gated_deletion_with_receipt():
    clock = Clock(AS_OF)
    audit, approvals, _dispatcher = gate_stack(clock)
    dr = DrDrillService(audit=audit, clock=clock)
    retention = RetentionService(audit=audit, approvals=approvals, clock=clock)
    admin = make_actor(roles=("it_admin",))
    dpo = make_actor(roles=("dpo",), actor_id="syn-dpo")
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")

    with pytest.raises(ComplianceError):
        dr.record_backup(
            admin,
            backup_ref="syn-backup-001",
            digest="sha256:abc",
            encrypted=False,
            key_ref="BACKUP_KEY",
            now=clock(),
        )
    backup = dr.record_backup(
        admin,
        backup_ref="syn-backup-001",
        digest="sha256:abc123",
        encrypted=True,
        key_ref="BACKUP_KEY",
        now=clock(),
    )
    good = dr.restore_drill(
        admin,
        backup_id=backup.backup_id,
        restored_digest=backup.digest,
        data_loss_minutes=5,
        restore_minutes=90,
        now=clock(),
    )
    assert good.passed is True and good.blockers == ()
    bad = dr.restore_drill(
        admin,
        backup_id=backup.backup_id,
        restored_digest="sha256:different",
        data_loss_minutes=30,
        restore_minutes=300,
        now=clock(),
    )
    assert bad.passed is False
    blockers = " ".join(bad.blockers)
    assert "digest" in blockers and "RPO" in blockers and "RTO" in blockers
    events = {event.event_type for event in audit.for_tenant(admin.group_id, admin.school_id)}
    assert {"dr.backup_recorded", "dr.drill_completed", "dr.drill_failed"} <= events

    # Retention policy and TTL purge.
    retention.set_policy(admin, data_class="D2", retention_days=30, now=clock())
    with pytest.raises(ComplianceError):
        retention.set_policy(teacher, data_class="D2", retention_days=30, now=clock())
    old = {"id": "r-old", "data_class": "D2", "created_at": clock() - timedelta(days=45)}
    fresh = {"id": "r-new", "data_class": "D2", "created_at": clock() - timedelta(days=5)}
    purged = retention.purge_expired(admin, records=[old, fresh], now=clock())
    assert purged["purged"] == ["r-old"] and purged["retained"] == ["r-new"]

    # Deletion requires staged dual-control Gate approval, then issues a receipt.
    with pytest.raises(ComplianceError):
        retention.request_deletion(teacher, subject_ref="syn-subject-001", scope="all", reason="synthetic erasure", now=clock())
    approval = retention.request_deletion(
        admin,
        subject_ref="syn-subject-001",
        scope="all",
        reason="synthetic erasure request",
        now=clock(),
    )
    with pytest.raises(ComplianceError):
        retention.execute_deletion(
            admin,
            approval_id=approval.id,
            stores=("memory", "knowledge_graph", "vector_index", "session"),
            now=clock(),
        )
    approvals.approve(admin, approval.id, reason="first approver", now=clock())
    approvals.approve(dpo, approval.id, reason="second approver", now=clock())
    with pytest.raises(ComplianceError):
        retention.execute_deletion(
            admin,
            approval_id=approval.id,
            stores=("memory", "unapproved_store"),
            now=clock(),
        )
    receipt = retention.execute_deletion(
        admin,
        approval_id=approval.id,
        stores=("memory", "knowledge_graph", "vector_index", "session"),
        now=clock(),
    )
    assert receipt.subject_hash and len(receipt.subject_hash) == 64
    assert "syn-subject-001" not in str(receipt.to_dict())
    assert receipt.approval_id == approval.id
    assert receipt.receipt_digest
    assert retention.receipts(admin) == (receipt,)
    assert "retention.deletion_completed" in {
        event.event_type for event in audit.for_tenant(admin.group_id, admin.school_id)
    }


def test_audit_export_is_chain_verified_tenant_scoped_and_incremental():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    exporter = AuditExportService(audit=audit, clock=clock)
    admin = make_actor(roles=("it_admin",))
    beta_admin = make_actor(school_key="beta", roles=("it_admin",))
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")
    audit.append(
        group_id=admin.group_id,
        school_id=admin.school_id,
        actor_id=admin.actor_id,
        event_type="test.event_one",
        subject_id="synthetic",
        payload={"ok": True},
        occurred_at=clock(),
    )
    audit.append(
        group_id=admin.group_id,
        school_id=admin.school_id,
        actor_id=admin.actor_id,
        event_type="test.event_two",
        subject_id="synthetic",
        payload={"ok": True},
        occurred_at=clock(),
    )
    first = exporter.export_ndjson(admin, school_id=admin.school_id, after_seq=0, now=clock())
    assert first.event_count == 2
    assert all(json.loads(line)["group_id"] == admin.group_id for line in first.lines)
    assert first.digest
    with pytest.raises(ComplianceError):
        exporter.export_ndjson(teacher, school_id=teacher.school_id, now=clock())
    with pytest.raises(TenantViolation):
        exporter.export_ndjson(admin, school_id="syn-school-beta", now=clock())
    with pytest.raises(TenantViolation):
        exporter.export_ndjson(beta_admin, school_id=admin.school_id, now=clock())
    assert audit.verify_chain() is True
    # Incremental export after the last seq picks up only the export audit row.
    second = exporter.export_ndjson(
        admin, school_id=admin.school_id, after_seq=first.last_seq, now=clock()
    )
    assert second.event_count == 1
    assert json.loads(second.lines[0])["event_type"] == "audit.exported"
