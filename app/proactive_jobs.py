"""Durable background job handlers for the proactive sentinel pipeline.

These handlers are internal background work only: they read the tenant dataset,
run sentinels, persist signals/cases/tasks/Today, escalate overdue cases, and
propose draft skills from repeated verified workflows.
They never stage an approval, execute an outbox action or send a message; any
external effect still goes through the human Gate.

The worker CLI registers ``case.sla_sweep`` and ``learning.reflect`` using the
database. ``sentinel.run`` is registered only when the host supplies a dataset
provider, because a production worker must not invent a school dataset.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional

from agent_core.model_gateway import ModelGateway
from alan_platform.tenancy import ActorContext
from app.durable_gate import PgAuditLog
from app.durable_proactive import PgProactiveStore
from app.learning_jobs import make_learning_reflection_handler
from app.queue import Job, tenant_runtime_actor
from app.scheduler import LEARNING_REFLECT
from domain_engines.proactive.engine import (
    CaseLoopService,
    SchoolCalendarConfig,
)
from domain_engines.proactive.extended_sentinels import ProactivePipeline

DatasetProvider = Callable[[Job], Any]
Clock = Callable[[], datetime]


class ProactiveJobError(RuntimeError):
    """Safe proactive job error that never includes a DSN or student data."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _job_actor(job: Job) -> ActorContext:
    return tenant_runtime_actor(
        job.group_id,
        job.school_id,
        actor_id="system:proactive-worker",
    )


def _job_calendar(job: Job) -> SchoolCalendarConfig:
    raw = job.payload.get("timezone") if isinstance(job.payload, dict) else None
    timezone_name = raw.strip() if isinstance(raw, str) and raw.strip() else "Asia/Dubai"
    return SchoolCalendarConfig(
        group_id=job.group_id,
        school_id=job.school_id,
        timezone=timezone_name,
        academic_year="",
        school_days=(0, 1, 2, 3, 4),
        holidays=frozenset(),
        short_days=frozenset(),
        windows=(),
    )


def make_sentinel_run_handler(
    *,
    dsn: str,
    dataset_provider: DatasetProvider,
    clock: Clock = _utcnow,
) -> Callable[[Job, datetime], dict[str, Any]]:
    """Run sentinels for the job tenant and persist all proactive artifacts."""

    if not callable(dataset_provider):
        raise ProactiveJobError("sentinel.run needs a dataset provider.")

    def handle(job: Job, now: datetime) -> dict[str, Any]:
        dataset = dataset_provider(job)
        if dataset is None:
            raise ProactiveJobError(
                "No tenant dataset is available for this sentinel run."
            )
        actor = _job_actor(job)
        calendar = _job_calendar(job)
        audit = PgAuditLog(dsn, clock=clock)
        store = PgProactiveStore(dsn, clock=clock)
        pipeline = ProactivePipeline(
            dataset=dataset,
            calendar=calendar,
            audit=audit,
            clock=clock,
            tenant_scoped_signals=True,
        )
        state = store.load_state(actor)
        pipeline.restore_signals(state.signals)
        pipeline.restore_cases(state.cases)
        run = pipeline.run(actor, now=now)
        if run.signals or run.cases or run.tasks:
            store.persist_run(actor, run, now=now)
        return {
            "job_type": job.job_type,
            "signals": len(run.signals),
            "cases": len(run.cases),
            "tasks": len(run.tasks),
            "duplicates": run.duplicates,
            "suppressed": run.suppressed,
            "today_cards": len(run.today.cards),
        }

    return handle


def make_case_sla_sweep_handler(
    *,
    dsn: str,
    clock: Clock = _utcnow,
) -> Callable[[Job, datetime], dict[str, Any]]:
    """Escalate overdue proactive cases and persist the new case state."""

    def handle(job: Job, now: datetime) -> dict[str, Any]:
        actor = _job_actor(job)
        audit = PgAuditLog(dsn, clock=clock)
        store = PgProactiveStore(dsn, clock=clock)
        loop = CaseLoopService(audit=audit, clock=clock)
        loop.restore(store.list_cases(actor))
        escalated = loop.sweep_sla(now=now)
        for record in escalated:
            store.persist_case(actor, record)
        return {
            "job_type": job.job_type,
            "escalated": len(escalated),
            "case_ids": [record.case_id for record in escalated],
        }

    return handle


def build_proactive_registry(
    *,
    dsn: str,
    dataset_provider: Optional[DatasetProvider] = None,
    clock: Clock = _utcnow,
    reflection_model: ModelGateway | None = None,
) -> dict[str, Callable[[Job, datetime], Any]]:
    """Handlers a host can register on a durable worker for this deployment.

    ``sentinel.run`` is included only when the host can supply the tenant
    dataset; the SLA and reflection jobs work from PostgreSQL alone.
    """
    handlers: dict[str, Callable[[Job, datetime], Any]] = {
        "case.sla_sweep": make_case_sla_sweep_handler(dsn=dsn, clock=clock),
        LEARNING_REFLECT: make_learning_reflection_handler(dsn=dsn, clock=clock, model=reflection_model),
    }
    if dataset_provider is not None:
        handlers["sentinel.run"] = make_sentinel_run_handler(
            dsn=dsn, dataset_provider=dataset_provider, clock=clock
        )
    return handlers
