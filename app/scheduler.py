"""Deterministic scheduler for Phase 5 P5.5 background jobs.

The scheduler computes deterministic time-slot keys for registered job types,
records each slot in ent_scheduler_run and enqueues a durable job idempotently.
Repeated calls for the same slot never create duplicate jobs or scheduler rows.
"""
from __future__ import annotations

import math
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from psycopg.rows import dict_row

from alan_platform.tenant_controls import TenantControlService, TenantPaused
from app.db import tenant_cursor
from app.queue import (
    PgJobQueue,
    QueueError,
    _require_aware,
    _require_text,
    sanitize_text,
    tenant_runtime_actor,
)

RHYTHM_EVENTS = "rhythm.events"
SENTINEL_RUN = "sentinel.run"
CASE_SLA_SWEEP = "case.sla_sweep"
NOTIFICATION_DIGEST = "notification.digest"
POLICY_REFRESH = "policy.refresh"
RETENTION_PURGE = "retention.purge"
BACKUP_METADATA = "backup.metadata"
LEARNING_REFLECT = "learning.reflect"
CONNECTOR_SYNC = "connector.sync"
CONNECTOR_ALERTS = "connector.alerts"
LOCAL_INFERENCE_EVALUATE = "local_inference.evaluate"
BENCHMARK_EVALUATE = "benchmark.evaluate"


