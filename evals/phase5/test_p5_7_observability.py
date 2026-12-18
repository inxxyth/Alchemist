"""Phase 5 P5.7 observability, SIEM export, backup/restore and support tests."""
from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.deployment import ByokKeyManager, SyntheticKms
from alan_platform.observability import ObservabilityError
from alan_platform.resilience import DESIGN_TARGETS
from alan_platform.tenancy import ActorContext, TenantViolation
from app.backup import (
    BACKUP_FORMAT_VERSION,
    SCHEMA_VERSION,
    TENANT_TABLES,
    TABLE_NAMES,
    BackupArchive,
    BackupIntegrityError,
    BackupTenantError,
    export_tenant_backup,
    restore_tenant_backup,
    run_restore_drill,
)
from app.config import load_settings
from app.db import apply_migrations, tenant_cursor
from app.errors import ApiError, error_payload
from app.observability import (
    JsonLogFormatter,
    MetricsRegistry,
    PlatformObservability,
    RedactionFilter,
    TraceLineageRecorder,
    build_json_log_handler,
    log_context,
    redact_mapping,
    redact_text,
    safe_exception_info,
)
from app.observability_router import build_observability_router
from app.repositories import EnterpriseRepositories, verify_audit_chain
from app.siem import (
    PostgresSiemExporter,
    SiemError,
    decode_cursor,
    encode_cursor,
    export_siem_events,
    parse_siem_ndjson,
    verify_siem_chain,
)
from gate.audit import GENESIS_HASH, AuditLog

APP_ROLE = "ent_app_test"
AS_OF = datetime(2026, 12, 18, 8, 0, 0, tzinfo=timezone.utc)
EMAIL = "parent.synthetic@example.invalid"
PHONE = "+971501234567"
SECRET_MARKER = "SYN_SECRET_BACKUP_MARKER_001"
SYNTHETIC_BEARER = "Bearer synBearerToken1234567890"
SYNTHETIC_API_KEY = "sk-synthetic-token-0123456789abcdef"


class FakeClock:
    def __init__(self, start: datetime = AS_OF, *, step_seconds: float = 0.0) -> None:
        self.now = start
        self._step = step_seconds

    def __call__(self) -> datetime:
        value = self.now
        if self._step:
            self.now = self.now + timedelta(seconds=self._step)
        return value

    def advance(self, **kwargs: float) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def _role_connection(dsn: str) -> psycopg.Connection[Any]:
    conn = psycopg.connect(dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    return conn


def _new_tenant(conn: Any, prefix: str) -> tuple[str, str]:
    group_id = f"grp-{prefix}-{uuid.uuid4().hex[:8]}"
    school_id = f"sch-{prefix}-{uuid.uuid4().hex[:8]}"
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
    roles: tuple[str, ...] = ("it_admin",),
    actor_id: str = "staff-syn-1",
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        actor_type="staff",
        role_ids=roles,
        group_id=group_id,
        school_id=school_id,
        scopes=("observability", "backup"),
        session_id="sess-syn-1",
    )


