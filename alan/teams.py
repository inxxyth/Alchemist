"""ALAN-1 Day 16 — Microsoft Teams via Composio, read + staged messages.

The day has three parts, and only one of them can leave the instance:

``read``
    Channels and channel messages, per staff member, over the person's own
    Composio session.  With no session the connector serves a synthetic fixture
    and reports ``FIXTURE`` with the exact missing input — the Day 14 pattern,
    not a silent fallback.  Every string is PII-scrubbed before it leaves.

``stage``
    A message draft is shown with its channel, body and evidence, and staging
    creates **exactly one** ``PENDING_HUMAN_APPROVAL`` ``SEND_TEAMS_MESSAGE``
    row and **zero** outbox rows.  Alan never sends from a chat turn, a read
    handler or a card.

``send``
    Reachable only from ``_dispatch_side_effect`` after the human click, with
    the approval id, through the replay-safe outbox.  It refuses without an
    approval id and refuses when the staging person's Teams account is no
    longer active; ``force`` cannot bypass either.  Scope split (plan §2,
    Phase I1): the read surface declares read scopes only; the send scope is
    exercised solely by ``ComposioTeamsConnector.send`` behind
    :func:`deliver_message`, whose sole caller is the approved dispatch in
    ``main.py``.

Deliberately absent: any inbound listener, any ``@mention`` subscription, any
live meeting join, any recording, and any Azure application.  Composio supplies
the OAuth app; the school's tenant admin consents once
(``CONNECTORS-VOICE.md`` §3.1).  The meeting brief reads the calendar and the
pending approvals only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional

import audit_log
import composio_mcp
import pii_guard

from . import connector_accounts
from . import connectors
from .chat_service import _one, _rows

TEAMS_CONNECTOR = "teams"
TEAMS_ACTION = "SEND_TEAMS_MESSAGE"
TEAMS_CATEGORY = "WRITE"

#: The Composio toolkit that exposes Teams read/send actions.
TEAMS_TOOLKIT = "microsoft_teams"

#: Read surface (plan §2, Phase I1): every read path — channels, messages and
#: the health/manifest ``scopes`` claims on both connector classes — declares
#: ONLY these.  No send permission is requested by any read path.  No
#: Chat.ReadWrite.All, no online-meetings scope: Alan does not join or record
#: meetings on Day 16.
TEAMS_READ_SCOPES: tuple[str, ...] = (
    "ChannelMessage.Read.All",
    "Team.ReadBasic.All",
)

#: The single send permission, kept apart from the read surface.  Referenced
#: only via ``ComposioTeamsConnector.send_scopes`` by that send helper, which
#: is reachable solely through :func:`deliver_message` in the approved
#: dispatch (``main.py``'s ``_dispatch_teams_message`` is its sole caller).
TEAMS_SEND_SCOPES: tuple[str, ...] = ("ChannelMessage.Send",)

#: Backwards-compatible alias: a connector's declared ``scopes`` are the READ
#: scopes.  The full set this module ever needs is
#: ``TEAMS_READ_SCOPES + TEAMS_SEND_SCOPES``, never requested together.
TEAMS_SCOPES = TEAMS_READ_SCOPES

MAX_MESSAGES = 20
MAX_CHANNELS = 20
BODY_MAX = 2000

#: Day 17: a shared transcript is bounded, scrubbed and never stored.
MAX_TRANSCRIPT_CHARS = 20000
MAX_PROPOSALS = 25
PROPOSAL_CHARS = 240

#: A staged body is echoed back to the UI truncated; the full body is only in
#: the approval payload the human is about to approve.
PREVIEW_CHARS = 280


class TeamsError(ValueError):
    """A typed refusal. ``code`` is what the API, tests and audit assert on."""

    def __init__(self, code: str, message: str, **detail: Any):
        self.code = code
        self.message = message
        self.detail = detail
        super().__init__(f"{code}: {message}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _clean_person(person_id: Optional[str]) -> str:
    return connector_accounts._clean_person(person_id)


def _truncate(body: str) -> str:
    if len(body) <= PREVIEW_CHARS:
        return body
    return body[: PREVIEW_CHARS - 1] + "\u2026"


# ---------------------------------------------------------------------------
# Connector
# ---------------------------------------------------------------------------

class FixtureTeamsConnector(connectors.FixtureConnector):
    """Read over the synthetic Teams fixture.  Never sends, never joins."""

    id = TEAMS_CONNECTOR
    env_name = connectors.constants.CONNECTOR_SECRET_ENVS.get(
        TEAMS_CONNECTOR, "COMPOSIO_API_KEY")
    scopes = TEAMS_READ_SCOPES

    def channels(self, school_id: str, *,
                 person_id: Optional[str] = None) -> list[dict[str, Any]]:
        payload = self._load(school_id)
        return [
            {
                "channel_id": _text(row.get("channel_id")),
                "name": _text(row.get("name")),
                "description": _text(row.get("description")),
                "members": int(row.get("members") or 0),
            }
            for row in (payload.get("channels") or [])
            if _text(row.get("channel_id"))
        ][:MAX_CHANNELS]

    def messages(self, school_id: str, channel_id: str, *,
                 person_id: Optional[str] = None,
                 limit: int = 5) -> connectors.ConnectorResult:
        query = connectors.ConnectorQuery(limit=limit)
        result = self.read(school_id, query, person_id=person_id)
        wanted = _text(channel_id)
        items = tuple(
            item for item in result.items
            if not wanted or wanted in item.labels
        )[: query.bounded_limit(MAX_MESSAGES)]
        return connectors.ConnectorResult(
            connector=self.id,
            school_id=school_id,
            items=items,
            fetched_at=result.fetched_at,
            source=result.source,
            evidence={**dict(result.evidence), "row_count": len(items),
                      "channel_ref": hashlib.sha256(
                          wanted.encode("utf-8")).hexdigest()[:12] if wanted else ""},
        )

    def handle_webhook(self, school_id: str, request: Mapping[str, Any], *,
                       app_secret: Optional[str] = None):
        # No inbound Teams listener exists on Day 16, by design.
        raise TeamsError(
            "NO_INBOUND_TEAMS",
            "Teams is read + staged-send only; there is no inbound listener.",
        )


class ComposioTeamsConnector(connectors.ComposioConnector):
    """Read/draft over a Composio Teams session.  ``send`` needs an approval.

    Declared ``scopes`` are the read scopes only; ``send_scopes`` is separate
    and is exercised solely by :meth:`send` behind the approved dispatch.
    """

    id = TEAMS_CONNECTOR
    toolkit = TEAMS_TOOLKIT
    scopes = TEAMS_READ_SCOPES
    send_scopes = TEAMS_SEND_SCOPES
    read_tool_hints = ("LIST_CHANNELS", "GET_CHANNELS", "LIST_CHANNEL_MESSAGES",
                       "GET_CHANNEL_MESSAGES", "FETCH_MESSAGES")
    draft_tool_hints = ()

    channel_tool_hints = ("LIST_CHANNELS", "GET_CHANNELS", "TEAMS_LIST_CHANNELS")
    message_tool_hints = ("LIST_CHANNEL_MESSAGES", "GET_CHANNEL_MESSAGES",
                          "FETCH_MESSAGES")
    send_tool_hints = ("SEND_CHANNEL_MESSAGE", "POST_CHANNEL_MESSAGE",
                       "CREATE_CHANNEL_MESSAGE")

    def channels(self, school_id: str, *,
                 person_id: Optional[str] = None) -> list[dict[str, Any]]:
        transport = self.transport(school_id, _clean_person(person_id))
        tool = connectors._pick_tool(transport.list_tools(), self.channel_tool_hints)
        raw = transport.call(tool, {"max_results": MAX_CHANNELS})
        rows: list[dict[str, Any]] = []
        for record in connectors._walk_lists(raw)[:MAX_CHANNELS]:
            channel_id = connectors._field(
                record, ("channelId", "channel_id", "id"))
            if not channel_id:
                continue
            name, _ = pii_guard.redact_free_text(
                connectors._field(record, ("displayName", "name",
                                           "description", "summary")))
            rows.append({
                "channel_id": pii_guard.redact_free_text(channel_id)[0],
                "name": name,
                "description": pii_guard.redact_free_text(
                    connectors._field(record, ("description", "summary")))[0],
                "members": 0,
            })
        return rows

    def messages(self, school_id: str, channel_id: str, *,
                 person_id: Optional[str] = None,
                 limit: int = 5) -> connectors.ConnectorResult:
        transport = self.transport(school_id, _clean_person(person_id))
        tool = connectors._pick_tool(transport.list_tools(), self.message_tool_hints)
        raw = transport.call(tool, {
            "channel_id": _text(channel_id),
            "max_results": max(1, min(int(limit or 5), MAX_MESSAGES)),
        })
        items: list[connectors.ConnectorItem] = []
        redactions = 0
        for record in connectors._walk_lists(raw)[: max(1, min(limit, MAX_MESSAGES))]:
            item, count = connectors._composio_item(record)
            items.append(item)
            redactions += count
        return connectors.ConnectorResult(
            connector=self.id,
            school_id=school_id,
            items=tuple(items),
            fetched_at=_now(),
            source="composio",
            evidence={"row_count": len(items), "pii_redactions": redactions,
                      "tool": tool, "as_of": _now()},
        )

    def send(self, school_id: str, payload: Mapping[str, Any], *,
             approval_id: str) -> dict[str, Any]:
        """Send one already-approved message.  Unreachable from Alan's UI.

        This helper is the only place the send scopes are exercised, and it
        is reachable solely via :func:`deliver_message` from the approved
        dispatch in ``main.py`` (``_dispatch_teams_message``) — never from a
        read path, a chat turn or a card.
        """
        if not _text(approval_id):
            raise connectors.ConnectorApprovalRequired(
                "refusing to send to Teams without an approval_id")
        person = _clean_person(payload.get("person_id"))
        transport = self.transport(school_id, person)
        tool = connectors._pick_tool(transport.list_tools(), self.send_tool_hints)
        result = transport.call(tool, {
            "channel_id": _text(payload.get("channel_id")),
            "body": _text(payload.get("body")),
            "content_type": "text",
        })
        message_id = ""
        if isinstance(result, Mapping):
            message_id = connectors._field(result, ("id", "messageId", "message_id"))
        return {
            "table": "teamsGraph",
            "channel": "teams",
            "message_id": message_id,
            "tool": tool,
            "scopes": list(self.send_scopes),
            "idempotent": False,
        }


def teams_connector(*, use_composio: Optional[bool] = None):
    """Teams read/draft over Composio when configured, fixture otherwise."""
    if use_composio is None:
        use_composio = composio_mcp.configured()
    if use_composio:
        return ComposioTeamsConnector()
    return FixtureTeamsConnector()


# ---------------------------------------------------------------------------
# Account + read
# ---------------------------------------------------------------------------

def account(school_id: str, person_id: Optional[str]) -> Optional[dict[str, Any]]:
    return connector_accounts.account_for(school_id, person_id, TEAMS_CONNECTOR)


def _require_account(school_id: str, person_id: Optional[str]) -> dict[str, Any]:
    """A Teams read/send needs this person's own active account."""
    row = account(school_id, person_id)
    if row is None:
        raise TeamsError(
            "NOT_CONNECTED",
            "Connect Microsoft Teams for this staff member; Alan never reads a "
            "school-wide tenant.",
        )
    if row.get("status") != "ACTIVE":
        raise TeamsError(
            str(row.get("status") or "REVOKED"),
            "This Teams account is not active; reconnect before reading or "
            "staging.",
        )
    return row


