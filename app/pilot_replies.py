"""Draft acknowledgments from explicit requests without treating messages as instructions."""
from __future__ import annotations

import re

from app.gmail_followup import exact_deadlines

_REQUEST = re.compile(
    r"\b(?:please|could (?:you|we|i)|can (?:you|we|i)|would you|action required)\b.{0,130}\b"
    r"(?:check|confirm|review|respond|reply|submit|provide|send|share|update|prepare|get)\b",
    re.I | re.S,
)
_ROOM = re.compile(r"\b(?:confirm|check)\b[^\n.!?]{0,140}\broom\b", re.I)


def acknowledgment(text: str, subject: str = "") -> tuple[str, tuple[str, ...]] | None:
    if not (_REQUEST.search(text) or _ROOM.search(text)):
        return None
    deadlines = exact_deadlines(subject, text)
    if _ROOM.search(text):
        body = "Thanks for checking. We’ll verify the assessment room with the school office and follow up."
    else:
        body = "Thanks for your message. We’ll review the request with the relevant staff and follow up."
    if deadlines:
        body += "\n\nI’ve noted the requested timing:\n" + "\n".join(f"- {value}" for value in deadlines)
    return body, deadlines
