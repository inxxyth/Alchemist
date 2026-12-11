"""Proactive scan worker (Alan Brain v2.1 Phase 5).

One in-process scheduler thread beside the morning-brief worker.  It wakes on a
fixed tick, asks ``agent_schedules`` which school/workflow pairs are due and
runs each one within a wall-clock budget.

The rules are the same as the morning brief, for the same reasons:

* **Idempotent** — the run id is derived from ``school_id + workflow + GST
  date``.  A second attempt in the same school-day finds a terminal run and
  returns the persisted payload instead of creating another one.
* **Bounded** — one thread, a per-tick budget and a database statement timeout
  inside the builders.  A failed school/workflow is deferred, not retried every
  tick.
* **Read-only** — the worker imports no approval store, no outbox and no
  transport.  A scan is a read; task proposals are strings with a reason and a
  human decides whether to act.  The only rows it writes are Alan's own run,
  step, thread, message and schedule metadata.
* **Offline** — every number comes from a local table; no network and no model
  call, so ``MSOE_LLM_EXTERNAL=off`` produces the same scan.

Two callers share :func:`run_workflow`: the scheduler thread and
``POST /api/v1/chat/proactive/run``.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import audit_log
from agent import trace

from db_config import system_connect
from tenant_context import school_scoped, tenant_scope

from . import chat_service, evidence, proactive
from .constants import EVENT_CHAT

PG_CONNECT_TIMEOUT = 5
#: How often the loop looks for a due schedule.
TICK_S = 20.0
#: A tick stops handing work to schools once it has spent this long.
TICK_BUDGET_S = 20.0
#: A school/workflow that raised is tried again after this, not next tick.
FAILURE_DEFER_MINUTES = 15
#: The run row is created before the scan, so it needs its own ceiling.
RUN_DEADLINE_S = 45.0
SCHEDULER_ACTOR = "alan.scheduler"
SYSTEM_ACTOR = "alan.system"
THREAD_TITLE = "Proactive briefs"
TERMINAL = chat_service.TERMINAL_RUN_STATUSES

_RUN_LOCK = threading.Lock()
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER: Optional["_Scheduler"] = None


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------

def _next_run_at(school_id: str, workflow: str) -> datetime:
    """The workflow's next GST instant, with one catch-up.

    If today's run is terminal the next instant is tomorrow.  If it has not run
    and the scheduled time has passed, the returned instant is in the past on
    purpose: the schedule is due now, so a first boot at 18:00 still produces
    the day's attendance, clinic, grading and wrap scans.
    """
    spec = proactive.WORKFLOWS[workflow]
    row = chat_service._one(
        """
        SELECT NOW() AT TIME ZONE 'Asia/Dubai' AS local_now,
               EXISTS (
                   SELECT 1 FROM agent_runs
                    WHERE school_id = %s AND intent = %s
                      AND status = ANY(%s)
                      AND (started_at AT TIME ZONE 'Asia/Dubai')::date
                          = (NOW() AT TIME ZONE 'Asia/Dubai')::date
               ) AS today_done
        """,
        (school_id, f"proactive_{workflow}", sorted(TERMINAL)),
    ) or {}
    local_now = row.get("local_now") or proactive.gst_now().replace(tzinfo=None)
    scheduled = local_now.replace(
        hour=int(spec["hour"]), minute=int(spec["minute"]),
        second=0, microsecond=0)
    if row.get("today_done"):
        scheduled = scheduled + timedelta(days=1)
    return scheduled.replace(tzinfo=proactive.GST)


@school_scoped
def ensure_schedule(school_id: str, workflow: str,
                    actor: str = SCHEDULER_ACTOR) -> dict[str, Any]:
    """Seed one workflow schedule per school.  Idempotent."""
    if workflow not in proactive.WORKFLOWS:
        raise ValueError(f"unknown proactive workflow {workflow!r}")
    spec = proactive.WORKFLOWS[workflow]
    next_run = _next_run_at(school_id, workflow)
    row = chat_service._execute(
        """
        INSERT INTO agent_schedules
            (school_id, name, workflow, cron, timezone, enabled,
             next_run_at, created_by)
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
        ON CONFLICT (school_id, workflow) DO NOTHING
        RETURNING *
        """,
        (school_id, str(spec["label"]), workflow, str(spec["cron"]),
         proactive.GST.key, next_run, actor),
    )
    if row:
        return row
    return chat_service._one(
        "SELECT * FROM agent_schedules WHERE school_id = %s AND workflow = %s",
        (school_id, workflow),
    ) or {}


def ensure_schedules(school_id: str,
                     actor: str = SCHEDULER_ACTOR) -> list[dict[str, Any]]:
    return [ensure_schedule(school_id, workflow, actor)
            for workflow in proactive.WORKFLOWS]


def _touch_schedule(school_id: str, workflow: str) -> None:
    chat_service._execute(
        """
        UPDATE agent_schedules
           SET last_run_at = NOW(), next_run_at = %s
         WHERE school_id = %s AND workflow = %s
        """,
        (_next_run_at(school_id, workflow), school_id, workflow),
    )


def _defer_schedule(school_id: str, workflow: str) -> None:
    """Push a failed school/workflow out of the way instead of hammering it."""
    chat_service._execute(
        """
        UPDATE agent_schedules
           SET next_run_at = NOW() + (%s || ' minutes')::interval
         WHERE school_id = %s AND workflow = %s
        """,
        (str(FAILURE_DEFER_MINUTES), school_id, workflow),
    )


def due_workflows(limit: int = 20) -> list[tuple[str, str]]:
    """Due (school, workflow) pairs across tenants (system/discovery only).

    Runs on the trusted system connection and returns pairs only; tick()
    below runs each pair under ``tenant_scope(school_id)``.
    """
    conn = system_connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT school_id, workflow FROM agent_schedules
                 WHERE workflow = ANY(%s) AND enabled
                   AND (next_run_at IS NULL OR next_run_at <= NOW())
                 ORDER BY next_run_at NULLS FIRST, schedule_id ASC
                 LIMIT %s
                """,
                (list(proactive.WORKFLOWS), max(1, int(limit))),
            )
            rows = [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()
    return [(str(row["school_id"]), str(row["workflow"])) for row in rows]


# ---------------------------------------------------------------------------
# The scan run
# ---------------------------------------------------------------------------

def _run_id(school_id: str, workflow: str, day: str) -> str:
    """One run per school/workflow/day: the id *is* the idempotency key."""
    digest = hashlib.sha256(
        f"{school_id}:{workflow}:{day}".encode("utf-8")
    ).hexdigest()[:21]
    return f"prc{digest}"


def _thread_id(school_id: str) -> str:
    digest = hashlib.sha256(
        f"alan-proactive-thread:{school_id}".encode("utf-8")
    ).hexdigest()[:21]
    return f"prt{digest}"


def _ensure_thread(school_id: str) -> str:
    thread_id = _thread_id(school_id)
    chat_service._execute(
        """
        INSERT INTO chat_threads (thread_id, school_id, created_by, title)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (thread_id) DO NOTHING
        """,
        (thread_id, school_id, SYSTEM_ACTOR, THREAD_TITLE),
    )
    return thread_id


def _existing_run(run_id: str, school_id: str) -> Optional[dict[str, Any]]:
    return chat_service._one(
        "SELECT run_id, status, outcome FROM agent_runs "
        "WHERE run_id = %s AND school_id = %s",
        (run_id, school_id),
    )


def _stored_payload(run: Optional[dict[str, Any]], school_id: str,
                    workflow: str) -> dict[str, Any]:
    outcome = (run or {}).get("outcome") or {}
    stored = outcome.get("proactive") if isinstance(outcome, dict) else None
    if isinstance(stored, dict) and stored.get("workflow") == workflow:
        return stored
    return proactive.not_yet(school_id, workflow)


def _persist_message(school_id: str, thread_id: str, run_id: str,
                     payload: dict[str, Any]) -> str:
    """One assistant message per scan run; a forced refresh updates it."""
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
        run_id=run_id, pills=payload["evidence"],
        answer_parts=payload["blocks"],
    )
    return str(message.get("message_id") or "")


