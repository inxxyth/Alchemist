"""Governed school reads and the capability-discovery tools."""

from __future__ import annotations

import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import psycopg2
import pytest

import main
import policy_pack
from agent import school_query
from agent.tools import TOOLS, ToolContext
from alan.ddl import PG_CONFIG, ensure_schema

ALL_PERMISSIONS = frozenset(main.ALL_PERMISSIONS)


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _ctx(sid: str, permissions: frozenset[str] = ALL_PERMISSIONS) -> ToolContext:
    return ToolContext(
        school_id=sid, actor="query_test", role="service",
        permissions=permissions, run_id="query-run",
        deadline_at=10**12, services=main._agent_services(),
    )


@pytest.fixture()
def tenant():
    ensure_schema()
    sid = f"query_{uuid.uuid4().hex[:10]}"
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for index in range(2):
                cur.execute(
                    """
                    INSERT INTO students
                        (school_id, source_student_id, first_name, last_name,
                         gender, grade_level, curriculum_track, school_name,
                         emirate, nationality, parent_full_name, parent_email,
                         parent_phone, vaccination_status, enrollment_date,
                         is_active)
                    VALUES (%s,%s,%s,%s,'F',9,'British','Synthetic School',
                            'Dubai','UAE','Synthetic Parent',
                            'parent@example.test','+971500000111',
                            'up_to_date',DATE '2025-09-01',TRUE)
                    RETURNING student_id
                    """,
                    (sid, f"QUERY-{index}", "Synthetic", "Student"),
                )
                student_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO attendance_logs
                        (school_id, student_id, attendance_date, status,
                         minutes_present)
                    VALUES (%s,%s,%s,%s,0)
                    """,
                    (sid, student_id, date(2026, 11, 2),
                     "absent" if index == 0 else "present"),
                )
        conn.commit()
    finally:
        conn.close()
    policy_pack.register_school_pack(sid, policy_pack.default_pack_dir())
    try:
        yield sid
    finally:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM attendance_logs WHERE school_id=%s", (sid,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (sid,))
            conn.commit()
        finally:
            conn.close()
        policy_pack.clear_school_pack_registry()


def test_catalog_is_permission_filtered_and_hides_forbidden_views():
    dashboard = school_query.catalog(frozenset({"dashboard"}))
    assert [view["view"] for view in dashboard] == ["students_active"]
    with pytest.raises(school_query.QueryError, match="not available"):
        school_query.build_sql(
            {"view": "clinic_episodes_coded", "select": ["status"]},
            frozenset({"dashboard"}), "test_school",
        )
    with pytest.raises(school_query.QueryError, match="not available"):
        school_query.build_sql(
            {"view": "not_a_view", "select": ["status"]},
            frozenset({"dashboard"}), "test_school",
        )


def test_build_sql_parameterises_filters_and_clamps_limit():
    sql, params, evidence = school_query.build_sql(
        {
            "view": "students_active",
            "select": ["grade_level"],
            "filters": [{"field": "grade_level", "op": "eq", "value": 9}],
            "limit": 9999,
        },
        frozenset({"dashboard"}), "test_school",
    )
    assert "q.grade_level = %s" in sql
    assert "9999" not in sql
    assert params[-1] == school_query.MAX_ROWS
    assert 9 in params
    assert evidence["view"] == "students_active"


def test_build_sql_rejects_pii_free_text_and_unsafe_aggregates():
    with pytest.raises(school_query.QueryError, match="not available"):
        school_query.build_sql(
            {"view": "students_active", "select": ["parent_email"]},
            frozenset({"dashboard"}), "test_school",
        )
    with pytest.raises(school_query.QueryError, match="contains"):
        school_query.build_sql(
            {
                "view": "students_active",
                "select": ["grade_level"],
                "filters": [{"field": "grade_level", "op": "contains",
                             "value": "9"}],
            },
            frozenset({"dashboard"}), "test_school",
        )


def test_execute_query_is_tenant_scoped_and_counts_real_rows(tenant):
    rows, evidence = school_query.execute_query(
        main._agent_services(), tenant, ALL_PERMISSIONS,
        {
            "view": "attendance_daily",
            "select": ["attendance_date", "status"],
            "filters": [{"field": "grade_level", "op": "eq", "value": 9}],
            "group_by": ["attendance_date", "status"],
            "aggregates": [{"function": "count", "field": "*",
                            "alias": "entries"}],
            "limit": 50,
        },
    )
    assert len(rows) == 2
    assert sum(row["entries"] for row in rows) == 2
    assert evidence["row_count"] == 2
    assert evidence["source"] == "governed_query"
    other_rows, other_evidence = school_query.execute_query(
        main._agent_services(), "another_school", ALL_PERMISSIONS,
        {"view": "attendance_daily", "select": ["attendance_date"]},
    )
    assert other_rows == []
    assert other_evidence["row_count"] == 0


def test_school_query_tool_returns_evidence_and_zero_is_grounded(tenant):
    result = TOOLS["school.query"].handler(
        _ctx(tenant),
        {
            "view": "students_active",
            "select": ["grade_level"],
            "filters": [{"field": "grade_level", "op": "eq", "value": 99}],
        },
    )
    assert result.ok is True
    assert result.observation["row_count"] == 0
    assert result.evidence[0]["kind"] == "school_query"
    assert result.evidence[0]["row_count"] == 0

    result = TOOLS["school.query"].handler(
        _ctx(tenant),
        {"view": "students_active", "select": ["parent_email"], "school_id": "test_school"},
    )
    assert result.refusal_code == "ARGS_INVALID"


def test_discovery_and_context_tools_are_permission_scoped(tenant):
    ctx = _ctx(tenant)
    catalog = TOOLS["school.catalog"].handler(ctx, {})
    assert catalog.ok is True
    assert catalog.observation["view_count"] >= 1
    assert any(view["view"] == "students_active"
               for view in catalog.observation["views"])

    listed = TOOLS["capability.list"].handler(ctx, {})
    assert listed.ok is True
    names = {tool["name"] for tool in listed.observation["tools"]}
    assert "roster.query" in names
    assert "notification.draft" in names

    described = TOOLS["capability.describe"].handler(
        ctx, {"names": ["roster.query", "not.a.tool"]})
    assert described.ok is True
    assert [tool["name"] for tool in described.observation["tools"]] == [
        "roster.query"]

    limited = TOOLS["capability.describe"].handler(
        _ctx(tenant, frozenset({"chat"})), {"names": ["notification.draft"]})
    assert limited.observation["tools"] == []


def test_school_context_and_policy_get_are_grounded(tenant):
    context = TOOLS["school.context"].handler(_ctx(tenant), {})
    assert context.ok is True
    assert context.observation["context"]["local_date"]
    assert context.evidence[0]["kind"] == "school_context"

    search = TOOLS["policy.search"].handler(
        _ctx(tenant), {"query": "attendance"})
    assert search.ok is True
    matches = search.observation["matches"]
    if matches:
        clause_id = matches[0]["clause_id"]
        loaded = TOOLS["policy.get"].handler(
            _ctx(tenant), {"clause_id": clause_id})
        assert loaded.ok is True
        assert loaded.evidence[0]["clause_id"] == clause_id
        assert loaded.observation["excerpt"]

    assert TOOLS["policy.get"].handler(
        _ctx(tenant), {"clause_id": "missing.md:1"}).refusal_code == "NO_EVIDENCE"


def test_aggregate_accepts_fn_as_the_function_alias():
    """Models often write {"fn": "count"}; accept it and keep validation."""
    sql, params, evidence = school_query.build_sql(
        {
            "view": "attendance_daily",
            "select": ["attendance_date"],
            "group_by": ["attendance_date"],
            "aggregates": [{"fn": "count", "field": "*", "alias": "entries"}],
        },
        ALL_PERMISSIONS, "test_school",
    )
    assert "COUNT(*)" in sql
    assert evidence["aggregates"] == ["entries"]


def test_symbolic_filter_operators_and_aggregate_aliases():
    """The model writes ``>=`` and ``as``; the compiler must accept both."""
    sql, params, evidence = school_query.build_sql(
        {
            "view": "clinic_episodes_coded",
            "select": ["triage_level", "status"],
            "filters": [
                {"field": "opened_at", "op": ">=", "value": "2026-12-01"},
                {"field": "opened_at", "operator": "<", "value": "2027-01-01"},
            ],
            "group_by": ["triage_level", "status"],
            "aggregates": [{
                "as": "visit_count", "op": "count", "field": "episode_id",
            }],
            "order_by": [{"field": "visit_count", "dir": "desc"}],
        },
        ALL_PERMISSIONS, "test_school",
    )
    assert "q.opened_at >= %s" in sql
    assert "q.opened_at < %s" in sql
    assert "COUNT(q.episode_id) AS visit_count" in sql
    assert "ORDER BY visit_count DESC" in sql
    assert evidence["aggregates"] == ["visit_count"]


def test_date_filters_are_citable_but_other_values_are_not_echoed():
    _, _, evidence = school_query.build_sql(
        {
            "view": "clinic_episodes_coded",
            "select": ["triage_level"],
            "filters": [
                {"field": "opened_at", "op": ">=", "value": "2026-12-01"},
                {"field": "triage_level", "op": "eq", "value": "urgent"},
            ],
        },
        ALL_PERMISSIONS, "test_school",
    )
    assert evidence["filters"] == [
        {"field": "opened_at", "op": "gte", "value": "2026-12-01"},
        {"field": "triage_level", "op": "eq"},
    ]
