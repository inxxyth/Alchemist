"""Chat spine persistence and orchestration (Day 2).

Threads, messages and runs are PostgreSQL rows.  The SSE stream is derived
from those rows, not from an in-memory queue, so a reconnect replays the same
transcript and a restart loses nothing that was already answered.

Every read is scoped by the authenticated ``school_id`` **and** the thread's
``created_by`` person.  No function in this module accepts a school id from a
request body: the router resolves it from the session and passes it in.

The run itself is executed by :class:`agent.runtime.AgentRuntime`.  Slash
commands and the four Day 2 routes keep the deterministic read-only planner;
a recognised free-form service intent is handed to the agent planner, which is
LLM-first when a key is configured and deterministic otherwise.  This module
never stages an approval, never sends and never writes school data.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import audit_log
import pii_guard
from agent import AgentRuntime
from agent import trace
from agent.orchestrator import AlanOrchestrator, plan_subagent_tasks
from agent.schema import AgentServices

from . import blocks as answer_blocks
from . import evidence
from .concierge import ReadOnlyPlanner, Route, has_arabic, route as route_message
from .arabic import arabic_refusal_reason
from .constants import EVENT_CHAT, THREAD_TITLE_MAX
from .ddl import PG_CONFIG

PG_CONNECT_TIMEOUT = 5

#: A user cancel is applied between steps; the runtime checks every iteration.
CHAT_RUN_DEADLINE_S = 60.0
#: A row older than this with status PLANNING/RUNNING is an orphan (process
#: restart, killed worker) and is cancelled before a new run can start.
CHAT_RUN_STALE_S = 180
TERMINAL_RUN_STATUSES = frozenset({
    "SUCCEEDED", "REFUSED", "CANCELLED", "FAILED", "BUDGET_EXCEEDED",
    "NEEDS_INPUT",
})
#: Intents whose curated plan is already the best answer (the brief, a staged
#: parent plan, a teacher deck, a portal fill, a medication gate). They keep
#: the single-agent path; only genuinely cross-domain broad goals dispatch
#: specialists.
ORCHESTRATION_EXCLUDED_INTENTS = frozenset({
    "overview_brief", "parent_plan", "teacher_lesson", "portal",
    "clinic_medication",
})
DEFAULT_TITLE = "New conversation"

_REGISTRY: dict[str, threading.Event] = {}
_REGISTRY_LOCK = threading.Lock()


class ActiveRunExists(RuntimeError):
    """One active run per thread is a database guarantee, not a UI convention."""

    def __init__(self, run_id: str = "") -> None:
        super().__init__("a run is already active for this thread")
        self.run_id = run_id


class ThreadNotFound(LookupError):
    pass


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _one(sql: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _execute(sql: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone() if cur.description else None
        conn.commit()
        return dict(row) if row else None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _thread_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "thread_id": row["thread_id"],
        "school_id": row["school_id"],
        "created_by": row["created_by"],
        "title": row["title"],
        "status": row["status"],
        "last_message_at": _iso(row.get("last_message_at")),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _message_row(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("evidence") or []
    raw_blocks = row.get("blocks") or []
    return {
        "message_id": row["message_id"],
        "thread_id": row["thread_id"],
        "school_id": row["school_id"],
        "role": row["role"],
        "content": row["content"],
        "run_id": row.get("run_id"),
        "evidence": raw if isinstance(raw, list) else [],
        "blocks": raw_blocks if isinstance(raw_blocks, list) else [],
        "created_at": _iso(row.get("created_at")),
    }


RUN_COLUMNS = (
    "run_id", "status", "intent", "steps_used", "refusal_code",
    "refusal_reason", "started_at", "ended_at", "plan",
)


def _run_row(row: dict[str, Any]) -> dict[str, Any]:
    out = {key: row.get(key) for key in RUN_COLUMNS}
    out["started_at"] = _iso(row.get("started_at"))
    out["ended_at"] = _iso(row.get("ended_at"))
    return out


# ---------------------------------------------------------------------------
# Threads and messages
# ---------------------------------------------------------------------------

def create_thread(school_id: str, actor: str,
                  title: Optional[str] = None) -> dict[str, Any]:
    thread_id = uuid.uuid4().hex[:24]
    clean_title = evidence.clean_text(title or DEFAULT_TITLE, THREAD_TITLE_MAX)
    row = _execute(
        """
        INSERT INTO chat_threads (thread_id, school_id, created_by, title)
        VALUES (%s, %s, %s, %s)
        RETURNING *
        """,
        (thread_id, school_id, actor, clean_title or DEFAULT_TITLE),
    )
    return _thread_row(row or {})


def list_threads(school_id: str, actor: str,
                 limit: int = 50) -> list[dict[str, Any]]:
    rows = _rows(
        """
        SELECT * FROM chat_threads
        WHERE school_id = %s AND created_by = %s
        ORDER BY COALESCE(last_message_at, updated_at) DESC
        LIMIT %s
        """,
        (school_id, actor, max(1, min(int(limit), 200))),
    )
    return [_thread_row(row) for row in rows]


def get_thread(school_id: str, actor: str,
               thread_id: str) -> Optional[dict[str, Any]]:
    row = _one(
        """
        SELECT * FROM chat_threads
        WHERE thread_id = %s AND school_id = %s AND created_by = %s
        """,
        (thread_id, school_id, actor),
    )
    return _thread_row(row) if row else None


def require_thread(school_id: str, actor: str,
                   thread_id: str) -> dict[str, Any]:
    thread = get_thread(school_id, actor, thread_id)
    if thread is None:
        # A thread in another school and a missing thread are deliberately
        # indistinguishable: tenant isolation must not leak existence.
        raise ThreadNotFound(thread_id)
    return thread


def list_messages(thread_id: str, school_id: str) -> list[dict[str, Any]]:
    rows = _rows(
        """
        SELECT * FROM chat_messages
        WHERE thread_id = %s AND school_id = %s
        ORDER BY created_at ASC, message_id ASC
        """,
        (thread_id, school_id),
    )
    return [_message_row(row) for row in rows]


def append_message(thread_id: str, school_id: str, role: str, content: str,
                   run_id: Optional[str] = None,
                   pills: Optional[list[dict[str, Any]]] = None,
                   answer_parts: Optional[list[dict[str, Any]]] = None
                   ) -> dict[str, Any]:
    message_id = uuid.uuid4().hex[:24]
    safe = evidence.clean_text(content, 8000)
    row = _execute(
        """
        INSERT INTO chat_messages
            (message_id, thread_id, school_id, role, content, run_id,
             evidence, blocks)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
        RETURNING *
        """,
        (message_id, thread_id, school_id, role, safe, run_id,
         psycopg2.extras.Json(pills or []),
         psycopg2.extras.Json(answer_parts or [])),
    )
    return _message_row(row or {})


def touch_thread(thread_id: str, school_id: str,
                 title: Optional[str] = None) -> None:
    _execute(
        """
        UPDATE chat_threads
           SET last_message_at = NOW(),
               updated_at = NOW(),
               title = COALESCE(%s, title)
         WHERE thread_id = %s AND school_id = %s
        """,
        (title, thread_id, school_id),
    )


def attach_message_run(message_id: str, thread_id: str, school_id: str,
                       run_id: str) -> None:
    """Link the user's message to the run it started (trace correlation)."""
    _execute(
        """
        UPDATE chat_messages SET run_id = %s
         WHERE message_id = %s AND thread_id = %s AND school_id = %s
        """,
        (run_id, message_id, thread_id, school_id),
    )


