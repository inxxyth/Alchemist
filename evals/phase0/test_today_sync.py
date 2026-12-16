"""Today projection stays in sync with live approval decisions."""

from __future__ import annotations

from datetime import timedelta

import pytest

from domain_engines.investigation.approval_inbox import (
    ApprovalInboxService,
    friendly_gate_error,
)
from domain_engines.investigation.today_board import project_today
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalStatus, GateError


def _base_today() -> dict:
    return {
        "actor_id": "syn-actor-alpha-principal",
        "group_id": "syn-group-001",
        "school_id": "syn-school-alpha",
        "generated_at": AS_OF.isoformat(),
        "cards": [
            {
                "card_id": "today-approval-apr_000001",
                "bucket": "APPROVE",
                "title": "Approval waiting: stale_static_seed",
                "summary": "Stale approval card that must be replaced by the live Gate.",
                "why_seeing_this": "Stale fixture.",
                "source_type": "approval",
                "source_id": "apr_000001",
                "priority": 90.0,
                "created_at": AS_OF.isoformat(),
                "approval_id": "apr_000001",
                "evidence_ids": [],
                "due_date": None,
            },
            {
                "card_id": "sig-att-ladder-syn-stu-alpha-8b-0001",
                "bucket": "REVIEW_TODAY",
                "title": "Effective absence threshold reached",
                "summary": "4 effective absence days in the term.",
                "why_seeing_this": "Computed from attendance records.",
                "source_type": "student_attendance_ladder",
                "source_id": "syn-stu-alpha-8b-0001:8B",
                "priority": 40.0,
                "created_at": AS_OF.isoformat(),
                "approval_id": None,
                "evidence_ids": [],
                "due_date": None,
            },
        ],
        "counts": {"APPROVE": 1, "REVIEW_TODAY": 1},
        "empty": False,
        "empty_message": None,
    }


def _stage(
    approvals,
    *,
    key="sync-1",
    title="Prepare attendance follow-up task",
    rationale="Families in Section 8B need a factual follow-up.",
    origin="work",
    origin_label="Work mode",
):
    proposer = make_actor(roles=("attendance_officer",))
    return approvals.stage(
        proposer,
        action_type="attendance_followup_task",
        action_class=ActionClass.INTERNAL_WRITE,
        autonomy_level=AutonomyLevel.L2,
        payload={
            "title": title,
            "rationale": rationale,
            "channel": "internal",
            "channel_label": "Internal task list",
            "audience": "Attendance Officer",
            "body": "Open an internal follow-up task.",
            "linked_investigation_summaries": ["Attendance · Grade 8 · Section 8B"],
            "origin": origin,
            "origin_label": origin_label,
            "preview_only": True,
        },
        destination="internal://work-queue",
        recipients=(),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=24),
        recommendation=title,
        risk_notes=("Nothing is sent externally by this action.",),
        evidence_ids=("ev_000009",),
        now=AS_OF,
    )


def test_today_projection_replaces_static_cards_and_shows_new_work_approval():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)

    before = project_today(_base_today(), inbox)
    assert [card["source_id"] for card in before["cards"]] == ["syn-stu-alpha-8b-0001:8B"]
    assert before["counts"]["APPROVE"] == 0
    assert before["counts"]["REVIEW_TODAY"] == 1
    assert before["counts"]["KEPT_LATER"] == 0
    assert before["counts"]["SETTLED"] == 0
    assert sum(before["counts"].values()) == len(before["cards"])

    staged = _stage(approvals, key="sync-1", title="New work follow-up")
    after = project_today(_base_today(), inbox)
    approval_cards = [c for c in after["cards"] if c["source_type"] == "approval"]
    assert len(approval_cards) == 1
    card = approval_cards[0]
    assert card["card_id"] == f"today-approval-{staged.id}"
    assert card["approval_id"] == staged.id
    assert card["source_id"] == staged.id
    assert card["bucket"] == "APPROVE"
    assert card["title"] == "New work follow-up"
    assert card["approval_status"] == ApprovalStatus.PENDING_HUMAN_APPROVAL.value
    assert card["approval_deferred"] is False
    assert card["evidence_ids"] == ["ev_000009"]
    assert "waiting for a named staff member" in card["why_seeing_this"]
    assert "stale_static_seed" not in str(after)
    assert after["counts"]["APPROVE"] == 1
    assert after["counts"]["REVIEW_TODAY"] == 1
    assert sum(after["counts"].values()) == len(after["cards"])


