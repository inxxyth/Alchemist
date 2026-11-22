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
    longer active; ``force`` cannot bypass either.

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

#: Least privilege.  No Chat.ReadWrite.All, no online-meetings scope: Alan does
#: not join or record meetings on Day 16.
TEAMS_SCOPES: tuple[str, ...] = (
    "ChannelMessage.Read.All",
    "ChannelMessage.Send",
    "Team.ReadBasic.All",
)

MAX_MESSAGES = 20
MAX_CHANNELS = 20
BODY_MAX = 2000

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
    scopes = TEAMS_SCOPES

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
    """Read/draft over a Composio Teams session.  ``send`` needs an approval."""

    id = TEAMS_CONNECTOR
    toolkit = TEAMS_TOOLKIT
    scopes = TEAMS_SCOPES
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
        """Send one already-approved message.  Unreachable from Alan's UI."""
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
            "scopes": list(TEAMS_SCOPES), "account": row}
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
        TEAMS_ACTION, TEAMS_CATEGORY, reason, payload)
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
# Approved send (called only from _dispatch_side_effect)
# ---------------------------------------------------------------------------

def deliver_message(payload: Mapping[str, Any], *, approval_id: str) -> dict[str, Any]:
    """Send one approved Teams message.

    ``approval_id`` is mandatory: this is the only outbound Teams path, so it
    must refuse to run outside an approved side effect.  The staging person's
    account must still be active — a revoked consent is a refusal, not a retry.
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
                  day: Optional[str] = None,
                  limit: int = 5) -> dict[str, Any]:
    """A read-only brief from the calendar, plus related pending approvals.

    No channel context on Day 16 (that is Day 17), no live join, no recording,
    no transcript.  Every line carries its source and as-of.
    """
    target = _text(day)
    try:
        when = date.fromisoformat(target) if target else \
            datetime.now(timezone.utc).astimezone(
                timezone(timedelta(hours=4))).date()
    except ValueError as exc:
        raise TeamsError("BAD_DAY", "day must be an ISO date") from exc

    events: list[dict[str, Any]] = []
    calendar_source: dict[str, Any] = {"status": "BLOCKED",
                                       "reason": "NOT_CONNECTED"}
    calendar_account = connector_accounts.account_for(
        school_id, person_id, "calendar")
    if calendar_account and calendar_account.get("status") == "ACTIVE":
        try:
            result = connectors.connector_registry()["calendar"].read(
                school_id,
                connectors.ConnectorQuery(since=f"{when.isoformat()}T00:00:00",
                                          limit=max(1, min(limit, 10))),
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
            ][:limit]
        except connectors.ConnectorError as exc:
            calendar_source = {"status": "BLOCKED",
                               "reason": str(exc)[:200]}
    else:
        calendar_source = {
            "status": "BLOCKED",
            "reason": "NOT_CONNECTED",
            "detail": "Connect Google Calendar to read this person's events.",
        }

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
    "TEAMS_SCOPES",
    "TEAMS_TOOLKIT",
    "TeamsError",
    "account",
    "channels",
    "deliver_message",
    "draft",
    "health",
    "meeting_brief",
    "messages",
    "overview",
    "stage",
    "staged",
    "teams_connector",
]
