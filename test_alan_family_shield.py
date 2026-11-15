"""ALAN-1 Day 6 — M10 family anti-fatigue shield.

The invariants under test:

* 18 raw alerts across siblings become 1 digest, with the reduction reported;
* a third-party student name in an alert body is redacted, while the siblings
  stay named;
* a routine digest rendered inside the curfew is held until 07:00 GST;
* the preview stages nothing and sends nothing: zero approval rows, and the
  source notifications stay undispatched;
* the attendance outreach summary carries counts only — no student name, no
  contact, no issue rows;
* both reads are tenant-scoped and model-free.

Every student, guardian and notification here is synthetic.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest

import attendance_comms
import attendance_policy
import family_inbox
from alan import attendance_outreach, family_shield
from alan.ddl import ALAN_DDL, PG_CONFIG

FAMILY = "FAM-SYNTH-18"


def _new_school() -> str:
    return f"pytest_family_{uuid.uuid4().hex[:10]}"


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
    family_inbox.ensure_family_schema()
    attendance_comms.ensure_attendance_schema()


def _scalar(sql: str, params: tuple = ()):
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def _student(school_id: str, first: str, last: str, *,
             family_id: str | None = None, language: str = "en") -> int:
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
                    enrollment_date, family_id, preferred_language
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING student_id
                """,
                (school_id, f"SYN-{uuid.uuid4().hex[:8]}", first, last, "F",
                 date(2011, 1, 1), 7, "MoE", "Synthetic Test School", "Dubai",
                 "UAE", "Synthetic Guardian", "guardian@example.test",
                 "+971 50 000 0000", "up_to_date", "2021-09-01", family_id,
                 language),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _notify(school_id: str, family_id: str, index: int,
            *, body: str | None = None, priority: str = "ROUTINE_DIGEST",
            source: str = "sis") -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO family_notifications
                    (school_id, family_id, dedup_hash, title, body, source_app,
                     priority, dispatched)
                VALUES (%s,%s,%s,%s,%s,%s,%s,FALSE)
                """,
                (school_id, family_id, uuid.uuid4().hex,
                 f"Synthetic alert {index}",
                 body if body is not None else f"Synthetic body {index}",
                 source, priority),
            )
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ("family_notifications", "attendance_outreach",
                          "approval_actions", "attendance_logs", "students"):
                cur.execute(f"DELETE FROM {table} WHERE school_id = %s",
                            (school_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def school():
    sid = _new_school()
    _apply_schema()
    try:
        yield sid
    finally:
        _cleanup(sid)


def _seed_family(school_id: str, alerts: int = 18) -> list[int]:
    """Three siblings, one unrelated student, and ``alerts`` raw alerts."""
    siblings = [
        _student(school_id, "Synthetica", name, family_id=FAMILY)
        for name in ("One", "Two", "Three")
    ]
    _student(school_id, "Intruder", "Pupil")  # not part of the family
    for index in range(alerts):
        body = f"Synthetic body {index}"
        if index == 7:
            body = "Spoke with Intruder Pupil in the corridor."
        _notify(school_id, FAMILY, index, body=body,
                priority="ATTENDANCE_ALERT" if index % 3 == 0 else "ROUTINE_DIGEST",
                source=("sis", "alef", "seesaw")[index % 3])
    return siblings


# ---------------------------------------------------------------------------
# The shield
# ---------------------------------------------------------------------------

def test_eighteen_raw_alerts_become_one_digest(school) -> None:
    _seed_family(school, alerts=18)
    result = family_shield.preview_digests(school)

    assert result["status"] == "OK"
    assert result["alan_can_write"] is False
    counts = result["counts"]
    assert counts["families"] == 1
    assert counts["raw_alerts"] == 18
    assert counts["digests"] == 1
    assert 0.9 < counts["reduction_ratio"] < 1.0

    family = result["families"][0]
    assert family["family_id"] == FAMILY
    assert family["raw_count"] == 18
    assert family["digest_count"] == 1
    assert family["sibling_count"] == 3
    assert len(family["notification_ids"]) == 18
    assert family["as_of"]
    assert family["evidence"][0]["row_count"] == 18
    assert family["evidence"][0]["source"] == "family_notifications"


def test_a_third_party_name_is_redacted_and_siblings_stay_named(school) -> None:
    _seed_family(school, alerts=18)
    result = family_shield.preview_digests(school)
    family = result["families"][0]

    assert "[REDACTED_STUDENT_NAME]" in family["body"]
    assert "Intruder Pupil" not in family["body"]
    assert family["redaction_count"] >= 1
    assert "student_name" in family["redacted_types"]
    # The family's own children are not redacted.
    assert "Synthetica One" in family["body"]


def test_a_routine_digest_is_held_until_seven_gst(school) -> None:
    _seed_family(school, alerts=3)
    # 21:00 GST is 17:00 UTC: inside the 20:00-07:00 curfew.
    evening = datetime(2026, 11, 15, 17, 0, tzinfo=timezone.utc)
    result = family_shield.preview_digests(school, now_utc=evening)
    family = result["families"][0]

    assert family["allowed_now"] is False
    assert "CURFEW" in str(family["curfew_reason"]).upper()
    release = datetime.fromisoformat(
        str(family["release_at_utc"]).replace("Z", "+00:00"))
    # 07:00 GST == 03:00 UTC.
    assert (release.hour, release.minute) == (3, 0)
    assert result["counts"]["held_by_curfew"] == 1

    # Daytime is not held.
    midday = datetime(2026, 11, 15, 8, 0, tzinfo=timezone.utc)
    day = family_shield.preview_digests(school, now_utc=midday)
    assert day["families"][0]["allowed_now"] is True
    assert day["families"][0]["release_at_utc"] is None


def test_an_urgent_alert_bypasses_the_curfew_and_says_so(school) -> None:
    siblings = _seed_family(school, alerts=1)
    _notify(school, FAMILY, 99, priority="URGENT_COMPLIANCE",
            body="Safeguarding follow-up required.")
    evening = datetime(2026, 11, 15, 17, 0, tzinfo=timezone.utc)
    result = family_shield.preview_digests(school, now_utc=evening)
    family = result["families"][0]
    assert family["priority"] == "URGENT_COMPLIANCE"
    assert family["allowed_now"] is True
    assert siblings  # the family is real


def test_two_families_keep_two_digests(school) -> None:
    _seed_family(school, alerts=18)
    other_family = "FAM-SYNTH-OTHER"
    _student(school, "Seconda", "Pupil", family_id=other_family)
    for index in range(4):
        _notify(school, other_family, index)

    result = family_shield.preview_digests(school)
    assert result["counts"]["families"] == 2
    assert result["counts"]["raw_alerts"] == 22
    assert result["counts"]["digests"] == 2
    assert {item["family_id"] for item in result["families"]} == {
        FAMILY, other_family}


def test_the_preview_stages_nothing_and_sends_nothing(school) -> None:
    _seed_family(school, alerts=18)
    approvals_before = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)
    family_shield.preview_digests(school)
    approvals_after = int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
        (school,)) or 0)
    assert approvals_after == approvals_before
    assert int(_scalar(
        "SELECT COUNT(*) FROM family_notifications "
        "WHERE school_id = %s AND dispatched = TRUE", (school,)) or 0) == 0


def test_the_preview_is_tenant_scoped(school) -> None:
    _seed_family(school, alerts=18)
    other = _new_school()
    try:
        assert family_shield.preview_digests(other)["families"] == []
        assert family_shield.preview_digests(other)["counts"]["raw_alerts"] == 0
    finally:
        _cleanup(other)


# ---------------------------------------------------------------------------
# Attendance outreach summary
# ---------------------------------------------------------------------------

def test_the_attendance_summary_carries_counts_only(school) -> None:
    siblings = _seed_family(school, alerts=1)
    today = date.today()
    friday = today - timedelta(days=((today.weekday() - 4) % 7) + 1)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for day in (friday, today - timedelta(days=2)):
                cur.execute(
                    "INSERT INTO attendance_logs "
                    "(student_id, school_id, attendance_date, status) "
                    "VALUES (%s,%s,%s,'absent') "
                    "ON CONFLICT (student_id, attendance_date) DO NOTHING",
                    (siblings[0], school, day),
                )
        conn.commit()
    finally:
        conn.close()

    payload = attendance_outreach.summary(school)
    serialized = json.dumps(payload)
    assert payload["status"] == "OK"
    assert payload["count"] >= 1
    assert payload["staging_requires_human"] is True
    assert payload["alan_can_write"] is False
    assert "issues" not in payload
    for forbidden in ("Synthetica", "guardian@example.test", "+971 50 000 0000"):
        assert forbidden not in serialized
    known_stages = set(attendance_policy.STAGE_ORDER) | {
        attendance_policy.STAGE_SEN_SUPPORT_REVIEW,
        attendance_comms.STAGE_LATE_PATTERN,
        attendance_policy.STAGE_NONE,
    }
    assert set(payload["counts_by_stage"]) <= known_stages
