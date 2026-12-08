"""Provider protocol and repair contract for the agentic model gateway."""

from __future__ import annotations

import json

import pytest

from agent.model_gateway import (
    ModelGateway,
    ModelGatewayError,
    ModelProtocolError,
)


def _turn(tool: str = "roster.query") -> str:
    return json.dumps({
        "public_summary": "Checking the roster.",
        "plan": {
            "version": 1,
            "revision_reason": None,
            "tasks": [{
                "id": "roster", "title": "Read the roster",
                "status": "active", "depends_on": [],
            }],
        },
        "action": {
            "kind": "tool", "name": tool,
            "args": {"grades": [8]}, "call_id": "call-1",
        },
    })


class FakeChat:
    has_api_key = True
    external_allowed = True

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.timeouts: list[float | None] = []

    def chat(self, system, user, *, timeout=None):
        self.prompts.append(user)
        self.timeouts.append(timeout)
        if not self.responses:
            raise RuntimeError("no scripted response")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return {
            "content": item,
            "finish_reason": "stop",
            "usage": {"total_tokens": 10},
        }


def _gateway(llm: FakeChat) -> ModelGateway:
    return ModelGateway(
        llm,
        permissions=frozenset({"dashboard"}),
        catalogue=[{
            "name": "roster.query",
            "summary": "Count active students",
            "params": {"type": "object"},
            "permission": "dashboard",
            "effect": "read",
        }],
    )