@school_scoped
def run_workflow(school_id: str, workflow: str,
                 actor: str = SCHEDULER_ACTOR, *, force: bool = False
                 ) -> dict[str, Any]:
    """Produce (or return) one workflow's scan for the current GST school-day.

    ``force`` refreshes today's scan in place for a human who asked for a fresh
    one.  It still writes exactly one run row and one message: the
    one-scan-per-school/workflow/day guarantee is structural.
    """
    if workflow not in proactive.WORKFLOWS:
        raise ValueError(f"unknown proactive workflow {workflow!r}")
    day = proactive.gst_now().date().isoformat()
    run_id = _run_id(school_id, workflow, day)

    with _RUN_LOCK:
        ensure_schedule(school_id, workflow, actor)
        existing = _existing_run(run_id, school_id)
        if existing and str(existing.get("status")) in TERMINAL and not force:
            # A previous attempt may have finalized the run but failed before
            # advancing the schedule. Repair the schedule here so a terminal
            # run can never leave the row due forever.
            _touch_schedule(school_id, workflow)
            return {
                "created": False,
                "idempotent": True,
                "run_id": run_id,
                "run_status": existing.get("status"),
                "workflow": workflow,
                "local_date": day,
                "payload": _stored_payload(existing, school_id, workflow),
            }

        payload = proactive.build(school_id, workflow)
        thread_id = _ensure_thread(school_id)

        trace.start_run(
            run_id, school_id, actor, "service",
            f"{payload['label']} for {day}.",
            trace.goal_digest("", f"{workflow}:{day}"),
            f"proactive_{workflow}",
            max_steps=1,
            max_llm_calls=0,
            deadline_s=RUN_DEADLINE_S,
            thread_id=thread_id,
        )

        ok = payload["status"] == "OK"
        trace.record_step(
            run_id, school_id, 1, "ACT", f"proactive.{workflow}",
            {"workflow": workflow, "local_date": day},
            evidence.query_hash(f"proactive.{workflow}", {"local_date": day}),
            "EXECUTED" if ok else "ERROR",
            observation={
                "workflow": workflow,
                "status": payload["status"],
                "summary": payload["summary"],
                "line_count": len(payload["lines"]),
                "task_count": len(payload["tasks"]),
            },
            evidence=payload["evidence"],
            error_code=None if ok else "SOURCE_UNAVAILABLE",
            error_detail=None if ok else payload["detail"],
        )

        if ok:
            trace.succeed(run_id, payload["answer"],
                          intent=f"proactive_{workflow}")
            run = trace.get_run(run_id) or {}
            if run.get("status") != "SUCCEEDED":
                reason = str(run.get("refusal_reason")
                             or "the scan answer could not be verified")
                payload["status"] = "REFUSED"
                payload["detail"] = reason
                payload["summary"] = reason
                payload["answer"] = reason
                payload["blocks"] = []
                payload["evidence"] = [evidence.refusal_pill(
                    evidence.NO_EVIDENCE, reason, school_id,
                    payload["as_of"])]
        else:
            trace.refuse(run_id, "NO_EVIDENCE", payload["detail"])

        trace.attach_outcome(run_id, {"proactive": payload})
        message_id = _persist_message(school_id, thread_id, run_id, payload)
        _touch_schedule(school_id, workflow)

        run = trace.get_run(run_id) or {}
        audit_log.record(
            EVENT_CHAT,
            action=f"proactive.{workflow}.run",
            outcome=str(run.get("status") or payload["status"]),
            actor=actor,
            school_id=school_id,
            detail={
                "workflow": workflow,
                "run_id": run_id,
                "message_id": message_id,
                "local_date": day,
                "lines": len(payload["lines"]),
                "tasks": len(payload["tasks"]),
                "unavailable": list(payload["unavailable"]),
                "forced": bool(force),
            },
        )
        return {
            "created": True,
            "idempotent": False,
            "run_id": run_id,
            "run_status": run.get("status"),
            "message_id": message_id,
            "workflow": workflow,
            "local_date": day,
            "payload": payload,
        }


