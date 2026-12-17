"""Skill slash commands: list, activate with security tests, use in Ask/Work."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from typing import Any, Mapping, Optional

import pytest

from agent_core.skill_commands import SkillCommandService
from agent_core.workspace import (
    Citation,
    Message,
    Source,
    Thread,
    ThreadMode,
    ToolTrace,
)
from alan_platform.tenancy import TenantViolation
from domain_engines.investigation.ai_planner import (
    DEFAULT_PLANNER_MODEL,
    investigate_with_ai,
)
from domain_engines.investigation.ask_agent import ask_with_ai
from domain_engines.investigation.work_agent import work_with_ai
from domain_engines.skills.engine import (
    SkillEngine,
    SkillRegistry,
    validate_skill_package,
)
from domain_engines.skills.p0 import P0_SKILLS
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel


def _stack(seed_all=True):
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    registry = SkillRegistry(audit=audit, clock=clock)
    engine = SkillEngine(registry=registry, audit=audit, clock=clock)
    principal = make_actor(roles=("principal",))
    if seed_all:
        for package in P0_SKILLS:
            registry.register(principal, package, now=clock())
    service = SkillCommandService(
        registry=registry, engine=engine, audit=audit, clock=clock
    )
    return clock, audit, approvals, dispatcher, registry, engine, service, principal


def _thread(actor, *, verified=True):
    return Thread(
        thread_id="thr_slash_001",
        group_id=actor.group_id,
        school_id=actor.school_id,
        owner_actor_id=actor.actor_id,
        mode=ThreadMode.WORK,
        title="Verified attendance thread",
        project_id=None,
        messages=(
            Message(
                message_id="msg_1",
                role="assistant",
                content="Attendance summary with verified citations.",
                citations=(
                    Citation(source="metrics_registry", revision="attendance_rate@1.0"),)
                if verified
                else (),
                evidence_ids=("ev_000001",) if verified else (),
                tool_trace=(
                    ToolTrace(tool_name="metrics.query", kind="read"),
                )
                if verified
                else (),
                created_at=AS_OF.isoformat(),
            ),
        ),
        outputs=(),
        sources=(
            Source(
                source_id="src_1",
                kind="metrics_registry",
                ref="attendance_rate@1.0",
                title="Attendance rate definition",
                as_of=AS_OF.isoformat(),
            ),
        )
        if verified
        else (),
        approval_ids=(),
        created_at=AS_OF.isoformat(),
        updated_at=AS_OF.isoformat(),
    )


def _tool_call(call_id: str, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def _response(
    *tools: dict[str, Any], content: Optional[str] = None, model: str = DEFAULT_PLANNER_MODEL
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content or ""}
    if tools:
        message["tool_calls"] = list(tools)
    return {
        "id": "gen-test",
        "model": model,
        "choices": [
            {"index": 0, "message": message, "finish_reason": "tool_calls" if tools else "stop"}
        ],
    }


class ScriptedTransport:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def send(self, payload: Mapping[str, Any], *, timeout: Optional[float] = None) -> Mapping[str, Any]:
        self.payloads.append(copy.deepcopy(dict(payload)))
        assert len(self.payloads) <= len(self.responses), "agent exceeded scripted turns"
        return self.responses[len(self.payloads) - 1]


def test_skills_slash_commands_list_activate_run_and_audit():
    clock, audit, approvals, dispatcher, registry, engine, service, principal = _stack()
    teacher = make_actor(roles=("teacher",))

    listed = service.handle(principal, "/skills", mode="ask", now=clock())
    assert listed.handled and listed.kind == "skill_list"
    assert len(listed.skills) == 10
    assert all(item["status"] == "draft" and not item["active"] for item in listed.skills)
    assert all(item["validation"]["valid"] for item in listed.skills)
    assert any(
        item["skill_id"] == "attendance.daily_brief"
        and item["activate_command"] == "/skill activate attendance.daily_brief"
        and item["slash_command"] == "/attendance.daily_brief"
        for item in listed.skills
    )
    info = service.handle(principal, "/skill info attendance.daily_brief", mode="ask", now=clock())
    assert info.kind == "skill_info"
    assert "draft" in info.message and "Security scan: passed" in info.message
    assert "6/6" in info.message
    assert info.skill is not None and info.skill["ready_to_activate"] is True

    # Activation is refused for roles without skill authority, with plain language.
    denied = service.handle(
        teacher,
        "/skill activate attendance.daily_brief",
        mode="ask",
        now=clock(),
    )
    assert denied.kind == "refused" and denied.refusal is not None
    assert denied.refusal.code == "ACL_DENIED"
    assert "ACL_DENIED" not in denied.message
    assert "principal" in denied.message.lower()
    assert registry.get(principal, "attendance.daily_brief").status == "draft"

    # Activate a draft with one simple slash command; security tests + evals run first.
    activated = service.handle(
        principal,
        "/skill activate attendance.daily_brief",
        mode="work",
        now=clock(),
    )
    assert activated.kind == "skill_activated" and activated.refusal is None
    assert activated.skill is not None and activated.skill["active"] is True
    assert activated.skill["status"] == "active"
    assert "now active" in activated.message
    assert "Security scan passed" in activated.message
    assert "6/6 eval cases passed" in activated.message
    record = registry.get(principal, "attendance.daily_brief")
    assert record.status == "active" and record.package.activated is True
    promoted_events = [e for e in audit.events() if e.event_type == "skill.promoted"]
    assert len(promoted_events) == 2
    activation_events = [
        e for e in audit.events() if e.event_type == "skill.command.activated"
    ]
    assert len(activation_events) == 1
    assert activation_events[0].payload["channel"] == "ask_work_slash_command"
    assert activation_events[0].payload["scan_findings"] == []
    assert activation_events[0].payload["eval_passed"] == 6
    assert activation_events[0].payload["approver"] == principal.actor_id

    again = service.handle(principal, "/skills activate attendance.daily_brief", mode="ask", now=clock())
    assert again.kind == "skill_activated"
    assert "already active" in again.message
    assert len([e for e in audit.events() if e.event_type == "skill.command.activated"]) == 1

    # Draft skills cannot be invoked until activated; message tells the user how.
    early = service.handle(principal, "/grades.anomaly_why grade 8", mode="ask", now=clock())
    assert early.kind == "refused" and early.refusal is not None
    assert early.refusal.code == "SKILL_INVALID"
    assert "SKILL_INVALID" not in early.message
    assert "draft" in early.message
    assert any("activate" in step for step in early.next_steps)

    # Active skills run in Ask and Work through short aliases and /skill forms.
    direct = service.handle(
        principal,
        "/attendance.daily_brief focus on section 8B today",
        mode="ask",
        now=clock(),
    )
    assert direct.kind == "skill_invoked"
    assert direct.request == "focus on section 8B today"
    assert direct.package is not None and direct.package.skill_id == "attendance.daily_brief"
    assert direct.skill is not None and direct.skill["active"] is True
    explicit = service.handle(
        principal,
        "/skill attendance.daily_brief prepare the weekly brief",
        mode="work",
        now=clock(),
    )
    assert explicit.kind == "skill_invoked"
    assert explicit.request == "prepare the weekly brief"
    assert explicit.mode == "work"
    use_form = service.handle(
        principal,
        "/skill use attendance.daily_brief compare grade 8",
        mode="ask",
        now=clock(),
    )
    assert use_form.kind == "skill_invoked"
    assert use_form.request == "compare grade 8"
    default_req = service.handle(principal, "/skill attendance.daily_brief", mode="ask", now=clock())
    assert default_req.kind == "skill_invoked"
    assert "attendance brief" in default_req.request.lower()
    assert registry.curator_report(principal, now=clock())["skills"]["attendance.daily_brief"]["usage_count"] >= 4
    assert any(e.event_type == "skill.command.invoked" for e in audit.events())

    # Unknown commands are plain refusals, never sent to the AI.
    unknown = service.handle(principal, "/not-a-command", mode="ask", now=clock())
    assert unknown.kind == "refused" and unknown.refusal is not None
    assert unknown.refusal.code == "INSUFFICIENT_DATA"
    assert "/skills" in unknown.message or "/skills" in " ".join(unknown.next_steps)
    missing = service.handle(principal, "/skill", mode="ask", now=clock())
    assert missing.kind == "refused" and missing.refusal is not None


def test_invalid_skill_cannot_activate_and_create_skill_command_makes_draft_only():
    clock, audit, approvals, dispatcher, registry, engine, service, principal = _stack(
        seed_all=False
    )
    bad = replace(
        P0_SKILLS[0],
        skill_id="custom.bad_skill",
        name="Bad skill",
        files={"notes.txt": "Contact parent@example.invalid for details"},
    )
    registry.register(principal, bad, now=clock())
    refused = service.handle(
        principal, "/skill activate custom.bad_skill", mode="ask", now=clock()
    )
    assert refused.kind == "refused" and refused.refusal is not None
    assert refused.refusal.code == "SKILL_INVALID"
    assert "SKILL_INVALID" not in refused.message
    assert "security scan" in refused.message.lower() or "evaluation checks" in refused.message.lower()
    assert refused.validation is not None
    assert refused.validation["valid"] is False
    assert refused.validation["scan_findings"]
    assert any(
        "personal or sensitive" in item for item in refused.refusal.missing
    )
    assert registry.get(principal, "custom.bad_skill").status == "draft"
    blocked_events = [
        e for e in audit.events() if e.event_type == "skill.command.activation_blocked"
    ]
    assert blocked_events and blocked_events[-1].payload["reason"] == "validation_failed"

    # /create skill refuses without verified thread context.
    no_context = service.handle(
        principal, "/create skill My helper", mode="work", now=clock()
    )
    assert no_context.kind == "refused" and no_context.refusal is not None
    assert "verified" in no_context.message.lower()
    assert not [
        r for r in registry.list(principal) if r.package.name == "My helper"
    ]
    empty_name = service.handle(principal, "/create skill", mode="ask", now=clock())
    assert empty_name.kind == "refused"

    unverified = service.handle(
        principal,
        "/create skill Unverified helper",
        mode="ask",
        verified_thread=_thread(principal, verified=False),
        now=clock(),
    )
    assert unverified.kind == "refused"
    assert any(e.event_type == "skill.command.draft_blocked" for e in audit.events())

    # /create skill creates a draft only from verified context, then activation makes it usable.
    created = service.handle(
        principal,
        "/create skill Attendance follow-up",
        mode="work",
        verified_thread=_thread(principal, verified=True),
        now=clock(),
    )
    assert created.kind == "skill_created" and created.refusal is None
    assert created.skill is not None
    skill_id = created.skill["skill_id"]
    assert created.skill["status"] == "draft" and created.skill["active"] is False
    assert "not active" in created.message
    assert created.skill["activate_command"] == f"/skill activate {skill_id}"
    draft_record = registry.get(principal, skill_id)
    assert draft_record.status == "draft"
    assert draft_record.package.activated is False and draft_record.package.scheduled is False
    assert draft_record.package.provenance["thread_id"] == "thr_slash_001"
    assert any(e.event_type == "skill.command.draft_created" for e in audit.events())

    activated = service.handle(
        principal, f"/skill activate {skill_id}", mode="work", now=clock()
    )
    assert activated.kind == "skill_activated"
    assert registry.get(principal, skill_id).status == "active"
    invoked = service.handle(
        principal, f"/{skill_id} check the latest attendance", mode="ask", now=clock()
    )
    assert invoked.kind == "skill_invoked"
    assert invoked.request == "check the latest attendance"
    assert invoked.package is not None and invoked.package.skill_id == skill_id


def test_ask_and_work_agents_use_active_skill_context_and_enforce_autonomy_ceiling():
    clock, audit, approvals, dispatcher, registry, engine, service, principal = _stack(
        seed_all=False
    )
    package = next(p for p in P0_SKILLS if p.skill_id == "attendance.daily_brief")
    registry.register(principal, package, now=clock())
    activated = service.handle(
        principal, "/skill activate attendance.daily_brief", mode="ask", now=clock()
    )
    active_package = registry.get(principal, "attendance.daily_brief").package
    assert activated.kind == "skill_activated" and active_package.status == "active"
    dataset = generate()
    draft_package = replace(active_package, status="draft")

    # Draft/inactive skill is refused before any model call.
    unused_transport = ScriptedTransport([])
    inactive = ask_with_ai(
        dataset,
        principal,
        "Check attendance",
        now=AS_OF,
        transport=unused_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=draft_package,
    )
    assert inactive.status == "refusal" and inactive.refusal is not None
    assert inactive.refusal.code == "SKILL_INVALID"
    assert unused_transport.payloads == []
    assert inactive.planner.get("skill", {}).get("skill_id") == "attendance.daily_brief"

    # Ask mode uses the active skill's procedure/checks in its system prompt and metadata.
    ask_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "finish_research_answer",
                    {
                        "answer": "Attendance in Grade 8 is lower mainly in sections 8B and 8C. The evidence cards show the verified figures.",
                        "follow_ups": ["Compare sections 8A and 8B"],
                    },
                )
            )
        ]
    )
    answer = ask_with_ai(
        dataset,
        principal,
        "Daily attendance brief for Grade 8",
        now=AS_OF,
        transport=ask_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=active_package,
    )
    assert answer.status == "answer"
    assert answer.planner["skill"]["skill_id"] == "attendance.daily_brief"
    system_prompt = ask_transport.payloads[0]["messages"][0]["content"]
    assert "ACTIVE APPROVED SKILL CONTEXT" in system_prompt
    assert "attendance.daily_brief" in system_prompt
    assert "Daily attendance brief and ladder" in system_prompt
    assert "Autonomy ceiling: L2" in system_prompt

    # Work mode enforces the skill's autonomy ceiling (L2): L3 parent send is blocked,
    # an L2 internal task is allowed and still stages through the Gate.
    work_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "w1",
                    "stage_work_action",
                    {
                        "action_type": "parent_attendance_notice",
                        "channel": "gmail",
                        "title": "Attendance notice",
                        "rationale": "Attendance fell in section 8B.",
                        "audience": "Families in the affected section",
                        "body": "An attendance notice for families.",
                    },
                )
            ),
            _response(
                _tool_call(
                    "w2",
                    "stage_work_action",
                    {
                        "action_type": "internal_task",
                        "channel": "internal",
                        "title": "Check attendance follow-up",
                        "rationale": "Attendance fell in section 8B and needs staff review.",
                        "audience": "Attendance Officer",
                        "body": "Review the attendance pattern for the most affected section.",
                    },
                )
            ),
            _response(
                _tool_call(
                    "w3",
                    "finish_work_plan",
                    {
                        "summary": "I prepared an internal attendance follow-up task for approval; the higher-autonomy external notice was not staged.",
                        "steps": ["Reviewed skill autonomy ceiling", "Staged internal follow-up task"],
                        "follow_ups": [],
                    },
                )
            ),
        ]
    )
    work = work_with_ai(
        dataset,
        principal,
        "Prepare attendance follow-up for the most affected section",
        now=AS_OF,
        approvals=approvals,
        transport=work_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=active_package,
    )
    assert work.status == "plan"
    assert work.planner["skill"]["skill_id"] == "attendance.daily_brief"
    assert len(work.actions) == 1
    assert work.actions[0]["action_type"] == "internal_task"
    pending = approvals.list_pending(principal)
    assert len(pending) == 1 and pending[0].action_type == "internal_task"
    first_tool_result = json.loads(
        work_transport.payloads[1]["messages"][-1]["content"]
    )
    assert first_tool_result["status"] == "error"
    assert "autonomy ceiling L2" in first_tool_result["error"]
    assert "ACTIVE APPROVED SKILL CONTEXT" in work_transport.payloads[0]["messages"][0]["content"]

    # Cross-tenant skill is refused as well.
    beta = make_actor(school_key="beta", roles=("principal",))
    cross = ask_with_ai(
        dataset,
        beta,
        "Check attendance",
        now=AS_OF,
        transport=ScriptedTransport([]),
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=active_package,
    )
    assert cross.status == "refusal" and cross.refusal is not None
    assert cross.refusal.code in ("TENANT_DENIED", "ACL_DENIED")


def test_investigate_agent_uses_active_skill_context_and_refuses_inactive():
    clock, audit, approvals, dispatcher, registry, engine, service, principal = _stack(
        seed_all=False
    )
    package = next(p for p in P0_SKILLS if p.skill_id == "attendance.daily_brief")
    registry.register(principal, package, now=clock())
    activated = service.handle(
        principal, "/skill activate attendance.daily_brief", mode="ask", now=clock()
    )
    active_package = registry.get(principal, "attendance.daily_brief").package
    assert activated.kind == "skill_activated" and active_package.status == "active"
    dataset = generate()
    draft_package = replace(active_package, status="draft")

    # Draft/inactive skill is refused before any model call.
    unused_transport = ScriptedTransport([])
    inactive = investigate_with_ai(
        dataset,
        principal,
        "Why did Grade 8 attendance drop?",
        now=AS_OF,
        transport=unused_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=draft_package,
    )
    assert inactive.status == "refusal" and inactive.refusal is not None
    assert inactive.refusal.code == "SKILL_INVALID"
    assert unused_transport.payloads == []
    assert inactive.planner.get("skill", {}).get("skill_id") == "attendance.daily_brief"

    # Investigate injects the active skill procedure/checks into its planner prompt.
    investigate_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "i1",
                    "run_investigation",
                    {
                        "topic": "attendance",
                        "grade": "8",
                        "section_label": "8B",
                        "baseline_weeks": [1, 4],
                        "current_weeks": [6, 8],
                        "purpose": "Daily attendance brief for the affected section",
                    },
                )
            ),
            _response(
                _tool_call(
                    "i2",
                    "finish_investigation",
                    {
                        "interpretation": "Attendance is lower in the affected section; verified figures are in the evidence cards.",
                        "steps": ["Checked attendance for the affected section"],
                        "follow_ups": [],
                    },
                )
            ),
        ]
    )
    answer = investigate_with_ai(
        dataset,
        principal,
        "Daily attendance brief for Grade 8",
        now=AS_OF,
        transport=investigate_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=active_package,
    )
    assert answer.status in ("artifact", "mixed")
    assert answer.planner["skill"]["skill_id"] == "attendance.daily_brief"
    system_prompt = investigate_transport.payloads[0]["messages"][0]["content"]
    assert "ACTIVE APPROVED SKILL CONTEXT" in system_prompt
    assert "attendance.daily_brief" in system_prompt
    assert "Autonomy ceiling: L2" in system_prompt

    # Cross-tenant skill is refused before any model call.
    beta = make_actor(school_key="beta", roles=("principal",))
    cross = investigate_with_ai(
        dataset,
        beta,
        "Why did attendance change?",
        now=AS_OF,
        transport=ScriptedTransport([]),
        env={"MSOE_LLM_EXTERNAL": "on"},
        skill=active_package,
    )
    assert cross.status == "refusal" and cross.refusal is not None
    assert cross.refusal.code in ("TENANT_DENIED", "ACL_DENIED")
