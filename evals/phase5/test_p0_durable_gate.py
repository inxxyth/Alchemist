"""Phase 0 durability proof: PostgreSQL-backed Gate across process restarts.

Synthetic tenants and values only. Uses the ephemeral Postgres fixture; no
network, no real PII and no secrets in logs or assertions.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

import psycopg
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.db import tenant_cursor
from app.durable_gate import (
    PgApprovalService,
    PgAuditLog,
    PgOutboxDispatcher,
)
from app.errors import ApiError, error_payload
from app.repositories import EnterpriseRepositories, verify_audit_chain
from app.routes_gate import build_gate_router
from evals.phase0.helpers import Clock, RecordingHandler, SECRET
from evals.synthetic import AS_OF
from gate.approvals import ApprovalStatus
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.outbox import OutboxStatus

SYN_SECRET = "phase0-durable-gate-synthetic-signing-secret-0123456789"
CSRF_HEADER = "X-CSRF-Token"
REQUEST_ID = "req_p0_durable_gate"


def _seed_tenant(dsn: str, prefix: str) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    group_id = f"grp-{prefix}-{suffix}"
    school_id = f"sch-{prefix}-{suffix}"
    with psycopg.connect(dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
                (group_id, f"Synthetic durable group {prefix}"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
                (school_id, group_id, f"Synthetic durable school {prefix}"),
            )
    return group_id, school_id


def _actor(
    group_id: str,
    school_id: str,
    *,
    roles: tuple[str, ...] = ("principal",),
    actor_id: str | None = None,
) -> ActorContext:
    actor_id = actor_id or f"syn-actor-{roles[0]}-{uuid.uuid4().hex[:8]}"
    return ActorContext(
        actor_id=actor_id,
        actor_type="staff",
        role_ids=roles,
        group_id=group_id,
        school_id=school_id,
        scopes=(f"school:{school_id}",),
        session_id=f"syn-session-{actor_id}",
    )


def _stack(dsn: str, clock: Clock):
    audit = PgAuditLog(dsn, clock=clock)
    approvals = PgApprovalService(
        dsn=dsn,
        audit=audit,
        signing_secret=SECRET,
        clock=clock,
    )
    outbox = PgOutboxDispatcher(
        dsn=dsn,
        approvals=approvals,
        audit=audit,
        signing_secret=SECRET,
        clock=clock,
    )
    return audit, approvals, outbox


def _stage(
    approvals: PgApprovalService,
    proposer: ActorContext,
    *,
    key: str,
    action_type: str = "parent_attendance_notice",
    now: datetime = AS_OF,
):
    return approvals.stage(
        proposer,
        action_type=action_type,
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={
            "title": "Synthetic durable notice",
            "body": "Synthetic durability test body only.",
            "subject": "Synthetic follow-up",
        },
        destination="internal://drafts",
        recipients=("syn-guardian-0001",),
        idempotency_key=key,
        expires_at=now + timedelta(hours=2),
        recommendation="Review the synthetic durable draft.",
        evidence_ids=("ev_syn_durable_1",),
        now=now,
    )


def test_pg_gate_persists_approval_token_outbox_and_audit_across_restart(
    pg_db: Any,
) -> None:
    group_id, school_id = _seed_tenant(pg_db.dsn, "durable")
    clock = Clock(AS_OF)
    proposer = _actor(group_id, school_id, roles=("attendance_officer",))
    approver = _actor(
        group_id,
        school_id,
        roles=("principal",),
        actor_id=f"syn-approver-{uuid.uuid4().hex[:8]}",
    )
    key = f"idem-{uuid.uuid4().hex[:10]}"

    audit1, approvals1, outbox1 = _stack(pg_db.dsn, clock)
    handler1 = RecordingHandler("parent_attendance_notice")
    outbox1.register(handler1)
    staged = _stage(approvals1, proposer, key=key)
    assert staged.id.startswith("apr_")
    assert staged.status is ApprovalStatus.PENDING_HUMAN_APPROVAL

    # Idempotent replay after a fresh adapter instance returns the same row.
    _audit2, approvals_replay, _outbox_replay = _stack(pg_db.dsn, clock)
    replayed_stage = _stage(approvals_replay, proposer, key=key)
    assert replayed_stage.id == staged.id

    approved = approvals1.approve(approver, staged.id, reason="Synthetic approval")
    assert approved.status is ApprovalStatus.APPROVED
    assert approved.approval_token
    raw_token = approved.approval_token
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    with psycopg.connect(pg_db.dsn) as conn:
        repos = EnterpriseRepositories(conn, group_id=group_id, school_id=school_id)
        assert repos.approvals.approval_token_hash(staged.id) == token_hash
        stored_token = repos.approvals.get_token(token_hash)
        assert stored_token is not None and stored_token.approval_id == staged.id
        decisions = repos.approvals.decisions(staged.id)
        assert len(decisions) == 1
        assert decisions[0].actor_id == approver.actor_id
        assert decisions[0].decision == "APPROVE"

    # Simulated process restart: new services, no in-memory state shared.
    _audit3, approvals2, outbox2 = _stack(pg_db.dsn, clock)
    handler2 = RecordingHandler("parent_attendance_notice")
    outbox2.register(handler2)
    loaded = approvals2.get(approver, staged.id)
    assert loaded.status is ApprovalStatus.APPROVED
    assert loaded.approval_token == raw_token

    result = outbox2.dispatch(approver, staged.id, loaded.approval_token)
    assert result.record is not None
    assert result.record.status is OutboxStatus.SUCCEEDED
    assert result.result["executed"] is True
    assert len(handler2.calls) == 1

    # Replay in the same process and again after another restart never re-sends.
    same_process = outbox2.dispatch(approver, staged.id, loaded.approval_token)
    assert same_process.replayed is True
    assert len(handler2.calls) == 1

    _audit4, approvals3, outbox3 = _stack(pg_db.dsn, clock)
    handler3 = RecordingHandler("parent_attendance_notice")
    outbox3.register(handler3)
    loaded_again = approvals3.get(approver, staged.id)
    replayed = outbox3.dispatch(approver, staged.id, loaded_again.approval_token)
    assert replayed.replayed is True
    assert replayed.record is not None
    assert replayed.record.status is OutboxStatus.SUCCEEDED
    assert handler3.calls == []

    records = outbox3.records(approver)
    assert len(records) == 1
    assert records[0].id == result.record.id
    assert records[0].attempts == 1

    events = _audit4.for_tenant(group_id, school_id)
    assert verify_audit_chain(events) is True
    event_types = [event.event_type for event in events]
    assert "approval.staged" in event_types
    assert "approval.approved" in event_types
    assert "outbox.started" in event_types
    assert "outbox.succeeded" in event_types
    assert "action.executed" in event_types
    assert events == tuple(sorted(events, key=lambda event: event.seq))


def test_pg_outbox_failure_and_retry_survive_restart(pg_db: Any) -> None:
    group_id, school_id = _seed_tenant(pg_db.dsn, "retry")
    clock = Clock(AS_OF)
    proposer = _actor(group_id, school_id, roles=("attendance_officer",))
    approver = _actor(group_id, school_id, roles=("principal",))

    _audit1, approvals1, outbox1 = _stack(pg_db.dsn, clock)
    outbox1.register(RecordingHandler("parent_attendance_notice", fail_times=1))
    staged = _stage(approvals1, proposer, key=f"idem-{uuid.uuid4().hex[:10]}")
    approved = approvals1.approve(approver, staged.id, reason="Synthetic approve")
    failed = outbox1.dispatch(approver, staged.id, approved.approval_token)
    assert failed.record is not None
    assert failed.record.status is OutboxStatus.FAILED
    assert failed.record.attempts == 1

    _audit2, approvals2, outbox2 = _stack(pg_db.dsn, clock)
    handler2 = RecordingHandler("parent_attendance_notice")
    outbox2.register(handler2)
    loaded = approvals2.get(approver, staged.id)
    retried = outbox2.retry(approver, staged.id, loaded.approval_token)
    assert retried.record is not None
    assert retried.record.status is OutboxStatus.SUCCEEDED
    assert retried.record.attempts == 2
    assert retried.record.id == failed.record.id
    assert len(handler2.calls) == 1
    with pytest.raises(Exception) as excinfo:
        outbox2.retry(approver, staged.id, loaded.approval_token)
    assert getattr(excinfo.value, "code", "") == "ALREADY_SUCCEEDED"


class _ActorHeaderMiddleware:
    def __init__(self, app: Any, *, actors: dict[str, ActorContext]) -> None:
        self.app = app
        self.actors = actors

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            state = dict(scope.get("state") or {})
            state["request_id"] = REQUEST_ID
            actor = self.actors.get(headers.get("x-test-actor", ""))
            if actor is not None:
                state["auth_actor"] = actor
            scope = dict(scope)
            scope["state"] = state
        await self.app(scope, receive, send)


def _route_app(
    dsn: str,
    clock: Clock,
    *,
    actors: dict[str, ActorContext],
    handle_action_types: tuple[str, ...] = ("parent_attendance_notice",),
) -> tuple[FastAPI, Any, list[RecordingHandler]]:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_SESSION_SECRET": SYN_SECRET,
            "MSOE_DATABASE_URL": dsn,
        }
    )
    router = build_gate_router(settings, clock=clock)
    handlers: list[RecordingHandler] = []
    for action_type in handle_action_types:
        handler = RecordingHandler(action_type)
        handlers.append(handler)
        router.gate_state.outbox.register(handler)

    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(router)
    app.add_middleware(_ActorHeaderMiddleware, actors=actors)
    return app, router, handlers


def test_gate_routes_stage_approve_execute_and_replay_after_restart(
    pg_db: Any,
) -> None:
    group_id, school_id = _seed_tenant(pg_db.dsn, "routes")
    other_group, other_school = _seed_tenant(pg_db.dsn, "other")
    actor_officer = _actor(group_id, school_id, roles=("attendance_officer",))
    actor_principal = _actor(group_id, school_id, roles=("principal",))
    actor_other = _actor(other_group, other_school, roles=("principal",))
    actors = {
        "officer": actor_officer,
        "principal": actor_principal,
        "other": actor_other,
    }
    clock = Clock(AS_OF)
    app1, router1, handlers1 = _route_app(pg_db.dsn, clock, actors=actors)
    client1 = TestClient(app1, raise_server_exceptions=False)
    key = f"route-{uuid.uuid4().hex[:10]}"
    staged = client1.post(
        "/api/enterprise/v1/approvals",
        headers={"x-test-actor": "officer"},
        json={
            "action_type": "parent_attendance_notice",
            "action_class": "EXTERNAL_SEND",
            "autonomy_level": "L3",
            "payload": {
                "title": "Synthetic route durable notice",
                "body": "Synthetic route body for restart test.",
            },
            "destination": "internal://drafts",
            "recipients": ["syn-guardian-0001"],
            "idempotency_key": key,
            "expires_in_minutes": 60,
            "recommendation": "Review the synthetic draft.",
            "evidence_ids": ["ev_syn_route_1"],
        },
    )
    assert staged.status_code == 201, staged.text
    approval_id = staged.json()["approval_id"]
    assert staged.json()["status"] == "PENDING_HUMAN_APPROVAL"

    # Another school cannot read or act on the staged approval.
    cross = client1.get(
        f"/api/enterprise/v1/approvals/{approval_id}",
        headers={"x-test-actor": "other"},
    )
    assert cross.status_code == 404
    assert "different school" in cross.json()["message"].lower() or "not found" in cross.json()["message"].lower()

    approved = client1.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        headers={"x-test-actor": "principal"},
        json={"reason": "Synthetic approval across restart"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"

    # The in-memory services are discarded; only Postgres remains.
    del app1, router1, client1

    app2, router2, handlers2 = _route_app(pg_db.dsn, clock, actors=actors)
    client2 = TestClient(app2, raise_server_exceptions=False)
    listed = client2.get(
        "/api/enterprise/v1/approvals", headers={"x-test-actor": "principal"}
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert any(item["approval_id"] == approval_id for item in body["approvals"])
    assert body["outbox_records"] == []

    executed = client2.post(
        f"/api/enterprise/v1/approvals/{approval_id}/execute",
        headers={"x-test-actor": "principal"},
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "SUCCEEDED"
    assert executed.json()["replayed"] is False
    assert len(handlers2[0].calls) == 1

    # Restart again: replay returns the stored result without calling a handler.
    del app2, router2, client2
    app3, _router3, handlers3 = _route_app(pg_db.dsn, clock, actors=actors)
    client3 = TestClient(app3, raise_server_exceptions=False)
    replayed = client3.post(
        f"/api/enterprise/v1/approvals/{approval_id}/execute",
        headers={"x-test-actor": "principal"},
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["replayed"] is True
    assert replayed.json()["outbox"]["status"] == "SUCCEEDED"
    assert handlers3[0].calls == []

    # Work on the old in-memory list is not needed; audit chain in DB verifies.
    with psycopg.connect(pg_db.dsn) as conn:
        repos = EnterpriseRepositories(conn, group_id=group_id, school_id=school_id)
        events = repos.audit.events()
        assert verify_audit_chain(events)
        assert any(event.event_type == "action.executed" for event in events)
        assert len(repos.outbox.list_records()) == 1
        assert repos.outbox.list_records()[0].status is OutboxStatus.SUCCEEDED
