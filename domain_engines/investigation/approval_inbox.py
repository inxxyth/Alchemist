"""Approval inbox projection and decision service over the Gate.

This is the human decision surface for actions prepared by Ask/Work or seeded
reviews. It never executes a side effect: it only records named-person
approve/reject decisions through ``ApprovalService`` and exposes a rich,
plain-language card (what it does, where it came from, why a person must
decide, who/when, and draft preview). "Keep for later" is a preview UX flag on
pending items and does not bypass the Gate.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from alan_platform.tenancy import ActorContext
from gate.action_classifier import CLASSROOM_REVISION_WORKSHEET, CONNECTOR_REPLIES, GMAIL_REPLY_DRAFT, OUTLOOK_REPLY, TEAMS_REPLY, WHATSAPP_REPLY
from gate.approvals import Approval, ApprovalService, ApprovalStatus, GateError

ACTION_TYPE_LABELS: dict[str, str] = {
    "attendance_followup_task": "Attendance follow-up task",
    "attendance_letter_draft": "Attendance letter draft",
    "clinic_parent_notice_draft": "Clinic parent notice draft",
    "parent_attendance_notice": "Parent attendance notice",
    "parent_circular": "Parent circular",
    "attendance_letter": "Attendance letter",
    "fee_reminder": "Fee reminder",
    "staff_email": "Staff email",
    "classroom_post": "Google Classroom post",
    GMAIL_REPLY_DRAFT: "Gmail reply draft",
    WHATSAPP_REPLY: "WhatsApp reply",
    OUTLOOK_REPLY: "Outlook reply",
    TEAMS_REPLY: "Microsoft Teams reply",
    CLASSROOM_REVISION_WORKSHEET: "Google Classroom revision worksheet",
    "teams_message": "Microsoft Teams message",
    "internal_task": "Internal follow-up task",
}

CLASS_LABELS: dict[str, str] = {
    "READ": "Reads school records",
    "ANALYZE": "Analyses school records",
    "DRAFT_INTERNAL": "Prepares a draft for staff review",
    "INTERNAL_WRITE": "Creates an internal follow-up",
    "EXTERNAL_SEND": "Sends a message after approval",
    "RECORD_WRITE": "Updates a school record after approval",
    "HIGH_STAKES": "High-stakes decision — people decide",
    "ADMIN": "Administration",
}

AUTONOMY_LABELS: dict[str, str] = {
    "L0": "Observes only — nothing is shown as an action",
    "L1": "Suggests only — staff decide what to do",
    "L2": "Prepares the work for a named staff member to review",
    "L3": "Acts only after a named staff member approves",
    "L4": "Repeats a staff-approved routine within set limits",
    "L5": "Two named staff members must approve",
}

ROLE_LABELS: dict[str, str] = {
    "principal": "Principal",
    "deputy": "Deputy Principal",
    "attendance_officer": "Attendance Officer",
    "head_of_year": "Head of Year",
    "head_of_academic": "Head of Academic",
    "teacher": "Teacher",
    "nurse": "School Nurse",
    "head_of_clinic": "Head of Clinic",
    "bursar": "Bursar",
    "finance": "Finance",
    "hr": "HR",
    "registrar": "Registrar",
    "counselor": "Counselor",
    "senco": "SENCO / Inclusion Lead",
    "it_admin": "IT Admin",
    "dpo": "Data Protection Officer",
    "designated_safeguarding_lead": "Designated Safeguarding Lead",
}

DESTINATION_LABELS: dict[str, str] = {
    "internal://work-queue": "Internal task list",
    "internal://drafts": "Draft folder for staff review",
    "internal://approvals": "Approval queue",
    "internal://sis-write-proposal": "School records change request",
    "gmail:school-verified": "Gmail",
    "gmail:drafts": "Gmail drafts",
    "outlook:reply": "Outlook conversation",
    "teams:reply": "Microsoft Teams thread",
    "whatsapp_business:reply": "WhatsApp conversation",
    "outlook:school-verified": "Outlook",
    "teams:school-channel": "Microsoft Teams",
    "google_classroom:class": "Google Classroom",
    "sis:portal": "School SIS / ERP portal",
    "whatsapp_business:approved-template": "WhatsApp Business",
}


def _humanise(value: str) -> str:
    return " ".join(part.capitalize() for part in value.replace("_", " ").split())


def _role_label(role: str) -> str:
    return ROLE_LABELS.get(role, _humanise(role))


def _actor_label(actor_id: str) -> str:
    if not actor_id:
        return "School staff"
    parts = actor_id.split("-")
    for candidate in reversed(parts):
        if candidate in ROLE_LABELS:
            return ROLE_LABELS[candidate]
    for key, label in ROLE_LABELS.items():
        if key.replace("_", "-") in actor_id or key in actor_id:
            return label
    return "School staff"


class ApprovalInboxService:
    """Read and decide approvals for one authenticated actor."""

    def __init__(
        self,
        *,
        approvals: ApprovalService,
        actor: ActorContext,
    ) -> None:
        self.approvals = approvals
        self.actor = actor
        self._deferred: set[str] = set()

    # ------------------------------------------------------------------
    # Projection
    # ------------------------------------------------------------------
    def _present(self, approval: Approval) -> dict[str, Any]:
        payload = dict(approval.payload or {})
        title = str(
            payload.get("title")
            or approval.recommendation
            or ACTION_TYPE_LABELS.get(approval.action_type)
            or "Prepared action"
        )
        rationale = str(
            payload.get("rationale")
            or payload.get("summary")
            or approval.recommendation
            or "Prepared for named-person review."
        )
        destination_label = str(
            payload.get("channel_label")
            or DESTINATION_LABELS.get(approval.destination)
            or approval.destination
        )
        origin = str(payload.get("origin") or "seed")
        origin_label = str(
            payload.get("origin_label")
            or ("Work mode" if origin == "work" else "Attendance review")
        )
        linked_raw = payload.get("linked_investigation_summaries") or payload.get(
            "linked_investigations"
        )
        linked_investigations: list[str] = []
        if isinstance(linked_raw, (list, tuple)):
            linked_investigations = [str(item) for item in linked_raw if str(item).strip()]
        elif isinstance(linked_raw, str) and linked_raw.strip():
            linked_investigations = [linked_raw.strip()]
        required_roles = [_role_label(role) for role in approval.required_approver_roles]
        risk_notes_raw = payload.get("risk_notes")
        if not risk_notes_raw:
            risk_notes_raw = approval.risk_notes
        risk_notes: list[str] = []
        if isinstance(risk_notes_raw, (list, tuple)):
            risk_notes = [str(note) for note in risk_notes_raw if str(note).strip()]
        why_this = str(payload.get("why_this") or "").strip()
        if not why_this:
            if origin == "work":
                why_this = (
                    "Alan prepared this in Work mode from the linked investigation "
                    "evidence. A named member of staff with authority must approve it "
                    "before anything is sent or changed."
                )
            else:
                why_this = (
                    f"This came from the {origin_label.lower()} and waits for a named "
                    "member of staff with authority to approve or reject it. Nothing is "
                    "sent or changed until then."
                )
        deferred = approval.id in self._deferred
        outcome, outcome_label, next_step = self._outcome(
            approval, deferred=deferred
        )
        rework_prompt = ""
        if approval.status is ApprovalStatus.REJECTED:
            reason = (approval.decision_reason or "").strip().rstrip(". ") or "no reason recorded"
            rework_prompt = (
                f"Prepare a revised version of the rejected request \u201c{title}\u201d. "
                f"The reason it was rejected was: {reason}. "
                "Create a fresh draft for approval; do not resubmit the rejected action."
            )
        return {
            "approval_id": approval.id,
            "status": approval.status.value,
            "action_type": approval.action_type,
            "action_type_label": ACTION_TYPE_LABELS.get(
                approval.action_type, _humanise(approval.action_type)
            ),
            "action_class": approval.action_class.value,
            "action_class_label": CLASS_LABELS.get(
                approval.action_class.value, _humanise(approval.action_class.value)
            ),
            "autonomy_level": approval.autonomy_level.name,
            "autonomy_label": AUTONOMY_LABELS.get(
                approval.autonomy_level.name, "A named staff member reviews this"
            ),
            "title": title,
            "rationale": rationale,
            "destination": approval.destination,
            "destination_label": destination_label,
            "channel": str(payload.get("channel") or ""),
            "channel_label": str(payload.get("channel_label") or destination_label),
            "audience": str(payload.get("audience") or ""),
            "subject": str(payload.get("subject") or ""),
            "body": str(payload.get("body") or ""),
            "prepared_by": (
                "Alan" if approval.action_type in CONNECTOR_REPLIES | {CLASSROOM_REVISION_WORKSHEET, GMAIL_REPLY_DRAFT}
                else _actor_label(approval.proposer_actor_id)
            ),
            "required_approver_roles": required_roles,
            "created_at": approval.created_at.isoformat() if approval.created_at else "",
            "expires_at": approval.expires_at.isoformat() if approval.expires_at else "",
            "decided_at": approval.decision_at.isoformat() if approval.decision_at else None,
            "decision_reason": approval.decision_reason or "",
            "evidence_count": len(approval.evidence_ids),
            "evidence_ids": list(approval.evidence_ids),
            "linked_investigations": linked_investigations,
            "risk_notes": risk_notes,
            "recommendation": approval.recommendation,
            "preview_only": True,
            "deferred": deferred,
            "origin": origin,
            "origin_label": origin_label,
            "why_this": why_this,
            "outcome": outcome,
            "outcome_label": outcome_label,
            "next_step": next_step,
            "rework_prompt": rework_prompt,
        }

    @staticmethod
    def _outcome(
        approval: Approval, *, deferred: bool
    ) -> tuple[str, str, str]:
        status = approval.status
        if status is ApprovalStatus.PENDING_HUMAN_APPROVAL:
            if deferred:
                return (
                    "kept_for_later",
                    "Kept for later",
                    "This action is kept for later and is not waiting on a decision today. "
                    "Nothing has been sent or changed.",
                )
            return (
                "awaiting_decision",
                "Waiting for a decision",
                "A named member of staff with authority can approve, reject or keep "
                "this action for later. Nothing is sent or changed until then.",
            )
        if status is ApprovalStatus.APPROVED:
            return (
                "approved",
                "Approved \u2014 ready for the next step",
                "This action is recorded as approved and will not be asked for approval "
                "again. In the live app it moves through the replay-safe outbox; this "
                "preview does not execute or send it.",
            )
        if status is ApprovalStatus.REJECTED:
            return (
                "rejected",
                "Rejected \u2014 closed, nothing will run",
                "Nothing was sent or changed. The reason is saved in the audit log and "
                "this action will not be asked for approval again. To try again, prepare "
                "a revised draft in Work; it creates a new approval.",
            )
        return (
            "closed",
            "Closed",
            "This action is closed and will not run. Prepare a new request if it is "
            "still needed.",
        )

    def counts(self, items: tuple[dict[str, Any], ...]) -> dict[str, int]:
        counts = {
            "pending": 0,
            "deferred": 0,
            "approved": 0,
            "rejected": 0,
        }
        for item in items:
            status = item["status"]
            if status == ApprovalStatus.PENDING_HUMAN_APPROVAL.value:
                if item["deferred"]:
                    counts["deferred"] += 1
                else:
                    counts["pending"] += 1
            elif status == ApprovalStatus.APPROVED.value:
                counts["approved"] += 1
            elif status == ApprovalStatus.REJECTED.value:
                counts["rejected"] += 1
        return counts

    def list_inbox(self) -> dict[str, Any]:
        items = tuple(self._present(approval) for approval in self.approvals.list_all(self.actor))
        return {"approvals": [dict(item) for item in items], "counts": self.counts(items)}

    def get_item(self, approval_id: str) -> dict[str, Any]:
        return self._present(self.approvals.get(self.actor, approval_id))

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------
    def approve(self, approval_id: str, *, reason: str = "") -> dict[str, Any]:
        approval = self.approvals.approve(
            self.actor,
            approval_id,
            reason=reason.strip(),
        )
        self._deferred.discard(approval_id)
        return self._present(approval)

    def reject(self, approval_id: str, *, reason: str) -> dict[str, Any]:
        if not reason or not reason.strip():
            raise ValueError("Add a short reason before rejecting this action.")
        approval = self.approvals.reject(
            self.actor,
            approval_id,
            reason=reason.strip(),
        )
        self._deferred.discard(approval_id)
        return self._present(approval)

    def set_deferred(self, approval_id: str, *, deferred: bool) -> dict[str, Any]:
        approval = self.approvals.get(self.actor, approval_id)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise ValueError("Only actions waiting for approval can be kept for later.")
        if deferred:
            self._deferred.add(approval_id)
        else:
            self._deferred.discard(approval_id)
        return self._present(approval)


def friendly_gate_error(exc: GateError) -> str:
    """Map Gate errors to plain-English inbox messages (no machine codes)."""
    code = getattr(exc, "code", "")
    if code in ("INVALID_STATE",):
        return "This action has already been decided, so it can no longer be changed here."
    if code in ("AUTHORIZATION_DENIED",):
        return "Your role is not able to decide this action."
    if code in ("TENANT_DENIED",):
        return "This approval belongs to a different school and cannot be opened here."
    if code == "INVALID_INPUT":
        return "Add a short reason before rejecting this action."
    return "This approval could not be updated right now. Please try again."
