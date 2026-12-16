"""Connector registry enforcing tiers 1-3 and isolating pilot file drop."""

from __future__ import annotations

from typing import Any, Optional

from connectors.sdk.adapter import ConnectorAdapter
from connectors.sdk.manifest import (
    ConnectorManifest,
    ManifestError,
    PRODUCTION_TIERS,
)


class ConnectorRegistry:
    def __init__(self) -> None:
        self._production: dict[str, ConnectorAdapter] = {}
        self._pilot: dict[str, Any] = {}

    def register(self, adapter: Any) -> ConnectorManifest:
        if not isinstance(adapter, ConnectorAdapter):
            raise ManifestError(
                "production registry accepts ConnectorAdapter only; "
                "pilot file-drop is isolated"
            )
        manifest = adapter.manifest
        if not isinstance(manifest, ConnectorManifest):
            raise ManifestError("adapter manifest is not a production manifest")
        if not manifest.production_eligible or manifest.tier not in PRODUCTION_TIERS:
            raise ManifestError("adapter tier is not eligible for production")
        if manifest.connector_id in self._production:
            raise ManifestError(
                f"connector already registered: {manifest.connector_id}"
            )
        self._production[manifest.connector_id] = adapter
        return manifest

    def register_pilot(self, pilot_adapter: Any) -> None:
        """Register only explicitly pilot-isolated adapters; never production."""
        if getattr(pilot_adapter, "pilot_only", False) is not True:
            raise ManifestError(
                "register_pilot accepts only pilot_only adapters"
            )
        if getattr(pilot_adapter, "production", True) is not False:
            raise ManifestError("pilot adapter must declare production=False")
        identifier = str(getattr(pilot_adapter, "connector_id", ""))
        if not identifier:
            raise ManifestError("pilot adapter needs connector_id")
        if identifier in self._production:
            raise ManifestError("pilot adapter id collides with production")
        self._pilot[identifier] = pilot_adapter

    def production_adapters(self) -> tuple[ConnectorAdapter, ...]:
        return tuple(
            self._production[k] for k in sorted(self._production)
        )

    def pilot_adapters(self) -> tuple[Any, ...]:
        return tuple(self._pilot[k] for k in sorted(self._pilot))

    def for_tier(self, tier: int) -> tuple[ConnectorAdapter, ...]:
        return tuple(
            adapter
            for adapter in self.production_adapters()
            if adapter.manifest.tier == tier
        )

    def get(self, connector_id: str) -> Optional[ConnectorAdapter]:
        return self._production.get(connector_id)

    def production_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._production))

    def pilot_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._pilot))