def test_valid_json_uses_one_call(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    turn = _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert turn.llm_calls == 1
    assert turn.decision["action"]["name"] == "roster.query"


def test_invalid_json_gets_one_repair(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat(["not json", _turn()])
    turn = _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert turn.llm_calls == 2
    assert len(llm.prompts) == 2
    assert "REPAIR REQUIRED" in llm.prompts[1]


def test_fenced_json_repairs_instead_of_failing(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([f"```json\n{_turn()}\n```", _turn()])
    turn = _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert turn.llm_calls == 2


def test_empty_content_is_protocol_not_transport(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat(["", ""])
    with pytest.raises(ModelProtocolError) as caught:
        _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert getattr(caught.value, "llm_calls", None) == 2
    assert len(llm.prompts) == 2


def test_transport_failure_gets_no_repair(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([RuntimeError("provider down"), _turn()])
    with pytest.raises(ModelGatewayError) as caught:
        _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert not isinstance(caught.value, ModelProtocolError)
    assert len(llm.prompts) == 1


def test_remaining_budget_is_passed_and_exhaustion_blocks_repair(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat(["not json", _turn()])
    turn = _gateway(llm).decide(
        goal="Grade 8", history=[], plan=None, timeout=5.0)
    assert turn.llm_calls == 2
    assert len(llm.timeouts) == 2
    assert all(value is not None and value > 0 for value in llm.timeouts)
    assert llm.timeouts[0] <= 5.0

    llm = FakeChat(["not json", _turn()])
    with pytest.raises(ModelGatewayError):
        _gateway(llm).decide(
            goal="Grade 8", history=[], plan=None, timeout=0)
    assert llm.prompts == []


def test_reasoning_text_is_never_used_as_the_decision(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")

    class ReasoningOnly(FakeChat):
        def chat(self, system, user, *, timeout=None):
            self.prompts.append(user)
            self.timeouts.append(timeout)
            return {
                "content": "",
                "reasoning_content": _turn(),
                "reasoning_length": len(_turn()),
                "finish_reason": "stop",
            }

    llm = ReasoningOnly([])
    with pytest.raises(ModelProtocolError):
        _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert len(llm.prompts) == 2


def test_chat_json_only_double_still_works(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")

    class ChatJsonOnly:
        has_api_key = True
        external_allowed = True

        def __init__(self):
            self.calls = 0

        def chat_json(self, system, user, **kwargs):
            self.calls += 1
            raw = json.loads(_turn())
            return raw

    llm = ChatJsonOnly()
    turn = _gateway(llm).decide(goal="Grade 8", history=[], plan=None)
    assert turn.llm_calls == 1
    assert llm.calls == 1


def test_prompt_exposes_exact_evidence_ids_for_grounded_findings(monkeypatch):
    """A finding can only cite an id the model has actually seen.

    The old prompt exposed only ``evidence_count``/``evidence_kinds``; the
    model could not copy a real id into ``findings[].evidence_ids`` and every
    synthesis failed grounding. The catalogue must carry exact ids.
    """
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    history = [{
        "step_no": 2,
        "tool": "attendance.classify",
        "status": "EXECUTED",
        "observation": {"summary": "One student is at the Day 3 stage."},
        "evidence": [{
            "id": "attendance:stage:1",
            "kind": "attendance_stage",
            "summary": "One student reached the Day 3 stage.",
        }],
    }]
    _gateway(llm).decide(goal="Grade 8 attendance", history=history, plan=None)
    prompt = llm.prompts[0]
    assert "EVIDENCE CATALOGUE" in prompt
    assert "attendance:stage:1" in prompt
    assert "One student reached the Day 3 stage." in prompt
    assert "do not repeat them" in prompt


def test_grounding_repair_is_marked_in_the_prompt(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    _gateway(llm).decide(
        goal="Grade 8 attendance", history=[], plan=None,
        repair="finding[1] names domain 'attendance' but cites no evidence.",
    )
    assert "REPAIR REQUIRED" in llm.prompts[0]
    assert "names domain 'attendance'" in llm.prompts[0]


def test_failed_tool_reason_reaches_the_model(monkeypatch):
    """A refusal reason is the next decision's input, not hidden metadata."""
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    _gateway(llm).decide(
        goal="Grade 8 attendance this month",
        history=[{
            "step_no": 3, "tool": "attendance.classify", "status": "REFUSED",
            "error_code": "NO_EVIDENCE",
            "error_detail": (
                "No unexcused absences in the requested cohort in "
                "2026-12-01..2026-12-04. Omit since/until to scan all "
                "recorded attendance, or widen the window; do not repeat "
                "the same arguments."
            ),
            "observation": {}, "evidence": [],
        }],
        plan=None,
    )
    assert "No unexcused absences" in llm.prompts[0]
    assert "Omit since/until" in llm.prompts[0]


def test_evidence_catalogue_exposes_domain_coverage(monkeypatch):
    """The model must see which domains its evidence actually covers."""
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    _gateway(llm).decide(
        goal="Leadership brief",
        history=[{
            "step_no": 2, "tool": "overview.brief", "status": "EXECUTED",
            "observation": {"summary": "Morning brief"},
            "evidence": [{
                "id": "overview:2026-12-04",
                "kind": "overview",
                "source": "morning_brief+audit_log",
                "domains": ["SEN", "Grading", "Families"],
            }],
        }],
        plan=None,
    )
    assert '"domains": "SEN, Grading, Families"' in llm.prompts[0]
    assert "do not write a finding about a domain absent" in llm.prompts[0]


def test_prompt_states_domains_with_evidence(monkeypatch):
    """The model gets the verifier's exact domain coverage, not a guess."""
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeChat([_turn()])
    _gateway(llm).decide(
        goal="How many active students?",
        history=[{
            "step_no": 2, "tool": "roster.query", "status": "EXECUTED",
            "observation": {"summary": "120 active students"},
            "evidence": [{
                "id": "roster:school:120",
                "kind": "roster_count",
                "source": "postgres.roster",
                "count": 120,
            }],
        }],
        plan=None,
    )
    prompt = llm.prompts[0]
    assert "DOMAINS WITH EVIDENCE: roster" in prompt
    assert "To note an unread source, put it in gaps" in prompt


def test_gateway_drives_the_real_client_and_keeps_the_request_id(monkeypatch):
    """The provider envelope must survive the gateway, not just the client.

    A raw client test can pass while the gateway drops the request id, which is
    the one field needed to trace a judge failure back to the provider.
    """
    import json

    import llm_client

    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENROUTER_MODEL", "anthropic/claude-opus-5.5")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "anthropic/claude-opus-5.5")
    monkeypatch.setenv("MSOE_MODEL_REASONING", "anthropic/claude-opus-5.5")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")

    class FakeResponse:
        headers = {"X-Request-Id": "gen-e2e-789"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({
                "id": "gen-body",
                "model": "anthropic/claude-opus-5.5",
                "choices": [{
                    "message": {"content": _turn()},
                    "finish_reason": "stop",
                }],
                "usage": {"total_tokens": 42},
            }).encode()

    def fake_urlopen(request, timeout=None):
        return FakeResponse()

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)
    client = llm_client.LLMClient()

    turn = _gateway(client).decide(goal="Grade 8", history=[], plan=None)

    assert turn.llm_calls == 1
    assert turn.decision["action"]["name"] == "roster.query"
    assert client.status()["last_request_id"] == "gen-e2e-789"
    assert client.status()["last_model"] == "anthropic/claude-opus-5.5"
