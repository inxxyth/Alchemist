"""Phase 5 P5.4 PostgreSQL repositories, audit, outbox and evidence tests."""
from __future__ import annotations

import copy
import hashlib
import uuid
from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb

from alan_platform.tenancy import TenantViolation
from app.db import tenant_cursor
from app.repositories import (
    ApprovalDecision,
    EnterpriseRepositories,
    RepositoryConflict,
    RepositoryTenantError,
    ServiceIdentityRecord,
    StoredOutboxEntry,
    StoredTodayBrief,
    verify_audit_chain,
)
from data.csdm.metrics import (
    ATTENDANCE_RATE,
    MetricDefinition,
    MetricResult,
)
from data.pipeline.pipeline import DataHealth
from domain_engines.proactive.engine import CaseDecision, CaseRecord, CaseState
from domain_engines.proactive.today import Signal, Task, TodayService
from domain_engines.skills.engine import SkillPackage, SkillRegistry
from domain_engines.skills.marketplace import MarketplacePack
from evals.phase0.helpers import Clock, SECRET, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ContentHashMismatch, GateError, compute_content_hash
from gate.audit import GENESIS_HASH
from gate.evidence import EvidenceLedger
from gate.outbox import OutboxRecord, OutboxStatus

APP_ROLE = "ent_app_test"
AS_OF_UTC = AS_OF.astimezone(__import__("datetime").timezone.utc).isoformat()


@pytest.fixture
def app_conn(pg_db):
    conn = psycopg.connect(pg_db.dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def _seed_tenant(conn, prefix: str) -> tuple[str, str]:
    group_id = f"grp-{prefix}-{uuid.uuid4().hex[:10]}"
    school_id = f"sch-{prefix}-{uuid.uuid4().hex[:10]}"
    with tenant_cursor(conn, group_id, school_id) as cur:
        cur.execute(
            "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
            (group_id, f"Synthetic group {prefix}"),
        )
        cur.execute(
            "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
            (school_id, group_id, f"Synthetic school {prefix}"),
        )
    return group_id, school_id


def _actor(
    group_id: str,
    school_id: str,
    *,
    roles: tuple[str, ...] = ("attendance_officer",),
    actor_id: str | None = None,
):
    return make_actor(
        group_id=group_id,
        school_key=school_id,
        roles=roles,
        actor_id=actor_id,
    )


def _unique_gate(clock):
    audit, approvals, dispatcher = gate_stack(clock)
    approvals._counter = (uuid.uuid4().int % 900_000_000) + 1_000
    return audit, approvals, dispatcher


def _stage_approval(approvals, proposer, *, key: str):
    return approvals.stage(
        proposer,
        action_type="attendance_letter",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={
            "subject": "Synthetic attendance notice",
            "body": "Please contact the school office about attendance.",
            "template_id": "attendance_notice",
        },
        destination="gmail:school-verified",
        recipients=("syn-grd-synthetic-001",),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Synthetic recommendation for human review",
        risk_notes=("Synthetic risk note",),
        evidence_ids=("ev_synthetic_1",),
        metric_definitions=({"metric_id": "attendance_rate", "version": "1.0"},),
        policy_checks=({"check": "synthetic_consent", "passed": True},),
        now=AS_OF,
    )


def _valid_package(actor, *, skill_id: str, version: str = "0.1.0") -> SkillPackage:
    return SkillPackage(
        skill_id=skill_id,
        name="Synthetic repository skill",
        description="Synthetic skill used for persistence tests.",
        version=version,
        owner_actor_id=actor.actor_id,
        group_id=actor.group_id,
        school_id=actor.school_id,
        scope_level="role",
        scope_role_ids=actor.role_ids,
        owner_scopes=("attendance", "grades"),
        category="attendance",
        triggers=("manual",),
        required_permissions=("attendance",),
        data_requirements=("csdm_v1",),
        tool_steps=({"tool_name": "metrics.query", "kind": "read"},),
        approval_policy={
            "named_human_approval": True,
            "bypass_gate": False,
            "auto_execute": False,
        },
        autonomy_ceiling="L2",
        output_schema={
            "type": "object",
            "required": ["findings", "evidence_ids", "citations"],
        },
        slas={"ack_hours": 4, "dry_run_supported": True},
        eval_cases=(
            {"case_id": "tools", "check": "only_read_propose_tools"},
            {"case_id": "gate", "check": "requires_gate_approval"},
            {"case_id": "cite", "check": "output_has_citations"},
            {"case_id": "perms", "check": "permission_subset_owner"},
            {"case_id": "safe", "check": "no_secrets_pii"},
            {"case_id": "inject", "check": "injection_clean"},
        ),
        provenance={"source": "synthetic-test"},
        queries=("SELECT 1",),
        checks=("evidence_cited",),
        templates=("{{findings}}",),
        references=("references/README.md",),
        skill_md="# Synthetic skill\n",
        created_at=AS_OF_UTC,
        status="draft",
    )


def _row_count(conn, group_id: str, school_id: str, table: str) -> int:
    with tenant_cursor(conn, group_id, school_id) as cur:
        row = cur.execute(f"SELECT count(*) FROM {table}").fetchone()
    return int(row[0])


def _outbox_record(
    approval,
    *,
    status: OutboxStatus,
    attempts: int = 1,
    max_attempts: int = 2,
    result=None,
    last_error: str | None = None,
    compensation_note: str = "",
    outbox_id: str | None = None,
) -> OutboxRecord:
    return OutboxRecord(
        id=outbox_id or f"out_{uuid.uuid4().hex[:10]}",
        group_id=approval.group_id,
        school_id=approval.school_id,
        approval_id=approval.id,
        action_type=approval.action_type,
        action_class=approval.action_class.value,
        idempotency_key=approval.idempotency_key,
        status=status,
        attempts=attempts,
        max_attempts=max_attempts,
        result=result,
        last_error=last_error,
        created_at=AS_OF,
        updated_at=AS_OF,
        compensation_note=compensation_note,
    )


def test_stage_approval_decisions_and_token_hash_are_persisted(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "appr")
    clock = Clock(AS_OF)
    audit_mem, approvals, _ = _unique_gate(clock)
    proposer = _actor(group_id, school_id, roles=("attendance_officer",))
    approver = _actor(
        group_id,
        school_id,
        roles=("attendance_officer",),
        actor_id=f"syn-approver-{uuid.uuid4().hex[:8]}",
    )
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)

    approval = _stage_approval(approvals, proposer, key=f"idem-{uuid.uuid4().hex[:8]}")
    staged = repos.approvals.stage(approval, now=AS_OF)
    assert staged.id == approval.id
    assert staged.status is approval.status
    assert staged.content_hash == approval.content_hash
    assert staged.payload == approval.payload
    assert repos.approvals.decisions(approval.id) == ()
    assert repos.approvals.approval_token_hash(approval.id) is None

    approved = approvals.approve(approver, approval.id, reason="Synthetic checked", now=AS_OF)
    raw_token = approved.approval_token
    assert raw_token
    with repos.transaction() as tx:
        tx.approvals.save(approved, now=AS_OF)
        decision = tx.approvals.record_decision(
            approval.id,
            actor_id=approver.actor_id,
            decision="APPROVE",
            reason="Synthetic checked",
            content_hash=approved.content_hash,
            decided_at=AS_OF,
        )
        assert isinstance(decision, ApprovalDecision)
        for event in audit_mem.events():
            tx.audit.append(
                actor_id=event.actor_id,
                event_type=event.event_type,
                subject_id=event.subject_id,
                payload=event.payload,
                occurred_at=event.occurred_at,
            )

    loaded = repos.approvals.get(approval.id)
    assert loaded is not None
    assert loaded.status.value == "APPROVED"
    assert loaded.content_hash == approval.content_hash
    assert loaded.approver_ids == [approver.actor_id]
    assert loaded.decision_reason == "Synthetic checked"
    assert loaded.approval_token is None  # raw tokens are never persisted
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert repos.approvals.approval_token_hash(approval.id) == token_hash
    token = repos.approvals.get_token(token_hash)
    assert token is not None
    assert token.approval_id == approval.id
    assert token.content_hash == approval.content_hash
    assert token.idempotency_key == approval.idempotency_key
    assert token.consumed_at is None

    decisions = repos.approvals.decisions(approval.id)
    assert len(decisions) == 1
    assert decisions[0].actor_id == approver.actor_id
    assert decisions[0].decision == "APPROVE"
    assert decisions[0].content_hash == approval.content_hash
    assert repos.approvals.list_pending() == ()
    assert len(repos.approvals.list_all()) == 1
    assert repos.audit.verify_chain() is True
    assert _row_count(app_conn, group_id, school_id, "ent_approval_action") == 1
    assert _row_count(app_conn, group_id, school_id, "ent_approval_decision") == 1
    assert _row_count(app_conn, group_id, school_id, "ent_approval_token") == 1


