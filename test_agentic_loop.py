"""Iterative Alan agent loop: gateway contract and real runtime integration."""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest

import main
from agent import AgentRuntime
from agent.agentic_loop import AgenticPlanner, execution_mode
from agent.model_gateway import (
    ModelGateway,
    ModelGatewayError,
    ModelProtocolError,
)
from agent.schema import AgentServices
from alan.ddl import PG_CONFIG


def _tool_turn(tool: str, args: dict, *, plan: list[dict] | None = None,
               summary: str = "Checking the school record.") -> dict:
    return {
        "public_summary": summary,
        "plan": {
            "version": 1,
            "revision_reason": None,
            "tasks": plan or [
                {"id": "read", "title": "Read the school record",
                 "status": "active", "depends_on": []},
            ],
        },
        "action": {"kind": "tool", "name": tool, "args": args,
                   "call_id": "call-1"},
    }


def _finish_turn(answer: str, *, plan: list[dict] | None = None,
                 findings: list[dict] | None = None,
                 revision_reason: str | None = None) -> dict:
    return {
        "public_summary": "The evidence is sufficient.",
        "plan": {
            "version": 2,
            "revision_reason": revision_reason,
            "tasks": plan or [
                {"id": "read", "title": "Read the school record",
                 "status": "completed", "depends_on": []},
            ],
        },
        "action": {
            "kind": "finish",
            "result": {
                "completion": "complete",
                "answer": answer,
                "findings": findings or [],
                "interpretations": [],
                "recommendations": [],
                "assumptions": [],
                "gaps": [],
                "artifact_ids": [],
                "proposal_ids": [],
                "follow_ups": [],
            },
        },
    }


class FakeLLM:
    """Deterministic provider double that records the prompts it receives."""

    has_api_key = True
    external_allowed = True

    def __init__(self, responses: list[dict]):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.calls = 0

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        self.calls += 1
        self.prompts.append(str(user_prompt))
        if not self.responses:
            raise RuntimeError("no scripted model response")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _gateway(llm: FakeLLM) -> ModelGateway:
    return ModelGateway(
        llm,
        permissions=frozenset({"dashboard", "compliance"}),
        catalogue=[{
            "name": "roster.query",
            "summary": "Count active students",
            "params": {"type": "object"},
            "permission": "dashboard",
            "effect": "read",
        }],
    )


