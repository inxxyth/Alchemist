"""Durable proactive event inbox for Alan.

A school write emits a small, tenant-scoped event after its transaction commits.
The event worker turns one claimed event into a durable goal; the same AgentRuntime
then investigates it.  Event rows contain references and safe summaries only:
no names, phone numbers, complaint text or raw payloads.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import psycopg2
import psycopg2.extras
import pii_guard

from db_config import pg_connect, system_connect
from tenant_context import school_scoped, tenant_scope

from . import goals as goal_service
from .ddl import ensure_schema

PG_CONNECT_TIMEOUT = 5
EVENT_STATUSES = frozenset({"PENDING", "PROCESSING", "PROCESSED", "FAILED", "IGNORED"})
DEFAULT_EVENT_LEASE_S = max(
    15, int(os.environ.get("MSOE_ALAN_EVENT_LEASE_S", "60")))
DEFAULT_DEBOUNCE_S = max(
    0, int(os.environ.get("MSOE_ALAN_EVENT_DEBOUNCE_S", "45")))


def _quiet_window() -> tuple[int, int] | None:
    """Return the configured quiet-hour window, or None when disabled.

    Quiet hours throttle proactive investigation cadence only. They never stop
    event recording and they never replace the outbound curfew hard gate.
    """
    raw_start = os.environ.get("MSOE_ALAN_QUIET_START", "20:00").strip()
    raw_end = os.environ.get("MSOE_ALAN_QUIET_END", "07:00").strip()

    def hour(value: str) -> Optional[int]:
        try:
            return int(value.split(":", 1)[0]) % 24
        except (TypeError, ValueError):
            return None

    start, end = hour(raw_start), hour(raw_end)
    if start is None or end is None or start == end:
        return None
    return start, end


def in_quiet_hours(now: Optional[datetime] = None) -> bool:
    window = _quiet_window()
    if window is None:
        return False
    zone = ZoneInfo(os.environ.get("MSOE_ALAN_QUIET_TZ", "Asia/Dubai"))
    local = (now or datetime.now(timezone.utc)).astimezone(zone)
    start, end = window
    if start < end:
        return start <= local.hour < end
    return local.hour >= start or local.hour < end


def _connect():
    return pg_connect()


def _safe_value(value: Any) -> Any:
    if isinstance(value, str):
        return pii_guard.redact_free_text(value)[0][:1000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(key)[:64]: _safe_value(item)
                for key, item in list(value.items())[:30]}
    if isinstance(value, (list, tuple)):
        return [_safe_value(item) for item in list(value)[:30]]
    return pii_guard.redact_free_text(str(value))[0][:500]


def _event_row(row: dict[str, Any]) -> dict[str, Any]:
    payload = row.get("payload") or {}
    return {
        "event_id": int(row["event_id"]),
        "school_id": row["school_id"],
        "source": row["source"],
        "external_id": row.get("external_id"),
        "event_type": row["event_type"],
        "payload": payload if isinstance(payload, dict) else {},
        "occurred_at": (row.get("occurred_at").isoformat()
                        if isinstance(row.get("occurred_at"), datetime)
                        else row.get("occurred_at")),
        "dedup_key": row.get("dedup_key"),
        "status": row.get("status"),
        "attempts": int(row.get("attempts") or 0),
        "available_at": (row.get("available_at").isoformat()
                         if isinstance(row.get("available_at"), datetime)
                         else row.get("available_at")),
        "claimed_by": row.get("claimed_by"),
        "lease_expires_at": (row.get("lease_expires_at").isoformat()
                              if isinstance(row.get("lease_expires_at"), datetime)
                              else row.get("lease_expires_at")),
        "processed_at": (row.get("processed_at").isoformat()
                         if isinstance(row.get("processed_at"), datetime)
                         else row.get("processed_at")),
        "created_at": (row.get("created_at").isoformat()
                       if isinstance(row.get("created_at"), datetime)
                       else row.get("created_at")),
    }


@school_scoped
def emit_event(*, school_id: str, source: str, event_type: str,
               external_id: Optional[str] = None,
               payload: Optional[dict[str, Any]] = None,
               dedup_key: Optional[str] = None,
               occurred_at: Optional[datetime] = None,
               coalesce_key: Optional[str] = None,
               debounce_seconds: Optional[int] = None
               ) -> Optional[dict[str, Any]]:
    """Insert a committed-change event exactly once.

    Emission is intentionally best-effort for domain callers: a failed event
    insert must never roll back or fail the school operation that already
    committed.  The permanent audit row remains the authority for the change.

    ``coalesce_key`` suppresses a duplicate *pending* event from the same
    source/type within the debounce window, so a 200-row attendance sync does
    not create 200 proactive investigations. The event itself is still
    recorded once; nothing is silently dropped from the audit trail.
    """
    ensure_schema()
    source = str(source or "").strip()[:32]
    event_type = str(event_type or "").strip()[:48]
    if not school_id or not source or not event_type:
        raise ValueError("event needs school_id, source and event_type")
    safe_external = (
        pii_guard.redact_free_text(str(external_id))[0][:128]
        if external_id is not None else None
    )
    safe_payload = _safe_value(payload or {})
    if not isinstance(safe_payload, dict):
        safe_payload = {}
    coalesce = str(coalesce_key).strip()[:160] if coalesce_key else None
    if coalesce:
        safe_payload["coalesce_key"] = coalesce
    window = (DEFAULT_DEBOUNCE_S if debounce_seconds is None
              else max(0, int(debounce_seconds)))
    material = json.dumps(
        {"source": source, "event_type": event_type,
         "external_id": safe_external, "payload": safe_payload,
         "coalesce_key": coalesce},
        sort_keys=True, default=str)
    key = str(dedup_key or hashlib.sha256(material.encode("utf-8")).hexdigest())[:160]
    occurred = occurred_at or datetime.now(timezone.utc)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if coalesce and window > 0:
                cur.execute(
                    """
                    SELECT * FROM agent_events
                     WHERE school_id = %s AND source = %s AND event_type = %s
                       AND status IN ('PENDING', 'PROCESSING')
                       AND payload ->> 'coalesce_key' = %s
                       AND created_at >= NOW() - (%s * INTERVAL '1 second')
                     ORDER BY event_id DESC LIMIT 1
                    """,
                    (str(school_id)[:64], source, event_type,
                     coalesce, window),
                )
                existing = cur.fetchone()
                if existing is not None:
                    conn.commit()
                    return _event_row(dict(existing))
            cur.execute(
                """
                INSERT INTO agent_events
                    (school_id, source, external_id, event_type, payload,
                     occurred_at, dedup_key, status)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, 'PENDING')
                ON CONFLICT (school_id, source, dedup_key) DO NOTHING
                RETURNING *
                """,
                (str(school_id)[:64], source, safe_external, event_type,
                 json.dumps(safe_payload, default=str), occurred, key),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "SELECT * FROM agent_events WHERE school_id=%s "
                    "AND source=%s AND dedup_key=%s",
                    (str(school_id)[:64], source, key),
                )
                row = cur.fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _event_row(dict(row)) if row else None


@school_scoped
def get_event(school_id: str, event_id: int) -> Optional[dict[str, Any]]:
    """One tenant-scoped event row, or ``None``.

    This is an internal read for the plain-English briefing.  The HTTP feed
    uses :func:`alan.goals.list_pulse`, which never returns the payload.
    """
    ensure_schema()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM agent_events "
                "WHERE school_id = %s AND event_id = %s",
                (str(school_id)[:64], int(event_id)),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return _event_row(dict(row)) if row else None


@school_scoped
def claim_next_event(worker_id: str, school_id: Optional[str] = None,
                     lease_seconds: int = DEFAULT_EVENT_LEASE_S,
                     respect_quiet_hours: bool = True
                     ) -> Optional[dict[str, Any]]:
    # school_id=None: cross-school atomic claim on the system connection
    # (claim/discovery only). With a school_id the decorator scopes the
    # claim connection to that tenant; the claimed row's processing in
    # EventWorker.run_once is tenant_scope-wrapped per event.
    ensure_schema()
    scope = " AND school_id = %s" if school_id else ""
    quiet = bool(respect_quiet_hours and in_quiet_hours())
    params: list[Any] = [
        str(worker_id)[:128], max(5, int(lease_seconds)), quiet,
    ]
    if school_id:
        params.append(str(school_id)[:64])
    conn = system_connect() if not school_id else _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE agent_events
                   SET status = 'PROCESSING',
                       attempts = attempts + 1,
                       claimed_by = %s,
                       claimed_at = NOW(),
                       lease_expires_at = NOW() + (%s * INTERVAL '1 second')
                 WHERE event_id = (
                     SELECT event_id FROM agent_events
                      WHERE status = 'PENDING'
                        AND available_at <= NOW()
                        AND (%s = FALSE
                             OR payload ->> 'urgency' = 'URGENT_COMPLIANCE')
                        {scope}
                      ORDER BY occurred_at ASC, event_id ASC
                      FOR UPDATE SKIP LOCKED
                      LIMIT 1
                 )
                RETURNING *
                """,
                tuple(params),
            )
            row = cur.fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return _event_row(dict(row)) if row else None


