"""Outbound channel transports for human-approved messages.

Two channels exist, and neither is allowed to pretend:

``email``
    Delivered through the configured host adapter's ``write_message`` (Gibbon
    messenger draft + SMTP, or the synthetic host). The adapter owns the
    credentials and the replay-safe outbox row.

``whatsapp``
    Delivered through the Meta WhatsApp Cloud API. This module only *sends*;
    it never decides who may be messaged. It refuses with
    :class:`ChannelNotConfigured` unless both ``MSOE_WHATSAPP_TOKEN`` and
    ``MSOE_WHATSAPP_PHONE_NUMBER_ID`` are present, so a missing credential is
    a loud refusal rather than a silent fake success.

Operational note: Meta requires an approved message template (or an open
customer-service window) for business-initiated WhatsApp messages.  Template
stage/language/name and placeholder safety are owned by
:mod:`alan.whatsapp_templates`; this module re-checks the registry at dispatch
and refuses a pending, rejected, renamed or unknown template.  Plain text is
only used when no template was staged at all — an approved template send is
never silently downgraded.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Mapping, Optional

from alan import whatsapp_templates

WHATSAPP_TOKEN_ENV = "MSOE_WHATSAPP_TOKEN"
WHATSAPP_PHONE_ENV = "MSOE_WHATSAPP_PHONE_NUMBER_ID"
WHATSAPP_API_VERSION_ENV = "MSOE_WHATSAPP_API_VERSION"
DEFAULT_API_VERSION = "v21.0"
WHATSAPP_TEXT_LIMIT = 4096
WHATSAPP_TEMPLATE_MODE_ENV = "MSOE_WHATSAPP_TEMPLATE_MODE"
REQUEST_TIMEOUT_SECONDS = 10

#: Re-exported for callers/tests; the registry owns the refusal wording.
TemplateNotApproved = whatsapp_templates.TemplateNotApproved


def _verify_staged_template(
        payload: Mapping[str, Any]) -> Optional[whatsapp_templates.TemplateRecord]:
    """Re-check the staged template against the tenant registry.

    A tenant-stamped payload (``school_id`` present) or one that names its
    attendance stage must resolve to the same APPROVED template.  A bare
    ``{name, language, variables}`` payload with no tenant is the low-level
    transport shape used by non-staged callers/tests; there is no tenant to
    verify it against, so it is shaped as given.
    """
    staged = payload.get("provider_template") or {}
    if not staged:
        return None
    school_id = str(payload.get("school_id") or "").strip()
    stage = str(staged.get("stage") or "").strip()
    if not school_id and not stage:
        return None
    if not school_id:
        raise TemplateNotApproved(
            "WHATSAPP_TEMPLATE_TENANT_REQUIRED",
            "The staged WhatsApp template names an attendance stage but no "
            "school, so it cannot be checked against the tenant registry. "
            "Nothing was sent; re-stage the notice from an authenticated "
            "school.",
        )
    # Rows staged before the registry existed name the stage on the payload
    # rather than inside provider_template.  Reconstruct it so a legitimate
    # pending approval can still be verified instead of silently breaking.
    staged = dict(staged)
    if not staged.get("stage") and payload.get("escalation_stage"):
        staged["stage"] = payload.get("escalation_stage")
    if not staged.get("kind") and payload.get("consolidated"):
        staged["kind"] = "family"
    return whatsapp_templates.verify_staged_template(school_id, staged)


class ChannelNotConfigured(ValueError):
    """The requested channel has no usable credentials on this instance."""


class UnapprovedSend(RuntimeError):
    """A send was attempted without an approval id (zero unapproved sends)."""


class DeliveryError(RuntimeError):
    """The provider rejected the message; the outbox row should fail."""


def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def channel_status(channel: Optional[str]) -> dict[str, Any]:
    """Report whether a channel can actually deliver, without touching the network."""
    value = str(channel or "email").strip().lower()
    if value in {"email", "smtp"}:
        return {
            "channel": "email",
            "configured": True,
            "detail": "Email is delivered through the configured host adapter.",
        }
    if value in {"whatsapp", "sms", "phone"}:
        missing = [name for name in (WHATSAPP_TOKEN_ENV, WHATSAPP_PHONE_ENV)
                   if not _env(name)]
        if missing:
            return {
                "channel": "whatsapp",
                "configured": False,
                "detail": ("WhatsApp transport is not configured (missing "
                           + ", ".join(missing) + "); nothing can be staged."),
                "missing": missing,
            }
        return {
            "channel": "whatsapp",
            "configured": True,
            "detail": "WhatsApp Cloud API transport is configured.",
        }
    return {
        "channel": value,
        "configured": False,
        "detail": f"Channel {value!r} has no transport in this build.",
    }


def normalise_phone(value: Any) -> str:
    """Return WhatsApp's digit-only form, or raise a refusal."""
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    if not 8 <= len(digits) <= 15:
        raise DeliveryError("recipient is not a valid international phone number")
    return digits


