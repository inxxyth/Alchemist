"""Isolated pilot/testing file-drop adapter; NEVER a production connector."""

from __future__ import annotations

import csv
import io
from typing import Any, Mapping, Optional, Sequence


class PilotFileDropAdapter:
    """Pilot-only CSV drop adapter with explicit isolation flags.

    It does not implement the production ConnectorAdapter/manifest contract
    and the production registry rejects it; it may only register in the
    separate pilot registry for temporary synthetic/testing use.
    """

    pilot_only = True
    production = False
    tier = "pilot_file"

    def __init__(self, connector_id: str, csv_text: str) -> None:
        self.connector_id = connector_id
        self._rows = self._parse(csv_text)

    @staticmethod
    def _parse(csv_text: str) -> tuple[dict[str, str], ...]:
        reader = csv.DictReader(io.StringIO(csv_text))
        rows = []
        for row in reader:
            rows.append({str(k): str(v) for k, v in row.items()})
        rows.sort(key=lambda row: str(row.get("id", "")))
        return tuple(rows)

    def health(self) -> Mapping[str, Any]:
        return {
            "status": "pilot_only",
            "connector_id": self.connector_id,
            "production": False,
            "isolation": "pilot_file",
        }

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        if entity not in ("rows", "pilot_rows"):
            raise ValueError(f"unsupported pilot entity: {entity}")
        rows = [
            dict(row)
            for row in self._rows
            if since is None or str(row.get("updated_at", "")) >= str(since)
        ]
        return tuple(rows[: max(0, int(limit))])
