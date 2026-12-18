"""Phase 5 P5.5 durable workers, scheduler and Postgres job queue tests."""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from pathlib import Path

import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg.rows import dict_row

from alan_platform.tenancy import ActorContext
from alan_platform.tenant_controls import TenantControlService, TenantPaused
from app.db import MIGRATIONS_DIR, tenant_cursor
from app.queue import PgJobQueue, QueueError, sanitize_error
from app.scheduler import (
    BENCHMARK_EVALUATE,
    CASE_SLA_SWEEP,
    CONNECTOR_ALERTS,
    CONNECTOR_SYNC,
    LOCAL_INFERENCE_EVALUATE,
    NOTIFICATION_DIGEST,
    POLICY_REFRESH,
    RETENTION_PURGE,
    RHYTHM_EVENTS,
    SENTINEL_RUN,
    Scheduler,
    ScheduledJobType,
    default_job_types,
)
from app.worker import HandlerRegistry, Worker, WorkerError, main as worker_main
from gate.audit import AuditLog

APP_ROLE = "ent_app_test"
START = datetime(2026, 12, 18, 8, 0, 0, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


def _role_connection(dsn: str) -> psycopg.Connection[Any]:
    conn = psycopg.connect(dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    return conn


@pytest.fixture
def conn(pg_db: Any) -> Any:
    connection = _role_connection(pg_db.dsn)
    try:
        yield connection
    finally:
        connection.close()


def _new_tenant(connection: Any, prefix: str) -> tuple[str, str]:
    group_id = f"grp-{prefix}-{uuid.uuid4().hex[:8]}"
    school_id = f"sch-{prefix}-{uuid.uuid4().hex[:8]}"
    with tenant_cursor(connection, group_id, school_id) as cur:
        cur.execute(
            "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
            (group_id, f"Synthetic group {prefix}"),
        )
        cur.execute(
            "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
            (school_id, group_id, f"Synthetic school {prefix}"),
        )
    return group_id, school_id


def _audit_events(connection: Any, group_id: str, school_id: str) -> list[dict[str, Any]]:
    with tenant_cursor(connection, group_id, school_id) as cur:
        cur.row_factory = dict_row
        rows = cur.execute(
            "SELECT event_type, actor_id, subject_id, payload_json, record_hash, prev_hash "
            "FROM ent_audit_log WHERE group_id = %s AND school_id = %s ORDER BY seq",
            (group_id, school_id),
        ).fetchall()
    return [dict(row) for row in rows]


def _admin_actor(group_id: str, school_id: str) -> ActorContext:
    return ActorContext(
        actor_id="admin-syn-1",
        actor_type="staff",
        role_ids=("it_admin",),
        group_id=group_id,
        school_id=school_id,
        scopes=("admin",),
        session_id="sess-syn-1",
    )


def test_enqueue_claim_complete_happy_path_and_idempotency(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "happy")
    queue = PgJobQueue(conn, clock=clock, lease_seconds=30.0)

    first = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-happy-1",
        payload={"value": "synthetic-one"},
        max_attempts=3,
    )
    assert first.created is True
    assert first.job.status == "PENDING"
    assert first.job.attempts == 0
    assert first.job.visible_at == clock.now
    assert first.job.next_attempt_at == clock.now

    duplicate = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-happy-1",
        payload={"value": "ignored-duplicate"},
        max_attempts=3,
    )
    assert duplicate.created is False
    assert duplicate.job.job_id == first.job.job_id
    assert duplicate.job.payload == {"value": "synthetic-one"}
    assert len(queue.list_jobs(group_id=group_id, school_id=school_id)) == 1

    claimed = queue.claim(
        group_id=group_id,
        school_id=school_id,
        worker_id="worker-a",
        limit=5,
    )
    assert len(claimed) == 1
    job = claimed[0]
    assert job.job_id == first.job.job_id
    assert job.status == "CLAIMED"
    assert job.attempts == 1
    assert job.leased_by == "worker-a"
    assert job.heartbeat_at == clock.now
    assert job.lease_expires_at == clock.now + timedelta(seconds=30)

    assert queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-b") == ()

    clock.advance(20)
    extended = queue.heartbeat(
        group_id=group_id,
        school_id=school_id,
        job_id=job.job_id,
        worker_id="worker-a",
        lease_seconds=30.0,
    )
    assert extended is not None
    assert extended.heartbeat_at == clock.now
    assert extended.lease_expires_at == clock.now + timedelta(seconds=30)
    assert (
        queue.heartbeat(
            group_id=group_id,
            school_id=school_id,
            job_id=job.job_id,
            worker_id="worker-b",
        )
        is None
    )

    completed = queue.complete(
        group_id=group_id,
        school_id=school_id,
        job_id=job.job_id,
        worker_id="worker-a",
        result={"ok": True},
    )
    assert completed.status == "SUCCEEDED"
    assert completed.completed_at == clock.now
    assert completed.result == {"ok": True}
    assert completed.leased_by is None
    assert queue.stats(group_id=group_id, school_id=school_id)["SUCCEEDED"] == 1
    assert queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-b") == ()


