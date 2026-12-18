"""Phase 5 P5.2 additive schema and RLS tests (first vertical slice)."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Callable

import psycopg
import pytest
from psycopg import errors as pg_errors

from app import migrate
from app.db import MIGRATIONS_DIR, apply_migrations, tenant_cursor

APP_ROLE = "ent_app_test"

NEW_TABLES = (
    "ent_service_identity",
    "ent_approval_action",
    "ent_approval_decision",
    "ent_approval_token",
    "ent_action_outbox",
    "ent_audit_log",
    "ent_evidence_item",
    "ent_csdm_entity",
    "ent_csdm_bronze_batch",
    "ent_csdm_watermark",
    "ent_data_health",
    "ent_metric_definition",
    "ent_metric_result",
    "ent_skill",
    "ent_skill_eval",
    "ent_skill_telemetry",
    "ent_marketplace_pack",
    "ent_proactive_signal",
    "ent_proactive_case",
    "ent_case_decision",
    "ent_today_brief",
    "ent_proactive_task",
)

GROUP_LEVEL_TABLES = ("ent_marketplace_pack",)


class RowSpec:
    def __init__(self, table: str, sql: str, params: Callable[[str, str, str], tuple[Any, ...]]) -> None:
        self.table = table
        self.sql = sql
        self.params = params


def _now() -> str:
    return "2026-12-18T08:00:00+00:00"


ROW_SPECS: tuple[RowSpec, ...] = (
    RowSpec(
        "ent_service_identity",
        "INSERT INTO ent_service_identity "
        "(service_id, group_id, school_id, owner_actor_id, scopes, expires_at) "
        "VALUES (%s, %s, %s, %s, '[]'::jsonb, now() + interval '1 hour')",
        lambda p, g, s: (f"svc-{p}", g, s, f"owner-{p}"),
    ),
    RowSpec(
        "ent_approval_action",
        "INSERT INTO ent_approval_action "
        "(approval_id, group_id, school_id, action_type, action_class, autonomy_level, "
        "proposer_actor_id, content_hash, idempotency_key) "
        "VALUES (%s, %s, %s, 'SEND_PARENT_NOTIFICATION', 'EXTERNAL_SEND', 'L3', %s, %s, %s)",
        lambda p, g, s: (f"appr-{p}", g, s, f"proposer-{p}", f"hash-{p}", f"idem-{p}"),
    ),
    RowSpec(
        "ent_approval_decision",
        "INSERT INTO ent_approval_decision "
        "(decision_id, group_id, school_id, approval_id, actor_id, decision, content_hash) "
        "VALUES (%s, %s, %s, %s, %s, 'APPROVE', %s)",
        lambda p, g, s: (f"dec-{p}", g, s, f"appr-{p}", f"approver-{p}", f"hash-{p}"),
    ),
    RowSpec(
        "ent_approval_token",
        "INSERT INTO ent_approval_token "
        "(token_hash, group_id, school_id, approval_id, content_hash, idempotency_key, "
        "action_type, issued_at, expires_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'SEND_PARENT_NOTIFICATION', %s, %s)",
        lambda p, g, s: (
            f"tok-{p}",
            g,
            s,
            f"appr-{p}",
            f"hash-{p}",
            f"idem-{p}",
            _now(),
            "2026-12-18T09:00:00+00:00",
        ),
    ),
    RowSpec(
        "ent_action_outbox",
        "INSERT INTO ent_action_outbox "
        "(outbox_id, group_id, school_id, approval_id, action_type, action_class, idempotency_key) "
        "VALUES (%s, %s, %s, %s, 'SEND_PARENT_NOTIFICATION', 'EXTERNAL_SEND', %s)",
        lambda p, g, s: (f"out-{p}", g, s, f"appr-{p}", f"idem-{p}"),
    ),
    RowSpec(
        "ent_audit_log",
        "INSERT INTO ent_audit_log "
        "(event_id, group_id, school_id, actor_id, event_type, subject_id, payload_json, "
        "prev_hash, record_hash) VALUES (%s, %s, %s, %s, 'EVENT_APPROVAL', %s, '{}'::jsonb, %s, %s)",
        lambda p, g, s: (f"audit-{p}", g, s, f"actor-{p}", f"appr-{p}", f"prev-{p}", f"rec-{p}"),
    ),
    RowSpec(
        "ent_evidence_item",
        "INSERT INTO ent_evidence_item "
        "(evidence_id, group_id, school_id, metric_id, metric_version, query_id, "
        "source_system, source_scope, as_of, calculation, value) "
        "VALUES (%s, %s, %s, 'attendance_rate', '1.0', %s, 'synthetic_sis', 'section', %s, "
        "'{\"numerator\": 90, \"denominator\": 100}'::jsonb, '0.90'::jsonb)",
        lambda p, g, s: (f"ev-{p}", g, s, f"q-{p}", _now()),
    ),
    RowSpec(
        "ent_csdm_entity",
        "INSERT INTO ent_csdm_entity "
        "(entity_id, group_id, school_id, entity_type, source_system, source_id, data_class, payload, content_hash) "
        "VALUES (%s, %s, %s, 'Student', 'synthetic_sis', %s, 'D3', '{\"synthetic\": true}'::jsonb, %s)",
        lambda p, g, s: (f"ent-{p}", g, s, f"src-{p}", f"hash-{p}"),
    ),
    RowSpec(
        "ent_csdm_bronze_batch",
        "INSERT INTO ent_csdm_bronze_batch "
        "(batch_id, group_id, school_id, source_system, entity_type, watermark, content_hash) "
        "VALUES (%s, %s, %s, 'synthetic_sis', 'Student', %s, %s)",
        lambda p, g, s: (f"batch-{p}", g, s, f"wm-{p}", f"hash-{p}"),
    ),
    RowSpec(
        "ent_csdm_watermark",
        "INSERT INTO ent_csdm_watermark "
        "(group_id, school_id, source_system, entity_type, watermark) "
        "VALUES (%s, %s, 'synthetic_sis', 'Student', %s)",
        lambda p, g, s: (g, s, f"wm-{p}"),
    ),
    RowSpec(
        "ent_data_health",
        "INSERT INTO ent_data_health "
        "(health_id, group_id, school_id, dataset, score, grade, reasons, remediation) "
        "VALUES (%s, %s, %s, 'attendance', 92.5, 'A', '[]'::jsonb, '[]'::jsonb)",
        lambda p, g, s: (f"health-{p}", g, s),
    ),
    RowSpec(
        "ent_metric_definition",
        "INSERT INTO ent_metric_definition "
        "(group_id, school_id, metric_id, version, title, definition, unit, aggregation, required_entities, definition_hash) "
        "VALUES (%s, %s, 'attendance_rate', '1.0', 'Attendance rate', 'present / expected', 'ratio', "
        "'weighted_mean', '[\"AttendanceSession\"]'::jsonb, %s)",
        lambda p, g, s: (g, s, f"hash-{p}"),
    ),
    RowSpec(
        "ent_metric_result",
        "INSERT INTO ent_metric_result "
        "(result_id, group_id, school_id, metric_id, metric_version, value, unit, calculation) "
        "VALUES (%s, %s, %s, 'attendance_rate', '1.0', '0.90'::jsonb, 'ratio', '{}'::jsonb)",
        lambda p, g, s: (f"res-{p}", g, s),
    ),
    RowSpec(
        "ent_skill",
        "INSERT INTO ent_skill "
        "(group_id, school_id, skill_id, version, name, description, owner_actor_id, status) "
        "VALUES (%s, %s, %s, '1.0.0', 'Attendance brief', 'Synthetic skill', %s, 'draft')",
        lambda p, g, s: (g, s, f"skill-{p}", f"owner-{p}"),
    ),
    RowSpec(
        "ent_skill_eval",
        "INSERT INTO ent_skill_eval "
        "(eval_id, group_id, school_id, skill_id, version, status, results) "
        "VALUES (%s, %s, %s, %s, '1.0.0', 'passed', '{\"cases\": 3}'::jsonb)",
        lambda p, g, s: (f"eval-{p}", g, s, f"skill-{p}"),
    ),
    RowSpec(
        "ent_skill_telemetry",
        "INSERT INTO ent_skill_telemetry "
        "(group_id, school_id, skill_id, version, event_type) "
        "VALUES (%s, %s, %s, '1.0.0', 'draft_viewed')",
        lambda p, g, s: (g, s, f"skill-{p}"),
    ),
    RowSpec(
        "ent_marketplace_pack",
        "INSERT INTO ent_marketplace_pack "
        "(group_id, pack_id, version, school_id, title, scope, digest) "
        "VALUES (%s, %s, '1.0.0', %s, 'Synthetic pack', 'school', %s)",
        lambda p, g, s: (g, f"pack-{p}", s, f"digest-{p}"),
    ),
    RowSpec(
        "ent_proactive_signal",
        "INSERT INTO ent_proactive_signal "
        "(signal_id, group_id, school_id, sentinel_id, title, summary, source_type, source_id, priority_score, dedupe_key) "
        "VALUES (%s, %s, %s, 'attendance', 'Day 3 follow-up', 'Synthetic signal', 'attendance', %s, 0.8, %s)",
        lambda p, g, s: (f"sig-{p}", g, s, f"src-{p}", f"dedupe-{p}"),
    ),
    RowSpec(
        "ent_proactive_case",
        "INSERT INTO ent_proactive_case "
        "(case_id, group_id, school_id, signal_id, title) "
        "VALUES (%s, %s, %s, %s, 'Follow-up case')",
        lambda p, g, s: (f"case-{p}", g, s, f"sig-{p}"),
    ),
    RowSpec(
        "ent_case_decision",
        "INSERT INTO ent_case_decision "
        "(group_id, school_id, case_id, actor_id, state, detail) "
        "VALUES (%s, %s, %s, %s, 'OPEN', '{}'::jsonb)",
        lambda p, g, s: (g, s, f"case-{p}", f"actor-{p}"),
    ),
    RowSpec(
        "ent_today_brief",
        "INSERT INTO ent_today_brief "
        "(brief_id, group_id, school_id, actor_id, brief_date, payload) "
        "VALUES (%s, %s, %s, %s, '2026-12-18', '{\"cards\": []}'::jsonb)",
        lambda p, g, s: (f"brief-{p}", g, s, f"actor-{p}"),
    ),
    RowSpec(
        "ent_proactive_task",
        "INSERT INTO ent_proactive_task "
        "(task_id, group_id, school_id, title, owner_role, source_type, source_id) "
        "VALUES (%s, %s, %s, 'Call family', 'attendance_officer', 'signal', %s)",
        lambda p, g, s: (f"task-{p}", g, s, f"sig-{p}"),
    ),
)


def _role_connection(dsn: str) -> psycopg.Connection[Any]:
    conn = psycopg.connect(dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    return conn


def _new_tenant_ids(prefix: str) -> tuple[str, str]:
    return (
        f"grp-{prefix}-{uuid.uuid4().hex[:8]}",
        f"sch-{prefix}-{uuid.uuid4().hex[:8]}",
    )


def _insert_tenant(
    cur: psycopg.Cursor[Any],
    group_id: str,
    school_id: str,
    label: str,
) -> None:
    cur.execute(
        "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
        (group_id, f"Synthetic group {label}"),
    )
    cur.execute(
        "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
        (school_id, group_id, f"Synthetic school {label}"),
    )


def _make_school(cur: psycopg.Cursor[Any], group_id: str, prefix: str) -> str:
    school_id = f"sch-{prefix}-{uuid.uuid4().hex[:8]}"
    cur.execute(
        "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
        (school_id, group_id, f"Synthetic school {prefix}"),
    )
    return school_id


def test_migrations_are_additive_and_idempotent(pg_db: Any) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        text = path.read_text(encoding="utf-8").upper()
        for forbidden in ("DROP TABLE", "DROP COLUMN", "DROP SCHEMA", "TRUNCATE", "DELETE FROM"):
            assert forbidden not in text, f"{path.name} contains forbidden {forbidden}"

    applied_first = apply_migrations(pg_db.dsn)
    applied_second = apply_migrations(pg_db.dsn)
    assert applied_first == applied_second
    assert "0001_ent_identity_tenancy.sql" in applied_first
    assert "0002_ent_phase5_slice.sql" in applied_first

    with psycopg.connect(pg_db.dsn) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
        tables = {row[0] for row in rows}
        assert set(NEW_TABLES).issubset(tables)
        for table in NEW_TABLES:
            columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s",
                    (table,),
                ).fetchall()
            }
            assert {"group_id", "school_id"}.issubset(columns), table
            rls_enabled = conn.execute(
                "SELECT relrowsecurity FROM pg_class WHERE relname = %s",
                (table,),
            ).fetchone()
            assert rls_enabled is not None and rls_enabled[0] is True, table
            policies = conn.execute(
                "SELECT policyname FROM pg_policies WHERE schemaname = 'public' AND tablename = %s",
                (table,),
            ).fetchall()
            assert policies, f"{table} has no RLS policy"


def test_new_tables_deny_cross_tenant_reads_and_writes(pg_db: Any) -> None:
    conn = _role_connection(pg_db.dsn)
    try:
        group_a, school_a = _new_tenant_ids("a")
        with tenant_cursor(conn, group_a, school_a) as cur:
            _insert_tenant(cur, group_a, school_a, "a")
            prefix_a = uuid.uuid4().hex[:10]
            for spec in ROW_SPECS:
                cur.execute(spec.sql, spec.params(prefix_a, group_a, school_a))

        group_b, school_b = _new_tenant_ids("b")
        with tenant_cursor(conn, group_b, school_b) as cur:
            _insert_tenant(cur, group_b, school_b, "b")

        with tenant_cursor(conn, group_a, school_a) as cur:
            for table in NEW_TABLES:
                count = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                assert count == 1, table

        with tenant_cursor(conn, group_b, school_b) as cur:
            for table in NEW_TABLES:
                count = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                assert count == 0, f"{table} leaked tenant A row to tenant B"

        for spec in ROW_SPECS:
            with pytest.raises((pg_errors.InsufficientPrivilege)):
                with tenant_cursor(conn, group_b, school_b) as cur:
                    cur.execute(spec.sql, spec.params(prefix_a, group_a, school_a))
    finally:
        conn.close()


def test_group_level_rows_require_same_group_and_visible_to_sibling_school(pg_db: Any) -> None:
    conn = _role_connection(pg_db.dsn)
    try:
        group_a, school_a1 = _new_tenant_ids("gla")
        with tenant_cursor(conn, group_a, school_a1) as cur:
            _insert_tenant(cur, group_a, school_a1, "gla")
            school_a2 = _make_school(cur, group_a, "gla2")

        pack_id = f"grouppack-{uuid.uuid4().hex[:8]}"
        with tenant_cursor(conn, group_a, school_a1) as cur:
            cur.execute(
                "INSERT INTO ent_marketplace_pack "
                "(group_id, pack_id, version, school_id, title, scope, digest) "
                "VALUES (%s, %s, '1.0.0', NULL, 'Group pack', 'group', %s)",
                (group_a, pack_id, f"digest-{pack_id}"),
            )

        with tenant_cursor(conn, group_a, school_a2) as cur:
            count = cur.execute(
                "SELECT count(*) FROM ent_marketplace_pack WHERE pack_id = %s",
                (pack_id,),
            ).fetchone()[0]
            assert count == 1

        group_b, school_b = _new_tenant_ids("glb")
        with tenant_cursor(conn, group_b, school_b) as cur:
            _insert_tenant(cur, group_b, school_b, "glb")

        with tenant_cursor(conn, group_b, school_b) as cur:
            count = cur.execute(
                "SELECT count(*) FROM ent_marketplace_pack WHERE pack_id = %s",
                (pack_id,),
            ).fetchone()[0]
            assert count == 0
        with pytest.raises((pg_errors.InsufficientPrivilege)):
            with tenant_cursor(conn, group_b, school_b) as cur:
                cur.execute(
                    "INSERT INTO ent_marketplace_pack "
                    "(group_id, pack_id, version, school_id, title, scope, digest) "
                    "VALUES (%s, %s, '1.0.0', NULL, 'Cross tenant', 'group', %s)",
                    (group_a, f"bad-{pack_id}", "digest-bad"),
                )
    finally:
        conn.close()


def test_migrate_cli_is_idempotent_and_never_prints_dsn(
    pg_db: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MSOE_APP_ENV", "test")
    monkeypatch.setenv("MSOE_DATABASE_URL", pg_db.dsn)
    assert migrate.main() == 0
    output = capsys.readouterr().out
    assert "0001_ent_identity_tenancy.sql" in output
    assert "0002_ent_phase5_slice.sql" in output
    assert pg_db.dsn not in output
    assert "postgresql://" not in output


def test_audit_log_is_append_only_at_database_layer(pg_db: Any) -> None:
    conn = _role_connection(pg_db.dsn)
    try:
        group_a, school_a = _new_tenant_ids("audit")
        with tenant_cursor(conn, group_a, school_a) as cur:
            _insert_tenant(cur, group_a, school_a, "audit")
        event_id = f"audit-append-{uuid.uuid4().hex[:8]}"
        with tenant_cursor(conn, group_a, school_a) as cur:
            cur.execute(
                "INSERT INTO ent_audit_log "
                "(event_id, group_id, school_id, actor_id, event_type, subject_id, payload_json, prev_hash, record_hash) "
                "VALUES (%s, %s, %s, 'actor-1', 'EVENT_APPROVAL', 'subject-1', '{}'::jsonb, 'prev', 'rec')",
                (event_id, group_a, school_a),
            )
        with pytest.raises(pg_errors.RaiseException, match="append-only"):
            with tenant_cursor(conn, group_a, school_a) as cur:
                cur.execute(
                    "UPDATE ent_audit_log SET payload_json = '{\"tampered\": true}'::jsonb WHERE event_id = %s",
                    (event_id,),
                )
        with pytest.raises(pg_errors.RaiseException, match="append-only"):
            with tenant_cursor(conn, group_a, school_a) as cur:
                cur.execute("DELETE FROM ent_audit_log WHERE event_id = %s", (event_id,))
        with tenant_cursor(conn, group_a, school_a) as cur:
            row = cur.execute(
                "SELECT payload_json FROM ent_audit_log WHERE event_id = %s", (event_id,)
            ).fetchone()
            assert row is not None and row[0] == {}
    finally:
        conn.close()
