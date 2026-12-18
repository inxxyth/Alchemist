"""Phase 5 P5.8 production security primitives.

This module is intentionally synthetic/local by default and never imports a
third-party crypto library. It reuses the existing ``alan_platform.deployment``
``SyntheticKms``/``ByokKeyManager`` contracts for a local stand-in KMS and
envelope encryption; a real cloud KMS/HSM is an external adapter that must be
configured outside this codebase. Nothing here claims a production HSM, a
malware scanner or a real penetration test.

Safety rules enforced here:

- plaintext, key material, tokens, passwords, DSNs and raw PII never appear in
  ``repr`` output, exceptions, findings or log records;
- encrypted D4 fields are bound to tenant, field name, record id and caller AAD;
- uploads are validated as bytes before any storage call (no filesystem/network
  writes in this module);
- security headers/CSP/CORS/CSRF and request body limits are pure ASGI and safe
  to install around an existing FastAPI application without duplicate headers.
"""
from __future__ import annotations

import binascii
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, NoReturn, Protocol, Sequence
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from alan_platform.deployment import (
    ByokKeyManager,
    DeploymentError,
    SyntheticKms,
    TenantKeyRecord,
    WrappedEnvelope,
)
from alan_platform.pii import (
    D4_KEY_MARKERS,
    Redaction,
    ScrubResult,
    scrub_text,
)
from alan_platform.policy import MASKED_D4_FIELDS
from alan_platform.tenancy import ActorContext
from app.config import (
    APP_ENVS,
    AUTH_MODES,
    MIN_SESSION_SECRET_LENGTH,
    ConfigError,
    Settings,
)
from app.errors import error_payload
from app.middleware import new_request_id, sanitize_request_id

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Errors and safe helpers
# ---------------------------------------------------------------------------


class SecurityError(Exception):
    """Safe security failure. The message is plain language, never a raw value."""

    def __init__(self, code: str, message: str) -> None:
        if not message.strip() or message.strip().upper() == code:
            raise ValueError("SecurityError message must be plain language, not a bare code.")
        super().__init__(message)
        self.code = code
        self.message = message

    def __repr__(self) -> str:
        return f"SecurityError(code={self.code!r}, message={self.message!r})"


