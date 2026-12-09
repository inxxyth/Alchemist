"""Turn a machine refusal code into an answer a person can act on.

A refusal is not an error screen.  The product promise is "show the working or
refuse", and a refusal still has to show the working:

1. what Alan could not do;
2. what is missing or gated;
3. what the person can try instead, or how to unblock it.

The closed code (``NO_EVIDENCE``, ``NO_CONSENT``, ...) stays in
``agent_runs.refusal_code``, the audit row and the pill's ``data-refusal-code``.
It is a diagnostic key, never the headline a principal reads.

This module is pure and deterministic: no database, no model, no IO.  The chat
answer, the evidence pill and the proactive payload all use it, so a refusal
reads the same wherever it surfaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

NO_EVIDENCE = "NO_EVIDENCE"


@dataclass(frozen=True)
class RefusalExplanation:
    """The three parts of a human refusal, plus the machine code."""

    code: str
    title: str
    reason: str
    try_next: tuple[str, ...]


#: Intent -> what Alan checked, before it failed, and the best next moves.
_EVIDENCE_BY_INTENT: dict[str, tuple[str, tuple[str, ...]]] = {
    "clinic": (
        "I checked the clinic records for this school.",
        (
            "Name the student or the date of the visit",
            "Ask for all clinic visits this week",
            "Open the Clinic desk to confirm the visit is recorded",
        ),
    ),
    "clinic_visits": (
        "I checked the clinic visits for this school.",
        (
            "Name the date range, such as this week or last month",
            "Ask for the clinic visits for one grade",
            "Open the Clinic desk to confirm the visits are recorded",
        ),
    ),
    "clinic_medication": (
        "I checked the clinic consent and allergy records.",
        (
            "Open the clinic record to check consent and allergies",
            "Ask me to show the clinic medication policy",
        ),
    ),
    "grading": (
        "I checked the grading queue for this school.",
        (
            "Name the assessment or submission",
            "Ask for the grading queue",
            "Open the Grading desk to check for missing scans",
        ),
    ),
    "attendance": (
        "I checked the attendance records for this school.",
        (
            "Name the grade or date range",
            "Ask for the attendance exceptions",
            "Check that attendance synced for today",
        ),
    ),
    "roster": (
        "I checked the active roster for this school.",
        (
            "Check the grade or curriculum filter",
            "Ask how many active students there are",
        ),
    ),
    "policy": (
        "I checked the loaded policy pack.",
        (
            "Name the policy area, such as attendance or medication",
            "Ask for the exact clause",
        ),
    ),
    "family": (
        "I checked the family inbox for this school.",
        (
            "Name the family or the date",
            "Ask for the latest family messages",
        ),
    ),
    "approvals": (
        "I checked the approval queue for this school.",
        (
            "Ask what is waiting for approval",
            "Open Approvals to review the queue",
        ),
    ),
}

_DEFAULT_EVIDENCE = (
    "I checked the school records I can read.",
    (
        "Add the grade, date range or student",
        "Ask about attendance, clinic, grading or policy",
    ),
)


def _detail_hint(detail: str) -> Optional[tuple[str, tuple[str, ...]]]:
    """A few tool failures deserve a more specific sentence than the default.

    The detail is used only for keyword matching.  It is never echoed: a tool
    error can carry an identifier, and the human card must stay PII-free.
    """
    text = str(detail or "").lower()
    if "graph unavailable" in text or "neo4j" in text:
        return (
            "I couldn't read the policy graph just now, so I stopped rather "
            "than guess.",
            ("Try again in a moment", "Ask for the policy clause directly"),
        )
    if "not found in tenant" in text:
        return (
            "I couldn't find that student in this school's roster.",
            ("Check the student's name or ID", "Ask for the active roster"),
        )
    if "no parent email" in text:
        return (
            "That student has no parent email on file, so I cannot prepare a "
            "family message.",
            ("Check the family contact record", "Ask me to show the missing contact"),
        )
    if "no active students matched" in text:
        return (
            "No active students matched that question.",
            ("Check the grade or curriculum filter",
             "Ask how many active students there are"),
        )
    if "no reviewed html snapshot" in text or "portal resolution failed" in text:
        return (
            "I couldn't reach a reviewed copy of that portal page, so I "
            "stopped before preparing a submission.",
            ("Check the connector status", "Try the portal read again later"),
        )
    if "rubric" in text and "not found" in text:
        return (
            "I couldn't find that marking guide in this school's records.",
            ("Check the rubric code or assessment", "Open the Grading desk"),
        )
    return None


_FIXED: dict[str, RefusalExplanation] = {
    "SEND_REQUIRES_APPROVAL": RefusalExplanation(
        "SEND_REQUIRES_APPROVAL",
        "I can't send that from chat",
        "Messages to families need a named human approval. I can draft the "
        "message and put it in Approvals for you; nothing is sent from here.",
        ("Ask me to draft the message",
         "Open Approvals to review what is waiting"),
    ),
    "CROSS_SCHOOL_DENIED": RefusalExplanation(
        "CROSS_SCHOOL_DENIED",
        "That record is outside this school",
        "I can only read the school in this session. Cross-school access is "
        "blocked, and nothing was changed.",
        ("Ask about a student in this school",
         "Sign in to the other school separately"),
    ),
    "NO_CONSENT": RefusalExplanation(
        "NO_CONSENT",
        "I can't clear that medication",
        "There is no signed consent on file. A licensed human must check "
        "consent and the allergy record before any medication is given.",
        ("Open the clinic record to check consent and allergies",
         "Ask me to show the clinic medication policy"),
    ),
    "CONSENT_EXPIRED": RefusalExplanation(
        "CONSENT_EXPIRED",
        "I can't clear that medication",
        "The medication consent has expired. A licensed human must collect a "
        "new signed consent before any medication is given.",
        ("Open the clinic record to check the consent date",
         "Ask the family for a new signed consent"),
    ),
    "ALLERGY_CONFLICT": RefusalExplanation(
        "ALLERGY_CONFLICT",
        "I can't clear that medication",
        "The allergy record conflicts with this medication. A licensed human "
        "must review it; this clinical gate cannot be overridden.",
        ("Open the clinic record to review the allergy",
         "Ask me to show the clinic medication policy"),
    ),
    "MEDICATION_UNKNOWN": RefusalExplanation(
        "MEDICATION_UNKNOWN",
        "I can't clear that medication",
        "The medication is not in the reviewed list, so I cannot check its "
        "safety. A licensed human must confirm it first.",
        ("Check the medication name with the clinic team",
         "Ask me to show the reviewed medication list"),
    ),
    "EPISODE_INCOMPLETE": RefusalExplanation(
        "EPISODE_INCOMPLETE",
        "I can't close that clinic visit yet",
        "The visit is missing information needed for a safe decision, so I "
        "stopped rather than fill the gap with a guess.",
        ("Open the clinic record to complete the visit",
         "Ask me which fields are still missing"),
    ),
    "GRADING_NOT_READY": RefusalExplanation(
        "GRADING_NOT_READY",
        "That grade isn't ready to publish",
        "The marking is not complete, so there is no result I can publish.",
        ("Open the Grading desk to finish the marking",
         "Ask for the moderation queue"),
    ),
    "GRADING_NEEDS_REVIEW": RefusalExplanation(
        "GRADING_NEEDS_REVIEW",
        "That grade needs a teacher's review",
        "A rubric answer or a low-confidence mark always needs a teacher's "
        "moderation before it can be published.",
        ("Open the Grading desk to review the submission",
         "Ask for the moderation queue"),
    ),
    "MODEL_UNAVAILABLE": RefusalExplanation(
        "MODEL_UNAVAILABLE",
        "My reasoning model is offline",
        "The configured model provider did not answer, so I stopped. School "
        "data is unchanged and nothing was sent.",
        ("Try again in a moment",
         "Use the offline questions about roster, attendance or policy"),
    ),
    "MODEL_PROTOCOL": RefusalExplanation(
        "MODEL_PROTOCOL",
        "I couldn't finish checking the model's answer",
        "The model returned something I couldn't verify, so I stopped rather "
        "than turn it into a school fact.",
        ("Try again", "Narrow the question to one source"),
    ),
    "TOOL_UNKNOWN": RefusalExplanation(
        "TOOL_UNKNOWN",
        "I can't use the tool that question needs",
        "That read is not available in this session, and no school record was "
        "changed.",
        ("Ask about a source this session can read",
         "Check the connector status"),
    ),
    "TOOL_NOT_PERMITTED": RefusalExplanation(
        "TOOL_NOT_PERMITTED",
        "I don't have permission for that read",
        "This session's role cannot open that school source. A wider role or "
        "an administrator can grant it.",
        ("Ask an administrator to check your role",
         "Ask about a source this session can read"),
    ),
    "ARGS_INVALID": RefusalExplanation(
        "ARGS_INVALID",
        "I need one more detail",
        "The school read needs a specific student, grade or date, and I didn't "
        "have one.",
        ("Add the student, grade or date",
         "Ask for the available options"),
    ),
    "LOOP_DETECTED": RefusalExplanation(
        "LOOP_DETECTED",
        "I stopped because the same check kept repeating",
        "The reads were not moving the question forward, so I stopped instead "
        "of burning more of the run.",
        ("Narrow the question to one source",
         "Try again with a specific grade or date"),
    ),
    "TOOL_FAILURE_BUDGET": RefusalExplanation(
        "TOOL_FAILURE_BUDGET",
        "I stopped because a school source kept failing",
        "A read did not recover after its retries, so I stopped rather than "
        "answer from an incomplete picture.",
        ("Check the connector or source status",
         "Try again in a moment"),
    ),
    "EVIDENCE_CONTRADICTED": RefusalExplanation(
        "EVIDENCE_CONTRADICTED",
        "I stopped because the school records didn't agree",
        "Two sources gave different answers and I could not tell which one was "
        "right. I stopped rather than choose one.",
        ("Open the source desks to reconcile the records",
         "Ask for one source at a time"),
    ),
}


def explain_refusal(code: str, detail: str = "", *,
                    intent: str = "") -> RefusalExplanation:
    """The three-part human explanation for one closed refusal code."""
    key = str(code or NO_EVIDENCE).strip().upper()
    if key in _FIXED:
        return _FIXED[key]

    if key.startswith("BUDGET_"):
        return RefusalExplanation(
            key,
            "I ran out of room before I could answer",
            "This question needed more steps than the run allows. I stopped "
            "without guessing.",
            ("Narrow the question to one grade or one date range",
             "Ask for one source at a time"),
        )

    if key != NO_EVIDENCE:
        return RefusalExplanation(
            key,
            "I couldn't finish that check",
            "A step in the school read did not complete, so I stopped rather "
            "than answer from an incomplete picture.",
            ("Try again in a moment",
             "Narrow the question to one source"),
        )

    hint = _detail_hint(detail)
    if hint is not None:
        reason, try_next = hint
    else:
        checked, try_next = _EVIDENCE_BY_INTENT.get(
            str(intent or "").strip().lower(), _DEFAULT_EVIDENCE)
        reason = (
            f"{checked} I didn't find a record I could point to, so I stopped "
            "rather than guess."
        )
    return RefusalExplanation(
        NO_EVIDENCE,
        "I couldn't confirm that from the school data",
        reason,
        tuple(try_next),
    )


__all__ = ["NO_EVIDENCE", "RefusalExplanation", "explain_refusal"]