def test_visibility_timeout_reclaims_crashed_job(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "lease")
    queue = PgJobQueue(conn, clock=clock, lease_seconds=30.0)
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-lease-1",
        max_attempts=3,
    )

    claimed = queue.claim(
        group_id=group_id,
        school_id=school_id,
        worker_id="worker-crashed",
        lease_seconds=30.0,
    )
    assert len(claimed) == 1 and claimed[0].attempts == 1

    clock.advance(31)
    assert (
        queue.heartbeat(
            group_id=group_id,
            school_id=school_id,
            job_id=queued.job.job_id,
            worker_id="worker-crashed",
        )
        is None
    )

    reclaimed = queue.claim(
        group_id=group_id,
        school_id=school_id,
        worker_id="worker-recovery",
        lease_seconds=30.0,
    )
    assert len(reclaimed) == 1
    assert reclaimed[0].job_id == queued.job.job_id
    assert reclaimed[0].attempts == 2
    assert reclaimed[0].leased_by == "worker-recovery"

    with pytest.raises(QueueError):
        queue.complete(
            group_id=group_id,
            school_id=school_id,
            job_id=queued.job.job_id,
            worker_id="worker-crashed",
        )

    done = queue.complete(
        group_id=group_id,
        school_id=school_id,
        job_id=queued.job.job_id,
        worker_id="worker-recovery",
        result={"recovered": True},
    )
    assert done.status == "SUCCEEDED"
    events = _audit_events(conn, group_id, school_id)
    assert any(event["event_type"] == "worker.job_lease_expired" for event in events)


def test_failure_retry_backoff_and_dead_letter(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "backoff")
    queue = PgJobQueue(
        conn,
        clock=clock,
        lease_seconds=30.0,
        retry_base_seconds=10.0,
        retry_max_seconds=100.0,
    )
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.fail",
        idempotency_key="idem-backoff-1",
        max_attempts=3,
    )

    first = queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-a")[0]
    failed_one = queue.fail(
        group_id=group_id,
        school_id=school_id,
        job_id=first.job_id,
        worker_id="worker-a",
        error="synthetic failure one",
    )
    assert failed_one.status == "PENDING"
    assert failed_one.attempts == 1
    assert failed_one.visible_at == clock.now + timedelta(seconds=10)
    assert failed_one.next_attempt_at == clock.now + timedelta(seconds=10)
    assert failed_one.dead_letter is False

    clock.advance(9)
    assert queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-a") == ()
    clock.advance(1)
    second = queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-a")[0]
    assert second.attempts == 2
    failed_two = queue.fail(
        group_id=group_id,
        school_id=school_id,
        job_id=second.job_id,
        worker_id="worker-a",
        error="synthetic failure two",
    )
    assert failed_two.status == "PENDING"
    assert failed_two.visible_at == clock.now + timedelta(seconds=20)

    clock.advance(20)
    third = queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-a")[0]
    assert third.attempts == 3
    dead = queue.fail(
        group_id=group_id,
        school_id=school_id,
        job_id=third.job_id,
        worker_id="worker-a",
        error="synthetic final failure",
    )
    assert dead.status == "DEAD_LETTER"
    assert dead.dead_letter is True
    assert dead.dead_lettered_at == clock.now
    assert dead.attempts == 3
    assert dead.last_error == "synthetic final failure"
    assert dead.job_id == queued.job.job_id
    clock.advance(1000)
    assert queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-b") == ()
    assert len(queue.dead_letters(group_id=group_id, school_id=school_id)) == 1
    assert queue.stats(group_id=group_id, school_id=school_id)["DEAD_LETTER"] == 1


