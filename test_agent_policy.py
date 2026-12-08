"""M3 unit tests — intent, scope, evidence typing and the numeric guard."""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import agent.policy as policy


def _step(kind: str, observation: dict, **ids) -> dict:
    evidence = [{"kind": kind, **ids}]
    return {
        "status": "EXECUTED",
        "phase": "ACT",
        "observation": observation,
        "evidence": evidence,
    }


def test_portal_intent_classifies_portal_terms_before_attendance():
    assert policy.classify_intent(
        "Fill the ADEK eSIS attendance excusal form in the portal for the "
        "top Grade 7 case."
    ) == "portal"
    assert policy.classify_intent(
        "Stage the adek pass excusal in the portal"
    ) == "portal"
    assert policy.classify_intent("Open the SPEA portal record") == "portal"
    assert policy.classify_intent(
        "Record an attendance excusal for the latest absence"
    ) == "portal"
    assert policy.classify_intent("Fill the form for the absence") == "portal"
    # The hero goal names no portal term: it must stay the attendance run.
    assert policy.classify_intent(
        "Why did Grade 7 attendance drop this term, and what should we do?"
    ) == "attendance"
    # SEN phrasing keeps the existing inclusion intent (earlier entry wins).
    assert policy.classify_intent(
        "Audit inclusion IEP compliance for Students of Determination"
    ) == "inclusion"
    # Word-boundary guard: "sen" inside "absence"/"present" must not drift
    # an absence goal to inclusion (M7.0); SEN as a word still does.
    assert policy.classify_intent(
        "Record the absence in the eSIS portal"
    ) == "portal"
    assert policy.classify_intent(
        "Why did absences rise in Grade 7?"
    ) == "attendance"
    assert policy.classify_intent(
        "SEN category sync status for Grade 7"
    ) == "inclusion"


def test_intent_classification_covers_demo_goals():
    assert policy.classify_intent(
        "Why did Grade 7 attendance drop this term, and what should we do?"
    ) == "attendance"
    assert policy.classify_intent(
        "Which Grade 9 families have overdue fee balances?"
    ) == "fees"
    assert policy.classify_intent(
        "Which students have an expired vaccination record?"
    ) == "vaccination"
    assert policy.classify_intent(
        "Audit inclusion IEP compliance for Students of Determination"
    ) == "inclusion"
    assert policy.classify_intent(
        "Who can cover a Grade 8 science lesson on Thursday?"
    ) == "coverage"
    assert policy.classify_intent(
        "How many active students are in Grade 7?"
    ) == "roster"
    assert policy.classify_intent(
        "What does the attendance policy clause say about escalation?"
    ) in {"attendance", "policy"}
    assert policy.classify_intent("What is our carbon footprint?") == "unknown"


def test_cross_school_goal_is_detected_before_any_tool():
    assert policy.referenced_other_school(
        "Show me attendance for school_b", "default"
    ) == "school_b"
    assert policy.referenced_other_school(
        "Why did Grade 7 attendance drop?", "default"
    ) is None
    assert policy.referenced_other_school(
        "Show school_default risk", "default"
    ) is None
    assert policy.referenced_other_school(
        "Use the school_id field for Grade 7", "default"
    ) is None


def test_evidence_kind_must_match_the_classified_intent():
    steps = [
        _step("attendance_stage", {"effective_days": 4.0}, student_id=7,
              stage="DAY_3"),
    ]
    ok, reason = policy.verify_evidence_and_numbers(
        "Student 7 has 4.0 effective absence days.", steps, intent="attendance"
    )
    assert ok, reason

    ok, reason = policy.verify_evidence_and_numbers(
        "Student 7 has 4.0 effective absence days.", steps, intent="fees"
    )
    assert not ok
    assert "kind" in reason.lower()


def test_numeric_guard_normalises_percentages_and_clause_numbers():
    steps = [
        _step(
            "policy_clause",
            {"clause_number": "4", "heading": "Staged Warning Escalation"},
            clause_id="uae_attendance_policy_2025_2026:4",
            clause_number="4",
        ),
        _step(
            "attendance_stage",
            {"attendance_rate": 84.5, "effective_days": 4.0},
            student_id=7,
            stage="DAY_3",
        ),
    ]
    ok, reason = policy.verify_evidence_and_numbers(
        "Attendance is 84.50%, clause 4.2 requires a Day 3 warning.",
        steps,
        intent="attendance",
    )
    assert ok, reason


def test_numeric_guard_rejects_numbers_from_unrelated_steps():
    # The number 41 exists in an unrelated roster observation, but the
    # attendance evidence does not support a carbon-footprint claim.
    steps = [
        {
            "status": "EXECUTED",
            "phase": "ACT",
            "observation": {"roster_total": 41},
            "evidence": [{"kind": "roster_count", "id": "roster:all",
                          "student_count": 41}],
        },
        _step("attendance_stage", {"effective_days": 4.0}, student_id=7,
              stage="DAY_3"),
    ]
    ok, reason = policy.verify_evidence_and_numbers(
        "Our carbon footprint is 41 tonnes per year.", steps, intent="attendance"
    )
    assert not ok
    assert "41" in reason


def test_numeric_guard_accepts_spelled_out_small_numbers():
    steps = [_step("attendance_stage", {"effective_days": 4.0},
                   student_id=7, stage="DAY_3")]
    ok, reason = policy.verify_evidence_and_numbers(
        "The student has four effective absence days.", steps, intent="attendance"
    )
    assert ok, reason


def test_contradiction_flag_is_detected():
    steps = [{
        "status": "EXECUTED",
        "phase": "OBSERVE",
        "observation": {"contradicts": True},
        "evidence": [{"kind": "student_risk", "student_id": 7}],
    }]
    assert policy.detect_contradiction(steps) is True


def test_numeric_guard_supports_a_spelled_count_carried_by_integer_evidence():
    """`two` is grounded by evidence value 2, not only by `2.0` text.

    The multi-digit tokenizer skipped single digits, so every spelled count
    (two visits, two dates) was unprovable even when the tool returned 2.
    """
    steps = [_step(
        "clinic_visits",
        {"visit_count": 2, "student_count": 1},
        id="clinic-visits:test",
        visit_count=2,
    )]
    ok, reason = policy.verify_evidence_and_numbers(
        "The clinic recorded two visits for one student.", steps
    )
    assert ok, reason

    ok, reason = policy.verify_evidence_and_numbers(
        "The clinic recorded three visits.", steps
    )
    assert not ok
    assert "three" in reason


def test_requests_document_distinguishes_a_brief_from_a_read_question():
    assert policy.requests_document(
        "Give me the leadership brief for tomorrow with the issues that need me.")
    assert policy.requests_document(
        "Prepare a PDF leadership brief from the evidence you gathered.")
    assert policy.requests_document(
        "A school event was committed: prepare a grounded brief or draft.")
    assert policy.requests_document(
        "Give me a document covering the attendance response.")
    # A read question is not a document request.
    assert not policy.requests_document("Show me the report.")
    assert not policy.requests_document(
        "Quote the safeguarding reporting procedure from the loaded pack.")
    assert not policy.requests_document(
        "Investigate Grade 9 attendance and prepare the response.")


def test_numeric_guard_ignores_timestamps_and_time_windows():
    """Clock digits and "last 30 days" are not invented school counts."""
    steps = [_step("roster_count", {"count": 120},
                   id="roster:school:120", count=120)]
    ok, reason = policy.verify_evidence_and_numbers(
        "As of 2026-12-04T18:07:17.895280+00:00, over the last 30 days, "
        "there are 120 active students.",
        steps,
        intent="roster",
    )
    assert ok, reason