def test_content_hash_mismatch_is_rejected(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "hash")
    clock = Clock(AS_OF)
    _, approvals, _ = _unique_gate(clock)
    proposer = _actor(group_id, school_id)
    approver = _actor(
        group_id, school_id, actor_id=f"syn-approver-{uuid.uuid4().hex[:8]}"
    )
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    base = _stage_approval(approvals, proposer, key=f"idem-{uuid.uuid4().hex[:8]}")

    tampered = replace(base, content_hash="0" * 64)
    with pytest.raises(ContentHashMismatch):
        repos.approvals.stage(tampered, now=AS_OF)
    assert repos.approvals.get(base.id) is None
    assert _row_count(app_conn, group_id, school_id, "ent_approval_action") == 0

    repos.approvals.stage(base, now=AS_OF)
    with pytest.raises(ContentHashMismatch):
        repos.approvals.record_decision(
            base.id,
            actor_id=approver.actor_id,
            decision="APPROVE",
            content_hash="f" * 64,
            decided_at=AS_OF,
        )
    mutated = replace(base, payload={"subject": "Changed after staging"})
    with pytest.raises(ContentHashMismatch):
        repos.approvals.save(mutated, now=AS_OF)

    # Directly corrupting stored content is detected on read too.
    with tenant_cursor(app_conn, group_id, school_id) as cur:
        cur.execute(
            "UPDATE ent_approval_action SET payload = %s "
            "WHERE group_id = %s AND school_id = %s AND approval_id = %s",
            (Jsonb({"subject": "Tampered row"}), group_id, school_id, base.id),
        )
    with pytest.raises(ContentHashMismatch):
        repos.approvals.get(base.id)


def test_duplicate_approval_stage_replays_without_duplicate_rows(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "dupa")
    clock = Clock(AS_OF)
    _, approvals, _ = _unique_gate(clock)
    proposer = _actor(group_id, school_id)
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    key = f"idem-{uuid.uuid4().hex[:8]}"
    approval = _stage_approval(approvals, proposer, key=key)

    first = repos.approvals.stage(approval, now=AS_OF)
    second = repos.approvals.stage(approval, now=AS_OF)
    assert first.id == second.id == approval.id
    assert _row_count(app_conn, group_id, school_id, "ent_approval_action") == 1

    different_payload = {"subject": "Different content", "body": "Different body."}
    conflict = replace(
        approval,
        payload=different_payload,
        content_hash=compute_content_hash(
            action_type=approval.action_type,
            payload=different_payload,
            destination=approval.destination,
            recipients=approval.recipients,
        ),
    )
    with pytest.raises(GateError) as excinfo:
        repos.approvals.stage(conflict, now=AS_OF)
    assert excinfo.value.code == "IDEMPOTENCY_CONFLICT"
    assert _row_count(app_conn, group_id, school_id, "ent_approval_action") == 1


def test_outbox_replay_retry_and_dead_letter_fields_are_persisted(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "outb")
    clock = Clock(AS_OF)
    _, approvals, _ = _unique_gate(clock)
    proposer = _actor(group_id, school_id)
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    approval = _stage_approval(approvals, proposer, key=f"idem-{uuid.uuid4().hex[:8]}")
    repos.approvals.stage(approval, now=AS_OF)

    failed_record = _outbox_record(
        approval,
        status=OutboxStatus.FAILED,
        attempts=1,
        max_attempts=2,
        last_error="RuntimeError: synthetic transient failure",
    )
    saved_failed = repos.outbox.save(
        failed_record, next_attempt_at=AS_OF + timedelta(minutes=5), now=AS_OF
    )
    assert saved_failed.status is OutboxStatus.FAILED
    assert saved_failed.attempts == 1
    assert saved_failed.max_attempts == 2
    assert "synthetic transient failure" in (saved_failed.last_error or "")
    entry = repos.outbox.get_entry(saved_failed.id)
    assert isinstance(entry, StoredOutboxEntry)
    assert entry.next_attempt_at is not None
    assert entry.dead_letter is False

    retried = _outbox_record(
        approval,
        status=OutboxStatus.SUCCEEDED,
        attempts=2,
        max_attempts=2,
        result={"executed": True, "reference": "ref-synthetic-1"},
        outbox_id=saved_failed.id,
    )
    saved_success = repos.outbox.save(retried, now=AS_OF + timedelta(minutes=6))
    assert saved_success.status is OutboxStatus.SUCCEEDED
    assert saved_success.attempts == 2
    assert saved_success.result == {"executed": True, "reference": "ref-synthetic-1"}
    assert saved_success.last_error is None
    assert repos.outbox.get_entry(saved_failed.id).dead_letter is False

    replay_record = _outbox_record(
        approval,
        status=OutboxStatus.FAILED,
        attempts=1,
        max_attempts=2,
        result={"should": "not overwrite"},
        outbox_id=saved_failed.id,
    )
    replayed = repos.outbox.save(replay_record, now=AS_OF + timedelta(minutes=7))
    assert replayed.status is OutboxStatus.SUCCEEDED
    assert replayed.result == {"executed": True, "reference": "ref-synthetic-1"}
    assert _row_count(app_conn, group_id, school_id, "ent_action_outbox") == 1
    assert repos.outbox.get_by_idempotency(approval.id, approval.idempotency_key).result == {
        "executed": True,
        "reference": "ref-synthetic-1",
    }

    dead_approval = _stage_approval(
        approvals, proposer, key=f"idem-{uuid.uuid4().hex[:8]}"
    )
    repos.approvals.stage(dead_approval, now=AS_OF)
    dead_record = _outbox_record(
        dead_approval,
        status=OutboxStatus.DEAD_LETTER,
        attempts=2,
        max_attempts=2,
        last_error="RuntimeError: permanent failure",
        compensation_note="Synthetic compensation note",
    )
    saved_dead = repos.outbox.save(dead_record, now=AS_OF)
    assert saved_dead.status is OutboxStatus.DEAD_LETTER
    dead_entry = repos.outbox.get_entry(saved_dead.id)
    assert dead_entry.dead_letter is True
    assert dead_entry.record.attempts == 2
    assert dead_entry.record.compensation_note == "Synthetic compensation note"
    assert len(repos.outbox.list_records()) == 2


