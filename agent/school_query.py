"""Governed, declarative school reads for the agentic planner.

The model may ask for a shape, never SQL.  This module validates the view,
columns, filters and aggregates, binds every value, injects the authenticated
tenant and returns bounded rows.  Regulated calculations remain in the domain
tools, which are still available to the planner.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

MAX_ROWS = 100
MAX_FILTERS = 10
MAX_ORDER = 4
MAX_AGGREGATES = 5


class QueryError(ValueError):
    """A query is outside the governed read contract."""


@dataclass(frozen=True)
class ViewSpec:
    name: str
    description: str
    permission: str
    source_sql: str
    fields: frozenset[str]
    groupable: frozenset[str]
    date_fields: frozenset[str] = frozenset()
    searchable: frozenset[str] = frozenset()


VIEWS: dict[str, ViewSpec] = {
    "students_active": ViewSpec(
        name="students_active",
        description="Active students with safe demographic and enrolment fields.",
        permission="dashboard",
        source_sql=(
            "SELECT s.school_id, s.student_id, s.grade_level, s.gender, "
            "s.curriculum_track, s.emirate, s.vaccination_status, "
            "s.enrollment_date, s.is_active "
            "FROM students s WHERE s.is_active = TRUE"
        ),
        fields=frozenset({
            "student_id", "grade_level", "gender", "curriculum_track",
            "emirate", "vaccination_status", "enrollment_date", "is_active",
        }),
        groupable=frozenset({
            "grade_level", "gender", "curriculum_track", "emirate",
            "vaccination_status", "enrollment_date",
        }),
        date_fields=frozenset({"enrollment_date"}),
    ),
    "attendance_daily": ViewSpec(
        name="attendance_daily",
        description="Daily attendance rows with grade and curriculum context.",
        permission="compliance",
        source_sql=(
            "SELECT a.school_id, a.attendance_id, a.attendance_date, a.status, "
            "a.minutes_present, s.grade_level, s.curriculum_track "
            "FROM attendance_logs a "
            "JOIN students s ON s.student_id = a.student_id "
            "AND s.school_id = a.school_id WHERE TRUE"
        ),
        fields=frozenset({
            "attendance_id", "attendance_date", "status", "minutes_present",
            "grade_level", "curriculum_track",
        }),
        groupable=frozenset({
            "attendance_date", "status", "grade_level", "curriculum_track",
        }),
        date_fields=frozenset({"attendance_date"}),
    ),
    "clinic_episodes_coded": ViewSpec(
        name="clinic_episodes_coded",
        description="Coded clinic episode fields without complaint free text.",
        permission="clinic",
        source_sql=(
            "SELECT e.school_id, e.episode_id, e.student_id, e.opened_at, e.closed_at, "
            "e.arrival_source, e.triage_level, e.status, e.safeguarding_flag "
            "FROM clinic_episodes e WHERE TRUE"
        ),
        fields=frozenset({
            "episode_id", "student_id", "opened_at", "closed_at",
            "arrival_source", "triage_level", "status", "safeguarding_flag",
        }),
        groupable=frozenset({
            "arrival_source", "triage_level", "status", "safeguarding_flag",
        }),
        date_fields=frozenset({"opened_at", "closed_at"}),
    ),
    "grading_submissions_safe": ViewSpec(
        name="grading_submissions_safe",
        description="Grading queue status and marks without student names.",
        permission="curriculum",
        source_sql=(
            "SELECT g.school_id, g.submission_id, g.assessment_id, g.student_id, "
            "g.status, g.total_score, g.max_score, g.percentage, "
            "g.requires_human_review, g.created_at "
            "FROM grading_submissions g WHERE TRUE"
        ),
        fields=frozenset({
            "submission_id", "assessment_id", "student_id", "status",
            "total_score", "max_score", "percentage",
            "requires_human_review", "created_at",
        }),
        groupable=frozenset({
            "assessment_id", "status", "requires_human_review",
        }),
        date_fields=frozenset({"created_at"}),
    ),
    "staff_leave_safe": ViewSpec(
        name="staff_leave_safe",
        description="Staff leave rows without a free-text reason.",
        permission="executive",
        source_sql=(
            "SELECT l.school_id, l.leave_id, l.staff_id, l.leave_date, l.periods, "
            "l.status, s.role AS staff_role "
            "FROM leave_requests l "
            "JOIN staff s ON s.staff_id = l.staff_id "
            "AND s.school_id = l.school_id WHERE TRUE"
        ),
        fields=frozenset({
            "leave_id", "staff_id", "leave_date", "periods", "status",
            "staff_role",
        }),
        groupable=frozenset({
            "leave_date", "status", "staff_role", "staff_id",
        }),
        date_fields=frozenset({"leave_date"}),
    ),
    "timetable_slots_safe": ViewSpec(
        name="timetable_slots_safe",
        description="Timetable slots for authorised timetable readers.",
        permission="timetable.generate",
        source_sql=(
            "SELECT t.school_id, t.slot_id, t.class_name, t.subject, t.teacher_ref, "
            "t.room, t.day_of_week, t.period, t.term "
            "FROM timetable_slots t WHERE TRUE"
        ),
        fields=frozenset({
            "slot_id", "class_name", "subject", "teacher_ref", "room",
            "day_of_week", "period", "term",
        }),
        groupable=frozenset({
            "class_name", "subject", "teacher_ref", "room", "day_of_week",
            "period", "term",
        }),
        searchable=frozenset({"class_name", "subject", "teacher_ref", "room"}),
    ),
    "approval_actions_safe": ViewSpec(
        name="approval_actions_safe",
        description="Approval status and category without payload or reasons.",
        permission="approvals",
        source_sql=(
            "SELECT a.school_id, a.action_id, a.action, a.category, a.status, "
            "a.created_at, a.resolved_at "
            "FROM approval_actions a WHERE TRUE"
        ),
        fields=frozenset({
            "action_id", "action", "category", "status", "created_at",
            "resolved_at",
        }),
        groupable=frozenset({
            "action", "category", "status", "created_at", "resolved_at",
        }),
        date_fields=frozenset({"created_at", "resolved_at"}),
    ),
}

_OPERATORS = frozenset({
    "eq", "neq", "gt", "gte", "lt", "lte", "in", "between", "contains",
})
_OPERATOR_ALIASES = {
    "=": "eq", "==": "eq", "!=": "neq", "<>": "neq",
    ">": "gt", ">=": "gte", "<": "lt", "<=": "lte",
}
_AGGREGATES = frozenset({"count", "sum", "avg", "min", "max"})
_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]{0,48}$")
_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def allowed_views(permissions: frozenset[str]) -> dict[str, ViewSpec]:
    return {
        name: view for name, view in VIEWS.items()
        if view.permission in permissions
    }


def catalog(permissions: frozenset[str]) -> list[dict[str, Any]]:
    """Describe only views the caller may use; never enumerate denied ones."""
    return [
        {
            "view": view.name,
            "description": view.description,
            "fields": sorted(view.fields),
            "group_by": sorted(view.groupable),
            "date_fields": sorted(view.date_fields),
            "searchable": sorted(view.searchable),
        }
        for view in allowed_views(permissions).values()
    ]


def _field(view: ViewSpec, value: Any) -> str:
    field = str(value or "").strip().lower()
    if field not in view.fields:
        raise QueryError(f"field '{field or '?'}' is not available in this view")
    return field


def _limit(value: Any) -> int:
    try:
        number = int(value if value is not None else 100)
    except (TypeError, ValueError) as exc:
        raise QueryError("limit must be an integer") from exc
    return max(1, min(number, MAX_ROWS))


def _value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        raise QueryError("filter values must be scalar")
    return value


def _compile_filter(where: list[str], params: list[Any],
                    view: ViewSpec, item: Any) -> None:
    if not isinstance(item, dict):
        raise QueryError("each filter must be an object")
    field = _field(view, item.get("field"))
    op = str(item.get("op") or item.get("operator") or "eq").strip().lower()
    op = _OPERATOR_ALIASES.get(op, op)
    if op not in _OPERATORS:
        raise QueryError(f"operator '{op}' is not allowed")
    if op == "contains" and field not in view.searchable:
        raise QueryError(f"contains is not allowed for field '{field}'")
    value = item.get("value")
    if op == "in":
        if not isinstance(value, list) or not value:
            raise QueryError("in requires a non-empty list")
        if len(value) > 50:
            raise QueryError("in accepts at most 50 values")
        values = [_value(item_value) for item_value in value]
        where.append(f"q.{field} = ANY(%s)")
        params.append(values)
        return
    if op == "between":
        if not isinstance(value, list) or len(value) != 2:
            raise QueryError("between requires two values")
        where.append(f"q.{field} BETWEEN %s AND %s")
        params.extend([_value(value[0]), _value(value[1])])
        return
    if op == "contains":
        where.append(f"q.{field} ILIKE %s")
        params.append(f"%{str(value or '')[:100]}%")
        return
    operators = {
        "eq": "=", "neq": "<>", "gt": ">", "gte": ">=",
        "lt": "<", "lte": "<=",
    }
    where.append(f"q.{field} {operators[op]} %s")
    params.append(_value(value))


def _evidence_filters(view: ViewSpec,
                      filters: Sequence[Any]) -> list[dict[str, Any]]:
    """Describe the applied filters without echoing non-date values.

    A date range is part of the answer's scope and must be citable. Other
    filter values can be names or free text, so only the field and operator
    are recorded for those.
    """
    entries: list[dict[str, Any]] = []
    for item in filters or []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "").strip().lower()
        op = str(item.get("op") or item.get("operator") or "eq").strip().lower()
        op = _OPERATOR_ALIASES.get(op, op)
        entry: dict[str, Any] = {"field": field, "op": op}
        if field in view.date_fields:
            entry["value"] = item.get("value")
        entries.append(entry)
    return entries


def _compile_aggregate(view: ViewSpec, item: Any) -> tuple[str, str]:
    if not isinstance(item, dict):
        raise QueryError("each aggregate must be an object")
    function = str(
        item.get("function") or item.get("fn") or item.get("op") or ""
    ).lower()
    if function not in _AGGREGATES:
        raise QueryError(
            "each aggregate needs function (or fn) one of: "
            + ", ".join(sorted(_AGGREGATES)))
    alias = str(item.get("alias") or item.get("as") or f"{function}_value").lower()
    if not _ALIAS_RE.match(alias):
        raise QueryError("aggregate aliases must be lowercase identifiers")
    field = item.get("field")
    if function == "count" and field in (None, "", "*"):
        return "COUNT(*)::bigint", alias
    field_name = _field(view, field)
    if field not in view.groupable and function in {"sum", "avg", "min", "max"}:
        raise QueryError(f"{function} is not allowed for field '{field_name}'")
    return f"{function.upper()}(q.{field_name})", alias


def build_sql(args: dict[str, Any], permissions: frozenset[str],
              school_id: str) -> tuple[str, list[Any], dict[str, Any]]:
    """Compile a safe SQL statement and its bound parameters.

    ``school_id`` is an explicit argument, never a value read from the model
    payload. The public helper therefore cannot be called with a foreign
    tenant by accident.
    """
    if not isinstance(args, dict):
        raise QueryError("query must be an object")
    view_name = str(args.get("view") or "").strip().lower()
    allowed = allowed_views(permissions)
    if view_name not in allowed:
        # The same message for unknown and forbidden views avoids enumeration.
        raise QueryError("view is not available")
    view = allowed[view_name]
    select = args.get("select") or []
    if not isinstance(select, list) or not select or len(select) > 20:
        raise QueryError("select must contain 1–20 fields")
    selected = [_field(view, field) for field in select]
    group_by = args.get("group_by") or []
    if not isinstance(group_by, list) or len(group_by) > 10:
        raise QueryError("group_by must be a list of at most 10 fields")
    grouped = [_field(view, field) for field in group_by]
    if any(field not in view.groupable for field in grouped):
        raise QueryError("group_by contains a non-groupable field")

    aggregates = args.get("aggregates") or []
    if not isinstance(aggregates, list) or len(aggregates) > MAX_AGGREGATES:
        raise QueryError("aggregates must contain at most five entries")
    compiled_aggregates = [_compile_aggregate(view, item) for item in aggregates]

    select_parts = [f"q.{field}" for field in selected]
    select_parts.extend(f"{expression} AS {alias}"
                        for expression, alias in compiled_aggregates)
    where: list[str] = []
    params: list[Any] = [str(school_id or "")]
    if not params[0]:
        raise QueryError("tenant scope is missing")
    filters = args.get("filters") or []
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise QueryError("filters must contain at most ten entries")
    for item in filters:
        _compile_filter(where, params, view, item)
    sql = (
        f"SELECT {', '.join(select_parts)} FROM ({view.source_sql}) AS q "
        "WHERE q.school_id = %s"
    )
    if where:
        sql += " AND " + " AND ".join(where)
    if grouped:
        sql += " GROUP BY " + ", ".join(f"q.{field}" for field in grouped)
    order_by = args.get("order_by") or []
    if not isinstance(order_by, list) or len(order_by) > MAX_ORDER:
        raise QueryError("order_by must contain at most four entries")
    order_parts: list[str] = []
    aliases = {alias for _, alias in compiled_aggregates} | set(selected)
    for item in order_by:
        if not isinstance(item, dict):
            raise QueryError("each order_by entry must be an object")
        field = str(item.get("field") or "").lower()
        if field not in aliases and field not in compiled_aggregates:
            raise QueryError("order_by field is not selected")
        direction = str(item.get("direction") or item.get("dir") or "asc").lower()
        if direction not in {"asc", "desc"}:
            raise QueryError("order direction must be asc or desc")
        order_parts.append(f"{field} {direction.upper()}")
    if order_parts:
        sql += " ORDER BY " + ", ".join(order_parts)
    limit = _limit(args.get("limit"))
    sql += " LIMIT %s"
    params.append(limit)
    evidence = {
        "view": view.name,
        "fields": selected,
        "group_by": grouped,
        "aggregates": [alias for _, alias in compiled_aggregates],
        "filters": _evidence_filters(view, filters),
        "limit": limit,
    }
    return sql, params, evidence


def execute_query(services: Any, school_id: str, permissions: frozenset[str],
                  args: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run one bounded query and return rows plus a safe evidence description."""
    if not school_id:
        raise QueryError("tenant scope is missing")
    payload = dict(args or {})
    sql, params, evidence = build_sql(payload, permissions, school_id)
    with services.pg_cursor() as (cur, _conn):
        try:
            cur.execute("SET LOCAL statement_timeout = '2000ms'")
        except Exception:
            # A test cursor may not support SET LOCAL; the query is still
            # parameterised and row-bounded.
            pass
        cur.execute(sql, tuple(params))
        columns = [description[0] for description in cur.description]
        rows = [dict(zip(columns, row)) for row in cur.fetchall()]
    evidence.update({
        "source": "governed_query",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "row_count": len(rows),
        "query_hash": hashlib.sha256(
            json.dumps({"sql": sql, "view": evidence["view"]}, sort_keys=True)
            .encode("utf-8")
        ).hexdigest()[:16],
    })
    return rows, evidence


__all__ = [
    "MAX_ROWS",
    "QueryError",
    "VIEWS",
    "allowed_views",
    "build_sql",
    "catalog",
    "execute_query",
]