@school_scoped
def run_all(school_id: str, actor: str = SCHEDULER_ACTOR, *,
            force: bool = False) -> list[dict[str, Any]]:
    return [run_workflow(school_id, workflow, actor, force=force)
            for workflow in proactive.WORKFLOWS]


# ---------------------------------------------------------------------------
# The read surface
# ---------------------------------------------------------------------------

def _with_run(payload: dict[str, Any], run: Optional[dict[str, Any]],
              workflow: str, today: str) -> dict[str, Any]:
    item = dict(payload)
    item["workflow"] = workflow
    item["run_id"] = (run or {}).get("run_id")
    item["run_status"] = (run or {}).get("status")
    item["stale"] = item.get("local_date") != today
    return item


@school_scoped
def latest_proactive(school_id: str,
                     workflow: Optional[str] = None) -> dict[str, Any]:
    """The newest persisted scan(s) for one school, or an honest empty state."""
    today = proactive.gst_now().date().isoformat()
    if workflow:
        if workflow not in proactive.WORKFLOWS:
            raise ValueError(f"unknown proactive workflow {workflow!r}")
        run = chat_service._one(
            """
            SELECT run_id, status, outcome, started_at, ended_at
              FROM agent_runs
             WHERE school_id = %s AND intent = %s AND status = ANY(%s)
             ORDER BY ended_at DESC NULLS LAST, started_at DESC
             LIMIT 1
            """,
            (school_id, f"proactive_{workflow}", sorted(TERMINAL)),
        )
        payload = _stored_payload(run, school_id, workflow)
        return _with_run(payload, run, workflow, today)

    rows = chat_service._rows(
        """
        SELECT DISTINCT ON (intent)
               run_id, status, outcome, started_at, ended_at, intent
          FROM agent_runs
         WHERE school_id = %s AND intent = ANY(%s) AND status = ANY(%s)
         ORDER BY intent, ended_at DESC NULLS LAST, started_at DESC
        """,
        (school_id, [f"proactive_{wf}" for wf in proactive.WORKFLOWS],
         sorted(TERMINAL)),
    )
    by_intent = {str(row["intent"]): row for row in rows}
    items = [
        _with_run(
            _stored_payload(by_intent.get(f"proactive_{wf}"), school_id, wf),
            by_intent.get(f"proactive_{wf}"), wf, today,
        )
        for wf in proactive.WORKFLOWS
    ]
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": proactive.gst_now().isoformat(),
        "local_date": today,
        "workflows": items,
    }


