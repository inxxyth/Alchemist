"""Tenant-scoped connector certification and health persistence (JSON store).

The store is deliberately dependency-free and uses atomic replace so a crash
cannot leave a half-written registry.  It stores only metadata; credential
values are rejected so a health snapshot can never leak secrets to disk.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

_SECRET_KEY_MARKERS = ("secret", "password", "token", "credential", "api_key", "apikey")


class ConnectorStoreError(ValueError):
    def __init__(self, message: str, *, code: str = "CONNECTOR_STORE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _check_payload(value: Any, *, path: str = "") -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in _SECRET_KEY_MARKERS) and "env_name" not in lowered:
                raise ConnectorStoreError(
                    f"connector state cannot persist secret-like field {path}{key}",
                    code="SECRET_IN_STATE",
                )
            _check_payload(nested, path=f"{path}{key}.")
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_payload(item, path=path)
    elif isinstance(value, str) and ("Bearer " in value or value.startswith("sk-")):
        raise ConnectorStoreError(
            f"connector state cannot persist secret-like value at {path.rstrip('.')}",
            code="SECRET_IN_STATE",
        )


class ConnectorStateStore:
    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._path = Path(path)
        self._clock = clock
        self._data: dict[str, Any] = {"version": 1, "certifications": {}, "health": {}}
        if self._path.exists():
            self._load()

    def _load(self) -> None:
        try:
            loaded = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConnectorStoreError("connector state file could not be read", code="STATE_CORRUPT") from exc
        if not isinstance(loaded, dict) or loaded.get("version") != 1:
            raise ConnectorStoreError("connector state file has an unsupported version", code="STATE_CORRUPT")
        certs = loaded.get("certifications")
        health = loaded.get("health")
        if not isinstance(certs, dict) or not isinstance(health, dict):
            raise ConnectorStoreError("connector state file is malformed", code="STATE_CORRUPT")
        self._data = {"version": 1, "certifications": dict(certs), "health": dict(health)}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, sort_keys=True, separators=(",", ":"))
        fd, temp_name = tempfile.mkstemp(prefix=".connector-state-", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    @staticmethod
    def _key(group_id: str, school_id: str, connector_id: str) -> str:
        for label, value in (("group_id", group_id), ("school_id", school_id), ("connector_id", connector_id)):
            if not isinstance(value, str) or not value.strip():
                raise ConnectorStoreError(f"{label} is required", code="INVALID_KEY")
        return f"{group_id}|{school_id}|{connector_id}"

    def record_certification(
        self,
        *,
        group_id: str,
        school_id: str,
        connector_id: str,
        status: str,
        version: str,
        evidence: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if status not in ("sandbox-contract", "shadow-verified", "certified", "paused-drift"):
            raise ConnectorStoreError("unknown certification status", code="INVALID_STATUS")
        payload = dict(evidence or {})
        _check_payload(payload)
        ts = now if now is not None else self._clock()
        record = {
            "group_id": group_id,
            "school_id": school_id,
            "connector_id": connector_id,
            "status": status,
            "version": version,
            "evidence": payload,
            "updated_at": ts.isoformat(),
        }
        key = self._key(group_id, school_id, connector_id)
        existing = self._data["certifications"].get(key)
        if existing and existing.get("status") == "paused-drift" and status == "certified":
            raise ConnectorStoreError(
                "a drift-paused connector requires a re-verified mapping before certification",
                code="DRIFT_REVERIFY_REQUIRED",
            )
        self._data["certifications"][key] = record
        self._save()
        return record

    def record_health(
        self,
        *,
        group_id: str,
        school_id: str,
        connector_id: str,
        snapshot: Mapping[str, Any],
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        payload = dict(snapshot)
        _check_payload(payload)
        ts = now if now is not None else self._clock()
        record = {
            "group_id": group_id,
            "school_id": school_id,
            "connector_id": connector_id,
            "snapshot": payload,
            "observed_at": ts.isoformat(),
        }
        key = self._key(group_id, school_id, connector_id)
        self._data["health"][key] = record
        self._save()
        return record

    def certification(self, group_id: str, school_id: str, connector_id: str) -> Optional[dict[str, Any]]:
        return self._data["certifications"].get(self._key(group_id, school_id, connector_id))

    def health(self, group_id: str, school_id: str, connector_id: str) -> Optional[dict[str, Any]]:
        return self._data["health"].get(self._key(group_id, school_id, connector_id))

    def list_for_tenant(self, group_id: str, school_id: str) -> dict[str, Any]:
        prefix = f"{group_id}|{school_id}|"
        return {
            "certifications": {
                key.split("|", 2)[2]: value
                for key, value in sorted(self._data["certifications"].items())
                if key.startswith(prefix)
            },
            "health": {
                key.split("|", 2)[2]: value
                for key, value in sorted(self._data["health"].items())
                if key.startswith(prefix)
            },
        }
