"""Teacher Sector Spec Step 1 — morning register (backend).

DB-backed (PostgreSQL required, like the Step 0 / grading suites).
Synthetic data only.  Pins docs/sector-teacher.md §4 and the frozen
frontend contract:

* ``GET /api/v1/grading/register?date=YYYY-MM-DD`` lists only the
  caller's assigned grades (fail-closed, §3.1/§3.2), joins the day's
  existing ``attendance_logs`` row (status + source), reports
  ``editable``/``lock_at`` from the office-lock rule, and surfaces
  unconfirmed SIS/clinic rows as discrepancies.
* ``POST /api/v1/grading/register`` is an idempotent upsert — one row
  per student+date always — stamped ``source='teacher_register'``;
  out-of-scope entries are skipped with a reason; a save that
  contradicts a prior SIS/clinic status is recorded as a discrepancy
  (never a silent overwrite); the whole submission is refused once
  the register locks (typed, plain-English, audited).
* The route gate is the attendance rule: ``attendance:read`` is
  satisfied by rank by an ``attendance:propose`` holder (teacher),
  and a nurse (no attendance scope) is denied by the gate.
"""

from __future__ import annotations

import os
import uuid
from datetime import timedelta

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon
from rbac_test_support import session_headers


def _db_available() -> bool:
    try:
        import psycopg2
        from db_config import PG_CONFIG

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=2)
        try:
            return True
        finally:
            conn.close()
    except Exception:
        return False


DB_AVAILABLE = _db_available()
requires_db = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason=(
        "PostgreSQL is not reachable; the register suites need the "
        "database. This is an environment failure, not a mocked pass."
    ),
)

PEOPLE = {
    "principal": "P-PRIN",
    "front_office": "P-FO",
    "teacher3": "P-T3",
    "teacher_none": "P-TNONE",
    "dept": "P-DEPT",
    "nurse": "P-NURSE",
}


def _gst_today():
    from datetime import datetime

    import curfew_guard

    return datetime.now(curfew_guard.GST).date()


