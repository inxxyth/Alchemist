"""PostgreSQL-backed Gate services (approvals, outbox, audit).

The in-memory Gate remains the offline/test default. When the application is
wired with ``MSOE_DATABASE_URL``, these adapters persist Gate state through the
tenant-scoped repositories in ``app.repositories`` so staged approvals, signed
approval tokens, outbox results and the audit hash chain survive process
restarts without bypassing any Gate rule.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

import psycopg

from alan_platform.tenancy import ActorContext
from app.repositories import EnterpriseRepositories, RepositoryError
from gate.approvals import (
    Approval,
    ApprovalExpired,
    ApprovalService,
    ApprovalStatus,
    ContentHashMismatch,
    GateError,
    issue_approval_token,
)
from gate.audit import AuditError, AuditEvent, AuditLog
from gate.outbox import (
    DispatchResult,
    GuardedHandler,
    OutboxDispatcher,
    OutboxError,
    OutboxRecord,
    OutboxStatus,
    _ExecutionLease,
)

EVENT_LOG_UNSCOPED_MESSAGE = (
    "durable audit reads require a tenant scope; use for_tenant() or find()"
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PgAuditLog(AuditLog):
    """Append-only hash-chained audit adapter over ``ent_audit_log``."""

    def __init__(self, dsn: str, *, clock: Callable[[], datetime] = _utcnow) -> None:
        super().__init__(clock=clock)
        if not isinstance(dsn, str) or not dsn.strip():
            raise AuditError("a PostgreSQL DSN is required for the durable audit log")
        self._dsn = dsn
        self._clock_fn = clock

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield conn

    def _repo(
        self, group_id: str, school_id: str
    ) -> tuple[psycopg.Connection[Any], EnterpriseRepositories]:
        conn = psycopg.connect(self._dsn, connect_timeout=5)
        return conn, EnterpriseRepositories(
            conn, group_id=group_id, school_id=school_id
        )

    def append(
        self,
        *,
        group_id: str,
        school_id: str,
        actor_id: str,
        event_type: str,
        subject_id: str = "",
        payload: Optional[Mapping[str, Any]] = None,
        occurred_at: Optional[datetime] = None,
    ) -> AuditEvent:
        if not group_id or not school_id:
            raise AuditError("audit events require group_id and school_id")
        if not actor_id or not event_type:
            raise AuditError("audit events require actor_id and event_type")
        ts = occurred_at if occurred_at is not None else self._clock_fn()
        if ts.tzinfo is None:
            raise AuditError("audit timestamp must be timezone-aware")
        conn, repos = self._repo(group_id, school_id)
        try:
            event = repos.audit.append(
                actor_id=actor_id,
                event_type=event_type,
                subject_id=subject_id,
                payload=payload,
                occurred_at=ts,
            )
            conn.commit()
            return event
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def events(
        self, group_id: Optional[str] = None, school_id: Optional[str] = None
    ) -> tuple[AuditEvent, ...]:
        if not group_id or not school_id:
            raise AuditError(EVENT_LOG_UNSCOPED_MESSAGE)
        return self.for_tenant(group_id, school_id)

    def for_tenant(self, group_id: str, school_id: str) -> tuple[AuditEvent, ...]:
        conn, repos = self._repo(group_id, school_id)
        try:
            return repos.audit.events()
        finally:
            conn.close()

    def find(
        self,
        *,
        group_id: str,
        school_id: str,
        event_type: str,
    ) -> tuple[AuditEvent, ...]:
        conn, repos = self._repo(group_id, school_id)
        try:
            return repos.audit.find(event_type=event_type)
        finally:
            conn.close()

    def count(
        self,
        event_type: Optional[str] = None,
        *,
        group_id: Optional[str] = None,
        school_id: Optional[str] = None,
    ) -> int:
        if not group_id or not school_id:
            raise AuditError(EVENT_LOG_UNSCOPED_MESSAGE)
        conn, repos = self._repo(group_id, school_id)
        try:
            return repos.audit.count(event_type)
        finally:
            conn.close()

    def verify_chain(
        self, *, group_id: Optional[str] = None, school_id: Optional[str] = None
    ) -> bool:
        if not group_id or not school_id:
            raise AuditError(EVENT_LOG_UNSCOPED_MESSAGE)
        conn, repos = self._repo(group_id, school_id)
        try:
            return repos.audit.verify_chain()
        finally:
            conn.close()


class PgApprovalService(ApprovalService):
    """Durable ApprovalService backed by ``ent_approval_*`` repositories."""

    def __init__(
        self,
        dsn: str,
        *,
        audit: AuditLog,
        signing_secret: str | bytes,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        super().__init__(audit=audit, signing_secret=signing_secret, clock=clock)
        if not isinstance(dsn, str) or not dsn.strip():
            raise GateError("a PostgreSQL DSN is required for durable approvals", code="CONFIG_ERROR")
        self._dsn = dsn
        self._lock = RLock()

    @contextmanager
    def _repo(self, group_id: str, school_id: str) -> Iterator[EnterpriseRepositories]:
        # The base Gate hydrates into shared maps during each repository operation.
        with self._lock, psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield EnterpriseRepositories(
                conn, group_id=group_id, school_id=school_id
            )

    def _hydrate(self, repos: EnterpriseRepositories, approval: Approval) -> Approval:
        approval.approval_token = None
        if approval.status is not ApprovalStatus.APPROVED or approval.decision_at is None:
            return approval
        stored_hash = repos.approvals.approval_token_hash(approval.id)
        if not stored_hash:
            return approval
        candidate = issue_approval_token(
            self._secret, approval, issued_at=approval.decision_at
        )
        if hashlib.sha256(candidate.encode("utf-8")).hexdigest() == stored_hash:
            approval.approval_token = candidate
        return approval

    def _prepare(
        self, repos: EnterpriseRepositories, approval_id: str
    ) -> Optional[Approval]:
        self._approvals.clear()
        self._idempotency.clear()
        approval = repos.approvals.get(approval_id)
        if approval is None:
            return None
        self._hydrate(repos, approval)
        self._approvals[approval.id] = approval
        self._idempotency[
            (approval.group_id, approval.school_id, approval.idempotency_key)
        ] = approval.id
        return approval

    def _save_if_changed(
        self,
        repos: EnterpriseRepositories,
        approval_id: str,
        previous_status: ApprovalStatus,
    ) -> None:
        current = self._approvals.get(approval_id)
        if current is not None and current.status is not previous_status:
            repos.approvals.save(current, now=current.updated_at or self._now())

    def stage(
        self,
        proposer: ActorContext,
        *,
        action_type: str,
        action_class: Any,
        autonomy_level: Any,
        payload: Mapping[str, Any],
        destination: str,
        recipients: Sequence[str],
        idempotency_key: str,
        expires_at: datetime,
        recommendation: str = "",
        risk_notes: Sequence[str] = (),
        evidence_ids: Sequence[str] = (),
        metric_definitions: Sequence[Mapping[str, Any]] = (),
        policy_checks: Sequence[Mapping[str, Any]] = (),
        request_origin: Any = None,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(proposer.group_id, proposer.school_id) as repos:
            self._approvals.clear()
            self._idempotency.clear()
            existing = (
                repos.approvals.get_by_idempotency_key(idempotency_key)
                if idempotency_key
                else None
            )
            if existing is not None:
                self._hydrate(repos, existing)
                self._approvals[existing.id] = existing
                self._idempotency[
                    (existing.group_id, existing.school_id, existing.idempotency_key)
                ] = existing.id
                kwargs: dict[str, Any] = {
                    "action_type": action_type,
                    "action_class": action_class,
                    "autonomy_level": autonomy_level,
                    "payload": payload,
                    "destination": destination,
                    "recipients": recipients,
                    "idempotency_key": idempotency_key,
                    "expires_at": expires_at,
                    "recommendation": recommendation,
                    "risk_notes": risk_notes,
                    "evidence_ids": evidence_ids,
                    "metric_definitions": metric_definitions,
                    "policy_checks": policy_checks,
                    "now": now,
                }
                if request_origin is not None:
                    kwargs["request_origin"] = request_origin
                return super().stage(proposer, **kwargs)
            next_identifier = repos.approvals.next_id()
            self._counter = int(next_identifier.split("_", 1)[1]) - 1
            kwargs = {
                "action_type": action_type,
                "action_class": action_class,
                "autonomy_level": autonomy_level,
                "payload": payload,
                "destination": destination,
                "recipients": recipients,
                "idempotency_key": idempotency_key,
                "expires_at": expires_at,
                "recommendation": recommendation,
                "risk_notes": risk_notes,
                "evidence_ids": evidence_ids,
                "metric_definitions": metric_definitions,
                "policy_checks": policy_checks,
                "now": now,
            }
            if request_origin is not None:
                kwargs["request_origin"] = request_origin
            approval = super().stage(proposer, **kwargs)
            stored = repos.approvals.stage(approval, now=approval.created_at)
            return stored

    def get(self, actor: ActorContext, approval_id: str) -> Approval:
        with self._repo(actor.group_id, actor.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            if approval is None:
                return super().get(actor, approval_id)
            previous = approval.status
            try:
                result = super().get(actor, approval_id)
            except ApprovalExpired:
                self._save_if_changed(repos, approval_id, previous)
                raise
            self._save_if_changed(repos, approval_id, previous)
            return result

    def has_staged(self, actor: ActorContext, idempotency_key: str) -> bool:
        with self._repo(actor.group_id, actor.school_id) as repos:
            return repos.approvals.get_by_idempotency_key(idempotency_key) is not None

    def _list(self, actor: ActorContext, *, pending_only: bool) -> tuple[Approval, ...]:
        with self._repo(actor.group_id, actor.school_id) as repos:
            self._approvals.clear()
            self._idempotency.clear()
            previous: dict[str, ApprovalStatus] = {}
            for stored in repos.approvals.list_all():
                self._hydrate(repos, stored)
                self._approvals[stored.id] = stored
                self._idempotency[
                    (stored.group_id, stored.school_id, stored.idempotency_key)
                ] = stored.id
                previous[stored.id] = stored.status
            result = (
                super().list_pending(actor)
                if pending_only
                else super().list_all(actor)
            )
            for approval_id, old_status in previous.items():
                current = self._approvals.get(approval_id)
                if current is not None and current.status is not old_status:
                    repos.approvals.save(current, now=current.updated_at or self._now())
            return result

    def list_pending(self, actor: ActorContext) -> tuple[Approval, ...]:
        return self._list(actor, pending_only=True)

    def list_all(self, actor: ActorContext) -> tuple[Approval, ...]:
        return self._list(actor, pending_only=False)

    def approve(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str = "",
        expected_content_hash: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(approver.group_id, approver.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            previous = approval.status if approval is not None else None
            try:
                decided = super().approve(
                    approver,
                    approval_id,
                    reason=reason,
                    expected_content_hash=expected_content_hash,
                    now=now,
                )
            except Exception:
                if previous is not None:
                    self._save_if_changed(repos, approval_id, previous)
                raise
            saved = repos.approvals.save(
                decided, now=decided.updated_at or decided.decision_at or self._now(now)
            )
            decision_at = (
                decided.decision_at or decided.updated_at or self._now(now)
            )
            repos.approvals.record_decision(
                decided.id,
                actor_id=approver.actor_id,
                decision="APPROVE",
                reason=reason,
                content_hash=decided.content_hash,
                decided_at=decision_at,
                now=decision_at,
            )
            return self._hydrate(repos, saved)

    def reject(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(approver.group_id, approver.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            previous = approval.status if approval is not None else None
            try:
                decided = super().reject(approver, approval_id, reason=reason, now=now)
            except Exception:
                if previous is not None:
                    self._save_if_changed(repos, approval_id, previous)
                raise
            saved = repos.approvals.save(decided, now=decided.updated_at or self._now(now))
            decision_at = decided.decision_at or decided.updated_at or self._now(now)
            repos.approvals.record_decision(
                decided.id,
                actor_id=approver.actor_id,
                decision="REJECT",
                reason=reason,
                content_hash=decided.content_hash,
                decided_at=decision_at,
                now=decision_at,
            )
            return self._hydrate(repos, saved)

    def request_changes(
        self,
        approver: ActorContext,
        approval_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(approver.group_id, approver.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            previous = approval.status if approval is not None else None
            try:
                decided = super().request_changes(
                    approver, approval_id, reason=reason, now=now
                )
            except Exception:
                if previous is not None:
                    self._save_if_changed(repos, approval_id, previous)
                raise
            saved = repos.approvals.save(decided, now=decided.updated_at or self._now(now))
            decision_at = decided.decision_at or decided.updated_at or self._now(now)
            repos.approvals.record_decision(
                decided.id,
                actor_id=approver.actor_id,
                decision="REQUEST_CHANGES",
                reason=reason,
                content_hash=decided.content_hash,
                decided_at=decision_at,
                now=decision_at,
            )
            return self._hydrate(repos, saved)

    def edit_content(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        payload: Optional[Mapping[str, Any]] = None,
        destination: Optional[str] = None,
        recipients: Optional[Sequence[str]] = None,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(actor.group_id, actor.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            previous = approval.status if approval is not None else None
            try:
                edited = super().edit_content(
                    actor,
                    approval_id,
                    payload=payload,
                    destination=destination,
                    recipients=recipients,
                    now=now,
                )
            except Exception:
                if previous is not None:
                    self._save_if_changed(repos, approval_id, previous)
                raise
            saved = repos.approvals.save(edited, now=edited.updated_at or self._now(now))
            return self._hydrate(repos, saved)

    def restage_draft(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> Approval:
        with self._repo(actor.group_id, actor.school_id) as repos:
            approval = self._prepare(repos, approval_id)
            previous = approval.status if approval is not None else None
            try:
                restaged = super().restage_draft(
                    actor, approval_id, expires_at=expires_at, now=now
                )
            except Exception:
                if previous is not None:
                    self._save_if_changed(repos, approval_id, previous)
                raise
            saved = repos.approvals.save(
                restaged, now=restaged.updated_at or self._now(now)
            )
            return self._hydrate(repos, saved)


class PgOutboxDispatcher(OutboxDispatcher):
    """Replay-safe outbox dispatcher persisted through ``ent_action_outbox``."""

    def __init__(
        self,
        *,
        dsn: str,
        approvals: ApprovalService,
        audit: AuditLog,
        signing_secret: str | bytes,
        clock: Callable[[], datetime] = _utcnow,
        max_attempts: int = 3,
    ) -> None:
        super().__init__(
            approvals=approvals,
            audit=audit,
            signing_secret=signing_secret,
            clock=clock,
            max_attempts=max_attempts,
        )
        if not isinstance(dsn, str) or not dsn.strip():
            raise OutboxError(
                "a PostgreSQL DSN is required for the durable outbox",
                code="CONFIG_ERROR",
            )
        self._dsn = dsn

    @contextmanager
    def _repo(self, group_id: str, school_id: str) -> Iterator[EnterpriseRepositories]:
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield EnterpriseRepositories(
                conn, group_id=group_id, school_id=school_id
            )

    def register(self, handler: GuardedHandler) -> None:
        super().register(handler)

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
        with self._repo(approval.group_id, approval.school_id) as repos:
            existing = repos.outbox.get_by_idempotency(
                approval.id, approval.idempotency_key
            )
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
                    plan = handler.handle(
                        dict(approval.payload), lease=lease, dry_run=True
                    )
                    self._audit_event(
                        approval=approval,
                        actor_id=actor.actor_id,
                        event_type="outbox.dry_run",
                        payload={
                            "action_type": approval.action_type,
                            "handler": handler.name,
                        },
                        ts=ts,
                    )
                    return DispatchResult(
                        record=None, result=plan, replayed=False, dry_run=True
                    )
                finally:
                    lease.revoke()

            record = OutboxRecord(
                id=repos.outbox.next_id(),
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
            repos.outbox.save(record, now=ts)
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
                approval,
                record,
                handler,
                actor_id=actor.actor_id,
                ts=ts,
                dry_run=False,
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
            finished = repos.outbox.save(record, now=ts)
            return DispatchResult(
                record=finished,
                result=finished.result,
                replayed=False,
                dry_run=False,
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
        with self._repo(approval.group_id, approval.school_id) as repos:
            record = repos.outbox.get_by_idempotency(
                approval.id, approval.idempotency_key
            )
            if record is None:
                raise OutboxError("no outbox record to retry", code="NOT_FOUND")
            if record.status is OutboxStatus.SUCCEEDED:
                raise OutboxError(
                    "succeeded outbox action cannot be retried",
                    code="ALREADY_SUCCEEDED",
                )
            if record.status is OutboxStatus.DEAD_LETTER:
                raise OutboxError(
                    "dead-lettered action cannot be retried", code="DEAD_LETTER"
                )
            if record.status is not OutboxStatus.FAILED:
                raise OutboxError(
                    "outbox action is not retryable", code="INVALID_STATE"
                )
            record.status = OutboxStatus.RUNNING
            record.attempts += 1
            record.updated_at = ts
            repos.outbox.save(record, now=ts)
            self._audit_event(
                approval=approval,
                actor_id=actor.actor_id,
                event_type="outbox.retry_started",
                payload={"outbox_id": record.id, "attempts": record.attempts},
                ts=ts,
            )
            ok, result, error = self._run_handler(
                approval,
                record,
                handler,
                actor_id=actor.actor_id,
                ts=ts,
                dry_run=False,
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
            finished = repos.outbox.save(record, now=ts)
            return DispatchResult(
                record=finished,
                result=finished.result,
                replayed=False,
                dry_run=False,
            )

    def get_record(
        self, actor: ActorContext, outbox_id: str
    ) -> Optional[OutboxRecord]:
        with self._repo(actor.group_id, actor.school_id) as repos:
            return repos.outbox.get(outbox_id)

    def records(self, actor: ActorContext) -> tuple[OutboxRecord, ...]:
        with self._repo(actor.group_id, actor.school_id) as repos:
            return repos.outbox.list_records()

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
