"""PostgreSQL persistence for AgentRun traces (agent_runs / agent_steps)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import date, datetime
from typing import Any, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

import audit_log
import pii_guard

try:  # imported as a package (normal case)
    from .policy import (
        REFUSAL_CODES,
        REFUSAL_NO_EVIDENCE,
        verify_evidence_and_numbers,
    )
except ImportError:  # pragma: no cover - direct module import
    from agent.policy import (  # type: ignore[no-redef]
        REFUSAL_CODES,
        REFUSAL_NO_EVIDENCE,
        verify_evidence_and_numbers,
    )

from db_config import apply_tenant_to_connection, pg_connect

PG_CONNECT_TIMEOUT = 5

AGENT_DDL = """
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id         VARCHAR(24)  PRIMARY KEY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    actor          VARCHAR(128) NOT NULL,
    session_role   VARCHAR(32)  NOT NULL DEFAULT 'service',
    goal           TEXT         NOT NULL,
    goal_digest    VARCHAR(64)  NOT NULL,
    intent         VARCHAR(48),
    status         VARCHAR(24)  NOT NULL DEFAULT 'PLANNING'
                   CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                                     'SUCCEEDED','REFUSED','BUDGET_EXCEEDED',
                                     'FAILED','CANCELLED','NEEDS_INPUT')),
    plan           JSONB        NOT NULL DEFAULT '[]',
    plan_version   SMALLINT     NOT NULL DEFAULT 1,
    outcome        JSONB,
    refusal_code   VARCHAR(48),
    refusal_reason TEXT,
    steps_used     SMALLINT     NOT NULL DEFAULT 0,
    max_steps      SMALLINT     NOT NULL DEFAULT 8,
    llm_calls      SMALLINT     NOT NULL DEFAULT 0,
    max_llm_calls  SMALLINT     NOT NULL DEFAULT 6,
    deadline_at    TIMESTAMPTZ,
    thread_id      VARCHAR(24),
    parent_run_id  VARCHAR(24),
    agent_name     VARCHAR(32),
    started_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at       TIMESTAMPTZ
);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS thread_id VARCHAR(24);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS parent_run_id VARCHAR(24);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS agent_name VARCHAR(32);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS goal_id VARCHAR(24);
CREATE INDEX IF NOT EXISTS idx_agent_runs_goal
    ON agent_runs (school_id, goal_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_school  ON agent_runs (school_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_parent  ON agent_runs (parent_run_id, started_at ASC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status  ON agent_runs (status);
CREATE INDEX IF NOT EXISTS idx_agent_runs_digest  ON agent_runs (school_id, goal_digest);

-- Widen the run status CHECK for the Alan Brain clarification state.
-- A CHECK cannot be altered in place in PostgreSQL, so this drops and re-adds
-- the same constraint. It rewrites no rows and only admits one new value; the
-- fresh-install CREATE TABLE above already includes NEEDS_INPUT.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_runs'::regclass
          AND conname = 'agent_runs_status_check'
          AND pg_get_constraintdef(oid) NOT LIKE '%NEEDS_INPUT%'
    ) THEN
        ALTER TABLE agent_runs DROP CONSTRAINT IF EXISTS agent_runs_status_check;
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_status_check
            CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                             'SUCCEEDED','REFUSED','BUDGET_EXCEEDED',
                             'FAILED','CANCELLED','NEEDS_INPUT'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS agent_steps (
    step_id      BIGSERIAL    PRIMARY KEY,
    run_id       VARCHAR(24)  NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
    school_id    VARCHAR(64)  NOT NULL DEFAULT 'default',
    step_no      SMALLINT     NOT NULL,
    phase        VARCHAR(16)  NOT NULL DEFAULT 'ACT'
                 CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE',
                                  'PROPOSE','ROUTE','SUBAGENT','SYNTHESIS',
                                  'ARTIFACT','MEMORY')),
    tool         VARCHAR(64),
    args         JSONB        NOT NULL DEFAULT '{}',
    args_digest  VARCHAR(64),
    status       VARCHAR(24)  NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','EXECUTED','REJECTED','REFUSED',
                                   'PROPOSED','ERROR','SKIPPED')),
    observation  JSONB,
    evidence     JSONB        NOT NULL DEFAULT '[]',
    error_code   VARCHAR(48),
    error_detail TEXT,
    approval_id  VARCHAR(16),
    outbox_id    BIGINT,
    duration_ms  INTEGER,
    started_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_steps_run_step_uidx ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_run    ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_school ON agent_steps (school_id, started_at DESC);

