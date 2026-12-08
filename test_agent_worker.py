"""Durable worker leases and long-horizon goal resume."""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import psycopg2
import pytest

import main
from agent import trace
from agent.agentic_loop import AgenticPlanner
from agent.schema import AgentServices
from alan import chat_service, goals
from alan.ddl import PG_CONFIG, ensure_schema
from alan.durable_worker import DurableWorker


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _cleanup(school: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ("agent_goals", "agent_steps", "agent_runs",
                          "chat_messages", "chat_threads", "students"):
                cur.execute(f"DELETE FROM {table} WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def tenant():
    ensure_schema()
    school = f"worker_{uuid.uuid4().hex[:10]}"
    yield school
    _cleanup(school)


def _student(school: str) -> None:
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
                VALUES (%s,%s,'Worker','Probe','F',7,'British',
                        'Worker School','Dubai','UAE','Synthetic Parent',
                        'worker.parent@example.test','+971500000177',
                        'up_to_date',DATE '2025-09-01',TRUE)
                """,
                (school, f"WORKER-{school[-6:]}"),
            )
        conn.commit()
    finally:
        conn.close()


def test_goal_lease_is_exclusive_and_releasable(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Durable claim",
        session_role="service")
    first = goals.claim_next_goal("worker-a", lease_seconds=60, school_id=school)
    assert first and first["goal_id"] == goal["goal_id"]
    assert goals.claim_next_goal("worker-b", lease_seconds=60, school_id=school) is None
    assert goals.heartbeat_goal(school, goal["goal_id"], "worker-a", 60) is True
    assert goals.release_goal(school, goal["goal_id"], "worker-a") is True
    second = goals.claim_next_goal("worker-b", lease_seconds=60, school_id=school)
    assert second and second["goal_id"] == goal["goal_id"]
    goals.release_goal(school, goal["goal_id"], "worker-b")


def test_expired_lease_is_recovered(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Recover me")
    claimed = goals.claim_next_goal("worker-a", lease_seconds=60, school_id=school)
    assert claimed
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_goals SET lease_expires_at = NOW() - "
                "INTERVAL '1 minute' WHERE school_id=%s AND goal_id=%s",
                (school, goal["goal_id"]),
            )
        conn.commit()
    finally:
        conn.close()
    recovered = goals.recover_expired_goals("worker-b", school_id=school)
    assert any(item["goal_id"] == goal["goal_id"] for item in recovered)
    assert goals.claim_next_goal("worker-b", lease_seconds=60, school_id=school)["goal_id"] == (
        goal["goal_id"])


def test_lost_lease_cannot_finalize_the_goal(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Fenced completion")
    claimed = goals.claim_next_goal("worker-a", lease_seconds=60, school_id=school)
    assert claimed
    goals.attach_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-fenced",
        lease_owner="worker-a", expected_version=int(claimed["version"]))
    current = goals.require_goal(school, goal["goal_id"])
    with pytest.raises(goals.GoalError):
        goals.sync_from_run(
            school_id=school, goal_id=goal["goal_id"], run_id="run-fenced",
            run_status="SUCCEEDED", answer="stale worker result",
            lease_owner="worker-b", expected_version=current["version"])
    assert goals.require_goal(school, goal["goal_id"])["status"] == "ACTIVE"


def test_worker_without_permissions_fails_the_goal_instead_of_looping(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="teacher", goal_text="No permission",
        session_role="teacher", permissions=[])
    worker = DurableWorker(
        lambda: main._agent_services(), worker_id="worker-denied",
        lease_seconds=60)
    result = worker.run_once(school_id=school)
    assert result["claimed"] is True
    assert result["result"]["status"] == "FAILED"
    assert goals.require_goal(school, goal["goal_id"])["status"] == "FAILED"


def test_permission_revocation_is_intersected_on_resume(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="teacher_1", goal_text="Resume safely",
        session_role="teacher",
        permissions=["dashboard", "clinic", "approvals"])
    identity = goals.load_execution_identity(school, goal["goal_id"])
    assert identity["role"] == "teacher"
    assert "dashboard" in identity["permissions"]
    assert "clinic" not in identity["permissions"]
    assert "approvals" not in identity["permissions"]


class FakeLLM:
    has_api_key = True
    external_allowed = True

    def __init__(self):
        self.calls = 0

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        self.calls += 1
        plan = {
            "version": 1,
            "revision_reason": None,
            "tasks": [{
                "id": "roster", "title": "Read the roster",
                "status": "completed" if self.calls > 1 else "active",
                "depends_on": [],
            }],
        }
        if self.calls == 1:
            return {
                "public_summary": "Reading the Grade 7 roster.",
                "plan": plan,
                "action": {
                    "kind": "tool", "name": "roster.query",
                    "args": {"grades": [7]}, "call_id": "roster-1",
                },
            }
        return {
            "public_summary": "The roster read is complete.",
            "plan": plan,
            "action": {
                "kind": "finish",
                "result": {
                    "completion": "complete",
                    "answer": "Grade 7 has 1 active student.",
                    "findings": [{"text": "One active Grade 7 student.",
                                  "evidence_ids": ["roster:7"]}],
                    "interpretations": [],
                    "recommendations": [],
                    "assumptions": [],
                    "gaps": [],
                    "artifact_ids": [],
                    "proposal_ids": [],
                    "follow_ups": [],
                },
            },
        }


def test_worker_executes_a_goal_and_syncs_it(tenant, monkeypatch):
    school = tenant
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    _student(school)
    thread = chat_service.create_thread(school, "worker_actor", "Durable run")
    goal = goals.create_goal(
        school_id=school, actor="worker_actor", goal_text="Check Grade 7",
        thread_id=thread["thread_id"], mode="cowork",
        session_role="service")
    llm = FakeLLM()
    services = AgentServices(
        pg_cursor=main.get_pg_cursor,
        neo4j_session=main.neo4j_session,
        approval_store=main.approval_store,
        outbox=main.action_outbox_store,
        llm=llm,
        graph=main.GRAPH_BACKEND,
    )
    worker = DurableWorker(
        lambda: services, worker_id="worker-test", lease_seconds=60)
    result = worker.run_once(school_id=school)
    assert result["claimed"] is True, result
    run = result["result"]
    assert run["status"] == "SUCCEEDED", (run.get("refusal_reason"), run)
    loaded = goals.require_goal(school, goal["goal_id"], actor="worker_actor")
    assert loaded["status"] == "SUCCEEDED"
    assert loaded["active_run_id"] is None
    messages = chat_service.list_messages(thread["thread_id"], school)
    assert any(message["role"] == "assistant" for message in messages)
    assert goals.get_goal(school, goal["goal_id"])["lease_owner"] is None


def test_resume_state_replays_bounded_observations_and_evidence(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Resume checkpoint",
        session_role="service")
    trace.start_run(
        "resume-run", school, "service", "service", "Resume checkpoint",
        trace.goal_digest("Resume checkpoint"), "agentic",
        max_steps=4, max_llm_calls=4, deadline_s=30,
        goal_id=goal["goal_id"])
    trace.record_step(
        "resume-run", school, 1, "ACT", "roster.query", {"grades": [7]},
        "digest-roster", "EXECUTED",
        observation={"summary": "Grade 7 has 1 active student.",
                     "student_count": 1},
        evidence=[{"id": "roster:7", "kind": "roster_count",
                   "student_count": 1}])
    resume = trace.load_goal_resume_state(school, goal["goal_id"])
    assert resume["steps_replayed"] == 1
    assert resume["history"][0]["tool"] == "roster.query"
    assert resume["evidence"][0]["id"] == "roster:7"
    assert ("roster.query", "digest-roster") in resume["seen_calls"]


def test_retryable_budget_failure_reschedules_but_a_chat_goal_fails(tenant):
    school = tenant
    cowork = goals.create_goal(
        school_id=school, actor="service", goal_text="Long cowork",
        mode="cowork", session_role="service")
    resumed = goals.sync_from_run(
        school_id=school, goal_id=cowork["goal_id"], run_id="budget-run-1",
        run_status="BUDGET_EXCEEDED", refusal_reason="wake budget",
        refusal_code="BUDGET_LLM_CALLS", allow_retry=True)
    assert resumed["status"] == "ACTIVE"
    assert resumed["wake_at"] is not None
    assert resumed["wakes_used"] == 1

    chat = goals.create_goal(
        school_id=school, actor="service", goal_text="Short chat",
        mode="chat", session_role="service")
    failed = goals.sync_from_run(
        school_id=school, goal_id=chat["goal_id"], run_id="budget-run-2",
        run_status="BUDGET_EXCEEDED", refusal_reason="wake budget",
        allow_retry=False)
    assert failed["status"] == "FAILED"


def test_wake_limit_stops_an_endless_retry_loop(tenant):
    school = tenant
    goal = goals.create_goal(
        school_id=school, actor="service", goal_text="Bounded wakes",
        mode="cowork", session_role="service", budget={"max_wakes": 1})
    result = goals.sync_from_run(
        school_id=school, goal_id=goal["goal_id"], run_id="budget-run-3",
        run_status="BUDGET_EXCEEDED", refusal_reason="wake budget",
        refusal_code="BUDGET_LLM_CALLS", allow_retry=True)
    assert result["status"] == "FAILED"
    assert result["wakes_used"] == 1


def test_worker_recovery_is_scoped_to_its_school(tenant):
    """A school-scoped worker must not clear another tenant's lease."""
    school = tenant
    other = f"worker_{uuid.uuid4().hex[:10]}"
    try:
        mine = goals.create_goal(
            school_id=school, actor="service", goal_text="Mine")
        theirs = goals.create_goal(
            school_id=other, actor="service", goal_text="Theirs")
        assert goals.claim_next_goal("worker-a", lease_seconds=60,
                                     school_id=school)
        assert goals.claim_next_goal("worker-a", lease_seconds=60,
                                     school_id=other)
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE agent_goals SET lease_expires_at = NOW() - "
                    "INTERVAL '1 minute' WHERE goal_id = ANY(%s)",
                    ([mine["goal_id"], theirs["goal_id"]],),
                )
            conn.commit()
        finally:
            conn.close()

        worker = DurableWorker(lambda: None, worker_id="worker-b")
        recovered = worker.recover(school_id=school)

        assert [item["goal_id"] for item in recovered] == [mine["goal_id"]]
        still_theirs = goals.get_goal(other, theirs["goal_id"])
        assert still_theirs["lease_owner"] == "worker-a"
        assert still_theirs["lease_expires_at"] is not None
    finally:
        _cleanup(other)
