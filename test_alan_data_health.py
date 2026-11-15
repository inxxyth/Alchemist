"""ALAN-1 Day 5 — M5 bad-data-day circuit breaker.

The invariants under test:

* register completeness is per grade: a 0/28 Grade 9 register blocks Grade 9
  and leaves Grade 10 processing;
* a missing SIS timestamp is ``UNKNOWN`` and blocks nothing; a stale one blocks
  the whole batch with a named code;
* the breaker is opt-in (``data_health=True`` or the env flag) so the existing
  staging path is unchanged by default;
* staging refuses the affected grade before the ``force`` bypass and creates no
  approval row for it;
* the assessment is read-only and tenant-scoped.

Every student row here is synthetic.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")
os.environ.setdefault("MSOE_DATA_HEALTH_BREAKER", "off")

import psycopg2
import pytest

import attendance_comms
import policy_pack
from alan import data_health
from alan.ddl import ALAN_DDL, PG_CONFIG

REPO_PACK = policy_pack.default_pack_dir()


def _new_school() -> str:
    return f"pytest_health_{uuid.uuid4().hex[:10]}"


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


def _scalar(sql: str, params: tuple = ()):
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def _students(school_id: str, grade: int, count: int) -> list[int]:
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
                     "Synthetic", f"Pupil{index}", "F", date(2011, 1, 1),
                     grade, "MoE", "Synthetic Test School", "Dubai", "UAE",
                     "Synthetic Guardian", "guardian@example.test",
                     "+971 50 000 0000", "up_to_date", "2021-09-01"),
                )
                ids.append(int(cur.fetchone()[0]))
        conn.commit()
        return ids
    finally:
        conn.close()


def _mark(school_id: str, student_id: int, day: date, status: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO attendance_logs "
                "(student_id, school_id, attendance_date, status) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT (student_id, attendance_date) "
                "DO UPDATE SET status = EXCLUDED.status",
                (student_id, school_id, day, status),
            )
        conn.commit()
    finally:
        conn.close()


def _last_friday(today: date) -> date:
    return today - timedelta(days=((today.weekday() - 4) % 7) + 1)


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ("attendance_outreach", "approval_actions",
                          "attendance_logs", "students"):
                cur.execute(f"DELETE FROM {table} WHERE school_id = %s",
                            (school_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def school():
    sid = _new_school()
    _apply_schema()
    policy_pack.register_school_pack(sid, REPO_PACK)
    try:
        yield sid
    finally:
        _cleanup(sid)
        policy_pack.clear_school_pack_registry()


class _FakeState:
    def __init__(self, value=None):
        self.value = value

    def get(self, connector, school_id, key):
        return self.value


def _seed_registers(school_id: str) -> tuple[list[int], list[int]]:
    """Grade 9: 28 active, 0 present.  Grade 10: 10 active, 10 present."""
    today = date.today()
    grade9 = _students(school_id, 9, 28)
    grade10 = _students(school_id, 10, 10)
    for student_id in grade10:
        _mark(school_id, student_id, today, "present")
    # Two absences in the window so both grades have an issue to stage.
    for student_id in (grade9[0], grade10[0]):
        _mark(school_id, student_id, _last_friday(today), "absent")
        _mark(school_id, student_id, today - timedelta(days=2), "absent")
    return grade9, grade10


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------

def test_a_zero_of_twenty_eight_register_blocks_only_that_grade(school) -> None:
    _seed_registers(school)
    health = data_health.assess(school, grade_levels=[9, 10])

    assert health["status"] == "BLOCKED"
    assert health["register_pct"] == 80.0
    sections = {section["grade_level"]: section for section in health["sections"]}
    assert sections[9]["active"] == 28
    assert sections[9]["present"] == 0
    assert sections[9]["completeness_pct"] == 0.0
    assert sections[9]["status"] == "INCOMPLETE"
    assert sections[9]["reason_code"] == data_health.REGISTER_INCOMPLETE
    assert sections[10]["completeness_pct"] == 100.0
    assert sections[10]["status"] == "OK"

    blockers = health["blockers"]
    assert len(blockers) == 1
    assert blockers[0]["scope"] == "grade"
    assert blockers[0]["grade_level"] == 9
    assert blockers[0]["reason_code"] == data_health.REGISTER_INCOMPLETE
    assert "0/28" in blockers[0]["detail"]

    assert data_health.blocked_grades(school, [9, 10]) == {
        9: data_health.REGISTER_INCOMPLETE,
    }
    assert data_health.blocked_grades(school, [10]) == {}


def test_a_complete_register_passes(school) -> None:
    _seed_registers(school)
    health = data_health.assess(school, grade_levels=[10])
    assert health["status"] == "OK"
    assert health["blockers"] == []


def test_an_empty_grade_is_named_and_does_not_block(school) -> None:
    _students(school, 11, 0)
    health = data_health.assess(school, grade_levels=[11])
    # No students in Grade 11 means no rows for that grade at all.
    assert health["status"] == "OK"
    assert health["blockers"] == []


def test_a_missing_sync_timestamp_blocks_nothing_and_a_stale_one_blocks(
    school, monkeypatch,
) -> None:
    _seed_registers(school)

    monkeypatch.setattr("connectors.state.default_store",
                        lambda: _FakeState(None))
    unknown = data_health.assess(school, grade_levels=[9, 10])
    assert unknown["sis"]["status"] == "UNKNOWN"
    assert [b["reason_code"] for b in unknown["blockers"]] == [
        data_health.REGISTER_INCOMPLETE]

    stale_stamp = (datetime.now(timezone.utc)
                   - timedelta(hours=5)).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr("connectors.state.default_store",
                        lambda: _FakeState(stale_stamp))
    stale = data_health.assess(school, grade_levels=[9, 10])
    assert stale["sis"]["status"] == "STALE"
    assert stale["sis"]["age_hours"] > 4
    codes = {b["reason_code"] for b in stale["blockers"]}
    assert data_health.SIS_SYNC_STALE in codes
    blocked = data_health.blocked_grades(school, [9, 10])
    assert blocked[9] == data_health.REGISTER_INCOMPLETE
    assert blocked[10] == data_health.SIS_SYNC_STALE

    fresh_stamp = (datetime.now(timezone.utc)
                   - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr("connectors.state.default_store",
                        lambda: _FakeState(fresh_stamp))
    fresh = data_health.assess(school, grade_levels=[10])
    assert fresh["sis"]["status"] == "OK"


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------

class _FakeApprovalStore:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def stage(self, action, category, reason, payload):
        self.calls.append({"action": action, "payload": payload})
        return f"ACT-HEALTH-{len(self.calls):02d}"


def _patch_stage(monkeypatch) -> None:
    monkeypatch.setattr(attendance_comms, "ensure_attendance_schema",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        attendance_comms.messaging, "channel_status",
        lambda channel: {"configured": True, "detail": "test",
                         "channel": channel},
    )
    monkeypatch.setattr(attendance_comms, "_outreach_enabled", lambda: True)
    monkeypatch.setattr(attendance_comms.audit_log, "record",
                        lambda *a, **k: True)
    monkeypatch.setattr(
        attendance_comms.curfew_guard, "evaluate_curfew_window",
        lambda *a, **k: {"allowed_now": True, "release_at_utc": None,
                         "reason": "OPEN_WINDOW_OR_URGENT"},
    )
    # The SIS is fresh in the staging tests; register health is the variable.
    fresh = (datetime.now(timezone.utc)
             - timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr("connectors.state.default_store",
                        lambda: _FakeState(fresh))


def test_staging_refuses_the_blocked_grade_and_processes_the_other(
    school, monkeypatch,
) -> None:
    _seed_registers(school)
    _patch_stage(monkeypatch)
    approvals_before = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)

    store = _FakeApprovalStore()
    outcome = attendance_comms.stage_attendance_outreach(
        school, approval_store=store, actor="pytest", channel="email",
        force=True, data_health=True,
    )

    refused = [item for item in outcome["items"]
               if item["status"] == "REFUSED"]
    staged = [item for item in outcome["items"] if item["status"] == "STAGED"]
    assert len(refused) == 1
    assert refused[0]["reason_code"] == data_health.REGISTER_INCOMPLETE
    assert len(staged) == 1
    # Only Grade 10 reached the approval store.
    assert len(store.calls) == 1
    assert outcome["counts"]["staged"] == 1
    assert outcome["counts"]["refused"] >= 1
    assert int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0) == approvals_before


def test_the_breaker_is_opt_in(school, monkeypatch) -> None:
    _seed_registers(school)
    _patch_stage(monkeypatch)

    store = _FakeApprovalStore()
    outcome = attendance_comms.stage_attendance_outreach(
        school, approval_store=store, actor="pytest", channel="email",
        force=True,
    )
    assert outcome["counts"]["refused"] == 0
    statuses = {item["status"] for item in outcome["items"]}
    assert "REFUSED" not in statuses
    assert outcome["counts"]["staged"] == 2


def test_the_breaker_is_read_only_and_tenant_scoped(school) -> None:
    _seed_registers(school)
    before = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)
    data_health.assess(school, grade_levels=[9, 10])
    after = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)
    assert after == before

    assert data_health.assess("pytest_no_such_school",
                             grade_levels=[9])["blockers"] == []
