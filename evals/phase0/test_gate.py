"""P0.4 — Gate + outbox + audit vertical slice."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import timedelta

import pytest

from gate.action_classifier import ActionClass, AutonomyLevel, RequestOrigin
from gate.approvals import (
    ApprovalExpired,
    ApprovalStatus,
    ContentHashMismatch,
    GateError,
    TokenError,
)
from gate.audit import AuditLog
from gate.outbox import (
    DirectHandlerCallRejected,
    OutboxError,
    OutboxStatus,
    UnknownHandler,
)
from evals.phase0.helpers import (
    Clock,
    RecordingHandler,
    SECRET,
    gate_stack,
    make_actor,
)
from evals.synthetic import AS_OF
from gate.approvals import ApprovalService
from gate.outbox import OutboxDispatcher


def _stage_letter(approvals: ApprovalService, proposer, *, key: str = "act-001"):
    return approvals.stage(
        proposer,
        action_type="attendance_letter",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={
            "subject": "Attendance notice",
            "body": "Please contact the school office about attendance.",
            "template_id": "attendance_notice",
        },
        destination="gmail:school-verified",
        recipients=("syn-grd-alpha-002",),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Send an attendance notice after human review",
        risk_notes=("Verify consent and curfew before dispatch",),
        evidence_ids=("ev_000001",),
        metric_definitions=({"metric_id": "attendance_rate", "version": "1.0"},),
        policy_checks=({"check": "consent", "passed": True},),
        now=AS_OF,
    )


def test_stage_approve_execute_once_and_replay_returns_stored_result():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(
        roles=("attendance_officer",), actor_id="syn-approver-alpha-1"
    )
    executor = make_actor(roles=("principal",), actor_id="syn-executor-alpha-1")

    approval = _stage_letter(approvals, proposer)
    assert approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    card = approval.to_dict()
    for field in (
        "action_type",
        "destination",
        "payload",
        "recipients",
        "evidence_ids",
        "metric_definitions",
        "policy_checks",
        "autonomy_level",
        "recommendation",
        "risk_notes",
        "expires_at",
        "content_hash",
    ):
        assert field in card and card[field] is not None
    assert card["autonomy_level"] == "L3"
    assert audit.count("approval.staged") == 1

    approved = approvals.approve(
        approver, approval.id, reason="checked", now=AS_OF
    )
    assert approved.status is ApprovalStatus.APPROVED
    assert approved.approval_token
    assert approver.actor_id in approved.approver_ids
    assert audit.count("approval.approved") == 1

    first = dispatcher.dispatch(
        executor, approval.id, approved.approval_token or "", now=AS_OF
    )
    assert first.record is not None
    assert first.record.status is OutboxStatus.SUCCEEDED
    assert first.replayed is False
    assert first.result["executed"] is True
    assert len(handler.calls) == 1
    assert audit.count("outbox.succeeded") == 1
    assert audit.count("action.executed") == 1

    replay = dispatcher.dispatch(
        executor, approval.id, approved.approval_token or "", now=AS_OF
    )
    assert replay.replayed is True
    assert replay.result == first.result
    assert len(handler.calls) == 1
    assert audit.count("action.executed") == 1
    assert audit.count("outbox.replayed") == 1
    assert audit.verify_chain() is True

    # Audit events are immutable and append-only.
    event = audit.events()[0]
    with pytest.raises(FrozenInstanceError):
        event.event_type = "changed"  # type: ignore[misc]
    assert not hasattr(audit, "delete")
    assert not hasattr(audit, "update")


def test_idempotent_stage_and_reject_executes_nothing():
    audit, approvals, dispatcher = gate_stack(Clock(AS_OF))
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-2")

    first = _stage_letter(approvals, proposer, key="act-idem")
    second = _stage_letter(approvals, proposer, key="act-idem")
    assert first.id == second.id
    assert audit.count("approval.staged") == 1

    rejected = approvals.reject(
        approver, first.id, reason="wrong recipient", now=AS_OF
    )
    assert rejected.status is ApprovalStatus.REJECTED
    assert rejected.approval_token is None
    assert audit.count("approval.rejected") == 1
    assert len(handler.calls) == 0
    with pytest.raises(GateError):
        approvals.approve(approver, first.id, now=AS_OF)
    with pytest.raises(TokenError):
        dispatcher.dispatch(approver, first.id, "forged.token", now=AS_OF)
    assert len(handler.calls) == 0


def test_request_changes_returns_to_draft_and_edit_invalidates_approval():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-3")

    approval = _stage_letter(approvals, proposer, key="act-changes")
    changed = approvals.request_changes(
        approver, approval.id, reason="shorten body", now=AS_OF
    )
    assert changed.status is ApprovalStatus.CHANGES_REQUESTED
    edited = approvals.edit_content(
        proposer,
        approval.id,
        payload={"subject": "Short notice", "body": "Please contact the office."},
        now=AS_OF,
    )
    assert edited.status is ApprovalStatus.DRAFT
    assert edited.version == 2
    assert edited.approval_token is None
    assert audit.count("approval.edited") == 1
    restaged = approvals.restage_draft(
        proposer, approval.id, expires_at=AS_OF + timedelta(hours=4), now=AS_OF
    )
    assert restaged.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    approved = approvals.approve(approver, approval.id, now=AS_OF)
    old_token = approved.approval_token or ""

    # Editing approved content invalidates approval, clears the token and draft-restarts.
    edited_again = approvals.edit_content(
        proposer,
        approval.id,
        payload={"subject": "Edited after approval", "body": "Changed."},
        now=AS_OF,
    )
    assert edited_again.status is ApprovalStatus.DRAFT
    assert edited_again.approval_token is None
    assert audit.count("approval.invalidated") == 1
    with pytest.raises(GateError):
        dispatcher.dispatch(approver, approval.id, old_token, now=AS_OF)
    assert len(handler.calls) == 0
    assert audit.verify_chain()


def test_tampered_content_hash_forged_and_superseded_tokens_denied():
    audit, approvals, dispatcher = gate_stack(Clock(AS_OF))
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-4")

    approval = _stage_letter(approvals, proposer, key="act-tamper")
    with pytest.raises(ContentHashMismatch):
        approvals.approve(
            approver,
            approval.id,
            expected_content_hash="0" * 64,
            now=AS_OF,
        )
    assert approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    approved = approvals.approve(approver, approval.id, now=AS_OF)
    token = approved.approval_token or ""

    # Forged signature fails closed.
    payload, signature = token.split(".")
    forged = payload + "." + ("0" if signature[0] != "0" else "1") + signature[1:]
    with pytest.raises(TokenError):
        dispatcher.dispatch(approver, approval.id, forged, now=AS_OF)
    assert audit.count("token.rejected") >= 1
    assert len(handler.calls) == 0

    # Content tampered after approval invalidates the token binding.
    approved.payload["body"] = "Tampered after approval"
    with pytest.raises(ContentHashMismatch):
        dispatcher.dispatch(approver, approval.id, token, now=AS_OF)
    assert audit.count("approval.tampered") >= 1
    assert len(handler.calls) == 0

    # A valid token for another approval cannot be replayed onto this one.
    other = _stage_letter(approvals, proposer, key="act-other")
    # Restore first payload hash by using a fresh approval for token-context test.
    other_approved = approvals.approve(approver, other.id, now=AS_OF)
    third = _stage_letter(approvals, proposer, key="act-third")
    third_approved = approvals.approve(approver, third.id, now=AS_OF)
    with pytest.raises(TokenError) as excinfo:
        dispatcher.dispatch(
            approver, other.id, third_approved.approval_token or "", now=AS_OF
        )
    assert excinfo.value.code == "TOKEN_CONTEXT_MISMATCH"
    assert len(handler.calls) == 0
    assert other_approved.approval_token
    assert audit.verify_chain()


def test_cross_tenant_and_direct_handler_call_fail_closed():
    audit, approvals, dispatcher = gate_stack(Clock(AS_OF))
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-5")
    approval = _stage_letter(approvals, proposer, key="act-tenant")
    approved = approvals.approve(approver, approval.id, now=AS_OF)
    token = approved.approval_token or ""

    beta = make_actor(school_key="beta", roles=("principal",))
    with pytest.raises(GateError) as excinfo:
        approvals.get(beta, approval.id)
    assert excinfo.value.code == "TENANT_DENIED"
    with pytest.raises(GateError):
        dispatcher.dispatch(beta, approval.id, token, now=AS_OF)
    assert len(handler.calls) == 0
    cross_events = audit.find(
        group_id=beta.group_id,
        school_id=beta.school_id,
        event_type="tenant.cross_denied",
    )
    assert cross_events

    with pytest.raises(DirectHandlerCallRejected):
        handler.handle({"body": "direct"}, dry_run=False)
    with pytest.raises(DirectHandlerCallRejected):
        handler.direct_call({"body": "direct"})
    assert len(handler.calls) == 0


def test_approval_expiry_blocks_late_execution():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    handler = RecordingHandler("attendance_letter")
    dispatcher.register(handler)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-6")
    approval = approvals.stage(
        proposer,
        action_type="attendance_letter",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={"body": "expiring"},
        destination="gmail:school-verified",
        recipients=("syn-grd-alpha-002",),
        idempotency_key="act-expire",
        expires_at=AS_OF + timedelta(hours=1),
        now=AS_OF,
    )
    clock.advance(hours=2)
    with pytest.raises(ApprovalExpired):
        approvals.approve(approver, approval.id)
    assert approval.status is ApprovalStatus.EXPIRED
    assert audit.count("approval.expired") == 1
    assert len(handler.calls) == 0


def test_dual_control_high_stakes_and_action_class_limits():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    handler = RecordingHandler("grade_publication")
    dispatcher.register(handler)
    proposer = make_actor(roles=("teacher",))
    hod = make_actor(
        roles=("head_of_academic",), actor_id="syn-approver-alpha-hod"
    )
    principal = make_actor(
        roles=("principal",), actor_id="syn-approver-alpha-principal"
    )

    # High-stakes action declared below L5 is rejected before staging.
    with pytest.raises(GateError) as excinfo:
        approvals.stage(
            proposer,
            action_type="grade_publication",
            action_class=ActionClass.HIGH_STAKES,
            autonomy_level=AutonomyLevel.L3,
            payload={"grade": "A"},
            destination="sis:grades",
            recipients=(),
            idempotency_key="act-high-low",
            expires_at=AS_OF + timedelta(hours=4),
            now=AS_OF,
        )
    assert excinfo.value.code == "GATE_BLOCKED"

    # Standing rules cannot cover external sends at L4.
    with pytest.raises(GateError):
        approvals.stage(
            proposer,
            action_type="attendance_letter",
            action_class=ActionClass.EXTERNAL_SEND,
            autonomy_level=AutonomyLevel.L4,
            payload={"body": "x"},
            destination="gmail:school-verified",
            recipients=("syn-grd-alpha-002",),
            idempotency_key="act-l4-send",
            expires_at=AS_OF + timedelta(hours=4),
            now=AS_OF,
        )

    approval = approvals.stage(
        proposer,
        action_type="grade_publication",
        action_class=ActionClass.HIGH_STAKES,
        autonomy_level=AutonomyLevel.L5,
        payload={"student_id": "syn-stu-alpha-8a-0001", "grade": "B"},
        destination="sis:grades",
        recipients=(),
        idempotency_key="act-high-ok",
        expires_at=AS_OF + timedelta(hours=4),
        now=AS_OF,
    )
    assert approval.requires_dual_approval is True
    first = approvals.approve(hod, approval.id, reason="moderated", now=AS_OF)
    assert first.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    assert first.approval_token is None
    assert audit.count("approval.partial_approval") == 1
    with pytest.raises(GateError) as excinfo:
        approvals.approve(hod, approval.id, reason="again", now=AS_OF)
    assert excinfo.value.code == "DUAL_CONTROL_REQUIRED"
    second = approvals.approve(
        principal, approval.id, reason="dual approved", now=AS_OF
    )
    assert second.status is ApprovalStatus.APPROVED
    assert second.approver_ids == [hod.actor_id, principal.actor_id]
    assert second.approval_token

    result = dispatcher.dispatch(
        principal, approval.id, second.approval_token or "", now=AS_OF
    )
    assert result.record is not None and result.record.status is OutboxStatus.SUCCEEDED
    assert len(handler.calls) == 1
    assert audit.verify_chain()


def test_outbox_retry_dead_letter_unknown_handler_and_dry_run():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    proposer = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("attendance_officer",), actor_id="syn-approver-alpha-7")
    executor = make_actor(roles=("principal",), actor_id="syn-executor-alpha-2")

    handler = RecordingHandler("attendance_letter", fail_times=1)
    dispatcher.register(handler)
    approval = _stage_letter(approvals, proposer, key="act-retry")
    approved = approvals.approve(approver, approval.id, now=AS_OF)
    token = approved.approval_token or ""
    failed = dispatcher.dispatch(executor, approval.id, token, now=AS_OF)
    assert failed.record is not None
    assert failed.record.status is OutboxStatus.FAILED
    assert failed.record.attempts == 1
    assert "RuntimeError" in (failed.record.last_error or "")
    with pytest.raises(OutboxError) as excinfo:
        dispatcher.dispatch(executor, approval.id, token, now=AS_OF)
    assert excinfo.value.code == "RETRY_REQUIRED"
    assert len(handler.calls) == 1
    retried = dispatcher.retry(executor, approval.id, token, now=AS_OF)
    assert retried.record is not None
    assert retried.record.status is OutboxStatus.SUCCEEDED
    assert retried.record.attempts == 2
    assert len(handler.calls) == 2
    assert audit.count("outbox.retry_started") == 1
    assert audit.count("outbox.failed") == 1

    # Dead letter after max attempts.
    clock2 = Clock(AS_OF)
    audit2 = AuditLog(clock=clock2)
    approvals2 = ApprovalService(audit=audit2, signing_secret=SECRET, clock=clock2)
    dispatcher2 = OutboxDispatcher(
        approvals=approvals2,
        audit=audit2,
        signing_secret=SECRET,
        clock=clock2,
        max_attempts=2,
    )
    always_fail = RecordingHandler("attendance_letter", fail_times=99)
    dispatcher2.register(always_fail)
    approval2 = _stage_letter(approvals2, proposer, key="act-dead")
    approved2 = approvals2.approve(approver, approval2.id, now=AS_OF)
    token2 = approved2.approval_token or ""
    first = dispatcher2.dispatch(executor, approval2.id, token2, now=AS_OF)
    assert first.record is not None and first.record.status is OutboxStatus.FAILED
    second = dispatcher2.retry(executor, approval2.id, token2, now=AS_OF)
    assert second.record is not None
    assert second.record.status is OutboxStatus.DEAD_LETTER
    assert second.record.attempts == 2
    with pytest.raises(OutboxError) as excinfo:
        dispatcher2.retry(executor, approval2.id, token2, now=AS_OF)
    assert excinfo.value.code == "DEAD_LETTER"

    # Unknown handler fails closed without a side effect or outbox record.
    unknown = approvals.stage(
        proposer,
        action_type="no_such_action",
        action_class=ActionClass.DRAFT_INTERNAL,
        autonomy_level=AutonomyLevel.L2,
        payload={"note": "internal"},
        destination="internal://drafts",
        recipients=(),
        idempotency_key="act-unknown",
        expires_at=AS_OF + timedelta(hours=4),
        now=AS_OF,
    )
    unknown_approved = approvals.approve(approver, unknown.id, now=AS_OF)
    with pytest.raises(UnknownHandler):
        dispatcher.dispatch(
            executor, unknown.id, unknown_approved.approval_token or "", now=AS_OF
        )
    assert audit.count("outbox.rejected") == 1
    assert dispatcher.get_record(executor, "out_999") is None

    # Dry run returns a plan without consuming idempotency or recording execution.
    dry_handler = RecordingHandler("attendance_letter")
    clock3 = Clock(AS_OF)
    audit3, approvals3, dispatcher3 = gate_stack(clock3)
    dispatcher3.register(dry_handler)
    approval3 = _stage_letter(approvals3, proposer, key="act-dry")
    approved3 = approvals3.approve(approver, approval3.id, now=AS_OF)
    token3 = approved3.approval_token or ""
    dry = dispatcher3.dispatch(
        executor, approval3.id, token3, now=AS_OF, dry_run=True
    )
    assert dry.dry_run is True and dry.record is None
    assert dry.result == {"would_execute": True, "action": "attendance_letter"}
    assert dry_handler.calls[0]["dry_run"] is True
    assert audit3.find(
        group_id=executor.group_id,
        school_id=executor.school_id,
        event_type="outbox.dry_run",
    )
    real = dispatcher3.dispatch(executor, approval3.id, token3, now=AS_OF)
    assert real.record is not None and real.record.status is OutboxStatus.SUCCEEDED
    assert len(dry_handler.calls) == 2
    assert dry_handler.calls[1]["dry_run"] is False
    assert audit3.verify_chain()
