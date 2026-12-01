"""Alan Brain v2.1 Phase 3 — bounded specialist decomposition.

Pure tests: no database, no model and no network. The integration run lives in
``test_agent_tools.py`` because it needs the seeded tenant.
"""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest

from agent import policy
from agent.orchestrator import (
    MAX_AGENTS,
    PLANS,
    SPECIALISTS,
    FixedPlanPlanner,
    plan_subagent_tasks,
)
from agent.tools import TOOLS
from auth_gibbon import ALL_PERMISSIONS, ROLE_PERMISSIONS

ALL = frozenset(ALL_PERMISSIONS)


def _names(tasks) -> list[str]:
    return [task.spec.name for task in tasks]


def test_generic_leadership_brief_dispatches_three_specialists() -> None:
    tasks = plan_subagent_tasks("Give me the leadership brief for tomorrow.", ALL)
    assert _names(tasks) == ["data", "clinic", "ops"]
    assert len(tasks) <= MAX_AGENTS
    assert all(task.steps for task in tasks)


def test_multi_domain_broad_goal_keeps_the_three_agent_cap() -> None:
    tasks = plan_subagent_tasks(
        "Prepare next week across attendance, clinic, staffing, grading and "
        "communications.", ALL)
    assert len(tasks) == MAX_AGENTS
    assert _names(tasks) == ["data", "clinic", "ops"]


def test_focused_question_stays_single_agent() -> None:
    assert plan_subagent_tasks(
        "How many students visited the clinic this week?", ALL) == []
    assert plan_subagent_tasks(
        "Which students are repeat clinic visitors, and what does policy say?",
        ALL) == []
    # "leadership" is an audience/channel word, not a cross-domain request.
    assert plan_subagent_tasks(
        "For the leadership meeting, How many students visited the clinic "
        "this week?", ALL) == []
    assert plan_subagent_tasks(
        "Draft a Teams message to the leadership channel about the clinic "
        "pattern.", ALL) == []
    assert plan_subagent_tasks(
        "Prepare the meeting brief from my calendar and the Grade 9 channel.",
        ALL) == []


def test_grading_queue_question_is_not_hijacked_by_approvals() -> None:
    from agent.policy import classify_intent

    assert classify_intent(
        "What is waiting in the grading moderation queue?") == "grading"
    assert classify_intent(
        "What is waiting for approval?") == "approvals"


def test_parent_plan_question_is_not_turned_into_reads() -> None:
    # The chat router excludes parent_plan before dispatch; the decomposition
    # itself must also not pretend a staging goal is a read-only brief.
    tasks = plan_subagent_tasks(
        "Prepare a parent communication plan for the attendance concerns.", ALL)
    assert "comms" not in _names(tasks)


def test_permissions_trim_specialists_and_steps() -> None:
    nurse = frozenset(ROLE_PERMISSIONS["nurse"])
    tasks = plan_subagent_tasks("Give me the leadership brief for tomorrow.", nurse)
    names = _names(tasks)
    assert "clinic" in names
    assert "ops" not in names  # leave/coverage/cover need executive/substitutes
    for task in tasks:
        for step in task.steps:
            assert TOOLS[step["tool"]].permission in nurse


def test_a_role_with_no_domain_reads_gets_no_dispatch() -> None:
    guest = frozenset(ROLE_PERMISSIONS["guest"])
    assert plan_subagent_tasks("Give me the leadership brief for tomorrow.", guest) == []


def test_every_specialist_tool_is_a_real_read() -> None:
    for name, spec in SPECIALISTS.items():
        assert spec.tool_names
        for tool_name in spec.tool_names:
            assert tool_name in TOOLS, (name, tool_name)
            assert TOOLS[tool_name].effect == "read", (name, tool_name)
    for name, steps in PLANS.items():
        assert steps, name
        for step in steps:
            assert TOOLS[step["tool"]].effect == "read", (name, step["tool"])


def test_fixed_plan_planner_rejects_a_propose_tool() -> None:
    with pytest.raises(policy.AgentGuardrailError):
        FixedPlanPlanner(({"tool": "notification.draft", "args": {}},))
    with pytest.raises(policy.AgentGuardrailError):
        FixedPlanPlanner(({"tool": "does.not.exist", "args": {}},))


def test_fixed_plan_planner_composes_only_executed_summaries() -> None:
    planner = FixedPlanPlanner((
        {"tool": "roster.query", "args": {}},
        {"tool": "clinic.visits.summary", "args": {"window": "this_week"}},
    ))
    first = planner.first_plan("brief", [])
    assert first.done is False
    assert first.next["tool"] == "roster.query"
    history = [
        {"tool": "roster.query", "status": "EXECUTED",
         "observation": {"summary": "2 active student(s)."}, "evidence": []},
        {"tool": "clinic.visits.summary", "status": "EXECUTED",
         "observation": {"summary": "0 clinic visits."}, "evidence": []},
    ]
    planner.next_step(history, {})
    planner.next_step(history, {})
    final = planner.next_step(history, {})
    assert final.done is True
    assert final.answer == "2 active student(s). 0 clinic visits."
