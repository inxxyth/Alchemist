"""Alan connectors — the tenant-scoped, read/draft-first boundary.

Protocol plus Gmail, WhatsApp Business Cloud and Calendar seams. Day 1 ships
the shape, the fixture path and the guardrails, not the OAuth dance:

- ``read`` and ``draft`` are allowed from Alan;
- ``send`` requires an ``approval_id`` and an already-approved action. It is
  reachable only from the approval/outbox path, never from a chat or voice
  turn, and in Day 1 it raises rather than performs I/O;
- every call is scoped by ``school_id``. A fixture for one school is invisible
  to another, and a cross-tenant read raises;
- tokens are referenced by environment-variable *name*; no token is read,
  logged, stored or returned by this module;
- WhatsApp inbound webhooks are normalised into a deduplicated event after the
  HMAC signature is verified.

No live credential exists yet, so each connector reports ``BLOCKED`` with the
exact missing input and serves a synthetic fixture instead. That is the
recorded Day 1 decision, not a silent fallback.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol, Sequence

import composio_mcp
import pii_guard

from . import constants

FIXTURE_DIR = Path(
    os.environ.get("MSOE_ALAN_CONNECTOR_FIXTURES", "fixtures/alan/connectors")
)


class ConnectorError(ValueError):
    """The connector cannot answer without inventing data or breaking a rule."""


class ConnectorNotConfigured(ConnectorError):
    """No credential/vault entry exists for this school and connector."""

    def __init__(self, connector: str, env_name: str):
        self.connector = connector
        self.env_name = env_name
        super().__init__(
            f"BLOCKED: {connector} sandbox credentials missing ({env_name}); "
            "fixture path in use"
        )


class ConnectorApprovalRequired(ConnectorError):
    """A send was attempted without the human approval identifier."""


# A school id is used as a filename segment. Only this shape may reach a path,
# so `../` traversal is refused before any filesystem call.
_SCHOOL_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")


def safe_school_id(school_id: str) -> str:
    text = str(school_id or "")
    if not _SCHOOL_ID_RE.match(text):
        raise ConnectorError(
            "school_id must match \\A[A-Za-z0-9_-]{1,64}\\Z before it reaches a path"
        )
    return text


@dataclass(frozen=True)
class ConnectorQuery:
    """A read request.  ``limit`` is capped so a chat turn cannot pull the box."""

    query: str = ""
    labels: tuple[str, ...] = ()
    since: Optional[str] = None
    limit: int = 20

    def bounded_limit(self, cap: int = 50) -> int:
        return max(1, min(int(self.limit or 1), cap))


@dataclass(frozen=True)
class ConnectorItem:
    external_id: str
    summary: str
    occurred_at: str
    labels: tuple[str, ...] = ()
    # Never a raw phone number, EID or address: the connector scrubs before
    # the item reaches a model or a log.
    pii_scrubbed: bool = True


@dataclass(frozen=True)
class ConnectorResult:
    connector: str
    school_id: str
    items: tuple[ConnectorItem, ...]
    fetched_at: str
    source: str  # "fixture" | "live"
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "connector": self.connector,
            "school_id": self.school_id,
            "source": self.source,
            "fetched_at": self.fetched_at,
            "items": [
                {
                    "external_id": item.external_id,
                    "summary": item.summary,
                    "occurred_at": item.occurred_at,
                    "labels": list(item.labels),
                    "pii_scrubbed": item.pii_scrubbed,
                }
                for item in self.items
            ],
            "evidence": dict(self.evidence),
        }


@dataclass(frozen=True)
class ConnectorDraft:
    to: tuple[str, ...]
    subject: str
    body: str
    thread_id: Optional[str] = None


@dataclass(frozen=True)
class ConnectorDraftResult:
    connector: str
    school_id: str
    draft_id: str
    status: str = "DRAFT"
    note: str = "Draft only. Sending requires an approved action."


@dataclass(frozen=True)
class ConnectorEvent:
    connector: str
    school_id: str
    external_id: str
    event_type: str
    direction: str
    summary: str
    payload: Mapping[str, Any] = field(default_factory=dict)


class AlanConnector(Protocol):
    """The contract every connector implements (CONNECTORS-VOICE.md §3.2)."""

    id: str
    scopes: tuple[str, ...]

    # ``person_id`` is the authenticated staff member. A connector read is
    # scoped to that person's own connected account; it is never a school-wide
    # mailbox reader unless the caller is a service session.
    def health(self, school_id: str, *,
               person_id: Optional[str] = None,
               probe: bool = True) -> dict[str, Any]: ...

    def read(self, school_id: str, query: ConnectorQuery, *,
             person_id: Optional[str] = None) -> ConnectorResult: ...

    def draft(self, school_id: str, draft: ConnectorDraft, *,
              person_id: Optional[str] = None) -> ConnectorDraftResult: ...

    def send(self, school_id: str, payload: Mapping[str, Any], *,
             approval_id: str) -> dict[str, Any]: ...

    def handle_webhook(self, school_id: str, request: Mapping[str, Any], *,
                       app_secret: Optional[str] = None) -> ConnectorEvent: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fixture_path(connector: str, school_id: str) -> Path:
    return FIXTURE_DIR / connector / f"{safe_school_id(school_id)}.json"


def load_fixture(connector: str, school_id: str) -> dict[str, Any]:
    """Load a synthetic fixture.  A fixture is never shared across schools."""
    path = _fixture_path(connector, school_id)
    if not path.is_file():
        raise ConnectorNotConfigured(
            connector, constants.CONNECTOR_SECRET_ENVS.get(connector, f"MSOE_{connector.upper()}_TOKEN")
        )
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("connector") != connector:
        raise ConnectorError(
            f"fixture {path} is for {payload.get('connector')!r}, not {connector!r}"
        )
    if payload.get("school_id") != school_id:
        raise ConnectorError(
            f"fixture {path} is for {payload.get('school_id')!r}, not {school_id!r}"
        )
    return payload


class FixtureConnector:
    """Read/draft over a synthetic fixture file.  Never performs I/O outward."""

    id: str = "base"
    scopes: tuple[str, ...] = ()
    env_name: str = ""

    def __init__(self, fixture_dir: Optional[Path] = None):
        self._fixture_dir = fixture_dir or FIXTURE_DIR

    # -- health -------------------------------------------------------------
    def health(self, school_id: str, *,
               person_id: Optional[str] = None,
               probe: bool = True) -> dict[str, Any]:
        # Fixtures are synthetic and school-scoped; a live read is per person.
        safe_school_id(school_id)
        configured = bool(os.environ.get(self.env_name)) if self.env_name else False
        fixture = self._fixture_dir / self.id / f"{safe_school_id(school_id)}.json"
        return {
            "connector": self.id,
            "school_id": school_id,
            "status": "FIXTURE" if fixture.is_file() else "BLOCKED",
            "live_configured": configured,
            "env": self.env_name,
            "also_accepts": f"{composio_mcp.MCP_URL_ENV} (Composio MCP URL)",
            "scopes": list(self.scopes),
            "note": (
                "No Composio session configured; synthetic fixture in use. "
                f"Set {self.env_name} or {composio_mcp.MCP_URL_ENV} to read/draft live."
                if not configured
                else "Composio session present; fixture still selected in this build."
            ),
        }

    # -- read ---------------------------------------------------------------
    def read(self, school_id: str, query: ConnectorQuery, *,
             person_id: Optional[str] = None) -> ConnectorResult:
        payload = self._load(school_id)
        items = []
        redactions = 0
        for entry in payload.get("items", []):
            summary, count = pii_guard.redact_free_text(str(entry["summary"]))
            external_id, id_count = pii_guard.redact_free_text(str(entry["external_id"]))
            labels = []
            for label in entry.get("labels") or ():
                scrubbed_label, label_count = pii_guard.redact_free_text(str(label))
                labels.append(scrubbed_label)
                redactions += label_count
            redactions += count + id_count
            items.append(
                ConnectorItem(
                    external_id=external_id,
                    summary=summary,
                    occurred_at=str(entry["occurred_at"]),
                    labels=tuple(labels),
                    # Derived from scrubbing every string field above, never
                    # read from the fixture.
                    pii_scrubbed=True,
                )
            )
        needle = query.query.strip().lower()
        if needle:
            items = [
                item for item in items
                if needle in item.summary.lower()
                or any(needle in label.lower() for label in item.labels)
            ]
        items = items[: query.bounded_limit()]
        return ConnectorResult(
            connector=self.id,
            school_id=school_id,
            items=tuple(items),
            fetched_at=_now(),
            source="fixture",
            evidence={
                "row_count": len(items),
                "pii_redactions": redactions,
                "query_digest": hashlib.sha256(
                    json.dumps({"q": query.query, "labels": list(query.labels)},
                               sort_keys=True).encode("utf-8")
                ).hexdigest()[:16],
                "as_of": payload.get("as_of", ""),
            },
        )

    # -- draft --------------------------------------------------------------
    def draft(self, school_id: str, draft: ConnectorDraft, *,
              person_id: Optional[str] = None) -> ConnectorDraftResult:
        if not draft.to:
            raise ConnectorError("a draft needs at least one recipient")
        digest = hashlib.sha256(
            json.dumps(
                {"school": school_id, "to": list(draft.to), "subject": draft.subject,
                 "body": draft.body},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:12]
        return ConnectorDraftResult(
            connector=self.id,
            school_id=school_id,
            draft_id=f"draft-{digest}",
        )

    # -- send (unreachable on Day 1) ---------------------------------------
    def send(self, school_id: str, payload: Mapping[str, Any], *,
             approval_id: str) -> dict[str, Any]:
        if not approval_id:
            raise ConnectorApprovalRequired(
                "refusing to send without an approval_id; Alan cannot send"
            )
        # Even with an approval id, Day 1 has no transport wired into a
        # connector: the approval/outbox path owns the send.
        raise ConnectorError(
            "connector send is not wired on Day 1; the approved outbox path "
            "remains the only sender"
        )

    # -- webhook ------------------------------------------------------------
    def handle_webhook(self, school_id: str, request: Mapping[str, Any]) -> ConnectorEvent:
        raise ConnectorNotConfigured(self.id, self.env_name)

    # -- internals ----------------------------------------------------------
    def _load(self, school_id: str) -> dict[str, Any]:
        path = self._fixture_dir / self.id / f"{safe_school_id(school_id)}.json"
        if not path.is_file():
            raise ConnectorNotConfigured(self.id, self.env_name)
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("school_id") != school_id:
            raise ConnectorError("fixture tenant does not match the caller")
        if payload.get("connector") != self.id:
            raise ConnectorError("fixture connector does not match the adapter")
        return payload


class GmailConnector(FixtureConnector):
    id = "gmail"
    env_name = constants.CONNECTOR_SECRET_ENVS["gmail"]
    # Draft-only default: gmail.send is never requested here.
    scopes = ("gmail.readonly", "gmail.compose")


class CalendarConnector(FixtureConnector):
    id = "calendar"
    env_name = constants.CONNECTOR_SECRET_ENVS["calendar"]
    scopes = ("calendar.readonly",)


def verify_whatsapp_signature(
    body: bytes,
    signature_header: str,
    *,
    app_secret: Optional[str] = None,
) -> bool:
    """Verify Meta's ``X-Hub-Signature-256`` over the exact request body.

    The secret comes from ``MSOE_WHATSAPP_APP_SECRET``. A missing secret is a
    refusal, never a bypass: an unverified webhook must not reach Alan.
    """
    secret = (app_secret if app_secret is not None
              else os.environ.get(constants.CONNECTOR_SECRET_ENVS["whatsapp"], ""))
    if not secret:
        raise ConnectorNotConfigured(
            "whatsapp", constants.CONNECTOR_SECRET_ENVS["whatsapp"]
        )
    if not isinstance(signature_header, str) or not signature_header.startswith("sha256="):
        return False
    provided = signature_header.split("=", 1)[1].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", provided):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    # Compare bytes: compare_digest(str, str) raises TypeError on non-ASCII.
    return hmac.compare_digest(expected.encode("ascii"), provided.encode("ascii"))


class WhatsAppConnector(FixtureConnector):
    """Inbound webhook normalisation + draft.  No unofficial bridge, no send."""

    id = "whatsapp"
    env_name = constants.CONNECTOR_SECRET_ENVS["whatsapp"]
    scopes = ("whatsapp_business_messaging",)

    def handle_webhook(self, school_id: str, request: Mapping[str, Any], *,
                       app_secret: Optional[str] = None) -> ConnectorEvent:
        """Normalise one inbound message after verifying its signature.

        ``request`` must carry the exact raw request bytes under ``body`` and
        the ``X-Hub-Signature-256`` header under ``signature``.  There is no
        unsigned path: a missing signature, a re-serialised dict body or a bad
        digest is refused before the payload is parsed.

        ``app_secret`` lets the caller pass the secret the receiving route
        already trusts (ALAN-1 Day 15 reuses the existing verified webhook
        rather than adding a second one).  Omitted, the connector env is used.
        """
        safe_school_id(school_id)
        raw = request.get("body")
        if not isinstance(raw, (bytes, bytearray)):
            raise ConnectorError(
                "webhook body must be the exact raw request bytes, not a parsed mapping"
            )
        body = bytes(raw)
        signature = request.get("signature")
        if not signature:
            raise ConnectorError("webhook signature missing; unsigned webhooks are refused")
        if not verify_whatsapp_signature(body, str(signature),
                                         app_secret=app_secret):
            raise ConnectorError("webhook signature verification failed")
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError("webhook body is not valid JSON") from exc

        try:
            entry = payload["entry"][0]
            change = entry["changes"][0]["value"]
            message = change["messages"][0]
        except (KeyError, IndexError, TypeError) as exc:
            raise ConnectorError("unrecognised WhatsApp webhook shape") from exc

        external_id = str(message.get("id") or "")
        if not external_id:
            raise ConnectorError("webhook message has no id")
        # Deliberately do not surface the sender number: a normalised event is
        # tenant-scoped evidence, not a contact record.
        text, redactions = pii_guard.redact_free_text(
            str(message.get("text", {}).get("body", ""))
        )
        text = text[:280]
        return ConnectorEvent(
            connector=self.id,
            school_id=school_id,
            external_id=external_id,
            event_type="message",
            direction="inbound",
            summary=text or f"{message.get('type', 'unknown')} message",
            payload={
                "type": message.get("type"),
                "pii_scrubbed": True,
                "pii_redactions": redactions,
            },
        )




# ---------------------------------------------------------------------------
# Composio-backed connectors (read + draft only)
#
# With Composio the school's Google account is connected inside Composio; this
# process never sees a Google token. It holds a Composio session (MCP URL or API
# key) and a per-tenant Composio user id, and it calls whichever toolkit tools
# that session exposes. Tool names are discovered with ``tools/list`` instead of
# being hardcoded, because Composio renames actions between versions and a
# session only exposes what the connected account allows.
# ---------------------------------------------------------------------------

CONNECT_URL_ENVS: dict[str, str] = {
    "gmail": "MSOE_COMPOSIO_CONNECT_URL_GMAIL",
    "calendar": "MSOE_COMPOSIO_CONNECT_URL_CALENDAR",
}


class ComposioTransport:
    """Thin seam over ``composio_mcp`` so tests can inject a fake transport."""

    def __init__(self, session: Optional[Mapping[str, Any]] = None):
        self._session = dict(session) if session else None

    def status(self) -> dict[str, Any]:
        return composio_mcp.status()

    def list_tools(self) -> list[str]:
        return composio_mcp.list_tools(session=self._session)

    def call(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        return composio_mcp.call_tool(tool, dict(arguments), session=self._session)


def _validate_person(person_id: Optional[str]) -> Optional[str]:
    """Bound the person identifier before it becomes a Composio user segment.

    It never reaches a filesystem path; this check is about identity hygiene
    (non-empty, printable, bounded), not traversal.
    """
    if person_id is None:
        return None
    text = str(person_id)
    if not text or len(text) > 128 or any(ord(ch) < 32 for ch in text):
        raise ConnectorError("person_id must be 1..128 printable characters")
    return text


def _pick_tool(available: Sequence[str], hints: Sequence[str]) -> str:
    """Pick the first available tool matching the hints, in priority order."""
    lowered = {name.lower(): name for name in available}
    for hint in hints:
        needle = hint.lower()
        for name, original in lowered.items():
            if needle in name:
                return original
    raise ConnectorError(
        "none of the requested tools is enabled on this Composio session; "
        f"looked for {list(hints)}, session exposes {sorted(available)[:12]}"
    )


def _walk_lists(value: Any, depth: int = 0) -> list[dict[str, Any]]:
    """Find the first list of records in an unknown provider payload."""
    if depth > 6:
        return []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, Mapping):
        preferred = (
            "messages", "events", "items", "data", "results", "response_data",
            "entries", "threads",
        )
        for key in preferred:
            if key in value:
                found = _walk_lists(value[key], depth + 1)
                if found:
                    return found
        for nested in value.values():
            found = _walk_lists(nested, depth + 1)
            if found:
                return found
    return []


def _field(record: Mapping[str, Any], names: Sequence[str]) -> str:
    for name in names:
        value = record.get(name)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _composio_item(record: Mapping[str, Any]) -> tuple[ConnectorItem, int]:
    summary = _field(record, ("snippet", "subject", "summary", "description", "title"))
    external_id = _field(record, ("messageId", "message_id", "id", "threadId", "event_id"))
    occurred_at = _field(
        record, ("internalDate", "date", "occurred_at", "start", "start_time", "updated")
    )
    labels = record.get("labelIds") or record.get("labels") or ()
    if isinstance(labels, str):
        labels = (labels,)
    scrubbed_labels: list[str] = []
    redactions = 0
    summary, count = pii_guard.redact_free_text(summary)
    external_id, id_count = pii_guard.redact_free_text(external_id)
    redactions += count + id_count
    for label in labels:
        scrubbed_label, label_count = pii_guard.redact_free_text(str(label))
        scrubbed_labels.append(scrubbed_label)
        redactions += label_count
    return (
        ConnectorItem(
            external_id=external_id,
            summary=summary,
            occurred_at=occurred_at,
            labels=tuple(scrubbed_labels),
            pii_scrubbed=True,
        ),
        redactions,
    )


class ComposioConnector:
    """Read/draft over a Composio MCP session.  Never sends, never stores a token."""

    id: str = "composio"
    toolkit: str = "gmail"
    scopes: tuple[str, ...] = ()
    read_tool_hints: tuple[str, ...] = ()
    draft_tool_hints: tuple[str, ...] = ()

    def __init__(
        self,
        transport_factory: Optional[Any] = None,
        *,
        session: Optional[Mapping[str, Any]] = None,
    ):
        self._factory = transport_factory or self._default_factory
        self._injected = session
        self._transports: dict[tuple[str, str], ComposioTransport] = {}

    def _default_factory(self, school_id: str,
                         person_id: Optional[str]) -> ComposioTransport:
        session = self._injected or composio_mcp.session_config(
            user_id=composio_mcp.user_id_for(school_id, person_id)
        )
        return ComposioTransport(session=session)

    def transport(self, school_id: str,
                  person_id: Optional[str] = None) -> ComposioTransport:
        safe_school_id(school_id)
        person = _validate_person(person_id)
        key = (school_id, person or "")
        if key not in self._transports:
            self._transports[key] = self._factory(school_id, person)
        return self._transports[key]

    # -- health -------------------------------------------------------------
    def health(self, school_id: str, *, person_id: Optional[str] = None,
               probe: bool = True) -> dict[str, Any]:
        safe_school_id(school_id)
        person = _validate_person(person_id)
        status = self.transport(school_id, person).status()
        base = {
            "connector": self.id,
            "school_id": school_id,
            "provider": "composio",
            "toolkit": self.toolkit,
            "live_configured": bool(status.get("configured")),
            "env": f"{composio_mcp.MCP_URL_ENV} or {composio_mcp.API_KEY_ENV}",
            "scopes": list(self.scopes),
        }
        if not status.get("configured"):
            return {
                **base,
                "status": "BLOCKED",
                "note": "Set a Composio MCP URL or API key; fixtures remain the fallback.",
            }
        if not probe:
            return {**base, "status": "CONFIGURED"}
        try:
            names = self.transport(school_id, person).list_tools()
        except Exception as exc:  # discovery failure is reported, never swallowed
            return {**base, "status": "ERROR", "detail": str(exc)[:200]}
        return {
            **base,
            "status": "PROVEN",
            "tool_count": len(names),
            "has_read_tool": any(
                hint.lower() in name.lower() for hint in self.read_tool_hints
                for name in names
            ),
            "has_draft_tool": any(
                hint.lower() in name.lower() for hint in self.draft_tool_hints
                for name in names
            ),
        }

    # -- read ---------------------------------------------------------------
    def _read_arguments(self, query: ConnectorQuery) -> dict[str, Any]:
        return {"query": query.query, "max_results": query.bounded_limit()}

    def read(self, school_id: str, query: ConnectorQuery, *,
             person_id: Optional[str] = None) -> ConnectorResult:
        person = _validate_person(person_id)
        transport = self.transport(school_id, person)
        tool = _pick_tool(transport.list_tools(), self.read_tool_hints)
        raw = transport.call(tool, self._read_arguments(query))
        records = _walk_lists(raw)[: query.bounded_limit()]
        items: list[ConnectorItem] = []
        redactions = 0
        for record in records:
            item, count = _composio_item(record)
            items.append(item)
            redactions += count
        return ConnectorResult(
            connector=self.id,
            school_id=school_id,
            items=tuple(items),
            fetched_at=_now(),
            source="composio",
            evidence={
                "row_count": len(items),
                "pii_redactions": redactions,
                "query_digest": hashlib.sha256(
                    json.dumps({"q": query.query, "labels": list(query.labels)},
                               sort_keys=True).encode("utf-8")
                ).hexdigest()[:16],
                "tool": tool,
                "as_of": _now(),
                # The person is referenced by a short digest, never by id:
                # evidence is not a staff directory.
                "actor_ref": (
                    hashlib.sha256(person.encode("utf-8")).hexdigest()[:12]
                    if person else ""
                ),
            },
        )

    # -- draft --------------------------------------------------------------
    def draft(self, school_id: str, draft: ConnectorDraft, *,
              person_id: Optional[str] = None) -> ConnectorDraftResult:
        if not draft.to:
            raise ConnectorError("a draft needs at least one recipient")
        # The draft lands in the caller's own mailbox: the per-person session
        # must be derived exactly like read() does (previously person_id was
        # accepted but silently dropped, yielding a school-level session).
        person = _validate_person(person_id)
        transport = self.transport(school_id, person)
        tool = _pick_tool(transport.list_tools(), self.draft_tool_hints)
        arguments: dict[str, Any] = {
            "recipient_email": draft.to[0],
            "subject": draft.subject,
            "body": draft.body,
        }
        if len(draft.to) > 1:
            # Mirror composio_mcp.send_email: extra recipients are explicit,
            # never silently dropped after the first.
            arguments["extra_recipients"] = list(draft.to[1:])
        result = transport.call(tool, arguments)
        digest = hashlib.sha256(
            json.dumps(
                {"school": school_id, "to": list(draft.to), "subject": draft.subject},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:12]
        draft_id = _field(result, ("draftId", "draft_id", "id")) if isinstance(result, Mapping) else ""
        return ConnectorDraftResult(
            connector=self.id,
            school_id=school_id,
            draft_id=draft_id or f"draft-{digest}",
            status="DRAFT",
            note="Draft created in the school's mailbox. Alan cannot send it.",
        )

    # -- send (unreachable) -------------------------------------------------
    def send(self, school_id: str, payload: Mapping[str, Any], *,
             approval_id: str) -> dict[str, Any]:
        if not approval_id:
            raise ConnectorApprovalRequired(
                "refusing to send without an approval_id; Alan cannot send"
            )
        raise ConnectorError(
            "Composio connector send is not reachable from Alan; the approved "
            "outbox path remains the only sender"
        )

    def handle_webhook(self, school_id: str, request: Mapping[str, Any]) -> ConnectorEvent:
        raise ConnectorError(f"{self.id} is not a webhook connector")


class ComposioGmailConnector(ComposioConnector):
    id = "gmail"
    toolkit = "gmail"
    scopes = ("gmail.readonly", "gmail.compose")
    read_tool_hints = ("FETCH_EMAILS", "SEARCH_EMAILS", "LIST_EMAILS", "FETCH_MESSAGES")
    draft_tool_hints = ("CREATE_EMAIL_DRAFT", "CREATE_DRAFT", "COMPOSE_EMAIL")


class ComposioCalendarConnector(ComposioConnector):
    id = "calendar"
    toolkit = "googlecalendar"
    scopes = ("calendar.readonly",)
    read_tool_hints = ("EVENTS_LIST", "LIST_EVENTS", "FIND_EVENT", "GET_EVENTS")
    draft_tool_hints = ()

    def _read_arguments(self, query: ConnectorQuery) -> dict[str, Any]:
        arguments: dict[str, Any] = {"max_results": query.bounded_limit()}
        if query.since:
            arguments["time_min"] = query.since
        return arguments

    def draft(self, school_id: str, draft: ConnectorDraft, *,
              person_id: Optional[str] = None) -> ConnectorDraftResult:
        raise ConnectorError("calendar has no draft path; event creation needs approval")


def connect_url(connector: str) -> dict[str, Any]:
    """Return the Composio OAuth link for a toolkit, or the manual steps.

    The real link is minted by Composio per school/user and is short-lived, so
    it is never committed.  ``*_CONNECT_URL_*`` lets an operator paste the link
    the Composio dashboard produced; otherwise the steps are returned.
    """
    key = str(connector or "").lower()
    env_name = CONNECT_URL_ENVS.get(key)
    if not env_name:
        raise ConnectorError(f"no Composio connect link for connector {connector!r}")
    url = os.environ.get(env_name, "").strip()
    if url.startswith("https://"):
        return {
            "connector": key,
            "status": "LINK",
            "url": url,
            "source": env_name,
            "note": "Open the link, consent with the school's Google account, then re-check health.",
        }
    return {
        "connector": key,
        "status": "MANUAL",
        "url": None,
        "source": "composio_dashboard",
        "steps": [
            "Open the school's Composio project.",
            "Add (or open) the toolkit connection for this connector.",
            "Copy the OAuth URL Composio shows and send it to the school account holder.",
            "After consent, the same session's tools/list exposes the read tools.",
            f"Optionally set {env_name} to the link to surface it here.",
        ],
        "note": "No URL is hardcoded: the link is per-school and short-lived.",
    }


def connector_registry(
    fixture_dir: Optional[Path] = None,
    *,
    use_composio: Optional[bool] = None,
) -> dict[str, Any]:
    """Every connector Alan knows.

    With a Composio session configured, Gmail and Calendar read/draft through
    Composio and the fixtures become the fallback. ``whatsapp`` stays on the
    fixture path until its app secret exists. ``m365``/``drive`` stay
    unimplemented.
    """
    if use_composio is None:
        use_composio = composio_mcp.configured()
    if use_composio:
        return {
            "gmail": ComposioGmailConnector(),
            "whatsapp": WhatsAppConnector(fixture_dir),
            "calendar": ComposioCalendarConnector(),
        }
    return {
        "gmail": GmailConnector(fixture_dir),
        "whatsapp": WhatsAppConnector(fixture_dir),
        "calendar": CalendarConnector(fixture_dir),
    }


def connector_health(school_id: str,
                     person_id: Optional[str] = None) -> dict[str, Any]:
    return {
        name: connector.health(school_id, person_id=person_id)
        for name, connector in connector_registry().items()
    }


__all__ = [
    "AlanConnector",
    "CalendarConnector",
    "ConnectorApprovalRequired",
    "ConnectorDraft",
    "ConnectorDraftResult",
    "ConnectorError",
    "ConnectorEvent",
    "ConnectorItem",
    "ConnectorNotConfigured",
    "ConnectorQuery",
    "ConnectorResult",
    "ComposioCalendarConnector",
    "ComposioConnector",
    "ComposioGmailConnector",
    "ComposioTransport",
    "FixtureConnector",
    "connect_url",
    "GmailConnector",
    "WhatsAppConnector",
    "connector_health",
    "connector_registry",
    "load_fixture",
    "verify_whatsapp_signature",
]
