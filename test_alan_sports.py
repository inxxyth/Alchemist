"""ALAN-1 Day 8 — M9 sports team-sheet clearance gate.

The invariants under test:

* a squad blocks a student with an open clinic episode and a student with no
  signed sports consent;
* a cleared student with both gates passes;
* a category gender mismatch blocks by name;
* the sheet is not "ready" while any entry is blocked;
* the gate writes nothing: ``sports_entries`` keeps its status and no
  approval/outbox row is created;
* the read is tenant-scoped; a PE teacher may read it and a teacher may not;
* an event with no nomination is ``NO_EVIDENCE``, not a fake clear.

Every student, clinic row and consent here is synthetic.
"""

from __future__ import annotations

import os
import secrets
import time
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import clinic_service
import main
from alan import sports
from alan.ddl import ALAN_DDL, PG_CONFIG

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day8-test-secret-0123456789")

SCHOOL = f"pytest_sports_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_sports_other_{uuid.uuid4().hex[:6]}"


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
    clinic_service.ensure_schema(force=True)


def _student(first: str, gender: str = "M", grade: int = 8) -> int:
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
                VALUES (%s,%s,%s,'Synthetic',%s,%s,'British',
                        'Synthetic Sports School','Dubai','UAE',
                        'Synthetic Guardian','guardian@example.test',
                        '+971500000020','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL, f"SP-{uuid.uuid4().hex[:8]}", first, gender, grade),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _consent(student_id: int, *, slug: str = "SPORTS_PARTICIPATION") -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO consent_tokens
                    (token_hash, school_id, student_id, policy_slug,
                     expires_at, consumed_at, consent_given)
                VALUES (%s,%s,%s,%s,%s,NOW(),TRUE)
                """,
                (secrets.token_hex(32), SCHOOL, student_id, slug,
                 datetime.now(timezone.utc) + timedelta(days=90)),
            )
        conn.commit()
    finally:
        conn.close()


def _episode(student_id: int, *, status: str, outcome: str | None,
             days_ago: int = 1) -> None:
    opened = datetime.now(timezone.utc) - timedelta(days=days_ago)
    closed = opened + timedelta(hours=2) if status == "CLOSED" else None
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO clinic_episodes
                    (school_id, student_id, opened_at, closed_at, opened_by,
                     arrival_source, presenting_complaint, triage_level,
                     outcome, status)
                VALUES (%s,%s,%s,%s,'pytest','walk_in','SYNTHETIC',
                        'routine',%s,%s)
                """,
                (SCHOOL, student_id, opened, closed, outcome, status),
            )
        conn.commit()
    finally:
        conn.close()


