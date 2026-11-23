"""Second synthetic host adapter (G7.2 acceptance).

This adapter proves a new SIS can be added behind :class:`HostAdapter`
without touching ``web/`` or the API dispatch.  It reads the deterministic
G6 fixture, keeps write-back in memory (replay-safe), and exposes a distinct
theme so the same SPA renders under a non-Gibbon host.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Optional

import auth_gibbon
from connectors.base import CanonicalBatch
from integrations.host import (
    HostAdapterError,
    HostConfig,
    map_role,
    resolve_secret,
)

_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_DATASET = _ROOT / "fixtures" / "gibbon" / "synthetic_dataset.json"
_TARGETS = {
    "CREATE_LEAVE_REQUEST": "syntheticLeave",
    "ASSIGN_SUBSTITUTE": "syntheticCoverage",
    "SEND_PARENT_NOTIFICATION": "syntheticMessage",
    "SEND_FAMILY_DIGEST": "syntheticMessage",
    "SEND_CAMPAIGN": "syntheticMessage",
}
_KIND_ACTION = {
    "leave": "CREATE_LEAVE_REQUEST",
    "coverage": "ASSIGN_SUBSTITUTE",
    "message": "SEND_PARENT_NOTIFICATION",
}


class SyntheticHostAdapter:
    """In-memory host for the second-SIS acceptance test."""

    name = "synthetic"

    def __init__(self, config: HostConfig, *,
                 env: Optional[dict[str, str]] = None) -> None:
        self.config = config
        self._env = env
        self._writes: dict[str, dict[str, Any]] = {}
        self._next_id = 0

    def signing_secret(self) -> str:
        return resolve_secret(self.config.launch_secret_env, self._env)

    def launch_token(self, identity: dict[str, Any]) -> str:
        now = int(time.time())
        claims = {
            "typ": "assertion",
            "person_id": str(identity.get("person_id") or ""),
            "role": map_role(identity.get("role"), self.config.role_map),
            "school_id": str(identity.get("school_id") or self._school_id()),
            "ts": now,
            "nonce": secrets.token_hex(16),
        }
        for optional in ("name", "email"):
            if identity.get(optional):
                claims[optional] = str(identity[optional])
        return auth_gibbon.sign_payload(claims, self.signing_secret())

    def verify_launch_token(self, token: str) -> dict[str, Any]:
        try:
            return auth_gibbon.verify_assertion(
                token,
                self.signing_secret(),
                role_map=self.config.role_map,
            )
        except auth_gibbon.AuthError as exc:
            raise HostAdapterError(
                str(exc), code=getattr(exc, "code", "HOST_ERROR")) from exc

    def issue_session(self, claims: dict[str, Any]) -> str:
        return auth_gibbon.issue_session(claims, self.signing_secret())

    def verify_session(self, token: str) -> dict[str, Any]:
        try:
            return auth_gibbon.verify_session(token, self.signing_secret())
        except auth_gibbon.AuthError as exc:
            raise HostAdapterError(
                str(exc), code=getattr(exc, "code", "HOST_ERROR")) from exc

    def read_roster(self, since: Optional[str] = None) -> CanonicalBatch:
        data = self._load_dataset()
        return CanonicalBatch(
            source="synthetic",
            school_id=self._school_id(),
            students=list(data.get("students") or []),
            attendance=list(data.get("attendance") or []),
            fees=list(data.get("fees") or []),
            staff=list(data.get("staff") or []),
            leave_requests=list(data.get("absences") or []),
            meta={
                "since": since,
                "timetable_rows": len(data.get("timetable") or []),
                "is_synthetic": bool(data.get("is_synthetic")),
            },
        )

    def write_leave(self, payload: dict[str, Any], *,
                    idempotency_key: str) -> dict[str, Any]:
        return self._write("leave", payload, idempotency_key)

    def write_coverage(self, payload: dict[str, Any], *,
                       idempotency_key: str) -> dict[str, Any]:
        return self._write("coverage", payload, idempotency_key)

    def write_message(self, payload: dict[str, Any], *,
                      idempotency_key: str) -> dict[str, Any]:
        result = self._write("message", payload, idempotency_key)
        recipient = str(payload.get("to") or "").strip()
        result["recipient_emails"] = [recipient] if recipient else []
        result["mailhog"] = {"delivered": True, "provider": "synthetic"}
        return result

    def theme(self) -> dict[str, Any]:
        return dict(self.config.theme)

    def target(self, action: str) -> Optional[str]:
        return _TARGETS.get(action)

    def preflight(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if action == "SEND_PARENT_NOTIFICATION":
            ok = bool(str(payload.get("to") or "").strip())
            return {
                "checks": [{
                    "code": "RECIPIENT_PRESENT",
                    "ok": ok,
                    "severity": "blocker",
                    "detail": ("Synthetic recipient is present."
                               if ok else "No recipient email supplied."),
                    "source": "syntheticMessage",
                }],
                "context": {"recipient": {"emails": [payload.get("to")] if ok else []}},
            }
        return {"checks": [], "context": {}}

    def _school_id(self) -> str:
        values = list((self.config.raw.get("school_id_map") or {}).values())
        return str(values[0]) if values else "synthetic"

    def _dataset_path(self) -> Path:
        host = self.config.raw.get("host") or {}
        configured = os.environ.get("MSOE_SYNTHETIC_DATASET") or host.get("dataset")
        return Path(configured) if configured else _DEFAULT_DATASET

    def _load_dataset(self) -> dict[str, Any]:
        path = self._dataset_path()
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"synthetic dataset unavailable ({path}): {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"synthetic dataset must be an object ({path})")
        return data

    def _write(self, kind: str, payload: dict[str, Any],
               idempotency_key: str) -> dict[str, Any]:
        if not idempotency_key:
            raise ValueError("idempotency_key is required")
        key = f"{kind}:{idempotency_key}"
        stored = self._writes.get(key)
        if stored is not None:
            return {**stored, "idempotent": True}
        self._next_id += 1
        result = {
            "table": _TARGETS[_KIND_ACTION[kind]],
            "id": f"SYN-WRITE-{self._next_id:04d}",
            f"{kind}_id": f"SYN-{kind.upper()}-{self._next_id:04d}",
            "payload": dict(payload),
            "idempotent": False,
        }
        self._writes[key] = result
        return dict(result)

