"""Deterministic school-data aggregates used by the AI agents (no PII)."""
from __future__ import annotations

import json

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.investigation.school_data import (
    query_school_records,
    school_data_tool_schema,
)
from evals.phase0.helpers import make_actor
from evals.synthetic import AS_OF, generate


def test_school_data_schema_and_domains_are_grounded_and_scoped() -> None:
    dataset = generate(as_of=AS_OF)
    actor = make_actor(roles=("principal",))
    schema = school_data_tool_schema()
    fn = schema["function"]
    assert fn["name"] == "query_school_records"
    assert set(fn["parameters"]["properties"]["domain"]["enum"]) == {
        "overview",
        "roster",
        "attendance",
        "assessment",
        "finance",
        "staff",
        "clinic",
        "compliance",
    }

    overview = query_school_records(dataset, actor, domain="overview", now=AS_OF)
    assert overview["status"] == "ok"
    assert overview["source"] == "connected_school_records"
    assert overview["facts"]["active_students"] > 0
    assert overview["facts"]["staff"] > 0

    roster = query_school_records(dataset, actor, domain="roster", now=AS_OF)
    assert roster["facts"]["active_students"] == overview["facts"]["active_students"]
    assert sum(roster["facts"]["by_grade"].values()) == roster["facts"]["active_students"]
    assert "display_name" not in json.dumps(roster)

    attendance = query_school_records(dataset, actor, domain="attendance", now=AS_OF)
    assert attendance["facts"]["events"] > 0
    assert attendance["facts"]["attendance_rate"] is not None
    assert 0.0 <= attendance["facts"]["attendance_rate"] <= 1.0

    assessment = query_school_records(dataset, actor, domain="assessment", now=AS_OF)
    assert assessment["facts"]["published_assessments"] > 0
    assert assessment["facts"]["graded_records"] > 0
    assert assessment["facts"]["average_percent"] is not None

    finance = query_school_records(dataset, actor, domain="finance", now=AS_OF)
    assert finance["facts"]["invoice_count"] > 0
    assert finance["facts"]["outstanding_aed"] >= finance["facts"]["overdue_aed"]
    assert finance["facts"]["overdue_aed"] > 0

    staff = query_school_records(dataset, actor, domain="staff", now=AS_OF)
    assert staff["facts"]["staff_total"] > 0
    assert "not connected" in staff["facts"]["caveat"].lower()

    compliance = query_school_records(dataset, actor, domain="compliance", now=AS_OF)
    assert compliance["facts"]["consents"]
    assert "Policy MCP" in compliance["facts"]["policy_note"]

    unknown = query_school_records(dataset, actor, domain="secrets")
    assert unknown["status"] == "error"

    outsider = make_actor(school_key="gamma", roles=("principal",))
    with pytest.raises(TenantViolation):
        query_school_records(dataset, outsider, domain="roster", now=AS_OF)


def test_school_data_enforces_role_policy_and_section_scope() -> None:
    dataset = generate(as_of=AS_OF)
    teacher = make_actor(
        roles=("teacher",),
        role_slug="syn-sec-alpha-8b",
    )
    roster = query_school_records(dataset, teacher, domain="roster", now=AS_OF)
    assert roster["status"] == "ok"
    assert roster["facts"]["active_students"] > 0
    assert set(roster["facts"]["by_section"]).issubset({"8B"})
    for denied in ("staff", "finance"):
        result = query_school_records(dataset, teacher, domain=denied, now=AS_OF)
        assert result["status"] == "refusal" and result["code"] == "ACL_DENIED"
        assert "ACL_DENIED" not in result["message"]
    clinic = query_school_records(dataset, teacher, domain="clinic", now=AS_OF)
    assert clinic["status"] in ("ok", "refusal")
    overview = query_school_records(dataset, teacher, domain="overview", now=AS_OF)
    assert "staff" not in overview["facts"]
    assert "fees_outstanding_aed" not in overview["facts"]

    principal = make_actor(roles=("principal",))
    full = query_school_records(dataset, principal, domain="roster", now=AS_OF)
    assert full["facts"]["active_students"] > roster["facts"]["active_students"]
    finance = make_actor(roles=("finance",))
    fin = query_school_records(dataset, finance, domain="finance", now=AS_OF)
    assert fin["status"] == "ok"
    denied_staff = query_school_records(dataset, finance, domain="staff", now=AS_OF)
    assert denied_staff["status"] == "refusal"