def test_today_projection_follows_defer_approve_and_reject_decisions():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)

    deferred_one = _stage(approvals, key="sync-defer", title="Defer this task")
    approved_one = _stage(approvals, key="sync-approve", title="Approve this task")
    rejected_one = _stage(approvals, key="sync-reject", title="Reject this task")
    pending = project_today(_base_today(), inbox)
    assert pending["counts"]["APPROVE"] == 3
    assert pending["counts"]["SETTLED"] == 0

    inbox.set_deferred(deferred_one.id, deferred=True)
    deferred = project_today(_base_today(), inbox)
    deferred_card = next(
        c for c in deferred["cards"] if c.get("approval_id") == deferred_one.id
    )
    assert deferred_card["bucket"] == "KEPT_LATER"
    assert deferred_card["approval_deferred"] is True
    assert deferred_card["approval_status"] == ApprovalStatus.PENDING_HUMAN_APPROVAL.value
    assert deferred["counts"]["APPROVE"] == 2
    assert deferred["counts"]["KEPT_LATER"] == 1
    assert "kept this action for later" in deferred_card["why_seeing_this"]

    inbox.set_deferred(deferred_one.id, deferred=False)
    restored = project_today(_base_today(), inbox)
    restored_card = next(
        c for c in restored["cards"] if c.get("approval_id") == deferred_one.id
    )
    assert restored_card["bucket"] == "APPROVE"
    assert restored["counts"]["KEPT_LATER"] == 0

    approved_item = inbox.approve(approved_one.id, reason="Proceed")
    assert approved_item["outcome"] == "approved"
    assert "will not be asked for approval again" in approved_item["next_step"]
    approved_view = project_today(_base_today(), inbox)
    approved_card = next(
        c for c in approved_view["cards"] if c.get("approval_id") == approved_one.id
    )
    assert approved_card["bucket"] == "SETTLED"
    assert approved_card["approval_status"] == ApprovalStatus.APPROVED.value
    assert "will not be asked for review again" in approved_card["why_seeing_this"]
    assert approved_view["counts"]["APPROVE"] == 2
    assert approved_view["counts"]["SETTLED"] == 1

    reason = "Check the health wording with the nurse first."
    rejected_item = inbox.reject(rejected_one.id, reason=reason)
    assert rejected_item["outcome"] == "rejected"
    assert "closed, nothing will run" in rejected_item["outcome_label"]
    assert "audit log" in rejected_item["next_step"]
    assert "will not be asked for approval again" in rejected_item["next_step"]
    assert "fresh draft" in rejected_item["rework_prompt"]
    assert reason in rejected_item["rework_prompt"]
    assert "Reject this task" in rejected_item["rework_prompt"]

    rejected_view = project_today(_base_today(), inbox)
    rejected_card = next(
        c for c in rejected_view["cards"] if c.get("approval_id") == rejected_one.id
    )
    assert rejected_card["bucket"] == "SETTLED"
    assert rejected_card["approval_status"] == ApprovalStatus.REJECTED.value
    assert rejected_card["approval_decision_reason"] == reason
    assert "will not be asked for approval again" in rejected_card["why_seeing_this"]
    assert reason in rejected_card["why_seeing_this"]
    assert rejected_view["counts"]["APPROVE"] == 1
    assert rejected_view["counts"]["SETTLED"] == 2
    assert sum(rejected_view["counts"].values()) == len(rejected_view["cards"])
    assert inbox.list_inbox()["counts"] == {
        "pending": 1,
        "deferred": 0,
        "approved": 1,
        "rejected": 1,
    }

    # Rejected actions are closed: no second approval or deferral is possible.
    with pytest.raises(GateError) as already:
        inbox.approve(rejected_one.id)
    message = friendly_gate_error(already.value)
    assert "already been decided" in message
    assert "INVALID_STATE" not in message
    with pytest.raises(ValueError):
        inbox.set_deferred(rejected_one.id, deferred=True)


def test_today_projection_empty_base_has_explicit_empty_state():
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    actor = make_actor(roles=("principal",))
    inbox = ApprovalInboxService(approvals=approvals, actor=actor)
    base = {
        **_base_today(),
        "cards": [],
        "counts": {},
        "empty": True,
    }
    view = project_today(base, inbox)
    assert view["empty"] is True
    assert view["empty_message"]
    assert {k: v for k, v in view["counts"].items() if v} == {}
