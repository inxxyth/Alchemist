"""ALAN-1 Day 4 — the morning brief and the proactive worker.

Everything here runs against the real PostgreSQL path through ``main.app``.
Every student, parent and clinical row is synthetic; no real school record,
contact or identifier is used.

The invariants under test:

* every number in the brief is a row count from one named table, and changing
  one row moves exactly that number;
* a source with no rows is omitted from the lines (never rendered as a zero)
  and a missing or broken source is named, not faked;
* the brief is deterministic and model-free, so it is identical with
  ``MSOE_LLM_EXTERNAL=off``;
* the worker is idempotent per Dubai day, creates one run row and one message,
  and creates no approval or outbox row;
* the schedule seeds once, every run is audited, and the API endpoints are
  tenant-scoped and require the ``chat`` permission;
* the worker cannot import a write path.
"""

from __future__ import annotations

import ast
import os
import uuid
from pathlib import Path
from typing import Any

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import main
import policy_pack
from agent import trace
from alan import brief, worker
from alan.ddl import ALAN_DDL, PG_CONFIG

API_KEY = "alan-brief-test-key"
OTHER_KEY = "alan-brief-other-key"
REPO_ROOT = Path(__file__).resolve().parent

#: The seven v1 sources, in the order the brief declares them.
EXPECTED_SOURCES = {
    "risk_sen_iep_overdue": "sen_profiles",
    "risk_sen_pass_unsynced": "sen_profiles",
    "approvals_pending": "approval_actions",
    "clinic_followups_overdue": "clinic_episodes",
    "grading_awaiting_moderation": "grading_submissions",
    "attendance_escalations_staged": "attendance_outreach",
    "family_items_undelivered": "family_notifications",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_alan_brief_{uuid.uuid4().hex[:10]}"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=3)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
            cur.execute(ALAN_DDL)  # idempotent: applied twice on purpose
        conn.commit()
    finally:
        conn.close()


def _scalar(sql: str, params: tuple = ()) -> Any:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def _count(table: str, school_id: str) -> int:
    return int(_scalar(f"SELECT COUNT(*) FROM {table} WHERE school_id = %s",
                       (school_id,)) or 0)


def _count_outbox(school_id: str) -> int:
    return int(_scalar(
        "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
        "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
        (school_id,)) or 0)


def _seed_students(school_id: str, count: int = 2) -> list[int]:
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
                     "Synthetic", f"Pupil{index}", "F", "2013-01-01", 7, "CBSE",
                     "Synthetic Test School", "Dubai", "UAE",
                     "Synthetic Guardian", "guardian@example.test",
                     "+971 50 000 0000", "up_to_date", "2022-09-01"),
                )
                ids.append(int(cur.fetchone()[0]))
        conn.commit()
    finally:
        conn.close()
    return ids