-- Widen the phase CHECK for the Alan Brain phases (subagent dispatch and
-- synthesis). A CHECK cannot be altered in place, so this swaps the same
-- constraint; no row and no column is dropped.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_steps'::regclass
          AND conname = 'agent_steps_phase_check'
          AND pg_get_constraintdef(oid) LIKE '%SYNTHESIS%'
    ) THEN
        ALTER TABLE agent_steps DROP CONSTRAINT IF EXISTS agent_steps_phase_check;
        ALTER TABLE agent_steps ADD CONSTRAINT agent_steps_phase_check
            CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE',
                             'PROPOSE','ROUTE','SUBAGENT','SYNTHESIS',
                             'ARTIFACT','MEMORY'));
    END IF;
END $$;
"""

_DATETIME_KEYS = ("started_at", "ended_at", "deadline_at")

# One connection per worker thread: a 17-row trace used to open 17 connections,
# which dominated the demo's wall-clock. `close_thread_connection()` is called
# when a run finishes so an idle pool is never retained.
_TRACE_LOCAL = threading.local()
_SCHEMA_READY = False


def _discard(conn) -> None:
    """Drop a dead connection so the next call reconnects once."""
    if getattr(_TRACE_LOCAL, "conn", None) is conn:
        _TRACE_LOCAL.conn = None
    try:
        conn.close()
    except Exception:
        pass


def _connect():
    conn = getattr(_TRACE_LOCAL, "conn", None)
    if conn is not None and not getattr(conn, "closed", True):
        # Thread-local connection reused across tenants: re-stamp the
        # tenant GUC on every acquisition (Phase C), never inherit the
        # previous school's session setting.
        apply_tenant_to_connection(conn)
        return conn
    if conn is not None:
        _discard(conn)
    conn = pg_connect()
    _TRACE_LOCAL.conn = conn
    return conn


def _release(conn) -> None:
    """End the open transaction but keep the thread-local connection.

    A managed database can restart under the app (the judge demo saw exactly
    that). The socket then looks open until an operation fails, so a commit
    here can raise ``InterfaceError`` and, worse, leave the dead connection in
    the thread-local slot for every later call. Discarding on failure is what
    turns "one failed step" into "one failed step" instead of a retry loop that
    can never recover.
    """
    try:
        status = conn.info.transaction_status
        if status == psycopg2.extensions.TRANSACTION_STATUS_INERROR:
            conn.rollback()
        elif status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
            conn.commit()
    except Exception:
        _discard(conn)


def close_thread_connection() -> None:
    conn = getattr(_TRACE_LOCAL, "conn", None)
    _TRACE_LOCAL.conn = None
    if conn is not None and not getattr(conn, "closed", True):
        try:
            _release(conn)
        except Exception:
            pass


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, default=str)


def _iso(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _insert_goal_event(cur: Any, *, run_id: str, school_id: str,
                       event_type: str, event_key: str,
                       summary: str = "",
                       evidence: Optional[list[dict[str, Any]]] = None,
                       plan_version: Optional[int] = None,
                       payload: Optional[dict[str, Any]] = None) -> None:
    """Mirror a safe run activity into the goal event feed when one exists.

    The trace remains usable without the durable-goal schema (older installs
    and focused unit tests).  The event insert shares the trace transaction so
    the UI can never show an observation that was not persisted.
    """
    cur.execute(
        "SELECT goal_id FROM agent_runs WHERE run_id = %s AND school_id = %s",
        (run_id, school_id),
    )
    run_row = cur.fetchone()
    goal_id = (run_row or {}).get("goal_id") if run_row else None
    if not goal_id:
        return
    cur.execute("SELECT to_regclass('agent_run_events') AS table_name")
    table_row = cur.fetchone()
    if not (table_row or {}).get("table_name"):
        return
    refs = [
        str(item.get("id"))
        for item in (evidence or [])
        if isinstance(item, dict) and item.get("id")
    ]
    cur.execute(
        """
        INSERT INTO agent_run_events
            (event_key, goal_id, run_id, school_id, event_type,
             plan_version, summary, evidence_refs, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
        ON CONFLICT (goal_id, event_key) DO NOTHING
        """,
        (
            str(event_key)[:160], goal_id, run_id, school_id,
            str(event_type)[:48], plan_version,
            pii_guard.redact_free_text(summary or "")[0][:1000],
            _json(refs), _json(payload or {}),
        ),
    )


def _row_to_run(row: dict[str, Any]) -> dict[str, Any]:
    run = dict(row)
    for key in _DATETIME_KEYS:
        run[key] = _iso(run.get(key))
    return run


def _row_to_step(row: dict[str, Any]) -> dict[str, Any]:
    step = dict(row)
    for key in ("started_at", "ended_at"):
        step[key] = _iso(step.get(key))
    return step


def ensure_schema() -> None:
    """Create agent_runs / agent_steps idempotently (once per process)."""
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(AGENT_DDL)
        conn.commit()
        _SCHEMA_READY = True
    finally:
        _release(conn)


def load_goal_resume_state(school_id: str, goal_id: str,
                           limit: int = 40) -> dict[str, Any]:
    """Return bounded observations from prior runs of the same goal.

    Durable Cowork wakes must not restart an investigation blind.  The trace is
    the checkpoint: every executed/rejected ACT step already carries the safe
    observation, evidence and argument digest needed by the next model turn.
    Evidence IDs are accumulated so a resumed run can still verify claims that
    were grounded before a restart.
    """
    ensure_schema()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT s.run_id, s.step_no, s.tool, s.args_digest, s.status,
                       s.observation, s.evidence, s.error_code,
                       s.approval_id, s.outbox_id, r.started_at
                  FROM agent_steps s
                  JOIN agent_runs r ON r.run_id = s.run_id
                 WHERE r.school_id = %s AND r.goal_id = %s
                   AND s.phase = 'ACT'
                 ORDER BY r.started_at DESC, s.step_no DESC
                 LIMIT %s
                """,
                (school_id, goal_id, max(1, min(int(limit), 100))),
            )
            rows = [dict(row) for row in cur.fetchall()]
    finally:
        _release(conn)

    rows.reverse()
    history: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    seen_calls: set[tuple[str, str]] = set()
    evidence_seen: set[str] = set()
    last_run_id = ""
    for row in rows:
        tool = str(row.get("tool") or "")
        if not tool:
            continue
        digest = str(row.get("args_digest") or "")
        if digest:
            seen_calls.add((tool, digest))
        status = str(row.get("status") or "")
        if status not in {"EXECUTED", "REFUSED", "ERROR", "REJECTED"}:
            continue
        history.append({
            "step_no": int(row.get("step_no") or 0),
            "tool": tool,
            "status": status,
            "observation": row.get("observation") or {},
            "evidence": row.get("evidence") or [],
            "error_code": row.get("error_code"),
        })
        for item in row.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            identifier = str(item.get("id") or "")
            if identifier and identifier not in evidence_seen:
                evidence_seen.add(identifier)
                evidence.append(item)
        last_run_id = str(row.get("run_id") or last_run_id)
    return {
        "history": history,
        "evidence": evidence,
        "seen_calls": seen_calls,
        "last_run_id": last_run_id or None,
        "steps_replayed": len(history),
    }


