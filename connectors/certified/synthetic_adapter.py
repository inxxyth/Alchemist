"""Tier 1 synthetic certified-native adapter (test proof only)."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from connectors.sdk.adapter import ConnectorAdapter, rows_for
from connectors.sdk.manifest import ConnectorManifest


class SyntheticCertifiedAdapter(ConnectorAdapter):
    def __init__(
        self,
        manifest: ConnectorManifest,
        rows: Mapping[str, Any],
    ) -> None:
        if manifest.tier != 1:
            raise ValueError("certified adapter requires tier 1 manifest")
        self.manifest = manifest
        self._rows = {k: [dict(r) for r in v] for k, v in rows.items()}

    def health(self) -> Mapping[str, Any]:
        return {
            "status": "healthy",
            "connector_id": self.manifest.connector_id,
            "tier": self.manifest.tier,
            "entities": sorted(self._rows),
        }

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        self._check_entity(entity)
        return rows_for(self._rows.get(entity, []), since=since, limit=limit)