def health(school_id: str, person_id: Optional[str], *,
           probe: bool = False) -> dict[str, Any]:
    """Teams health, separate from Microsoft 365 mail (consent differs)."""
    person = _clean_person(person_id) if person_id else ""
    row = account(school_id, person)
    connector = teams_connector()
    base = {"connector": TEAMS_CONNECTOR, "label": "Microsoft Teams",
            "scopes": list(TEAMS_READ_SCOPES), "account": row}
    if row is None:
        return {**base, "status": "BLOCKED", "reason": "NOT_CONNECTED",
                "detail": "Connect Microsoft Teams for this staff member."}
    if row.get("status") != "ACTIVE":
        return {**base, "status": "BLOCKED", "reason": row.get("status"),
                "detail": "This Teams account is not active; reconnect to read."}
    try:
        live = connector.health(school_id, person_id=person, probe=probe)
    except Exception as exc:
        return {**base, "status": "ERROR", "reason": "HEALTH_CHECK_FAILED",
                "detail": str(exc)[:200]}
    return {
        **base,
        **{k: v for k, v in live.items()
           if k not in {"connector", "school_id", "scopes"}},
        "source": "composio" if live.get("provider") == "composio" else "fixture",
    }


def channels(school_id: str, person_id: Optional[str]) -> dict[str, Any]:
    """Channels this person can read.  Read-only; no channel is created."""
    _require_account(school_id, person_id)
    connector = teams_connector()
    try:
        rows = connector.channels(school_id, person_id=_clean_person(person_id))
    except connectors.ConnectorError as exc:
        raise TeamsError("TEAMS_BLOCKED", str(exc)[:300]) from exc
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "count": len(rows),
        "channels": rows[:MAX_CHANNELS],
        "source": "composio" if isinstance(connector, ComposioTeamsConnector)
                  else "fixture",
        "alan_can_write": False,
    }