def test_redaction_logging_and_safe_exceptions_remove_pii_and_secrets() -> None:
    dsn = "postgresql://syn_user:synPass_123@db.example.invalid:5432/alan"
    sample = (
        f"parent {EMAIL} phone {PHONE} emirates 784-1990-1234567-1 "
        f"dsn {dsn} Authorization: {SYNTHETIC_BEARER} "
        f"api_key={SYNTHETIC_API_KEY} password=synPass_123"
    )
    result = redact_text(sample)
    for raw in (
        EMAIL,
        PHONE,
        "784-1990-1234567-1",
        "synPass_123",
        "synBearerToken1234567890",
        SYNTHETIC_API_KEY,
    ):
        assert raw not in result.text
    assert result.redaction_count >= 6
    assert "email" in result.kinds

    mapping = redact_mapping(
        {
            "clinic_note": "synthetic allied health note",
            "password": "synthetic-password-value",
            "nested": {"token": "synthetic-token-value", "safe": EMAIL},
            "items": [SECRET_MARKER],
        },
        extra_terms=(SECRET_MARKER,),
    )
    assert mapping["clinic_note"] == "[D4_MASKED]"
    assert mapping["password"] == "[REDACTED]"
    assert mapping["nested"]["token"] == "[REDACTED]"
    assert EMAIL not in mapping["nested"]["safe"]
    assert mapping["items"] == ["[REDACTED]"]

    stream = io.StringIO()
    logger = logging.getLogger(f"test.p57.{uuid.uuid4().hex}")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    handler = build_json_log_handler(stream=stream, service="alan-test")
    logger.addHandler(handler)
    with log_context(request_id="req_log_001", trace_id="trc_log_001"):
        logger.info(
            "synthetic parent %s failed with %s",
            EMAIL,
            dsn,
            extra={
                "tool": "metrics.query",
                "token": "synthetic-token-value",
                "note": f"call {SYNTHETIC_BEARER}",
            },
        )
        try:
            raise RuntimeError(
                f"upstream failed for {dsn} with api_key={SYNTHETIC_API_KEY}"
            )
        except RuntimeError:
            logger.exception("request failed")
    logger.removeHandler(handler)
    lines = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    for line in lines:
        assert line["request_id"] == "req_log_001"
        assert line["trace_id"] == "trc_log_001"
        rendered = json.dumps(line)
        for raw in (
            EMAIL,
            PHONE,
            dsn,
            "synPass_123",
            "synBearerToken1234567890",
            SYNTHETIC_API_KEY,
            "synthetic-token-value",
        ):
            assert raw not in rendered
    assert lines[0]["fields"]["tool"] == "metrics.query"
    assert lines[0]["fields"]["token"] == "[REDACTED]"
    assert lines[1]["error"]["error_type"] == "RuntimeError"
    assert lines[1]["error"]["message"]
    assert "redactions" in lines[0]

    # Formatter also handles raw exception records without the filter.
    record = logging.LogRecord(
        "test", logging.ERROR, __file__, 1, "failed", (), None
    )
    try:
        raise ValueError(f"bad {SYNTHETIC_API_KEY} {dsn}")
    except ValueError as exc:
        import sys

        record.exc_info = sys.exc_info()
    raw_formatted = JsonLogFormatter(service="alan-test").format(record)
    assert SYNTHETIC_API_KEY not in raw_formatted
    assert "synPass_123" not in raw_formatted
    assert "RuntimeError" not in raw_formatted

    info = safe_exception_info(
        RuntimeError(f"failed {SYNTHETIC_API_KEY} {dsn} {SECRET_MARKER}"),
        extra_terms=(SECRET_MARKER,),
    )
    assert info["error_type"] == "RuntimeError"
    assert SYNTHETIC_API_KEY not in json.dumps(info)
    assert "synPass_123" not in json.dumps(info)
    assert SECRET_MARKER not in json.dumps(info)

    # Filter mutates records so plain handlers do not leak raw values.
    filter_stream = io.StringIO()
    plain_logger = logging.getLogger(f"test.p57.plain.{uuid.uuid4().hex}")
    plain_logger.propagate = False
    plain_logger.setLevel(logging.INFO)
    plain_handler = logging.StreamHandler(filter_stream)
    plain_handler.addFilter(RedactionFilter(extra_terms=(SECRET_MARKER,)))
    plain_logger.addHandler(plain_handler)
    plain_logger.info("value %s %s", SYNTHETIC_API_KEY, SECRET_MARKER)
    plain_logger.removeHandler(plain_handler)
    assert SYNTHETIC_API_KEY not in filter_stream.getvalue()
    assert SECRET_MARKER not in filter_stream.getvalue()


def test_trace_lineage_propagates_request_and_trace_ids_and_redacts() -> None:
    clock = FakeClock()
    recorder = TraceLineageRecorder(clock=clock)
    trace = recorder.start_trace(
        request_id="req_lineage_001",
        group_id="grp-lineage",
        school_id="sch-lineage",
        actor_id="staff-syn-1",
        workflow_id="attendance.case_review",
        intent=f"Review attendance note for {EMAIL}",
        now=clock(),
    )
    steps = (
        ("plan", "planner", {"plan_id": "plan_001"}),
        ("tool", "metrics.query", {"tool_call_id": "tool_001"}),
        ("evidence", "evidence.ledger", {"evidence_id": "ev_001"}),
        ("approval", "gate.card", {"approval_id": "apr_001"}),
        ("outbox", "outbox.dispatch", {"outbox_id": "out_001"}),
        ("outcome", "outcome.verify", {"outcome_id": "oc_001"}),
    )
    for step, name, refs in steps:
        clock.advance(seconds=1)
        trace = recorder.record_step(
            trace.trace_id,
            step=step,
            name=name,
            request_id="req_lineage_001",
            refs=refs,
            attributes={"note": f"contact {EMAIL}", "safe": True},
            duration_ms=10.0,
            cost_usd=0.0001,
            now=clock(),
        )
    completed = recorder.complete_trace(
        trace.trace_id,
        outcome=f"completed for {PHONE}",
        verified=True,
        now=clock(),
    )
    data = completed.to_dict()
    assert data["trace_id"] == trace.trace_id
    assert data["request_id"] == "req_lineage_001"
    assert data["step_sequence"] == [
        "plan",
        "tool",
        "evidence",
        "approval",
        "outbox",
        "outcome",
    ]
    assert len(data["spans"]) == 6
    for span in data["spans"]:
        assert span["request_id"] == "req_lineage_001"
        assert span["trace_id"] == trace.trace_id
        assert EMAIL not in json.dumps(span)
        assert span["attributes"]["safe"] is True
    assert data["spans"][2]["refs"]["evidence_id"] == "ev_001"
    assert data["spans"][3]["refs"]["approval_id"] == "apr_001"
    assert data["spans"][4]["refs"]["outbox_id"] == "out_001"
    assert PHONE not in json.dumps(data)
    assert "outcome_verified" in data and data["outcome_verified"] is True

    with pytest.raises(ObservabilityError):
        recorder.record_step(
            trace.trace_id,
            step="tool",
            name="wrong.request",
            request_id="req_other",
            now=clock(),
        )
    with pytest.raises(ObservabilityError):
        recorder.record_step(trace.trace_id, step="not_a_step", name="bad", now=clock())
    with pytest.raises(TenantViolation):
        recorder.get_trace(
            trace.trace_id, group_id="grp-other", school_id="sch-other"
        )
    with pytest.raises(KeyError):
        recorder.get_trace("trc_missing")


