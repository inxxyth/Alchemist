"""PostgreSQL persistence adapter for the live proactive runtime.

Persists sentinel signals, Today briefs, tasks and cases through the
tenant-scoped ``ProactiveRepository`` so proactive state survives process
restarts and duplicate worker runs continue to dedupe. No outbound action is
ever sent from here; cases and approvals remain owned by the Gate.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

import psycopg

from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from app.repositories import (
    EnterpriseRepositories,
    RepositoryError,
    StoredProactiveSignal,
)
from domain_engines.proactive.engine import (
    CaseRecord,
    PriorityEngine,
    SentinelSignal,
    SchoolCalendarConfig,
)
from domain_engines.proactive.today import Signal, Task, TodayService, TodayView


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ProactiveDurableState:
    signals: tuple[tuple[str, SentinelSignal], ...]
    cases: tuple[CaseRecord, ...]


@dataclass(frozen=True)
class StoredRunSnapshot:
    """Read model rebuilt from persisted proactive artifacts for routes."""

    group_id: str
    school_id: str
    actor_id: str
    generated_at: str
    signals: tuple[SentinelSignal, ...]
    cases: tuple[CaseRecord, ...]
    tasks: tuple[Task, ...]
    today: TodayView
    has_brief: bool
    triggers: tuple[Any, ...] = ()
    ranked: tuple[Any, ...] = ()
    deliveries: tuple[Any, ...] = ()
    handoffs: tuple[Any, ...] = ()
    backlog: tuple[Any, ...] = ()
    duplicates: int = 0
    suppressed: int = 0


def _sentinel_from_record(record: StoredProactiveSignal) -> SentinelSignal:
    signal = record.signal
    raw = record.payload.get("sentinel") if isinstance(record.payload, Mapping) else None
    if isinstance(raw, Mapping):
        return SentinelSignal(
            signal_id=str(raw.get("signal_id") or signal.signal_id),
            sentinel_id=str(raw.get("sentinel_id") or record.sentinel_id or signal.source_type),
            group_id=str(raw.get("group_id") or signal.group_id),
            school_id=str(raw.get("school_id") or signal.school_id),
            role_ids=tuple(str(role) for role in (raw.get("role_ids") or signal.role_ids)),
            section_id=raw.get("section_id", signal.section_id),
            family_id=raw.get("family_id"),
            title=str(raw.get("title") or signal.title),
            summary=str(raw.get("summary") or signal.summary),
            why_seeing_this=str(raw.get("why_seeing_this") or signal.why_seeing_this),
            source_type=str(raw.get("source_type") or signal.source_type),
            source_id=str(raw.get("source_id") or signal.source_id),
            impact=float(raw.get("impact", 0.5)),
            urgency=float(raw.get("urgency", 0.5)),
            role_relevance=float(raw.get("role_relevance", 0.5)),
            confidence=float(raw.get("confidence", 0.5)),
            actionability=float(raw.get("actionability", 0.5)),
            effort=float(raw.get("effort", 0.5)),
            noise_risk=float(raw.get("noise_risk", 0.5)),
            urgent=bool(raw.get("urgent", False)),
            evidence_refs=tuple(str(item) for item in (raw.get("evidence_refs") or ())),
            labels=tuple(str(item) for item in (raw.get("labels") or ())),
            created_at=str(raw.get("created_at") or signal.created_at),
        )
    return SentinelSignal(
        signal_id=signal.signal_id,
        sentinel_id=record.sentinel_id or signal.source_type,
        group_id=signal.group_id,
        school_id=signal.school_id,
        role_ids=tuple(signal.role_ids),
        section_id=signal.section_id,
        title=signal.title,
        summary=signal.summary,
        why_seeing_this=signal.why_seeing_this,
        source_type=signal.source_type,
        source_id=signal.source_id,
        impact=0.5,
        urgency=0.5,
        role_relevance=0.5,
        confidence=0.5,
        actionability=0.5,
        effort=0.5,
        noise_risk=0.5,
        created_at=signal.created_at,
    )


def _dedupe_key_for(record: StoredProactiveSignal, signal: SentinelSignal) -> str:
    if record.dedupe_key and record.dedupe_key.strip():
        return record.dedupe_key.strip()
    return f"{signal.sentinel_id}:{signal.source_type}:{signal.source_id}"


class PgProactiveStore:
    """Durable proactive signal/task/brief/case persistence over PostgreSQL."""

    def __init__(
        self,
        dsn: str,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise RepositoryError(
                "A PostgreSQL DSN is required for durable proactive state.",
                code="TENANT_REQUIRED",
            )
        self._dsn = dsn
        self._clock = clock

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise RepositoryError(
                "Proactive persistence timestamps must be timezone-aware.",
                code="INVALID_INPUT",
            )
        return ts

    @contextmanager
    def _repos(self, actor: ActorContext) -> Iterator[EnterpriseRepositories]:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                    yield EnterpriseRepositories(
                        conn,
                        group_id=actor.group_id,
                        school_id=actor.school_id,
                        cursor=cur,
                    )
        except (RepositoryError, TenantViolation):
            raise
        except psycopg.Error as exc:
            raise RepositoryError(
                "The proactive workspace could not reach its saved state."
            ) from exc

    def persist_run(self, actor: ActorContext, run: Any, *, now: Optional[datetime] = None) -> None:
        ts = self._now(now)
        ranked_by_id = {
            ranked.signal.signal_id: ranked
            for ranked in (getattr(run, "ranked", ()) or ())
        }
        deliveries = tuple(getattr(run, "deliveries", ()) or ())
        throttled = {
            delivery.signal_id
            for delivery in deliveries
            if getattr(delivery, "disposition", "") == "throttled_sentinel"
        }
        today_ids = {
            signal_id for signal_id in ranked_by_id if signal_id not in throttled
        }
        priority = PriorityEngine()
        with self._repos(actor) as repos:
            for raw in getattr(run, "signals", ()) or ():
                if not isinstance(raw, SentinelSignal):
                    raise RepositoryError(
                        "Only sentinel signals can be persisted for proactive runs.",
                        code="INVALID_INPUT",
                    )
                ranked = ranked_by_id.get(raw.signal_id)
                if ranked is not None:
                    bucket = ranked.bucket
                    score = float(ranked.score)
                else:
                    fallback = priority.rank(raw)
                    bucket = fallback.bucket
                    score = float(fallback.score)
                today_signal = Signal(
                    signal_id=raw.signal_id,
                    group_id=raw.group_id,
                    school_id=raw.school_id,
                    role_ids=tuple(raw.role_ids),
                    section_id=raw.section_id,
                    bucket=bucket,
                    title=raw.title,
                    summary=raw.summary,
                    why_seeing_this=raw.why_seeing_this,
                    source_type=raw.source_type,
                    source_id=raw.source_id,
                    priority_score=score,
                    created_at=raw.created_at or ts.isoformat(),
                )
                repos.proactive.save_signal(
                    today_signal,
                    sentinel_id=raw.sentinel_id,
                    family_id=raw.family_id,
                    dedupe_key=f"{raw.sentinel_id}:{raw.source_type}:{raw.source_id}",
                    urgent=raw.urgent,
                    evidence_refs=raw.evidence_refs,
                    labels=raw.labels,
                    impact=raw.impact,
                    urgency=raw.urgency,
                    role_relevance=raw.role_relevance,
                    confidence=raw.confidence,
                    actionability=raw.actionability,
                    effort=raw.effort,
                    noise_risk=raw.noise_risk,
                    payload={
                        "sentinel": raw.to_dict(),
                        "today": raw.signal_id in today_ids,
                        "ranked": ranked is not None,
                    },
                    now=ts,
                )
            for case in getattr(run, "cases", ()) or ():
                repos.proactive.save_case(case, now=ts)
            for task in getattr(run, "tasks", ()) or ():
                repos.proactive.save_task(task, now=ts)
            today_view = getattr(run, "today", None)
            if isinstance(today_view, TodayView):
                brief_date = (
                    today_view.local_date
                    or (today_view.generated_at[:10] if today_view.generated_at else None)
                    or ts.date().isoformat()
                )
                repos.proactive.save_brief(today_view, brief_date=brief_date, now=ts)

    def load_state(self, actor: ActorContext) -> ProactiveDurableState:
        with self._repos(actor) as repos:
            records = repos.proactive.list_signal_records(status=None)
            cases = repos.proactive.list_cases()
        entries: list[tuple[str, SentinelSignal]] = []
        for record in records:
            signal = _sentinel_from_record(record)
            entries.append((_dedupe_key_for(record, signal), signal))
        return ProactiveDurableState(signals=tuple(entries), cases=tuple(cases))

    def persist_case(self, actor: ActorContext, record: CaseRecord) -> CaseRecord:
        with self._repos(actor) as repos:
            return repos.proactive.save_case(record, now=self._now())

    def list_cases(self, actor: ActorContext) -> tuple[CaseRecord, ...]:
        with self._repos(actor) as repos:
            return repos.proactive.list_cases()

    def load_latest(
        self,
        actor: ActorContext,
        *,
        calendar: SchoolCalendarConfig,
        approvals: Any = None,
        now: Optional[datetime] = None,
    ) -> Optional[StoredRunSnapshot]:
        ts = self._now(now)
        with self._repos(actor) as repos:
            records = repos.proactive.list_signal_records(status="open")
            cases = repos.proactive.list_cases()
            tasks = repos.proactive.list_tasks()
            brief = repos.proactive.get_latest_brief(actor.actor_id)
        if not records and not cases and not tasks and brief is None:
            return None
        sentinel_signals: list[SentinelSignal] = []
        today_signals: list[Signal] = []
        for record in records:
            sentinel = _sentinel_from_record(record)
            sentinel_signals.append(sentinel)
            is_today = True
            if isinstance(record.payload, Mapping) and "today" in record.payload:
                is_today = bool(record.payload.get("today"))
            if is_today:
                today_signals.append(record.signal)
        view = TodayService(
            signals=tuple(today_signals),
            approvals=approvals,
            tasks=tasks,
            clock=lambda: ts,
            rhythm=calendar.to_school_rhythm(),
        ).build(actor, now=ts)
        generated_at = ts.isoformat()
        if brief is not None and brief.payload.get("generated_at"):
            generated_at = str(brief.payload["generated_at"])
        elif records:
            generated_at = max(record.signal.created_at for record in records) or generated_at
        return StoredRunSnapshot(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            generated_at=generated_at,
            signals=tuple(sentinel_signals),
            cases=tuple(cases),
            tasks=tuple(tasks),
            today=view,
            has_brief=brief is not None,
        )