def messages(school_id: str, person_id: Optional[str], channel_id: str,
             limit: int = 5) -> dict[str, Any]:
    """One channel's messages, PII-scrubbed, newest first from the provider."""
    _require_account(school_id, person_id)
    key = _text(channel_id)
    if not key:
        raise TeamsError("CHANNEL_REQUIRED", "a channel id is required")
    connector = teams_connector()
    try:
        result = connector.messages(
            school_id, key, person_id=_clean_person(person_id),
            limit=max(1, min(int(limit or 5), MAX_MESSAGES)),
        )
    except connectors.ConnectorError as exc:
        raise TeamsError("TEAMS_BLOCKED", str(exc)[:300]) from exc
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": result.fetched_at,
        "channel_id": key,
        "source": result.source,
        "count": len(result.items),
        "items": [
            {
                "external_id": item.external_id,
                "summary": item.summary,
                "occurred_at": item.occurred_at,
                "labels": list(item.labels),
                "pii_scrubbed": item.pii_scrubbed,
            }
            for item in result.items
        ],
        "evidence": dict(result.evidence),
        "alan_can_write": False,
    }


def channel_context(school_id: str, person_id: Optional[str], *,
                    channel_id: str, limit: int = 5) -> dict[str, Any]:
    """Recent channel messages, with their own status and as-of.

    This is the *channel* half of the meeting brief.  A missing account or a
    provider refusal is reported by name; it never becomes an empty channel.
    """
    key = _text(channel_id)
    if not key:
        raise TeamsError("CHANNEL_REQUIRED", "a channel id is required")
    capped = max(1, min(int(limit or 5), MAX_MESSAGES))
    try:
        _require_account(school_id, person_id)
        connector = teams_connector()
        result = connector.messages(
            school_id, key, person_id=_clean_person(person_id), limit=capped)
    except TeamsError as exc:
        return {
            "status": "BLOCKED",
            "school_id": school_id,
            "as_of": _now(),
            "channel_id": key,
            "reason": exc.code,
            "detail": exc.message,
            "count": 0,
            "items": [],
            "source": None,
            "alan_can_write": False,
        }
    except connectors.ConnectorError as exc:
        return {
            "status": "BLOCKED",
            "school_id": school_id,
            "as_of": _now(),
            "channel_id": key,
            "reason": "TEAMS_BLOCKED",
            "detail": str(exc)[:300],
            "count": 0,
            "items": [],
            "source": None,
            "alan_can_write": False,
        }
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": result.fetched_at,
        "channel_id": key,
        "source": result.source,
        "count": len(result.items),
        "items": [
            {
                "external_id": item.external_id,
                "summary": item.summary,
                "occurred_at": item.occurred_at,
                "labels": list(item.labels),
                "pii_scrubbed": item.pii_scrubbed,
            }
            for item in result.items
        ],
        "evidence": dict(result.evidence),
        "alan_can_write": False,
    }


