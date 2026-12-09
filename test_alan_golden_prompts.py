"""ALAN-1 Day 24 — the deterministic demo seed and the 20 golden prompts.

The test uses the real ``main.app`` and a unique PostgreSQL tenant.  It proves
the gate in the same shape the stage demo runs:

* the seed is idempotent and tenant-scoped;
* the seed creates three explicit pending approvals and **zero** outbox rows;
* re-running the seed adds no student, attendance, clinic, grading, timetable,
  sports, approval or outbox row;
* all 20 prompts run through the real chat/service spine;
* at least 19 of 20 workflows are correct and **no** prose number is outside
  the executed tool observation/evidence;
* the prompt runner creates no approval and no outbox row.

Every student, contact and identifier in the seeded tenant is synthetic.
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
import policy_pack
from alan.ddl import PG_CONFIG
from scripts.alan_golden_prompts import (
    TestClientAdapter,
    _approval_count,
    _outbox_count,
    run_prompts,
)
from scripts.seed_alan_demo import seed

API_KEY = "day24-golden-key"

COUNT_TABLES = (
    "students",
    "attendance_logs",
    "sen_profiles",
    "clinic_episodes",
    "grading_submissions",
    "timetable_slots",
    "sports_entries",
    "voice_sessions",
)


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _count(table: str, school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {table} WHERE school_id=%s",
                        (school_id,))
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _counts(school_id: str) -> dict[str, int]:
    counts = {table: _count(table, school_id) for table in COUNT_TABLES}
    counts["approvals"] = _approval_count(school_id)
    counts["outbox"] = _outbox_count(school_id)
    return counts


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            statements = (
                ("action_outbox", "DELETE FROM action_outbox WHERE action_id IN "
                 "(SELECT action_id FROM approval_actions WHERE school_id=%s)"),
                ("approval_actions", "DELETE FROM approval_actions WHERE school_id=%s"),
                ("clinic_medications", "DELETE FROM clinic_medications WHERE school_id=%s"),
                ("clinic_actions", "DELETE FROM clinic_actions WHERE school_id=%s"),
                ("clinic_observations", "DELETE FROM clinic_observations WHERE school_id=%s"),
                ("clinic_followups", "DELETE FROM clinic_followups WHERE school_id=%s"),
                ("clinic_episodes", "DELETE FROM clinic_episodes WHERE school_id=%s"),
                ("clinic_profiles", "DELETE FROM clinic_student_profiles WHERE school_id=%s"),
                ("grading_runs", "DELETE FROM grading_runs WHERE school_id=%s"),
                ("grading_reviews", "DELETE FROM grading_reviews WHERE school_id=%s"),
                ("grading_answers", "DELETE FROM grading_answers WHERE school_id=%s"),
                ("grading_submissions", "DELETE FROM grading_submissions WHERE school_id=%s"),
                ("grading_questions", "DELETE FROM grading_questions WHERE school_id=%s"),
                ("grading_assessments", "DELETE FROM grading_assessments WHERE school_id=%s"),
                ("sports_entries", "DELETE FROM sports_entries WHERE school_id=%s"),
                ("sports_events", "DELETE FROM sports_events WHERE school_id=%s"),
                ("sports_categories", "DELETE FROM sports_categories WHERE school_id=%s"),
                ("sports_houses", "DELETE FROM sports_houses WHERE school_id=%s"),
                ("timetable_slots", "DELETE FROM timetable_slots WHERE school_id=%s"),
                ("attendance_outreach", "DELETE FROM attendance_outreach WHERE school_id=%s"),
                ("attendance_logs", "DELETE FROM attendance_logs WHERE school_id=%s"),
                ("consent_tokens", "DELETE FROM consent_tokens WHERE school_id=%s"),
                ("sen_interventions", "DELETE FROM sen_interventions WHERE school_id=%s"),
                ("sen_profiles", "DELETE FROM sen_profiles WHERE school_id=%s"),
                ("family_notifications", "DELETE FROM family_notifications WHERE school_id=%s"),
                ("voice_sessions", "DELETE FROM voice_sessions WHERE school_id=%s"),
                ("agent_memory", "DELETE FROM agent_memory WHERE school_id=%s"),
                ("connector_events", "DELETE FROM connector_events WHERE school_id=%s"),
                ("connector_accounts", "DELETE FROM connector_accounts WHERE school_id=%s"),
                ("chat_artifacts", "DELETE FROM chat_artifacts WHERE school_id=%s"),
                ("chat_messages", "DELETE FROM chat_messages WHERE school_id=%s"),
                ("chat_threads", "DELETE FROM chat_threads WHERE school_id=%s"),
                ("agent_steps", "DELETE FROM agent_steps WHERE school_id=%s"),
                ("agent_runs", "DELETE FROM agent_runs WHERE school_id=%s"),
                ("students", "DELETE FROM students WHERE school_id=%s"),
                ("audit_log", "DELETE FROM audit_log WHERE school_id=%s"),
            )
            for _name, statement in statements:
                cur.execute(statement, (school_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def school(monkeypatch):
    sid = f"pytest_day24_{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(main, "API_KEYS", {sid: API_KEY})
    policy_pack.clear_school_pack_registry()
    try:
        yield sid
    finally:
        _cleanup(sid)
        policy_pack.clear_school_pack_registry()


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_seed_is_idempotent_and_leaves_no_outbox(school):
    first = seed(school, reference_date=None)
    assert first["status"] == "SEEDED"
    before = _counts(school)
    assert before["students"] == 6
    assert before["attendance_logs"] == 3
    assert before["sen_profiles"] == 1
    assert before["clinic_episodes"] == 1
    assert before["grading_submissions"] == 2
    # The demo grid covers the fixed Tuesday and the next school day.
    assert before["timetable_slots"] == 12
    assert before["sports_entries"] == 3
    assert before["approvals"] == 3
    assert before["outbox"] == 0
    assert first["policy_pack_version"]

    second = seed(school, reference_date=None)
    after = _counts(school)
    assert after == before, f"re-running the seed changed counts: {before} -> {after}"
    # The second run is an explicit no-op for its own rows, not a reset.
    assert second["grading"]["submissions"][0]["idempotent"] is True

    # A different tenant is untouched.
    other = f"{school}_other"
    assert _count("students", other) == 0
    assert _count("attendance_logs", other) == 0


def test_twenty_golden_prompts_pass_with_zero_ungrounded(school, client):
    seed(school, reference_date=None)
    policy_pack.register_school_pack(school, policy_pack.default_pack_dir())
    adapter = TestClientAdapter(client, API_KEY)

    before_approvals = _approval_count(school)
    before_outbox = _outbox_count(school)
    run = run_prompts(adapter, school)
    after_approvals = _approval_count(school)
    after_outbox = _outbox_count(school)

    evaluation = run["evaluation"]
    failures = [
        f"{row['id']} {row['workflow']}: {row.get('error') or row.get('actual')}"
        for row in run["results"] if row["status"] != "PASS"
    ]
    assert evaluation["prompt_count"] == 20
    assert evaluation["passed"] >= 19, failures
    assert evaluation["ungrounded_numbers"] == 0, evaluation["ungrounded"]
    assert evaluation["gate_pass"] is True
    assert after_approvals - before_approvals == 0
    assert after_outbox - before_outbox == 0
    assert run["write_delta"]["approvals"] == 0
    assert run["write_delta"]["outbox"] == 0

    # The prompt runner measures a real turn time; it must not invent a value.
    assert run["performance"]["turn_count"] >= 1
    assert run["performance"]["p95_turn_ms"] is not None
    assert run["performance"]["p95_turn_ms"] > 0


def test_realistic_seed_expands_the_school_and_stays_idempotent(school):
    """The hosted demo uses a full school; the default fixture stays small."""
    first = seed(school, reset=True, students_per_grade=90)
    assert first["students_per_grade"] == 90
    assert first["students_total"] == 540
    assert first["students_active"] == 528
    before = _counts(school)
    assert before["students"] == 540
    assert before["sen_profiles"] == 1
    assert before["clinic_episodes"] == 7
    assert before["grading_submissions"] == 10
    assert before["timetable_slots"] == 180
    assert before["sports_entries"] == 3
    assert before["approvals"] == 3
    assert before["outbox"] == 0
    assert before["attendance_logs"] >= 7000

    second = seed(school, students_per_grade=90)
    assert second["students_total"] == 540
    after = _counts(school)
    assert after == before, f"realistic seed was not idempotent: {before} -> {after}"
