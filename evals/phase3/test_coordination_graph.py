"""P3.6 — coordination graph, routing, commitments, briefs and anti-fatigue."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.coordination.graph import (
    CommitmentTracker,
    CoordinationError,
    CoordinationService,
    DecisionLog,
    DelegationService,
    FamilyAntiFatigueService,
    OrgGraphService,
    RollingBriefService,
    ServiceIdentityReviewService,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _stack():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    graph = OrgGraphService(audit=audit, clock=clock)
    principal = make_actor(roles=("principal",), actor_id="syn-principal")
    for staff_id, name, role, reports_to in (
        ("syn-principal", "Principal Synthetic", "principal", None),
        ("syn-deputy", "Deputy Synthetic", "deputy", "syn-principal"),
        ("syn-teacher-a", "Teacher Alpha", "teacher", "syn-principal"),
        ("syn-teacher-b", "Teacher Beta", "teacher", "syn-deputy"),
    ):
        graph.add_staff(
            principal,
            staff_id=staff_id,
            display_name=name,
            role=role,
            department="academic" if role in ("teacher", "deputy") else "leadership",
            reports_to=reports_to,
            work_start="07:00",
            work_end="15:00",
            now=clock(),
        )
    return clock, audit, graph, principal


def test_org_graph_reporting_committees_working_hours_and_routing():
    clock, audit, graph, principal = _stack()
    teacher_a = make_actor(roles=("teacher",), actor_id="syn-teacher-a")
    teacher_b = make_actor(roles=("teacher",), actor_id="syn-teacher-b")
    with pytest.raises(CoordinationError):
        graph.add_staff(
            teacher_a,
            staff_id="syn-x",
            display_name="No Permission",
            role="teacher",
            department="academic",
            now=clock(),
        )
    with pytest.raises(CoordinationError):
        graph.add_staff(
            principal,
            staff_id="syn-orphan-line",
            display_name="Missing manager",
            role="teacher",
            department="academic",
            reports_to="syn-missing-manager",
            now=clock(),
        )
    committee = graph.add_committee(
        principal,
        committee_id="syn-safeguarding",
        name="Synthetic Safeguarding Committee",
        member_ids=("syn-principal", "syn-deputy"),
        now=clock(),
    )
    assert committee.member_ids == ("syn-deputy", "syn-principal")
    assert graph.manager_of(principal, "syn-teacher-a").staff_id == "syn-principal"
    assert graph.manager_of(principal, "syn-teacher-b").staff_id == "syn-deputy"
    candidates = graph.route_candidates(principal, required_role="teacher", at=clock())
    assert [c.staff_id for c in candidates] == ["syn-teacher-a", "syn-teacher-b"]
    # Outside working hours nobody is routed.
    evening = clock() + timedelta(hours=6)
    assert graph.route_candidates(principal, required_role="teacher", at=evening) == ()
    graph.deactivate_staff(principal, staff_id="syn-teacher-b", now=clock())
    assert [c.staff_id for c in graph.route_candidates(principal, required_role="teacher", at=clock())] == [
        "syn-teacher-a"
    ]
    beta = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta-principal")
    assert graph.staff(beta) == ()
    assert "coordination.staff_added" in {
        event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)
    }


def test_task_routing_handoff_evidence_waiting_sla_escalation_and_no_orphans():
    clock, audit, graph, principal = _stack()
    teacher_a = make_actor(roles=("teacher",), actor_id="syn-teacher-a")
    teacher_b = make_actor(roles=("teacher",), actor_id="syn-teacher-b")
    other_school = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta")
    coordination = CoordinationService(graph=graph, audit=audit, clock=clock)

    with pytest.raises(CoordinationError):
        coordination.create_task(
            teacher_a,
            title="Missing evidence",
            required_role="teacher",
            context="Synthetic context",
            evidence_refs=(),
            sla_hours=4,
            now=clock(),
        )
    task = coordination.create_task(
        teacher_a,
        title="Synthetic cover handoff",
        required_role="teacher",
        context="Check synthetic attendance board before cover",
        evidence_refs=("evidence:syn-001",),
        sla_hours=2,
        now=clock(),
    )
    assert task.owner_id == "syn-teacher-a" and task.status == "OPEN"
    handed = coordination.handoff_task(
        teacher_a,
        task_id=task.task_id,
        to_staff_id="syn-teacher-b",
        context="Cover teacher should review the synthetic board",
        evidence_refs=("evidence:syn-002",),
        now=clock(),
    )
    assert handed.owner_id == "syn-teacher-b"
    assert len(handed.history) == 2
    with pytest.raises(CoordinationError):
        coordination.handoff_task(
            teacher_a,
            task_id=task.task_id,
            to_staff_id="syn-teacher-b",
            context="no",
            evidence_refs=("evidence:syn-003",),
            now=clock(),
        )
    waiting = coordination.set_waiting(
        teacher_b, task_id=task.task_id, waiting_on="synthetic SIS sync", now=clock()
    )
    assert waiting.status == "WAITING_ON"
    view = coordination.waiting_on_view(teacher_b)
    assert [row["task_id"] for row in view["waiting"]] == [task.task_id]
    assert coordination.waiting_on_view(other_school)["waiting"] == []
    with pytest.raises(TenantViolation):
        coordination.handoff_task(
            other_school,
            task_id=task.task_id,
            to_staff_id="syn-teacher-a",
            context="bad tenant",
            evidence_refs=("evidence:syn-003",),
            now=clock(),
        )

    # SLA sweep escalates to the owner's manager and never creates orphans.
    assert coordination.sla_sweep(now=clock()) == ()
    escalated = coordination.sla_sweep(now=clock() + timedelta(hours=3))
    assert len(escalated) == 1
    assert escalated[0].escalated is True
    assert escalated[0].escalated_to == "syn-deputy"
    assert coordination.orphan_report(teacher_b)["no_orphans"] is True

    advisory = coordination.workload_advisory(principal)
    assert advisory["advisory_only"] is True
    assert advisory["not_performance_monitoring"] is True
    assert advisory["open_tasks_by_owner"] == {"syn-teacher-b": 1}
    with pytest.raises(CoordinationError):
        coordination.workload_advisory(teacher_a)
    done = coordination.complete_task(teacher_b, task_id=task.task_id, now=clock())
    assert done.status == "DONE"
    assert coordination.waiting_on_view(teacher_b)["waiting"] == []
    events = {event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)}
    assert {
        "coordination.task_created",
        "coordination.task_handed_off",
        "coordination.task_waiting",
        "coordination.task_escalated",
        "coordination.task_completed",
    } <= events


def test_delegation_commitment_decision_brief_antifatigue_and_service_identity():
    clock, audit, graph, principal = _stack()
    teacher_a = make_actor(roles=("teacher",), actor_id="syn-teacher-a")
    teacher_b = make_actor(roles=("teacher",), actor_id="syn-teacher-b")

    delegations = DelegationService(graph=graph, audit=audit, clock=clock)
    with pytest.raises(CoordinationError):
        delegations.grant(
            teacher_a,
            from_staff_id="syn-teacher-a",
            to_staff_id="syn-teacher-b",
            scopes=("cover:attendance",),
            expires_at=clock() + timedelta(days=2),
            reason="not allowed",
            now=clock(),
        )
    grant = delegations.grant(
        principal,
        from_staff_id="syn-teacher-a",
        to_staff_id="syn-teacher-b",
        scopes=("cover:attendance",),
        expires_at=clock() + timedelta(days=7),
        reason="synthetic planned leave",
        now=clock(),
    )
    assert len(delegations.active_for(principal, staff_id="syn-teacher-b", now=clock())) == 1
    assert delegations.active_for(
        principal, staff_id="syn-teacher-b", now=clock() + timedelta(days=8)
    ) == ()
    delegations.revoke(principal, delegation_id=grant.delegation_id, reason="leave cancelled", now=clock())
    assert delegations.active_for(principal, staff_id="syn-teacher-b", now=clock()) == ()

    commitments = CommitmentTracker(graph=graph, audit=audit, clock=clock)
    item = commitments.record(
        teacher_a,
        source_ref="meeting:syn-2026-12-10",
        owner_id="syn-teacher-a",
        commitment="Share synthetic attendance evidence",
        due_at=clock() + timedelta(days=1),
        now=clock(),
    )
    assert commitments.list(principal) == (item,)
    done = commitments.complete(teacher_a, item.commitment_id, now=clock())
    assert done.status == "DONE"

    decisions = DecisionLog(audit=audit, clock=clock)
    entry = decisions.append(
        teacher_a,
        subject_ref="task:syn-001",
        decision="Use synthetic cover rota",
        rationale="Matches synthetic policy evidence",
        now=clock(),
    )
    assert entry.sequence == 1
    assert decisions.entries(principal)[0].entry_id == entry.entry_id
    assert not hasattr(decisions, "delete") and not hasattr(decisions, "update")

    briefs = RollingBriefService(audit=audit, clock=clock)
    first = briefs.publish(
        teacher_a,
        title="Synthetic morning brief",
        items=[{"kind": "task", "id": "task-1"}, {"kind": "task", "id": "task-2"}],
        now=clock(),
    )
    second = briefs.publish(
        teacher_b,
        title="Synthetic afternoon brief",
        items=[{"kind": "task", "id": "task-2"}, {"kind": "task", "id": "task-3"}],
        now=clock(),
    )
    assert len(first["items"]) == 2
    assert len(second["items"]) == 1 and second["duplicate_items_skipped"] == 1
    assert briefs.latest(principal)["brief_id"] == second["brief_id"]

    fatigue = FamilyAntiFatigueService(audit=audit, clock=clock)
    assert fatigue.should_hold(teacher_a, family_id="syn-family-001", now=clock())["hold"] is False
    fatigue.record(teacher_a, family_id="syn-family-001", channel="email", now=clock())
    fatigue.record(teacher_b, family_id="syn-family-001", channel="whatsapp", now=clock())
    view = fatigue.view(teacher_a, family_id="syn-family-001", day=clock(), daily_limit=2)
    assert view["total_today"] == 2 and view["at_risk"] is True
    assert view["by_channel"] == {"email": 1, "whatsapp": 1}
    assert view["by_staff"] == {"syn-teacher-a": 1, "syn-teacher-b": 1}
    hold = fatigue.should_hold(teacher_a, family_id="syn-family-001", now=clock(), daily_limit=2)
    assert hold["hold"] is True
    next_day = fatigue.view(
        teacher_a, family_id="syn-family-001", day=clock() + timedelta(days=1), daily_limit=2
    )
    assert next_day["total_today"] == 0 and next_day["at_risk"] is False

    service_review = ServiceIdentityReviewService(graph=graph, audit=audit, clock=clock)
    record = service_review.register(
        principal,
        service_actor_id="svc:synthetic-brief-bot",
        owner_id="syn-deputy",
        scopes=("read:attendance",),
        review_days=30,
        now=clock(),
    )
    assert service_review.due_for_review(principal, now=clock()) == ()
    due = service_review.due_for_review(principal, now=clock() + timedelta(days=31))
    assert [r.service_actor_id for r in due] == [record.service_actor_id]
    reviewed = service_review.review(
        principal,
        service_actor_id=record.service_actor_id,
        confirm_active=True,
        review_days=30,
        now=clock() + timedelta(days=31),
    )
    assert reviewed.last_reviewed_at is not None
    assert service_review.due_for_review(principal, now=clock() + timedelta(days=32)) == ()
    events = {event.event_type for event in audit.for_tenant(principal.group_id, principal.school_id)}
    assert {
        "coordination.delegation_granted",
        "coordination.delegation_revoked",
        "coordination.commitment_recorded",
        "coordination.commitment_completed",
        "coordination.decision_logged",
        "coordination.brief_published",
        "coordination.service_identity_registered",
        "coordination.service_identity_reviewed",
    } <= events
