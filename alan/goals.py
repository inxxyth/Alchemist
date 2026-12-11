"""Durable goal and safe run-event ledger for Alan.

Goals survive a page reload, a waiting state and a process restart.  The
module owns only Alan workspace state: it never writes a school record, stages
an approval or sends anything.  Every query is scoped by the authenticated
``school_id`` (and usually the actor) so a goal id from another tenant is
indistinguishable from a missing one.

The event columns are intentionally narrow.  Live UI events carry a safe
summary and evidence references, not raw tool observations, student records or
private chain-of-thought.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import psycopg2
import psycopg2.extras
import pii_guard

import auth_gibbon

from db_config import pg_connect, system_connect
from tenant_context import school_scoped

from . import plain_language
from .ddl import ensure_schema

PG_CONNECT_TIMEOUT = 5

GOAL_STATUSES: tuple[str, ...] = (
    "ACTIVE", "WAITING_INPUT", "WAITING_APPROVAL", "WAITING_EVENT",
    "SCHEDULED", "PAUSED", "SUCCEEDED", "CANCELLED", "FAILED",
)
TERMINAL_GOAL_STATUSES = frozenset({"SUCCEEDED", "CANCELLED", "FAILED"})
WAITING_GOAL_STATUSES = frozenset({
    "WAITING_INPUT", "WAITING_APPROVAL", "WAITING_EVENT",
})
#: Active runs are owned by the existing one-run-per-thread guarantee.  A goal
#: can move through waiting states and resume without creating a second run.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "ACTIVE": frozenset({
        "WAITING_INPUT", "WAITING_APPROVAL", "WAITING_EVENT", "SCHEDULED",
        "PAUSED", "SUCCEEDED", "CANCELLED", "FAILED",
    }),
    "WAITING_INPUT": frozenset({
        "ACTIVE", "PAUSED", "CANCELLED", "FAILED",
    }),
    "WAITING_APPROVAL": frozenset({
        "ACTIVE", "PAUSED", "CANCELLED", "FAILED",
    }),
    "WAITING_EVENT": frozenset({
        "ACTIVE", "PAUSED", "CANCELLED", "FAILED",
    }),
    "SCHEDULED": frozenset({
        "ACTIVE", "PAUSED", "CANCELLED", "FAILED",
    }),
    "PAUSED": frozenset({
        "ACTIVE", "CANCELLED", "FAILED",
    }),
    "SUCCEEDED": frozenset(),
    "CANCELLED": frozenset(),
    "FAILED": frozenset({"ACTIVE", "CANCELLED"}),
}


class GoalError(RuntimeError):
    """A goal operation violated a state or tenant rule."""


class GoalNotFound(LookupError):
    pass


def _connect():
    # Query connection (Phase C2): runtime role via db_config.pg_connect,
    # tenant GUC stamped from tenant_context. Schema DDL stays on the owner
    # connection inside alan.ddl.ensure_schema (see _ensure below).
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, default=str)


def _safe_text(value: Any, limit: int = 4000) -> str:
    return pii_guard.redact_free_text(str(value or ""))[0][:limit]


def _goal_row(row: dict[str, Any]) -> dict[str, Any]:
    plan = row.get("current_plan") or []
    budget = row.get("budget") or {}
    return {
        "goal_id": row["goal_id"],
        "school_id": row["school_id"],
        "thread_id": row.get("thread_id"),
        "actor": row.get("actor"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "goal_text": row.get("goal_text") or "",
        "clarification": row.get("clarification") or "",
        "current_plan": plan if isinstance(plan, list) else [],
        "plan_version": int(row.get("plan_version") or 1),
        "active_run_id": row.get("active_run_id"),
        "wake_at": _iso(row.get("wake_at")),
        "waiting_reason": row.get("waiting_reason"),
        "budget": budget if isinstance(budget, dict) else {},
        "lease_owner": row.get("lease_owner"),
        "lease_expires_at": _iso(row.get("lease_expires_at")),
        "heartbeat_at": _iso(row.get("heartbeat_at")),
        "wakes_used": int(row.get("wakes_used") or 0),
        "version": int(row.get("version") or 1),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "completed_at": _iso(row.get("completed_at")),
    }


def _event_row(row: dict[str, Any]) -> dict[str, Any]:
    refs = row.get("evidence_refs") or []
    payload = row.get("payload") or {}
    return {
        "seq": int(row["seq"]),
        "event_key": row.get("event_key"),
        "goal_id": row.get("goal_id"),
        "run_id": row.get("run_id"),
        "type": row.get("event_type"),
        "status": row.get("status"),
        "plan_version": row.get("plan_version"),
        "summary": row.get("summary") or "",
        "evidence_refs": refs if isinstance(refs, list) else [],
        "payload": payload if isinstance(payload, dict) else {},
        "created_at": _iso(row.get("created_at")),
    }


def _ensure() -> None:
    ensure_schema()


def _goal_status(value: str) -> str:
    status = str(value or "").upper()
    if status not in GOAL_STATUSES:
        raise GoalError(f"unknown goal status {value!r}")
    return status


@school_scoped
def get_goal(school_id: str, goal_id: str,
             actor: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Return one tenant-scoped goal, optionally restricted to its owner."""
    _ensure()
    sql = "SELECT * FROM agent_goals WHERE goal_id = %s AND school_id = %s"
    params: list[Any] = [goal_id, school_id]
    if actor is not None:
        sql += " AND actor = %s"
        params.append(actor)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            row = cur.fetchone()
    finally:
        conn.close()
    return _goal_row(dict(row)) if row else None