def _student(main, school: str, source_id: str, grade: int,
             first: str = "Synthetic") -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,'Register','F',%s,'British','Test School','Dubai',
                    'UAE','Parent Register','reg@example.test','+971500000098',
                    'up_to_date','2026-08-25',TRUE)
            RETURNING student_id
            """,
            (school, source_id, first, grade),
        )
        return int(cur.fetchone()[0])


@pytest.fixture()
def registerdb(monkeypatch):
    import main
    import security

    # Deterministic lock: today's register stays editable until 23:59 GST
    # unless a test moves the lock itself.
    monkeypatch.setenv("MSOE_REGISTER_LOCK_TIME", "23:59")
    main._ensure_teacher_class_schema()
    main._ensure_attendance_register_schema()
    main._ensure_rbac_schema()
    security.rate_limiter.reset()
    try:
        from auth_gibbon import reset_replay_cache
        reset_replay_cache()
    except Exception:
        pass

    school = f"pytest_reg_{uuid.uuid4().hex[:10]}"
    students = {
        "g3a": _student(main, school, "REG-G3A", 3),
        "g3b": _student(main, school, "REG-G3B", 3),
        "g3c": _student(main, school, "REG-G3C", 3),
        "g4": _student(main, school, "REG-G4", 4),
    }
    seeded = {"school": school, "students": students}
    try:
        yield main, seeded
    finally:
        with main.get_pg_cursor() as (cur, _conn):
            cur.execute(
                "DELETE FROM attendance_logs WHERE school_id=%s", (school,))
            cur.execute(
                "DELETE FROM teacher_class_assignments WHERE school_id=%s",
                (school,))
            cur.execute(
                "DELETE FROM students WHERE school_id=%s", (school,))
            cur.execute(
                "DELETE FROM role_assignments WHERE school_id=%s", (school,))
            cur.execute(
                "DELETE FROM audit_log WHERE school_id=%s", (school,))


def _client(main) -> TestClient:
    return TestClient(main.app, raise_server_exceptions=False)


def _headers(seeded: dict, role: str, person: str) -> dict[str, str]:
    return session_headers(role, seeded["school"], person_id=person)


def _assign(client, seeded, person, class_ref, scope_kind="class"):
    headers = _headers(seeded, "principal", PEOPLE["principal"])
    response = client.post(
        "/api/v1/grading/teacher-assignments",
        json={"person_id": person, "class_ref": class_ref,
              "scope_kind": scope_kind},
        headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["assignment"]


def _get(client, headers, when: str):
    return client.get(f"/api/v1/grading/register?date={when}",
                      headers=headers)


def _post(client, headers, when: str, entries: list[dict]):
    return client.post("/api/v1/grading/register",
                       json={"date": when, "entries": entries},
                       headers=headers)


def _rows(main, school: str, when: str) -> dict[int, dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT student_id, status, source FROM attendance_logs "
            "WHERE school_id=%s AND attendance_date=%s "
            "ORDER BY student_id", (school, when))
        return {int(r[0]): {"status": r[1], "source": r[2]}
                for r in cur.fetchall()}


def _audits(main, school: str, action: str) -> list[tuple[str, dict]]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id=%s AND action=%s ORDER BY id",
            (school, action))
        return [(str(r[0]), dict(r[1] or {})) for r in cur.fetchall()]


def _seed_attendance(main, school, student_id, when, status, source):
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO attendance_logs "
            "(school_id, student_id, attendance_date, status, source) "
            "VALUES (%s,%s,%s,%s,%s)",
            (school, student_id, when, status, source))


@requires_db
def test_teacher_get_lists_only_assigned_grade_unmarked(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today().isoformat()

    response = _get(client, teacher, today)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "OK"
    assert body["date"] == today
    assert body["editable"] is True
    assert body["lock_at"] is not None
    assert body["classes"] == ["3"]
    listed = {row["student_id"]: row for row in body["students"]}
    assert set(listed) == {seeded["students"][key]
                           for key in ("g3a", "g3b", "g3c")}
    assert all(row["status"] is None and row["source"] is None
               for row in listed.values())
    assert all(row["grade_level"] == 3 for row in listed.values())
    assert body["marked_count"] == 0
    assert body["total_count"] == 3
    assert body["discrepancies"] == []


@requires_db
def test_post_marks_and_get_reflects_teacher_register_source(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today().isoformat()
    s = seeded["students"]

    posted = _post(client, teacher, today, [
        {"student_id": s["g3a"], "status": "present"},
        {"student_id": s["g3b"], "status": "absent"},
        {"student_id": s["g3c"], "status": "late", "note": "bus"},
    ])
    assert posted.status_code == 200, posted.text
    body = posted.json()
    assert body["status"] == "OK"
    assert body["date"] == today
    assert body["saved_count"] == 3
    assert body["skipped"] == []
    assert body["discrepancies"] == []

    rows = _rows(main, seeded["school"], today)
    assert rows == {
        s["g3a"]: {"status": "present", "source": "teacher_register"},
        s["g3b"]: {"status": "absent", "source": "teacher_register"},
        s["g3c"]: {"status": "late", "source": "teacher_register"},
    }

    listed = _get(client, teacher, today).json()
    by_id = {row["student_id"]: row for row in listed["students"]}
    assert by_id[s["g3a"]]["status"] == "present"
    assert by_id[s["g3a"]]["source"] == "teacher_register"
    assert by_id[s["g3b"]]["status"] == "absent"
    assert by_id[s["g3c"]]["status"] == "late"
    assert listed["marked_count"] == 3
    assert listed["total_count"] == 3

    audits = _audits(main, seeded["school"],
                     "POST /api/v1/grading/register")
    assert len(audits) == 1
    outcome, detail = audits[0]
    assert outcome == "teacher_register_saved"
    assert detail["saved_count"] == 3
    assert detail["discrepancy_count"] == 0
    assert detail["date"] == today


@requires_db
def test_post_idempotent_one_row_per_student(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today().isoformat()
    s = seeded["students"]
    entries = [
        {"student_id": s["g3a"], "status": "present"},
        {"student_id": s["g3b"], "status": "excused"},
    ]

    first = _post(client, teacher, today, entries)
    assert first.status_code == 200, first.text
    second = _post(client, teacher, today, entries)
    assert second.status_code == 200, second.text
    assert first.json()["saved_count"] == 2
    assert second.json()["saved_count"] == 2

    rows = _rows(main, seeded["school"], today)
    assert len(rows) == 2
    assert rows[s["g3a"]]["source"] == "teacher_register"
    assert rows[s["g3b"]]["status"] == "excused"


@requires_db
def test_out_of_scope_and_invalid_entries_skipped_not_saved(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today().isoformat()
    s = seeded["students"]

    posted = _post(client, teacher, today, [
        {"student_id": s["g3a"], "status": "present"},
        {"student_id": s["g4"], "status": "present"},
        {"student_id": 999999999, "status": "present"},
        {"student_id": s["g3b"], "status": "sleeping"},
    ])
    assert posted.status_code == 200, posted.text
    body = posted.json()
    assert body["saved_count"] == 1
    skipped = {row["student_id"]: row["reason"] for row in body["skipped"]}
    assert skipped[s["g4"]] == "out_of_scope"
    assert skipped[999999999] == "out_of_scope"
    assert skipped[s["g3b"]] == "invalid_status"

    rows = _rows(main, seeded["school"], today)
    assert set(rows) == {s["g3a"]}


@requires_db
def test_no_assignment_teacher_empty_roster_and_saves_nothing(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher_none = _headers(seeded, "teacher", PEOPLE["teacher_none"])
    today = _gst_today().isoformat()

    body = _get(client, teacher_none, today).json()
    assert body["status"] == "OK"
    assert body["students"] == []
    assert body["classes"] == []
    assert body["marked_count"] == 0
    assert body["total_count"] == 0

    posted = _post(client, teacher_none, today, [
        {"student_id": seeded["students"]["g3a"], "status": "present"},
    ])
    assert posted.status_code == 200, posted.text
    assert posted.json()["saved_count"] == 0
    assert posted.json()["skipped"][0]["reason"] == "out_of_scope"
    assert _rows(main, seeded["school"], today) == {}


@requires_db
def test_sis_discrepancy_surfaced_and_recorded_on_conflicting_save(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today().isoformat()
    s = seeded["students"]
    school = seeded["school"]
    _seed_attendance(main, school, s["g3a"], today, "absent", "sis")
    _seed_attendance(main, school, s["g3b"], today, "present", "sis")

    listed = _get(client, teacher, today).json()
    by_id = {row["student_id"]: row for row in listed["students"]}
    assert by_id[s["g3a"]]["status"] == "absent"
    assert by_id[s["g3a"]]["source"] == "sis"
    assert listed["marked_count"] == 2
    get_disc = {d["student_id"]: d for d in listed["discrepancies"]}
    assert get_disc[s["g3a"]]["system_status"] == "absent"
    assert get_disc[s["g3a"]]["teacher_status"] is None

    posted = _post(client, teacher, today, [
        {"student_id": s["g3a"], "status": "present"},
        {"student_id": s["g3b"], "status": "present"},
    ])
    assert posted.status_code == 200, posted.text
    body = posted.json()
    assert body["saved_count"] == 2
    assert body["discrepancies"] == [{
        "student_id": s["g3a"],
        "teacher_status": "present",
        "system_status": "absent",
    }]

    rows = _rows(main, school, today)
    assert rows[s["g3a"]] == {"status": "present",
                              "source": "teacher_register"}
    assert len(rows) == 2

    audits = _audits(main, school, "POST /api/v1/grading/register")
    assert audits[-1][1]["discrepancy_count"] == 1
    assert audits[-1][1]["discrepancy_student_ids"] == [s["g3a"]]


@requires_db
def test_locked_past_date_and_lock_time_refuse_whole_submission(registerdb, monkeypatch):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    today = _gst_today()
    yesterday = (today - timedelta(days=1)).isoformat()
    s = seeded["students"]
    school = seeded["school"]

    # A past date is past its own lock instant: read-only, POST refused.
    listed = _get(client, teacher, yesterday).json()
    assert listed["editable"] is False
    assert listed["lock_at"] is not None
    refused = _post(client, teacher, yesterday, [
        {"student_id": s["g3a"], "status": "present"},
    ])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "REGISTER_LOCKED"
    assert "front office" in refused.json()["detail"]["detail"].lower()
    assert _rows(main, school, yesterday) == {}

    # Moving the office lock to 00:00 locks today too (school-set time).
    monkeypatch.setenv("MSOE_REGISTER_LOCK_TIME", "00:00")
    listed_today = _get(client, teacher, today.isoformat()).json()
    assert listed_today["editable"] is False
    refused_today = _post(client, teacher, today.isoformat(), [
        {"student_id": s["g3a"], "status": "present"},
    ])
    assert refused_today.status_code == 409, refused_today.text
    assert refused_today.json()["detail"]["code"] == "REGISTER_LOCKED"
    assert _rows(main, school, today.isoformat()) == {}

    audits = _audits(main, school, "POST /api/v1/grading/register")
    assert audits and all(outcome == "register_locked"
                          for outcome, _ in audits)


@requires_db
def test_future_date_post_refused_get_not_editable(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    tomorrow = (_gst_today() + timedelta(days=1)).isoformat()

    listed = _get(client, teacher, tomorrow)
    assert listed.status_code == 200, listed.text
    assert listed.json()["editable"] is False

    refused = _post(client, teacher, tomorrow, [
        {"student_id": seeded["students"]["g3a"], "status": "present"},
    ])
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"]["code"] == "REGISTER_DATE_IN_FUTURE"
    assert _rows(main, seeded["school"], tomorrow) == {}


@requires_db
def test_principal_and_front_office_any_grade_dept_head_department(registerdb):
    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["dept"], "3,4", "department")
    today = _gst_today().isoformat()
    s = seeded["students"]

    principal = _headers(seeded, "principal", PEOPLE["principal"])
    body = _get(client, principal, today).json()
    assert {row["student_id"] for row in body["students"]} == set(s.values())
    assert body["classes"] == ["3", "4"]
    posted = _post(client, principal, today, [
        {"student_id": s["g4"], "status": "present"},
    ])
    assert posted.json()["saved_count"] == 1

    front_office = _headers(seeded, "front_office", PEOPLE["front_office"])
    fo_body = _get(client, front_office, today).json()
    assert {row["student_id"] for row in fo_body["students"]} == set(s.values())

    dept = _headers(seeded, "dept_head", PEOPLE["dept"])
    dept_body = _get(client, dept, today).json()
    assert {row["student_id"] for row in dept_body["students"]} == set(s.values())
    assert dept_body["classes"] == ["3", "4"]


@requires_db
def test_route_gate_teacher_propose_rank_passes_nurse_denied(registerdb):
    # The attendance rule requires attendance:read; the rank ladder lets
    # an attendance:propose holder (teacher/dept_head) satisfy it.
    assert auth_gibbon.scope_satisfies(
        ["attendance:propose"], "attendance:read") is True

    main, seeded = registerdb
    client = _client(main)
    _assign(client, seeded, PEOPLE["teacher3"], "3")
    today = _gst_today().isoformat()

    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    assert _get(client, teacher, today).status_code == 200

    nurse = _headers(seeded, "nurse", PEOPLE["nurse"])
    assert _get(client, nurse, today).status_code == 403
    denied_post = _post(client, nurse, today, [
        {"student_id": seeded["students"]["g3a"], "status": "present"},
    ])
    assert denied_post.status_code == 403
    assert _rows(main, seeded["school"], today) == {}