def test_metrics_registry_snapshot_is_deterministic_and_platform_wires_contracts() -> None:
    def build(order: tuple[str, ...]) -> dict[str, Any]:
        registry = MetricsRegistry()
        actions = {
            "counter_a": lambda: registry.incr("counter.a", 2, labels={"z": "2", "a": "1"}),
            "counter_b": lambda: registry.incr("counter.b", 1),
            "latency": lambda: registry.observe("request.latency_ms", 120.0, labels={"route": "x"}),
            "latency2": lambda: registry.observe("request.latency_ms", 80.0, labels={"route": "x"}),
            "gauge": lambda: registry.set_gauge("queue.depth", 3, labels={"kind": "jobs"}),
        }
        for key in order:
            actions[key]()
        return registry.snapshot()

    order_one = ("counter_a", "counter_b", "latency", "latency2", "gauge")
    order_two = ("gauge", "latency2", "counter_b", "latency", "counter_a")
    first = build(order_one)
    second = build(order_two)
    assert first == second
    assert first["histograms"][0]["count"] == 2
    assert first["histograms"][0]["p50"] == 80.0
    assert first["histograms"][0]["p95"] == 120.0
    assert [row["name"] for row in first["counters"]] == ["counter.a", "counter.b"]

    registry = MetricsRegistry()
    registry.incr("tenant.metric", 1, labels={"group_id": "g1", "school_id": "s1"})
    registry.incr("tenant.metric", 1, labels={"group_id": "g2", "school_id": "s2"})
    registry.incr("global.metric", 1)
    filtered = registry.snapshot(tenant=("g1", "s1"))
    names = [row["name"] for row in filtered["counters"]]
    assert names == ["global.metric", "tenant.metric"]
    assert filtered["counters"][1]["value"] == 1

    clock = FakeClock()
    platform = PlatformObservability(clock=clock)
    actor = _actor("grp-obs", "sch-obs", roles=("principal",))
    teacher = _actor("grp-obs", "sch-obs", roles=("teacher",), actor_id="teacher-1")
    platform.record_http_request(
        method="GET",
        path="/api/enterprise/v1/observability/metrics",
        status_code=200,
        duration_ms=120.0,
        actor=actor,
    )
    platform.record_http_request(
        method="POST",
        path="/api/enterprise/v1/approvals",
        status_code=500,
        duration_ms=80.0,
        actor=actor,
        success=False,
    )
    trace = platform.traces.start_trace(
        request_id="req_platform_001",
        group_id=actor.group_id,
        school_id=actor.school_id,
        actor_id=actor.actor_id,
        workflow_id="attendance.daily",
        intent="Daily attendance summary",
        now=clock(),
    )
    platform.observe_step(
        trace.trace_id,
        step="plan",
        name="planner",
        request_id="req_platform_001",
        duration_ms=12.0,
        now=clock(),
    )
    platform.record_approval_latency(
        actor,
        "apr_obs_1",
        staged_at=AS_OF,
        decided_at=AS_OF + timedelta(hours=1),
        now=clock(),
    )
    platform.record_connector_health(
        actor,
        "sis-synthetic",
        status="healthy",
        freshness_minutes=3.0,
        error_rate=0.0,
        now=clock(),
    )
    budget = platform.set_error_budget(
        actor,
        "attendance_sync",
        allowed_failures=10,
        observed_failures=5,
        now=clock(),
    )
    assert budget.remaining_ratio == 0.5
    platform.record_sentinel_precision(
        actor, "attendance", precision=0.9, recall=0.8, now=clock()
    )
    platform.record_change(actor, memory=2, skill=1, security=1)
    platform.record_support_incident(severity="sev3", minutes=30.0, resolved=True)
    platform.record_support_ticket(response_minutes=15.0, resolved=False)
    platform.audit.append(
        group_id=actor.group_id,
        school_id=actor.school_id,
        actor_id=actor.actor_id,
        event_type="memory.written",
        subject_id="mem_syn_1",
        payload={},
        occurred_at=clock(),
    )
    platform.audit.append(
        group_id=actor.group_id,
        school_id=actor.school_id,
        actor_id=actor.actor_id,
        event_type="skill.promoted",
        subject_id="skill_syn_1",
        payload={},
        occurred_at=clock(),
    )

    metrics = platform.metrics_response(actor)
    assert metrics["tenant"] == {"group_id": actor.group_id, "school_id": actor.school_id}
    assert metrics["metrics"] == platform.registry.snapshot(
        tenant=(actor.group_id, actor.school_id)
    )
    assert metrics["sla"]["within_sla"] is False
    assert metrics["support_metrics"]["incidents_total"] == 1
    assert metrics["support_metrics"]["tickets_open"] == 1
    assert metrics["lineage_trace_count"] == 1
    counter_names = {row["name"] for row in metrics["metrics"]["counters"]}
    assert {"http.requests.total", "http.errors.total", "trace.steps.total"} <= counter_names

    dashboard = platform.dashboard(actor)
    assert dashboard["tenant"] == {"group_id": actor.group_id, "school_id": actor.school_id}
    assert dashboard["approval_latency"]["count"] == 1
    assert dashboard["memory_change_count"] == 1
    assert dashboard["skill_change_count"] == 1
    assert dashboard["connector_health"][0]["connector_id"] == "sis-synthetic"
    assert dashboard["error_budgets"][0]["slo_name"] == "attendance_sync"
    assert dashboard["sentinel_precision"]["attendance"]["precision"] == 0.9
    assert "sla" in dashboard and "support_metrics" in dashboard
    assert dashboard["metrics"] == metrics["metrics"]

    support = platform.support_dashboard(actor)
    assert support["sla"]["pilot_sla_target"] == DESIGN_TARGETS.pilot_sla_target
    assert support["support_metrics"]["status"] == "synthetic-pilot-metrics"
    with pytest.raises(PermissionError):
        platform.support_dashboard(teacher)
    with pytest.raises(PermissionError):
        platform.dashboard(teacher)


