"""Connector adapter contract: read-only Phase 0, writes fail closed."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping, Optional, Sequence

from connectors.sdk.manifest import ConnectorManifest


class ConnectorError(Exception):
    """Typed connector failure."""


class ConnectorWriteBlocked(ConnectorError):
    def __init__(self, message: str = "connector writes require the Gate outbox path") -> None:
        super().__init__(message)
        self.code = "CONNECTOR_WRITE_BLOCKED"


class ConnectorAdapter(ABC):
    manifest: ConnectorManifest

    @abstractmethod
    def health(self) -> Mapping[str, Any]:
        """Return a health snapshot; never raises."""

    @abstractmethod
    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        """Read rows for a declared entity."""

    def write(
        self,
        *,
        action: str,
        payload: Mapping[str, Any],
        approval_token: Optional[str] = None,
        lease: Any = None,
    ) -> Any:
        """Phase 0 adapters have no direct write path; route through Gate."""
        raise ConnectorWriteBlocked(
            "direct connector writes are blocked; stage through The Gate "
            "and the replay-safe outbox"
        )

    def _check_entity(self, entity: str) -> None:
        if entity not in self.manifest.read_entities:
            raise ConnectorError(
                f"entity {entity!r} is not declared by {self.manifest.connector_id}"
            )


def rows_for(
    rows: Sequence[Mapping[str, Any]],
    *,
    since: Optional[str] = None,
    limit: int = 100,
    cursor_field: str = "updated_at",
) -> tuple[Mapping[str, Any], ...]:
    filtered = [
        dict(row)
        for row in rows
        if since is None or str(row.get(cursor_field, "")) >= str(since)
    ]
    filtered.sort(key=lambda row: str(row.get("id", "")))
    return tuple(filtered[: max(0, int(limit))])
