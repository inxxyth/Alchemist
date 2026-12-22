"""Gmail inbox activity with replayable history checkpoints."""
from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parseaddr
from html import unescape
from html.parser import HTMLParser
from typing import Any, Callable, Mapping

from app.classroom_followup import COMMENT_SENDER
from app.gmail_followup import GmailReplyContext, exact_deadlines, reply_context

_MESSAGES = "/gmail/v1/users/me/messages"


@dataclass(frozen=True)
class GmailBatch:
    mailbox: str
    previous: str | None
    cursor: str
    events: list[dict[str, Any]]
    replies: dict[str, GmailReplyContext]


class _EmailText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("style", "script", "blockquote"):
            self.hidden += 1
        if tag in ("br", "p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script", "blockquote") and self.hidden:
            self.hidden -= 1
        if tag in ("p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _body_text(part: Mapping[str, Any]) -> str:
    mime = str(part.get("mimeType", ""))
    if part.get("filename"):
        return ""
    if mime.startswith("multipart/"):
        parts = part.get("parts") or []
        if mime == "multipart/alternative":
            parts = sorted(parts, key=lambda child: child.get("mimeType") != "text/plain")
            return next((text for child in parts if (text := _body_text(child))), "")
        return "\n\n".join(text for child in parts if (text := _body_text(child)))
    if mime not in ("text/plain", "text/html"):
        return ""
    data = str((part.get("body") or {}).get("data") or "")
    if not data or len(data) > 200_000:
        return ""
    try:
        text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except ValueError:
        return ""
    if mime == "text/html":
        parser = _EmailText()
        parser.feed(text)
        text = "".join(parser.parts)
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith(">") or re.match(r"^On .+wrote:\s*$", line):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def poll_gmail(
    get: Callable[..., Any],
    lookup_cursor: Callable[[str], str | None],
    seen: set[str],
) -> GmailBatch:
    response = get("/gmail/v1/users/me/profile")
    response.raise_for_status()
    profile = response.json()
    current_id = str(profile["historyId"])
    address = str(profile["emailAddress"]).casefold()
    if not address or not current_id.isdigit():
        raise ValueError("Gmail returned invalid mailbox metadata")
    mailbox = "gmail:" + hashlib.sha256(address.encode()).hexdigest()[:24]
    previous = lookup_cursor(mailbox)
    history = None
    if previous:
        history = get(
            "/gmail/v1/users/me/history",
            params={"startHistoryId": previous, "historyTypes": "messageAdded", "labelId": "INBOX", "maxResults": 50},
        )
    if history is None or history.status_code == 404:
        response = get(_MESSAGES, params={"q": "in:inbox newer_than:2d", "maxResults": 50})
        response.raise_for_status()
        ids = [row["id"] for row in response.json().get("messages") or []]
        cursor = current_id
    else:
        history.raise_for_status()
        body = history.json()
        rows = body.get("history") or []
        ids = [item["message"]["id"] for row in rows for item in row.get("messagesAdded") or []]
        # Gmail history records are chronological. A partial page can be
        # resumed from its last complete record on the next scheduled poll.
        cursor = str(rows[-1]["id"] if body.get("nextPageToken") else body["historyId"])
    if not cursor.isdigit() or (previous and int(cursor) < int(previous)):
        raise ValueError("Gmail returned an invalid history checkpoint")

    events: list[dict[str, Any]] = []
    replies: dict[str, GmailReplyContext] = {}
    for message_id in dict.fromkeys(ids):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", message_id):
            raise ValueError("Gmail returned an invalid message identifier")
        event_id = f"gmail:message:{message_id}"
        if event_id in seen:
            continue
        detail = get(f"{_MESSAGES}/{message_id}", params={"format": "full"})
        if detail.status_code == 404:
            continue
        detail.raise_for_status()
        payload = detail.json()
        mime = payload.get("payload") or {}
        headers: dict[str, str] = {}
        for entry in mime.get("headers") or []:
            headers.setdefault(str(entry["name"]).lower(), str(entry["value"]))
        if parseaddr(headers.get("from", ""))[1].casefold() == COMMENT_SENDER:
            # The Classroom workflow verifies and processes these separately.
            continue
        if "INBOX" not in (payload.get("labelIds") or []):
            continue
        occurred_at = datetime.fromtimestamp(int(payload["internalDate"]) / 1000, tz=timezone.utc)
        subject = headers.get("subject") or "School email"
        body = _body_text(mime)[:24_000]
        text = body or unescape(str(payload.get("snippet") or ""))
        deadlines = exact_deadlines(subject, text)
        if body and (context := reply_context(
            headers, mailbox=address, thread_id=str(payload.get("threadId") or ""),
            subject=subject, text=body, deadlines=deadlines,
        )):
            replies[event_id] = context
        events.append({
            "event_id": event_id,
            "source": "gmail",
            "event_type": "email",
            "title": subject,
            "text": text[:2500],
            "deadlines": deadlines,
            "occurred_at": occurred_at.isoformat(),
        })
    return GmailBatch(mailbox, previous, cursor, events, replies)
