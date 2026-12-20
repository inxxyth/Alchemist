"""Durable proactive state: signals, cases, tasks and Today survive a restart.

Uses the ephemeral Postgres fixture and synthetic tenants only. A fresh
``FastAPI`` app and ``ProactiveRuntime`` simulate a process restart; no network,
no real PII and no outbound send occurs.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.settings import ENTERPRISE_TODAY_V1
from alan_platform.tenancy import ActorContext
from app.api import create_app
from app.config import load_settings
from app.db import tenant_cursor
from app.durable_proactive import PgProactiveStore
from app.errors import ApiError, error_payload
from app.proactive_runtime import ProactiveRuntime
from app.repositories import RepositoryError
from app.routes_gate import build_gate_router
from app.routes_knowledge import build_knowledge_router
from domain_engines.proactive.engine import (
    ProactiveError,
    SchoolCalendarConfig,
    SentinelSignal,
)
from domain_engines.proactive.extended_sentinels import ProactivePipeline
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF, generate
from gate.audit import AuditLog

REQUEST_ID = "req_p6_proactive_durable"
GROUP_ID = "syn-group-001"
ALPHA_ID = "syn-school-alpha"
BETA_ID = "syn-school-beta"


class _ActorMiddleware:
    def __init__(self, app: Any, *, actor: ActorContext) -> None:
        self.app = app
        self.actor = actor

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            state = dict(scope.get("state") or {})
            state["request_id"] = REQUEST_ID
            state["auth_actor"] = self.actor
            scope = dict(scope)
            scope["state"] = state
        await self.app(scope, receive, send)


def _reset_tenant_rows(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s) "
                "ON CONFLICT (group_id) DO NOTHING",
                (GROUP_ID, "Synthetic durable proactive group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s) "
                "ON CONFLICT (school_id) DO NOTHING",
                (ALPHA_ID, GROUP_ID, "Synthetic durable proactive alpha"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s) "
                "ON CONFLICT (school_id) DO NOTHING",
                (BETA_ID, GROUP_ID, "Synthetic durable proactive beta"),
            )
            for school_id in (ALPHA_ID, BETA_ID):
                cur.execute(
                    "DELETE FROM ent_case_decision WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                )
                cur.execute(
                    "DELETE FROM ent_proactive_case WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                )
                cur.execute(
                    "DELETE FROM ent_proactive_task WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                )
                cur.execute(
                    "DELETE FROM ent_today_brief WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                )
                cur.execute(
                    "DELETE FROM ent_proactive_signal WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                )


def _counts(dsn: str, school_id: str) -> dict[str, int]:
    tables = {
        "signals": "ent_proactive_signal",
        "cases": "ent_proactive_case",
        "tasks": "ent_proactive_task",
        "briefs": "ent_today_brief",
    }
    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, school_id) as cur:
            for label, table in tables.items():
                row = cur.execute(
                    f"SELECT count(*) FROM {table} WHERE group_id = %s AND school_id = %s",
                    (GROUP_ID, school_id),
                ).fetchone()
                counts[label] = int(row[0])
    return counts


def _client_for(
    clock: Clock,
    actor: ActorContext,
    dsn: str,
    dataset: Any,
) -> tuple[TestClient, Any]:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_LLM_EXTERNAL": "off",
            "MSOE_DATABASE_URL": dsn,
            "MSOE_FEATURE_FLAGS": ENTERPRISE_TODAY_V1,
        }
    )
    gate_router = build_gate_router(settings, clock=clock)
    knowledge_router = build_knowledge_router(settings, clock=clock)
    gate_state = gate_router.gate_state
    app = FastAPI()
    app.state.workspace_dataset = dataset
    app.state.gate_state = gate_state
    app.state.proactive_runtime = ProactiveRuntime(
        audit=gate_state.audit,
        approvals=gate_state.approvals,
        dispatcher=gate_state.outbox,
        clock=clock,
        store=PgProactiveStore(dsn, clock=clock),
    )

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(gate_router)
    app.include_router(knowledge_router)
    app.add_middleware(_ActorMiddleware, actor=actor)
    return TestClient(app), app


def _signal_ids(body: dict[str, Any]) -> list[str]:
    return sorted(str(signal["signal_id"]) for signal in body["signals"])


def _case_ids(body: dict[str, Any]) -> list[str]:
    return sorted(str(case["case_id"]) for case in body["cases"])


def _card_ids(body: dict[str, Any]) -> list[str]:
    return sorted(str(card["card_id"]) for card in body["cards"])


def test_proactive_run_survives_restart_without_duplicating_cases_or_cards(
    pg_db: Any,
) -> None:
    _reset_tenant_rows(pg_db.dsn)
    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    dataset = generate(as_of=AS_OF)
    client, app = _client_for(clock, actor, pg_db.dsn, dataset)
    pending_before = {
        approval.id for approval in app.state.gate_state.approvals.list_pending(actor)
    }
    outbox_before = app.state.gate_state.outbox.records(actor)

    run = client.post("/api/enterprise/v1/proactive/run")
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["signal_count"] > 0, body
    assert body["case_count"] > 0, body
    signal_ids = _signal_ids(body)
    case_ids = _case_ids(body)
    today = client.get("/api/enterprise/v1/today")
    assert today.status_code == 200, today.text
    card_ids = _card_ids(today.json())
    proactive_meta = today.json()["proactive"]
    assert card_ids
    assert proactive_meta["signals"] >= len(signal_ids)
    assert proactive_meta["cases"] == len(case_ids)
    before = _counts(pg_db.dsn, ALPHA_ID)
    assert before["signals"] > 0
    assert before["cases"] == len(case_ids)
    assert before["tasks"] == len(case_ids)
    assert before["briefs"] == 1
    # Sentinels alone never stage an approval or outbox action. The shared
    # session DB may already hold seeded rows, so assert no new rows appeared.
    pending_after = {
        approval.id for approval in app.state.gate_state.approvals.list_pending(actor)
    }
    assert pending_after == pending_before
    assert app.state.gate_state.outbox.records(actor) == outbox_before

    # Simulated process restart: new app, router, runtime and store.
    restarted, _ = _client_for(clock, actor, pg_db.dsn, generate(as_of=AS_OF))
    signals_after = restarted.get("/api/enterprise/v1/proactive/signals")
    assert signals_after.status_code == 200, signals_after.text
    assert _signal_ids(signals_after.json()) == signal_ids

    cases_after = restarted.get("/api/enterprise/v1/proactive/cases")
    assert cases_after.status_code == 200, cases_after.text
    assert _case_ids(cases_after.json()) == case_ids

    today_after = restarted.get("/api/enterprise/v1/today")
    assert today_after.status_code == 200, today_after.text
    today_payload = today_after.json()
    assert _card_ids(today_payload) == card_ids
    assert today_payload["proactive"] == proactive_meta

    # A duplicate sentinel run dedupes against persisted state.
    duplicate = restarted.post("/api/enterprise/v1/proactive/run")
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["signal_count"] == 0
    assert duplicate.json()["case_count"] == 0
    assert _counts(pg_db.dsn, ALPHA_ID) == before

    stable = restarted.get("/api/enterprise/v1/today")
    assert stable.status_code == 200
    assert _card_ids(stable.json()) == card_ids

    # The other school sees none of this tenant's proactive state.
    beta = make_actor(school_key="beta", roles=("principal",))
    beta_client, _ = _client_for(clock, beta, pg_db.dsn, generate(as_of=AS_OF))
    beta_signals = beta_client.get("/api/enterprise/v1/proactive/signals")
    assert beta_signals.status_code == 200
    assert beta_signals.json()["signals"] == []
    beta_cases = beta_client.get("/api/enterprise/v1/proactive/cases")
    assert beta_cases.status_code == 200
    assert beta_cases.json()["cases"] == []


def test_case_decision_persists_across_restart_and_next_step_still_allowed(
    pg_db: Any,
) -> None:
    _reset_tenant_rows(pg_db.dsn)
    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    dataset = generate(as_of=AS_OF)
    client, app = _client_for(clock, actor, pg_db.dsn, dataset)
    run = client.post("/api/enterprise/v1/proactive/run")
    assert run.status_code == 200, run.text
    case = run.json()["cases"][0]
    case_id = str(case["case_id"])
    assert case["state"] == "SIGNAL"

    decided = client.post(
        f"/api/enterprise/v1/proactive/cases/{case_id}/decisions",
        json={"to_state": "investigate", "detail": "Synthetic review started."},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["case"]["state"] == "INVESTIGATE"

    # Same-process read models refresh immediately after the decision.
    cached = app.state.proactive_runtime.latest(dataset, actor)
    assert cached is not None
    cached_case = next(item for item in cached.cases if item.case_id == case_id)
    assert cached_case.state.value == "INVESTIGATE"

    restarted, _ = _client_for(clock, actor, pg_db.dsn, generate(as_of=AS_OF))
    cases = restarted.get("/api/enterprise/v1/proactive/cases")
    assert cases.status_code == 200, cases.text
    loaded = next(
        item for item in cases.json()["cases"] if item["case_id"] == case_id
    )
    assert loaded["state"] == "INVESTIGATE"
    assert [d["state"] for d in loaded["decisions"]] == ["INVESTIGATE"]

    # The next legal step uses the restored case, not a duplicate identifier.
    next_step = restarted.post(
        f"/api/enterprise/v1/proactive/cases/{case_id}/decisions",
        json={"to_state": "recommend", "detail": "Synthetic recommendation."},
    )
    assert next_step.status_code == 200, next_step.text
    assert next_step.json()["case"]["state"] == "RECOMMEND"
    after = _counts(pg_db.dsn, ALPHA_ID)
    assert after["cases"] == len(run.json()["cases"])

    duplicate = restarted.post("/api/enterprise/v1/proactive/run")
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["signal_count"] == 0
    assert _counts(pg_db.dsn, ALPHA_ID) == after


def test_restore_signals_restores_daily_noise_counters_and_tenant_guards() -> None:
    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    calendar = SchoolCalendarConfig(
        group_id=actor.group_id,
        school_id=actor.school_id,
        timezone="Asia/Dubai",
    )
    dataset = generate(as_of=AS_OF)
    audit = AuditLog(clock=clock)
    local_date = calendar.local_date(AS_OF).isoformat()
    signals = [
        SentinelSignal(
            signal_id=f"sig_restore_{index}",
            sentinel_id="attendance",
            group_id=actor.group_id,
            school_id=actor.school_id,
            role_ids=("principal",),
            title="Synthetic restore signal",
            summary="Synthetic signal for restore counters.",
            why_seeing_this="Synthetic restore test.",
            source_type="attendance",
            source_id=f"src_{index}",
            impact=0.5,
            urgency=0.5,
            role_relevance=0.5,
            confidence=0.5,
            actionability=0.5,
            effort=0.5,
            noise_risk=0.5,
            created_at=AS_OF.isoformat(),
        )
        for index in range(2)
    ]
    entries = [
        (f"attendance:attendance:src_{index}", signal)
        for index, signal in enumerate(signals)
    ]
    restored = ProactivePipeline(
        dataset=dataset, calendar=calendar, audit=audit, clock=clock
    )
    restored.restore_signals(entries)
    budget_key = (actor.school_id, "attendance", local_date)
    assert restored._sentinel_day_counts[budget_key] == 2
    # Re-restoring the same entries is idempotent.
    restored.restore_signals(entries)
    assert restored._sentinel_day_counts[budget_key] == 2

    # Cross-tenant case records are rejected on restore.
    source = ProactivePipeline(
        dataset=dataset, calendar=calendar, audit=audit, clock=clock
    )
    run = source.run(actor, now=AS_OF)
    assert run.cases
    foreign_case = replace(run.cases[0], school_id="syn-school-beta")
    with pytest.raises(ProactiveError):
        restored.restore_cases([foreign_case])


def test_legacy_open_case_rows_restore_as_signal(pg_db: Any) -> None:
    _reset_tenant_rows(pg_db.dsn)
    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
            cur.execute(
                "INSERT INTO ent_proactive_case "
                "(case_id, group_id, school_id, title, state, owner_role, "
                "owner_actor_id, escalation_level) "
                "VALUES ('legacy-open-case', %s, %s, 'Legacy seeded case', 'OPEN', "
                "'principal', 'syn-actor-principal', 0)",
                (GROUP_ID, ALPHA_ID),
            )
    actor = make_actor(roles=("principal",))
    store = PgProactiveStore(pg_db.dsn)
    try:
        cases = store.list_cases(actor)
        legacy = next(item for item in cases if item.case_id == "legacy-open-case")
        assert legacy.state.value == "SIGNAL"
    finally:
        with psycopg.connect(pg_db.dsn) as conn:
            with tenant_cursor(conn, GROUP_ID, ALPHA_ID) as cur:
                cur.execute(
                    "DELETE FROM ent_proactive_case WHERE group_id = %s AND school_id = %s "
                    "AND case_id = 'legacy-open-case'",
                    (GROUP_ID, ALPHA_ID),
                )


def test_proactive_store_wraps_connection_failures_without_leaking_dsn() -> None:
    actor = make_actor(roles=("principal",))
    store = PgProactiveStore(
        "postgresql://syn_worker:synthetic@127.0.0.1:1/syn_proactive"
    )
    with pytest.raises(RepositoryError) as excinfo:
        store.list_cases(actor)
    assert "synthetic@" not in str(excinfo.value)


def test_create_app_wires_durable_proactive_store_when_database_configured() -> None:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_DATABASE_URL": (
                "postgresql://syn_proactive:"
                + uuid.uuid4().hex
                + "@127.0.0.1:1/syn_proactive"
            ),
        }
    )
    app = create_app(settings)
    runtime = app.state.proactive_runtime
    assert isinstance(runtime, ProactiveRuntime)
    assert isinstance(runtime._store, PgProactiveStore)