def goal_digest(goal: str, idempotency_key: Optional[str] = None) -> str:
    if idempotency_key:
        material = f"ik:{idempotency_key}".encode("utf-8")
    else:
        material = (goal or "").strip().encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:24]


def find_by_key(school_id: str,
                idempotency_key: Optional[str]) -> Optional[dict[str, Any]]:
    if not idempotency_key:
        return None
    digest = goal_digest("", idempotency_key)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT run_id FROM agent_runs "
                "WHERE school_id = %s AND goal_digest = %s "
                "ORDER BY started_at DESC LIMIT 1",
                (school_id, digest),
            )
            row = cur.fetchone()
    finally:
        _release(conn)
    if not row:
        return None
    return get_run(row["run_id"])


def start_run(run_id: str, school_id: str, actor: str, session_role: str,
              goal: str, goal_digest: str, intent: str,
              max_steps: int = 8, max_llm_calls: int = 6,
              deadline_s: float = 20.0,
              thread_id: Optional[str] = None,
              parent_run_id: Optional[str] = None,
              agent_name: Optional[str] = None,
              goal_id: Optional[str] = None) -> dict[str, Any]:
    if os.environ.get("MSOE_AGENT_SCRUB_GOAL", "on").lower() not in {"off", "0", "false"}:
        goal = pii_guard.redact_free_text(goal)[0]

    ensure_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_runs "
                "(run_id, school_id, actor, session_role, goal, goal_digest, "
                " intent, status, max_steps, max_llm_calls, deadline_at, "
                " thread_id, parent_run_id, agent_name, goal_id) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'PLANNING', %s, %s, "
                "        NOW() + %s * INTERVAL '1 second', %s, %s, %s, %s) "
                "ON CONFLICT (run_id) DO NOTHING",
                (run_id, school_id, actor, session_role, goal, goal_digest,
                 intent, max_steps, max_llm_calls, deadline_s, thread_id,
                 parent_run_id, agent_name, goal_id),
            )
        conn.commit()
    finally:
        _release(conn)
    return get_run(run_id) or {}