def test_kill_switch_stops_worker_claiming_and_processing_with_audit(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "kill")
    audit = AuditLog(clock=clock)
    controls = TenantControlService(audit=audit, clock=clock)
    admin = _admin_actor(group_id, school_id)
    queue = PgJobQueue(conn, clock=clock, controls=controls)
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-kill-1",
    )
    controls.engage_kill_switch(admin, reason="Synthetic maintenance window", now=clock.now)
    assert audit.count("security.kill_switch_engaged") == 1

    calls: list[str] = []
    registry = HandlerRegistry()
    registry.register("test.echo", lambda job, now: calls.append(job.job_id) or {"ok": True})
    worker = Worker(
        queue,
        worker_id="worker-kill",
        registry=registry,
        controls=controls,
        clock=clock,
    )
    summary = worker.run_once(group_id=group_id, school_id=school_id)
    assert summary["status"] == "paused"
    assert summary["kill_switch"] is True
    assert summary["claimed"] == 0
    assert summary["processed"] == 0
    assert calls == []

    current = queue.get(
        group_id=group_id, school_id=school_id, job_id=queued.job.job_id
    )
    assert current is not None
    assert current.status == "PENDING"
    assert current.attempts == 0

    events = _audit_events(conn, group_id, school_id)
    blocked = [event for event in events if event["event_type"] == "worker.kill_switch_blocked"]
    assert len(blocked) == 1
    assert "Synthetic maintenance window" in json.dumps(blocked[0]["payload_json"])

    with pytest.raises(TenantPaused):
        queue.claim(group_id=group_id, school_id=school_id, worker_id="worker-kill")

    controls.release_kill_switch(admin, reason="Maintenance complete", now=clock.now)
    resumed = worker.run_once(group_id=group_id, school_id=school_id)
    assert resumed["status"] == "ok"
    assert resumed["processed"] == 1
    assert calls == [queued.job.job_id]


def test_worker_heartbeat_health_offline_and_cli_once(
    conn: Any,
    pg_db: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "health")
    queue = PgJobQueue(conn, clock=clock)
    registry = HandlerRegistry()
    registry.register("test.echo", lambda job, now: {"handled": job.job_id})
    worker = Worker(
        queue,
        worker_id="worker-health",
        registry=registry,
        clock=clock,
        offline=True,
    )
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-health-1",
    )
    summary = worker.run_once(group_id=group_id, school_id=school_id)
    assert summary["processed"] == 1
    assert summary["llm_external"] == "off"
    assert summary["heartbeat_status"] == "active"

    health = worker.health(group_id=group_id, school_id=school_id, now=clock.now)
    assert health["status"] == "ok"
    assert health["llm_external"] == "off"
    assert health["registered_job_types"] == ["test.echo"]
    assert health["processed_total"] == 1
    assert health["persisted_heartbeat"]["processed_count"] == 1
    assert health["persisted_heartbeat"]["last_heartbeat_at"] == clock.now.isoformat()
    serialized_health = json.dumps(health, sort_keys=True)
    assert "postgresql://" not in serialized_health
    assert pg_db.dsn not in serialized_health
    assert "postgresql://" not in repr(queue)
    assert "postgresql://" not in repr(worker)

    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    env_worker = Worker(queue, worker_id="worker-env")
    assert env_worker.health(now=clock.now)["llm_external"] == "off"

    with pytest.raises(WorkerError):
        worker.run(tenants=[(group_id, school_id)])
    stop = threading.Event()
    stop.set()
    stopped = worker.run(tenants=[(group_id, school_id)], max_iterations=3, stop_event=stop)
    assert stopped["iterations"] == 0
    assert stopped["processed"] == 0

    second = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.echo",
        idempotency_key="idem-health-2",
    )
    exit_code = worker_main(
        [
            "--once",
            "--offline",
            "--group-id",
            group_id,
            "--school-id",
            school_id,
            "--worker-id",
            "worker-cli",
        ],
        conn=conn,
        registry=registry,
        clock=clock,
    )
    assert exit_code == 0
    output = capsys.readouterr().out.strip()
    payload = json.loads(output)
    assert payload["status"] == "ok"
    assert payload["iterations"] == 1
    assert payload["processed"] == 1
    assert payload["llm_external"] == "off"
    assert "postgresql://" not in output
    assert pg_db.dsn not in output
    job = queue.get(group_id=group_id, school_id=school_id, job_id=second.job.job_id)
    assert job is not None and job.status == "SUCCEEDED"
    first_job = queue.get(group_id=group_id, school_id=school_id, job_id=queued.job.job_id)
    assert first_job is not None and first_job.status == "SUCCEEDED"