def test_audit_chain_links_verifies_detects_tampering_and_is_append_only(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "audit")
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    first = repos.audit.append(
        actor_id="syn-actor-1",
        event_type="approval.staged",
        subject_id="apr_synthetic_1",
        payload={"content_hash": "abc123", "nested": {"b": 2, "a": 1}},
        occurred_at=AS_OF,
    )
    second = repos.audit.append(
        actor_id="syn-actor-1",
        event_type="approval.approved",
        subject_id="apr_synthetic_1",
        payload={"reason": "Synthetic approval"},
        occurred_at=AS_OF + timedelta(seconds=1),
    )
    third = repos.audit.append(
        actor_id="syn-actor-2",
        event_type="outbox.succeeded",
        subject_id="out_synthetic_1",
        payload={"attempts": 1},
        occurred_at=AS_OF + timedelta(seconds=2),
    )
    assert first.prev_hash == GENESIS_HASH
    assert second.prev_hash == first.record_hash
    assert third.prev_hash == second.record_hash
    assert repos.audit.verify_chain() is True
    events = repos.audit.events()
    assert [e.seq for e in events] == sorted(e.seq for e in events)
    assert verify_audit_chain(events) is True
    assert repos.audit.count() == 3
    assert repos.audit.count("approval.approved") == 1
    assert len(repos.audit.find(event_type="approval.approved")) == 1

    # Tampered chain copies are detected by verification.
    tampered_payload = (
        events[0],
        replace(events[1], payload_json='{"tampered":true}'),
        events[2],
    )
    assert verify_audit_chain(tampered_payload) is False
    tampered_hash = (
        replace(events[0], record_hash="0" * 64),
        events[1],
        events[2],
    )
    assert verify_audit_chain(tampered_hash) is False

    # Database trigger rejects update/delete even for the application role.
    with pytest.raises(pg_errors.RaiseException, match="append-only"):
        with tenant_cursor(app_conn, group_id, school_id) as cur:
            cur.execute(
                "UPDATE ent_audit_log SET payload_json = '{\"tampered\": true}'::jsonb "
                "WHERE group_id = %s AND school_id = %s AND event_id = %s",
                (group_id, school_id, second.event_id),
            )
    with pytest.raises(pg_errors.RaiseException, match="append-only"):
        with tenant_cursor(app_conn, group_id, school_id) as cur:
            cur.execute(
                "DELETE FROM ent_audit_log WHERE group_id = %s AND school_id = %s "
                "AND event_id = %s",
                (group_id, school_id, second.event_id),
            )
    assert [e.record_hash for e in repos.audit.events()] == [
        first.record_hash,
        second.record_hash,
        third.record_hash,
    ]
    assert not hasattr(repos.audit, "update")
    assert not hasattr(repos.audit, "delete")

    # A forged row inserted into the same tenant breaks chain verification.
    with tenant_cursor(app_conn, group_id, school_id) as cur:
        cur.execute(
            "INSERT INTO ent_audit_log (event_id, group_id, school_id, actor_id, "
            "event_type, subject_id, payload_json, prev_hash, record_hash) "
            "VALUES (%s, %s, %s, 'syn-forger', 'forged.event', 'x', '{}'::jsonb, "
            "'forged-prev', 'forged-hash')",
            (f"audit-forged-{uuid.uuid4().hex[:8]}", group_id, school_id),
        )
    assert repos.audit.verify_chain() is False


def test_evidence_ledger_round_trip_with_citation_metadata(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "evid")
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    ledger = EvidenceLedger()
    item = ledger.add(
        metric_id="attendance_rate",
        metric_version="1.0",
        source_system="synthetic_sis",
        source_scope={"school_id": school_id, "grade": "8"},
        as_of=AS_OF_UTC,
        access_check={"tenant_match": True, "role": "principal"},
        calculation="rate = round(100 * P_or_L / expected, 2)",
        value=90.5,
        unit="percent",
        query_plan={"metric_id": "attendance_rate", "synthetic_query": True},
        aggregate_descriptor={"count": 20, "student_ids": ["syn-stu-1", "syn-stu-2"]},
        caveats=("Synthetic caveat only.",),
        citations=(
            {
                "source": "policy_pack",
                "clause_id": "synthetic-clause-1",
                "document": "synthetic-doc",
                "as_of": AS_OF.isoformat(),
            },
        ),
        query_id="qry_synthetic_001",
    )
    item = replace(item, evidence_id=f"ev-{uuid.uuid4().hex[:12]}")
    saved = repos.evidence.save(item)
    assert saved == item
    loaded = repos.evidence.get(item.evidence_id)
    assert loaded is not None
    assert loaded.evidence_id == item.evidence_id
    assert loaded.metric_id == item.metric_id
    assert loaded.metric_version == item.metric_version
    assert loaded.query_id == item.query_id
    assert loaded.query_plan_hash == item.query_plan_hash
    assert loaded.row_range_or_aggregate_hash == item.row_range_or_aggregate_hash
    assert loaded.source_system == item.source_system
    assert dict(loaded.source_scope) == dict(item.source_scope)
    assert dict(loaded.access_check) == dict(item.access_check)
    assert loaded.calculation == item.calculation
    assert loaded.value == item.value
    assert loaded.unit == item.unit
    assert loaded.caveats == item.caveats
    assert [dict(c) for c in loaded.citations] == [dict(c) for c in item.citations]
    assert repos.evidence.save(item) == item
    assert len(repos.evidence.items()) == 1
    assert _row_count(app_conn, group_id, school_id, "ent_evidence_item") == 1
    assert repos.evidence.get("ev_missing") is None


