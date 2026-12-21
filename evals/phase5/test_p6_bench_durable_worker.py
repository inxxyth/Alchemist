"""Bench durable worker: scheduler slots -> queue -> sentinel/sweep handlers.

Uses the ephemeral Postgres fixture and the deterministic workspace dataset.
Each tick builds a fresh handler/pipeline (simulating a worker restart) so the
second and third ticks prove durable dedupe rather than in-memory state.
"""
from __future__ import annotations

from typing import Any

import psycopg

from app.db import tenant_cursor
from bench.durable_worker import DurableWorkerRuntime
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF

GROUP_ID = "syn-group-001"
ALPHA_ID = "syn-school-alpha"


def _seed_tenant(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s) "
                "ON CONFLICT (group_id) DO NOTHING",
                (GROUP_ID, "Synthetic bench worker group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s) "
                "ON CONFLICT (school_id) DO NOTHING",
                (ALPHA_ID, GROUP_ID, "Synthetic bench worker alpha"),
            )


def _count(dsn: str, table: str) -> int:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            row = cur.execute(
                f"SELECT count(*) FROM {table} WHERE group_id = %s AND school_id = %s",
                (GROUP_ID, ALPHA_ID),
            ).fetchone()
            return int(row[0])


def _counts(dsn: str) -> dict[str, int]:
    return {
        table: _count(dsn, table)
        for table in (
            "ent_proactive_signal",
            "ent_proactive_case",
            "ent_proactive_task",
            "ent_today_brief",
            "ent_scheduler_run",
            "ent_approval_action",
            "ent_action_outbox",
        )
    }


def test_bench_durable_worker_schedules_persists_and_dedupes(pg_db: Any) -> None:
    _seed_tenant(pg_db.dsn)
    clock = Clock(AS_OF)
    runtime = DurableWorkerRuntime(dsn=pg_db.dsn, clock=clock)
    baseline = _counts(pg_db.dsn)

    first = runtime.tick()
    assert first["scheduled"]["status"] == "ok"
    assert first["scheduled"]["enqueued"] == 3
    assert first["worker"]["status"] == "ok"
    assert first["worker"]["processed"] == 3, first["worker"]
    assert first["worker"]["succeeded"] == 3, first["worker"]
    assert first["worker"]["failed"] == 0, first["worker"]

    after_first = _counts(pg_db.dsn)
    assert after_first["ent_proactive_signal"] > baseline["ent_proactive_signal"]
    assert after_first["ent_proactive_case"] > baseline["ent_proactive_case"]
    assert (
        after_first["ent_proactive_task"] - baseline["ent_proactive_task"]
        == after_first["ent_proactive_case"] - baseline["ent_proactive_case"]
    )
    assert after_first["ent_today_brief"] > baseline["ent_today_brief"]
    assert after_first["ent_scheduler_run"] == baseline["ent_scheduler_run"] + 3
    # Background handlers never stage approvals or outbox actions.
    assert after_first["ent_approval_action"] == baseline["ent_approval_action"]
    assert after_first["ent_action_outbox"] == baseline["ent_action_outbox"]

    # Same clock: scheduler slot and sentinel dedupe both block duplicates.
    second = runtime.tick()
    assert second["scheduled"]["due"] == 0
    assert second["scheduled"]["enqueued"] == 0
    assert second["worker"]["processed"] == 0
    assert _counts(pg_db.dsn) == after_first

    # Next slot: new jobs run, but restored dedupe suppresses duplicate signals.
    clock.advance(seconds=301)
    third = runtime.tick()
    assert third["scheduled"]["enqueued"] == 2
    assert third["worker"]["processed"] == 2, third["worker"]
    after_third = _counts(pg_db.dsn)
    for table in (
        "ent_proactive_signal",
        "ent_proactive_case",
        "ent_proactive_task",
        "ent_today_brief",
    ):
        assert after_third[table] == after_first[table], table
    assert after_third["ent_scheduler_run"] == after_first["ent_scheduler_run"] + 2

    summary = runtime.summary()
    assert summary["running"] is False
    assert summary["ticks"] == 3
    assert summary["errors"] == 0
    assert summary["job_types"] == ["sentinel.run", "case.sla_sweep", "learning.reflect"]