def test_tenant_isolation_for_jobs_and_worker_operations(conn: Any) -> None:
    clock = FakeClock()
    group_a, school_a = _new_tenant(conn, "isoa")
    group_b, school_b = _new_tenant(conn, "isob")
    queue = PgJobQueue(conn, clock=clock)

    job_a = queue.enqueue(
        group_id=group_a,
        school_id=school_a,
        job_type="test.echo",
        idempotency_key="shared-idem-key",
        payload={"tenant": "a"},
    )
    job_b = queue.enqueue(
        group_id=group_b,
        school_id=school_b,
        job_type="test.echo",
        idempotency_key="shared-idem-key",
        payload={"tenant": "b"},
    )
    assert job_a.created is True and job_b.created is True
    assert job_a.job.job_id != job_b.job.job_id

    assert [job.job_id for job in queue.list_jobs(group_id=group_b, school_id=school_b)] == [
        job_b.job.job_id
    ]
    assert queue.get(group_id=group_b, school_id=school_b, job_id=job_a.job.job_id) is None
    assert queue.claim(group_id=group_b, school_id=school_b, worker_id="worker-b")[0].job_id == (
        job_b.job.job_id
    )
    with pytest.raises(QueueError):
        queue.complete(
            group_id=group_b,
            school_id=school_b,
            job_id=job_a.job.job_id,
            worker_id="worker-b",
        )
    assert (
        queue.heartbeat(
            group_id=group_b,
            school_id=school_b,
            job_id=job_a.job.job_id,
            worker_id="worker-b",
        )
        is None
    )
    assert queue.stats(group_id=group_b, school_id=school_b)["total"] == 1
    still_pending = queue.get(
        group_id=group_a, school_id=school_a, job_id=job_a.job.job_id
    )
    assert still_pending is not None
    assert still_pending.status == "PENDING"
    assert still_pending.attempts == 0
    assert _audit_events(conn, group_b, school_b) == []


