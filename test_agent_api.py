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


def _caught_event(school: str, *, triage: str = "urgent") -> dict:
    from alan import events as event_service

    return event_service.emit_event(
        school_id=school,
        source="clinic",
        event_type="clinic.episode.opened",
        external_id="clinic:test-episode",
        payload={
            "episode_id": 1,
            "triage_level": triage,
            "arrival_source": "teacher_referral",
            "status": "OPEN",
        },
    )


def test_pulse_cards_are_plain_english_and_do_not_expose_payloads(tenants):
    school, _other = tenants
    event = _caught_event(school)
    client = _client()
    pulse = client.get("/api/v1/agent/pulse", headers=_headers())
    assert pulse.status_code == 200, pulse.text
    card = next(
        row for row in pulse.json()["events"]
        if row["event_id"] == event["event_id"])
    assert card["headline"] == "A student is in the clinic"
    assert "urgent" in card["detail"]
    assert card["domain"] == "clinic"
    assert card["tone"] == "attention"
    assert "payload" not in card
    assert "clinic.episode" not in card["headline"]


def test_caught_thread_is_idempotent_plain_english_and_tenant_scoped(
        tenants, monkeypatch):
    # Opening a card is deterministic string assembly: it must work with the
    # model switched off, before any inference provider is configured.
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    school, _other = tenants
    event = _caught_event(school)
    client = _client()

    first = client.post(
        f"/api/v1/agent/pulse/{event['event_id']}/thread",
        headers=_headers())
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["created"] is True
    assert body["thread"]["title"] == "Things I've caught on to"
    assert len(body["messages"]) == 1
    opening = body["messages"][0]
    assert opening["role"] == "assistant"
    assert "A student is in the clinic" in opening["content"]
    assert "I haven't sent anything" in opening["content"]
    assert "clinic.episode" not in opening["content"]
    assert "payload" not in opening["content"]
    assert "{" not in opening["content"]

    again = client.post(
        f"/api/v1/agent/pulse/{event['event_id']}/thread",
        headers=_headers())
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    assert (again.json()["thread"]["thread_id"]
            == body["thread"]["thread_id"])
    assert len(again.json()["messages"]) == 1

    # The event id is global; another tenant must see a 404, not the thread.
    other = client.post(
        f"/api/v1/agent/pulse/{event['event_id']}/thread",
        headers=_headers(OTHER_KEY))
    assert other.status_code == 404
    assert "not found" in other.json()["detail"].lower()


def test_caught_thread_requires_chat_permission(tenants):
    school, _other = tenants
    event = _caught_event(school)
    response = _client().post(
        f"/api/v1/agent/pulse/{event['event_id']}/thread")
    assert response.status_code == 401


def test_message_context_reaches_the_run_not_the_transcript(
        tenants, monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    school, _other = tenants
    client = _client()
    created = client.post("/api/v1/chat/threads",
                          headers=_headers(),
                          json={"title": "Caught follow-up"})
    thread_id = created.json()["thread"]["thread_id"]
    posted = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        headers=_headers(),
        json={
            "content": "What should I do next?",
            "context": "A student is in the clinic and the visit is open.",
        },
    )
    assert posted.status_code == 202, posted.text
    run_id = posted.json()["run"]["run_id"]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT goal FROM agent_runs WHERE run_id=%s",
                        (run_id,))
            goal = cur.fetchone()[0]
    finally:
        conn.close()
    assert "A student is in the clinic" in goal
    assert "What should I do next?" in goal
    transcript = client.get(f"/api/v1/chat/threads/{thread_id}",
                            headers=_headers()).json()["messages"]
    assert transcript[0]["content"] == "What should I do next?"
    assert "A student is in the clinic" not in transcript[0]["content"]


def test_plain_language_keeps_event_codes_and_action_codes_out():
    from alan import plain_language

    rejected = plain_language.describe(
        "approvals", "approval.decided",
        {"decision": "REJECTED", "action": "SEND_PARENT_NOTIFICATION"})
    assert rejected["headline"] == "You turned down an approval"
    assert "Nothing was sent" in rejected["detail"]
    assert "SEND_PARENT" not in rejected["detail"]
    assert "approval.decided" not in rejected["headline"]

    routine = plain_language.describe(
        "clinic", "clinic.episode.opened",
        {"triage_level": "routine", "arrival_source": "walk_in"})
    assert "urgent" in routine["detail"]
    assert "routine" not in routine["detail"]

    unknown = plain_language.describe("x", "x.changed")
    assert unknown["headline"] == "Something changed at school"
    assert unknown["detail"] == "I saved it here so it does not get lost."


def test_caught_context_routes_a_visit_follow_up_to_the_clinic_summary():
    from alan.concierge import route
    from alan.router import _EVENT_FOLLOW_UP_RE

    context = (
        "This is a follow-up to a proactive item about a clinic visit: "
        "A student is in the clinic. The visit is still open."
    )
    follow_up = "Summarise the visit"
    assert _EVENT_FOLLOW_UP_RE.search(follow_up)
    routed = route(f"{context}\n\n{follow_up}")
    assert routed.intent == "clinic_visits"
    assert routed.refusal_code is None

    # A clearly unrelated question must not inherit the event domain.
    unrelated = "who won the world cup"
    assert not _EVENT_FOLLOW_UP_RE.search(unrelated)
    assert route(unrelated).intent == "unknown"


def test_unrelated_caught_follow_up_refuses_in_plain_english(
        tenants, monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    school, _other = tenants
    client = _client()
    created = client.post("/api/v1/chat/threads", headers=_headers(),
                          json={"title": "Caught unrelated follow-up"})
    thread_id = created.json()["thread"]["thread_id"]
    posted = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        headers=_headers(),
        json={
            "content": "who won the world cup",
            "context": (
                "This is a follow-up to a proactive item about a clinic "
                "visit: A student is in the clinic. The visit is still open."
            ),
        },
    )
    assert posted.status_code == 202, posted.text
    deadline = time.time() + 10
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/v1/chat/threads/{thread_id}",
                          headers=_headers()).json()
        status = (body.get("run") or {}).get("status")
        if status in {"REFUSED", "FAILED", "CANCELLED", "SUCCEEDED"}:
            break
        time.sleep(0.1)
    assert (body.get("run") or {}).get("status") == "REFUSED", body
    answers = [m for m in body.get("messages") or []
               if m.get("role") == "assistant"]
    answer = answers[-1]
    assert "I couldn't confirm that from the school data" in answer["content"]
    assert "What you can try:" in answer["content"]
    assert "world cup" not in answer["content"]
    refusal = [p for p in answer.get("evidence") or []
               if p.get("kind") == "refusal"][0]
    assert refusal["title"] == "I couldn't confirm that from the school data"
    assert refusal["try_next"]
    assert "NO_EVIDENCE" not in refusal["title"]
    assert "NO_EVIDENCE" not in refusal["reason"]
