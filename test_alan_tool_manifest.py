"""ALAN-1 Day 1 — the native-tool manifest is complete and cannot hide a write.

The Day 1 gate says every service has a tool with a permission, an effect and an
evidence contract. These tests make that falsifiable: delete a service's tools
or a tool's evidence in a fixture and the validator must complain.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

import agent.tools as agent_tools
import auth_gibbon
from alan import tool_manifest as m

# The service table from PLAN.md §4.3, frozen here so a rename cannot silently
# drop a service from the manifest.  Attendance is the 20th area.
PLAN_SERVICES = {
    "roster", "compliance", "curriculum", "substitutes", "executive", "clinic",
    "grading", "sen", "portal", "comms", "approvals", "timetable", "sports",
    "connectors", "voice", "artifacts", "memory", "worklog", "dashboard",
    "attendance",
}


def test_manifest_validates_clean() -> None:
    assert m.validate_manifest() == []


def test_manifest_matches_the_live_agent_tool_registry() -> None:
    problems = m.validate_manifest(agent_tools=agent_tools.TOOLS)
    assert problems == [], problems


def test_every_plan_service_has_at_least_one_tool() -> None:
    covered = {service.key for service in m.SERVICES}
    assert covered == PLAN_SERVICES
    for service in m.SERVICES:
        assert m.tools_for_service(service.key), service.key


def test_every_tool_has_permission_effect_and_evidence() -> None:
    for contract in m.TOOLS:
        assert contract.permission in auth_gibbon.ALL_PERMISSIONS, contract.name
        assert contract.effect in ("read", "propose"), contract.name
        assert contract.evidence, contract.name
        assert set(contract.evidence) <= m.EVIDENCE_KEYS, contract.name
        assert "as_of" in contract.evidence, contract.name


def test_there_is_no_write_or_direct_action_tool() -> None:
    assert "write" not in m.TOOL_EFFECTS
    for contract in m.TOOLS:
        assert contract.effect != "write"
        final = contract.name.rsplit(".", 1)[-1].lower()
        assert final not in m.FORBIDDEN_ACTIONS, contract.name


def test_propose_tools_stage_a_known_action_or_declare_their_day() -> None:
    for contract in m.TOOLS:
        if contract.effect != "propose":
            assert contract.stage_action is None, contract.name
            continue
        if contract.stage_action:
            assert contract.stage_action in m.STAGE_ACTIONS, contract.name
        else:
            assert contract.pending_day, contract.name


def test_tool_names_are_namespaced_and_unique() -> None:
    pattern = re.compile(r"^[a-z0-9]+\.[a-z0-9_]+(\.[a-z0-9_]+)*$")
    names = [contract.name for contract in m.TOOLS]
    assert len(names) == len(set(names))
    for name in names:
        assert pattern.match(name), name


def test_every_implemented_tool_exists_in_agent_tools() -> None:
    implemented = {c.name for c in m.TOOLS if c.implemented}
    assert implemented == set(agent_tools.TOOLS)


def test_validator_catches_a_service_without_a_tool(monkeypatch) -> None:
    # Drop the whole voice service and expect the completeness rule to fire.
    monkeypatch.setattr(
        m, "TOOLS", tuple(c for c in m.TOOLS if c.service != "voice")
    )
    problems = m.validate_manifest()
    assert any("voice" in problem and "no tool entry" in problem for problem in problems)


def test_validator_catches_a_missing_evidence_contract(monkeypatch) -> None:
    broken = tuple(
        replace(c, evidence=()) if c.name == "roster.query" else c for c in m.TOOLS
    )
    monkeypatch.setattr(m, "TOOLS", broken)
    problems = m.validate_manifest()
    assert any("roster.query" in problem and "no evidence contract" in problem for problem in problems)


def test_validator_catches_a_direct_send_tool(monkeypatch) -> None:
    direct = replace(
        m.tool("connector.gmail.stage_send"),
        name="connector.gmail.send",
        stage_action="SEND_PARENT_NOTIFICATION",
    )
    monkeypatch.setattr(
        m, "TOOLS", tuple(direct if c.name == "connector.gmail.stage_send" else c for c in m.TOOLS)
    )
    problems = m.validate_manifest()
    assert any("direct action" in problem for problem in problems)


def test_validator_catches_permission_drift(monkeypatch) -> None:
    drifted = replace(m.tool("roster.query"), permission="not-a-permission")
    monkeypatch.setattr(
        m, "TOOLS", tuple(drifted if c.name == "roster.query" else c for c in m.TOOLS)
    )
    problems = m.validate_manifest()
    assert any("not registered" in problem for problem in problems)


def test_validator_catches_a_missing_agent_tool(monkeypatch) -> None:
    reduced = {k: v for k, v in agent_tools.TOOLS.items() if k != "clinic.timeline"}
    problems = m.validate_manifest(agent_tools=reduced)
    assert any("clinic.timeline" in problem for problem in problems)


def test_every_stage_action_exists_in_the_approval_path() -> None:
    """An action may only be promised if a ``stage(...)`` call can receive it.

    Most actions are staged as a literal. A few are staged through a module
    constant or a mapping; those are listed explicitly with the line that binds
    the value, so this test cannot be satisfied by an unrelated string.
    """
    sources = {
        name: Path(name).read_text(encoding="utf-8")
        for name in (
            "main.py", "agent/tools.py", "attendance_comms.py",
            "family_inbox.py", "clinic_service.py", "grading_engine.py",
        )
    }
    variable_staged = {
        "SEND_FAMILY_DIGEST": ("family_inbox.py", 'DIGEST_ACTION = "SEND_FAMILY_DIGEST"'),
        "PUBLISH_GRADING_RESULT": ("grading_engine.py", 'PUBLISH_ACTION = "PUBLISH_GRADING_RESULT"'),
        "SYNC_VERIFIED_GRADES": ("agent/tools.py", '"SYNC_VERIFIED_GRADES"'),
        "SYNC_ATTENDANCE": ("agent/tools.py", '"SYNC_ATTENDANCE"'),
        "SEND_PARENT_NOTIFICATION": ("attendance_comms.py", 'ACTION = "SEND_PARENT_NOTIFICATION"'),
    }
    for action in m.STAGE_ACTIONS:
        direct = re.compile(r"\.stage\(\s*[\"']" + re.escape(action) + r"[\"']")
        found = any(direct.search(body) for body in sources.values())
        if action in variable_staged:
            filename, binding = variable_staged[action]
            found = found or binding in sources[filename]
        assert found, f"{action} is not staged by any approval-path call"


def test_audit_detail_strings_are_not_stage_actions() -> None:
    assert "PUBLISH_STAGED" not in m.STAGE_ACTIONS
    assert "UPDATE_SCHEDULE" not in m.STAGE_ACTIONS


def test_summary_reports_the_shape() -> None:
    data = m.summary()
    assert data["services"] == len(PLAN_SERVICES)
    assert data["tools"] == len(m.TOOLS)
    assert sum(data["effects"].values()) == len(m.TOOLS)
    assert data["effects"]["read"] + data["effects"]["propose"] == len(m.TOOLS)