def _seed_backup_rows(conn: Any, group_id: str, school_id: str, label: str) -> None:
    # Global primary keys in the shared ephemeral test DB need unique per seed.
    key = f"{label}-{uuid.uuid4().hex[:8]}"
    actor = _actor(group_id, school_id, actor_id=f"staff-{key}")
    with tenant_cursor(conn, group_id, school_id) as cur:
        cur.execute(
            "INSERT INTO ent_identity (actor_id, group_id, school_id, provider, subject_id, "
            "user_name, display_name, active, mfa_required, external_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                actor.actor_id,
                group_id,
                school_id,
                "sso-synthetic",
                f"sub-{key}",
                f"user-{key}@example.invalid",
                f"Synthetic User {key}",
                True,
                True,
                f"ext-{key}",
            ),
        )
        cur.execute(
            "INSERT INTO ent_role_assignment (group_id, school_id, actor_id, role_id, scope, assigned_by) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (group_id, school_id, actor.actor_id, "principal", "school", actor.actor_id),
        )
        cur.execute(
            "INSERT INTO ent_session (session_id, group_id, school_id, actor_id, provider, "
            "subject_id, token_hash, mfa_verified, issued_at, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                f"sess-{key}",
                group_id,
                school_id,
                actor.actor_id,
                "sso-synthetic",
                f"sub-{key}",
                f"hash-{key}",
                True,
                AS_OF,
                AS_OF + timedelta(hours=8),
            ),
        )
        cur.execute(
            "INSERT INTO ent_scim_identity (external_id, group_id, school_id, actor_id, active, "
            "mfa_required, provider, subject_id, user_name, role_ids, scopes, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)",
            (
                f"ext-{key}",
                group_id,
                school_id,
                actor.actor_id,
                True,
                True,
                "sso-synthetic",
                f"sub-{key}",
                f"user-{key}@example.invalid",
                json.dumps(["principal"]),
                json.dumps(["observability"]),
                actor.actor_id,
            ),
        )
        cur.execute(
            "INSERT INTO ent_service_identity (service_id, group_id, school_id, owner_actor_id, "
            "scopes, expires_at, role_ids, token_hash) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s)",
            (
                f"svc-{key}",
                group_id,
                school_id,
                actor.actor_id,
                json.dumps(["observability"]),
                AS_OF + timedelta(days=30),
                json.dumps(["service"]),
                f"svc-hash-{key}",
            ),
        )
        cur.execute(
            "INSERT INTO ent_approval_action (approval_id, group_id, school_id, action_type, "
            "action_class, autonomy_level, proposer_actor_id, payload, content_hash, "
            "idempotency_key, status, created_at, decision_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s)",
            (
                f"apr-{key}",
                group_id,
                school_id,
                "attendance_notice",
                "EXTERNAL_SEND",
                "L3",
                actor.actor_id,
                json.dumps({"email": EMAIL, "note": SECRET_MARKER}),
                f"content-hash-{key}",
                f"idem-{key}",
                "PENDING_HUMAN_APPROVAL",
                AS_OF,
                AS_OF + timedelta(hours=1),
                AS_OF + timedelta(hours=1),
            ),
        )
        cur.execute(
            "INSERT INTO ent_approval_decision (decision_id, group_id, school_id, approval_id, "
            "actor_id, decision, reason, content_hash, decided_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                f"dec-{key}",
                group_id,
                school_id,
                f"apr-{key}",
                actor.actor_id,
                "APPROVED",
                "Synthetic decision",
                f"content-hash-{key}",
                AS_OF + timedelta(hours=1),
            ),
        )
        cur.execute(
            "INSERT INTO ent_action_outbox (outbox_id, group_id, school_id, approval_id, "
            "action_type, action_class, idempotency_key, status, dead_letter) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                f"out-{key}",
                group_id,
                school_id,
                f"apr-{key}",
                "attendance_notice",
                "EXTERNAL_SEND",
                f"out-idem-{key}",
                "PENDING",
                False,
            ),
        )
        cur.execute(
            "INSERT INTO ent_evidence_item (evidence_id, group_id, school_id, metric_id, "
            "metric_version, query_id, source_system, source_scope, as_of, value) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (
                f"ev-{key}",
                group_id,
                school_id,
                "attendance_rate",
                "1.0",
                f"q-{key}",
                "sis-synthetic",
                "school",
                AS_OF,
                json.dumps({"value": 0.9}),
            ),
        )
        cur.execute(
            "INSERT INTO ent_data_health (health_id, group_id, school_id, dataset, score, "
            "grade, freshness_minutes, checked_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                f"dh-{key}",
                group_id,
                school_id,
                "attendance",
                0.95,
                "A",
                12.5,
                AS_OF,
            ),
        )
        cur.execute(
            "INSERT INTO ent_skill (group_id, school_id, skill_id, version, name, description, "
            "owner_actor_id, status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                group_id,
                school_id,
                f"skill-{key}",
                "0.1.0",
                "Synthetic skill",
                f"Synthetic description {SECRET_MARKER}",
                actor.actor_id,
                "draft",
            ),
        )
        cur.execute(
            "INSERT INTO ent_proactive_signal (signal_id, group_id, school_id, sentinel_id, "
            "title, summary, source_type, source_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                f"sig-{key}",
                group_id,
                school_id,
                "attendance",
                "Synthetic attendance signal",
                f"Summary for {EMAIL}",
                "metric",
                "attendance_rate",
            ),
        )
        cur.execute(
            "INSERT INTO ent_worker_job (job_id, group_id, school_id, job_type, payload, "
            "status, idempotency_key) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)",
            (
                f"job-{key}",
                group_id,
                school_id,
                "test.echo",
                json.dumps({"value": "synthetic"}),
                "PENDING",
                f"job-idem-{key}",
            ),
        )
    repositories = EnterpriseRepositories(conn, group_id=group_id, school_id=school_id)
    repositories.audit.append(
        actor_id=actor.actor_id,
        event_type="approval.staged",
        subject_id=f"apr-{key}",
        payload={
            "email": EMAIL,
            "phone": PHONE,
            "authorization": SYNTHETIC_BEARER,
            "note": SECRET_MARKER,
        },
        occurred_at=AS_OF,
    )
    repositories.audit.append(
        actor_id=actor.actor_id,
        event_type="skill.promoted",
        subject_id=f"skill-{key}",
        payload={"note": "synthetic promotion"},
        occurred_at=AS_OF + timedelta(minutes=1),
    )


