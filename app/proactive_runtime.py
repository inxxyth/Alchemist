"""Live wiring for the proactive sentinel pipeline.

Builds one pipeline per tenant and workspace dataset from the Gate's shared
audit/approval/outbox services so sentinels, cases, Today and the Gate all act
on the same state. Offline unit tests can still inject their own pipeline.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any, Callable, Mapping, Optional

from alan_platform.tenancy import ActorContext
from domain_engines.proactive.engine import SchoolCalendarConfig
from domain_engines.proactive.extended_sentinels import ProactivePipeline, PipelineRun
from domain_engines.proactive.today import TodayService


def workspace_dataset_for(app: Any, actor: ActorContext) -> Any:
    snapshots = getattr(app.state, "workspace_datasets", {})
    current = snapshots.get((actor.group_id, actor.school_id))
    return current if current is not None else getattr(app.state, "workspace_dataset", None)


def dataset_supports_actor(dataset: Any, actor: ActorContext) -> bool:
    if dataset is None:
        return False
    try:
        return (
            getattr(dataset, "group_id", None) == actor.group_id
            and actor.school_id in dataset.school_ids()
        )
    except Exception:
        return False


def calendar_for(actor: ActorContext) -> SchoolCalendarConfig:
    return SchoolCalendarConfig(
        group_id=actor.group_id,
        school_id=actor.school_id,
        timezone=getattr(actor, "timezone", None) or "Asia/Dubai",
        academic_year="",
        school_days=(0, 1, 2, 3, 4),
        holidays=frozenset(),
        short_days=frozenset(),
        windows=(),
    )


class ProactiveRuntime:
    """Tenant pipelines and per-request Today projections."""

    def __init__(
        self,
        *,
        audit: Any,
        approvals: Any,
        dispatcher: Any,
        clock: Callable[[], datetime],
        store: Any = None,
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._dispatcher = dispatcher
        self._clock = clock
        self._store = store
        self._engines: dict[tuple[str, str, int], ProactivePipeline] = {}
        self._hydrated: set[tuple[str, str, int]] = set()
        self._calendars: dict[tuple[str, str, str], SchoolCalendarConfig] = {}
        self._last_runs: dict[tuple[str, str, int], PipelineRun] = {}

    @staticmethod
    def key(dataset: Any, actor: ActorContext) -> tuple[str, str, int]:
        return (actor.group_id, actor.school_id, id(dataset))

    def calendar_for(self, actor: ActorContext) -> SchoolCalendarConfig:
        key = (actor.group_id, actor.school_id, actor.timezone)
        calendar = self._calendars.get(key)
        if calendar is None:
            calendar = calendar_for(actor)
            self._calendars[key] = calendar
        return calendar

    def pipeline_for(self, dataset: Any, actor: ActorContext) -> ProactivePipeline:
        key = self.key(dataset, actor)
        engine = self._engines.get(key)
        if engine is None:
            engine = ProactivePipeline(
                dataset=dataset,
                calendar=self.calendar_for(actor),
                audit=self._audit,
                clock=self._clock,
                approvals=self._approvals,
                dispatcher=self._dispatcher,
                tenant_scoped_signals=self._store is not None,
            )
            if self._store is not None and key not in self._hydrated:
                state = self._store.load_state(actor)
                engine.restore_signals(state.signals)
                engine.restore_cases(state.cases)
                self._hydrated.add(key)
            self._engines[key] = engine
        return engine

    def _run_timestamp(self, run: Any) -> datetime:
        generated = getattr(run, "generated_at", None)
        if isinstance(generated, str) and generated:
            return datetime.fromisoformat(generated)
        return self._clock()

    def remember(self, dataset: Any, actor: ActorContext, run: PipelineRun) -> None:
        # Preserve a non-empty proactive brief when a later duplicate run emits
        # nothing (sentinels dedupe already-seen source objects).
        if run.signals or run.cases or run.tasks:
            if self._store is not None:
                self._store.persist_run(actor, run, now=self._run_timestamp(run))
            else:
                self._last_runs[self.key(dataset, actor)] = run

    def _cached_keys(self, actor: ActorContext) -> tuple[tuple[str, str, int], ...]:
        return tuple(
            key
            for key in self._last_runs
            if key[0] == actor.group_id and key[1] == actor.school_id
        )

    def _replace_cached_case(self, actor: ActorContext, record: Any) -> None:
        for key in self._cached_keys(actor):
            cached = self._last_runs.get(key)
            if cached is None:
                continue
            cases = tuple(getattr(cached, "cases", ()) or ())
            if not any(
                getattr(case, "case_id", None) == record.case_id for case in cases
            ):
                continue
            updated = tuple(
                record if getattr(case, "case_id", None) == record.case_id else case
                for case in cases
            )
            self._last_runs[key] = replace(cached, cases=updated)

    def save_case(self, actor: ActorContext, record: Any) -> Any:
        if self._store is None:
            self._replace_cached_case(actor, record)
            return record
        return self._store.persist_case(actor, record)

    def run(
        self,
        dataset: Any,
        actor: ActorContext,
        *,
        now: Optional[datetime] = None,
    ) -> PipelineRun:
        engine = self.pipeline_for(dataset, actor)
        run = engine.run(actor, now=now)
        self.remember(dataset, actor, run)
        return run

    def latest(self, dataset: Any, actor: ActorContext, *, now: Optional[datetime] = None) -> Any:
        ts = now if now is not None else self._clock()
        if self._store is not None:
            # The worker can publish changes independently of this API process.
            return self._store.load_latest(
                actor,
                calendar=self.calendar_for(actor),
                approvals=self._approvals,
                now=ts,
            )
        run = self._last_runs.get(self.key(dataset, actor))
        if run is None:
            return None
        view = TodayService(
            signals=run.today_signals,
            tasks=run.tasks,
            approvals=self._approvals,
            clock=self._clock,
            rhythm=self.calendar_for(actor).to_school_rhythm(),
        ).build(actor, now=ts)
        return replace(run, actor_id=actor.actor_id, today=view)

    def brief(
        self,
        dataset: Any,
        actor: ActorContext,
        *,
        now: Optional[datetime] = None,
    ) -> Optional[PipelineRun]:
        existing = self.latest(dataset, actor, now=now)
        if existing is not None:
            return existing
        run = self.run(dataset, actor, now=now)
        return self.latest(dataset, actor, now=now) or run


def get_runtime_for_app(
    app: Any,
    *,
    audit: Any,
    approvals: Any,
    dispatcher: Any,
    clock: Callable[[], datetime],
    store: Any = None,
) -> ProactiveRuntime:
    runtime = getattr(app.state, "proactive_runtime", None)
    if not isinstance(runtime, ProactiveRuntime):
        runtime = ProactiveRuntime(
            audit=audit,
            approvals=approvals,
            dispatcher=dispatcher,
            clock=clock,
            store=store,
        )
        app.state.proactive_runtime = runtime
    return runtime
