"""Bridge deployment manifest generator (outbound-only, no inbound ports)."""
from __future__ import annotations

from typing import Any, Sequence

from connectors.bridge.hardening import (
    BridgeDescriptor,
    validate_bridge_hardening,
)


class BridgeDeploymentError(ValueError):
    def __init__(self, message: str, *, code: str = "BRIDGE_DEPLOYMENT_ERROR") -> None:
        super().__init__(message)
        self.code = code


def bridge_deployment_manifest(
    descriptor: BridgeDescriptor,
    *,
    allowed_outbound_hosts: Sequence[str],
    image: str = "ghcr.io/alchemist/alan-bridge:1.0.0",
) -> dict[str, Any]:
    validation = validate_bridge_hardening(descriptor)
    if not validation["ready"]:
        raise BridgeDeploymentError(
            "Bridge hardening checks failed: " + "; ".join(validation["blockers"]),
            code="BRIDGE_HARDENING_BLOCKED",
        )
    hosts = [str(host).strip() for host in allowed_outbound_hosts if str(host).strip()]
    if not hosts:
        raise BridgeDeploymentError(
            "Bridge deployment needs at least one outbound allowlisted host",
            code="BRIDGE_OUTBOUND_REQUIRED",
        )
    for host in hosts:
        if "://" in host or "/" in host or " " in host:
            raise BridgeDeploymentError(
                "allowed_outbound_hosts entries must be hostnames only",
                code="INVALID_OUTBOUND_HOST",
            )
        if host.startswith("127.0.0.1") or host in ("localhost", "0.0.0.0", "::"):
            raise BridgeDeploymentError(
                "Bridge cannot target a loopback or wildcard host",
                code="INVALID_OUTBOUND_HOST",
            )
    return {
        "kind": "AlanBridgeDeployment",
        "bridge_id": descriptor.bridge_id,
        "image": image,
        "network": {
            "outbound_only": True,
            "published_ports": [],
            "listen_ports": [],
            "tls_verify": True,
            "allowed_outbound_hosts": sorted(set(hosts)),
        },
        "environment": {
            "bridge_id": descriptor.bridge_id,
            "db_role": descriptor.db_role,
            "disk_retention_hours": descriptor.disk_retention_hours,
            "local_encryption": True,
            "signed_receipts": True,
            "local_key_env_name": descriptor.encryption_key_ref,
        },
        "mounts": [
            {
                "name": "bridge-buffer",
                "container_path": "/var/lib/alan-bridge/buffer",
                "type": "tmpfs",
                "options": ["size=64m", "mode=0700"],
            }
        ],
        "security": {
            "read_only_root_filesystem": True,
            "no_new_privileges": True,
            "drop_capabilities": ["ALL"],
            "run_as_non_root": True,
            "inbound_ports": [],
        },
        "healthcheck": {
            "command": ["alan-bridge", "healthcheck", "--outbound-only"],
            "interval_seconds": 60,
            "timeout_seconds": 5,
        },
        "secrets_policy": "env-variable names only; no secret values are present in the manifest",
        "hardening": validation,
    }
