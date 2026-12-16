"""Phase 1 P1.3 — complete approval cards and content binding."""

from __future__ import annotations

from datetime import timedelta

import pytest

from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ContentHashMismatch
from gate.cards import build_approval_card


def _stage(approvals):
    proposer = make_actor(roles=("attendance_officer",))
    return approvals.stage(
        proposer,
        action_type="parent_attendance_notice",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={
            "title": "Attendance follow-up notice",
            "body": "Dear Parent or Guardian, please contact the school office.",
            "channel": "gmail",
            "recipient_details": [
                {
                    "recipient_id": "syn-grd-alpha-002",
                    "role": "guardian",
                    "relationship": "parent",
                }
            ],
        },
        destination="gmail:school-verified",
        recipients=("syn-grd-alpha-002",),
        idempotency_key="card-001",
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Send the factual attendance notice",
        risk_notes=("Check the recipient list and template before approval.",),
        evidence_ids=("ev_000009",),
        metric_definitions=({"metric_id": "effective_absence_days", "version": "1.0"},),
        policy_checks=({"check": "curfew", "passed": True},),
        now=AS_OF,
    )


def test_approval_card_contains_complete_review_context():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    approval = _stage(approvals)
    card = build_approval_card(approval)
    data = card.to_dict()
    assert data["approval_id"] == approval.id
    assert data["group_id"] == "syn-group-alpha" or data["group_id"] == approval.group_id
    assert data["action_type"] == "parent_attendance_notice"
    assert data["action_class"] == "EXTERNAL_SEND"
    assert data["autonomy_level"] == "L3"
    assert data["destination"] == "gmail:school-verified"
    assert data["payload"]["body"].startswith("Dear Parent")
    assert data["content_hash"] == approval.content_hash
    assert data["content_hash_valid"] is True
    assert data["recipients"] == [
        {
            "recipient_id": "syn-grd-alpha-002",
            "role": "guardian",
            "relationship": "parent",
        }
    ]
    assert data["evidence_ids"] == ["ev_000009"]
    assert data["metric_definitions"] == [
        {"metric_id": "effective_absence_days", "version": "1.0"}
    ]
    assert data["policy_checks"] == [{"check": "curfew", "passed": True}]
    assert data["recommendation"] == "Send the factual attendance notice"
    assert data["risk_notes"] == ["Check the recipient list and template before approval."]
    assert data["expires_at"]
    assert data["required_approver_roles"]
    assert data["status"] == "PENDING_HUMAN_APPROVAL"
    assert card.card_id == f"card-{approval.id}"


def test_approval_card_rejects_tampered_content():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    approval = _stage(approvals)
    approval.payload["body"] = "Changed after staging"
    with pytest.raises(ContentHashMismatch):
        build_approval_card(approval)


def test_recipient_fallback_uses_ids_when_details_absent():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    proposer = make_actor(roles=("principal",))
    approval = approvals.stage(
        proposer,
        action_type="staff_email",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={"title": "Staff note", "body": "Hello"},
        destination="outlook:school-verified",
        recipients=("syn-actor-alpha-teacher",),
        idempotency_key="card-002",
        expires_at=AS_OF + timedelta(hours=2),
        now=AS_OF,
    )
    card = build_approval_card(approval)
    assert card.recipients == (
        {"recipient_id": "syn-actor-alpha-teacher", "role": "recipient", "relationship": ""},
    )
