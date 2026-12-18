"""Phase 5 P5.6 lane A route tests: Today, approvals, work queue, notifications, artifacts.

Synthetic values only; no network, no database, no real PII or secrets.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.errors import ApiError, error_payload
from app.routes_gate import build_gate_router
from domain_engines.investigation.artifact import Finding, InvestigationArtifact
from domain_engines.investigation.v1 import InvestigationRecord
from gate.outbox import GuardedHandler, OutboxStatus

AS_OF = datetime(2026, 12, 18, 8, 0, 0, tzinfo=timezone.utc)
SYN_SECRET = "phase5-synthetic-gate-route-secret-0123456789abcdef"


class FakeClock:
    def __init__(self, start: datetime = AS_OF) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


class RecordingHandler(GuardedHandler):
    def __init__(self, name: str, *, fail_times: int = 0) -> None:
        self.name = name
        self.calls: list[dict[str, Any]] = []
        self.fail_times = fail_times

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        self.calls.append({"payload": dict(payload), "dry_run": dry_run})
        if dry_run:
            return {"would_execute": True}
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("synthetic transient failure")
        return {"executed": True, "reference": f"ref-{len(self.calls)}"}


def _actor(
    group_id: str = "syn-group-gate",
    school_id: str = "syn-school-gate-alpha",
    *,
    roles: tuple[str, ...] = ("principal",),
    actor_id: str = "syn-actor-principal-1",
    actor_type: str = "staff",
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        actor_type=actor_type,
        role_ids=roles,
        group_id=group_id,
        school_id=school_id,
        scopes=(f"school:{school_id}",),
        session_id=f"syn-session-{actor_id}",
    )


def _settings(flags: str = "") -> Any:
    env = {
        "MSOE_APP_ENV": "test",
        "MSOE_SESSION_SECRET": SYN_SECRET,
    }
    if flags:
        env["MSOE_FEATURE_FLAGS"] = flags
    return load_settings(env)


def _make_app(
    clock: FakeClock | None = None,
    *,
    flags: str = "",
) -> tuple[FastAPI, Any, Any]:
    resolved_clock = clock or FakeClock()
    router = build_gate_router(_settings(flags), clock=resolved_clock)
    app = FastAPI()
    app.state.test_actor = None

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                exc.code,
                exc.message,
                "req_test",
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_payload(
                "INVALID_REQUEST",
                "The request could not be processed because one or more fields are missing or invalid.",
                "req_test",
            ),
        )

    @app.middleware("http")
    async def _inject_actor(request: Request, call_next: Any) -> Any:
        actor = getattr(request.app.state, "test_actor", None)
        if actor is not None:
            request.state.auth_actor = actor
        return await call_next(request)

    app.include_router(router)
    return app, router, resolved_clock


def _as(app: FastAPI, actor: ActorContext | None) -> None:
    app.state.test_actor = actor


def _stage_payload(
    *,
    key: str,
    action_type: str = "parent_attendance_notice",
    action_class: str = "EXTERNAL_SEND",
    autonomy_level: str = "L3",
    destination: str = "internal://drafts",
    payload: dict[str, Any] | None = None,
    evidence_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "action_type": action_type,
        "action_class": action_class,
        "autonomy_level": autonomy_level,
        "payload": payload
        or {
            "title": "Synthetic attendance notice",
            "body": "Synthetic draft body for route testing only.",
            "channel_label": "Draft folder",
        },
        "destination": destination,
        "recipients": ["syn-guardian-0001"],
        "idempotency_key": key,
        "expires_in_minutes": 60,
        "recommendation": "Review the synthetic draft.",
        "evidence_ids": evidence_ids or ["ev_syn_0001"],
    }


def _seed_artifact(
    router: Any,
    actor: ActorContext,
    *,
    artifact_id: str = "art-syn-0001",
    title: str = "Synthetic attendance preview",
) -> InvestigationRecord:
    artifact = InvestigationArtifact(
        artifact_id=artifact_id,
        version="1.0",
        topic="attendance",
        title=title,
        status="draft",
        trigger_source="synthetic_route_test",
        created_at=AS_OF.isoformat(),
        as_of=AS_OF.isoformat(),
        scope={"synthetic": True},
        assumptions=("Synthetic test data only.",),
        metric_definitions=(),
        data_quality=(),
        decompositions=(),
        hypotheses=(),
        findings=(Finding(id="find-syn-1", text="Synthetic finding for preview."),),
        caveats=("Synthetic preview only; not a real school result.",),
        evidence_ledger=(),
        actions=(),
        follow_up={},
    )
    record = InvestigationRecord(
        record_id="",
        artifact_id=artifact_id,
        group_id=actor.group_id,
        school_id=actor.school_id,
        schema_version="1.0",
        topic="attendance",
        pattern="trend_change_point",
        title=title,
        status="draft",
        created_at=AS_OF.isoformat(),
        as_of=AS_OF.isoformat(),
        comparator="previous_period",
        owner_actor_id=actor.actor_id,
        artifact=artifact,
        statistical_checks=(),
        replay_hash="",
        record_version=0,
        follow_up_subscription={},
    )
    return router.gate_state.artifacts.save(record)


def test_route_list_and_missing_actor_is_plain_401() -> None:
    app, router, _clock = _make_app()
    paths = {getattr(route, "path", "") for route in router.routes}
    expected = {
        "/api/enterprise/v1/today",
        "/api/enterprise/v1/approvals",
        "/api/enterprise/v1/approvals/{approval_id}",
        "/api/enterprise/v1/approvals/{approval_id}/approve",
        "/api/enterprise/v1/approvals/{approval_id}/reject",
        "/api/enterprise/v1/approvals/{approval_id}/request-changes",
        "/api/enterprise/v1/approvals/{approval_id}/execute",
        "/api/enterprise/v1/approvals/{approval_id}/retry",
        "/api/enterprise/v1/work-queue/tasks",
        "/api/enterprise/v1/work-queue/tasks/{item_id}/complete",
        "/api/enterprise/v1/work-queue/handoffs",
        "/api/enterprise/v1/work-queue/decisions",
        "/api/enterprise/v1/notifications",
        "/api/enterprise/v1/notifications/{notification_id}/dismiss",
        "/api/enterprise/v1/notifications/{notification_id}/acknowledge",
        "/api/enterprise/v1/artifacts",
        "/api/enterprise/v1/artifacts/{artifact_id}",
    }
    assert expected.issubset(paths)

    client = TestClient(app, raise_server_exceptions=False)
    _as(app, None)
    for method, path in (
        ("get", "/api/enterprise/v1/today"),
        ("get", "/api/enterprise/v1/approvals"),
        ("get", "/api/enterprise/v1/work-queue/tasks"),
        ("get", "/api/enterprise/v1/notifications"),
        ("get", "/api/enterprise/v1/artifacts"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code == 401
        body = response.json()
        assert body["code"] == "AUTH_REQUIRED"
        assert body["message"] == "Sign in to continue."
        assert body["message"] != body["code"]


def test_client_supplied_tenant_and_role_context_is_rejected() -> None:
    app, _router, _clock = _make_app(flags="enterprise.today.v1")
    duty = _actor()
    _as(app, duty)
    client = TestClient(app, raise_server_exceptions=False)

    query = client.get(
        "/api/enterprise/v1/work-queue/tasks",
        params={"school_id": "syn-school-other"},
    )
    assert query.status_code == 403
    assert query.json()["code"] == "UNTRUSTED_CONTEXT"
    assert "session" in query.json()["message"].lower()

    header = client.get(
        "/api/enterprise/v1/approvals",
        headers={"X-Roles": "principal"},
    )
    assert header.status_code == 403
    assert header.json()["code"] == "UNTRUSTED_CONTEXT"

    extra_field = client.post(
        "/api/enterprise/v1/approvals",
        json={**_stage_payload(key="ctx-1"), "group_id": "syn-group-other"},
    )
    assert extra_field.status_code == 422
    assert extra_field.json()["code"] == "INVALID_REQUEST"
    assert extra_field.json()["message"] != extra_field.json()["code"]

    protected_payload = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(
            key="ctx-2",
            payload={"title": "Synthetic", "school_id": "syn-school-other"},
        ),
    )
    assert protected_payload.status_code == 403
    assert protected_payload.json()["code"] == "UNTRUSTED_CONTEXT"


def test_approval_stage_decide_lifecycle_and_no_direct_execution() -> None:
    app, router, _clock = _make_app()
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    staged = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="lifecycle-1"),
    )
    assert staged.status_code == 201
    staged_body = staged.json()
    approval_id = staged_body["approval_id"]
    assert staged_body["status"] == "PENDING_HUMAN_APPROVAL"
    assert "approval_token" not in staged_body
    assert "snapshot" not in staged_body
    assert "Nothing" in staged_body["message"]
    assert router.gate_state.outbox.records(officer) == ()

    # Idempotent restage of identical content returns the same approval.
    restaged = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="lifecycle-1"),
    )
    assert restaged.status_code == 201
    assert restaged.json()["approval_id"] == approval_id

    # Read-only actions cannot be staged in the Gate.
    read_only = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(
            key="lifecycle-read",
            action_type="attendance_view",
            action_class="READ",
            autonomy_level="L0",
        ),
    )
    assert read_only.status_code == 422
    assert "approval" in read_only.json()["message"].lower()

    # A role without authority for this action class cannot approve it.
    teacher = _actor(roles=("teacher",), actor_id="syn-actor-teacher-1")
    _as(app, teacher)
    denied = client.post(f"/api/enterprise/v1/approvals/{approval_id}/approve", json={})
    assert denied.status_code == 403
    assert denied.json()["message"] != denied.json()["code"]

    # Approve: still not executed, no outbox record.
    _as(app, principal)
    approved = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Checked synthetic draft"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "APPROVED"
    assert router.gate_state.outbox.records(principal) == ()
    listing = client.get("/api/enterprise/v1/approvals")
    assert listing.status_code == 200
    assert listing.json()["counts"]["approved"] == 1
    assert listing.json()["outbox_records"] == []

    # Handler unavailable: visible refusal, never a fake success.
    execute = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert execute.status_code == 422
    assert execute.json()["code"] == "HANDLER_UNAVAILABLE"
    assert execute.json()["message"] != execute.json()["code"]
    assert router.gate_state.outbox.records(principal) == ()

    # Reject requires a short reason, then blocks execution.
    _as(app, officer)
    second = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="lifecycle-2", evidence_ids=["ev_syn_0002"]),
    ).json()
    second_id = second["approval_id"]
    _as(app, principal)
    missing_reason = client.post(
        f"/api/enterprise/v1/approvals/{second_id}/reject", json={}
    )
    assert missing_reason.status_code == 422
    assert "reason" in missing_reason.json()["message"].lower()
    rejected = client.post(
        f"/api/enterprise/v1/approvals/{second_id}/reject",
        json={"reason": "Synthetic rejection reason"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "REJECTED"
    blocked_execute = client.post(
        f"/api/enterprise/v1/approvals/{second_id}/execute"
    )
    assert blocked_execute.status_code == 409
    assert blocked_execute.json()["code"] == "NOT_APPROVED"

    # Request changes closes the pending decision; approval then fails clearly.
    _as(app, officer)
    third = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="lifecycle-3", evidence_ids=["ev_syn_0003"]),
    ).json()
    third_id = third["approval_id"]
    _as(app, principal)
    changes = client.post(
        f"/api/enterprise/v1/approvals/{third_id}/request-changes",
        json={"reason": "Shorten the synthetic wording."},
    )
    assert changes.status_code == 200
    assert changes.json()["status"] == "CHANGES_REQUESTED"
    after_changes = client.post(
        f"/api/enterprise/v1/approvals/{third_id}/approve", json={}
    )
    assert after_changes.status_code == 409
    assert after_changes.json()["message"] != after_changes.json()["code"]


def test_dual_control_l5_requires_two_distinct_named_approvers() -> None:
    app, router, _clock = _make_app()
    proposer = _actor(roles=("it_admin",), actor_id="syn-actor-it-admin-1")
    principal_one = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    principal_two = _actor(roles=("principal",), actor_id="syn-actor-principal-2")
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, proposer)
    staged = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(
            key="dual-control-1",
            action_type="role_change",
            action_class="HIGH_STAKES",
            autonomy_level="L5",
            destination="internal://approvals",
            payload={"title": "Synthetic role change", "body": "Synthetic only."},
        ),
    )
    assert staged.status_code == 201
    approval_id = staged.json()["approval_id"]
    approval = router.gate_state.approvals.get(proposer, approval_id)
    assert approval.requires_dual_approval is True

    _as(app, principal_one)
    first = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "First synthetic approval"},
    )
    assert first.status_code == 200
    assert first.json()["status"] == "PENDING_HUMAN_APPROVAL"
    assert "second" in first.json()["message"].lower()

    same_person = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Same person again"},
    )
    assert same_person.status_code == 409
    assert same_person.json()["code"] == "DUAL_CONTROL_REQUIRED"

    _as(app, principal_two)
    second = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Second synthetic approval"},
    )
    assert second.status_code == 200
    assert second.json()["status"] == "APPROVED"


def test_execute_and_retry_use_signed_outbox_and_are_replay_safe() -> None:
    app, router, _clock = _make_app()
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    handler = RecordingHandler("parent_attendance_notice", fail_times=1)
    router.gate_state.outbox.register(handler)
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    staged = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="execute-1"),
    ).json()
    approval_id = staged["approval_id"]

    # Not approved yet: no handler call, clear refusal.
    _as(app, principal)
    early = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert early.status_code == 409
    assert early.json()["code"] == "NOT_APPROVED"
    assert handler.calls == []

    # Approve then execute: handler fails once, visible outbox failure.
    approved = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Approve synthetic notice"},
    )
    assert approved.status_code == 200
    failed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert failed.status_code == 409
    assert failed.json()["code"] == "OUTBOX_FAILED"
    assert failed.json()["message"] != failed.json()["code"]
    assert len(handler.calls) == 1
    records = router.gate_state.outbox.records(principal)
    assert len(records) == 1
    assert records[0].status is OutboxStatus.FAILED
    assert records[0].attempts == 1

    # Explicit retry succeeds and records the same outbox row.
    retried = client.post(f"/api/enterprise/v1/approvals/{approval_id}/retry")
    assert retried.status_code == 200
    body = retried.json()
    assert body["status"] == "SUCCEEDED"
    assert body["replayed"] is False
    assert body["outbox"]["id"] == records[0].id
    assert body["outbox"]["attempts"] == 2
    assert body["result"]["reference"] == "ref-2"
    assert len(handler.calls) == 2

    # Re-executing a succeeded action replays the stored result and does not
    # invoke the handler again.
    replayed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert replayed.status_code == 200
    assert replayed.json()["replayed"] is True
    assert replayed.json()["outbox"]["id"] == records[0].id
    assert replayed.json()["result"]["reference"] == "ref-2"
    assert len(handler.calls) == 2
    assert "already completed" in replayed.json()["message"].lower()

    # Retrying a succeeded action is refused rather than replaying side effects.
    retry_again = client.post(f"/api/enterprise/v1/approvals/{approval_id}/retry")
    assert retry_again.status_code == 409
    assert retry_again.json()["code"] == "ALREADY_COMPLETED"
    assert len(handler.calls) == 2

    # The guarded handler refuses direct invocation outside the dispatcher.
    with pytest.raises(Exception):
        handler.direct_call({"title": "direct bypass attempt"})


def test_today_flag_role_scope_and_honest_empty_state() -> None:
    # Flag off by default: plain-language refusal, not a bare machine code.
    app_off, _router_off, _clock_off = _make_app()
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    _as(app_off, principal)
    client_off = TestClient(app_off, raise_server_exceptions=False)
    off = client_off.get("/api/enterprise/v1/today")
    assert off.status_code == 403
    assert off.json()["code"] == "FEATURE_DISABLED"
    assert off.json()["message"] != off.json()["code"]
    assert "not enabled" in off.json()["message"].lower()

    app, router, _clock = _make_app(flags="enterprise.today.v1")
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    teacher = _actor(
        roles=("teacher",), actor_id="syn-actor-teacher-1"
    )
    other_school_principal = _actor(
        school_id="syn-school-gate-beta",
        roles=("principal",),
        actor_id="syn-actor-principal-beta",
    )
    external = _actor(
        roles=("principal",),
        actor_id="syn-actor-parent-1",
        actor_type="external_recipient",
    )
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    approval_id = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="today-1"),
    ).json()["approval_id"]

    # Principal sees the pending approval card sourced from the real Gate row.
    _as(app, principal)
    today = client.get("/api/enterprise/v1/today")
    assert today.status_code == 200
    view = today.json()
    assert view["empty"] is False
    approval_cards = [
        card for card in view["cards"] if card["source_type"] == "approval"
    ]
    assert len(approval_cards) == 1
    assert approval_cards[0]["source_id"] == approval_id
    assert approval_cards[0]["bucket"] == "APPROVE"
    assert approval_cards[0]["why_seeing_this"]
    assert view["counts"]["APPROVE"] == 1

    # Teacher is not an authorised approver for this action class: honest empty.
    _as(app, teacher)
    teacher_view = client.get("/api/enterprise/v1/today").json()
    assert teacher_view["empty"] is True
    assert teacher_view["cards"] == []
    assert teacher_view["empty_message"] == "No items need your attention right now."

    # Another school sees none of this tenant's approvals.
    _as(app, other_school_principal)
    other_view = client.get("/api/enterprise/v1/today").json()
    assert other_view["empty"] is True

    # External/parent identities never get staff cards.
    _as(app, external)
    external_view = client.get("/api/enterprise/v1/today").json()
    assert external_view["empty"] is True

    # A work item owned by the principal appears for them only.
    _as(app, principal)
    created = client.post(
        "/api/enterprise/v1/work-queue/tasks",
        json={
            "title": "Synthetic principal follow-up",
            "source": "synthetic_test",
            "evidence_refs": ["ev_syn_0010"],
        },
    )
    assert created.status_code == 201
    owned = client.get("/api/enterprise/v1/today").json()
    task_cards = [card for card in owned["cards"] if card["card_id"].startswith("today-task-")]
    assert len(task_cards) == 1
    assert task_cards[0]["bucket"] == "REVIEW_TODAY"

    other_principal = _actor(
        roles=("principal",), actor_id="syn-actor-principal-2"
    )
    _as(app, other_principal)
    other_principal_view = client.get("/api/enterprise/v1/today").json()
    assert all(
        not card["card_id"].startswith("today-task-")
        for card in other_principal_view["cards"]
    )


def test_work_queue_tasks_handoffs_decisions_and_sla() -> None:
    app, router, clock = _make_app()
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    colleague_id = "syn-actor-colleague-1"
    other_tenant = _actor(
        school_id="syn-school-gate-beta",
        roles=("principal",),
        actor_id="syn-actor-principal-beta",
    )
    external = _actor(
        roles=("attendance_officer",),
        actor_id="syn-actor-parent-1",
        actor_type="external_recipient",
    )
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    past_due = AS_OF - timedelta(hours=2)
    created = client.post(
        "/api/enterprise/v1/work-queue/tasks",
        json={
            "title": "Synthetic overdue follow-up",
            "source": "synthetic_attendance",
            "due_at": past_due.isoformat(),
            "evidence_refs": ["ev_syn_0020"],
            "note": "Created by route test",
        },
    )
    assert created.status_code == 201
    item = created.json()
    item_id = item["item_id"]
    assert item["owner_id"] == officer.actor_id
    assert item["source"] == "synthetic_attendance"
    assert item["evidence_refs"] == ["ev_syn_0020"]
    assert item["sla_status"] == "OVERDUE"
    assert item["overdue"] is True
    assert item["sla_escalation"] == "OVERDUE_NEEDS_LEADERSHIP"

    listing = client.get("/api/enterprise/v1/work-queue/tasks").json()
    assert listing["count"] == 1
    assert listing["items"][0]["item_id"] == item_id

    handoff = client.post(
        "/api/enterprise/v1/work-queue/handoffs",
        json={
            "item_id": item_id,
            "to_owner_id": colleague_id,
            "reason": "Synthetic cover for leave",
        },
    )
    assert handoff.status_code == 201
    assert handoff.json()["item"]["owner_id"] == colleague_id
    assert handoff.json()["handoff"]["from_owner_id"] == officer.actor_id
    assert handoff.json()["handoff"]["to_owner_id"] == colleague_id

    handoffs = client.get("/api/enterprise/v1/work-queue/handoffs").json()
    assert handoffs["count"] == 1
    assert handoffs["handoffs"][0]["item_id"] == item_id
    assert handoffs["handoffs"][0]["reason"] == "Synthetic cover for leave"

    decisions = client.get("/api/enterprise/v1/work-queue/decisions").json()
    events = [entry["event"] for entry in decisions["decisions"]]
    assert events == ["created", "handoff"]
    assert decisions["count"] == 2

    # Cross-tenant and non-staff access are denied plainly.
    _as(app, other_tenant)
    assert client.get("/api/enterprise/v1/work-queue/tasks").json()["count"] == 0
    forbidden_complete = client.post(
        f"/api/enterprise/v1/work-queue/tasks/{item_id}/complete", json={}
    )
    assert forbidden_complete.status_code == 403
    assert forbidden_complete.json()["message"] != forbidden_complete.json()["code"]

    _as(app, external)
    external_tasks = client.get("/api/enterprise/v1/work-queue/tasks")
    assert external_tasks.status_code == 403
    assert external_tasks.json()["message"] != external_tasks.json()["code"]

    # Completion of a non-gate item works for the owner after handoff.
    colleague = _actor(
        roles=("attendance_officer",), actor_id=colleague_id
    )
    _as(app, colleague)
    done = client.post(
        f"/api/enterprise/v1/work-queue/tasks/{item_id}/complete",
        json={"note": "Synthetic follow-up finished"},
    )
    assert done.status_code == 200
    assert done.json()["status"] == "DONE"
    assert done.json()["sla_status"] == "CLOSED"

    # Gate-linked item cannot complete until Gate approval + outbox success.
    handler = RecordingHandler("parent_attendance_notice")
    router.gate_state.outbox.register(handler)
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    _as(app, officer)
    approval_id = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="task-gate-1"),
    ).json()["approval_id"]
    gated = client.post(
        "/api/enterprise/v1/work-queue/tasks",
        json={
            "title": "Synthetic gated task",
            "source": "synthetic_attendance",
            "evidence_refs": ["ev_syn_0021"],
            "approval_id": approval_id,
        },
    )
    assert gated.status_code == 201
    gated_id = gated.json()["item_id"]
    assert gated.json()["status"] == "WAITING_APPROVAL"
    assert gated.json()["requires_gate"] is True

    blocked = client.post(
        f"/api/enterprise/v1/work-queue/tasks/{gated_id}/complete", json={}
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "GATE_BLOCKED"

    _as(app, principal)
    client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Synthetic approval"},
    )
    unverified = client.post(
        f"/api/enterprise/v1/work-queue/tasks/{gated_id}/complete", json={}
    )
    assert unverified.status_code == 409
    assert unverified.json()["code"] == "OUTCOME_UNVERIFIED"

    executed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert executed.status_code == 200
    outbox_id = executed.json()["outbox"]["id"]
    completed = client.post(
        f"/api/enterprise/v1/work-queue/tasks/{gated_id}/complete",
        json={"note": "Synthetic proof complete", "outcome_ref": "ref-syn-1"},
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "DONE"
    last_entry = completed.json()["decision_log"][-1]
    assert last_entry["event"] == "completed"
    assert last_entry["approval_id"] == approval_id
    assert last_entry["outbox_id"] == outbox_id
    assert last_entry["outcome_ref"] == "ref-syn-1"


def test_notifications_are_staged_in_app_and_dismiss_or_acknowledge() -> None:
    app, router, clock = _make_app()
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    other_tenant = _actor(
        school_id="syn-school-gate-beta",
        roles=("principal",),
        actor_id="syn-actor-principal-beta",
    )
    external = _actor(
        roles=("principal",),
        actor_id="syn-actor-parent-1",
        actor_type="external_recipient",
    )
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    approval_id = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="notify-1"),
    ).json()["approval_id"]
    for event in router.gate_state.audit.events():
        assert "sent" not in event.event_type
        assert "delivered_external" not in event.event_type

    _as(app, principal)
    listing = client.get("/api/enterprise/v1/notifications")
    assert listing.status_code == 200
    data = listing.json()
    assert data["delivery_mode"] == "staged_in_app"
    assert data["counts"]["pending"] == 1
    assert len(data["notifications"]) == 1
    note = data["notifications"][0]
    notification_id = note["notification_id"]
    assert notification_id == f"ntf-{approval_id}"
    assert note["outbound_sent"] is False
    assert note["disposition"] == "delivered"
    assert note["status"] == "pending"

    dismissed = client.post(
        f"/api/enterprise/v1/notifications/{notification_id}/dismiss"
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["status"] == "dismissed"
    assert dismissed.json()["outbound_sent"] is False
    assert "Nothing was sent externally" in dismissed.json()["message"]
    after_dismiss = client.get("/api/enterprise/v1/notifications").json()
    assert after_dismiss["counts"]["dismissed"] == 1
    assert after_dismiss["notifications"][0]["status"] == "dismissed"

    acknowledged = client.post(
        f"/api/enterprise/v1/notifications/{notification_id}/acknowledge"
    )
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "acknowledged"
    after_ack = client.get("/api/enterprise/v1/notifications").json()
    assert after_ack["counts"]["acknowledged"] == 1
    assert after_ack["notifications"][0]["status"] == "acknowledged"

    # Unknown and cross-tenant notifications return the same plain 404.
    unknown = client.post(
        "/api/enterprise/v1/notifications/ntf-apr_missing/dismiss"
    )
    assert unknown.status_code == 404
    assert unknown.json()["message"] != unknown.json()["code"]
    _as(app, other_tenant)
    cross = client.post(
        f"/api/enterprise/v1/notifications/{notification_id}/dismiss"
    )
    assert cross.status_code == 404
    assert cross.json()["message"] != cross.json()["code"]
    cross_notes = client.get("/api/enterprise/v1/notifications").json()
    assert cross_notes["notifications"] == []
    assert cross_notes["counts"] == {"pending": 0, "dismissed": 0, "acknowledged": 0}

    # External identities have no staff notification stream.
    _as(app, external)
    external_notes = client.get("/api/enterprise/v1/notifications").json()
    assert external_notes["notifications"] == []

    # Quiet hours hold instead of sending externally.
    clock.now = datetime(2026, 12, 18, 22, 0, 0, tzinfo=timezone.utc)  # 02:00 Dubai
    _as(app, officer)
    quiet_approval = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="notify-2", evidence_ids=["ev_syn_0030"]),
    ).json()["approval_id"]
    _as(app, principal)
    quiet_notes = client.get("/api/enterprise/v1/notifications").json()
    quiet_item = next(
        item
        for item in quiet_notes["notifications"]
        if item["approval_id"] == quiet_approval
    )
    assert quiet_item["disposition"] == "held_quiet_hours"
    assert quiet_item["outbound_sent"] is False


def test_artifacts_are_tenant_scoped_metadata_and_preview() -> None:
    app, router, _clock = _make_app()
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    other_tenant = _actor(
        school_id="syn-school-gate-beta",
        roles=("principal",),
        actor_id="syn-actor-principal-beta",
    )
    external = _actor(
        roles=("principal",),
        actor_id="syn-actor-parent-1",
        actor_type="external_recipient",
    )
    record = _seed_artifact(router, principal, artifact_id="art-syn-0001")
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, principal)
    listing = client.get("/api/enterprise/v1/artifacts")
    assert listing.status_code == 200
    data = listing.json()
    assert data["count"] == 1
    summary = data["artifacts"][0]
    assert summary["artifact_id"] == "art-syn-0001"
    assert summary["record_id"] == record.record_id
    assert summary["evidence_count"] == 0
    assert summary["finding_count"] == 1
    assert summary["caveat_count"] == 1

    detail = client.get("/api/enterprise/v1/artifacts/art-syn-0001")
    assert detail.status_code == 200
    body = detail.json()
    assert body["artifact"]["artifact_id"] == "art-syn-0001"
    preview = body["preview"]
    assert preview["title"] == "Synthetic attendance preview"
    assert preview["topic"] == "attendance"
    assert preview["findings"][0]["text"] == "Synthetic finding for preview."
    assert preview["caveats"] == [
        "Synthetic preview only; not a real school result."
    ]

    # Cross-tenant reads are empty and known ids are not disclosed.
    _as(app, other_tenant)
    other_list = client.get("/api/enterprise/v1/artifacts")
    assert other_list.status_code == 200
    assert other_list.json() == {"artifacts": [], "count": 0}
    other_detail = client.get("/api/enterprise/v1/artifacts/art-syn-0001")
    assert other_detail.status_code == 404
    assert other_detail.json()["message"] != other_detail.json()["code"]

    # External identities do not get staff artifact access.
    _as(app, external)
    forbidden = client.get("/api/enterprise/v1/artifacts")
    assert forbidden.status_code == 403
    assert forbidden.json()["message"] != forbidden.json()["code"]


def test_responses_never_leak_approval_tokens_or_signing_secret() -> None:
    app, router, _clock = _make_app()
    officer = _actor(
        roles=("attendance_officer",), actor_id="syn-actor-attendance-1"
    )
    principal = _actor(roles=("principal",), actor_id="syn-actor-principal-1")
    handler = RecordingHandler("parent_attendance_notice")
    router.gate_state.outbox.register(handler)
    client = TestClient(app, raise_server_exceptions=False)

    _as(app, officer)
    staged = client.post(
        "/api/enterprise/v1/approvals",
        json=_stage_payload(key="secret-check-1"),
    )
    approval_id = staged.json()["approval_id"]
    _as(app, principal)
    approved = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "Synthetic"},
    )
    executed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    listed = client.get("/api/enterprise/v1/approvals")
    detail = client.get(f"/api/enterprise/v1/approvals/{approval_id}")

    token = router.gate_state.approvals.get(principal, approval_id).approval_token
    assert token
    for response in (staged, approved, executed, listed, detail):
        text = response.text
        assert SYN_SECRET not in text
        assert token not in text
        assert "approval_token" not in text

    # Every returned error message is plain language, never a bare machine code.
    errors = [
        client.get("/api/enterprise/v1/approvals/apr_missing"),
        client.post(
            "/api/enterprise/v1/approvals",
            json=_stage_payload(
                key="secret-check-bad",
                action_class="NOT_A_CLASS",
            ),
        ),
    ]
    for response in errors:
        body = response.json()
        assert response.status_code in (404, 422)
        assert isinstance(body["message"], str) and body["message"].strip()
        assert body["message"] != body["code"]
        assert " " in body["message"]
        assert SYN_SECRET not in response.text
