"""M10 — family anti-fatigue shield (Day 6).

One family, many alerts, one message.  This module is a **read-only preview**
on top of :mod:`family_inbox`: it groups the undelivered family notifications,
renders the existing sibling-consolidated digest for each family and reports the
reduction (raw alerts → digests), the PII redactions the broadcast guard made,
and the curfew decision.

It never stages, sends or approves.  Staging stays on
``family_inbox.stage_family_digest`` behind a human approval; this module only
shows a staff member what that digest would be.

The digest body is the engine's own: only siblings may stay named, every other
student name is replaced with ``[REDACTED_STUDENT_NAME]``, and a routine digest
rendered inside 20:00–07:00 GST is held until 07:00 GST.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import family_inbox

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence

PG_CONNECT_TIMEOUT = 5
DEFAULT_LIMIT = 50
PREVIEW_CHARS = 480


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(row) for row in cur.fetchall()]
        conn.rollback()
        return rows
    finally:
        conn.close()


def _preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    body = str(text or "").strip()
    return body if len(body) <= limit else body[: limit - 1].rstrip() + "…"


@school_scoped
def preview_digests(
    school_id: str = "default",
    *,
    family_id: Optional[str] = None,
    language: Optional[str] = None,
    now_utc: Optional[datetime] = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Preview one digest per family, with reduction, redaction and curfew."""
    sid = str(school_id or "default")[:64]
    now = now_utc or datetime.now(timezone.utc)
    as_of = now.isoformat()
    capped = max(1, min(int(limit), 200))

    if family_id:
        rows = [{"family_id": str(family_id)[:64]}]
    else:
        rows = _rows(
            """
            SELECT family_id, COUNT(*) AS raw_count
              FROM family_notifications
             WHERE school_id = %s AND dispatched = FALSE
             GROUP BY family_id
             ORDER BY MAX(created_at) DESC
             LIMIT %s
            """,
            (sid, capped),
        )

    families: list[dict[str, Any]] = []
    for row in rows:
        fid = str(row["family_id"])
        events = family_inbox.list_family_events(fid, sid)
        if not events:
            continue
        lang = str(language or family_inbox.family_preferred_language(fid, sid))
        digest = family_inbox.render_family_digest(
            fid, events, language=lang, school_id=sid, now_utc=now,
        )
        raw_count = len(events)
        digests = 1
        qhash = evidence.query_hash(
            "family.digest_preview",
            {"family": "ref", "events": raw_count, "language": digest["language"]},
        )
        families.append({
            "family_id": fid,
            "language": digest["language"],
            "direction": digest["direction"],
            "priority": digest["priority"],
            "raw_count": raw_count,
            "digest_count": digests,
            "reduction_ratio": (
                round(1 - digests / raw_count, 3) if raw_count > 1 else 0.0
            ),
            "sibling_count": len(digest["sibling_names"]),
            "subject": digest["subject"],
            "body": digest["body"],
            "preview": _preview(digest["body"]),
            "allowed_now": digest["allowed_now"],
            "release_at_utc": digest["release_at_utc"],
            "curfew_reason": digest["curfew_reason"],
            "redaction_count": digest["redaction_count"],
            "redacted_types": digest["redacted_types"],
            "notification_ids": family_inbox.notification_ids(events),
            "as_of": as_of,
            "evidence": [{
                "kind": "family_digest",
                "source": "family_notifications",
                "as_of": as_of,
                "query_hash": qhash,
                "row_count": raw_count,
                "sibling_consolidated": True,
                "redaction_count": digest["redaction_count"],
            }],
        })

    raw_total = sum(item["raw_count"] for item in families)
    digest_total = sum(item["digest_count"] for item in families)
    held = sum(1 for item in families if not item["allowed_now"])
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": as_of,
        "timezone": "Asia/Dubai",
        "families": families,
        "counts": {
            "families": len(families),
            "raw_alerts": raw_total,
            "digests": digest_total,
            "held_by_curfew": held,
            "redactions": sum(item["redaction_count"] for item in families),
            "reduction_ratio": (
                round(1 - digest_total / raw_total, 3) if raw_total else 0.0
            ),
        },
        "alan_can_write": False,
    }


__all__ = ["DEFAULT_LIMIT", "PREVIEW_CHARS", "preview_digests"]
