"""M5 — bad-data-day circuit breaker (Day 5).

Before a cohort attendance batch is staged, two upstream facts are checked:

* **register completeness** — for each grade in the batch, the share of active
  students marked ``present`` today.  Below the threshold the grade is blocked
  and named; other grades in the same batch still process.
* **SIS sync age** — the last successful sync.  Older than the ceiling the
  whole batch is blocked.  With no recorded sync the status is ``UNKNOWN`` and
  nothing is blocked: a missing timestamp is not evidence of staleness.

The breaker is deterministic and read-only.  It never stages, sends or repairs;
it refuses the affected items with a closed reason code and the refusal is
audited by the caller.  ``force`` cannot bypass it.

Rollout: the code default is off (it changes staging behaviour), the demo
enables it with ``MSOE_DATA_HEALTH_BREAKER=on``.  The Day 5 suite calls the
assessment directly and drives staging with ``data_health=True``.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import psycopg2
import psycopg2.extras

from db_config import pg_connect
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 5
DEFAULT_REGISTER_PCT = 80.0
DEFAULT_SIS_MAX_AGE_HOURS = 4.0
CONNECTOR = os.environ.get("MSOE_DATA_HEALTH_CONNECTOR", "gibbon")

REGISTER_INCOMPLETE = "UPSTREAM_REGISTER_INCOMPLETE"
SIS_SYNC_STALE = "SIS_SYNC_STALE"
#: Reason codes a human override cannot bypass.
NON_BYPASSABLE = frozenset({REGISTER_INCOMPLETE, SIS_SYNC_STALE})


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def thresholds() -> dict[str, Any]:
    return {
        "register_pct": _env_float("MSOE_DATA_HEALTH_REGISTER_PCT",
                                   DEFAULT_REGISTER_PCT),
        "sis_max_age_hours": _env_float("MSOE_DATA_HEALTH_SIS_MAX_HOURS",
                                        DEFAULT_SIS_MAX_AGE_HOURS),
    }


def enabled(explicit: Optional[bool] = None) -> bool:
    """Explicit wins; otherwise the environment flag (default off)."""
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("MSOE_DATA_HEALTH_BREAKER", "off").strip().lower()
    return raw in {"on", "1", "true", "yes"}


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = [dict(row) for row in cur.fetchall()]
        conn.rollback()
        return rows
    finally:
        conn.close()


def _table_present(table: str) -> bool:
    rows = _rows("SELECT to_regclass(%s) AS reg", (f"public.{table}",))
    return bool(rows and rows[0].get("reg"))


# ---------------------------------------------------------------------------
# Registers
# ---------------------------------------------------------------------------

@school_scoped
def register_status(school_id: str, day: date,
                    grade_levels: Optional[Iterable[int]] = None) -> list[dict[str, Any]]:
    """Active students vs present marks for the requested grades."""
    if not _table_present("attendance_logs"):
        return []
    rows = _rows(
        """
        SELECT s.grade_level,
               COUNT(DISTINCT s.student_id) AS active,
               COUNT(DISTINCT a.student_id) FILTER (
                   WHERE a.status = 'present') AS present,
               COUNT(DISTINCT a.student_id) AS marked
          FROM students s
          LEFT JOIN attendance_logs a
                 ON a.student_id = s.student_id
                AND a.attendance_date = %s
                AND a.school_id = s.school_id
         WHERE s.school_id = %s AND s.is_active
         GROUP BY s.grade_level
         ORDER BY s.grade_level ASC
        """,
        (day, school_id),
    )
    wanted = {int(g) for g in (grade_levels or [])}
    out: list[dict[str, Any]] = []
    for row in rows:
        grade = int(row["grade_level"])
        if wanted and grade not in wanted:
            continue
        active = int(row["active"] or 0)
        present = int(row["present"] or 0)
        marked = int(row["marked"] or 0)
        completeness = round(present / active * 100.0, 2) if active else 0.0
        out.append({
            "grade_level": grade,
            "active": active,
            "present": present,
            "marked": marked,
            "completeness_pct": completeness,
        })
    return out


def _sis_sync(school_id: str,
              now: datetime) -> dict[str, Any]:
    """Last successful sync age, or ``UNKNOWN`` when nothing is recorded."""
    cfg = thresholds()
    last_raw: Optional[str] = None
    try:
        from connectors.state import default_store
        last_raw = default_store().get(CONNECTOR, school_id, "last_success_at")
    except Exception:
        last_raw = None
    if not last_raw:
        return {
            "status": "UNKNOWN",
            "connector": CONNECTOR,
            "last_success_at": None,
            "age_hours": None,
            "max_age_hours": cfg["sis_max_age_hours"],
        }
    try:
        stamp = datetime.fromisoformat(str(last_raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
    except ValueError:
        return {
            "status": "UNKNOWN",
            "connector": CONNECTOR,
            "last_success_at": str(last_raw),
            "age_hours": None,
            "max_age_hours": cfg["sis_max_age_hours"],
        }
    age_hours = round((now - stamp).total_seconds() / 3600.0, 2)
    return {
        "status": "STALE" if age_hours > cfg["sis_max_age_hours"] else "OK",
        "connector": CONNECTOR,
        "last_success_at": stamp.isoformat(),
        "age_hours": age_hours,
        "max_age_hours": cfg["sis_max_age_hours"],
    }


@school_scoped
def assess(school_id: str, *,
           day: Optional[date] = None,
           grade_levels: Optional[Iterable[int]] = None,
           now_utc: Optional[datetime] = None,
           register_pct: Optional[float] = None) -> dict[str, Any]:
    """Read-only data-health assessment for the requested grades."""
    now = now_utc or datetime.now(timezone.utc)
    target = day or now.date()
    cfg = thresholds()
    floor = float(cfg["register_pct"] if register_pct is None else register_pct)

    requested = sorted({int(g) for g in (grade_levels or [])})
    sections: list[dict[str, Any]] = []
    for section in register_status(school_id, target, requested or None):
        status = "OK"
        reason = None
        if section["active"] == 0:
            status = "EMPTY_GRADE"
            reason = "NO_ACTIVE_STUDENTS"
        elif section["completeness_pct"] < floor:
            status = "INCOMPLETE"
            reason = REGISTER_INCOMPLETE
        sections.append({**section, "status": status, "reason_code": reason,
                         "threshold_pct": floor})

    sis = _sis_sync(school_id, now)
    blockers = [
        {"reason_code": REGISTER_INCOMPLETE, "scope": "grade",
         "grade_level": section["grade_level"],
         "detail": (f"{section['present']}/{section['active']} present "
                    f"({section['completeness_pct']}% < {floor}%)")}
        for section in sections if section["status"] == "INCOMPLETE"
    ]
    if sis["status"] == "STALE":
        blockers.append({
            "reason_code": SIS_SYNC_STALE, "scope": "school",
            "detail": (f"last sync {sis['age_hours']}h ago "
                       f"(> {sis['max_age_hours']}h)"),
        })

    return {
        "status": "BLOCKED" if blockers else "OK",
        "school_id": school_id,
        "date": target.isoformat(),
        "generated_at": now.isoformat(),
        "register_pct": floor,
        "sections": sections,
        "sis": sis,
        "blockers": blockers,
        "alan_can_write": False,
    }


@school_scoped
def blocked_grades(school_id: str, grades: Iterable[int], *,
                   day: Optional[date] = None,
                   now_utc: Optional[datetime] = None) -> dict[int, str]:
    """``{grade_level: reason_code}`` for grades the breaker blocks."""
    wanted = sorted({int(g) for g in grades})
    if not wanted:
        return {}
    try:
        health = assess(school_id, day=day, grade_levels=wanted,
                        now_utc=now_utc)
    except Exception:
        # A broken health check must not silently block a real notice.
        return {}
    blocked: dict[int, str] = {}
    for blocker in health["blockers"]:
        if blocker["scope"] == "grade":
            blocked[int(blocker["grade_level"])] = str(blocker["reason_code"])
    if health["sis"]["status"] == "STALE":
        for grade in wanted:
            blocked.setdefault(grade, SIS_SYNC_STALE)
    return blocked


__all__ = [
    "NON_BYPASSABLE",
    "REGISTER_INCOMPLETE",
    "SIS_SYNC_STALE",
    "assess",
    "blocked_grades",
    "enabled",
    "register_status",
    "thresholds",
]