def test_csdm_and_metrics_repository_crud_round_trip(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "csdm")
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)

    entity = repos.csdm.save_entity(
        "Student",
        "synthetic_sis",
        "syn-stu-001",
        {"student_id": "syn-stu-001", "display_name": "Synthetic Student", "grade": "8"},
        data_class="D3",
        source_updated_at=AS_OF,
        now=AS_OF,
    )
    loaded_entity = repos.csdm.get_entity("Student", "synthetic_sis", "syn-stu-001")
    assert loaded_entity is not None
    assert loaded_entity.entity_id == entity.entity_id
    assert loaded_entity.payload["display_name"] == "Synthetic Student"
    updated = repos.csdm.save_entity(
        "Student",
        "synthetic_sis",
        "syn-stu-001",
        {"student_id": "syn-stu-001", "display_name": "Synthetic Student Updated", "grade": "8"},
        source_updated_at=AS_OF + timedelta(hours=1),
        now=AS_OF + timedelta(hours=1),
    )
    assert updated.entity_id == entity.entity_id
    assert updated.content_hash != entity.content_hash
    assert len(repos.csdm.list_entities(entity_type="Student")) == 1

    batch = repos.csdm.save_bronze_batch(
        "batch-synthetic-1",
        "synthetic_sis",
        "Student",
        content_hash="hash-synthetic-batch-1",
        watermark="rev-0001",
        row_count=2,
        skipped_count=0,
        drift_fields=("students.unexpected",),
        metadata={"source": "synthetic"},
        received_at=AS_OF,
    )
    assert batch.batch_id == "batch-synthetic-1"
    assert repos.csdm.save_bronze_batch(
        "batch-synthetic-1",
        "synthetic_sis",
        "Student",
        content_hash="hash-synthetic-batch-1",
        received_at=AS_OF,
    ).batch_id == batch.batch_id
    with pytest.raises(RepositoryConflict):
        repos.csdm.save_bronze_batch(
            "batch-synthetic-1",
            "synthetic_sis",
            "Student",
            content_hash="different-hash",
            received_at=AS_OF,
        )
    assert len(repos.csdm.list_bronze_batches(source_system="synthetic_sis")) == 1

    wm = repos.csdm.set_watermark(
        "synthetic_sis",
        "Student",
        "rev-0001",
        last_digest="digest-1",
        revision="1",
        last_success_at=AS_OF,
        now=AS_OF,
    )
    assert wm.watermark == "rev-0001"
    wm2 = repos.csdm.set_watermark(
        "synthetic_sis",
        "Student",
        "rev-0002",
        last_digest="digest-2",
        revision="2",
        last_success_at=AS_OF + timedelta(hours=1),
        now=AS_OF + timedelta(hours=1),
    )
    assert wm2.watermark == "rev-0002"
    assert repos.csdm.get_watermark("synthetic_sis", "Student").revision == "2"

    health = DataHealth(
        score=95,
        grade="healthy",
        reasons=("Synthetic quality reason",),
        remediation=("Synthetic remediation",),
    )
    stored_health = repos.csdm.save_data_health(
        "attendance", health, freshness_minutes=5.0, checked_at=AS_OF
    )
    loaded_health = repos.csdm.get_data_health(stored_health.health_id)
    assert loaded_health is not None
    assert loaded_health.health.to_dict() == health.to_dict()
    assert repos.csdm.latest_data_health("attendance").health_id == stored_health.health_id

    definition = MetricDefinition(
        metric_id=ATTENDANCE_RATE.metric_id,
        version=ATTENDANCE_RATE.version,
        title=ATTENDANCE_RATE.title,
        definition=ATTENDANCE_RATE.definition,
        unit=ATTENDANCE_RATE.unit,
        aggregation=ATTENDANCE_RATE.aggregation,
        required_entities=ATTENDANCE_RATE.required_entities,
        published_only=True,
    )
    stored_def = repos.csdm.save_metric_definition(definition)
    assert stored_def.definition_hash
    assert repos.csdm.get_metric_definition("attendance_rate", "1.0") == definition

    result = MetricResult(
        metric_id="attendance_rate",
        metric_version="1.0",
        definition=definition,
        value=90.5,
        unit="percent",
        numerator=18.0,
        denominator=20.0,
        sample_size=8,
        suppressed=False,
        reason=None,
        scope={"grade": "8"},
        calculation="rate = 100 * 18 / 20",
        query_plan={"metric_id": "attendance_rate", "synthetic": True},
        aggregate_descriptor={"count": 20},
        caveats=("Synthetic caveat",),
    )
    stored_result = repos.csdm.save_metric_result(result, computed_at=AS_OF)
    loaded_result = repos.csdm.get_metric_result(stored_result.result_id)
    assert loaded_result is not None
    assert loaded_result.result.value == 90.5
    assert loaded_result.result.numerator == 18.0
    assert loaded_result.result.denominator == 20.0
    assert loaded_result.result.sample_size == 8
    assert loaded_result.result.scope == {"grade": "8"}
    assert loaded_result.result.calculation == result.calculation
    assert loaded_result.result.query_plan == result.query_plan
    assert loaded_result.result.aggregate_descriptor == result.aggregate_descriptor
    assert loaded_result.result.caveats == result.caveats
    assert loaded_result.result.to_dict() == result.to_dict()
    assert len(repos.csdm.list_metric_results(metric_id="attendance_rate")) == 1


def test_skills_evals_telemetry_and_marketplace_round_trip(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "skill")
    actor = _actor(
        group_id,
        school_id,
        roles=("principal",),
        actor_id=f"syn-principal-{uuid.uuid4().hex[:8]}",
    )
    clock = Clock(AS_OF)
    audit_mem, _, _ = gate_stack(clock)
    registry = SkillRegistry(audit=audit_mem, clock=clock)
    package = _valid_package(actor, skill_id=f"skill.repo.{uuid.uuid4().hex[:8]}")
    record = registry.register(actor, package, now=AS_OF)
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    saved = repos.skills.save_skill(record, now=AS_OF)
    assert saved.package.skill_id == package.skill_id
    assert saved.package.version == package.version
    assert saved.package.checksum() == package.checksum()
    assert saved.status == record.status
    assert saved.eval_report == record.eval_report
    assert saved.updated_by == record.updated_by

    loaded = repos.skills.get_skill(package.skill_id, package.version)
    assert loaded is not None
    assert loaded.package == package
    assert loaded.eval_report == record.eval_report
    assert len(repos.skills.list_evals(package.skill_id, package.version)) == 1
    assert len(repos.skills.list_skills(skill_id=package.skill_id)) == 1

    promoted = replace(record, status="shadow", package=replace(package, status="shadow"))
    saved_promoted = repos.skills.save_skill(promoted, now=AS_OF + timedelta(minutes=1))
    assert saved_promoted.status == "shadow"
    assert repos.skills.get_skill(package.skill_id, package.version).status == "shadow"

    telemetry = repos.skills.record_telemetry(
        package.skill_id,
        package.version,
        "draft_viewed",
        actor_id=actor.actor_id,
        payload={"synthetic": True},
        now=AS_OF,
    )
    assert telemetry.telemetry_id > 0
    listed = repos.skills.list_telemetry(package.skill_id, package.version)
    assert len(listed) == 1 and listed[0].event_type == "draft_viewed"

    pack = MarketplacePack(
        pack_id=f"pack-{uuid.uuid4().hex[:8]}",
        version="1.0.0",
        title="Synthetic repository pack",
        scope="school",
        publisher_actor_id=actor.actor_id,
        publisher_group_id=group_id,
        publisher_school_id=school_id,
        skills=(package,),
        provenance={"source": "synthetic-test"},
        digest="digest-synthetic",
        signature="signature-synthetic",
        key_id="key-synthetic",
    )
    stored_pack = repos.skills.save_marketplace_pack(
        pack,
        status="imported",
        findings=("no_findings",),
        imported_by=actor.actor_id,
        imported_at=AS_OF,
        certified_by=actor.actor_id,
        certified_at=AS_OF,
        now=AS_OF,
    )
    assert stored_pack.school_id == school_id
    loaded_pack = repos.skills.get_marketplace_pack(pack.pack_id, pack.version)
    assert loaded_pack is not None
    assert loaded_pack.pack.pack_id == pack.pack_id
    assert loaded_pack.pack.title == pack.title
    assert loaded_pack.pack.skills[0].skill_id == package.skill_id
    assert loaded_pack.pack.provenance == {"source": "synthetic-test"}
    assert loaded_pack.status == "imported"
    assert loaded_pack.findings == ("no_findings",)
    assert repos.skills.get_marketplace_pack(pack.pack_id, pack.version, group_level=True) is None

    group_pack = replace(pack, pack_id=f"group-pack-{uuid.uuid4().hex[:8]}", scope="group")
    stored_group = repos.skills.save_marketplace_pack(
        group_pack, group_level=True, imported_by=actor.actor_id, imported_at=AS_OF, now=AS_OF
    )
    assert stored_group.school_id is None
    assert repos.skills.get_marketplace_pack(
        group_pack.pack_id, group_pack.version, group_level=True
    ) is not None
    assert len(repos.skills.list_marketplace_packs()) == 2