# ---------------------------------------------------------------------------
# Draft + stage
# ---------------------------------------------------------------------------

def _clean_body(body: Any) -> str:
    text = str(body or "").strip()
    if not text:
        raise TeamsError("BODY_REQUIRED", "a message body is required")
    if len(text) > BODY_MAX:
        raise TeamsError(
            "BODY_TOO_LONG",
            f"the body is {len(text)} characters; the limit is {BODY_MAX}",
        )
    return text


def _scrub(body: str, school_id: str, actor: str) -> dict[str, Any]:
    return pii_guard.strip_pii_for_broadcast(
        body, school_id=str(school_id)[:64], actor=actor)


def draft(school_id: str, person_id: Optional[str], *, channel_id: str,
          body: str, actor: str = "alan_teams_draft") -> dict[str, Any]:
    """The staged-message preview.  Writes **zero** approval and outbox rows."""
    account_row = _require_account(school_id, person_id)
    key = _text(channel_id)
    if not key:
        raise TeamsError("CHANNEL_REQUIRED", "a channel id is required")
    text = _clean_body(body)
    scrubbed = _scrub(text, school_id, actor)
    return {
        "status": "DRAFT",
        "school_id": school_id,
        "as_of": _now(),
        "channel_id": key,
        "recipient_ref": account_row.get("account_ref"),
        "body": scrubbed["sanitized_text"],
        "redaction_count": scrubbed["redaction_count"],
        "redacted_types": scrubbed["redacted_types"],
        "content_type": "text",
        "nothing_sent": True,
        "requires_approval": True,
        "writes": {"approvals": 0, "outbox": 0},
        "alan_can_write": False,
    }