def record_plan(run_id: str, plan: list[dict[str, Any]],
                intent: Optional[str] = None, plan_version: int = 1,
                llm_calls_inc: int = 0) -> None:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE agent_runs SET plan = %s::jsonb, status = 'RUNNING', "
                "intent = COALESCE(%s, intent), plan_version = %s, "
                "llm_calls = llm_calls + %s WHERE run_id = %s "
                "RETURNING school_id, goal_id",
                (_json(plan), intent, plan_version, llm_calls_inc, run_id),
            )
            row = cur.fetchone()
            if row is None:
                raise LookupError(f"unknown run_id {run_id!r}")
            if row.get("goal_id"):
                school_id = str(row.get("school_id") or "default")
                # The goal row is what a reload reads. Keep it current at every
                # plan/status turn, not only when the run finishes.
                cur.execute(
                    "UPDATE agent_goals SET current_plan=%s::jsonb, "
                    "plan_version=%s, updated_at=NOW(), version=version+1 "
                    "WHERE goal_id=%s AND school_id=%s",
                    (_json(plan or []), int(plan_version),
                     row.get("goal_id"), school_id),
                )
                digest = hashlib.sha256(
                    json.dumps(plan or [], sort_keys=True,
                               default=str).encode("utf-8")
                ).hexdigest()[:10]
                _insert_goal_event(
                    cur, run_id=run_id,
                    school_id=school_id,
                    event_type=("plan.created" if int(plan_version) <= 1
                                else "plan.revised"),
                    # A status-only plan update keeps the same version, so the
                    # event key must include the content or the UI would never
                    # see the later task states.
                    event_key=f"plan-{run_id}-{int(plan_version)}-{digest}",
                    summary=("Alan created the plan."
                             if int(plan_version) <= 1
                             else f"Alan revised the plan to v{int(plan_version)}."),
                    plan_version=int(plan_version),
                    payload={"task_count": len(plan or []),
                             "plan": plan or []},
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)


