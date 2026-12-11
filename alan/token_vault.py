"""Encrypted Google token vault for Classroom connections.

One bundle per ``(school_id, person_id)`` in ``google_oauth_tokens``.  The
bundle JSON (access token, refresh token, token type) is encrypted with
AES-256-GCM under ``MSOE_TOKEN_ENCRYPTION_KEY`` (base64, 32 bytes) and stored
as ``base64(nonce || ciphertext)`` — plaintext tokens are never written to
the database, a log line or an audit row.  Granted scopes and the access
token expiry live in plain columns beside the ciphertext: they are not
secrets, and the scope subset check runs before anything is stored.

Fail-closed posture: an unset or malformed vault key raises
:class:`VaultNotConfiguredError` ("Classroom is not configured") before any
read or write, so a half-configured deployment can neither store a bundle it
could not decrypt later nor present a token it cannot read back.  Rotating
the key therefore requires re-connecting every account (see the residual
risks in the delivery report); there is deliberately no plaintext fallback.

Nothing here sends, stages or approves anything.  This module only persists
or refreshes the credential the read-only Classroom connector presents.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

import psycopg2
import psycopg2.extras
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from db_config import pg_connect
from integrations import google_oauth
from tenant_context import tenant_scope

#: Re-exported so callers can build ``TokenBundle`` values for tests/fakes.
TokenBundle = google_oauth.TokenBundle

#: Refresh the access token when this many seconds (or fewer) remain.
REFRESH_MARGIN_S = 60

_NONCE_BYTES = 12  # AES-GCM standard nonce size; prepended to the ciphertext.

NOT_CONFIGURED_MESSAGE = (
    "Classroom is not configured. The token vault encryption key "
    "(MSOE_TOKEN_ENCRYPTION_KEY, base64-encoded 32 bytes) is missing or "
    "invalid, so no Google connection can be stored or read. Ask your "
    "administrator to set it, then retry; nothing was stored or read."
)


# ---------------------------------------------------------------------------
# Typed errors — stable codes, plain English, never carrying token material
# ---------------------------------------------------------------------------


class VaultError(Exception):
    """Base refusal for every token-vault path."""

    code = "TOKEN_VAULT_ERROR"

    def __init__(self, message: str, *, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class VaultNotConfiguredError(VaultError):
    """The vault key (or the Google OAuth client env) is missing/invalid."""

    code = "CLASSROOM_NOT_CONFIGURED"

    def __init__(self, message: str = NOT_CONFIGURED_MESSAGE) -> None:
        super().__init__(message)


class VaultScopeError(VaultError):
    """Google granted a scope outside the read-only Classroom set."""

    code = "CLASSROOM_OAUTH_SCOPE_REFUSED"


class VaultDecryptError(VaultError):
    """Stored ciphertext is tampered, truncated or under a different key."""

    code = "CLASSROOM_VAULT_DECRYPT_FAILED"


class VaultNotConnectedError(VaultError):
    """No bundle is stored for this (school, person)."""

    code = "CLASSROOM_NOT_CONNECTED"


class VaultRefreshError(VaultError):
    """Google rejected the refresh; the stored bundle is left untouched."""

    code = "CLASSROOM_OAUTH_REFRESH_FAILED"


#: Injection seam for the refresh call, read at call time so tests can
#: monkeypatch it on the already-imported module.  ``None`` means the real
#: :func:`integrations.google_oauth.refresh_access_token`.
_refresh_access_token: Optional[Callable[..., Any]] = None


# ---------------------------------------------------------------------------
# Key handling and AES-GCM helpers
# ---------------------------------------------------------------------------


def _key_bytes() -> bytes:
    raw = str(os.environ.get("MSOE_TOKEN_ENCRYPTION_KEY") or "").strip()
    if not raw:
        raise VaultNotConfiguredError()
    key: Optional[bytes] = None
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        try:
            key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        except (binascii.Error, ValueError):
            key = None
    if key is None or len(key) != 32:
        raise VaultNotConfiguredError()
    return key


def vault_configured() -> bool:
    """True only when a valid 32-byte vault key is configured."""
    try:
        _key_bytes()
    except VaultNotConfiguredError:
        return False
    return True


def encrypt_text(plaintext: str, *, key: Optional[bytes] = None) -> str:
    """AES-256-GCM encrypt ``plaintext``; returns base64(nonce || ct)."""
    aesgcm = AESGCM(key if key is not None else _key_bytes())
    nonce = os.urandom(_NONCE_BYTES)
    sealed = aesgcm.encrypt(nonce, str(plaintext).encode("utf-8"), None)
    return base64.b64encode(nonce + sealed).decode("ascii")


def decrypt_text(ciphertext: str, *, key: Optional[bytes] = None) -> str:
    """Inverse of :func:`encrypt_text`; tampering/wrong key raises."""
    aesgcm = AESGCM(key if key is not None else _key_bytes())
    try:
        raw = base64.b64decode(str(ciphertext or ""))
    except (binascii.Error, ValueError):
        raise VaultDecryptError(
            "The stored Classroom connection could not be read (it is "
            "corrupted). Reconnect the school's Google Workspace account, "
            "then retry; no records were read."
        ) from None
    if len(raw) <= _NONCE_BYTES:
        raise VaultDecryptError(
            "The stored Classroom connection could not be read (it is "
            "corrupted). Reconnect the school's Google Workspace account, "
            "then retry; no records were read."
        )
    try:
        plaintext = aesgcm.decrypt(
            raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], None)
    except InvalidTag:
        raise VaultDecryptError(
            "The stored Classroom connection could not be decrypted (the "
            "token vault key may have changed). Reconnect the school's "
            "Google Workspace account, then retry; no records were read."
        ) from None
    return plaintext.decode("utf-8")


# ---------------------------------------------------------------------------
# OAuth client configuration (env names are defined here, once)
# ---------------------------------------------------------------------------


def oauth_config_from_env(
        env: Optional[Mapping[str, str]] = None) -> google_oauth.GoogleOAuthConfig:
    """Build the read-only Classroom OAuth client from the environment.

    ``MSOE_GOOGLE_CLASSROOM_CLIENT_ID`` / ``_CLIENT_SECRET`` /
    ``_REDIRECT_URI``.  Any gap is a fail-closed
    :class:`VaultNotConfiguredError`; the secret value is never included in
    the refusal.
    """
    source = os.environ if env is None else env
    client_id = str(source.get("MSOE_GOOGLE_CLASSROOM_CLIENT_ID") or "").strip()
    client_secret = str(
        source.get("MSOE_GOOGLE_CLASSROOM_CLIENT_SECRET") or "").strip()
    redirect_uri = str(
        source.get("MSOE_GOOGLE_CLASSROOM_REDIRECT_URI") or "").strip()
    if not client_id or not client_secret or not redirect_uri:
        raise VaultNotConfiguredError(
            "Classroom is not configured. Set "
            "MSOE_GOOGLE_CLASSROOM_CLIENT_ID, "
            "MSOE_GOOGLE_CLASSROOM_CLIENT_SECRET and "
            "MSOE_GOOGLE_CLASSROOM_REDIRECT_URI, then retry; nothing was "
            "stored or read."
        )
    try:
        return google_oauth.GoogleOAuthConfig.classroom_readonly(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
        )
    except google_oauth.GoogleOAuthError:
        raise VaultNotConfiguredError(
            "Classroom is not configured. The Google OAuth client "
            "configuration (MSOE_GOOGLE_CLASSROOM_*) is invalid, so no "
            "connection can be started. Ask your administrator to check "
            "it, then retry; nothing was stored or read."
        ) from None


# ---------------------------------------------------------------------------
# Schema (additive, idempotent — Rule 7)
# ---------------------------------------------------------------------------

_VAULT_DDL = """
CREATE TABLE IF NOT EXISTS google_oauth_tokens (
    school_id   VARCHAR(64)  NOT NULL,
    person_id   VARCHAR(128) NOT NULL,
    ciphertext  TEXT         NOT NULL,
    scopes      TEXT[]       NOT NULL DEFAULT '{}',
    expires_at  TIMESTAMPTZ,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id)
);
"""

_schema_ready = False


def ensure_vault_schema() -> None:
    """Create the vault table on first use (idempotent, owner connection)."""
    global _schema_ready
    if _schema_ready:
        return
    conn = pg_connect(owner=True)
    try:
        with conn.cursor() as cur:
            cur.execute(_VAULT_DDL)
        conn.commit()
        _schema_ready = True
    finally:
        conn.close()


def _one(sql: str, params: tuple[Any, ...], school_id: str) -> Optional[dict[str, Any]]:
    with tenant_scope(school_id):
        conn = pg_connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None
        finally:
            conn.close()


def _execute(sql: str, params: tuple[Any, ...], school_id: str) -> None:
    with tenant_scope(school_id):
        conn = pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Bundle mapping
# ---------------------------------------------------------------------------


def _bundle_field(bundle: Any, name: str) -> Any:
    if isinstance(bundle, Mapping):
        return bundle.get(name)
    return getattr(bundle, name, None)


def _scopes_of(bundle: Any) -> tuple[str, ...]:
    raw = _bundle_field(bundle, "scope")
    scopes_obj = _bundle_field(bundle, "scopes")
    if scopes_obj is not None and raw is None:
        raw = scopes_obj
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts: Sequence[Any] = raw.split()
    else:
        try:
            parts = list(raw)  # type: ignore[arg-type]
        except TypeError:
            return ()
    cleaned: list[str] = []
    for part in parts:
        text = str(part or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return tuple(cleaned)


def _bundle_parts(bundle: Any) -> tuple[str, str, Optional[int], tuple[str, ...], str]:
    access = str(_bundle_field(bundle, "access_token") or "").strip()
    refresh_raw = _bundle_field(bundle, "refresh_token")
    refresh = str(refresh_raw).strip() if isinstance(refresh_raw, str) else ""
    expires_raw = _bundle_field(bundle, "expires_in")
    expires_in: Optional[int] = None
    if isinstance(expires_raw, bool):
        expires_in = None
    elif isinstance(expires_raw, int):
        expires_in = expires_raw
    elif isinstance(expires_raw, float) and expires_raw.is_integer():
        expires_in = int(expires_raw)
    elif isinstance(expires_raw, str) and expires_raw.strip().lstrip("-").isdigit():
        expires_in = int(expires_raw.strip())
    token_type = str(_bundle_field(bundle, "token_type") or "Bearer").strip() or "Bearer"
    return access, refresh, expires_in, _scopes_of(bundle), token_type


# ---------------------------------------------------------------------------
# Store / load
# ---------------------------------------------------------------------------


def store_bundle(school_id: str, person_id: str, bundle: Any) -> None:
    """Encrypt and upsert one person's bundle.

    Refuses (storing nothing) when the vault key is unset/invalid, when the
    bundle carries no access or refresh token, or when the granted scope set
    is not a subset of the read-only ``CLASSROOM_SCOPES``.
    """
    key = _key_bytes()  # fail closed before touching the database
    access, refresh, expires_in, scopes, token_type = _bundle_parts(bundle)
    extra = sorted(set(scopes) - set(google_oauth.CLASSROOM_SCOPES))
    if extra:
        raise VaultScopeError(
            "Google granted access beyond the read-only Classroom scopes "
            f"({', '.join(extra)}), so the connection was refused and "
            "nothing was stored. Reconnect with only the read-only "
            "Classroom scopes granted."
        )
    if not access or not refresh:
        raise VaultError(
            "Google did not return a complete token bundle, so nothing "
            "was stored. Reconnect the school's Google Workspace account, "
            "then retry."
        )
    plaintext = json.dumps(
        {"access_token": access, "refresh_token": refresh,
         "token_type": token_type},
        separators=(",", ":"))
    ciphertext = encrypt_text(plaintext, key=key)
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        if expires_in is not None else None
    )
    ensure_vault_schema()
    _execute(
        """
        INSERT INTO google_oauth_tokens
            (school_id, person_id, ciphertext, scopes, expires_at, updated_at)
        VALUES (%s, %s, %s, %s::text[], %s, NOW())
        ON CONFLICT (school_id, person_id) DO UPDATE SET
            ciphertext = EXCLUDED.ciphertext,
            scopes = EXCLUDED.scopes,
            expires_at = EXCLUDED.expires_at,
            updated_at = NOW()
        """,
        (school_id, person_id, ciphertext, list(scopes), expires_at),
        school_id,
    )


def load_bundle(school_id: str, person_id: str) -> Optional[TokenBundle]:
    """Load and decrypt one person's bundle, or ``None`` when absent."""
    _key_bytes()  # fail closed: never report "no bundle" on an unkeyed vault
    ensure_vault_schema()
    row = _one(
        "SELECT ciphertext, scopes, expires_at FROM google_oauth_tokens "
        "WHERE school_id = %s AND person_id = %s",
        (school_id, person_id),
        school_id,
    )
    if row is None:
        return None
    plaintext = decrypt_text(str(row.get("ciphertext") or ""))
    try:
        payload = json.loads(plaintext)
    except ValueError:
        raise VaultDecryptError(
            "The stored Classroom connection could not be read (it is "
            "corrupted). Reconnect the school's Google Workspace account, "
            "then retry; no records were read."
        ) from None
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise VaultDecryptError(
            "The stored Classroom connection could not be read (it is "
            "corrupted). Reconnect the school's Google Workspace account, "
            "then retry; no records were read."
        )
    expires_at = row.get("expires_at")
    expires_in: Optional[int] = None
    if isinstance(expires_at, datetime):
        moment = expires_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        expires_in = max(
            0, int((moment - datetime.now(timezone.utc)).total_seconds()))
    scopes = row.get("scopes")
    scope_text = " ".join(str(s) for s in scopes) if isinstance(
        scopes, (list, tuple)) else ""
    refresh = payload.get("refresh_token")
    return TokenBundle(
        access_token=str(payload.get("access_token")),
        refresh_token=str(refresh) if isinstance(refresh, str) and refresh else None,
        expires_in=expires_in,
        scope=scope_text,
        token_type=str(payload.get("token_type") or "Bearer"),
    )


