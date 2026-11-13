"""ALAN-1.1 — Composio-backed read/draft connectors.

No network and no real credential: a fake transport stands in for the MCP
session. The tests pin the properties that matter — tenant-scoped sessions,
discovery instead of hardcoded tool names, PII scrubbing, a draft that never
sends, and no token ever returned.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

import pytest

import composio_mcp
from alan import connectors

GMAIL_TOOLS = ["GMAIL_FETCH_EMAILS", "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL_SEND_EMAIL"]
CALENDAR_TOOLS = ["GOOGLECALENDAR_EVENTS_LIST"]


class FakeTransport:
    def __init__(
        self,
        tools: list[str],
        results: Mapping[str, Any] | None = None,
        *,
        configured: bool = True,
        fail_list: bool = False,
    ):
        self.tools = list(tools)
        self.results = dict(results or {})
        self.configured = configured
        self.fail_list = fail_list
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def status(self) -> dict[str, Any]:
        return {"provider": "composio", "configured": self.configured,
                "source": "fake", "api_key": "must-not-leak"}

    def list_tools(self) -> list[str]:
        if self.fail_list:
            raise RuntimeError("session unavailable")
        return list(self.tools)

    def call(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        self.calls.append((tool, dict(arguments)))
        return self.results.get(tool, {})


def _gmail(transport: FakeTransport) -> connectors.ComposioGmailConnector:
    return connectors.ComposioGmailConnector(
        lambda school_id, person_id: transport, session={"url": "fake"}
    )


def test_read_discovers_the_tool_and_normalises_messages() -> None:
    transport = FakeTransport(
        GMAIL_TOOLS,
        {
            "GMAIL_FETCH_EMAILS": {
                "messages": [
                    {
                        "messageId": "msg-1",
                        "snippet": "Parent asks about the trip, call +971501234567",
                        "internalDate": "2026-11-13T08:00:00+04:00",
                        "labelIds": ["INBOX", "parent@example.test"],
                    },
                    {
                        "messageId": "msg-2",
                        "snippet": "Staff note about a room change",
                        "internalDate": "2026-11-13T09:00:00+04:00",
                        "labelIds": ["INBOX"],
                    },
                ]
            }
        },
    )
    result = _gmail(transport).read("default", connectors.ConnectorQuery(limit=10))
    assert transport.calls[0][0] == "GMAIL_FETCH_EMAILS"
    assert transport.calls[0][1]["max_results"] == 10
    assert result.source == "composio"
    assert result.connector == "gmail"
    assert len(result.items) == 2
    first = result.items[0]
    assert first.external_id == "msg-1"
    assert "+971501234567" not in first.summary
    assert "parent@example.test" not in first.labels
    assert "[REDACTED_PHONE]" in first.summary
    assert result.evidence["row_count"] == 2
    assert result.evidence["tool"] == "GMAIL_FETCH_EMAILS"
    assert result.evidence["pii_redactions"] >= 2


def test_read_respects_the_query_cap_and_empty_payload() -> None:
    transport = FakeTransport(GMAIL_TOOLS, {"GMAIL_FETCH_EMAILS": {"messages": []}})
    result = _gmail(transport).read("default", connectors.ConnectorQuery(limit=5))
    assert result.items == ()
    assert result.evidence["row_count"] == 0


def test_missing_read_tool_is_a_clear_refusal() -> None:
    transport = FakeTransport(["GMAIL_SEND_EMAIL"])
    with pytest.raises(connectors.ConnectorError) as excinfo:
        _gmail(transport).read("default", connectors.ConnectorQuery())
    assert "GMAIL_SEND_EMAIL" in str(excinfo.value)
    assert transport.calls == []


def test_draft_never_sends_and_returns_a_draft_id() -> None:
    transport = FakeTransport(
        GMAIL_TOOLS, {"GMAIL_CREATE_EMAIL_DRAFT": {"draftId": "r-123"}}
    )
    draft = _gmail(transport).draft(
        "default",
        connectors.ConnectorDraft(to=("synthetic-recipient",), subject="Synthetic", body="Body"),
    )
    assert transport.calls[0][0] == "GMAIL_CREATE_EMAIL_DRAFT"
    assert transport.calls[0][1]["recipient_email"] == "synthetic-recipient"
    assert draft.draft_id == "r-123"
    assert draft.status == "DRAFT"
    assert "cannot send" in draft.note


def test_send_is_unreachable() -> None:
    transport = FakeTransport(GMAIL_TOOLS)
    connector = _gmail(transport)
    with pytest.raises(connectors.ConnectorApprovalRequired):
        connector.send("default", {"body": "x"}, approval_id="")
    with pytest.raises(connectors.ConnectorError):
        connector.send("default", {"body": "x"}, approval_id="act-1")
    assert transport.calls == []


def test_session_is_per_tenant() -> None:
    seen: list[str] = []

    def factory(school_id: str, person_id: str | None) -> FakeTransport:
        seen.append((school_id, person_id))
        return FakeTransport(GMAIL_TOOLS, {"GMAIL_FETCH_EMAILS": {"messages": []}})

    connector = connectors.ComposioGmailConnector(factory, session={"url": "fake"})
    connector.read("school-a", connectors.ConnectorQuery())
    connector.read("school-b", connectors.ConnectorQuery())
    connector.read("school-a", connectors.ConnectorQuery())
    assert seen == [("school-a", None), ("school-b", None)]
    with pytest.raises(connectors.ConnectorError):
        connector.read("../escape", connectors.ConnectorQuery())


def test_health_reports_proven_blocked_and_error() -> None:
    proven = _gmail(FakeTransport(GMAIL_TOOLS, {"GMAIL_FETCH_EMAILS": {"messages": []}}))
    health = proven.health("default")
    assert health["status"] == "PROVEN"
    assert health["provider"] == "composio"
    assert health["has_read_tool"] is True
    assert health["has_draft_tool"] is True
    assert "must-not-leak" not in json.dumps(health)

    blocked = _gmail(FakeTransport([], configured=False))
    assert blocked.health("default")["status"] == "BLOCKED"

    broken = _gmail(FakeTransport(GMAIL_TOOLS, fail_list=True))
    error = broken.health("default")
    assert error["status"] == "ERROR"
    assert "session unavailable" in error["detail"]


def test_calendar_read_arguments_and_no_draft() -> None:
    transport = FakeTransport(
        CALENDAR_TOOLS,
        {"GOOGLECALENDAR_EVENTS_LIST": {"events": [{"id": "evt-1", "summary": "Synthetic briefing", "start": "2026-11-16T07:30:00+04:00"}]}},
    )
    connector = connectors.ComposioCalendarConnector(
        lambda school_id, person_id: transport, session={"url": "fake"}
    )
    result = connector.read(
        "default", connectors.ConnectorQuery(limit=3, since="2026-11-13T00:00:00Z")
    )
    assert transport.calls[0][0] == "GOOGLECALENDAR_EVENTS_LIST"
    assert transport.calls[0][1]["max_results"] == 3
    assert transport.calls[0][1]["time_min"] == "2026-11-13T00:00:00Z"
    assert result.items[0].external_id == "evt-1"
    with pytest.raises(connectors.ConnectorError):
        connector.draft("default", connectors.ConnectorDraft(to=("x",), subject="", body=""))


def test_registry_switches_to_composio_and_keeps_whatsapp_on_fixtures() -> None:
    fixtures = connectors.connector_registry(use_composio=False)
    assert isinstance(fixtures["gmail"], connectors.GmailConnector)
    assert isinstance(fixtures["calendar"], connectors.CalendarConnector)
    assert isinstance(fixtures["whatsapp"], connectors.WhatsAppConnector)

    live = connectors.connector_registry(use_composio=True)
    assert isinstance(live["gmail"], connectors.ComposioGmailConnector)
    assert isinstance(live["calendar"], connectors.ComposioCalendarConnector)
    assert isinstance(live["whatsapp"], connectors.WhatsAppConnector)


def test_each_staff_member_gets_their_own_session() -> None:
    seen: list[tuple[str, str | None]] = []

    def factory(school_id: str, person_id: str | None) -> FakeTransport:
        seen.append((school_id, person_id))
        return FakeTransport(GMAIL_TOOLS, {"GMAIL_FETCH_EMAILS": {"messages": []}})

    connector = connectors.ComposioGmailConnector(factory, session={"url": "fake"})
    connector.read("default", connectors.ConnectorQuery(), person_id="P-1042")
    connector.read("default", connectors.ConnectorQuery(), person_id="P-2001")
    connector.read("default", connectors.ConnectorQuery(), person_id="P-1042")
    assert seen == [
        ("default", "P-1042"),
        ("default", "P-2001"),
    ]


def test_person_id_is_bounded_and_never_lands_in_evidence() -> None:
    transport = FakeTransport(GMAIL_TOOLS, {"GMAIL_FETCH_EMAILS": {"messages": []}})
    connector = _gmail(transport)
    with pytest.raises(connectors.ConnectorError):
        connector.read("default", connectors.ConnectorQuery(), person_id="bad\x00id")
    result = connector.read("default", connectors.ConnectorQuery(), person_id="P-1042")
    blob = json.dumps(result.as_dict())
    assert "P-1042" not in blob
    assert result.evidence["actor_ref"] == hashlib.sha256(b"P-1042").hexdigest()[:12]


def test_service_session_falls_back_to_the_school_user() -> None:
    assert composio_mcp.user_id_for("default", "service") == "alchemist-default"
    assert composio_mcp.user_id_for("default", None) == "alchemist-default"
    assert composio_mcp.user_id_for("default", "P-1042") == "alchemist-default-P-1042"


def test_connect_url_is_manual_by_default_and_never_hardcoded(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_COMPOSIO_CONNECT_URL_GMAIL", raising=False)
    manual = connectors.connect_url("gmail")
    assert manual["status"] == "MANUAL"
    assert manual["url"] is None
    assert "composio_dashboard" == manual["source"]
    assert len(manual["steps"]) >= 3

    monkeypatch.setenv("MSOE_COMPOSIO_CONNECT_URL_GMAIL", "https://composio.example/link/abc")
    linked = connectors.connect_url("gmail")
    assert linked["status"] == "LINK"
    assert linked["url"].startswith("https://")

    with pytest.raises(connectors.ConnectorError):
        connectors.connect_url("whatsapp")


def test_composio_user_and_tools_are_per_tenant(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_COMPOSIO_USER_ID", raising=False)
    assert composio_mcp.user_id_for("default") == "alchemist-default"
    assert composio_mcp.user_id_for("School A!") == "alchemist-SchoolA"
    monkeypatch.setenv("MSOE_COMPOSIO_USER_ID", "single-tenant-user")
    assert composio_mcp.user_id_for("default") == "single-tenant-user"

    monkeypatch.delenv("MSOE_COMPOSIO_TOOLS", raising=False)
    assert composio_mcp.tools_enabled() == [composio_mcp.email_tool()]
    monkeypatch.setenv(
        "MSOE_COMPOSIO_TOOLS", "GMAIL_FETCH_EMAILS, GMAIL_CREATE_EMAIL_DRAFT"
    )
    assert composio_mcp.tools_enabled() == [
        "GMAIL_FETCH_EMAILS", "GMAIL_CREATE_EMAIL_DRAFT",
    ]


def test_session_cache_does_not_share_tenants(monkeypatch) -> None:
    monkeypatch.setenv("COMPOSIO_API_KEY", "test-key")
    monkeypatch.delenv("MSOE_COMPOSIO_MCP_URL", raising=False)
    monkeypatch.delenv("MSOE_COMPOSIO_USER_ID", raising=False)
    composio_mcp.reset_session_cache()
    created: list[tuple[str, tuple[str, ...]]] = []

    def fake_create_session(*, tools=None, user_id=None, opener=None):
        assert tools and user_id
        created.append((user_id, tuple(tools)))
        return {"url": f"https://mcp.example/{user_id}", "headers": {}, "user_id": user_id, "tools": tools}

    monkeypatch.setattr(composio_mcp, "create_session", fake_create_session)
    first = composio_mcp.session_config(tools=["GMAIL_FETCH_EMAILS"], user_id="alchemist-a")
    second = composio_mcp.session_config(tools=["GMAIL_FETCH_EMAILS"], user_id="alchemist-b")
    again = composio_mcp.session_config(tools=["GMAIL_FETCH_EMAILS"], user_id="alchemist-a")
    assert first["url"] != second["url"]
    assert again["url"] == first["url"]
    assert len(created) == 2
    composio_mcp.reset_session_cache()