def test_proactive_today_records_round_trip(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "today")
    actor = _actor(
        group_id,
        school_id,
        roles=("principal",),
        actor_id=f"syn-principal-{uuid.uuid4().hex[:8]}",
    )
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    signal_id = f"sig-{uuid.uuid4().hex[:8]}"
    signal = Signal(
        signal_id=signal_id,
        group_id=group_id,
        school_id=school_id,
        role_ids=("principal",),
        section_id="syn-sec-1",
        bucket="REVIEW_TODAY",
        title="Synthetic attendance signal",
        summary="Synthetic summary for persistence tests.",
        why_seeing_this="Computed from synthetic attendance rows for the principal.",
        source_type="student_attendance_ladder",
        source_id="syn-stu-001:8B",
        priority_score=40.0,
        created_at=AS_OF_UTC,
    )
    saved_signal = repos.proactive.save_signal(
        signal,
        dedupe_key=f"dedupe-{uuid.uuid4().hex[:8]}",
        now=AS_OF,
    )
    assert saved_signal.signal_id == signal_id
    loaded_signal = repos.proactive.get_signal(signal_id)
    assert loaded_signal == signal
    assert len(repos.proactive.list_signals(bucket="REVIEW_TODAY")) == 1
    assert repos.proactive.list_signals(status="closed") == ()

    task_id = f"task-{uuid.uuid4().hex[:8]}"
    task = Task(
        task_id=task_id,
        group_id=group_id,
        school_id=school_id,
        title="Synthetic follow-up task",
        owner_role="principal",
        owner_actor_id=actor.actor_id,
        status="OPEN",
        due_date="2026-12-20",
        source_type="signal",
        source_id=signal_id,
        section_id=None,
        evidence_ids=("ev_synthetic_1",),
        created_at=AS_OF_UTC,
    )
    saved_task = repos.proactive.save_task(task, now=AS_OF)
    assert saved_task.task_id == task_id and saved_task.due_date == "2026-12-20"
    updated_task = repos.proactive.save_task(replace(task, status="IN_PROGRESS"), now=AS_OF)
    assert updated_task.status == "IN_PROGRESS"
    assert repos.proactive.get_task(task_id).status == "IN_PROGRESS"
    assert len(repos.proactive.list_tasks(status="IN_PROGRESS")) == 1

    service = TodayService(
        signals=(loaded_signal,),
        tasks=(updated_task,),
        clock=Clock(AS_OF),
    )
    view = service.build(actor, now=AS_OF)
    assert view.cards
    saved_brief = repos.proactive.save_brief(view, brief_date="2026-12-18", now=AS_OF)
    assert isinstance(saved_brief, StoredTodayBrief)
    loaded_brief = repos.proactive.get_brief(actor.actor_id, "2026-12-18")
    assert loaded_brief is not None
    assert loaded_brief.payload["actor_id"] == actor.actor_id
    assert len(loaded_brief.payload["cards"]) == len(view.cards)
    rebuilt = repos.proactive.get_today_view(actor.actor_id, "2026-12-18")
    assert rebuilt is not None
    assert [card.card_id for card in rebuilt.cards] == [card.card_id for card in view.cards]

    case_id = f"case-{uuid.uuid4().hex[:8]}"
    case = CaseRecord(
        case_id=case_id,
        thread_id=f"thread-{case_id}",
        group_id=group_id,
        school_id=school_id,
        signal_id=signal_id,
        title=signal.title,
        state=CaseState.SIGNAL,
        owner_role="principal",
        owner_actor_id=actor.actor_id,
        approval_id=None,
        outbox_id=None,
        evidence_ids=("ev_synthetic_1",),
        outcome="",
        sla_due_at=(AS_OF + timedelta(hours=2)).astimezone(__import__("datetime").timezone.utc).isoformat(),
        follow_up_due_at=None,
        escalation_level=0,
        created_at=AS_OF_UTC,
        updated_at=AS_OF_UTC,
        decisions=(
            CaseDecision(
                state="SIGNAL",
                actor_id=actor.actor_id,
                at=AS_OF_UTC,
                detail="Synthetic case opened",
            ),
        ),
    )
    saved_case = repos.proactive.save_case(case, now=AS_OF)
    assert saved_case.case_id == case_id
    assert saved_case.state is CaseState.SIGNAL
    assert len(saved_case.decisions) == 1
    assert saved_case.decisions[0].detail == "Synthetic case opened"
    loaded_case = repos.proactive.get_case(case_id)
    assert loaded_case is not None and loaded_case.state is CaseState.SIGNAL
    progressed = replace(
        loaded_case,
        state=CaseState.INVESTIGATE,
        updated_at=(AS_OF + timedelta(minutes=5)).astimezone(__import__("datetime").timezone.utc).isoformat(),
        decisions=loaded_case.decisions
        + (
            CaseDecision(
                state="INVESTIGATE",
                actor_id=actor.actor_id,
                at=(AS_OF + timedelta(minutes=5)).astimezone(__import__("datetime").timezone.utc).isoformat(),
                detail="Synthetic investigation started",
            ),
        ),
    )
    saved_progressed = repos.proactive.save_case(progressed, now=AS_OF + timedelta(minutes=5))
    assert saved_progressed.state is CaseState.INVESTIGATE
    assert len(saved_progressed.decisions) == 2
    # Saving again is idempotent for existing decisions.
    saved_again = repos.proactive.save_case(progressed, now=AS_OF + timedelta(minutes=5))
    assert len(saved_again.decisions) == 2
    assert len(repos.proactive.list_cases()) == 1