def record_step(run_id: str, school_id: str, step_no: int, phase: str,
                tool: Optional[str], args: dict[str, Any],
                args_digest: Optional[str], status: str,
                observation: Optional[dict[str, Any]] = None,
                evidence: Optional[list[dict[str, Any]]] = None,
                error_code: Optional[str] = None,
                error_detail: Optional[str] = None,
                approval_id: Optional[str] = None,
                outbox_id: Optional[int] = None,
                duration_ms: int = 0,
                llm_calls_inc: int = 0,
                budget_used: Optional[int] = None) -> dict[str, Any]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if error_detail:
                error_detail = pii_guard.redact_free_text(str(error_detail))[0][:1000]
            cur.execute(
                "INSERT INTO agent_steps "
                "(run_id, school_id, step_no, phase, tool, args, args_digest, "
                " status, observation, evidence, error_code, error_detail, "
                " approval_id, outbox_id, duration_ms, ended_at) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, "
                "        %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, NOW()) "
                "ON CONFLICT (run_id, step_no) DO UPDATE SET "
                "  phase = EXCLUDED.phase, tool = EXCLUDED.tool, "
                "  args = EXCLUDED.args, args_digest = EXCLUDED.args_digest, "
                "  status = EXCLUDED.status, observation = EXCLUDED.observation, "
                "  evidence = EXCLUDED.evidence, error_code = EXCLUDED.error_code, "
                "  error_detail = EXCLUDED.error_detail, "
                "  approval_id = EXCLUDED.approval_id, outbox_id = EXCLUDED.outbox_id, "
                "  duration_ms = EXCLUDED.duration_ms, ended_at = NOW() "
                "RETURNING *",
                (
                    run_id, school_id, step_no, phase, tool, _json(args),
                    args_digest, status,
                    None if observation is None else _json(observation),
                    _json(evidence if evidence is not None else []),
                    error_code, error_detail, approval_id, outbox_id, duration_ms,
                ),
            )
            row = cur.fetchone()
            # ``steps_used`` counts tool executions (ACT), not the narrative
            # OBSERVE/VERIFY rows that accompany them. Only an ACT call (or an
            # explicit budget value) advances the counter.
            if budget_used is not None:
                steps_value: Optional[int] = int(budget_used)
            elif phase == "ACT":
                steps_value = step_no
            else:
                steps_value = None
            if steps_value is not None:
                cur.execute(
                    "UPDATE agent_runs SET steps_used = GREATEST(steps_used, %s), "
                    "llm_calls = llm_calls + %s WHERE run_id = %s",
                    (steps_value, llm_calls_inc, run_id),
                )
            else:
                cur.execute(
                    "UPDATE agent_runs SET llm_calls = llm_calls + %s WHERE run_id = %s",
                    (llm_calls_inc, run_id),
                )

            phase_event = {
                "ACT": "tool.called",
                "OBSERVE": "observation.recorded",
                "PROPOSE": "proposal.staged",
                "ARTIFACT": "artifact.ready",
                "REVISE": "plan.revised",
            }.get(str(phase))
            if status in {"ERROR", "REJECTED"}:
                phase_event = "error"
            if phase_event:
                if status in {"ERROR", "REJECTED"}:
                    summary = (
                        f"A {tool or 'tool'} step could not be completed."
                    )
                elif phase == "PROPOSE":
                    summary = "Alan staged a proposal for human approval."
                elif phase == "ARTIFACT":
                    summary = "Alan prepared a work product."
                elif phase == "REVISE":
                    summary = "Alan revised the plan."
                elif phase == "OBSERVE":
                    summary = f"Alan recorded an observation from {tool or 'a tool'}."
                else:
                    summary = f"Alan used {tool or 'a tool'}."
                _insert_goal_event(
                    cur, run_id=run_id, school_id=school_id,
                    event_type=phase_event,
                    event_key=f"step-{run_id}-{int(step_no)}-{phase}",
                    summary=summary,
                    evidence=evidence,
                    payload={
                        "tool": str(tool or "")[:64],
                        "status": str(status or "")[:24],
                        "approval_id": approval_id,
                    },
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)
    return _row_to_step(dict(row)) if row else {}


def add_llm_calls(run_id: str, count: int = 1) -> None:
    """Account for planner/model calls that did not produce a trace row."""
    if count <= 0:
        return
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_runs SET llm_calls = llm_calls + %s WHERE run_id = %s",
                (int(count), run_id),
            )
        conn.commit()
    finally:
        _release(conn)


def get_run(run_id: str) -> Optional[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM agent_runs WHERE run_id = %s", (run_id,))
            run_row = cur.fetchone()
            if not run_row:
                return None
            cur.execute(
                "SELECT * FROM agent_steps WHERE run_id = %s ORDER BY step_no ASC",
                (run_id,),
            )
            step_rows = cur.fetchall()
    finally:
        _release(conn)

    run = _row_to_run(dict(run_row))
    run["steps"] = [_row_to_step(dict(row)) for row in step_rows]
    return run


def latest_goal_run(school_id: str, goal_id: str) -> Optional[dict[str, Any]]:
    """Return the safe public projection of a goal's latest run.

    Raw model prompts, tool arguments and observations stay in the trace;
    the goal workspace only needs the terminal status, plan, verified outcome
    and evidence identifiers.
    """
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT run_id FROM agent_runs "
                "WHERE school_id = %s AND goal_id = %s "
                "ORDER BY started_at DESC LIMIT 1",
                (school_id, goal_id),
            )
            row = cur.fetchone()
    finally:
        _release(conn)
    if not row:
        return None
    run = get_run(str(row["run_id"]))
    if not run:
        return None
    evidence_ids = []
    seen: set[str] = set()
    for step in run.get("steps") or []:
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            identifier = str(item.get("id") or "")
            if identifier and identifier not in seen:
                seen.add(identifier)
                evidence_ids.append(identifier)
    return {
        "run_id": run.get("run_id"),
        "status": run.get("status"),
        "plan": run.get("plan") or [],
        "plan_version": run.get("plan_version"),
        "outcome": run.get("outcome") or {},
        "refusal_code": run.get("refusal_code"),
        "refusal_reason": run.get("refusal_reason"),
        "steps_used": run.get("steps_used"),
        "llm_calls": run.get("llm_calls"),
        "evidence_ids": evidence_ids[:100],
        "started_at": run.get("started_at"),
        "ended_at": run.get("ended_at"),
    }