def test_gateway_normalises_tool_and_hides_private_thought(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    llm = FakeLLM([{
        "thought": "PRIVATE CHAIN OF THOUGHT",
        "public_summary": "Checking the roster.",
        "plan": {"tasks": [{
            "id": "roster", "title": "Count Grade 8",
            "status": "active", "depends_on": [],
        }]},
        "action": {"kind": "tool", "name": "roster.query",
                   "args": {"grades": [8]}},
    }])
    turn = _gateway(llm).decide(goal="How many Grade 8 students?",
                                history=[], plan=None)
    assert turn.decision["action"]["kind"] == "tool"
    assert turn.decision["action"]["name"] == "roster.query"
    assert turn.decision["plan"]["version"] == 1
    assert "PRIVATE CHAIN OF THOUGHT" not in str(turn.decision)
    assert "PRIVATE CHAIN OF THOUGHT" not in llm.prompts[0]


def test_gateway_repairs_one_malformed_response(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    invalid = {"public_summary": "Working", "plan": {"tasks": []},
               "action": {"kind": "tool", "name": "", "args": {}}}
    llm = FakeLLM([invalid, _tool_turn("roster.query", {"grades": [7]})])
    turn = _gateway(llm).decide(goal="Roster", history=[], plan=None)
    assert turn.llm_calls == 2
    assert turn.decision["action"]["name"] == "roster.query"
    assert "REPAIR REQUIRED" in llm.prompts[1]


def test_gateway_refuses_after_two_malformed_responses(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    bad = {"public_summary": "Working", "plan": {"tasks": []},
           "action": {"kind": "tool", "name": "", "args": {}}}
    with pytest.raises(ModelProtocolError):
        _gateway(FakeLLM([bad, bad])).decide(
            goal="Roster", history=[], plan=None)


def test_meta_tool_evidence_cannot_satisfy_an_agentic_answer():
    from agent import policy
    assert policy.has_domain_evidence([]) is False
    assert policy.has_domain_evidence([{
        "status": "EXECUTED", "evidence": [{"kind": "school_catalog", "id": "x"}],
    }]) is False
    assert policy.has_domain_evidence([{
        "status": "EXECUTED", "evidence": [{"kind": "roster_count", "id": "r"}],
    }]) is True


def test_gateway_is_unavailable_when_external_inference_is_off(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    gateway = _gateway(FakeLLM([]))
    assert gateway.available() is False
    with pytest.raises(ModelGatewayError):
        gateway.decide(goal="Roster", history=[], plan=None)


def test_agentic_planner_revises_after_observation(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    changed_plan = [
        {"id": "roster", "title": "Read the roster",
         "status": "completed", "depends_on": []},
        {"id": "policy", "title": "Check the governing policy",
         "status": "active", "depends_on": ["roster"]},
    ]
    llm = FakeLLM([
        _tool_turn("roster.query", {"grades": [7]}),
        _finish_turn(
            "Grade 7 has 1 active student.",
            plan=changed_plan,
            findings=[{"text": "Grade 7 has one active student.",
                       "evidence_ids": ["roster_count"]}],
            revision_reason="The roster result requires a policy check.",
        ),
    ])
    planner = AgenticPlanner(
        "Help me prepare for Grade 7",
        _gateway(llm),
        permissions=frozenset({"dashboard", "compliance"}),
    )
    first = planner.first_plan("Help me prepare for Grade 7", [])
    assert first.done is False
    assert first.next["tool"] == "roster.query"
    # AgentRuntime caches the first decision and asks next_step for it once.
    pending = planner.next_step([], {})
    assert pending.next["tool"] == "roster.query"
    assert llm.calls == 1
    second = planner.next_step([{
        "step_no": 1, "tool": "roster.query", "status": "EXECUTED",
        "observation": {"summary": "Grade 7 has 1 active student."},
        "evidence": [{"kind": "roster_count", "id": "roster:7"}],
    }], {})
    assert llm.calls == 2
    assert second.done is True
    assert second.result["answer"] == "Grade 7 has 1 active student."
    assert second.revised_plan is not None
    assert second.plan[1]["title"] == "Check the governing policy"


# ---------------------------------------------------------------------------
# Real runtime and tool integration
# ---------------------------------------------------------------------------


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


@pytest.fixture()
def agentic_tenant(monkeypatch):
    sid = f"agentic_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("MSOE_ALAN_EXECUTION_MODE", "agentic")
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name,
                     gender, grade_level, curriculum_track, school_name,
                     emirate, nationality, parent_full_name, parent_email,
                     parent_phone, vaccination_status, enrollment_date,
                     is_active)
                VALUES (%s,%s,'Agentic','Probe','F',7,'British','Test School',
                        'Dubai','UAE','Synthetic Parent',
                        'synthetic.parent@example.test','+971500000199',
                        'up_to_date',DATE '2025-09-01',TRUE)
                """,
                (sid, f"AGENTIC-{sid[-6:]}"),
            )
        conn.commit()
    finally:
        conn.close()
    try:
        yield sid
    finally:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM agent_runs WHERE school_id=%s", (sid,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (sid,))
            conn.commit()
        finally:
            conn.close()


def test_runtime_uses_real_tool_and_evidence_then_finishes(agentic_tenant):
    sid = agentic_tenant
    llm = FakeLLM([
        _tool_turn("roster.query", {"grades": [7]},
                   summary="Reading the Grade 7 roster."),
        _finish_turn(
            "Grade 7 has 1 active student.",
            plan=[
                {"id": "roster", "title": "Read the roster",
                 "status": "completed", "depends_on": []},
                {"id": "policy", "title": "Check the policy context",
                 "status": "active", "depends_on": ["roster"]},
            ],
            findings=[{"text": "Grade 7 has one active student.",
                       "evidence_ids": ["roster:7"]}],
            revision_reason="The roster result changed the next step.",
        ),
    ])
    services = SimpleNamespace(
        pg_cursor=main.get_pg_cursor,
        neo4j_session=main.neo4j_session,
        approval_store=main.approval_store,
        outbox=main.action_outbox_store,
        llm=llm,
    )
    assert execution_mode() == "agentic"
    runtime = AgentRuntime(
        services=services,
        school_id=sid,
        actor="agentic_test",
        role="service",
        permissions=frozenset({"dashboard", "compliance"}),
        max_steps=4,
        max_llm_calls=6,
        deadline_s=15.0,
    )
    run = runtime.run("Help me prepare the Grade 7 check-in")
    assert run["status"] == "SUCCEEDED", (run.get("refusal_reason"), run)
    assert run["plan_version"] == 2
    assert run["steps_used"] == 1
    assert run["outcome"]["completion"] == "complete"
    assert run["outcome"]["findings"][0]["text"].startswith("Grade 7")
    assert any(step["phase"] == "REVISE" for step in run["steps"])
    assert any(step["tool"] == "roster.query" and step["phase"] == "ACT"
               for step in run["steps"])
    # The second prompt contains the executed observation, proving the model
    # received evidence between decisions.
    assert "roster.query" in llm.prompts[-1]
    assert "active student" in llm.prompts[-1]
    assert '"student_count": 1' in llm.prompts[-1]
