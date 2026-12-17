"""Phase 3 P3.3 deployment profiles and BYOK envelope contract.

The same code runs in cloud, private-cloud and on-prem profiles.  The latter
two keep the full control plane inside the group's tenancy, expose no inbound
ports, encrypt data locally and support customer-managed keys (BYOK).  The
synthetic KMS here is a deterministic contract adapter; a production
deployment plugs a cloud KMS/HSM implementation into the same interface.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional

from alan_platform.tenancy import ActorContext
from gate.audit import AuditLog


class DeploymentError(ValueError):
    """Invalid deployment profile or BYOK operation."""

    def __init__(self, message: str, *, code: str = "DEPLOYMENT_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise DeploymentError("time must be timezone-aware", code="CONFIG_ERROR")
    return value


class DeploymentProfile(str, Enum):
    CLOUD = "cloud"
    PRIVATE_CLOUD = "private_cloud"
    ON_PREM = "on_prem"


@dataclass(frozen=True)
class DeploymentConfig:
    profile: DeploymentProfile
    control_plane_in_tenant: bool
    data_residency: str
    local_encryption: bool
    bridge_outbound_only: bool
    inbound_ports: tuple[int, ...] = ()
    byok_enabled: bool = False
    model_provider_agnostic: bool = True
    telemetry_export: bool = False

    def __post_init__(self) -> None:
        if not self.data_residency.strip():
            raise DeploymentError("data_residency is required", code="INVALID_INPUT")
        if isinstance(self.inbound_ports, (str, bytes)):
            raise DeploymentError("inbound_ports must be a sequence of ports", code="INVALID_INPUT")
        object.__setattr__(self, "inbound_ports", tuple(int(p) for p in self.inbound_ports))
        if any(p < 1 or p > 65535 for p in self.inbound_ports):
            raise DeploymentError("inbound ports must be between 1 and 65535", code="INVALID_INPUT")

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile.value,
            "control_plane_in_tenant": self.control_plane_in_tenant,
            "data_residency": self.data_residency,
            "local_encryption": self.local_encryption,
            "bridge_outbound_only": self.bridge_outbound_only,
            "inbound_ports": list(self.inbound_ports),
            "byok_enabled": self.byok_enabled,
            "model_provider_agnostic": self.model_provider_agnostic,
            "telemetry_export": self.telemetry_export,
        }


def validate_deployment_profile(config: DeploymentConfig) -> dict[str, Any]:
    """Return a profile validation report; never mutates the config."""
    blockers: list[str] = []
    if config.profile in (DeploymentProfile.PRIVATE_CLOUD, DeploymentProfile.ON_PREM):
        if not config.control_plane_in_tenant:
            blockers.append("control plane must run inside the group's tenancy")
    if not config.local_encryption:
        blockers.append("local encryption must be enabled")
    if not config.bridge_outbound_only or config.inbound_ports:
        blockers.append("Bridge must be outbound-only with no inbound ports")
    if not config.model_provider_agnostic:
        blockers.append("model gateway must remain provider-agnostic")
    if config.profile is DeploymentProfile.ON_PREM and not config.byok_enabled:
        blockers.append("on-prem profile requires BYOK/KMS")
    return {
        "profile": config.profile.value,
        "ready": not blockers,
        "blockers": blockers,
        "control_plane_in_tenant": config.control_plane_in_tenant,
        "inbound_ports": list(config.inbound_ports),
        "byok_enabled": config.byok_enabled,
        "residency": config.data_residency,
    }


DEFAULT_PROFILES: dict[str, DeploymentConfig] = {
    "cloud": DeploymentConfig(
        profile=DeploymentProfile.CLOUD,
        control_plane_in_tenant=False,
        data_residency="UAE",
        local_encryption=True,
        bridge_outbound_only=True,
    ),
    "private_cloud": DeploymentConfig(
        profile=DeploymentProfile.PRIVATE_CLOUD,
        control_plane_in_tenant=True,
        data_residency="UAE",
        local_encryption=True,
        bridge_outbound_only=True,
        byok_enabled=True,
    ),
    "on_prem": DeploymentConfig(
        profile=DeploymentProfile.ON_PREM,
        control_plane_in_tenant=True,
        data_residency="customer-site",
        local_encryption=True,
        bridge_outbound_only=True,
        byok_enabled=True,
    ),
}


@dataclass(frozen=True)
class WrappedEnvelope:
    tenant_key: str
    key_ref: str
    key_version: int
    nonce: str
    ciphertext: str
    tag: str

    def __repr__(self) -> str:
        return (
            f"WrappedEnvelope(tenant_key={self.tenant_key!r}, key_ref={self.key_ref!r}, "
            f"key_version={self.key_version}, ciphertext=<redacted>)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_key": self.tenant_key,
            "key_ref": self.key_ref,
            "key_version": self.key_version,
            "nonce": self.nonce,
            "ciphertext": self.ciphertext,
            "tag": self.tag,
        }


def _xor_stream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        chunk = data[len(out) : len(out) + len(block)]
        out.extend(a ^ b for a, b in zip(chunk, block))
        counter += 1
    return bytes(out)


class SyntheticKms:
    """Deterministic KMS/HSM adapter used for synthetic tests only."""

    def __init__(self, *, root_secret: str | bytes) -> None:
        raw = root_secret.encode("utf-8") if isinstance(root_secret, str) else bytes(root_secret)
        if len(raw) < 32:
            raise DeploymentError("BYOK root secret must be at least 32 bytes", code="CONFIG_ERROR")
        self._root = raw

    def derive(self, tenant_key: str, key_ref: str, version: int) -> bytes:
        return hmac.new(
            self._root,
            f"byok|{tenant_key}|{key_ref}|v{version}".encode("utf-8"),
            hashlib.sha256,
        ).digest()

    def wrap(
        self, *, tenant_key: str, key_ref: str, version: int, plaintext: bytes, nonce: bytes
    ) -> WrappedEnvelope:
        key = self.derive(tenant_key, key_ref, version)
        ciphertext = _xor_stream(plaintext, key, nonce)
        tag = hmac.new(key, nonce + ciphertext, hashlib.sha256).hexdigest()
        return WrappedEnvelope(
            tenant_key=tenant_key,
            key_ref=key_ref,
            key_version=version,
            nonce=base64.urlsafe_b64encode(nonce).decode("ascii"),
            ciphertext=base64.urlsafe_b64encode(ciphertext).decode("ascii"),
            tag=tag,
        )

    def unwrap(self, envelope: WrappedEnvelope) -> bytes:
        key = self.derive(envelope.tenant_key, envelope.key_ref, envelope.key_version)
        nonce = base64.urlsafe_b64decode(envelope.nonce.encode("ascii"))
        ciphertext = base64.urlsafe_b64decode(envelope.ciphertext.encode("ascii"))
        expected = hmac.new(key, nonce + ciphertext, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, envelope.tag):
            raise DeploymentError("BYOK envelope authentication failed", code="TAMPERED")
        return _xor_stream(ciphertext, key, nonce)


@dataclass(frozen=True)
class TenantKeyRecord:
    tenant_key: str
    key_ref: str
    active_version: int
    created_at: str
    rotated_at: Optional[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_key": self.tenant_key,
            "key_ref": self.key_ref,
            "active_version": self.active_version,
            "created_at": self.created_at,
            "rotated_at": self.rotated_at,
        }


class ByokKeyManager:
    """Tenant-scoped envelope encryption with rotation and audit receipts."""

    def __init__(
        self,
        *,
        kms: SyntheticKms,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._kms = kms
        self._audit = audit
        self._clock = clock
        self._keys: dict[tuple[str, str], TenantKeyRecord] = {}

    @staticmethod
    def _tenant_key(actor: ActorContext) -> str:
        return f"{actor.group_id}/{actor.school_id}"

    def register_key(
        self, actor: ActorContext, *, key_ref: str, now: Optional[datetime] = None
    ) -> TenantKeyRecord:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role(
            "it_admin", "dpo", "principal", "group_director"
        ):
            raise DeploymentError(
                "only IT admin, DPO or leadership can register a BYOK key",
                code="AUTHORIZATION_DENIED",
            )
        if not key_ref.strip() or "/" in key_ref or " " in key_ref:
            raise DeploymentError(
                "key_ref must be a non-empty key alias (no secrets)", code="INVALID_INPUT"
            )
        tenant = self._tenant_key(actor)
        if (tenant, key_ref) in self._keys:
            raise DeploymentError("key_ref already registered for tenant", code="ALREADY_EXISTS")
        record = TenantKeyRecord(
            tenant_key=tenant,
            key_ref=key_ref,
            active_version=1,
            created_at=ts.isoformat(),
            rotated_at=None,
        )
        self._keys[(tenant, key_ref)] = record
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.byok_registered",
            subject_id=key_ref,
            payload={"tenant_key": tenant, "key_ref": key_ref, "version": 1},
            occurred_at=ts,
        )
        return record

    def _record(self, actor: ActorContext, key_ref: str) -> TenantKeyRecord:
        record = self._keys.get((self._tenant_key(actor), key_ref))
        if record is None:
            raise DeploymentError("BYOK key not registered for tenant", code="NOT_FOUND")
        return record

    def rotate_key(
        self, actor: ActorContext, *, key_ref: str, now: Optional[datetime] = None
    ) -> TenantKeyRecord:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role("it_admin", "dpo", "principal"):
            raise DeploymentError("not authorised to rotate BYOK keys", code="AUTHORIZATION_DENIED")
        record = self._record(actor, key_ref)
        updated = TenantKeyRecord(
            tenant_key=record.tenant_key,
            key_ref=record.key_ref,
            active_version=record.active_version + 1,
            created_at=record.created_at,
            rotated_at=ts.isoformat(),
        )
        self._keys[(record.tenant_key, key_ref)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.byok_rotated",
            subject_id=key_ref,
            payload={"tenant_key": record.tenant_key, "key_version": updated.active_version},
            occurred_at=ts,
        )
        return updated

    def wrap(
        self,
        actor: ActorContext,
        *,
        key_ref: str,
        plaintext: bytes,
        nonce: Optional[bytes] = None,
        now: Optional[datetime] = None,
    ) -> WrappedEnvelope:
        _aware(now, self._clock)
        record = self._record(actor, key_ref)
        use_nonce = nonce if nonce is not None else os.urandom(16)
        if len(use_nonce) < 12:
            raise DeploymentError("nonce must be at least 12 bytes", code="INVALID_INPUT")
        return self._kms.wrap(
            tenant_key=record.tenant_key,
            key_ref=key_ref,
            version=record.active_version,
            plaintext=bytes(plaintext),
            nonce=use_nonce,
        )

    def unwrap(self, actor: ActorContext, envelope: WrappedEnvelope) -> bytes:
        tenant = self._tenant_key(actor)
        if envelope.tenant_key != tenant:
            raise DeploymentError("cross-tenant BYOK envelope denied", code="TENANT_DENIED")
        record = self._keys.get((tenant, envelope.key_ref))
        if record is None:
            raise DeploymentError("BYOK key not registered for tenant", code="NOT_FOUND")
        if envelope.key_version < 1 or envelope.key_version > record.active_version:
            raise DeploymentError("unknown BYOK key version", code="INVALID_KEY_VERSION")
        return self._kms.unwrap(envelope)

    def inventory(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        tenant = self._tenant_key(actor)
        return tuple(
            record.to_dict()
            for (key_tenant, _ref), record in sorted(self._keys.items())
            if key_tenant == tenant
        )
