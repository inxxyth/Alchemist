"""Composio MCP client — minimal JSON-RPC over HTTP, Gmail send only.

The platform talks to Composio through a **session MCP endpoint**. Two ways to
get one:

1. ``MSOE_COMPOSIO_MCP_URL`` (+ optional ``MSOE_COMPOSIO_MCP_HEADERS`` JSON) —
   paste the URL Composio gives you; nothing is created at runtime.
2. ``COMPOSIO_API_KEY`` — this module creates a Gmail-scoped session through
   ``POST /api/v3.1/tool_router/session`` and caches the returned MCP URL.

Nothing here decides whether a message may be sent. That is the approval
gate's job (``mail_transport.deliver`` refuses without an approval id). This
module only transports an already-approved payload.

Secrets (``COMPOSIO_API_KEY``, bearer headers) are never logged, never put in
audit detail, and never returned from :func:`status`.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

API_BASE_ENV = "COMPOSIO_API_BASE"
API_KEY_ENV = "COMPOSIO_API_KEY"
MCP_URL_ENV = "MSOE_COMPOSIO_MCP_URL"
MCP_HEADERS_ENV = "MSOE_COMPOSIO_MCP_HEADERS"
USER_ID_ENV = "MSOE_COMPOSIO_USER_ID"
TOOLKIT_ENV = "MSOE_COMPOSIO_TOOLKIT"
EMAIL_TOOL_ENV = "MSOE_COMPOSIO_EMAIL_TOOL"
# Extra tools enabled on the session (comma separated). Alan's read/draft
# connectors need the search + draft + calendar tools; the default stays the
# single send tool so mail behaviour is unchanged.
TOOLS_ENV = "MSOE_COMPOSIO_TOOLS"
FROM_EMAIL_ENV = "MSOE_EMAIL_FROM"

DEFAULT_API_BASE = "https://backend.composio.dev/api/v3.1"
DEFAULT_USER_ID = "alchemist-school"
DEFAULT_TOOLKIT = "gmail"
DEFAULT_EMAIL_TOOL = "GMAIL_SEND_EMAIL"
PROTOCOL_VERSION = "2025-06-18"
REQUEST_TIMEOUT_SECONDS = 20
SESSION_TTL_SECONDS = 1500

_OPENER = urllib.request.urlopen
# Sessions are per (user, tool set): two schools must never share one, and a
# read session must not be reused as the send session.
_CACHE: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
_LOCK = threading.Lock()


class ComposioError(RuntimeError):
    """A Composio or MCP failure that should fail the outbox row."""


class ComposioNotConfigured(ComposioError):
    """No MCP URL and no API key on this instance."""


class McpProtocolError(ComposioError):
    """The MCP endpoint answered with an error or unparseable payload."""


def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def api_base() -> str:
    return (_env(API_BASE_ENV) or DEFAULT_API_BASE).rstrip("/")


def email_tool() -> str:
    return _env(EMAIL_TOOL_ENV) or DEFAULT_EMAIL_TOOL


def toolkit() -> str:
    return (_env(TOOLKIT_ENV) or DEFAULT_TOOLKIT).lower()


def tools_enabled() -> list[str]:
    """Tool names to enable on a session.  Default: the send tool only."""
    raw = _env(TOOLS_ENV)
    if not raw:
        return [email_tool()]
    names = [part.strip() for part in raw.split(",") if part.strip()]
    return names or [email_tool()]


def user_id_for(school_id: str, person_id: Optional[str] = None) -> str:
    """Per-person Composio user id, scoped to the school.

    Every staff member connects their own mailbox/apps, so the Composio user is
    the person, not the school: ``alchemist-<school>-<person>``.  A service
    session (``person_id`` empty or ``"service"``) falls back to the school id
    for school-level send transport.  ``MSOE_COMPOSIO_USER_ID`` overrides both
    for a single-user deployment.
    """
    explicit = _env(USER_ID_ENV)
    if explicit:
        return explicit
    safe_school = "".join(ch for ch in str(school_id) if ch.isalnum() or ch in "-_")
    safe_person = "".join(
        ch for ch in str(person_id or "") if ch.isalnum() or ch in "-_"
    )
    if safe_person and safe_person != "service":
        return f"alchemist-{safe_school or 'school'}-{safe_person}"
    return f"alchemist-{safe_school or 'school'}"


def reset_session_cache() -> None:
    """Drop every cached MCP session (tests and credential rotation)."""
    with _LOCK:
        _CACHE.clear()


def configured() -> bool:
    """Whether an MCP endpoint can be reached at all, without touching it."""
    return bool(_env(MCP_URL_ENV) or _env(API_KEY_ENV))


def status() -> dict[str, Any]:
    """Non-secret description of the transport for operators and preflight."""
    if _env(MCP_URL_ENV):
        return {
            "provider": "composio",
            "configured": True,
            "source": "mcp_url",
            "tool": email_tool(),
            "toolkit": toolkit(),
        }
    if _env(API_KEY_ENV):
        return {
            "provider": "composio",
            "configured": True,
            "source": "api_key_session",
            "tool": email_tool(),
            "toolkit": toolkit(),
        }
    return {
        "provider": "composio",
        "configured": False,
        "source": "none",
        "tool": email_tool(),
        "toolkit": toolkit(),
        "detail": (f"Set {MCP_URL_ENV} or {API_KEY_ENV} to send mail "
                   "through Composio."),
    }


def _http_post(url: str, headers: dict[str, str],
               payload: dict[str, Any], *,
               opener: Callable[..., Any] = _OPENER) -> tuple[str, Any, Optional[str]]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with opener(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", "replace")
            response_headers = getattr(response, "headers", None) or {}
            content_type = str(_header(response_headers, "Content-Type") or "")
            session_id = _header(response_headers, "Mcp-Session-Id")
    except urllib.error.HTTPError as exc:
        # Status and endpoint only. Provider error bodies can echo recipient
        # addresses or message text, and this string is persisted to the
        # outbox error column.
        raise ComposioError(
            f"Composio HTTP {exc.code} from {url.split('?')[0]}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ComposioError(f"Composio request failed: {exc}") from exc
    return raw, content_type, str(session_id) if session_id else None


def _header(headers: Any, name: str) -> Optional[str]:
    try:
        value = headers.get(name)
    except AttributeError:
        return None
    if value is None:
        for key, candidate in dict(headers).items():
            if str(key).lower() == name.lower():
                return candidate
    return value


def _decode_response(raw: str, content_type: str) -> list[dict[str, Any]]:
    """Return JSON-RPC messages from either JSON or SSE transport."""
    text = (raw or "").strip()
    if not text:
        return []
    messages: list[dict[str, Any]] = []
    if "text/event-stream" in content_type.lower() or text.startswith("data:"):
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[len("data:"):].strip()
            if not chunk or chunk == "[DONE]":
                continue
            try:
                messages.append(json.loads(chunk))
            except json.JSONDecodeError as exc:
                raise McpProtocolError(f"malformed SSE event: {exc}") from exc
        return messages
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError as exc:
        raise McpProtocolError(f"malformed JSON-RPC response: {exc}") from exc
    return decoded if isinstance(decoded, list) else [decoded]


def _pick(messages: list[dict[str, Any]], request_id: int) -> dict[str, Any]:
    for message in messages:
        if message.get("id") == request_id:
            return message
    if messages:
        return messages[-1]
    raise McpProtocolError("empty MCP response")


def _mcp_headers(url: str, headers: dict[str, str],
                 session_id: Optional[str]) -> dict[str, str]:
    merged = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **{str(k): str(v) for k, v in (headers or {}).items()},
    }
    if session_id:
        merged["Mcp-Session-Id"] = session_id
        merged["MCP-Protocol-Version"] = PROTOCOL_VERSION
    return merged


def _rpc(url: str, headers: dict[str, str], payload: dict[str, Any],
         *, session_id: Optional[str] = None,
         opener: Callable[..., Any] = _OPENER) -> tuple[dict[str, Any], Optional[str]]:
    raw, content_type, returned_session = _http_post(
        url, _mcp_headers(url, headers, session_id), payload, opener=opener)
    messages = _decode_response(raw, content_type)
    message = _pick(messages, int(payload.get("id") or 0))
    if message.get("error"):
        error = message["error"]
        raise McpProtocolError(
            f"MCP error {error.get('code')}: {error.get('message')}")
    return message.get("result") or {}, returned_session


def create_session(*, tools: Optional[list[str]] = None,
                   user_id: Optional[str] = None,
                   opener: Callable[..., Any] = _OPENER) -> dict[str, Any]:
    """Create a toolkit-scoped Composio session and return its MCP config."""
    api_key = _env(API_KEY_ENV)
    if not api_key:
        raise ComposioNotConfigured(
            f"No {MCP_URL_ENV} and no {API_KEY_ENV} configured")
    enabled = list(tools) if tools else tools_enabled()
    payload = {
        "user_id": user_id or _env(USER_ID_ENV) or DEFAULT_USER_ID,
        "toolkits": {"enable": [toolkit()]},
        "tools": {toolkit(): {"enable": enabled}},
        "mcp": True,
    }
    raw, _content_type, _session = _http_post(
        f"{api_base()}/tool_router/session",
        {"Content-Type": "application/json", "x-api-key": api_key},
        payload, opener=opener)
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise McpProtocolError(f"malformed session response: {exc}") from exc
    mcp = decoded.get("mcp") or {}
    url = str(mcp.get("url") or "").strip()
    if not url:
        raise McpProtocolError(
            "Composio session response did not contain mcp.url")
    headers = mcp.get("headers") or {"x-api-key": api_key}
    return {
        "url": url,
        "headers": dict(headers),
        "source": "api_key_session",
        "user_id": payload["user_id"],
        "tools": enabled,
    }


def session_config(*, opener: Callable[..., Any] = _OPENER,
                   use_cache: bool = True,
                   tools: Optional[list[str]] = None,
                   user_id: Optional[str] = None) -> dict[str, Any]:
    """Return ``{url, headers, source, user_id, tools}`` for the MCP endpoint.

    ``tools``/``user_id`` select a session; leaving them out preserves the
    original single-tenant send behaviour.
    """
    enabled = list(tools) if tools else tools_enabled()
    tenant = user_id or _env(USER_ID_ENV) or DEFAULT_USER_ID
    explicit = _env(MCP_URL_ENV)
    if explicit:
        headers: dict[str, Any] = {}
        raw_headers = _env(MCP_HEADERS_ENV)
        if raw_headers:
            try:
                headers = json.loads(raw_headers)
            except json.JSONDecodeError as exc:
                raise ComposioNotConfigured(
                    f"{MCP_HEADERS_ENV} is not valid JSON") from exc
        if not headers and _env(API_KEY_ENV):
            headers = {"x-api-key": _env(API_KEY_ENV)}
        # The server decides its own tool list; report what was requested.
        return {
            "url": explicit,
            "headers": headers,
            "source": "mcp_url",
            "user_id": tenant,
            "tools": enabled,
        }

    if not _env(API_KEY_ENV):
        raise ComposioNotConfigured(
            f"Set {MCP_URL_ENV} or {API_KEY_ENV} to send mail through Composio")

    import time
    now = time.time()
    key = (tenant, tuple(enabled))
    if use_cache:
        with _LOCK:
            cached = _CACHE.get(key)
            if cached and cached["expires_at"] > now:
                return dict(cached["session"])
    created = create_session(tools=enabled, user_id=tenant, opener=opener)
    if use_cache:
        with _LOCK:
            _CACHE[key] = {
                "session": created,
                "expires_at": now + SESSION_TTL_SECONDS,
            }
    return created


def call_tool(tool: str, arguments: dict[str, Any], *,
              session: Optional[dict[str, Any]] = None,
              opener: Callable[..., Any] = _OPENER) -> Any:
    """Run one MCP tool call and return its decoded payload."""
    config = session or session_config(opener=opener)
    url = str(config["url"])
    headers = dict(config.get("headers") or {})

    initialize, session_id = _rpc(url, headers, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "alchemist", "version": "1.0"},
        },
    }, opener=opener)

    # Notify readiness. Servers may answer 202 with an empty body.
    try:
        _rpc(url, headers, {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }, session_id=session_id, opener=opener)
    except ComposioError:
        # A notification has no id and needs no result; some servers answer
        # 202/204 with no JSON body at all.
        pass

    result, _ = _rpc(url, headers, {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }, session_id=session_id, opener=opener)

    if result.get("isError"):
        raise McpProtocolError(_text_of(result) or f"{tool} failed")

    decoded = _decode_tool_payload(result)
    if isinstance(decoded, dict) and decoded.get("successful") is False:
        raise McpProtocolError(
            str(decoded.get("error") or f"{tool} reported failure"))
    return decoded


def list_tools(*, session: Optional[dict[str, Any]] = None,
               opener: Callable[..., Any] = _OPENER) -> list[str]:
    """Return the tool names the configured MCP session actually exposes.

    Discovery beats hardcoding: Composio renames toolkit actions between
    versions, and a session only exposes what the connected account allows.
    """
    config = session or session_config(opener=opener)
    url = str(config["url"])
    headers = dict(config.get("headers") or {})

    _initialize, session_id = _rpc(url, headers, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "alchemist", "version": "1.0"},
        },
    }, opener=opener)
    try:
        _rpc(url, headers, {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }, session_id=session_id, opener=opener)
    except ComposioError:
        pass
    result, _ = _rpc(url, headers, {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }, session_id=session_id, opener=opener)

    entries = result.get("tools") or []
    names: list[str] = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("name"):
            names.append(str(entry["name"]))
    return names


def _text_of(result: dict[str, Any]) -> str:
    parts = [str(item.get("text") or "")
             for item in (result.get("content") or [])
             if isinstance(item, dict) and item.get("type") == "text"]
    return "\n".join(part for part in parts if part).strip()


def _decode_tool_payload(result: dict[str, Any]) -> Any:
    text = _text_of(result)
    if not text:
        return result
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"text": text}


def _find_message_id(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("messageId", "message_id", "id"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        for nested in value.values():
            found = _find_message_id(nested)
            if found:
                return found
        return ""
    if isinstance(value, list):
        for item in value:
            found = _find_message_id(item)
            if found:
                return found
    return ""


def send_email(payload: dict[str, Any], *,
               session: Optional[dict[str, Any]] = None,
               opener: Callable[..., Any] = _OPENER) -> dict[str, Any]:
    """Send one already-approved email through the Composio Gmail tool."""
    recipient = str(payload.get("to") or "").strip()
    if not recipient:
        raise ComposioError("email has no recipient")
    arguments: dict[str, Any] = {
        "recipient_email": recipient,
        "subject": str(payload.get("subject") or "(no subject)"),
        "body": str(payload.get("body") or ""),
        "is_html": bool(payload.get("is_html")),
    }
    sender = str(payload.get("from_email") or _env(FROM_EMAIL_ENV)).strip()
    if sender:
        arguments["from_email"] = sender
    extra = payload.get("extra_recipients") or []
    if extra:
        arguments["extra_recipients"] = [str(v) for v in extra]

    tool = email_tool()
    result = call_tool(tool, arguments, session=session, opener=opener)
    return {
        "table": "composioGmail",
        "channel": "email",
        "provider": "composio",
        "tool": tool,
        "to": [recipient],
        "subject": arguments["subject"],
        "message_id": _find_message_id(result),
        "provider_response": result,
        "idempotent": False,
        "simulated": False,
    }
