"""Bench durable worker loop: scheduler slots -> queue -> proactive handlers.

Runs only for the synthetic bench tenant. The scheduler enqueues the proactive
job types once per time slot and the durable worker executes the registered
handlers. They persist proactive state and reflection drafts; they never stage
approvals, execute outbox actions or send anything.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import psycopg

from app.proactive_jobs import build_proactive_registry
from app.learning_jobs import reflection_model_from_env
from app.queue import Job, PgJobQueue
from app.scheduler import (
    CASE_SLA_SWEEP, LEARNING_REFLECT, SENTINEL_RUN,
    ScheduledJobType, Scheduler, default_job_types,
)
from app.worker import Worker
from bench.workspace_bridge import build_workspace_dataset

DEFAULT_GROUP_ID = "syn-group-001"
DEFAULT_SCHOOL_ID = "syn-school-alpha"
DEFAULT_PROFILE = "standard"
DEFAULT_SEED = 20261216
DEFAULT_INTERVAL = 300.0
DEFAULT_JOB_INTERVAL = 300
REFLECTION_SCHEDULE = next(job for job in default_job_types() if job.name == LEARNING_REFLECT)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DurableWorkerRuntime:
    """Background scheduler + worker cycle for the synthetic bench tenant."""

    def __init__(
        self,
        *,
        dsn: str,
        group_id: str = DEFAULT_GROUP_ID,
        school_id: str = DEFAULT_SCHOOL_ID,
        profile: str = DEFAULT_PROFILE,
        seed: int = DEFAULT_SEED,
        interval: float = DEFAULT_INTERVAL,
        sentinel_interval: int = DEFAULT_JOB_INTERVAL,
        sla_interval: int = DEFAULT_JOB_INTERVAL,
        clock: Callable[[], datetime] = _utcnow,
        dataset_builder: Callable[..., Any] = build_workspace_dataset,
        allow_external_ai: bool = False,
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("a PostgreSQL DSN is required for the durable worker")
        if interval <= 0:
            raise ValueError("interval must be positive")
        if sentinel_interval < 1 or sla_interval < 1:
            raise ValueError("job intervals must be positive integers")
        self._dsn = dsn.strip()
        self._group_id = group_id
        self._school_id = school_id
        self._profile = profile
        self._seed = seed
        self._interval = float(interval)
        self._sentinel_interval = int(sentinel_interval)
        self._sla_interval = int(sla_interval)
        self._clock = clock
        self._dataset_builder = dataset_builder
        self._reflection_model = reflection_model_from_env(offline=not allow_external_ai)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._ticks = 0
        self._errors = 0
        self._last_tick: Optional[dict[str, Any]] = None
        self._last_error: Optional[str] = None

    def _job_types(self) -> tuple[ScheduledJobType, ...]:
        return (
            ScheduledJobType(SENTINEL_RUN, self._sentinel_interval),
            ScheduledJobType(CASE_SLA_SWEEP, self._sla_interval),
            REFLECTION_SCHEDULE,
        )

    def tick(self, *, now: Optional[datetime] = None) -> dict[str, Any]:
        """Run one bounded scheduler + worker cycle."""
        ts = now if now is not None else self._clock()
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            queue = PgJobQueue(conn, clock=self._clock)
            scheduler = Scheduler(
                conn,
                group_id=self._group_id,
                school_id=self._school_id,
                queue=queue,
                clock=self._clock,
                job_types=self._job_types(),
            )
            scheduled = scheduler.run_due(ts)

            cache: dict[str, Any] = {}

            def provide(_job: Job) -> Any:
                dataset = cache.get("dataset")
                if dataset is None:
                    dataset = self._dataset_builder(
                        profile=self._profile,
                        seed=self._seed,
                        synced_at=ts,
                    )
                    cache["dataset"] = dataset
                return dataset

            registry = build_proactive_registry(
                dsn=self._dsn,
                dataset_provider=provide,
                clock=self._clock,
                reflection_model=self._reflection_model,
            )
            worker = Worker(
                queue,
                worker_id="bench-durable-worker",
                registry=registry,
                clock=self._clock,
                offline=self._reflection_model is None,
            )
            worked = worker.run(
                tenants=[(self._group_id, self._school_id)],
                max_iterations=1,
            )
        summary = {"scheduled": scheduled, "worker": worked}
        with self._lock:
            self._ticks += 1
            self._last_tick = summary
            self._last_error = None
        return summary

    def summary(self, actor: Any = None) -> dict[str, Any]:
        if actor is not None and (
            getattr(actor, "group_id", None) != self._group_id
            or getattr(actor, "school_id", None) != self._school_id
        ):
            return {
                "running": False,
                "ticks": 0,
                "errors": 0,
                "interval_seconds": self._interval,
                "job_types": [job.name for job in self._job_types()],
                "last_tick": None,
                "last_error": None,
            }
        with self._lock:
            return {
                "running": bool(self._thread is not None and self._thread.is_alive()),
                "ticks": self._ticks,
                "errors": self._errors,
                "interval_seconds": self._interval,
                "job_types": [job.name for job in self._job_types()],
                "last_tick": self._last_tick,
                "last_error": self._last_error,
            }

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # boundary: keep the loop alive, never log secrets
                with self._lock:
                    self._errors += 1
                    self._last_error = type(exc).__name__
            self._stop.wait(self._interval)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="alan-durable-worker", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        self._thread = None


def runtime_from_env() -> DurableWorkerRuntime:
    """Build the bench durable worker from environment configuration."""
    dsn = os.environ.get("MSOE_DATABASE_URL", "").strip()
    return DurableWorkerRuntime(
        dsn=dsn,
        group_id=os.environ.get("MSOE_DURABLE_WORKER_GROUP_ID", DEFAULT_GROUP_ID)
        or DEFAULT_GROUP_ID,
        school_id=os.environ.get("MSOE_DURABLE_WORKER_SCHOOL_ID", DEFAULT_SCHOOL_ID)
        or DEFAULT_SCHOOL_ID,
        profile=os.environ.get("MSOE_BENCH_PROFILE", DEFAULT_PROFILE) or DEFAULT_PROFILE,
        seed=int(os.environ.get("MSOE_BENCH_SEED", str(DEFAULT_SEED)) or DEFAULT_SEED),
        interval=float(
            os.environ.get("MSOE_DURABLE_WORKER_INTERVAL", str(DEFAULT_INTERVAL))
        ),
        sentinel_interval=int(
            os.environ.get(
                "MSOE_DURABLE_WORKER_SENTINEL_INTERVAL", str(DEFAULT_JOB_INTERVAL)
            )
        ),
        sla_interval=int(
            os.environ.get("MSOE_DURABLE_WORKER_SLA_INTERVAL", str(DEFAULT_JOB_INTERVAL))
        ),
        allow_external_ai=True,
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m bench.durable_worker")
    parser.add_argument(
        "--once", action="store_true", help="Run one bounded scheduler + worker cycle."
    )
    args = parser.parse_args(argv)
    runtime = runtime_from_env()
    if args.once:
        summary = runtime.tick()
        print(json.dumps(summary, sort_keys=True, default=str))
        return 0
    runtime.start()
    print(json.dumps({"status": "started", "summary": runtime.summary()}, sort_keys=True))
    try:
        while runtime.summary()["running"]:
            runtime._stop.wait(1.0)
    except KeyboardInterrupt:
        runtime.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
