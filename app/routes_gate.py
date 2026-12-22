"""Phase 5 P5.6 lane A: Gate, Today, work queue, notifications and artifacts routes.

Route factory for the lead to mount in ``app/api.py``. Every route derives the
actor and tenant exclusively from ``request.state.auth_actor``; client-supplied
tenant/role context is rejected. All mutations either stage through the Gate
(``ApprovalService``), update the internal work queue, or record an in-app
notification state change -- no route sends a message or performs a direct
external write. Execution only happens through the existing signed-token,
content-hash-bound, replay-safe ``OutboxDispatcher``.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, NoReturn, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from agent_core.work_queue import (
    WorkItem,
    WorkQueueError,
    WorkQueueService,
)
from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
)
from app.auth_middleware import current_actor
from app.config import Settings
from app.errors import ApiError
from app.repositories import RepositoryError
from app.proactive_runtime import (
    workspace_dataset_for,
    ProactiveRuntime,
    dataset_supports_actor,
    get_runtime_for_app,
)
from domain_engines.investigation.approval_inbox import ApprovalInboxService
from domain_engines.investigation.v1 import (
    InvestigationRecord,
    InvestigationRepository,
)
from domain_engines.proactive.today import Task as TodayTask
from domain_engines.proactive.today import TodayService
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import (
    ApprovalService,
    ApprovalStatus,
    GateError,
)
from gate.audit import AuditLog
from gate.channels import ApprovalNotificationService
from gate.outbox import (
    DispatchResult,
    OutboxDispatcher,
    OutboxRecord,
)

TODAY_FLAG = "enterprise.today.v1"

_PROTECTED_HEADERS = frozenset(
    {
        "x-group-id",
        "x-tenant-id",
        "x-school-id",
        "x-actor-id",
        "x-actor-type",
        "x-roles",
        "x-role-ids",
        "x-scopes",
    }
)
_PROTECTED_QUERY = frozenset(
    {
        "group_id",
        "tenant_id",
        "school_id",
        "actor_id",
        "actor_type",
        "role_ids",
        "roles",
        "scopes",
    }
)
_PROTECTED_PAYLOAD_KEYS = frozenset(
    {
        "group_id",
        "tenant_id",
        "school_id",
        "actor_id",
        "actor_type",
        "role_ids",
        "roles",
        "scopes",
    }
)
_CLOSED_WORK_STATUSES = frozenset({"DONE", "CANCELLED"})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StageApprovalRequest(_StrictModel):
    action_type: str
    action_class: str
    autonomy_level: str
    payload: dict[str, Any] = Field(default_factory=dict)
    destination: str
    recipients: list[str] = Field(default_factory=list)
    idempotency_key: str
    expires_at: datetime | None = None
    expires_in_minutes: int | None = Field(default=None, ge=1, le=10080)
    recommendation: str = ""
    risk_notes: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    metric_definitions: list[dict[str, Any]] = Field(default_factory=list)
    policy_checks: list[dict[str, Any]] = Field(default_factory=list)


class DecisionRequest(_StrictModel):
    reason: str = ""
    expected_content_hash: str | None = None


class ExecuteRequest(_StrictModel):
    approval_token: str | None = None


class CreateTaskRequest(_StrictModel):
    title: str
    source: str
    owner_id: str | None = None
    due_at: datetime | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    approval_id: str | None = None
    requires_gate: bool = False
    note: str = ""


class CompleteTaskRequest(_StrictModel):
    note: str = ""
    outcome_ref: str | None = None


class HandoffRequest(_StrictModel):
    item_id: str
    to_owner_id: str
    reason: str = ""


@dataclass
class GateRouteState:
    """In-memory domain services wired behind one router instance."""

    clock: Callable[[], datetime]
    audit: AuditLog
    approvals: ApprovalService
    outbox: OutboxDispatcher
    work_queue: WorkQueueService
    notifications: ApprovalNotificationService
    artifacts: InvestigationRepository
    inboxes: dict[str, ApprovalInboxService] = field(default_factory=dict)
    notification_dismissed: set[tuple[str, str, str, str]] = field(default_factory=set)
    notification_acknowledged: set[tuple[str, str, str, str]] = field(
        default_factory=set
    )
    notification_store: Any = None


def _notification_key(
    actor: ActorContext, notification_id: str
) -> tuple[str, str, str, str]:
    return (actor.group_id, actor.school_id, actor.actor_id, notification_id)


def _actor(request: Request) -> ActorContext:
    actor = current_actor(request)
    if actor is None:
        raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
    _reject_client_context(request)
    return actor


def _reject_client_context(request: Request) -> None:
    query_keys = {key.lower() for key in request.query_params.keys()}
    if query_keys.intersection(_PROTECTED_QUERY):
        raise ApiError(
            "UNTRUSTED_CONTEXT",
            "School, role and identity details come from your signed-in session, "
            "not from request fields.",
            status_code=403,
        )
    header_keys = {key.lower() for key in request.headers.keys()}
    if header_keys.intersection(_PROTECTED_HEADERS):
        raise ApiError(
            "UNTRUSTED_CONTEXT",
            "School, role and identity details come from your signed-in session, "
            "not from request headers.",
            status_code=403,
        )


def _gate_api_error(exc: GateError) -> ApiError:
    code = str(getattr(exc, "code", "GATE_BLOCKED"))
    mapping: dict[str, tuple[int, str, str]] = {
        "NOT_FOUND": (
            404,
            "NOT_FOUND",
            "The requested approval was not found in this school.",
        ),
        "EXPIRED": (
            409,
            "APPROVAL_EXPIRED",
            "This approval has expired. Prepare a new draft for approval.",
        ),
        "CONTENT_HASH_MISMATCH": (
            409,
            "CONTENT_CHANGED",
            "The approval content changed after it was staged. A named person must "
            "review it again before it can run.",
        ),
        "INVALID_STATE": (
            409,
            "INVALID_STATE",
            "This action has already been decided, so it can no longer be changed here.",
        ),
        "AUTHORIZATION_DENIED": (
            403,
            "FORBIDDEN",
            "Your role does not allow staging, deciding or running this action.",
        ),
        "TENANT_DENIED": (
            403,
            "FORBIDDEN",
            "This record belongs to a different school and cannot be accessed here.",
        ),
        "DUAL_CONTROL_REQUIRED": (
            409,
            "DUAL_CONTROL_REQUIRED",
            "Two different named staff members must approve this action. Ask "
            "another authorised approver to review it.",
        ),
        "DUAL_APPROVAL_REQUIRED": (
            409,
            "DUAL_CONTROL_REQUIRED",
            "Two different named staff members must approve this action. Ask "
            "another authorised approver to review it.",
        ),
        "INVALID_INPUT": (
            422,
            "INVALID_REQUEST",
            "Check the request fields and try again.",
        ),
        "APPROVAL_NOT_REQUIRED": (
            422,
            "INVALID_REQUEST",
            "Only actions that need approval can be staged in the Gate.",
        ),
        "IDEMPOTENCY_CONFLICT": (
            409,
            "IDEMPOTENCY_CONFLICT",
            "This idempotency key was already used for a different action.",
        ),
        "UNKNOWN_HANDLER": (
            422,
            "HANDLER_UNAVAILABLE",
            "This action cannot run yet because no approved handler is connected in "
            "this deployment. Nothing was sent or changed.",
        ),
        "RETRY_REQUIRED": (
            409,
            "RETRY_REQUIRED",
            "This action failed earlier and needs an explicit retry.",
        ),
        "DEAD_LETTER": (
            409,
            "DEAD_LETTER",
            "This action has exhausted its retries and needs manual review.",
        ),
        "ALREADY_SUCCEEDED": (
            409,
            "ALREADY_COMPLETED",
            "This action already completed, so it cannot be retried.",
        ),
        "NOT_APPROVED": (
            409,
            "NOT_APPROVED",
            "A named member of staff must approve this action before it can run. "
            "Nothing was sent or changed.",
        ),
        "IN_PROGRESS": (
            409,
            "IN_PROGRESS",
            "This action is already running.",
        ),
        "TOKEN_INVALID": (
            409,
            "APPROVAL_TOKEN_INVALID",
            "The approval token is not valid for this action. Nothing was sent or changed.",
        ),
        "TOKEN_CONTEXT_MISMATCH": (
            409,
            "APPROVAL_TOKEN_INVALID",
            "The approval token does not match this action. Nothing was sent or changed.",
        ),
        "TOKEN_SUPERSEDED": (
            409,
            "APPROVAL_TOKEN_INVALID",
            "This approval token was replaced by a newer decision. Nothing was sent or changed.",
        ),
        "DIRECT_CALL_REJECTED": (
            403,
            "FORBIDDEN",
            "Actions can only run through the approved outbox with a valid approval token.",
        ),
        "GATE_BLOCKED": (
            422,
            "GATE_BLOCKED",
            "The Gate refused this action because it does not meet the approval rules.",
        ),
    }
    if code in mapping:
        status, api_code, message = mapping[code]
        raise ApiError(api_code, message, status_code=status) from None
    raise ApiError(
        "GATE_ERROR",
        "The approval action could not be completed. Review the request and try again.",
        status_code=409,
    ) from None


def _work_api_error(exc: WorkQueueError) -> NoReturn:
    code = str(getattr(exc, "code", "WORK_QUEUE_ERROR"))
    mapping: dict[str, tuple[int, str, str]] = {
        "NOT_FOUND": (
            404,
            "NOT_FOUND",
            "The requested work item was not found in this school.",
        ),
        "INVALID_INPUT": (
            422,
            "INVALID_REQUEST",
            "Check the work item fields and try again.",
        ),
        "INVALID_STATE": (
            409,
            "INVALID_STATE",
            "This work item cannot be changed in its current state.",
        ),
        "GATE_BLOCKED": (
            409,
            "GATE_BLOCKED",
            "This work item needs a linked, approved Gate action first. Nothing was changed.",
        ),
        "OUTCOME_UNVERIFIED": (
            409,
            "OUTCOME_UNVERIFIED",
            "Completion needs a successful outbox execution for the approved action. "
            "Nothing was changed.",
        ),
        "CONFIG_ERROR": (
            503,
            "SERVICE_UNAVAILABLE",
            "The work queue is not fully configured in this deployment. Try again shortly.",
        ),
    }
    if code in mapping:
        status, api_code, message = mapping[code]
        raise ApiError(api_code, message, status_code=status) from None
    raise ApiError(
        "WORK_QUEUE_ERROR",
        "The work queue could not complete that request. Please try again.",
        status_code=409,
    ) from None


def _privilege_api_error(exc: BaseException | None = None) -> NoReturn:
    message = "Your role does not allow that action."
    if isinstance(exc, TenantViolation):
        message = "That record belongs to a different school and cannot be accessed here."
    raise ApiError("FORBIDDEN", message, status_code=403) from None


def _parse_action_class(value: str) -> ActionClass:
    try:
        return ActionClass(value)
    except ValueError:
        try:
            return ActionClass[value.upper()]
        except KeyError:
            raise ApiError(
                "INVALID_REQUEST",
                "Choose a valid action class such as DRAFT_INTERNAL, EXTERNAL_SEND "
                "or HIGH_STAKES.",
                status_code=422,
            ) from None


def _parse_autonomy_level(value: str) -> AutonomyLevel:
    text = str(value).strip().upper()
    try:
        if text in AutonomyLevel.__members__:
            return AutonomyLevel[text]
        return AutonomyLevel(int(text))
    except (KeyError, ValueError):
        raise ApiError(
            "INVALID_REQUEST",
            "Choose a valid autonomy level from L0 to L5.",
            status_code=422,
        ) from None


def _inbox(state: GateRouteState, actor: ActorContext) -> ApprovalInboxService:
    key = f"{actor.group_id}|{actor.school_id}|{actor.actor_id}"
    inbox = state.inboxes.get(key)
    if inbox is None:
        inbox = ApprovalInboxService(approvals=state.approvals, actor=actor)
        state.inboxes[key] = inbox
    return inbox


def _outbox_summary(record: OutboxRecord | None) -> dict[str, Any] | None:
    if record is None:
        return None
    # Never surface the raw last_error string (it may contain internal detail).
    return {
        "id": record.id,
        "approval_id": record.approval_id,
        "action_type": record.action_type,
        "action_class": record.action_class,
        "idempotency_key": record.idempotency_key,
        "status": record.status.value,
        "attempts": record.attempts,
        "max_attempts": record.max_attempts,
        "result": record.result,
    }


def _dispatch_response(approval_id: str, result: DispatchResult) -> dict[str, Any]:
    record = result.record
    if record is None:
        raise ApiError(
            "OUTBOX_FAILED",
            "The approved action did not run through the outbox. Nothing was sent or changed.",
            status_code=409,
        )
    status = record.status.value
    if status != "SUCCEEDED":
        message = (
            "The approved action did not complete. It is safe to retry from the "
            "retry action; nothing was sent or changed."
            if status == "FAILED"
            else "The approved action exhausted its retries and needs manual review."
        )
        raise ApiError(
            "OUTBOX_FAILED",
            message,
            status_code=409,
            details=[
                {
                    "field": "outbox",
                    "issue": f"status={status}; attempts={record.attempts}; max_attempts={record.max_attempts}",
                }
            ],
        )
    message = (
        "This action had already completed. The earlier result is shown and nothing ran again."
        if result.replayed
        else "The approved action ran through the replay-safe outbox."
    )
    return {
        "approval_id": approval_id,
        "status": status,
        "replayed": result.replayed,
        "outbox": _outbox_summary(record),
        "result": result.result,
        "message": message,
    }


def _approved_token(
    state: GateRouteState,
    actor: ActorContext,
    approval_id: str,
    supplied_token: Optional[str],
) -> str:
    try:
        approval = state.approvals.get(actor, approval_id)
    except GateError as exc:
        _gate_api_error(exc)
    if approval.status is not ApprovalStatus.APPROVED:
        raise ApiError(
            "NOT_APPROVED",
            "A named member of staff must approve this action before it can run. "
            "Nothing was sent or changed.",
            status_code=409,
        )
    token = supplied_token or approval.approval_token
    if not token:
        raise ApiError(
            "APPROVAL_TOKEN_UNAVAILABLE",
            "This approval has no active approval token. Ask a named approver to "
            "review it again.",
            status_code=409,
        )
    return token


def _present_work_item(item: WorkItem, *, now: datetime) -> dict[str, Any]:
    data = item.to_dict()
    closed = item.status.value in _CLOSED_WORK_STATUSES
    overdue = bool(
        item.due_at is not None and not closed and now > item.due_at
    )
    data["overdue"] = overdue
    data["sla_status"] = (
        "CLOSED" if closed else ("OVERDUE" if overdue else "ON_TRACK")
    )
    data["sla_escalation"] = (
        "OVERDUE_NEEDS_LEADERSHIP" if overdue else None
    )
    return data


def _present_today_task(item: WorkItem) -> TodayTask:
    return TodayTask(
        task_id=item.item_id,
        group_id=item.group_id,
        school_id=item.school_id,
        title=item.title,
        owner_role="",
        owner_actor_id=item.owner_id,
        status=item.status.value,
        due_date=(
            item.due_at.isoformat()
            if item.due_at is not None
            else item.created_at.date().isoformat()
        ),
        source_type=item.source,
        source_id=item.item_id,
        evidence_ids=item.evidence_refs,
        created_at=item.created_at.isoformat(),
    )


def _artifact_summary(record: InvestigationRecord) -> dict[str, Any]:
    artifact = record.artifact
    return {
        "artifact_id": record.artifact_id,
        "record_id": record.record_id,
        "title": artifact.title,
        "topic": artifact.topic,
        "pattern": record.pattern,
        "status": artifact.status,
        "created_at": record.created_at,
        "as_of": record.as_of,
        "owner_actor_id": record.owner_actor_id,
        "record_version": record.record_version,
        "replay_hash": record.replay_hash,
        "evidence_count": len(artifact.evidence_ledger),
        "finding_count": len(artifact.findings),
        "action_count": len(artifact.actions),
        "caveat_count": len(artifact.caveats),
    }


def build_gate_router(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
) -> APIRouter:
    """Build the Gate/Today/work-queue/notifications/artifacts router."""
    effective_clock = clock if clock is not None else _utcnow
    signing_secret: str | bytes = (
        settings.session_secret
        if settings.session_secret
        else secrets.token_urlsafe(32)
    )
    database_url = getattr(settings, "database_url", None)
    if isinstance(database_url, str) and database_url.strip():
        from app.durable_gate import (
            PgApprovalService,
            PgAuditLog,
            PgOutboxDispatcher,
        )
        from app.durable_workspace import (
            PgInvestigationRepository,
            PgNotificationStateStore,
            PgWorkQueueService,
        )

        audit = PgAuditLog(database_url, clock=effective_clock)
        approvals = PgApprovalService(
            dsn=database_url,
            audit=audit,
            signing_secret=signing_secret,
            clock=effective_clock,
        )
        outbox = PgOutboxDispatcher(
            dsn=database_url,
            approvals=approvals,
            audit=audit,
            signing_secret=signing_secret,
            clock=effective_clock,
        )
        work_queue = PgWorkQueueService(
            database_url,
            audit=audit,
            approvals=approvals,
            outbox=outbox,
            clock=effective_clock,
        )
        artifacts = PgInvestigationRepository(
            database_url,
            audit=audit,
            clock=effective_clock,
        )
        notification_store = PgNotificationStateStore(
            database_url,
            clock=effective_clock,
        )
    else:
        audit = AuditLog(clock=effective_clock)
        approvals = ApprovalService(
            audit=audit,
            signing_secret=signing_secret,
            clock=effective_clock,
        )
        outbox = OutboxDispatcher(
            approvals=approvals,
            audit=audit,
            signing_secret=signing_secret,
            clock=effective_clock,
        )
        work_queue = WorkQueueService(
            audit=audit,
            approvals=approvals,
            outbox=outbox,
            clock=effective_clock,
        )
        artifacts = InvestigationRepository(audit=audit, clock=effective_clock)
        notification_store = None
    notifications = ApprovalNotificationService(
        approvals=approvals,
        audit=audit,
        clock=effective_clock,
    )
    state = GateRouteState(
        clock=effective_clock,
        audit=audit,
        approvals=approvals,
        outbox=outbox,
        work_queue=work_queue,
        notifications=notifications,
        artifacts=artifacts,
        notification_store=notification_store,
    )

    router = APIRouter(prefix="/api/enterprise/v1", tags=["gate"])
    # Expose the in-memory service bundle for integration tests / mounting code.
    router.gate_state = state  # type: ignore[attr-defined]

    # ------------------------------------------------------------------
    # Today
    # ------------------------------------------------------------------
    @router.get("/today")
    def get_today(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        if not settings.feature_enabled(TODAY_FLAG):
            raise ApiError(
                "FEATURE_DISABLED",
                "The Today view is not enabled for this school yet. Ask an "
                "administrator to turn it on.",
                status_code=403,
            )
        try:
            work_items = work_queue.list_items(actor)
        except PrivilegeViolation:
            work_items = ()
        except WorkQueueError as exc:
            _work_api_error(exc)
        today_tasks = tuple(
            _present_today_task(item)
            for item in work_items
            if item.status.value in ("OPEN", "IN_PROGRESS")
        )
        proactive_cards: list[dict[str, Any]] = []
        brief_meta: dict[str, Any] = {"signals": 0, "cases": 0}
        rhythm = None
        dataset = workspace_dataset_for(request.app, actor)
        if dataset_supports_actor(dataset, actor):
            try:
                runtime = getattr(request.app.state, "proactive_runtime", None)
                if not isinstance(runtime, ProactiveRuntime):
                    runtime = get_runtime_for_app(
                        request.app,
                        audit=state.audit,
                        approvals=state.approvals,
                        dispatcher=state.outbox,
                        clock=effective_clock,
                    )
                brief = runtime.brief(dataset, actor, now=effective_clock())
                if brief is not None:
                    proactive_cards = [
                        card.to_dict()
                        for card in brief.today.cards
                        if card.bucket in ("DECIDE_NOW", "APPROVE", "REVIEW_TODAY", "FYI", "WATCHING")
                    ]
                    brief_meta = {
                        "signals": len(brief.signals),
                        "cases": len(brief.cases),
                    }
                rhythm = runtime.calendar_for(actor).to_school_rhythm()
            except (TenantViolation, PrivilegeViolation, ValueError, RepositoryError):
                # A malformed/stale tenant pipeline must not break the brief;
                # Today falls back to approvals + work tasks honestly.
                proactive_cards = []
                rhythm = None
        view = TodayService(
            approvals=approvals,
            tasks=today_tasks,
            clock=effective_clock,
            rhythm=rhythm,
        ).build(actor)
        payload = view.to_dict()
        if proactive_cards:
            existing = {str(card.get("card_id") or "") for card in payload.get("cards", [])}
            merged = list(payload.get("cards", []))
            for card in proactive_cards:
                if str(card.get("card_id") or "") not in existing:
                    merged.append(card)
                    existing.add(str(card.get("card_id") or ""))
            bucket_order = {"DECIDE_NOW": 0, "APPROVE": 1, "REVIEW_TODAY": 2, "FYI": 3, "WATCHING": 4}
            merged.sort(
                key=lambda card: (
                    bucket_order.get(str(card.get("bucket") or ""), 9),
                    -float(card.get("priority") or 0),
                    str(card.get("card_id") or ""),
                )
            )
            counts = {name: 0 for name in bucket_order}
            for card in merged:
                bucket = str(card.get("bucket") or "")
                if bucket in counts:
                    counts[bucket] += 1
            payload["cards"] = merged
            payload["counts"] = counts
            payload["empty"] = not merged
            payload["empty_message"] = None if merged else "No items need your attention right now."
            if view.local_date is None and brief is not None:
                payload["school_day"] = brief.today.school_day
                payload["rhythm_note"] = brief.today.rhythm_note
                payload["local_date"] = brief.today.local_date
        event_runtime = getattr(request.app.state, "event_worker", None)
        event_cards = (
            event_runtime._visible_cards(actor)
            if event_runtime is not None
            else []
        )
        if event_cards:
            existing = {str(card.get("card_id") or "") for card in payload.get("cards", [])}
            merged = list(payload.get("cards", []))
            for card in event_cards:
                if str(card.get("card_id") or "") not in existing:
                    merged.append(card)
                    existing.add(str(card.get("card_id") or ""))
            payload["cards"] = merged
            counts = {name: 0 for name in ("DECIDE_NOW", "APPROVE", "REVIEW_TODAY", "FYI", "WATCHING")}
            for card in merged:
                bucket = str(card.get("bucket") or "")
                if bucket in counts:
                    counts[bucket] += 1
            payload["counts"] = counts
            payload["empty"] = not merged
            payload["empty_message"] = None if merged else payload.get("empty_message")
        payload["feature_flag"] = TODAY_FLAG
        payload["proactive"] = brief_meta
        return payload

    @router.get("/events")
    def list_events(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        runtime = getattr(request.app.state, "event_worker", None)
        events = runtime.events(actor) if runtime is not None else []
        return {"status": "ok", "events": events, "count": len(events)}

    @router.post("/events/poll")
    def poll_events(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        runtime = getattr(request.app.state, "event_worker", None)
        if (
            runtime is None
            or (runtime.actor.group_id, runtime.actor.school_id) != (actor.group_id, actor.school_id)
            or actor.actor_type != "staff"
            or not actor.has_role("it_admin")
            or not actor.has_scope(f"school:{actor.school_id}")
        ):
            raise ApiError("MISSING_SCOPE", "A school administrator can refresh the configured connector worker.", status_code=403)
        return {"status": "ok", **runtime.poll_once()}

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------
    @router.get("/approvals")
    def list_approvals(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        inbox = _inbox(state, actor)
        payload = inbox.list_inbox()
        payload["outbox_records"] = [
            _outbox_summary(record) for record in outbox.records(actor)
        ]
        return payload

    @router.get("/approvals/{approval_id}")
    def get_approval(approval_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            return _inbox(state, actor).get_item(approval_id)
        except GateError as exc:
            _gate_api_error(exc)

    @router.post("/approvals", status_code=201)
    def stage_approval(
        payload: StageApprovalRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        bad_keys = sorted(set(payload.payload).intersection(_PROTECTED_PAYLOAD_KEYS))
        if bad_keys:
            raise ApiError(
                "UNTRUSTED_CONTEXT",
                "School, role and identity details come from your signed-in "
                "session and cannot be supplied in the approval payload.",
                status_code=403,
            )
        if payload.expires_at is not None and payload.expires_in_minutes is not None:
            raise ApiError(
                "INVALID_REQUEST",
                "Provide either expires_at or expires_in_minutes, not both.",
                status_code=422,
            )
        ts = effective_clock()
        if ts.tzinfo is None:
            raise ApiError(
                "SERVICE_UNAVAILABLE",
                "The service clock is not configured correctly. Try again shortly.",
                status_code=503,
            )
        if payload.expires_at is not None:
            if payload.expires_at.tzinfo is None:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The approval expiry must include a timezone.",
                    status_code=422,
                )
            expires_at = payload.expires_at
        else:
            minutes = payload.expires_in_minutes or 60
            expires_at = ts + timedelta(minutes=minutes)
        action_class = _parse_action_class(payload.action_class)
        autonomy = _parse_autonomy_level(payload.autonomy_level)
        try:
            approval = approvals.stage(
                actor,
                action_type=payload.action_type.strip(),
                action_class=action_class,
                autonomy_level=autonomy,
                payload=payload.payload,
                destination=payload.destination.strip(),
                recipients=tuple(payload.recipients),
                idempotency_key=payload.idempotency_key.strip(),
                expires_at=expires_at,
                recommendation=payload.recommendation,
                risk_notes=tuple(payload.risk_notes),
                evidence_ids=tuple(payload.evidence_ids),
                metric_definitions=payload.metric_definitions,
                policy_checks=payload.policy_checks,
            )
        except GateError as exc:
            _gate_api_error(exc)
        presented = _inbox(state, actor).get_item(approval.id)
        presented["message"] = (
            "The action is staged and waits for a named human decision. Nothing "
            "was sent or changed."
        )
        return presented

    @router.post("/approvals/{approval_id}/approve")
    def approve_approval(
        approval_id: str,
        request: Request,
        payload: DecisionRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or DecisionRequest()
        inbox = _inbox(state, actor)
        try:
            item = inbox.approve(
                approval_id,
                reason=body.reason,
            )
        except GateError as exc:
            _gate_api_error(exc)
        except ValueError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) if str(exc).strip() else "Check the decision fields and try again.",
                status_code=422,
            ) from None
        if item["status"] == ApprovalStatus.PENDING_HUMAN_APPROVAL.value:
            item["message"] = (
                "Your approval was recorded, but a second different named approver "
                "is still needed. Nothing has run yet."
            )
        else:
            item["message"] = (
                "The action is approved. It has not been executed yet; use the "
                "execute action to run it through the outbox."
            )
        return item

    @router.post("/approvals/{approval_id}/reject")
    def reject_approval(
        approval_id: str,
        request: Request,
        payload: DecisionRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or DecisionRequest()
        if not body.reason.strip():
            raise ApiError(
                "INVALID_REQUEST",
                "Add a short reason before rejecting this action.",
                status_code=422,
            )
        inbox = _inbox(state, actor)
        try:
            item = inbox.reject(approval_id, reason=body.reason)
        except GateError as exc:
            _gate_api_error(exc)
        except ValueError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) if str(exc).strip() else "Add a short reason before rejecting this action.",
                status_code=422,
            ) from None
        item["message"] = (
            "The action is rejected. Nothing was sent or changed."
        )
        return item

    @router.post("/approvals/{approval_id}/request-changes")
    def request_approval_changes(
        approval_id: str,
        request: Request,
        payload: DecisionRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or DecisionRequest()
        if not body.reason.strip():
            raise ApiError(
                "INVALID_REQUEST",
                "Add a short reason so the proposer knows what to change.",
                status_code=422,
            )
        try:
            approval = approvals.request_changes(
                actor, approval_id, reason=body.reason
            )
        except GateError as exc:
            _gate_api_error(exc)
        item = _inbox(state, actor).get_item(approval.id)
        item["message"] = (
            "Changes were requested and the action is no longer approved. Nothing "
            "was sent or changed."
        )
        return item

    @router.post("/approvals/{approval_id}/execute")
    def execute_approval(
        approval_id: str,
        request: Request,
        payload: ExecuteRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or ExecuteRequest()
        token = _approved_token(
            state, actor, approval_id, body.approval_token
        )
        try:
            result = outbox.dispatch(actor, approval_id, token)
        except GateError as exc:
            _gate_api_error(exc)
        return _dispatch_response(approval_id, result)

    @router.post("/approvals/{approval_id}/retry")
    def retry_approval(
        approval_id: str,
        request: Request,
        payload: ExecuteRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or ExecuteRequest()
        token = _approved_token(
            state, actor, approval_id, body.approval_token
        )
        try:
            result = outbox.retry(actor, approval_id, token)
        except GateError as exc:
            _gate_api_error(exc)
        response = _dispatch_response(approval_id, result)
        response["message"] = (
            "The retry completed through the replay-safe outbox."
        )
        return response

    # ------------------------------------------------------------------
    # Work queue / tasks / handoffs / decisions
    # ------------------------------------------------------------------
    @router.get("/work-queue/tasks")
    def list_work_tasks(
        request: Request,
        status: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        try:
            items = work_queue.list_items(actor, status=status, owner_id=owner_id)
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        except TenantViolation as exc:
            _privilege_api_error(exc)
        except WorkQueueError as exc:
            _work_api_error(exc)
        now = effective_clock()
        presented = [_present_work_item(item, now=now) for item in items]
        return {"items": presented, "count": len(presented)}

    @router.post("/work-queue/tasks", status_code=201)
    def create_work_task(
        payload: CreateTaskRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        try:
            item = work_queue.create(
                actor,
                title=payload.title,
                source=payload.source,
                owner_id=payload.owner_id,
                due_at=payload.due_at,
                evidence_refs=payload.evidence_refs,
                approval_id=payload.approval_id,
                requires_gate=payload.requires_gate,
                note=payload.note,
            )
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        except TenantViolation as exc:
            _privilege_api_error(exc)
        except WorkQueueError as exc:
            _work_api_error(exc)
        return _present_work_item(item, now=effective_clock())

    @router.post("/work-queue/tasks/{item_id}/complete")
    def complete_work_task(
        item_id: str,
        request: Request,
        payload: CompleteTaskRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor(request)
        body = payload or CompleteTaskRequest()
        try:
            item = work_queue.complete(
                actor,
                item_id,
                note=body.note,
                outcome_ref=body.outcome_ref,
            )
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        except TenantViolation as exc:
            _privilege_api_error(exc)
        except WorkQueueError as exc:
            _work_api_error(exc)
        return _present_work_item(item, now=effective_clock())

    @router.get("/work-queue/handoffs")
    def list_handoffs(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            items = work_queue.list_items(actor)
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        handoffs: list[dict[str, Any]] = []
        for item in items:
            for entry in item.decision_log:
                if entry.event != "handoff":
                    continue
                handoffs.append(
                    {
                        "handoff_id": f"{item.item_id}:{entry.sequence}",
                        "item_id": item.item_id,
                        "title": item.title,
                        "sequence": entry.sequence,
                        "at": entry.at,
                        "actor_id": entry.actor_id,
                        "from_owner_id": None,
                        "current_owner_id": item.owner_id,
                        "reason": entry.note,
                        "current_status": item.status.value,
                    }
                )
        handoffs.sort(key=lambda h: (h["at"], h["item_id"], h["sequence"]))
        return {"handoffs": handoffs, "count": len(handoffs)}

    @router.post("/work-queue/handoffs", status_code=201)
    def create_handoff(payload: HandoffRequest, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            before = work_queue.get(actor, payload.item_id)
            item = work_queue.handoff(
                actor,
                payload.item_id,
                to_owner_id=payload.to_owner_id,
                reason=payload.reason,
            )
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        except TenantViolation as exc:
            _privilege_api_error(exc)
        except WorkQueueError as exc:
            _work_api_error(exc)
        entry = item.decision_log[-1]
        return {
            "item": _present_work_item(item, now=effective_clock()),
            "handoff": {
                "handoff_id": f"{item.item_id}:{entry.sequence}",
                "item_id": item.item_id,
                "from_owner_id": before.owner_id,
                "to_owner_id": item.owner_id,
                "at": entry.at,
                "actor_id": entry.actor_id,
                "reason": entry.note,
            },
        }

    @router.get("/work-queue/decisions")
    def list_decisions(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            items = work_queue.list_items(actor)
        except PrivilegeViolation as exc:
            _privilege_api_error(exc)
        decisions: list[dict[str, Any]] = []
        for item in items:
            for entry in item.decision_log:
                decisions.append(
                    {
                        "decision_id": f"{item.item_id}:{entry.sequence}",
                        "item_id": item.item_id,
                        "title": item.title,
                        "sequence": entry.sequence,
                        **entry.to_dict(),
                    }
                )
        decisions.sort(
            key=lambda d: (d["at"], d["item_id"], d["sequence"])
        )
        return {"decisions": decisions, "count": len(decisions)}

    # ------------------------------------------------------------------
    # Notifications (staged in-app only; no external send)
    # ------------------------------------------------------------------
    @router.get("/notifications")
    def list_notifications(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            deliveries = notifications.pending_notifications(
                actor, now=effective_clock(), channel="mobile_web"
            )
        except (KeyError, ValueError):
            raise ApiError(
                "INVALID_REQUEST",
                "The notifications timezone is not valid for this account.",
                status_code=422,
            ) from None
        items: list[dict[str, Any]] = []
        for delivery in deliveries:
            notification_id = f"ntf-{delivery.approval_id}"
            if state.notification_store is not None:
                stored = state.notification_store.get(actor, notification_id)
                if stored in ("dismissed", "acknowledged"):
                    item_status = stored
                else:
                    item_status = "pending"
            else:
                key = _notification_key(actor, notification_id)
                if key in state.notification_dismissed:
                    item_status = "dismissed"
                elif key in state.notification_acknowledged:
                    item_status = "acknowledged"
                else:
                    item_status = "pending"
            items.append(
                {
                    "notification_id": notification_id,
                    "approval_id": delivery.approval_id,
                    "channel": delivery.channel,
                    "priority_score": delivery.priority_score,
                    "why_visible": delivery.why_visible,
                    "disposition": delivery.disposition,
                    "content_hash": delivery.content_hash,
                    "at": delivery.at,
                    "status": item_status,
                    "outbound_sent": False,
                }
            )
        counts = {"pending": 0, "dismissed": 0, "acknowledged": 0}
        for item in items:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        return {
            "notifications": items,
            "counts": counts,
            "delivery_mode": "staged_in_app",
        }

    def _notification_action(
        actor: ActorContext, notification_id: str, action: str
    ) -> dict[str, Any]:
        if not notification_id.startswith("ntf-"):
            raise ApiError(
                "NOT_FOUND",
                "The requested notification was not found in this school.",
                status_code=404,
            )
        approval_id = notification_id[len("ntf-") :]
        try:
            approval = approvals.get(actor, approval_id)
        except GateError as exc:
            if getattr(exc, "code", "") in ("NOT_FOUND", "TENANT_DENIED"):
                raise ApiError(
                    "NOT_FOUND",
                    "The requested notification was not found in this school.",
                    status_code=404,
                ) from None
            _gate_api_error(exc)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise ApiError(
                "NOTIFICATION_CLOSED",
                "This notification is no longer waiting for attention. Nothing was changed.",
                status_code=409,
            )
        key = _notification_key(actor, notification_id)
        if action == "dismiss":
            if state.notification_store is not None:
                state.notification_store.set(actor, notification_id, "dismissed")
            else:
                state.notification_dismissed.add(key)
                state.notification_acknowledged.discard(key)
            message = "Notification dismissed in the app. Nothing was sent externally."
        else:
            if state.notification_store is not None:
                state.notification_store.set(actor, notification_id, "acknowledged")
            else:
                state.notification_acknowledged.add(key)
                state.notification_dismissed.discard(key)
            message = "Notification acknowledged in the app. Nothing was sent externally."
        return {
            "notification_id": notification_id,
            "approval_id": approval_id,
            "status": "dismissed" if action == "dismiss" else "acknowledged",
            "outbound_sent": False,
            "message": message,
        }

    @router.post("/notifications/{notification_id}/dismiss")
    def dismiss_notification(
        notification_id: str, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        return _notification_action(actor, notification_id, "dismiss")

    @router.post("/notifications/{notification_id}/acknowledge")
    def acknowledge_notification(
        notification_id: str, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        return _notification_action(actor, notification_id, "acknowledge")

    # ------------------------------------------------------------------
    # Artifacts (metadata / preview only; tenant-scoped)
    # ------------------------------------------------------------------
    @router.get("/artifacts")
    def list_artifacts(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        if actor.actor_type != "staff":
            raise ApiError(
                "FORBIDDEN",
                "Artifacts are only available to signed-in school staff.",
                status_code=403,
            )
        records = artifacts.list(actor)
        items = [_artifact_summary(record) for record in records]
        return {"artifacts": items, "count": len(items)}

    @router.get("/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        if actor.actor_type != "staff":
            raise ApiError(
                "FORBIDDEN",
                "Artifacts are only available to signed-in school staff.",
                status_code=403,
            )
        matched: InvestigationRecord | None = None
        for record in artifacts.list(actor):
            if record.artifact_id == artifact_id or record.record_id == artifact_id:
                matched = record
                break
        if matched is None:
            raise ApiError(
                "NOT_FOUND",
                "The requested artifact was not found in this school.",
                status_code=404,
            )
        artifact = matched.artifact
        return {
            "artifact": _artifact_summary(matched),
            "preview": {
                "title": artifact.title,
                "topic": artifact.topic,
                "status": artifact.status,
                "as_of": artifact.as_of,
                "assumptions": list(artifact.assumptions),
                "caveats": list(artifact.caveats),
                "findings": [finding.to_dict() for finding in artifact.findings],
                "hypotheses": [
                    hypothesis.to_dict() for hypothesis in artifact.hypotheses
                ],
                "decompositions": [
                    decomposition.to_dict() for decomposition in artifact.decompositions
                ],
                "evidence_ids": [
                    item.evidence_id for item in artifact.evidence_ledger
                ],
                "actions": [
                    {
                        "action_id": action.action_id,
                        "title": action.title,
                        "action_class": action.action_class,
                        "autonomy_level": action.autonomy_level,
                        "destination": action.destination,
                    }
                    for action in artifact.actions
                ],
                "data_quality": [
                    dict(entry) for entry in artifact.data_quality
                ],
            },
        }

    return router