def build_whatsapp_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Shape one approved digest into a Cloud API text message."""
    body = str(payload.get("body") or "").strip()
    if not body:
        raise DeliveryError("whatsapp message body is empty")
    truncated = len(body) > WHATSAPP_TEXT_LIMIT
    if truncated:
        body = body[:WHATSAPP_TEXT_LIMIT - 1] + "…"
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": normalise_phone(payload.get("to")),
        "type": "text",
        "text": {"preview_url": False, "body": body},
        "_truncated": truncated,
    }


def _template_mode(mode: Optional[str]) -> str:
    value = str(mode or os.environ.get(WHATSAPP_TEMPLATE_MODE_ENV, "auto"))
    value = value.strip().lower()
    return value if value in {"auto", "text", "template"} else "auto"


def build_whatsapp_template_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Shape one approved message into a Cloud API template message.

    Meta requires a pre-approved template for business-initiated messages
    outside an open customer-service window. The template name/language and
    positional body variables come from the staged ``provider_template``.
    """
    template = payload.get("provider_template") or {}
    name = str(template.get("name") or "").strip()
    if not name:
        raise DeliveryError("provider_template.name is required")
    language = str(template.get("language") or "en").strip().lower() or "en"
    variables = [str(value) for value in (template.get("variables") or [])]
    shaped: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": normalise_phone(payload.get("to")),
        "type": "template",
        "template": {
            "name": name,
            "language": {"code": language},
        },
    }
    if variables:
        shaped["template"]["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": value}
                           for value in variables],
        }]
    return shaped


def deliver_whatsapp(payload: dict[str, Any], *,
                     approval_id: str,
                     opener: Any = None,
                     mode: Optional[str] = None) -> dict[str, Any]:
    """POST one approved message to the WhatsApp Cloud API.

    ``approval_id`` is mandatory by design: this is the only outbound WhatsApp
    path, so it must refuse to run outside an approved side effect.

    ``mode`` (or ``MSOE_WHATSAPP_TEMPLATE_MODE``) selects ``text``,
    ``template`` or ``auto``. ``auto`` uses the staged ``provider_template``
    when present and falls back to plain text only when no template is staged
    (the non-template path).  A tenant-stamped template is re-checked against
    the registry before the Cloud API payload is built; a mismatch raises
    :class:`TemplateNotApproved` and sends nothing.  ``opener`` is injectable so
    tests never touch the network.
    """
    if not str(approval_id or "").strip():
        raise UnapprovedSend(
            "outbound WhatsApp refused: no approval id (zero unapproved sends)")
    token = _env(WHATSAPP_TOKEN_ENV)
    phone_id = _env(WHATSAPP_PHONE_ENV)
    if not token or not phone_id:
        missing = [name for name, value in ((WHATSAPP_TOKEN_ENV, token),
                                            (WHATSAPP_PHONE_ENV, phone_id))
                   if not value]
        raise ChannelNotConfigured(
            "WhatsApp transport is not configured (missing "
            + ", ".join(missing) + ")")

    version = _env(WHATSAPP_API_VERSION_ENV) or DEFAULT_API_VERSION
    selected = _template_mode(mode)
    template_name = None
    template_status = None
    if selected == "template" or (
            selected == "auto" and payload.get("provider_template")):
        # Dispatch-time approval check: the staged template must still be the
        # APPROVED template for this tenant.  A pending/rejected/renamed
        # template is refused here, before the Cloud API payload is built.
        record = _verify_staged_template(payload)
        body = build_whatsapp_template_payload(payload)
        template_name = str(
            (body.get("template") or {}).get("name") or "") or None
        template_status = record.status if record is not None else None
        truncated = False
    else:
        body = build_whatsapp_payload(payload)
        truncated = body.pop("_truncated", False)
    request = urllib.request.Request(
        f"https://graph.facebook.com/{version}/{phone_id}/messages",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise DeliveryError(
            f"WhatsApp rejected the message (HTTP {exc.code}): {detail}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise DeliveryError(f"WhatsApp delivery failed: {exc}") from exc

    try:
        decoded = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        decoded = {}
    messages = decoded.get("messages") or []
    message_id = str(messages[0].get("id")) if messages else ""
    return {
        "table": "whatsappCloud",
        "channel": "whatsapp",
        "to": body["to"],
        "message_id": message_id,
        "template": template_name,
        "template_status": template_status,
        "provider_response": decoded,
        "truncated": truncated,
        "idempotent": False,
    }
