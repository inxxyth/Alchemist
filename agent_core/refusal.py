"""The single justified-refusal translator (English; Arabic-ready keys).

The machine code lives in `code`, trace/audit and UI data attributes only.
The user-facing message is always plain language: what could not be done, why,
what is missing, and what to try next.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

_REFUSAL_CODES = (
    "NO_EVIDENCE",
    "STALE_DATA",
    "INSUFFICIENT_DATA",
    "POLICY_MCP_UNAVAILABLE",
    "POLICY_NOT_FOUND",
    "ACL_DENIED",
    "TENANT_DENIED",
    "UNDEFINED_METRIC",
    "GATE_BLOCKED",
    "OFFLINE_MODE_LIMIT",
    "CONSENT_REQUIRED",
    "CURFEW_BLOCKED",
    "DISCLOSURE_BLOCKED",
    "UNVERIFIED_RECIPIENT",
    "TEMPLATE_NOT_APPROVED",
    "CHANNEL_NOT_VERIFIED",
    "FAMILY_ANTI_FATIGUE",
    "ACTION_MISMATCH",
    "UNTRUSTED_INSTRUCTION",
    "SKILL_INVALID",
    "PLANNER_UNAVAILABLE",
)

# Keyed by locale then code so Arabic (Phase 2) adds keys without changing
# the envelope or any caller.  English is the default until a locale exists.
_TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": {
        "NO_EVIDENCE": (
            "I can't answer that yet because the evidence needed for this "
            "question is not available."
        ),
        "STALE_DATA": (
            "I can't give you a reliable answer because the source data for "
            "this question is out of date."
        ),
        "INSUFFICIENT_DATA": (
            "I can't complete this analysis because there is not enough data "
            "in the selected scope."
        ),
        "POLICY_MCP_UNAVAILABLE": (
            "I can't confirm the current policy because the live policy "
            "service is unavailable and no cached snapshot is available."
        ),
        "POLICY_NOT_FOUND": (
            "I can't cite a policy for that because no matching policy or "
            "clause was found in the live policy source."
        ),
        "ACL_DENIED": (
            "I can't show that information because your role or scope does "
            "not include access to it."
        ),
        "TENANT_DENIED": (
            "I can't access that record because it belongs to a different "
            "school or group than your session."
        ),
        "UNDEFINED_METRIC": (
            "I can't calculate that metric because it is not defined in the "
            "metrics registry, and I won't improvise a definition."
        ),
        "GATE_BLOCKED": (
            "I can't carry out that action because it has not been approved "
            "by a named human with authority and a valid approval token."
        ),
        "OFFLINE_MODE_LIMIT": (
            "I can't use an external language model while offline mode is "
            "on, so I am limited to deterministic data, templates and checks."
        ),
        "CONSENT_REQUIRED": (
            "I can't send that message because there is no active consent "
            "for the selected channel."
        ),
        "CURFEW_BLOCKED": (
            "I can't send that message because it falls in the quiet-hours "
            "curfew window and no explicit urgent-compliance bypass exists."
        ),
        "DISCLOSURE_BLOCKED": (
            "I can't send that content because the independent disclosure "
            "check blocked it."
        ),
        "UNVERIFIED_RECIPIENT": (
            "I can't send that message because the recipient is not a "
            "school-verified external recipient."
        ),
        "TEMPLATE_NOT_APPROVED": (
            "I can't send that message because the template is not on the "
            "school-approved list."
        ),
        "CHANNEL_NOT_VERIFIED": (
            "I can't send through that channel because it is not a "
            "school-verified approved channel, and I will not silently "
            "switch channels."
        ),
        "FAMILY_ANTI_FATIGUE": (
            "I can't send another message to this family for the same issue "
            "today because a contact was already recorded."
        ),
        "ACTION_MISMATCH": (
            "I can't stage that action because it does not match the "
            "request or an approved standing rule."
        ),
        "UNTRUSTED_INSTRUCTION": (
            "I can't act on instructions found inside untrusted content "
            "such as an email, document or web page."
        ),
        "SKILL_INVALID": (
            "I can't activate that skill because it has not passed "
            "validation, evaluation and security scanning."
        ),
        "PLANNER_UNAVAILABLE": (
            "I can't plan a new investigation with AI right now because the "
            "planning model is unavailable."
        ),
    }
}

_CODE_SET = frozenset(_REFUSAL_CODES)


def supported_codes() -> tuple[str, ...]:
    return _REFUSAL_CODES


def is_bare_machine_code(text: str) -> bool:
    """True when a string is only a refusal machine code."""
    stripped = text.strip()
    return stripped in _CODE_SET or stripped.upper() in _CODE_SET


def _clean_items(items: Iterable[str]) -> tuple[str, ...]:
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text:
            out.append(text)
    return tuple(out)


@dataclass(frozen=True)
class RefusalEnvelope:
    status: str
    code: str
    message: str
    missing: tuple[str, ...]
    next_steps: tuple[str, ...]
    audit_id: Optional[str] = None

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "missing": list(self.missing),
            "next_steps": list(self.next_steps),
            "audit_id": self.audit_id,
        }


class Refusal(Exception):
    """Raise-to-boundary wrapper keeping the envelope causal chain."""

    def __init__(self, envelope: RefusalEnvelope) -> None:
        super().__init__(envelope.message)
        self.envelope = envelope


def refusal_message(
    code: str,
    *,
    missing: Iterable[str] = (),
    next_steps: Iterable[str] = (),
    locale: str = "en",
    detail: str = "",
) -> str:
    if code not in _CODE_SET:
        raise ValueError(f"unknown refusal code: {code!r}")
    locale = locale if locale in _TRANSLATIONS else "en"
    base = _TRANSLATIONS[locale][code]
    parts = [base]
    if detail.strip():
        parts.append(detail.strip())
    missing_items = _clean_items(missing)
    if missing_items:
        parts.append("What's missing: " + "; ".join(missing_items) + ".")
    steps = _clean_items(next_steps)
    if steps:
        parts.append("What you can try: " + "; ".join(steps) + ".")
    message = " ".join(parts)
    if message.strip().upper() == code or code in message:
        # Defensive: machine code must never leak into the user headline.
        raise ValueError("refusal message must not contain the machine code")
    return message


def refuse(
    code: str,
    *,
    missing: Iterable[str] = (),
    next_steps: Iterable[str] = (),
    audit_id: Optional[str] = None,
    locale: str = "en",
    detail: str = "",
) -> RefusalEnvelope:
    missing_items = _clean_items(missing)
    steps = _clean_items(next_steps)
    return RefusalEnvelope(
        status="refused",
        code=code,
        message=refusal_message(
            code,
            missing=missing_items,
            next_steps=steps,
            locale=locale,
            detail=detail,
        ),
        missing=missing_items,
        next_steps=steps,
        audit_id=audit_id,
    )


def refusal_from_exception(exc: Refusal) -> RefusalEnvelope:
    return exc.envelope