def test_worker_scrubs_pii_and_secrets_from_errors_audit_and_logs(
    conn: Any, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "scrub")
    queue = PgJobQueue(conn, clock=clock)

    def failing_handler(job: Any, now: datetime) -> Any:
        raise RuntimeError(
            "failed for parent@example.invalid +971501234567 "
            "password=synthetic-secret-1 postgresql://user:pass@db.invalid/alan"
        )

    worker = Worker(
        queue,
        worker_id="worker-scrub",
        registry={"test.fail": failing_handler},
        clock=clock,
    )
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.fail",
        idempotency_key="idem-scrub-1",
        max_attempts=1,
    )
    with caplog.at_level("WARNING"):
        summary = worker.run_once(group_id=group_id, school_id=school_id)
    assert summary["dead_lettered"] == 1
    job = queue.get(group_id=group_id, school_id=school_id, job_id=queued.job.job_id)
    assert job is not None and job.status == "DEAD_LETTER" and job.last_error is not None
    for forbidden in (
        "parent@example.invalid",
        "+971501234567",
        "synthetic-secret-1",
        "postgresql://",
    ):
        assert forbidden not in job.last_error
        assert forbidden not in caplog.text
    assert "[EMAIL_REDACTED]" in job.last_error
    assert "[PHONE_REDACTED]" in job.last_error
    assert "password=[REDACTED]" in job.last_error
    assert "[REDACTED_URL]" in job.last_error
    assert "parent@example.invalid" not in repr(job)

    events = _audit_events(conn, group_id, school_id)
    assert len(events) == 1
    assert events[0]["event_type"] == "worker.job_dead_lettered"
    audit_text = json.dumps(events[0]["payload_json"])
    for forbidden in (
        "parent@example.invalid",
        "+971501234567",
        "synthetic-secret-1",
        "postgresql://",
    ):
        assert forbidden not in audit_text
    assert "parent@example.invalid" not in repr(job)


def test_circuit_breaker_defers_jobs_then_recovers(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "circuit")
    queue = PgJobQueue(
        conn,
        clock=clock,
        lease_seconds=30.0,
        retry_base_seconds=1.0,
        retry_max_seconds=1.0,
    )
    fail_state = {"fail": True}
    calls: list[int] = []

    def handler(job: Any, now: datetime) -> Any:
        calls.append(job.attempts)
        if fail_state["fail"]:
            raise RuntimeError("synthetic transient failure")
        return {"recovered": True}

    worker = Worker(
        queue,
        worker_id="worker-cb",
        registry={"test.cb": handler},
        clock=clock,
        circuit_failure_threshold=2,
        circuit_recovery_seconds=30.0,
    )
    queued = queue.enqueue(
        group_id=group_id,
        school_id=school_id,
        job_type="test.cb",
        idempotency_key="idem-cb-1",
        max_attempts=5,
    )

    first = worker.run_once(group_id=group_id, school_id=school_id)
    assert first["failed"] == 1 and first["processed"] == 0
    assert worker.health(now=clock.now)["circuits"]["test.cb"] == "closed"

    clock.advance(1)
    second = worker.run_once(group_id=group_id, school_id=school_id)
    assert second["failed"] == 1
    degraded = worker.health(now=clock.now)
    assert degraded["status"] == "degraded"
    assert degraded["circuits"]["test.cb"] == "open"

    clock.advance(1)
    deferred = worker.run_once(group_id=group_id, school_id=school_id)
    assert deferred["circuit_open_skips"] == 1
    assert deferred["deferred"] == 1
    assert calls == [1, 2]
    mid = queue.get(group_id=group_id, school_id=school_id, job_id=queued.job.job_id)
    assert mid is not None and mid.status == "PENDING" and mid.attempts == 2

    fail_state["fail"] = False
    clock.advance(31)
    recovered = worker.run_once(group_id=group_id, school_id=school_id)
    assert recovered["processed"] == 1
    assert calls == [1, 2, 3]
    assert worker.health(now=clock.now)["status"] == "ok"
    done = queue.get(group_id=group_id, school_id=school_id, job_id=queued.job.job_id)
    assert done is not None and done.status == "SUCCEEDED"
    events = _audit_events(conn, group_id, school_id)
    types = [event["event_type"] for event in events]
    assert "worker.circuit_open" in types
    assert "worker.job_succeeded" in types


