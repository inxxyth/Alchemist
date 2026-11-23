"""Gibbon implementation of the host adapter (G7.2).

All Gibbon-specific launch signing, roster reads, write tables, and theme
values live here.  ``main.py`` and ``web/`` never import this module directly;
they use :class:`integrations.host.HostAdapter`.
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Optional

import auth_gibbon
from connectors.base import CanonicalBatch
from integrations.gibbon import write as gibbon_write
from integrations.host import HostAdapterError, HostConfig, map_role, resolve_secret

_TARGETS = {
    "CREATE_LEAVE_REQUEST": "gibbonStaffAbsence",
    "ASSIGN_SUBSTITUTE": "gibbonStaffCoverage",
    "SEND_PARENT_NOTIFICATION": "gibbonMessenger",
    "SEND_FAMILY_DIGEST": "gibbonMessenger",
    "SEND_CAMPAIGN": "gibbonMessenger",
}


class GibbonHostAdapter:
    """Host adapter backed by Gibbon v31 SSO and the approved write helpers."""

    name = "gibbon"

    def __init__(self, config: HostConfig, *,
                 env: Optional[dict[str, str]] = None) -> None:
        self.config = config
        self._env = env

    def signing_secret(self) -> str:
        return resolve_secret(self.config.launch_secret_env, self._env)

    def launch_token(self, identity: dict[str, Any]) -> str:
        now = int(time.time())
        role = map_role(identity.get("role"), self.config.role_map)
        claims = {
            "typ": "assertion",
            "person_id": str(identity.get("person_id") or ""),
            "role": role,
            "school_id": str(identity.get("school_id") or "default"),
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
        from connectors.gibbon.connector import GibbonConnector

        connector = GibbonConnector(
            school_id=self._school_id(),
            credential_env_names=self._credential_env_names(),
        )
        return connector.pull(since)

    def write_leave(self, payload: dict[str, Any], *,
                    idempotency_key: str) -> dict[str, Any]:
        return gibbon_write.create_leave_request(
            payload, idempotency_key=idempotency_key
        )

    def write_coverage(self, payload: dict[str, Any], *,
                       idempotency_key: str) -> dict[str, Any]:
        return gibbon_write.assign_substitute(
            payload, idempotency_key=idempotency_key
        )

    def write_message(self, payload: dict[str, Any], *,
                      idempotency_key: str) -> dict[str, Any]:
        result = gibbon_write.create_messenger_draft(
            payload, idempotency_key=idempotency_key
        )
        if result.get("recipient_emails"):
            payload = {**payload, "to": ", ".join(result["recipient_emails"])}
        result["mailhog"] = gibbon_write.send_notification(payload)
        return result

    def theme(self) -> dict[str, Any]:
        return dict(self.config.theme)

    def target(self, action: str) -> Optional[str]:
        return _TARGETS.get(action)

    def preflight(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        return gibbon_write.preflight_write(action, payload)

    def _school_id(self) -> str:
        values = list((self.config.raw.get("school_id_map") or {}).values())
        return str(values[0]) if values else "default"

    def _credential_env_names(self) -> list[str]:
        names = self.config.raw.get("credential_env_names") or []
        return [str(name) for name in names]
