"""Central approval-domain derivation for RBAC Phase A2.

The scope matrix is only real at execution time if every approval has one, and
only one, domain.  New rows carry ``approval_actions.domain`` (stamped at stage
time by :func:`resolve_domain`).  Legacy rows predate that column, so they are
derived from the action plus payload discriminators.  Anything ambiguous
returns ``None`` and the execution path must fail closed.

This module is pure: no database, no model, no IO.  The same table is used by
the API, the outbox retry path, the pending/rejected filters and the tests.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from auth_gibbon import SCOPE_DOMAINS

#: Action -> domain for actions whose payload cannot change the answer.
ACTION_DOMAINS: dict[str, str] = {
    "CLINIC_ADMINISTER_MEDICATION": "clinic",
    "APPLY_CLINIC_ATTENDANCE_EFFECT": "clinic",
    "PUBLISH_GRADING_RESULT": "grading",
    "REVIEW_GRADE_ANOMALY": "grading",
    "SYNC_VERIFIED_GRADES": "grading",
    "UPDATE_ATTENDANCE_EXCUSED": "attendance",
    "SYNC_ATTENDANCE": "attendance",
    "SYNC_SEN_TO_ESIS_PASS": "roster",
    "CREATE_LEAVE_REQUEST": "cover",
    "ASSIGN_SUBSTITUTE": "cover",
    "SEND_FAMILY_DIGEST": "family",
    "SEND_CAMPAIGN": "family",
    "SEND_TEAMS_MESSAGE": "family",
}

#: Parent notifications are the one action that spans three domains.  The
#: discriminator order matters: clinic, then attendance outreach, then family.
_PARENT_NOTIFICATION_ACTION = "SEND_PARENT_NOTIFICATION"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_mapping(payload: Any) -> Mapping[str, Any]:
    return payload if isinstance(payload, Mapping) else {}


def resolve_domain(action: Any, payload: Any = None, *,
                   stamped: Any = None) -> Optional[str]:
    """Return the approval domain, or ``None`` when it cannot be proven.

    ``stamped`` wins when it names a locked domain.  The payload's own
    ``domain`` is accepted only as a second stamped source.  For
    ``SEND_PARENT_NOTIFICATION`` the order is clinic -> attendance -> family;
    a row with none of those markers is ambiguous and is refused by callers.
    """
    for candidate in (stamped, _as_mapping(payload).get("domain")):
        if _text(candidate) in SCOPE_DOMAINS:
            return _text(candidate)

    action_text = _text(action).upper()
    payload_map = _as_mapping(payload)

    if action_text == _PARENT_NOTIFICATION_ACTION:
        if (payload_map.get("clinic_episode_id")
                or payload_map.get("medication_id")
                or payload_map.get("medication_code")):
            return "clinic"
        outreach_kind = _text(payload_map.get("outreach_kind")).upper()
        if outreach_kind == "ATTENDANCE_ESCALATION":
            return "attendance"
        if payload_map.get("risk_type"):
            return "family"
        if payload_map.get("family_id"):
            return "family"
        # A generic parent message with a recipient/body and no clinical or
        # attendance marker is a family communication.  A row with none of
        # these fields stays ambiguous and is refused.
        if (payload_map.get("to") or payload_map.get("recipient")
                or payload_map.get("parent_full_name")
                or payload_map.get("subject") or payload_map.get("body")):
            return "family"
        return None

    domain = ACTION_DOMAINS.get(action_text)
    return domain if domain in SCOPE_DOMAINS else None


def domain_for_record(record: Mapping[str, Any]) -> Optional[str]:
    """Domain for one ``approval_actions`` row; ``None`` means fail closed."""
    return resolve_domain(
        record.get("action"),
        record.get("payload") or {},
        stamped=record.get("domain"),
    )


#: Portal targets the sinker can drive.  A dispatch may only use the target
#: that belongs to the approval's domain; a different portal is a domain
#: bypass even when the recorded approver is legitimate.
PORTAL_TARGET_DOMAINS: dict[str, str] = {
    "adek_esis": "attendance",
    "adek_pass": "roster",
    "moe_spea_portal": "grading",
}


def portal_target_domain(target: Any) -> Optional[str]:
    return PORTAL_TARGET_DOMAINS.get(_text(target))


__all__ = [
    "ACTION_DOMAINS",
    "PORTAL_TARGET_DOMAINS",
    "domain_for_record",
    "portal_target_domain",
    "resolve_domain",
]
