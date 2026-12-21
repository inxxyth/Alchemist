"""Round 2: production AI investigation route (broader tools, catalog, skills).

Uses a fake OpenRouter transport and a fake policy lookup; no network, no real
secrets, synthetic dataset only.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping, Optional

from alan_platform.settings import (
    ENTERPRISE_INVESTIGATION_CANVAS_V1,
    ENTERPRISE_SKILLS_V1,
)
from app.config import load_settings
from evals.phase0.helpers import make_actor
from evals.phase5.test_p5_6_workspace_routes import (
    _TestActorMiddleware,
    _assert_plain,
    _client,
    _settings,
)
from evals.synthetic import AS_OF, generate
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.errors import ApiError, error_payload
from app.routes_workspace import build_workspace_router
from evals.phase0.helpers import Clock

REQUEST_ID = "req_ai_investigation"
SYN_EMAIL = "parent.synthetic@example.invalid"
SYN_PHONE = "+971501234567"
DUMMY_KEY = "synthetic-openrouter-key-not-real"


class _ScriptedTransport:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def send(
        self, payload: Mapping[str, Any], *, timeout: Optional[float] = None
    ) -> Mapping[str, Any]:
        self.payloads.append(copy.deepcopy(dict(payload)))
        assert len(self.payloads) <= len(self.responses), "agent exceeded scripted turns"
        item = self.responses[len(self.payloads) - 1]
        if isinstance(item, Exception):
            raise item
        return item


class _TransportFactory:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = responses
        self.transports: list[_ScriptedTransport] = []

    def __call__(self, **kwargs: Any) -> _ScriptedTransport:
        transport = _ScriptedTransport(self.responses[len(self.transports):])
        # Each factory call starts a fresh script; tests usually only create one.
        transport.responses = self.responses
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
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tools else "stop",
            }
        ],
    }


def _tool_call(call_id: str, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _alpha(**overrides: Any):
    defaults: dict[str, Any] = {
        "school_key": "alpha",
        "roles": ("principal",),
        "actor_id": "syn-actor-alpha-principal",
        "scopes": (
            "school:syn-school-alpha",
            "attendance",
            "grades",
            "reports",
            "clinic",
            "finance",
            "fees_draft",
            "admissions",
            "comms",
            "safeguarding_evidence",
        ),
    }
    defaults.update(overrides)
    return make_actor(**defaults)


def _beta():
    return make_actor(
        school_key="beta",
        roles=("principal",),
        actor_id="syn-actor-beta-principal",
        scopes=("school:syn-school-beta", "attendance", "grades", "reports", "comms"),
    )


def _foreign():
    return make_actor(
        school_key="beta",
        roles=("principal",),
        actor_id="syn-actor-foreign-principal",
        group_id="syn-group-other",
        scopes=("school:syn-school-beta", "attendance", "grades", "reports", "comms"),
    )


def _app(*flags: str) -> FastAPI:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_LLM_EXTERNAL": "on",
            "MSOE_FEATURE_FLAGS": ",".join(
                flags or (ENTERPRISE_INVESTIGATION_CANVAS_V1, ENTERPRISE_SKILLS_V1)
            ),
        }
    )
    router = build_workspace_router(settings, clock=Clock(AS_OF))
    app = FastAPI()
    app.include_router(router)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.add_middleware(
        _TestActorMiddleware,
        actors={"alpha": _alpha(), "beta": _beta(), "foreign": _foreign()},
    )
    return app


def _dataset_client(app: FastAPI) -> TestClient:
    app.state.workspace_dataset = generate(as_of=AS_OF)
    return _client(app, "alpha")


def _enable_ai(monkeypatch: Any) -> None:
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", DUMMY_KEY)
    monkeypatch.delenv("MSOE_POLICY_MCP_URL", raising=False)
    monkeypatch.delenv("MSOE_POLICY_MCP_TOKEN", raising=False)


def test_ai_investigation_catalog_is_scoped_and_lists_broader_capabilities(
    monkeypatch: Any,
) -> None:
    _enable_ai(monkeypatch)
    app = _app()
    client = _dataset_client(app)
    response = client.get("/api/enterprise/v1/investigations/ai/catalog")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["supported"] is True
    assert body["ai_enabled"] is True
    assert body["skills_enabled"] is True
    assert body["grades"]
    assert body["examples"]
    assert any("fees" in item.lower() for item in body["examples"])
    capability_ids = [item["id"] for item in body["capabilities"]]
    assert {"attendance", "assessment", "school_records", "policy"} <= set(capability_ids)
    records_cap = next(item for item in body["capabilities"] if item["id"] == "school_records")
    assert records_cap["available"] is True
    assert "finance" in records_cap["domains"]
    serialized = json.dumps(body)
    assert DUMMY_KEY not in serialized
    assert SYN_EMAIL not in serialized

    # Tenant isolation: beta sees only its own school's catalog (no Grade 8).
    beta_client = _client(app, "beta")
    beta_body = beta_client.get("/api/enterprise/v1/investigations/ai/catalog").json()
    assert beta_body["supported"] is True
    assert "8" not in beta_body["grades"]
    assert set(beta_body["sections_by_grade"]) <= {"7"}
    assert all(
        section in ("7A", "7B")
        for sections in beta_body["sections_by_grade"].values()
        for section in sections
    )
    assert "syn-school-alpha" not in json.dumps(beta_body)

    # A session from another tenant group has no connected dataset.
    foreign_body = _client(app, "foreign").get(
        "/api/enterprise/v1/investigations/ai/catalog"
    ).json()
    assert foreign_body["supported"] is False
    assert foreign_body["grades"] == []
    assert all(item["available"] is False for item in foreign_body["capabilities"])

    # Flag off refuses plainly.
    disabled = FastAPI()
    disabled_router = build_workspace_router(
        load_settings({"MSOE_APP_ENV": "test"}), clock=Clock(AS_OF)
    )
    disabled.include_router(disabled_router)

    @disabled.exception_handler(ApiError)
    async def _disabled_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    disabled.add_middleware(_TestActorMiddleware, actors={"alpha": _alpha()})
    off = _client(disabled, "alpha").get("/api/enterprise/v1/investigations/ai/catalog")
    assert off.status_code == 403
    assert off.json()["code"] == "FEATURE_DISABLED"


def test_ai_investigation_run_returns_artifact_with_interpretation_and_trace(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Why attendance changed"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "finish_investigation",
                    {
                        "interpretation": "Attendance changed most in one section.",
                        "steps": ["Checked attendance for Grade 8", "Compared week windows"],
                        "follow_ups": ["Which section needs follow-up?"],
                    },
                )
            ),
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", factory)
    app = _app()
    client = _dataset_client(app)
    response = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={
            "question": "Why did attendance change in Grade 8?",
            "overrides": {"grade": "8"},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "artifact"
    assert body["interpretation"] == "Attendance changed most in one section."
    assert body["steps"]
    assert body["follow_ups"] == ["Which section needs follow-up?"]
    assert body["planner"]["tool_names"] == ["run_investigation", "finish_investigation"]
    assert body["planner"]["used_model"] == "synthetic/fake-free:free"
    results = body["results"]
    assert len(results) == 1
    assert results[0]["kind"] == "artifact"
    assert results[0]["artifact"]["topic"] == "attendance"
    assert results[0]["artifact"]["evidence_ledger"]
    assert DUMMY_KEY not in json.dumps(body)
    # The model saw the connected catalog and never received a secret.
    sent = json.dumps(factory.transports[0].payloads[0])
    assert DUMMY_KEY not in sent
    assert "Connected data catalog" in sent


def test_ai_investigation_run_supports_school_records_and_policy_results(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    policy_calls: list[tuple[str, Optional[str]]] = []

    def fake_lookup(
        document_id: str, clause_id: Optional[str] = None, *, env: Any = None
    ) -> dict[str, Any]:
        policy_calls.append((document_id, clause_id))
        return {
            "status": "ok",
            "document_id": document_id,
            "title": "Synthetic Child Protection Policy",
            "source": "UAE Ministry of Education",
            "revision": "1.0",
            "effective_date": "2025-09-01",
            "clause_id": clause_id,
            "heading": "Safeguarding",
            "text": "Schools must have a designated safeguarding lead.",
            "citation": {
                "source": "UAE Ministry of Education",
                "revision": "1.0",
                "effective_date": "2025-09-01",
                "document_id": document_id,
                "clause_id": clause_id,
                "snapshot_id": "snap_syn",
            },
            "live": True,
            "as_of": AS_OF.isoformat(),
        }

    monkeypatch.setattr(ai_planner, "lookup_policy", fake_lookup)
    factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "query_school_records",
                    {"domain": "finance", "grade": "8"},
                ),
                _tool_call(
                    "c2",
                    "lookup_policy",
                    {"document_id": "moe.child_protection", "clause_id": "C1"},
                ),
            ),
            _response(
                _tool_call(
                    "c3",
                    "finish_investigation",
                    {
                        "interpretation": "Outstanding fees and the safeguarding policy are summarised below.",
                        "steps": ["Computed finance aggregates", "Retrieved the official policy clause"],
                    },
                )
            ),
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", factory)
    app = _app()
    client = _dataset_client(app)
    response = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "What fees are outstanding in Grade 8 and what does child protection policy say?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "artifact"
    assert policy_calls == [("moe.child_protection", "C1")]
    kinds = [item["kind"] for item in body["results"]]
    assert kinds == ["school_records", "policy"]
    records = body["results"][0]
    assert records["topic"] == "finance"
    assert "Grade 8" in records["scope_summary"]
    assert records["data"]["status"] == "ok"
    assert records["data"]["facts"]
    policy = body["results"][1]
    assert policy["scope_summary"].startswith("Synthetic Child Protection Policy")
    assert policy["data"]["citation"]["revision"] == "1.0"
    assert body["planner"]["tool_names"] == [
        "query_school_records",
        "lookup_policy",
        "finish_investigation",
    ]
    # The model received verified tool payloads (not invented data).
    tool_messages = {
        message["name"]: message
        for message in factory.transports[0].payloads[1]["messages"]
        if message["role"] == "tool"
    }
    assert json.loads(tool_messages["query_school_records"]["content"])["status"] == "ok"
    assert json.loads(tool_messages["query_school_records"]["content"])["facts"]
    assert json.loads(tool_messages["lookup_policy"]["content"])["status"] == "ok"


def test_ai_investigation_run_handles_clarify_refusal_and_policy_refusal(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    clarify_factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "ask_clarification",
                    {"message": "Which grade should I check?", "needs": ["grade"]},
                )
            )
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", clarify_factory)
    app = _app()
    client = _dataset_client(app)
    clarify = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change?"},
    )
    assert clarify.status_code == 200, clarify.text
    clarify_body = clarify.json()
    assert clarify_body["status"] == "clarify"
    assert clarify_body["needs"] == ["grade"]
    assert "8" in clarify_body["options"]["grades"]

    decline_factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "decline_request",
                    {
                        "explanation": "Individual teacher observations are not connected.",
                        "missing": ["teacher observation records"],
                        "next_steps": ["Ask about finance or attendance instead"],
                    },
                )
            )
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", decline_factory)
    decline = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Show me teacher observation notes."},
    )
    assert decline.status_code == 200, decline.text
    decline_body = decline.json()
    assert decline_body["status"] == "refusal"
    assert decline_body["refusal"]["code"] == "NO_EVIDENCE"
    _assert_plain(decline_body["message"], "NO_EVIDENCE")

    monkeypatch.setattr(
        ai_planner,
        "lookup_policy",
        lambda document_id, clause_id=None, *, env=None: {
            "status": "refusal",
            "code": "POLICY_MCP_UNAVAILABLE",
            "message": "I can't verify a policy answer right now because the live source is unavailable.",
        },
    )
    policy_refusal_factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "lookup_policy",
                    {"document_id": "moe.child_protection"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "finish_investigation",
                    {"interpretation": "The policy source is unavailable."},
                )
            ),
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", policy_refusal_factory)
    policy_refusal = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "What does the child protection policy say?"},
    )
    assert policy_refusal.status_code == 200, policy_refusal.text
    policy_body = policy_refusal.json()
    assert policy_body["status"] == "refusal"
    assert policy_body["refusal"]["code"] == "POLICY_MCP_UNAVAILABLE"
    assert "POLICY_MCP_UNAVAILABLE" not in policy_body["message"]


def test_ai_investigation_offline_no_key_and_model_failure_refuse_plainly(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    app = _app()
    client = _dataset_client(app)

    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    called: list[Any] = []

    def fail_factory(**kwargs: Any) -> Any:
        called.append(kwargs)
        raise AssertionError("transport must not be constructed offline")

    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", fail_factory)
    offline = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change in Grade 8?"},
    )
    assert offline.status_code == 200, offline.text
    offline_body = offline.json()
    assert offline_body["status"] == "refusal"
    assert offline_body["refusal"]["code"] == "PLANNER_UNAVAILABLE"
    _assert_plain(offline_body["message"], "PLANNER_UNAVAILABLE")
    assert called == []
    assert offline_body["follow_ups"]

    # External AI on but model call fails -> plain refusal, no stack trace/key.
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    failing = _TransportFactory([RuntimeError("network down")])
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", failing)
    failed = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change in Grade 8?"},
    )
    assert failed.status_code == 200, failed.text
    failed_body = failed.json()
    assert failed_body["status"] == "refusal"
    assert failed_body["refusal"]["code"] == "PLANNER_UNAVAILABLE"
    assert "network down" not in failed.text
    assert DUMMY_KEY not in failed.text


def test_ai_investigation_missing_dataset_overrides_and_question_guards(
    monkeypatch: Any,
) -> None:
    _enable_ai(monkeypatch)
    app = _app()
    client = _client(app, "alpha")

    missing = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change in Grade 8?"},
    )
    assert missing.status_code == 422
    assert missing.json()["status"] == "refused"
    assert missing.json()["code"] == "NO_EVIDENCE"

    app.state.workspace_dataset = generate(as_of=AS_OF)
    protected = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change?", "overrides": {"school_id": "syn-school-beta"}},
    )
    assert protected.status_code == 403
    assert protected.json()["code"] == "FORBIDDEN"
    assert "syn-school-beta" not in protected.text

    unknown = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change?", "overrides": {"scope": "everything"}},
    )
    assert unknown.status_code == 400
    assert unknown.json()["code"] == "INVALID_REQUEST"

    empty = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "   "},
    )
    assert empty.status_code == 400
    assert empty.json()["code"] == "INVALID_REQUEST"

    too_long = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "x" * 2100},
    )
    assert too_long.status_code == 400

    # Another tenant group cannot use alpha's records.
    other = _client(app, "foreign")
    cross = other.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "Why did attendance change in Grade 8?"},
    )
    assert cross.status_code == 422
    assert cross.json()["code"] == "NO_EVIDENCE"


def test_ai_investigation_scrubs_pii_before_external_call(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "decline_request",
                    {
                        "explanation": "I cannot look up individual contact details.",
                        "missing": ["individual contact records"],
                        "next_steps": ["Ask about aggregate attendance instead"],
                    },
                )
            )
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", factory)
    app = _app()
    client = _dataset_client(app)
    response = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={
            "question": f"Contact {SYN_EMAIL} or {SYN_PHONE} about attendance in Grade 8."
        },
    )
    assert response.status_code == 200, response.text
    stringified_payloads = json.dumps(factory.transports[0].payloads)
    assert SYN_EMAIL not in stringified_payloads
    assert SYN_PHONE not in stringified_payloads
    assert "[EMAIL_REDACTED]" in stringified_payloads
    assert SYN_EMAIL not in response.text
    assert SYN_PHONE not in response.text


def test_ai_investigation_slash_commands_activate_and_invoke_skill(
    monkeypatch: Any,
) -> None:
    from domain_engines.investigation import ai_planner

    _enable_ai(monkeypatch)
    app = _app()
    client = _dataset_client(app)

    listed = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "/skills"},
    )
    assert listed.status_code == 200, listed.text
    listed_body = listed.json()
    assert listed_body["status"] == "artifact"
    assert listed_body["planner"]["provider"] == "skill_commands"
    assert listed_body["skill_command"]["kind"] == "skill_list"
    skill_ids = {item["skill_id"] for item in listed_body["skill_command"]["skills"]}
    assert "attendance.daily_brief" in skill_ids

    activated = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "/skill activate attendance.daily_brief"},
    )
    assert activated.status_code == 200, activated.text
    activated_body = activated.json()
    assert activated_body["skill_command"]["kind"] == "skill_activated"
    assert activated_body["skill_command"]["skill"]["active"] is True

    factory = _TransportFactory(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Daily attendance brief"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "finish_investigation",
                    {
                        "interpretation": "The daily brief shows where attendance dropped.",
                        "steps": ["Ran the active skill with verified evidence"],
                    },
                )
            ),
        ]
    )
    monkeypatch.setattr(ai_planner, "OpenRouterAgentTransport", factory)
    invoked = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "/skill attendance.daily_brief Brief for Grade 8 attendance"},
    )
    assert invoked.status_code == 200, invoked.text
    invoked_body = invoked.json()
    assert invoked_body["status"] == "artifact"
    assert invoked_body["skill_command"]["invoked"] is True
    assert invoked_body["skill_command"]["skill"]["skill_id"] == "attendance.daily_brief"
    assert invoked_body["planner"]["skill"]["skill_id"] == "attendance.daily_brief"
    prompt = factory.transports[0].payloads[0]["messages"][0]["content"]
    assert "attendance.daily_brief" in prompt
    assert (
        invoked_body["results"][0]["artifact"]["topic"] == "attendance"
    )

    unknown = client.post(
        "/api/enterprise/v1/investigations/ai/run",
        json={"question": "/not-a-real-skill"},
    )
    assert unknown.status_code == 200, unknown.text
    unknown_body = unknown.json()
    assert unknown_body["status"] == "refusal"
    assert unknown_body["skill_command"]["refusal"]["code"] == "INSUFFICIENT_DATA"
    _assert_plain(unknown_body["message"], "INSUFFICIENT_DATA")