@school_scoped
def require_goal(school_id: str, goal_id: str,
                 actor: Optional[str] = None) -> dict[str, Any]:
    goal = get_goal(school_id, goal_id, actor=actor)
    if goal is None:
        raise GoalNotFound(goal_id)
    return goal


@school_scoped
def list_goals(school_id: str, actor: Optional[str] = None, *,
               statuses: Optional[Iterable[str]] = None,
               limit: int = 50) -> list[dict[str, Any]]:
    _ensure()
    sql = "SELECT * FROM agent_goals WHERE school_id = %s"
    params: list[Any] = [school_id]
    if actor is not None:
        sql += " AND actor = %s"
        params.append(actor)
    clean_statuses = [str(status).upper() for status in (statuses or ())]
    if clean_statuses:
        for status in clean_statuses:
            _goal_status(status)
        sql += " AND status = ANY(%s)"
        params.append(clean_statuses)
    sql += " ORDER BY updated_at DESC LIMIT %s"
    params.append(max(1, min(int(limit), 200)))
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_goal_row(dict(row)) for row in rows]


@school_scoped
def create_goal(*, school_id: str, actor: str, goal_text: str,
                thread_id: Optional[str] = None, mode: str = "chat",
                session_role: str = "service",
                permissions: Optional[Iterable[str]] = None,
                budget: Optional[dict[str, Any]] = None,
                idempotency_key: Optional[str] = None) -> dict[str, Any]:
    """Create a goal and its first safe event atomically.

    A repeated idempotency key returns the existing goal.  A goal is not a
    school record: this is Alan workspace state, audited by the caller.
    """
    _ensure()
    mode = str(mode or "chat").strip().lower()
    if mode not in {"chat", "cowork"}:
        raise GoalError("mode must be 'chat' or 'cowork'")
    clean_goal = _safe_text(goal_text, 8000)
    if not clean_goal:
        raise GoalError("goal text is empty")
    clean_role = str(session_role or "service").strip()[:32] or "service"
    if permissions is None:
        allowed_permissions = list(auth_gibbon.permissions_for_role(clean_role))
    else:
        allowed_permissions = sorted({
            str(permission) for permission in permissions
            if str(permission) in auth_gibbon.ALL_PERMISSIONS
        })
    key = str(idempotency_key or "").strip()[:128] or None
    goal_id = uuid.uuid4().hex[:24]
    payload = {
        "mode": mode,
        "thread_id": thread_id,
    }
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if key is not None:
                cur.execute(
                    "SELECT * FROM agent_goals "
                    "WHERE school_id = %s AND idempotency_key = %s",
                    (school_id, key),
                )
                existing = cur.fetchone()
                if existing:
                    conn.commit()
                    return _goal_row(dict(existing))
            cur.execute(
                """
                INSERT INTO agent_goals
                    (goal_id, school_id, thread_id, actor, mode, status,
                     goal_text, session_role, permissions, budget,
                     idempotency_key)
                VALUES (%s, %s, %s, %s, %s, 'ACTIVE', %s, %s, %s::jsonb,
                        %s::jsonb, %s)
                ON CONFLICT (goal_id) DO NOTHING
                RETURNING *
                """,
                (goal_id, school_id, thread_id, actor, mode, clean_goal,
                 clean_role, _json(allowed_permissions), _json(budget or {}),
                 key),
            )
            row = cur.fetchone()
            if row is not None:
                cur.execute(
                    """
                    INSERT INTO agent_run_events
                        (event_key, goal_id, school_id, event_type, status,
                         summary, payload)
                    VALUES ('goal-created', %s, %s, 'goal.created', 'ACTIVE',
                            %s, %s::jsonb)
                    ON CONFLICT (goal_id, event_key) DO NOTHING
                    """,
                    (goal_id, school_id, "Goal created.", _json(payload)),
                )
        conn.commit()
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        if key is None:
            raise
        conn.close()
        existing = get_goal_by_idempotency(school_id, key)
        if existing is None:
            raise
        return existing
    except Exception:
        conn.rollback()
        raise
    finally:
        if conn is not None and not conn.closed:
            conn.close()
    return _goal_row(dict(row))