# ---------------------------------------------------------------------------
# The scheduler thread
# ---------------------------------------------------------------------------

def worker_enabled() -> bool:
    raw = os.environ.get(
        "MSOE_ALAN_PROACTIVE",
        os.environ.get("MSOE_ALAN_WORKER", "on"),
    ).strip().lower()
    return raw not in {"off", "0", "false", "no"}


def tick(budget_s: float = TICK_BUDGET_S) -> dict[str, Any]:
    """One bounded pass over the due scans."""
    started = time.monotonic()
    # Cross-school discovery scan on the system connection (pairs only);
    # each pair's work below is tenant_scope-wrapped.
    due = due_workflows()
    ran: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    for school_id, workflow in due:
        if time.monotonic() - started > budget_s:
            deferred.append({"school_id": school_id, "workflow": workflow,
                             "reason": "TICK_BUDGET"})
            continue
        try:
            # Per-school unit of work under that tenant's scope, defer included.
            with tenant_scope(school_id):
                outcome = run_workflow(school_id, workflow, actor=SCHEDULER_ACTOR)
            ran.append({
                "school_id": school_id,
                "workflow": workflow,
                "run_id": outcome.get("run_id"),
                "idempotent": outcome.get("idempotent"),
                "status": (outcome.get("payload") or {}).get("status"),
            })
        except Exception as exc:
            with tenant_scope(school_id):
                _defer_schedule(school_id, workflow)
            ran.append({"school_id": school_id, "workflow": workflow,
                        "error": type(exc).__name__})
    return {"checked": len(due), "ran": ran, "deferred": deferred,
            "elapsed_s": round(time.monotonic() - started, 3)}


class _Scheduler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="alan-proactive-scheduler", daemon=True)
        self._stop = threading.Event()

    def run(self) -> None:  # pragma: no cover - exercised through tick()
        # One immediate pass gives a school that boots after a scheduled time
        # its scan without waiting for the first tick.
        self._safe_tick()
        while not self._stop.wait(TICK_S):
            self._safe_tick()

    def _safe_tick(self) -> None:
        try:
            tick()
        except Exception as exc:  # a scheduler must never kill the API
            print(f"[alan.proactive_worker] tick failed: "
                  f"{type(exc).__name__}", flush=True)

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
    "due_workflows",
    "ensure_schedule",
    "ensure_schedules",
    "latest_proactive",
    "run_all",
    "run_workflow",
    "start_scheduler",
    "stop_scheduler",
    "tick",
    "worker_enabled",
]
