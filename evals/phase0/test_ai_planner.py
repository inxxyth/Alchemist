"""AI investigation planner: OpenRouter tool loop, scope validation, guardrails."""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping, Optional

import pytest

from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from domain_engines.investigation.ai_planner import (
    DEFAULT_PLANNER_MODEL,
    investigate_with_ai,
    planner_model,
)
from domain_engines.investigation.artifact import assert_artifact_valid
from domain_engines.investigation.engine import InvestigationEngine
from domain_engines.investigation.planner import (
    ScopeError,
    build_catalog,
    build_scope,
)
from evals.phase0.helpers import make_actor
from evals.synthetic import AS_OF, generate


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
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tools else "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


class ScriptedTransport:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def send(
        self, payload: Mapping[str, Any], *, timeout: Optional[float] = None
    ) -> Mapping[str, Any]:
        self.payloads.append(copy.deepcopy(dict(payload)))
        assert len(self.payloads) <= len(self.responses), "planner exceeded scripted turns"
        nxt = self.responses[len(self.payloads) - 1]
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_default_planner_model_is_intellect_4():
    assert DEFAULT_PLANNER_MODEL == "prime-intellect/intellect-4"
    assert planner_model({}) == "prime-intellect/intellect-4"
    assert planner_model({"OPENROUTER_PLANNER_MODEL": "qwen/qwen4-35b-a3b"}) == "qwen/qwen4-35b-a3b"


def test_build_scope_validates_section_weeks_and_assessment_unit():
    dataset = generate()
    actor = _actor()
    attendance = build_scope(
        dataset,
        actor,
        topic="attendance",
        grade="8",
        section_label="8B",
        baseline_weeks=[1, 4],
        current_weeks=[6, 8],
    )
    assert attendance.scope["section_label"] == "8B"
    assert attendance.scope["baseline_weeks"] == [1, 4]
    assert attendance.scope["current_weeks"] == [6, 8]
    assert "Section 8B" in attendance.summary and "weeks 6–8" in attendance.summary

    with pytest.raises(ScopeError) as missing_section:
        build_scope(dataset, actor, topic="attendance", grade="8", section_label="9A")
    assert "9A" in str(missing_section.value)

    with pytest.raises(ScopeError) as bad_window:
        build_scope(
            dataset, actor, topic="attendance", grade="8", current_weeks=[6, 99]
        )
    assert "week range" in str(bad_window.value)

    assessment = build_scope(
        dataset,
        actor,
        topic="assessment",
        grade="8",
        subject="Mathematics",
        assessment_unit="4",
    )
    assert assessment.scope["subject"] == "Mathematics"
    assert assessment.scope["assessment_id"].endswith("math-u4")

    with pytest.raises(ScopeError) as missing_subject:
        build_scope(dataset, actor, topic="assessment", grade="8")
    assert "subject" in str(missing_subject.value)

    with pytest.raises(ScopeError) as bad_unit:
        build_scope(
            dataset,
            actor,
            topic="assessment",
            grade="8",
            subject="Mathematics",
            assessment_unit="Unit 99",
        )
    assert "Unit 99" in str(bad_unit.value)


def test_engine_supports_section_and_custom_week_scopes():
    dataset = generate()
    actor = _actor()
    validated = build_scope(
        dataset,
        actor,
        topic="attendance",
        grade="8",
        section_label="8B",
        baseline_weeks=[1, 4],
        current_weeks=[6, 8],
    )
    result = InvestigationEngine().investigate(
        actor,
        dataset,
        topic="attendance",
        scope=dict(validated.scope),
        now=AS_OF,
    )
    assert result.artifact is not None
    artifact = result.artifact
    assert_artifact_valid(artifact)
    assert artifact.title == "Why did attendance change in section 8B?"
    headline = next(f for f in artifact.findings if f.id == "headline")
    assert headline.text.startswith("Section 8B attendance moved from")
    assert artifact.scope["baseline_weeks"] == [1, 4]
    assert artifact.scope["current_weeks"] == [6, 8]
    bars = artifact.decompositions[1].data["bars"]
    assert {b["label"] for b in bars} >= {"8A", "8B", "8C"}


def test_assessment_section_and_unpublished_unit_refusals_are_plain():
    dataset = generate()
    actor = _actor()
    validated = build_scope(
        dataset,
        actor,
        topic="assessment",
        grade="8",
        subject="Mathematics",
        section_label="8B",
    )
    result = InvestigationEngine().investigate(
        actor,
        dataset,
        topic="assessment",
        scope=dict(validated.scope),
        now=AS_OF,
    )
    assert result.artifact is not None
    assert_artifact_valid(result.artifact)
    assert result.artifact.title == "Why did Mathematics scores change in section 8B?"

    unpublished = build_scope(
        dataset,
        actor,
        topic="assessment",
        grade="8",
        subject="Mathematics",
        assessment_unit="Unit 6",
    )
    refused = InvestigationEngine().investigate(
        actor,
        dataset,
        topic="assessment",
        scope=dict(unpublished.scope),
        now=AS_OF,
    )
    assert refused.artifact is None and refused.refusal is not None
    assert "syn-asm" not in refused.refusal.message
    assert "publish" in refused.refusal.message.lower()