def mark_event(event_id: int, status: str,
               claimed_by: Optional[str] = None) -> bool:
    status = str(status or "").upper()
    if status not in EVENT_STATUSES:
        raise ValueError(f"unknown event status {status!r}")
    guard = " AND claimed_by = %s" if claimed_by else ""
    guard_params: tuple[Any, ...] = ((str(claimed_by)[:128],)
                                     if claimed_by else ())
    conn = _connect()
    try:
        with conn.cursor() as cur:
            if status in {"PROCESSED", "IGNORED", "FAILED"}:
                cur.execute(
                    "UPDATE agent_events SET status=%s, processed_at=NOW(), "
                    "claimed_by=NULL, lease_expires_at=NULL WHERE event_id=%s"
                    + guard,
                    (status, int(event_id), *guard_params),
                )
            else:
                cur.execute(
                    "UPDATE agent_events SET status=%s, claimed_by=NULL, "
                    "lease_expires_at=NULL WHERE event_id=%s" + guard,
                    (status, int(event_id), *guard_params),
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
def recover_expired_events(worker_id: str, limit: int = 10,
                           school_id: Optional[str] = None
                           ) -> list[dict[str, Any]]:
    """Return stranded PROCESSING events to PENDING or FAILED.

    ``school_id=None`` is cross-school recovery on the system connection
    (recovery/claim only), mirroring claim_next_event above; a scoped
    call runs on the runtime connection under that tenant.
    """
    ensure_schema()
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
                SELECT * FROM agent_events
                 WHERE status = 'PROCESSING'
                   AND lease_expires_at IS NOT NULL
                   AND lease_expires_at < NOW()
                   {scope}
                 ORDER BY event_id ASC
                 FOR UPDATE SKIP LOCKED
                 LIMIT %s
                """,
                tuple(params),
            )
            rows = [dict(row) for row in cur.fetchall()]
            for row in rows:
                next_status = "PENDING" if int(row.get("attempts") or 0) < 3 else "FAILED"
                cur.execute(
                    "UPDATE agent_events SET status=%s, claimed_by=NULL, "
                    "claimed_at=NULL, lease_expires_at=NULL, "
                    "available_at=CASE WHEN %s = 'PENDING' THEN NOW() "
                    "ELSE NOW() + INTERVAL '30 seconds' END "
                    "WHERE event_id=%s",
                    (next_status, next_status, row["event_id"]),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return [_event_row(row) for row in rows]


def event_goal_text(event: dict[str, Any]) -> str:
    """Build a bounded, PII-free prompt for the durable agent loop."""
    event_type = str(event.get("event_type") or "school event")
    external_id = str(event.get("external_id") or "")
    reference = f" (reference {external_id})" if external_id else ""
    return (
        f"A school event was committed: {event_type}{reference}. "
        "Investigate whether it materially changes school operations. "
        "Use the relevant school data, policy pack and graph evidence. "
        "If it does not need action, say so. If it does, prepare a grounded "
        "brief or draft and stage any external action for a named human. "
        "Do not send, submit or write a school record."
    )


class EventWorker:
    """Claim committed events and enqueue one durable Alan goal per event."""

    def __init__(self, worker_id: Optional[str] = None,
                 lease_seconds: int = DEFAULT_EVENT_LEASE_S) -> None:
        self.worker_id = (
            worker_id
            or os.environ.get("MSOE_ALAN_EVENT_WORKER_ID")
            or f"event-{uuid.uuid4().hex[:10]}"
        )[:128]
        self.lease_seconds = max(5, int(lease_seconds))

    def run_once(self, school_id: Optional[str] = None) -> dict[str, Any]:
        self.recover(school_id)
        event = claim_next_event(
            self.worker_id, school_id=school_id,
            lease_seconds=self.lease_seconds)
        if event is None:
            return {"claimed": False, "worker_id": self.worker_id}
        # Everything after the claim belongs to the event's tenant: the
        # None-branch claim itself ran on the system connection, and all
        # processing below is tenant_scope-wrapped per claimed event.
        try:
            with tenant_scope(str(event["school_id"])):
                related = goal_service.find_related_active_goal(
                    str(event["school_id"]), source=str(event["source"]))
                if related is not None and goal_service.link_event_to_goal(
                    school_id=str(event["school_id"]),
                    goal_id=str(related["goal_id"]),
                    event_id=int(event["event_id"]),
                    source=str(event["source"]),
                    event_type=str(event["event_type"]),
                ):
                    mark_event(int(event["event_id"]), "PROCESSED",
                               claimed_by=self.worker_id)
                    return {
                        "claimed": True,
                        "event_id": event["event_id"],
                        "goal_id": related["goal_id"],
                        "linked": True,
                    }
                goal = goal_service.create_goal(
                    school_id=str(event["school_id"]),
                    # The default service actor keeps a school-level proactive goal
                    # visible to the service/console session that owns the event
                    # inbox. Deployments can bind a dedicated operator identity.
                    actor=os.environ.get("MSOE_ALAN_EVENT_ACTOR", "service"),
                    goal_text=event_goal_text(event),
                    mode="cowork",
                    session_role="service",
                    budget={
                        "event_id": event["event_id"],
                        "event_type": event["event_type"],
                        "source": event["source"],
                    },
                    idempotency_key=f"event:{event['event_id']}",
                )
                mark_event(int(event["event_id"]), "PROCESSED",
                           claimed_by=self.worker_id)
                return {
                    "claimed": True,
                    "event_id": event["event_id"],
                    "goal_id": goal["goal_id"],
                }
        except Exception:
            with tenant_scope(str(event["school_id"])):
                mark_event(int(event["event_id"]), "FAILED",
                           claimed_by=self.worker_id)
            raise

    def recover(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        return recover_expired_events(self.worker_id, school_id=school_id)

    def run_forever(self, school_id: Optional[str] = None,
                    poll_seconds: float = 2.0) -> None:
        import time
        while True:
            result = self.run_once(school_id)
            if not result.get("claimed"):
                time.sleep(max(0.2, float(poll_seconds)))


__all__ = [
    "DEFAULT_EVENT_LEASE_S",
    "EVENT_STATUSES",
    "EventWorker",
    "claim_next_event",
    "emit_event",
    "event_goal_text",
    "get_event",
    "mark_event",
    "recover_expired_events",
]