def _title_for(message: str) -> Optional[str]:
    text = " ".join(evidence.clean_text(message, 400).split())
    if not text:
        return None
    return (text[:117] + "…") if len(text) > 118 else text


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

def active_run(thread_id: str, school_id: str) -> Optional[dict[str, Any]]:
    row = _one(
        """
        SELECT * FROM agent_runs
        WHERE thread_id = %s AND school_id = %s
          AND status IN ('PLANNING','RUNNING')
        ORDER BY started_at DESC
        LIMIT 1
        """,
        (thread_id, school_id),
    )
    return dict(row) if row else None


def latest_run(thread_id: str, school_id: str) -> Optional[dict[str, Any]]:
    row = _one(
        """
        SELECT * FROM agent_runs
        WHERE thread_id = %s AND school_id = %s
        ORDER BY started_at DESC
        LIMIT 1
        """,
        (thread_id, school_id),
    )
    if row is None:
        return None
    run = _run_row(row)
    # Workspace state: the child runs dispatched by this turn. They are the
    # task list the UI renders as subagent activity; no goal text is exposed.
    run["subagents"] = trace.list_children(str(run["run_id"]), school_id)
    return run


def _cancel_stale(thread_id: str, school_id: str) -> None:
    active = active_run(thread_id, school_id)
    if active is None:
        return
    started = active.get("started_at")
    if not isinstance(started, datetime):
        return
    age = (datetime.now(timezone.utc) - started).total_seconds()
    if age < CHAT_RUN_STALE_S:
        return
    # A crashed worker must not wedge the thread forever.  The row is visible
    # with status CANCELLED; nothing is deleted.
    trace.cancel(active["run_id"], "Orphaned run cancelled before a new message")


