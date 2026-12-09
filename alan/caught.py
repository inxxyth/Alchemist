"""The proactive conversation behind "Things I've caught on to".

A Pulse card is a notification, not a task.  When a principal opens one, Alan
should answer in the first person, in plain language, and then stay in the
conversation so the principal can ask the next question.

This module owns that first message.  It is deterministic on purpose:

* no model call, so opening a card costs nothing and never hallucinates;
* the wording comes from the same :mod:`alan.plain_language` description the
  card used, plus a few already-scrubbed payload fields;
* the conversation is a normal chat thread, so every later turn goes through
  the ordinary read/propose agent path and the approval gate.

One event opens one conversation per person.  The unique index on
``chat_threads.source_event_id`` is the concurrency guard.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import psycopg2

from . import chat_service
from . import events as event_service
from . import goals as goal_service
from . import plain_language

GST = ZoneInfo("Asia/Dubai")
TITLE = "Things I've caught on to"


class CaughtNotFound(Exception):
    """The event is missing, or it belongs to another tenant."""


def _when_phrase(value: Any) -> str:
    if not value:
        return "just now"
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return "just now"
    elif isinstance(value, datetime):
        parsed = value
    else:
        return "just now"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    local = parsed.astimezone(GST)
    now = datetime.now(GST)
    delta = now - local
    if delta.total_seconds() < 180:
        return "just now"
    clock = local.strftime("%I:%M %p").lstrip("0").lower()
    if local.date() == now.date():
        return f"at {clock}"
    if (now.date() - local.date()).days == 1:
        return f"yesterday at {clock}"
    return f"on {local.strftime('%d %b').lstrip('0')} at {clock}"


def _next_steps(domain: str) -> str:
    steps = {
        "clinic": (
            "I can summarise what the clinic recorded, check it against our "
            "clinic policy, or draft a note for the family for your approval."
        ),
        "grading": (
            "I can summarise the queue, check the marking guide, or prepare a "
            "moderation note for you."
        ),
        "attendance": (
            "I can look for students whose absences are adding up, check the "
            "policy ladder, or prepare the next notices for your approval."
        ),
        "family": (
            "I can summarise the message, check the family's history, or draft "
            "a reply for your approval."
        ),
        "approvals": (
            "I can show you exactly what changed and whether anything else is "
            "waiting for you."
        ),
        "connector": (
            "I can check whether anything looks off in the records that just "
            "came in."
        ),
        "policy": (
            "I can check which open work the change affects and whether any "
            "draft needs another look."
        ),
    }
    return steps.get(
        domain,
        "I can look into what changed and tell you whether it matters.",
    )


def _closing(domain: str) -> str:
    if domain == "approvals":
        return (
            "This one is already settled, so there is nothing to approve. "
            "I can show you the record if you want to check it."
        )
    if domain in {"clinic", "grading", "family"}:
        return "I haven't sent anything or changed a school record."
    if domain == "attendance":
        return "I haven't sent anything to a family or changed a school record."
    return "I haven't changed anything."


def opening_message(event: dict[str, Any],
                    reaction: Optional[dict[str, Any]] = None) -> str:
    """The first Alan message in a caught conversation.

    It repeats the card's description, names the consequence in plain English,
    and offers two or three grounded next moves.  It never names an event code,
    a table or a tool.
    """
    described = plain_language.describe(
        event.get("source") or "", event.get("event_type") or "",
        event.get("payload") or {})
    domain = described["domain"]
    when = _when_phrase(event.get("occurred_at"))
    first = (
        f"I caught this {when}: {described['headline']}. "
        f"{described['detail']}"
    ).replace("  ", " ").strip()

    paragraphs = [first]
    summary = ""
    if isinstance(reaction, dict):
        summary = str(reaction.get("summary") or "").strip()
    if summary:
        paragraphs.append(f"I looked into it as well. {summary}")
    paragraphs.append(_closing(domain))
    paragraphs.append(f"{_next_steps(domain)} Where would you like to start?")
    return "\n\n".join(paragraphs)


def open_thread(school_id: str, actor: str,
                event_id: int) -> dict[str, Any]:
    """Create or reopen the one conversation for a Pulse item."""
    event = goal_service.get_pulse_event(school_id, int(event_id))
    if event is None:
        raise CaughtNotFound(str(event_id))
    raw = event_service.get_event(school_id, int(event_id))
    if raw is None:
        raise CaughtNotFound(str(event_id))

    created = False
    thread = chat_service.get_thread_by_source_event(
        school_id, actor, int(event_id))
    if thread is None:
        try:
            thread = chat_service.create_thread(
                school_id, actor, TITLE, source_event_id=int(event_id))
            created = True
        except psycopg2.errors.UniqueViolation:
            thread = chat_service.get_thread_by_source_event(
                school_id, actor, int(event_id))
            if thread is None:
                raise

    thread_id = str(thread["thread_id"])
    messages = chat_service.list_messages(thread_id, school_id)
    if not messages:
        # A previous attempt may have created the thread and failed before the
        # message committed.  Reopening repairs it instead of leaving a blank
        # conversation behind.
        chat_service.append_message(
            thread_id, school_id, "assistant",
            opening_message(raw, event.get("reaction")))
        chat_service.touch_thread(thread_id, school_id)
        messages = chat_service.list_messages(thread_id, school_id)

    return {
        "event": event,
        "thread": thread,
        "messages": messages,
        "created": created,
    }


__all__ = ["CaughtNotFound", "TITLE", "open_thread", "opening_message"]
