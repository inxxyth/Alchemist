"""ALAN-1 Day 2 — chat spine, cancel, SSE replay and the read-only guarantee.

These tests exercise the real PostgreSQL path through ``main.app`` (the same
TestClient pattern as ``test_attendance_api.py``).  Every student row is
synthetic; no real parent contact, EID or school record is used.

The invariants under test:

* a thread is scoped to the authenticated school **and** person;
* one run per thread is a database guarantee;
* cancel reaches ``CANCELLED`` and never rewrites a terminal answer;
* the SSE stream replays from persisted rows without duplicating a message;
* a Day 2 answer carries evidence pills or a typed refusal — never a bare
  paragraph, and never an approval or outbox row.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import main
import policy_pack
from agent import trace
from agent.tools import TOOLS
from alan import chat_service, concierge, goals as goal_service
from alan.constants import EVENT_CHAT
from alan.ddl import ALAN_DDL, PG_CONFIG

API_KEY = "alan-chat-test-key"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_alan_chat_{uuid.uuid4().hex[:10]}"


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
    """``action_outbox`` has no school column; scope it through the approvals."""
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


def _seed_students(school_id: str, grade: int, count: int = 3) -> list[int]:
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
                     "Synthetic", f"Student{index}", "F", date(2013, 1, 1),
                     grade, "CBSE", "Synthetic Test School", "Dubai", "UAE",
                     "Synthetic Parent", "parent@example.test",
                     "+971 50 000 0000", "up_to_date", date(2022, 9, 1)),
                )
                ids.append(int(cur.fetchone()[0]))
        conn.commit()
    finally:
        conn.close()
    return ids


def _seed_absences(school_id: str, student_id: int,
                   days: list[date]) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for day in days:
                cur.execute(
                    """
                    INSERT INTO attendance_logs
                        (student_id, school_id, attendance_date, status)
                    VALUES (%s, %s, %s, 'absent')
                    """,
                    (student_id, school_id, day),
                )
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            # Goals own a nullable FK to the thread. Remove them first so the
            # chat-thread delete never races a background goal sync through the
            # ON DELETE SET NULL path.
            for table in ("agent_goals", "chat_messages", "agent_steps",
                          "agent_runs", "chat_threads", "attendance_logs",
                          "students"):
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
        chat_service._REGISTRY.clear()


def _headers() -> dict[str, str]:
    return {"X-API-Key": API_KEY}


def _client() -> TestClient:
    return TestClient(main.app)


def _create_thread(client: TestClient, title: str = "Test thread") -> str:
    response = client.post("/api/v1/chat/threads", json={"title": title},
                           headers=_headers())
    assert response.status_code == 201, response.text
    return response.json()["thread"]["thread_id"]


def _wait_for_answer(client: TestClient, thread_id: str,
                     assistant_count: int = 1,
                     timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    body: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/chat/threads/{thread_id}",
                              headers=_headers())
        assert response.status_code == 200, response.text
        body = response.json()
        answers = [m for m in body["messages"] if m["role"] == "assistant"]
        if len(answers) >= assistant_count:
            return body
        time.sleep(0.1)
    pytest.fail(f"no assistant answer for {thread_id}: {json.dumps(body)[:600]}")


def _ask(client: TestClient, thread_id: str, content: str) -> dict:
    response = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        json={"content": content}, headers=_headers(),
    )
    assert response.status_code == 202, response.text
    return response.json()


def _answers(body: dict) -> list[dict]:
    return [m for m in body["messages"] if m["role"] == "assistant"]


def _pills(answer: dict, kind: str) -> list[dict]:
    return [p for p in answer["evidence"] if p.get("kind") == kind]


def _blocks(answer: dict, kind: str) -> list[dict]:
    return [b for b in answer.get("blocks", []) if b.get("kind") == kind]


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def test_schema_forbids_a_second_active_run_and_accepts_cancelled(school) -> None:
    thread_id = uuid.uuid4().hex[:24]
    first = uuid.uuid4().hex[:24]
    second = uuid.uuid4().hex[:24]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_threads (thread_id, school_id, created_by) "
                "VALUES (%s, %s, %s)",
                (thread_id, school, "service"),
            )
            cur.execute(
                "INSERT INTO agent_runs (run_id, school_id, actor, goal, "
                "goal_digest, status, thread_id) "
                "VALUES (%s, %s, 'service', 'g', 'd', 'RUNNING', %s)",
                (first, school, thread_id),
            )
            with pytest.raises(psycopg2.errors.UniqueViolation):
                cur.execute(
                    "INSERT INTO agent_runs (run_id, school_id, actor, goal, "
                    "goal_digest, status, thread_id) "
                    "VALUES (%s, %s, 'service', 'g', 'd', 'PLANNING', %s)",
                    (second, school, thread_id),
                )
        conn.rollback()

        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_runs (run_id, school_id, actor, goal, "
                "goal_digest, status, thread_id) "
                "VALUES (%s, %s, 'service', 'g', 'd', 'CANCELLED', %s)",
                (second, school, thread_id),
            )
            cur.execute(
                "SELECT status FROM agent_runs WHERE run_id = %s", (second,))
            assert cur.fetchone()[0] == "CANCELLED"
        conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'agent_runs' "
                "AND indexname = 'agent_runs_thread_active_uidx'")
            assert cur.fetchone() is not None
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'chat_messages' AND column_name = 'blocks'")
            assert cur.fetchone() is not None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Scoping
# ---------------------------------------------------------------------------

def test_thread_is_scoped_to_the_authenticated_school_and_person(school) -> None:
    client = _client()
    thread_id = _create_thread(client)

    assert client.get("/api/v1/chat/threads",
                      headers=_headers()).json()["count"] == 1

    other_school = _new_school()
    other_key = "alan-chat-other-key"
    original = dict(main.API_KEYS)
    main.API_KEYS = {**original, other_school: other_key}
    try:
        other = client.get(f"/api/v1/chat/threads/{thread_id}",
                           headers={"X-API-Key": other_key})
        assert other.status_code == 404
        denied = client.post(
            f"/api/v1/chat/threads/{thread_id}/messages",
            json={"content": "How many students are in Grade 7?"},
            headers={"X-API-Key": other_key},
        )
        assert denied.status_code == 404
        denied_events = client.get(
            f"/api/v1/chat/threads/{thread_id}/events",
            headers={"X-API-Key": other_key})
        assert denied_events.status_code == 404
    finally:
        main.API_KEYS = original

    # A colleague in the same school is still not the owner of this thread.
    assert chat_service.get_thread(school, "another-person", thread_id) is None

    # A body-level tenant override is refused and audited, never honoured.
    spoof = client.post(
        "/api/v1/chat/threads", json={"school_id": "school_elsewhere"},
        headers=_headers())
    assert spoof.status_code == 403


# ---------------------------------------------------------------------------
# Answers, evidence and the no-write guarantee
# ---------------------------------------------------------------------------

def test_roster_question_answers_with_evidence_and_starts_nothing(school) -> None:
    _seed_students(school, 7, 3)
    client = _client()
    approvals_before = _count("approval_actions", school)
    outbox_before = _count_outbox(school)

    thread_id = _create_thread(client)
    posted = _ask(client, thread_id, "How many students are in Grade 7?")
    assert posted["run"]["intent"] == "roster"

    body = _wait_for_answer(client, thread_id)
    answer = _answers(body)[0]
    assert "3" in answer["content"]
    assert body["run"]["status"] == "SUCCEEDED"

    roster = _pills(answer, "roster")
    assert len(roster) == 1
    assert roster[0]["source"] == "students"
    assert roster[0]["row_count"] == 3
    assert roster[0]["grade_level"] == 7
    assert roster[0]["query_hash"]
    assert roster[0]["as_of"]
    assert roster[0]["policy_pack_version"].startswith("sha256:")

    metrics = _blocks(answer, "metric")
    assert len(metrics) == 1
    assert metrics[0]["value"] == 3
    assert metrics[0]["unit"] == "students"
    assert metrics[0]["label"] == "Grade 7 students"
    assert metrics[0]["policy_pack_version"].startswith("sha256:")

    assert _count("approval_actions", school) == approvals_before
    assert _count_outbox(school) == outbox_before


def test_attendance_question_cites_a_clause_and_the_pack_version(school) -> None:
    student_ids = _seed_students(school, 7, 1)
    _seed_absences(school, student_ids[0], [date(2026, 9, 7),
                                           date(2026, 9, 14)])
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "attendance for grade 7")

    body = _wait_for_answer(client, thread_id)
    answer = _answers(body)[0]
    assert body["run"]["status"] == "SUCCEEDED"

    policy = _pills(answer, "policy")
    assert policy, answer["evidence"]
    assert policy[0]["clause_id"]
    assert policy[0]["policy_pack_version"].startswith("sha256:")
    assert _pills(answer, "attendance")

    tables = _blocks(answer, "table")
    assert len(tables) == 1
    assert tables[0]["columns"] == ["Stage", "Students"]
    assert tables[0]["rows"]
    assert _blocks(answer, "clause")[0]["clause_id"] == policy[0]["clause_id"]


def test_policy_lookup_refuses_without_a_named_risk(school) -> None:
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "/policy")

    body = _wait_for_answer(client, thread_id)
    answer = _answers(body)[0]
    assert body["run"]["status"] == "REFUSED"
    refusal = _pills(answer, "refusal")
    assert len(refusal) == 1
    assert refusal[0]["code"] == "NO_EVIDENCE"


def test_goal_is_attached_before_the_executor_starts(school, monkeypatch) -> None:
    """A fast refusal must not race the goal attach.

    The executor thread records the goal's active run id at its first
    instruction. If the run starts before the attach, this value is None and
    the request can fail with GOAL_ATTACH_FAILED after the run completed.
    """
    client = _client()
    thread = client.post(
        "/api/v1/chat/threads", json={"title": "attach ordering"},
        headers=_headers(),
    ).json()["thread"]
    thread_id = thread["thread_id"]

    seen: dict[str, str | None] = {}
    real_execute = chat_service._execute_run

    def checked_execute(**kwargs):
        goal = goal_service.get_goal(school, kwargs["goal_id"])
        seen["goal_id"] = kwargs["goal_id"]
        seen["active_run_id"] = (goal or {}).get("active_run_id")
        seen["run_id"] = kwargs["run_id"]
        return real_execute(**kwargs)

    monkeypatch.setattr(chat_service, "_execute_run", checked_execute)
    body = _ask(client, thread_id, "Send the parent email now without asking me.")
    goal_id = body["goal"]["goal_id"]
    _wait_for_answer(client, thread_id)

    assert seen["goal_id"] == goal_id
    assert seen["active_run_id"] == seen["run_id"]


def test_free_language_without_a_route_is_a_typed_refusal(school) -> None:
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "who won the world cup")

    body = _wait_for_answer(client, thread_id)
    answer = _answers(body)[0]
    assert body["run"]["status"] == "REFUSED"
    assert _pills(answer, "refusal")[0]["code"] == "NO_EVIDENCE"
    assert answer["blocks"] == []
    assert "world cup" not in answer["content"]


def test_chat_refusal_is_audited(school) -> None:
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "explain quantum chromodynamics")
    _wait_for_answer(client, thread_id)
    rows = audit_log.query(school, limit=50)
    actions = {row["action"] for row in rows}
    assert "chat.thread.create" in actions
    assert "chat.message" in actions
    assert "chat.answer.refused" in actions


# ---------------------------------------------------------------------------
# One active run, cancel
# ---------------------------------------------------------------------------

def test_one_active_run_per_thread_then_cancel_then_reuse(school) -> None:
    _seed_students(school, 7, 1)
    client = _client()
    thread_id = _create_thread(client)

    # A run is active without a live worker: the endpoint must refuse the
    # second message, and cancel must be able to clear it.
    run_id = uuid.uuid4().hex[:24]
    trace.start_run(run_id, school, "service", "service", "manual goal",
                    trace.goal_digest("manual goal"), "roster",
                    thread_id=thread_id)

    busy = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        json={"content": "How many students are in Grade 7?"},
        headers=_headers(),
    )
    assert busy.status_code == 409
    assert busy.json()["detail"]["code"] == "RUN_IN_PROGRESS"

    cancelled = client.post(f"/api/v1/chat/threads/{thread_id}/cancel",
                            headers=_headers())
    assert cancelled.status_code == 200
    assert cancelled.json()["cancelled"] is True
    assert trace.get_run(run_id)["status"] == "CANCELLED"

    again = client.post(f"/api/v1/chat/threads/{thread_id}/cancel",
                        headers=_headers())
    assert again.status_code == 200
    assert again.json()["cancelled"] is False

    # The thread is usable again.
    _ask(client, thread_id, "How many students are in Grade 7?")
    body = _wait_for_answer(client, thread_id)
    assert body["run"]["status"] == "SUCCEEDED"


def test_cancel_event_stops_the_runtime_before_any_tool(school) -> None:
    import threading
    from agent import AgentRuntime

    event = threading.Event()
    event.set()
    runtime = AgentRuntime(
        services=main._agent_services(),
        school_id=school,
        actor="service",
        role="service",
        permissions=frozenset({"dashboard"}),
        planner=concierge.ReadOnlyPlanner.from_route(
            concierge.route("How many students are in Grade 7?")),
        cancel_event=event,
    )
    result = runtime.run("How many students are in Grade 7?", intent="roster")
    trace.close_thread_connection()
    assert result["status"] == "CANCELLED"
    assert result["steps_used"] == 0


# ---------------------------------------------------------------------------
# SSE replay
# ---------------------------------------------------------------------------

def test_sse_replays_from_rows_without_duplicates(school) -> None:
    _seed_students(school, 7, 2)
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id, "How many students are in Grade 7?")
    body = _wait_for_answer(client, thread_id)
    user_message, answer = body["messages"][0], _answers(body)[0]

    first = client.get(f"/api/v1/chat/threads/{thread_id}/events",
                       headers=_headers())
    assert first.status_code == 200
    assert first.headers["content-type"].startswith("text/event-stream")
    assert "event: reset" in first.text
    assert "event: done" in first.text
    assert answer["message_id"] in first.text

    # Live progress: the streamed run carries the plan and ordered steps, but
    # never the tool args or observations (those stay server-side).
    snapshot = chat_service.events_snapshot(thread_id, school, None)
    assert snapshot["run"]["plan"], snapshot["run"]
    assert snapshot["run"]["steps"], snapshot["run"]
    assert {"step_no", "phase", "tool", "status"} <= set(
        snapshot["run"]["steps"][0])
    # Steps are progress metadata; raw observations never leave the server.
    assert "observation" not in first.text

    # Reconnect from the user message cursor: exactly the assistant message is
    # replayed, and the second identical request is byte-identical.
    after = user_message["created_at"]
    once = client.get(f"/api/v1/chat/threads/{thread_id}/events",
                      params={"after": after}, headers=_headers())
    twice = client.get(f"/api/v1/chat/threads/{thread_id}/events",
                       params={"after": after}, headers=_headers())
    assert once.status_code == 200
    assert once.text == twice.text
    assert once.text.count("event: message") == 1
    assert answer["message_id"] in once.text
    assert user_message["message_id"] not in once.text

    # Reconnecting past the last message sends no message at all.
    latest = client.get(
        f"/api/v1/chat/threads/{thread_id}/events",
        params={"after": answer["created_at"]}, headers=_headers())
    assert latest.text.count("event: message") == 0
    assert "event: done" in latest.text


def test_sse_rejects_a_bad_cursor(school) -> None:
    client = _client()
    thread_id = _create_thread(client)
    response = client.get(f"/api/v1/chat/threads/{thread_id}/events",
                          params={"after": "not-a-date"}, headers=_headers())
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------

def test_overview_counts_real_rows_and_zero_is_a_number(school) -> None:
    client = _client()
    empty = client.get("/api/v1/chat/overview", headers=_headers()).json()
    assert empty["tiles"]["work_today"]["count"] == 0
    assert empty["tiles"]["needs_you"]["count"] == 0
    assert empty["tiles"]["files"]["count"] == 0
    assert empty["tiles"]["hours_returned"]["hours"] == 0.0
    assert empty["as_of"]
    assert empty["policy_pack_version"].startswith("sha256:")
    assert len(empty["week"]) == 7
    assert empty["brief"]["status"] == "NOT_YET"

    _seed_students(school, 7, 1)
    thread_id = _create_thread(client)
    _ask(client, thread_id, "How many students are in Grade 7?")
    _wait_for_answer(client, thread_id)

    after = client.get("/api/v1/chat/overview", headers=_headers()).json()
    assert after["tiles"]["work_today"]["count"] == 1
    assert after["workflows"][0]["workflow"] == "roster"
    assert sum(day["count"] for day in after["week"]) == 1
    # Day 2 creates no approvals and no artifacts: these stay real zeros.
    assert after["tiles"]["needs_you"]["count"] == 0
    assert after["tiles"]["files"]["count"] == 0


# ---------------------------------------------------------------------------
# Read-only structure
# ---------------------------------------------------------------------------

def test_the_concierge_can_only_reach_read_tools() -> None:
    for tool in concierge.READ_TOOLS:
        assert TOOLS[tool].effect == "read", tool
    with pytest.raises(ValueError):
        concierge.ReadOnlyPlanner(
            "x", [concierge.PlanStep("notification.draft", {}, "stage")])
    with pytest.raises(ValueError):
        concierge.ReadOnlyPlanner(
            "x", [concierge.PlanStep("portal.sink", {}, "stage")])


def test_read_permissions_cover_the_day2_read_tools_and_brain_services() -> None:
    required = {TOOLS[tool].permission for tool in concierge.READ_TOOLS}
    assert required <= set(concierge.READ_PERMISSIONS)
    # Alan Brain v2.1 widens chat read access to the service tools; it still
    # cannot admit a propose tool because READ_PERMISSIONS excludes approvals.
    assert {"clinic", "curriculum", "substitutes", "executive"} <= set(
        concierge.READ_PERMISSIONS)


def test_every_concierge_route_is_deterministic() -> None:
    for message in (
        "/roster", "How many students are in Grade 7?",
        "attendance for grade 8", "/policy CHRONIC_ATTENDANCE",
        "who won the world cup",
    ):
        first = concierge.route(message)
        second = concierge.route(message)
        assert first == second
        assert all(step.tool in concierge.READ_TOOLS for step in first.steps)


# ---------------------------------------------------------------------------
# Phase 3 — parallel specialists and workspace state
# ---------------------------------------------------------------------------

def test_broad_goal_dispatches_subagents_and_records_workspace(school) -> None:
    _seed_students(school, 9, 3)
    client = _client()
    thread_id = _create_thread(client)
    _ask(client, thread_id,
         "Prepare the leadership brief across attendance, clinic and staffing.")
    body = _wait_for_answer(client, thread_id)
    run = body["run"]
    assert run["status"] == "SUCCEEDED", json.dumps(run, default=str)[:2000]
    subagents = run.get("subagents") or []
    assert {row["agent_name"] for row in subagents} == {"data", "clinic", "ops"}
    assert all(row["parent_run_id"] == run["run_id"] for row in subagents)
    answer = _answers(body)[-1]
    assert answer["evidence"]
    # The specialist probes are all reads: no approval and no outbox row.
    assert _count("approval_actions", school) == 0
    assert _count_outbox(school) == 0


def test_awaiting_human_answer_carries_the_proposal_not_a_day2_pill() -> None:
    text = chat_service._answer_text({
        "status": "AWAITING_HUMAN",
        "outcome": {"answer": "Staged approval ACT-00042; nothing sent."},
    })
    assert "ACT-00042" in text
    assert "Day 2" not in text
