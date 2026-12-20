"""Durable proactive worker: sentinel.run and case.sla_sweep end-to-end.

Uses the ephemeral Postgres fixture and the synthetic dataset only. The worker
runs one bounded cycle per job; no network call, approval or outbound send is
made by these handlers.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from app.db import tenant_cursor
from app.proactive_jobs import build_proactive_registry
from app.queue import PgJobQueue
from app.worker import main as worker_main
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF, generate

GROUP_ID = "syn-group-001"
ALPHA_ID = "syn-school-alpha"


def _seed_tenant(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s) "
                "ON CONFLICT (group_id) DO NOTHING",
                (GROUP_ID, "Synthetic worker group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s) "
                "ON CONFLICT (school_id) DO NOTHING",
                (ALPHA_ID, GROUP_ID, "Synthetic worker alpha"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s) "
                "ON CONFLICT (school_id) DO NOTHING",
                ("syn-school-beta", GROUP_ID, "Synthetic worker beta"),
            )


def _count(dsn: str, table: str) -> int:
    return _count_school(dsn, table, ALPHA_ID)


def _count_school(dsn: str, table: str, school_id: str) -> int:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, school_id) as cur:
            row = cur.execute(
                f"SELECT count(*) FROM {table} WHERE group_id = %s AND school_id = %s",
                (GROUP_ID, school_id),
            ).fetchone()
            return int(row[0])


def _case_ids(dsn: str) -> list[str]:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            return [
                str(row[0])
                for row in cur.execute(
                    "SELECT case_id FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s ORDER BY case_id",
                    (GROUP_ID, ALPHA_ID),
                ).fetchall()
            ]


def test_worker_runs_sentinels_dedupes_and_sweeps_overdue_cases(
    pg_db: Any, capsys: Any
) -> None:
    _seed_tenant(pg_db.dsn)
    clock = Clock(AS_OF)
    conn = psycopg.connect(pg_db.dsn)
    try:
        queue = PgJobQueue(conn, clock=clock)
        dataset = generate(as_of=AS_OF)
        approvals_before = _count(pg_db.dsn, "ent_approval_action")
        outbox_before = _count(pg_db.dsn, "ent_action_outbox")
        beta_before = {
            table: _count_school(pg_db.dsn, table, "syn-school-beta")
            for table in (
                "ent_proactive_signal",
                "ent_proactive_case",
                "ent_proactive_task",
                "ent_today_brief",
            )
        }
        registry = build_proactive_registry(
            dsn=pg_db.dsn,
            dataset_provider=lambda job: dataset,
            clock=clock,
        )

        def run_job(job_type: str, key: str) -> dict[str, Any]:
            queue.enqueue(
                group_id=GROUP_ID,
                school_id=ALPHA_ID,
                job_type=job_type,
                idempotency_key=key,
            )
            exit_code = worker_main(
                [
                    "--once",
                    "--offline",
                    "--group-id",
                    GROUP_ID,
                    "--school-id",
                    ALPHA_ID,
                    "--worker-id",
                    f"worker-{job_type.replace('.', '-')}-{uuid.uuid4().hex[:6]}",
                ],
                conn=conn,
                registry=registry,
                clock=clock,
            )
            assert exit_code == 0
            import json

            output = json.loads(capsys.readouterr().out.strip())
            assert output["status"] == "ok"
            assert output["processed"] == 1, output
            return output

        first = run_job("sentinel.run", f"sentinel-1-{uuid.uuid4().hex[:8]}")
        assert first["failed"] == 0
        signals = _count(pg_db.dsn, "ent_proactive_signal")
        cases = _count(pg_db.dsn, "ent_proactive_case")
        tasks = _count(pg_db.dsn, "ent_proactive_task")
        assert signals > 0
        assert cases > 0
        assert tasks == cases
        case_ids = _case_ids(pg_db.dsn)
        assert len(case_ids) == cases

        # A second run restores dedupe/case counters: no duplicate artifacts.
        second = run_job("sentinel.run", f"sentinel-2-{uuid.uuid4().hex[:8]}")
        assert second["failed"] == 0
        assert _count(pg_db.dsn, "ent_proactive_signal") == signals
        assert _count(pg_db.dsn, "ent_proactive_case") == cases
        assert _count(pg_db.dsn, "ent_proactive_task") == tasks
        assert _case_ids(pg_db.dsn) == case_ids

        # Make one case overdue, then let the durable sweep escalate it.
        overdue_id = case_ids[0]
        with psycopg.connect(pg_db.dsn) as admin:
            with tenant_cursor(admin, GROUP_ID, ALPHA_ID) as cur:
                cur.execute(
                    "UPDATE ent_proactive_case SET sla_due_at = %s "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s",
                    (AS_OF - timedelta(hours=1), GROUP_ID, ALPHA_ID, overdue_id),
                )
        sweep = run_job("case.sla_sweep", f"sweep-1-{uuid.uuid4().hex[:8]}")
        assert sweep["failed"] == 0
        with psycopg.connect(pg_db.dsn) as admin:
            with tenant_cursor(admin, GROUP_ID, ALPHA_ID) as cur:
                row = cur.execute(
                    "SELECT owner_role, escalation_level FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s",
                    (GROUP_ID, ALPHA_ID, overdue_id),
                ).fetchone()
        assert row is not None
        assert row[0] == "principal"
        assert int(row[1]) == 1

        # The sweep is idempotent for the same overdue case at this clock.
        run_job("case.sla_sweep", f"sweep-2-{uuid.uuid4().hex[:8]}")
        with psycopg.connect(pg_db.dsn) as admin:
            with tenant_cursor(admin, GROUP_ID, ALPHA_ID) as cur:
                row = cur.execute(
                    "SELECT escalation_level FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s",
                    (GROUP_ID, ALPHA_ID, overdue_id),
                ).fetchone()
        assert int(row[0]) == 1

        # Background handlers never stage approvals, outbox actions or leak
        # into another school in the same group.
        assert _count(pg_db.dsn, "ent_approval_action") == approvals_before
        assert _count(pg_db.dsn, "ent_action_outbox") == outbox_before
        for table, before in beta_before.items():
            assert _count_school(pg_db.dsn, table, "syn-school-beta") == before
    finally:
        conn.close()


def test_worker_cli_registers_case_sweep_without_dataset_provider(
    pg_db: Any, capsys: Any
) -> None:
    _seed_tenant(pg_db.dsn)
    clock = Clock(AS_OF)
    conn = psycopg.connect(pg_db.dsn)
    try:
        queue = PgJobQueue(conn, clock=clock)
        queue.enqueue(
            group_id=GROUP_ID,
            school_id=ALPHA_ID,
            job_type="case.sla_sweep",
            idempotency_key=f"sweep-cli-{uuid.uuid4().hex[:8]}",
        )
        exit_code = worker_main(
            [
                "--once",
                "--offline",
                "--group-id",
                GROUP_ID,
                "--school-id",
                ALPHA_ID,
            ],
            conn=conn,
            clock=clock,
            dsn=pg_db.dsn,
        )
        assert exit_code == 0
        import json

        output = json.loads(capsys.readouterr().out.strip())
        assert output["processed"] == 1, output
        assert output["failed"] == 0
    finally:
        conn.close()
