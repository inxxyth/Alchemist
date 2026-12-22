"""A school-bound Meta webhook and approval-gated WhatsApp replies."""
from __future__ import annotations

import hmac
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Callable, Mapping

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.concurrency import run_in_threadpool

from alan_platform.tenancy import ActorContext
from app.pilot_replies import acknowledgment
from domain_engines.comms.channel_adapters import ChannelSendError, WHATSAPP_GRAPH_VERSION
from gate.action_classifier import WHATSAPP_REPLY, ActionClass, AutonomyLevel, RequestOrigin
from gate.approvals import ApprovalService, GateError
from gate.outbox import GuardedHandler

WEBHOOK_PATH = "/webhooks/whatsapp"
_PHONE = re.compile(r"[1-9][0-9]{6,14}")
_ID = re.compile(r"[0-9]{1,30}")
_MESSAGE_ID = re.compile(r"wamid\.[A-Za-z0-9_+/=-]{1,490}")
_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class WhatsAppConfig:
    app_secret: str
    verify_token: str
    phone_id: str
    account_id: str
    test_sender: str
    actor: ActorContext

    @classmethod
    def from_env(cls, env: Mapping[str, str], tenant: tuple[str, str] | None) -> WhatsAppConfig | None:
        if env.get("MSOE_WHATSAPP_WEBHOOK") != "on":
            return None
        group, school = tenant or ("", "")
        group = env.get("MSOE_WHATSAPP_GROUP_ID", group).strip()
        school = env.get("MSOE_WHATSAPP_SCHOOL_ID", school).strip()
        secret = env.get("MSOE_WHATSAPP_APP_SECRET", "").strip()
        verify = env.get("MSOE_WHATSAPP_VERIFY_TOKEN", "").strip()
        phone = env.get("MSOE_WHATSAPP_PHONE_NUMBER_ID", "").strip()
        account = env.get("MSOE_WHATSAPP_ACCOUNT_ID", "").strip()
        sender = env.get("MSOE_WHATSAPP_TEST_SENDER", "").strip()
        if not (group and school and secret and verify and _ID.fullmatch(phone)
                and _ID.fullmatch(account) and _PHONE.fullmatch(sender)):
            raise ValueError("WhatsApp webhook requires a school, app credentials, both Meta IDs, and a test sender")
        actor = ActorContext(
            actor_id="alan-whatsapp-webhook", actor_type="service", role_ids=("service",),
            group_id=group, school_id=school, scopes=(f"school:{school}",), session_id="whatsapp-webhook",
        )
        return cls(secret, verify, phone, account, sender, actor)


def _objects(value: object):
    if isinstance(value, list):
        yield from (item for item in value if isinstance(item, dict))


def _stage_messages(approvals: ApprovalService, config: WhatsAppConfig, data: object, now: datetime) -> None:
    if not isinstance(data, dict) or data.get("object") != "whatsapp_business_account":
        return
    for entry in _objects(data.get("entry")):
        if entry.get("id") != config.account_id:
            continue
        for change in _objects(entry.get("changes")):
            value = change.get("value")
            if change.get("field") != "messages" or not isinstance(value, dict):
                continue
            metadata = value.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("phone_number_id") != config.phone_id:
                continue
            for message in _objects(value.get("messages")):
                try:
                    _stage_message(approvals, config, message, now)
                except GateError as error:
                    # A retry after a drafting change must preserve the original review.
                    if error.code != "IDEMPOTENCY_CONFLICT":
                        raise


