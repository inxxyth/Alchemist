"""Round 2 live proactive wiring: real workspace dataset -> sentinels -> Today."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.settings import ENTERPRISE_TODAY_V1
from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.errors import ApiError, error_payload
from app.proactive_runtime import ProactiveRuntime
from app.routes_gate import build_gate_router
from app.routes_knowledge import build_knowledge_router
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF, generate

REQUEST_ID = "req_p6_proactive_live"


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


def _client_for(clock: Clock, actor: ActorContext) -> tuple[TestClient, Any]:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_LLM_EXTERNAL": "off",
            "MSOE_FEATURE_FLAGS": ENTERPRISE_TODAY_V1,
        }
    )
    gate_router = build_gate_router(settings, clock=clock)
    knowledge_router = build_knowledge_router(settings, clock=clock)
    gate_state = gate_router.gate_state
    app = FastAPI()
    app.state.workspace_dataset = generate(as_of=AS_OF)
    app.state.gate_state = gate_state
    app.state.proactive_runtime = ProactiveRuntime(
        audit=gate_state.audit,
        approvals=gate_state.approvals,
        dispatcher=gate_state.outbox,
        clock=clock,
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


def test_proactive_run_uses_workspace_dataset_and_today_shows_cards() -> None:
    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    client, app = _client_for(clock, actor)

    run = client.post("/api/enterprise/v1/proactive/run")
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "ok"
    assert body["signal_count"] > 0, body
    assert body["case_count"] > 0, body
    assert all(signal["school_id"] == actor.school_id for signal in body["signals"])
    # No approval/outbox side effect from sentinels alone.
    assert app.state.gate_state.approvals.list_pending(actor) == ()
    assert app.state.gate_state.outbox.records(actor) == ()

    signals = client.get("/api/enterprise/v1/proactive/signals")
    assert signals.status_code == 200
    assert len(signals.json()["signals"]) == len(body["signals"])

    today = client.get("/api/enterprise/v1/today")
    assert today.status_code == 200, today.text
    payload = today.json()
    assert payload["proactive"]["signals"] > 0
    assert payload["proactive"]["cases"] > 0
    assert payload["cards"]
    card_ids = [card["card_id"] for card in payload["cards"]]
    assert len(card_ids) == len(set(card_ids))
    assert any(card["source_type"] not in ("approval",) for card in payload["cards"])
    # Rhythm fields come from the tenant calendar.
    assert payload["school_day"] in (True, False)
    assert payload["rhythm_note"]

    # Re-running dedupes source signals and does not duplicate Today cards.
    second = client.post("/api/enterprise/v1/proactive/run")
    assert second.status_code == 200, second.text
    assert second.json()["signal_count"] == 0
    again = client.get("/api/enterprise/v1/today")
    assert again.status_code == 200
    assert [c["card_id"] for c in again.json()["cards"]] == card_ids


def test_proactive_signals_are_role_scoped_and_cross_tenant_isolated() -> None:
    clock = Clock(AS_OF)
    teacher = make_actor(
        roles=("teacher",),
        role_slug="syn-sec-alpha-8b",
    )
    client, _ = _client_for(clock, teacher)
    run = client.post("/api/enterprise/v1/proactive/run")
    assert run.status_code == 200, run.text
    body = run.json()
    # Teacher only sees signals their role is addressed to, if any.
    for signal in body["signals"]:
        roles = signal.get("role_ids") or ()
        assert "all_staff" in roles or "teacher" in roles
        assert signal["school_id"] == teacher.school_id

    beta = make_actor(school_key="beta", roles=("principal",))
    beta_client, _ = _client_for(clock, beta)
    beta_run = beta_client.post("/api/enterprise/v1/proactive/run")
    assert beta_run.status_code == 200, beta_run.text
    beta_body = beta_run.json()
    assert all(signal["school_id"] == beta.school_id for signal in beta_body["signals"])
    assert all(signal["school_id"] != "syn-school-beta" for signal in body["signals"])
