"""Round 2 external-AI wiring: live Ask/Work routes and shared Gate state.

Uses a fake OpenRouter transport (no network, no secret); proves the route
honors MSOE_LLM_EXTERNAL=on, runs the real agent loop, stages Work actions in
the shared Gate and keeps offline behavior intact.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from agent_core.workspace import ThreadMode, WorkspaceService
from alan_platform.settings import (
    ENTERPRISE_INVESTIGATION_CANVAS_V1,
    ENTERPRISE_TODAY_V1,
)
from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.errors import ApiError, error_payload
from app.routes_gate import build_gate_router
from app.routes_workspace import build_workspace_router
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF, generate
from gate.audit import AuditLog
from gate.approvals import ApprovalService
from gate.outbox import OutboxDispatcher

REQUEST_ID = "req_p6_ai_wiring"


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


def _settings() -> Any:
    return load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_LLM_EXTERNAL": "on",
            "MSOE_FEATURE_FLAGS": ",".join(
                (ENTERPRISE_TODAY_V1, ENTERPRISE_INVESTIGATION_CANVAS_V1)
            ),
        }
    )


def _shared_app(clock: Clock, actor: ActorContext) -> tuple[TestClient, Any]:
    settings = _settings()
    gate_router = build_gate_router(settings, clock=clock)
    gate_state = gate_router.gate_state
    workspace_router = build_workspace_router(
        settings, clock=clock, gate_state=gate_state
    )
    app = FastAPI()
    app.state.workspace_dataset = generate(as_of=AS_OF)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(gate_router)
    app.include_router(workspace_router)
    app.add_middleware(_ActorMiddleware, actor=actor)
    return TestClient(app), gate_state


class _ScriptedTransport:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def send(self, payload: Mapping[str, Any], *, timeout: Optional[float] = None) -> Mapping[str, Any]:
        self.payloads.append(copy.deepcopy(dict(payload)))
        assert len(self.payloads) <= len(self.responses), "agent exceeded scripted turns"
        return self.responses[len(self.payloads) - 1]


class _FakeFactory:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = responses
        self.transports: list[_ScriptedTransport] = []

    def __call__(self, **kwargs: Any) -> _ScriptedTransport:
        transport = _ScriptedTransport(self.responses)
        self.transports.append(transport)
        return transport


def _response(*tools: dict[str, Any], content: str = "") -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tools:
        message["tool_calls"] = list(tools)
    return {
        "id": "gen-test",
        "model": "synthetic/fake-free:free",
        "choices": [
            {"index": 0, "message": message, "finish_reason": "tool_calls" if tools else "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _tool_call(call_id: str, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _new_thread(client: TestClient, mode: str) -> str:
    response = client.post(
        "/api/enterprise/v1/threads",
        json={"mode": mode, "title": "Synthetic external AI wiring test"},
    )
    assert response.status_code == 201, response.text
    return response.json()["thread_id"]


def test_ask_route_uses_external_ai_when_enabled_and_returns_grounded_trace(
    monkeypatch: Any,
) -> None:
    from evals.phase0.test_ask_work_agents import ScriptedTransport  # reuse test helper
    from domain_engines.investigation import ask_agent

    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-wiring-key-not-real")
    responses = [
        _response(
            _tool_call(
                "c1",
                "list_available_data",
                {},
            )
        ),
        _response(
            _tool_call(
                "c2",
                "run_investigation",
                {"topic": "attendance", "grade": "8", "purpose": "Why attendance changed"},
            )
        ),
        _response(
            _tool_call(
                "c3",
                "finish_research_answer",
                {
                    "answer": "Attendance changed most in the affected Grade 8 section; the evidence card shows the verified figures and caveats.",
                    "follow_ups": ["Compare with Grade 7"],
                },
            )
        ),
    ]
    factory = _FakeFactory(responses)
    monkeypatch.setattr(ask_agent, "OpenRouterAgentTransport", factory)

    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    client, gate_state = _shared_app(clock, actor)
    thread_id = _new_thread(client, "chat_research")
    response = client.post(
        f"/api/enterprise/v1/threads/{thread_id}/messages",
        json={"content": "Why did Grade 8 attendance change?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok", body
    assert "Attendance changed most" in body["thread"]["messages"][-1]["content"]
    assert body["planner"]["used_model"] == "synthetic/fake-free:free"
    assert body["planner"]["tool_calls"] == 3
    assert "OPENROUTER_API_KEY" not in json.dumps(body)
    assert "synthetic-wiring-key-not-real" not in json.dumps(body)
    message = body["thread"]["messages"][-1]
    assert message["evidence_ids"]
    kinds = {entry["kind"] for entry in message["tool_trace"]}
    assert kinds <= {"read", "propose"}
    assert any(entry["tool_name"] == "run_investigation" for entry in message["tool_trace"])
    assert gate_state.approvals.list_pending(actor) == ()
    assert gate_state.outbox.records(actor) == ()
    assert len(factory.transports) == 1
    # The route must not fall back to the hardcoded offline refusal path.
    assert body.get("refusal") is None


def test_work_route_stages_approval_in_shared_gate_and_work_queue(monkeypatch: Any) -> None:
    from domain_engines.investigation import work_agent

    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-wiring-key-not-real")
    responses = [
        _response(
            _tool_call(
                "c1",
                "list_connected_systems",
                {},
            )
        ),
        _response(
            _tool_call(
                "c2",
                "run_investigation",
                {"topic": "attendance", "grade": "8", "purpose": "Gather attendance evidence"},
            )
        ),
        _response(
            _tool_call(
                "c3",
                "stage_work_action",
                {
                    "action_type": "parent_circular",
                    "channel": "gmail",
                    "title": "Attendance follow-up circular for Grade 8 families",
                    "rationale": "Invite families to review attendance records.",
                    "audience": "Families of students in Grade 8",
                    "subject": "Attendance follow-up",
                    "body": "Dear Parent or Guardian, please review your child's attendance record with the school office.",
                    "recipients": ["self"],
                    "evidence_investigations": [0],
                },
            )
        ),
        _response(
            _tool_call(
                "c4",
                "finish_work_plan",
                {
                    "summary": "I prepared an attendance follow-up circular and staged it for named-human approval.",
                    "steps": ["Reviewed the evidence", "Prepared the circular draft", "Staged it for approval"],
                    "follow_ups": ["Prepare a staff note"],
                },
            )
        ),
    ]
    factory = _FakeFactory(responses)
    monkeypatch.setattr(work_agent, "OpenRouterAgentTransport", factory)

    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    client, gate_state = _shared_app(clock, actor)
    thread_id = _new_thread(client, "work")
    response = client.post(
        f"/api/enterprise/v1/threads/{thread_id}/messages",
        json={"content": "Prepare attendance follow-up circular for Grade 8 families."},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok", body
    assert body["approval_ids"], body
    message = body["thread"]["messages"][-1]
    assert message["approval_ids"] == body["approval_ids"]
    assert message["evidence_ids"]
    assert any(entry["tool_name"] == "stage_work_action" for entry in message["tool_trace"])
    pending = gate_state.approvals.list_pending(actor)
    assert len(pending) == 1
    assert pending[0].id == body["approval_ids"][0]
    assert pending[0].status.value == "PENDING_HUMAN_APPROVAL"
    assert gate_state.outbox.records(actor) == ()
    # Gate API sees the same staged approval; executing is not auto-sent.
    approvals = client.get("/api/enterprise/v1/approvals")
    assert approvals.status_code == 200
    listed = approvals.json()
    assert [item["approval_id"] for item in listed["approvals"]] == [pending[0].id]
    assert listed["outbox_records"] == []

    # Internal work task from Ask/Work is visible in the Gate Work Queue and Today.
    task = client.post(
        "/api/enterprise/v1/work/tasks",
        json={"title": "Synthetic shared task", "source": "work_thread", "evidence_refs": []},
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["item_id"]
    queue = client.get("/api/enterprise/v1/work-queue/tasks")
    assert queue.status_code == 200
    assert [item["item_id"] for item in queue.json()["items"]] == [task_id]
    today = client.get("/api/enterprise/v1/today")
    assert today.status_code == 200
    payload = today.json()
    card_ids = {card["card_id"] for card in payload["cards"]}
    assert f"today-task-{task_id}" in card_ids
    assert f"today-approval-{pending[0].id}" in card_ids


def test_external_ai_without_approval_service_fails_closed(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-wiring-key-not-real")
    clock = Clock(AS_OF)
    actor = make_actor(roles=("principal",))
    settings = _settings()
    router = build_workspace_router(settings, clock=clock, gate_state=None)
    app = FastAPI()
    app.state.workspace_dataset = generate(as_of=AS_OF)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(router)
    app.add_middleware(_ActorMiddleware, actor=actor)
    client = TestClient(app)
    thread = client.post(
        "/api/enterprise/v1/threads",
        json={"mode": "work", "title": "No gate configured"},
    )
    assert thread.status_code == 201, thread.text
    response = client.post(
        f"/api/enterprise/v1/threads/{thread.json()['thread_id']}/messages",
        json={"content": "Prepare a circular for families."},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "refused"
    assert body["refusal"]["code"] == "PLANNER_UNAVAILABLE"
    assert "gate" in body["refusal"]["message"].lower() or "approval" in body["refusal"]["message"].lower()
    assert "PLANNER_UNAVAILABLE" not in body["message"]
    assert "PLANNER_UNAVAILABLE" not in body["thread"]["messages"][-1]["content"]
