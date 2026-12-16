"""Phase 1 P1.7 — Policy MCP HTTP auth transport and publish hook."""

from __future__ import annotations

import copy

import pytest

from domain_engines.knowledge.policy_mcp import (
    PolicyAuthError,
    PolicyHttpTransport,
    PolicyMCPClient,
    PolicyPublishedEvent,
)
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF, generate


class FakeTransport:
    def __init__(self) -> None:
        self.response = None
        self.fail = False

    def fetch(self, document_id: str, *, timeout: float):
        if self.fail:
            raise TimeoutError("synthetic policy timeout")
        return copy.deepcopy(self.response)


def test_published_event_fires_only_on_new_revision_or_content():
    dataset = generate()
    rev1, rev2 = dataset.policy_fixtures[0], dataset.policy_fixtures[1]
    transport = FakeTransport()
    transport.response = rev1.transport_response()
    clock = Clock(AS_OF)
    events: list[PolicyPublishedEvent] = []
    client = PolicyMCPClient(
        transport,
        ttl_seconds=60,
        clock=clock,
        on_published=events.append,
    )
    client.get(rev1.document_id)
    assert len(events) == 1
    event = events[0]
    assert isinstance(event, PolicyPublishedEvent)
    assert event.event_type == "policy.published"
    assert event.document_id == rev1.document_id
    assert event.revision == "1.0"
    assert event.previous_snapshot_id is None
    assert event.content_hash

    # Cache hit does not re-publish.
    client.get(rev1.document_id)
    assert len(events) == 1

    # New revision publishes a second event with previous snapshot id.
    clock.advance(hours=2)
    transport.response = rev2.transport_response()
    client.get(rev1.document_id)
    assert len(events) == 2
    assert events[1].revision == "1.1"
    assert events[1].previous_snapshot_id == event.snapshot_id

    # Refetching the same revision after TTL does not emit a duplicate publish.
    clock.advance(hours=2)
    client.get(rev1.document_id)
    assert len(events) == 2


def test_http_transport_injects_bearer_auth_and_never_leaks_token():
    dataset = generate()
    rev1 = dataset.policy_fixtures[0]
    calls: list[dict] = []

    def fake_request(url: str, headers: dict[str, str], timeout: float):
        calls.append({"url": url, "headers": dict(headers), "timeout": timeout})
        return rev1.transport_response()

    transport = PolicyHttpTransport(
        base_url="https://policy.example.invalid/mcp",
        token_provider=lambda: "phase1-synthetic-bearer-token",
        request_json=fake_request,
    )
    assert "phase1-synthetic-bearer-token" not in repr(transport)
    raw = transport.fetch(rev1.document_id, timeout=4.0)
    assert raw is not None
    assert calls[0]["url"].startswith("https://policy.example.invalid/mcp/policies/")
    assert calls[0]["headers"]["Authorization"] == "Bearer phase1-synthetic-bearer-token"
    assert calls[0]["headers"]["Accept"] == "application/json"
    assert calls[0]["timeout"] == 4.0

    client = PolicyMCPClient(transport, clock=Clock(AS_OF))
    lookup = client.get(rev1.document_id)
    assert lookup.status == "live"
    assert lookup.snapshot is not None and lookup.snapshot.revision == "1.0"

    def failing_request(url, headers, timeout):
        raise RuntimeError("synthetic upstream failure")

    failing = PolicyHttpTransport(
        base_url="https://policy.example.invalid/mcp",
        token_provider=lambda: "phase1-synthetic-bearer-token",
        request_json=failing_request,
    )
    unavailable = PolicyMCPClient(failing, clock=Clock(AS_OF)).get(rev1.document_id)
    assert unavailable.status == "unavailable"
    assert unavailable.refusal is not None
    assert "phase1-synthetic-bearer-token" not in unavailable.refusal.message

    missing_token = PolicyHttpTransport(
        base_url="https://policy.example.invalid/mcp",
        token_provider=lambda: "",
        request_json=fake_request,
    )
    with pytest.raises(PolicyAuthError):
        missing_token.fetch(rev1.document_id, timeout=2.0)
