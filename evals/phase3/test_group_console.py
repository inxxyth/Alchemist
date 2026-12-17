"""P3.1 — group console, multi-school tenancy and aggregate benchmarks."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.group_console import (
    GroupBenchmarkService,
    GroupConsoleError,
    GroupConsoleService,
    GroupSsoService,
)
from alan_platform.identity import IdentityClaims
from alan_platform.tenancy import TenantViolation
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _console():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    console = GroupConsoleService(audit=audit, clock=clock)
    director = make_actor(roles=("group_director",), actor_id="syn-director")
    for school_key in ("alpha", "beta", "gamma"):
        sid = f"syn-school-{school_key}"
        console.register_school(director, school_id=sid, name=f"Synthetic {school_key}")
    return clock, audit, console, director


def test_group_console_scopes_configs_and_delegation_to_assigned_schools():
    clock, audit, console, director = _console()
    alpha = make_actor(school_key="alpha", roles=("principal",))
    beta = make_actor(school_key="beta", roles=("principal",))
    other_group = make_actor(
        school_key="alpha", roles=("group_director",), group_id="syn-group-other"
    )

    cfg_alpha = console.set_school_config(
        alpha,
        school_id="syn-school-alpha",
        rhythm={"terms": ["t1"], "week_pattern": "mon-fri"},
        locale="en",
        retention_days=365,
        monthly_budget_usd=400.0,
    )
    cfg_beta = console.set_school_config(
        beta,
        school_id="syn-school-beta",
        rhythm={"terms": ["t1", "t2"]},
        locale="ar",
        curfew_start="21:00",
        curfew_end="06:30",
        retention_days=540,
        monthly_budget_usd=750.0,
        push_budget_per_role_day=2,
    )
    assert cfg_alpha.school_id == "syn-school-alpha"
    assert cfg_beta.locale == "ar" and cfg_beta.curfew_start == "21:00"
    assert console.school_config(alpha, school_id="syn-school-alpha").retention_days == 365
    assert console.school_config(director, school_id="syn-school-beta").monthly_budget_usd == 750.0

    # A principal cannot read or write another school's configuration.
    with pytest.raises((TenantViolation, GroupConsoleError)):
        console.school_config(alpha, school_id="syn-school-beta")
    with pytest.raises((TenantViolation, GroupConsoleError)):
        console.set_school_config(alpha, school_id="syn-school-beta", rhythm={})

    # Group boundary is enforced before any school lookup.
    with pytest.raises(TenantViolation):
        console.school_config(other_group, school_id="syn-school-alpha")

    # Delegated administration is school-scoped, time-bound and revocable.
    operator = make_actor(
        school_key="alpha", roles=("it_admin",), actor_id="syn-operator-alpha"
    )
    grant = console.delegate_admin(
        director,
        target_actor_id=operator.actor_id,
        school_ids=("syn-school-beta",),
        permissions=("school_config_write", "group_aggregate"),
        expires_at=clock() + timedelta(days=14),
        reason="covering beta while registrar is away",
    )
    assert "syn-school-beta" in console.visible_schools(operator, now=clock())
    console.set_school_config(operator, school_id="syn-school-beta", rhythm={"terms": ["t1"]})
    with pytest.raises(GroupConsoleError):
        console.set_school_config(operator, school_id="syn-school-gamma", rhythm={})

    # Expiry removes access; revocation is audited.
    after_expiry = clock() + timedelta(days=15)
    assert "syn-school-beta" not in console.visible_schools(operator, now=after_expiry)
    console.revoke_delegation(director, grant_id=grant.grant_id, reason="cover ended")
    event_types = [event.event_type for event in audit.for_tenant(director.group_id, director.school_id)]
    assert "group.admin_delegated" in event_types
    assert "group.delegation_revoked" in event_types
    assert "group.school_config_updated" in event_types

    with pytest.raises(GroupConsoleError):
        console.delegate_admin(
            director,
            target_actor_id=operator.actor_id,
            school_ids=("syn-school-alpha",),
            permissions=("group_aggregate",),
            expires_at=clock() + timedelta(days=120),
            reason="too long",
        )


def test_group_benchmarks_suppress_small_cells_and_block_unassigned_drilldown():
    clock, audit, console, director = _console()
    benchmarks = GroupBenchmarkService(audit=audit, console=console, threshold=5, clock=clock)
    alpha = make_actor(school_key="alpha", roles=("principal",))
    beta = make_actor(school_key="beta", roles=("principal",))
    gamma = make_actor(school_key="syn-school-gamma", roles=("principal",))
    # Alpha 40, beta 24, gamma 3 -> gamma suppressed and smallest visible
    # (beta) complementary-suppressed so the group total cannot reveal gamma.
    for actor, school, value in (
        (alpha, "syn-school-alpha", 40),
        (beta, "syn-school-beta", 24),
        (gamma, "syn-school-gamma", 3),
    ):
        benchmarks.record_school_metric(
            actor, school_id=school, metric="attendance_cases", value=value
        )
    # Director assigned alpha and beta only.
    console.delegate_admin(
        director,
        target_actor_id=director.actor_id,
        school_ids=("syn-school-alpha", "syn-school-beta"),
        permissions=("group_aggregate",),
        expires_at=clock() + timedelta(days=30),
        reason="group oversight",
    )
    view = benchmarks.aggregate(director, metrics=["attendance_cases"])
    metric = view["metrics"]["attendance_cases"]
    cells = {cell["school_id"]: cell for cell in metric["cells"]}
    assert set(cells) == {"syn-school-alpha", "syn-school-beta"}
    assert cells["syn-school-alpha"]["value"] == 40.0
    assert cells["syn-school-beta"]["value"] == 24.0
    assert metric["group_total"] == 64.0
    assert view["aggregate_only"] is True and view["no_reidentification"] is True

    # A director cannot drill into an unassigned school.
    with pytest.raises((TenantViolation, GroupConsoleError)):
        benchmarks.aggregate(director, metrics=["attendance_cases"], school_ids=["syn-school-gamma"])

    # A normal principal reads aggregates for their own school only.
    own = benchmarks.aggregate(alpha, metrics=["attendance_cases"])
    assert [cell["school_id"] for cell in own["metrics"]["attendance_cases"]["cells"]] == [
        "syn-school-alpha"
    ]
    with pytest.raises(TenantViolation):
        benchmarks.aggregate(alpha, school_ids=["syn-school-gamma"])

    # With all three schools assigned, gamma stays suppressed and the total is
    # withheld because complementary suppression leaves the total ambiguous.
    console.delegate_admin(
        director,
        target_actor_id=director.actor_id,
        school_ids=("syn-school-gamma",),
        permissions=("group_aggregate",),
        expires_at=clock() + timedelta(days=30),
        reason="group oversight",
    )
    all_view = benchmarks.aggregate(director, metrics=["attendance_cases"])
    all_cells = {cell["school_id"]: cell for cell in all_view["metrics"]["attendance_cases"]["cells"]}
    assert all_cells["syn-school-gamma"]["suppressed"] is True
    assert all_cells["syn-school-gamma"]["value"] is None
    assert all_cells["syn-school-beta"]["suppressed"] is True
    assert all_view["metrics"]["attendance_cases"]["group_total"] == 67.0
    assert all_view["metrics"]["attendance_cases"]["suppressed_cells"] == 2


def test_group_sso_selects_assigned_school_with_mfa_and_group_scope():
    clock, audit, console, director = _console()
    sso = GroupSsoService(console=console)
    console.delegate_admin(
        director,
        target_actor_id="syn-director",
        school_ids=("syn-school-beta",),
        permissions=("group_aggregate",),
        expires_at=clock() + timedelta(days=30),
        reason="cross-school director",
    )
    claims = IdentityClaims(
        provider="sso-synthetic",
        subject_id="sub-director",
        actor_id="syn-director",
        group_id=director.group_id,
        school_id="syn-school-alpha",
        role_ids=("group_director",),
        scopes=("group:syn-group-001", "school:syn-school-alpha"),
        mfa_verified=True,
    )
    selected = sso.select_school(claims, school_id="syn-school-beta", now=clock())
    assert selected.school_id == "syn-school-beta"
    assert selected.group_id == director.group_id
    assert selected.scopes == ("school:syn-school-beta",)

    with pytest.raises(GroupConsoleError):
        sso.select_school(claims, school_id="syn-school-gamma", now=clock())

    no_mfa = IdentityClaims(
        provider="sso-synthetic",
        subject_id="sub-director2",
        actor_id="syn-director",
        group_id=director.group_id,
        school_id="syn-school-alpha",
        role_ids=("group_director",),
        scopes=("group:syn-group-001", "school:syn-school-alpha"),
        mfa_verified=False,
    )
    with pytest.raises(GroupConsoleError):
        sso.select_school(no_mfa, school_id="syn-school-alpha", now=clock())