def test_ai_planner_agent_loop_runs_tool_and_finishes_with_verified_artifact():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(_tool_call("c1", "list_available_data", {})),
            _response(
                _tool_call(
                    "c2",
                    "run_investigation",
                    {
                        "topic": "attendance",
                        "grade": "8",
                        "section_label": "8B",
                        "baseline_weeks": [1, 4],
                        "current_weeks": [6, 8],
                        "purpose": "Check the attendance decline for this section",
                    },
                )
            ),
            _response(
                _tool_call(
                    "c3",
                    "finish_investigation",
                    {
                        "interpretation": "I compared this section with the rest of the grade across the term.",
                        "steps": ["Read the attendance records", "Compared the two week windows"],
                        "follow_ups": ["Why did attendance change in Grade 7?"],
                    },
                )
            ),
        ]
    )
    answer = investigate_with_ai(
        dataset,
        actor,
        "Why did attendance change in Section 8B?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "artifact"
    assert len(answer.results) == 1
    item = answer.results[0]
    assert item.kind == "artifact" and item.artifact is not None
    assert "Section 8B" in item.scope_summary
    assert item.artifact.title == "Why did attendance change in section 8B?"
    assert answer.planner["model"] == "prime-intellect/intellect-4"
    assert answer.planner["used_model"] == "prime-intellect/intellect-4"
    assert answer.planner["tool_calls"] == 3
    assert answer.steps == ("Read the attendance records", "Compared the two week windows")
    assert answer.follow_ups == ("Why did attendance change in Grade 7?",)

    # Tool schema and grounded result were sent to the model.
    first_payload = transport.payloads[0]
    tool_names = {t["function"]["name"] for t in first_payload["tools"]}
    assert {
        "list_available_data",
        "run_investigation",
        "ask_clarification",
        "decline_request",
        "finish_investigation",
    } <= tool_names
    assert first_payload["model"] == "prime-intellect/intellect-4"
    run_tool_message = transport.payloads[2]["messages"][-1]
    assert run_tool_message["role"] == "tool"
    run_payload = json.loads(run_tool_message["content"])
    assert run_payload["status"] == "ok"
    assert run_payload["kpis"] and run_payload["findings"]
    assert run_payload["evidence_count"] > 0


def test_ai_planner_supports_compound_questions_with_multiple_investigations():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Attendance change"},
                ),
                _tool_call(
                    "c2",
                    "run_investigation",
                    {
                        "topic": "assessment",
                        "grade": "8",
                        "subject": "Mathematics",
                        "purpose": "Score change",
                    },
                ),
            ),
            _response(
                _tool_call(
                    "c3",
                    "finish_investigation",
                    {
                        "interpretation": "I compared attendance and mathematics scores for the same grade.",
                        "steps": ["Read attendance", "Read mathematics scores"],
                    },
                )
            ),
        ]
    )
    answer = investigate_with_ai(
        dataset,
        actor,
        "Compare attendance and mathematics scores in Grade 8",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "artifact"
    assert [item.artifact.topic for item in answer.results if item.artifact] == [
        "attendance",
        "assessment",
    ]
    assert answer.planner["tool_calls"] == 3


def test_ai_planner_asks_clarification_when_scope_is_missing():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "ask_clarification",
                    {
                        "message": "Which grade should I look at?",
                        "needs": ["grade"],
                    },
                )
            )
        ]
    )
    answer = investigate_with_ai(
        dataset,
        actor,
        "Why did attendance change?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "clarify"
    assert answer.message == "Which grade should I look at?"
    assert answer.needs == ("grade",)
    assert "7" in answer.options["grades"] and "8" in answer.options["grades"]
    assert answer.options["sections_by_grade"]["8"] == ["8A", "8B", "8C"]
    assert answer.options["subjects_by_grade"]["8"] == ["English", "Mathematics", "Science"]


def test_ai_planner_declines_unconnected_topics_plainly():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "decline_request",
                    {
                        "explanation": "Clinic visit data is not connected to this preview yet.",
                        "missing": ["a connected clinic dataset"],
                        "next_steps": ["Ask about attendance or scores instead"],
                    },
                )
            )
        ]
    )
    answer = investigate_with_ai(
        dataset,
        actor,
        "How many clinic visits happened this term?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "refusal"
    assert answer.refusal is not None
    assert answer.refusal.code == "NO_EVIDENCE"
    assert "NO_EVIDENCE" not in answer.message
    assert "clinic" in answer.message.lower()
    assert answer.refusal.missing and answer.refusal.next_steps


def test_ai_planner_returns_tool_error_for_bad_scope_and_model_can_correct():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "attendance", "grade": "12", "purpose": "Check grade"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Check grade"},
                )
            ),
            _response(
                _tool_call(
                    "c3",
                    "finish_investigation",
                    {"interpretation": "I checked the available grade records instead."},
                )
            ),
        ]
    )
    answer = investigate_with_ai(
        dataset, actor, "Why did attendance change?", now=AS_OF, transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "artifact"
    error_message = transport.payloads[1]["messages"][-1]
    error_payload = json.loads(error_message["content"])
    assert error_payload["status"] == "error"
    assert "available grades" in error_payload["error"]
    assert answer.results[0].artifact is not None


def test_ai_planner_respects_scope_overrides_and_blocks_protected_fields():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "assessment", "grade": "8", "subject": "Mathematics", "purpose": "Wrong override"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Respect override"},
                )
            ),
            _response(
                _tool_call(
                    "c3",
                    "finish_investigation",
                    {"interpretation": "I followed the selected scope."},
                )
            ),
        ]
    )
    answer = investigate_with_ai(
        dataset,
        actor,
        "Why did assessments change?",
        now=AS_OF,
        overrides={"topic": "attendance", "grade": "8"},
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert answer.status == "artifact"
    first_error = json.loads(transport.payloads[1]["messages"][-1]["content"])
    assert first_error["status"] == "error"
    assert "topic must be attendance" in first_error["error"]

    with pytest.raises(PrivilegeViolation):
        investigate_with_ai(
            dataset,
            actor,
            "Why did attendance change?",
            now=AS_OF,
            overrides={"school_id": "other-school"},
            transport=transport,
            env={"MSOE_LLM_EXTERNAL": "on"},
        )


def test_ai_planner_scrubs_pii_before_external_call():
    dataset = generate()
    actor = _actor()
    transport = ScriptedTransport(
        [
            _response(
                _tool_call(
                    "c1",
                    "run_investigation",
                    {"topic": "attendance", "grade": "8", "purpose": "Check attendance"},
                )
            ),
            _response(
                _tool_call(
                    "c2",
                    "finish_investigation",
                    {"interpretation": "I checked attendance records."},
                )
            ),
        ]
    )
    investigate_with_ai(
        dataset,
        actor,
        "Why did the student parent.contact@example.invalid miss school in Grade 8?",
        now=AS_OF,
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    user_message = transport.payloads[0]["messages"][1]["content"]
    assert "parent.contact@example.invalid" not in user_message
    assert "[EMAIL_REDACTED]" in user_message


def test_ai_planner_offline_and_failure_paths_refuse_without_calling_model():
    dataset = generate()
    actor = _actor()
    offline_no_transport = investigate_with_ai(
        dataset,
        actor,
        "Why did attendance change?",
        now=AS_OF,
        env={"MSOE_LLM_EXTERNAL": "off"},
    )
    assert offline_no_transport.status == "refusal"
    assert offline_no_transport.refusal is not None
    assert offline_no_transport.refusal.code == "PLANNER_UNAVAILABLE"
    assert "PLANNER_UNAVAILABLE" not in offline_no_transport.message

    failing = ScriptedTransport([RuntimeError("network down")])
    failed = investigate_with_ai(
        dataset,
        actor,
        "Why did attendance change?",
        now=AS_OF,
        transport=failing,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    assert failed.status == "refusal"
    assert failed.refusal is not None
    assert failed.refusal.code == "PLANNER_UNAVAILABLE"
    assert "try again" in failed.message.lower()


def test_catalog_is_tenant_scoped_and_contains_no_raw_student_records():
    dataset = generate()
    alpha = _actor()
    catalog = build_catalog(dataset, alpha)
    assert catalog["grades"]
    assert catalog["sections_by_grade"]
    assert catalog["max_week"] >= 2
    assert catalog["examples"]
    text = json.dumps(catalog)
    assert "syn-stu" not in text and "syn-grd" not in text and "example.invalid" not in text

    outsider = ActorContext(
        actor_id="outside",
        actor_type="staff",
        role_ids=("principal",),
        group_id="other-group",
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha",),
        session_id="outside",
    )
    with pytest.raises(TenantViolation):
        build_catalog(dataset, outsider)
    with pytest.raises(TenantViolation):
        investigate_with_ai(
            dataset,
            outsider,
            "Why did attendance change?",
            now=AS_OF,
            transport=ScriptedTransport([]),
        )
