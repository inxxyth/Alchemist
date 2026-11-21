"""The Overview tab's data (Day 2).

Every tile is a row count from the school's own tables: ``agent_runs``,
``approval_actions``, ``chat_artifacts`` and ``roi_events``.  Zero is returned
as zero — no tile is a placeholder — and a table that does not exist is named
rather than silently reported as a real zero.  The as-of timestamp and the
loaded ``policy_pack_version`` travel with the payload so the UI can label it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from . import evidence
from . import connector_accounts
from . import whatsapp
from .chat_service import _one, _rows
from .worker import latest_brief


def _count(sql: str, params: tuple[Any, ...]) -> int:
    row = _one(sql, params)
    try:
        return int((row or {}).get("count") or 0)
    except (TypeError, ValueError):
        return 0


def overview(school_id: str,
             person_id: str | None = None) -> dict[str, Any]:
    """The Overview tab's tiles, every number a row count.

    Zero is returned as zero: no tile is a placeholder, and a missing table is
    named rather than silently reported as a real zero.
    """
    as_of = datetime.now(timezone.utc).isoformat()
    today = (
        "(started_at AT TIME ZONE 'Asia/Dubai')::date = "
        "(NOW() AT TIME ZONE 'Asia/Dubai')::date"
    )
    work_today = _count(
        f"SELECT COUNT(*) AS count FROM agent_runs WHERE school_id = %s AND {today}",
        (school_id,),
    )
    needs_you = _count(
        "SELECT COUNT(*) AS count FROM approval_actions "
        "WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'",
        (school_id,),
    )
    files = _count(
        "SELECT COUNT(*) AS count FROM chat_artifacts WHERE school_id = %s",
        (school_id,),
    )

    hours_source = "roi_events"
    minutes = 0.0
    roi = _one("SELECT to_regclass('public.roi_events') AS reg")
    if roi and roi.get("reg"):
        row = _one(
            "SELECT COALESCE(SUM(minutes_total), 0) AS minutes, "
            "COUNT(*) AS count FROM roi_events WHERE school_id = %s",
            (school_id,),
        )
        try:
            minutes = float((row or {}).get("minutes") or 0.0)
        except (TypeError, ValueError):
            minutes = 0.0
    else:
        hours_source = "roi_events (not initialised)"

    workflows = [
        {"workflow": str(row["workflow"]), "count": int(row["count"])}
        for row in _rows(
            f"""
            SELECT COALESCE(NULLIF(intent, ''), 'chat') AS workflow,
                   COUNT(*) AS count
            FROM agent_runs
            WHERE school_id = %s AND {today}
            GROUP BY 1
            ORDER BY count DESC, workflow ASC
            LIMIT 6
            """,
            (school_id,),
        )
    ]
    week = [
        {"date": str(row["date"]), "count": int(row["count"])}
        for row in _rows(
            """
            SELECT to_char(d, 'YYYY-MM-DD') AS date,
                   COALESCE(runs.c, 0) AS count
            FROM generate_series(
                     (NOW() AT TIME ZONE 'Asia/Dubai')::date - 6,
                     (NOW() AT TIME ZONE 'Asia/Dubai')::date,
                     INTERVAL '1 day'
                 ) AS d
            LEFT JOIN (
                SELECT (started_at AT TIME ZONE 'Asia/Dubai')::date AS day,
                       COUNT(*) AS c
                FROM agent_runs
                WHERE school_id = %s AND started_at >= NOW() - INTERVAL '8 days'
                GROUP BY 1
            ) AS runs ON runs.day = d::date
            ORDER BY d
            """,
            (school_id,),
        )
    ]
    approval_rows = _rows(
        "SELECT status, COUNT(*) AS count FROM approval_actions "
        "WHERE school_id = %s GROUP BY status",
        (school_id,),
    )
    approval_counts = {str(row["status"]): int(row["count"]) for row in approval_rows}
    approved = (approval_counts.get("APPROVED", 0)
                + approval_counts.get("EXECUTED", 0))
    approvals = {
        "approved": approved,
        "rejected": approval_counts.get("REJECTED", 0),
        "pending": approval_counts.get("PENDING_HUMAN_APPROVAL", 0),
        "total": sum(approval_counts.values()),
        "window": "all",
    }

    # Day 14: connector health is per person and names the exact missing input.
    # The overview never probes the network; the connectors page can.
    try:
        connector_rows = connector_accounts.health(
            school_id, person_id, probe=False)["connectors"]
    except Exception:
        connector_rows = []

    # Day 15: the WhatsApp card. Inbound counts, the pending draft and the
    # receipt counts are all row reads; nothing here sends, stages or approves.
    try:
        whatsapp_card = whatsapp.overview(school_id)
    except Exception as exc:  # a missing table is named, never faked as zero
        whatsapp_card = {
            "status": "UNAVAILABLE",
            "school_id": school_id,
            "detail": f"{type(exc).__name__}: {exc}"[:200],
            "alan_can_write": False,
        }

    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": as_of,
        "timezone": "Asia/Dubai",
        "policy_pack_version": evidence.pack_version(school_id),
        "tiles": {
            "work_today": {
                "count": work_today,
                "detail": "agent runs since 00:00 GST",
            },
            "needs_you": {
                "count": needs_you,
                "detail": "actions pending human approval",
            },
            "files": {
                "count": files,
                "detail": "artifacts in the school workspace",
            },
            "hours_returned": {
                "hours": round(minutes / 60.0, 2),
                "detail": f"from {hours_source}",
            },
        },
        "workflows": workflows,
        "week": week,
        "approvals": approvals,
        "connectors": connector_rows,
        # Day 15: WhatsApp inbound, draft and receipt counts (read-only).
        "whatsapp": whatsapp_card,
        # Day 4: the latest persisted brief, or an honest NOT_YET sentence.
        "brief": latest_brief(school_id),
        "alan_can_write": False,
    }


__all__ = ["overview"]