def test_siem_export_cursor_no_duplicates_tenant_isolation_and_chain(pg_db: Any) -> None:
    conn = _role_connection(pg_db.dsn)
    try:
        group_a, school_a = _new_tenant(conn, "siema")
        group_b, school_b = _new_tenant(conn, "siemb")
        _seed_backup_rows(conn, group_a, school_a, "a")
        _seed_backup_rows(conn, group_b, school_b, "b")
        repositories_a = EnterpriseRepositories(conn, group_id=group_a, school_id=school_a)
        for index in range(3):
            repositories_a.audit.append(
                actor_id="staff-syn-a",
                event_type="observability.trace.completed",
                subject_id=f"trc_syn_{index}",
                payload={"index": index, "contact": EMAIL},
                occurred_at=AS_OF + timedelta(minutes=10 + index),
            )
        actor_a = _actor(group_a, school_a, actor_id="staff-syn-a")
        actor_b = _actor(group_b, school_b, actor_id="staff-syn-b")

        events_a = repositories_a.audit.events()
        assert len(events_a) == 5
        assert verify_audit_chain(events_a)

        pages = []
        cursor = encode_cursor(0)
        while True:
            page = export_siem_events(conn, actor_a, after_cursor=cursor, limit=2, extra_terms=(SECRET_MARKER,))
            pages.append(page)
            if not page.records:
                break
            cursor = page.next_cursor
            assert page.next_cursor != page.cursor
        all_records = [record for page in pages for record in page.records]
        assert len(all_records) == 5
        seqs = [record["seq"] for record in all_records]
        assert seqs == sorted(seqs)
        assert len(set(seqs)) == len(seqs)
        assert len({record["event_id"] for record in all_records}) == 5
        assert [record["record_hash"] for record in all_records] == [
            event.record_hash for event in events_a
        ]
        assert verify_siem_chain(all_records, expected_prev_hash=GENESIS_HASH)
        assert verify_siem_chain(all_records) is True
        assert all(record["group_id"] == group_a and record["school_id"] == school_a for record in all_records)
        exported_text = "".join(page.ndjson for page in pages)
        for raw in (EMAIL, PHONE, SYNTHETIC_BEARER, SECRET_MARKER):
            assert raw not in exported_text
        assert parse_siem_ndjson(pages[0].ndjson) == pages[0].records
        assert pages[-1].records == ()
        assert pages[-1].next_cursor == pages[-2].next_cursor

        # Re-reading the same cursor is deterministic and duplicate-free.
        repeat = export_siem_events(conn, actor_a, after_cursor=pages[1].next_cursor, limit=2, extra_terms=(SECRET_MARKER,))
        assert repeat.ndjson == pages[2].ndjson
        assert [r["seq"] for r in repeat.records] == [r["seq"] for r in pages[2].records]

        # Tenant B only sees its own rows (two seeded audit events).
        exported_b = export_siem_events(conn, actor_b, limit=100, extra_terms=(SECRET_MARKER,))
        assert len(exported_b.records) == 2
        assert all(record["group_id"] == group_b and record["school_id"] == school_b for record in exported_b.records)
        assert not ({record["event_id"] for record in exported_b.records} & {record["event_id"] for record in all_records})

        with pytest.raises(SiemError) as invalid:
            decode_cursor("not-a-cursor")
        assert invalid.value.code == "INVALID_CURSOR"
        with pytest.raises(SiemError):
            export_siem_events(conn, actor_a, limit=0)
        with pytest.raises(SiemError):
            export_siem_events(conn, actor_a, after_cursor=encode_cursor(1), after_seq=2)

        # Pull/push interface and redacted repr.
        exporter = PostgresSiemExporter(pg_db.dsn)
        assert pg_db.dsn not in repr(exporter)
        pushed: list[Any] = []
        summary = exporter.push(actor_a, pushed.append, limit=2, max_batches=10, extra_terms=(SECRET_MARKER,))
        assert summary["events"] == 5
        assert summary["batches"] == 3
        assert summary["next_cursor"] == encode_cursor(seqs[-1])
    finally:
        conn.close()