# ---------------------------------------------------------------------------
# Access-token provider (current token, refreshing near expiry)
# ---------------------------------------------------------------------------


def access_token_provider(school_id: str, person_id: str) -> str:
    """Return the person's current access token.

    Refreshes through Google when fewer than :data:`REFRESH_MARGIN_S`
    seconds remain, persists the rotated bundle, and keeps the old refresh
    token when Google returns none.  Raises :class:`VaultNotConnectedError`
    when no bundle is stored and :class:`VaultNotConfiguredError` when the
    vault (or the OAuth client env needed to refresh) is not configured.
    """
    bundle = load_bundle(school_id, person_id)
    if bundle is None:
        raise VaultNotConnectedError(
            "Classroom is not connected for this staff member. No Google "
            "Workspace connection is stored for them. Connect Classroom, "
            "then retry; no records were read."
        )
    if bundle.expires_in is None or bundle.expires_in >= REFRESH_MARGIN_S:
        return bundle.access_token
    if not bundle.refresh_token:
        raise VaultNotConnectedError(
            "Classroom is not connected for this staff member. The stored "
            "connection has no refresh token and its access token has "
            "expired. Reconnect Classroom, then retry; no records were read."
        )
    config = oauth_config_from_env()
    refresh_fn = _refresh_access_token or google_oauth.refresh_access_token
    try:
        rotated = refresh_fn(config, bundle.refresh_token)
    except google_oauth.GoogleOAuthError as exc:
        raise VaultRefreshError(
            f"The stored Classroom connection could not be refreshed. {exc} "
            "The previous connection was left unchanged; reconnect "
            "Classroom if the problem persists."
        ) from None
    rotated_access, rotated_refresh, rotated_expires, rotated_scopes, \
        rotated_type = _bundle_parts(rotated)
    merged = TokenBundle(
        access_token=rotated_access,
        refresh_token=rotated_refresh or bundle.refresh_token,
        expires_in=rotated_expires,
        scope=" ".join(rotated_scopes) if rotated_scopes else bundle.scope,
        token_type=rotated_type or bundle.token_type,
    )
    store_bundle(school_id, person_id, merged)
    return merged.access_token


__all__ = [
    "NOT_CONFIGURED_MESSAGE",
    "REFRESH_MARGIN_S",
    "TokenBundle",
    "VaultDecryptError",
    "VaultError",
    "VaultNotConfiguredError",
    "VaultNotConnectedError",
    "VaultRefreshError",
    "VaultScopeError",
    "access_token_provider",
    "decrypt_text",
    "encrypt_text",
    "ensure_vault_schema",
    "load_bundle",
    "oauth_config_from_env",
    "store_bundle",
    "vault_configured",
]
