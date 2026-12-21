"""Durable worker loop and CLI entrypoint for Phase 5 P5.5.

Workers claim tenant-scoped jobs with a visibility lease, run registered
internal handlers with a circuit breaker, retry failures with bounded backoff,
retain dead letters, persist health heartbeats and write append-only audit rows.
No agent tools, direct sends or approval bypasses exist here; handlers represent
internal background work only.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

import psycopg

from alan_platform.resilience import CircuitBreaker, ResilienceError
from alan_platform.tenant_controls import TenantControlService, TenantPaused
from app.config import ConfigError, load_settings
from app.queue import (
    Job,
    PgJobQueue,
    QueueError,
    _require_aware,
    _require_text,
    sanitize_error,
    sanitize_text,
    tenant_runtime_actor,
)

logger = logging.getLogger(__name__)

JobHandler = Callable[[Job, datetime], Any]


class WorkerError(ValueError):
    """Safe worker configuration or runtime error."""

    def __init__(self, message: str, *, code: str = "WORKER_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class HandlerRegistry:
    """Registry of internal job handlers keyed by job_type."""

    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        try:
            name = _require_text(job_type, "job_type", max_length=128)
        except QueueError as exc:
            raise WorkerError(str(exc), code="INVALID_INPUT") from None
        if not callable(handler):
            raise WorkerError("A job handler must be callable.", code="INVALID_INPUT")
        self._handlers[name] = handler

    def get(self, job_type: str) -> Optional[JobHandler]:
        return self._handlers.get(job_type)

    def job_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))


def _as_registry(
    registry: Optional["HandlerRegistry | Mapping[str, JobHandler]"],
) -> HandlerRegistry:
    if registry is None:
        return HandlerRegistry()
    if isinstance(registry, HandlerRegistry):
        return registry
    if isinstance(registry, Mapping):
        resolved = HandlerRegistry()
        for job_type, handler in registry.items():
            resolved.register(job_type, handler)
        return resolved
    raise WorkerError(
        "registry must be a HandlerRegistry or a mapping of handlers.",
        code="INVALID_INPUT",
    )


class Worker:
    """Bounded durable worker for one or more tenants."""

    def __init__(
        self,
        queue: PgJobQueue,
        *,
        worker_id: str,
        registry: Optional[HandlerRegistry | Mapping[str, JobHandler]] = None,
        controls: Optional[TenantControlService] = None,
        clock: Optional[Callable[[], datetime]] = None,
        lease_seconds: float = 60.0,
        batch_size: int = 10,
        circuit_failure_threshold: int = 3,
        circuit_recovery_seconds: float = 30.0,
        offline: Optional[bool] = None,
        stop_event: Any = None,
    ) -> None:
        if not isinstance(queue, PgJobQueue):
            raise WorkerError("Worker requires a PgJobQueue.", code="INVALID_INPUT")
        try:
            self._worker_id = _require_text(worker_id, "worker_id", max_length=128)
        except QueueError as exc:
            raise WorkerError(str(exc), code="INVALID_INPUT") from None
        if isinstance(batch_size, bool) or not isinstance(batch_size, int):
            raise WorkerError("batch_size must be a positive integer.", code="INVALID_INPUT")
        if batch_size < 1 or batch_size > 1000:
            raise WorkerError("batch_size must be between 1 and 1000.", code="INVALID_INPUT")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, (int, float))
            or not math.isfinite(float(lease_seconds))
            or float(lease_seconds) <= 0
        ):
            raise WorkerError("lease_seconds must be a positive number.", code="INVALID_INPUT")
        if (
            isinstance(circuit_failure_threshold, bool)
            or not isinstance(circuit_failure_threshold, int)
            or circuit_failure_threshold < 1
        ):
            raise WorkerError(
                "circuit_failure_threshold must be a positive integer.",
                code="INVALID_INPUT",
            )
        if (
            isinstance(circuit_recovery_seconds, bool)
            or not isinstance(circuit_recovery_seconds, (int, float))
            or not math.isfinite(float(circuit_recovery_seconds))
            or float(circuit_recovery_seconds) <= 0
        ):
            raise WorkerError(
                "circuit_recovery_seconds must be a positive number.",
                code="INVALID_INPUT",
            )
        if stop_event is not None and not callable(getattr(stop_event, "is_set", None)):
            raise WorkerError("stop_event must provide an is_set() method.", code="INVALID_INPUT")
        self._queue = queue
        self._registry = _as_registry(registry)
        self._controls = controls
        self._clock = clock if clock is not None else _utcnow
        self._lease_seconds = float(lease_seconds)
        self._batch_size = batch_size
        self._circuit_failure_threshold = circuit_failure_threshold
        self._circuit_recovery_seconds = float(circuit_recovery_seconds)
        if offline is None:
            offline = os.environ.get("MSOE_LLM_EXTERNAL", "on").strip().lower() == "off"
        self._offline = bool(offline)
        self._stop_event = stop_event
        self._breakers: dict[str, CircuitBreaker] = {}
        self._processed_total = 0
        self._failed_total = 0
        self._dead_letter_total = 0
        self._last_heartbeat_at: Optional[datetime] = None
        self._last_cycle: Optional[dict[str, Any]] = None

    def __repr__(self) -> str:
        return (
            f"<Worker worker_id={self._worker_id!r} "
            f"handlers={len(self._registry.job_types())}>"
        )

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def offline(self) -> bool:
        return self._offline

    def _now(self, now: Optional[datetime] = None) -> datetime:
        value = now if now is not None else self._clock()
        try:
            return _require_aware(value, "now")
        except QueueError as exc:
            raise WorkerError(str(exc), code="INVALID_TIME") from None

    def register(self, job_type: str, handler: JobHandler) -> None:
        self._registry.register(job_type, handler)

    def _breaker(self, job_type: str) -> CircuitBreaker:
        breaker = self._breakers.get(job_type)
        if breaker is None:
            try:
                breaker = CircuitBreaker(
                    name=f"worker:{job_type}",
                    failure_threshold=self._circuit_failure_threshold,
                    recovery_timeout_seconds=self._circuit_recovery_seconds,
                    clock=self._clock,
                )
            except ResilienceError as exc:
                raise WorkerError(str(exc), code="CONFIG_ERROR") from None
            self._breakers[job_type] = breaker
        return breaker

    def _audit(
        self,
        *,
        group_id: str,
        school_id: str,
        event_type: str,
        subject_id: str,
        payload: Mapping[str, Any],
        now: datetime,
    ) -> None:
        self._queue.append_audit(
            group_id=group_id,
            school_id=school_id,
            actor_id=self._worker_id,
            event_type=event_type,
            subject_id=subject_id,
            payload=payload,
            now=now,
        )

    def _record_heartbeat(
        self,
        *,
        group_id: str,
        school_id: str,
        now: datetime,
        status: str,
        processed: int = 0,
        failed: int = 0,
        dead_letter: int = 0,
    ) -> dict[str, Any]:
        heartbeat = self._queue.record_heartbeat(
            group_id=group_id,
            school_id=school_id,
            worker_id=self._worker_id,
            status=status,
            processed_delta=processed,
            failed_delta=failed,
            dead_letter_delta=dead_letter,
            now=now,
        )
        self._last_heartbeat_at = heartbeat["last_heartbeat_at"]
        return heartbeat

    def _kill_switch_summary(
        self,
        *,
        group_id: str,
        school_id: str,
        now: datetime,
        reason: str,
    ) -> dict[str, Any]:
        safe_reason = sanitize_text(reason)
        self._audit(
            group_id=group_id,
            school_id=school_id,
            event_type="worker.kill_switch_blocked",
            subject_id="worker_kill_switch",
            payload={"reason": safe_reason, "worker_id": self._worker_id},
            now=now,
        )
        heartbeat = self._record_heartbeat(
            group_id=group_id,
            school_id=school_id,
            now=now,
            status="paused",
        )
        summary: dict[str, Any] = {
            "status": "paused",
            "worker_id": self._worker_id,
            "group_id": group_id,
            "school_id": school_id,
            "llm_external": "off" if self._offline else "on",
            "claimed": 0,
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "dead_lettered": 0,
            "deferred": 0,
            "circuit_open_skips": 0,
            "kill_switch": True,
            "heartbeat_at": now.isoformat(),
            "heartbeat_status": heartbeat["status"],
        }
        self._last_cycle = summary
        return summary

    def run_once(
        self,
        *,
        group_id: str,
        school_id: str,
        limit: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        try:
            g = _require_text(group_id, "group_id")
            s = _require_text(school_id, "school_id")
        except QueueError as exc:
            raise WorkerError(str(exc), code="INVALID_INPUT") from None
        ts = self._now(now)
        batch = self._batch_size if limit is None else limit
        if isinstance(batch, bool) or not isinstance(batch, int) or batch < 1 or batch > 1000:
            raise WorkerError("limit must be an integer between 1 and 1000.", code="INVALID_INPUT")
        if self._stop_event is not None and self._stop_event.is_set():
            return {
                "status": "stopped",
                "worker_id": self._worker_id,
                "group_id": g,
                "school_id": s,
                "llm_external": "off" if self._offline else "on",
                "claimed": 0,
                "processed": 0,
                "succeeded": 0,
                "failed": 0,
                "dead_lettered": 0,
                "deferred": 0,
                "circuit_open_skips": 0,
                "kill_switch": False,
                "heartbeat_at": ts.isoformat(),
                "heartbeat_status": "stopped",
            }
        if self._controls is not None:
            try:
                self._controls.require_operational(
                    tenant_runtime_actor(g, s, self._worker_id)
                )
            except TenantPaused as exc:
                return self._kill_switch_summary(
                    group_id=g, school_id=s, now=ts, reason=str(exc)
                )
        try:
            claimed = self._queue.claim(
                group_id=g,
                school_id=s,
                worker_id=self._worker_id,
                limit=batch,
                lease_seconds=self._lease_seconds,
                now=ts,
            )
        except TenantPaused as exc:
            return self._kill_switch_summary(
                group_id=g, school_id=s, now=ts, reason=str(exc)
            )
        succeeded = 0
        failed = 0
        dead_lettered = 0
        deferred = 0
        circuit_open_skips = 0
        stop_reached = False
        for index, job in enumerate(claimed):
            if self._stop_event is not None and self._stop_event.is_set():
                stop_reached = True
                for pending_job in claimed[index:]:
                    try:
                        self._queue.release(
                            group_id=g,
                            school_id=s,
                            job_id=pending_job.job_id,
                            worker_id=self._worker_id,
                            refund_attempt=True,
                            reason="Worker stopped before processing the job.",
                            now=ts,
                        )
                    except QueueError:
                        # Lease expiry will make the job visible again; never drop it.
                        logger.warning(
                            "job_release_failed worker_id=%s job_id=%s",
                            self._worker_id,
                            pending_job.job_id,
                        )
                    deferred += 1
                break
            breaker = self._breaker(job.job_type)
            if not breaker.allow(now=ts):
                circuit_open_skips += 1
                try:
                    self._queue.release(
                        group_id=g,
                        school_id=s,
                        job_id=job.job_id,
                        worker_id=self._worker_id,
                        delay_seconds=self._circuit_recovery_seconds,
                        refund_attempt=True,
                        reason="Deferred while the circuit breaker is open.",
                        now=ts,
                    )
                except QueueError as exc:
                    logger.warning(
                        "job_defer_failed worker_id=%s job_id=%s error=%s",
                        self._worker_id,
                        job.job_id,
                        sanitize_error(exc),
                    )
                self._audit(
                    group_id=g,
                    school_id=s,
                    event_type="worker.circuit_open",
                    subject_id=job.job_id,
                    payload={"job_type": job.job_type, "circuit_state": breaker.state},
                    now=ts,
                )
                deferred += 1
                continue
            handler = self._registry.get(job.job_type)
            try:
                if handler is None:
                    raise WorkerError(
                        "No handler is registered for this job type.",
                        code="NO_HANDLER",
                    )
                result = handler(job, ts)
                completed = self._queue.complete(
                    group_id=g,
                    school_id=s,
                    job_id=job.job_id,
                    worker_id=self._worker_id,
                    result=result,
                    now=ts,
                )
            except Exception as exc:  # handler failure is caught once at the job boundary
                error_text = sanitize_error(exc)
                breaker.record_failure(now=ts)
                try:
                    updated = self._queue.fail(
                        group_id=g,
                        school_id=s,
                        job_id=job.job_id,
                        worker_id=self._worker_id,
                        error=error_text,
                        now=ts,
                    )
                except QueueError as queue_exc:
                    logger.warning(
                        "job_fail_update_failed worker_id=%s job_id=%s job_type=%s error=%s",
                        self._worker_id,
                        job.job_id,
                        job.job_type,
                        sanitize_error(queue_exc),
                    )
                    failed += 1
                    self._failed_total += 1
                    continue
                failed += 1
                self._failed_total += 1
                if updated.status == "DEAD_LETTER":
                    dead_lettered += 1
                    self._dead_letter_total += 1
                    self._audit(
                        group_id=g,
                        school_id=s,
                        event_type="worker.job_dead_lettered",
                        subject_id=job.job_id,
                        payload={
                            "job_type": job.job_type,
                            "attempts": updated.attempts,
                            "max_attempts": updated.max_attempts,
                            "error": error_text,
                        },
                        now=ts,
                    )
                    logger.warning(
                        "job_dead_lettered worker_id=%s job_id=%s job_type=%s attempts=%s error=%s",
                        self._worker_id,
                        job.job_id,
                        job.job_type,
                        updated.attempts,
                        error_text,
                    )
                else:
                    self._audit(
                        group_id=g,
                        school_id=s,
                        event_type="worker.job_failed",
                        subject_id=job.job_id,
                        payload={
                            "job_type": job.job_type,
                            "attempts": updated.attempts,
                            "max_attempts": updated.max_attempts,
                            "retry_scheduled": True,
                            "error": error_text,
                        },
                        now=ts,
                    )
                    logger.warning(
                        "job_failed worker_id=%s job_id=%s job_type=%s attempt=%s error=%s",
                        self._worker_id,
                        job.job_id,
                        job.job_type,
                        updated.attempts,
                        error_text,
                    )
                continue
            breaker.record_success()
            succeeded += 1
            self._processed_total += 1
            self._audit(
                group_id=g,
                school_id=s,
                event_type="worker.job_succeeded",
                subject_id=job.job_id,
                payload={
                    "job_type": job.job_type,
                    "attempts": completed.attempts,
                    "max_attempts": completed.max_attempts,
                },
                now=ts,
            )
        heartbeat_status = "stopped" if stop_reached else ("active" if claimed else "idle")
        heartbeat = self._record_heartbeat(
            group_id=g,
            school_id=s,
            now=ts,
            status=heartbeat_status,
            processed=succeeded,
            failed=failed,
            dead_letter=dead_lettered,
        )
        summary = {
            "status": "stopped" if stop_reached else "ok",
            "worker_id": self._worker_id,
            "group_id": g,
            "school_id": s,
            "llm_external": "off" if self._offline else "on",
            "claimed": len(claimed),
            "processed": succeeded,
            "succeeded": succeeded,
            "failed": failed,
            "dead_lettered": dead_lettered,
            "deferred": deferred,
            "circuit_open_skips": circuit_open_skips,
            "kill_switch": False,
            "heartbeat_at": ts.isoformat(),
            "heartbeat_status": heartbeat["status"],
        }
        self._last_cycle = summary
        return summary

    def run(
        self,
        *,
        tenants: Iterable[tuple[str, str]],
        max_iterations: Optional[int] = None,
        stop_event: Any = None,
        poll_interval_seconds: float = 0.0,
        sleep: Optional[Callable[[float], None]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        effective_stop = stop_event if stop_event is not None else self._stop_event
        if effective_stop is not None and not callable(getattr(effective_stop, "is_set", None)):
            raise WorkerError("stop_event must provide an is_set() method.", code="INVALID_INPUT")
        if max_iterations is None and effective_stop is None:
            raise WorkerError(
                "run requires max_iterations or stop_event so the worker stays bounded.",
                code="INVALID_INPUT",
            )
        if max_iterations is not None:
            if (
                isinstance(max_iterations, bool)
                or not isinstance(max_iterations, int)
                or max_iterations < 1
            ):
                raise WorkerError("max_iterations must be a positive integer.", code="INVALID_INPUT")
        if (
            isinstance(poll_interval_seconds, bool)
            or not isinstance(poll_interval_seconds, (int, float))
            or not math.isfinite(float(poll_interval_seconds))
            or float(poll_interval_seconds) < 0
        ):
            raise WorkerError(
                "poll_interval_seconds must be a non-negative number.",
                code="INVALID_INPUT",
            )
        resolved_tenants: list[tuple[str, str]] = []
        for item in tenants:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise WorkerError(
                    "tenants must contain (group_id, school_id) pairs.",
                    code="INVALID_INPUT",
                )
            try:
                resolved_tenants.append(
                    (_require_text(item[0], "group_id"), _require_text(item[1], "school_id"))
                )
            except QueueError as exc:
                raise WorkerError(str(exc), code="INVALID_INPUT") from None
        totals = {
            "claimed": 0,
            "processed": 0,
            "succeeded": 0,
            "failed": 0,
            "dead_lettered": 0,
            "deferred": 0,
            "circuit_open_skips": 0,
            "kill_switch_cycles": 0,
        }
        iterations = 0
        while True:
            if effective_stop is not None and effective_stop.is_set():
                break
            if max_iterations is not None and iterations >= max_iterations:
                break
            iterations += 1
            for group_id, school_id in resolved_tenants:
                if effective_stop is not None and effective_stop.is_set():
                    break
                summary = self.run_once(
                    group_id=group_id, school_id=school_id, now=now
                )
                for key in (
                    "claimed",
                    "processed",
                    "succeeded",
                    "failed",
                    "dead_lettered",
                    "deferred",
                    "circuit_open_skips",
                ):
                    totals[key] += int(summary.get(key, 0))
                if summary.get("kill_switch"):
                    totals["kill_switch_cycles"] += 1
            if effective_stop is not None and effective_stop.is_set():
                break
            if max_iterations is not None and iterations >= max_iterations:
                break
            if poll_interval_seconds > 0 and sleep is not None:
                sleep(float(poll_interval_seconds))
        return {
            "status": "ok",
            "worker_id": self._worker_id,
            "llm_external": "off" if self._offline else "on",
            "iterations": iterations,
            "tenants": len(resolved_tenants),
            **totals,
        }

    def health(
        self,
        *,
        group_id: Optional[str] = None,
        school_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        states = {
            job_type: breaker.state
            for job_type, breaker in sorted(self._breakers.items())
        }
        overall = "degraded" if any(state == "open" for state in states.values()) else "ok"
        heartbeat_at = self._last_heartbeat_at or ts
        result: dict[str, Any] = {
            "status": overall,
            "worker_id": self._worker_id,
            "heartbeat_at": heartbeat_at.isoformat(),
            "llm_external": "off" if self._offline else "on",
            "registered_job_types": list(self._registry.job_types()),
            "circuits": states,
            "processed_total": self._processed_total,
            "failed_total": self._failed_total,
            "dead_letter_total": self._dead_letter_total,
            "last_cycle": dict(self._last_cycle) if self._last_cycle is not None else None,
        }
        if group_id is not None and school_id is not None:
            try:
                g = _require_text(group_id, "group_id")
                s = _require_text(school_id, "school_id")
            except QueueError as exc:
                raise WorkerError(str(exc), code="INVALID_INPUT") from None
            row = self._queue.get_worker_heartbeat(
                group_id=g, school_id=s, worker_id=self._worker_id
            )
            if row is not None:
                result["persisted_heartbeat"] = {
                    "status": row["status"],
                    "last_heartbeat_at": row["last_heartbeat_at"].isoformat(),
                    "processed_count": row["processed_count"],
                    "failed_count": row["failed_count"],
                    "dead_letter_count": row["dead_letter_count"],
                }
        return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.worker",
        description="Run the Enterprise Alan durable worker.",
    )
    parser.add_argument("--once", action="store_true", help="Run one bounded worker cycle.")
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help="Bound the number of worker iterations (defaults to 1 with --once).",
    )
    parser.add_argument(
        "--tenant",
        action="append",
        default=[],
        metavar="GROUP_ID:SCHOOL_ID",
        help="Tenant pair to process; repeat for multiple schools.",
    )
    parser.add_argument("--group-id", default=None, help="Tenant group id.")
    parser.add_argument("--school-id", default=None, help="Tenant school id.")
    parser.add_argument(
        "--worker-id",
        default=None,
        help="Worker identifier (defaults to a synthetic local id).",
    )
    parser.add_argument("--batch-size", type=int, default=10, help="Maximum jobs per cycle.")
    parser.add_argument(
        "--lease-seconds", type=float, default=60.0, help="Job visibility lease seconds."
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.0,
        help="Seconds between iterations when more than one iteration runs.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Force the deterministic offline worker mode (no network calls).",
    )
    return parser


def _parse_tenants(args: argparse.Namespace) -> list[tuple[str, str]]:
    tenants: list[tuple[str, str]] = []
    for raw in args.tenant:
        if not isinstance(raw, str) or raw.count(":") != 1:
            raise WorkerError(
                "--tenant must be formatted as GROUP_ID:SCHOOL_ID.",
                code="INVALID_INPUT",
            )
        group_id, school_id = raw.split(":", 1)
        if not group_id.strip() or not school_id.strip():
            raise WorkerError(
                "--tenant requires both group and school ids.",
                code="INVALID_INPUT",
            )
        tenants.append((group_id.strip(), school_id.strip()))
    if args.group_id is not None or args.school_id is not None:
        if not args.group_id or not args.school_id:
            raise WorkerError(
                "--group-id and --school-id must be provided together.",
                code="INVALID_INPUT",
            )
        tenants.append((args.group_id.strip(), args.school_id.strip()))
    deduped: list[tuple[str, str]] = []
    for tenant in tenants:
        if tenant not in deduped:
            deduped.append(tenant)
    return deduped


def main(
    argv: Optional[list[str]] = None,
    *,
    conn: Any = None,
    queue: Optional[PgJobQueue] = None,
    registry: Optional[HandlerRegistry | Mapping[str, JobHandler]] = None,
    clock: Optional[Callable[[], datetime]] = None,
    controls: Optional[TenantControlService] = None,
    dataset_provider: Optional[Callable[[Job], Any]] = None,
    dsn: Optional[str] = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    owns_conn = False
    resolved_dsn: Optional[str] = dsn.strip() if isinstance(dsn, str) and dsn.strip() else None
    try:
        try:
            tenants = _parse_tenants(args)
        except WorkerError as exc:
            print(json.dumps({"status": "error", "message": str(exc)}, sort_keys=True))
            return 2
        if conn is None and queue is None:
            try:
                settings = load_settings()
            except ConfigError:
                print(
                    json.dumps(
                        {
                            "status": "error",
                            "message": "The worker configuration is invalid. Check the deployment environment variables.",
                        },
                        sort_keys=True,
                    )
                )
                return 2
            if not settings.database_url:
                print(
                    json.dumps(
                        {
                            "status": "error",
                            "message": "No PostgreSQL database is configured, so the worker cannot run.",
                        },
                        sort_keys=True,
                    )
                )
                return 2
            resolved_dsn = settings.database_url
            try:
                conn = psycopg.connect(settings.database_url, connect_timeout=5)
                owns_conn = True
            except psycopg.Error:
                print(
                    json.dumps(
                        {
                            "status": "error",
                            "message": "Could not connect to the worker database.",
                        },
                        sort_keys=True,
                    )
                )
                return 2
        if queue is None:
            queue = PgJobQueue(
                conn,
                clock=clock if clock is not None else _utcnow,
                lease_seconds=args.lease_seconds,
                controls=controls,
            )
        if registry is None and resolved_dsn:
            from app.learning_jobs import reflection_model_from_env
            from app.proactive_jobs import build_proactive_registry

            registry = build_proactive_registry(
                dsn=resolved_dsn,
                dataset_provider=dataset_provider,
                clock=clock if clock is not None else _utcnow,
                reflection_model=reflection_model_from_env(offline=args.offline),
            )
        worker_id = args.worker_id or f"worker_{uuid.uuid4().hex[:12]}"
        worker = Worker(
            queue,
            worker_id=worker_id,
            registry=registry,
            controls=controls,
            clock=clock if clock is not None else _utcnow,
            lease_seconds=args.lease_seconds,
            batch_size=args.batch_size,
            offline=True if args.offline else None,
        )
        if not tenants:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT group_id, school_id FROM ent_school "
                        "ORDER BY group_id, school_id LIMIT 100"
                    )
                    rows = cur.fetchall()
                conn.rollback()
            except psycopg.Error:
                print(
                    json.dumps(
                        {
                            "status": "error",
                            "message": "Could not list tenants for the worker. Provide --tenant explicitly.",
                        },
                        sort_keys=True,
                    )
                )
                return 2
            tenants = [(str(row[0]), str(row[1])) for row in rows]
        if not tenants:
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "worker_id": worker.worker_id,
                        "iterations": 0,
                        "tenants": 0,
                        "processed": 0,
                        "llm_external": "off" if worker.offline else "on",
                    },
                    sort_keys=True,
                )
            )
            return 0
        max_iterations = args.max_iterations
        if max_iterations is None:
            max_iterations = 1
        if max_iterations < 1:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "message": "--max-iterations must be a positive integer.",
                    },
                    sort_keys=True,
                )
            )
            return 2
        summary = worker.run(
            tenants=tenants,
            max_iterations=max_iterations,
            poll_interval_seconds=args.poll_interval,
        )
        print(json.dumps(summary, sort_keys=True))
        return 0
    except (WorkerError, QueueError) as exc:
        print(json.dumps({"status": "error", "message": sanitize_text(exc)}, sort_keys=True))
        return 2
    finally:
        if owns_conn and conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