def test_cross_tenant_reads_return_nothing_and_writes_fail(app_conn) -> None:
    group_a, school_a = _seed_tenant(app_conn, "xa")
    group_b, school_b = _seed_tenant(app_conn, "xb")
    clock = Clock(AS_OF)
    audit_mem, approvals, _ = _unique_gate(clock)
    actor_a = _actor(
        group_a,
        school_a,
        roles=("principal",),
        actor_id=f"syn-a-{uuid.uuid4().hex[:8]}",
    )
    actor_b = _actor(
        group_b,
        school_b,
        roles=("principal",),
        actor_id=f"syn-b-{uuid.uuid4().hex[:8]}",
    )
    repos_a = EnterpriseRepositories(app_conn, group_id=group_a, school_id=school_a)
    repos_b = EnterpriseRepositories(app_conn, group_id=group_b, school_id=school_b)

    approval = _stage_approval(
        approvals, actor_a, key=f"idem-{uuid.uuid4().hex[:8]}"
    )
    repos_a.approvals.stage(approval, now=AS_OF)
    outbox_record = _outbox_record(
        approval,
        status=OutboxStatus.SUCCEEDED,
        result={"executed": True, "reference": "ref-a"},
    )
    repos_a.outbox.save(outbox_record, now=AS_OF)
    audit_event = repos_a.audit.append(
        actor_id=actor_a.actor_id,
        event_type="approval.staged",
        subject_id=approval.id,
        payload={"synthetic": True},
        occurred_at=AS_OF,
    )
    ledger = EvidenceLedger()
    evidence_item = ledger.add(
        metric_id="attendance_rate",
        metric_version="1.0",
        source_system="synthetic_sis",
        source_scope={"school_id": school_a},
        as_of=AS_OF_UTC,
        access_check={"tenant_match": True},
        calculation="rate",
        value=90.0,
        unit="percent",
        query_plan={"synthetic": True},
        aggregate_descriptor={"count": 5},
    )
    evidence_item = replace(evidence_item, evidence_id=f"ev-{uuid.uuid4().hex[:12]}")
    repos_a.evidence.save(evidence_item)
    entity = repos_a.csdm.save_entity(
        "Student",
        "synthetic_sis",
        "syn-stu-shared-id",
        {"student_id": "syn-stu-shared-id", "school": "a"},
        now=AS_OF,
    )
    definition = ATTENDANCE_RATE
    repos_a.csdm.save_metric_definition(definition)
    result = MetricResult(
        metric_id="attendance_rate",
        metric_version="1.0",
        definition=definition,
        value=90.0,
        unit="percent",
        numerator=9.0,
        denominator=10.0,
        sample_size=5,
        suppressed=False,
        reason=None,
        scope={"grade": "8"},
        calculation="rate",
        query_plan={"synthetic": True},
        aggregate_descriptor={"count": 10},
        caveats=(),
    )
    stored_result = repos_a.csdm.save_metric_result(result, computed_at=AS_OF)
    health = repos_a.csdm.save_data_health(
        "attendance",
        DataHealth(score=90, grade="healthy", reasons=(), remediation=()),
        checked_at=AS_OF,
    )
    repos_a.csdm.set_watermark("synthetic_sis", "Student", "rev-1", now=AS_OF)
    repos_a.csdm.save_bronze_batch(
        "batch-a-1", "synthetic_sis", "Student", content_hash="hash-a", received_at=AS_OF
    )
    skill_package = _valid_package(actor_a, skill_id=f"skill.a.{uuid.uuid4().hex[:8]}")
    registry = SkillRegistry(audit=audit_mem, clock=clock)
    skill_record = registry.register(actor_a, skill_package, now=AS_OF)
    repos_a.skills.save_skill(skill_record, now=AS_OF)
    pack = MarketplacePack(
        pack_id=f"pack-a-{uuid.uuid4().hex[:8]}",
        version="1.0.0",
        title="Synthetic A pack",
        scope="school",
        publisher_actor_id=actor_a.actor_id,
        publisher_group_id=group_a,
        publisher_school_id=school_a,
        skills=(skill_package,),
        provenance={"source": "a"},
        digest="digest-a",
        signature="sig-a",
        key_id="key-a",
    )
    repos_a.skills.save_marketplace_pack(pack, imported_at=AS_OF, now=AS_OF)
    signal_a = repos_a.proactive.save_signal(
        Signal(
            signal_id=f"sig-a-{uuid.uuid4().hex[:8]}",
            group_id=group_a,
            school_id=school_a,
            role_ids=("principal",),
            section_id=None,
            bucket="FYI",
            title="Synthetic A signal",
            summary="Synthetic signal A",
            why_seeing_this="Synthetic reason A",
            source_type="synthetic",
            source_id="syn-a",
            priority_score=10.0,
            created_at=AS_OF_UTC,
        ),
        now=AS_OF,
    )
    task_a = repos_a.proactive.save_task(
        Task(
            task_id=f"task-a-{uuid.uuid4().hex[:8]}",
            group_id=group_a,
            school_id=school_a,
            title="Synthetic A task",
            owner_role="principal",
            owner_actor_id=actor_a.actor_id,
            status="OPEN",
            due_date="2026-12-20",
            source_type="signal",
            source_id=signal_a.signal_id,
            created_at=AS_OF_UTC,
        ),
        now=AS_OF,
    )
    view_a = TodayService(tasks=(task_a,), clock=clock).build(actor_a, now=AS_OF)
    repos_a.proactive.save_brief(view_a, brief_date="2026-12-18", now=AS_OF)
    case_a = repos_a.proactive.save_case(
        CaseRecord(
            case_id=f"case-a-{uuid.uuid4().hex[:8]}",
            thread_id="thread-a",
            group_id=group_a,
            school_id=school_a,
            signal_id=signal_a.signal_id,
            title="Synthetic A case",
            state=CaseState.SIGNAL,
            owner_role="principal",
            owner_actor_id=actor_a.actor_id,
            approval_id=None,
            outbox_id=None,
            evidence_ids=(),
            outcome="",
            sla_due_at=(AS_OF + timedelta(hours=2)).astimezone(__import__("datetime").timezone.utc).isoformat(),
            follow_up_due_at=None,
            escalation_level=0,
            created_at=AS_OF_UTC,
            updated_at=AS_OF_UTC,
            decisions=(),
        ),
        now=AS_OF,
    )
    identity_a = repos_a.service_identities.save(
        ServiceIdentityRecord(
            service_id=f"svc-a-{uuid.uuid4().hex[:8]}",
            group_id=group_a,
            school_id=school_a,
            owner_actor_id=actor_a.actor_id,
            scopes=(f"school:{school_a}",),
            expires_at=AS_OF + timedelta(hours=1),
        ),
        now=AS_OF,
    )

    # Tenant B reads return zero/None across every repository.
    assert repos_b.approvals.get(approval.id) is None
    assert repos_b.approvals.list_all() == ()
    assert repos_b.approvals.decisions(approval.id) == ()
    assert repos_b.outbox.get(outbox_record.id) is None
    assert repos_b.outbox.list_records() == ()
    assert repos_b.audit.events() == ()
    assert repos_b.audit.count() == 0
    assert repos_b.audit.find(event_type="approval.staged") == ()
    assert repos_b.evidence.get(evidence_item.evidence_id) is None
    assert repos_b.evidence.items() == ()
    assert repos_b.csdm.get_entity("Student", "synthetic_sis", "syn-stu-shared-id") is None
    assert repos_b.csdm.list_entities() == ()
    assert repos_b.csdm.get_metric_definition("attendance_rate", "1.0") is None
    assert repos_b.csdm.get_metric_result(stored_result.result_id) is None
    assert repos_b.csdm.get_data_health(health.health_id) is None
    assert repos_b.csdm.get_watermark("synthetic_sis", "Student") is None
    assert repos_b.csdm.get_bronze_batch("batch-a-1") is None
    assert repos_b.skills.get_skill(skill_package.skill_id, skill_package.version) is None
    assert repos_b.skills.list_skills() == ()
    assert repos_b.skills.get_marketplace_pack(pack.pack_id, pack.version) is None
    assert repos_b.proactive.get_signal(signal_a.signal_id) is None
    assert repos_b.proactive.list_signals() == ()
    assert repos_b.proactive.get_task(task_a.task_id) is None
    assert repos_b.proactive.get_case(case_a.case_id) is None
    assert repos_b.proactive.get_brief(actor_a.actor_id, "2026-12-18") is None
    assert repos_b.service_identities.get(identity_a.service_id) is None
    assert repos_b.service_identities.list_records() == ()

    # Tenant B writes of tenant A objects fail before touching the database.
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.approvals.stage(approval, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.outbox.save(outbox_record, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.skills.save_skill(skill_record, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.proactive.save_signal(signal_a, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.proactive.save_task(task_a, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.proactive.save_brief(view_a, brief_date="2026-12-18", now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.proactive.save_case(case_a, now=AS_OF)
    with pytest.raises((RepositoryTenantError, TenantViolation)):
        repos_b.service_identities.save(identity_a, now=AS_OF)

    # Cross-tenant SQL writes are denied by RLS on representative tables.
    cross_tenant_statements = (
        (
            "INSERT INTO ent_evidence_item (evidence_id, group_id, school_id, metric_id, "
            "metric_version, query_id, source_system, source_scope, as_of, calculation, value) "
            "VALUES (%s, %s, %s, 'attendance_rate', '1.0', 'q', 'synthetic_sis', '{}'::jsonb, %s, "
            "'\"rate\"'::jsonb, '1'::jsonb)",
            (f"ev-bad-{uuid.uuid4().hex[:8]}", group_a, school_a, AS_OF),
        ),
        (
            "INSERT INTO ent_audit_log (event_id, group_id, school_id, actor_id, event_type, "
            "subject_id, payload_json, prev_hash, record_hash) "
            "VALUES (%s, %s, %s, 'actor-b', 'forged', 'x', '{}'::jsonb, 'p', 'h')",
            (f"audit-bad-{uuid.uuid4().hex[:8]}", group_a, school_a),
        ),
        (
            "INSERT INTO ent_csdm_entity (entity_id, group_id, school_id, entity_type, "
            "source_system, source_id, data_class, payload, content_hash) "
            "VALUES (%s, %s, %s, 'Student', 'synthetic_sis', %s, 'D3', '{}'::jsonb, 'hash')",
            (f"ent-bad-{uuid.uuid4().hex[:8]}", group_a, school_a, "syn-stu-x"),
        ),
    )
    for sql, params in cross_tenant_statements:
        with pytest.raises(pg_errors.InsufficientPrivilege):
            with tenant_cursor(app_conn, group_b, school_b) as cur:
                cur.execute(sql, params)

    # Tenant B can write its own rows without touching or seeing tenant A.
    b_evidence = EvidenceLedger().add(
        metric_id="attendance_rate",
        metric_version="1.0",
        source_system="synthetic_sis",
        source_scope={"school_id": school_b},
        as_of=AS_OF_UTC,
        access_check={"tenant_match": True},
        calculation="rate",
        value=50.0,
        unit="percent",
        query_plan={"synthetic": True},
        aggregate_descriptor={"count": 2},
    )
    b_evidence = replace(b_evidence, evidence_id=f"ev-{uuid.uuid4().hex[:12]}")
    repos_b.evidence.save(b_evidence)
    repos_b.audit.append(
        actor_id=actor_b.actor_id,
        event_type="approval.staged",
        subject_id="apr-b",
        payload={"b": True},
        occurred_at=AS_OF,
    )
    b_entity = repos_b.csdm.save_entity(
        "Student",
        "synthetic_sis",
        "syn-stu-shared-id",
        {"student_id": "syn-stu-shared-id", "school": "b"},
        now=AS_OF,
    )
    assert b_entity.entity_id != entity.entity_id
    assert repos_a.evidence.get(b_evidence.evidence_id) is None
    assert repos_a.audit.count("approval.staged") == 1
    assert repos_a.csdm.get_entity("Student", "synthetic_sis", "syn-stu-shared-id").payload["school"] == "a"
    assert repos_b.csdm.get_entity("Student", "synthetic_sis", "syn-stu-shared-id").payload["school"] == "b"


def test_no_secrets_or_pii_in_rows_or_error_messages(app_conn) -> None:
    group_id, school_id = _seed_tenant(app_conn, "secret")
    clock = Clock(AS_OF)
    audit_mem, approvals, _ = _unique_gate(clock)
    proposer = _actor(group_id, school_id)
    approver = _actor(
        group_id, school_id, actor_id=f"syn-approver-{uuid.uuid4().hex[:8]}"
    )
    repos = EnterpriseRepositories(app_conn, group_id=group_id, school_id=school_id)
    key = f"idem-{uuid.uuid4().hex[:8]}"
    approval = _stage_approval(approvals, proposer, key=key)
    pending_copy = copy.deepcopy(approval)
    repos.approvals.stage(approval, now=AS_OF)
    approved = approvals.approve(approver, approval.id, reason="Synthetic checked", now=AS_OF)
    raw_token = approved.approval_token
    assert raw_token
    repos.approvals.save(approved, now=AS_OF)
    repos.approvals.record_decision(
        approval.id,
        actor_id=approver.actor_id,
        decision="APPROVE",
        reason="Synthetic checked",
        content_hash=approved.content_hash,
        decided_at=AS_OF,
    )
    for event in audit_mem.events():
        repos.audit.append(
            actor_id=event.actor_id,
            event_type=event.event_type,
            subject_id=event.subject_id,
            payload=event.payload,
            occurred_at=event.occurred_at,
        )

    sensitive_marker = "sk-synthetic-secret-marker-12345"
    synthetic_email = "synthetic.parent@example.invalid"
    conflicting_payload = {"subject": sensitive_marker, "contact": synthetic_email}
    conflict = replace(
        pending_copy,
        payload=conflicting_payload,
        content_hash=compute_content_hash(
            action_type=approval.action_type,
            payload=conflicting_payload,
            destination=approval.destination,
            recipients=approval.recipients,
        ),
    )
    with pytest.raises(GateError) as conflict_exc:
        repos.approvals.stage(conflict, now=AS_OF)
    for text in (str(conflict_exc.value), repr(conflict_exc.value)):
        assert sensitive_marker not in text
        assert synthetic_email not in text
        assert raw_token not in text

    tampered = replace(
        pending_copy,
        payload=conflicting_payload,
        content_hash="0" * 64,
    )
    with pytest.raises(ContentHashMismatch) as mismatch_exc:
        repos.approvals.stage(tampered, now=AS_OF)
    assert sensitive_marker not in str(mismatch_exc.value)
    assert synthetic_email not in str(mismatch_exc.value)

    other_group, other_school = _seed_tenant(app_conn, "secret2")
    other_repos = EnterpriseRepositories(
        app_conn, group_id=other_group, school_id=other_school
    )
    with pytest.raises(TenantViolation) as tenant_exc:
        other_repos.approvals.stage(approval, now=AS_OF)
    assert raw_token not in str(tenant_exc.value)
    assert sensitive_marker not in str(tenant_exc.value)

    tables = (
        "ent_approval_action",
        "ent_approval_decision",
        "ent_approval_token",
        "ent_action_outbox",
        "ent_audit_log",
        "ent_evidence_item",
        "ent_skill",
        "ent_proactive_signal",
    )
    with tenant_cursor(app_conn, group_id, school_id) as cur:
        for table in tables:
            rows = cur.execute(f"SELECT coalesce(string_agg(row_to_json(t)::text, ' '), '') FROM {table} t").fetchone()
            joined = rows[0] or ""
            assert raw_token not in joined, table
            assert SECRET not in joined, table
            assert sensitive_marker not in joined, table
            assert synthetic_email not in joined, table


def test_full_synthetic_flow_survives_app_restart(pg_db) -> None:
    conn = psycopg.connect(pg_db.dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    try:
        group_id, school_id = _seed_tenant(conn, "restart")
        clock = Clock(AS_OF)
        audit_mem, approvals, _ = _unique_gate(clock)
        proposer = _actor(group_id, school_id, roles=("attendance_officer",))
        approver = _actor(
            group_id,
            school_id,
            roles=("attendance_officer",),
            actor_id=f"syn-approver-{uuid.uuid4().hex[:8]}",
        )
        principal = _actor(
            group_id,
            school_id,
            roles=("principal",),
            actor_id=f"syn-principal-{uuid.uuid4().hex[:8]}",
        )
        repos = EnterpriseRepositories.for_actor(conn, proposer)
        approval = _stage_approval(approvals, proposer, key=f"idem-{uuid.uuid4().hex[:8]}")
        with repos.transaction() as tx:
            tx.approvals.stage(approval, now=AS_OF)
        approved = approvals.approve(approver, approval.id, reason="Synthetic restart approval", now=AS_OF)
        success_record = _outbox_record(
            approval,
            status=OutboxStatus.SUCCEEDED,
            attempts=1,
            max_attempts=3,
            result={"executed": True, "reference": "ref-restart-1"},
        )
        ledger = EvidenceLedger()
        evidence_item = replace(
            ledger.add(
                metric_id="attendance_rate",
                metric_version="1.0",
                source_system="synthetic_sis",
                source_scope={"school_id": school_id},
                as_of=AS_OF_UTC,
                access_check={"tenant_match": True},
                calculation="rate",
                value=90.0,
                unit="percent",
                query_plan={"synthetic": True},
                aggregate_descriptor={"count": 5},
                citations=({"clause_id": "synthetic-clause-1"},),
            ),
            evidence_id=f"ev-{uuid.uuid4().hex[:12]}",
        )
        definition = ATTENDANCE_RATE
        metric_result = MetricResult(
            metric_id="attendance_rate",
            metric_version="1.0",
            definition=definition,
            value=90.0,
            unit="percent",
            numerator=9.0,
            denominator=10.0,
            sample_size=5,
            suppressed=False,
            reason=None,
            scope={"grade": "8"},
            calculation="rate",
            query_plan={"synthetic": True},
            aggregate_descriptor={"count": 10},
            caveats=(),
        )
        skill_package = _valid_package(principal, skill_id=f"skill.restart.{uuid.uuid4().hex[:8]}")
        registry = SkillRegistry(audit=audit_mem, clock=clock)
        skill_record = registry.register(principal, skill_package, now=AS_OF)
        signal = Signal(
            signal_id=f"sig-{uuid.uuid4().hex[:8]}",
            group_id=group_id,
            school_id=school_id,
            role_ids=("principal",),
            section_id=None,
            bucket="FYI",
            title="Synthetic restart signal",
            summary="Synthetic summary",
            why_seeing_this="Synthetic reason",
            source_type="synthetic",
            source_id="syn-restart",
            priority_score=25.0,
            created_at=AS_OF_UTC,
        )
        task = Task(
            task_id=f"task-{uuid.uuid4().hex[:8]}",
            group_id=group_id,
            school_id=school_id,
            title="Synthetic restart task",
            owner_role="principal",
            owner_actor_id=principal.actor_id,
            status="OPEN",
            due_date="2026-12-20",
            source_type="signal",
            source_id=signal.signal_id,
            created_at=AS_OF_UTC,
        )
        with repos.transaction() as tx:
            tx.approvals.save(approved, now=AS_OF)
            tx.approvals.record_decision(
                approval.id,
                actor_id=approver.actor_id,
                decision="APPROVE",
                reason="Synthetic restart approval",
                content_hash=approved.content_hash,
                decided_at=AS_OF,
            )
            tx.outbox.save(success_record, now=AS_OF)
            tx.audit.append(
                actor_id=proposer.actor_id,
                event_type="approval.staged",
                subject_id=approval.id,
                payload={"synthetic": True},
                occurred_at=AS_OF,
            )
            tx.audit.append(
                actor_id=approver.actor_id,
                event_type="approval.approved",
                subject_id=approval.id,
                payload={"reason": "Synthetic restart approval"},
                occurred_at=AS_OF + timedelta(seconds=1),
            )
            tx.evidence.save(evidence_item)
            tx.csdm.save_entity(
                "Student",
                "synthetic_sis",
                "syn-stu-restart",
                {"student_id": "syn-stu-restart", "display_name": "Synthetic Restart"},
                now=AS_OF,
            )
            tx.csdm.save_metric_definition(definition)
            tx.csdm.save_metric_result(metric_result, computed_at=AS_OF)
            tx.skills.save_skill(skill_record, now=AS_OF)
            tx.proactive.save_signal(signal, now=AS_OF)
            tx.proactive.save_task(task, now=AS_OF)
            view = TodayService(tasks=(task,), clock=clock).build(principal, now=AS_OF)
            tx.proactive.save_brief(view, brief_date="2026-12-18", now=AS_OF)
            tx.service_identities.save(
                ServiceIdentityRecord(
                    service_id=f"svc-{uuid.uuid4().hex[:8]}",
                    group_id=group_id,
                    school_id=school_id,
                    owner_actor_id=principal.actor_id,
                    scopes=(f"school:{school_id}",),
                    expires_at=AS_OF + timedelta(hours=1),
                ),
                now=AS_OF,
            )
    finally:
        conn.close()

    # Reopen a completely new connection and verify every persisted object.
    conn2 = psycopg.connect(pg_db.dsn)
    conn2.execute(f"SET ROLE {APP_ROLE}")
    conn2.commit()
    try:
        repos2 = EnterpriseRepositories(conn2, group_id=group_id, school_id=school_id)
        loaded_approval = repos2.approvals.get(approval.id)
        assert loaded_approval is not None
        assert loaded_approval.status.value == "APPROVED"
        assert loaded_approval.content_hash == approval.content_hash
        assert len(repos2.approvals.decisions(approval.id)) == 1
        assert repos2.approvals.approval_token_hash(approval.id) == hashlib.sha256(
            (approved.approval_token or "").encode("utf-8")
        ).hexdigest()
        assert repos2.outbox.get(success_record.id).result == {
            "executed": True,
            "reference": "ref-restart-1",
        }
        assert repos2.audit.verify_chain() is True
        assert repos2.audit.count() == 2
        assert repos2.evidence.get(evidence_item.evidence_id) == evidence_item
        loaded_entity = repos2.csdm.get_entity("Student", "synthetic_sis", "syn-stu-restart")
        assert loaded_entity is not None
        assert loaded_entity.payload["display_name"] == "Synthetic Restart"
        assert repos2.csdm.get_metric_definition("attendance_rate", "1.0") == definition
        assert len(repos2.csdm.list_metric_results()) == 1
        loaded_skill = repos2.skills.get_skill(skill_package.skill_id, skill_package.version)
        assert loaded_skill is not None
        assert loaded_skill.package == skill_package
        assert loaded_skill.status == skill_record.status
        assert repos2.proactive.get_signal(signal.signal_id) == signal
        assert repos2.proactive.get_task(task.task_id).task_id == task.task_id
        assert repos2.proactive.get_brief(principal.actor_id, "2026-12-18") is not None
        assert len(repos2.service_identities.list_records()) == 1

        # Appending after restart continues the same verified chain.
        repos2.audit.append(
            actor_id=principal.actor_id,
            event_type="outbox.succeeded",
            subject_id=success_record.id,
            payload={"replayed": False},
            occurred_at=AS_OF + timedelta(seconds=2),
        )
        assert repos2.audit.verify_chain() is True
        assert repos2.audit.count() == 3
    finally:
        conn2.close()