def test_scheduler_due_dedupe_idempotency_and_custom_job_type(conn: Any) -> None:
    clock = FakeClock(datetime(2026, 12, 18, 8, 7, 30, tzinfo=timezone.utc))
    group_id, school_id = _new_tenant(conn, "sched")
    queue = PgJobQueue(conn, clock=clock)
    scheduler = Scheduler(
        conn, group_id=group_id, school_id=school_id, queue=queue, clock=clock
    )
    expected_names = {
        RHYTHM_EVENTS,
        SENTINEL_RUN,
        CASE_SLA_SWEEP,
        NOTIFICATION_DIGEST,
        POLICY_REFRESH,
        RETENTION_PURGE,
        "backup.metadata",
        "learning.reflect",
        CONNECTOR_SYNC,
        CONNECTOR_ALERTS,
        LOCAL_INFERENCE_EVALUATE,
        BENCHMARK_EVALUATE,
    }
    assert {job_type.name for job_type in scheduler.job_types} == expected_names
    assert {job_type.name for job_type in default_job_types()} == expected_names

    first = scheduler.run_due(clock.now)
    assert first["status"] == "ok"
    assert first["due"] == len(expected_names)
    assert first["enqueued"] == len(expected_names)
    assert first["recorded"] == len(expected_names)
    jobs = queue.list_jobs(group_id=group_id, school_id=school_id, limit=100)
    assert len(jobs) == len(expected_names)
    assert {job.job_type for job in jobs} == expected_names
    for job in jobs:
        assert job.idempotency_key.startswith("scheduler:")
        assert "scheduled_for" in job.payload
        assert "schedule_key" in job.payload
        assert job.payload["job_type"] == job.job_type

    second = scheduler.run_due(clock.now)
    assert second["due"] == 0
    assert second["enqueued"] == 0
    assert len(queue.list_jobs(group_id=group_id, school_id=school_id, limit=100)) == len(
        expected_names
    )
    other_instance = Scheduler(
        conn, group_id=group_id, school_id=school_id, queue=queue, clock=clock
    )
    assert other_instance.compute_due(clock.now) == ()

    initial_ids = {job.job_id for job in jobs}
    clock.advance(300)
    third = scheduler.run_due(clock.now)
    assert third["enqueued"] == 3
    assert third["recorded"] == 3
    new_jobs = queue.list_jobs(group_id=group_id, school_id=school_id, limit=100)
    assert len(new_jobs) == len(expected_names) + 3
    added = {job.job_type for job in new_jobs if job.job_id not in initial_ids}
    assert added == {RHYTHM_EVENTS, SENTINEL_RUN, CASE_SLA_SWEEP}
    fourth = scheduler.run_due(clock.now)
    assert fourth["due"] == 0
    events = _audit_events(conn, group_id, school_id)
    assert sum(1 for event in events if event["event_type"] == "scheduler.run_completed") >= 2

    custom_group, custom_school = _new_tenant(conn, "schedcustom")
    custom = Scheduler(
        conn,
        group_id=custom_group,
        school_id=custom_school,
        queue=queue,
        clock=clock,
        job_types=(),
    )
    custom.register_job_type(
        "test.custom",
        60,
        payload_factory=lambda scheduled_for, key: {"slot": scheduled_for.isoformat(), "key": key},
    )
    custom_run = custom.run_due(clock.now)
    assert custom_run["enqueued"] == 1
    custom_jobs = queue.list_jobs(group_id=custom_group, school_id=custom_school)
    assert len(custom_jobs) == 1 and custom_jobs[0].job_type == "test.custom"
    assert custom_jobs[0].payload["slot"] == "2026-12-18T08:12:00+00:00"
    assert custom.run_due(clock.now)["due"] == 0


def test_scheduler_kill_switch_stops_enqueue_and_audits(conn: Any) -> None:
    clock = FakeClock()
    group_id, school_id = _new_tenant(conn, "schedkill")
    audit = AuditLog(clock=clock)
    controls = TenantControlService(audit=audit, clock=clock)
    admin = _admin_actor(group_id, school_id)
    queue = PgJobQueue(conn, clock=clock, controls=controls)
    scheduler = Scheduler(
        conn,
        group_id=group_id,
        school_id=school_id,
        queue=queue,
        controls=controls,
        clock=clock,
        job_types=(ScheduledJobType(SENTINEL_RUN, 300),),
    )
    controls.engage_kill_switch(admin, reason="Synthetic scheduler pause", now=clock.now)
    paused = scheduler.run_due(clock.now)
    assert paused["status"] == "paused"
    assert paused["kill_switch"] is True
    assert paused["due"] == 0
    assert paused["enqueued"] == 0
    assert queue.list_jobs(group_id=group_id, school_id=school_id) == ()
    events = _audit_events(conn, group_id, school_id)
    assert any(
        event["event_type"] == "scheduler.kill_switch_blocked" for event in events
    )

    controls.release_kill_switch(admin, reason="Synthetic resume", now=clock.now)
    resumed = scheduler.run_due(clock.now)
    assert resumed["status"] == "ok"
    assert resumed["enqueued"] == 1