class SecurityConfigError(ConfigError):
    """Fail-closed security configuration error; messages name env vars only."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# KMS adapter contract and synthetic local implementation
# ---------------------------------------------------------------------------


class KmsAdapter(Protocol):
    """Minimal KMS adapter shape compatible with ``SyntheticKms``.

    A production cloud KMS/HSM adapter implements this protocol outside this
    module. No real HSM is present or claimed here.
    """

    provider: str
    is_synthetic: bool

    def derive(self, tenant_key: str, key_ref: str, version: int) -> bytes: ...

    def wrap(
        self,
        *,
        tenant_key: str,
        key_ref: str,
        version: int,
        plaintext: bytes,
        nonce: bytes,
    ) -> WrappedEnvelope: ...

    def unwrap(self, envelope: WrappedEnvelope) -> bytes: ...


class SyntheticLocalKms(SyntheticKms):
    """Explicit synthetic/local KMS adapter reusing ``SyntheticKms``.

    This is a deterministic local encryption stand-in for tests and sandbox
    runs. It is not a production HSM or cloud KMS. The root secret is never
    rendered in ``repr`` or error messages.
    """

    provider = "synthetic-local"
    is_synthetic = True

    def __repr__(self) -> str:
        return "SyntheticLocalKms(provider='synthetic-local', root=<redacted>)"


class ExternalKmsAdapter:
    """Fail-closed stub for a future cloud KMS/HSM adapter.

    Real provider wiring is an external configuration item (E9). Until one is
    injected and configured, every operation refuses in plain language and no
    network call is attempted.
    """

    is_synthetic = False

    def __init__(self, *, provider: str) -> None:
        cleaned = provider.strip() if isinstance(provider, str) else ""
        if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
            raise SecurityError(
                "INVALID_KMS_PROVIDER",
                "A KMS provider name without spaces is required to select an external key service.",
            )
        self.provider = cleaned

    def __repr__(self) -> str:
        return f"ExternalKmsAdapter(provider={self.provider!r}, configured=False)"

    def _not_configured(self) -> NoReturn:
        raise SecurityError(
            "KMS_NOT_CONFIGURED",
            "No external key service is connected in this build, so encrypted fields cannot be read or written here.",
        )

    def derive(self, tenant_key: str, key_ref: str, version: int) -> bytes:
        self._not_configured()

    def wrap(
        self,
        *,
        tenant_key: str,
        key_ref: str,
        version: int,
        plaintext: bytes,
        nonce: bytes,
    ) -> WrappedEnvelope:
        self._not_configured()

    def unwrap(self, envelope: WrappedEnvelope) -> bytes:
        self._not_configured()


ENCRYPTED_FIELD_SCHEME = "synthetic-local-hmac-stream-v1"


@dataclass(frozen=True)
class EncryptedField:
    """Serializable encrypted-field envelope with a redacted representation."""

    scheme: str
    tenant_key: str
    key_ref: str
    key_version: int
    nonce: str
    ciphertext: str
    tag: str

    def __repr__(self) -> str:
        return (
            f"EncryptedField(scheme={self.scheme!r}, key_ref={self.key_ref!r}, "
            f"key_version={self.key_version}, ciphertext=<redacted>)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "scheme": self.scheme,
            "tenant_key": self.tenant_key,
            "key_ref": self.key_ref,
            "key_version": self.key_version,
            "nonce": self.nonce,
            "ciphertext": self.ciphertext,
            "tag": self.tag,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EncryptedField":
        if not isinstance(data, Mapping):
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The encrypted field record is malformed and cannot be read.",
            )
        required = ("scheme", "tenant_key", "key_ref", "key_version", "nonce", "ciphertext", "tag")
        for key in required:
            if key not in data:
                raise SecurityError(
                    "INVALID_ENVELOPE",
                    "The encrypted field record is missing required protection metadata.",
                )
        scheme = data["scheme"]
        tenant_key = data["tenant_key"]
        key_ref = data["key_ref"]
        key_version = data["key_version"]
        nonce = data["nonce"]
        ciphertext = data["ciphertext"]
        tag = data["tag"]
        if (
            not isinstance(scheme, str)
            or not isinstance(tenant_key, str)
            or not tenant_key
            or not isinstance(key_ref, str)
            or not key_ref
            or type(key_version) is not int
            or key_version < 1
            or not isinstance(nonce, str)
            or not nonce
            or not isinstance(ciphertext, str)
            or not ciphertext
            or not isinstance(tag, str)
            or not tag
        ):
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The encrypted field record has invalid protection metadata and cannot be read.",
            )
        return cls(
            scheme=scheme,
            tenant_key=tenant_key,
            key_ref=key_ref,
            key_version=key_version,
            nonce=nonce,
            ciphertext=ciphertext,
            tag=tag,
        )


_DEPLOYMENT_ERROR_MESSAGES: dict[str, str] = {
    "TENANT_DENIED": "This encrypted field belongs to a different school and cannot be read here.",
    "TAMPERED": "The encrypted field failed its integrity check and was not read.",
    "NOT_FOUND": "The encryption key is not registered for this school.",
    "INVALID_KEY_VERSION": "The encrypted field uses an unknown key version and was not read.",
    "AUTHORIZATION_DENIED": "Your role does not allow managing encryption keys.",
    "ALREADY_EXISTS": "That encryption key name is already registered for this school.",
    "INVALID_INPUT": "The encryption request is not valid.",
    "CONFIG_ERROR": "The encryption configuration is not valid.",
    "INVALID_KEY_ALIAS": "The encryption key name is not valid.",
}


def _translate_deployment_error(exc: DeploymentError) -> SecurityError:
    code = exc.code if exc.code in _DEPLOYMENT_ERROR_MESSAGES else "SECURITY_ERROR"
    message = _DEPLOYMENT_ERROR_MESSAGES.get(
        code, "The encryption operation could not be completed safely."
    )
    return SecurityError(code, message)


def _validate_key_alias(key_ref: str) -> str:
    if (
        not isinstance(key_ref, str)
        or not key_ref.strip()
        or key_ref != key_ref.strip()
        or "/" in key_ref
        or any(ch.isspace() or ord(ch) < 32 for ch in key_ref)
    ):
        raise SecurityError(
            "INVALID_KEY_ALIAS",
            "The encryption key name must be a short alias with no spaces or slashes.",
        )
    return key_ref


def _canonical_aad(
    *,
    tenant_key: str,
    field: str,
    record_id: str,
    extra_aad: Mapping[str, str] | None,
) -> bytes:
    if not isinstance(field, str) or not field.strip():
        raise SecurityError(
            "INVALID_AAD",
            "A field name is required to encrypt or decrypt a sensitive value.",
        )
    if not isinstance(record_id, str) or not record_id.strip():
        raise SecurityError(
            "INVALID_AAD",
            "A record identifier is required to encrypt or decrypt a sensitive value.",
        )
    extras: dict[str, str] = {}
    if extra_aad is not None:
        if not isinstance(extra_aad, Mapping):
            raise SecurityError(
                "INVALID_AAD",
                "Additional encryption context must be text key/value pairs.",
            )
        for key, value in sorted(extra_aad.items(), key=lambda item: str(item[0])):
            if not isinstance(key, str) or not isinstance(value, str):
                raise SecurityError(
                    "INVALID_AAD",
                    "Additional encryption context must be text key/value pairs.",
                )
            extras[key] = value
    document = {
        "v": 1,
        "tenant": tenant_key,
        "field": field,
        "record": record_id,
        "extra": extras,
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    if len(encoded) > 8192:
        raise SecurityError(
            "INVALID_AAD",
            "The encryption context is too large; shorten the field, record or extra metadata.",
        )
    return encoded


class D4FieldCipher:
    """Tenant-bound D4/sensitive field encryption using the existing BYOK manager.

    Reuses ``ByokKeyManager`` for key registration, rotation, tenant checks,
    version checks and authenticated envelope wrapping. The AAD frame is bound
    to the tenant, field name, record identifier and optional caller context so
    a ciphertext copied to another record or field is refused.
    """

    def __init__(
        self,
        *,
        kms: KmsAdapter,
        audit: Any,
        key_ref: str = "d4-field-key",
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._key_ref = _validate_key_alias(key_ref)
        self._kms = kms
        self._clock = clock
        self._manager = ByokKeyManager(kms=kms, audit=audit, clock=clock)

    def __repr__(self) -> str:
        mode = "synthetic-local" if getattr(self._kms, "is_synthetic", False) else "external"
        return f"D4FieldCipher(key_ref={self._key_ref!r}, mode={mode!r})"

    @property
    def key_ref(self) -> str:
        return self._key_ref

    @property
    def is_synthetic(self) -> bool:
        return bool(getattr(self._kms, "is_synthetic", False))

    @staticmethod
    def _tenant_key(actor: ActorContext) -> str:
        return f"{actor.group_id}/{actor.school_id}"

    def register_tenant_key(
        self,
        actor: ActorContext,
        *,
        key_ref: str | None = None,
        now: datetime | None = None,
    ) -> TenantKeyRecord:
        alias = _validate_key_alias(key_ref or self._key_ref)
        try:
            return self._manager.register_key(actor, key_ref=alias, now=now)
        except DeploymentError as exc:
            raise _translate_deployment_error(exc) from exc

    def rotate_tenant_key(
        self,
        actor: ActorContext,
        *,
        key_ref: str | None = None,
        now: datetime | None = None,
    ) -> TenantKeyRecord:
        alias = _validate_key_alias(key_ref or self._key_ref)
        try:
            return self._manager.rotate_key(actor, key_ref=alias, now=now)
        except DeploymentError as exc:
            raise _translate_deployment_error(exc) from exc

    def encrypt_bytes(
        self,
        actor: ActorContext,
        *,
        field: str,
        record_id: str,
        value: bytes,
        extra_aad: Mapping[str, str] | None = None,
        key_ref: str | None = None,
        nonce: bytes | None = None,
        now: datetime | None = None,
    ) -> EncryptedField:
        if not isinstance(value, (bytes, bytearray, memoryview)):
            raise SecurityError(
                "INVALID_INPUT",
                "Sensitive field values must be supplied as bytes or text.",
            )
        alias = _validate_key_alias(key_ref or self._key_ref)
        tenant_key = self._tenant_key(actor)
        aad = _canonical_aad(
            tenant_key=tenant_key,
            field=field,
            record_id=record_id,
            extra_aad=extra_aad,
        )
        frame = len(aad).to_bytes(4, "big") + aad + bytes(value)
        try:
            wrapped = self._manager.wrap(
                actor,
                key_ref=alias,
                plaintext=frame,
                nonce=nonce,
                now=now,
            )
        except DeploymentError as exc:
            raise _translate_deployment_error(exc) from exc
        return EncryptedField(
            scheme=ENCRYPTED_FIELD_SCHEME,
            tenant_key=wrapped.tenant_key,
            key_ref=wrapped.key_ref,
            key_version=wrapped.key_version,
            nonce=wrapped.nonce,
            ciphertext=wrapped.ciphertext,
            tag=wrapped.tag,
        )

    def encrypt_text(
        self,
        actor: ActorContext,
        *,
        field: str,
        record_id: str,
        value: str,
        extra_aad: Mapping[str, str] | None = None,
        key_ref: str | None = None,
        nonce: bytes | None = None,
        now: datetime | None = None,
    ) -> EncryptedField:
        if not isinstance(value, str):
            raise SecurityError(
                "INVALID_INPUT",
                "Sensitive text fields must be supplied as text.",
            )
        return self.encrypt_bytes(
            actor,
            field=field,
            record_id=record_id,
            value=value.encode("utf-8"),
            extra_aad=extra_aad,
            key_ref=key_ref,
            nonce=nonce,
            now=now,
        )

    def decrypt_bytes(
        self,
        actor: ActorContext,
        envelope: EncryptedField | Mapping[str, Any],
        *,
        field: str,
        record_id: str,
        extra_aad: Mapping[str, str] | None = None,
        key_ref: str | None = None,
    ) -> bytes:
        if isinstance(envelope, EncryptedField):
            env = envelope
        elif isinstance(envelope, Mapping):
            env = EncryptedField.from_dict(envelope)
        else:
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The encrypted field record is malformed and cannot be read.",
            )
        if env.scheme != ENCRYPTED_FIELD_SCHEME:
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The encrypted field uses an unsupported protection scheme.",
            )
        tenant_key = self._tenant_key(actor)
        if env.tenant_key != tenant_key:
            raise SecurityError(
                "TENANT_DENIED",
                "This encrypted field belongs to a different school and cannot be read here.",
            )
        alias = _validate_key_alias(key_ref or self._key_ref)
        if env.key_ref != alias:
            raise SecurityError(
                "KEY_REF_MISMATCH",
                "This encrypted field was protected with a different key name and cannot be read here.",
            )
        wrapped = WrappedEnvelope(
            tenant_key=env.tenant_key,
            key_ref=env.key_ref,
            key_version=env.key_version,
            nonce=env.nonce,
            ciphertext=env.ciphertext,
            tag=env.tag,
        )
        try:
            frame = self._manager.unwrap(actor, wrapped)
        except DeploymentError as exc:
            raise _translate_deployment_error(exc) from exc
        except (ValueError, TypeError, binascii.Error) as exc:
            raise SecurityError(
                "TAMPERED",
                "The encrypted field failed its integrity check and was not read.",
            ) from exc
        if len(frame) < 4:
            raise SecurityError(
                "TAMPERED",
                "The encrypted field failed its integrity check and was not read.",
            )
        aad_length = int.from_bytes(frame[:4], "big")
        if aad_length <= 0 or 4 + aad_length > len(frame):
            raise SecurityError(
                "TAMPERED",
                "The encrypted field failed its integrity check and was not read.",
            )
        aad_bytes = frame[4 : 4 + aad_length]
        payload = frame[4 + aad_length :]
        expected_aad = _canonical_aad(
            tenant_key=tenant_key,
            field=field,
            record_id=record_id,
            extra_aad=extra_aad,
        )
        if not hmac.compare_digest(aad_bytes, expected_aad):
            raise SecurityError(
                "AAD_MISMATCH",
                "This encrypted field is bound to a different record or field and was not read here.",
            )
        return payload

    def decrypt_text(
        self,
        actor: ActorContext,
        envelope: EncryptedField | Mapping[str, Any],
        *,
        field: str,
        record_id: str,
        extra_aad: Mapping[str, str] | None = None,
        key_ref: str | None = None,
    ) -> str:
        payload = self.decrypt_bytes(
            actor,
            envelope,
            field=field,
            record_id=record_id,
            extra_aad=extra_aad,
            key_ref=key_ref,
        )
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The decrypted field is not valid text and was not returned.",
            ) from exc


SENSITIVE_FIELD_MARKERS = tuple(sorted(set(D4_KEY_MARKERS) | set(MASKED_D4_FIELDS)))


def is_sensitive_field(name: str) -> bool:
    """Return True when a field name is a D4/sensitive field marker."""

    if not isinstance(name, str):
        raise TypeError("field name must be a string")
    lowered = name.lower()
    return any(marker in lowered for marker in SENSITIVE_FIELD_MARKERS)


def encrypt_record_fields(
    cipher: D4FieldCipher,
    actor: ActorContext,
    record: Mapping[str, Any],
    *,
    record_id: str,
    fields: Iterable[str] | None = None,
    extra_aad: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Return a copy of ``record`` with D4/sensitive text fields encrypted.

    This helper works on top-level fields and is intentionally storage-agnostic;
    repositories/routes can persist the resulting envelope dictionaries in
    existing JSONB columns without a schema rewrite.
    """

    if not isinstance(record, Mapping):
        raise SecurityError("INVALID_INPUT", "A record mapping is required for field encryption.")
    selected = (
        sorted({str(name) for name in fields})
        if fields is not None
        else sorted(str(key) for key in record if is_sensitive_field(str(key)))
    )
    out = dict(record)
    encrypted_names: list[str] = []
    for name in selected:
        if name not in out:
            raise SecurityError(
                "INVALID_INPUT",
                "A requested sensitive field is missing from the record.",
            )
        value = out[name]
        if value is None:
            continue
        if not isinstance(value, str):
            raise SecurityError(
                "INVALID_INPUT",
                "Sensitive record fields must be text values before encryption.",
            )
        envelope = cipher.encrypt_text(
            actor,
            field=name,
            record_id=record_id,
            value=value,
            extra_aad=extra_aad,
            now=now,
        )
        out[name] = envelope.to_dict()
        encrypted_names.append(name)
    return out, tuple(encrypted_names)


