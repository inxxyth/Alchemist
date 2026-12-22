"""Poll one pilot Microsoft mailbox and channel, then stage threaded replies in Gate."""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
import psycopg

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from app.pilot_replies import acknowledgment
from domain_engines.comms.channel_adapters import ChannelSendError
from gate.action_classifier import OUTLOOK_REPLY, TEAMS_REPLY, ActionClass, AutonomyLevel, RequestOrigin
from gate.approvals import ApprovalService, GateError
from gate.outbox import GuardedHandler

GRAPH = "https://graph.microsoft.com/v1.0"
PILOT_SCOPES = "offline_access User.Read Mail.Read Mail.Send ChannelMessage.Read.All ChannelMessage.Send"
_ID = re.compile(r"[A-Za-z0-9_/+=:@.-]{1,512}")
_COMMITMENT = re.compile(r"\b(?:on it|i(?:['’]ll| will) (?:check|confirm|review|prepare|send|get|share|look))\b", re.I)
_OUTLOOK_FIELDS = "id,subject,body,from,sender,replyTo,receivedDateTime,isDraft"
_LOG = logging.getLogger(__name__)


def write_private_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def oauth_base(tenant: str) -> str:
    return f"https://login.microsoftonline.com/{UUID(tenant)}/oauth2/v2.0"


@dataclass(frozen=True)
class MicrosoftPilotConfig:
    tenant: str
    client: str
    account: str
    team: str
    channel: str
    mail_senders: frozenset[str]
    teams_senders: frozenset[str]
    enabled_at: datetime
    actor: ActorContext
    refresh_path: Path = field(repr=False)

    @classmethod
    def load(cls, path: Path) -> MicrosoftPilotConfig:
        data = json.loads(path.read_text())
        tenant, client, account, team = (str(UUID(data[key])) for key in ("tenant", "client", "account", "team"))
        channel = data["channel"]
        enabled_at = datetime.fromisoformat(data["enabled_at"])
        mail = frozenset(value.strip().casefold() for value in data["mail_senders"])
        teams = frozenset(str(UUID(value)) for value in data["teams_senders"])
        if (not _ID.fullmatch(channel) or not channel.startswith("19:") or enabled_at.tzinfo is None
                or not mail or not all(re.fullmatch(r"[^@\s]+@[^@\s]+", value) for value in mail)
                or not teams or account in teams):
            raise ValueError("Microsoft pilot requires a channel, mailbox senders, and separate Teams test authors")
        group, school = data["group"], data["school"]
        actor = ActorContext(
            actor_id="alan-microsoft-pilot", actor_type="service", role_ids=("service",),
            group_id=group, school_id=school, scopes=(f"school:{school}",), session_id="microsoft-pilot",
        )
        return cls(tenant, client, account, team, channel, mail, teams, enabled_at, actor,
                   path.with_name(path.stem + ".tokens.json"))

    @property
    def channel_path(self) -> str:
        return f"/teams/{self.team}/channels/{quote(self.channel, safe='')}/messages"


