"""Durable Alan goals and safe run-event ledger."""

from __future__ import annotations

import uuid

import psycopg2
import pytest

from alan import goals
from alan.ddl import PG_CONFIG, ensure_schema


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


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
def tenant():
    ensure_schema()
    school = f"goals_{uuid.uuid4().hex[:10]}"
    actor = "goal_test"
    yield school, actor
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM agent_goals WHERE school_id=%s", (school,))
            cur.execute("DELETE FROM agent_events WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


def test_create_goal_is_tenant_scoped_and_scrubs_text(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor,
        goal_text="Investigate parent@example.test and Grade 9",
        mode="cowork",
    )
    assert goal["status"] == "ACTIVE"
    assert goal["mode"] == "cowork"
    assert goal["goal_id"]
    assert "parent@example.test" not in goal["goal_text"]
    assert goals.get_goal(school, goal["goal_id"], actor=actor)["goal_id"] == goal["goal_id"]
    assert goals.get_goal("other-school", goal["goal_id"], actor=actor) is None
    with pytest.raises(goals.GoalNotFound):
        goals.require_goal("other-school", goal["goal_id"], actor=actor)
    with pytest.raises(goals.GoalNotFound):
        goals.require_goal(school, goal["goal_id"], actor="another-person")


def test_goal_event_is_idempotent_and_resume_cursor_works(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Prepare the inspection pack")
    first = goals.record_event(
        school_id=school, goal_id=goal["goal_id"], event_type="tool.called",
        event_key="tool-1", summary="Reading roster.", status="ACTIVE")
    again = goals.record_event(
        school_id=school, goal_id=goal["goal_id"], event_type="tool.called",
        event_key="tool-1", summary="Reading roster.", status="ACTIVE")
    assert first["seq"] == again["seq"]
    events = goals.list_events(school, goal["goal_id"])
    assert len(events) == 2  # goal.created + tool.called
    assert [event["seq"] for event in events] == sorted(
        event["seq"] for event in events)
    assert goals.list_events(school, goal["goal_id"], after_seq=first["seq"]) == []
    with pytest.raises(goals.GoalNotFound):
        goals.list_events("other-school", goal["goal_id"])


def test_goal_status_transitions_are_auditable_and_terminal(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Plan next week")
    paused = goals.pause(school, goal["goal_id"], actor)
    assert paused["status"] == "PAUSED"
    resumed = goals.resume(school, goal["goal_id"], actor)
    assert resumed["status"] == "ACTIVE"
    cancelled = goals.cancel(school, goal["goal_id"], actor)
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["completed_at"]
    with pytest.raises(goals.GoalError):
        goals.resume(school, goal["goal_id"], actor)
    event_types = [event["type"] for event in goals.list_events(
        school, goal["goal_id"])]
    assert "goal.status_changed" in event_types
    assert "goal.completed" in event_types


def test_idempotency_key_returns_the_same_goal(tenant):
    school, actor = tenant
    first = goals.create_goal(
        school_id=school, actor=actor, goal_text="One objective",
        idempotency_key="goal-key-1")
    second = goals.create_goal(
        school_id=school, actor=actor, goal_text="A retry",
        idempotency_key="goal-key-1")
    assert first["goal_id"] == second["goal_id"]
    assert second["goal_text"] == "One objective"


def test_sync_from_run_maps_run_status_to_goal(tenant):
    school, actor = tenant
    success = goals.create_goal(
        school_id=school, actor=actor, goal_text="Produce brief")
    synced = goals.sync_from_run(
        school_id=school, goal_id=success["goal_id"], run_id="run-success",
        run_status="SUCCEEDED", answer="The brief is ready.",
        evidence_refs=[{"kind": "roster"}],
        plan=[{"title": "Read roster", "status": "completed"}],
        plan_version=2,
    )
    assert synced["status"] == "SUCCEEDED"
    assert synced["plan_version"] == 2
    assert synced["active_run_id"] is None

    waiting = goals.create_goal(
        school_id=school, actor=actor, goal_text="Stage a message")
    synced = goals.sync_from_run(
        school_id=school, goal_id=waiting["goal_id"], run_id="run-waiting",
        run_status="AWAITING_HUMAN", answer="Proposal staged.",
    )
    assert synced["status"] == "WAITING_APPROVAL"

    failed = goals.create_goal(
        school_id=school, actor=actor, goal_text="Impossible request")
    synced = goals.sync_from_run(
        school_id=school, goal_id=failed["goal_id"], run_id="run-refused",
        run_status="REFUSED", refusal_reason="No admissible evidence.")
    assert synced["status"] == "FAILED"


def test_home_is_actor_scoped_and_goal_operations_do_not_stage_actions(tenant):
    school, actor = tenant
    before = _counts()
    first = goals.create_goal(
        school_id=school, actor=actor, goal_text="My goal")
    goals.create_goal(
        school_id=school, actor="someone_else", goal_text="Their goal")
    payload = goals.home(school, actor)
    assert {item["goal_id"] for item in payload["active_goals"]} == {
        first["goal_id"]}
    goals.pause(school, first["goal_id"], actor)
    assert _counts() == before


def test_attach_run_and_cross_school_goal_is_not_found(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Durable work")
    attached = goals.attach_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-1", actor=actor)
    assert attached["active_run_id"] == "run-1"
    assert attached["status"] == "ACTIVE"
    assert goals.get_goal("other-school", goal["goal_id"]) is None


def test_chat_attach_leases_the_goal_and_blocks_the_durable_worker(tenant):
    """A chat-owned run must not be stolen or 'recovered' by the worker.

    Chat runs do not heartbeat, so the goal needs a short lease at attach time.
    The recovery pass may only touch goals that actually hold a lease; otherwise
    every live chat is mistaken for an expired worker.
    """
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Investigate Grade 9")
    attached = goals.attach_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-chat-1",
        actor=actor)
    assert attached["lease_owner"] == "chat"
    assert attached["lease_expires_at"] is not None
    assert attached["active_run_id"] == "run-chat-1"

    assert goals.recover_expired_goals("worker-1", school_id=school) == []
    assert goals.claim_next_goal("worker-1", school_id=school) is None

    finished = goals.sync_from_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-chat-1",
        run_status="SUCCEEDED", answer="Done.")
    assert finished["lease_owner"] is None
    assert finished["lease_expires_at"] is None
    assert finished["status"] == "SUCCEEDED"


def test_recover_expired_goals_still_recovers_a_dead_worker_lease(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Long investigation")
    claimed = goals.claim_next_goal("worker-1", school_id=school)
    assert claimed["goal_id"] == goal["goal_id"]
    goals.attach_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-worker-1",
        actor=actor, lease_owner="worker-1",
        expected_version=int(claimed["version"]))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_goals SET lease_expires_at = "
                "NOW() - INTERVAL '1 minute' WHERE goal_id=%s",
                (goal["goal_id"],),
            )
        conn.commit()
    finally:
        conn.close()
    recovered = goals.recover_expired_goals("worker-2", school_id=school)
    assert [row["goal_id"] for row in recovered] == [goal["goal_id"]]
    assert recovered[0]["active_run_id"] == "run-worker-1"
    refreshed = goals.get_goal(school, goal["goal_id"], actor=actor)
    assert refreshed["active_run_id"] is None
    assert refreshed["lease_owner"] is None


def test_cancel_clears_the_active_run_and_lease(tenant):
    school, actor = tenant
    goal = goals.create_goal(
        school_id=school, actor=actor, goal_text="Cancel me cleanly")
    goals.attach_run(
        school_id=school, goal_id=goal["goal_id"], run_id="run-cancel-1",
        actor=actor)
    cancelled = goals.cancel(school, goal["goal_id"], actor=actor)
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["active_run_id"] is None
    assert cancelled["lease_owner"] is None
    assert cancelled["lease_expires_at"] is None


def test_terminal_goal_does_not_consume_a_concurrency_slot(tenant, monkeypatch):
    """Legacy orphaned terminal goals must never block a live goal.

    Cancellation now clears the run/lease, but rows written before that fix
    (or by a crashed finalizer) can still carry an active_run_id. The claim
    query must ignore terminal goals when enforcing per-school concurrency.
    """
    school, actor = tenant
    orphan = goals.create_goal(
        school_id=school, actor=actor, goal_text="Old cancelled goal")
    live = goals.create_goal(
        school_id=school, actor=actor, goal_text="Live investigation")
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_goals SET status='CANCELLED', "
                "active_run_id='run-orphan', lease_owner='dead-worker', "
                "lease_expires_at=NOW() + INTERVAL '1 hour' "
                "WHERE goal_id=%s",
                (orphan["goal_id"],),
            )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setenv("MSOE_ALAN_WORKER_CONCURRENCY", "1")
    claimed = goals.claim_next_goal("worker-1", school_id=school)
    assert claimed is not None
    assert claimed["goal_id"] == live["goal_id"]
