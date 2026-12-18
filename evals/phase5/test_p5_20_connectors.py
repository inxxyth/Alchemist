"""P5.20 production connector fabric, registry store and Bridge deployment."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from connectors.bridge.deployment import (
    BridgeDeploymentError,
    bridge_deployment_manifest,
)
from connectors.bridge.hardening import BridgeDescriptor
from connectors.certified.providers import (
    PROVIDER_PROFILES,
    ConnectorConfigError,
    build_provider_adapter,
)
from connectors.registry.registry import ConnectorRegistry
from connectors.registry.store import ConnectorStateStore, ConnectorStoreError
from connectors.sdk.adapter import ConnectorError, ConnectorWriteBlocked
from connectors.sdk.http_client import Transport

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class FakePortalTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_times = 0

    def request(self, method, url, *, headers, params, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "params": dict(params or {}),
                "timeout": timeout,
            }
        )
        assert timeout > 0
        assert headers.get("authorization") == "Bearer synthetic-portal-token"
        if self.fail_times > 0:
            self.fail_times -= 1
            return 503, {}, b'{"error":"busy"}'
        if url.endswith("/health"):
            return 200, {}, b'{"status":"healthy"}'
        if url.endswith("/api/v1/students"):
            cursor = (params or {}).get("cursor")
            if cursor is None:
                return 200, {}, b'{"items":[{"id":"s1","updated_at":"2026-12-17"}],"next_cursor":"page2"}'
            return 200, {}, b'{"items":[{"id":"s2","updated_at":"2026-12-18"}],"next_cursor":null}'
        return 404, {}, b"{}"


class DeepPagedTransport:
    """Transport with far more pages than the default ``max_pages`` bound."""

    def __init__(self, pages: int = 200) -> None:
        self.pages = pages
        self.calls: list[dict] = []

    def request(self, method, url, *, headers, params, body, timeout):
        self.calls.append({"url": url, "params": dict(params or {})})
        offset = int((params or {}).get("cursor") or 0)
        next_cursor = str(offset + 1) if offset + 1 < self.pages else None
        payload = {
            "items": [{"id": f"s{offset:03d}", "updated_at": "2026-12-18"}],
            "next_cursor": next_cursor,
        }
        return 200, {}, json.dumps(payload).encode("utf-8")


def env_for(provider_key: str) -> dict[str, str]:
    profile = PROVIDER_PROFILES[provider_key]
    return {
        profile.base_url_env: "https://fake-school.example.test",
        profile.token_env: "synthetic-portal-token",
    }


def test_priority_provider_manifests_are_well_formed_and_read_only():
    assert set(PROVIDER_PROFILES) == {"isams", "managebac", "microsoft365", "google_workspace"}
    registry = ConnectorRegistry()
    for key in PROVIDER_PROFILES:
        adapter = build_provider_adapter(key, env=env_for(key), transport=FakePortalTransport())
        manifest = registry.register(adapter)
        assert manifest.tier == 1
        assert manifest.production_eligible is True
        assert manifest.write_actions == ()
        assert manifest.certification_status == "sandbox-contract"
        assert "secret" not in repr(adapter).lower()
        assert "synthetic-portal-token" not in repr(adapter)
        with pytest.raises(ConnectorWriteBlocked):
            adapter.write(action="update", payload={"student_id": "s1"})
    assert set(registry.production_ids()) == set(PROVIDER_PROFILES)


def test_missing_credentials_fail_closed_before_transport_and_health_is_honest():
    transport = FakePortalTransport()
    profile = PROVIDER_PROFILES["isams"]
    adapter = build_provider_adapter("isams", env={}, transport=transport)
    assert adapter.health()["status"] == "not-configured"
    assert adapter.health()["code"] == "CONNECTOR_NOT_CONFIGURED"
    with pytest.raises(ConnectorConfigError) as excinfo:
        adapter.read(entity="students")
    assert excinfo.value.code == "CONNECTOR_NOT_CONFIGURED"
    assert transport.calls == []

    insecure = build_provider_adapter(
        "isams",
        env={profile.base_url_env: "http://evil.example.test", profile.token_env: "tok"},
        transport=transport,
    )
    with pytest.raises(ConnectorConfigError) as insecure_exc:
        insecure.read(entity="students")
    assert insecure_exc.value.code == "CONNECTOR_CONFIG_INVALID"
    assert transport.calls == []


def test_certified_adapter_reads_with_pagination_since_and_bounded_retry():
    transport = FakePortalTransport()
    adapter = build_provider_adapter(
        "isams",
        env=env_for("isams"),
        transport=transport,
        max_retries=2,
        backoff_base=0,
        sleep=lambda _s: None,
    )
    health = adapter.health()
    assert health["status"] == "healthy"
    assert health["tier"] == 1
    assert "token" not in str(health).lower()

    rows = adapter.read(entity="students", limit=10)
    assert [row["id"] for row in rows] == ["s1", "s2"]
    assert len(transport.calls) == 3
    assert all(call["timeout"] > 0 for call in transport.calls)
    assert "synthetic-portal-token" not in str(transport.calls[0]["params"])

    retry_transport = FakePortalTransport()
    retry_transport.fail_times = 2
    retrying = build_provider_adapter(
        "isams",
        env=env_for("isams"),
        transport=retry_transport,
        max_retries=2,
        backoff_base=0,
        sleep=lambda _s: None,
    )
    rows = retrying.read(entity="students")
    assert [row["id"] for row in rows] == ["s1", "s2"]

    with pytest.raises(ConnectorError):
        adapter.read(entity="not-an-entity")
    missing = build_provider_adapter("isams", env=env_for("isams"), transport=FakePortalTransport())
    with pytest.raises(ConnectorConfigError):
        build_provider_adapter("unknown-provider", env={}, transport=FakePortalTransport())
    assert missing.manifest.tier == 1


def test_certified_adapter_bounded_read_stops_at_limit_before_max_pages():
    """A small page request must not walk the whole dataset into max_pages."""

    transport = DeepPagedTransport(pages=200)
    adapter = build_provider_adapter(
        "isams", env=env_for("isams"), transport=transport, max_retries=0
    )

    rows = adapter.read(entity="students", limit=3)

    assert [row["id"] for row in rows] == ["s000", "s001", "s002"]
    assert len(transport.calls) == 3


def test_unhealthy_or_http_failure_never_raises_from_health_and_reads_redact_secrets():
    class BrokenTransport(Transport):
        def request(self, method, url, *, headers, params, body, timeout):
            return 500, {}, b'{"error":"down"}'

    adapter = build_provider_adapter(
        "managebac",
        env=env_for("managebac"),
        transport=BrokenTransport(),
        max_retries=1,
        backoff_base=0,
        sleep=lambda _s: None,
    )
    health = adapter.health()
    assert health["status"] == "unhealthy"
    assert health["code"] == "HTTP_STATUS_ERROR"
    with pytest.raises(ConnectorError) as excinfo:
        adapter.read(entity="students")
    assert "synthetic-portal-token" not in str(excinfo.value)
    assert "HTTP_STATUS_ERROR" in str(excinfo.value)


def test_connector_state_store_persists_tenant_scoped_certification_and_health(tmp_path):
    path = tmp_path / "connector-state.json"
    store = ConnectorStateStore(path, clock=lambda: NOW)
    cert = store.record_certification(
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        connector_id="isams",
        status="shadow-verified",
        version="1.0.0",
        evidence={"shadow_samples": 50, "mapping_version": "m1", "token_env_name": "MSOE_CONNECTOR_ISAMS_TOKEN"},
        now=NOW,
    )
    assert cert["status"] == "shadow-verified"
    store.record_health(
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        connector_id="isams",
        snapshot={"status": "healthy", "latency_ms": 120},
        now=NOW,
    )
    reloaded = ConnectorStateStore(path)
    assert reloaded.certification("syn-group-001", "syn-school-alpha", "isams")["status"] == "shadow-verified"
    health = reloaded.health("syn-group-001", "syn-school-alpha", "isams")
    assert health["snapshot"]["status"] == "healthy"
    assert reloaded.list_for_tenant("syn-group-001", "syn-school-beta") == {"certifications": {}, "health": {}}

    with pytest.raises(ConnectorStoreError) as secret_exc:
        store.record_health(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            connector_id="isams",
            snapshot={"api_key": "sk-should-not-persist"},
            now=NOW,
        )
    assert secret_exc.value.code == "SECRET_IN_STATE"
    with pytest.raises(ConnectorStoreError) as drift_exc:
        store.record_certification(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            connector_id="managebac",
            status="paused-drift",
            version="1.0.0",
            now=NOW,
        )
        store.record_certification(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            connector_id="managebac",
            status="certified",
            version="1.0.0",
            now=NOW,
        )
    assert drift_exc.value.code == "DRIFT_REVERIFY_REQUIRED"


def test_bridge_deployment_manifest_is_outbound_only_and_secretless():
    descriptor = BridgeDescriptor(
        bridge_id="bridge-syn-001",
        db_role="select_only",
        local_encryption=True,
        disk_retention_hours=12,
        signed_receipts=True,
        tls_verify=True,
        replica_read_only=True,
    )
    manifest = bridge_deployment_manifest(
        descriptor,
        allowed_outbound_hosts=["bridge.alan.example.test"],
    )
    assert manifest["kind"] == "AlanBridgeDeployment"
    assert manifest["network"]["published_ports"] == []
    assert manifest["network"]["listen_ports"] == []
    assert manifest["network"]["outbound_only"] is True
    assert manifest["security"]["inbound_ports"] == []
    assert manifest["environment"]["local_key_env_name"] == "BRIDGE_LOCAL_KEY"
    assert "BEGIN" not in str(manifest)
    assert manifest["hardening"]["ready"] is True

    with pytest.raises(BridgeDeploymentError) as host_exc:
        bridge_deployment_manifest(descriptor, allowed_outbound_hosts=["http://bad/host"])
    assert host_exc.value.code == "INVALID_OUTBOUND_HOST"
    with pytest.raises(BridgeDeploymentError):
        bridge_deployment_manifest(descriptor, allowed_outbound_hosts=[])
    bad = BridgeDescriptor(
        bridge_id="bridge-syn-002",
        db_role="select_only",
        local_encryption=True,
        disk_retention_hours=12,
        signed_receipts=True,
        tls_verify=True,
        replica_read_only=True,
        inbound_ports=(8080,),
    )
    with pytest.raises(BridgeDeploymentError) as hard_exc:
        bridge_deployment_manifest(bad, allowed_outbound_hosts=["bridge.alan.example.test"])
    assert hard_exc.value.code == "BRIDGE_HARDENING_BLOCKED"