class MicrosoftGraph:
    def __init__(self, config: MicrosoftPilotConfig, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.transport = transport
        self._lock = threading.Lock()
        self._access = ""
        self._expires = 0.0

    def _token(self) -> str:
        with self._lock:
            if self._access and time.monotonic() < self._expires:
                return self._access
            saved = json.loads(self.config.refresh_path.read_text())
            with httpx.Client(timeout=10, transport=self.transport) as client:
                response = client.post(oauth_base(self.config.tenant) + "/token", data={
                    "client_id": self.config.client, "grant_type": "refresh_token",
                    "refresh_token": saved["refresh_token"],
                })
                response.raise_for_status()
                token = response.json()
            if token.get("refresh_token"):
                write_private_json(self.config.refresh_path, {"refresh_token": token["refresh_token"]})
            self._access = token["access_token"]
            self._expires = time.monotonic() + max(0, int(token["expires_in"]) - 90)
            return self._access

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        url = GRAPH + path if path.startswith("/") else path
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com" or not parsed.path.startswith("/v1.0/"):
            raise ValueError("Invalid Microsoft Graph page URL")
        headers = {"Authorization": f"Bearer {self._token()}", "Prefer": 'IdType="ImmutableId"'}
        with httpx.Client(timeout=10, transport=self.transport) as client:
            response = client.request(method, url, headers=headers, **kwargs)
        if response.status_code == 401:
            with self._lock:
                self._expires = 0
        response.raise_for_status()
        return response

    def identity(self) -> None:
        if self.request("GET", "/me", params={"$select": "id"}).json()["id"].lower() != self.config.account:
            raise ValueError("Signed-in Microsoft account changed")

    def pages(self, path: str, **params):
        for _ in range(20):
            data = self.request("GET", path, params=params or None).json()
            yield from data.get("value", [])
            path = data.get("@odata.nextLink")
            if not path:
                return
            params = {}
        raise ValueError("Microsoft pilot polling limit exceeded")


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _body(item: dict) -> str:
    body = item.get("body") or {}
    content = str(body.get("content") or "")[:16000]
    if str(body.get("contentType", "")).lower() == "html":
        parser = _PlainText()
        parser.feed(content)
        return " ".join(parser.parts)
    return content


def _safe_id(value: object) -> str:
    return value if isinstance(value, str) and _ID.fullmatch(value) and value not in (".", "..") else ""


def _time(value: str | None) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def _mail_address(value: dict | None) -> str:
    return str(((value or {}).get("emailAddress") or {}).get("address") or "").casefold()


def _outlook_sender(config: MicrosoftPilotConfig, item: dict) -> str:
    sender = _mail_address(item.get("from"))
    reply_to = [_mail_address(value) for value in item.get("replyTo") or ()]
    if (item.get("isDraft") or sender not in config.mail_senders
            or _mail_address(item.get("sender")) not in ("", sender) or reply_to not in ([], [sender])):
        return ""
    return sender


def _teams_author(config: MicrosoftPilotConfig, item: dict) -> str:
    if item.get("deletedDateTime") or item.get("messageType") != "message":
        return ""
    author = ((item.get("from") or {}).get("user") or {}).get("id", "").lower()
    return author if author in config.teams_senders else ""


class MicrosoftFollowups:
    def __init__(self, graph: MicrosoftGraph, approvals: ApprovalService, clock: Callable[[], datetime]):
        self.graph, self.approvals, self.clock = graph, approvals, clock
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.poll_once()
            except (httpx.HTTPError, psycopg.Error, GateError, OSError, ValueError, KeyError) as error:
                # Exception messages may contain provider query strings or mailbox metadata.
                _LOG.warning("Microsoft sign-in or polling failed (%s)", type(error).__name__)
            self.stop.wait(30)

    def poll_once(self) -> None:
        now = self.clock()
        cfg = self.graph.config
        self.graph.identity()
        since = max(cfg.enabled_at, now - timedelta(hours=24))
        try:
            self._outlook(since, now)
        except (httpx.HTTPError, ValueError) as error:
            _LOG.warning("Outlook polling failed (%s)", type(error).__name__)
        self._teams(since, now)

    def _outlook(self, since: datetime, now: datetime) -> None:
        cfg = self.graph.config
        point = since.isoformat().replace("+00:00", "Z")
        for item in self.graph.pages("/me/mailFolders/inbox/messages", **{
            "$filter": f"receivedDateTime ge {point}", "$select": _OUTLOOK_FIELDS, "$top": 50,
        }):
            source_id, sender = _safe_id(item.get("id")), _outlook_sender(cfg, item)
            stamp = _time(item.get("receivedDateTime"))
            subject = scrub_text(str(item.get("subject") or "")[:250]).text
            if source_id and sender and stamp and since <= stamp <= now:
                draft = acknowledgment(_body(item), subject)
                if draft:
                    self._stage(OUTLOOK_REPLY, "outlook", "Outlook", sender, source_id, source_id, draft, now, subject)

    def _teams(self, since: datetime, now: datetime) -> None:
        cfg = self.graph.config
        for root in self.graph.pages(cfg.channel_path, **{"$top": 20, "$expand": "replies"}):
            source_id = _safe_id(root.get("id"))
            author = _teams_author(cfg, root)
            if not source_id or not author:
                continue
            draft = acknowledgment(_body(root))
            if draft is None:
                continue
            replies = list(root.get("replies") or [])
            if link := root.get("replies@odata.nextLink"):
                replies.extend(self.graph.pages(link))
            commitments = [
                (_time(reply.get("createdDateTime")), _safe_id(reply.get("id")))
                for reply in replies
                if reply.get("replyToId") == source_id and _teams_author(cfg, reply) not in ("", author)
                and _COMMITMENT.search(_body(reply))
            ]
            for stamp, reply_id in sorted((ts, mid) for ts, mid in commitments if ts and mid):
                if since <= stamp <= now:
                    self._stage(TEAMS_REPLY, "teams", "Microsoft Teams", cfg.channel,
                                source_id, reply_id, draft, now)
                    break

    def _stage(self, action, channel, label, recipient, source, trigger, draft, now, subject="") -> None:
        cfg = self.graph.config
        body, deadlines = draft
        binding = cfg.account if channel == "outlook" else f"{cfg.team}/{cfg.channel}"
        key = sha256(f"{cfg.tenant}\n{binding}\n{source}".encode()).hexdigest()
        try:
            self.approvals.stage(
                cfg.actor, action_type=action, action_class=ActionClass.EXTERNAL_SEND,
                autonomy_level=AutonomyLevel.L3, destination=f"{channel}:reply", recipients=(recipient,),
                idempotency_key=f"{channel}-reply:{key}", expires_at=now + timedelta(hours=24),
                now=now, request_origin=RequestOrigin.CONNECTOR_EVENT,
                evidence_ids=tuple(dict.fromkeys((source, trigger))),
                recommendation="Review the acknowledgment and confirm any stated deadline.",
                payload={
                    "title": f"Review {label} reply", "body": body, "subject": subject,
                    "channel": channel, "channel_label": label, "reply_to": recipient,
                    "audience": recipient if channel == "outlook" else "Connected test channel",
                    "source_id": source, "trigger_id": trigger, "binding": binding,
                    "origin": f"{channel}_event", "origin_label": f"Incoming {label} request",
                    "deadline_text": list(deadlines),
                },
            )
        except GateError as error:
            # A provider edit or later commitment must not replace an existing review.
            if error.code != "IDEMPOTENCY_CONFLICT":
                raise


class MicrosoftReplyHandler(GuardedHandler):
    def __init__(self, name: str, graph: MicrosoftGraph) -> None:
        self.name, self.graph = name, graph

    def _run(self, payload, *, dry_run: bool):
        cfg = self.graph.config
        source = _safe_id(payload.get("source_id"))
        body, recipient = payload.get("body"), payload.get("reply_to")
        outlook = self.name == OUTLOOK_REPLY
        channel = "outlook" if outlook else "teams"
        binding = cfg.account if outlook else f"{cfg.team}/{cfg.channel}"
        if (payload.get("channel") != channel or payload.get("binding") != binding or not source
                or not isinstance(body, str) or not body.strip() or len(body) > 4000
                or (recipient not in cfg.mail_senders if outlook else recipient != cfg.channel)):
            raise ValueError("Microsoft reply does not match the connected pilot destination")
        if dry_run:
            return {"would_send": True, "channel": channel}
        source_path = f"/me/messages/{quote(source, safe='')}" if outlook else (
            f"{cfg.channel_path}/{quote(source, safe='')}"
        )
        try:
            self.graph.identity()
            if outlook:
                original = self.graph.request("GET", source_path, params={"$select": _OUTLOOK_FIELDS}).json()
                if _outlook_sender(cfg, original) != recipient:
                    raise ValueError("Outlook reply routing changed")
                response = self.graph.request("POST", source_path + "/reply", json={"comment": body})
                return {"accepted": True, "channel": channel, "provider_ref": response.headers.get("request-id", "")}
            original = self.graph.request("GET", source_path).json()
            if not _teams_author(cfg, original):
                raise ValueError("Teams source is unavailable or outside the pilot")
            response = self.graph.request("POST", source_path + "/replies",
                                          json={"body": {"contentType": "text", "content": body}})
            return {"accepted": True, "channel": channel, "provider_ref": response.json()["id"]}
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            message = ("Microsoft delivery could not be confirmed. Check the conversation before retrying."
                       if status >= 500 else "Microsoft rejected the approved reply.")
            raise ChannelSendError(message, code="MICROSOFT_PROVIDER_ERROR", status=status) from error
        except (httpx.RequestError, KeyError) as error:
            raise ChannelSendError("Microsoft delivery could not be confirmed. Check the conversation before retrying.",
                                   code="MICROSOFT_DELIVERY_UNCONFIRMED") from error