def _create_temp_database(admin_dsn: str, prefix: str) -> tuple[str, str]:
    name = f"alan_restore_{prefix}_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    parts = urlsplit(admin_dsn)
    temp_dsn = urlunsplit(parts._replace(path=f"/{name}"))
    apply_migrations(temp_dsn)
    with psycopg.connect(temp_dsn, autocommit=True) as admin:
        admin.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
        admin.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
        )
        admin.execute(
            f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}"
        )
    return name, temp_dsn


def _drop_temp_database(admin_dsn: str, name: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_backup_restore_drill_encrypted_integrity_tamper_and_rpo_rto(pg_db: Any) -> None:
    source_conn = _role_connection(pg_db.dsn)
    temp_name: str | None = None
    target_conn: Any = None
    try:
        group_a, school_a = _new_tenant(source_conn, "bcka")
        group_b, school_b = _new_tenant(source_conn, "bckb")
        _seed_backup_rows(source_conn, group_a, school_a, "a")
        _seed_backup_rows(source_conn, group_b, school_b, "b")
        actor_a = _actor(group_a, school_a, actor_id="staff-bcka")
        actor_b = _actor(group_b, school_b, actor_id="staff-bckb")

        key_audit = AuditLog()
        kms = SyntheticKms(root_secret="synthetic-backup-root-secret-32-bytes-001")
        key_manager = ByokKeyManager(kms=kms, audit=key_audit, clock=FakeClock())
        nonce = b"0123456789abcdef"
        clock = FakeClock(step_seconds=1.0)
        archive = export_tenant_backup(
            source_conn,
            actor_a,
            key_manager=key_manager,
            key_ref="backup-test",
            now=clock(),
            nonce=nonce,
        )
        assert archive.format_version == BACKUP_FORMAT_VERSION
        assert archive.manifest["schema_version"] == SCHEMA_VERSION
        assert archive.manifest["tenant"] == {
            "group_id": group_a,
            "school_id": school_a,
        }
        assert archive.manifest["total_rows"] > 0
        assert [item["table"] for item in archive.manifest["tables"]] == list(TABLE_NAMES)
        assert all(
            len(item["content_hash"]) == 64 and "row_count" in item
            for item in archive.manifest["tables"]
        )
        assert archive.manifest["encryption"]["synthetic_local"] is True
        assert archive.manifest["encryption"]["production_hsm"] is False
        assert archive.manifest["encryption"]["provider"] == "SyntheticKms"
        archive_json = archive.to_json()
        assert SECRET_MARKER not in archive_json
        assert EMAIL not in archive_json
        assert SYNTHETIC_BEARER not in archive_json
        assert archive.envelope["ciphertext"] not in repr(archive)
        assert SECRET_MARKER not in repr(archive)
        assert BackupArchive.from_json(archive_json) == archive

        # Tamper rejection: envelope tag, manifest row count, tenant swap.
        tampered_tag = json.loads(archive_json)
        tampered_tag["envelope"]["tag"] = "0" * 64
        with pytest.raises(BackupIntegrityError) as tag_error:
            restore_tenant_backup(source_conn, actor_a, tampered_tag, key_manager=key_manager)
        assert SECRET_MARKER not in str(tag_error.value)
        assert "synPass" not in str(tag_error.value)

        tampered_count = json.loads(archive_json)
        tampered_count["manifest"]["tables"][0]["row_count"] += 1
        with pytest.raises(BackupIntegrityError):
            restore_tenant_backup(source_conn, actor_a, tampered_count, key_manager=key_manager)

        tampered_tenant = json.loads(archive_json)
        tampered_tenant["manifest"]["tenant"] = {
            "group_id": group_b,
            "school_id": school_b,
        }
        with pytest.raises(BackupTenantError):
            restore_tenant_backup(source_conn, actor_b, tampered_tenant, key_manager=key_manager)

        tampered_cipher = json.loads(archive_json)
        original_cipher = tampered_cipher["envelope"]["ciphertext"]
        tampered_cipher["envelope"]["ciphertext"] = (
            ("A" if original_cipher[0] != "A" else "B") + original_cipher[1:]
        )
        with pytest.raises(BackupIntegrityError):
            restore_tenant_backup(source_conn, actor_a, tampered_cipher, key_manager=key_manager)

        # Fresh temp database drill.
        temp_name, temp_dsn = _create_temp_database(pg_db.dsn, "p57")
        target_conn = _role_connection(temp_dsn)
        drill_clock = FakeClock(step_seconds=1.0)
        report = run_restore_drill(
            source_conn,
            target_conn,
            actor_a,
            key_manager=key_manager,
            key_ref="backup-test",
            clock=drill_clock,
            nonce=nonce,
        )
        assert report["verified"] is True
        assert report["row_counts_match"] is True
        assert report["hashes_match"] is True
        assert report["tables_verified"] == len(TENANT_TABLES)
        assert report["rpo_target_minutes"] == DESIGN_TARGETS.rpo_minutes
        assert report["rto_target_hours"] == DESIGN_TARGETS.rto_hours
        assert report["within_rpo"] is True
        assert report["within_rto"] is True
        assert report["observed_rpo_minutes"] >= 0
        assert report["observed_rto_seconds"] >= 0
        assert report["encryption"]["synthetic_local"] is True
        assert SECRET_MARKER not in json.dumps(report)
        assert EMAIL not in json.dumps(report)

        restored_archive = export_tenant_backup(
            target_conn,
            actor_a,
            key_manager=key_manager,
            key_ref="backup-test",
            now=drill_clock(),
            nonce=nonce,
        )
        source_tables = [
            (item["table"], item["row_count"], item["content_hash"])
            for item in archive.manifest["tables"]
        ]
        target_tables = [
            (item["table"], item["row_count"], item["content_hash"])
            for item in restored_archive.manifest["tables"]
        ]
        assert target_tables == source_tables

        # Tenant B was not restored into the target.
        with tenant_cursor(target_conn, group_b, school_b) as cur:
            assert cur.execute("SELECT count(*) FROM ent_identity").fetchone()[0] == 0
            assert cur.execute("SELECT count(*) FROM ent_audit_log").fetchone()[0] == 0

        restored_repos = EnterpriseRepositories(
            target_conn, group_id=group_a, school_id=school_a
        )
        restored_events = restored_repos.audit.events()
        assert len(restored_events) == 2
        assert verify_audit_chain(restored_events)
        # Sequence sync allows a subsequent audit append without collision.
        appended = restored_repos.audit.append(
            actor_id="staff-bcka",
            event_type="restore.verified",
            subject_id="drill_syn_1",
            payload={"synthetic": True},
            occurred_at=AS_OF + timedelta(hours=2),
        )
        assert appended.seq > restored_events[-1].seq
        assert verify_audit_chain(restored_repos.audit.events())
    finally:
        if target_conn is not None:
            target_conn.close()
        source_conn.close()
        if temp_name is not None:
            _drop_temp_database(pg_db.dsn, temp_name)


class _TestActorStateMiddleware:
    """Test-only ASGI middleware injecting an authenticated actor into state."""

    def __init__(self, app: Any, *, actor: ActorContext | None) -> None:
        self.app = app
        self.actor = actor

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = dict(scope)
            state = dict(scope.get("state") or {})
            state["request_id"] = "req_router_001"
            if self.actor is not None:
                state["auth_actor"] = self.actor
            scope["state"] = state
        await self.app(scope, receive, send)


def _build_test_app(
    settings: Any,
    platform: PlatformObservability,
    *,
    actor: ActorContext | None,
    dsn: str | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_observability_router(settings, platform=platform, dsn=dsn)
    )

    @app.exception_handler(ApiError)
    async def _api_error(request: Any, exc: ApiError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "req_unavailable")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, request_id),
        )

    app.add_middleware(_TestActorStateMiddleware, actor=actor)
    return app


