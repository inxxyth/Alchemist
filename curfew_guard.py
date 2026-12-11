"""UAE school messaging curfew (20:00–07:00 GST) gate.

Sharjah Indian School and a growing number of UAE campuses impose an evening
messaging curfew so parents are not contacted late at night. This module turns
that social rule into a deterministic gate: a routine message created inside
the window is held until 07:00 Gulf Standard Time; an urgent compliance or
safeguarding message may bypass it and must record why.

GST is UTC+04:00 all year (the UAE does not observe daylight saving).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Optional

GST = timezone(timedelta(hours=4))
CURFEW_REASON = "UAE_SCHOOL_CURFEW_2000_0700_GST"
OPEN_REASON = "OPEN_WINDOW_OR_URGENT"
URGENT_PRIORITY = "URGENT_COMPLIANCE"
#: Why an approved row is held in ``PENDING_RELEASE`` until 07:00 GST.
DEFERRED_REASON = "CURFEW_ACTIVE"


def _as_aware_utc(now_utc: Optional[datetime]) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def evaluate_curfew_window(now_utc: Optional[datetime] = None, *,
                           priority: str = "ROUTINE",
                           curfew_start_hour_gst: int = 20,
                           curfew_end_hour_gst: int = 7) -> dict[str, Any]:
    """Return whether a message may be released now, and when if not.

    ``priority="URGENT_COMPLIANCE"`` always passes. Every other priority is
    held inside ``[20:00, 07:00)`` GST and released at the next 07:00 GST.
    """
    if not (0 <= int(curfew_start_hour_gst) <= 23):
        raise ValueError("curfew_start_hour_gst must be 0..23")
    if not (0 <= int(curfew_end_hour_gst) <= 23):
        raise ValueError("curfew_end_hour_gst must be 0..23")

    now = _as_aware_utc(now_utc)
    local = now.astimezone(GST)
    start = time(int(curfew_start_hour_gst), 0)
    end = time(int(curfew_end_hour_gst), 0)

    if start <= end:
        inside = start <= local.time() < end
    else:
        inside = local.time() >= start or local.time() < end

    urgent = str(priority or "").strip().upper() == URGENT_PRIORITY
    if not inside or urgent:
        return {
            "allowed_now": True,
            "curfew_active": bool(inside),
            "release_at_utc": None,
            "release_at": None,
            "reason": OPEN_REASON,
            "local_time_gst": local.isoformat(),
            "priority": str(priority or "ROUTINE").upper(),
            "bypassed_curfew": bool(inside and urgent),
        }

    release_local_date = local.date()
    if local.time() >= start:
        release_local_date = release_local_date + timedelta(days=1)
    release_local = datetime.combine(
        release_local_date, end, tzinfo=GST
    )
    release_utc = release_local.astimezone(timezone.utc)
    return {
        "allowed_now": False,
        "curfew_active": True,
        "release_at_utc": release_utc.isoformat(),
        "release_at": release_utc.isoformat(),
        "release_at_gst": release_local.isoformat(),
        "reason": CURFEW_REASON,
        "local_time_gst": local.isoformat(),
        "priority": str(priority or "ROUTINE").upper(),
        "bypassed_curfew": False,
    }


def next_release_at(now_utc: Optional[datetime] = None, *,
                    priority: str = "ROUTINE") -> Optional[datetime]:
    """The UTC instant a held message may be released, or ``None`` if open.

    A thin typed wrapper over :func:`evaluate_curfew_window` so the approval
    store never re-implements the 07:00 GST arithmetic.
    """
    window = evaluate_curfew_window(now_utc, priority=priority)
    raw = window.get("release_at_utc")
    if not raw:
        return None
    parsed = datetime.fromisoformat(str(raw))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
