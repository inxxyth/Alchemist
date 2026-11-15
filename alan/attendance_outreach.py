"""Attendance outreach, summarised for Alan (Day 6).

The engine already owns the scan, the ladder, the ledger and the staging
approval.  Alan needs a **count-only** view for the plugin, so a card can say
"12 issues, 3 eligible, 1 suppressed by a welfare case" without carrying a
single student name or parent contact into the payload.

Read-only: this calls the existing scan with its default thresholds and returns
aggregates.  No approval row, no outbox row, no send.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import attendance_comms


def summary(
    school_id: str = "default",
    *,
    channel: str = "email",
    since: Any = None,
    until: Any = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Counts by stage and outreach status.  Never the issue rows."""
    scan = attendance_comms.scan_attendance_issues(
        school_id, since=since, until=until, channel=channel,
        now_utc=now_utc,
    )
    counts_by_status = dict(scan.get("counts_by_status") or {})
    return {
        "status": "OK",
        "school_id": scan["school_id"],
        "as_of": (now_utc or datetime.now(timezone.utc)).isoformat(),
        "window": scan["window"],
        "channel": scan["channel"],
        "count": scan["count"],
        "counts_by_stage": dict(scan.get("counts_by_stage") or {}),
        "counts_by_status": counts_by_status,
        "eligible": counts_by_status.get("ELIGIBLE", 0),
        "suppressed_welfare": counts_by_status.get("SUPPRESSED_WELFARE", 0),
        "duplicate_or_cooldown": (
            counts_by_status.get("DUPLICATE", 0)
            + counts_by_status.get("COOLDOWN", 0)
        ),
        "staging_requires_human": True,
        "alan_can_write": False,
    }


__all__ = ["summary"]
