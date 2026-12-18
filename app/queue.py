"""PostgreSQL-backed durable job queue for Phase 5 P5.5 workers.

Job rows are tenant-scoped and protected by row-level security; every query
also filters explicitly by group_id and school_id. Claiming uses
FOR UPDATE SKIP LOCKED inside a tenant transaction so concurrent workers cannot
double-claim a job. Retries use bounded exponential backoff and exhausted jobs
are retained as visible dead letters (never silently dropped).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Mapping, Optional

from psycopg.rows import dict_row

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from alan_platform.tenant_controls import TenantControlService
from app.db import tenant_cursor

GENESIS_HASH = "0" * 64
JOB_STATUSES = ("PENDING", "CLAIMED", "SUCCEEDED", "DEAD_LETTER")

_DSN_RE = re.compile(r"postgres(?:ql)?://\S+", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization)\b\s*[:=]\s*([^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")


class QueueError(RuntimeError):
    """Safe queue error with a plain-language message."""

    def __init__(self, message: str, *, code: str = "QUEUE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise QueueError(f"{name} must be a timezone-aware datetime.", code="INVALID_TIME")
    return value


def _require_text(value: Any, name: str, *, max_length: int = 256) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QueueError(f"{name} must be a non-empty string.", code="INVALID_INPUT")
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise QueueError(f"{name} is too long.", code="INVALID_INPUT")
    return cleaned


def _require_positive_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise QueueError(f"{name} must be a positive number.", code="INVALID_INPUT")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise QueueError(f"{name} must be a positive number.", code="INVALID_INPUT")
    return number


def _require_nonnegative_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise QueueError(f"{name} must be a non-negative number.", code="INVALID_INPUT")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise QueueError(f"{name} must be a non-negative number.", code="INVALID_INPUT")
    return number


def sanitize_text(value: Any, *, limit: int = 500) -> str:
    """Remove DSNs, secret-like values and PII patterns from free text."""
    text = "" if value is None else str(value)
    text = _DSN_RE.sub("[REDACTED_URL]", text)
    text = _BEARER_RE.sub("[REDACTED_TOKEN]", text)
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    text = scrub_text(text).text
    collapsed = " ".join(text.split())
    if not collapsed:
        return "The operation failed without a safe error message."
    if len(collapsed) > limit:
        return collapsed[: max(1, limit - 3)] + "..."
    return collapsed


def sanitize_error(error: Any) -> str:
    return sanitize_text(error, limit=500)


def tenant_runtime_actor(
    group_id: str,
    school_id: str,
    actor_id: str = "system:worker",
) -> ActorContext:
    """Internal service actor for tenant-scoped worker controls checks."""
    return ActorContext(
        actor_id=actor_id,
        actor_type="service",
        role_ids=("worker",),
        group_id=group_id,
        school_id=school_id,
        scopes=("worker:jobs",),
        session_id="worker-runtime",
    )


@dataclass(frozen=True)
class Job:
    job_id: str
    group_id: str
    school_id: str
    job_type: str
    payload: Mapping[str, Any]
    status: str
    attempts: int
    max_attempts: int
    visible_at: datetime
    next_attempt_at: Optional[datetime]
    leased_by: Optional[str]
    lease_expires_at: Optional[datetime]
    heartbeat_at: Optional[datetime]
    last_error: Optional[str]
    dead_letter: bool
    dead_lettered_at: Optional[datetime]
    result: Any
    idempotency_key: str
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]

    def __repr__(self) -> str:
        return (
            f"Job(job_id={self.job_id!r}, job_type={self.job_type!r}, "
            f"status={self.status!r}, attempts={self.attempts})"
        )


@dataclass(frozen=True)
class EnqueueResult:
    job: Job
    created: bool

    def __repr__(self) -> str:
        return f"EnqueueResult(job={self.job!r}, created={self.created})"


def _job_from_row(row: Mapping[str, Any]) -> Job:
    payload = row["payload"]
    if payload is None:
        payload = {}
    if not isinstance(payload, Mapping):
        payload = {"value": payload}
    return Job(
        job_id=row["job_id"],
        group_id=row["group_id"],
        school_id=row["school_id"],
        job_type=row["job_type"],
        payload=dict(payload),
        status=row["status"],
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
        visible_at=row["visible_at"],
        next_attempt_at=row["next_attempt_at"],
        leased_by=row["leased_by"],
        lease_expires_at=row["lease_expires_at"],
        heartbeat_at=row["heartbeat_at"],
        last_error=row["last_error"],
        dead_letter=bool(row["dead_letter"]),
        dead_lettered_at=row["dead_lettered_at"],
        result=row["result"],
        idempotency_key=row["idempotency_key"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def _scrub_audit_value(value: Any) -> Any:
    if isinstance(value, str):
        return sanitize_text(value, limit=300)
    if isinstance(value, Mapping):
        return {str(key): _scrub_audit_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_audit_value(item) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return sanitize_text(value, limit=300)


def append_audit_event(
    cur: Any,
    *,
    group_id: str,
    school_id: str,
    actor_id: str,
    event_type: str,
    subject_id: str = "",
    payload: Optional[Mapping[str, Any]] = None,
    occurred_at: datetime,
) -> str:
    """Append one tenant-scoped audit row to ent_audit_log (append-only)."""
    ts = _require_aware(occurred_at, "occurred_at")
    safe_payload = _scrub_audit_value(dict(payload or {}))
    payload_json = json.dumps(safe_payload, sort_keys=True, separators=(",", ":"), default=str)
    cur.execute(
        "SELECT record_hash FROM ent_audit_log "
        "WHERE group_id = %s AND school_id = %s ORDER BY seq DESC LIMIT 1",
        (group_id, school_id),
    )
    prev_row = cur.fetchone()
    if prev_row is None:
        prev_hash = GENESIS_HASH
    elif isinstance(prev_row, Mapping):
        prev_hash = str(prev_row["record_hash"])
    else:
        prev_hash = str(prev_row[0])
    event_id = f"aud_{uuid.uuid4().hex}"
    canonical = "|".join(
        (
            event_id,
            ts.isoformat(),
            group_id,
            school_id,
            actor_id,
            event_type,
            subject_id or "",
            payload_json,
            prev_hash,
        )
    )
    record_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    cur.execute(
        "INSERT INTO ent_audit_log "
        "(event_id, occurred_at, group_id, school_id, actor_id, event_type, "
        " subject_id, payload_json, prev_hash, record_hash) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)",
        (
            event_id,
            ts,
            group_id,
            school_id,
            actor_id,
            event_type,
            subject_id or "",
            payload_json,
            prev_hash,
            record_hash,
        ),
    )
    return event_id


@contextmanager
def _tenant_dict_cursor(conn: Any, group_id: str, school_id: str) -> Iterator[Any]:
    with tenant_cursor(conn, group_id, school_id) as cur:
        cur.row_factory = dict_row
        yield cur


def _payload_json(payload: Any) -> str:
    if payload is None:
        payload = {}
    if not isinstance(payload, Mapping):
        raise QueueError("Job payload must be a mapping.", code="INVALID_INPUT")
    try:
        return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raise QueueError("Job payload must be JSON-serializable.", code="INVALID_INPUT") from None


class PgJobQueue:
    """Tenant-scoped durable job queue stored in PostgreSQL."""

    def __init__(
        self,
        conn: Any,
        *,
        clock: Callable[[], datetime] = _utcnow,
        lease_seconds: float = 60.0,
        retry_base_seconds: float = 30.0,
        retry_max_seconds: float = 3600.0,
        default_max_attempts: int = 3,
        controls: Optional[TenantControlService] = None,
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._lease_seconds = _require_positive_number(lease_seconds, "lease_seconds")
        self._retry_base_seconds = _require_positive_number(
            retry_base_seconds, "retry_base_seconds"
        )
        self._retry_max_seconds = _require_positive_number(
            retry_max_seconds, "retry_max_seconds"
        )
        if isinstance(default_max_attempts, bool) or not isinstance(default_max_attempts, int):
            raise QueueError("default_max_attempts must be a positive integer.", code="INVALID_INPUT")
        if default_max_attempts < 1:
            raise QueueError("default_max_attempts must be a positive integer.", code="INVALID_INPUT")
        self._default_max_attempts = default_max_attempts
        self._controls = controls

    def __repr__(self) -> str:
        return "<PgJobQueue durable tenant-scoped>"

    def _now(self, now: Optional[datetime] = None) -> datetime:
        value = now if now is not None else self._clock()
        return _require_aware(value, "now")

    def _check_operational(self, group_id: str, school_id: str, actor_id: str) -> None:
        if self._controls is not None:
            self._controls.require_operational(
                tenant_runtime_actor(group_id, school_id, actor_id)
            )

    def append_audit(
        self,
        *,
        group_id: str,
        school_id: str,
        actor_id: str,
        event_type: str,
        subject_id: str = "",
        payload: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> str:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        actor = _require_text(actor_id, "actor_id")
        event = _require_text(event_type, "event_type")
        ts = self._now(now)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            return append_audit_event(
                cur,
                group_id=g,
                school_id=s,
                actor_id=actor,
                event_type=event,
                subject_id=subject_id,
                payload=payload,
                occurred_at=ts,
            )

    def enqueue(
        self,
        *,
        group_id: str,
        school_id: str,
        job_type: str,
        idempotency_key: str,
        payload: Optional[Mapping[str, Any]] = None,
        max_attempts: Optional[int] = None,
        visible_at: Optional[datetime] = None,
        delay_seconds: float = 0.0,
    ) -> EnqueueResult:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        kind = _require_text(job_type, "job_type", max_length=128)
        key = _require_text(idempotency_key, "idempotency_key", max_length=300)
        payload_json = _payload_json(payload)
        attempts_limit = (
            self._default_max_attempts if max_attempts is None else max_attempts
        )
        if isinstance(attempts_limit, bool) or not isinstance(attempts_limit, int):
            raise QueueError("max_attempts must be a positive integer.", code="INVALID_INPUT")
        if attempts_limit < 1 or attempts_limit > 100:
            raise QueueError("max_attempts must be between 1 and 100.", code="INVALID_INPUT")
        now = self._now()
        if visible_at is not None:
            due = _require_aware(visible_at, "visible_at")
        else:
            delay = _require_nonnegative_number(delay_seconds, "delay_seconds")
            due = now + timedelta(seconds=delay)
        self._check_operational(g, s, "system:job-queue")
        job_id = f"job_{uuid.uuid4().hex}"
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "INSERT INTO ent_worker_job "
                "(job_id, group_id, school_id, job_type, payload, status, attempts, "
                " max_attempts, visible_at, next_attempt_at, dead_letter, "
                " idempotency_key, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s::jsonb, 'PENDING', 0, %s, %s, %s, false, "
                " %s, %s, %s) "
                "ON CONFLICT (group_id, school_id, idempotency_key) DO NOTHING "
                "RETURNING *",
                (
                    job_id,
                    g,
                    s,
                    kind,
                    payload_json,
                    attempts_limit,
                    due,
                    due,
                    key,
                    now,
                    now,
                ),
            ).fetchone()
            if row is not None:
                return EnqueueResult(job=_job_from_row(row), created=True)
            existing = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND idempotency_key = %s",
                (g, s, key),
            ).fetchone()
            if existing is None:
                raise QueueError(
                    "The job could not be enqueued or resolved by its idempotency key.",
                    code="ENQUEUE_CONFLICT",
                )
            return EnqueueResult(job=_job_from_row(existing), created=False)

    def find_by_idempotency_key(
        self, *, group_id: str, school_id: str, idempotency_key: str
    ) -> Optional[Job]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        key = _require_text(idempotency_key, "idempotency_key", max_length=300)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND idempotency_key = %s",
                (g, s, key),
            ).fetchone()
        return _job_from_row(row) if row is not None else None

    def get(self, *, group_id: str, school_id: str, job_id: str) -> Optional[Job]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        jid = _require_text(job_id, "job_id")
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s",
                (g, s, jid),
            ).fetchone()
        return _job_from_row(row) if row is not None else None

    def list_jobs(
        self,
        *,
        group_id: str,
        school_id: str,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Job, ...]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise QueueError("limit must be an integer between 1 and 1000.", code="INVALID_INPUT")
        if status is not None and status not in JOB_STATUSES:
            raise QueueError("status is not a known job status.", code="INVALID_INPUT")
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            if status is None:
                rows = cur.execute(
                    "SELECT * FROM ent_worker_job "
                    "WHERE group_id = %s AND school_id = %s "
                    "ORDER BY created_at, job_id LIMIT %s",
                    (g, s, limit),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM ent_worker_job "
                    "WHERE group_id = %s AND school_id = %s AND status = %s "
                    "ORDER BY created_at, job_id LIMIT %s",
                    (g, s, status, limit),
                ).fetchall()
        return tuple(_job_from_row(row) for row in rows)

    def dead_letters(self, *, group_id: str, school_id: str) -> tuple[Job, ...]:
        return self.list_jobs(
            group_id=group_id, school_id=school_id, status="DEAD_LETTER", limit=1000
        )

    def stats(self, *, group_id: str, school_id: str) -> dict[str, int]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        counts = {status: 0 for status in JOB_STATUSES}
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            rows = cur.execute(
                "SELECT status, count(*) AS count FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s GROUP BY status",
                (g, s),
            ).fetchall()
        for row in rows:
            if row["status"] in counts:
                counts[row["status"]] = int(row["count"])
        result = dict(counts)
        result["total"] = sum(counts.values())
        result["dead_letter"] = counts["DEAD_LETTER"]
        return result

    def claim(
        self,
        *,
        group_id: str,
        school_id: str,
        worker_id: str,
        limit: int = 1,
        lease_seconds: Optional[float] = None,
        now: Optional[datetime] = None,
    ) -> tuple[Job, ...]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise QueueError("limit must be an integer between 1 and 1000.", code="INVALID_INPUT")
        lease = (
            self._lease_seconds
            if lease_seconds is None
            else _require_positive_number(lease_seconds, "lease_seconds")
        )
        ts = self._now(now)
        self._check_operational(g, s, w)
        lease_until = ts + timedelta(seconds=lease)
        claimed: list[Job] = []
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            scan_limit = max(limit * 4, 100)
            expired_rows = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND status = 'CLAIMED' "
                "AND lease_expires_at IS NOT NULL AND lease_expires_at <= %s "
                "ORDER BY lease_expires_at, job_id LIMIT %s FOR UPDATE SKIP LOCKED",
                (g, s, ts, scan_limit),
            ).fetchall()
            for row in expired_rows:
                job_id = row["job_id"]
                attempts_now = int(row["attempts"])
                max_attempts = int(row["max_attempts"])
                if attempts_now >= max_attempts:
                    cur.execute(
                        "UPDATE ent_worker_job SET status = 'DEAD_LETTER', "
                        "dead_letter = true, dead_lettered_at = %s, leased_by = NULL, "
                        "lease_expires_at = NULL, heartbeat_at = NULL, next_attempt_at = NULL, "
                        "last_error = %s, updated_at = %s "
                        "WHERE group_id = %s AND school_id = %s AND job_id = %s",
                        (
                            ts,
                            sanitize_text(
                                row["last_error"]
                                or "Worker lease expired after the maximum number of attempts."
                            ),
                            ts,
                            g,
                            s,
                            job_id,
                        ),
                    )
                    append_audit_event(
                        cur,
                        group_id=g,
                        school_id=s,
                        actor_id="system:worker-queue",
                        event_type="worker.job_dead_lettered",
                        subject_id=job_id,
                        payload={
                            "job_type": row["job_type"],
                            "attempts": attempts_now,
                            "max_attempts": max_attempts,
                            "reason": "lease_expired",
                        },
                        occurred_at=ts,
                    )
                else:
                    cur.execute(
                        "UPDATE ent_worker_job SET status = 'PENDING', visible_at = %s, "
                        "next_attempt_at = %s, leased_by = NULL, lease_expires_at = NULL, "
                        "heartbeat_at = NULL, last_error = %s, updated_at = %s "
                        "WHERE group_id = %s AND school_id = %s AND job_id = %s",
                        (
                            ts,
                            ts,
                            sanitize_text(
                                row["last_error"]
                                or "Worker lease expired; the job was returned to the queue."
                            ),
                            ts,
                            g,
                            s,
                            job_id,
                        ),
                    )
                    append_audit_event(
                        cur,
                        group_id=g,
                        school_id=s,
                        actor_id="system:worker-queue",
                        event_type="worker.job_lease_expired",
                        subject_id=job_id,
                        payload={
                            "job_type": row["job_type"],
                            "attempts": attempts_now,
                            "returned_to_queue": True,
                        },
                        occurred_at=ts,
                    )

            due_rows = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND status = 'PENDING' "
                "AND dead_letter = false AND visible_at <= %s "
                "ORDER BY visible_at, created_at, job_id LIMIT %s FOR UPDATE SKIP LOCKED",
                (g, s, ts, limit),
            ).fetchall()
            for row in due_rows:
                updated = cur.execute(
                    "UPDATE ent_worker_job SET status = 'CLAIMED', "
                    "attempts = attempts + 1, leased_by = %s, heartbeat_at = %s, "
                    "lease_expires_at = %s, next_attempt_at = NULL, updated_at = %s "
                    "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                    "RETURNING *",
                    (w, ts, lease_until, ts, g, s, row["job_id"]),
                ).fetchone()
                if updated is not None:
                    claimed.append(_job_from_row(updated))
        return tuple(claimed)

    def heartbeat(
        self,
        *,
        group_id: str,
        school_id: str,
        job_id: str,
        worker_id: str,
        lease_seconds: Optional[float] = None,
        now: Optional[datetime] = None,
    ) -> Optional[Job]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        jid = _require_text(job_id, "job_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        lease = (
            self._lease_seconds
            if lease_seconds is None
            else _require_positive_number(lease_seconds, "lease_seconds")
        )
        ts = self._now(now)
        lease_until = ts + timedelta(seconds=lease)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "UPDATE ent_worker_job SET heartbeat_at = %s, lease_expires_at = %s, "
                "updated_at = %s "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                "AND status = 'CLAIMED' AND leased_by = %s "
                "AND lease_expires_at IS NOT NULL AND lease_expires_at > %s "
                "RETURNING *",
                (ts, lease_until, ts, g, s, jid, w, ts),
            ).fetchone()
        return _job_from_row(row) if row is not None else None

    def complete(
        self,
        *,
        group_id: str,
        school_id: str,
        job_id: str,
        worker_id: str,
        result: Any = None,
        now: Optional[datetime] = None,
    ) -> Job:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        jid = _require_text(job_id, "job_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        ts = self._now(now)
        try:
            result_json = json.dumps(
                {} if result is None else result,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            raise QueueError(
                "The job result must be JSON-serializable before it can be stored.",
                code="INVALID_RESULT",
            ) from None
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "UPDATE ent_worker_job SET status = 'SUCCEEDED', result = %s::jsonb, "
                "completed_at = %s, updated_at = %s, leased_by = NULL, "
                "lease_expires_at = NULL, heartbeat_at = NULL, next_attempt_at = NULL, "
                "last_error = NULL "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                "AND status = 'CLAIMED' AND leased_by = %s "
                "RETURNING *",
                (result_json, ts, ts, g, s, jid, w),
            ).fetchone()
            if row is None:
                raise QueueError(
                    "The job is not currently leased to this worker.",
                    code="NOT_LEASED",
                )
        return _job_from_row(row)

    def fail(
        self,
        *,
        group_id: str,
        school_id: str,
        job_id: str,
        worker_id: str,
        error: Any,
        now: Optional[datetime] = None,
    ) -> Job:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        jid = _require_text(job_id, "job_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        ts = self._now(now)
        safe_error = sanitize_error(error)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s FOR UPDATE",
                (g, s, jid),
            ).fetchone()
            if row is None or row["status"] != "CLAIMED" or row["leased_by"] != w:
                raise QueueError(
                    "The job is not currently leased to this worker.",
                    code="NOT_LEASED",
                )
            attempts_now = int(row["attempts"])
            max_attempts = int(row["max_attempts"])
            if attempts_now >= max_attempts:
                updated = cur.execute(
                    "UPDATE ent_worker_job SET status = 'DEAD_LETTER', dead_letter = true, "
                    "dead_lettered_at = %s, last_error = %s, leased_by = NULL, "
                    "lease_expires_at = NULL, heartbeat_at = NULL, next_attempt_at = NULL, "
                    "updated_at = %s "
                    "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                    "RETURNING *",
                    (ts, safe_error, ts, g, s, jid),
                ).fetchone()
            else:
                exponent = max(attempts_now, 1) - 1
                delay = min(
                    self._retry_max_seconds,
                    self._retry_base_seconds * (2 ** exponent),
                )
                retry_at = ts + timedelta(seconds=delay)
                updated = cur.execute(
                    "UPDATE ent_worker_job SET status = 'PENDING', visible_at = %s, "
                    "next_attempt_at = %s, last_error = %s, leased_by = NULL, "
                    "lease_expires_at = NULL, heartbeat_at = NULL, updated_at = %s "
                    "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                    "RETURNING *",
                    (retry_at, retry_at, safe_error, ts, g, s, jid),
                ).fetchone()
        if updated is None:
            raise QueueError("The job could not be updated.", code="UPDATE_FAILED")
        return _job_from_row(updated)

    def release(
        self,
        *,
        group_id: str,
        school_id: str,
        job_id: str,
        worker_id: str,
        delay_seconds: float = 0.0,
        refund_attempt: bool = True,
        reason: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Job:
        """Return a claimed job to PENDING without executing it."""
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        jid = _require_text(job_id, "job_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        ts = self._now(now)
        delay = _require_nonnegative_number(delay_seconds, "delay_seconds")
        visible = ts + timedelta(seconds=delay)
        safe_reason = sanitize_error(reason) if reason is not None else None
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "SELECT * FROM ent_worker_job "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s FOR UPDATE",
                (g, s, jid),
            ).fetchone()
            if row is None or row["status"] != "CLAIMED" or row["leased_by"] != w:
                raise QueueError(
                    "The job is not currently leased to this worker.",
                    code="NOT_LEASED",
                )
            attempts_now = int(row["attempts"])
            if refund_attempt and attempts_now > 0:
                attempts_now -= 1
            last_error = safe_reason if safe_reason is not None else row["last_error"]
            updated = cur.execute(
                "UPDATE ent_worker_job SET status = 'PENDING', attempts = %s, "
                "visible_at = %s, next_attempt_at = %s, leased_by = NULL, "
                "lease_expires_at = NULL, heartbeat_at = NULL, last_error = %s, "
                "updated_at = %s "
                "WHERE group_id = %s AND school_id = %s AND job_id = %s "
                "RETURNING *",
                (attempts_now, visible, visible, last_error, ts, g, s, jid),
            ).fetchone()
        if updated is None:
            raise QueueError("The job could not be updated.", code="UPDATE_FAILED")
        return _job_from_row(updated)

    def record_heartbeat(
        self,
        *,
        group_id: str,
        school_id: str,
        worker_id: str,
        status: str = "active",
        current_job_id: Optional[str] = None,
        processed_delta: int = 0,
        failed_delta: int = 0,
        dead_letter_delta: int = 0,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        state = _require_text(status, "status", max_length=32)
        for name, value in (
            ("processed_delta", processed_delta),
            ("failed_delta", failed_delta),
            ("dead_letter_delta", dead_letter_delta),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise QueueError(f"{name} must be a non-negative integer.", code="INVALID_INPUT")
        ts = self._now(now)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "INSERT INTO ent_worker_heartbeat "
                "(group_id, school_id, worker_id, status, current_job_id, "
                " last_heartbeat_at, processed_count, failed_count, dead_letter_count, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (group_id, school_id, worker_id) DO UPDATE SET "
                "status = EXCLUDED.status, current_job_id = EXCLUDED.current_job_id, "
                "last_heartbeat_at = EXCLUDED.last_heartbeat_at, "
                "processed_count = ent_worker_heartbeat.processed_count + EXCLUDED.processed_count, "
                "failed_count = ent_worker_heartbeat.failed_count + EXCLUDED.failed_count, "
                "dead_letter_count = ent_worker_heartbeat.dead_letter_count + EXCLUDED.dead_letter_count, "
                "updated_at = EXCLUDED.updated_at "
                "RETURNING *",
                (
                    g,
                    s,
                    w,
                    state,
                    current_job_id,
                    ts,
                    processed_delta,
                    failed_delta,
                    dead_letter_delta,
                    ts,
                ),
            ).fetchone()
        if row is None:
            raise QueueError("The worker heartbeat could not be recorded.", code="UPDATE_FAILED")
        return dict(row)

    def get_worker_heartbeat(
        self, *, group_id: str, school_id: str, worker_id: str
    ) -> Optional[dict[str, Any]]:
        g = _require_text(group_id, "group_id")
        s = _require_text(school_id, "school_id")
        w = _require_text(worker_id, "worker_id", max_length=128)
        with _tenant_dict_cursor(self._conn, g, s) as cur:
            row = cur.execute(
                "SELECT * FROM ent_worker_heartbeat "
                "WHERE group_id = %s AND school_id = %s AND worker_id = %s",
                (g, s, w),
            ).fetchone()
        return dict(row) if row is not None else None