@school_scoped
def get_goal_by_idempotency(school_id: str,
                            idempotency_key: str) -> Optional[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM agent_goals "
                "WHERE school_id = %s AND idempotency_key = %s",
                (school_id, idempotency_key[:128]),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return _goal_row(dict(row)) if row else None


def _insert_event(cur: Any, *, goal_id: str, school_id: str,
                  event_type: str, event_key: str,
                  run_id: Optional[str] = None,
                  status: Optional[str] = None,
                  plan_version: Optional[int] = None,
                  summary: str = "",
                  evidence_refs: Optional[list[Any]] = None,
                  payload: Optional[dict[str, Any]] = None) -> None:
    cur.execute(
        """
        INSERT INTO agent_run_events
            (event_key, goal_id, run_id, school_id, event_type, status,
             plan_version, summary, evidence_refs, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
        ON CONFLICT (goal_id, event_key) DO NOTHING
        """,
        (
            str(event_key)[:160], goal_id, run_id, school_id,
            str(event_type)[:48], status,
            int(plan_version) if plan_version is not None else None,
            _safe_text(summary, 1000),
            _json(evidence_refs or []),
            _json(payload or {}),
        ),
    )


@school_scoped
def record_event(*, school_id: str, goal_id: str, event_type: str,
                 event_key: str, run_id: Optional[str] = None,
                 status: Optional[str] = None,
                 plan_version: Optional[int] = None,
                 summary: str = "",
                 evidence_refs: Optional[list[Any]] = None,
                 payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Insert one idempotent UI event; repeat returns the existing row."""
    require_goal(school_id, goal_id)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            _insert_event(
                cur, goal_id=goal_id, school_id=school_id,
                event_type=event_type, event_key=event_key,
                run_id=run_id, status=status, plan_version=plan_version,
                summary=summary, evidence_refs=evidence_refs, payload=payload,
            )
            cur.execute(
                "SELECT * FROM agent_run_events "
                "WHERE goal_id = %s AND event_key = %s",
                (goal_id, str(event_key)[:160]),
            )
            row = cur.fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _event_row(dict(row))


@school_scoped
def list_events(school_id: str, goal_id: str, *,
                after_seq: int = 0, limit: int = 200,
                tail: bool = False) -> list[dict[str, Any]]:
    """Return safe goal events after ``after_seq``.

    ``tail=True`` returns the newest ``limit`` rows in ascending order; the
    goal snapshot uses it so a reconnect sees the terminal events even when a
    long-running goal has produced more than one page.
    """
    require_goal(school_id, goal_id)
    limit = max(1, min(int(limit), 500))
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if tail:
                cur.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM agent_run_events
                        WHERE school_id = %s AND goal_id = %s AND seq > %s
                        ORDER BY seq DESC LIMIT %s
                    ) newest
                    ORDER BY seq ASC
                    """,
                    (school_id, goal_id, max(0, int(after_seq)), limit),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM agent_run_events
                    WHERE school_id = %s AND goal_id = %s AND seq > %s
                    ORDER BY seq ASC LIMIT %s
                    """,
                    (school_id, goal_id, max(0, int(after_seq)), limit),
                )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_event_row(dict(row)) for row in rows]


@school_scoped
def latest_seq(school_id: str, goal_id: str) -> int:
    require_goal(school_id, goal_id)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM agent_run_events "
                "WHERE school_id = %s AND goal_id = %s",
                (school_id, goal_id),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return int(row[0]) if row else 0


@school_scoped
def _set_status(*, school_id: str, goal_id: str, status: str,
                actor: Optional[str] = None,
                waiting_reason: Optional[str] = None,
                wake_at: Optional[datetime] = None,
                summary: str = "",
                lease_owner: Optional[str] = None,
                expected_version: Optional[int] = None) -> dict[str, Any]:
    status = _goal_status(status)
    current = require_goal(school_id, goal_id, actor=actor)
    old = str(current["status"])
    if status != old and status not in _ALLOWED_TRANSITIONS.get(old, frozenset()):
        raise GoalError(f"cannot move goal from {old} to {status}")
    next_version = int(current["version"]) + 1
    completed = status in TERMINAL_GOAL_STATUSES
    conn = _connect()
    fence = ""
    fence_params: list[Any] = []
    if lease_owner is not None:
        fence += " AND lease_owner = %s"
        fence_params.append(str(lease_owner)[:128])
    if expected_version is not None:
        fence += " AND version = %s"
        fence_params.append(int(expected_version))
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE agent_goals
                   SET status = %s,
                       waiting_reason = %s,
                       wake_at = %s,
                       version = version + 1,
                       updated_at = NOW(),
                       active_run_id = CASE WHEN %s THEN NULL
                                            ELSE active_run_id END,
                       lease_owner = CASE WHEN %s THEN NULL
                                          ELSE lease_owner END,
                       lease_expires_at = CASE WHEN %s THEN NULL
                                               ELSE lease_expires_at END,
                       completed_at = CASE WHEN %s THEN NOW() ELSE completed_at END
                 WHERE goal_id = %s AND school_id = %s
                """
                + fence
                + " RETURNING *",
                (
                    status, _safe_text(waiting_reason, 1000) or None,
                    wake_at, completed, completed, completed, completed,
                    goal_id, school_id, *fence_params,
                ),
            )
            row = cur.fetchone()
            if row is None:
                if lease_owner is not None or expected_version is not None:
                    raise GoalError("goal lease was lost before completion")
                raise GoalNotFound(goal_id)
            if status != old:
                _insert_event(
                    cur, goal_id=goal_id, school_id=school_id,
                    event_type=("goal.completed" if completed
                                else "goal.status_changed"),
                    event_key=f"status-{next_version}-{status}",
                    status=status,
                    summary=summary or f"Goal status changed to {status}.",
                    payload={"previous_status": old},
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _goal_row(dict(row))


@school_scoped
def attach_run(*, school_id: str, goal_id: str, run_id: str,
               actor: Optional[str] = None,
               lease_owner: Optional[str] = None,
               expected_version: Optional[int] = None) -> dict[str, Any]:
    current = require_goal(school_id, goal_id, actor=actor)
    if current["status"] in TERMINAL_GOAL_STATUSES:
        raise GoalError("cannot attach a run to a terminal goal")
    fence = ""
    params: list[Any] = [run_id, goal_id, school_id]
    lease_clause = ""
    if lease_owner is not None:
        fence += " AND lease_owner = %s"
        params.append(str(lease_owner)[:128])
    else:
        # A chat-owned run takes a short lease so the durable worker cannot
        # claim the goal in the gap between run creation and attach. Chat runs
        # have bounded deadlines well below this window; a crashed chat is
        # recoverable after it expires.
        lease_clause = (
            ", lease_owner = 'chat', heartbeat_at = NOW(), "
            "lease_expires_at = NOW() + INTERVAL '15 minutes'")
    if expected_version is not None:
        fence += " AND version = %s"
        params.append(int(expected_version))
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE agent_goals
                   SET active_run_id = %s, status = 'ACTIVE',
                       waiting_reason = NULL, updated_at = NOW(),
                       version = version + 1
                """
                + lease_clause
                + """
                 WHERE goal_id = %s AND school_id = %s
                """
                + fence
                + " RETURNING *",
                tuple(params),
            )
            row = cur.fetchone()
            if row is None:
                if lease_owner is not None or expected_version is not None:
                    raise GoalError("goal lease was lost before run attach")
                raise GoalNotFound(goal_id)
            _insert_event(
                cur, goal_id=goal_id, school_id=school_id,
                event_type="goal.status_changed", event_key=f"run-{run_id}",
                run_id=run_id, status="ACTIVE",
                summary="Alan started working on the goal.",
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _goal_row(dict(row))


_RUN_TO_GOAL_STATUS = {
    "SUCCEEDED": "SUCCEEDED",
    "AWAITING_HUMAN": "WAITING_APPROVAL",
    "NEEDS_INPUT": "WAITING_INPUT",
    "CANCELLED": "CANCELLED",
    "REFUSED": "FAILED",
    "FAILED": "FAILED",
    "BUDGET_EXCEEDED": "FAILED",
}
_RETRYABLE_REFUSALS = frozenset({"MODEL_UNAVAILABLE", "MODEL_PROTOCOL"})


def _wake_limit(goal: dict[str, Any]) -> int:
    budget = goal.get("budget") if isinstance(goal, dict) else {}
    raw = (budget or {}).get("max_wakes")
    if raw is None:
        raw = os.environ.get("MSOE_ALAN_GOAL_MAX_WAKES", "20")
    try:
        return max(1, min(int(raw), 100))
    except (TypeError, ValueError):
        return 20


def _wake_retry_delay(wakes_used: int) -> int:
    """Small bounded backoff; long goals should resume, not hammer a provider."""
    return max(2, min(60, 2 ** min(max(0, wakes_used), 5)))


@school_scoped
def sync_from_run(*, school_id: str, goal_id: str, run_id: str,
                  run_status: str, answer: str = "",
                  refusal_reason: str = "",
                  refusal_code: str = "",
                  evidence_refs: Optional[list[Any]] = None,
                  plan: Optional[list[dict[str, Any]]] = None,
                  plan_version: Optional[int] = None,
                  lease_owner: Optional[str] = None,
                  expected_version: Optional[int] = None,
                  allow_retry: bool = False) -> dict[str, Any]:
    """Atomically reflect one terminal run in its goal and safe event feed.

    The run is attached, planned, status-transitioned and cleared in a single
    transaction. A failed finalization leaves the lease intact so recovery can
    retry it instead of stranding an ACTIVE goal with no runnable worker.
    Bounded model/budget failures are rescheduled until the goal's wake limit.
    """
    status_key = str(run_status).upper()
    if status_key not in _RUN_TO_GOAL_STATUS:
        raise GoalError(f"unsupported run status {run_status!r}")
    summary_text = (
        _safe_text(answer, 1000)
        or _safe_text(refusal_reason, 1000)
        or f"Goal moved to {_RUN_TO_GOAL_STATUS[status_key]}."
    )

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM agent_goals WHERE goal_id = %s AND school_id = %s "
                "FOR UPDATE",
                (goal_id, school_id),
            )
            row = cur.fetchone()
            if row is None:
                raise GoalNotFound(goal_id)
            current = dict(row)
            if (lease_owner is not None
                    and str(current.get("lease_owner") or "") != str(lease_owner)):
                raise GoalError("goal lease was lost before completion")
            if (expected_version is not None
                    and int(current.get("version") or 0) != int(expected_version)):
                raise GoalError("goal lease was lost before completion")

            old_status = str(current.get("status") or "")
            wakes_used = int(current.get("wakes_used") or 0)
            max_wakes = _wake_limit(_goal_row(current))
            retryable = bool(allow_retry) and (
                status_key == "BUDGET_EXCEEDED"
                or str(refusal_code).upper() in _RETRYABLE_REFUSALS
            )
            wake_at = None
            waiting_reason = None
            if retryable and wakes_used + 1 < max_wakes:
                goal_status = "ACTIVE"
                delay = _wake_retry_delay(wakes_used)
                wake_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                summary_text = (
                    "Alan paused after a bounded wake and will resume from "
                    f"its checkpoint in {delay}s."
                )
                waiting_reason = (
                    "A bounded wake ended before completion; Alan will resume "
                    "from its checkpoint."
                )
            else:
                goal_status = _RUN_TO_GOAL_STATUS[status_key]
            if (goal_status != old_status
                    and goal_status not in _ALLOWED_TRANSITIONS.get(
                        old_status, frozenset())):
                raise GoalError(
                    f"cannot move goal from {old_status} to {goal_status}")
            if goal_status == "WAITING_INPUT":
                waiting_reason = refusal_reason or "Alan needs one detail."
            elif goal_status == "WAITING_APPROVAL":
                waiting_reason = (
                    refusal_reason or "Waiting for a named human decision.")
            elif goal_status == "WAITING_EVENT":
                waiting_reason = "Waiting for a committed school event."
            completed = goal_status in TERMINAL_GOAL_STATUSES
            next_version = int(current.get("version") or 0) + 1
            cur.execute(
                """
                UPDATE agent_goals
                   SET status = %s,
                       waiting_reason = %s,
                       wake_at = %s,
                       active_run_id = NULL,
                       lease_owner = NULL,
                       lease_expires_at = NULL,
                       current_plan = COALESCE(%s::jsonb, current_plan),
                       plan_version = COALESCE(%s, plan_version),
                       wakes_used = wakes_used + 1,
                       version = version + 1,
                       updated_at = NOW(),
                       completed_at = CASE WHEN %s THEN NOW()
                                           ELSE completed_at END
                 WHERE goal_id = %s AND school_id = %s AND version = %s
                 RETURNING *
                """,
                (
                    goal_status,
                    _safe_text(waiting_reason, 1000) or None,
                    wake_at,
                    None if plan is None else _json(plan),
                    int(plan_version) if plan_version is not None else None,
                    completed,
                    goal_id, school_id, int(current.get("version") or 0),
                ),
            )
            updated_row = cur.fetchone()
            if updated_row is None:
                raise GoalError("goal changed while the run was finalizing")
            event_type = (
                "goal.completed" if completed
                else "goal.waiting" if goal_status in WAITING_GOAL_STATUSES
                else "goal.status_changed"
            )
            _insert_event(
                cur, goal_id=goal_id, school_id=school_id,
                event_type=event_type,
                event_key=f"run-{run_id}-{status_key}-{next_version}",
                run_id=run_id, status=goal_status,
                plan_version=plan_version,
                summary=summary_text,
                evidence_refs=evidence_refs,
                payload={
                    "run_status": status_key,
                    "refusal_code": refusal_code or None,
                    "previous_status": old_status,
                    "wakes_used": wakes_used + 1,
                    "max_wakes": max_wakes,
                },
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return require_goal(school_id, goal_id)


@school_scoped
def pause(school_id: str, goal_id: str, actor: str) -> dict[str, Any]:
    return _set_status(
        school_id=school_id, goal_id=goal_id, status="PAUSED", actor=actor,
        waiting_reason="Paused by the user.", summary="Goal paused.")


@school_scoped
def resume(school_id: str, goal_id: str, actor: str) -> dict[str, Any]:
    return _set_status(
        school_id=school_id, goal_id=goal_id, status="ACTIVE", actor=actor,
        summary="Goal resumed.")


@school_scoped
def answer_goal(school_id: str, goal_id: str, actor: str,
                answer: str) -> dict[str, Any]:
    """Persist a clarification and make the goal claimable again.

    The worker appends the clarification to the goal prompt on the next wake;
    it never treats a model question as a completed answer.
    """
    clean = _safe_text(answer, 4000)
    if not clean:
        raise GoalError("clarification answer is empty")
    current = require_goal(school_id, goal_id, actor=actor)
    if current["status"] in TERMINAL_GOAL_STATUSES:
        raise GoalError("cannot answer a terminal goal")
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE agent_goals
                   SET clarification = CASE
                         WHEN clarification IS NULL OR clarification = ''
                         THEN %s ELSE clarification || E'\\n' || %s END,
                       status = 'ACTIVE', waiting_reason = NULL,
                       wake_at = NOW(), updated_at = NOW(), version = version + 1
                 WHERE goal_id = %s AND school_id = %s AND actor = %s
                RETURNING *
                """,
                (clean, clean, goal_id, school_id, actor),
            )
            row = cur.fetchone()
            if row is None:
                raise GoalNotFound(goal_id)
            _insert_event(
                cur, goal_id=goal_id, school_id=school_id,
                event_type="goal.status_changed",
                event_key=f"clarification-{row['version']}",
                status="ACTIVE",
                summary="Clarification received; goal resumed.",
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _goal_row(dict(row))


@school_scoped
def cancel(school_id: str, goal_id: str, actor: str) -> dict[str, Any]:
    return _set_status(
        school_id=school_id, goal_id=goal_id, status="CANCELLED", actor=actor,
        waiting_reason="Cancelled by the user.", summary="Goal cancelled.")


@school_scoped
def home(school_id: str, actor: str) -> dict[str, Any]:
    """Lightweight command-center payload; no card-heavy aggregate."""
    goals = list_goals(school_id, actor=actor, limit=50)
    counts: dict[str, int] = {}
    for goal in goals:
        counts[goal["status"]] = counts.get(goal["status"], 0) + 1
    active = [g for g in goals
              if g["status"] in {"ACTIVE", "PAUSED", "SCHEDULED"}]
    waiting = [g for g in goals if g["status"] in WAITING_GOAL_STATUSES]
    recent = goals[:10]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM agent_events "
                "WHERE school_id = %s "
                "AND status <> 'IGNORED' "
                "AND occurred_at >= NOW() - INTERVAL '7 days'",
                (school_id,),
            )
            pulse_count = int((cur.fetchone() or [0])[0] or 0)
    finally:
        conn.close()
    return {
        "status": "OK",
        "school_id": school_id,
        "active_goals": active,
        "waiting_goals": waiting,
        "recent_goals": recent,
        "needs_you": len(waiting),
        "pulse_count": pulse_count,
        "counts": counts,
    }


@school_scoped
def attach_thread(school_id: str, goal_id: str, thread_id: str) -> dict[str, Any]:
    """Attach a workspace thread to a goal created outside the chat path."""
    current = require_goal(school_id, goal_id)
    if current.get("thread_id") == thread_id:
        return current
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "UPDATE agent_goals SET thread_id = %s, updated_at = NOW() "
                "WHERE school_id = %s AND goal_id = %s RETURNING *",
                (thread_id, school_id, goal_id),
            )
            row = cur.fetchone()
            if row is None:
                raise GoalNotFound(goal_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _goal_row(dict(row))


@school_scoped
def load_execution_identity(school_id: str, goal_id: str) -> dict[str, Any]:
    """Return the stored identity, intersected with the role's current grants.

    Goals do not become a privilege-escalation store: a role revoked after the
    goal was created cannot keep its old tools on resume.
    """
    goal = require_goal(school_id, goal_id)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT actor, session_role, permissions FROM agent_goals "
                "WHERE goal_id = %s AND school_id = %s",
                (goal_id, school_id),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise GoalNotFound(goal_id)
    role = str(row.get("session_role") or "service")
    current = frozenset(auth_gibbon.permissions_for_role(role))
    stored = row.get("permissions") or []
    if not isinstance(stored, list):
        stored = []
    permissions = frozenset(str(item) for item in stored) & current
    return {
        "goal_id": goal_id,
        "school_id": school_id,
        "actor": str(row.get("actor") or goal.get("actor") or "service"),
        "role": role,
        "permissions": permissions,
    }


@school_scoped
def claim_next_goal(worker_id: str, lease_seconds: int = 90,
                    school_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Atomically claim one due ACTIVE goal with no active run.

    ``school_id=None`` claims across schools on the system connection
    (claim only; the lease-event insert stays in the claim transaction).
    With a school_id the decorator scopes the claim connection to that
    tenant. DurableWorker scopes execution to the claimed goal's school.
    """
    _ensure()
    scope = " AND g.school_id = %s" if school_id else ""
    try:
        concurrency = max(1, min(int(os.environ.get(
            "MSOE_ALAN_WORKER_CONCURRENCY", "2")), 16))
    except (TypeError, ValueError):
        concurrency = 2
    params: list[Any] = [
        str(worker_id)[:128], max(5, int(lease_seconds)), concurrency,
    ]
    if school_id:
        params.append(school_id)
    conn = system_connect() if not school_id else _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE agent_goals
                   SET status = 'ACTIVE',
                       lease_owner = %s,
                       lease_expires_at = NOW() + (%s * INTERVAL '1 second'),
                       heartbeat_at = NOW(),
                       updated_at = NOW(),
                       version = version + 1
                 WHERE goal_id = (
                     SELECT g.goal_id FROM agent_goals g
                      WHERE g.status IN ('ACTIVE', 'SCHEDULED')
                        AND g.active_run_id IS NULL
                        AND (g.wake_at IS NULL OR g.wake_at <= NOW())
                        AND (g.lease_expires_at IS NULL OR g.lease_expires_at < NOW())
                        AND (
                            SELECT COUNT(*) FROM agent_goals busy
                             WHERE busy.school_id = g.school_id
                               AND busy.goal_id <> g.goal_id
                               AND busy.status IN ('ACTIVE', 'SCHEDULED')
                               AND (busy.active_run_id IS NOT NULL
                                    OR (busy.lease_owner IS NOT NULL
                                        AND busy.lease_expires_at > NOW()))
                        ) < %s
                        {scope}
                      ORDER BY g.updated_at ASC
                      FOR UPDATE SKIP LOCKED
                      LIMIT 1
                 )
                RETURNING *
                """,
                tuple(params),
            )
            row = cur.fetchone()
            if row is not None:
                _insert_event(
                    cur, goal_id=row["goal_id"], school_id=row["school_id"],
                    event_type="goal.status_changed",
                    event_key=f"lease-{row['version']}",
                    status="ACTIVE",
                    summary="Durable worker claimed the goal.",
                    payload={"worker": str(worker_id)[:128]},
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _goal_row(dict(row)) if row else None


@school_scoped
def heartbeat_goal(school_id: str, goal_id: str, worker_id: str,
                   lease_seconds: int = 90) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE agent_goals
                   SET heartbeat_at = NOW(),
                       lease_expires_at = NOW() + (%s * INTERVAL '1 second')
                 WHERE school_id = %s AND goal_id = %s
                   AND lease_owner = %s AND status = 'ACTIVE'
                """,
                (max(5, int(lease_seconds)), school_id, goal_id, worker_id),
            )
            changed = cur.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@school_scoped
def release_goal(school_id: str, goal_id: str, worker_id: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE agent_goals
                   SET lease_owner = NULL, lease_expires_at = NULL,
                       updated_at = NOW()
                 WHERE school_id = %s AND goal_id = %s AND lease_owner = %s
                """,
                (school_id, goal_id, worker_id),
            )
            changed = cur.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@school_scoped
def recover_expired_goals(worker_id: str,
                          limit: int = 10,
                          school_id: Optional[str] = None
                          ) -> list[dict[str, Any]]:
    """Clear an expired lease and make the goal claimable again.

    The caller receives the old active run ids so it can cancel a stranded run
    before starting another one on the same thread. ``school_id=None``
    recovers across schools on the system connection (recovery/claim
    only; the lease-event inserts stay in the recovery transaction).
    """
    _ensure()
    scope = " AND school_id = %s" if school_id else ""
    params: list[Any] = []
    if school_id:
        params.append(str(school_id)[:64])
    params.append(max(1, min(int(limit), 50)))
    conn = system_connect() if not school_id else _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                SELECT * FROM agent_goals
                 WHERE status = 'ACTIVE'
                   AND lease_owner IS NOT NULL
                   AND (
                       (lease_expires_at IS NOT NULL
                        AND lease_expires_at < NOW())
                       OR
                       (active_run_id IS NOT NULL
                        AND (lease_expires_at IS NULL
                             OR lease_expires_at < NOW()))
                   )
                   {scope}
                 ORDER BY updated_at ASC
                 FOR UPDATE SKIP LOCKED
                 LIMIT %s
                """,
                tuple(params),
            )
            rows = [dict(row) for row in cur.fetchall()]
            for row in rows:
                cur.execute(
                    """
                    UPDATE agent_goals
                       SET lease_owner = NULL, lease_expires_at = NULL,
                           active_run_id = NULL, updated_at = NOW(),
                           version = version + 1
                     WHERE school_id = %s AND goal_id = %s
                    """,
                    (row["school_id"], row["goal_id"]),
                )
                _insert_event(
                    cur, goal_id=row["goal_id"], school_id=row["school_id"],
                    event_type="goal.status_changed",
                    event_key=f"lease-recovered-{row['version'] + 1}",
                    status="ACTIVE",
                    summary="Recovered an expired worker lease.",
                    payload={"worker": str(worker_id)[:128],
                             "old_run_id": row.get("active_run_id")},
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return [_goal_row(row) for row in rows]


@school_scoped
def find_related_active_goal(
    school_id: str, *, source: str,
    window_seconds: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Find a live goal that should absorb a new event from the same source.

    Linking is intentionally conservative: same tenant, same source, recently
    updated, and not already terminal. A missing match creates a fresh goal.
    """
    _ensure()
    if window_seconds is None:
        try:
            window_seconds = int(os.environ.get(
                "MSOE_ALAN_EVENT_LINK_WINDOW_S", "900"))
        except (TypeError, ValueError):
            window_seconds = 900
    window_seconds = max(0, min(int(window_seconds), 86400))
    if window_seconds == 0:
        return None
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT * FROM agent_goals
                 WHERE school_id = %s
                   AND status IN ('ACTIVE', 'WAITING_INPUT',
                                  'WAITING_APPROVAL', 'WAITING_EVENT',
                                  'SCHEDULED', 'PAUSED')
                   AND budget ->> 'source' = %s
                   AND updated_at >= NOW() - (%s * INTERVAL '1 second')
                 ORDER BY updated_at DESC
                 LIMIT 1
                """,
                (school_id, str(source)[:32], window_seconds),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return _goal_row(dict(row)) if row else None


@school_scoped
def link_event_to_goal(*, school_id: str, goal_id: str, event_id: int,
                       source: str, event_type: str) -> bool:
    """Attach an event to a live goal exactly once.

    The link is visible in the goal feed. A goal parked in ``WAITING_EVENT``
    wakes; any other live state keeps its current lifecycle and only records
    the link. Nothing here runs a model or writes a school record.
    """
    _ensure()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT status FROM agent_goals "
                "WHERE school_id = %s AND goal_id = %s FOR UPDATE",
                (school_id, goal_id),
            )
            row = cur.fetchone()
            if row is None:
                conn.rollback()
                return False
            status = str(row.get("status") or "")
            cur.execute(
                """
                INSERT INTO agent_run_events
                    (event_key, goal_id, run_id, school_id, event_type,
                     summary, evidence_refs, payload)
                VALUES (%s, %s, NULL, %s, 'event.linked', %s, '[]'::jsonb,
                        %s::jsonb)
                ON CONFLICT (goal_id, event_key) DO NOTHING
                """,
                (
                    f"event-{int(event_id)}", goal_id, school_id,
                    "A related school event was linked to this goal.",
                    _json({"event_id": int(event_id),
                           "source": str(source)[:32],
                           "event_type": str(event_type)[:48]}),
                ),
            )
            if status == "WAITING_EVENT":
                cur.execute(
                    "UPDATE agent_goals SET status = 'ACTIVE', "
                    "waiting_reason = NULL, wake_at = NOW(), "
                    "updated_at = NOW(), version = version + 1 "
                    "WHERE school_id = %s AND goal_id = %s AND status = "
                    "'WAITING_EVENT' RETURNING version",
                    (school_id, goal_id),
                )
                updated = cur.fetchone()
                if updated is not None:
                    _insert_event(
                        cur, goal_id=goal_id, school_id=school_id,
                        event_type="goal.status_changed",
                        event_key=f"event-wake-{int(event_id)}",
                        status="ACTIVE",
                        summary="A relevant school event woke this goal.",
                        payload={"event_id": int(event_id),
                                 "source": str(source)[:32]},
                    )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@school_scoped
def _pulse_rows(school_id: str, limit: int,
                event_id: Optional[int] = None) -> list[dict[str, Any]]:
    """Read the safe event feed; the payload never leaves this module.

    ``payload`` is selected only so :mod:`alan.plain_language` can turn an
    urgent clinic visit into an urgent sentence.  The result rows below carry
    derived fields, never the payload itself.
    """
    _ensure()
    scope = " AND e.event_id = %s" if event_id is not None else ""
    params: list[Any] = [school_id]
    if event_id is not None:
        params.append(int(event_id))
    params.append(max(1, min(int(limit), 200)))
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                SELECT e.event_id, e.source, e.event_type, e.occurred_at,
                       e.status, e.attempts, e.processed_at, e.payload,
                       g.goal_id, g.status AS goal_status,
                       g.waiting_reason,
                       r.run_id, r.status AS run_status, r.outcome,
                       (
                           SELECT er.evidence_refs
                             FROM agent_run_events er
                            WHERE er.goal_id = g.goal_id
                              AND er.school_id = e.school_id
                              AND jsonb_array_length(er.evidence_refs) > 0
                            ORDER BY er.seq DESC
                            LIMIT 1
                       ) AS evidence_refs
                  FROM agent_events e
                  LEFT JOIN LATERAL (
                      SELECT goal_id, status, waiting_reason
                        FROM agent_goals
                       WHERE school_id = e.school_id
                         AND budget ->> 'event_id' = e.event_id::text
                       ORDER BY created_at DESC
                       LIMIT 1
                  ) g ON TRUE
                  LEFT JOIN LATERAL (
                      SELECT run_id, status, outcome
                        FROM agent_runs
                       WHERE school_id = e.school_id
                         AND goal_id = g.goal_id
                       ORDER BY started_at DESC
                       LIMIT 1
                  ) r ON TRUE
                 WHERE e.school_id = %s{scope}
                 ORDER BY e.occurred_at DESC, e.event_id DESC
                 LIMIT %s
                """,
                tuple(params),
            )
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _pulse_result(row: dict[str, Any]) -> dict[str, Any]:
    outcome = row.get("outcome") if isinstance(row.get("outcome"), dict) else {}
    evidence_refs = row.get("evidence_refs")
    if not isinstance(evidence_refs, list):
        evidence_refs = []
    reaction = None
    if row.get("goal_id"):
        reaction = {
            "summary": _safe_text(outcome.get("answer") or "", 600),
            "findings_count": len(outcome.get("findings") or []),
            "recommendations_count": len(
                outcome.get("recommendations") or []),
            "evidence_refs": evidence_refs[:40],
            "artifact_ids": [
                str(item) for item in (
                    outcome.get("artifact_ids") or [])[:20]
                if isinstance(item, (str, int))
            ],
            "proposal_ids": [
                str(item) for item in (
                    outcome.get("proposal_ids") or [])[:20]
                if isinstance(item, (str, int))
            ],
            "waiting_reason": _safe_text(
                row.get("waiting_reason") or "", 300) or None,
        }
    described = plain_language.describe(
        row.get("source") or "", row.get("event_type") or "",
        row.get("payload") or {})
    return {
        "event_id": int(row["event_id"]),
        "source": row["source"],
        "event_type": row["event_type"],
        "headline": described["headline"],
        "detail": described["detail"],
        "domain": described["domain"],
        "tone": described["tone"],
        "occurred_at": _iso(row["occurred_at"]),
        "status": row["status"],
        "attempts": int(row["attempts"] or 0),
        "processed_at": _iso(row["processed_at"]),
        "goal_id": row.get("goal_id"),
        "goal_status": row.get("goal_status"),
        "run_id": row.get("run_id"),
        "run_status": row.get("run_status"),
        "reaction": reaction,
    }


@school_scoped
def list_pulse(school_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Safe proactive-event feed. Raw payloads are never returned."""
    return [_pulse_result(row) for row in _pulse_rows(school_id, limit)]


@school_scoped
def get_pulse_event(school_id: str,
                    event_id: int) -> Optional[dict[str, Any]]:
    """One safe feed row, scoped to the tenant, or ``None``."""
    rows = _pulse_rows(school_id, 1, event_id=int(event_id))
    return _pulse_result(rows[0]) if rows else None


__all__ = [
    "GOAL_STATUSES",
    "GoalError",
    "GoalNotFound",
    "TERMINAL_GOAL_STATUSES",
    "WAITING_GOAL_STATUSES",
    "attach_run",
    "cancel",
    "create_goal",
    "get_goal",
    "get_goal_by_idempotency",
    "get_pulse_event",
    "home",
    "latest_seq",
    "list_events",
    "list_goals",
    "list_pulse",
    "pause",
    "record_event",
    "require_goal",
    "resume",
    "sync_from_run",
]