def test_observability_router_read_api_auth_siem_and_support(pg_db: Any) -> None:
    conn = _role_connection(pg_db.dsn)
    try:
        group_a, school_a = _new_tenant(conn, "roua")
        group_b, school_b = _new_tenant(conn, "roub")
        _seed_backup_rows(conn, group_a, school_a, "a")
        _seed_backup_rows(conn, group_b, school_b, "b")
        actor_a = _actor(group_a, school_a, roles=("principal",), actor_id="principal-syn-a")
        actor_b = _actor(group_b, school_b, roles=("principal",), actor_id="principal-syn-b")
        settings = load_settings(
            {
                "MSOE_APP_ENV": "test",
                "MSOE_AUTH_MODE": "local_synthetic",
                "MSOE_DATABASE_URL": pg_db.dsn,
                "MSOE_LLM_EXTERNAL": "off",
            }
        )
        clock = FakeClock()
        platform = PlatformObservability(clock=clock)
        platform.record_http_request(
            method="GET",
            path="/api/enterprise/v1/observability/metrics",
            status_code=200,
            duration_ms=42.0,
            actor=actor_a,
        )
        platform.record_support_incident(severity="sev4", minutes=10.0, resolved=True)
        platform.record_support_ticket(response_minutes=5.0, resolved=True)
        platform.record_approval_latency(
            actor_a,
            "apr-router-syn",
            staged_at=AS_OF,
            decided_at=AS_OF + timedelta(hours=1),
            now=clock(),
        )
        trace = platform.traces.start_trace(
            request_id="req_router_trace",
            group_id=group_a,
            school_id=school_a,
            actor_id=actor_a.actor_id,
            workflow_id="router.smoke",
            intent="Router smoke trace",
            now=clock(),
        )
        platform.traces.record_step(
            trace.trace_id,
            step="plan",
            name="planner",
            request_id="req_router_trace",
            now=clock(),
        )
        trace_b = platform.traces.start_trace(
            request_id="req_router_trace_b",
            group_id=group_b,
            school_id=school_b,
            actor_id=actor_b.actor_id,
            workflow_id="router.smoke",
            intent="Other tenant trace",
            now=clock(),
        )

        app = _build_test_app(settings, platform, actor=actor_a, dsn=pg_db.dsn)
        with TestClient(app) as client:
            metrics_response = client.get("/api/enterprise/v1/observability/metrics")
            assert metrics_response.status_code == 200
            metrics_body = metrics_response.json()
            assert metrics_body["tenant"] == {
                "group_id": group_a,
                "school_id": school_a,
            }
            assert "metrics" in metrics_body and "sla" in metrics_body
            assert "support_metrics" in metrics_body and "db" in metrics_body
            assert metrics_body["db"]["tenant"]["group_id"] == group_a
            assert metrics_body["db"]["queue"]["total"] >= 1
            assert metrics_body["db"]["approvals"]["pending"] == 1
            assert metrics_body["db"]["data_freshness"][0]["dataset"] == "attendance"

            dashboard_response = client.get(
                "/api/enterprise/v1/observability/dashboard"
            )
            assert dashboard_response.status_code == 200
            dashboard_body = dashboard_response.json()
            assert dashboard_body["tenant"]["group_id"] == group_a
            assert "error_budgets" in dashboard_body
            assert "connector_health" in dashboard_body
            assert "metrics" in dashboard_body and "db" in dashboard_body
            assert dashboard_body["approval_latency"]["count"] == 1

            support_response = client.get("/api/enterprise/v1/observability/support")
            assert support_response.status_code == 200
            support_body = support_response.json()
            assert support_body["sla"]["pilot_sla_target"] == DESIGN_TARGETS.pilot_sla_target
            assert support_body["support_metrics"]["incidents_total"] >= 1

            trace_response = client.get(
                f"/api/enterprise/v1/observability/traces/{trace.trace_id}"
            )
            assert trace_response.status_code == 200
            trace_body = trace_response.json()
            assert trace_body["request_id"] == "req_router_trace"
            assert trace_body["spans"][0]["request_id"] == "req_router_trace"
            assert trace_body["spans"][0]["trace_id"] == trace.trace_id
            cross_trace = client.get(
                f"/api/enterprise/v1/observability/traces/{trace_b.trace_id}"
            )
            assert cross_trace.status_code == 404

            first_page = client.get(
                "/api/enterprise/v1/observability/siem/export",
                params={"limit": 1},
            )
            assert first_page.status_code == 200
            assert first_page.headers["content-type"].startswith("application/x-ndjson")
            assert first_page.headers["x-siem-schema"] == "siem.ndjson.v1"
            assert first_page.headers["x-siem-count"] == "1"
            first_cursor = first_page.headers["x-siem-cursor"]
            first_records = parse_siem_ndjson(first_page.text)
            assert len(first_records) == 1
            assert group_a == first_records[0]["group_id"]
            assert EMAIL not in first_page.text
            assert SYNTHETIC_BEARER not in first_page.text

            second_page = client.get(
                "/api/enterprise/v1/observability/siem/export",
                params={"after_cursor": first_cursor, "limit": 100},
            )
            assert second_page.status_code == 200
            second_records = parse_siem_ndjson(second_page.text)
            assert len(second_records) == 1
            assert second_records[0]["seq"] > first_records[0]["seq"]
            assert first_records[0]["event_id"] != second_records[0]["event_id"]
            assert verify_siem_chain(first_records + second_records)

            alias = client.get(
                "/api/enterprise/v1/siem/export",
                params={"after_seq": 0, "limit": 100},
            )
            assert alias.status_code == 200
            alias_records = parse_siem_ndjson(alias.text)
            assert [r["seq"] for r in alias_records] == [
                r["seq"] for r in first_records + second_records
            ]

            invalid = client.get(
                "/api/enterprise/v1/observability/siem/export",
                params={"after_cursor": "invalid-cursor"},
            )
            assert invalid.status_code == 400
            assert invalid.json()["code"] == "INVALID_REQUEST"
            assert invalid.json()["message"] != "INVALID_REQUEST"

        # Missing actor fails closed with 401 and a plain-language message.
        unauthenticated_app = _build_test_app(
            settings, platform, actor=None, dsn=pg_db.dsn
        )
        with TestClient(unauthenticated_app) as client:
            response = client.get("/api/enterprise/v1/observability/metrics")
            assert response.status_code == 401
            body = response.json()
            assert body["code"] == "AUTH_REQUIRED"
            assert "sign in" in body["message"].lower()
            assert SECRET_MARKER not in response.text
    finally:
        conn.close()
