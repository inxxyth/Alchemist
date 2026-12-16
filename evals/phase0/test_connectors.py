"""P0.9 — connector-tier interface proof (tiers 1-3; pilot file drop isolated)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from connectors.bridge.replica_adapter import ReplicaBridgeAdapter
from connectors.certified.synthetic_adapter import SyntheticCertifiedAdapter
from connectors.pilot_file.file_drop_adapter import PilotFileDropAdapter
from connectors.registry.registry import ConnectorRegistry
from connectors.sdk.adapter import (
    ConnectorError,
    ConnectorWriteBlocked,
)
from connectors.sdk.manifest import (
    ConnectorManifest,
    ManifestError,
    validate_manifest_dict,
)
from connectors.universal.api_adapter import UniversalApiAdapter

REPO_ROOT = Path(__file__).resolve().parents[2]


def manifest(tier: int, **overrides):
    defaults = {
        "connector_id": f"synthetic-tier{tier}",
        "version": "1.0.0",
        "owner": "synthetic-owner",
        "tier": tier,
        "auth_methods": ("oauth2",) if tier != 3 else ("db_read_only",),
        "scopes": ("read:students", "read:attendance"),
        "data_classes": ("D2", "D3"),
        "field_pii_map": {"student_name": "D3", "guardian_email": "D3"},
        "read_entities": ("students", "attendance"),
        "write_actions": () if tier == 3 else ("stage_draft",),
        "webhook_support": tier == 2,
        "rate_limits": {"requests_per_minute": 60},
        "pagination": True,
        "backfill": True,
        "test_sandbox": True,
        "health_checks": ("auth", "schema"),
        "known_limitations": ("synthetic test fixture only",),
        "certification_status": "synthetic-test",
    }
    defaults.update(overrides)
    return ConnectorManifest(**defaults)


def test_manifest_contract_rejects_non_production_tiers_and_bad_capabilities():
    m1 = manifest(1)
    m2 = manifest(2)
    m3 = manifest(3)
    assert (m1.tier, m2.tier, m3.tier) == (1, 2, 3)
    assert m1.tier_name == "certified_native"
    assert m2.tier_name == "universal_api"
    assert m3.tier_name == "live_read_only_replica"
    assert m3.write_actions == ()
    data = m1.to_dict()
    for key in (
        "connector_id",
        "version",
        "owner",
        "auth_methods",
        "scopes",
        "data_classes",
        "field_pii_map",
        "read_entities",
        "write_actions",
        "webhook_support",
        "rate_limits",
        "pagination",
        "backfill",
        "test_sandbox",
        "health_checks",
        "known_limitations",
        "certification_status",
    ):
        assert key in data

    for bad_tier in (0, 4, "pilot_file", "file_drop", -1, None):
        with pytest.raises(ManifestError):
            manifest(bad_tier)  # type: ignore[arg-type]
    with pytest.raises(ManifestError):
        manifest(3, write_actions=("update_grade",))
    with pytest.raises(ManifestError):
        manifest(1, connector_id="rpa_connector")
    with pytest.raises(ManifestError):
        manifest(1, scopes=("file_drop:import",))
    with pytest.raises(ManifestError):
        manifest(1, auth_methods=("smtp_web",))
    with pytest.raises(ManifestError):
        manifest(1, data_classes=("D9",))
    with pytest.raises(ManifestError):
        manifest(1, field_pii_map={"email": "D9"})
    raw = m2.to_dict()
    raw.pop("health_checks")
    with pytest.raises(ManifestError):
        validate_manifest_dict(raw)
    raw2 = m2.to_dict()
    raw2["tier"] = 4
    with pytest.raises(ManifestError):
        validate_manifest_dict(raw2)


def test_tier1_certified_adapter_reads_declared_entities_and_blocks_writes():
    adapter = SyntheticCertifiedAdapter(
        manifest(1),
        {
            "students": [
                {"id": "2", "updated_at": "2026-12-02"},
                {"id": "1", "updated_at": "2026-12-01"},
            ],
            "attendance": [{"id": "a1", "updated_at": "2026-12-01"}],
        },
    )
    health = adapter.health()
    assert health["status"] == "healthy" and health["tier"] == 1
    rows = adapter.read(entity="students")
    assert [row["id"] for row in rows] == ["1", "2"]
    assert [row["id"] for row in adapter.read(entity="students", since="2026-12-02")] == ["2"]
    assert len(adapter.read(entity="students", limit=1)) == 1
    with pytest.raises(ConnectorError):
        adapter.read(entity="finance")
    with pytest.raises(ConnectorWriteBlocked):
        adapter.write(
            action="stage_draft",
            payload={"x": 1},
            approval_token="not-a-token",
        )


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []
        self.fail = False
        self.data = [{"id": "2", "updated_at": "2026-12-02"}, {"id": "1", "updated_at": "2026-12-01"}]

    def get(self, path: str, *, timeout: float):
        self.calls.append((path, float(timeout)))
        if self.fail:
            raise TimeoutError("synthetic http timeout")
        if path == "/health":
            return {"status": "healthy"}
        if path.startswith("/entities/students"):
            return {"data": list(self.data)}
        return {"data": "not-a-list"}


def test_tier2_universal_api_adapter_uses_injected_transport_and_timeouts():
    transport = FakeHttp()
    adapter = UniversalApiAdapter(manifest(2), transport, timeout=3.5)
    assert adapter.health()["status"] == "healthy"
    assert transport.calls[-1] == ("/health", 3.5)
    rows = adapter.read(entity="students", since="2026-12-01")
    assert [row["id"] for row in rows] == ["1", "2"]
    assert transport.calls[-1][0] == "/entities/students?since=2026-12-01"
    assert transport.calls[-1][1] == 3.5
    with pytest.raises(ConnectorError):
        adapter.read(entity="attendance")
    with pytest.raises(ConnectorError):
        adapter.read(entity="finance")

    transport.fail = True
    assert adapter.health()["status"] == "unhealthy"
    with pytest.raises(ConnectorError) as excinfo:
        adapter.read(entity="students")
    assert isinstance(excinfo.value.__cause__, TimeoutError)
    with pytest.raises(ConnectorWriteBlocked):
        adapter.write(action="stage_draft", payload={}, approval_token="x")


def test_tier3_live_read_replica_increments_revision_and_is_read_only():
    source = {"students": [{"id": "1", "updated_at": "2026-12-01"}]}
    adapter = ReplicaBridgeAdapter(manifest(3), source)
    assert adapter.sync() == 1
    assert adapter.revision == 1
    assert [row["id"] for row in adapter.read(entity="students")] == ["1"]
    assert adapter.sync() == 1
    assert adapter.revision == 1

    source["students"].append({"id": "2", "updated_at": "2026-12-02"})
    rows = adapter.read(entity="students")
    assert [row["id"] for row in rows] == ["1", "2"]
    assert adapter.revision == 2
    assert adapter.watermark == "rev-0002"
    health = adapter.health()
    assert health["revision"] == 2 and health["mode"] == "live_read_only_replica"
    with pytest.raises(ConnectorWriteBlocked):
        adapter.write(action="stage_draft", payload={}, approval_token="x")


def test_pilot_file_drop_is_isolated_from_production_registry():
    pilot = PilotFileDropAdapter(
        "pilot-csv-001",
        "id,updated_at\n2,2026-12-02\n1,2026-12-01\n",
    )
    assert pilot.pilot_only is True
    assert pilot.production is False
    assert pilot.health()["status"] == "pilot_only"
    rows = pilot.read(entity="rows")
    assert [row["id"] for row in rows] == ["1", "2"]

    registry = ConnectorRegistry()
    with pytest.raises(ManifestError):
        registry.register(pilot)
    assert registry.production_ids() == ()
    registry.register_pilot(pilot)
    assert registry.pilot_ids() == ("pilot-csv-001",)
    with pytest.raises(ManifestError):
        registry.register_pilot(SyntheticCertifiedAdapter(manifest(1), {"students": []}))
    with pytest.raises(ManifestError):
        registry.register({"connector_id": "raw-dict"})

    certified = SyntheticCertifiedAdapter(manifest(1), {"students": []})
    universal = UniversalApiAdapter(manifest(2), FakeHttp())
    replica = ReplicaBridgeAdapter(manifest(3), {"students": []})
    for adapter in (certified, universal, replica):
        registry.register(adapter)
    assert registry.production_ids() == (
        "synthetic-tier1",
        "synthetic-tier2",
        "synthetic-tier3",
    )
    assert registry.pilot_ids() == ("pilot-csv-001",)
    assert [a.manifest.tier for a in registry.for_tier(1)] == [1]
    assert [a.manifest.tier for a in registry.for_tier(2)] == [2]
    assert [a.manifest.tier for a in registry.for_tier(3)] == [3]
    assert all(a.manifest.tier in (1, 2, 3) for a in registry.production_adapters())
    assert all(a.manifest.connector_id != "pilot-csv-001" for a in registry.production_adapters())


def test_no_browser_rpa_package_or_path_in_new_production_code():
    production_dirs = (
        "alan_platform",
        "agent_core",
        "gate",
        "domain_engines",
        "data",
        "connectors/sdk",
        "connectors/registry",
        "connectors/certified",
        "connectors/universal",
        "connectors/bridge",
    )
    forbidden_import_prefixes = (
        "connectors.pilot_file",
        "connectors.csv_drop",
        "selenium",
        "playwright",
        "pyautogui",
        "puppeteer",
        "robotframework",
        "splinter",
        "mechanize",
        "requests_html",
    )
    for rel in production_dirs:
        root = REPO_ROOT / rel
        assert root.is_dir(), rel
        for path in sorted(root.rglob("*.py")):
            assert "rpa" not in [part.lower() for part in path.parts]
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                module_names: list[str] = []
                if isinstance(node, ast.Import):
                    module_names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    module_names = [node.module]
                for name in module_names:
                    assert not any(
                        name == prefix or name.startswith(prefix + ".")
                        for prefix in forbidden_import_prefixes
                    ), f"{path}: forbidden import {name}"
    requirements = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for package in (
        "selenium",
        "playwright",
        "pyautogui",
        "puppeteer",
        "robotframework",
        "splinter",
    ):
        assert package not in requirements
    assert not (REPO_ROOT / "rpa").exists()
