"""P3.5 — admin console live projections and Gate-gated admin writes."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.admin_console import AdminConsoleError, AdminConsoleService
from alan_platform.compliance import RetentionService
from alan_platform.observability import ObservabilityService
from alan_platform.roi import ROILedger
from alan_platform.settings import ENTERPRISE_SKILLS_V1
from alan_platform.tenant_controls import (
    BudgetExceeded,
    RateLimitExceeded,
    TenantControlService,
    TenantControlsError,
    TenantPaused,
)
from gate.standing_rules import StandingRuleService
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _stack():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    controls = TenantControlService(audit=audit, clock=clock)
    observability = ObservabilityService(audit=audit, clock=clock)
    roi = ROILedger(audit=audit, clock=clock)
    standing = StandingRuleService(audit=audit, clock=clock)
    retention = RetentionService(audit=audit, approvals=approvals, clock=clock)
    console = AdminConsoleService(
        audit=audit,
        approvals=approvals,
        controls=controls,
        observability=observability,
        roi=roi,
        standing_rules=standing,
        retention=retention,
        outbox=dispatcher,
        clock=clock,
    )
    return clock, audit, approvals, controls, observability, roi, console


def test_admin_overview_is_live_tenant_scoped_and_audited():
    clock, audit, approvals, controls, observability, roi, console = _stack()
    principal = make_actor(roles=("principal",))
    other_school = make_actor(school_key="beta", roles=("principal",))
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")

    observability.record_connector_health(
        principal,
        connector_id="synthetic_sis",
        status="healthy",
        freshness_minutes=4,
        now=clock(),
    )
    controls.set_feature_flag(
        principal, flag=ENTERPRISE_SKILLS_V1, enabled=True, now=clock()
    )
    overview = console.overview(principal, now=clock())
    for key in (
        "access_matrix",
        "autonomy_rules",
        "connector_data_health",
        "retention_consent",
        "usage_cost",
        "billing",
        "audit",
        "outbox",
        "break_glass_log",
        "feature_flags",
        "kill_switch",
        "tenant_limits",
        "applied_changes",
    ):
        assert key in overview, key
    assert overview["audit"]["chain_verified"] is True
    assert overview["feature_flags"][ENTERPRISE_SKILLS_V1] is True
    assert overview["connector_data_health"]["connectors"][0]["connector_id"] == "synthetic_sis"
    assert overview["billing"]["billing_integration"] == "synthetic-not-connected"
    assert overview["applied_changes"] == []

    # Another tenant's view never includes this tenant's data or logs.
    other_overview = console.overview(other_school, now=clock())
    assert other_overview["connector_data_health"]["connectors"] == []
    assert other_overview["feature_flags"][ENTERPRISE_SKILLS_V1] is False
    assert other_overview["audit"]["event_count"] == 0
    with pytest.raises(AdminConsoleError):
        console.overview(teacher, now=clock())

    # Every projection view and tenant control mutation is audited.
    event_types = {event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)}
    assert {"admin.console_viewed", "tenant.flag_updated"} <= event_types
    assert audit.verify_chain() is True


def test_admin_changes_require_dual_gate_approval_and_reject_secrets():
    clock, audit, approvals, controls, _observability, _roi, console = _stack()
    principal = make_actor(roles=("principal",))
    it_admin = make_actor(roles=("it_admin",), actor_id="syn-it-admin")
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")

    with pytest.raises(AdminConsoleError):
        console.stage_change(
            teacher,
            change_type="role_assignment",
            payload={"actor_id": "syn-teacher", "roles": ["deputy"]},
            idempotency_key="bad-teacher",
            now=clock(),
        )
    with pytest.raises(AdminConsoleError):
        console.stage_change(
            principal,
            change_type="connector_change",
            payload={"connector_id": "synthetic_sis", "api_key": "sk-not-allowed"},
            idempotency_key="secret-key",
            now=clock(),
        )
    approval = console.stage_change(
        principal,
        change_type="feature_flag",
        payload={"flag": ENTERPRISE_SKILLS_V1, "enabled": True},
        idempotency_key="flag-skills-on",
        now=clock(),
    )
    # Unapproved admin change cannot be applied; one approval is not enough.
    with pytest.raises(AdminConsoleError):
        console.apply_change(principal, approval_id=approval.id, now=clock())
    approvals.approve(principal, approval.id, reason="owner approved", now=clock())
    with pytest.raises(AdminConsoleError):
        console.apply_change(principal, approval_id=approval.id, now=clock())
    approvals.approve(it_admin, approval.id, reason="IT admin approved", now=clock())
    applied = console.apply_change(principal, approval_id=approval.id, now=clock())
    assert applied.change_type == "feature_flag"
    assert controls.flags(principal)[ENTERPRISE_SKILLS_V1] is True
    assert console.applied_changes(principal) == (applied,)

    # Role-assignment and kill-switch changes also flow through the same Gate.
    role_change = console.stage_change(
        it_admin,
        change_type="role_assignment",
        payload={"actor_id": "syn-teacher", "roles": ["deputy"], "reason": "synthetic cover"},
        idempotency_key="role-synthetic-1",
        recommendation="Assign synthetic deputy cover",
        now=clock(),
    )
    approvals.approve(principal, role_change.id, reason="owner approved", now=clock())
    approvals.approve(it_admin, role_change.id, reason="IT admin approved", now=clock())
    role_applied = console.apply_change(it_admin, approval_id=role_change.id, now=clock())
    assert role_applied.change_type == "role_assignment"
    assert len(console.applied_changes(principal)) == 2
    event_types = {event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)}
    assert "admin.change_applied" in event_types and "tenant.flag_updated" in event_types


def test_tenant_rate_limit_budget_and_kill_switch_fail_closed():
    clock, audit, _approvals, controls, _observability, _roi, console = _stack()
    principal = make_actor(roles=("principal",))
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")
    with pytest.raises(TenantControlsError):
        controls.set_limits(teacher, monthly_budget_usd=100, rate_limit_per_minute=5, now=clock())
    controls.set_limits(principal, monthly_budget_usd=1.0, rate_limit_per_minute=2, now=clock())
    assert controls.check_rate(principal, now=clock()) == 1
    assert controls.check_rate(principal, now=clock()) == 2
    with pytest.raises(RateLimitExceeded):
        controls.check_rate(principal, now=clock())
    # After the fixed window passes, requests are allowed again.
    assert controls.check_rate(principal, now=clock() + timedelta(minutes=2)) == 1
    with pytest.raises(BudgetExceeded):
        controls.charge(principal, cost_usd=2.0, now=clock())
    assert controls.charge(principal, cost_usd=0.4, now=clock()) == 0.4
    controls.engage_kill_switch(principal, reason="synthetic security drill", now=clock())
    overview = console.overview(principal, now=clock())
    assert overview["kill_switch"]["engaged"] is True
    assert overview["break_glass_log"] == []
    with pytest.raises(TenantPaused):
        controls.check_rate(principal, now=clock())
    with pytest.raises(TenantPaused):
        controls.charge(principal, cost_usd=0.1, now=clock())
    controls.release_kill_switch(principal, reason="drill complete", now=clock())
    assert controls.charge(principal, cost_usd=0.1, now=clock()) == 0.5
    events = {event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)}
    assert {
        "security.kill_switch_engaged",
        "security.kill_switch_released",
        "tenant.limits_updated",
    } <= events
