"""Compact, permission-scoped school context for the planner.

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

The context is a *map*, not the database: counts and freshness that orient the
model before it chooses tools. Every section is a real query, a section the
caller may not see is omitted, and an unreadable table is named rather than
reported as zero. No student, parent, contact or free-text record is included.

The planner still has to cite tool evidence for an answer; context counts are
orientation only. That keeps the no-invented-facts gate intact while giving the
model the school's current shape.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

GST = ZoneInfo("Asia/Dubai")

#: Section -> the tool permission that may see it.
SECTION_PERMISSIONS: dict[str, str] = {
    "roster": "dashboard",
    "attendance": "compliance",
    "clinic": "clinic",
    "grading": "curriculum",
    "staffing": "executive",
    "sen": "compliance",
    "approvals": "dashboard",
    "artifacts": "chat",
    "connectors": "dashboard",
}


def _query(services: Any, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Run one read in its own pooled connection so one failure cannot abort."""
    with services.pg_cursor() as (cur, _conn):
        cur.execute(sql, params)
        columns = [description[0] for description in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def _section(services: Any, sql: str,
             params: tuple[Any, ...]) -> dict[str, Any]:
    try:
        rows = _query(services, sql, params)
    except Exception as exc:  # noqa: BLE001 - a missing table is named
        return {"status": "UNAVAILABLE", "reason": type(exc).__name__}
    return {"status": "OK", "rows": rows}


def _count(row: Optional[dict[str, Any]], key: str = "count") -> int:
    try:
        return int((row or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0


def build_school_context(*, services: Any, school_id: str,
                         permissions: frozenset[str],
                         now: Optional[datetime] = None) -> dict[str, Any]:
    """A small context map for one school turn. Read-only and tenant-scoped."""
    when = now or datetime.now(GST)
    if when.tzinfo is None:
        when = when.replace(tzinfo=GST)
    local = when.astimezone(GST)
    context: dict[str, Any] = {
        "generated_at": when.isoformat(),
        "local_date": local.date().isoformat(),
        "weekday": local.strftime("%A"),
        "local_time_gst": local.isoformat(),
        "sections": {},
    }
    sections = context["sections"]

    def allowed(name: str) -> bool:
        return SECTION_PERMISSIONS[name] in permissions

    if allowed("roster"):
        result = _section(
            services,
            "SELECT COUNT(*) AS count FROM students "
            "WHERE school_id = %s AND is_active = TRUE", (school_id,))
        if result["status"] == "OK":
            result["active_students"] = _count(result["rows"][0])
            result.pop("rows", None)
        sections["roster"] = result

    if allowed("attendance"):
        result = _section(
            services,
            "SELECT COUNT(DISTINCT student_id) AS students, "
            "COUNT(*) AS absences FROM attendance_logs "
            "WHERE school_id = %s AND status = 'absent' "
            "AND attendance_date >= CURRENT_DATE - INTERVAL '30 days'",
            (school_id,))
        if result["status"] == "OK":
            row = result["rows"][0] if result["rows"] else {}
            result["students_with_absences"] = _count(row, "students")
            result["absence_rows"] = _count(row, "absences")
            result.pop("rows", None)
        sections["attendance"] = result

    if allowed("clinic"):
        result = _section(
            services,
            "SELECT COUNT(*) FILTER (WHERE status <> 'CLOSED') AS open_episodes, "
            "COUNT(*) AS episodes_30d FROM clinic_episodes "
            "WHERE school_id = %s "
            "AND opened_at >= NOW() - INTERVAL '30 days'", (school_id,))
        if result["status"] == "OK":
            row = result["rows"][0] if result["rows"] else {}
            result["open_episodes"] = _count(row, "open_episodes")
            result["episodes_last_30d"] = _count(row, "episodes_30d")
            result.pop("rows", None)
        sections["clinic"] = result

    if allowed("grading"):
        result = _section(
            services,
            "SELECT status, COUNT(*) AS count FROM grading_submissions "
            "WHERE school_id = %s GROUP BY status ORDER BY status",
            (school_id,))
        if result["status"] == "OK":
            result["by_status"] = {
                str(row["status"]): _count(row) for row in result["rows"]
            }
            result["awaiting_review"] = sum(
                count for status, count in result["by_status"].items()
                if status in {"NEEDS_REVIEW", "READY", "PENDING_APPROVAL"}
            )
            result.pop("rows", None)
        sections["grading"] = result

    if allowed("staffing"):
        today = local.date()
        end = today + timedelta(days=7)
        result = _section(
            services,
            "SELECT COUNT(*) AS leave_days FROM leave_requests "
            "WHERE school_id = %s AND leave_date >= %s AND leave_date < %s "
            "AND status NOT IN ('REJECTED','CANCELLED')",
            (school_id, today, end))
        if result["status"] == "OK":
            result["leave_days_next_7d"] = _count(result["rows"][0])
            result.pop("rows", None)
        sections["staffing"] = result

    if allowed("sen"):
        result = _section(
            services,
            "SELECT COUNT(*) AS profiles, "
            "COUNT(*) FILTER (WHERE iep_review_date < CURRENT_DATE) AS overdue "
            "FROM sen_profiles WHERE school_id = %s", (school_id,))
        if result["status"] == "OK":
            row = result["rows"][0] if result["rows"] else {}
            result["profiles"] = _count(row, "profiles")
            result["overdue_reviews"] = _count(row, "overdue")
            result.pop("rows", None)
        sections["sen"] = result

    if allowed("approvals"):
        result = _section(
            services,
            "SELECT COUNT(*) AS count FROM approval_actions "
            "WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'",
            (school_id,))
        if result["status"] == "OK":
            result["pending_approvals"] = _count(result["rows"][0])
            result.pop("rows", None)
        sections["approvals"] = result

    if allowed("artifacts"):
        result = _section(
            services,
            "SELECT COUNT(*) AS count FROM chat_artifacts "
            "WHERE school_id = %s", (school_id,))
        if result["status"] == "OK":
            result["artifacts"] = _count(result["rows"][0])
            result.pop("rows", None)
        sections["artifacts"] = result

    if allowed("connectors"):
        result = _section(
            services,
            "SELECT connector, COUNT(*) AS count FROM connector_accounts "
            "WHERE school_id = %s AND status = 'ACTIVE' "
            "GROUP BY connector ORDER BY connector", (school_id,))
        if result["status"] == "OK":
            result["active_accounts"] = {
                str(row["connector"]): _count(row) for row in result["rows"]
            }
            result.pop("rows", None)
        sections["connectors"] = result

    return context


def _line(label: str, section: dict[str, Any], detail: Callable[[], str]) -> str:
    if section.get("status") != "OK":
        return f"- {label}: unavailable ({section.get('reason') or 'unknown'})."
    return f"- {label}: {detail()}."


def build_orientation(now: Optional[datetime] = None) -> dict[str, Any]:
    """Date/weekday only: safe orientation for the agentic planner.

    The full context counts are a snapshot, not that run's evidence. A model
    that sees "14385 approvals" will put it in an answer it cannot cite. The
    agent must read tools for every school fact, so it gets the date only.
    """
    when = now or datetime.now(GST)
    if when.tzinfo is None:
        when = when.replace(tzinfo=GST)
    local = when.astimezone(GST)
    return {
        "local_date": local.date().isoformat(),
        "weekday": local.strftime("%A"),
        "local_time_gst": local.isoformat(),
    }


def render_orientation(context: dict[str, Any]) -> str:
    return (
        f"Date: {context.get('local_date')} ({context.get('weekday')}), "
        f"GST {context.get('local_time_gst')}. "
        "Use tools for every count and school fact."
    )


def render_context(context: dict[str, Any]) -> str:
    """Render the context as a short, PII-free prompt block."""
    sections = context.get("sections") or {}
    lines = [
        f"Date: {context.get('local_date')} ({context.get('weekday')}), "
        f"GST {context.get('local_time_gst')}.",
    ]
    if "roster" in sections:
        lines.append(_line(
            "Roster", sections["roster"],
            lambda: f"{sections['roster'].get('active_students', 0)} active student(s)"))
    if "attendance" in sections:
        lines.append(_line(
            "Attendance (30d)", sections["attendance"],
            lambda: (f"{sections['attendance'].get('students_with_absences', 0)} "
                     f"student(s) with absences, "
                     f"{sections['attendance'].get('absence_rows', 0)} row(s)")))
    if "clinic" in sections:
        lines.append(_line(
            "Clinic", sections["clinic"],
            lambda: (f"{sections['clinic'].get('open_episodes', 0)} open episode(s), "
                     f"{sections['clinic'].get('episodes_last_30d', 0)} in 30 days")))
    if "grading" in sections:
        lines.append(_line(
            "Grading", sections["grading"],
            lambda: (f"{sections['grading'].get('awaiting_review', 0)} awaiting "
                     "review")))
    if "staffing" in sections:
        lines.append(_line(
            "Staffing", sections["staffing"],
            lambda: (f"{sections['staffing'].get('leave_days_next_7d', 0)} leave "
                     "day(s) next 7 days")))
    if "sen" in sections:
        lines.append(_line(
            "SEN", sections["sen"],
            lambda: (f"{sections['sen'].get('profiles', 0)} profile(s), "
                     f"{sections['sen'].get('overdue_reviews', 0)} overdue review(s)")))
    if "approvals" in sections:
        lines.append(_line(
            "Approvals", sections["approvals"],
            lambda: (f"{sections['approvals'].get('pending_approvals', 0)} pending")))
    if "artifacts" in sections:
        lines.append(_line(
            "Artifacts", sections["artifacts"],
            lambda: f"{sections['artifacts'].get('artifacts', 0)} file(s)"))
    if "connectors" in sections:
        lines.append(_line(
            "Connectors", sections["connectors"],
            lambda: ", ".join(
                f"{name}={count}" for name, count in
                (sections["connectors"].get("active_accounts") or {}).items())
            or "none active"))
    lines.append(
        "Context counts orient the plan; cite tool evidence for every answer.")
    return "\n".join(lines)


__all__ = [
    "GST",
    "SECTION_PERMISSIONS",
    "build_orientation",
    "build_school_context",
    "render_context",
    "render_orientation",
]
