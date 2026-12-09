"""ALAN-1 Day 13 — Arabic staff mode: intents, refusals and clause captions.

These tests exercise the deterministic router and the real PostgreSQL chat path
with the same TestClient pattern as ``test_alan_chat.py``.  Every student row is
synthetic; no real parent contact, EID or school record is used.

The invariants under test:

* an Arabic phrase routes to the same tool as its English equivalent;
* Arabic aliases never change an English route;
* a grounded Arabic answer carries the same evidence fields as English
  (source, as_of, query_hash, row_count, clause_id, policy_pack_version);
* an ungrounded Arabic question is a typed refusal with an Arabic reason, not
  a plausible answer;
* a clause with no Arabic title stays untranslated — the loaded pack supplies
  no ``title_ar``/``heading_ar`` and the backend never invents one;
* no approval or outbox row is created by any chat answer;
* ``MSOE_LLM_EXTERNAL=off`` is the deterministic path.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
import policy_pack
from agent import policy as agent_policy
from alan import blocks, chat_service, concierge, evidence
from alan.ddl import ALAN_DDL, PG_CONFIG

API_KEY = "alan-arabic-test-key"


# ---------------------------------------------------------------------------
# Fixtures (synthetic rows only)
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_alan_arabic_{uuid.uuid4().hex[:10]}"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=3)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _seed_students(school_id: str, grade: int, count: int = 3) -> list[int]:
    ids: list[int] = []
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for index in range(count):
                cur.execute(
                    """
                    INSERT INTO students (
                        school_id, source_student_id, first_name, last_name,
                        gender, date_of_birth, grade_level, curriculum_track,
                        school_name, emirate, nationality, parent_full_name,
                        parent_email, parent_phone, vaccination_status,
                        enrollment_date
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING student_id
                    """,
                    (school_id, f"SYN-{uuid.uuid4().hex[:8]}",
                     "Synthetic", f"Student{index}", "F", date(2013, 1, 1),
                     grade, "CBSE", "Synthetic Test School", "Dubai", "UAE",
                     "Synthetic Parent", "parent@example.test",
                     "+971 50 000 0000", "up_to_date", date(2022, 9, 1)),
                )
                ids.append(int(cur.fetchone()[0]))
        conn.commit()
    finally:
        conn.close()
    return ids


def _seed_absences(school_id: str, student_id: int,
                   days: list[date]) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for day in days:
                cur.execute(
                    """
                    INSERT INTO attendance_logs
                        (student_id, school_id, attendance_date, status)
                    VALUES (%s, %s, %s, 'absent')
                    """,
                    (student_id, school_id, day),
                )
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ("chat_messages", "agent_steps", "agent_runs",
                          "chat_threads", "attendance_logs", "students"):
                cur.execute(f"DELETE FROM {table} WHERE school_id = %s",
                            (school_id,))
        conn.commit()
    finally:
        conn.close()


def _count(table: str, school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {table} WHERE school_id = %s",
                        (school_id,))
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _count_outbox(school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
                "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
                (school_id,),
            )
            return int(cur.fetchone()[0])
    finally:
        conn.close()


@pytest.fixture()
def school(monkeypatch):
    sid = _new_school()
    _apply_schema()
    monkeypatch.setattr(main, "API_KEYS", {sid: API_KEY})
    policy_pack.register_school_pack(sid, policy_pack.default_pack_dir())
    try:
        yield sid
    finally:
        _cleanup(sid)
        policy_pack.clear_school_pack_registry()
        chat_service._REGISTRY.clear()


def _headers() -> dict[str, str]:
    return {"X-API-Key": API_KEY}


def _client() -> TestClient:
    return TestClient(main.app)


def _create_thread(client: TestClient) -> str:
    response = client.post("/api/v1/chat/threads",
                           json={"title": "Arabic test thread"},
                           headers=_headers())
    assert response.status_code == 201, response.text
    return response.json()["thread"]["thread_id"]


def _ask(client: TestClient, thread_id: str, content: str) -> None:
    response = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        json={"content": content}, headers=_headers(),
    )
    assert response.status_code == 202, response.text


def _wait_for_answer(client: TestClient, thread_id: str,
                     timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/chat/threads/{thread_id}",
                              headers=_headers())
        assert response.status_code == 200, response.text
        body = response.json()
        answers = [m for m in body["messages"] if m["role"] == "assistant"]
        if answers:
            return body
        time.sleep(0.1)
    pytest.fail(f"no Arabic answer for {thread_id}: {json.dumps(body)[:600]}")


def _answer(body: dict) -> dict:
    return [m for m in body["messages"] if m["role"] == "assistant"][0]


def _pills(answer: dict, kind: str) -> list[dict]:
    return [p for p in answer["evidence"] if p.get("kind") == kind]


def _blocks(answer: dict, kind: str) -> list[dict]:
    return [b for b in answer.get("blocks", []) if b.get("kind") == kind]


# ---------------------------------------------------------------------------
# Deterministic routing: Arabic aliases and English stability
# ---------------------------------------------------------------------------

def test_arabic_roster_variants_route_to_the_roster_tool() -> None:
    for text, grade in (
        ("كم عدد الطلاب في الصف 9؟", 9),
        ("كم عدد الطلاب في الصف ٩؟", 9),
        ("كم عدد الطلاب في الصف التاسع؟", 9),
        ("كم عدد الطلاب في الصف الحادي عشر؟", 11),
    ):
        routed = concierge.route(text)
        assert routed.intent == "roster", text
        assert [step.tool for step in routed.steps] == ["roster.query"], text
        assert routed.steps[0].args["grades"] == [grade], text


def test_arabic_attendance_routes_to_the_same_two_steps_as_english() -> None:
    arabic = concierge.route("ما هي نسبة الحضور في الصف 9؟")
    english = concierge.route("attendance for grade 9")
    assert arabic.intent == english.intent == "attendance"
    assert [step.tool for step in arabic.steps] == [
        step.tool for step in english.steps
    ] == ["attendance.classify", "policy.lookup"]
    assert arabic.steps[0].args == english.steps[0].args


def test_arabic_policy_and_risk_questions_resolve_the_same_clause() -> None:
    arabic = concierge.route("ما هي سياسة الغياب المزمن؟")
    english = concierge.route("policy on chronic attendance")
    assert arabic.intent == english.intent == "policy"
    assert arabic.steps[0].tool == english.steps[0].tool == "policy.lookup"
    assert arabic.steps[0].args == english.steps[0].args


def test_arabic_clinic_and_grading_intents_exist_without_new_tools() -> None:
    assert concierge.route("ما هي سياسة الدواء؟").steps[0].tool == "policy.lookup"
    assert agent_policy.classify_intent("ما هي درجات الطالب؟") == "grading"
    # Alan Brain v2.1 hands the recognised grading intent to the agent
    # runtime instead of the Day 2 refusal.
    grading_route = concierge.route("ما هي درجات الطالب؟")
    assert grading_route.intent == "grading"
    assert not grading_route.refused


def test_arabic_evidence_path_routes_to_the_graph_tool() -> None:
    routed = concierge.route("أظهر مسار الأدلة للتحصين")
    assert routed.intent == "policy"
    assert routed.steps[0].tool == "graph.evidence_path"
    assert routed.steps[0].args["risk_type"] == "VACCINATION_EXPIRED"


def test_english_routes_are_unchanged_and_never_gain_arabic_text() -> None:
    cases = (
        ("How many students in grade 9?", "roster.query"),
        ("attendance for grade 7", "attendance.classify"),
        ("policy on chronic attendance", "policy.lookup"),
        ("/graph vaccination", "graph.evidence_path"),
    )
    for text, tool in cases:
        routed = concierge.route(text)
        assert routed.steps[0].tool == tool, text
        assert not concierge.has_arabic(routed.refusal_reason), text


def test_arabic_refusal_is_typed_and_localized() -> None:
    routed = concierge.route("ما هو الطقس اليوم؟")
    assert routed.refused
    assert routed.refusal_code == agent_policy.REFUSAL_NO_EVIDENCE
    assert concierge.has_arabic(routed.refusal_reason)
    assert "NO_EVIDENCE" not in routed.refusal_reason


def test_offline_mode_selects_the_deterministic_router() -> None:
    assert os.environ["MSOE_LLM_EXTERNAL"] == "off"
    routed = concierge.route("كم عدد الطلاب؟")
    assert routed.steps[0].tool == "roster.query"


# ---------------------------------------------------------------------------
# Clause captions: pass through only when the pack supplies Arabic
# ---------------------------------------------------------------------------

def test_loaded_pack_has_no_arabic_clause_title() -> None:
    clause = policy_pack.clause_for_risk("default", "CHRONIC_ATTENDANCE")
    assert clause is not None
    assert clause["heading"]
    assert "title_ar" not in clause
    assert "heading_ar" not in clause


def test_policy_pill_copies_an_arabic_title_only_when_present() -> None:
    base = {
        "kind": "policy_clause",
        "clause_id": "x.md:1",
        "clause_number": "1",
        "policy_title": "Attendance",
        "heading": "Staged warning",
        "source_file": "x.md",
    }
    without = evidence.pill_from_evidence(
        base, as_of="2026-11-19T00:00:00+00:00", qhash="h", version=None,
    )
    assert "title_ar" not in without
    assert "heading_ar" not in without

    with_ar = evidence.pill_from_evidence(
        {**base, "title_ar": "عنوان عربي", "heading_ar": "عنوان البند"},
        as_of="2026-11-19T00:00:00+00:00", qhash="h", version=None,
    )
    assert with_ar["title_ar"] == "عنوان عربي"
    assert with_ar["heading_ar"] == "عنوان البند"


def test_clause_block_copies_arabic_only_when_present() -> None:
    run = {
        "status": "SUCCEEDED",
        "ended_at": "2026-11-19T00:00:00+00:00",
        "steps": [{
            "phase": "ACT", "status": "EXECUTED", "tool": "policy.lookup",
            "args_digest": "abc",
            "evidence": [{
                "kind": "policy_clause",
                "clause_id": "x.md:1",
                "clause_number": "1",
                "policy_title": "Attendance",
                "heading": "Staged warning",
                "source_file": "x.md",
            }],
        }],
    }
    block = blocks.blocks_for_run(run, "default")[0]
    assert block["title"] == "Attendance"
    assert block["heading"] == "Staged warning"
    assert "title_ar" not in block
    assert "heading_ar" not in block


# ---------------------------------------------------------------------------
# End-to-end Arabic chat under MSOE_LLM_EXTERNAL=off
# ---------------------------------------------------------------------------

def test_arabic_roster_question_is_grounded_with_the_evidence_contract(school) -> None:
    _seed_students(school, 9, 3)
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "كم عدد الطلاب في الصف ٩؟")

    body = _wait_for_answer(client, thread_id)
    assert body["run"]["status"] == "SUCCEEDED"
    answer = _answer(body)

    roster = _pills(answer, "roster")
    assert len(roster) == 1, answer["evidence"]
    pill = roster[0]
    assert pill["source"] == "students"
    assert pill["row_count"] == 3
    assert pill["grade_level"] == 9
    assert pill["as_of"]
    assert pill["query_hash"]
    assert pill["policy_pack_version"].startswith("sha256:")

    metrics = _blocks(answer, "metric")
    assert len(metrics) == 1
    assert metrics[0]["value"] == 3
    assert metrics[0]["policy_pack_version"].startswith("sha256:")

    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0


def test_arabic_attendance_question_cites_the_clause_without_inventing_arabic(
    school,
) -> None:
    student_ids = _seed_students(school, 9, 1)
    _seed_absences(school, student_ids[0],
                   [date(2026, 9, 7), date(2026, 9, 14)])
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "ما هو الحضور في الصف 9؟")

    body = _wait_for_answer(client, thread_id)
    assert body["run"]["status"] == "SUCCEEDED"
    answer = _answer(body)

    assert _pills(answer, "attendance"), answer["evidence"]
    policy = _pills(answer, "policy")
    assert policy, answer["evidence"]
    assert policy[0]["clause_id"]
    assert policy[0]["policy_pack_version"].startswith("sha256:")
    assert "title_ar" not in policy[0]

    clause = _blocks(answer, "clause")
    assert clause, answer["blocks"]
    assert clause[0]["clause_id"] == policy[0]["clause_id"]
    assert clause[0]["title"]
    assert "title_ar" not in clause[0]
    assert "heading_ar" not in clause[0]

    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0


def test_arabic_ungrounded_question_is_a_localized_typed_refusal(school) -> None:
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "ما هو الطقس اليوم؟")

    body = _wait_for_answer(client, thread_id)
    assert body["run"]["status"] == "REFUSED"
    answer = _answer(body)

    refusal = _pills(answer, "refusal")
    assert len(refusal) == 1
    assert refusal[0]["code"] == "NO_EVIDENCE"
    assert concierge.has_arabic(refusal[0]["reason"])
    assert refusal[0]["policy_pack_version"].startswith("sha256:")
    assert _blocks(answer, "metric") == []
    assert answer["content"].startswith("لم أستطع إكمال ذلك الآن.")
    assert "جرّب" in answer["content"]
    assert concierge.has_arabic(answer["content"])

    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0


# ---------------------------------------------------------------------------
# Day 21 — the Arabic voice fixtures use routes that already exist offline
# ---------------------------------------------------------------------------

from alan import voice as voice_service


def test_arabic_voice_fixtures_route_to_grounded_tools() -> None:
    push = voice_service.fixture_transcript("push_to_talk", "ar")
    push_route = concierge.route(push)
    assert push_route.intent == "roster"
    assert push_route.steps[0].tool == "roster.query"
    assert push_route.steps[0].args["grades"] == [9]

    hands = voice_service.fixture_transcript("hands_free", "ar")
    hands_route = concierge.route(hands)
    assert hands_route.steps[0].tool == "roster.query"
    assert hands_route.steps[0].args["grades"] == [10]

    call = voice_service.fixture_transcript("call_assist", "ar")
    call_route = concierge.route(call)
    assert call_route.steps[0].tool == "policy.lookup"
    assert call_route.steps[0].args["risk_type"] == "CHRONIC_ATTENDANCE"


def test_arabic_voice_fixture_is_a_real_supported_phrase_not_a_new_intent() -> None:
    push = voice_service.fixture_transcript("push_to_talk", "ar")
    assert concierge.has_arabic(push)
    # The existing Arabic router accepts the phrase; the voice layer adds no
    # intent, no clause and no student fact of its own.
    assert "الطلاب" in push
    assert concierge.route(push).refused is False
