"""Phase G2 — PII choke: no external model call carries raw school PII.

The choke is inside ``llm_client.chat`` (the module's only socket), so these
tests assert the *HTTP payload* rather than the caller's intent: the fake
``urlopen`` is the boundary. Everything is hermetic — no provider, no DB; the
school roster is monkeypatched, so the suite runs on a cold machine.

Covers:
* every external entry point (``chat``, ``chat_json``, planner, gateway);
* the runtime wires the authenticated tenant into the gateway;
* the DOM sinker passes the staged payload's tenant key into the VLM call;
* route handlers, LLM service methods, rubric, scan-triage and grading
  forward the tenant they already hold (and omit it safely when they do not);
* roster-aware scrub when a school context exists, hard-ID fallback without;
* double-scrub stability (grading already redacts);
* ``MSOE_LLM_EXTERNAL=off``: no call, no scrub, identical deterministic output;
* fail-closed: a scrub failure refuses the call instead of sending raw text;
* logs carry a count/category only, never a matched value.
"""

from __future__ import annotations

import json
import logging
import types

import pytest

import llm_client
import pii_guard
from agent.model_gateway import ModelGateway
from agent.planner import DeterministicPlanner, LLMPlanner

SCHOOL = "school-pii-test"
ROSTER = {"Layla Offline", "Omar Al Mansoori"}


@pytest.fixture
def roster(monkeypatch):
    """A school-scoped roster without touching PostgreSQL."""
    monkeypatch.setattr(
        pii_guard, "_load_known_student_names", lambda school_id: set(ROSTER))
    return ROSTER


class _FakeResponse:
    headers: dict[str, str] = {}

    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def _client(monkeypatch, *, external: str = "on") -> llm_client.LLMClient:
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-lightning:free")
    monkeypatch.setenv(
        "OPENROUTER_FALLBACK_MODEL", "nvidia/nemotron-3.5-lightning:free")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", external)
    return llm_client.LLMClient()


