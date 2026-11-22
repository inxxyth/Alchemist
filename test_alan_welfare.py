"""ALAN-1 Day 5 — M3 cross-silo welfare convergence.

The invariants under test:

* the three thresholds are ANDed, and each one alone is not a case;
* a seeded convergence case cites the pack's Safeguarding clause and cancels
  the punitive attendance ladder;
* an uncited case suppresses nothing — no clause, no cancellation;
* the parent draft contains no diagnosis, no complaint and no third-party
  name, and no student name;
* staging cannot bypass the suppression, not even with ``force=True``, and it
  creates no approval row;
* the scan is deterministic, tenant-scoped and model-free.

Every student, guardian and clinic row here is synthetic.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest

import attendance_comms
import policy_pack
from alan import welfare
from alan.ddl import ALAN_DDL, PG_CONFIG

REPO_PACK = policy_pack.default_pack_dir()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_welfare_{uuid.uuid4().hex[:10]}"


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


def _student(school_id: str, grade: int = 9) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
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
                 "Synthetic", "Pupil", "F", date(2011, 1, 1), grade, "MoE",
                 "Synthetic Test School", "Dubai", "UAE",
                 "Synthetic Guardian", "guardian@example.test",
                 "+971 50 000 0000", "up_to_date", date(2021, 9, 1)),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _clinic_visit(school_id: str, student_id: int, days_ago: int,
                  complaint: str = "headache") -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO clinic_episodes
                    (school_id, student_id, opened_by, presenting_complaint,
                     opened_at, closed_at, status)
                VALUES (%s,%s,'nurse',%s,
                        NOW() - (%s || ' days')::interval, NOW(), 'CLOSED')
                """,
                (school_id, student_id, complaint, str(days_ago)),
            )
        conn.commit()
    finally:
        conn.close()


def _absence(school_id: str, student_id: int, day: date) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO attendance_logs "
                "(student_id, school_id, attendance_date, status) "
                "VALUES (%s,%s,%s,'absent')",
                (student_id, school_id, day),
            )
        conn.commit()
    finally:
        conn.close()


