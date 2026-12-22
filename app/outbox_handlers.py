"""Production outbox handlers for Work-mode drafts (Gmail / Google Classroom).

Handlers are registered under the Work action_type names and only run through
the approved outbox dispatcher (lease enforced by GuardedHandler). Missing
credentials/recipients/scopes fail closed; nothing is sent/previewed as sent.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Callable, Mapping, Optional

import httpx

from app.gmail_followup import GMAIL_THREAD_ID, MAIL_MESSAGE_ID
from domain_engines.comms.channel_adapters import (
    ApprovedTemplateRegistry,
    ChannelSendError,
    EmailApiTransport,
    GMAIL_TOKEN_ENV,
)
from gate.outbox import GuardedHandler

CLASSROOM_WRITE_SCOPE_HINT = (
    "Google Classroom write OAuth scopes/consent are required "
    "(classroom.coursework.students / classroom.announcements / classroom.courses)"
)

EMAIL_ACTION_TYPES = (
    "parent_circular",
    "attendance_letter",
    "fee_reminder",
    "staff_email",
)
_CLASSROOM_COURSE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _require_text(payload: Mapping[str, Any], name: str) -> str:
    value = str(payload.get(name) or "").strip()
    if not value:
        raise ValueError(f"approved work draft is missing {name}")
    return value


class WorkEmailHandler(GuardedHandler):
    """Send an approved Work email draft through the configured email API."""

    def __init__(
        self,
        *,
        name: str,
        env: Optional[Mapping[str, str]] = None,
        transport: Optional[Any] = None,
        address_resolver: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.name = name
        self._env = dict(env) if env is not None else dict(os.environ)
        self._transport = transport
        self._resolver = address_resolver

    def _resolver_for(self, payload: Mapping[str, Any]) -> Callable[[str], str]:
        if self._resolver is not None:
            return self._resolver
        mapping = payload.get("recipient_directory")
        if isinstance(mapping, Mapping) and mapping:
            return lambda recipient_id: str(mapping.get(recipient_id, ""))
        env_map = self._env.get("MSOE_WORK_RECIPIENT_DIRECTORY", "")
        if env_map:
            try:
                parsed = json.loads(env_map)
            except json.JSONDecodeError:
                parsed = {}
            if isinstance(parsed, Mapping):
                return lambda recipient_id: str(parsed.get(recipient_id, ""))
        raise ChannelSendError(
            "No verified school recipient directory is configured for Work email.",
            code="CHANNEL_RECIPIENT_UNRESOLVED",
        )

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        channel = str(payload.get("channel") or "").strip().lower()
        if channel not in ("gmail", "outlook"):
            raise ChannelSendError(
                f"Work email handler cannot use channel {channel!r}",
                code="CHANNEL_MISMATCH",
            )
        subject = _require_text(payload, "subject")
        body = str(payload.get("body") or "").strip()
        if not body:
            raise ValueError("approved work draft is missing body")
        recipients = payload.get("recipients")
        if not isinstance(recipients, (list, tuple)) or not recipients:
            raise ChannelSendError(
                "Approved Work email requires resolved recipient IDs; none were staged.",
                code="CHANNEL_RECIPIENTS_REQUIRED",
            )
        if dry_run:
            return {
                "would_send": True,
                "channel": channel,
                "recipient_count": len(recipients),
                "handler": self.name,
            }
        templates = ApprovedTemplateRegistry()
        template_id = "work_email_draft"
        templates.approve("email", template_id, provider_template_name=subject)
        transport = EmailApiTransport(
            provider=channel,
            env=self._env,
            templates=templates,
            address_resolver=self._resolver_for(payload),
            transport=self._transport,
        )
        result = transport.send(
            message_key=(
                str(payload.get("message_key"))
                if payload.get("message_key")
                else "work_"
                + hashlib.sha256(
                    json.dumps(
                        {"name": self.name, "subject": subject, "body": body},
                        sort_keys=True,
                    ).encode("utf-8")
                ).hexdigest()[:24]
            ),
            channel=channel,
            template_id=template_id,
            recipients=[str(item) for item in recipients],
            content=body,
        )
        return {
            "sent": True,
            "channel": channel,
            "provider_ref": result.get("provider_ref"),
        }


class GmailReplyDraftHandler(GuardedHandler):
    """Save an approved reply as an unsent draft in its original Gmail thread."""

    def __init__(
        self,
        *,
        name: str,
        env: Optional[Mapping[str, str]] = None,
        refresh_token: Optional[Callable[[], str]] = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = name
        self._env = dict(env) if env is not None else dict(os.environ)
        self._refresh_token = refresh_token
        self._transport = transport

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        if payload.get("channel") != "gmail":
            raise ValueError("Gmail reply draft requires the Gmail channel")
        thread_id = _require_text(payload, "thread_id")
        original_id = _require_text(payload, "in_reply_to")
        if not GMAIL_THREAD_ID.fullmatch(thread_id) or not MAIL_MESSAGE_ID.fullmatch(original_id):
            raise ValueError("Gmail reply draft requires a valid source thread and message ID")
        mailbox = _require_text(payload, "mailbox")
        recipient = _require_text(payload, "reply_to")
        subject = _require_text(payload, "subject")
        body = _require_text(payload, "body")
        if dry_run:
            return {"would_create_draft": True, "channel": "gmail", "handler": self.name}

        message = EmailMessage()
        message["From"] = mailbox
        message["To"] = recipient
        message["Subject"] = subject
        message["In-Reply-To"] = original_id
        message["References"] = original_id
        key = hashlib.sha256(json.dumps([mailbox, thread_id, original_id, recipient, subject, body]).encode()).hexdigest()
        stable_id = f"alan-reply-{key}@alan.invalid"
        message["Message-ID"] = f"<{stable_id}>"
        message.set_content(body)

        token = self._env.get(GMAIL_TOKEN_ENV, "").strip()
        try:
            if self._refresh_token is not None:
                token = self._refresh_token() or token
            if not token:
                raise ChannelSendError("Reconnect the Gmail mailbox.", code="CHANNEL_AUTH_NOT_CONFIGURED")
            with httpx.Client(
                base_url="https://gmail.googleapis.com/gmail/v1/users/me/",
                headers={"Authorization": f"Bearer {token}"},
                timeout=15.0,
                transport=self._transport,
            ) as client:
                profile = client.get("profile")
                profile.raise_for_status()
                if profile.json().get("emailAddress", "").casefold() != mailbox.casefold():
                    raise ChannelSendError("The connected Gmail account changed.", code="CHANNEL_MISMATCH")
                # Recover from a provider success followed by an interrupted local receipt.
                existing = client.get("messages", params={"q": f"in:drafts rfc822msgid:{stable_id}"})
                existing.raise_for_status()
                for item in existing.json().get("messages") or []:
                    if item.get("threadId") == thread_id:
                        return {"draft_created": True, "provider_ref": item["id"]}
                response = client.post("drafts", json={"message": {
                    "raw": base64.urlsafe_b64encode(message.as_bytes()).decode("ascii"),
                    "threadId": thread_id,
                }})
                response.raise_for_status()
                return {"draft_created": True, "provider_ref": response.json()["id"]}
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise ChannelSendError(
                    "Gmail draft access is required. Reconnect Gmail with permission to create drafts.",
                    code="GMAIL_COMPOSE_SCOPE_REQUIRED", status=status,
                ) from exc
            raise ChannelSendError("Gmail could not create the draft.", code="CHANNEL_PROVIDER_ERROR", status=status) from exc
        except httpx.RequestError as exc:
            raise ChannelSendError("Gmail could not be reached.", code="PROVIDER_TRANSPORT_ERROR") from exc


class ClassroomWorkHandler(GuardedHandler):
    """Create an unpublished Google Classroom draft after Gate approval."""

    def __init__(
        self,
        *,
        name: str,
        env: Optional[Mapping[str, str]] = None,
        http_request: Optional[Callable[..., tuple[int, Mapping[str, str], bytes]]] = None,
        refresh_token: Optional[Callable[[], str]] = None,
    ) -> None:
        self.name = name
        self._env = dict(env) if env is not None else dict(os.environ)
        self._http_request = http_request
        self._refresh_token = refresh_token

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        if str(payload.get("channel") or "").lower() != "google_classroom":
            raise ValueError("Classroom handler requires channel google_classroom")
        course_id = str(payload.get("course_id") or "").strip()
        if (
            not course_id
            or course_id.lower() in ("none", "null", "undefined")
            or not _CLASSROOM_COURSE_ID_RE.match(course_id)
        ):
            raise ValueError(
                "Approved Classroom draft requires a selected course_id before execution."
            )
        body = str(payload.get("body") or "").strip()
        if not body:
            raise ValueError("approved Classroom draft is missing body")
        kind = str(payload.get("classroom_kind") or "announcement").strip().lower()
        if kind not in ("announcement", "coursework"):
            raise ValueError("classroom_kind must be announcement or coursework")
        token = (
            self._env.get("MSOE_CONNECTOR_GOOGLE_TOKEN", "").strip()
            or self._env.get(GMAIL_TOKEN_ENV, "").strip()
        )
        if not token:
            raise ChannelSendError(
                "Google OAuth token for Classroom write is not configured.",
                code="CHANNEL_AUTH_NOT_CONFIGURED",
            )
        if dry_run:
            return {
                "would_post": True,
                "course_id": course_id,
                "classroom_kind": kind,
                "handler": self.name,
            }
        if self._refresh_token is not None:
            try:
                token = self._refresh_token() or token
            except (OSError, ValueError):
                pass
        base = str(
            self._env.get("MSOE_CONNECTOR_GOOGLE_BASE_URL", "https://classroom.googleapis.com")
        ).rstrip("/")
        if kind == "announcement":
            url = f"{base}/v1/courses/{course_id}/announcements"
            request_body = {"text": body, "state": "DRAFT"}
        else:
            url = f"{base}/v1/courses/{course_id}/courseWork"
            request_body = {
                "title": _require_text(payload, "title"),
                "description": body,
                "workType": "ASSIGNMENT",
                "state": "DRAFT",
            }
        body_bytes = json.dumps(request_body).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._http_request is not None:
            status, _headers, raw = self._http_request("POST", url, headers, body_bytes)
        else:
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    status = resp.status
                    raw = resp.read()
            except urllib.error.HTTPError as exc:
                status = exc.code
                raw = exc.read()
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                raise ChannelSendError(
                    "Google Classroom request failed", code="PROVIDER_TRANSPORT_ERROR"
                ) from exc
        if status in (401, 403):
            raise ChannelSendError(
                CLASSROOM_WRITE_SCOPE_HINT, code="CLASSROOM_SCOPE_REQUIRED", status=status
            )
        if status >= 400:
            raise ChannelSendError(
                f"Google Classroom rejected request with status {status}",
                code="PROVIDER_REJECTED",
                status=status,
            )
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            data = {}
        return {
            "posted": True,
            "classroom_kind": kind,
            "course_id": course_id,
            "provider_ref": str(data.get("id") or ""),
        }
