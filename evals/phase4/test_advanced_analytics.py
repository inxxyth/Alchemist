"""P4.2 — advanced analytics: forecasts, early warning, fairness, cover and mock inspection."""

from __future__ import annotations

import copy

import pytest

from alan_platform.analytics import (
    AnalyticsError,
    CoverSlot,
    EarlyWarningModel,
    EarlyWarningService,
    InspectionSimulationService,
    StaffAvailability,
    fairness_review,
    forecast_series,
    optimise_cover,
)
from domain_engines.knowledge.policy_mcp import PolicyMCPClient
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate


class FakePolicyTransport:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def fetch(self, document_id: str, *, timeout: float):
        self.calls += 1
        if self.response is None:
            raise TimeoutError("synthetic policy timeout")
        return copy.deepcopy(self.response)


def test_forecasts_are_deterministic_advisory_and_require_enough_data():
    attendance = forecast_series("attendance_rate", [80, 82, 84, 86], horizon=2)
    assert [point["value"] for point in attendance.points] == [88.0, 90.0]
    assert attendance.method == "ordinary-least-squares-linear-trend"
    data = attendance.to_dict()
    assert data["advisory_only"] is True
    assert data["human_review_required"] is True
    assert data["synthetic_only"] is True
    assert data["caveats"]

    re_enrollment = forecast_series("re_enrollment", [100, 96, 92], horizon=2)
    assert [point["value"] for point in re_enrollment.points] == [88.0, 84.0]

    with pytest.raises(AnalyticsError) as exc:
        forecast_series("attendance_rate", [80, 82], horizon=2)
    assert exc.value.code == "INSUFFICIENT_DATA"
    with pytest.raises(AnalyticsError) as exc:
        forecast_series("behaviour_events", [1, 2, 3], horizon=1)
    assert exc.value.code == "INVALID_INPUT"
    with pytest.raises(AnalyticsError) as exc:
        forecast_series("attendance_rate", [80, 82, 84], horizon=0)
    assert exc.value.code == "INVALID_INPUT"


def test_early_warning_requires_human_review_and_fairness_suppresses_small_cells():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    service = EarlyWarningService(audit=audit, clock=clock)
    actor = make_actor(roles=("head_of_year",), actor_id="syn-how")
    reviewer = make_actor(roles=("principal",), actor_id="syn-principal")
    model = EarlyWarningModel(
        model_id="attendance_engagement_v1",
        version="1.0.0",
        weights={
            "absence_rate": 0.5,
            "missing_assessment_rate": 0.3,
            "late_rate": 0.2,
        },
    )
    card = model.model_card()
    assert card["human_review_required"] is True
    assert "automated_decision_allowed" in card and card["automated_decision_allowed"] is False
    assert card["prohibited_uses"]

    low = service.score(
        actor,
        model=model,
        student_ref="syn-stu-ew-001",
        indicators={
            "absence_rate": 0.1,
            "missing_assessment_rate": 0.1,
            "late_rate": 0.1,
        },
        now=clock(),
    )
    high = service.score(
        actor,
        model=model,
        student_ref="syn-stu-ew-002",
        indicators={
            "absence_rate": 1.0,
            "missing_assessment_rate": 1.0,
            "late_rate": 1.0,
        },
        now=clock(),
    )
    assert low.band == "low" and high.band == "high"
    assert high.human_review_required is True
    assert high.automated_decision_allowed is False
    assert high.factors[0]["indicator"] == "absence_rate"
    with pytest.raises(AnalyticsError) as exc:
        service.score(
            actor,
            model=model,
            student_ref="syn-stu-ew-003",
            indicators={"absence_rate": 0.2},
            now=clock(),
        )
    assert exc.value.code == "INVALID_INPUT"

    reviewed = service.review(
        reviewer,
        assessment_id=high.assessment_id,
        decision="confirmed_for_support",
        note="Reviewed with attendance officer; support plan proposed.",
        now=clock(),
    )
    assert reviewed["decision"] == "confirmed_for_support"
    assert reviewed["automated_action_staged"] is False
    event_types = [e.event_type for e in audit.events()]
    assert "analytics.early_warning_scored" in event_types
    assert "analytics.early_warning_reviewed" in event_types

    fairness = fairness_review(
        {
            "group_a": {"selected": 10, "total": 50},
            "group_b": {"selected": 3, "total": 4},
            "group_c": {"selected": 20, "total": 100},
        },
        threshold=5,
    )
    assert fairness["no_reidentification"] is True
    assert fairness["suppressed_groups"] == ["group_b"]
    assert "group_b" not in fairness["visible_rates"]
    assert fairness["status"] == "review_required"
    no_disparity = fairness_review(
        {
            "group_a": {"selected": 10, "total": 50},
            "group_c": {"selected": 20, "total": 100},
        },
        threshold=5,
    )
    assert no_disparity["status"] == "no_material_disparity_detected"
    with pytest.raises(AnalyticsError):
        fairness_review({"group_a": {"selected": 6, "total": 5}})