def stage(school_id: str, person_id: Optional[str], *, approval_store: Any,
          channel_id: str, body: str, actor: str,
          channel_name: str = "") -> dict[str, Any]:
    """Stage exactly one ``SEND_TEAMS_MESSAGE``; write no outbox row."""
    account_row = _require_account(school_id, person_id)
    key = _text(channel_id)
    if not key:
        raise TeamsError("CHANNEL_REQUIRED", "a channel id is required")
    text = _clean_body(body)
    scrubbed = _scrub(text, school_id, actor)
    sanitized = scrubbed["sanitized_text"]

    payload = {
        "school_id": str(school_id)[:64],
        "channel": "teams",
        "channel_id": key,
        "channel_name": _text(channel_name),
        "body": sanitized,
        "content_type": "text",
        "person_id": _clean_person(person_id),
        "account_ref": account_row.get("account_ref"),
        "nothing_sent": True,
        "redaction_count": scrubbed["redaction_count"],
        "source": "alan_teams",
        "basis": {
            "source": "Staged Teams message — human approval required",
            "connector": TEAMS_CONNECTOR,
            "channel_id": key,
            "account_ref": account_row.get("account_ref"),
            "redaction_count": scrubbed["redaction_count"],
        },
    }
    reason = (
        f"Staged message for {_text(channel_name) or key} in Microsoft Teams. "
        "Rendered and recorded only; nothing sent until a human approves."
    )
    approval_id = approval_store.stage(
        TEAMS_ACTION, TEAMS_CATEGORY, reason, payload, created_by=actor)
    _audit("teams.message.stage", "STAGED", school_id, actor, {
        "approval_id": approval_id,
        "channel_ref": hashlib.sha256(key.encode("utf-8")).hexdigest()[:12],
        "redaction_count": scrubbed["redaction_count"],
        "approvals_written": 1,
        "outbox_written": 0,
    }, event=audit_log.EVENT_APPROVAL)
    return {
        "status": "STAGED",
        "school_id": school_id,
        "approval_id": approval_id,
        "action": TEAMS_ACTION,
        "channel_id": key,
        "channel_name": _text(channel_name),
        "body_preview": _truncate(sanitized),
        "nothing_sent": True,
        "writes": {"approvals": 1, "outbox": 0},
        "alan_can_write": False,
    }


