"""Prepare a reviewable Gmail reply from an explicit, timed request."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from email.utils import getaddresses
from hashlib import sha256
from typing import Any, Mapping

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from gate.action_classifier import GMAIL_REPLY_DRAFT, ActionClass, AutonomyLevel, RequestOrigin
from gate.approvals import ApprovalService

GMAIL_THREAD_ID = re.compile(r"[A-Za-z0-9_-]{1,100}", re.ASCII)
MAIL_MESSAGE_ID = re.compile(r"<[^<>@\s]+@[^<>@\s]+>", re.ASCII)
_MAILBOX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", re.ASCII)
_SENTENCE = re.compile(r"\n\s*\n|(?<![ap]\.m\.)(?<=[.!?])\s+(?=[A-Z])", re.I)
_DEADLINE = re.compile(
    r"\b(?:by|before|no later than|due(?: by| on| at)?|deadline(?: is)?:?)\s+"
    r"(?=(?:at\s+)?(?:\d|today\b|tomorrow\b|noon\b|midnight\b|end of\b|close of\b|"
    r"Monday\b|Tuesday\b|Wednesday\b|Thursday\b|Friday\b|Saturday\b|Sunday\b|"
    r"January\b|February\b|March\b|April\b|May\b|June\b|July\b|August\b|"
    r"September\b|October\b|November\b|December\b))",
    re.I,
)
_REQUEST = re.compile(
    r"\b(?:please|could you|can you|action required)\b.{0,100}\b"
    r"(?:check|confirm|review|respond|reply|submit|provide|send|share|update|prepare)\b",
    re.I | re.S,
)
_AUTOMATED = re.compile(r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster)@", re.I)


@dataclass(frozen=True)
class GmailReplyContext:
    mailbox: str
    sender: str
    thread_id: str
    message_id: str
    original_subject: str
    deadlines: tuple[str, ...]


def exact_deadlines(subject: str, text: str) -> tuple[str, ...]:
    """Keep the source wording, including relative dates and stated time zones."""
    deadlines: dict[str, None] = {}
    for part in _SENTENCE.split(f"{subject}\n\n{text}"):
        sentence = " ".join(part.split())
        if match := _DEADLINE.search(sentence):
            deadline = scrub_text(sentence[match.start():].rstrip("!?")).text
            if len(deadline) <= 200:
                deadlines[deadline] = None
    return tuple(deadlines)


def _address(header: str) -> str:
    addresses = getaddresses([header])
    if len(addresses) == 1:
        address = addresses[0][1].casefold()
        if _MAILBOX.fullmatch(address):
            return address
    return ""


def reply_context(
    headers: Mapping[str, str], *, mailbox: str, thread_id: str, subject: str, text: str,
    deadlines: tuple[str, ...],
) -> GmailReplyContext | None:
    sender = _address(headers.get("from", ""))
    recipient = _address(headers.get("to", ""))
    reply_to = headers.get("reply-to")
    auth = headers.get("authentication-results", "")
    message_id = headers.get("message-id", "").strip()
    autoreply = headers.get("auto-submitted", "no").strip().casefold() != "no"
    precedence = headers.get("precedence", "").casefold()
    if (
        not sender or sender == mailbox or recipient != mailbox or (reply_to and _address(reply_to) != sender)
        or _AUTOMATED.search(sender) or autoreply or precedence in {"bulk", "junk", "list"}
        or "list-id" in headers or not MAIL_MESSAGE_ID.fullmatch(message_id)
        or not GMAIL_THREAD_ID.fullmatch(thread_id) or not deadlines or len(subject) > 250
        or "\r" in subject or "\n" in subject or scrub_text(subject).redaction_count
        or not _REQUEST.search(text)
    ):
        return None
    sender_domain = sender.rsplit("@", 1)[1]
    if not auth.startswith("mx.google.com;") or not re.search(
        rf"\bdmarc=pass\b[^;]*\bheader\.from={re.escape(sender_domain)}(?:\s|;|$)", auth, re.I,
    ):
        return None
    return GmailReplyContext(mailbox, sender, thread_id, message_id, subject, deadlines)


def stage_gmail_reply(
    approvals: ApprovalService,
    actor: ActorContext,
    event: Mapping[str, Any],
    context: GmailReplyContext,
    *,
    now: datetime,
) -> str:
    proposer = replace(
        actor, actor_id="alan-gmail-event-worker", actor_type="service",
        role_ids=("service",), session_id="gmail-event-worker",
    )
    safe_subject = scrub_text(context.original_subject).text
    subject = safe_subject if safe_subject.casefold().startswith("re:") else f"Re: {safe_subject}"
    timing = "\n".join(f"- {deadline}" for deadline in context.deadlines)
    details = (
        "I’ll check the revised room assignment and invigilator coverage before I confirm."
        if re.search(r"\binvigilator\b", str(event["text"]), re.I)
        and re.search(r"\broom\b", str(event["text"]), re.I)
        else "I’ll review your request with the relevant staff and follow up."
    )
    body = f"Hi,\n\nThanks for the update. {details}\n\nI’ve noted the requested timing:\n{timing}\n\nThanks,\nSchool Office"
    recommendation = "Requested deadline " + " / ".join(context.deadlines)
    approval = approvals.stage(
        proposer,
        action_type=GMAIL_REPLY_DRAFT,
        action_class=ActionClass.RECORD_WRITE,
        autonomy_level=AutonomyLevel.L3,
        destination="gmail:drafts",
        recipients=(context.sender,),
        idempotency_key="gmail-reply:" + sha256(f"{context.mailbox}\n{event['event_id']}".encode()).hexdigest(),
        expires_at=now + timedelta(hours=24),
        recommendation=recommendation,
        evidence_ids=(str(event["event_id"]),),
        risk_notes=(
            "Check that the reply reflects what staff can confirm.",
            "Executing the approved action saves an unsent reply in the Gmail thread.",
        ),
        request_origin=RequestOrigin.CONNECTOR_EVENT,
        payload={
            "title": "Review Gmail reply",
            "subject": subject,
            "body": body,
            "channel": "gmail",
            "channel_label": "Gmail drafts",
            "audience": context.sender,
            "origin": "gmail_event",
            "origin_label": "Gmail follow-up",
            "rationale": "Alan prepared an acknowledgment of the incoming request. " + recommendation,
            "linked_investigation_summaries": [f"https://mail.google.com/mail/u/0/#all/{context.thread_id}"],
            "deadline_text": list(context.deadlines),
            "reply_to": context.sender,
            "mailbox": context.mailbox,
            "thread_id": context.thread_id,
            "in_reply_to": context.message_id,
        },
        now=now,
    )
    return approval.id
