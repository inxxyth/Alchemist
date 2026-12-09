"""Turn a safe proactive event into a sentence a principal can read.

The Pulse feed deliberately carries no raw payload.  This module is the one
translation layer between the durable event vocabulary (``clinic.episode.opened``)
and the language a school leader actually uses ("A student is in the clinic").

It is deliberately dependency-free: ``goals.list_pulse`` and
``caught.open_thread`` both call it, so the card in the rail and the first
message in the caught conversation describe the same event the same way.

Rules this module keeps:

* every sentence is grounded in the event type, and in only those payload
  fields that were already PII-scrubbed at emission time;
* no table name, event code, JSON key or tool name reaches the user;
* a missing or unexpected field falls back to a quieter sentence, never to an
  invented count, name or outcome.
"""

from __future__ import annotations

from typing import Any

DOMAINS = frozenset({
    "clinic", "grading", "attendance", "family", "approvals",
    "connector", "policy", "general",
})

TONES = frozenset({"attention", "calm", "info"})


def _text(value: Any, limit: int = 160) -> str:
    return str(value or "").strip()[:limit]


def _code(value: Any) -> str:
    return str(value or "").strip().lower()


def domain_for(source: Any, event_type: Any) -> str:
    source = _code(source)
    event_type = _code(event_type)
    if source == "clinic" or event_type.startswith("clinic."):
        return "clinic"
    if source == "grading" or event_type.startswith("grading."):
        return "grading"
    if source in {"sis", "attendance"} or event_type.startswith("attendance."):
        return "attendance"
    if source == "family" or event_type.startswith("family."):
        return "family"
    if source == "approvals" or event_type.startswith("approval."):
        return "approvals"
    if source == "connector" or event_type.startswith("connector."):
        return "connector"
    if source == "policy" or event_type.startswith("policy."):
        return "policy"
    return "general"


def _action_label(action: Any) -> str:
    labels = {
        "SEND_PARENT_NOTIFICATION": "a message to a family",
        "SEND_FAMILY_DIGEST": "a family digest",
        "UPDATE_ATTENDANCE_EXCUSED": "an attendance excuse",
        "PUBLISH_GRADING_RESULT": "a grading result",
        "CLINIC_RECORD_ACTION": "a clinic record",
        "PORTAL_SINKER_ACTION": "a portal update",
    }
    code = _text(action, 64).upper()
    return labels.get(code, "an action")


def describe(source: str, event_type: str, payload: Any = None) -> dict[str, str]:
    """Return ``headline``, ``detail``, ``domain`` and ``tone``.

    The headline is a short human phrase.  The detail says what is waiting, in
    the same register.  ``tone`` only drives colour in the UI; it never changes
    what the sentence claims.
    """
    event = _code(event_type)
    data = payload if isinstance(payload, dict) else {}
    domain = domain_for(source, event_type)

    if event == "clinic.episode.opened":
        triage = _code(data.get("triage_level"))
        urgent = triage in {"urgent", "emergency"}
        if triage == "emergency":
            detail = "The clinic marked it as an emergency and it is waiting for review."
        elif triage == "urgent":
            detail = "The clinic marked it as urgent and it is waiting for review."
        elif triage == "routine":
            detail = "The clinic did not mark it as urgent and the visit is still open."
        else:
            detail = "A visit was opened and is waiting to be reviewed."
        return {
            "headline": "A student is in the clinic",
            "detail": detail,
            "domain": domain,
            "tone": "attention" if urgent else "calm",
        }

    if event == "clinic.episode.closed":
        return {
            "headline": "A clinic visit was closed",
            "detail": "The visit is complete. I can show you what was recorded.",
            "domain": domain,
            "tone": "info",
        }

    if event == "grading.submission.received":
        return {
            "headline": "New work arrived for grading",
            "detail": "A submission is waiting in the grading queue.",
            "domain": domain,
            "tone": "calm",
        }

    if event == "attendance.sync.completed":
        upserted = data.get("upserted")
        if isinstance(upserted, int) and upserted == 0:
            detail = "Attendance was checked and there were no new changes."
        else:
            detail = "The latest attendance is in. I can look for worrying patterns."
        return {
            "headline": "Attendance is up to date",
            "detail": detail,
            "domain": domain,
            "tone": "calm",
        }

    if event == "attendance.risk.detected":
        return {
            "headline": "An absence pattern needs a look",
            "detail": "A student is moving up the absence ladder.",
            "domain": domain,
            "tone": "attention",
        }

    if event == "family.notification.received":
        priority = _text(data.get("priority"), 32).upper()
        if priority == "URGENT_COMPLIANCE":
            detail = "It is marked urgent and is waiting in the family inbox."
            tone = "attention"
        elif priority in {"ATTENDANCE_ALERT", "GRADE_ANOMALY"}:
            detail = "It is linked to an alert and is waiting in the family inbox."
            tone = "attention"
        else:
            detail = "It is in the family inbox, ready to read."
            tone = "calm"
        return {
            "headline": "A message from a family arrived",
            "detail": detail,
            "domain": domain,
            "tone": tone,
        }

    if event == "approval.decided":
        decision = _text(data.get("decision"), 16).upper()
        action = _action_label(data.get("action"))
        if decision == "REJECTED":
            return {
                "headline": "You turned down an approval",
                "detail": f"It was {action}. Nothing was sent.",
                "domain": domain,
                "tone": "info",
            }
        if decision == "APPROVED":
            return {
                "headline": "You approved an action",
                "detail": f"It was {action} and the action is settled.",
                "domain": domain,
                "tone": "info",
            }
        return {
            "headline": "An approval was decided",
            "detail": "The action is settled. I can show you what changed.",
            "domain": domain,
            "tone": "info",
        }

    if event == "connector.sync.completed":
        return {
            "headline": "A school system finished updating",
            "detail": "The latest records are in. I can check whether anything looks off.",
            "domain": domain,
            "tone": "calm",
        }

    if event == "policy.pack.updated":
        return {
            "headline": "The school policies were updated",
            "detail": "A new circular was added. I can check which open work it affects.",
            "domain": domain,
            "tone": "calm",
        }

    return {
        "headline": "Something changed at school",
        "detail": "I saved it here so it does not get lost.",
        "domain": domain,
        "tone": "info",
    }


__all__ = ["DOMAINS", "TONES", "describe", "domain_for"]