def _grade_submission(school_id: str, student_id: int, raw: float,
                      historical: float) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grade_submissions
                    (school_id, student_id, course_code, assessment_ref,
                     raw_score, max_score, historical_mean, created_at)
                VALUES (%s,%s,'MATH-9','Term 1 quiz',%s,100,%s,NOW())
                """,
                (school_id, student_id, raw, historical),
            )
        conn.commit()
    finally:
        conn.close()


def _last_friday(today: date) -> date:
    # Friday is weekday 4. Monday must resolve to the Friday three days back;
    # the old ``+ 1`` overshot to Thursday on every day except Friday.
    return today - timedelta(days=(today.weekday() - 4) % 7)


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in (
                "attendance_outreach", "approval_actions", "grade_submissions",
                "clinic_episodes", "sen_profiles", "attendance_logs",
                "school_calendar", "agent_steps", "agent_runs", "students",
            ):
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


def _seed_convergence(school_id: str, grade: int = 9) -> int:
    """The seeded case: 2 clinic visits + Friday absence + a 22-point drop."""
    student_id = _student(school_id, grade)
    _clinic_visit(school_id, student_id, 3)
    _clinic_visit(school_id, student_id, 9)
    today = date.today()
    friday = _last_friday(today)
    # On a Sunday, ``today - 2`` *is* the Friday, so a naive seed inserts the
    # same (student, date) twice and trips attendance_logs_student_date_uidx.
    # The seed needs two distinct absences, so step back again (to the
    # Wednesday) rather than colliding.
    recent = today - timedelta(days=2)
    if recent == friday:
        recent = friday - timedelta(days=2)
    _absence(school_id, student_id, friday)
    _absence(school_id, student_id, recent)
    _grade_submission(school_id, student_id, raw=60, historical=82)
    return student_id


# ---------------------------------------------------------------------------
# The scan
# ---------------------------------------------------------------------------

def test_a_seeded_case_converges_and_cites_the_safeguarding_clause(school) -> None:
    student_id = _seed_convergence(school)
    scan = welfare.scan_welfare_cases(school)

    assert scan["status"] == "OK"
    assert scan["count"] == 1
    assert scan["suppressed_count"] == 1
    case = scan["cases"][0]
    assert case["student_id"] == student_id
    assert case["status"] == "OK"
    assert case["truancy_suppressed"] is True
    assert case["recommended_action"] == "SAFEGUARDING_INTERVENTION"
    assert case["grade_level"] == 9

    signals = case["signals"]
    assert signals["clinic_visits"] == 2
    assert signals["absent_days"] == 2
    assert signals["friday_or_holiday"] is True
    assert signals["grade_delta_pct"] <= -15.0

    policy = case["policy"]
    assert policy["clause_id"]
    assert policy["clause_number"]
    assert policy["policy_title"]
    assert policy["policy_pack_version"].startswith("sha256:")
    assert policy["risk_type"] == welfare.RISK_TYPE

    # The evidence travels with the case.
    kinds = {pill["kind"] for pill in case["evidence"]}
    assert kinds == {"welfare_signal", "policy"}
    assert any(pill.get("clause_id") for pill in case["evidence"])

    # The parent draft: non-punitive, no diagnosis, no name, no complaint.
    draft = case["family_draft"]
    body = f"{draft['subject']} {draft['body']}"
    lowered = body.lower()
    assert draft["tone"] == "non_punitive"
    # The only mention of a warning is the explicit negation of one.
    assert "not writing to issue a warning" in lowered
    assert "diagnosis" not in lowered
    assert "headache" not in lowered
    assert "clinic" not in lowered
    assert "nurse" not in lowered
    assert case["student_name"] not in body
    assert "Synthetic Guardian" not in body


def test_each_threshold_alone_is_not_a_case(school) -> None:
    # Two visits, no absence, no grade drop.
    first = _student(school)
    _clinic_visit(school, first, 2)
    _clinic_visit(school, first, 5)

    # One visit, absence and a drop: below the visit threshold.
    second = _student(school)
    _clinic_visit(school, second, 2)
    _absence(school, second, _last_friday(date.today()))
    _grade_submission(school, second, raw=50, historical=80)

    # Two visits and an absence, but no grade drop.
    third = _student(school)
    _clinic_visit(school, third, 2)
    _clinic_visit(school, third, 6)
    _absence(school, third, _last_friday(date.today()))
    _grade_submission(school, third, raw=79, historical=80)

    scan = welfare.scan_welfare_cases(school)
    assert scan["cases"] == []
    assert scan["count"] == 0
    assert scan["suppressed_count"] == 0


def test_a_case_without_a_clause_suppresses_nothing(school, monkeypatch) -> None:
    _seed_convergence(school)
    monkeypatch.setattr(policy_pack, "clause_for_risk", lambda *a, **k: None)

    scan = welfare.scan_welfare_cases(school)
    assert scan["count"] == 1
    case = scan["cases"][0]
    assert case["status"] == "NO_EVIDENCE"
    assert case["truancy_suppressed"] is False
    assert case["policy"] is None
    assert case["family_draft"] is None
    assert scan["suppressed_count"] == 0
    assert welfare.suppressed_student_ids(school) == {}


def _stable(case: dict) -> dict:
    """The facts that must not change between two identical scans.

    ``as_of`` and the last clinic timestamp are clock readings, not facts.
    """
    signals = {k: v for k, v in case["signals"].items()
               if k != "clinic_last_visit"}
    return {
        "case_ref": case["case_ref"],
        "student_id": case["student_id"],
        "status": case["status"],
        "signals": signals,
        "policy": case["policy"],
        "truancy_suppressed": case["truancy_suppressed"],
        "recommended_action": case["recommended_action"],
        "family_draft": case["family_draft"],
    }


def test_the_scan_is_deterministic_and_tenant_scoped(school) -> None:
    _seed_convergence(school)
    first = welfare.scan_welfare_cases(school)
    second = welfare.scan_welfare_cases(school)
    assert [_stable(case) for case in first["cases"]] == \
           [_stable(case) for case in second["cases"]]

    other = _new_school()
    policy_pack.register_school_pack(other, REPO_PACK)
    try:
        assert welfare.scan_welfare_cases(other)["cases"] == []
    finally:
        policy_pack.clear_school_pack_registry()
        _cleanup(other)


# ---------------------------------------------------------------------------
# The punitive ladder
# ---------------------------------------------------------------------------

def _scan(school: str):
    today = date.today()
    return attendance_comms.scan_attendance_issues(
        school, since=today - timedelta(days=14), until=today,
        channel="email",
    )


def test_the_converging_case_cancels_the_truancy_issue(school) -> None:
    student_id = _seed_convergence(school)
    scan = _scan(school)

    issue = next(item for item in scan["issues"]
                 if int(item["student_id"]) == student_id)
    assert issue["outreach_status"] == "SUPPRESSED_WELFARE"
    assert issue["reason_code"] == "WELFARE_CONVERGENCE"
    assert issue["welfare_case_ref"].startswith(f"wf-{student_id}-")
    # The evidence still describes the absence; the status is what changed.
    assert issue["effective_days"] >= 2

    # The scanner's own counts stay honest.
    assert scan["counts_by_status"].get("SUPPRESSED_WELFARE") == 1


def test_a_case_without_a_clause_leaves_the_notice_eligible(school, monkeypatch) -> None:
    student_id = _seed_convergence(school)
    monkeypatch.setattr(policy_pack, "clause_for_risk", lambda *a, **k: None)

    scan = _scan(school)
    issue = next(item for item in scan["issues"]
                 if int(item["student_id"]) == student_id)
    assert issue["outreach_status"] == "ELIGIBLE"
    assert "welfare_case_ref" not in issue


class _FakeApprovalStore:
    """Staging must not need a real approval row to prove it refuses one."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def stage(self, action, category, reason, payload):
        self.calls.append({"action": action, "category": category,
                           "reason": reason, "payload": payload})
        return "ACT-WELFARE-01"


