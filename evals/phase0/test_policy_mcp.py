"""P0.6 — live Policy MCP client and immutable snapshot cache."""

from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError

import pytest

from domain_engines.knowledge.policy_mcp import (
    PolicyMCPClient,
    PolicyValidationError,
    SnapshotStore,
    validate_policy_response,
)
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF, generate


class FakeTransport:
    def __init__(self) -> None:
        self.responses: dict[str, dict] = {}
        self.calls: list[tuple[str, float]] = []
        self.fail = False

    def fetch(self, document_id: str, *, timeout: float):
        self.calls.append((document_id, float(timeout)))
        if self.fail:
            raise TimeoutError("synthetic policy timeout")
        response = self.responses.get(document_id)
        return copy.deepcopy(response) if response is not None else None


def _fixtures():
    dataset = generate()
    return dataset, dataset.policy_fixtures[0], dataset.policy_fixtures[1]


def test_live_fetch_validation_snapshot_immutability_and_ttl_cache():
    _, rev1, rev2 = _fixtures()
    document_id = rev1.document_id
    transport = FakeTransport()
    transport.responses[document_id] = rev1.transport_response()
    store = SnapshotStore()
    clock = Clock(AS_OF)
    client = PolicyMCPClient(
        transport,
        store=store,
        ttl_seconds=3600,
        timeout_seconds=7.5,
        clock=clock,
    )

    lookup = client.get(document_id)
    assert lookup.status == "live"
    assert lookup.live is True and lookup.from_cache is False
    assert lookup.refusal is None and lookup.caveat is None
    assert lookup.as_of == AS_OF.isoformat()
    assert transport.calls == [(document_id, 7.5)]
    snapshot = lookup.snapshot
    assert snapshot is not None
    assert snapshot.source == "synthetic-policy-source"
    assert snapshot.revision == "1.0"
    assert snapshot.effective_date == "2025-09-01"
    assert snapshot.immutable is True
    assert snapshot.content_hash == rev1.content_hash
    assert [c.clause_id for c in snapshot.clauses] == ["C1", "C2"]
    assert len(store.history(document_id)) == 1
    assert len(store.snapshots()) == 1

    with pytest.raises(FrozenInstanceError):
        snapshot.revision = "9.9"  # type: ignore[misc]
    from dataclasses import replace

    with pytest.raises(PolicyValidationError):
        store.put(replace(snapshot, revision="tampered", content_hash="0" * 64))
    assert len(store.snapshots()) == 1

    # Fresh cache within TTL does not touch the transport.
    clock.advance(minutes=30)
    cached = client.get(document_id)
    assert cached.status == "cache_fresh"
    assert cached.live is False and cached.from_cache is True
    assert cached.snapshot == snapshot
    assert len(transport.calls) == 1

    answer = client.answer(document_id, "C1", now=clock.now)
    assert answer.available is True
    assert answer.clause is not None and answer.clause.clause_id == "C1"
    assert "SYNTHETIC TEST FIXTURE" in answer.clause.text
    assert answer.citation is not None
    assert answer.citation.source == "synthetic-policy-source"
    assert answer.citation.revision == "1.0"
    assert answer.citation.effective_date == "2025-09-01"
    assert answer.citation.document_id == document_id
    assert answer.citation.clause_id == "C1"
    assert answer.citation.snapshot_id == snapshot.snapshot_id
    assert answer.caveat is None

    unknown_clause = client.answer(document_id, "C999", now=clock.now)
    assert unknown_clause.available is False
    assert unknown_clause.citation is None and unknown_clause.clause is None
    assert unknown_clause.refusal is not None
    assert unknown_clause.refusal.code == "POLICY_NOT_FOUND"
    assert "POLICY_NOT_FOUND" not in unknown_clause.refusal.message
    assert unknown_clause.refusal.missing

    # Revision update creates a new immutable snapshot and keeps history.
    clock.advance(hours=2)
    transport.responses[document_id] = rev2.transport_response()
    updated = client.get(document_id)
    assert updated.status == "live"
    assert updated.snapshot is not None
    assert updated.snapshot.revision == "1.1"
    assert updated.snapshot.effective_date == "2026-09-01"
    assert updated.snapshot.snapshot_id != snapshot.snapshot_id
    history = store.history(document_id)
    assert [s.revision for s in history] == ["1.0", "1.1"]
    assert history[0].revision == "1.0"
    answer2 = client.answer(document_id, "C2", now=clock.now)
    assert answer2.citation is not None
    assert answer2.citation.revision == "1.1"
    assert answer2.citation.effective_date == "2026-09-01"