def test_cover_optimiser_is_deterministic_and_proposals_only():
    slots = (
        CoverSlot(slot_id="s3", subject="maths", required_qualification="maths", priority=2),
        CoverSlot(slot_id="s1", subject="maths", required_qualification="maths", priority=2),
        CoverSlot(slot_id="s2", subject="science", required_qualification="science", priority=1),
        CoverSlot(slot_id="s4", subject="art", required_qualification="art", priority=1),
    )
    staff = (
        StaffAvailability(
            staff_id="syn-staff-2",
            qualifications=("maths",),
            unavailable_slots=("s3",),
            max_assignments=1,
        ),
        StaffAvailability(
            staff_id="syn-staff-1",
            qualifications=("maths", "science"),
            max_assignments=2,
        ),
    )
    first = optimise_cover(slots, staff)
    second = optimise_cover(tuple(reversed(slots)), tuple(reversed(staff)))
    assert first == second
    assert first["proposals_only"] is True
    assert first["requires_gate_approval"] is True
    assignments = {item["slot_id"]: item["staff_id"] for item in first["assignments"]}
    assert assignments == {"s1": "syn-staff-2", "s2": "syn-staff-1", "s3": "syn-staff-1"}
    assert [item["slot_id"] for item in first["unassigned"]] == ["s4"]


def test_mock_inspection_answers_with_citations_or_plain_refusal():
    dataset = generate()
    fixture = dataset.policy_fixtures[0]
    clock = Clock(AS_OF)
    transport = FakePolicyTransport(fixture.transport_response())
    client = PolicyMCPClient(transport, ttl_seconds=0, clock=clock)
    service = InspectionSimulationService(policy_client=client, clock=clock)
    actor = make_actor(roles=("principal",), actor_id="syn-principal")
    clause_id = fixture.clauses[0]["clause_id"]

    answered = service.answer(
        actor,
        question_id="insp-q-001",
        question="How does the school meet the attendance requirement?",
        document_id=fixture.document_id,
        clause_id=clause_id,
        evidence_ids=("ev_000001",),
        now=clock(),
    )
    assert answered.status == "answered"
    assert answered.refusal is None
    assert answered.citation is not None
    assert answered.citation["source"] == fixture.source
    assert answered.citation["revision"] == fixture.revision
    assert "ev_000001" in answered.answer
    assert clause_id in answered.answer

    no_evidence = service.answer(
        actor,
        question_id="insp-q-002",
        question="Show evidence for this claim.",
        document_id=fixture.document_id,
        clause_id=clause_id,
        evidence_ids=(),
        now=clock(),
    )
    assert no_evidence.status == "refused"
    assert no_evidence.refusal is not None
    assert no_evidence.refusal.code == "NO_EVIDENCE"
    assert "NO_EVIDENCE" not in no_evidence.answer
    assert no_evidence.answer == no_evidence.refusal.message

    unavailable = InspectionSimulationService(
        policy_client=PolicyMCPClient(
            FakePolicyTransport(None), ttl_seconds=0, clock=clock
        ),
        clock=clock,
    )
    missing = unavailable.answer(
        actor,
        question_id="insp-q-003",
        question="What does policy say?",
        document_id=fixture.document_id,
        clause_id=clause_id,
        evidence_ids=("ev_000001",),
        now=clock(),
    )
    assert missing.status == "refused"
    assert missing.refusal is not None
    assert missing.refusal.code == "POLICY_MCP_UNAVAILABLE"
    assert "POLICY_MCP_UNAVAILABLE" not in missing.answer
