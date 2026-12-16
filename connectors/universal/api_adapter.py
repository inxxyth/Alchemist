"""Tier 2 universal API adapter driven by an injected fake HTTP transport."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from connectors.sdk.adapter import ConnectorAdapter, ConnectorError, rows_for
from connectors.sdk.manifest import ConnectorManifest


@runtime_checkable
class JsonHttpTransport(Protocol):
    def get(self, path: str, *, timeout: float) -> Mapping[str, Any]: ...


class UniversalApiAdapter(ConnectorAdapter):
    def __init__(
        self,
        manifest: ConnectorManifest,
        transport: JsonHttpTransport,
        *,
        timeout: float = 5.0,
    ) -> None:
        if manifest.tier != 2:
            raise ValueError("universal API adapter requires tier 2 manifest")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.manifest = manifest
        self._transport = transport
        self._timeout = float(timeout)

    def health(self) -> Mapping[str, Any]:
        try:
            payload = self._transport.get("/health", timeout=self._timeout)
            status = str(payload.get("status", "unknown"))
        except Exception as exc:  # health never raises
            return {
                "status": "unhealthy",
                "connector_id": self.manifest.connector_id,
                "error": type(exc).__name__,
            }
        return {
            "status": status,
            "connector_id": self.manifest.connector_id,
            "tier": self.manifest.tier,
        }

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        self._check_entity(entity)
        path = f"/entities/{entity}"
        if since is not None:
            path += f"?since={since}"
        try:
            payload = self._transport.get(path, timeout=self._timeout)
        except Exception as exc:
            raise ConnectorError(
                f"universal API read failed for {entity}: {type(exc).__name__}"
            ) from exc
        data = payload.get("data")
        if not isinstance(data, list):
            raise ConnectorError("universal API response missing data list")
        return rows_for(data, since=since, limit=limit)