def decrypt_record_fields(
    cipher: D4FieldCipher,
    actor: ActorContext,
    record: Mapping[str, Any],
    *,
    record_id: str,
    fields: Iterable[str] | None = None,
    extra_aad: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return a copy of ``record`` with encrypted D4/sensitive fields decrypted."""

    if not isinstance(record, Mapping):
        raise SecurityError("INVALID_INPUT", "A record mapping is required for field decryption.")
    out = dict(record)
    if fields is not None:
        selected = sorted({str(name) for name in fields})
    else:
        selected = sorted(
            str(key)
            for key, value in record.items()
            if isinstance(value, Mapping) and value.get("scheme") == ENCRYPTED_FIELD_SCHEME
        )
    for name in selected:
        if name not in out:
            raise SecurityError(
                "INVALID_ENVELOPE",
                "A requested encrypted field is missing from the record.",
            )
        value = out[name]
        if not isinstance(value, Mapping):
            raise SecurityError(
                "INVALID_ENVELOPE",
                "The encrypted field record is malformed and cannot be read.",
            )
        out[name] = cipher.decrypt_text(
            actor,
            value,
            field=name,
            record_id=record_id,
            extra_aad=extra_aad,
        )
    return out


# ---------------------------------------------------------------------------
# Configuration validation on top of app.config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConfigIssue:
    code: str
    message: str


@dataclass(frozen=True)
class SecurityConfigReport:
    ok: bool
    issues: tuple[ConfigIssue, ...]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "issues": [{"code": issue.code, "message": issue.message} for issue in self.issues],
        }


def _safe_origin(origin: object, *, production: bool) -> bool:
    if not isinstance(origin, str) or not origin or origin == "*":
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in origin):
        return False
    try:
        parts = urlsplit(origin)
        _ = parts.port
    except ValueError:
        return False
    schemes = {"https"} if production else {"http", "https"}
    return (
        parts.scheme in schemes
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
        and parts.path == ""
        and not parts.query
        and not parts.fragment
    )


def _safe_database_url(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if any(ch.isspace() for ch in value):
        return False
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return False
    return parts.scheme in {"postgresql", "postgres"} and bool(parts.hostname) and parts.path not in {"", "/"}


def validate_security_config(settings: Settings) -> SecurityConfigReport:
    """Validate a ``Settings`` object without echoing any value.

    ``load_settings`` already validates process env, but this helper is a
    fail-closed second line of defence for directly constructed settings and for
    production deployments wired later by the API package.
    """

    issues: list[ConfigIssue] = []
    production = settings.app_env == "production"
    if settings.app_env not in APP_ENVS:
        issues.append(
            ConfigIssue(
                "INVALID_APP_ENV",
                "MSOE_APP_ENV must be one of: development, test, staging, production.",
            )
        )
    if settings.auth_mode not in AUTH_MODES:
        issues.append(
            ConfigIssue(
                "INVALID_AUTH_MODE",
                "MSOE_AUTH_MODE must be one of: local_synthetic, host_launch, oidc, saml.",
            )
        )
    elif production and settings.auth_mode == "local_synthetic":
        issues.append(
            ConfigIssue(
                "PRODUCTION_AUTH_MODE_WEAK",
                "MSOE_AUTH_MODE cannot be local_synthetic in production.",
            )
        )
    if not isinstance(settings.bind_port, int) or not 1 <= settings.bind_port <= 65535:
        issues.append(
            ConfigIssue(
                "INVALID_BIND_PORT",
                "MSOE_BIND_PORT must be an integer between 1 and 65535.",
            )
        )
    if settings.bind_host is None or not str(settings.bind_host).strip() or any(
        ch.isspace() for ch in str(settings.bind_host)
    ):
        issues.append(
            ConfigIssue("INVALID_BIND_HOST", "MSOE_BIND_HOST must not contain whitespace.")
        )
    if settings.database_url is not None and not _safe_database_url(settings.database_url):
        issues.append(
            ConfigIssue(
                "INVALID_DATABASE_URL",
                "MSOE_DATABASE_URL must be a PostgreSQL URL (postgresql://host/db).",
            )
        )
    if production and settings.database_url is None:
        issues.append(
            ConfigIssue(
                "PRODUCTION_DATABASE_MISSING",
                "MSOE_DATABASE_URL is required in production.",
            )
        )
    secret = settings.session_secret
    if secret is not None and (
        not isinstance(secret, str) or len(secret) < MIN_SESSION_SECRET_LENGTH
    ):
        issues.append(
            ConfigIssue(
                "SESSION_SECRET_WEAK",
                f"MSOE_SESSION_SECRET must be at least {MIN_SESSION_SECRET_LENGTH} characters.",
            )
        )
    if production and secret is None:
        issues.append(
            ConfigIssue(
                "PRODUCTION_SESSION_SECRET_MISSING",
                "MSOE_SESSION_SECRET is required in production.",
            )
        )
    if any(not _safe_origin(origin, production=production) for origin in settings.cors_origins):
        issues.append(
            ConfigIssue(
                "CORS_ORIGIN_UNSAFE",
                "MSOE_CORS_ORIGINS must contain explicit origins only"
                + (" using https in production." if production else ".")
            )
        )
    if any(
        not _safe_origin(origin, production=production) for origin in settings.host_embed_origins
    ):
        issues.append(
            ConfigIssue(
                "HOST_EMBED_ORIGIN_UNSAFE",
                "MSOE_HOST_EMBED_ORIGINS must contain explicit origins only"
                + (" using https in production." if production else ".")
            )
        )
    return SecurityConfigReport(ok=not issues, issues=tuple(issues))


def require_secure_config(settings: Settings) -> SecurityConfigReport:
    """Fail closed if ``settings`` is insecure; messages never echo values."""

    report = validate_security_config(settings)
    if not report.ok:
        first = report.issues[0]
        raise SecurityConfigError(first.code, first.message)
    return report


def safe_config_diagnostics(settings: Settings) -> dict[str, Any]:
    """Return public config diagnostics with no secret/config values."""

    report = validate_security_config(settings)
    return {
        "security": report.to_public_dict(),
        "public_config": settings.to_public_dict(),
    }


# ---------------------------------------------------------------------------
# PII / secret log redaction
# ---------------------------------------------------------------------------


_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_DSN_RE = re.compile(
    r"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|mongodb(?:\+srv)?|amqp(?:s)?)://[^\s\"'<>]+"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KNOWN_TOKEN_RE = re.compile(
    r"(?i)\b(?:(?:sk|pk|rk)[-_](?:live[-_]|test[-_]|proj[-_]|ant[-_]|syn[-_])?[A-Za-z0-9_-]{16,}"
    r"|(?:gh[pousr]_[A-Za-z0-9]{20,})"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{35})\b"
)
_COOKIE_RE = re.compile(
    r"(?i)\b(alan_session|alan_csrf|sessionid|session_id|jsessionid)\s*=\s*[^;\s,]+"
)
_GENERIC_SECRET_WORD_RE = re.compile(
    r"(?i)\b(?:secret|token|password|passwd|apikey|api[_-]key)[-_][A-Za-z0-9._-]{12,}\b"
)
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    r"((?:[A-Za-z0-9]+_)*(?:api[_-]?key|secret(?:[_-]?key)?|session[_-]?secret|client[_-]?secret"
    r"|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|password|passwd|pwd"
    r"|private[_-]?key|authorization))"
    r"\b\s*[:=]\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)

_SECRET_REPLACEMENTS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("private_key", _PRIVATE_KEY_BLOCK_RE, "[PRIVATE_KEY_REDACTED]"),
    ("private_key", _PRIVATE_KEY_HEADER_RE, "[PRIVATE_KEY_REDACTED]"),
    ("dsn", _DSN_RE, "[DSN_REDACTED]"),
    ("bearer", _BEARER_RE, r"\1 [TOKEN_REDACTED]"),
    ("jwt", _JWT_RE, "[TOKEN_REDACTED]"),
    ("token", _KNOWN_TOKEN_RE, "[TOKEN_REDACTED]"),
    ("cookie", _COOKIE_RE, r"\1=[COOKIE_REDACTED]"),
    ("secret_assignment", _KEY_VALUE_SECRET_RE, r"\1=[REDACTED]"),
    ("secret_value", _GENERIC_SECRET_WORD_RE, "[SECRET_REDACTED]"),
)

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(secret|token|password|passwd|api[_-]?key|authorization|cookie|dsn"
    r"|database_url|private[_-]?key|credential|bearer|session_secret)"
)


def scrub_log_text(
    text: str, *, extra_terms: Iterable[str] = ()
) -> ScrubResult:
    """Scrub PII and secret patterns from a log line or prompt text.

    Reuses ``alan_platform.pii.scrub_text`` for deterministic PII patterns
    (email, UAE phone, Emirates ID, long numeric ids) and applies safe regex
    redaction for tokens, DSNs, bearer/basic auth, cookies, private keys and
    secret key-value assignments. Callers may also pass known secret values as
    ``extra_terms`` so configured credentials are always removed.
    """

    if not isinstance(text, str):
        raise TypeError("scrub_log_text expects a string")
    base = scrub_text(text, extra_terms=extra_terms)
    out = base.text
    counts: dict[str, int] = {redaction.kind: redaction.count for redaction in base.redactions}
    for kind, pattern, replacement in _SECRET_REPLACEMENTS:
        out, found = pattern.subn(replacement, out)
        if found:
            counts[kind] = counts.get(kind, 0) + found
    redactions = tuple(Redaction(kind=key, count=counts[key]) for key in sorted(counts))
    return ScrubResult(text=out, redactions=redactions)


def sanitize_prompt_text(text: str, *, extra_terms: Iterable[str] = ()) -> str:
    """Return prompt text with PII/secrets redacted before logging or storage."""

    return scrub_log_text(text, extra_terms=extra_terms).text


def redact_log_value(value: Any, *, extra_terms: Iterable[str] = ()) -> Any:
    """Recursively redact strings and sensitive keys in structured log values."""

    if isinstance(value, str):
        return scrub_log_text(value, extra_terms=extra_terms).text
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[BINARY_REDACTED]"
    if isinstance(value, Mapping):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_KEY_RE.search(key):
                out[key] = "[SECRET_REDACTED]"
            else:
                out[key] = redact_log_value(item, extra_terms=extra_terms)
        return out
    if isinstance(value, list):
        return [redact_log_value(item, extra_terms=extra_terms) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_log_value(item, extra_terms=extra_terms) for item in value)
    return value


_STANDARD_LOG_RECORD_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", (), None)).keys()
) | {"message", "asctime"}


class PIIRedactingFilter(logging.Filter):
    """Logging filter that scrubs PII and secrets from messages and exceptions."""

    def __init__(self, name: str = "", *, extra_terms: Iterable[str] = ()) -> None:
        super().__init__(name)
        self._extra_terms = tuple(
            term for term in extra_terms if isinstance(term, str) and term
        )

    def __repr__(self) -> str:
        return f"PIIRedactingFilter(extra_terms={len(self._extra_terms)})"

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        record.msg = scrub_log_text(message, extra_terms=self._extra_terms).text
        record.args = ()
        if record.exc_info:
            try:
                exception_text = logging.Formatter().formatException(record.exc_info)
            except Exception:
                exception_text = "Exception details could not be formatted safely."
            record.exc_text = scrub_log_text(
                exception_text, extra_terms=self._extra_terms
            ).text
        elif record.exc_text:
            record.exc_text = scrub_log_text(
                record.exc_text, extra_terms=self._extra_terms
            ).text
        for key, value in list(record.__dict__.items()):
            if key in _STANDARD_LOG_RECORD_ATTRS:
                continue
            record.__dict__[key] = redact_log_value(value, extra_terms=self._extra_terms)
        return True


def install_pii_log_guard(
    logger_: logging.Logger | None = None, *, secrets: Iterable[str] = ()
) -> logging.Logger:
    """Install redaction filters on a logger and its existing handlers.

    ``secrets`` may carry configured secret values (never logged or rendered)
    that should be scrubbed as literal terms in addition to pattern matching.
    """

    target = logging.getLogger() if logger_ is None else logger_
    filter_instance = PIIRedactingFilter(extra_terms=secrets)

    def _attach(candidate: logging.Logger | logging.Handler) -> None:
        if not any(isinstance(existing, PIIRedactingFilter) for existing in candidate.filters):
            candidate.addFilter(filter_instance)

    _attach(target)
    for handler in list(target.handlers):
        _attach(handler)
    return target


# ---------------------------------------------------------------------------
# Security middleware (headers, CSP, CORS, CSRF origin check, body limit)
# ---------------------------------------------------------------------------

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CORS_ALLOW_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
CORS_ALLOW_HEADERS = (
    "Content-Type",
    "X-Request-ID",
    "X-CSRF-Token",
    "Authorization",
    "X-API-Key",
)
CORS_EXPOSE_HEADERS = ("X-Request-ID", "Retry-After")
DEFAULT_MAX_REQUEST_BYTES = 10 * 1024 * 1024

_OWNED_RESPONSE_HEADERS = frozenset(
    {
        b"x-request-id",
        b"x-content-type-options",
        b"referrer-policy",
        b"cache-control",
        b"permissions-policy",
        b"content-security-policy",
        b"strict-transport-security",
        b"x-frame-options",
    }
)
_CORS_MANAGED_HEADERS = frozenset(
    {
        b"access-control-allow-origin",
        b"access-control-allow-credentials",
        b"access-control-allow-methods",
        b"access-control-allow-headers",
        b"access-control-max-age",
        b"access-control-expose-headers",
    }
)


def build_content_security_policy(settings: Settings) -> str:
    """Build the P5.1-compatible CSP; frame-ancestors comes from settings."""

    if settings.host_embed_origins:
        ancestors = "'self' " + " ".join(settings.host_embed_origins)
    else:
        ancestors = "'none'"
    return (
        "default-src 'none'; "
        f"frame-ancestors {ancestors}; "
        "base-uri 'none'; form-action 'none'"
    )


def csrf_origin_allowed(settings: Settings, origin: str | None) -> bool:
    """Return True when a browser Origin is allowed for CSRF purposes."""

    if origin is None or not origin.strip():
        return True
    allowed = set(settings.cors_origins) | set(settings.host_embed_origins)
    return origin.strip() in allowed


def verify_csrf_double_submit(cookie_token: str | None, header_token: str | None) -> bool:
    """Check a double-submit CSRF token pair without leaking either value."""

    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token.strip(), header_token.strip())


class SecurityMiddleware:
    """Pure ASGI hardening middleware with no duplicate response headers.

    Adds/replaces security headers, CSP ``frame-ancestors``, closed-default
    scoped CORS, unsafe-method Origin CSRF checks and a bounded request body
    limit. Errors emitted here are plain-language structured envelopes with
    the same security headers.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        max_body_bytes: int = DEFAULT_MAX_REQUEST_BYTES,
    ) -> None:
        if type(max_body_bytes) is not int or max_body_bytes < 1:
            raise ValueError("max_body_bytes must be a positive integer")
        self.app = app
        self.settings = settings
        self.max_body_bytes = max_body_bytes
        self._csp = build_content_security_policy(settings)
        self._cors_origins = frozenset(settings.cors_origins)
        self._request_origins = frozenset(settings.cors_origins) | frozenset(
            settings.host_embed_origins
        )

    def __repr__(self) -> str:
        return (
            f"SecurityMiddleware(env={self.settings.app_env!r}, "
            f"cors_origins={len(self._cors_origins)}, max_body_bytes={self.max_body_bytes})"
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = Headers(scope=scope)
        state = dict(scope.get("state") or {})
        supplied_request_id = state.get("request_id")
        request_id = (
            sanitize_request_id(str(supplied_request_id))
            if supplied_request_id is not None
            else None
        )
        if request_id is None:
            request_id = sanitize_request_id(request_headers.get("x-request-id"))
        if request_id is None:
            request_id = new_request_id()
        state["request_id"] = request_id
        scope = dict(scope)
        scope["state"] = state

        method = str(scope.get("method", "GET")).upper()
        origin = request_headers.get("origin")
        if origin is not None:
            origin = origin.strip()
            if not origin:
                origin = None

        if method in UNSAFE_METHODS and origin is not None and origin not in self._request_origins:
            await self._send_error(
                send,
                status_code=403,
                code="CSRF_FAILED",
                message="That request came from a site that is not allowed to change data here.",
                request_id=request_id,
                origin=origin,
                preflight=False,
            )
            return

        if method == "OPTIONS" and request_headers.get("access-control-request-method"):
            await self._handle_preflight(
                send,
                headers=request_headers,
                request_id=request_id,
                origin=origin,
            )
            return

        declared_length = request_headers.get("content-length")
        if declared_length is not None:
            try:
                length = int(declared_length)
            except ValueError:
                await self._send_error(
                    send,
                    status_code=400,
                    code="INVALID_REQUEST",
                    message="The request could not be processed as sent.",
                    request_id=request_id,
                    origin=origin,
                    preflight=False,
                )
                return
            if length < 0:
                await self._send_error(
                    send,
                    status_code=400,
                    code="INVALID_REQUEST",
                    message="The request could not be processed as sent.",
                    request_id=request_id,
                    origin=origin,
                    preflight=False,
                )
                return
            if length > self.max_body_bytes:
                await self._send_error(
                    send,
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message="The request is larger than allowed.",
                    request_id=request_id,
                    origin=origin,
                    preflight=False,
                )
                return

        cached_messages: list[Message] = []
        total_bytes = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                cached_messages.append(message)
                break
            if message["type"] != "http.request":
                cached_messages.append(message)
                continue
            body = message.get("body", b"")
            total_bytes += len(body)
            if total_bytes > self.max_body_bytes:
                await self._send_error(
                    send,
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message="The request is larger than allowed.",
                    request_id=request_id,
                    origin=origin,
                    preflight=False,
                )
                return
            cached_messages.append(message)
            if not message.get("more_body", False):
                break

        cached_index = 0

        async def replay_receive() -> Message:
            nonlocal cached_index
            if cached_index < len(cached_messages):
                message = cached_messages[cached_index]
                cached_index += 1
                return message
            return await receive()

        response_started = False
        effective_request_id = request_id

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started, effective_request_id
            if message["type"] == "http.response.start":
                response_started = True
                message = dict(message)
                raw_headers = list(message.get("headers") or [])
                for header_name, header_value in raw_headers:
                    if header_name.lower() == b"x-request-id":
                        try:
                            candidate = sanitize_request_id(header_value.decode("ascii"))
                        except UnicodeDecodeError:
                            candidate = None
                        if candidate is not None:
                            effective_request_id = candidate
                        break
                message["headers"] = self._finalize_headers(
                    raw_headers,
                    request_id=effective_request_id,
                    origin=origin,
                    preflight=False,
                    requested_headers=None,
                )
            await send(message)

        try:
            await self.app(scope, replay_receive, send_with_headers)
        except Exception as exc:
            if response_started:
                raise
            logger.error(
                "request_failed request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            await self._send_error(
                send,
                status_code=500,
                code="INTERNAL_ERROR",
                message="The service could not complete the request. Retry or contact support with the request ID.",
                request_id=request_id,
                origin=origin,
                preflight=False,
            )

    async def _handle_preflight(
        self,
        send: Send,
        *,
        headers: Headers,
        request_id: str,
        origin: str | None,
    ) -> None:
        if origin is None or origin not in self._cors_origins:
            await self._send_error(
                send,
                status_code=403,
                code="CORS_DENIED",
                message="Requests from this origin are not allowed.",
                request_id=request_id,
                origin=origin,
                preflight=True,
            )
            return
        requested_method = (headers.get("access-control-request-method") or "").strip().upper()
        if requested_method not in CORS_ALLOW_METHODS:
            await self._send_error(
                send,
                status_code=403,
                code="CORS_DENIED",
                message="That cross-origin request method is not allowed.",
                request_id=request_id,
                origin=origin,
                preflight=True,
            )
            return
        raw_requested_headers = headers.get("access-control-request-headers")
        requested_headers: list[str] = []
        if raw_requested_headers:
            requested_headers = [
                item.strip() for item in raw_requested_headers.split(",") if item.strip()
            ]
        allowed_headers_lower = {item.lower() for item in CORS_ALLOW_HEADERS}
        if any(item.lower() not in allowed_headers_lower for item in requested_headers):
            await self._send_error(
                send,
                status_code=403,
                code="CORS_DENIED",
                message="One or more cross-origin request headers are not allowed.",
                request_id=request_id,
                origin=origin,
                preflight=True,
            )
            return
        normalized_headers = (
            ", ".join(item.lower() for item in requested_headers)
            if requested_headers
            else ", ".join(item.lower() for item in CORS_ALLOW_HEADERS)
        )
        response_headers = self._finalize_headers(
            [(b"content-length", b"0")],
            request_id=request_id,
            origin=origin,
            preflight=True,
            requested_headers=normalized_headers,
        )
        await send({"type": "http.response.start", "status": 204, "headers": response_headers})
        await send({"type": "http.response.body", "body": b""})

    async def _send_error(
        self,
        send: Send,
        *,
        status_code: int,
        code: str,
        message: str,
        request_id: str,
        origin: str | None,
        preflight: bool,
    ) -> None:
        response = JSONResponse(
            status_code=status_code,
            content=error_payload(code, message, request_id),
        )
        headers = self._finalize_headers(
            list(response.raw_headers),
            request_id=request_id,
            origin=origin,
            preflight=preflight,
            requested_headers=None,
        )
        await send({"type": "http.response.start", "status": status_code, "headers": headers})
        await send({"type": "http.response.body", "body": response.body})

    def _finalize_headers(
        self,
        raw_headers: Sequence[tuple[bytes, bytes]],
        *,
        request_id: str,
        origin: str | None,
        preflight: bool,
        requested_headers: str | None,
    ) -> list[tuple[bytes, bytes]]:
        filtered: list[tuple[bytes, bytes]] = []
        vary_tokens: list[str] = []
        for name, value in raw_headers:
            lowered = name.lower()
            if lowered in _OWNED_RESPONSE_HEADERS or lowered in _CORS_MANAGED_HEADERS:
                continue
            if lowered == b"vary":
                text = value.decode("latin-1")
                for token in text.split(","):
                    cleaned = token.strip()
                    if cleaned and cleaned not in vary_tokens:
                        vary_tokens.append(cleaned)
                continue
            filtered.append((name, value))

        if origin is not None:
            if "Origin" not in vary_tokens:
                vary_tokens.append("Origin")
        if vary_tokens:
            filtered.append((b"vary", ", ".join(vary_tokens).encode("latin-1")))

        headers: list[tuple[bytes, bytes]] = list(filtered)
        headers.extend(
            [
                (b"x-request-id", request_id.encode("ascii")),
                (b"x-content-type-options", b"nosniff"),
                (b"referrer-policy", b"no-referrer"),
                (b"cache-control", b"no-store"),
                (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                (b"content-security-policy", self._csp.encode("ascii")),
            ]
        )
        if self.settings.is_production:
            headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
        if origin is not None and origin in self._cors_origins:
            headers.extend(
                [
                    (b"access-control-allow-origin", origin.encode("ascii")),
                    (b"access-control-allow-credentials", b"true"),
                    (
                        b"access-control-expose-headers",
                        ", ".join(CORS_EXPOSE_HEADERS).encode("ascii"),
                    ),
                ]
            )
            if preflight:
                headers.extend(
                    [
                        (
                            b"access-control-allow-methods",
                            ", ".join(CORS_ALLOW_METHODS).encode("ascii"),
                        ),
                        (
                            b"access-control-allow-headers",
                            (requested_headers or ", ".join(CORS_ALLOW_HEADERS)).encode("ascii"),
                        ),
                        (b"access-control-max-age", b"600"),
                    ]
                )
        return headers


def install_security_middleware(
    app: Any,
    settings: Settings,
    *,
    max_body_bytes: int = DEFAULT_MAX_REQUEST_BYTES,
) -> Any:
    """Install ``SecurityMiddleware`` around a FastAPI/Starlette (or ASGI) app.

    Safe to call after ``create_app`` but before the app serves requests.
    Calling it twice is idempotent. If ``app`` is a bare ASGI callable without
    ``add_middleware`` the wrapped middleware is returned.
    """

    user_middleware = getattr(app, "user_middleware", None)
    if user_middleware is not None:
        for item in user_middleware:
            if getattr(item, "cls", None) is SecurityMiddleware:
                return app
        app.add_middleware(
            SecurityMiddleware,
            settings=settings,
            max_body_bytes=max_body_bytes,
        )
        return app
    add_middleware = getattr(app, "add_middleware", None)
    if callable(add_middleware):
        add_middleware(SecurityMiddleware, settings=settings, max_body_bytes=max_body_bytes)
        return app
    return SecurityMiddleware(app, settings=settings, max_body_bytes=max_body_bytes)


# ---------------------------------------------------------------------------
# Upload / attachment validation and quarantine findings
# ---------------------------------------------------------------------------

MAX_UPLOAD_BYTES = 5 * 1024 * 1024

_ALLOWED_UPLOAD_SPECS: dict[str, dict[str, Any]] = {
    "application/pdf": {"extensions": (".pdf",), "mimes": ("application/pdf",)},
    "image/jpeg": {"extensions": (".jpg", ".jpeg"), "mimes": ("image/jpeg",)},
    "image/png": {"extensions": (".png",), "mimes": ("image/png",)},
    "image/heic": {
        "extensions": (".heic", ".heif"),
        "mimes": ("image/heic", "image/heif"),
    },
}
ALLOWED_EXTENSIONS = frozenset(
    extension
    for spec in _ALLOWED_UPLOAD_SPECS.values()
    for extension in spec["extensions"]
)
_ALLOWED_EXTENSION_NAMES = frozenset(extension.lstrip(".") for extension in ALLOWED_EXTENSIONS)
DANGEROUS_EXTENSIONS = frozenset(
    {
        "exe",
        "dll",
        "bat",
        "cmd",
        "com",
        "msi",
        "scr",
        "ps1",
        "vbs",
        "vbe",
        "js",
        "mjs",
        "jse",
        "jar",
        "apk",
        "dmg",
        "lnk",
        "reg",
        "cpl",
        "hta",
        "sh",
        "bash",
        "py",
        "pl",
        "php",
        "phtml",
        "asp",
        "aspx",
        "jsp",
        "html",
        "htm",
        "xhtml",
        "svg",
        "xml",
        "css",
        "swf",
    }
)
_DOUBLE_EXTENSION_BLOCKLIST = DANGEROUS_EXTENSIONS | _ALLOWED_EXTENSION_NAMES
_HEIC_BRANDS = frozenset(
    {"heic", "heix", "hevc", "hevx", "heim", "heis", "hevm", "hevs", "mif1", "msf1"}
)


@dataclass(frozen=True)
class QuarantineFinding:
    code: str
    severity: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "message": self.message}


@dataclass(frozen=True)
class UploadValidationResult:
    accepted: bool
    code: str
    message: str
    findings: tuple[QuarantineFinding, ...] = ()
    detected_type: str | None = None
    safe_filename: str | None = None
    size_bytes: int = 0

    @property
    def quarantined(self) -> bool:
        return not self.accepted

    @property
    def quarantine_findings(self) -> tuple[QuarantineFinding, ...]:
        return self.findings

    def __repr__(self) -> str:
        return (
            f"UploadValidationResult(accepted={self.accepted}, code={self.code!r}, "
            f"detected_type={self.detected_type!r}, size_bytes={self.size_bytes})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "quarantined": self.quarantined,
            "code": self.code,
            "message": self.message,
            "detected_type": self.detected_type,
            "safe_filename": self.safe_filename,
            "size_bytes": self.size_bytes,
            "findings": [finding.to_dict() for finding in self.findings],
        }


class UploadRejected(SecurityError):
    """Raised by ``assert_upload_accepted`` with a plain-language result."""

    def __init__(
        self,
        code: str,
        message: str,
        findings: tuple[QuarantineFinding, ...] = (),
    ) -> None:
        super().__init__(code, message)
        self.findings = findings


def _format_limit(max_bytes: int) -> str:
    if max_bytes % (1024 * 1024) == 0:
        return f"{max_bytes // (1024 * 1024)} MB"
    if max_bytes % 1024 == 0:
        return f"{max_bytes // 1024} KB"
    return f"{max_bytes} bytes"


def _rejected(
    code: str,
    message: str,
    *,
    size_bytes: int,
    findings: tuple[QuarantineFinding, ...] = (),
) -> UploadValidationResult:
    finding = QuarantineFinding(code=code, severity="blocking", message=message)
    combined = findings + (finding,) if findings else (finding,)
    return UploadValidationResult(
        accepted=False,
        code=code,
        message=message,
        findings=combined,
        detected_type=None,
        safe_filename=None,
        size_bytes=size_bytes,
    )


def _is_archive_magic(content: bytes) -> bool:
    prefixes = (
        b"PK\x03\x04",
        b"PK\x05\x06",
        b"PK\x07\x08",
        b"\x1f\x8b",
        b"7z\xbc\xaf\x27\x1c",
        b"Rar!",
    )
    return any(content.startswith(prefix) for prefix in prefixes)


def _detect_upload_type(content: bytes) -> str | None:
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if (
        len(content) >= 12
        and content[4:8] == b"ftyp"
        and content[8:12].lower() in {brand.encode("ascii") for brand in _HEIC_BRANDS}
    ):
        return "image/heic"
    return None


def _validate_upload_filename(filename: object) -> tuple[str | None, tuple[str, str] | None]:
    """Return (safe_filename, None) or (None, (code, message))."""

    if not isinstance(filename, str) or not filename.strip():
        return None, (
            "FILENAME_REQUIRED",
            "A file name is required before an upload can be accepted.",
        )
    raw = filename.strip()
    if len(raw) > 255:
        return None, (
            "FILENAME_TOO_LONG",
            "The file name is too long. Shorten it to 255 characters or fewer.",
        )
    lowered = raw.lower()
    if (
        "/" in raw
        or "\\" in raw
        or ".." in raw
        or "%2e" in lowered
        or "%2f" in lowered
        or "%5c" in lowered
    ):
        return None, (
            "PATH_TRAVERSAL_BLOCKED",
            "The file name looks like a folder path. Upload a plain file name without folders or parent-folder markers.",
        )
    if (
        any(ord(ch) < 32 or ord(ch) == 127 for ch in raw)
        or ":" in raw
        or any(ch in raw for ch in '*?"<>|')
    ):
        return None, (
            "FILENAME_INVALID",
            "The file name contains characters that are not safe for upload.",
        )
    if raw.startswith(".") or raw.endswith("."):
        return None, (
            "FILENAME_INVALID",
            "The file name must not start or end with a dot.",
        )
    parts = lowered.split(".")
    if len(parts) < 2 or not parts[-1]:
        return None, (
            "UNSUPPORTED_FILE_TYPE",
            "Only PDF, JPEG, PNG and HEIC files are accepted.",
        )
    suffixes = parts[1:]
    if any(suffix in DANGEROUS_EXTENSIONS for suffix in suffixes):
        return None, (
            "DANGEROUS_FILE_TYPE",
            "That file name uses a blocked script, web page, SVG or executable extension.",
        )
    if len(suffixes) > 1 and any(
        suffix in _DOUBLE_EXTENSION_BLOCKLIST for suffix in suffixes[:-1]
    ):
        return None, (
            "DOUBLE_EXTENSION_BLOCKED",
            "The file name has more than one file extension, which is not allowed.",
        )
    extension = suffixes[-1]
    if extension not in _ALLOWED_EXTENSION_NAMES:
        return None, (
            "UNSUPPORTED_FILE_TYPE",
            "Only PDF, JPEG, PNG and HEIC files are accepted.",
        )
    stem_raw, _, extension_raw = raw.rpartition(".")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem_raw).strip("._-")
    if not stem:
        stem = "upload"
    extension_clean = extension_raw.lower()
    max_stem = max(1, 120 - len(extension_clean) - 1)
    safe_name = f"{stem[:max_stem]}.{extension_clean}"
    return safe_name, None


