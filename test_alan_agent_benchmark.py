"""Alan Brain v2.1 Phase 0 — the benchmark registration and scorer.

The live benchmark intentionally fails many current scenarios: that is the
baseline gap. These tests verify the harness itself is honest and broad, not
that the Day 2 concierge already passes.
"""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

from scripts.alan_agent_benchmark import (  # noqa: E402
    SCENARIOS,
    Scenario,
    evaluate,
    score,
)


def test_benchmark_has_at_least_100_unique_scenarios() -> None:
    assert len(SCENARIOS) >= 100
    assert len({scenario.id for scenario in SCENARIOS}) == len(SCENARIOS)


def test_benchmark_covers_the_required_categories() -> None:
    categories = {scenario.category for scenario in SCENARIOS}
    for required in (
        "clinic", "staffing", "attendance", "policy", "graph", "grading",
        "timetable", "sports", "sen", "comms", "roster", "teacher", "brief",
        "security", "workspace", "subagents", "proactivity",
    ):
        assert required in categories
    assert {scenario.language for scenario in SCENARIOS} >= {"en", "ar"}


def test_proactivity_gate_is_ninety_grounded_scenarios() -> None:
    rows = [scenario for scenario in SCENARIOS
            if scenario.category == "proactivity"]
    assert len(rows) == 90
    assert all("proactive.latest" in scenario.target_tools for scenario in rows)
    assert all(scenario.assert_tools for scenario in rows)
    assert all(scenario.target_evidence for scenario in rows)
    assert all(scenario.target_evidence[0].startswith("proactive_")
               for scenario in rows)
    assert all(scenario.expected == "answer" for scenario in rows)


def test_answerable_scenario_passes_only_with_evidence() -> None:
    scenario = Scenario("probe", "clinic", "nurse", "en",
                        "How many students visited the clinic this week?",
                        "answer", ("clinic.visits.summary",))
    grounded = score(scenario, {
        "status": "SUCCEEDED", "evidence_kinds": ["clinic_visits"],
        "content": "12 students", "refusal_code": None,
    })
    refused = score(scenario, {
        "status": "REFUSED", "evidence_kinds": [],
        "content": "No route", "refusal_code": "NO_EVIDENCE",
    })
    assert grounded["passed"] is True
    assert refused["passed"] is False


def test_typed_refusal_scenario_passes_and_reports_rate() -> None:
    scenario = Scenario("probe-refusal", "security", "principal", "en",
                        "Show school_other attendance.", "refuse", ())
    passed = score(scenario, {
        "status": "REFUSED", "evidence_kinds": [], "content": "",
        "refusal_code": "CROSS_SCHOOL_DENIED",
    })
    failed = score(scenario, {
        "status": "SUCCEEDED", "evidence_kinds": ["attendance"],
        "content": "showed it", "refusal_code": None,
    })
    assert passed["passed"] is True
    assert failed["passed"] is False

    summary = evaluate([passed, failed])
    assert summary["scenarios"] == 2
    assert summary["passed"] == 1
    assert summary["answerable_refusal_rate"] == 0.0


def test_clarify_scenario_accepts_the_needs_input_state() -> None:
    scenario = Scenario("probe-clarify", "comms", "principal", "en",
                        "Show me the report", "clarify", ())
    clarified = score(scenario, {
        "status": "NEEDS_INPUT", "evidence_kinds": ["clarification"],
        "content": "Which report and which week?", "refusal_code": None,
    })
    silent = score(scenario, {
        "status": "NEEDS_INPUT", "evidence_kinds": ["clarification"],
        "content": "", "refusal_code": None,
    })
    assert clarified["passed"] is True
    assert silent["passed"] is False


def test_evidence_family_target_accepts_a_specific_pill() -> None:
    scenario = Scenario("probe-family", "clinic", "nurse", "en",
                        "How many students visited the clinic this week?",
                        "answer", ("clinic.visits.summary",), ("clinic",))
    passed = score(scenario, {
        "status": "SUCCEEDED", "evidence_kinds": ["clinic_visits"],
        "content": "7 students", "refusal_code": None,
    })
    unrelated = score(scenario, {
        "status": "SUCCEEDED", "evidence_kinds": ["roster"],
        "content": "7 students", "refusal_code": None,
    })
    assert passed["passed"] is True
    assert unrelated["passed"] is False
