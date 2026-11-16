"""ALAN-1 Day 8 — M7 timetable disruption repair + exam proposal.

The invariants under test:

* three absent teachers produce a repaired grid with no double-booking;
* statutory Arabic/Islamic/UAE Social Studies minutes stay at 100%;
* a statutory specialist is never pulled into general cover;
* an uncoverable statutory lesson stays visible as a gap and is audited;
* a teacher's self-view is read-only and cannot generate;
* a teacher (and a PE teacher) gets 403 on repair; leadership passes;
* the exam proposal shows its rejected dates and statutory displacement;
* an impossible window refuses with ``EXAM_WINDOW_EXHAUSTED`` and audits;
* no approval or outbox row is created by any draft.

Every teacher, class and slot here is synthetic.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
from alan import timetable
from alan.ddl import ALAN_DDL, PG_CONFIG

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day8-test-secret-0123456789")

SCHOOL = f"pytest_timetable_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_timetable_other_{uuid.uuid4().hex[:6]}"
DAY = 1  # Tuesday
TERM = "TERM-1"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _slot(class_name: str, subject: str, teacher_ref: str,
          period: int, *, day: int = DAY, room: str | None = None) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO timetable_slots
                    (school_id, class_name, subject, teacher_ref, room,
                     day_of_week, period, term)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (school_id, class_name, term, day_of_week, period)
                DO UPDATE SET subject=EXCLUDED.subject,
                              teacher_ref=EXCLUDED.teacher_ref,
                              room=EXCLUDED.room
                """,
                (SCHOOL, class_name, subject, teacher_ref, room, day, period,
                 TERM),
            )
        conn.commit()
    finally:
        conn.close()


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _audit_rows() -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT action, outcome, detail FROM audit_log "
                "WHERE event_type='chat_event' AND school_id=%s "
                "ORDER BY id DESC",
                (SCHOOL,),
            )
            return [{"action": row[0], "outcome": row[1], "detail": row[2]}
                    for row in cur.fetchall()]
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def seeded():
    _apply_schema()
    # A valid 3-class, 4-period day with three absent teachers.
    _slot("7A", "Arabic", "T-ABS-A", 1)
    _slot("7B", "English", "T-GEN1", 1)
    _slot("7C", "Arabic", "T-STAT", 1)
    _slot("7A", "Islamic Studies", "T-ABS-B", 2)
    _slot("7B", "Mathematics", "T-ABS-C", 2)
    _slot("7C", "Science", "T-GEN2", 2)
    _slot("7A", "Mathematics", "T-ABS-C", 3)
    _slot("7B", "Islamic Studies", "T-ABS-B", 3)
    _slot("7C", "English", "T-GEN3", 3)
    _slot("7A", "Science", "T-GEN1", 4)
    _slot("7B", "Arabic", "T-STAT", 4)
    _slot("7C", "Mathematics", "T-GEN2", 4)
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM timetable_slots WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s "
                    "AND event_type='chat_event' AND action IN "
                    "('timetable.repair','exams.proposal')", (school,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "timetable-test-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _session(client: TestClient, person_id: str, role: str,
             school: str = SCHOOL) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_repair_protects_statutory_minutes_and_never_double_books():
    result = timetable.repair(
        SCHOOL, day_of_week=DAY,
        absent_teacher_refs=["T-ABS-A", "T-ABS-B", "T-ABS-C"], term=TERM)
    assert result["status"] == "OK", result["uncovered"]
    assert result["statutory"]["total"] == 5
    assert result["statutory"]["covered"] == 5
    assert result["statutory"]["percent"] == 100.0
    assert result["statutory"]["minutes_covered"] == result["statutory"]["minutes_total"]

    assignments = result["assignments"]
    assert {item["absent_teacher_ref"] for item in assignments} == {
        "T-ABS-A", "T-ABS-B", "T-ABS-C"}
    # No absent teacher is used as cover.
    assert not ({item["cover_teacher_ref"] for item in assignments}
                & {"T-ABS-A", "T-ABS-B", "T-ABS-C"})
    # No teacher is double-booked in a period.
    seen = {(item["period"], item["cover_teacher_ref"]) for item in assignments}
    assert len(seen) == len(assignments)
    assert result["save_clicked"] is False
    assert result["alan_can_write"] is False


def test_statutory_specialist_is_not_pulled_into_general_cover():
    result = timetable.repair(
        SCHOOL, day_of_week=DAY,
        absent_teacher_refs=["T-ABS-A", "T-ABS-B", "T-ABS-C"], term=TERM)
    statutory_teachers = {"T-ABS-A", "T-ABS-B", "T-STAT"}
    for item in result["assignments"]:
        if not item["statutory"]:
            assert item["cover_teacher_ref"] not in statutory_teachers