def validate_upload(
    filename: object,
    content: object,
    *,
    declared_content_type: str | None = None,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> UploadValidationResult:
    """Validate an upload entirely in memory before any storage call.

    Returns a deterministic plain-language result with quarantine findings.
    No bytes are written anywhere and no malware scanner is called or claimed;
    accepted files carry an advisory finding stating that only structural
    checks ran.
    """

    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    if not isinstance(content, (bytes, bytearray, memoryview)):
        raise TypeError("upload content must be bytes")
    data = bytes(content)
    size = len(data)
    if size == 0:
        return _rejected(
            "UPLOAD_EMPTY",
            "The file is empty. Choose a file that contains content.",
            size_bytes=size,
        )
    if size > max_bytes:
        return _rejected(
            "UPLOAD_TOO_LARGE",
            f"The file is larger than the {_format_limit(max_bytes)} limit.",
            size_bytes=size,
        )
    safe_filename, filename_error = _validate_upload_filename(filename)
    if filename_error is not None:
        code, message = filename_error
        return _rejected(code, message, size_bytes=size)

    if _is_archive_magic(data):
        return _rejected(
            "ARCHIVE_NOT_ALLOWED",
            "Compressed archives are not accepted, and the file was not opened or unpacked.",
            size_bytes=size,
        )

    declared_base: str | None = None
    if declared_content_type is not None:
        if not isinstance(declared_content_type, str):
            return _rejected(
                "TYPE_NOT_ALLOWED",
                "That file type is not accepted. Upload a PDF, JPEG, PNG or HEIC file.",
                size_bytes=size,
            )
        declared_base = declared_content_type.split(";", 1)[0].strip().lower()
        allowed_declared = {
            mime for spec in _ALLOWED_UPLOAD_SPECS.values() for mime in spec["mimes"]
        }
        if declared_base not in allowed_declared:
            return _rejected(
                "TYPE_NOT_ALLOWED",
                "That file type is not accepted. Upload a PDF, JPEG, PNG or HEIC file.",
                size_bytes=size,
            )

    detected = _detect_upload_type(data)
    if detected is None:
        return _rejected(
            "TYPE_MISMATCH",
            "The file content does not match an allowed PDF or image format.",
            size_bytes=size,
        )
    spec = _ALLOWED_UPLOAD_SPECS[detected]
    extension = "." + str(filename).strip().lower().rpartition(".")[2]
    if extension not in spec["extensions"]:
        return _rejected(
            "TYPE_MISMATCH",
            "The file name extension does not match the file content.",
            size_bytes=size,
        )
    if declared_base is not None and declared_base not in spec["mimes"]:
        return _rejected(
            "TYPE_MISMATCH",
            "The declared file type does not match the file content.",
            size_bytes=size,
        )

    findings = (
        QuarantineFinding(
            code="STRUCTURE_CHECKED",
            severity="info",
            message="The file type and size passed the structural checks.",
        ),
        QuarantineFinding(
            code="NO_MALWARE_SCAN",
            severity="advisory",
            message="This check validated the file type and size only. The file has not been scanned for malware.",
        ),
    )
    return UploadValidationResult(
        accepted=True,
        code="UPLOAD_ACCEPTED",
        message="The file passed the allowed format and size checks.",
        findings=findings,
        detected_type=detected,
        safe_filename=safe_filename,
        size_bytes=size,
    )


def assert_upload_accepted(result: UploadValidationResult) -> UploadValidationResult:
    """Return an accepted result or raise a safe ``UploadRejected`` error."""

    if not isinstance(result, UploadValidationResult):
        raise TypeError("result must be an UploadValidationResult")
    if not result.accepted:
        raise UploadRejected(result.code, result.message, result.findings)
    return result
