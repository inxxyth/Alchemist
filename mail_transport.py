"""One outbound email path for the whole platform.

Every email the platform sends is already staged as
``PENDING_HUMAN_APPROVAL``. This module is the *only* place an approved email
becomes a real send, and it refuses to run without an approval id:

    stage (approval row) → human approves → execute_approval
        → mail_transport.deliver(payload, approval_id=ACT-xxxxx)

Two providers, selected by ``MSOE_EMAIL_TRANSPORT``:

``host`` (default)
    The configured SIS host adapter's ``write_message`` — Gibbon messenger
    draft + SMTP, or the synthetic host. Keeps the existing demo behaviour.

``composio``
    Gmail through the Composio MCP transport (:mod:`composio_mcp`). Requires
    ``MSOE_COMPOSIO_MCP_URL`` or ``COMPOSIO_API_KEY``; without either it
    refuses loudly instead of silently falling back to SMTP.

The fallback is deliberately absent: a school that selects Gmail must not
discover months later that mail went out through a different provider.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

import composio_mcp

TRANSPORT_ENV = "MSOE_EMAIL_TRANSPORT"
PROVIDERS = ("host", "composio")


class UnapprovedSend(RuntimeError):
    """An email delivery was attempted without an approval id."""


class EmailTransportError(RuntimeError):
    """The selected email transport is unavailable or misconfigured."""


def provider() -> str:
    """Selected provider, or raise on an unknown value."""
    value = str(os.environ.get(TRANSPORT_ENV) or "host").strip().lower()
    if value not in PROVIDERS:
        raise EmailTransportError(
            f"{TRANSPORT_ENV}={value!r} is not one of {PROVIDERS}")
    return value


def status() -> dict[str, Any]:
    """Non-secret transport status for preflight, operators and the API."""
    try:
        selected = provider()
    except EmailTransportError as exc:
        return {"provider": "invalid", "configured": False,
                "detail": str(exc), "approval_required": True}
    if selected == "composio":
        detail = composio_mcp.status()
        detail["approval_required"] = True
        return detail
    return {
        "provider": "host",
        "configured": True,
        "detail": "Email is delivered through the configured host adapter.",
        "approval_required": True,
    }


def deliver(payload: dict[str, Any], *, approval_id: str,
            host_adapter: Any = None,
            enrich: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None
            ) -> dict[str, Any]:
    """Send one approved email. ``approval_id`` is mandatory by design."""
    approval = str(approval_id or "").strip()
    if not approval:
        raise UnapprovedSend(
            "outbound email refused: no approval id (zero unapproved writes)")

    selected = provider()
    if selected == "composio":
        return composio_mcp.send_email(payload)

    if host_adapter is None:
        raise EmailTransportError(
            "host email transport selected but no host adapter was supplied")
    body = enrich(payload) if enrich else payload
    return host_adapter.write_message(body, idempotency_key=approval)


def target(host_adapter: Any, fallback_action: str = "SEND_PARENT_NOTIFICATION"
           ) -> str:
    """Outbox target label for the selected provider."""
    if provider() == "composio":
        return "composioGmail"
    if host_adapter is None:
        raise EmailTransportError(
            "host email transport selected but no host adapter was supplied")
    target_name = host_adapter.target(fallback_action)
    return target_name or "message"
