"""P5.21 production Policy MCP runtime, persistent snapshots and GCC regulators."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from alan_platform.gcc import RegulatorPolicyRouter
from alan_platform.tenancy import ActorContext
from domain_engines.knowledge.policy_runtime import (
    GCC_REGULATOR_ENDPOINTS,
    POLICY_TOKEN_ENV,
    POLICY_URL_ENV,
    PersistentSnapshotStore,
    PolicyRuntime,
    PolicyRuntimeError,
    build_gcc_regulator_router,
    build_policy_change_task,
    configured_regulator_connectors,
    regulator_environment_status,
)
from gate.audit import AuditLog

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
ACTOR = ActorContext(
    actor_id="syn-actor-admin",
    actor_type="staff",
    group_id="syn-group-001",
    school_id="syn-school-alpha",
    role_ids=("it_admin",),
    scopes=("school:syn-school-alpha",),
    session_id="syn-session-admin",
)
POLICY = {
    "document_id": "attendance-policy",
    "title": "Synthetic attendance policy",
    "source": "synthetic-regulator-sandbox",
    "revision": "r1",
    "effective_date": "2026-09-01",
    "content": "Attendance must be reviewed after three consecutive absences.",
    "clauses": [
        {
            "clause_id": "c1",
            "heading": "Follow-up",
            "text": "Review attendance after three consecutive absences.",
        }
    ],
}


class FakePolicyRequests:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail
        self.payload = POLICY

    def __call__(self, url, headers, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "timeout": timeout})
        assert timeout > 0
        if self.fail:
            raise RuntimeError("policy source unavailable")
        if url.endswith("/attendance-policy"):
            return dict(self.payload)
        return None


def base_env() -> dict[str, str]:
    return {
        POLICY_URL_ENV: "https://policy.alan.example.test",
        POLICY_TOKEN_ENV: "synthetic-policy-token",
    }


def test_policy_runtime_refresh_persists_snapshots_and_emits_review_task(tmp_path):
    store_path = tmp_path / "policy-snapshots.json"
    requests = FakePolicyRequests()
    runtime = PolicyRuntime(
        env=base_env(),
        store=PersistentSnapshotStore(store_path),
        request_json=requests,
        clock=lambda: NOW,
    )
    assert runtime.source_status()["configured"] is True
    assert "synthetic-policy-token" not in repr(runtime)
    assert "synthetic-policy-token" not in json.dumps(runtime.source_status())

    first = runtime.refresh(["attendance-policy"], now=NOW)
    assert first[0]["status"] == "live"
    assert first[0]["policy_change_task_created"] is True
    assert len(runtime.events) == 1
    event = runtime.events[0]
    assert event.event_type == "policy.published"
    task = runtime.tasks[0]
    assert task["task_type"] == "policy_change_review"
    assert task["document_id"] == "attendance-policy"
    assert task["revision"] == "r1"
    assert task["autonomous_apply_allowed"] is False
    assert "synthetic-policy-token" not in json.dumps(task)
    assert requests.calls[0]["headers"]["Authorization"] == "Bearer synthetic-policy-token"
    assert requests.calls[0]["url"].endswith("/attendance-policy")

    # TTL cache avoids another network call and suppresses duplicate tasks.
    second = runtime.refresh(["attendance-policy"], now=NOW + timedelta(minutes=5))
    assert second[0]["status"] == "cache_fresh"
    assert second[0]["policy_change_task_created"] is False
    assert len(runtime.tasks) == 1
    assert len(requests.calls) == 1

    # Restart persistence: a new runtime reads the immutable snapshot back.
    restarted_requests = FakePolicyRequests(fail=True)
    restarted = PolicyRuntime(
        env=base_env(),
        store=PersistentSnapshotStore(store_path),
        request_json=restarted_requests,
        clock=lambda: NOW + timedelta(hours=2),
    )
    stale = restarted.refresh(["attendance-policy"], now=NOW + timedelta(hours=2))
    assert stale[0]["status"] == "cache_stale"
    assert stale[0]["snapshot_id"] == first[0]["snapshot_id"]
    assert stale[0]["caveat"] and "last-known policy snapshot" in stale[0]["caveat"]
    stored = json.loads(store_path.read_text(encoding="utf-8"))
    assert stored["version"] == 1
    assert len(stored["snapshots"]) == 1
    assert stored["snapshots"][0]["immutable"] is True
    assert "synthetic-policy-token" not in store_path.read_text(encoding="utf-8")

    # Unknown document with failing source -> plain refusal, no invented policy.
    unknown = restarted.refresh(["unknown-policy"], now=NOW + timedelta(hours=2))
    assert unknown[0]["status"] in ("unavailable", "not_found")
    assert unknown[0]["refusal"] is not None
    assert unknown[0]["refusal"]["code"] == "POLICY_MCP_UNAVAILABLE"
    assert unknown[0]["snapshot_id"] is None


def test_policy_runtime_fails_closed_when_env_missing_or_insecure(tmp_path):
    requests = FakePolicyRequests()
    missing = PolicyRuntime(env={}, request_json=requests, clock=lambda: NOW)
    assert missing.source_status() == {
        "configured": False,
        "url_env": POLICY_URL_ENV,
        "token_env": POLICY_TOKEN_ENV,
        "problem": f"{POLICY_URL_ENV} is not configured",
        "credential_values_included": False,
    }
    result = missing.refresh(["attendance-policy"], now=NOW)
    assert result[0]["status"] == "unavailable"
    assert result[0]["refusal"]["code"] == "POLICY_MCP_UNAVAILABLE"
    assert result[0]["policy_change_task_created"] is False
    assert requests.calls == []

    insecure = PolicyRuntime(
        env={POLICY_URL_ENV: "http://policy.example.test", POLICY_TOKEN_ENV: "secret-value"},
        request_json=requests,
        clock=lambda: NOW,
    )
    assert insecure.source_status()["configured"] is False
    assert "must use https" in insecure.source_status()["problem"]
    assert "secret-value" not in json.dumps(insecure.source_status())
    out = insecure.refresh(["attendance-policy"], now=NOW)
    assert out[0]["status"] == "unavailable"
    assert requests.calls == []

    no_token = PolicyRuntime(
        env={POLICY_URL_ENV: "https://policy.example.test"},
        request_json=requests,
        clock=lambda: NOW,
    )
    assert no_token.source_status()["configured"] is False
    assert "not configured" in no_token.source_status()["problem"]
    assert requests.calls == []


def test_policy_persistence_rejects_corrupt_store_and_duplicate_snapshot_collision(tmp_path):
    store_path = tmp_path / "bad.json"
    store_path.write_text("not-json", encoding="utf-8")
    with pytest.raises(PolicyRuntimeError) as excinfo:
        PersistentSnapshotStore(store_path)
    assert excinfo.value.code == "STORE_CORRUPT"

    # Persistent store must reject an immutable snapshot-id collision with
    # different content (same file-level immutability rule as memory store).
    requests = FakePolicyRequests()
    runtime = PolicyRuntime(
        env=base_env(),
        store=PersistentSnapshotStore(tmp_path / "ok.json"),
        request_json=requests,
        clock=lambda: NOW,
    )
    runtime.refresh(["attendance-policy"], now=NOW)
    snapshot = runtime.client.store.latest("attendance-policy")
    assert snapshot is not None
    from dataclasses import replace
    from domain_engines.knowledge.policy_mcp import PolicyValidationError

    with pytest.raises(PolicyValidationError):
        runtime.client.store.put(replace(snapshot, content="tampered content"))


def test_gcc_regulator_router_uses_env_names_fake_transport_and_fails_closed(monkeypatch):
    url_env, token_env = GCC_REGULATOR_ENDPOINTS["moe-ae"][2], GCC_REGULATOR_ENDPOINTS["moe-ae"][3]
    env = {url_env: "https://regulator.alan.example.test", token_env: "synthetic-regulator-token"}
    requests = FakePolicyRequests()
    audit = AuditLog(clock=lambda: NOW)
    router = build_gcc_regulator_router(
        ACTOR, env=env, audit=audit, request_json=requests, clock=lambda: NOW
    )
    assert isinstance(router, RegulatorPolicyRouter)
    assert [c.regulator_id for c in router.connectors_for_country("AE")] == ["moe-ae"]
    assert "synthetic-regulator-token" not in repr(router)
    answer = router.answer("moe-ae", "attendance-policy", "c1", now=NOW)
    assert answer.available is True
    assert answer.citation is not None
    assert answer.citation.source == "synthetic-regulator-sandbox"
    assert requests.calls[0]["headers"]["Authorization"] == "Bearer synthetic-regulator-token"

    # Missing token fails closed: no request carrying an empty bearer token.
    calls_before = len(requests.calls)
    failures = FakePolicyRequests()
    failing_router = build_gcc_regulator_router(
        ACTOR,
        env={url_env: "https://regulator.alan.example.test"},
        audit=audit,
        request_json=failures,
        clock=lambda: NOW,
    )
    refused = failing_router.answer("moe-ae", "attendance-policy", "c1", now=NOW)
    assert refused.available is False
    assert refused.refusal is not None
    assert refused.refusal.code in ("POLICY_MCP_UNAVAILABLE", "POLICY_NOT_FOUND")
    assert failures.calls == []
    assert len(requests.calls) == calls_before

    with pytest.raises(PolicyRuntimeError) as insecure:
        configured_regulator_connectors({url_env: "http://regulator.alan.example.test"})
    assert insecure.value.code == "INVALID_INPUT"

    status_rows = regulator_environment_status(env)
    assert any(row["regulator_id"] == "moe-ae" and row["configured"] is True for row in status_rows)
    assert all(row["provisioned"] is False for row in status_rows)
    assert "synthetic-regulator-token" not in json.dumps(status_rows)
    assert build_policy_change_task(runtime_event()) is not None


def runtime_event():
    from domain_engines.knowledge.policy_mcp import PolicyPublishedEvent

    return PolicyPublishedEvent(
        event_type="policy.published",
        document_id="attendance-policy",
        snapshot_id="snap-1",
        revision="r1",
        effective_date="2026-09-01",
        content_hash="hash",
        previous_snapshot_id=None,
        published_at=NOW,
    )