def test_a_statutory_gap_is_visible_and_audited():
    # A second day with one statutory lesson and no other teacher to cover it.
    _slot("9A", "Arabic", "T-ONLY", 1, day=4)
    result = timetable.repair(
        SCHOOL, day_of_week=4, absent_teacher_refs=["T-ONLY"], term=TERM)
    assert result["status"] == "PARTIAL"
    assert result["statutory"]["percent"] == 0.0
    assert result["uncovered"][0]["reason_code"] == "NO_QUALIFIED_COVER"
    rows = _audit_rows()
    assert any(row["action"] == "timetable.repair"
               and row["outcome"] == "STATUTORY_MINUTES_LOST"
               for row in rows)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM timetable_slots WHERE school_id=%s "
                        "AND class_name='9A'", (SCHOOL,))
        conn.commit()
    finally:
        conn.close()


def test_self_view_is_read_only(client):
    body = timetable.read_self(SCHOOL, teacher_ref="T-GEN1", term=TERM,
                               day_of_week=DAY)
    assert body["status"] == "OK"
    assert body["count"] == 2
    assert body["read_only"] is True
    assert body["can_generate"] is False
    assert all(slot["teacher_ref"] == "T-GEN1" for slot in body["slots"])

    response = client.get(
        "/api/v1/chat/timetable/self",
        headers=_session(client, "T-GEN1", "teacher"))
    assert response.status_code == 200, response.text
    assert response.json()["read_only"] is True


def test_teacher_and_pe_teacher_cannot_generate(client):
    payload = {"day_of_week": DAY,
               "absent_teacher_refs": ["T-ABS-A"], "term": TERM}
    for role in ("teacher", "pe_teacher"):
        response = client.post("/api/v1/chat/timetable/repair",
                               json=payload,
                               headers=_session(client, "T-1", role))
        assert response.status_code == 403, (role, response.text)


def test_leadership_repair_succeeds_and_body_tenant_is_refused(client):
    headers = _session(client, "P-1", "principal")
    response = client.post(
        "/api/v1/chat/timetable/repair",
        json={"day_of_week": DAY,
              "absent_teacher_refs": ["T-ABS-A", "T-ABS-B", "T-ABS-C"],
              "term": TERM},
        headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["statutory"]["percent"] == 100.0

    spoofed = client.post(
        "/api/v1/chat/timetable/repair",
        json={"day_of_week": DAY, "absent_teacher_refs": ["T-ABS-A"],
              "term": TERM, "school_id": OTHER},
        headers=headers)
    assert spoofed.status_code == 403, spoofed.text


def test_exam_proposal_shows_its_trade_offs_and_displacement():
    result = timetable.exam_proposal(
        SCHOOL,
        window_start=date(2026, 12, 8),
        window_end=date(2026, 12, 9),
        exams=[
            {"subject": "Physics", "grade_level": 9, "candidates": 20},
            {"subject": "Chemistry", "grade_level": 9, "candidates": 20},
        ],
        rooms=[{"name": "Hall A", "capacity": 100}],
        invigilators=["INV-1"],
        term=TERM,
        max_per_day=1,
    )
    assert result["status"] == "OK"
    assert result["scheduled"] == 2
    assert [item["date"] for item in result["proposal"]] == [
        "2026-12-08", "2026-12-09"]
    assert any(
        rejected["reason"] == "DAILY_CAP"
        for rejected in result["proposal"][1]["rejected_dates"]
    )
    assert result["trade_offs"]
    assert result["statutory_displaced"]["lessons"] > 0
    assert any("statutory lesson" in line for line in result["trade_offs"])
    assert result["save_clicked"] is False


def test_exam_proposal_refuses_an_impossible_window():
    result = timetable.exam_proposal(
        SCHOOL,
        window_start=date(2026, 12, 12),  # Saturday
        window_end=date(2026, 12, 13),    # Sunday
        exams=[{"subject": "Physics", "grade_level": 9, "candidates": 20}],
        rooms=[{"name": "Hall A", "capacity": 100}],
        invigilators=["INV-1"],
        term=TERM,
    )
    assert result["status"] == "REFUSED"
    assert result["refusal_code"] == "EXAM_WINDOW_EXHAUSTED"
    rows = _audit_rows()
    assert any(row["action"] == "exams.proposal"
               and row["outcome"] == "REFUSED" for row in rows)


def test_exam_proposal_validates_its_inputs():
    with pytest.raises(ValueError):
        timetable.exam_proposal(
            SCHOOL, window_start=date(2026, 12, 9),
            window_end=date(2026, 12, 8),
            exams=[{"subject": "Physics", "grade_level": 9}],
            rooms=[{"name": "Hall A", "capacity": 100}],
            invigilators=["INV-1"], term=TERM)
    with pytest.raises(ValueError):
        timetable.exam_proposal(
            SCHOOL, window_start=date(2026, 12, 8),
            window_end=date(2026, 12, 9),
            exams=[{"subject": "Physics", "grade_level": 9}],
            rooms=[], invigilators=["INV-1"], term=TERM)


def test_drafts_create_no_approval_or_outbox_rows(client):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    timetable.repair(SCHOOL, day_of_week=DAY,
                     absent_teacher_refs=["T-ABS-A"], term=TERM)
    timetable.exam_proposal(
        SCHOOL, window_start=date(2026, 12, 8),
        window_end=date(2026, 12, 9),
        exams=[{"subject": "Physics", "grade_level": 9, "candidates": 20}],
        rooms=[{"name": "Hall A", "capacity": 100}],
        invigilators=["INV-1"], term=TERM)
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before
