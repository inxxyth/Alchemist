"""Proactive brief worker v1 (Day 4, PLAN §5.4).

One in-process scheduler thread inside the API.  It is not a container, not a
queue and not a second service: the loop wakes on a fixed tick, asks
``agent_schedules`` which schools have a due ``morning_brief`` row and runs the
brief for each one within a wall-clock budget.

The worker is deliberately boring:

* **Idempotent** — the run id is derived from ``school_id + workflow + Dubai
  date``.  A second attempt in the same school-day finds a terminal run and
  returns the persisted brief instead of creating another one.
* **Bounded** — one thread, a per-tick budget and a database
  ``statement_timeout`` on the count queries.  A slow source cannot wedge the
  API; a failed school is deferred instead of being retried every tick.
* **Read-only** — it imports no approval store, no outbox and no transport, and
  it stages nothing.  A brief is a read; staging needs a human click on a later
  day.  The module-level import list is asserted by the Day 4 test.
* **Offline** — every number comes from a local table; no network and no model
  call, so ``MSOE_LLM_EXTERNAL=off`` produces the same brief.

One implementation, two callers: :func:`run_morning_brief` is invoked by the
scheduler thread and by ``POST /api/v1/chat/briefs/run``.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import date
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import audit_log
from agent import trace

from . import brief, chat_service, evidence
from .constants import EVENT_CHAT
from db_config import system_connect
from tenant_context import school_scoped, tenant_scope

PG_CONNECT_TIMEOUT = 5
#: How often the loop looks for a due schedule.
TICK_S = 20.0
#: A tick stops handing work to schools once it has spent this long.
TICK_BUDGET_S = 15.0
#: A school that raised is tried again after this, not on the next tick.
FAILURE_DEFER_MINUTES = 15
#: The run row is created before the counts, so it needs its own ceiling.
RUN_DEADLINE_S = 30.0
SCHEDULE_NAME = "Morning brief"
SCHEDULER_ACTOR = "alan.scheduler"
SYSTEM_ACTOR = "alan.system"
TERMINAL = chat_service.TERMINAL_RUN_STATUSES

_RUN_LOCK = threading.Lock()
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER: Optional["_Scheduler"] = None


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------

def _next_run_at(school_id: str):
    """The next 06:30 GST, with a one-day catch-up.

    When today's brief has not been produced and 06:30 has already passed, the
    returned instant is in the past on purpose: the schedule is due now, so a
    first boot at 08:00 produces today's brief instead of waiting a day.  Once
    today's brief exists the next instant is strictly in the future.
    """
    row = chat_service._one(
        """
        WITH t AS (
            SELECT NOW() AT TIME ZONE 'Asia/Dubai' AS local_now
        ), done AS (
            SELECT EXISTS (
                SELECT 1 FROM agent_runs
                 WHERE school_id = %s AND intent = %s
                   AND status IN ('SUCCEEDED','REFUSED')
                   AND (started_at AT TIME ZONE 'Asia/Dubai')::date
                       = (SELECT local_now::date FROM t)
            ) AS today_done
        )
        SELECT CASE
            WHEN (SELECT today_done FROM done)
             AND (SELECT local_now FROM t)
                 >= (SELECT local_now::date + TIME '06:30' FROM t)
            THEN (((SELECT local_now::date + 1 FROM t) + TIME '06:30')
                  AT TIME ZONE 'Asia/Dubai')
            ELSE (((SELECT local_now::date FROM t) + TIME '06:30')
                  AT TIME ZONE 'Asia/Dubai')
        END AS next_run
        """,
        (school_id, brief.WORKFLOW),
    )
    return (row or {}).get("next_run")


@school_scoped
def ensure_schedule(school_id: str, actor: str = SCHEDULER_ACTOR) -> dict[str, Any]:
    """Seed the morning-brief schedule once per school.  Idempotent."""
    next_run = _next_run_at(school_id)
    row = chat_service._execute(
        """
        INSERT INTO agent_schedules
            (school_id, name, workflow, cron, timezone, enabled,
             next_run_at, created_by)
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
        ON CONFLICT (school_id, workflow) DO NOTHING
        RETURNING *
        """,
        (school_id, SCHEDULE_NAME, brief.WORKFLOW, brief.CRON,
         brief.TIMEZONE, next_run, actor),
    )
    if row:
        return row
    return chat_service._one(
        "SELECT * FROM agent_schedules WHERE school_id = %s AND workflow = %s",
        (school_id, brief.WORKFLOW),
    ) or {}


def _touch_schedule(school_id: str) -> None:
    chat_service._execute(
        """
        UPDATE agent_schedules
           SET last_run_at = NOW(), next_run_at = %s
         WHERE school_id = %s AND workflow = %s
        """,
        (_next_run_at(school_id), school_id, brief.WORKFLOW),
    )


def _defer_schedule(school_id: str) -> None:
    """Push a failed school out of the way instead of hammering it."""
    chat_service._execute(
        """
        UPDATE agent_schedules
           SET next_run_at = NOW() + (%s || ' minutes')::interval
         WHERE school_id = %s AND workflow = %s
        """,
        (str(FAILURE_DEFER_MINUTES), school_id, brief.WORKFLOW),
    )


def due_schools(limit: int = 20) -> list[str]:
    """Due school ids across tenants (system/discovery only).

    Runs on the trusted system connection and returns ids only; tick()
    below runs each school's brief under ``tenant_scope(school_id)``.
    """
    conn = system_connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT school_id FROM agent_schedules
                 WHERE workflow = %s AND enabled
                   AND (next_run_at IS NULL OR next_run_at <= NOW())
                 ORDER BY next_run_at NULLS FIRST, schedule_id ASC
                 LIMIT %s
                """,
                (brief.WORKFLOW, max(1, int(limit))),
            )
            rows = [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()
    return [str(row["school_id"]) for row in rows]


# ---------------------------------------------------------------------------
# The brief run
# ---------------------------------------------------------------------------

def _run_id(school_id: str, day: str) -> str:
    """One run per school-day: the id *is* the idempotency key."""
    digest = hashlib.sha256(
        f"{school_id}:{brief.WORKFLOW}:{day}".encode("utf-8")
    ).hexdigest()[:21]
    return f"brf{digest}"


def _brief_thread_id(school_id: str) -> str:
    """The per-school brief record.  Not a person's thread: created_by is system."""
    digest = hashlib.sha256(
        f"alan-brief-thread:{school_id}".encode("utf-8")
    ).hexdigest()[:21]
    return f"brt{digest}"


def _ensure_brief_thread(school_id: str) -> str:
    thread_id = _brief_thread_id(school_id)
    chat_service._execute(
        """
        INSERT INTO chat_threads (thread_id, school_id, created_by, title)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (thread_id) DO NOTHING
        """,
        (thread_id, school_id, SYSTEM_ACTOR, "Morning briefs"),
    )
    return thread_id


def _existing_run(run_id: str, school_id: str) -> Optional[dict[str, Any]]:
    return chat_service._one(
        "SELECT run_id, status, outcome FROM agent_runs "
        "WHERE run_id = %s AND school_id = %s",
        (run_id, school_id),
    )


def _persist_message(school_id: str, thread_id: str, run_id: str,
                     payload: dict[str, Any]) -> str:
    """One assistant message per brief run; a forced refresh updates it.

    The numbers on the Overview card and in the transcript come from this one
    payload, so the two surfaces cannot disagree.
    """
    existing = chat_service._one(
        "SELECT message_id FROM chat_messages "
        "WHERE school_id = %s AND run_id = %s AND role = 'assistant' LIMIT 1",
        (school_id, run_id),
    )
    if existing:
        chat_service._execute(
            """
            UPDATE chat_messages
               SET content = %s, evidence = %s::jsonb, blocks = %s::jsonb
             WHERE message_id = %s AND school_id = %s
            """,
            (
                evidence.clean_text(payload["answer"], 8000),
                psycopg2.extras.Json(payload["evidence"]),
                psycopg2.extras.Json(payload["blocks"]),
                existing["message_id"], school_id,
            ),
        )
        return str(existing["message_id"])

    message = chat_service.append_message(
        thread_id, school_id, "assistant", payload["answer"],
        run_id=run_id, pills=payload["evidence"], answer_parts=payload["blocks"],
    )
    return str(message.get("message_id") or "")


def _brief_of(run: Optional[dict[str, Any]],
              school_id: str) -> dict[str, Any]:
    outcome = (run or {}).get("outcome") or {}
    stored = outcome.get("brief") if isinstance(outcome, dict) else None
    if isinstance(stored, dict) and stored.get("workflow") == brief.WORKFLOW:
        return stored
    return brief.not_yet(school_id)


@school_scoped
def run_morning_brief(school_id: str, actor: str = SCHEDULER_ACTOR,
                      *, force: bool = False) -> dict[str, Any]:
    """Produce (or return) the brief for the current Dubai school-day.

    ``force`` refreshes today's brief in place for a human who asked for a
    fresh one.  It still writes exactly one run row and one message: the
    one-brief-per-school-day guarantee is structural, not conventional.
    """
    day: date = brief.dubai_date()
    day_iso = day.isoformat()
    run_id = _run_id(school_id, day_iso)

    with _RUN_LOCK:
        ensure_schedule(school_id, actor)
        existing = _existing_run(run_id, school_id)
        if existing and str(existing.get("status")) in TERMINAL and not force:
            return {
                "created": False,
                "idempotent": True,
                "run_id": run_id,
                "brief_date": day_iso,
                "brief": _brief_of(existing, school_id),
            }

        payload = brief.collect(school_id, day)
        thread_id = _ensure_brief_thread(school_id)

        trace.start_run(
            run_id, school_id, actor, "service",
            f"Morning brief for {day_iso}.",
            trace.goal_digest("", f"{brief.WORKFLOW}:{day_iso}"),
            brief.WORKFLOW,
            max_steps=len(brief.SOURCES),
            max_llm_calls=0,
            deadline_s=RUN_DEADLINE_S,
            thread_id=thread_id,
        )

        source_by_key = {source.key: source for source in brief.SOURCES}
        for step_no, item in enumerate(payload["sources"], start=1):
            key = str(item["key"])
            source = source_by_key[key]
            count = item.get("row_count")
            observation = {
                "key": key,
                "source": source.table,
                "status": item.get("status"),
                "count": count,
                "brief_date": day_iso,
                "summary": (f"{source.label}: {count}"
                            if count is not None else
                            f"{source.label}: source not readable"),
            }
            pill = next(
                (p for p in payload["evidence"] if p.get("line") == key), None)
            trace.record_step(
                run_id, school_id, step_no, "ACT", "brief.count",
                {"key": key, "source": source.table},
                str(item.get("query_hash") or ""),
                "EXECUTED" if item.get("status") == "OK" else "ERROR",
                observation=observation,
                evidence=[pill] if pill else [],
                error_code=None if item.get("status") == "OK" else "SOURCE_UNAVAILABLE",
                error_detail=(None if item.get("status") == "OK"
                              else f"{source.table}: {item.get('reason')}"),
            )

        if payload["status"] == "REFUSED":
            trace.refuse(run_id, "NO_EVIDENCE", payload["detail"])
        else:
            trace.succeed(run_id, payload["answer"], intent=brief.WORKFLOW)
        trace.attach_outcome(run_id, {"brief": payload})

        message_id = _persist_message(school_id, thread_id, run_id, payload)
        _touch_schedule(school_id)

        run = trace.get_run(run_id) or {}
        audit_log.record(
            EVENT_CHAT,
            action="brief.morning.run",
            outcome=str(run.get("status") or payload["status"]),
            actor=actor,
            school_id=school_id,
            detail={
                "workflow": brief.WORKFLOW,
                "run_id": run_id,
                "message_id": message_id,
                "brief_date": day_iso,
                "lines": len(payload["lines"]),
                "sources": len(payload["sources"]),
                "unavailable": [item["source"] for item in payload["unavailable"]],
                "forced": bool(force),
            },
        )
        return {
            "created": True,
            "idempotent": False,
            "run_id": run_id,
            "run_status": run.get("status"),
            "message_id": message_id,
            "brief_date": day_iso,
            "brief": payload,
        }


@school_scoped
def latest_brief(school_id: str) -> dict[str, Any]:
    """The newest persisted brief for one school, or an honest empty state."""
    run = chat_service._one(
        """
        SELECT run_id, status, outcome, started_at, ended_at
          FROM agent_runs
         WHERE school_id = %s AND intent = %s
         ORDER BY COALESCE(ended_at, started_at) DESC
         LIMIT 1
        """,
        (school_id, brief.WORKFLOW),
    )
    if run is None:
        return brief.not_yet(school_id)
    payload = _brief_of(run, school_id)
    payload.setdefault("run_id", run.get("run_id"))
    payload.setdefault("run_status", run.get("status"))
    return payload


# ---------------------------------------------------------------------------
# The scheduler thread
# ---------------------------------------------------------------------------

def worker_enabled() -> bool:
    raw = os.environ.get("MSOE_ALAN_WORKER", "on").strip().lower()
    return raw not in {"off", "0", "false", "no"}


def tick(budget_s: float = TICK_BUDGET_S) -> dict[str, Any]:
    """One bounded pass over the due schedules."""
    started = time.monotonic()
    # Cross-school discovery scan on the system connection (ids only);
    # each school's work below is tenant_scope-wrapped.
    schools = due_schools()
    ran: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    for school_id in schools:
        if time.monotonic() - started > budget_s:
            deferred.append({"school_id": school_id, "reason": "TICK_BUDGET"})
            continue
        try:
            # Per-school unit of work under that tenant's scope, defer included.
            with tenant_scope(school_id):
                outcome = run_morning_brief(school_id, actor=SCHEDULER_ACTOR)
            ran.append({
                "school_id": school_id,
                "run_id": outcome.get("run_id"),
                "idempotent": outcome.get("idempotent"),
                "status": (outcome.get("brief") or {}).get("status"),
            })
        except Exception as exc:
            with tenant_scope(school_id):
                _defer_schedule(school_id)
            ran.append({"school_id": school_id,
                        "error": type(exc).__name__})
    return {"checked": len(schools), "ran": ran, "deferred": deferred,
            "elapsed_s": round(time.monotonic() - started, 3)}


class _Scheduler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="alan-brief-scheduler", daemon=True)
        self._stop = threading.Event()

    def run(self) -> None:  # pragma: no cover - exercised through tick()
        # One immediate pass gives a school that boots after 06:30 its brief
        # without waiting for the first tick.
        self._safe_tick()
        while not self._stop.wait(TICK_S):
            self._safe_tick()

    def _safe_tick(self) -> None:
        try:
            tick()
        except Exception as exc:  # a scheduler must never kill the API
            print(f"[alan.worker] tick failed: {type(exc).__name__}", flush=True)

    def stop(self) -> None:
        self._stop.set()


def start_scheduler() -> bool:
    """Start the in-process loop.  Safe to call on every boot and twice."""
    global _SCHEDULER
    if not worker_enabled():
        return False
    with _SCHEDULER_LOCK:
        if _SCHEDULER is not None and _SCHEDULER.is_alive():
            return False
        _SCHEDULER = _Scheduler()
        _SCHEDULER.start()
        return True


def stop_scheduler() -> None:
    global _SCHEDULER
    with _SCHEDULER_LOCK:
        if _SCHEDULER is not None:
            _SCHEDULER.stop()
            _SCHEDULER = None


__all__ = [
    "FAILURE_DEFER_MINUTES",
    "SCHEDULER_ACTOR",
    "TICK_BUDGET_S",
    "TICK_S",
    "due_schools",
    "ensure_schedule",
    "latest_brief",
    "run_morning_brief",
    "start_scheduler",
    "stop_scheduler",
    "tick",
    "worker_enabled",
]