def list_runs(school_id: str, status: Optional[str] = None,
              limit: int = 50) -> list[dict[str, Any]]:
    sql = "SELECT * FROM agent_runs WHERE school_id = %s"
    params: list[Any] = [school_id]
    if status is not None:
        sql += " AND status = %s"
        params.append(status)
    sql += " ORDER BY started_at DESC LIMIT %s"
    params.append(limit)

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        _release(conn)
    return [_row_to_run(dict(row)) for row in rows]


def list_children(parent_run_id: str,
                  school_id: Optional[str] = None) -> list[dict[str, Any]]:
    """Subagent runs dispatched by one parent run, in dispatch order."""
    sql = (
        "SELECT run_id, school_id, parent_run_id, agent_name, status, intent, "
        "       steps_used, refusal_code, started_at, ended_at "
        "FROM agent_runs WHERE parent_run_id = %s"
    )
    params: list[Any] = [parent_run_id]
    if school_id:
        sql += " AND school_id = %s"
        params.append(school_id)
    sql += " ORDER BY started_at ASC, run_id ASC"
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        _release(conn)
    return [_row_to_run(dict(row)) for row in rows]


def _finalize(run_id: str, status: str, outcome: Optional[dict[str, Any]],
              refusal_code: Optional[str] = None,
              refusal_reason: Optional[str] = None) -> dict[str, Any]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_runs SET status = %s, outcome = %s::jsonb, "
                "refusal_code = %s, refusal_reason = %s, ended_at = NOW() "
                "WHERE run_id = %s RETURNING actor, school_id, intent, "
                "steps_used, llm_calls",
                (status, _json(outcome), refusal_code, refusal_reason, run_id),
            )
            row = cur.fetchone()
            if row is None:
                raise LookupError(f"unknown run_id {run_id!r}")
            cur.execute(
                "SELECT tool, approval_id FROM agent_steps "
                "WHERE run_id = %s AND phase IN ('ACT','PROPOSE') "
                "ORDER BY step_no",
                (run_id,),
            )
            step_rows = cur.fetchall()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)

    actor, school_id, intent, steps_used, llm_calls = row
    tools_used = sorted({r[0] for r in step_rows if r[0]})
    approval_ids = sorted({r[1] for r in step_rows if r[1]})
    audit_log.record(
        audit_log.EVENT_AGENT,
        action="agent.run",
        outcome=status,
        actor=actor,
        school_id=school_id,
        detail={"run_id": run_id, "status": status, "intent": intent,
                "steps_used": steps_used, "llm_calls": llm_calls,
                "refusal_code": refusal_code,
                "approval_ids": approval_ids, "tools_used": tools_used},
    )
    return get_run(run_id) or {}


