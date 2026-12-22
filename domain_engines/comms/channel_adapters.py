"""P5.24 production parent and staff channel adapters (fake-provider tested).

Real provider calls are isolated behind injectable HTTP transports and resolve
credentials/templates/contact addresses from injected lookups.  Missing config,
unapproved templates or unresolved recipients fail closed before any network
call.  Webhook processing verifies signatures and deduplicates event ids.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence

from alan_platform.tenancy import ActorContext
from domain_engines.comms.parent_messaging import (
    MessageTransport,
    ReceiptLedger,
    ReceiptState,
)
from domain_engines.comms.voice_ingestion import InboundReplyService

GMAIL_BASE_ENV = "MSOE_GMAIL_API_BASE_URL"
GMAIL_TOKEN_ENV = "MSOE_GMAIL_ACCESS_TOKEN"
OUTLOOK_BASE_ENV = "MSOE_OUTLOOK_API_BASE_URL"
OUTLOOK_TOKEN_ENV = "MSOE_OUTLOOK_ACCESS_TOKEN"
WHATSAPP_BASE_ENV = "MSOE_WHATSAPP_API_BASE_URL"
WHATSAPP_TOKEN_ENV = "MSOE_WHATSAPP_ACCESS_TOKEN"
WHATSAPP_PHONE_ENV = "MSOE_WHATSAPP_PHONE_NUMBER_ID"
WHATSAPP_GRAPH_VERSION = "v25.0"
META_WEBHOOK_SECRET_ENV = "MSOE_META_WEBHOOK_APP_SECRET"
INBOUND_WEBHOOK_SECRET_ENV = "MSOE_INBOUND_WEBHOOK_SECRET"
STAFF_CALLBACK_SECRET_ENV = "MSOE_STAFF_CALLBACK_SECRET"


class ChannelConfigError(ValueError):
    def __init__(self, message: str, *, code: str = "CHANNEL_CONFIG_ERROR") -> None:
        super().__init__(message)
        self.code = code


class ChannelSendError(RuntimeError):
    def __init__(self, message: str, *, code: str = "CHANNEL_SEND_ERROR", status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class WebhookVerificationError(ValueError):
    def __init__(self, message: str, *, code: str = "WEBHOOK_REJECTED") -> None:
        super().__init__(message)
        self.code = code


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Optional[bytes],
        timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]: ...


class UrllibJsonTransport:
    """Stdlib outbound HTTP transport with finite timeout and no secret logging."""

    def __init__(self) -> None:
        import urllib.error
        import urllib.request

        self._error = urllib.error
        self._request = urllib.request

    def request(self, method, url, *, headers, body, timeout):
        req = self._request.Request(url, data=body, headers=dict(headers), method=method.upper())
        try:
            with self._request.urlopen(req, timeout=timeout) as response:
                return int(response.status), dict(response.headers.items()), response.read()
        except self._error.HTTPError as exc:
            return int(exc.code), dict(exc.headers.items()), exc.read()
        except (self._error.URLError, TimeoutError, OSError) as exc:
            raise ChannelSendError("provider request failed", code="PROVIDER_TRANSPORT_ERROR") from exc


class ApprovedTemplateRegistry:
    """Per-channel allowlist of provider-approved templates."""

    def __init__(self) -> None:
        self._approved: dict[tuple[str, str], dict[str, Any]] = {}

    def approve(
        self,
        channel: str,
        template_id: str,
        *,
        language: str = "en",
        provider_template_name: Optional[str] = None,
    ) -> None:
        if not channel.strip() or not template_id.strip():
            raise ChannelConfigError("channel and template_id are required")
        if not language.strip():
            raise ChannelConfigError("language is required")
        self._approved[(channel, template_id)] = {
            "channel": channel,
            "template_id": template_id,
            "language": language,
            "provider_template_name": provider_template_name or template_id,
        }

    def is_approved(self, channel: str, template_id: str) -> bool:
        return (channel, template_id) in self._approved

    def require(self, channel: str, template_id: str) -> dict[str, Any]:
        entry = self._approved.get((channel, template_id))
        if entry is None:
            raise ChannelSendError(
                "That message template is not approved for this channel.",
                code="CHANNEL_TEMPLATE_NOT_APPROVED",
            )
        return dict(entry)

    def require_any(self, channels: Sequence[str], template_id: str) -> dict[str, Any]:
        for channel in channels:
            entry = self._approved.get((channel, template_id))
            if entry is not None:
                return dict(entry)
        raise ChannelSendError(
            "That message template is not approved for this channel.",
            code="CHANNEL_TEMPLATE_NOT_APPROVED",
        )


def _env_value(env: Mapping[str, str], name: str, *, code: str) -> str:
    value = str(env.get(name, "")).strip()
    if not value:
        raise ChannelConfigError(f"Required channel setting {name} is not configured.", code=code)
    return value


def _base_url(env: Mapping[str, str], name: str, default: str) -> str:
    value = str(env.get(name, "")).strip() or default
    if not value.startswith("https://") and not value.startswith("http://127.0.0.1"):
        raise ChannelConfigError(f"{name} must use https.", code="CHANNEL_CONFIG_INVALID")
    return value.rstrip("/")


def _json_response(raw: bytes) -> Mapping[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChannelSendError("provider returned invalid JSON", code="INVALID_PROVIDER_RESPONSE") from exc
    return data if isinstance(data, Mapping) else {}


class EmailApiTransport(MessageTransport):
    """Gmail API and Microsoft Graph sendMail adapter with injected resolver."""

    def __init__(
        self,
        *,
        provider: str,
        env: Mapping[str, str],
        templates: ApprovedTemplateRegistry,
        address_resolver: Optional[Callable[[str], str]] = None,
        transport: Optional[HttpTransport] = None,
        timeout: float = 10.0,
    ) -> None:
        if provider not in ("gmail", "outlook"):
            raise ChannelConfigError("email provider must be gmail or outlook")
        if timeout <= 0:
            raise ChannelConfigError("timeout must be positive")
        self._provider = provider
        self._env = env
        self._templates = templates
        self._resolver = address_resolver
        self._transport = transport or UrllibJsonTransport()
        self._timeout = float(timeout)

    def __repr__(self) -> str:
        return f"EmailApiTransport(provider={self._provider!r})"

    def _resolve_recipients(self, recipients: Sequence[str]) -> list[str]:
        if self._resolver is None:
            raise ChannelSendError(
                "Recipient contact resolution is not configured for this school.",
                code="CHANNEL_RECIPIENT_UNRESOLVED",
            )
        resolved: list[str] = []
        for recipient_id in recipients:
            try:
                address = self._resolver(recipient_id)
            except Exception as exc:
                raise ChannelSendError(
                    "A school-verified recipient contact could not be resolved.",
                    code="CHANNEL_RECIPIENT_UNRESOLVED",
                ) from exc
            if not isinstance(address, str) or "@" not in address or " " in address:
                raise ChannelSendError(
                    "A school-verified recipient contact could not be resolved.",
                    code="CHANNEL_RECIPIENT_UNRESOLVED",
                )
            resolved.append(address)
        if not resolved:
            raise ChannelSendError("At least one recipient is required.", code="CHANNEL_RECIPIENTS_REQUIRED")
        return resolved

    def send(
        self,
        *,
        message_key: str,
        channel: str,
        template_id: str,
        recipients: Sequence[str],
        content: str,
        timeout: float = 10.0,
    ) -> Mapping[str, Any]:
        if channel not in ("email", "gmail", "outlook"):
            raise ChannelSendError("Channel mismatch for email transport.", code="CHANNEL_MISMATCH")
        if self._provider == "gmail" and channel not in ("email", "gmail"):
            raise ChannelSendError("Channel mismatch for Gmail transport.", code="CHANNEL_MISMATCH")
        if self._provider == "outlook" and channel not in ("email", "outlook"):
            raise ChannelSendError("Channel mismatch for Outlook transport.", code="CHANNEL_MISMATCH")
        template = self._templates.require_any(["email", channel], template_id)
        addresses = self._resolve_recipients(recipients)
        token = _env_value(self._env, GMAIL_TOKEN_ENV if self._provider == "gmail" else OUTLOOK_TOKEN_ENV, code="CHANNEL_AUTH_NOT_CONFIGURED")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": message_key,
        }
        if self._provider == "gmail":
            base = _base_url(self._env, GMAIL_BASE_ENV, "https://gmail.googleapis.com")
            raw_message = (
                f"To: {', '.join(addresses)}\r\n"
                f"Subject: {template['provider_template_name']}\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n\r\n"
                f"{content}"
            ).encode("utf-8")
            body = json.dumps(
                {"raw": base64.urlsafe_b64encode(raw_message).decode("ascii")}
            ).encode("utf-8")
            url = f"{base}/gmail/v1/users/me/messages/send"
        else:
            base = _base_url(self._env, OUTLOOK_BASE_ENV, "https://graph.microsoft.com")
            body = json.dumps(
                {
                    "message": {
                        "subject": str(template["provider_template_name"]),
                        "body": {"contentType": "Text", "content": content},
                        "toRecipients": [{"emailAddress": {"address": item}} for item in addresses],
                    },
                    "saveToSentItems": True,
                },
                sort_keys=True,
            ).encode("utf-8")
            url = f"{base}/v1.0/me/sendMail"
        try:
            status, response_headers, raw = self._transport.request(
                "POST", url, headers=headers, body=body, timeout=self._timeout
            )
        except ChannelSendError:
            raise
        except Exception as exc:
            raise ChannelSendError("provider request failed", code="PROVIDER_TRANSPORT_ERROR") from exc
        if status >= 400:
            raise ChannelSendError(
                f"email provider rejected the message with status {status}.",
                code="PROVIDER_REJECTED",
                status=status,
            )
        data = _json_response(raw)
        if self._provider == "gmail":
            provider_ref = str(data.get("id") or "").strip()
            if not provider_ref:
                raise ChannelSendError("provider response missing message id", code="INVALID_PROVIDER_RESPONSE")
        else:
            header_id = next(
                (value for key, value in response_headers.items() if key.lower() == "request-id"),
                "",
            )
            provider_ref = str(header_id or data.get("id") or message_key).strip()
        return {"provider_ref": provider_ref, "message_key": message_key, "channel": "email"}


class WhatsAppCloudTransport(MessageTransport):
    def __init__(
        self,
        *,
        env: Mapping[str, str],
        templates: ApprovedTemplateRegistry,
        recipient_resolver: Optional[Callable[[str], str]] = None,
        transport: Optional[HttpTransport] = None,
        timeout: float = 10.0,
    ) -> None:
        if timeout <= 0:
            raise ChannelConfigError("timeout must be positive")
        self._env = env
        self._templates = templates
        self._resolver = recipient_resolver
        self._transport = transport or UrllibJsonTransport()
        self._timeout = float(timeout)

    def __repr__(self) -> str:
        return "WhatsAppCloudTransport()"

    def send(
        self,
        *,
        message_key: str,
        channel: str,
        template_id: str,
        recipients: Sequence[str],
        content: str,
        timeout: float = 10.0,
    ) -> Mapping[str, Any]:
        if channel not in ("whatsapp", "whatsapp_business"):
            raise ChannelSendError("Channel mismatch for WhatsApp transport.", code="CHANNEL_MISMATCH")
        template = self._templates.require_any(["whatsapp", "whatsapp_business"], template_id)
        token = _env_value(self._env, WHATSAPP_TOKEN_ENV, code="CHANNEL_AUTH_NOT_CONFIGURED")
        phone_id = _env_value(self._env, WHATSAPP_PHONE_ENV, code="CHANNEL_CONFIG_MISSING")
        base = _base_url(self._env, WHATSAPP_BASE_ENV, "https://graph.facebook.com")
        if self._resolver is None:
            raise ChannelSendError(
                "Recipient contact resolution is not configured for this school.",
                code="CHANNEL_RECIPIENT_UNRESOLVED",
            )
        if not recipients:
            raise ChannelSendError("At least one recipient is required.", code="CHANNEL_RECIPIENTS_REQUIRED")
        to_numbers: list[str] = []
        for recipient_id in recipients:
            try:
                phone = self._resolver(recipient_id)
            except Exception as exc:
                raise ChannelSendError(
                    "A school-verified recipient contact could not be resolved.",
                    code="CHANNEL_RECIPIENT_UNRESOLVED",
                ) from exc
            if not isinstance(phone, str) or not phone.strip():
                raise ChannelSendError(
                    "A school-verified recipient contact could not be resolved.",
                    code="CHANNEL_RECIPIENT_UNRESOLVED",
                )
            to_numbers.append(phone.strip())
        last_ref = ""
        sent = 0
        for phone in to_numbers:
            body = json.dumps(
                {
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": phone,
                    "type": "template",
                    "template": {
                        "name": template["provider_template_name"],
                        "language": {"code": str(template["language"])},
                        "components": [
                            {
                                "type": "body",
                                "parameters": [{"type": "text", "text": content}],
                            }
                        ],
                    },
                },
                sort_keys=True,
            ).encode("utf-8")
            try:
                status, _headers, raw = self._transport.request(
                    "POST",
                    f"{base}/{WHATSAPP_GRAPH_VERSION}/{phone_id}/messages",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "Idempotency-Key": f"{message_key}:{sent + 1}",
                    },
                    body=body,
                    timeout=self._timeout,
                )
            except ChannelSendError:
                raise
            except Exception as exc:
                raise ChannelSendError("provider request failed", code="PROVIDER_TRANSPORT_ERROR") from exc
            if status >= 400:
                raise ChannelSendError(
                    f"WhatsApp provider rejected the message with status {status}.",
                    code="PROVIDER_REJECTED",
                    status=status,
                )
            data = _json_response(raw)
            messages = data.get("messages")
            if not isinstance(messages, list) or not messages or not isinstance(messages[0], Mapping):
                raise ChannelSendError("provider response missing message id", code="INVALID_PROVIDER_RESPONSE")
            last_ref = str(messages[0].get("id") or "").strip()
            if not last_ref:
                raise ChannelSendError("provider response missing message id", code="INVALID_PROVIDER_RESPONSE")
            sent += 1
        return {
            "provider_ref": last_ref,
            "message_key": message_key,
            "channel": "whatsapp_business",
            "recipient_count": sent,
        }


def _header(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return ""


def _signature_hex(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class ProviderWebhookProcessor:
    """Verify signed Meta/inbound provider webhooks and apply idempotently."""

    def __init__(
        self,
        *,
        ledger: ReceiptLedger,
        inbound: InboundReplyService,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._ledger = ledger
        self._inbound = inbound
        self._clock = clock
        self._seen_events: set[str] = set()

    def verify_meta(
        self, env: Mapping[str, str], headers: Mapping[str, str], body: bytes
    ) -> dict[str, Any]:
        secret = _env_value(env, META_WEBHOOK_SECRET_ENV, code="WEBHOOK_SECRET_NOT_CONFIGURED")
        header = _header(headers, "x-hub-signature-256")
        if not header.startswith("sha256="):
            raise WebhookVerificationError("Webhook signature is missing.", code="WEBHOOK_SIGNATURE_INVALID")
        expected = "sha256=" + _signature_hex(secret, body)
        if not hmac.compare_digest(expected, header):
            raise WebhookVerificationError("Webhook signature is invalid.", code="WEBHOOK_SIGNATURE_INVALID")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebhookVerificationError("Webhook payload is invalid.", code="WEBHOOK_INVALID") from exc
        if not isinstance(payload, Mapping):
            raise WebhookVerificationError("Webhook payload is invalid.", code="WEBHOOK_INVALID")
        return dict(payload)

    def process_meta_status(
        self,
        *,
        env: Mapping[str, str],
        headers: Mapping[str, str],
        body: bytes,
        group_id: str,
        school_id: str,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        payload = self.verify_meta(env, headers, body)
        ts = now if now is not None else self._clock()
        self._require_tenant_match(payload, group_id, school_id)
        events = payload.get("events")
        if not isinstance(events, list):
            raise WebhookVerificationError("Webhook payload is invalid.", code="WEBHOOK_INVALID")
        applied: list[dict[str, Any]] = []
        duplicates = 0
        for event in events:
            if not isinstance(event, Mapping):
                continue
            event_id = str(event.get("event_id") or event.get("id") or "").strip()
            message_key = str(event.get("message_key") or "").strip()
            provider_ref = str(event.get("provider_ref") or "").strip()
            state = str(event.get("state") or "").upper()
            if not event_id or not message_key or state not in ("DELIVERED", "READ", "SENT", "FAILED"):
                continue
            dedupe_key = f"meta:{event_id}"
            if dedupe_key in self._seen_events:
                duplicates += 1
                continue
            receipt = (
                self._ledger.system_by_provider_ref(group_id, school_id, provider_ref)
                if provider_ref
                else None
            )
            if receipt is not None and receipt.message_key != message_key:
                raise WebhookVerificationError(
                    "Webhook provider reference does not match the message key.",
                    code="WEBHOOK_REFERENCE_MISMATCH",
                )
            self._ledger.system_transition(
                group_id=group_id,
                school_id=school_id,
                message_key=message_key,
                state=ReceiptState(state),
                provider_ref=provider_ref,
                error=str(event.get("error") or "")[:200],
                now=ts,
            )
            self._seen_events.add(dedupe_key)
            applied.append({"event_id": event_id, "message_key": message_key, "state": state})
        return {"status": "processed", "applied": applied, "duplicates": duplicates}

    def process_inbound_reply(
        self,
        actor: ActorContext,
        *,
        env: Mapping[str, str],
        headers: Mapping[str, str],
        body: bytes,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if actor.actor_type not in ("service", "staff"):
            raise PermissionError("inbound webhooks require a service or staff context")
        secret = _env_value(env, INBOUND_WEBHOOK_SECRET_ENV, code="WEBHOOK_SECRET_NOT_CONFIGURED")
        header = _header(headers, "x-alan-signature")
        expected = _signature_hex(secret, body)
        supplied = header[len("sha256="):] if header.startswith("sha256=") else header
        if not hmac.compare_digest(expected, supplied):
            raise WebhookVerificationError("Webhook signature is invalid.", code="WEBHOOK_SIGNATURE_INVALID")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebhookVerificationError("Webhook payload is invalid.", code="WEBHOOK_INVALID") from exc
        if not isinstance(payload, Mapping):
            raise WebhookVerificationError("Webhook payload is invalid.", code="WEBHOOK_INVALID")
        self._require_tenant_match(payload, actor.group_id, actor.school_id)
        event_id = str(payload.get("event_id") or "").strip()
        if not event_id:
            raise WebhookVerificationError("Webhook event id is missing.", code="WEBHOOK_INVALID")
        dedupe_key = f"inbound:{event_id}"
        if dedupe_key in self._seen_events:
            return {"status": "duplicate_ignored", "event_id": event_id}
        reply = self._inbound.ingest_reply(
            actor,
            reply_id=str(payload.get("reply_id") or event_id),
            recipient_id=str(payload.get("recipient_id") or ""),
            family_id=str(payload.get("family_id") or ""),
            channel=str(payload.get("channel") or ""),
            content=str(payload.get("content") or ""),
            now=now if now is not None else self._clock(),
        )
        self._seen_events.add(dedupe_key)
        return {"status": "ingested", "event_id": event_id, "reply": reply.to_dict()}

    @staticmethod
    def _require_tenant_match(payload: Mapping[str, Any], group_id: str, school_id: str) -> None:
        if str(payload.get("group_id") or "") != group_id or str(payload.get("school_id") or "") != school_id:
            raise WebhookVerificationError(
                "Webhook tenant does not match the subscribed school.",
                code="WEBHOOK_TENANT_MISMATCH",
            )


class StaffApprovalCallbackVerifier:
    """Signed staff approval callbacks with timestamp and nonce replay guards."""

    def __init__(
        self,
        *,
        env: Mapping[str, str],
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        tolerance_seconds: int = 300,
    ) -> None:
        if tolerance_seconds < 1:
            raise ChannelConfigError("tolerance_seconds must be positive")
        self._env = env
        self._clock = clock
        self._tolerance = int(tolerance_seconds)
        self._seen_nonces: set[str] = set()

    def verify(self, headers: Mapping[str, str], body: bytes) -> dict[str, Any]:
        secret = _env_value(self._env, STAFF_CALLBACK_SECRET_ENV, code="CALLBACK_SECRET_NOT_CONFIGURED")
        signature = _header(headers, "x-alan-signature")
        timestamp_raw = _header(headers, "x-alan-timestamp")
        nonce = _header(headers, "x-alan-nonce")
        if not signature or not timestamp_raw or not nonce:
            raise WebhookVerificationError("Signed callback headers are missing.", code="CALLBACK_INVALID")
        try:
            timestamp = int(timestamp_raw)
        except ValueError as exc:
            raise WebhookVerificationError("Callback timestamp is invalid.", code="CALLBACK_INVALID") from exc
        now_ts = int(self._clock().timestamp())
        if abs(now_ts - timestamp) > self._tolerance:
            raise WebhookVerificationError("Callback timestamp is outside the allowed window.", code="CALLBACK_EXPIRED")
        expected = hmac.new(secret.encode("utf-8"), timestamp_raw.encode("utf-8") + b"." + body, hashlib.sha256).hexdigest()
        supplied = signature[len("sha256="):] if signature.startswith("sha256=") else signature
        if not hmac.compare_digest(expected, supplied):
            raise WebhookVerificationError("Callback signature is invalid.", code="CALLBACK_SIGNATURE_INVALID")
        if nonce in self._seen_nonces:
            raise WebhookVerificationError("Callback replay detected.", code="CALLBACK_REPLAY")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebhookVerificationError("Callback payload is invalid.", code="CALLBACK_INVALID") from exc
        if not isinstance(payload, Mapping):
            raise WebhookVerificationError("Callback payload is invalid.", code="CALLBACK_INVALID")
        approval_id = str(payload.get("approval_id") or "").strip()
        decision = str(payload.get("decision") or "").strip().lower()
        actor_id = str(payload.get("actor_id") or "").strip()
        if not approval_id or decision not in ("approve", "reject", "request_changes") or not actor_id:
            raise WebhookVerificationError("Callback payload is incomplete.", code="CALLBACK_INVALID")
        self._seen_nonces.add(nonce)
        return {
            "approval_id": approval_id,
            "decision": decision,
            "actor_id": actor_id,
            "note": str(payload.get("note") or "")[:500],
            "channel": str(payload.get("channel") or ""),
            "executed": False,
        }
