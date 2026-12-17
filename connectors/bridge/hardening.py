"""P3.3 Bridge hardening: outbound-only, local encryption, disk retention."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

MAX_DISK_RETENTION_HOURS = 24
READ_ONLY_DB_ROLES = frozenset({"select_only", "read_only", "replica_reader"})


class BridgeHardeningError(ValueError):
    """Bridge hardening policy violation or buffer misuse."""

    def __init__(self, message: str, *, code: str = "BRIDGE_HARDENING_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class BridgeDescriptor:
    bridge_id: str
    db_role: str
    local_encryption: bool
    disk_retention_hours: int
    signed_receipts: bool
    tls_verify: bool
    replica_read_only: bool
    outbound_only: bool = True
    inbound_ports: tuple[int, ...] = ()
    encryption_key_ref: str = "BRIDGE_LOCAL_KEY"

    def to_dict(self) -> dict[str, Any]:
        return {
            "bridge_id": self.bridge_id,
            "db_role": self.db_role,
            "local_encryption": self.local_encryption,
            "disk_retention_hours": self.disk_retention_hours,
            "signed_receipts": self.signed_receipts,
            "tls_verify": self.tls_verify,
            "replica_read_only": self.replica_read_only,
            "outbound_only": self.outbound_only,
            "inbound_ports": list(self.inbound_ports),
            "encryption_key_ref": self.encryption_key_ref,
        }


def validate_bridge_hardening(descriptor: BridgeDescriptor) -> dict[str, Any]:
    blockers: list[str] = []
    if not descriptor.bridge_id.strip():
        blockers.append("bridge_id is required")
    if descriptor.db_role not in READ_ONLY_DB_ROLES:
        blockers.append("database role must be read-only (select/replica reader)")
    if not descriptor.local_encryption:
        blockers.append("local encryption must be enabled")
    if not isinstance(descriptor.disk_retention_hours, int) or not 1 <= descriptor.disk_retention_hours <= MAX_DISK_RETENTION_HOURS:
        blockers.append(
            f"disk retention must be between 1 and {MAX_DISK_RETENTION_HOURS} hours"
        )
    if not descriptor.signed_receipts:
        blockers.append("signed receipts are required")
    if not descriptor.tls_verify:
        blockers.append("TLS verification must be enabled")
    if not descriptor.replica_read_only:
        blockers.append("replica must be read-only")
    if not descriptor.outbound_only or descriptor.inbound_ports:
        blockers.append("Bridge must be outbound-only with no inbound ports")
    if not descriptor.encryption_key_ref or "=" in descriptor.encryption_key_ref or " " in descriptor.encryption_key_ref:
        blockers.append("encryption_key_ref must be an env variable name, not a secret")
    return {
        "bridge_id": descriptor.bridge_id,
        "ready": not blockers,
        "blockers": blockers,
        "outbound_only": descriptor.outbound_only,
        "inbound_ports": list(descriptor.inbound_ports),
        "disk_retention_hours": descriptor.disk_retention_hours,
    }


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(out[:length])


@dataclass(frozen=True)
class BufferedEntry:
    entry_id: str
    expires_at: str
    ciphertext: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "expires_at": self.expires_at,
            "ciphertext": "<encrypted>",
        }


class BridgeLocalBuffer:
    """Encrypted ephemeral buffer that never keeps data past local TTL."""

    def __init__(
        self,
        *,
        bridge_key: str | bytes,
        retention_hours: int,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        raw = bridge_key.encode("utf-8") if isinstance(bridge_key, str) else bytes(bridge_key)
        if len(raw) < 32:
            raise BridgeHardeningError("bridge key must be at least 32 bytes", code="CONFIG_ERROR")
        if not 1 <= retention_hours <= MAX_DISK_RETENTION_HOURS:
            raise BridgeHardeningError(
                f"retention_hours must be between 1 and {MAX_DISK_RETENTION_HOURS}",
                code="CONFIG_ERROR",
            )
        self._key = raw
        self._retention = timedelta(hours=retention_hours)
        self._clock = clock
        self._entries: dict[str, BufferedEntry] = {}
        self._nonce_by_id: dict[str, bytes] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        value = now if now is not None else self._clock()
        if value.tzinfo is None:
            raise BridgeHardeningError("time must be timezone-aware", code="CONFIG_ERROR")
        return value

    def purge_expired(self, *, now: Optional[datetime] = None) -> int:
        ts = self._now(now)
        expired = [
            entry_id
            for entry_id, entry in self._entries.items()
            if datetime.fromisoformat(entry.expires_at) <= ts
        ]
        for entry_id in expired:
            self._entries.pop(entry_id, None)
            self._nonce_by_id.pop(entry_id, None)
        return len(expired)

    def append(self, payload: bytes, *, now: Optional[datetime] = None) -> BufferedEntry:
        ts = self._now(now)
        self.purge_expired(now=ts)
        self._counter += 1
        entry_id = f"buf-{self._counter:05d}"
        nonce = os.urandom(16)
        raw = bytes(payload)
        stream = _keystream(self._key, nonce, len(raw))
        cipher = bytes(a ^ b for a, b in zip(raw, stream))
        tag = hmac.new(self._key, nonce + cipher, hashlib.sha256).digest()
        entry = BufferedEntry(
            entry_id=entry_id,
            expires_at=(ts + self._retention).isoformat(),
            ciphertext=base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii"),
        )
        self._entries[entry_id] = entry
        self._nonce_by_id[entry_id] = nonce
        return entry

    def read(self, entry_id: str, *, now: Optional[datetime] = None) -> bytes:
        ts = self._now(now)
        self.purge_expired(now=ts)
        entry = self._entries.get(entry_id)
        if entry is None:
            raise BridgeHardeningError("buffered entry is missing or expired", code="EXPIRED")
        blob = base64.urlsafe_b64decode(entry.ciphertext.encode("ascii"))
        nonce, tag, cipher = blob[:16], blob[16:48], blob[48:]
        expected = hmac.new(self._key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, tag):
            raise BridgeHardeningError("buffered entry failed integrity check", code="TAMPERED")
        stream = _keystream(self._key, nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream))

    def entry_count(self) -> int:
        return len(self._entries)

    def expires_at(self, entry_id: str) -> str:
        entry = self._entries.get(entry_id)
        if entry is None:
            raise BridgeHardeningError("buffered entry not found", code="NOT_FOUND")
        return entry.expires_at