def attach_outcome(run_id: str, extra: dict[str, Any]) -> dict[str, Any]:
    """Merge non-status metadata into a finished run's ``outcome``.

    Status, refusal fields and timestamps are untouched: this only records what
    the caller observed next to the answer.  The Day 4 brief worker stores its
    payload here so the Overview card and the transcript read one row.
    """
    if not isinstance(extra, dict) or not extra:
        return get_run(run_id) or {}
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_runs SET outcome = "
                "COALESCE(outcome, '{}'::jsonb) || %s::jsonb WHERE run_id = %s",
                (json.dumps(extra, default=str), run_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"unknown run_id {run_id!r}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)
    return get_run(run_id) or {}


def succeed(run_id: str, answer: str,
            intent: Optional[str] = None,
            extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    run = get_run(run_id)
    if run is None:
        raise LookupError(f"unknown run_id {run_id!r}")
    steps = run.get("steps") or []
    valid, reason = verify_evidence_and_numbers(answer, steps, intent=intent)
    if not valid:
        return refuse(run_id, REFUSAL_NO_EVIDENCE, reason)

    evidence_count = sum(len(step.get("evidence") or []) for step in steps)
    outcome: dict[str, Any] = {
        "answer": answer,
        "evidence_count": evidence_count,
    }
    if isinstance(extra, dict):
        # Structured synthesis fields are additive metadata. They cannot
        # replace the verified answer or change the terminal status.
        safe_extra = pii_guard.redact_free_text(
            json.dumps(extra, sort_keys=True, default=str))[0]
        try:
            parsed = json.loads(safe_extra)
        except (TypeError, ValueError):
            parsed = {}
        if isinstance(parsed, dict):
            outcome.update({key: value for key, value in parsed.items()
                            if key not in {"answer", "evidence_count"}})
    return _finalize(run_id, "SUCCEEDED", outcome)


def clarify(run_id: str, question: str) -> dict[str, Any]:
    """A grounded clarifying question, not a refusal.

    The run executes no tool and makes no factual claim. The message is the
    question; the UI renders it as a clarification card.
    """
    safe = pii_guard.redact_free_text(question or "")[0][:1000]
    return _finalize(
        run_id,
        "NEEDS_INPUT",
        {"question": safe, "answer": safe},
    )


def refuse(run_id: str, refusal_code: str, refusal_reason: str) -> dict[str, Any]:
    if refusal_code not in REFUSAL_CODES:
        raise ValueError(f"unknown refusal_code {refusal_code!r}")
    safe_reason = pii_guard.redact_free_text(refusal_reason or "")[0][:1000]
    return _finalize(
        run_id,
        "REFUSED",
        {"refusal_code": refusal_code, "refusal_reason": safe_reason},
        refusal_code=refusal_code,
        refusal_reason=safe_reason,
    )


def awaiting_human(run_id: str, answer: str, approval_id: Optional[str],
                   outbox_id: Optional[int] = None,
                   extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Stop at the human gate with the verified answer and staged proposals.

    ``extra`` carries the structured result (findings, recommendations,
    artifact/proposal ids).  It is additive metadata and cannot change the
    terminal status or the single primary ``approval_id``.
    """
    outcome: dict[str, Any] = {
        "answer": answer,
        "approval_id": approval_id,
        "outbox_id": outbox_id,
    }
    if isinstance(extra, dict):
        safe_extra = pii_guard.redact_free_text(
            json.dumps(extra, sort_keys=True, default=str))[0]
        try:
            parsed = json.loads(safe_extra)
        except (TypeError, ValueError):
            parsed = {}
        if isinstance(parsed, dict):
            outcome.update({key: value for key, value in parsed.items()
                            if key not in {"answer", "approval_id",
                                           "outbox_id"}})
    return _finalize(run_id, "AWAITING_HUMAN", outcome)


def budget_exceeded(run_id: str, kind: str,
                    detail: str = "") -> dict[str, Any]:
    code = f"BUDGET_{kind.upper()}"
    reason = detail or f"Budget exceeded: {kind}"
    return _finalize(
        run_id,
        "BUDGET_EXCEEDED",
        {"budget": kind, "detail": detail},
        refusal_code=code,
        refusal_reason=reason,
    )


def cancel(run_id: str, reason: str = "Cancelled by the user") -> dict[str, Any]:
    """Mark an active run CANCELLED.  A terminal run is never rewritten.

    Only ``PLANNING``/``RUNNING`` rows can be cancelled, so a late cancel
    request cannot overwrite an answer a human has already read.
    """
    safe_reason = pii_guard.redact_free_text(reason or "")[0][:1000]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE agent_runs SET status = 'CANCELLED', outcome = %s::jsonb, "
                "ended_at = NOW() "
                "WHERE run_id = %s AND status IN ('PLANNING','RUNNING') "
                "RETURNING actor, school_id, intent, steps_used, llm_calls",
                (_json({"cancelled": True, "reason": safe_reason}), run_id),
            )
            row = cur.fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)

    if row is not None:
        actor, school_id, intent, steps_used, llm_calls = row
        audit_log.record(
            audit_log.EVENT_AGENT,
            action="agent.run",
            outcome="CANCELLED",
            actor=actor,
            school_id=school_id,
            detail={"run_id": run_id, "status": "CANCELLED",
                    "intent": intent, "steps_used": steps_used,
                    "llm_calls": llm_calls, "reason": safe_reason},
        )
    return get_run(run_id) or {}


def fail(run_id: str, error_detail: str) -> dict[str, Any]:
    detail = pii_guard.redact_free_text(error_detail or "")[0][:500]
    return _finalize(
        run_id,
        "FAILED",
        {"error": detail},
        refusal_reason=detail,
    )