def staged(school_id: str, limit: int = 5) -> dict[str, Any]:
    """Pending Teams approvals, without a person id or a channel secret."""
    rows = _rows(
        """
        SELECT action_id, status, created_at, payload
        FROM approval_actions
        WHERE school_id = %s AND action = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (str(school_id)[:64], TEAMS_ACTION, max(1, min(int(limit or 5), 20))),
    )
    items = []
    pending = 0
    for row in rows:
        payload = row.get("payload") or {}
        if isinstance(payload, str):  # pragma: no cover - driver returns jsonb
            payload = json.loads(payload)
        status = str(row.get("status") or "")
        if status == "PENDING_HUMAN_APPROVAL":
            pending += 1
        items.append({
            "approval_id": str(row.get("action_id")),
            "status": status,
            "channel_name": _text(payload.get("channel_name")),
            "body_preview": _truncate(_text(payload.get("body"))),
            "created_at": _iso(row.get("created_at")),
            "nothing_sent": status == "PENDING_HUMAN_APPROVAL",
        })
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "count": len(items),
        "pending": pending,
        "items": items,
        "alan_can_write": False,
    }


# ---------------------------------------------------------------------------
# Approved send (sole caller: main.py _dispatch_teams_message)
# ---------------------------------------------------------------------------

def deliver_message(payload: Mapping[str, Any], *, approval_id: str) -> dict[str, Any]:
    """Send one approved Teams message.

    ``approval_id`` is mandatory: this is the only outbound Teams path, so it
    must refuse to run outside an approved side effect.  The staging person's
    account must still be active — a revoked consent is a refusal, not a retry.

    Sole caller: ``main.py``'s ``_dispatch_teams_message`` (approved execute
    through the replay-safe outbox).  No read path, chat turn or UI handler
    calls this, and the send scope is exercised only inside
    ``ComposioTeamsConnector.send`` below that gate.
    """
    if not _text(approval_id):
        raise TeamsError(
            "UNAPPROVED_SEND",
            "outbound Teams refused: no approval id (zero unapproved sends)")
    school_id = str(payload.get("school_id") or "")[:64]
    person_id = payload.get("person_id")
    _require_account(school_id, person_id)
    connector = teams_connector()
    if isinstance(connector, FixtureTeamsConnector):
        # The fixture path records the send rather than touching a tenant.
        return {
            "table": "teamsGraph",
            "channel": "teams",
            "message_id": f"fixture-{hashlib.sha256(approval_id.encode()).hexdigest()[:12]}",
            "tool": None,
            "source": "fixture",
            "idempotent": False,
        }
    return connector.send(school_id, payload, approval_id=approval_id)


# ---------------------------------------------------------------------------
# Meeting brief (calendar evidence only; no join, no recording)
# ---------------------------------------------------------------------------

def meeting_brief(school_id: str, person_id: Optional[str], *,
                  day: Optional[str] = None, channel_id: Optional[str] = None,
                  limit: int = 5) -> dict[str, Any]:
    """A read-only brief that cites **calendar and channel** evidence.

    Day 16 read the calendar only.  Day 17 adds the channel half, so the brief
    says where every line came from and how fresh it is.  A missing account or a
    provider refusal is reported by name; it never becomes an empty agenda.

    Still absent: any live join, any recording, any transcript of the meeting
    itself.  The transcript Alan can read is the one the organiser shares with
    :func:`notes_from_transcript`.
    """
    target = _text(day)
    try:
        when = date.fromisoformat(target) if target else \
            datetime.now(timezone.utc).astimezone(
                timezone(timedelta(hours=4))).date()
    except ValueError as exc:
        raise TeamsError("BAD_DAY", "day must be an ISO date") from exc

    capped = max(1, min(int(limit or 5), 10))

    # -- calendar half ------------------------------------------------------
    events: list[dict[str, Any]] = []
    calendar_account = connector_accounts.account_for(
        school_id, person_id, "calendar")
    if calendar_account and calendar_account.get("status") == "ACTIVE":
        try:
            result = connectors.connector_registry()["calendar"].read(
                school_id,
                connectors.ConnectorQuery(since=f"{when.isoformat()}T00:00:00",
                                          limit=capped),
                person_id=_clean_person(person_id),
            )
            calendar_source = {"status": "OK", "source": result.source,
                               "as_of": result.fetched_at}
            events = [
                {
                    "external_id": item.external_id,
                    "summary": item.summary,
                    "occurred_at": item.occurred_at,
                    "labels": list(item.labels),
                }
                for item in result.items
                if str(item.occurred_at)[:10] in {"", when.isoformat()}
            ][:capped]
        except connectors.ConnectorError as exc:
            calendar_source = {"status": "BLOCKED",
                               "reason": str(exc)[:200]}
    else:
        calendar_source = {
            "status": "BLOCKED",
            "reason": "NOT_CONNECTED",
            "detail": "Connect Google Calendar to read this person's events.",
        }

    # -- channel half -------------------------------------------------------
    channel_rows: list[dict[str, Any]] = []
    channel_source: dict[str, Any] = {"status": "BLOCKED",
                                      "reason": "NOT_CONNECTED",
                                      "detail": "Connect Microsoft Teams to read a channel."}
    try:
        _require_account(school_id, person_id)
        connector = teams_connector()
        channel_rows = connector.channels(
            school_id, person_id=_clean_person(person_id))[:MAX_CHANNELS]
        channel_source = {
            "status": "OK",
            "source": "composio" if isinstance(connector, ComposioTeamsConnector)
                      else "fixture",
            "as_of": _now(),
        }
    except TeamsError as exc:
        channel_source = {"status": "BLOCKED", "reason": exc.code,
                          "detail": exc.message}
    except connectors.ConnectorError as exc:
        channel_source = {"status": "BLOCKED", "reason": "TEAMS_BLOCKED",
                          "detail": str(exc)[:200]}

    chosen = _text(channel_id) or (
        _text(channel_rows[0].get("channel_id")) if channel_rows else "")
    if chosen:
        context = channel_context(school_id, person_id,
                                  channel_id=chosen, limit=capped)
    else:
        # Distinguish "the account is not connected" from "the account is fine
        # but exposes no channel": the first is a reason, the second is empty.
        blocked = channel_source.get("status") != "OK"
        context = {
            "status": "BLOCKED" if blocked else "NO_CHANNEL",
            "school_id": school_id,
            "as_of": _now(),
            "channel_id": "",
            "reason": channel_source.get("reason") or "NO_CHANNEL",
            "detail": channel_source.get("detail")
                      or "No Teams channel is readable for this person.",
            "count": 0,
            "items": [],
            "source": None,
            "alan_can_write": False,
        }

    agenda = [
        {"title": str(event.get("summary") or ""),
         "at": str(event.get("occurred_at") or ""),
         "source": "calendar",
         "as_of": calendar_source.get("as_of")}
        for event in events
    ]
    evidence = [
        {"kind": "calendar",
         "status": calendar_source.get("status"),
         "source": calendar_source.get("source") or calendar_source.get("reason"),
         "as_of": calendar_source.get("as_of"),
         "count": len(events)},
        {"kind": "channel",
         "status": context.get("status"),
         "source": context.get("source") or context.get("reason"),
         "as_of": context.get("as_of"),
         "count": int(context.get("count") or 0),
         "channel_id": chosen},
    ]

    related = _rows(
        """
        SELECT action_id, action, created_at
        FROM approval_actions
        WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'
        ORDER BY created_at DESC
        LIMIT 5
        """,
        (str(school_id)[:64],),
    )
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "day": when.isoformat(),
        "calendar": calendar_source,
        "events": events,
        "event_count": len(events),
        "channels": channel_rows,
        "channel_source": channel_source,
        "channel_context": context,
        "agenda": agenda,
        # The calendar read in this build does not expose an attendee list;
        # naming that is better than inventing names.
        "attendees": [],
        "attendees_note": (
            "The calendar read does not expose an attendee list in this build."
        ),
        "evidence": evidence,
        "cites_calendar_and_channel": True,
        "related_approvals": [
            {"approval_id": str(row.get("action_id")),
             "action": str(row.get("action")),
             "created_at": _iso(row.get("created_at"))}
            for row in related
        ],
        "live_join": False,
        "recording": False,
        "transcript": None,
        "alan_can_write": False,
    }


# ---------------------------------------------------------------------------
# Notes from a shared transcript (proposals only — never assignments)
# ---------------------------------------------------------------------------

#: Explicit markers only.  A line that does not carry one is not an action, so
#: the parser never guesses an owner, a deadline or a task.
_ACTION_MARKERS: tuple[str, ...] = (
    "action:", "todo:", "to do:", "follow up", "follow-up", "next step",
    "will send", "will prepare", "will update", "will share", "will check",
    "assigned to", "owner:",
)
_DECISION_MARKERS: tuple[str, ...] = (
    "decision:", "agreed", "decided", "approved", "signed off", "signed-off",
)

_OWNER_RE = re.compile(r"(?:owner|assigned to)\s*[:\-]\s*([^,;.]{2,60})",
                       re.IGNORECASE)
_DUE_RE = re.compile(r"(?:by|due|before)\s+([A-Za-z0-9][A-Za-z0-9 ,/\-]{2,30})",
                     re.IGNORECASE)


def _clean_transcript(transcript: Any) -> str:
    text = str(transcript or "").strip()
    if not text:
        raise TeamsError("TRANSCRIPT_REQUIRED",
                         "a shared transcript is required")
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise TeamsError(
            "TRANSCRIPT_TOO_LONG",
            f"the transcript is {len(text)} characters; the limit is "
            f"{MAX_TRANSCRIPT_CHARS}",
        )
    return text


def _strip_bullet(line: str) -> str:
    return re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", str(line or "")).strip()


def notes_from_transcript(school_id: str, person_id: Optional[str], *,
                          transcript: Any,
                          channel_id: Optional[str] = None,
                          actor: str = "alan_teams_notes") -> dict[str, Any]:
    """Extract proposals from a transcript the organiser shares.

    Three rules, in order:

    1. **Proposals, never assignments.**  Every item carries
       ``assignment: False``; an owner is only ever a ``owner_hint`` copied from
       an explicit ``owner:``/``assigned to`` phrase in the text.
    2. **No invention.**  A line without an explicit action or decision marker
       is not turned into one.  No owners, deadlines or tasks are guessed.
    3. **Nothing is stored or written.**  The transcript is scrubbed, parsed and
       returned; it is not persisted, and zero approval and zero outbox rows are
       created.  A follow-up is staged later through ``POST
       /api/v1/plugin/teams/stage``, by the human.

    Deterministic: no model is called, so ``MSOE_LLM_EXTERNAL=off`` is the same
    code path.
    """
    sid = str(school_id or "")[:64]
    text = _clean_transcript(transcript)
    scrubbed = pii_guard.strip_pii_for_broadcast(
        text, school_id=sid, actor=actor)
    sanitized = scrubbed["sanitized_text"]

    proposals: list[dict[str, Any]] = []
    participants = 0
    for line_no, raw_line in enumerate(sanitized.splitlines(), start=1):
        line = _strip_bullet(raw_line)
        if not line:
            continue
        lowered = line.lower()
        # "Name: text" is a speaker line, not a proposal; count it and move on.
        if re.match(r"^[^:]{1,40}:\s", line) and not any(
                lowered.startswith(marker)
                for marker in _ACTION_MARKERS + _DECISION_MARKERS):
            participants += 1
            continue
        kind = ""
        if any(lowered.startswith(marker) or marker in lowered[:40]
               for marker in _DECISION_MARKERS):
            kind = "DECISION"
        elif any(lowered.startswith(marker) or marker in lowered[:40]
                 for marker in _ACTION_MARKERS):
            kind = "ACTION"
        if not kind:
            continue
        body = line[:PROPOSAL_CHARS]
        owner_hint = ""
        match = _OWNER_RE.search(body)
        if match:
            owner_hint = match.group(1).strip()[:60]
        due_hint = ""
        match = _DUE_RE.search(body)
        if match:
            due_hint = match.group(1).strip()[:40]
        proposals.append({
            "kind": kind,
            "text": body,
            "source": f"transcript:{line_no}",
            "owner_hint": owner_hint,
            "due_hint": due_hint,
            # The contract of the day: a proposal is never an assignment.
            "assignment": False,
        })
        if len(proposals) >= MAX_PROPOSALS:
            break

    action_count = sum(1 for item in proposals if item["kind"] == "ACTION")
    decision_count = sum(1 for item in proposals if item["kind"] == "DECISION")
    suggested = ""
    if proposals:
        lines = [f"- {item['text']}" for item in proposals[:10]]
        suggested = "Follow-up from the shared transcript:\n" + "\n".join(lines)

    status = "OK" if proposals else "NO_ACTIONS"
    _audit("teams.notes.parse", status, sid, actor, {
        "proposals": len(proposals),
        "actions": action_count,
        "decisions": decision_count,
        "redaction_count": scrubbed["redaction_count"],
        "approvals_written": 0,
        "outbox_written": 0,
        "assignments_created": 0,
    })
    return {
        "status": status,
        "school_id": sid,
        "as_of": _now(),
        "channel_id": _text(channel_id),
        "proposal_count": len(proposals),
        "action_count": action_count,
        "decision_count": decision_count,
        "participant_lines": participants,
        "proposals": proposals,
        "suggested_followup": suggested,
        "assignments_created": 0,
        "assignments_are_proposals_only": True,
        "redaction_count": scrubbed["redaction_count"],
        "redacted_types": scrubbed["redacted_types"],
        "detail": (
            "No action or decision line was found; nothing was proposed."
            if not proposals else
            f"{len(proposals)} proposal(s) extracted from the shared transcript."
        ),
        "transcript_stored": False,
        "live_join": False,
        "recording": False,
        "writes": {"approvals": 0, "outbox": 0},
        "alan_can_write": False,
    }


def _audit(action: str, outcome: str, school_id: str, actor: str,
           detail: Mapping[str, Any], *,
           event: str = audit_log.EVENT_SYNC) -> None:
    audit_log.record(event, action=action, outcome=outcome, actor=actor,
                     school_id=school_id, detail=dict(detail))


def overview(school_id: str, person_id: Optional[str]) -> dict[str, Any]:
    """The read-only Teams card payload: health, staged and the brief."""
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "connector": TEAMS_CONNECTOR,
        "health": health(school_id, person_id, probe=False),
        "staged": staged(school_id),
        "brief": meeting_brief(school_id, person_id),
        "inbound_listener": False,
        "azure_app": False,
        "alan_can_write": False,
    }


__all__ = [
    "BODY_MAX",
    "ComposioTeamsConnector",
    "FixtureTeamsConnector",
    "TEAMS_ACTION",
    "TEAMS_CONNECTOR",
    "TEAMS_READ_SCOPES",
    "TEAMS_SCOPES",
    "TEAMS_SEND_SCOPES",
    "TEAMS_TOOLKIT",
    "TeamsError",
    "account",
    "channels",
    "deliver_message",
    "draft",
    "health",
    "meeting_brief",
    "channel_context",
    "messages",
    "notes_from_transcript",
    "overview",
    "stage",
    "staged",
    "teams_connector",
]
