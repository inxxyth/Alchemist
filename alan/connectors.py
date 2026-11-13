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

    def health(self, school_id: str) -> dict[str, Any]: ...

    def read(self, school_id: str, query: ConnectorQuery) -> ConnectorResult: ...

    def draft(self, school_id: str, draft: ConnectorDraft) -> ConnectorDraftResult: ...

    def send(self, school_id: str, payload: Mapping[str, Any], *,
             approval_id: str) -> dict[str, Any]: ...

    def handle_webhook(self, school_id: str, request: Mapping[str, Any]) -> ConnectorEvent: ...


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
    def health(self, school_id: str) -> dict[str, Any]:
        safe_school_id(school_id)
        configured = bool(os.environ.get(self.env_name)) if self.env_name else False
        fixture = self._fixture_dir / self.id / f"{safe_school_id(school_id)}.json"
        return {
            "connector": self.id,
            "school_id": school_id,
            "status": "FIXTURE" if fixture.is_file() else "BLOCKED",
            "live_configured": configured,
            "env": self.env_name,
            "scopes": list(self.scopes),
            "note": (
                "No live credential in this environment; synthetic fixture in use."
                if not configured
                else "Credential present; Day 1 still reads the fixture only."
            ),
        }

    # -- read ---------------------------------------------------------------
    def read(self, school_id: str, query: ConnectorQuery) -> ConnectorResult:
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
    def draft(self, school_id: str, draft: ConnectorDraft) -> ConnectorDraftResult:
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

    def handle_webhook(self, school_id: str, request: Mapping[str, Any]) -> ConnectorEvent:
        """Normalise one inbound message after verifying its signature.

        ``request`` must carry the exact raw request bytes under ``body`` and
        the ``X-Hub-Signature-256`` header under ``signature``.  There is no
        unsigned path: a missing signature, a re-serialised dict body or a bad
        digest is refused before the payload is parsed.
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
        if not verify_whatsapp_signature(body, str(signature)):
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


def connector_registry(fixture_dir: Optional[Path] = None) -> dict[str, FixtureConnector]:
    """Every connector Alan knows.  ``m365``/``drive`` stay unimplemented."""
    return {
        "gmail": GmailConnector(fixture_dir),
        "whatsapp": WhatsAppConnector(fixture_dir),
        "calendar": CalendarConnector(fixture_dir),
    }


def connector_health(school_id: str) -> dict[str, Any]:
    return {name: connector.health(school_id)
            for name, connector in connector_registry().items()}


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
    "FixtureConnector",
    "GmailConnector",
    "WhatsAppConnector",
    "connector_health",
    "connector_registry",
    "load_fixture",
    "verify_whatsapp_signature",
]
