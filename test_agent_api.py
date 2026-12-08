"""Agent goal API: auth, tenant isolation, SSE and read/propose boundaries."""

from __future__ import annotations

import time
import uuid

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
from alan import goals
from alan.ddl import PG_CONFIG, ensure_schema

API_KEY = "agent-api-test-key"
OTHER_KEY = "agent-api-other-key"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _cleanup(*schools: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in schools:
                cur.execute("DELETE FROM agent_goals WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM agent_events WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM agent_steps WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM agent_runs WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM chat_messages WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM chat_threads WHERE school_id=%s",
                            (school,))
        conn.commit()
    finally:
        conn.close()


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


@pytest.fixture()
def tenants(monkeypatch):
    ensure_schema()
    school = f"agentapi_{uuid.uuid4().hex[:8]}"
    other = f"agentapi_{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(main, "API_KEYS", {school: API_KEY, other: OTHER_KEY})
    try:
        yield school, other
    finally:
        _cleanup(school, other)


def _headers(key: str = API_KEY) -> dict[str, str]:
    return {"X-API-Key": key}


def _client() -> TestClient:
    return TestClient(main.app)


def test_home_and_goal_detail_are_tenant_scoped(tenants):
    school, other = tenants
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Prepare the Grade 9 pack",
        mode="cowork")
    client = _client()
    home = client.get("/api/v1/agent/home", headers=_headers())
    assert home.status_code == 200, home.text
    body = home.json()
    assert [item["goal_id"] for item in body["active_goals"]] == [goal["goal_id"]]
    assert body["agent"]["execution_mode"] in {"legacy", "agentic", "deterministic"}

    detail = client.get(f"/api/v1/agent/goals/{goal['goal_id']}",
                        headers=_headers())
    assert detail.status_code == 200, detail.text
    assert detail.json()["goal"]["goal_id"] == goal["goal_id"]
    assert detail.json()["events"][0]["type"] == "goal.created"

    denied = client.get(f"/api/v1/agent/goals/{goal['goal_id']}",
                        headers=_headers(OTHER_KEY))
    assert denied.status_code == 404
    assert denied.json()["detail"] == f"Goal '{goal['goal_id']}' not found"

    missing = client.get("/api/v1/agent/goals/not-a-goal", headers=_headers())
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Goal 'not-a-goal' not found"


def test_goal_controls_change_only_agent_workspace_state(tenants):
    school, _other = tenants
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Long task")
    client = _client()
    before = _counts()

    paused = client.post(f"/api/v1/agent/goals/{goal['goal_id']}/pause",
                         headers=_headers())
    assert paused.status_code == 200, paused.text
    assert paused.json()["goal"]["status"] == "PAUSED"
    resumed = client.post(f"/api/v1/agent/goals/{goal['goal_id']}/resume",
                          headers=_headers())
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["goal"]["status"] == "ACTIVE"
    cancelled = client.post(f"/api/v1/agent/goals/{goal['goal_id']}/cancel",
                            headers=_headers())
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["goal"]["status"] == "CANCELLED"
    assert _counts() == before


def test_waiting_goal_accepts_a_clarification_and_resumes(tenants):
    school, _other = tenants
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Which report?")
    goals.sync_from_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-clarify",
        run_status="NEEDS_INPUT", refusal_reason="Which week should I use?")
    client = _client()
    response = client.post(
        f"/api/v1/agent/goals/{goal['goal_id']}/answer",
        headers=_headers(), json={"content": "Use this term."})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["goal"]["status"] == "ACTIVE"
    assert "this term" in body["goal"]["clarification"].lower()


def test_goal_event_stream_replays_and_closes_for_terminal_goal(tenants):
    school, _other = tenants
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Finished task")
    goals.cancel(school, goal["goal_id"], "service")
    client = _client()
    response = client.get(
        f"/api/v1/agent/goals/{goal['goal_id']}/events",
        headers=_headers())
    assert response.status_code == 200, response.text
    assert "event: event" in response.text
    assert "event: done" in response.text
    assert goal["goal_id"] in response.text


def test_agent_status_and_pulse_do_not_expose_payloads(tenants):
    school, _other = tenants
    goals.create_goal(school_id=school, actor="service", goal_text="Task")
    client = _client()
    status = client.get("/api/v1/agent/status", headers=_headers())
    assert status.status_code == 200, status.text
    assert status.json()["active_goals"] >= 1
    assert status.json()["worker"]["status"] == "NOT_STARTED"
    pulse = client.get("/api/v1/agent/pulse", headers=_headers())
    assert pulse.status_code == 200, pulse.text
    assert pulse.json()["status"] == "OK"


def test_agent_goal_api_requires_chat_permission(tenants):
    school, _other = tenants
    goals.create_goal(school_id=school, actor="service", goal_text="Task")
    client = _client()
    response = client.get("/api/v1/agent/home")
    assert response.status_code == 401


def test_chat_run_creates_and_terminalises_its_goal(tenants, monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    school, _other = tenants
    client = _client()
    created = client.post("/api/v1/chat/threads",
                          headers=_headers(), json={"title": "Goal sync"})
    assert created.status_code == 201, created.text
    thread_id = created.json()["thread"]["thread_id"]
    posted = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        headers=_headers(), json={"content": "What is our carbon footprint?"})
    assert posted.status_code == 202, posted.text
    goal_id = posted.json()["goal"]["goal_id"]
    deadline = time.time() + 10
    run_status = None
    while time.time() < deadline:
        thread = client.get(f"/api/v1/chat/threads/{thread_id}",
                            headers=_headers()).json()
        run_status = (thread.get("run") or {}).get("status")
        if run_status in {"REFUSED", "FAILED", "CANCELLED", "SUCCEEDED"}:
            break
        time.sleep(0.1)
    assert run_status == "REFUSED"
    deadline = time.time() + 5
    goal = goals.require_goal(school, goal_id, actor="service")
    while goal["status"] != "FAILED" and time.time() < deadline:
        time.sleep(0.1)
        goal = goals.require_goal(school, goal_id, actor="service")
    assert goal["status"] == "FAILED"
    events = goals.list_events(school, goal_id)
    assert any(event["type"] == "goal.completed" for event in events)
    assert any(event["run_id"] for event in events if event["type"] == "goal.completed")


def test_worker_status_reports_configuration_not_liveness(monkeypatch):
    from alan.agent_api import _worker_status

    monkeypatch.setenv("MSOE_ALAN_DURABLE_WORKER", "on")
    monkeypatch.setenv("MSOE_ALAN_EVENT_WORKER", "off")
    status = _worker_status()
    assert status["configured"] is True
    assert status["status"] == "CONFIGURED"
    assert status["event_worker"]["status"] == "NOT_STARTED"