def test_outage_falls_back_to_last_known_snapshot_with_as_of_and_caveat():
    _, rev1, _ = _fixtures()
    document_id = rev1.document_id
    transport = FakeTransport()
    transport.responses[document_id] = rev1.transport_response()
    clock = Clock(AS_OF)
    client = PolicyMCPClient(transport, ttl_seconds=60, clock=clock)
    live = client.get(document_id)
    assert live.snapshot is not None
    snapshot = live.snapshot

    clock.advance(hours=2)
    transport.fail = True
    stale = client.get(document_id)
    assert stale.status == "cache_stale"
    assert stale.live is False and stale.from_cache is True
    assert stale.snapshot == snapshot
    assert stale.refusal is None
    assert stale.as_of == snapshot.fetched_at.isoformat()
    assert stale.caveat is not None
    assert "as of" in stale.caveat
    assert snapshot.fetched_at.isoformat() in stale.caveat
    assert "may have changed" in stale.caveat

    stale_answer = client.answer(document_id, "C1", now=clock.now)
    assert stale_answer.available is True
    assert stale_answer.caveat == stale.caveat
    assert stale_answer.as_of == snapshot.fetched_at.isoformat()
    assert stale_answer.citation is not None
    assert stale_answer.citation.revision == "1.0"


@pytest.mark.parametrize(
    "mutator",
    [
        lambda r: r.pop("source"),
        lambda r: r.update({"effective_date": "2026-02-30"}),
        lambda r: r.update({"effective_date": "09/01/2026"}),
        lambda r: r.update({"document_id": "some-other-document"}),
        lambda r: r.update({"content_hash": "0" * 64}),
        lambda r: r.update({"clauses": []}),
        lambda r: r.update({"clauses": [r["clauses"][0], r["clauses"][0]]}),
        lambda r: r.update({"revision": "   "}),
    ],
)
def test_invalid_policy_responses_are_never_returned_as_live(mutator):
    _, rev1, _ = _fixtures()
    document_id = rev1.document_id
    bad = rev1.transport_response()
    mutator(bad)
    transport = FakeTransport()
    transport.responses[document_id] = bad
    store = SnapshotStore()
    client = PolicyMCPClient(transport, store=store, clock=Clock(AS_OF))
    lookup = client.get(document_id)
    assert lookup.status == "unavailable"
    assert lookup.snapshot is None
    assert lookup.live is False
    assert lookup.refusal is not None
    assert lookup.refusal.code == "POLICY_MCP_UNAVAILABLE"
    assert "POLICY_MCP_UNAVAILABLE" not in lookup.refusal.message
    assert lookup.refusal.missing and lookup.refusal.next_steps
    assert store.snapshots() == ()


def test_validation_failure_with_cache_uses_caveated_stale_and_missing_policy_refuses():
    _, rev1, _ = _fixtures()
    document_id = rev1.document_id
    transport = FakeTransport()
    transport.responses[document_id] = rev1.transport_response()
    clock = Clock(AS_OF)
    client = PolicyMCPClient(transport, ttl_seconds=0, clock=clock)
    assert client.get(document_id).status == "live"
    snapshot_id = client.store.latest(document_id).snapshot_id  # type: ignore[union-attr]

    bad = rev1.transport_response()
    bad["source"] = ""
    transport.responses[document_id] = bad
    stale = client.get(document_id)
    assert stale.status == "cache_stale"
    assert stale.snapshot is not None
    assert stale.snapshot.snapshot_id == snapshot_id
    assert stale.caveat is not None and "validation" in stale.caveat
    assert len(client.store.history(document_id)) == 1

    # Missing document with no cache produces a justified refusal.
    transport2 = FakeTransport()
    client2 = PolicyMCPClient(transport2, clock=Clock(AS_OF))
    not_found = client2.get("synthetic-policy-missing")
    assert not_found.status == "not_found"
    assert not_found.snapshot is None
    assert not_found.refusal is not None
    assert not_found.refusal.code == "POLICY_NOT_FOUND"
    assert "POLICY_NOT_FOUND" not in not_found.refusal.message
    assert not_found.refusal.next_steps

    # Transport outage with no cache produces a justified refusal.
    transport3 = FakeTransport()
    transport3.fail = True
    client3 = PolicyMCPClient(transport3, clock=Clock(AS_OF))
    unavailable = client3.get(document_id)
    assert unavailable.status == "unavailable"
    assert unavailable.refusal is not None
    assert unavailable.refusal.code == "POLICY_MCP_UNAVAILABLE"
    assert unavailable.refusal.missing
    assert unavailable.refusal.next_steps
    assert "POLICY_MCP_UNAVAILABLE" not in unavailable.refusal.message
