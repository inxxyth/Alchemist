"""P5.30 full-stack synthetic seed, acceptance, ACL, worker, load and DR gate."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import errors as pg_errors
from fastapi.testclient import TestClient

from alan_platform.deployment import ByokKeyManager, SyntheticKms
from alan_platform.resilience import (
    DESIGN_TARGETS,
    LoadTestSample,
    run_load_test,
)
from alan_platform.tenancy import ActorContext
from app.api import create_app
from app.backup import export_tenant_backup, restore_tenant_backup
from app.config import load_settings
from app.db import apply_migrations, tenant_cursor
from app.queue import PgJobQueue
from app.seed import (
    SEED_GROUP_ID,
    SEED_SCHOOLS,
    seed_database,
    seed_plan,
)
from app.worker import Worker
from evals.phase0.helpers import Clock
from gate.audit import AuditLog

APP_ROLE = "ent_app_test"
SEED_CLOCK = datetime(2026, 12, 18, 9, 0, 0, tzinfo=timezone.utc)
SYN_SECRET = "phase5-synthetic-acceptance-session-secret-0123456789"
FLAGS = (
    "enterprise.today.v1,enterprise.ask_work.v1,"
    "enterprise.investigation_canvas.v1,enterprise.skills.v1"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _row_count(conn: Any, table: str) -> int:
    with conn.cursor() as cur:
        return int(cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def _role_connection(dsn: str) -> Any:
    conn = psycopg.connect(dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    return conn


def _seed_other_tenant(dsn: str, suffix: str) -> tuple[str, str, str]:
    group_id = f"syn-other-group-{suffix}"
    school_id = f"syn-other-school-{suffix}"
    actor_id = f"syn-other-actor-{suffix}"
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
                (group_id, "Synthetic Other Group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
                (school_id, group_id, "Synthetic Other School"),
            )
            cur.execute(
                "INSERT INTO ent_identity (actor_id, group_id, school_id, provider, "
                "subject_id, user_name, display_name, active, mfa_required) "
                "VALUES (%s, %s, %s, 'local-synthetic', %s, %s, %s, true, true)",
                (
                    actor_id,
                    group_id,
                    school_id,
                    f"sub-other-{suffix}",
                    f"other.{suffix}@example.invalid",
                    "Synthetic Other User",
                ),
            )
        conn.commit()
    return group_id, school_id, actor_id


def test_seed_is_deterministic_idempotent_and_reset_preserves_other_tenants(pg_db: Any) -> None:
    plan = seed_plan()
    assert plan["group_id"] == SEED_GROUP_ID
    assert plan == seed_plan()
    for actor in plan["actors"]:
        assert actor["user_name"].endswith("@example.invalid")
    # No real-looking e-mail or secret literal in the seed module.
    seed_source = (Path(__file__).resolve().parents[2] / "app" / "seed.py").read_text(
        encoding="utf-8"
    )
    for match in EMAIL_RE.findall(seed_source):
        assert match.endswith("@example.invalid")
    assert not re.search(r"sk-[A-Za-z0-9]{16,}", seed_source)

    other_group, other_school, other_actor = _seed_other_tenant(
        pg_db.dsn, uuid.uuid4().hex[:6]
    )
    first = seed_database(pg_db.dsn)
    assert first["counts"] == {
        "approvals": 1,
        "groups": 1,
        "identities": 4,
        "jobs": 1,
        "memory_entries": 1,
        "schools": 2,
        "signals": 1,
        "skills": 1,
    }
    with psycopg.connect(pg_db.dsn) as owner:
        before = {
            table: _row_count(owner, table)
            for table in (
                "ent_identity",
                "ent_approval_action",
                "ent_audit_log",
                "ent_worker_job",
                "ent_proactive_signal",
                "ent_memory_entry",
            )
        }
    second = seed_database(pg_db.dsn)
    assert second["counts"] == first["counts"]
    with psycopg.connect(pg_db.dsn) as owner:
        after = {
            table: _row_count(owner, table)
            for table in (
                "ent_identity",
                "ent_approval_action",
                "ent_audit_log",
                "ent_worker_job",
                "ent_proactive_signal",
                "ent_memory_entry",
            )
        }
    assert after == before

    # Seed audit rows form a valid append-only hash chain.
    from app.repositories import AuditRepository

    audit_conn = _role_connection(pg_db.dsn)
    try:
        audit_repo = AuditRepository(
            audit_conn, group_id=SEED_GROUP_ID, school_id="syn-school-alpha"
        )
        assert audit_repo.verify_chain() is True
    finally:
        audit_conn.close()

    # RLS: the app role sees only the tenant selected in transaction context.
    app_conn = _role_connection(pg_db.dsn)
    try:
        with tenant_cursor(app_conn, SEED_GROUP_ID, "syn-school-alpha") as cur:
            visible = cur.execute("SELECT actor_id FROM ent_identity ORDER BY actor_id").fetchall()
            assert [row[0] for row in visible] == [
                "syn-actor-attendance",
                "syn-actor-principal",
                "syn-actor-teacher",
            ]
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO ent_identity (actor_id, group_id, school_id, provider, "
                    "subject_id, user_name, active, mfa_required) "
                    "VALUES ('syn-cross-leak', %s, 'syn-school-beta', 'local-synthetic', "
                    "'sub-cross', 'cross@example.invalid', true, true)",
                    (SEED_GROUP_ID,),
                )
        app_conn.rollback()
        with tenant_cursor(app_conn, other_group, other_school) as cur:
            rows = cur.execute("SELECT actor_id FROM ent_identity").fetchall()
            assert [row[0] for row in rows] == [other_actor]
    finally:
        app_conn.close()

    # Reset removes extra mutable demo rows, keeps append-only audit and other tenants.
    with psycopg.connect(pg_db.dsn) as owner:
        with tenant_cursor(owner, SEED_GROUP_ID, "syn-school-alpha") as cur:
            cur.execute(
                "INSERT INTO ent_approval_action (approval_id, group_id, school_id, "
                "action_type, action_class, autonomy_level, proposer_actor_id, content_hash, "
                "idempotency_key) VALUES ('syn-approval-extra', %s, 'syn-school-alpha', "
                "'SEND_PARENT_NOTIFICATION', 'EXTERNAL_SEND', 'L3', 'syn-actor-principal', %s, "
                "'syn-idem-extra')",
                (SEED_GROUP_ID, "a" * 64),
            )
        owner.commit()
    with psycopg.connect(pg_db.dsn) as owner:
        audit_before_reset = _row_count(owner, "ent_audit_log")
    reset = seed_database(pg_db.dsn, reset=True)
    assert reset["reset"]["ent_approval_action"] == 2
    assert reset["counts"] == first["counts"]
    with psycopg.connect(pg_db.dsn) as owner:
        assert _row_count(owner, "ent_audit_log") == audit_before_reset
        with tenant_cursor(owner, SEED_GROUP_ID, "syn-school-alpha") as cur:
            assert (
                cur.execute(
                    "SELECT count(*) FROM ent_approval_action WHERE approval_id = %s",
                    ("syn-approval-extra",),
                ).fetchone()[0]
                == 0
            )
        with tenant_cursor(owner, other_group, other_school) as cur:
            assert (
                cur.execute(
                    "SELECT count(*) FROM ent_identity WHERE actor_id = %s",
                    (other_actor,),
                ).fetchone()[0]
                == 1
            )


def _launch_seeded(client: TestClient) -> None:
    app = client.app
    raw = app.state.auth.verifier.sign(
        {
            "provider": "host-embed",
            "subject_id": "syn-subject-principal",
            "actor_id": "syn-actor-principal",
            "group_id": SEED_GROUP_ID,
            "school_id": "syn-school-alpha",
            "role_ids": ["principal", "it_admin"],
            "scopes": ["school:syn-school-alpha"],
            "mfa_verified": True,
            "locale": "en",
            "timezone": "Asia/Dubai",
        }
    )
    response = client.post("/api/enterprise/v1/auth/launch", json={"assertion": raw})
    assert response.status_code == 200, response.text


def test_full_stack_api_db_worker_acceptance(pg_db: Any) -> None:
    seed_database(pg_db.dsn, reset=True)
    clock = Clock(SEED_CLOCK)
    app = create_app(
        load_settings(
            {
                "MSOE_APP_ENV": "test",
                "MSOE_AUTH_MODE": "host_launch",
                "MSOE_SESSION_SECRET": SYN_SECRET,
                "MSOE_DATABASE_URL": pg_db.dsn,
                "MSOE_FEATURE_FLAGS": FLAGS,
            }
        ),
        auth_clock=clock,
    )
    client = TestClient(app)

    # Anonymous access is denied across all surface groups.
    protected = (
        "/api/enterprise/v1/today",
        "/api/enterprise/v1/approvals",
        "/api/enterprise/v1/work-queue/tasks",
        "/api/enterprise/v1/threads",
        "/api/enterprise/v1/skills",
        "/api/enterprise/v1/graph/query",
        "/api/enterprise/v1/memory/summary",
        "/api/enterprise/v1/admin/access-matrix",
        "/api/enterprise/v1/group/schools",
        "/api/enterprise/v1/gcc/regions",
        "/api/enterprise/v1/observability/metrics",
    )
    for path in protected:
        response = client.get(path)
        assert response.status_code == 401, path

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["backends"]["database"] == "configured"
    assert client.get("/ready").json()["checks"]["database"] == "configured"

    _launch_seeded(client)
    assert client.get("/api/enterprise/v1/auth/whoami").status_code == 200
    assert client.cookies.get("alan_csrf")

    # Cross-tenant context override is rejected by auth middleware.
    bad_context = client.get(
        "/api/enterprise/v1/today", headers={"X-School-ID": "syn-school-beta"}
    )
    assert bad_context.status_code == 403

    # API + DB: persisted SCIM directory is read, then a new user is written.
    listed = client.get("/api/enterprise/v1/scim/v2/Users")
    assert listed.status_code == 200, listed.text
    assert any(
        row["external_id"] == "syn-ext-principal" for row in listed.json()["Resources"]
    )
    csrf = client.cookies.get("alan_csrf")
    external_id = f"scim-ext-p530-{uuid.uuid4().hex[:6]}"
    created = client.post(
        "/api/enterprise/v1/scim/v2/Users",
        headers={"X-CSRF-Token": csrf},
        json={
            "external_id": external_id,
            "actor_id": f"syn-actor-p530-{external_id[-6:]}",
            "user_name": f"p530.{external_id[-6:]}@example.invalid",
            "role_ids": ["attendance_officer"],
            "scopes": ["school:syn-school-alpha"],
            "active": True,
            "mfa_required": True,
            "provider": "sso-synthetic",
            "subject_id": f"sub-p530-{external_id[-6:]}",
        },
    )
    assert created.status_code == 200, created.text
    with psycopg.connect(pg_db.dsn) as owner:
        with tenant_cursor(owner, SEED_GROUP_ID, "syn-school-alpha") as cur:
            row = cur.execute(
                "SELECT actor_id FROM ent_scim_identity WHERE external_id = %s",
                (external_id,),
            ).fetchone()
            assert row is not None
            # Auth session creation is persisted to the append-only audit table.
            events = cur.execute(
                "SELECT event_type FROM ent_audit_log "
                "WHERE group_id = %s AND school_id = 'syn-school-alpha' "
                "ORDER BY seq DESC LIMIT 5",
                (SEED_GROUP_ID,),
            ).fetchall()
            assert any(item[0] == "auth.session.created" for item in events)

    # Surface reads and honest refusal work through the full app.
    assert client.get("/api/enterprise/v1/today").status_code == 200
    skills = client.get("/api/enterprise/v1/skills")
    assert skills.status_code == 200 and "skills" in skills.json()
    compliance = client.get("/api/enterprise/v1/admin/compliance-pack")
    assert compliance.status_code == 200
    assert "not_certified" in compliance.text
    refusal = client.post(
        "/api/enterprise/v1/policy/lookup",
        headers={"X-CSRF-Token": csrf},
        json={"query": "attendance"},
    )
    assert refusal.status_code == 422
    assert refusal.json()["status"] == "refused"

    # Worker + DB: claim and complete the seeded synthetic job offline.
    processed: list[str] = []
    conn = psycopg.connect(pg_db.dsn)
    try:
        queue = PgJobQueue(conn, clock=clock, lease_seconds=30.0)
        worker = Worker(
            queue,
            worker_id="syn-worker-p530",
            registry={
                "synthetic.demo": lambda job, now: (
                    processed.append(job.job_id) or {"synthetic": True, "ok": True}
                )
            },
            clock=clock,
            offline=True,
        )
        summary = worker.run_once(
            group_id=SEED_GROUP_ID,
            school_id="syn-school-alpha",
            now=SEED_CLOCK,
        )
        assert summary["succeeded"] == 1 and summary["failed"] == 0
        assert processed == ["syn-job-001"]
        assert summary["llm_external"] == "off"
        with tenant_cursor(conn, SEED_GROUP_ID, "syn-school-alpha") as cur:
            status = cur.execute(
                "SELECT status FROM ent_worker_job WHERE job_id = 'syn-job-001'"
            ).fetchone()[0]
            assert status == "SUCCEEDED"
            heartbeat = cur.execute(
                "SELECT processed_count FROM ent_worker_heartbeat WHERE worker_id = 'syn-worker-p530'"
            ).fetchone()
            assert heartbeat is not None and heartbeat[0] >= 1
    finally:
        conn.close()


def test_backup_restore_load_and_security_matrix_gate(pg_db: Any) -> None:
    seed_database(pg_db.dsn, reset=True)
    clock = Clock(SEED_CLOCK)
    actor = ActorContext(
        actor_id="syn-actor-principal",
        actor_type="staff",
        role_ids=("principal", "it_admin"),
        group_id=SEED_GROUP_ID,
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha", "backup"),
        session_id="syn-session-p530",
    )
    key_manager = ByokKeyManager(
        kms=SyntheticKms(root_secret="synthetic-p530-backup-root-secret-32bytes"),
        audit=AuditLog(clock=clock),
        clock=clock,
    )
    target_name = f"p530_{uuid.uuid4().hex[:8]}"
    base_dsn = pg_db.dsn.rsplit("/", 1)[0]
    target_dsn = f"{base_dsn}/{target_name}"
    with psycopg.connect(pg_db.dsn, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{target_name}"')
    try:
        apply_migrations(target_dsn)
        source = psycopg.connect(pg_db.dsn)
        target = psycopg.connect(target_dsn)
        try:
            archive = export_tenant_backup(
                source,
                actor,
                key_manager=key_manager,
                key_ref="backup-p530",
                now=SEED_CLOCK,
                nonce=b"0123456789abcdef",
            )
            restore = restore_tenant_backup(
                target,
                actor,
                archive,
                key_manager=key_manager,
            )
            assert restore["verified"] is True
            with tenant_cursor(target, SEED_GROUP_ID, "syn-school-alpha") as cur:
                assert cur.execute("SELECT count(*) FROM ent_identity").fetchone()[0] == 3
                assert (
                    cur.execute(
                        "SELECT count(*) FROM ent_approval_action WHERE approval_id = %s",
                        ("syn-approval-001",),
                    ).fetchone()[0]
                    == 1
                )
        finally:
            source.close()
            target.close()
    finally:
        with psycopg.connect(pg_db.dsn, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{target_name}" WITH (FORCE)')

    # Deterministic load/scale planning simulation against design targets.
    report = run_load_test(
        DESIGN_TARGETS,
        LoadTestSample(
            simple_latencies_seconds=(2.0, 4.0, 8.0, 11.0, 14.0),
            deep_investigation_latencies_seconds=(40.0, 60.0, 90.0, 110.0, 118.0),
            students=800,
            staff=90,
            documents=40_000,
            events_per_day=20_000,
            worker_events_per_second=5.0,
            failed_requests=1,
            total_requests=10_000,
        ),
    )
    assert report["simulated"] is True and report["passed"] is True, report["blockers"]

    # Script/syntax gate for demo/reset/seed scripts and compose profile.
    repo = Path(__file__).resolve().parents[2]
    for name in ("seed.sh", "reset.sh", "demo.sh"):
        script = repo / "infra" / "scripts" / name
        assert script.is_file()
        assert "set -Eeuo pipefail" in script.read_text(encoding="utf-8")
    assert (repo / "infra" / "compose" / "compose.yaml").is_file()
    assert (repo / "docs" / "operator-runbook.md").is_file()
