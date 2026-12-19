"""Replay-safe outbox dispatcher bound to signed approval tokens."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional

from alan_platform.tenancy import ActorContext
from gate.approvals import (
    Approval,
    ApprovalService,
    ApprovalStatus,
    ContentHashMismatch,
    GateError,
    TokenError,
    verify_approval_token,
)
from gate.audit import AuditLog


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OutboxError(GateError):
    pass


class DirectHandlerCallRejected(OutboxError):
    def __init__(self) -> None:
        super().__init__(
            "direct handler call rejected: execute only through the approved "
            "outbox dispatcher with a valid signed approval token",
            code="DIRECT_CALL_REJECTED",
        )


class UnknownHandler(OutboxError):
    def __init__(self, action_type: str) -> None:
        super().__init__(
            f"no guarded handler registered for action_type: {action_type}",
            code="UNKNOWN_HANDLER",
        )


class OutboxStatus(str, Enum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    DEAD_LETTER = "DEAD_LETTER"


@dataclass
class OutboxRecord:
    id: str
    group_id: str
    school_id: str
    approval_id: str
    action_type: str
    action_class: str
    idempotency_key: str
    status: OutboxStatus
    attempts: int
    max_attempts: int
    result: Any = None
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    compensation_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "approval_id": self.approval_id,
            "action_type": self.action_type,
            "action_class": self.action_class,
            "idempotency_key": self.idempotency_key,
            "status": self.status.value,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "result": self.result,
            "last_error": self.last_error,
            "compensation_note": self.compensation_note,
        }


@dataclass(frozen=True)
class DispatchResult:
    record: Optional[OutboxRecord]
    result: Any
    replayed: bool
    dry_run: bool


class _ExecutionLease:
    """Capability object minted only inside the dispatcher."""

    __slots__ = (
        "dispatcher_id",
        "approval_id",
        "idempotency_key",
        "handler_name",
        "dry_run",
        "active",
        "consumed",
    )

    def __init__(
        self,
        *,
        dispatcher_id: int,
        approval_id: str,
        idempotency_key: str,
        handler_name: str,
        dry_run: bool,
    ) -> None:
        self.dispatcher_id = dispatcher_id
        self.approval_id = approval_id
        self.idempotency_key = idempotency_key
        self.handler_name = handler_name
        self.dry_run = dry_run
        self.active = True
        self.consumed = False

    def revoke(self) -> None:
        self.active = False


class GuardedHandler(ABC):
    """Base handler; refuses direct calls without a live dispatcher lease."""

    name: str = ""

    @abstractmethod
    def _run(
        self,
        payload: Mapping[str, Any],
        *,
        dry_run: bool,
    ) -> Any:
        """Perform the side effect (or a dry-run plan) for an approved action."""

    def handle(
        self,
        payload: Mapping[str, Any],
        *,
        lease: Optional[_ExecutionLease] = None,
        dry_run: bool = False,
    ) -> Any:
        if (
            not isinstance(lease, _ExecutionLease)
            or not lease.active
            or lease.consumed
            or lease.handler_name != self.name
            or lease.dry_run != dry_run
        ):
            raise DirectHandlerCallRejected()
        lease.consumed = True
        return self._run(dict(payload), dry_run=dry_run)

    def direct_call(self, payload: Mapping[str, Any]) -> Any:
        """Explicit seam used by tests/guards: direct execution is forbidden."""
        raise DirectHandlerCallRejected()


class OutboxDispatcher:
    def __init__(
        self,
        *,
        approvals: ApprovalService,
        audit: AuditLog,
        signing_secret: str | bytes,
        clock: Callable[[], datetime] = _utcnow,
        max_attempts: int = 3,
    ) -> None:
        self._approvals = approvals
        self._audit = audit
        self._secret = signing_secret
        self._clock = clock
        if max_attempts < 1:
            raise OutboxError("max_attempts must be >= 1", code="CONFIG_ERROR")
        self._max_attempts = max_attempts
        self._handlers: dict[str, GuardedHandler] = {}
        self._records: dict[tuple[str, str, str], OutboxRecord] = {}
        self._records_by_id: dict[str, OutboxRecord] = {}
        self._counter = 0

    @property
    def handler_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def register(self, handler: GuardedHandler) -> None:
        if not isinstance(handler, GuardedHandler):
            raise OutboxError(
                "only GuardedHandler instances may be registered",
                code="CONFIG_ERROR",
            )
        if not handler.name:
            raise OutboxError("handler name is required", code="CONFIG_ERROR")
        if handler.name in self._handlers:
            raise OutboxError(
                f"handler already registered: {handler.name}", code="CONFIG_ERROR"
            )
        self._handlers[handler.name] = handler

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise OutboxError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts

    def _audit_event(
        self,
        *,
        approval: Approval,
        actor_id: str,
        event_type: str,
        payload: Mapping[str, Any],
        ts: datetime,
        subject_id: Optional[str] = None,
    ) -> None:
        self._audit.append(
            group_id=approval.group_id,
            school_id=approval.school_id,
            actor_id=actor_id,
            event_type=event_type,
            subject_id=subject_id if subject_id is not None else approval.id,
            payload=payload,
            occurred_at=ts,
        )

    def _verify(
        self,
        actor: ActorContext,
        approval_id: str,
        token: str,
        ts: datetime,
    ) -> tuple[Approval, Any]:
        if actor.actor_type not in ("staff", "service"):
            raise OutboxError(
                "only staff or service identities can execute approvals",
                code="AUTHORIZATION_DENIED",
            )
        approval = self._approvals.get(actor, approval_id)
        try:
            claims = verify_approval_token(self._secret, token, now=ts)
        except TokenError as exc:
            self._audit_event(
                approval=approval,
                actor_id=actor.actor_id,
                event_type="token.rejected",
                payload={"code": exc.code, "reason": str(exc)},
                ts=ts,
            )
            raise
        if (
            claims.approval_id != approval.id
            or claims.group_id != approval.group_id
            or claims.school_id != approval.school_id
            or claims.idempotency_key != approval.idempotency_key
            or claims.action_type != approval.action_type
            or claims.content_hash != approval.content_hash
        ):
            exc = TokenError(
                "approval token does not match this approval",
                code="TOKEN_CONTEXT_MISMATCH",
            )
            self._audit_event(
                approval=approval,
                actor_id=actor.actor_id,
                event_type="token.rejected",
                payload={"code": exc.code, "reason": str(exc)},
                ts=ts,
            )
            raise exc
        if approval.status is not ApprovalStatus.APPROVED:
            raise GateError(
                f"approval is not approved (status={approval.status.value})",
                code="NOT_APPROVED",
            )
        if approval.approval_token is None or approval.approval_token != token:
            exc = TokenError(
                "approval token is not the current token for this approval",
                code="TOKEN_SUPERSEDED",
            )
            self._audit_event(
                approval=approval,
                actor_id=actor.actor_id,
                event_type="token.rejected",
                payload={"code": exc.code, "reason": str(exc)},
                ts=ts,
            )
            raise exc
        recomputed = approval.current_hash()
        if recomputed != approval.content_hash:
            self._audit.append(
                group_id=approval.group_id,
                school_id=approval.school_id,
                actor_id=actor.actor_id,
                event_type="approval.tampered",
                subject_id=approval.id,
                payload={"stored": approval.content_hash, "recomputed": recomputed},
                occurred_at=ts,
            )
            raise ContentHashMismatch("approval content changed after approval")
        return approval, claims

    def _load_handler(self, approval: Approval, *, actor_id: str, ts: datetime) -> GuardedHandler:
        handler = self._handlers.get(approval.action_type)
        if handler is None:
            self._audit_event(
                approval=approval,
                actor_id=actor_id,
                event_type="outbox.rejected",
                payload={"reason": "unknown handler", "action_type": approval.action_type},
                ts=ts,
            )
            raise UnknownHandler(approval.action_type)
        return handler

    def _run_handler(
        self,
        approval: Approval,
        record: OutboxRecord,
        handler: GuardedHandler,
        *,
        actor_id: str,
        ts: datetime,
        dry_run: bool,
    ) -> tuple[bool, Any, Optional[str]]:
        lease = _ExecutionLease(
            dispatcher_id=id(self),
            approval_id=approval.id,
            idempotency_key=approval.idempotency_key,
            handler_name=handler.name,
            dry_run=dry_run,
        )
        try:
            raw_result = handler.handle(
                dict(approval.payload), lease=lease, dry_run=dry_run
            )
            normalized = _normalize_result(raw_result)
            return True, normalized, None
        except Exception as exc:  # boundary records typed outbox failure
            return False, None, f"{type(exc).__name__}: {exc}"[:300]
        finally:
            lease.revoke()

    def dispatch(
        self,
        actor: ActorContext,
        approval_id: str,
        token: str,
        *,
        now: Optional[datetime] = None,
        dry_run: bool = False,
    ) -> DispatchResult:
        ts = self._now(now)
        approval, _claims = self._verify(actor, approval_id, token, ts)
        handler = self._load_handler(approval, actor_id=actor.actor_id, ts=ts)
        key = (approval.group_id, approval.school_id, approval.idempotency_key)
        existing = self._records.get(key)
        if existing is not None:
            if existing.approval_id != approval.id:
                raise OutboxError(
                    "idempotency key belongs to a different approval",
                    code="IDEMPOTENCY_CONFLICT",
                )
            if existing.status is OutboxStatus.SUCCEEDED:
                self._audit_event(
                    approval=approval,
                    actor_id=actor.actor_id,
                    event_type="outbox.replayed",
                    payload={
                        "idempotency_key": existing.idempotency_key,
                        "outbox_id": existing.id,
                    },
                    ts=ts,
                )
                return DispatchResult(
                    record=existing,
                    result=existing.result,
                    replayed=True,
                    dry_run=dry_run,
                )
            if existing.status is OutboxStatus.FAILED:
                raise OutboxError(
                    "failed outbox action requires an explicit retry",
                    code="RETRY_REQUIRED",
                )
            if existing.status is OutboxStatus.DEAD_LETTER:
                raise OutboxError(
                    "outbox action is dead-lettered", code="DEAD_LETTER"
                )
            raise OutboxError(
                "outbox action is already running", code="IN_PROGRESS"
            )

        if dry_run:
            lease = _ExecutionLease(
                dispatcher_id=id(self),
                approval_id=approval.id,
                idempotency_key=approval.idempotency_key,
                handler_name=handler.name,
                dry_run=True,
            )
            try:
                plan = handler.handle(dict(approval.payload), lease=lease, dry_run=True)
                self._audit_event(
                    approval=approval,
                    actor_id=actor.actor_id,
                    event_type="outbox.dry_run",
                    payload={"action_type": approval.action_type, "handler": handler.name},
                    ts=ts,
                )
                return DispatchResult(
                    record=None, result=plan, replayed=False, dry_run=True
                )
            finally:
                lease.revoke()

        self._counter += 1
        record = OutboxRecord(
            id=f"out_{self._counter:06d}",
            group_id=approval.group_id,
            school_id=approval.school_id,
            approval_id=approval.id,
            action_type=approval.action_type,
            action_class=approval.action_class.value,
            idempotency_key=approval.idempotency_key,
            status=OutboxStatus.RUNNING,
            attempts=1,
            max_attempts=self._max_attempts,
            created_at=ts,
            updated_at=ts,
        )
        self._records[key] = record
        self._records_by_id[record.id] = record
        self._audit_event(
            approval=approval,
            actor_id=actor.actor_id,
            event_type="outbox.started",
            payload={
                "outbox_id": record.id,
                "action_type": approval.action_type,
                "attempts": record.attempts,
            },
            ts=ts,
        )
        ok, result, error = self._run_handler(
            approval, record, handler, actor_id=actor.actor_id, ts=ts, dry_run=False
        )
        self._finish_attempt(
            approval,
            record,
            handler,
            actor_id=actor.actor_id,
            ts=ts,
            ok=ok,
            result=result,
            error=error,
        )
        return DispatchResult(
            record=record,
            result=record.result,
            replayed=False,
            dry_run=False,
        )

    def _finish_attempt(
        self,
        approval: Approval,
        record: OutboxRecord,
        handler: GuardedHandler,
        *,
        actor_id: str,
        ts: datetime,
        ok: bool,
        result: Any,
        error: Optional[str],
    ) -> None:
        record.updated_at = ts
        if ok:
            record.status = OutboxStatus.SUCCEEDED
            record.result = result
            record.last_error = None
            self._audit_event(
                approval=approval,
                actor_id=actor_id,
                event_type="outbox.succeeded",
                payload={
                    "outbox_id": record.id,
                    "action_type": approval.action_type,
                    "attempts": record.attempts,
                },
                ts=ts,
            )
            self._audit_event(
                approval=approval,
                actor_id=actor_id,
                event_type="action.executed",
                payload={
                    "outbox_id": record.id,
                    "approval_id": approval.id,
                    "action_type": approval.action_type,
                    "idempotency_key": approval.idempotency_key,
                    "handler": handler.name,
                },
                ts=ts,
            )
            return
        record.result = None
        record.last_error = error
        if record.attempts >= record.max_attempts:
            record.status = OutboxStatus.DEAD_LETTER
        else:
            record.status = OutboxStatus.FAILED
        self._audit_event(
            approval=approval,
            actor_id=actor_id,
            event_type="outbox.failed",
            payload={
                "outbox_id": record.id,
                "action_type": approval.action_type,
                "attempts": record.attempts,
                "max_attempts": record.max_attempts,
                "status": record.status.value,
                "error": record.last_error,
            },
            ts=ts,
        )

    def retry(
        self,
        actor: ActorContext,
        approval_id: str,
        token: str,
        *,
        now: Optional[datetime] = None,
    ) -> DispatchResult:
        ts = self._now(now)
        approval, _claims = self._verify(actor, approval_id, token, ts)
        handler = self._load_handler(approval, actor_id=actor.actor_id, ts=ts)
        key = (approval.group_id, approval.school_id, approval.idempotency_key)
        record = self._records.get(key)
        if record is None:
            raise OutboxError("no outbox record to retry", code="NOT_FOUND")
        if record.status is OutboxStatus.SUCCEEDED:
            raise OutboxError(
                "succeeded outbox action cannot be retried", code="ALREADY_SUCCEEDED"
            )
        if record.status is OutboxStatus.DEAD_LETTER:
            raise OutboxError("dead-lettered action cannot be retried", code="DEAD_LETTER")
        if record.status is not OutboxStatus.FAILED:
            raise OutboxError("outbox action is not retryable", code="INVALID_STATE")
        record.status = OutboxStatus.RUNNING
        record.attempts += 1
        record.updated_at = ts
        self._audit_event(
            approval=approval,
            actor_id=actor.actor_id,
            event_type="outbox.retry_started",
            payload={"outbox_id": record.id, "attempts": record.attempts},
            ts=ts,
        )
        ok, result, error = self._run_handler(
            approval, record, handler, actor_id=actor.actor_id, ts=ts, dry_run=False
        )
        self._finish_attempt(
            approval,
            record,
            handler,
            actor_id=actor.actor_id,
            ts=ts,
            ok=ok,
            result=result,
            error=error,
        )
        return DispatchResult(
            record=record, result=record.result, replayed=False, dry_run=False
        )

    def get_record(
        self, actor: ActorContext, outbox_id: str
    ) -> Optional[OutboxRecord]:
        record = self._records_by_id.get(outbox_id)
        if record is None:
            return None
        if record.group_id != actor.group_id or record.school_id != actor.school_id:
            raise OutboxError("cross-tenant outbox access denied", code="TENANT_DENIED")
        return record

    def records(self, actor: ActorContext) -> tuple[OutboxRecord, ...]:
        return tuple(
            sorted(
                (
                    r
                    for r in self._records.values()
                    if r.group_id == actor.group_id and r.school_id == actor.school_id
                ),
                key=lambda r: r.id,
            )
        )

    def record_compensation(
        self,
        actor: ActorContext,
        approval_id: str,
        note: str,
        *,
        now: Optional[datetime] = None,
    ) -> None:
        ts = self._now(now)
        if not note.strip():
            raise OutboxError("compensation note is required", code="INVALID_INPUT")
        approval = self._approvals.get(actor, approval_id)
        self._audit_event(
            approval=approval,
            actor_id=actor.actor_id,
            event_type="outbox.compensation_note",
            payload={"note": note},
            ts=ts,
        )


def _normalize_result(result: Any) -> Any:
    if isinstance(result, (dict, list, str, int, float, bool)) or result is None:
        import json

        return json.loads(json.dumps(result, sort_keys=True, default=str))
    raise OutboxError(
        f"handler result must be JSON-serialisable, got {type(result).__name__}",
        code="INVALID_RESULT",
    )
