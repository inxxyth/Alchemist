"""Project live approval decisions onto the Today board.

Today is the overview the school leader sees first. Approval cards on Today must
come from the live Approval inbox / Gate, never from a stale static snapshot, so
an approved, rejected or deferred item is not asked about again. Non-approval
Today cards (attendance signals, tasks) are preserved from the base view.
"""

from __future__ import annotations

from typing import Any, Mapping

from domain_engines.investigation.approval_inbox import ApprovalInboxService
from gate.approvals import ApprovalStatus

TODAY_BUCKET_ORDER = (
    "DECIDE_NOW",
    "APPROVE",
    "KEPT_LATER",
    "REVIEW_TODAY",
    "FYI",
    "WATCHING",
    "SETTLED",
)
_BUCKET_INDEX = {name: index for index, name in enumerate(TODAY_BUCKET_ORDER)}


def _approval_card(
    item: Mapping[str, Any],
    *,
    generated_at: str,
) -> dict[str, Any]:
    approval_id = str(item["approval_id"])
    status = str(item["status"])
    deferred = bool(item.get("deferred"))
    reason = str(item.get("decision_reason") or "").strip()
    if status == ApprovalStatus.PENDING_HUMAN_APPROVAL.value:
        bucket = "KEPT_LATER" if deferred else "APPROVE"
        priority = 70.0 if deferred else 90.0
        if deferred:
            why = (
                "You kept this action for later. It is not waiting on a decision "
                "today and nothing has been sent or changed."
            )
        else:
            why = (
                "This action is waiting for a named staff member with authority to "
                "approve or reject it. Nothing has been sent or changed yet."
            )
    else:
        bucket = "SETTLED"
        priority = 10.0
        if status == ApprovalStatus.APPROVED.value:
            why = (
                "You approved this action. It is closed as approved and will not be "
                "asked for review again."
            )
        elif status == ApprovalStatus.REJECTED.value:
            why = (
                "You rejected this action. Nothing was sent or changed, and it will "
                "not be asked for approval again."
                + (f" Reason: {reason}" if reason else "")
            )
        else:
            why = (
                "This action is closed and will not run. Prepare a new request if it "
                "is still needed."
            )
    return {
        "card_id": f"today-approval-{approval_id}",
        "bucket": bucket,
        "title": str(item["title"]),
        "summary": str(item["rationale"]),
        "why_seeing_this": why,
        "source_type": "approval",
        "source_id": approval_id,
        "priority": priority,
        "created_at": str(item.get("created_at") or generated_at),
        "approval_id": approval_id,
        "evidence_ids": list(item.get("evidence_ids") or []),
        "due_date": None,
        "approval_status": status,
        "approval_deferred": deferred,
        "approval_decision_reason": reason,
        "approval_decided_at": item.get("decided_at"),
        "approval_outcome_label": str(item.get("outcome_label") or ""),
        "approval_next_step": str(item.get("next_step") or ""),
    }


def project_today(
    base_view: Mapping[str, Any],
    inbox: ApprovalInboxService,
) -> dict[str, Any]:
    """Return a Today view whose approval cards come from the live inbox."""
    generated_at = str(base_view.get("generated_at") or "")
    base_cards = [
        dict(card)
        for card in (base_view.get("cards") or [])
        if isinstance(card, Mapping)
        and card.get("source_type") != "approval"
    ]
    inbox_payload = inbox.list_inbox()
    approval_cards = [
        _approval_card(item, generated_at=generated_at)
        for item in inbox_payload["approvals"]
    ]
    cards = [*base_cards, *approval_cards]
    cards.sort(
        key=lambda card: (
            _BUCKET_INDEX.get(str(card.get("bucket")), 99),
            -float(card.get("priority") or 0),
            str(card.get("card_id") or ""),
        )
    )

    count_keys = set((base_view.get("counts") or {}).keys())
    count_keys.update(str(card.get("bucket")) for card in cards)
    count_keys.update({"APPROVE", "KEPT_LATER", "SETTLED"})
    counts = {key: 0 for key in sorted(count_keys)}
    for card in cards:
        bucket = str(card.get("bucket"))
        counts[bucket] = counts.get(bucket, 0) + 1

    empty = not cards
    empty_message = (
        str(base_view.get("empty_message") or "No items need your attention right now.")
        if empty
        else None
    )
    return {
        "actor_id": base_view.get("actor_id", inbox.actor.actor_id),
        "group_id": base_view.get("group_id", inbox.actor.group_id),
        "school_id": base_view.get("school_id", inbox.actor.school_id),
        "generated_at": generated_at,
        "cards": cards,
        "counts": counts,
        "empty": empty,
        "empty_message": empty_message,
    }
