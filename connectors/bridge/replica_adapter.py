"""Tier 3 live read-only replica/CDC adapter with revision increment."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, MutableMapping, Optional, Sequence

from connectors.sdk.adapter import ConnectorAdapter, rows_for
from connectors.sdk.manifest import ConnectorManifest


class ReplicaBridgeAdapter(ConnectorAdapter):
    """Read-only replica fed by a continuously replicated source snapshot.

    Every sync compares the source snapshot; a change increments `revision`
    and advances the watermark.  No write method is exposed (base write fails
    closed through the Gate boundary).
    """

    def __init__(
        self,
        manifest: ConnectorManifest,
        source: Mapping[str, Sequence[Mapping[str, Any]]],
    ) -> None:
        if manifest.tier != 3:
            raise ValueError("replica bridge adapter requires tier 3 manifest")
        if manifest.write_actions:
            raise ValueError("replica bridge adapter must be read-only")
        self.manifest = manifest
        self._source = source
        self._revision = 0
        self._watermark = "rev-0000"
        self._last_digest: Optional[str] = None

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def watermark(self) -> str:
        return self._watermark

    def _snapshot_digest(self) -> str:
        canonical = json.dumps(
            {
                entity: [dict(row) for row in sorted(rows, key=lambda r: str(r.get("id", "")))]
                for entity, rows in sorted(self._source.items())
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def sync(self) -> int:
        digest = self._snapshot_digest()
        if digest != self._last_digest:
            self._last_digest = digest
            self._revision += 1
            self._watermark = f"rev-{self._revision:04d}"
        return self._revision

    def health(self) -> Mapping[str, Any]:
        return {
            "status": "healthy",
            "connector_id": self.manifest.connector_id,
            "tier": self.manifest.tier,
            "revision": self._revision,
            "watermark": self._watermark,
            "mode": "live_read_only_replica",
        }

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        self._check_entity(entity)
        self.sync()
        return rows_for(self._source.get(entity, ()), since=since, limit=limit)
