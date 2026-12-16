"""Connector SDK (Phase 0): capability manifests, tiers 1-3, adapter contract."""

from connectors.sdk.adapter import (
    ConnectorAdapter,
    ConnectorError,
    ConnectorWriteBlocked,
)
from connectors.sdk.manifest import (
    ConnectorManifest,
    ManifestError,
    PRODUCTION_TIERS,
    TIER_NAMES,
    validate_manifest_dict,
)

__all__ = [
    "ConnectorAdapter",
    "ConnectorError",
    "ConnectorWriteBlocked",
    "ConnectorManifest",
    "ManifestError",
    "PRODUCTION_TIERS",
    "TIER_NAMES",
    "validate_manifest_dict",
]
