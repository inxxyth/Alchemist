"""Independent action classifier and authorisation rules (never model-driven)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext


class ActionClass(str, Enum):
    READ = "READ"
    ANALYZE = "ANALYZE"
    DRAFT_INTERNAL = "DRAFT_INTERNAL"
    INTERNAL_WRITE = "INTERNAL_WRITE"
    EXTERNAL_SEND = "EXTERNAL_SEND"
    RECORD_WRITE = "RECORD_WRITE"
    HIGH_STAKES = "HIGH_STAKES"
    ADMIN = "ADMIN"


class AutonomyLevel(IntEnum):
    L0 = 0
    L1 = 1
    L2 = 2
    L3 = 3
    L4 = 4
    L5 = 5


class RequestOrigin(str, Enum):
    HUMAN_SESSION = "human_session"
    STANDING_RULE = "standing_rule"
    CONNECTOR_EVENT = "connector_event"
    UNTRUSTED_CONTENT = "untrusted_content"  # email/document/web/memory


CLASSROOM_REVISION_WORKSHEET = "classroom_revision_worksheet"
GMAIL_REPLY_DRAFT = "gmail_reply_draft"
WHATSAPP_REPLY = "whatsapp_reply"
OUTLOOK_REPLY = "outlook_reply"
TEAMS_REPLY = "teams_reply"
CONNECTOR_REPLIES = frozenset((WHATSAPP_REPLY, OUTLOOK_REPLY, TEAMS_REPLY))
_CONNECTOR_DRAFTS = {
    CLASSROOM_REVISION_WORKSHEET: (ActionClass.RECORD_WRITE, "google_classroom:class", 0),
    GMAIL_REPLY_DRAFT: (ActionClass.RECORD_WRITE, "gmail:drafts", 1),
    WHATSAPP_REPLY: (ActionClass.EXTERNAL_SEND, "whatsapp_business:reply", 1),
    OUTLOOK_REPLY: (ActionClass.EXTERNAL_SEND, "outlook:reply", 1),
    TEAMS_REPLY: (ActionClass.EXTERNAL_SEND, "teams:reply", 1),
}


HIGH_STAKES_ACTION_TYPES = frozenset(
    {
        "safeguarding_referral",
        "sen_placement",
        "discipline_action",
        "grade_publication",
        "fee_escalation",
        "fee_exclusion",
        "role_change",
        "data_deletion",
    }
)

NEVER_SINGLE_AUTOMATION = HIGH_STAKES_ACTION_TYPES

# Specific action authorities from the blueprint access matrix (examples).
_ACTION_AUTHORITY: dict[str, tuple[str, ...]] = {
    CLASSROOM_REVISION_WORKSHEET: ("teacher",),
    GMAIL_REPLY_DRAFT: ("principal", "deputy"),
    WHATSAPP_REPLY: ("principal", "deputy"),
    OUTLOOK_REPLY: ("principal", "deputy"),
    TEAMS_REPLY: ("principal", "deputy"),
    "attendance_letter": ("attendance_officer", "head_of_year", "principal"),
    "parent_attendance_notice": (
        "attendance_officer",
        "head_of_year",
        "principal",
    ),
    "clinic_parent_notice": ("nurse", "head_of_clinic"),
    "medication_administration": ("nurse", "head_of_clinic"),
    "grade_publication": ("head_of_academic", "principal"),
    "report_card_release": ("head_of_academic", "principal"),
    "fee_reminder": ("bursar", "finance"),
    "fee_escalation": ("bursar", "principal"),
    "fee_exclusion": ("bursar", "principal"),
    "staff_cover_assignment": ("deputy", "hr"),
    "safeguarding_referral": ("designated_safeguarding_lead", "principal"),
    "role_change": ("it_admin", "principal"),
    "connector_credentials": ("it_admin", "dpo"),
    "data_deletion": ("it_admin", "dpo"),
    "sen_placement": ("senco", "principal"),
    "discipline_action": ("head_of_year", "principal"),
}

_CLASS_FALLBACK_AUTHORITY: dict[ActionClass, tuple[str, ...]] = {
    ActionClass.DRAFT_INTERNAL: (),
    ActionClass.INTERNAL_WRITE: (),
    ActionClass.EXTERNAL_SEND: (
        "principal",
        "deputy",
        "head_of_year",
        "head_of_academic",
        "attendance_officer",
        "nurse",
        "bursar",
        "hr",
        "registrar",
    ),
    ActionClass.RECORD_WRITE: (
        "principal",
        "deputy",
        "teacher",
        "attendance_officer",
        "registrar",
        "nurse",
        "head_of_academic",
        "hr",
    ),
    ActionClass.HIGH_STAKES: ("principal",),
    ActionClass.ADMIN: ("it_admin", "principal"),
    ActionClass.READ: (),
    ActionClass.ANALYZE: (),
}


@dataclass(frozen=True)
class ActionProposal:
    action_type: str
    action_class: ActionClass
    autonomy_level: AutonomyLevel
    destination: str
    recipients: tuple[str, ...] = ()
    payload_summary: str = ""


@dataclass(frozen=True)
class RequestRecord:
    origin: RequestOrigin
    action_type: str
    destination: str
    recipients: tuple[str, ...]
    actor_id: str


@dataclass(frozen=True)
class ClassificationDecision:
    allowed: bool
    code: str
    reason: str
    requires_approval: bool
    requires_dual_approval: bool
    required_approver_roles: tuple[str, ...]


def requires_approval(action_class: ActionClass) -> bool:
    return action_class not in (ActionClass.READ, ActionClass.ANALYZE)


def allowed_approver_roles(
    action_type: str, action_class: ActionClass
) -> tuple[str, ...]:
    if action_type in _ACTION_AUTHORITY:
        return _ACTION_AUTHORITY[action_type]
    return _CLASS_FALLBACK_AUTHORITY.get(action_class, ())


def classify_action(
    proposal: ActionProposal,
    *,
    request_origin: RequestOrigin = RequestOrigin.HUMAN_SESSION,
) -> ClassificationDecision:
    """Apply the action-class/autonomy rules independently of any model."""
    if request_origin is RequestOrigin.UNTRUSTED_CONTENT:
        return ClassificationDecision(
            allowed=False,
            code="UNTRUSTED_INSTRUCTION",
            reason="untrusted content cannot propose or approve an action",
            requires_approval=True,
            requires_dual_approval=False,
            required_approver_roles=(),
        )

    connector_target = _CONNECTOR_DRAFTS.get(proposal.action_type)
    if request_origin is RequestOrigin.CONNECTOR_EVENT or connector_target is not None:
        if (
            request_origin is not RequestOrigin.CONNECTOR_EVENT
            or connector_target is None
            or proposal.autonomy_level is not AutonomyLevel.L3
            or (proposal.action_class, proposal.destination, len(proposal.recipients)) != connector_target
        ):
            return _deny("connector events can only stage registered drafts for named approval")

    action_class = proposal.action_class
    level = proposal.autonomy_level
    is_high = action_class is ActionClass.HIGH_STAKES or (
        proposal.action_type in HIGH_STAKES_ACTION_TYPES
    )

    if is_high:
        if action_class is not ActionClass.HIGH_STAKES:
            return _deny("high-stakes action must declare HIGH_STAKES class")
        if level is not AutonomyLevel.L5:
            return _deny("high-stakes actions require L5 dual human control")
        if request_origin is RequestOrigin.STANDING_RULE:
            return _deny("standing rules cannot cover high-stakes actions")
        return ClassificationDecision(
            allowed=True,
            code="OK",
            reason="high-stakes action requires two named human approvers",
            requires_approval=True,
            requires_dual_approval=True,
            required_approver_roles=allowed_approver_roles(
                proposal.action_type, action_class
            ),
        )

    if action_class is ActionClass.ADMIN:
        if level is not AutonomyLevel.L5:
            return _deny("admin actions require L5 dual human control")
        if request_origin is RequestOrigin.STANDING_RULE:
            return _deny("standing rules cannot cover admin actions")
        return ClassificationDecision(
            allowed=True,
            code="OK",
            reason="admin action requires two named human approvers",
            requires_approval=True,
            requires_dual_approval=True,
            required_approver_roles=allowed_approver_roles(
                proposal.action_type, action_class
            ),
        )

    if action_class in (ActionClass.EXTERNAL_SEND, ActionClass.RECORD_WRITE):
        if level is AutonomyLevel.L4:
            return _deny(
                "standing rules cannot bypass approval for external sends or record writes"
            )
        if level is not AutonomyLevel.L3:
            return _deny(
                "external sends and record writes require L3 named human approval"
            )
        if request_origin is RequestOrigin.STANDING_RULE:
            return _deny("standing rules cannot cover external sends or record writes")
        return ClassificationDecision(
            allowed=True,
            code="OK",
            reason="staged for named-human L3 approval",
            requires_approval=True,
            requires_dual_approval=False,
            required_approver_roles=allowed_approver_roles(
                proposal.action_type, action_class
            ),
        )

    if action_class in (
        ActionClass.DRAFT_INTERNAL,
        ActionClass.INTERNAL_WRITE,
    ):
        if level in (AutonomyLevel.L0, AutonomyLevel.L1):
            return _deny("internal writes require L2 or higher")
        if level is AutonomyLevel.L5:
            return _deny("internal reversible actions do not use L5")
        return ClassificationDecision(
            allowed=True,
            code="OK",
            reason="internal reversible action",
            requires_approval=True,
            requires_dual_approval=False,
            required_approver_roles=(),
        )

    # READ / ANALYZE still flow through tool-gateway ACLs, not the Gate.
    if level is AutonomyLevel.L5:
        return _deny("read/analyse actions cannot use L5")
    return ClassificationDecision(
        allowed=True,
        code="OK",
        reason="read or analysis action",
        requires_approval=False,
        requires_dual_approval=False,
        required_approver_roles=(),
    )


def check_matches_request(
    proposal: ActionProposal,
    request: RequestRecord,
) -> ClassificationDecision:
    """Confirm the proposed action matches the trusted human request/rule."""
    base = classify_action(proposal, request_origin=request.origin)
    if not base.allowed:
        return base
    if request.origin is RequestOrigin.UNTRUSTED_CONTENT:
        return _deny("untrusted content cannot authorise actions", code="UNTRUSTED_INSTRUCTION")
    if proposal.action_type != request.action_type:
        return _deny("proposed action type does not match the request", code="ACTION_MISMATCH")
    if proposal.destination != request.destination:
        return _deny("proposed destination does not match the request", code="ACTION_MISMATCH")
    extra = set(proposal.recipients) - set(request.recipients)
    if extra:
        return _deny(
            "proposed recipients are not in the original request",
            code="ACTION_MISMATCH",
        )
    if request.origin is RequestOrigin.STANDING_RULE and base.requires_approval:
        if proposal.action_class in (
            ActionClass.EXTERNAL_SEND,
            ActionClass.RECORD_WRITE,
            ActionClass.HIGH_STAKES,
            ActionClass.ADMIN,
        ):
            return _deny(
                "standing rules are limited to internal reversible actions",
                code="ACTION_MISMATCH",
            )
    return base


def actor_is_authorised_approver(
    actor: ActorContext,
    *,
    action_type: str,
    action_class: ActionClass,
) -> bool:
    if actor.actor_type != "staff":
        return False
    roles = allowed_approver_roles(action_type, action_class)
    if not roles:
        return True
    return actor.has_role(*roles)


def _deny(reason: str, *, code: str = "GATE_BLOCKED") -> ClassificationDecision:
    return ClassificationDecision(
        allowed=False,
        code=code,
        reason=reason,
        requires_approval=True,
        requires_dual_approval=False,
        required_approver_roles=(),
    )