def _event(name: str, category_id: int | None, *,
           on: date | None = None) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sports_events
                    (school_id, category_id, name, scheduled_on, venue)
                VALUES (%s,%s,%s,%s,'Synthetic Field') RETURNING event_id
                """,
                (SCHOOL, category_id, name, on or date(2026, 12, 10)),
            )
            event_id = int(cur.fetchone()[0])
        conn.commit()
        return event_id
    finally:
        conn.close()


def _category(name: str, gender: str = "mixed") -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sports_categories (school_id, name, age_group, "
                "gender) VALUES (%s,%s,'U14',%s) RETURNING category_id",
                (SCHOOL, name, gender),
            )
            category_id = int(cur.fetchone()[0])
        conn.commit()
        return category_id
    finally:
        conn.close()


def _entry(event_id: int, student_id: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sports_entries (school_id, event_id, student_id, "
                "status) VALUES (%s,%s,%s,'NOMINATED')",
                (SCHOOL, event_id, student_id),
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


@pytest.fixture(scope="module", autouse=True)
def seeded():
    _apply_schema()
    cleared = _student("Amina")
    clinic_case = _student("Bilal")
    non_consented = _student("Hind")
    recent_hospital = _student("Omar")

    _consent(cleared)
    _consent(clinic_case)
    _consent(recent_hospital)
    _episode(clinic_case, status="OPEN", outcome=None)
    _episode(recent_hospital, status="CLOSED", outcome="hospital", days_ago=3)

    mixed = _category("Mixed U14", "mixed")
    female = _category("Girls U14", "female")
    event = _event("Synthetic athletics meet", mixed)
    ready_event = _event("Synthetic relay", mixed)
    girls_event = _event("Synthetic girls' relay", female)
    empty_event = _event("Synthetic empty event", mixed)
    for student_id in (cleared, clinic_case, non_consented, recent_hospital):
        _entry(event, student_id)
    _entry(ready_event, cleared)
    _entry(girls_event, cleared)

    yield {
        "cleared": cleared,
        "clinic": clinic_case,
        "non_consented": non_consented,
        "hospital": recent_hospital,
        "event": event,
        "ready_event": ready_event,
        "girls_event": girls_event,
        "empty_event": empty_event,
    }

    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM sports_entries WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM sports_events WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM sports_categories WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM sports_houses WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM consent_tokens WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM clinic_episodes WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM students WHERE school_id=%s",
                            (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "sports-test-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _session(client: TestClient, person_id: str, role: str) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": SCHOOL,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_blocks_the_uncleared_and_the_non_consented(seeded):
    body = sports.team_sheet(SCHOOL, event_id=seeded["event"])
    assert body["status"] == "BLOCKED"
    assert body["sheet_ready"] is False
    by_student = {row["student_id"]: row for row in body["entries"]}
    assert by_student[seeded["cleared"]]["status"] == "CLEARED"
    assert by_student[seeded["non_consented"]]["status"] == "BLOCKED"
    assert [b["code"] for b in by_student[seeded["non_consented"]]["blockers"]] == [
        "SPORTS_CONSENT_MISSING"]
    assert by_student[seeded["clinic"]]["status"] == "BLOCKED"
    assert "CLINIC_RETURN_TO_PLAY_HOLD" in [
        b["code"] for b in by_student[seeded["clinic"]]["blockers"]]
    assert by_student[seeded["hospital"]]["status"] == "BLOCKED"
    assert "CLINIC_RETURN_TO_PLAY_HOLD" in [
        b["code"] for b in by_student[seeded["hospital"]]["blockers"]]
    assert body["cleared"] == 1
    assert body["blocked"] == 3
    assert body["alan_can_write"] is False


def test_a_fully_cleared_sheet_is_ready(seeded):
    body = sports.team_sheet(SCHOOL, event_id=seeded["ready_event"])
    assert body["status"] == "OK"
    assert body["sheet_ready"] is True
    assert body["cleared"] == 1 and body["blocked"] == 0
    assert body["entries"][0]["blockers"] == []


def test_a_category_gender_mismatch_blocks(seeded):
    body = sports.team_sheet(SCHOOL, event_id=seeded["girls_event"])
    assert body["status"] == "BLOCKED"
    assert "CATEGORY_GENDER_MISMATCH" in [
        blocker["code"] for blocker in body["entries"][0]["blockers"]]


def test_no_nomination_is_no_evidence(seeded):
    body = sports.team_sheet(SCHOOL, event_id=seeded["empty_event"])
    assert body["status"] == "NO_EVIDENCE"
    assert body["sheet_ready"] is False
    assert body["entries"] == []


def test_tenant_isolation(seeded):
    body = sports.team_sheet(OTHER, event_id=seeded["event"])
    assert body["status"] == "NO_EVIDENCE"
    assert body["school_id"] == OTHER


def test_pe_can_read_and_teacher_cannot(client, seeded):
    pe = client.get("/api/v1/chat/sports/team-sheet",
                    params={"event_id": seeded["event"]},
                    headers=_session(client, "PE-1", "pe_teacher"))
    assert pe.status_code == 200, pe.text
    assert pe.json()["status"] == "BLOCKED"

    teacher = client.get("/api/v1/chat/sports/team-sheet",
                         params={"event_id": seeded["event"]},
                         headers=_session(client, "T-1", "teacher"))
    assert teacher.status_code == 403, teacher.text


def test_the_gate_writes_nothing(seeded):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    sports.team_sheet(SCHOOL, event_id=seeded["event"])
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before
    statuses = _count(
        "SELECT COUNT(*) FROM sports_entries WHERE school_id=%s AND "
        "event_id=%s AND status='NOMINATED'", (SCHOOL, seeded["event"]))
    assert statuses == 4
