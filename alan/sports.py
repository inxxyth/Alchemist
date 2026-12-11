"""M9 — sports team-sheet clearance gate (Day 8).

A team sheet is a safeguarding check, not sports CRUD.  For one event this
module reads the nominated entries and blocks an entry when either gate fails:

* **Participation consent** — a signed, consumed, unexpired
  ``consent_tokens`` row for ``SPORTS_PARTICIPATION`` (or its
  ``SPORTS_CONSENT`` alias).
* **Return-to-play** — an open/incomplete clinic episode, or a closed episode
  within the last 14 days whose outcome was hospital, sent home alone or an
  external referral.  A routine ``returned_to_class`` episode is not a hold.

The result is a read-only draft: ``sheet_ready`` is false while any entry is
blocked, and the blockers are named.  Nothing is written to ``sports_entries``,
no consent is issued, no approval row is created and no PDF is produced here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import psycopg2
import psycopg2.extras

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence

PG_CONNECT_TIMEOUT = 5
CLINIC_HOLD_DAYS = 14

CONSENT_SLUGS = ("SPORTS_PARTICIPATION", "SPORTS_CONSENT")
CONSENT_MISSING = "SPORTS_CONSENT_MISSING"
CLINIC_HOLD = "CLINIC_RETURN_TO_PLAY_HOLD"
GENDER_MISMATCH = "CATEGORY_GENDER_MISMATCH"
WITHDRAWN = "WITHDRAWN"

_CLINIC_RESTRICTIVE_OUTCOMES = ("hospital", "sent_home_alone",
                                "referred_external")
_CLINIC_OPEN_STATUSES = ("OPEN", "AWAITING_ATTENDANCE",
                         "AWAITING_NOTIFICATION", "INCOMPLETE")


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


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


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@school_scoped
def _valid_consent(school_id: str, student_id: int) -> bool:
    row = _one(
        """
        SELECT 1 AS ok FROM consent_tokens
         WHERE school_id = %s AND student_id = %s
           AND policy_slug = ANY(%s)
           AND consent_given = TRUE AND consumed_at IS NOT NULL
           AND expires_at > NOW()
         ORDER BY expires_at DESC
         LIMIT 1
        """,
        (school_id, int(student_id), list(CONSENT_SLUGS)),
    )
    return bool(row)


@school_scoped
def _clinic_hold(school_id: str, student_id: int) -> Optional[dict[str, Any]]:
    """The most recent episode that keeps a student out of sport, if any."""
    row = _one(
        f"""
        SELECT episode_id, status, outcome, opened_at, closed_at
          FROM clinic_episodes
         WHERE school_id = %s AND student_id = %s
           AND (
               status = ANY(%s)
               OR (closed_at >= NOW() - INTERVAL '{int(CLINIC_HOLD_DAYS)} days'
                   AND outcome = ANY(%s))
           )
         ORDER BY opened_at DESC, episode_id DESC
         LIMIT 1
        """,
        (school_id, int(student_id), list(_CLINIC_OPEN_STATUSES),
         list(_CLINIC_RESTRICTIVE_OUTCOMES)),
    )
    if row is None:
        return None
    # Coded status only: never the presenting complaint or a diagnosis.
    return {
        "episode_id": _int(row.get("episode_id")),
        "status": row.get("status"),
        "outcome": row.get("outcome"),
        "opened_at": (row.get("opened_at").isoformat()
                      if hasattr(row.get("opened_at"), "isoformat")
                      else row.get("opened_at")),
    }


def _gender_mismatch(student_gender: Any, category_gender: Any) -> bool:
    category = str(category_gender or "mixed").strip().lower()
    if category not in {"male", "female"}:
        return False
    student = str(student_gender or "").strip().upper()
    expected = "M" if category == "male" else "F"
    return student != expected


@school_scoped
def team_sheet(school_id: str = "default", *, event_id: int,
               now_utc: Optional[datetime] = None) -> dict[str, Any]:
    """Read one event's entries and block the ones that fail a gate."""
    sid = str(school_id or "default")[:64]
    now = now_utc or datetime.now(timezone.utc)
    as_of = now.isoformat()

    event = _one(
        """
        SELECT e.event_id, e.name, e.scheduled_on, e.venue, e.category_id,
               c.name AS category_name, c.age_group, c.gender AS category_gender
          FROM sports_events e
          LEFT JOIN sports_categories c ON c.category_id = e.category_id
         WHERE e.school_id = %s AND e.event_id = %s
        """,
        (sid, int(event_id)),
    )
    if event is None:
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "as_of": as_of,
            "event_id": int(event_id),
            "message": "No sports event with that id exists in this school.",
            "entries": [],
            "cleared": 0,
            "blocked": 0,
            "sheet_ready": False,
            "alan_can_write": False,
        }

    rows = _rows(
        """
        SELECT en.entry_id, en.student_id, en.status AS entry_status,
               h.name AS house_name,
               s.first_name, s.last_name, s.gender, s.grade_level
          FROM sports_entries en
          JOIN students s ON s.student_id = en.student_id
          LEFT JOIN sports_houses h ON h.house_id = en.house_id
         WHERE en.school_id = %s AND en.event_id = %s
           AND s.school_id = %s
         ORDER BY s.grade_level, s.last_name, s.first_name, en.entry_id
        """,
        (sid, int(event_id), sid),
    )

    entries: list[dict[str, Any]] = []
    for row in rows:
        if str(row.get("entry_status") or "") == WITHDRAWN:
            continue
        student_id = _int(row.get("student_id"))
        blockers: list[dict[str, Any]] = []
        if not _valid_consent(sid, student_id):
            blockers.append({
                "code": CONSENT_MISSING,
                "detail": "No signed, unexpired sports participation consent.",
            })
        hold = _clinic_hold(sid, student_id)
        if hold is not None:
            blockers.append({
                "code": CLINIC_HOLD,
                "detail": (
                    "A clinic episode still requires return-to-play "
                    "clearance."),
                "episode_status": hold["status"],
                "outcome": hold["outcome"],
            })
        if _gender_mismatch(row.get("gender"),
                            event.get("category_gender")):
            blockers.append({
                "code": GENDER_MISMATCH,
                "detail": "The entry does not match the category gender.",
            })
        name = " ".join(part for part in (
            str(row.get("first_name") or "").strip(),
            str(row.get("last_name") or "").strip(),
        ) if part)
        entries.append({
            "entry_id": _int(row.get("entry_id")),
            "student_id": student_id,
            "student_name": name or f"Student {student_id}",
            "grade_level": _int(row.get("grade_level")),
            "house": row.get("house_name"),
            "status": "CLEARED" if not blockers else "BLOCKED",
            "blockers": blockers,
        })

    cleared = sum(1 for entry in entries if entry["status"] == "CLEARED")
    blocked = len(entries) - cleared
    status = "NO_EVIDENCE" if not entries else (
        "OK" if blocked == 0 else "BLOCKED")
    return {
        "status": status,
        "school_id": sid,
        "as_of": as_of,
        "event": {
            "event_id": _int(event.get("event_id")),
            "name": event.get("name"),
            "scheduled_on": (event.get("scheduled_on").isoformat()
                             if hasattr(event.get("scheduled_on"), "isoformat")
                             else event.get("scheduled_on")),
            "venue": event.get("venue"),
            "category": event.get("category_name"),
            "age_group": event.get("age_group"),
            "gender": event.get("category_gender"),
        },
        "entries": entries,
        "cleared": cleared,
        "blocked": blocked,
        "total": len(entries),
        "sheet_ready": bool(entries) and blocked == 0,
        "message": ("No nomination exists for this event." if not entries
                    else ""),
        "evidence": {
            "source": "sports_entries",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "sports.team_sheet", {"event_id": int(event_id)}),
            "row_count": len(entries),
        },
        "alan_can_write": False,
    }


__all__ = [
    "CLINIC_HOLD",
    "CLINIC_HOLD_DAYS",
    "CONSENT_MISSING",
    "CONSENT_SLUGS",
    "GENDER_MISMATCH",
    "team_sheet",
]
