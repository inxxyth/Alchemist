"""Production chat routing must reach the real agent loop.

These tests deliberately call `_execute_run`, not AgentRuntime directly.  The
old test suite could stay green while production still installed a keyword
planner; this file closes that gap without a provider or a database write.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alan import chat_service


class RuntimeSpy:
    instances: list["RuntimeSpy"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.runs: list[tuple[str, dict]] = []
        RuntimeSpy.instances.append(self)

    def run(self, goal, **kwargs):
        self.runs.append((goal, kwargs))
        return {"status": "SUCCEEDED", "outcome": {"answer": "ok"}}


class OrchestratorSpy:
    def __init__(self, **kwargs):  # pragma: no cover - must not be constructed
        raise AssertionError("fixed orchestrator must not run in agentic mode")


def _route(*, intent="roster", steps=None, refusal_code=None):
    return SimpleNamespace(
        intent=intent,
        steps=list(steps or []),
        refusal_code=refusal_code,
        refusal_reason=refusal_code or "",
    )


def _execute(monkeypatch, *, mode="chat", routed=None):
    RuntimeSpy.instances = []
    monkeypatch.setattr(chat_service, "AgentRuntime", RuntimeSpy)
    monkeypatch.setattr(chat_service, "AlanOrchestrator", OrchestratorSpy)
    monkeypatch.setattr(chat_service, "plan_subagent_tasks",
                        lambda *args, **kwargs: [])
    runs = iter([
        {"status": "PLANNING"},
        {"status": "SUCCEEDED", "outcome": {"answer": "ok"}},
    ])
    monkeypatch.setattr(chat_service.trace, "get_run",
                        lambda run_id: next(runs, {"status": "SUCCEEDED"}))
    monkeypatch.setattr(chat_service.trace, "close_thread_connection",
                        lambda: None)
    monkeypatch.setattr(chat_service, "_persist_answer", lambda *args: None)
    monkeypatch.setattr(chat_service.goal_service, "sync_from_run",
                        lambda **kwargs: None)
    chat_service._execute_run(
        run_id="run-production",
        thread_id="thread-production",
        school_id="school-production",
        actor="principal",
        role="principal",
        permissions=frozenset({"dashboard", "compliance"}),
        goal="How many active students are in Grade 8?",
        routed=routed or _route(),
        cancel_event=None,
        services=SimpleNamespace(),
        goal_id=None,
        mode=mode,
    )
    return RuntimeSpy.instances


def test_agentic_recognised_route_skips_keyword_planner(monkeypatch):
    monkeypatch.setattr(chat_service, "execution_mode", lambda: "agentic")
    instances = _execute(monkeypatch)
    assert len(instances) == 1
    runtime = instances[0]
    assert runtime.kwargs["force_agentic"] is True
    assert runtime.kwargs["planner"] is None
    assert runtime.runs[0][1]["intent"] is None


def test_agentic_multi_part_goal_skips_fixed_orchestrator(monkeypatch):
    monkeypatch.setattr(chat_service, "execution_mode", lambda: "agentic")
    instances = _execute(
        monkeypatch,
        routed=_route(intent="unknown", steps=[]),
    )
    assert len(instances) == 1
    assert instances[0].kwargs["force_agentic"] is True


def test_agentic_no_evidence_route_is_not_a_pre_model_refusal(monkeypatch):
    monkeypatch.setattr(chat_service, "execution_mode", lambda: "agentic")
    refused: list[tuple] = []
    monkeypatch.setattr(chat_service.trace, "refuse",
                        lambda *args: refused.append(args))
    instances = _execute(
        monkeypatch,
        routed=_route(intent="unknown", steps=[], refusal_code="NO_EVIDENCE"),
    )
    assert instances, "NO_EVIDENCE may not suppress the model path"
    assert refused == []


def test_hard_safety_refusal_runs_no_model(monkeypatch):
    monkeypatch.setattr(chat_service, "execution_mode", lambda: "agentic")
    refused: list[tuple] = []
    monkeypatch.setattr(chat_service.trace, "refuse",
                        lambda *args: refused.append(args))
    instances = _execute(
        monkeypatch,
        routed=_route(steps=[], refusal_code="SEND_REQUIRES_APPROVAL"),
    )
    assert instances == []
    assert refused and refused[0][1] == "SEND_REQUIRES_APPROVAL"


def test_deterministic_mode_keeps_offline_read_only_path(monkeypatch):
    monkeypatch.setattr(chat_service, "execution_mode", lambda: "deterministic")
    sentinel = object()
    monkeypatch.setattr(
        chat_service.ReadOnlyPlanner, "from_route",
        classmethod(lambda cls, routed: sentinel),
    )
    instances = _execute(
        monkeypatch,
        routed=_route(intent="roster", steps=[SimpleNamespace()]),
    )
    assert len(instances) == 1
    runtime = instances[0]
    assert runtime.kwargs["planner"] is sentinel
    assert runtime.kwargs.get("force_agentic") is not True


def test_run_budget_env_is_bounded(monkeypatch):
    monkeypatch.setenv("MSOE_ALAN_CHAT_MAX_TOOLS", "0")
    monkeypatch.setenv("MSOE_ALAN_COWORK_MAX_TOOLS", "999")
    monkeypatch.setenv("MSOE_ALAN_MAX_MODEL_CALLS", "5")
    chat = chat_service._run_budget("chat")
    cowork = chat_service._run_budget("cowork")
    assert chat.tools == 1
    assert cowork.tools == 64
    assert chat.model_calls == 5
    assert chat.deadline_s == chat_service.CHAT_RUN_DEADLINE_S


def test_bad_budget_env_falls_back_to_defaults(monkeypatch):
    monkeypatch.setenv("MSOE_ALAN_CHAT_MAX_TOOLS", "not-a-number")
    monkeypatch.setenv("MSOE_ALAN_MAX_MODEL_CALLS", "")
    budget = chat_service._run_budget("chat")
    assert budget.tools == 12
    assert budget.model_calls == 12


def test_cowork_has_its_own_model_call_budget(monkeypatch):
    monkeypatch.delenv("MSOE_ALAN_MAX_MODEL_CALLS", raising=False)
    monkeypatch.delenv("MSOE_ALAN_COWORK_MAX_MODEL_CALLS", raising=False)
    assert chat_service._run_budget("chat").model_calls == 12
    assert chat_service._run_budget("cowork").model_calls == 18

    monkeypatch.setenv("MSOE_ALAN_COWORK_MAX_MODEL_CALLS", "26")
    assert chat_service._run_budget("cowork").model_calls == 26
    assert chat_service._run_budget("chat").model_calls == 12
    assert chat_service._run_budget("cowork").deadline_s == 300

    # The global override still wins for an explicit evaluation run.
    monkeypatch.setenv("MSOE_ALAN_MAX_MODEL_CALLS", "18")
    assert chat_service._run_budget("chat").model_calls == 18
    assert chat_service._run_budget("cowork").model_calls == 18
