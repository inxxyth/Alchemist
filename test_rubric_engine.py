"""Epic 6 — multi-curriculum rubric normalisation and rubric evaluation."""

from __future__ import annotations

import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import llm_client
import main
import rubric_engine
import security


def _new_school() -> str:
    return f"pytest_rubric_{uuid.uuid4().hex[:10]}"


def _seed_student(school_id: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students (
                school_id, source_student_id, first_name, last_name, gender,
                date_of_birth, grade_level, curriculum_track, school_name,
                emirate, nationality, parent_full_name, parent_email,
                parent_phone, vaccination_status, enrollment_date
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING student_id
            """,
            (school_id, f"RUB-{uuid.uuid4().hex[:8]}", "Maya", "Khan", "F",
             date(2011, 5, 9), 9, "British", "Pytest Rubric School",
             "Dubai", "UAE", "Parent Khan", "parent@example.test",
             "+971500000111", "up_to_date", date(2022, 9, 1)),
        )
        return int(cur.fetchone()[0])


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM grade_submissions WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM assessment_rubrics WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school():
    sid = _new_school()
    security.rate_limiter.reset()
    yield sid
    _cleanup(sid)


IGCSE_SCHEME = {
    "max_marks": 10,
    "criteria": [
        {"name": "State the formula", "marks": 2,
         "cognitive_dimension": "RECALL"},
        {"name": "Calculate acceleration from the graph", "marks": 4,
         "dimension": "APPLY"},
        {"name": "Analyse whether the result is physically plausible",
         "marks": 4},
    ],
}


def test_igcse_points_normalisation_and_dimensions():
    normalized = rubric_engine.normalize_mark_scheme(IGCSE_SCHEME, "British")
    assert normalized["curriculum_track"] == "British"
    assert normalized["source_scheme_type"] == "igcse_points"
    assert normalized["max_marks"] == 10
    assert len(normalized["criteria"]) == 3
    assert normalized["criteria"][0]["cognitive_dimension"] == "RECALL"
    assert normalized["criteria"][1]["cognitive_dimension"] == "APPLY"
    assert normalized["criteria"][2]["cognitive_dimension"] == "ANALYZE"
    assert normalized["dimensions"]["RECALL"]["max_marks"] == 2
    assert normalized["dimensions"]["APPLY"]["max_marks"] == 4
    assert normalized["dimensions"]["ANALYZE"]["max_marks"] == 4
    assert normalized["criteria"][1]["keywords"]


def test_ib_level_descriptors_are_normalised():
    normalized = rubric_engine.normalize_mark_scheme({
        "criteria": [
            {"name": "Knowledge and understanding",
             "level_descriptors": {"1": "Limited", "7": "Excellent"}},
            {"name": "Application of skills",
             "level_descriptors": {"1": "Limited", "7": "Excellent"}},
        ]
    }, "IB")
    assert normalized["curriculum_track"] == "IB"
    assert normalized["source_scheme_type"] == "ib_levels"
    assert normalized["max_marks"] == 14
    assert all(c["max_marks"] == 7 for c in normalized["criteria"])
    assert normalized["criteria"][0]["descriptor_bands"][0]["level"] == "1"
    assert any("IB level descriptors" in note for note in normalized["notes"])


def test_cbse_step_marking_and_moe_standards():
    cbse = rubric_engine.normalize_mark_scheme({
        "questions": [
            {"name": "Q1 Define photosynthesis", "steps": [{"marks": 1}, {"marks": 2}]},
            {"name": "Q2 Apply the equation", "steps": [{"marks": 2}]},
        ]
    }, "CBSE")
    assert cbse["curriculum_track"] == "CBSE"
    assert cbse["source_scheme_type"] == "cbse_steps"
    assert [c["max_marks"] for c in cbse["criteria"]] == [3.0, 2.0]
    assert cbse["max_marks"] == 5

    moe = rubric_engine.normalize_mark_scheme({
        "type": "moe_standards",
        "max_marks": 6,
        "strands": [
            {"name": "Explain the water cycle", "marks": 3, "dimension": "UNDERSTAND"},
            {"name": "Design a conservation plan", "marks": 3, "dimension": "ANALYZE"},
        ],
    }, "MoE")
    assert moe["curriculum_track"] == "MoE"
    assert moe["source_scheme_type"] == "moe_standards"
    assert moe["dimensions"]["UNDERSTAND"]["max_marks"] == 3
    assert moe["dimensions"]["ANALYZE"]["max_marks"] == 3


def test_evaluator_awards_per_criterion_and_marks_for_human_review(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    llm_client.reset_llm()
    normalized = rubric_engine.normalize_mark_scheme(IGCSE_SCHEME, "British")
    result = rubric_engine.evaluate_against_rubric(
        "The formula is v = u + at. I calculate acceleration from the gradient "
        "of the graph, then analyse whether the result is physically plausible.",
        normalized,
    )
    assert result["status"] == "EVALUATED"
    assert result["requires_human_review"] is True
    assert result["coordinator_signoff_status"] == "PENDING_HUMAN_REVIEW"
    assert result["engine"] == "deterministic_keyword_match"
    assert result["max_score"] == 10
    assert 0 <= result["total_score"] <= 10
    assert result["total_score"] > 0
    assert set(result["dimension_breakdown"]) == set(rubric_engine.COGNITIVE_DIMENSIONS)
    for row in result["criteria_results"]:
        assert 0 <= row["earned_marks"] <= row["max_marks"]
    llm_client.reset_llm()


def test_empty_response_scores_zero_but_keeps_schema():
    normalized = rubric_engine.normalize_mark_scheme(IGCSE_SCHEME, "British")
    result = rubric_engine.evaluate_against_rubric("", normalized)
    assert result["total_score"] == 0
    assert result["percentage"] == 0
    assert result["requires_human_review"] is True
    assert result["confidence"] <= 0.2


def test_rubric_store_load_and_endpoint_persistence(school):
    student_id = _seed_student(school)
    stored = rubric_engine.store_rubric(
        school, "PHY-IGCSE-1", "British", "Physics", 9, IGCSE_SCHEME)
    assert stored["rubric_code"] == "PHY-IGCSE-1"
    assert stored["max_marks"] == 10

    loaded = rubric_engine.load_rubric(school, "PHY-IGCSE-1")
    assert loaded is not None
    assert len(loaded["normalized_rubric"]["criteria"]) == 3

    main.API_KEYS = {school: "rubric-test-key"}
    client = TestClient(main.app)
    evaluated = client.post(
        "/api/v1/assessments/evaluate-rubric",
        json={
            "school_id": school,
            "rubric_code": "PHY-IGCSE-1",
            "student_id": student_id,
            "student_response": "I state the formula, calculate acceleration "
                                "and analyse the physical result.",
            "course_code": "PHY-9",
            "assessment_ref": "IGCSE-P1",
        },
        headers={"X-API-Key": "rubric-test-key"},
    )
    assert evaluated.status_code == 200, evaluated.text
    body = evaluated.json()
    assert body["persisted_grade"]["submission_id"]
    assert body["persisted_grade"]["source_system"] == "igcse_ib_rubric"
    assert body["persisted_grade"]["raw_score"] == body["total_score"]

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT anomaly_status, adjudicated_by FROM grade_submissions "
            "WHERE school_id=%s AND source_system='igcse_ib_rubric'",
            (school,),
        )
        row = cur.fetchone()
    assert row[0] == "CLEAN"
    assert row[1] is None  # awaiting coordinator sign-off


def test_rubric_endpoint_can_store_via_api(school):
    main.API_KEYS = {school: "rubric-test-key"}
    client = TestClient(main.app)
    response = client.post(
        "/api/v1/assessments/rubrics",
        json={
            "school_id": school, "rubric_code": "BIO-IB-1",
            "curriculum_track": "IB", "subject": "Biology",
            "grade_level": 11,
            "raw_scheme": {
                "criteria": [
                    {"name": "Explain diffusion", "marks": 5, "dimension": "UNDERSTAND"},
                ]
            },
        },
        headers={"X-API-Key": "rubric-test-key"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rubric"]["curriculum_track"] == "IB"
    assert body["rubric"]["normalized_rubric"]["criteria"][0]["cognitive_dimension"] == "UNDERSTAND"