def test_scheduler_and_queue_tenant_isolation(conn: Any) -> None:
    clock = FakeClock()
    group_a, school_a = _new_tenant(conn, "schedisoa")
    group_b, school_b = _new_tenant(conn, "schedisob")
    queue = PgJobQueue(conn, clock=clock)
    sched_a = Scheduler(
        conn,
        group_id=group_a,
        school_id=school_a,
        queue=queue,
        clock=clock,
        job_types=(ScheduledJobType(SENTINEL_RUN, 300),),
    )
    sched_b = Scheduler(
        conn,
        group_id=group_b,
        school_id=school_b,
        queue=queue,
        clock=clock,
        job_types=(ScheduledJobType(SENTINEL_RUN, 300),),
    )
    run_a = sched_a.run_due(clock.now)
    run_b = sched_b.run_due(clock.now)
    assert run_a["enqueued"] == 1 and run_b["enqueued"] == 1
    assert len(queue.list_jobs(group_id=group_a, school_id=school_a)) == 1
    assert len(queue.list_jobs(group_id=group_b, school_id=school_b)) == 1
    assert sched_b.compute_due(clock.now) == ()


def test_worker_migration_is_additive_and_rls_scoped(
    pg_db: Any, conn: Any
) -> None:
    path: Path = MIGRATIONS_DIR / "0005_ent_worker_queue.sql"
    text = path.read_text(encoding="utf-8")
    upper = text.upper()
    for forbidden in ("DROP TABLE", "DROP COLUMN", "DROP SCHEMA", "TRUNCATE", "DELETE FROM"):
        assert forbidden not in upper
    for table in ("ent_worker_job", "ent_scheduler_run", "ent_worker_heartbeat"):
        assert f"CREATE TABLE IF NOT EXISTS {table} ".upper() in upper
    with psycopg.connect(pg_db.dsn) as owner:
        for table in ("ent_worker_job", "ent_scheduler_run", "ent_worker_heartbeat"):
            columns = {
                row[0]
                for row in owner.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s",
                    (table,),
                ).fetchall()
            }
            assert {"group_id", "school_id"}.issubset(columns), table
            rls = owner.execute(
                "SELECT relrowsecurity FROM pg_class WHERE relname = %s", (table,)
            ).fetchone()
            assert rls is not None and rls[0] is True, table
            policies = owner.execute(
                "SELECT policyname FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = %s",
                (table,),
            ).fetchall()
            assert policies, table

    group_a, school_a = _new_tenant(conn, "rlsa")
    group_b, school_b = _new_tenant(conn, "rlsb")
    with tenant_cursor(conn, group_a, school_a) as cur:
        cur.execute(
            "INSERT INTO ent_worker_job "
            "(job_id, group_id, school_id, job_type, idempotency_key) "
            "VALUES (%s, %s, %s, 'test.rls', 'idem-rls-1')",
            (f"job-rls-{uuid.uuid4().hex[:8]}", group_a, school_a),
        )
    with tenant_cursor(conn, group_b, school_b) as cur:
        count = cur.execute(
            "SELECT count(*) FROM ent_worker_job WHERE job_id LIKE 'job-rls-%'"
        ).fetchone()[0]
        assert count == 0
    with pytest.raises(pg_errors.InsufficientPrivilege):
        with tenant_cursor(conn, group_b, school_b) as cur:
            cur.execute(
                "INSERT INTO ent_worker_job "
                "(job_id, group_id, school_id, job_type, idempotency_key) "
                "VALUES (%s, %s, %s, 'test.rls', 'idem-rls-cross')",
                (f"job-rls-cross-{uuid.uuid4().hex[:8]}", group_a, school_a),
            )