class SchedulerError(ValueError):
    """Safe scheduler configuration or input error."""

    def __init__(self, message: str, *, code: str = "SCHEDULER_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ScheduledJobType:
    name: str
    interval_seconds: int
    payload_factory: Optional[Callable[[datetime, str], Mapping[str, Any]]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise SchedulerError("Job type name must be a non-empty string.", code="INVALID_INPUT")
        if len(self.name.strip()) > 128:
            raise SchedulerError("Job type name is too long.", code="INVALID_INPUT")
        if (
            isinstance(self.interval_seconds, bool)
            or not isinstance(self.interval_seconds, int)
            or self.interval_seconds < 1
        ):
            raise SchedulerError(
                "Job type interval_seconds must be a positive integer.",
                code="INVALID_INPUT",
            )
        if self.payload_factory is not None and not callable(self.payload_factory):
            raise SchedulerError(
                "Job type payload_factory must be callable.",
                code="INVALID_INPUT",
            )


@dataclass(frozen=True)
class ScheduledSlot:
    job_type: str
    scheduled_for: datetime
    schedule_key: str
    idempotency_key: str


def default_job_types() -> tuple[ScheduledJobType, ...]:
    """Deterministic default cadences for the P5.5 background job families."""
    return (
        ScheduledJobType(RHYTHM_EVENTS, 300),
        ScheduledJobType(SENTINEL_RUN, 300),
        ScheduledJobType(CASE_SLA_SWEEP, 300),
        ScheduledJobType(NOTIFICATION_DIGEST, 3600),
        ScheduledJobType(POLICY_REFRESH, 86400),
        ScheduledJobType(RETENTION_PURGE, 86400),
        ScheduledJobType(BACKUP_METADATA, 86400),
        ScheduledJobType(LEARNING_REFLECT, 86400),
        ScheduledJobType(CONNECTOR_SYNC, 900),
        ScheduledJobType(CONNECTOR_ALERTS, 900),
        ScheduledJobType(LOCAL_INFERENCE_EVALUATE, 3600),
        ScheduledJobType(BENCHMARK_EVALUATE, 86400),
    )


@contextmanager
def _dict_cursor(conn: Any, group_id: str, school_id: str) -> Iterator[Any]:
    with tenant_cursor(conn, group_id, school_id) as cur:
        cur.row_factory = dict_row
        yield cur


class Scheduler:
    """Tenant-scoped deterministic scheduler backed by Postgres dedupe rows."""

    def __init__(
        self,
        conn: Any,
        *,
        group_id: str,
        school_id: str,
        queue: Optional[PgJobQueue] = None,
        controls: Optional[TenantControlService] = None,
        clock: Callable[[], datetime] = _utcnow,
        job_types: Optional[Iterable[ScheduledJobType]] = None,
        rhythm: Any = None,
        actor_id: str = "system:scheduler",
    ) -> None:
        try:
            self._group_id = _require_text(group_id, "group_id")
            self._school_id = _require_text(school_id, "school_id")
            self._actor_id = _require_text(actor_id, "actor_id", max_length=128)
        except QueueError as exc:
            raise SchedulerError(str(exc), code="INVALID_INPUT") from None
        self._conn = conn
        self._clock = clock
        self._controls = controls
        self._rhythm = rhythm
        self._queue = queue if queue is not None else PgJobQueue(
            conn, clock=clock, controls=controls
        )
        self._job_types: dict[str, ScheduledJobType] = {}
        for job_type in (default_job_types() if job_types is None else job_types):
            if not isinstance(job_type, ScheduledJobType):
                raise SchedulerError(
                    "job_types must contain ScheduledJobType values.",
                    code="INVALID_INPUT",
                )
            self._job_types[job_type.name] = job_type

    def __repr__(self) -> str:
        return f"<Scheduler job_types={len(self._job_types)}>"

    def _now(self, now: Optional[datetime] = None) -> datetime:
        value = now if now is not None else self._clock()
        try:
            return _require_aware(value, "now")
        except QueueError as exc:
            raise SchedulerError(str(exc), code="INVALID_TIME") from None

    @property
    def job_types(self) -> tuple[ScheduledJobType, ...]:
        return tuple(self._job_types[name] for name in sorted(self._job_types))

    def register_job_type(
        self,
        name: str,
        interval_seconds: int,
        *,
        payload_factory: Optional[Callable[[datetime, str], Mapping[str, Any]]] = None,
    ) -> ScheduledJobType:
        job_type = ScheduledJobType(
            name=name, interval_seconds=interval_seconds, payload_factory=payload_factory
        )
        self._job_types[job_type.name] = job_type
        return job_type

    def _slot_for(self, job_type: ScheduledJobType, ts: datetime) -> ScheduledSlot:
        epoch = math.floor(ts.timestamp())
        slot_epoch = int(epoch // job_type.interval_seconds) * job_type.interval_seconds
        scheduled_for = datetime.fromtimestamp(slot_epoch, tz=timezone.utc)
        schedule_key = f"{job_type.name}:{slot_epoch}"
        return ScheduledSlot(
            job_type=job_type.name,
            scheduled_for=scheduled_for,
            schedule_key=schedule_key,
            idempotency_key=f"scheduler:{schedule_key}",
        )

    def _slot_allowed(self, slot: ScheduledSlot) -> bool:
        if self._rhythm is None or slot.job_type != RHYTHM_EVENTS:
            return True
        is_school_day = getattr(self._rhythm, "is_school_day", None)
        if not callable(is_school_day):
            return True
        return bool(is_school_day(slot.scheduled_for))

    def compute_due(self, now: Optional[datetime] = None) -> tuple[ScheduledSlot, ...]:
        ts = self._now(now)
        slots: list[ScheduledSlot] = []
        for name in sorted(self._job_types):
            slot = self._slot_for(self._job_types[name], ts)
            if self._slot_allowed(slot):
                slots.append(slot)
        if not slots:
            return ()
        keys = [slot.schedule_key for slot in slots]
        with _dict_cursor(self._conn, self._group_id, self._school_id) as cur:
            rows = cur.execute(
                "SELECT schedule_key FROM ent_scheduler_run "
                "WHERE group_id = %s AND school_id = %s AND schedule_key = ANY(%s)",
                (self._group_id, self._school_id, keys),
            ).fetchall()
        existing = {str(row["schedule_key"]) for row in rows}
        due = [slot for slot in slots if slot.schedule_key not in existing]
        due.sort(key=lambda item: (item.scheduled_for, item.job_type))
        return tuple(due)

    def _record_run(
        self, slot: ScheduledSlot, job_id: str, ts: datetime
    ) -> bool:
        run_id = f"run_{uuid.uuid4().hex}"
        with _dict_cursor(self._conn, self._group_id, self._school_id) as cur:
            row = cur.execute(
                "INSERT INTO ent_scheduler_run "
                "(run_id, group_id, school_id, schedule_key, job_type, scheduled_for, "
                " job_id, status, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'ENQUEUED', %s, %s) "
                "ON CONFLICT (group_id, school_id, schedule_key) DO NOTHING "
                "RETURNING run_id",
                (
                    run_id,
                    self._group_id,
                    self._school_id,
                    slot.schedule_key,
                    slot.job_type,
                    slot.scheduled_for,
                    job_id,
                    ts,
                    ts,
                ),
            ).fetchone()
        return row is not None

    def run_due(self, now: Optional[datetime] = None) -> dict[str, Any]:
        ts = self._now(now)
        if self._controls is not None:
            try:
                self._controls.require_operational(
                    tenant_runtime_actor(
                        self._group_id, self._school_id, self._actor_id
                    )
                )
            except TenantPaused as exc:
                reason = sanitize_text(str(exc))
                self._queue.append_audit(
                    group_id=self._group_id,
                    school_id=self._school_id,
                    actor_id=self._actor_id,
                    event_type="scheduler.kill_switch_blocked",
                    subject_id="scheduler",
                    payload={"reason": reason},
                    now=ts,
                )
                return {
                    "status": "paused",
                    "kill_switch": True,
                    "due": 0,
                    "enqueued": 0,
                    "already_enqueued": 0,
                    "recorded": 0,
                    "skipped_duplicates": 0,
                }
        due = self.compute_due(ts)
        enqueued = 0
        already_enqueued = 0
        recorded = 0
        skipped_duplicates = 0
        job_types_seen: set[str] = set()
        try:
            for slot in due:
                job_type = self._job_types[slot.job_type]
                payload: dict[str, Any] = {}
                if job_type.payload_factory is not None:
                    factory_payload = job_type.payload_factory(
                        slot.scheduled_for, slot.schedule_key
                    )
                    if not isinstance(factory_payload, Mapping):
                        raise SchedulerError(
                            "Job type payload_factory must return a mapping.",
                            code="INVALID_INPUT",
                        )
                    payload.update(dict(factory_payload))
                payload.setdefault("scheduled_for", slot.scheduled_for.isoformat())
                payload.setdefault("schedule_key", slot.schedule_key)
                payload.setdefault("job_type", slot.job_type)
                result = self._queue.enqueue(
                    group_id=self._group_id,
                    school_id=self._school_id,
                    job_type=slot.job_type,
                    idempotency_key=slot.idempotency_key,
                    payload=payload,
                    visible_at=slot.scheduled_for,
                )
                job_types_seen.add(slot.job_type)
                if result.created:
                    enqueued += 1
                else:
                    already_enqueued += 1
                if self._record_run(slot, result.job.job_id, ts):
                    recorded += 1
                else:
                    skipped_duplicates += 1
        except TenantPaused as exc:
            reason = sanitize_text(str(exc))
            self._queue.append_audit(
                group_id=self._group_id,
                school_id=self._school_id,
                actor_id=self._actor_id,
                event_type="scheduler.kill_switch_blocked",
                subject_id="scheduler",
                payload={"reason": reason},
                now=ts,
            )
            return {
                "status": "paused",
                "kill_switch": True,
                "due": len(due),
                "enqueued": enqueued,
                "already_enqueued": already_enqueued,
                "recorded": recorded,
                "skipped_duplicates": skipped_duplicates,
            }
        if due:
            self._queue.append_audit(
                group_id=self._group_id,
                school_id=self._school_id,
                actor_id=self._actor_id,
                event_type="scheduler.run_completed",
                subject_id="scheduler",
                payload={
                    "due": len(due),
                    "enqueued": enqueued,
                    "already_enqueued": already_enqueued,
                    "recorded": recorded,
                    "job_types": sorted(job_types_seen),
                },
                now=ts,
            )
        return {
            "status": "ok",
            "kill_switch": False,
            "due": len(due),
            "enqueued": enqueued,
            "already_enqueued": already_enqueued,
            "recorded": recorded,
            "skipped_duplicates": skipped_duplicates,
        }
