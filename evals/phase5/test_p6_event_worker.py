from __future__ import annotations

import json
from types import SimpleNamespace

from alan_platform.tenancy import ActorContext
from app.event_worker import EventWorkerRuntime
from evals.phase0.helpers import make_actor


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class _FakeTransport:
    def __init__(self, **kwargs):
        pass

    def send(self, payload, *, timeout=None):
        return {"choices": [{"message": {"content": json.dumps({"important": True, "title": "Headmaster: readiness documents", "summary": "Each teacher must prepare a periodic test readiness document.", "bucket": "DECIDE_NOW"})}}]}


def test_event_worker_polls_classroom_triages_and_dedupes(monkeypatch) -> None:
    app = SimpleNamespace(state=SimpleNamespace())
    actor = make_actor(roles=("principal",))
    events = [
        {"id": "ann-1", "text": "Each teacher must prepare a periodic test readiness document for each class.", "creationTime": "2026-12-19T08:00:00Z"}
    ]

    def fake_get(url, *, params=None, headers=None):
        if url.endswith("/v1/courses"):
            return _Resp(200, {"courses": [{"id": "101", "name": "7A"}]})
        if url.endswith("/v1/courses/101/announcements"):
            return _Resp(200, {"announcements": events})
        if "/gmail/" in url:
            return _Resp(200, {"messages": []})
        return _Resp(404, {})

    monkeypatch.setattr("app.event_worker.OpenRouterAgentTransport", _FakeTransport)
    runtime = EventWorkerRuntime(
        app,
        actor=actor,
        google_token="synthetic",
        http_get=fake_get,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    first = runtime.poll_once()
    assert first == {"new_events": 1, "important": 1}
    assert len(runtime.events(actor)) == 1
    assert runtime.events(actor)[0]["triage"]["bucket"] == "DECIDE_NOW"
    cards = runtime._visible_cards(actor)
    assert len(cards) == 1
    assert cards[0]["source_type"] == "connector_event"
    assert "readiness" in cards[0]["title"].lower()
    assert runtime.poll_once() == {"new_events": 0, "important": 0}
    assert len(runtime._visible_cards(actor)) == 1

    # Different tenant cannot see these events/cards.
    beta = ActorContext(
        actor_id="syn-actor-beta-principal",
        actor_type="staff",
        role_ids=("principal",),
        group_id="syn-group-001",
        school_id="syn-school-beta",
        scopes=("school:syn-school-beta",),
        session_id="synthetic-beta",
    )
    assert runtime.events(beta) == []
    assert runtime._visible_cards(beta) == []
