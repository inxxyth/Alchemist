"""Proactive event inbox, deduplication and event-to-goal dispatch."""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import psycopg2
import pytest

import clinic_service
import main
from alan import events, goals
from alan.ddl import PG_CONFIG, ensure_schema


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _cleanup(school: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ("agent_goals", "agent_events", "agent_steps",
                          "agent_runs", "chat_messages", "chat_threads",
                          "clinic_observations", "clinic_episodes",
                          "students"):
                cur.execute(f"DELETE FROM {table} WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _outside_quiet_hours(monkeypatch):
    """Event dispatch tests are not about wall-clock quiet hours.

    Without this, the suite passes before 20:00 GST and fails afterwards: a
    routine clinic event is correctly held by the proactive quiet window and
    never claimed. The curfew itself has dedicated tests.
    """
    monkeypatch.setattr(events, "in_quiet_hours", lambda *args, **kwargs: False)


@pytest.fixture()
def tenant():
    ensure_schema()
    clinic_service.ensure_schema()
    school = f"events_{uuid.uuid4().hex[:10]}"
    try:
        yield school
    finally:
        _cleanup(school)


def _counts() -> tuple[int, int]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM approval_actions")
            approvals = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM action_outbox")
            outbox = cur.fetchone()[0]
    finally:
        conn.close()
    return approvals, outbox


def test_event_is_deduplicated_and_claim_is_exclusive(tenant):
    school = tenant
    first = events.emit_event(
        school_id=school, source="test", event_type="attendance.changed",
        external_id="attendance:42", payload={"row": 42})
    again = events.emit_event(
        school_id=school, source="test", event_type="attendance.changed",
        external_id="attendance:42", payload={"row": 42})
    assert first and again
    assert first["event_id"] == again["event_id"]
    claimed = events.claim_next_event("event-worker-a", school_id=school)
    assert claimed and claimed["event_id"] == first["event_id"]
    assert claimed["status"] == "PROCESSING"
    assert events.claim_next_event("event-worker-b", school_id=school) is None
    assert events.mark_event(first["event_id"], "PROCESSED") is True
    assert events.claim_next_event("event-worker-b", school_id=school) is None


def test_expired_event_lease_is_recovered(tenant):
    school = tenant
    event = events.emit_event(
        school_id=school, source="test", event_type="clinic.changed",
        external_id="event-recover")
    claimed = events.claim_next_event("event-worker-a", school_id=school)
    assert claimed
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_events SET lease_expires_at=NOW() - "
                "INTERVAL '1 minute' WHERE event_id=%s",
                (event["event_id"],),
            )
        conn.commit()
    finally:
        conn.close()
    recovered = events.recover_expired_events("event-worker-b", school_id=school)
    assert any(item["event_id"] == event["event_id"] for item in recovered)
    assert events.claim_next_event("event-worker-b", school_id=school)


def _student(school: str) -> int:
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
                VALUES (%s,%s,'Event','Probe','F',8,'British','Event School',
                        'Dubai','UAE','Synthetic Parent',
                        'event.parent@example.test','+971500000188',
                        'up_to_date',DATE '2025-09-01',TRUE)
                RETURNING student_id
                """,
                (school, f"EVENT-{school[-6:]}"),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def test_clinic_event_becomes_one_goal_without_side_effects(tenant):
    school = tenant
    student_id = _student(school)
    before = _counts()
    episode = clinic_service.open_episode(
        school, student_id, opened_by="event_test", arrival_source="walk_in",
        presenting_complaint="headache", triage_level="routine")
    assert episode["episode_id"]

    worker = events.EventWorker(worker_id="event-worker-test")
    result = worker.run_once(school_id=school)
    assert result["claimed"] is True, result
    assert result["goal_id"]
    assert _counts() == before

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, event_type FROM agent_events "
                "WHERE school_id=%s AND event_id=%s",
                (school, result["event_id"]),
            )
            status, event_type = cur.fetchone()
    finally:
        conn.close()
    assert status == "PROCESSED"
    assert event_type == "clinic.episode.opened"

    goal = goals.require_goal(school, result["goal_id"])
    assert goal["mode"] == "cowork"
    assert goal["status"] == "ACTIVE"
    assert "clinic.episode.opened" in goal["goal_text"]
    pulse = goals.list_pulse(school)
    assert any(item["event_id"] == result["event_id"] for item in pulse)


def test_retry_after_goal_creation_does_not_create_a_second_goal(tenant):
    school = tenant
    student_id = _student(school)
    clinic_service.open_episode(
        school, student_id, opened_by="event_test", arrival_source="walk_in",
        presenting_complaint="headache", triage_level="routine")
    worker = events.EventWorker(worker_id="event-worker-retry")
    first = worker.run_once(school_id=school)
    assert first["claimed"] is True
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_events SET status='PENDING', claimed_by=NULL, "
                "lease_expires_at=NULL WHERE event_id=%s",
                (first["event_id"],),
            )
        conn.commit()
    finally:
        conn.close()
    second = worker.run_once(school_id=school)
    assert second["claimed"] is True
    assert second["goal_id"] == first["goal_id"]
    goals_for_event = [
        goal for goal in goals.list_goals(school, limit=50)
        if (goal.get("budget") or {}).get("event_id") == first["event_id"]
    ]
    assert len(goals_for_event) == 1


def test_event_payload_scrubs_contact_details(tenant):
    school = tenant
    event = events.emit_event(
        school_id=school, source="test", event_type="family.message",
        external_id="message-1",
        payload={"summary": "Call parent@example.test or +971500000000"})
    text = str(event["payload"])
    assert "parent@example.test" not in text
    assert "+971500000000" not in text


def test_external_id_is_scrubbed_before_the_goal_prompt(tenant):
    """An event reference is model input and must be PII-safe.

    Current callers use opaque ids, but the inbox is a shared boundary: a
    future caller must not be able to place an email in the event row or the
    durable goal text through `external_id`.
    """
    school = tenant
    event = events.emit_event(
        school_id=school,
        source="test",
        event_type="family.notification.received",
        external_id="guardian.parent@example.test",
        payload={"priority": "high"},
    )
    assert event
    assert "guardian.parent" not in str(event.get("external_id") or "")
    assert "guardian.parent" not in events.event_goal_text(event)