def start_run_for_thread(*, thread_id: str, school_id: str, actor: str,
                         role: str, permissions: frozenset[str], goal: str,
                         routed: Route, services: AgentServices) -> tuple[str, dict[str, Any]]:
    """Persist the run, then execute it on a bounded background thread."""
    _cancel_stale(thread_id, school_id)

    run_id = uuid.uuid4().hex[:24]
    cancel_event = threading.Event()
    with _REGISTRY_LOCK:
        _REGISTRY[run_id] = cancel_event

    try:
        trace.start_run(
            run_id, school_id, actor, role, goal,
            trace.goal_digest(goal), routed.intent,
            max_steps=max(12, len(routed.steps) + 1),
            max_llm_calls=4,
            deadline_s=CHAT_RUN_DEADLINE_S,
            thread_id=thread_id,
        )
    except psycopg2.errors.UniqueViolation as exc:
        with _REGISTRY_LOCK:
            _REGISTRY.pop(run_id, None)
        active = active_run(thread_id, school_id)
        raise ActiveRunExists(active["run_id"] if active else "") from exc

    worker = threading.Thread(
        target=_execute_run,
        name=f"alan-chat-{run_id[:8]}",
        kwargs={
            "run_id": run_id,
            "thread_id": thread_id,
            "school_id": school_id,
            "actor": actor,
            "role": role,
            "permissions": permissions,
            "goal": goal,
            "routed": routed,
            "cancel_event": cancel_event,
            "services": services,
        },
        daemon=True,
    )
    worker.start()
    return run_id, trace.get_run(run_id) or {}


