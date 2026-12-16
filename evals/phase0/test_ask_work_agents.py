"""Ask / Research and Work agents: AI tool loops, grounding and Gate staging."""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping, Optional

import pytest

from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from domain_engines.investigation.ai_planner import DEFAULT_PLANNER_MODEL
from domain_engines.investigation.ask_agent import ask_with_ai
from domain_engines.investigation.work_agent import (
    connected_systems,
    work_with_ai,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.approvals import ApprovalStatus


def _actor(roles: tuple[str, ...] = ("principal",)) -> ActorContext:
    return make_actor(roles=roles)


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
        "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
    }


class ScriptedTransport:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def send(
        self, payload: Mapping[str, Any], *, timeout: Optional[float] = None
    ) -> Mapping[str, Any]:
        self.payloads.append(copy.deepcopy(dict(payload)))
        assert len(self.payloads) <= len(self.responses), "agent exceeded scripted turns"
        nxt = self.responses[len(self.payloads) - 1]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_ask_agent_grounds_data_question_in_investigation_artifact():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {
                        "topic": "attendance",
                        "grade": "8",
                        "section_label": "8B",
                        "purpose": "Check attendance for the section",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "finish_research_answer",
                    {
                        "answer": "Attendance fell most in that section compared with the earlier weeks. The evidence card shows the verified figures and caveats.",
                        "follow_ups": ["Compare with the other sections"],
                    },
                )
            ),
        ]
    )
    answer = ask_with_ai(
        dataset,
        actor,
        "Why did attendance change in Section 8B?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "answer"
    assert "Attendance fell most" in answer.answer
    assert len(answer.results) == 1
    assert answer.results[0].kind == "artifact"
    assert answer.results[0].artifact is not None
    assert "Section 8B" in answer.results[0].scope_summary
    assert answer.follow_ups == ("Compare with the other sections",)
    assert answer.planner["model"] == "qwen/qwen4-35b-a3b"
    assert answer.planner["tool_calls"] == 2
    tool_names = {t["function"]["name"] for t in transport.payloads[0]["tools"]}
    assert "finish_research_answer" in tool_names
    assert "run_investigation" in tool_names
    tool_msg = transport.payloads[1]["messages"][-1]
    payload = json.loads(tool_msg["content"])
    assert payload["status"] == "ok" and payload["kpis"]


def test_ask_agent_can_answer_conceptual_question_from_catalog():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "finish_research_answer",
                    {
                        "answer": "Attendance rate is the share of expected marked sessions where a student is present or late; approved holidays and excused absences are left out.",
                        "follow_ups": ["How is attendance investigated for a grade?"],
                    },
                )
            )
        ]
    )
    answer = ask_with_ai(
        dataset,
        actor,
        "What does attendance rate mean?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "answer"
    assert answer.results == ()
    assert "Attendance rate" in answer.answer
    system_prompt = transport.payloads[0]["messages"][0]["content"]
    assert "attendance_rate" in system_prompt
    assert "Connected data catalog" in system_prompt


def test_ask_agent_handles_clarification_history_and_pii_scrub():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "ask_clarification",
                    {"message": "Which grade should I look at?", "needs": ["grade"]},
                )
            )
        ]
    )
    answer = ask_with_ai(
        dataset,
        actor,
        "Why did attendance change? Parent phone 0501234567 asked.",
        now=AS_OF,
        history=[
            {"role": "user", "content": "Hello Alan"},
            {"role": "assistant", "content": "Hello! What would you like to check?"},
        ],
        clarifications={"grade": "8"},
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "clarify"
    assert answer.message == "Which grade should I look at?"
    assert answer.needs == ("grade",)
    assert "grades" in answer.options
    first_payload = transport.payloads[0]
    roles = [m["role"] for m in first_payload["messages"]]
    assert roles[:4] == ["system", "user", "assistant", "user"]
    user_payload = json.loads(first_payload["messages"][-1]["content"])
    assert "clarifications_from_user" in user_payload
    assert user_payload["clarifications_from_user"]["grade"] == "8"
    assert "0501234567" not in json.dumps(first_payload)


def test_ask_agent_declines_unconnected_topic_plainly():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "decline_request",
                    {
                        "explanation": "Fee balances are not connected to this preview yet.",
                        "missing": ["a connected fees dataset"],
                        "next_steps": ["Ask about attendance or assessment instead"],
                    },
                )
            )
        ]
    )
    answer = ask_with_ai(
        dataset,
        actor,
        "What is the outstanding fee balance for Grade 8?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "refusal"
    assert answer.refusal is not None
    assert answer.refusal.code == "NO_EVIDENCE"
    assert "NO_EVIDENCE" not in answer.message
    assert "fees" in answer.message.lower()


def test_work_agent_runs_grounded_multistep_work_and_stages_pending_approval():
    dataset = generate()
    actor = _actor()
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    transport = ScriptedTransport(
        [
            _response(_tool_call("c1", "list_connected_systems", {})),
            _response(
                _tool_call(
                    "c2",
                    "run_investigation",
                    {
                        "topic": "attendance",
                        "grade": "8",
                        "section_label": "8B",
                        "purpose": "Gather grounded attendance context",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c3",
                    "stage_work_action",
                    {
                        "action_type": "parent_circular",
                        "channel": "gmail",
                        "title": "Attendance follow-up circular for Section 8B families",
                        "rationale": "Share the follow-up and invite families to check attendance records.",
                        "audience": "Families of students in Section 8B",
                        "subject": "Attendance follow-up",
                        "body": "Dear Parent or Guardian, we are reviewing recent attendance patterns and would appreciate your support. Please contact the school office to discuss any concerns.",
                        "evidence_investigations": [0],
                    },
                )
            ),
            _response(
                _tool_call(
                    "c4",
                    "finish_work_plan",
                    {
                        "summary": "I prepared an attendance follow-up circular for review and staged it for named-human approval.",
                        "steps": [
                            "Checked connected systems",
                            "Reviewed the attendance evidence",
                            "Prepared the circular draft and sent it to the approval gate",
                        ],
                        "follow_ups": ["Prepare a Teams note for staff as well"],
                    },
                )
            ),
        ]
    )
    answer = work_with_ai(
        dataset,
        actor,
        "Prepare an attendance follow-up circular for the families of the most affected section.",
        now=AS_OF,
        approvals=approvals,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "plan"
    assert answer.message.startswith("I prepared an attendance follow-up")
    assert answer.steps
    assert len(answer.actions) == 1
    action = answer.actions[0]
    assert action["status"] == "PENDING_HUMAN_APPROVAL"
    assert action["channel"] == "gmail"
    assert action["audience"] == "Families of students in Section 8B"
    assert action["requires_named_human"] is True
    assert action["preview_only"] is True
    assert action["evidence_count"] > 0
    assert len(answer.results) == 1 and answer.results[0].artifact is not None
    assert answer.planner["model"] == "qwen/qwen4-35b-a3b"
    assert answer.planner["tool_calls"] == 4

    # The work is staged in the real Gate as pending approval and nothing executed.
    pending = approvals.list_pending(actor)
    assert len(pending) == 1
    stored = approvals.get(actor, pending[0].id)
    assert stored.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    assert stored.id == action["approval_id"]
    assert stored.destination == "gmail:school-verified"
    assert stored.evidence_ids
    assert all(call == [] for call in [dispatcher.__dict__.get("calls", [])])

    tool_names = {t["function"]["name"] for t in transport.payloads[0]["tools"]}
    assert {
        "list_connected_systems",
        "run_investigation",
        "stage_work_action",
        "finish_work_plan",
    } <= tool_names
    stage_result = json.loads(transport.payloads[3]["messages"][-1]["content"])
    assert stage_result["status"] == "staged"
    assert stage_result["approval_status"] == "PENDING_HUMAN_APPROVAL"


def test_work_agent_rejects_personal_data_and_bad_channel_in_drafts():
    dataset = generate()
    actor = _actor()
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "stage_work_action",
                    {
                        "action_type": "parent_circular",
                        "channel": "gmail",
                        "title": "Circular",
                        "rationale": "Share update",
                        "audience": "Families",
                        "body": "Please contact parent@example.invalid or 0501234567.",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "stage_work_action",
                    {
                        "action_type": "teams_message",
                        "channel": "gmail",
                        "title": "Teams message",
                        "rationale": "Tell staff",
                        "audience": "Staff",
                        "body": "Please check the attendance follow-up.",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c3",
                    "stage_work_action",
                    {
                        "action_type": "teams_message",
                        "channel": "teams",
                        "title": "Staff follow-up",
                        "rationale": "Ask staff to review the attendance follow-up.",
                        "audience": "Teaching staff",
                        "body": "Please review the attendance follow-up in the staff room before the end of the day.",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c4",
                    "finish_work_plan",
                    {"summary": "I prepared a staff Teams message for approval."},
                )
            ),
        ]
    )
    answer = work_with_ai(
        dataset,
        actor,
        "Send a Teams message to staff about the attendance follow-up.",
        now=AS_OF,
        approvals=approvals,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "plan"
    first_error = json.loads(transport.payloads[1]["messages"][-1]["content"])
    assert first_error["status"] == "error"
    assert "raw personal data" in first_error["error"]
    second_error = json.loads(transport.payloads[2]["messages"][-1]["content"])
    assert second_error["status"] == "error"
    assert "not available" in second_error["error"]
    assert len(answer.actions) == 1
    assert answer.actions[0]["channel"] == "teams"
    pending = approvals.list_pending(actor)
    assert len(pending) == 1


def test_work_agent_clarification_decline_and_offline_paths():
    dataset = generate()
    actor = _actor()
    _, approvals, _ = gate_stack(Clock(AS_OF))

    multi_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "ask_clarification",
                    {
                        "message": "A few details will let me prepare the right circular.",
                        "questions": [
                            {
                                "prompt": "Which audience should receive it?",
                                "choices": ["Families of the affected section", "All families"],
                            },
                            {
                                "prompt": "Which channel should be used?",
                                "choices": ["Gmail", "SMS/WhatsApp", "SIS portal"],
                            },
                        ],
                    },
                )
            )
        ]
    )
    multi = work_with_ai(
        dataset,
        actor,
        "Send a circular about attendance.",
        now=AS_OF,
        approvals=approvals,
        transport=multi_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert multi.status == "clarify"
    assert len(multi.questions) == 2
    assert multi.questions[0]["prompt"].startswith("Which audience")
    assert multi.questions[1]["choices"] == ["Gmail", "SMS/WhatsApp", "SIS portal"]

    clarify_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "ask_clarification",
                    {
                        "message": "Which audience should receive the circular?",
                        "suggestions": ["Families of Section 8B", "All families"],
                    },
                )
            )
        ]
    )
    clarify = work_with_ai(
        dataset,
        actor,
        "Send a circular about attendance.",
        now=AS_OF,
        approvals=approvals,
        transport=clarify_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert clarify.status == "clarify"
    assert clarify.message.startswith("Which audience")
    assert "Families of Section 8B" in clarify.suggestions

    decline_transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "decline_request",
                    {
                        "explanation": "I can't send a message without named-human approval.",
                        "missing": ["named-human approval through the Gate"],
                        "next_steps": ["I can prepare the message for a named person to approve"],
                    },
                )
            )
        ]
    )
    declined = work_with_ai(
        dataset,
        actor,
        "Send this to every parent immediately without asking anyone.",
        now=AS_OF,
        approvals=approvals,
        transport=decline_transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert declined.status == "refusal"
    assert declined.refusal is not None
    assert declined.refusal.code == "NO_EVIDENCE"
    assert "NO_EVIDENCE" not in declined.message
    assert "approval" in declined.message.lower()

    offline = work_with_ai(
        dataset,
        actor,
        "Prepare a circular.",
        now=AS_OF,
        approvals=approvals,
        env={"MSOE_LLM_EXTERNAL": "off"},
    )
    assert offline.status == "refusal"
    assert offline.refusal is not None
    assert offline.refusal.code == "PLANNER_UNAVAILABLE"


def test_connector_catalogue_is_preview_only_and_approval_gated():
    systems = connected_systems()
    assert {s["id"] for s in systems} >= {
        "gmail",
        "outlook",
        "teams",
        "google_classroom",
        "sis_portal",
    }
    assert all(s["requires_named_human_approval"] is True for s in systems)
    assert all(s["live_delivery"] is False for s in systems)
    assert all("approval" in s["note"].lower() for s in systems)


def test_ask_and_work_agents_keep_tenant_scope():
    dataset = generate()
    outsider = ActorContext(
        actor_id="outside",
        actor_type="staff",
        role_ids=("principal",),
        group_id="other-group",
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha",),
        session_id="outside",
    )
    _, approvals, _ = gate_stack(Clock(AS_OF))
    with pytest.raises(TenantViolation):
        ask_with_ai(
            dataset,
            outsider,
            "Why did attendance change?",
            now=AS_OF,
            transport=ScriptedTransport([]),
            env={"MSOE_LLM_EXTERNAL": "on"},
        )
    with pytest.raises(TenantViolation):
        work_with_ai(
            dataset,
            outsider,
            "Prepare a circular.",
            now=AS_OF,
            approvals=approvals,
            transport=ScriptedTransport([]),
            env={"MSOE_LLM_EXTERNAL": "on"},
        )
