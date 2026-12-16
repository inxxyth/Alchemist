"""Phase 1 P1.3 complete approval cards for named-human review."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional

from gate.approvals import Approval, ContentHashMismatch


@dataclass(frozen=True)
class ApprovalCard:
    card_id: str
    approval_id: str
    group_id: str
    school_id: str
    status: str
    action_type: str
    action_class: str
    autonomy_level: str
    destination: str
    payload: dict[str, Any]
    content_hash: str
    content_hash_valid: bool
    recipients: tuple[dict[str, str], ...]
    evidence_ids: tuple[str, ...]
    metric_definitions: tuple[dict[str, Any], ...]
    policy_checks: tuple[dict[str, Any], ...]
    recommendation: str
    risk_notes: tuple[str, ...]
    expires_at: str
    created_at: Optional[str]
    decision_reason: str
    decision_at: Optional[str]
    requires_dual_approval: bool
    required_approver_roles: tuple[str, ...]
    approver_ids: tuple[str, ...]
    version: int
    idempotency_key: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "approval_id": self.approval_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "status": self.status,
            "action_type": self.action_type,
            "action_class": self.action_class,
            "autonomy_level": self.autonomy_level,
            "destination": self.destination,
            "payload": self.payload,
            "content_hash": self.content_hash,
            "content_hash_valid": self.content_hash_valid,
            "recipients": [dict(item) for item in self.recipients],
            "evidence_ids": list(self.evidence_ids),
            "metric_definitions": [dict(item) for item in self.metric_definitions],
            "policy_checks": [dict(item) for item in self.policy_checks],
            "recommendation": self.recommendation,
            "risk_notes": list(self.risk_notes),
            "expires_at": self.expires_at,
            "created_at": self.created_at,
            "decision_reason": self.decision_reason,
            "decision_at": self.decision_at,
            "requires_dual_approval": self.requires_dual_approval,
            "required_approver_roles": list(self.required_approver_roles),
            "approver_ids": list(self.approver_ids),
            "version": self.version,
            "idempotency_key": self.idempotency_key,
        }


def _recipients(approval: Approval) -> tuple[dict[str, str], ...]:
    raw_details = approval.payload.get("recipient_details")
    details: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_details, list):
        for item in raw_details:
            if isinstance(item, Mapping) and isinstance(item.get("recipient_id"), str):
                details[item["recipient_id"]] = item
    out: list[dict[str, str]] = []
    for recipient_id in approval.recipients:
        detail = details.get(recipient_id, {})
        out.append(
            {
                "recipient_id": recipient_id,
                "role": str(detail.get("role") or "recipient"),
                "relationship": str(detail.get("relationship") or ""),
            }
        )
    return tuple(out)


def build_approval_card(approval: Approval) -> ApprovalCard:
    """Build the complete review card; fail closed on any content tamper."""
    if approval.current_hash() != approval.content_hash:
        raise ContentHashMismatch("approval content changed after staging")
    payload = json.loads(json.dumps(dict(approval.payload or {}), sort_keys=True, default=str))
    return ApprovalCard(
        card_id=f"card-{approval.id}",
        approval_id=approval.id,
        group_id=approval.group_id,
        school_id=approval.school_id,
        status=approval.status.value,
        action_type=approval.action_type,
        action_class=approval.action_class.value,
        autonomy_level=approval.autonomy_level.name,
        destination=approval.destination,
        payload=payload,
        content_hash=approval.content_hash,
        content_hash_valid=True,
        recipients=_recipients(approval),
        evidence_ids=tuple(approval.evidence_ids),
        metric_definitions=tuple(dict(item) for item in approval.metric_definitions),
        policy_checks=tuple(dict(item) for item in approval.policy_checks),
        recommendation=approval.recommendation,
        risk_notes=tuple(approval.risk_notes),
        expires_at=approval.expires_at.isoformat(),
        created_at=approval.created_at.isoformat() if approval.created_at else None,
        decision_reason=approval.decision_reason,
        decision_at=approval.decision_at.isoformat() if approval.decision_at else None,
        requires_dual_approval=approval.requires_dual_approval,
        required_approver_roles=tuple(approval.required_approver_roles),
        approver_ids=tuple(approval.approver_ids),
        version=approval.version,
        idempotency_key=approval.idempotency_key,
    )