def _execute_run(*, run_id: str, thread_id: str, school_id: str, actor: str,
                 role: str, permissions: frozenset[str], goal: str,
                 routed: Route, cancel_event: threading.Event,
                 services: AgentServices) -> None:
    try:
        current = trace.get_run(run_id) or {}
        if (routed.refusal_code
                and routed.refusal_code != "NO_EVIDENCE"
                and not routed.steps
                and current.get("status") in ("PLANNING", "RUNNING")):
            # An explicit safety refusal (direct send, cross-tenant, ...) is
            # the router's verdict. The LLM may generalise an unknown goal, but
            # it may not override a guardrail.
            trace.refuse(run_id, routed.refusal_code,
                         routed.refusal_reason or routed.refusal_code)
        else:
            orchestrated = False
            if (not routed.steps
                    and routed.intent not in ORCHESTRATION_EXCLUDED_INTENTS):
                tasks = plan_subagent_tasks(goal, permissions)
                if len(tasks) >= 2:
                    orchestrator = AlanOrchestrator(
                        services=services,
                        school_id=school_id,
                        actor=actor,
                        role=role,
                        permissions=permissions,
                        run_id=run_id,
                        thread_id=thread_id,
                        deadline_s=CHAT_RUN_DEADLINE_S,
                        cancel_event=cancel_event,
                    )
                    orchestrated = orchestrator.run(
                        goal, intent=routed.intent) is not None
            if not orchestrated:
                runtime = AgentRuntime(
                    services=services,
                    school_id=school_id,
                    actor=actor,
                    role=role,
                    permissions=permissions,
                    max_steps=max(12, len(routed.steps) + 1),
                    max_llm_calls=4,
                    deadline_s=CHAT_RUN_DEADLINE_S,
                    planner=(ReadOnlyPlanner.from_route(routed)
                             if routed.steps else None),
                    cancel_event=cancel_event,
                )
                runtime.run(goal, intent=routed.intent, run_id=run_id)
    except Exception as exc:  # pragma: no cover - the runtime finalizes its own
        current = trace.get_run(run_id) or {}
        if current.get("status") in ("PLANNING", "RUNNING"):
            try:
                trace.fail(run_id, f"{type(exc).__name__}: {exc}")
            except Exception:
                pass
    finally:
        with _REGISTRY_LOCK:
            _REGISTRY.pop(run_id, None)
        try:
            trace.close_thread_connection()
        except Exception:
            pass

    try:
        run = trace.get_run(run_id) or {}
        _persist_answer(run, thread_id, school_id)
    except Exception as exc:  # pragma: no cover - a daemon thread must not crash
        print(f"[alan.chat] answer persistence failed for {run_id}: "
              f"{type(exc).__name__}", flush=True)


def _answer_text(run: dict[str, Any]) -> str:
    status = str(run.get("status") or "")
    outcome = run.get("outcome") or {}
    arabic = has_arabic(str(run.get("goal") or ""))
    if status == "SUCCEEDED":
        answer = str(outcome.get("answer") or "").strip()
        if answer:
            return answer
        return "The run completed but produced no answer text."
    if status == "NEEDS_INPUT":
        question = str(outcome.get("question") or outcome.get("answer") or "").strip()
        if arabic:
            return question or "أحتاج إلى تفصيل إضافي للإجابة."
        return question or "I need one more detail to answer that."
    if status == "REFUSED":
        code = str(run.get("refusal_code") or evidence.NO_EVIDENCE)
        reason = str(run.get("refusal_reason") or "no admissible evidence.")
        if arabic:
            reason = arabic_refusal_reason(code, reason)
            return f"لا أستطيع الإجابة من بيانات المدرسة: {reason}"
        return ("I can't answer that from the school data: " + reason)
    if status == "CANCELLED":
        return ("أوقفته قبل إنتاج إجابة." if arabic else
                "Stopped by you before an answer was produced.")
    if status == "AWAITING_HUMAN":
        proposal = str(outcome.get("answer") or "").strip()
        if proposal:
            return proposal
        return ("Alan prepared a proposal. A named human must approve it; "
                "nothing was sent.")
    if status == "BUDGET_EXCEEDED":
        return ("The run hit its budget before producing an answer. "
                "No evidence was returned.")
    return "The run did not produce an answer. No evidence was returned."


def _persist_answer(run: dict[str, Any], thread_id: str,
                    school_id: str) -> None:
    run_id = str(run.get("run_id") or "")
    if not run_id:
        return
    status = str(run.get("status") or "")
    pills = evidence.evidence_for_run(run, school_id)
    parts = answer_blocks.blocks_for_run(run, school_id)
    content = evidence.clean_text(_answer_text(run), 8000)
    append_message(thread_id, school_id, "assistant", content,
                   run_id=run_id, pills=pills, answer_parts=parts)
    touch_thread(thread_id, school_id)
    if status == "NEEDS_INPUT":
        audit_log.record(
            EVENT_CHAT,
            action="chat.answer.needs_input",
            outcome="NEEDS_INPUT",
            actor=str(run.get("actor") or "unknown"),
            school_id=school_id,
            detail={"run_id": run_id, "intent": run.get("intent")},
        )
    if status == "REFUSED":
        audit_log.record(
            EVENT_CHAT,
            action="chat.answer.refused",
            outcome="REFUSED",
            actor=str(run.get("actor") or "unknown"),
            school_id=school_id,
            detail={
                "thread_id": thread_id,
                "run_id": run_id,
                "code": run.get("refusal_code"),
                "intent": run.get("intent"),
            },
        )