def _stage_message(approvals: ApprovalService, config: WhatsAppConfig, message: dict, now: datetime) -> None:
    msg_id = str(message.get("id", ""))
    text_object = message.get("text")
    if (message.get("from") != config.test_sender or message.get("type") != "text"
            or not _MESSAGE_ID.fullmatch(msg_id) or not isinstance(text_object, dict)):
        return
    text = text_object.get("body")
    draft = acknowledgment(text) if isinstance(text, str) else None
    if draft is None:
        return
    timestamp = str(message.get("timestamp", ""))
    if not re.fullmatch(r"[0-9]{10}", timestamp):
        return
    sent_at = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    expires = sent_at + _WINDOW
    if expires <= now or sent_at > now + timedelta(minutes=5):
        return
    body, deadlines = draft
    key = sha256(f"{config.phone_id}\n{msg_id}".encode()).hexdigest()
    approvals.stage(
        config.actor, action_type=WHATSAPP_REPLY, action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3, destination="whatsapp_business:reply",
        recipients=(config.test_sender,), idempotency_key=f"whatsapp-reply:{key}",
        expires_at=expires, now=now, request_origin=RequestOrigin.CONNECTOR_EVENT,
        recommendation="Acknowledge the incoming request and review any stated deadline.",
        evidence_ids=(msg_id,), risk_notes=("Confirm the reply before sending it to the test contact.",),
        payload={
            "title": "Review WhatsApp reply", "body": body, "channel": "whatsapp_business",
            "channel_label": "WhatsApp", "audience": "WhatsApp test contact",
            "origin": "whatsapp_event", "origin_label": "Incoming WhatsApp message",
            "deadline_text": list(deadlines),
            "reply_to": config.test_sender, "phone_number_id": config.phone_id,
            "message_id": msg_id, "reply_until": expires.isoformat(),
        },
    )


def build_whatsapp_webhook(
    approvals: ApprovalService, config: WhatsAppConfig, clock: Callable[[], datetime],
) -> APIRouter:
    router = APIRouter()

    @router.get(WEBHOOK_PATH, include_in_schema=False)
    async def verify(request: Request):
        params = request.query_params
        if params.get("hub.mode") != "subscribe" or not hmac.compare_digest(
            params.get("hub.verify_token", "").encode(), config.verify_token.encode(),
        ):
            raise HTTPException(403)
        return PlainTextResponse(params.get("hub.challenge", ""))

    @router.post(WEBHOOK_PATH, include_in_schema=False)
    async def receive(request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 256 * 1024:
                raise HTTPException(413)
            raw.extend(chunk)
        expected = b"sha256=" + hmac.new(config.app_secret.encode(), raw, sha256).hexdigest().encode()
        signature = request.headers.get("x-hub-signature-256", "").encode()
        if not hmac.compare_digest(signature, expected):
            raise HTTPException(403)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(400) from exc
        await run_in_threadpool(_stage_messages, approvals, config, data, clock())
        return {"received": True}

    return router


class WhatsAppReplyHandler(GuardedHandler):
    name = WHATSAPP_REPLY

    def __init__(
        self, config: WhatsAppConfig, env: Mapping[str, str], clock: Callable[[], datetime],
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        self._env = env
        self._clock = clock
        self._transport = transport

    def _run(self, payload: Mapping, *, dry_run: bool):
        recipient = payload.get("reply_to")
        message_id = str(payload.get("message_id", ""))
        body = payload.get("body")
        if (payload.get("phone_number_id") != self._config.phone_id or recipient != self._config.test_sender
                or payload.get("channel") != "whatsapp_business" or not _MESSAGE_ID.fullmatch(message_id)
                or not isinstance(body, str) or not body.strip() or len(body) > 4096):
            raise ValueError("Invalid WhatsApp reply")
        deadline = datetime.fromisoformat(str(payload.get("reply_until", "")))
        if deadline.tzinfo is None or self._clock() >= deadline:
            raise ChannelSendError("The WhatsApp reply window has closed.", code="WHATSAPP_WINDOW_CLOSED")
        if dry_run:
            return {"would_send": True, "channel": "whatsapp_business"}
        token = self._env.get("MSOE_WHATSAPP_ACCESS_TOKEN", "").strip()
        if not token:
            raise ChannelSendError("Connect the WhatsApp sender.", code="CHANNEL_AUTH_NOT_CONFIGURED")
        try:
            with httpx.Client(transport=self._transport, timeout=10.0) as client:
                response = client.post(
                    f"https://graph.facebook.com/{WHATSAPP_GRAPH_VERSION}/{self._config.phone_id}/messages",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"messaging_product": "whatsapp", "to": recipient, "type": "text",
                          "context": {"message_id": message_id}, "text": {"body": body}},
                )
                response.raise_for_status()
                return {"sent": True, "provider_ref": response.json()["messages"][0]["id"]}
        except httpx.HTTPStatusError as exc:
            raise ChannelSendError("Meta rejected the WhatsApp reply.", code="PROVIDER_REJECTED",
                                   status=exc.response.status_code) from exc
        except (httpx.RequestError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise ChannelSendError("WhatsApp delivery could not be confirmed. Check the chat before retrying.",
                                   code="WHATSAPP_DELIVERY_UNCONFIRMED") from exc