def _capture(monkeypatch, content: str = '{"ok": true}') -> dict:
    """Patch the actual HTTP send and record the decoded request body."""
    captured: dict = {"calls": 0}

    def fake_urlopen(request, timeout=None):
        captured["body"] = json.loads(request.data.decode())
        captured["calls"] += 1
        return _FakeResponse(json.dumps({
            "id": "gen-pii-test",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "choices": [{
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
        }).encode())

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)
    return captured


def _sent_text(captured: dict) -> str:
    return json.dumps(captured["body"]["messages"], ensure_ascii=False)


# (label, payload, forbidden substrings, expected redaction categories)
PAYLOADS = (
    (
        "roster name only",
        "Layla Offline was absent on Sunday and Monday.",
        ("Layla Offline",),
        {"student_name"},
    ),
    (
        "roster name plus phone",
        "Omar Al Mansoori's parent called from +971 50 123 4567.",
        ("Omar Al Mansoori", "+971", "50 123 4567"),
        {"phone", "student_name"},
    ),
    (
        "email and Emirates ID",
        "Write to parent.one@example.com; EID 784-1985-1234567-1.",
        ("parent.one@example.com", "784-1985", "1234567"),
        {"email", "emirates_id"},
    ),
)


# ---------------------------------------------------------------------------
# The choke is at the HTTP boundary, not in the callers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label,text,forbidden,types", PAYLOADS)
def test_chat_payload_is_scrubbed_at_the_http_boundary(
        monkeypatch, roster, label, text, forbidden, types):
    client = _client(monkeypatch)
    captured = _capture(monkeypatch)

    client.chat("You are a school agent.", text, school_id=SCHOOL)

    sent = _sent_text(captured)
    for value in forbidden:
        assert value not in sent, (label, value, sent)
    assert "[REDACTED_" in sent
    summary = client.status()["last_pii_redaction"]
    assert summary["school_scoped"] is True
    assert summary["count"] >= 1
    assert set(types) <= set(summary["types"])


def test_chat_json_payload_is_scrubbed_at_the_http_boundary(
        monkeypatch, roster):
    client = _client(monkeypatch)
    captured = _capture(monkeypatch, content='{"summary": "ok"}')

    result = client.chat_json(
        "Summarise; the parent is Layla Offline's guardian.",
        "Omar Al Mansoori +971501234567 parent@example.com",
        required_keys=("summary",),
        fallback_fn=lambda: {"summary": "fallback"},
        school_id=SCHOOL,
    )

    assert result == {"summary": "ok"}
    sent = _sent_text(captured)
    assert captured["calls"] == 1
    for value in ("Layla Offline", "Omar Al Mansoori",
                  "971501234567", "parent@example.com"):
        assert value not in sent, (value, sent)


def test_no_school_context_scrubs_hard_ids_only(monkeypatch):
    """No tenant-safe roster exists, so names are not guessed — IDs still go."""
    client = _client(monkeypatch)
    captured = _capture(monkeypatch)

    client.chat(
        "system",
        "Layla Offline called +971 50 123 4567 from parent@example.com",
    )

    sent = _sent_text(captured)
    assert "[REDACTED_PHONE]" in sent
    assert "[REDACTED_EMAIL]" in sent
    assert "50 123 4567" not in sent
    assert "parent@example.com" not in sent
    # Documented fallback: without a school context the roster cannot be used.
    assert "Layla Offline" in sent
    assert client.status()["last_pii_redaction"]["school_scoped"] is False


def test_system_prompt_is_scrubbed_too(monkeypatch, roster):
    client = _client(monkeypatch)
    captured = _capture(monkeypatch)

    client.chat(
        "Transcript so far: Layla Offline +971501234567 parent@example.com",
        "continue",
        school_id=SCHOOL,
    )

    system_text = captured["body"]["messages"][0]["content"]
    for value in ("Layla Offline", "971501234567", "parent@example.com"):
        assert value not in system_text, (value, system_text)
    assert "[REDACTED_" in system_text


def test_no_school_context_never_reads_a_tenant_roster(monkeypatch):
    """Without a school scope the choke must not guess which roster to read."""
    client = _client(monkeypatch)
    _capture(monkeypatch)

    def forbidden(_school_id):
        raise AssertionError("the choke read a roster without a school context")

    monkeypatch.setattr(pii_guard, "_load_known_student_names", forbidden)

    client.chat("system", "Layla Offline +971501234567")



def test_a_scrub_failure_refuses_the_call_instead_of_sending_raw(monkeypatch):
    client = _client(monkeypatch)
    sent: list = []
    monkeypatch.setattr(
        llm_client.urllib.request, "urlopen",
        lambda *args, **kwargs: sent.append(args))

    def broken(*_args, **_kwargs):
        raise RuntimeError("roster lookup exploded")

    monkeypatch.setattr(pii_guard, "scrub_for_model_egress", broken)
    monkeypatch.setattr(pii_guard, "redact_free_text", broken)

    with pytest.raises(llm_client.LLMTransportError):
        client.chat("system", "Layla Offline +971501234567", school_id=SCHOOL)
    assert sent == []


# ---------------------------------------------------------------------------
# Double scrub (grading already redacts) is stable
# ---------------------------------------------------------------------------

def test_scrub_is_idempotent(monkeypatch, roster):
    payload = (
        "Layla Offline +971 50 123 4567 parent@example.com "
        "EID 784-1985-1234567-1"
    )
    first = pii_guard.scrub_for_model_egress(payload, SCHOOL)
    second = pii_guard.scrub_for_model_egress(first["sanitized_text"], SCHOOL)

    assert first["redaction_count"] > 0
    assert second["sanitized_text"] == first["sanitized_text"]
    assert second["redaction_count"] == 0
    assert second["redacted_types"] == []

    hard_first = pii_guard.scrub_for_model_egress(payload)
    hard_second = pii_guard.scrub_for_model_egress(hard_first["sanitized_text"])
    assert hard_second["sanitized_text"] == hard_first["sanitized_text"]
    assert hard_second["redaction_count"] == 0


def test_a_grading_style_pre_scrub_reaches_the_provider_unchanged(
        monkeypatch, roster):
    """Grading calls pii_guard first; the choke must not mangle its output."""
    payload = (
        "Layla Offline +971 50 123 4567 parent@example.com "
        "EID 784-1985-1234567-1"
    )
    pre_scrubbed = pii_guard.redact_for_model(payload, SCHOOL)["sanitized_text"]
    client = _client(monkeypatch)
    captured = _capture(monkeypatch)

    client.chat(pre_scrubbed, pre_scrubbed, school_id=SCHOOL)

    messages = captured["body"]["messages"]
    assert [message["content"] for message in messages] == [
        pre_scrubbed, pre_scrubbed]
    assert client.status()["last_pii_redaction"]["count"] == 0


# ---------------------------------------------------------------------------
# The agent paths go through the same choke
# ---------------------------------------------------------------------------

def _gateway_turn() -> str:
    return json.dumps({
        "public_summary": "Reading the roster.",
        "plan": {
            "version": 1,
            "revision_reason": None,
            "tasks": [{
                "id": "roster", "title": "Read the roster",
                "status": "active", "depends_on": [],
            }],
        },
        "action": {
            "kind": "tool", "name": "roster.query",
            "args": {"grades": [8]}, "call_id": "call-1",
        },
    })


def test_model_gateway_prompt_is_scrubbed_at_the_boundary(monkeypatch, roster):
    client = _client(monkeypatch)
    captured = _capture(monkeypatch, content=_gateway_turn())
    gateway = ModelGateway(
        client,
        permissions=frozenset({"dashboard"}),
        catalogue=[{
            "name": "roster.query", "summary": "Count active students",
            "params": {"type": "object"},
            "permission": "dashboard", "effect": "read",
        }],
        school_id=SCHOOL,
    )
    history = [{
        "step_no": 1, "tool": "roster.query", "status": "EXECUTED",
        "observation": {
            "summary": "Layla Offline +971 50 123 4567 parent@example.com",
        },
        "evidence": [{
            "id": "student:1", "kind": "student",
            "summary": "Omar Al Mansoori",
        }],
    }]

    turn = gateway.decide(
        goal="Call Omar Al Mansoori's parent on +971501234567",
        history=history, plan=None,
    )

    assert turn.decision["action"]["name"] == "roster.query"
    sent = _sent_text(captured)
    for value in ("Layla Offline", "Omar Al Mansoori",
                  "971501234567", "50 123 4567", "parent@example.com"):
        assert value not in sent, (value, sent)


def test_planner_forwards_the_run_school_context_to_the_choke():
    class _RecordingLLM:
        has_api_key = True
        external_allowed = True

        def __init__(self) -> None:
            self.kwargs: dict = {}

        def chat_json(self, system, user, **kwargs):
            self.kwargs = kwargs
            return {"plan": [], "next": None, "done": True,
                    "answer": "Which grade?"}

    llm = _RecordingLLM()
    planner = LLMPlanner(
        llm, DeterministicPlanner("unmatched goal", "unknown"), lambda: 5.0)
    ctx = types.SimpleNamespace(school_id=SCHOOL)

    planner.first_plan("Show Layla Offline's absences", [], ctx)

    assert llm.kwargs.get("school_id") == SCHOOL

    ctor_llm = _RecordingLLM()
    ctor_planner = LLMPlanner(
        ctor_llm, DeterministicPlanner("unmatched goal", "unknown"),
        lambda: 5.0, school_id=SCHOOL)
    ctor_planner.first_plan("unmatched goal", [])
    assert ctor_llm.kwargs.get("school_id") == SCHOOL


def test_agent_runtime_scopes_the_model_gateway_to_the_tenant(monkeypatch):
    """The agentic gateway must be built with the run's authenticated tenant."""
    import agent.runtime as agent_runtime

    recorded: dict = {}

    class RecordingGateway:
        def __init__(self, llm, *, permissions, catalogue=None,
                     school_context: str = "", school_id: str = "") -> None:
            recorded["school_id"] = school_id
            recorded["llm"] = llm

        def available(self) -> bool:
            return False

    monkeypatch.setattr(agent_runtime, "ModelGateway", RecordingGateway)
    monkeypatch.setattr(agent_runtime.trace, "start_run", lambda *a, **k: {})
    monkeypatch.setattr(agent_runtime.trace, "refuse",
                        lambda *a, **k: {"status": "REFUSED"})
    monkeypatch.setattr(agent_runtime.AgentRuntime, "_record",
                        lambda *a, **k: None)

    services = types.SimpleNamespace(
        llm=types.SimpleNamespace(has_api_key=False))
    agent = agent_runtime.AgentRuntime(
        services=services, school_id=SCHOOL, actor="test", role="service",
        permissions=frozenset({"dashboard"}), force_agentic=True)

    assert agent.run("hello there") == {"status": "REFUSED"}
    assert recorded["school_id"] == SCHOOL
    assert recorded["llm"] is services.llm


@pytest.mark.parametrize("payload_school,scoped,name_survives", [
    (SCHOOL, True, False),
    ("", False, True),
])
def test_dom_sinker_mapper_scopes_the_vlm_prompt_to_the_payload_tenant(
        monkeypatch, roster, payload_school, scoped, name_survives):
    """The staged action payload's control key is the tenant for the choke."""
    from integrations.dom_sinker import mapper as dom_mapper

    client = _client(monkeypatch)
    captured = _capture(monkeypatch, content='{"selector": ""}')
    monkeypatch.setattr(dom_mapper, "get_llm", lambda: client)

    html = (
        '<label for="scholarRef">Layla Offline parent@example.com</label>'
        '<input id="scholarRef" name="scholarRef" value="S-1">'
    )
    payload = {"student_id": "S-1"}
    if payload_school:
        payload["school_id"] = payload_school

    resolved = dom_mapper.resolve_form_fields(html, "adek_esis", payload)

    assert resolved["portal_target"] == "adek_esis"
    assert captured["calls"] == 1
    sent = _sent_text(captured)
    assert "parent@example.com" not in sent
    assert "[REDACTED_" in sent
    assert client.status()["last_pii_redaction"]["school_scoped"] is scoped
    assert ("Layla Offline" in sent) is name_survives



# ---------------------------------------------------------------------------
# Offline mode is untouched
# ---------------------------------------------------------------------------

def test_offline_mode_makes_no_call_and_keeps_deterministic_output(monkeypatch):
    client = _client(monkeypatch, external="off")
    calls: list = []
    monkeypatch.setattr(
        llm_client.urllib.request, "urlopen",
        lambda *args, **kwargs: calls.append(args))

    def explode(*_args, **_kwargs):
        raise AssertionError("offline mode must not scrub or egress")

    monkeypatch.setattr(pii_guard, "scrub_for_model_egress", explode)

    with pytest.raises(llm_client.LLMTransportError):
        client.chat("system", "Layla Offline +971501234567", school_id=SCHOOL)

    fallback = {"intent": "GENERAL_INQUIRY", "date": None, "reason": "x",
                "language": "en", "confidence": 0.35}
    assert client.chat_json(
        "system", "Layla Offline +971501234567",
        required_keys=("intent", "date", "reason", "language", "confidence"),
        fallback_fn=lambda: fallback, school_id=SCHOOL) == fallback

    text = "My child Layla Offline is absent today, call +971501234567"
    assert client.classify_parent_message(text, school_id=SCHOOL) == \
        llm_client.DeterministicLLM().classify_parent_message(text)
    assert calls == []
    assert client.has_api_key is False


# ---------------------------------------------------------------------------
# Logging carries a count and category, never a value
# ---------------------------------------------------------------------------

def test_redaction_log_is_count_and_category_only(
        monkeypatch, roster, caplog):
    client = _client(monkeypatch)
    _capture(monkeypatch)

    with caplog.at_level(logging.INFO, logger="llm_client"):
        client.chat(
            "system",
            "Layla Offline +971501234567 parent@example.com",
            school_id=SCHOOL,
        )

    records = [record.getMessage() for record in caplog.records
               if "llm_egress_pii_redaction" in record.getMessage()]
    assert records, "a redaction must be logged"
    blob = "\n".join(records)
    assert "count=" in blob
    assert "school_scoped=True" in blob
    for value in ("Layla Offline", "971501234567", "parent@example.com"):
        assert value not in blob


# ---------------------------------------------------------------------------
# Wave 3 — tenant context forwarded by the product call sites
# ---------------------------------------------------------------------------

def test_scan_triage_route_uses_the_authenticated_tenant(monkeypatch):
    """The route must pass request.state.school_id, never the body field."""
    import main
    import scan_triage

    seen: dict = {}

    class RecordingLLM:
        def chat_json(self, system, user, **kwargs):
            seen["school_id"] = kwargs.get("school_id")
            return kwargs["fallback_fn"]()

    monkeypatch.setattr(scan_triage, "get_llm", lambda: RecordingLLM())
    request = types.SimpleNamespace(
        state=types.SimpleNamespace(school_id=SCHOOL))
    body = {
        "image_payload": "base64-scan",
        "crossed_out_ratio": 0.1,
        # A forged body tenant must never win over the authenticated one.
        "school_id": "other-school",
    }

    out = main.scan_triage_endpoint(body, request)

    assert out["status"] == "OK"
    assert seen["school_id"] == SCHOOL


def test_draft_parent_notifications_threads_the_tenant(monkeypatch):
    import main

    seen: list = []

    class FakeLLM:
        has_api_key = True

        def draft_parent_notification(self, student, risk_type, clause,
                                      *, school_id=None):
            seen.append(school_id)
            return "draft"

    monkeypatch.setattr(main, "llm", FakeLLM())
    jobs = [{
        "student": {"first_name": "Layla", "last_name": "Offline",
                    "grade_level": 7},
        "risk_type": "CHRONIC_ATTENDANCE",
        "clause": {"clause_number": "4"},
    }]

    assert main.draft_parent_notifications(jobs, school_id=SCHOOL) == ["draft"]
    assert seen == [SCHOOL]


SERVICE_FORWARD_CASES = (
    ("summarize_violations", lambda client, school: client.summarize_violations(
        [{"risk_type": "CHRONIC_ATTENDANCE",
          "student_name": "Layla Offline"}], school_id=school)),
    ("draft_parent_notification",
     lambda client, school: client.draft_parent_notification(
         {"first_name": "Layla", "last_name": "Offline", "grade_level": 7},
         "CHRONIC_ATTENDANCE", {"clause_number": "4"}, school_id=school)),
    ("rewrite_lesson", lambda client, school: client.rewrite_lesson(
        "Lesson body", [{"code": "AI-1", "name": "Data", "description": "x"}],
        "Science", 7, school_id=school)),
    ("classify_executive_query",
     lambda client, school: client.classify_executive_query(
         "attendance this week", school_id=school)),
    ("answer_grounded", lambda client, school: client.answer_grounded(
        "attendance", [{"student_name": "Layla Offline",
                        "risk_type": "CHRONIC_ATTENDANCE"}],
        school_id=school)),
)


@pytest.mark.parametrize(
    "name,call", SERVICE_FORWARD_CASES,
    ids=[case[0] for case in SERVICE_FORWARD_CASES])
def test_service_methods_forward_school_id(monkeypatch, name, call):
    client = _client(monkeypatch)
    seen: dict = {}

    def fake_chat_or_none(system, user, *, school_id=None):
        seen["school_id"] = school_id
        return None

    monkeypatch.setattr(client, "_chat_or_none", fake_chat_or_none)

    call(client, SCHOOL)

    assert seen["school_id"] == SCHOOL, name


@pytest.mark.parametrize("scoped", [True, False])
def test_rubric_engine_forwards_school_id(monkeypatch, scoped):
    import rubric_engine

    seen: dict = {}

    class RecordingLLM:
        def chat_json(self, system, user, **kwargs):
            seen.update(kwargs)
            return kwargs["fallback_fn"]()

    monkeypatch.setattr(rubric_engine, "get_llm", lambda: RecordingLLM())
    rubric = rubric_engine.normalize_mark_scheme(
        {"max_marks": 2, "criteria": [{"name": "Recall", "marks": 2}]},
        "British")

    rubric_engine.evaluate_against_rubric(
        "Force equals mass times acceleration.", rubric,
        school_id=SCHOOL if scoped else None)

    assert seen.get("school_id") == (SCHOOL if scoped else None)


@pytest.mark.parametrize("scoped", [True, False])
def test_scan_triage_forwards_school_id(monkeypatch, scoped):
    import scan_triage

    seen: dict = {}

    class RecordingLLM:
        def chat_json(self, system, user, **kwargs):
            seen.update(kwargs)
            return kwargs["fallback_fn"]()

    monkeypatch.setattr(scan_triage, "get_llm", lambda: RecordingLLM())

    result = scan_triage.evaluate_handwritten_scan(
        {"image_payload": "base64-scan"},
        school_id=SCHOOL if scoped else None)

    assert result["engine"] == "deterministic_heuristic"
    assert seen.get("school_id") == (SCHOOL if scoped else None)


@pytest.mark.parametrize("question_school,expected", [
    (SCHOOL, SCHOOL),
    (None, None),
])
def test_grading_rubric_evaluation_forwards_the_question_tenant(
        monkeypatch, question_school, expected):
    import grading_engine
    import rubric_engine

    seen: dict = {}

    def fake_evaluate(student_response, rubric, *, language="en",
                      allow_model=True, school_id=None):
        seen["school_id"] = school_id
        return {"total_score": 1.0, "confidence": 0.5, "engine": "fake",
                "criteria_results": [], "max_score": 2.0}

    monkeypatch.setattr(rubric_engine, "evaluate_against_rubric", fake_evaluate)
    monkeypatch.setattr(
        grading_engine.pii_guard, "redact_for_model",
        lambda text, school_id="default", **kwargs: {
            "sanitized_text": text, "redaction_count": 0,
            "redacted_types": []})
    question = {
        "question_no": 1,
        "rubric": {"criteria": [{"criterion_id": "C1"}]},
        "max_marks": 2,
        "language": "en",
    }
    if question_school:
        question["school_id"] = question_school

    grading_engine._rubric_evaluation(question, "answer", allow_model=True)

    assert seen["school_id"] == expected


@pytest.mark.parametrize("scoped", [True, False])
def test_grading_scan_triage_forwards_the_server_side_tenant(
        monkeypatch, scoped):
    import grading_engine
    import scan_triage

    seen: dict = {}

    def fake_evaluate(metadata, *, school_id=None):
        seen["school_id"] = school_id
        return {}

    monkeypatch.setattr(scan_triage, "evaluate_handwritten_scan", fake_evaluate)

    grading_engine._scan_triage_for(
        {"scan_metadata": {}}, "en",
        school_id=SCHOOL if scoped else "")

    assert seen["school_id"] == (SCHOOL if scoped else None)