def _seed_sen(school_id: str, student_ids: list[int], overdue: int,
              pending_pass: int) -> None:
    """One SEN profile per student: the table is unique on (school, student)."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            ids = list(student_ids)
            for _ in range(overdue):
                cur.execute(
                    """
                    INSERT INTO sen_profiles
                        (school_id, student_id, sen_category, iep_review_date,
                         pass_sync_status)
                    VALUES (%s,%s,'specific_learning_difficulty',
                            (NOW() AT TIME ZONE 'Asia/Dubai')::date - 5,
                            'SYNCED')
                    """,
                    (school_id, ids.pop(0)),
                )
            for _ in range(pending_pass):
                cur.execute(
                    """
                    INSERT INTO sen_profiles
                        (school_id, student_id, sen_category, iep_review_date,
                         pass_sync_status)
                    VALUES (%s,%s,'speech_language',
                            (NOW() AT TIME ZONE 'Asia/Dubai')::date + 30,
                            'PENDING_PASS_SYNC')
                    """,
                    (school_id, ids.pop(0)),
                )
            # A row that must NOT be counted: review is in the future and the
            # PASS record is already synced.
            cur.execute(
                """
                INSERT INTO sen_profiles
                    (school_id, student_id, sen_category, iep_review_date,
                     pass_sync_status)
                VALUES (%s,%s,'specific_learning_difficulty',
                        (NOW() AT TIME ZONE 'Asia/Dubai')::date + 60,
                        'SYNCED')
                """,
                (school_id, ids.pop(0)),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_approvals(school_id: str, count: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for index in range(count):
                cur.execute(
                    """
                    INSERT INTO approval_actions
                        (action_id, school_id, action, category, reason, status)
                    VALUES (%s,%s,'SEND_PARENT_NOTIFICATION','COMMS',
                            'Synthetic staged action', 'PENDING_HUMAN_APPROVAL')
                    """,
                    (f"brf{uuid.uuid4().hex[:12]}", school_id),
                )
        conn.commit()
    finally:
        conn.close()


def _seed_clinic(school_id: str, student_id: int, overdue: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for _ in range(overdue):
                cur.execute(
                    """
                    INSERT INTO clinic_episodes
                        (school_id, student_id, opened_by, presenting_complaint,
                         follow_up_due, status, closed_at)
                    VALUES (%s,%s,'nurse','headache',
                            (NOW() AT TIME ZONE 'Asia/Dubai')::date - 2,
                            'CLOSED', NOW())
                    """,
                    (school_id, student_id),
                )
            # Not overdue: the follow-up is still in the future.
            cur.execute(
                """
                INSERT INTO clinic_episodes
                    (school_id, student_id, opened_by, presenting_complaint,
                     follow_up_due, status, closed_at)
                VALUES (%s,%s,'nurse','abrasion',
                        (NOW() AT TIME ZONE 'Asia/Dubai')::date + 14,
                        'CLOSED', NOW())
                """,
                (school_id, student_id),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_grading(school_id: str, student_id: int, awaiting: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grading_assessments
                    (school_id, title, subject, grade_level, curriculum_track,
                     created_by)
                VALUES (%s,'Synthetic assessment','Science',7,'CBSE','teacher')
                RETURNING assessment_id
                """,
                (school_id,),
            )
            assessment_id = int(cur.fetchone()[0])
            for index in range(awaiting):
                cur.execute(
                    """
                    INSERT INTO grading_submissions
                        (school_id, assessment_id, student_id, status)
                    VALUES (%s,%s,%s,%s)
                    """,
                    (school_id, assessment_id, student_id,
                     "NEEDS_REVIEW" if index % 2 == 0 else "READY"),
                )
            # Published work is not awaiting moderation.
            cur.execute(
                """
                INSERT INTO grading_submissions
                    (school_id, assessment_id, student_id, status, published_at)
                VALUES (%s,%s,%s,'PUBLISHED',NOW())
                """,
                (school_id, assessment_id, student_id),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_outreach(school_id: str, student_id: int, staged: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for _ in range(staged):
                cur.execute(
                    """
                    INSERT INTO attendance_outreach
                        (batch_id, school_id, student_id, outreach_key, channel,
                         escalation_stage, effective_days, status)
                    VALUES ('batch-synthetic',%s,%s,%s,'whatsapp','DAY_3',3.0,
                            'STAGED')
                    """,
                    (school_id, student_id, uuid.uuid4().hex),
                )
            cur.execute(
                """
                INSERT INTO attendance_outreach
                    (batch_id, school_id, student_id, outreach_key, channel,
                     escalation_stage, effective_days, status)
                VALUES ('batch-synthetic',%s,%s,%s,'whatsapp','DAY_1',1.0,
                        'SENT')
                """,
                (school_id, student_id, uuid.uuid4().hex),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_family(school_id: str, undelivered: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for _ in range(undelivered):
                cur.execute(
                    """
                    INSERT INTO family_notifications
                        (school_id, family_id, dedup_hash, title, body,
                         dispatched)
                    VALUES (%s,%s,%s,'Synthetic notice','Synthetic body',FALSE)
                    """,
                    (school_id, f"fam-{uuid.uuid4().hex[:6]}",
                     uuid.uuid4().hex),
                )
            cur.execute(
                """
                INSERT INTO family_notifications
                    (school_id, family_id, dedup_hash, title, body, dispatched)
                VALUES (%s,%s,%s,'Synthetic notice','Synthetic body',TRUE)
                """,
                (school_id, f"fam-{uuid.uuid4().hex[:6]}", uuid.uuid4().hex),
            )
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            # Children before parents; no table outside this tenant is touched.
            for table in (
                "chat_messages", "agent_steps", "agent_runs", "chat_threads",
                "agent_schedules", "sen_profiles", "clinic_episodes",
                "grading_submissions", "grading_assessments",
                "attendance_outreach", "family_notifications",
                "approval_actions", "students",
            ):
                cur.execute(f"DELETE FROM {table} WHERE school_id = %s",
                            (school_id,))
        conn.commit()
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


def _headers(key: str = API_KEY) -> dict[str, str]:
    return {"X-API-Key": key}


def _client() -> TestClient:
    return TestClient(main.app)


def _lines_by_key(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(line["key"]): line for line in payload["lines"]}


def _sources_by_key(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["key"]): item for item in payload["sources"]}


def _seed_everything(school_id: str) -> None:
    # Six students: sen_profiles is unique per (school, student), and the
    # fixture seeds six distinct SEN rows (five counted, one negative control).
    student_ids = _seed_students(school_id, 6)
    _seed_sen(school_id, student_ids, overdue=2, pending_pass=3)
    _seed_approvals(school_id, 4)
    _seed_clinic(school_id, student_ids[0], overdue=5)
    _seed_grading(school_id, student_ids[0], awaiting=6)
    _seed_outreach(school_id, student_ids[0], staged=7)
    _seed_family(school_id, undelivered=8)


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------

def test_every_number_is_the_row_count_of_its_source(school) -> None:
    _seed_everything(school)
    payload = brief.collect(school)

    assert payload["status"] == "OK"
    assert payload["workflow"] == "morning_brief"
    assert payload["timezone"] == "Asia/Dubai"
    assert payload["cron"] == "30 6 * * *"
    assert payload["as_of"] and payload["generated_at"]
    assert payload["policy_pack_version"].startswith("sha256:")

    expected = {
        "risk_sen_iep_overdue": 2,
        "risk_sen_pass_unsynced": 3,
        "approvals_pending": 4,
        "clinic_followups_overdue": 5,
        "grading_awaiting_moderation": 6,
        "attendance_escalations_staged": 7,
        "family_items_undelivered": 8,
    }
    lines = _lines_by_key(payload)
    sources = _sources_by_key(payload)
    for key, count in expected.items():
        assert key in lines, f"{key} missing from the brief"
        assert lines[key]["count"] == count, key
        assert lines[key]["source"] == EXPECTED_SOURCES[key], key
        assert lines[key]["unit"], key
        assert lines[key]["as_of"], key
        assert lines[key]["query_hash"], key
        assert sources[key]["status"] == "OK"
        assert sources[key]["row_count"] == count

    # The rows that must not be counted prove the predicates are real.
    assert _count("sen_profiles", school) == 6
    assert _count("clinic_episodes", school) == 6
    assert _count("grading_submissions", school) == 7
    assert _count("attendance_outreach", school) == 8
    assert _count("family_notifications", school) == 9

    # The table block carries the same numbers as the lines.
    table = payload["blocks"][0]
    assert table["kind"] == "table"
    assert table["columns"] == ["Line", "Count", "Source"]
    assert [row[1] for row in table["rows"]] == [line["count"]
                                                 for line in payload["lines"]]


def test_changing_one_row_moves_exactly_that_number(school) -> None:
    _seed_everything(school)
    before = _lines_by_key(brief.collect(school))

    _seed_approvals(school, 1)
    after = _lines_by_key(brief.collect(school))

    assert after["approvals_pending"]["count"] == before["approvals_pending"]["count"] + 1
    for key in EXPECTED_SOURCES:
        if key == "approvals_pending":
            continue
        assert after[key]["count"] == before[key]["count"], key


def test_a_source_with_no_rows_is_omitted_not_zeroed(school) -> None:
    _seed_approvals(school, 2)
    payload = brief.collect(school)

    lines = _lines_by_key(payload)
    sources = _sources_by_key(payload)
    assert list(lines) == ["approvals_pending"]
    assert lines["approvals_pending"]["count"] == 2

    # The query ran and returned a real zero; that is recorded, not invented.
    for key in EXPECTED_SOURCES:
        if key == "approvals_pending":
            continue
        assert key not in lines, key
        assert sources[key]["status"] == "OK"
        assert sources[key]["row_count"] == 0
    assert payload["unavailable"] == []
    assert payload["status"] == "OK"
    assert payload["detail"].startswith("1 counted line")


def test_an_empty_school_gets_an_honest_sentence(school) -> None:
    payload = brief.collect(school)
    assert payload["status"] == "OK"
    assert payload["lines"] == []
    assert payload["blocks"] == []
    assert "zero rows" in payload["detail"]
    assert payload["answer"].startswith("Morning brief for")
    assert payload["sources"] and all(s["row_count"] == 0
                                      for s in payload["sources"])


def test_a_missing_source_is_named_not_reported_as_zero(school, monkeypatch) -> None:
    missing = brief.Source(
        key="risk_ghost", label="Ghost risk", unit="cases", domain="Ghost",
        table="table_that_does_not_exist",
        sql="SELECT COUNT(*) AS count FROM table_that_does_not_exist",
    )
    monkeypatch.setattr(brief, "SOURCES", (missing, *brief.SOURCES))

    payload = brief.collect(school)
    sources = _sources_by_key(payload)
    assert sources["risk_ghost"]["status"] == "MISSING"
    assert sources["risk_ghost"]["row_count"] is None
    assert "risk_ghost" not in _lines_by_key(payload)
    assert [item["source"] for item in payload["unavailable"]] == [
        "table_that_does_not_exist"]
    # The other six sources still ran: a broken source does not stop the brief.
    assert len(payload["sources"]) == len(brief.SOURCES)


def test_a_broken_query_is_named_and_does_not_stop_the_brief(school, monkeypatch) -> None:
    broken = brief.Source(
        key="risk_broken", label="Broken risk", unit="cases", domain="Broken",
        table="approval_actions",
        sql="SELECT COUNT(*) AS count FROM approval_actions WHERE 1/0 = 1",
    )
    monkeypatch.setattr(brief, "SOURCES", (broken, *brief.SOURCES))
    _seed_approvals(school, 3)

    payload = brief.collect(school)
    sources = _sources_by_key(payload)
    assert sources["risk_broken"]["status"] == "ERROR"
    assert sources["risk_broken"]["row_count"] is None
    # The healthy sources still produced their lines.
    assert _lines_by_key(payload)["approvals_pending"]["count"] == 3


def test_the_brief_is_the_same_with_the_model_switched_off(school, monkeypatch) -> None:
    _seed_everything(school)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    offline = brief.collect(school)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    online = brief.collect(school)

    def normalised(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": payload["status"],
            "workflow": payload["workflow"],
            "brief_date": payload["brief_date"],
            "detail": payload["detail"],
            "answer": payload["answer"],
            "lines": [{k: v for k, v in line.items() if k != "as_of"}
                      for line in payload["lines"]],
            "sources": payload["sources"],
            "unavailable": payload["unavailable"],
            "policy_pack_version": payload["policy_pack_version"],
        }

    assert normalised(offline) == normalised(online)


# ---------------------------------------------------------------------------
# Worker: idempotency, schedule, audit, zero writes
# ---------------------------------------------------------------------------

def test_the_worker_runs_once_per_dubai_day(school) -> None:
    _seed_everything(school)
    first = worker.run_morning_brief(school, actor="pytest")
    second = worker.run_morning_brief(school, actor="pytest")

    assert first["created"] is True
    assert second["created"] is False
    assert second["idempotent"] is True
    assert second["run_id"] == first["run_id"]
    assert second["brief"]["lines"] == first["brief"]["lines"]

    assert _count("agent_runs", school) == 1
    assert _count("chat_messages", school) == 1
    assert int(_scalar(
        "SELECT COUNT(*) FROM agent_runs WHERE school_id = %s "
        "AND intent = 'morning_brief'", (school,)) or 0) == 1


def test_a_forced_refresh_updates_the_same_brief_in_place(school) -> None:
    _seed_everything(school)
    first = worker.run_morning_brief(school, actor="pytest")
    _seed_approvals(school, 2)
    refreshed = worker.run_morning_brief(school, actor="pytest", force=True)

    assert refreshed["run_id"] == first["run_id"]
    assert refreshed["message_id"] == first["message_id"]
    assert _count("agent_runs", school) == 1
    assert _count("chat_messages", school) == 1
    lines = _lines_by_key(refreshed["brief"])
    assert lines["approvals_pending"]["count"] == 6


def test_schedule_seeding_is_idempotent(school) -> None:
    first = worker.ensure_schedule(school)
    second = worker.ensure_schedule(school)
    assert first["schedule_id"] == second["schedule_id"]
    assert int(_scalar(
        "SELECT COUNT(*) FROM agent_schedules WHERE school_id = %s",
        (school,)) or 0) == 1

    row = second
    assert row["workflow"] == brief.WORKFLOW
    assert row["cron"] == "30 6 * * *"
    assert row["timezone"] == "Asia/Dubai"
    assert row["enabled"] is True
    assert row["next_run_at"] is not None


def test_the_run_is_audited_and_recorded(school) -> None:
    _seed_everything(school)
    outcome = worker.run_morning_brief(school, actor="pytest.audit")

    run = trace.get_run(outcome["run_id"])
    assert run is not None
    assert run["school_id"] == school
    assert run["intent"] == "morning_brief"
    assert run["status"] == "SUCCEEDED"
    assert run["thread_id"]
    assert run["outcome"]["brief"]["workflow"] == "morning_brief"
    assert len(run["steps"]) == len(brief.SOURCES)
    assert all(step["phase"] == "ACT" for step in run["steps"])
    assert all(step["evidence"] for step in run["steps"])

    rows = audit_log.query(school, limit=50)
    actions = {(row["action"], row["outcome"]) for row in rows}
    assert ("brief.morning.run", "SUCCEEDED") in actions
    assert ("agent.run", "SUCCEEDED") in actions

    schedule = worker.chat_service._one(
        "SELECT last_run_at FROM agent_schedules WHERE school_id = %s",
        (school,))
    assert schedule is not None and schedule["last_run_at"] is not None


def test_a_brief_with_no_readable_source_is_refused(school, monkeypatch) -> None:
    missing = brief.Source(
        key="risk_ghost", label="Ghost risk", unit="cases", domain="Ghost",
        table="table_that_does_not_exist",
        sql="SELECT COUNT(*) AS count FROM table_that_does_not_exist",
    )
    monkeypatch.setattr(brief, "SOURCES", (missing,))

    outcome = worker.run_morning_brief(school, actor="pytest")
    assert outcome["brief"]["status"] == "REFUSED"
    run = trace.get_run(outcome["run_id"])
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "NO_EVIDENCE"
    assert "table_that_does_not_exist" in run["refusal_reason"]
    rows = audit_log.query(school, limit=50)
    assert any(row["action"] == "brief.morning.run"
               and row["outcome"] == "REFUSED" for row in rows)


def test_the_worker_creates_no_approval_and_no_outbox_row(school) -> None:
    _seed_everything(school)
    approvals_before = _count("approval_actions", school)
    outbox_before = _count_outbox(school)

    brief.collect(school)
    worker.run_morning_brief(school, actor="pytest")
    worker.latest_brief(school)

    assert _count("approval_actions", school) == approvals_before
    assert _count_outbox(school) == outbox_before


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def test_the_on_demand_endpoint_runs_the_same_brief(school) -> None:
    _seed_everything(school)
    client = _client()

    response = client.post("/api/v1/chat/briefs/run", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "OK"
    assert body["school_id"] == school
    assert body["created"] is True
    assert body["brief"]["workflow"] == "morning_brief"
    assert _lines_by_key(body["brief"])["approvals_pending"]["count"] == 4

    latest = client.get("/api/v1/chat/briefs/latest", headers=_headers())
    assert latest.status_code == 200, latest.text
    payload = latest.json()
    assert payload["status"] == "OK"
    assert payload["school_id"] == school
    for key in ("workflow", "as_of", "generated_at", "lines", "blocks",
                "evidence", "policy_pack_version"):
        assert key in payload, key
    assert payload["lines"] == body["brief"]["lines"]

    again = client.post("/api/v1/chat/briefs/run", headers=_headers())
    assert again.status_code == 200
    assert again.json()["idempotent"] is True


def test_latest_brief_is_an_honest_empty_state_before_the_first_run(school) -> None:
    client = _client()
    payload = client.get("/api/v1/chat/briefs/latest",
                         headers=_headers()).json()
    assert payload["status"] == "NOT_YET"
    assert payload["lines"] == []
    assert payload["blocks"] == []
    assert "06:30" in payload["detail"]
    assert payload["as_of"] is None


def test_briefs_are_tenant_scoped_and_ignore_a_body_tenant(school) -> None:
    _seed_approvals(school, 3)
    other = _new_school()
    client = _client()
    original = dict(main.API_KEYS)
    main.API_KEYS = {**original, other: OTHER_KEY}
    try:
        mine = client.post("/api/v1/chat/briefs/run", headers=_headers())
        assert mine.status_code == 200
        assert mine.json()["school_id"] == school

        # The other school sees its own empty state, never this brief.
        theirs = client.get("/api/v1/chat/briefs/latest",
                            headers=_headers(OTHER_KEY))
        assert theirs.status_code == 200
        theirs_body = theirs.json()
        assert theirs_body["status"] == "NOT_YET"
        assert theirs_body["school_id"] == other
        assert theirs_body["lines"] == []
        assert _count("agent_runs", other) == 0

        # A body-level tenant is not a selector: it cannot move the run.
        spoof = client.post("/api/v1/chat/briefs/run",
                            json={"school_id": other}, headers=_headers())
        assert spoof.status_code == 200
        assert spoof.json()["school_id"] == school
        assert _count("agent_runs", other) == 0
    finally:
        main.API_KEYS = original
        _cleanup(other)


def test_the_brief_endpoints_require_the_chat_permission(school, monkeypatch) -> None:
    without_chat = [p for p in main.ALL_PERMISSIONS if p != "chat"]
    assert "chat" not in without_chat
    monkeypatch.setattr(main, "ALL_PERMISSIONS", without_chat)

    client = _client()
    assert client.post("/api/v1/chat/briefs/run",
                       headers=_headers()).status_code == 403
    assert client.get("/api/v1/chat/briefs/latest",
                      headers=_headers()).status_code == 403
    assert _count("agent_runs", school) == 0
    denied = [row for row in audit_log.query(school, limit=50)
              if row["action"].startswith("POST /api/v1/chat/briefs")]
    assert denied and denied[0]["outcome"] == "permission_denied"


# ---------------------------------------------------------------------------
# Structural guardrails
# ---------------------------------------------------------------------------

FORBIDDEN_IMPORTS = (
    "approval_store",
    "action_outbox",
    "mail_transport",
    "messaging",
    "llm_client",
    "alan.approvals",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module)
                names.update(f"{node.module}.{alias.name}"
                             for alias in node.names)
            else:
                names.update(alias.name for alias in node.names)
    return names


def test_the_worker_and_the_brief_cannot_reach_a_write_path() -> None:
    for module in ("alan/brief.py", "alan/worker.py"):
        imported = _imported_modules(REPO_ROOT / module)
        for forbidden in FORBIDDEN_IMPORTS:
            assert not any(name == forbidden or name.startswith(f"{forbidden}.")
                           for name in imported), (
                f"{module} imports {forbidden}; the brief must stay read-only"
            )


def test_the_worker_flag_is_off_in_tests_and_on_by_default(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_ALAN_WORKER", raising=False)
    assert worker.worker_enabled() is True
    for value in ("off", "0", "false", "no"):
        monkeypatch.setenv("MSOE_ALAN_WORKER", value)
        assert worker.worker_enabled() is False
    monkeypatch.setenv("MSOE_ALAN_WORKER", "on")
    assert worker.worker_enabled() is True