def cancel_thread(school_id: str, actor: str,
                  thread_id: str) -> dict[str, Any]:
    active = active_run(thread_id, school_id)
    if active is None:
        return {"cancelled": False, "reason": "NO_ACTIVE_RUN", "run": None}

    run_id = str(active["run_id"])
    with _REGISTRY_LOCK:
        event = _REGISTRY.get(run_id)
    if event is not None:
        event.set()
    else:
        # No live worker (process restart, or the run was created elsewhere):
        # mark it CANCELLED directly so the thread can be used again.
        trace.cancel(run_id, f"Cancelled by {actor}")

    audit_log.record(
        EVENT_CHAT,
        action="chat.run.cancel",
        outcome="OK",
        actor=actor,
        school_id=school_id,
        detail={"thread_id": thread_id, "run_id": run_id,
                "worker_notified": event is not None},
    )
    return {"cancelled": True, "reason": "OK", "run": latest_run(thread_id, school_id)}


# ---------------------------------------------------------------------------
# SSE snapshots
# ---------------------------------------------------------------------------

def run_steps(run_id: str) -> list[dict[str, Any]]:
    """Compact, PII-free step list for live progress.

    The planner's args and observations stay server-side; the UI only needs
    the ordered tool/phase/status so it can show which step is running.
    """
    rows = _rows(
        """
        SELECT step_no, phase, tool, status, error_code
        FROM agent_steps
        WHERE run_id = %s
        ORDER BY step_no ASC
        """,
        (run_id,),
    )
    return [
        {
            "step_no": int(row.get("step_no") or 0),
            "phase": row.get("phase"),
            "tool": row.get("tool"),
            "status": row.get("status"),
            "error_code": row.get("error_code"),
        }
        for row in rows
    ]


def events_snapshot(thread_id: str, school_id: str,
                    after: Optional[str] = None) -> dict[str, Any]:
    """Everything the stream needs, read from persisted rows.

    ``after`` is an ISO timestamp cursor.  The client reconnects with the
    ``created_at`` of the last message it rendered, so a replay cannot
    duplicate a message even if the server sends one twice.
    """
    messages = list_messages(thread_id, school_id)
    cursor = _parse_iso(after)
    if cursor is None:
        new_messages = list(messages)
    else:
        new_messages = [
            message for message in messages
            if (parsed := _parse_iso(message.get("created_at"))) is not None
            and parsed > cursor
        ]
    run = latest_run(thread_id, school_id)
    if run is not None:
        # Live progress: plan + ordered steps, refreshed on every poll.
        run["steps"] = run_steps(str(run["run_id"]))
    answer_message_id = None
    if run is not None:
        answer_message_id = next(
            (message["message_id"] for message in messages
             if message.get("run_id") == run.get("run_id")
             and message.get("role") == "assistant"),
            None,
        )
    return {
        "messages": new_messages,
        "all_messages": messages,
        "run": run,
        "answer_message_id": answer_message_id,
    }


__all__ = [
    "ActiveRunExists",
    "CHAT_RUN_STALE_S",
    "TERMINAL_RUN_STATUSES",
    "ThreadNotFound",
    "active_run",
    "append_message",
    "attach_message_run",
    "cancel_thread",
    "create_thread",
    "events_snapshot",
    "get_thread",
    "latest_run",
    "list_messages",
    "list_threads",
    "require_thread",
    "route_message",
    "run_steps",
    "start_run_for_thread",
    "touch_thread",
]
