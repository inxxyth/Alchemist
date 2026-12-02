"""Brain v2.1 Phase 5 — proactive scans, wrap, worker and read-only API.

The scans are reads.  These tests pin the parts that could quietly become a
write or a fabrication:

* every payload carries counts, a renderable answer and grounded evidence;
* no student name, contact, complaint or medication text reaches a payload;
* an unreadable source is a typed refusal, never a zero;
* the worker is idempotent per school/workflow/day and owns one message;
* a run creates no approval and no outbox row;
* the API is tenant-scoped and rejects an unknown workflow.

All rows are synthetic and are deleted in the fixture teardown.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
from agent.policy import verify_evidence_and_numbers
from alan import chat_service, proactive, proactive_worker
from alan.ddl import ALAN_DDL, PG_CONFIG
from clinic_service import ensure_schema as ensure_clinic_schema
from grading_engine import ensure_schema as ensure_grading_schema

API_KEY = "alan-proactive-test-key"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_alan_proactive_{uuid.uuid4().hex[:10]}"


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
    ensure_clinic_schema()
    ensure_grading_schema()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in (
                "chat_messages", "agent_steps", "agent_runs", "chat_threads",
                "agent_schedules", "chat_artifacts", "approval_actions",
                "attendance_logs", "clinic_episodes", "grading_submissions",
                "students", "audit_log",
            ):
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
    try:
        yield sid
    finally:
        _cleanup(sid)
        chat_service._REGISTRY.clear()


def _headers() -> dict[str, str]:
    return {"X-API-Key": API_KEY}


def _client() -> TestClient:
    return TestClient(main.app)


def _wait_answer(client: TestClient, thread_id: str,
                 timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/chat/threads/{thread_id}",
                              headers=_headers())
        assert response.status_code == 200, response.text
        body = response.json()
        answers = [item for item in body.get("messages", [])
                   if item.get("role") == "assistant"]
        if answers:
            return answers[-1]
        time.sleep(0.1)
    pytest.fail(f"no assistant answer for {thread_id}: {json.dumps(body)[:600]}")


def _verified(payload: dict) -> tuple[bool, str]:
    step = {
        "status": "EXECUTED",
        "observation": {"summary": payload["summary"]},
        "evidence": payload["evidence"],
    }
    return verify_evidence_and_numbers(
        payload["answer"], [step], intent=f"proactive_{payload['workflow']}")


# ---------------------------------------------------------------------------
# Payloads
# ---------------------------------------------------------------------------

def test_attendance_payload_is_counts_only(school, monkeypatch):
    captured = {
        "status": "OK",
        "count": 3,
        "counts_by_stage": {"DAY_1_NOTICE": 2, "LATE_PATTERN_NOTICE": 1},
        "issues": [{
            "student_name": "Synthetic Student",
            "parent_phone": "+971 50 000 0000",
            "parent_email": "parent@example.test",
        }],
    }
    monkeypatch.setattr(
        proactive.attendance_comms, "scan_attendance_issues",
        lambda *args, **kwargs: captured)

    payload = proactive.attendance_scan(school)

    assert payload["status"] == "OK"
    assert payload["total"] == 3
    assert len(payload["lines"]) == 2
    assert len(payload["blocks"]) == 2
    assert payload["evidence"][0]["counts"]["total"] == 3
    assert payload["evidence"][0]["counts"]["line_count"] == 2
    assert _verified(payload) == (True, "verified")

    blob = json.dumps(payload)
    assert "Synthetic Student" not in blob
    assert "+971" not in blob
    assert "parent@example.test" not in blob


def test_clinic_payload_is_counts_only(school, monkeypatch):
    captured = {
        "status": "OK",
        "counts": {"repeat_visit": 2, "safeguarding_review": 1},
        "patterns": [{
            "student_name": "Synthetic Student",
            "presenting_complaint": "Free-text complaint",
            "medication_name": "Synthetic medicine",
        }],
    }
    monkeypatch.setattr(
        proactive.clinic_service, "scan_patterns",
        lambda *args, **kwargs: captured)

    payload = proactive.clinic_scan(school)

    assert payload["status"] == "OK"
    assert payload["total"] == 3
    assert len(payload["lines"]) == 2
    assert payload["evidence"][0]["counts"]["total"] == 3
    assert _verified(payload) == (True, "verified")

    blob = json.dumps(payload)
    assert "Synthetic Student" not in blob
    assert "Free-text complaint" not in blob
    assert "Synthetic medicine" not in blob


def test_grading_payload_is_empty_and_honest(school):
    payload = proactive.grading_scan(school)

    assert payload["status"] == "OK"
    assert payload["lines"] == []
    assert payload["tasks"] == []
    assert payload["total"] == 0
    assert "No grading submissions" in payload["summary"]
    assert _verified(payload) == (True, "verified")


def test_end_of_day_reads_grading_once(school, monkeypatch):
    calls: list[str] = []

    def fake_snapshot(school_id: str) -> dict:
        calls.append(school_id)
        return {"status": "OK", "by_status": {}, "awaiting": 0}

    monkeypatch.setattr(proactive, "_grading_snapshot", fake_snapshot)

    payload = proactive.end_of_day(school)

    assert calls == [school]
    assert payload["status"] == "OK"
    assert payload["total"] == 0
    assert len(payload["lines"]) == 8
    assert _verified(payload) == (True, "verified")


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

def test_unreadable_attendance_source_is_a_typed_refusal(school, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("source down")

    monkeypatch.setattr(
        proactive.attendance_comms, "scan_attendance_issues", boom)

    payload = proactive.attendance_scan(school)

    assert payload["status"] == "REFUSED"
    assert payload["lines"] == []
    assert payload["blocks"] == []
    assert payload["unavailable"] == ["attendance_logs"]
    assert payload["evidence"][0]["kind"] == "refusal"
    assert "attendance_logs unavailable" in payload["answer"]
    assert "0 attendance" not in payload["answer"]


def test_unreadable_grading_source_is_a_typed_refusal(school, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("source down")

    monkeypatch.setattr(proactive, "_rows", boom)

    payload = proactive.grading_scan(school)

    assert payload["status"] == "REFUSED"
    assert payload["lines"] == []
    assert payload["evidence"][0]["kind"] == "refusal"
    assert "grading_submissions unavailable" in payload["answer"]


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

def test_schedules_are_four_unique_rows(school):
    first = proactive_worker.ensure_schedules(school)
    second = proactive_worker.ensure_schedules(school)

    assert {row["workflow"] for row in first} == set(proactive.WORKFLOWS)
    assert len(first) == 4
    assert len(second) == 4
    assert _count("agent_schedules", school) == 4


def test_run_is_idempotent_and_owns_one_message(school):
    first = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    assert first["created"] is True
    assert first["run_status"] == "SUCCEEDED"
    assert first["payload"]["status"] == "OK"

    second = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    assert second["created"] is False
    assert second["idempotent"] is True
    assert second["run_id"] == first["run_id"]

    assert _count("agent_runs", school) == 1
    assert _count("chat_messages", school) == 1
    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0

    forced = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness", force=True)
    assert forced["created"] is True
    assert forced["run_id"] == first["run_id"]
    assert forced["message_id"] == first["message_id"]
    assert _count("agent_runs", school) == 1
    assert _count("chat_messages", school) == 1
    assert _count("approval_actions", school) == 0


def test_idempotent_run_repairs_a_due_schedule(school):
    first = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    assert first["created"] is True
    chat_service._execute(
        "UPDATE agent_schedules SET next_run_at = NOW() - INTERVAL '1 hour' "
        "WHERE school_id = %s AND workflow = 'grading_scan'",
        (school,),
    )

    again = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    assert again["created"] is False
    schedule = chat_service._one(
        "SELECT next_run_at FROM agent_schedules "
        "WHERE school_id = %s AND workflow = 'grading_scan'",
        (school,),
    )
    assert schedule and schedule["next_run_at"] is not None
    assert schedule["next_run_at"] > datetime.now(timezone.utc)


def test_latest_ignores_an_in_progress_run(school):
    first = proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    assert first["created"] is True

    # A newer PLANNING run must not hide the completed scan.
    from agent import trace
    trace.start_run(
        "prcprobeinprogress00001", school, "test.harness", "service",
        "In-progress probe", trace.goal_digest("probe"), "proactive_grading_scan",
        max_steps=1, max_llm_calls=0, deadline_s=30,
    )
    latest = proactive_worker.latest_proactive(school, "grading_scan")
    assert latest["run_id"] == first["run_id"]
    assert latest["status"] == "OK"


def test_latest_is_tenant_scoped(school):
    empty = proactive_worker.latest_proactive(school)
    assert empty["status"] == "OK"
    assert len(empty["workflows"]) == 4
    assert {item["status"] for item in empty["workflows"]} == {"NOT_YET"}

    proactive_worker.run_workflow(
        school, "grading_scan", actor="test.harness")
    latest = proactive_worker.latest_proactive(school)
    grading = next(item for item in latest["workflows"]
                   if item["workflow"] == "grading_scan")
    assert grading["status"] == "OK"
    assert grading["run_status"] == "SUCCEEDED"
    assert grading["stale"] is False

    other = proactive_worker.latest_proactive(f"{school}_other")
    assert {item["status"] for item in other["workflows"]} == {"NOT_YET"}


def test_tick_runs_only_the_due_schedule(school, monkeypatch):
    proactive_worker.ensure_schedules(school)
    monkeypatch.setattr(
        proactive_worker, "due_workflows",
        lambda limit=20: [(school, "grading_scan")])

    result = proactive_worker.tick(budget_s=30)

    assert result["checked"] == 1
    assert result["deferred"] == []
    assert any(item.get("workflow") == "grading_scan"
               for item in result["ran"])
    assert _count("agent_runs", school) == 1
    assert _count("approval_actions", school) == 0


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

def test_chat_answers_with_the_latest_scan_evidence(school):
    proactive_worker.run_workflow(
        school, "attendance_scan", actor="test.harness")

    client = _client()
    created = client.post("/api/v1/chat/threads",
                          json={"title": "Proactive"},
                          headers=_headers())
    assert created.status_code == 201, created.text
    thread_id = created.json()["thread"]["thread_id"]

    sent = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        json={"content": "What did the attendance scan find?"},
        headers=_headers(),
    )
    assert sent.status_code == 202, sent.text

    answer = _wait_answer(client, thread_id)
    assert answer["content"]
    kinds = {pill.get("kind") for pill in answer.get("evidence") or []}
    assert "proactive_attendance" in kinds
    thread_body = client.get(f"/api/v1/chat/threads/{thread_id}",
                             headers=_headers()).json()
    tools = {step.get("tool") for step in
             (thread_body.get("run") or {}).get("steps") or []}
    assert "proactive.latest" in tools
    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def test_api_latest_and_run_are_read_only(school):
    client = _client()

    latest = client.get("/api/v1/chat/proactive/latest", headers=_headers())
    assert latest.status_code == 200, latest.text
    body = latest.json()
    assert body["school_id"] == school
    assert len(body["workflows"]) == 4

    run = client.post(
        "/api/v1/chat/proactive/run",
        json={"workflow": "grading_scan"},
        headers=_headers(),
    )
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["workflow"] == "grading_scan"
    assert result["payload"]["status"] == "OK"
    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0

    unknown = client.post(
        "/api/v1/chat/proactive/run",
        json={"workflow": "not_a_workflow"},
        headers=_headers(),
    )
    assert unknown.status_code == 400

    unknown_latest = client.get(
        "/api/v1/chat/proactive/latest",
        params={"workflow": "not_a_workflow"},
        headers=_headers(),
    )
    assert unknown_latest.status_code == 400
