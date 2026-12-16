"""Approval inbox: rich cards, named-person decisions, deferral, plain errors."""

from __future__ import annotations

import pytest

from domain_engines.investigation.approval_inbox import (
    ApprovalInboxService,
    friendly_gate_error,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalStatus, GateError


def _stage(approvals, *, key="seed-1", action_type="attendance_letter_draft",
           action_class=ActionClass.DRAFT_INTERNAL, autonomy=AutonomyLevel.L2,
           destination="internal://drafts", payload=None, evidence_ids=("ev_000009",)):
    proposer = make_actor(roles=("attendance_officer",))
    from datetime import timedelta

    return approvals.stage(
        proposer,
        action_type=action_type,
        action_class=action_class,
        autonomy_level=autonomy,
        payload=payload
        or {
            "title": "Draft attendance letter batch",
            "rationale": "Families who reached the threshold need a factual letter.",
            "channel": "internal",
            "channel_label": "Draft folder for staff review",
            "audience": "Families in the affected section",
            "subject": "Attendance follow-up letter",
            "body": "Dear Parent or Guardian, please contact the school office.",
            "linked_investigation_summaries": ["Attendance · Grade 8 · weeks 6–8"],
            "origin": "seed",
            "origin_label": "Attendance review",
        },
        destination=destination,
        recipients=(),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=24),
        recommendation="Draft attendance letter batch",
        risk_notes=("Nothing is sent until a named staff member approves.",),
        evidence_ids=evidence_ids,
        now=AS_OF,
    )


def test_inbox_projects_rich_complete_approval_card():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    approval = _stage(approvals)
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)

    payload = inbox.list_inbox()
    assert payload["counts"] == {
        "pending": 1,
        "deferred": 0,
        "approved": 0,
        "rejected": 0,
    }
    item = payload["approvals"][0]
    assert item["approval_id"] == approval.id
    assert item["status"] == ApprovalStatus.PENDING_HUMAN_APPROVAL.value
    assert item["title"] == "Draft attendance letter batch"
    assert item["rationale"].startswith("Families who reached")
    assert item["action_type_label"] == "Attendance letter draft"
    assert item["action_class_label"] == "Prepares a draft for staff review"
    assert item["autonomy_label"].startswith("Prepares the work")
    assert item["channel_label"] == "Draft folder for staff review"
    assert item["audience"] == "Families in the affected section"
    assert item["subject"] == "Attendance follow-up letter"
    assert "Dear Parent" in item["body"]
    assert item["prepared_by"] == "Attendance Officer"
    assert item["required_approver_roles"] == []
    assert item["linked_investigations"] == ["Attendance · Grade 8 · weeks 6–8"]
    assert item["origin_label"] == "Attendance review"
    assert item["why_this"]
    assert item["evidence_count"] == 1
    assert item["preview_only"] is True
    assert item["deferred"] is False
    assert item["expires_at"]


def test_inbox_approve_reject_and_keep_for_later():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    first = _stage(approvals, key="seed-1")
    second = _stage(
        approvals,
        key="seed-2",
        payload={"title": "Second draft", "rationale": "Needs a decision.", "body": "Text"},
    )
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)

    # Keep for later does not change Gate status.
    deferred = inbox.set_deferred(first.id, deferred=True)
    assert deferred["deferred"] is True
    assert deferred["status"] == ApprovalStatus.PENDING_HUMAN_APPROVAL.value
    counts = inbox.list_inbox()["counts"]
    assert counts["pending"] == 1 and counts["deferred"] == 1
    restored = inbox.set_deferred(first.id, deferred=False)
    assert restored["deferred"] is False

    approved = inbox.approve(first.id, reason="Looks good")
    assert approved["status"] == ApprovalStatus.APPROVED.value
    assert approved["decision_reason"] == "Looks good"
    assert approved["decided_at"]
    stored = approvals.get(actor, first.id)
    assert stored.status is ApprovalStatus.APPROVED
    counts = inbox.list_inbox()["counts"]
    assert counts["approved"] == 1 and counts["pending"] == 1

    # Reject requires a plain reason.
    with pytest.raises(ValueError) as missing_reason:
        inbox.reject(second.id, reason="   ")
    assert "reason" in str(missing_reason.value).lower()

    rejected = inbox.reject(second.id, reason="Check the data quality first")
    assert rejected["status"] == ApprovalStatus.REJECTED.value
    assert rejected["decision_reason"] == "Check the data quality first"
    assert inbox.list_inbox()["counts"]["rejected"] == 1

    # Decided items cannot be deferred or approved again.
    with pytest.raises(ValueError):
        inbox.set_deferred(first.id, deferred=True)
    with pytest.raises(GateError) as already:
        inbox.approve(first.id)
    message = friendly_gate_error(already.value)
    assert "already been decided" in message
    assert "INVALID_STATE" not in message


def test_inbox_external_send_approval_shows_channel_and_authority_roles():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    approval = _stage(
        approvals,
        key="work-1",
        action_type="parent_circular",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy=AutonomyLevel.L3,
        destination="gmail:school-verified",
        payload={
            "title": "Attendance follow-up circular",
            "rationale": "Share the follow-up with families and invite them to check records.",
            "channel": "gmail",
            "channel_label": "Gmail",
            "audience": "Families of students in the affected section",
            "subject": "Attendance follow-up",
            "body": "Dear Parent or Guardian...",
            "linked_investigation_summaries": ["Attendance · Grade 8 · Section 8B"],
            "origin": "work",
            "origin_label": "Work mode",
        },
    )
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)
    item = inbox.get_item(approval.id)
    assert item["action_type_label"] == "Parent circular"
    assert item["channel_label"] == "Gmail"
    assert item["autonomy_label"].startswith("Acts only after")
    assert "Principal" in item["required_approver_roles"]
    assert item["origin"] == "work"
    assert "Work mode" in item["why_this"]
    approved = inbox.approve(approval.id)
    assert approved["status"] == ApprovalStatus.APPROVED.value


def test_friendly_gate_errors_never_expose_machine_codes():
    for code in ("INVALID_STATE", "AUTHORIZATION_DENIED", "TENANT_DENIED", "INVALID_INPUT"):
        exc = GateError("failure", code=code)
        message = friendly_gate_error(exc)
        assert message
        assert code not in message
        assert str(exc).strip() != message
