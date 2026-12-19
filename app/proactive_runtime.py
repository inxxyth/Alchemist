"""Live wiring for the proactive sentinel pipeline.

Builds one pipeline per tenant and workspace dataset from the Gate's shared
audit/approval/outbox services so sentinels, cases, Today and the Gate all act
on the same state. Offline unit tests can still inject their own pipeline.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Mapping, Optional

from alan_platform.tenancy import ActorContext
from domain_engines.proactive.engine import SchoolCalendarConfig
from domain_engines.proactive.extended_sentinels import ProactivePipeline, PipelineRun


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
    """Per-app registry of tenant pipelines and last proactive brief."""

    def __init__(
        self,
        *,
        audit: Any,
        approvals: Any,
        dispatcher: Any,
        clock: Callable[[], datetime],
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._dispatcher = dispatcher
        self._clock = clock
        self._engines: dict[tuple[str, str, int], ProactivePipeline] = {}
        self._calendars: dict[tuple[str, str], SchoolCalendarConfig] = {}
        self._last_runs: dict[tuple[str, str, int], PipelineRun] = {}

    @staticmethod
    def key(dataset: Any, actor: ActorContext) -> tuple[str, str, int]:
        return (actor.group_id, actor.school_id, id(dataset))

    def calendar_for(self, actor: ActorContext) -> SchoolCalendarConfig:
        key = (actor.group_id, actor.school_id)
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
            )
            self._engines[key] = engine
        return engine

    def remember(self, dataset: Any, actor: ActorContext, run: PipelineRun) -> None:
        # Preserve a non-empty proactive brief when a later duplicate run emits
        # nothing (sentinels dedupe already-seen source objects).
        if run.signals or run.cases or run.tasks:
            self._last_runs[self.key(dataset, actor)] = run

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

    def latest(self, dataset: Any, actor: ActorContext) -> Optional[PipelineRun]:
        return self._last_runs.get(self.key(dataset, actor))

    def brief(
        self,
        dataset: Any,
        actor: ActorContext,
        *,
        now: Optional[datetime] = None,
    ) -> Optional[PipelineRun]:
        existing = self.latest(dataset, actor)
        if existing is not None:
            return existing
        run = self.run(dataset, actor, now=now)
        return self.latest(dataset, actor) or run


def get_runtime_for_app(
    app: Any,
    *,
    audit: Any,
    approvals: Any,
    dispatcher: Any,
    clock: Callable[[], datetime],
) -> ProactiveRuntime:
    runtime = getattr(app.state, "proactive_runtime", None)
    if not isinstance(runtime, ProactiveRuntime):
        runtime = ProactiveRuntime(
            audit=audit,
            approvals=approvals,
            dispatcher=dispatcher,
            clock=clock,
        )
        app.state.proactive_runtime = runtime
    return runtime
