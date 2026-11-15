"""ALAN-1 Day 7 — grading moderation in Alan.

The invariants under test:

* the queue counts match the seeded ``grading_submissions`` rows;
* moving one seeded submission to another status moves exactly one count;
* a rubric submission enters ``NEEDS_REVIEW`` and cannot be published;
* publishing with moderation done still returns ``PENDING_HUMAN_APPROVAL``
  (the second key), never ``PUBLISHED``;
* the typed refusals are the engine's own codes;
* the endpoint is read-only: zero approval and zero outbox rows;
* the read is tenant-scoped and works with ``MSOE_LLM_EXTERNAL=off``.

Every student, assessment and submission here is synthetic.
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import grading_engine
import main
from alan import grading_moderation

SCHOOL = f"pytest_moderation_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_moderation_other_{uuid.uuid4().hex[:6]}"
KEY = "moderation-test-key"


def _connect():
    return psycopg2.connect(**grading_engine.PG_CONFIG, connect_timeout=5)


def _student(school_id: str, source_id: str, first: str) -> int:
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
                VALUES (%s,%s,%s,'Synthetic','F',9,'British','Synthetic School',
                        'Dubai','UAE','Synthetic Guardian','guardian@example.test',
                        '+971500000010','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (school_id, source_id, first),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _mcq(no: int = 1) -> dict:
    return {
        "question_no": no,
        "question_type": "mcq",
        "prompt": f"Synthetic question {no}",
        "max_marks": 1,
        "answer_key": {"options": ["Newton", "Joule", "Watt"], "correct": "A"},
    }


def _essay(no: int = 1) -> dict:
    return {
        "question_no": no,
        "question_type": "essay",
        "prompt": "Synthetic essay prompt",
        "max_marks": 2,
        "rubric": {"criteria": [
            {"name": "Weight", "max_marks": 1, "keywords": ["weight", "gravity"]},
            {"name": "Drag", "max_marks": 1, "keywords": ["air resistance", "drag"]},
        ]},
    }


def _assessment(question: dict, title: str) -> dict:
    return grading_engine.create_assessment(
        SCHOOL, created_by="pytest", title=title, subject="Physics",
        grade_level=9, curriculum_track="IGCSE", questions=[question],
        status="ACTIVE",
    )


def _grade(assessment: dict, student_id: int,
           answers: list[dict]) -> dict:
    submission = grading_engine.ingest_submission(
        SCHOOL, assessment["assessment_id"], student_id=student_id,
        answers=answers,
    )
    return grading_engine.grade_submission(
        SCHOOL, submission["submission_id"], actor="pytest")


def _purge(submission_id: int, assessment_id: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM approval_actions WHERE school_id=%s AND "
                "payload->>'grading_submission_id'=%s",
                (SCHOOL, str(submission_id)))
            for table in ("grading_reviews", "grading_runs", "grading_answers"):
                cur.execute(
                    f"DELETE FROM {table} WHERE school_id=%s AND submission_id=%s",
                    (SCHOOL, submission_id))
            cur.execute(
                "DELETE FROM grading_submissions WHERE school_id=%s AND submission_id=%s",
                (SCHOOL, submission_id))
            cur.execute(
                "DELETE FROM grading_questions WHERE school_id=%s AND assessment_id=%s",
                (SCHOOL, assessment_id))
            cur.execute(
                "DELETE FROM grading_assessments WHERE school_id=%s AND assessment_id=%s",
                (SCHOOL, assessment_id))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def seeded():
    grading_engine.ensure_schema(force=True)
    student_a = _student(SCHOOL, "MOD-A", "Amina")
    student_b = _student(SCHOOL, "MOD-B", "Bilal")

    mcq_assessment = _assessment(_mcq(), "Synthetic MCQ check")
    essay_assessment = _assessment(_essay(), "Synthetic rubric check")

    needs_review = _grade(
        essay_assessment, student_a,
        [{"question_no": 1, "response_text": "weight and drag"}])
    assert needs_review["status"] == "NEEDS_REVIEW"

    ready = _grade(
        mcq_assessment, student_b, [{"question_no": 1, "response_text": "A"}])
    ready = grading_engine.recompute_submission(
        SCHOOL, ready["submission_id"])
    assert ready["status"] == "READY"

    pending = _grade(
        mcq_assessment, student_a, [{"question_no": 1, "response_text": "A"}])
    pending = grading_engine.recompute_submission(
        SCHOOL, pending["submission_id"])
    staged = grading_engine.publish_submission(
        SCHOOL, pending["submission_id"], actor="pytest",
        approval_store=main.approval_store)
    assert staged["status"] == "PENDING_APPROVAL"

    published = _grade(
        mcq_assessment, student_b, [{"question_no": 1, "response_text": "A"}])
    published = grading_engine.recompute_submission(
        SCHOOL, published["submission_id"])
    refused = _grade(
        mcq_assessment, student_a, [{"question_no": 1, "response_text": "A"}])
    refused = grading_engine.recompute_submission(
        SCHOOL, refused["submission_id"])

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grading_submissions SET status='PUBLISHED' "
                "WHERE school_id=%s AND submission_id=%s",
                (SCHOOL, published["submission_id"]))
            cur.execute(
                "UPDATE grading_submissions SET status='REFUSED', "
                "anomaly_reasons='[\"SCORE_OUTLIER\",\"ARABIC_CER_HIGH_RISK\"]'::jsonb "
                "WHERE school_id=%s AND submission_id=%s",
                (SCHOOL, refused["submission_id"]))
            cur.execute(
                "UPDATE grading_submissions SET anomaly_reasons='[]'::jsonb "
                "WHERE school_id=%s AND submission_id<>%s",
                (SCHOOL, refused["submission_id"]))
        conn.commit()
    finally:
        conn.close()

    yield {
        "needs_review": needs_review["submission_id"],
        "refused": refused["submission_id"],
        "essay_assessment": essay_assessment["assessment_id"],
    }

    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                for table in ("grading_reviews", "grading_runs",
                              "grading_answers", "grading_submissions",
                              "grading_questions", "grading_assessments"):
                    cur.execute(f"DELETE FROM {table} WHERE school_id=%s",
                                (school,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                            (school,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: KEY, OTHER: "other-moderation-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _get(client: TestClient, key: str = KEY) -> dict:
    response = client.get("/api/v1/chat/grading/moderation",
                          headers={"X-API-Key": key})
    assert response.status_code == 200, response.text
    return response.json()


def _count(table: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {table}")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def test_counts_match_seeded_rows(client):
    body = _get(client)
    assert body["queue"] == {
        "NEEDS_REVIEW": 1,
        "READY": 1,
        "PENDING_APPROVAL": 1,
        "PUBLISHED": 1,
        "REFUSED": 1,
    }
    assert body["total"] == 5
    assert {item["code"]: item["count"] for item in body["anomalies"]} == {
        "SCORE_OUTLIER": 1,
        "ARABIC_CER_HIGH_RISK": 1,
    }
    assert body["unresolved_answers"] == 1
    assert body["two_key"]["unmoderated"] == 1
    assert body["two_key"]["moderated_unpublished"] == 1
    assert body["two_key"]["pending_approval"] == 1
    assert body["two_key"]["published"] == 1
    assert "two-key" in body["two_key"]["rule"]
    assert body["next_action"].startswith("1 submission(s) need")
    assert body["evidence"]["row_count"] == 5
    assert body["alan_can_write"] is False


def test_one_status_change_moves_exactly_one_count(client, seeded):
    before = _get(client)["queue"]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grading_submissions SET status='READY' "
                "WHERE school_id=%s AND submission_id=%s",
                (SCHOOL, seeded["needs_review"]))
        conn.commit()
        after = _get(client)["queue"]
        assert after["NEEDS_REVIEW"] == before["NEEDS_REVIEW"] - 1
        assert after["READY"] == before["READY"] + 1
        for status in ("PENDING_APPROVAL", "PUBLISHED", "REFUSED"):
            assert after[status] == before[status], status
    finally:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grading_submissions SET status='NEEDS_REVIEW' "
                "WHERE school_id=%s AND submission_id=%s",
                (SCHOOL, seeded["needs_review"]))
        conn.commit()
        conn.close()


def test_a_rubric_submission_requires_review(client):
    body = _get(client)
    assert body["queue"]["NEEDS_REVIEW"] == 1
    assert body["unresolved_answers"] == 1
    refusals = {item["code"]: item for item in body["refusals"]}
    assert set(refusals) == {"GRADING_NEEDS_REVIEW", "GRADING_NOT_READY"}
    assert refusals["GRADING_NEEDS_REVIEW"]["count"] == 1
    assert refusals["GRADING_NOT_READY"]["count"] == 1


def test_publish_without_moderation_is_refused(client, seeded):
    approvals_before = _count("approval_actions")
    with pytest.raises(grading_engine.GradingError) as blocked:
        grading_engine.publish_submission(
            SCHOOL, seeded["needs_review"], actor="pytest",
            approval_store=main.approval_store)
    assert blocked.value.code == "GRADING_NOT_READY"
    assert _count("approval_actions") == approvals_before
    assert grading_engine.get_submission(
        SCHOOL, seeded["needs_review"])["status"] == "NEEDS_REVIEW"


def test_publish_with_moderation_still_needs_the_second_key(client):
    assessment = _assessment(_essay(), "Synthetic two-key check")
    submission = _grade(
        assessment, _student(SCHOOL, f"MOD-{uuid.uuid4().hex[:6]}", "Hind"),
        [{"question_no": 1, "response_text": "weight and drag"}])
    try:
        assert submission["status"] == "NEEDS_REVIEW"
        for answer in submission["answers"]:
            submission = grading_engine.review_answer(
                SCHOOL, submission["submission_id"], answer["answer_id"],
                reviewer="pytest-teacher", decision="ACCEPT",
                reason="Synthetic moderation complete.")
        assert submission["status"] == "READY"

        staged = grading_engine.publish_submission(
            SCHOOL, submission["submission_id"], actor="pytest-teacher",
            approval_store=main.approval_store)
        # First key done, second key outstanding: never PUBLISHED here.
        assert staged["status"] == "PENDING_APPROVAL"
        assert staged["approval_id"]
        record = main.approval_store.get(staged["approval_id"])
        assert record["status"] == "PENDING_HUMAN_APPROVAL"
        current = grading_engine.get_submission(
            SCHOOL, submission["submission_id"])
        assert current["status"] == "PENDING_APPROVAL"
    finally:
        _purge(submission["submission_id"],
               assessment["assessment_id"])


def test_moderation_endpoint_creates_no_approval_or_outbox_rows(client):
    approvals_before = _count("approval_actions")
    outbox_before = _count("action_outbox")
    for _ in range(3):
        body = _get(client)
        assert body["status"] == "OK"
    assert _count("approval_actions") == approvals_before
    assert _count("action_outbox") == outbox_before


def test_tenant_isolation(client):
    body = _get(client, "other-moderation-key")
    assert body["school_id"] == OTHER
    assert body["queue"] == {
        "NEEDS_REVIEW": 0,
        "READY": 0,
        "PENDING_APPROVAL": 0,
        "PUBLISHED": 0,
        "REFUSED": 0,
    }
    assert body["total"] == 0
    assert body["anomalies"] == []
    assert body["unresolved_answers"] == 0


def test_offline_summary_is_deterministic(client):
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = _get(client)
    second = _get(client)
    for key in ("queue", "total", "anomalies", "unresolved_answers",
                "two_key", "refusals", "next_action", "policy_pack_version"):
        assert first[key] == second[key], key