def test_staging_cannot_bypass_the_suppression_even_with_force(
    school, monkeypatch,
) -> None:
    student_id = _seed_convergence(school)
    approvals_before = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)

    monkeypatch.setattr(attendance_comms, "ensure_attendance_schema",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        attendance_comms.messaging, "channel_status",
        lambda channel: {"configured": True, "detail": "test", "channel": channel},
    )
    monkeypatch.setattr(attendance_comms, "_outreach_enabled", lambda: True)
    monkeypatch.setattr(attendance_comms.audit_log, "record",
                        lambda *a, **k: True)
    monkeypatch.setattr(
        attendance_comms.curfew_guard, "evaluate_curfew_window",
        lambda *a, **k: {"allowed_now": True, "release_at_utc": None,
                         "reason": "OPEN_WINDOW_OR_URGENT"},
    )

    store = _FakeApprovalStore()
    outcome = attendance_comms.stage_attendance_outreach(
        school, approval_store=store, actor="pytest", channel="email",
        force=True,
    )
    assert outcome["counts"]["staged"] == 0
    assert outcome["counts"]["suppressed"] == 1
    suppressed = [item for item in outcome["items"]
                  if item["status"] == "SUPPRESSED"]
    assert len(suppressed) == 1
    assert suppressed[0]["student_id"] == student_id
    assert suppressed[0]["reason_code"] == "WELFARE_CONVERGENCE"
    assert store.calls == []

    # No approval row was created for a welfare case.
    approvals_after = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)
    assert approvals_after == approvals_before


def test_a_non_converging_student_still_gets_the_normal_path(school) -> None:
    """The suppression is per student: an ordinary absence is unaffected."""
    ordinary = _student(school)
    friday = _last_friday(date.today())
    recent = date.today() - timedelta(days=2)
    if recent == friday:  # Sunday: two distinct absences, same reason as above
        recent = friday - timedelta(days=2)
    _absence(school, ordinary, friday)
    _absence(school, ordinary, recent)

    scan = _scan(school)
    issue = next(item for item in scan["issues"]
                 if int(item["student_id"]) == ordinary)
    assert issue["outreach_status"] == "ELIGIBLE"
