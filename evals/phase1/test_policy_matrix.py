"""Phase 1 P1.2 — typed policy matrix, obligations, break-glass and small cells."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.identity import ROLE_BUNDLES
from alan_platform.policy import (
    DEFAULT_SMALL_CELL_THRESHOLD,
    DOMAIN_DATA_CLASS,
    ROLE_ALIASES,
    ROLE_MATRIX,
    Domain,
    Obligation,
    PolicyDecision,
    evaluate_access,
    small_cell_allowed,
)
from alan_platform.tenancy import ActorContext, BreakGlassGrant
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF


def _obligations(decision: PolicyDecision) -> list[str]:
    return [item.kind for item in decision.obligations]


def _principal_with_break_glass(**grant_overrides) -> ActorContext:
    grant_fields = dict(
        reason="Urgent student welfare review",
        granted_by="syn-actor-dpo",
        expires_at=AS_OF + timedelta(hours=1),
        mfa_verified=True,
        dpo_notified=True,
    )
    grant_fields.update(grant_overrides)
    base = make_actor(roles=("principal",))
    return ActorContext(
        actor_id=base.actor_id,
        actor_type=base.actor_type,
        role_ids=base.role_ids,
        group_id=base.group_id,
        school_id=base.school_id,
        scopes=base.scopes,
        session_id=base.session_id,
        break_glass=BreakGlassGrant(**grant_fields),
    )


def test_matrix_is_exhaustive_for_all_roles_and_domains():
    assert set(Domain) and len(Domain) == 12
    assert len(ROLE_MATRIX) == 15
    for row in ROLE_MATRIX.values():
        assert set(row) == {domain.value for domain in Domain}
        assert all(cell.strip() for cell in row.values())
    for role_id in ROLE_BUNDLES:
        assert role_id in ROLE_MATRIX or role_id in ROLE_ALIASES, role_id
    # Small-cell suppression default matches the blueprint.
    assert DEFAULT_SMALL_CELL_THRESHOLD == 5
    assert small_cell_allowed(4) is False
    assert small_cell_allowed(5) is True
    assert small_cell_allowed(3, threshold=3) is True
    assert DOMAIN_DATA_CLASS[Domain.CLINIC] == "D4"
    assert DOMAIN_DATA_CLASS[Domain.COUNSELING] == "D4"


def test_denied_cells_and_unapproved_writes_fail_closed():
    teacher = make_actor(roles=("teacher",))
    finance = evaluate_access(teacher, Domain.FINANCE)
    assert finance.allowed is False
    assert finance.level == "none"
    assert "does not have access" in finance.reason.lower()

    config = evaluate_access(teacher, Domain.CONFIG_AUDIT)
    assert config.allowed is False

    write = evaluate_access(make_actor(roles=("principal",)), Domain.STUDENT, action="write")
    assert write.allowed is False
    assert "require_approval" in _obligations(write)
    assert "approval gate" in write.reason.lower()


def test_teacher_and_attendance_officer_obligations_follow_matrix():
    teacher = make_actor(roles=("teacher",))
    attendance = evaluate_access(teacher, Domain.ATTENDANCE)
    assert attendance.allowed is True
    assert attendance.level == "cohort"
    assert "cohort_scope" in _obligations(attendance)
    assert "audit" in _obligations(attendance)

    clinic = evaluate_access(teacher, Domain.CLINIC)
    assert clinic.allowed is True
    assert clinic.level == "masked"
    mask = next(o for o in clinic.obligations if o.kind == "mask_fields")
    assert "clinical_detail" in mask.detail
    assert "safety flags" in " ".join(o.detail for o in clinic.obligations)
    assert "field_encryption" in _obligations(clinic)

    comms = evaluate_access(teacher, Domain.COMMS)
    assert comms.allowed is True
    assert comms.level == "workflow"
    assert "draft_only" in _obligations(comms)
    assert "approval_required" not in _obligations(comms)

    officer_attendance = evaluate_access(make_actor(roles=("attendance_officer",)), Domain.ATTENDANCE)
    assert officer_attendance.allowed is True
    assert officer_attendance.level == "full"

    officer_grades = evaluate_access(make_actor(roles=("attendance_officer",)), Domain.GRADES)
    assert officer_grades.allowed is True
    assert officer_grades.level == "aggregate"
    suppress = next(o for o in officer_grades.obligations if o.kind == "suppress_small_cells")
    assert suppress.detail == "5"
    assert "aggregate_only" in _obligations(officer_grades)

    officer_behaviour = evaluate_access(
        make_actor(roles=("attendance_officer",)), Domain.BEHAVIOUR
    )
    assert officer_behaviour.level == "masked"
    assert "mask_fields" in _obligations(officer_behaviour)

    officer_comms = evaluate_access(
        make_actor(roles=("attendance_officer",)), Domain.COMMS
    )
    assert "draft_only" in _obligations(officer_comms)
    assert any(o.kind == "draft_only" and o.detail == "attendance" for o in officer_comms.obligations)


def test_full_aggregate_workflow_and_audit_cells():
    nurse = make_actor(roles=("nurse",))
    clinic = evaluate_access(nurse, Domain.CLINIC)
    assert clinic.allowed is True
    assert clinic.level == "full"
    assert "mask_fields" not in _obligations(clinic)
    assert "field_encryption" in _obligations(clinic)
    assert "audit" in _obligations(clinic)

    registrar_student = evaluate_access(make_actor(roles=("registrar",)), Domain.STUDENT)
    assert registrar_student.level == "full"
    assert any(o.kind == "scope" and o.detail == "records" for o in registrar_student.obligations)

    admissions_student = evaluate_access(make_actor(roles=("admissions",)), Domain.STUDENT)
    assert admissions_student.level == "cohort"
    assert any(o.kind == "scope" and o.detail == "applicant only" for o in admissions_student.obligations)

    admissions_finance = evaluate_access(make_actor(roles=("admissions",)), Domain.FINANCE)
    assert admissions_finance.level == "aggregate"
    assert any("application fees" in o.detail for o in admissions_finance.obligations)

    finance_comms = evaluate_access(make_actor(roles=("bursar",)), Domain.COMMS)
    assert finance_comms.level == "workflow"
    assert any(o.kind == "approval_required" and o.detail == "fees" for o in finance_comms.obligations)

    it_config = evaluate_access(make_actor(roles=("it_admin",)), Domain.CONFIG_AUDIT)
    assert it_config.level == "full"
    it_student = evaluate_access(make_actor(roles=("it_admin",)), Domain.STUDENT)
    assert it_student.level == "aggregate"
    assert "aggregate_only" in _obligations(it_student)
    assert any(o.kind == "scope" and o.detail == "counts" for o in it_student.obligations)

    auditor_student = evaluate_access(make_actor(roles=("auditor",)), Domain.STUDENT)
    assert auditor_student.level == "pseudonymised"
    assert "pseudonymise" in _obligations(auditor_student)
    auditor_config = evaluate_access(make_actor(roles=("auditor",)), Domain.CONFIG_AUDIT)
    assert auditor_config.level == "audit"
    assert any(o.kind == "read_scope" and o.detail == "audit" for o in auditor_config.obligations)

    group_config = evaluate_access(make_actor(roles=("group_director",)), Domain.CONFIG_AUDIT)
    assert group_config.level == "audit"
    group_comms = evaluate_access(make_actor(roles=("group_director",)), Domain.COMMS)
    assert any(o.kind == "approval_required" and o.detail == "group_policy" for o in group_comms.obligations)

    principal_comms = evaluate_access(make_actor(roles=("principal",)), Domain.COMMS)
    assert principal_comms.level == "workflow"
    assert "approval_required" in _obligations(principal_comms)


def test_masked_flags_default_and_break_glass_for_detail():
    principal = make_actor(roles=("principal",))
    flags = evaluate_access(principal, Domain.CLINIC)
    assert flags.allowed is True
    assert flags.level == "masked"
    assert flags.break_glass_available is True
    assert "mask_fields" in _obligations(flags)
    assert any(o.kind == "scope" and o.detail == "flags_and_trends" for o in flags.obligations)
    assert "field_encryption" in _obligations(flags)

    detail_denied = evaluate_access(principal, Domain.CLINIC, needs_detail=True)
    assert detail_denied.allowed is False
    assert detail_denied.level == "none"
    assert "break-glass" in detail_denied.reason.lower()
    assert "break_glass_required" in _obligations(detail_denied)

    with_bg = _principal_with_break_glass()
    detail_allowed = evaluate_access(
        with_bg, Domain.CLINIC, needs_detail=True, now=AS_OF
    )
    assert detail_allowed.allowed is True
    assert detail_allowed.break_glass_used is True
    assert "break_glass" in _obligations(detail_allowed)
    assert "notify_dpo" in _obligations(detail_allowed)
    assert "audit" in _obligations(detail_allowed)

    # Expired / incomplete break-glass grants do not unlock detail.
    expired = _principal_with_break_glass(expires_at=AS_OF - timedelta(minutes=1))
    assert (
        evaluate_access(expired, Domain.CLINIC, needs_detail=True, now=AS_OF).allowed
        is False
    )
    no_dpo = _principal_with_break_glass(dpo_notified=False)
    assert (
        evaluate_access(no_dpo, Domain.CLINIC, needs_detail=True, now=AS_OF).allowed
        is False
    )
    no_mfa = _principal_with_break_glass(mfa_verified=False)
    assert (
        evaluate_access(no_mfa, Domain.CLINIC, needs_detail=True, now=AS_OF).allowed
        is False
    )

    # Non-principal masked roles cannot break-glass into detail.
    counselor_clinic = evaluate_access(
        make_actor(roles=("counselor",)), Domain.CLINIC, needs_detail=True
    )
    assert counselor_clinic.level == "masked"
    assert counselor_clinic.allowed is True


def test_cross_tenant_access_is_denied_and_audited():
    principal = make_actor(roles=("principal",))
    decision = evaluate_access(principal, Domain.STUDENT, resource_school_id="syn-school-beta")
    assert decision.allowed is False
    assert decision.level == "none"
    assert "cross-school" in decision.reason.lower()
    assert any(o.kind == "audit" and o.detail == "denied_cross_tenant" for o in decision.obligations)

    group_decision = evaluate_access(
        principal, Domain.STUDENT, resource_group_id="syn-group-002"
    )
    assert group_decision.allowed is False
    assert any(o.kind == "audit" and o.detail == "denied_cross_tenant" for o in group_decision.obligations)


def test_multiple_roles_take_the_strongest_assigned_access():
    teacher_nurse = make_actor(roles=("teacher", "nurse"))
    clinic = evaluate_access(teacher_nurse, Domain.CLINIC)
    assert clinic.allowed is True
    assert clinic.level == "full"
    assert "mask_fields" not in _obligations(clinic)
    roi = evaluate_access(teacher_nurse, Domain.FINANCE)
    assert roi.allowed is False


def test_decision_objects_are_immutable_and_obligations_are_typed():
    decision = evaluate_access(make_actor(roles=("principal",)), Domain.STUDENT)
    assert isinstance(decision, PolicyDecision)
    assert isinstance(decision.obligations, tuple)
    assert all(isinstance(o, Obligation) for o in decision.obligations)
    with pytest.raises(Exception):
        decision.allowed = False  # type: ignore[misc]
