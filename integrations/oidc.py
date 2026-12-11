"""OIDC core for Google Workspace and Microsoft Entra ID sign-in.

This module is the **configuration-driven, side-effect-free core** of the SSO
workstream (docs/PROD-READINESS-PLAN.md §1).  Route wiring, session issuance and
``role_source="oidc"`` support live elsewhere; everything here is importable
and testable without FastAPI, a database or a live identity provider.

What it does
------------
* Builds provider configuration for Google and Entra ID, including an exact
  redirect-URI allowlist and a discovery document URL.
* Fetches and caches discovery documents and JWKS documents over stdlib
  ``urllib`` (matching ``connectors/graph_education/connector.py``).  No HTTP
  library is added.
* Signs the OIDC ``state`` and a companion login cookie with HMAC-SHA256.  The
  PKCE verifier travels only in the signed HttpOnly cookie, never in the URL.
  No process-global mutable state is used, so the helpers are safe behind
  multiple uvicorn workers.
* Verifies ID tokens: RS256/ES256 signature against cached JWKS, exact issuer,
  audience, exp/nbf/iat with a small clock skew, and the nonce.
* Resolves ``school_id`` **only** from an explicit server-side allowlist keyed
  by issuer + Entra ``tid`` / Google Workspace ``hd``.  Email and email-domain
  strings are never consulted for tenancy.

Configuration comes from the caller (or the ``*_from_env`` helpers); importing
this module reads no environment variable and performs no I/O.

Typed refusals carry a stable ``code`` and a plain-English message that is safe
to surface to a user.  Raw tokens, authorization codes, client secrets and
claim values are never included in an error message or log line.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol

try:  # PyJWT[crypto] is the only added dependency (locked decision).
    import jwt
    from jwt import PyJWK
except ImportError:  # pragma: no cover - exercised only before deps install
    jwt = None  # type: ignore[assignment]
    PyJWK = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PROVIDER_GOOGLE = "google"
PROVIDER_ENTRA = "entra"
PROVIDERS = (PROVIDER_GOOGLE, PROVIDER_ENTRA)

GOOGLE_ISSUER = "https://accounts.google.com"
GOOGLE_DISCOVERY_URL = (
    "https://accounts.google.com/.well-known/openid-configuration"
)
#: Google's discovery document legitimately spans three hosts.  Everything the
#: module consumes must resolve to one of them.
GOOGLE_ENDPOINT_HOSTS = (
    "accounts.google.com",
    "oauth2.googleapis.com",
    "www.googleapis.com",
)
ENTRA_ISSUER_TEMPLATE = "https://login.microsoftonline.com/{tenant}/v2.0"
ENTRA_DISCOVERY_TEMPLATE = (
    "https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration"
)

DEFAULT_SCOPES: tuple[str, ...] = ("openid", "email", "profile")
#: Login round-trip budget.  Ten minutes is enough for a slow IdP redirect and
#: short enough that a leaked state value ages out quickly.
STATE_TTL_S = 600
MAX_STATE_TTL_S = 3600
CLOCK_SKEW_S = 60
DISCOVERY_TTL_S = 3600
JWKS_TTL_S = 3600
#: On an unknown ``kid`` the cache refetches at most this often, which lets a
#: provider rotate keys without letting an attacker force an unbounded number
#: of JWKS requests with made-up key ids.
JWKS_MIN_REFRESH_S = 30
HTTP_TIMEOUT_S = 10.0
MAX_DOCUMENT_BYTES = 1_000_000
ALLOWED_ID_TOKEN_ALGORITHMS: tuple[str, ...] = ("RS256", "ES256")

STATE_PURPOSE = "oidc_state"
LOGIN_PURPOSE = "oidc_login"
_STATE_PREFIX = "oidc1"
_STATE_FORMAT = "oidc-state-v1"
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


# ---------------------------------------------------------------------------
# Typed errors — stable codes, plain-English messages, no token contents
# ---------------------------------------------------------------------------


class OidcError(Exception):
    """Base refusal for every OIDC path.

    ``code`` is stable for audit rows and API mapping.  Messages never contain
    a token, authorization code, client secret or raw claim value.
    """

    code = "OIDC_ERROR"

    def __init__(self, message: str, *, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class OidcConfigError(OidcError):
    """Provider/signing configuration is missing or invalid."""

    code = "OIDC_CONFIG"


class DiscoveryError(OidcError):
    """Discovery or JWKS metadata could not be loaded or trusted."""

    code = "OIDC_DISCOVERY"


class StateError(OidcError):
    """The signed state/login-cookie value is bad, expired or replayed."""

    code = "OIDC_STATE"


class TokenError(OidcError):
    """An ID token is malformed, forged, expired or addressed to someone else."""

    code = "OIDC_TOKEN"


class TokenExchangeError(OidcError):
    """The authorization code could not be exchanged at the token endpoint."""

    code = "OIDC_TOKEN_EXCHANGE"


class TenantError(OidcError):
    """No server-configured school matches this issuer/tenant.

    The refusal deliberately has **no** ``school_id`` attribute: an unknown
    tenant never falls back to ``default`` or any other tenant.
    """

    code = "OIDC_UNKNOWN_TENANT"


# ---------------------------------------------------------------------------
# Provider configuration
# ---------------------------------------------------------------------------


def _require_jwt() -> None:
    if jwt is None or PyJWK is None:  # pragma: no cover - dependency missing
        raise OidcConfigError(
            "OIDC token verification needs the PyJWT[crypto] package. "
            "Install it from requirements.txt.",
            code="OIDC_DEPENDENCY_MISSING",
        )


def _quote_tenant(tenant_id: str) -> str:
    tenant = str(tenant_id or "").strip()
    if not tenant or any(char in tenant for char in "/?#"):
        raise OidcConfigError(
            "The Entra tenant identifier is missing or malformed.",
            code="OIDC_TENANT_CONFIG",
        )
    return urllib.parse.quote(tenant, safe="")


def _split_env_list(value: Optional[str]) -> tuple[str, ...]:
    return tuple(part.strip() for part in str(value or "").split(",")
                 if part.strip())


def _split_env_scopes(value: Optional[str]) -> tuple[str, ...]:
    if not str(value or "").strip():
        return DEFAULT_SCOPES
    return tuple(part for part in str(value).replace(",", " ").split() if part)


@dataclass(frozen=True)
class ProviderConfig:
    """Everything needed to talk to one issuer.

    Construct through :meth:`google`, :meth:`entra` or
    :func:`provider_from_env`; the dataclass validates on creation so a
    half-configured provider fails at startup rather than mid-login.
    """

    name: str
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uris: tuple[str, ...]
    discovery_url: str
    scopes: tuple[str, ...] = DEFAULT_SCOPES
    tenant_claim: str = ""
    endpoint_hosts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "redirect_uris", tuple(str(uri).strip() for uri in self.redirect_uris)
        )
        object.__setattr__(
            self, "scopes", tuple(str(scope).strip() for scope in self.scopes)
        )
        if not self.tenant_claim:
            object.__setattr__(
                self,
                "tenant_claim",
                "hd" if self.name == PROVIDER_GOOGLE else "tid",
            )
        if not self.endpoint_hosts:
            if self.name == PROVIDER_GOOGLE:
                hosts = GOOGLE_ENDPOINT_HOSTS
            else:
                host = urllib.parse.urlparse(self.issuer).hostname
                hosts = (host,) if host else ()
            object.__setattr__(self, "endpoint_hosts", tuple(hosts))
        self.validate()

    # -- validation ---------------------------------------------------------

    def validate(self) -> None:
        if self.name not in PROVIDERS:
            raise OidcConfigError(
                "The identity provider is not supported. Use Google or "
                "Microsoft Entra ID.",
                code="OIDC_PROVIDER",
            )
        issuer = _parsed_https_url(self.issuer, "issuer")
        if self.name == PROVIDER_GOOGLE and self.issuer.rstrip("/") != GOOGLE_ISSUER:
            raise OidcConfigError(
                "Google sign-in must use the accounts.google.com issuer.",
                code="OIDC_PROVIDER",
            )
        if self.name == PROVIDER_GOOGLE and self.tenant_claim != "hd":
            raise OidcConfigError(
                "Google sign-in must map tenancy from the Workspace hosted "
                "domain (hd) claim.",
                code="OIDC_TENANT_CONFIG",
            )
        if self.name == PROVIDER_ENTRA and self.tenant_claim != "tid":
            raise OidcConfigError(
                "Entra sign-in must map tenancy from the tenant id (tid) claim.",
                code="OIDC_TENANT_CONFIG",
            )
        if not str(self.client_id or "").strip():
            raise OidcConfigError(
                "The OIDC client id is not configured.",
                code="OIDC_CLIENT_CONFIG",
            )
        if not str(self.client_secret or "").strip():
            raise OidcConfigError(
                "The OIDC client secret is not configured.",
                code="OIDC_CLIENT_CONFIG",
            )
        if not self.redirect_uris:
            raise OidcConfigError(
                "At least one exact OIDC redirect URI must be configured.",
                code="OIDC_REDIRECT_CONFIG",
            )
        for uri in self.redirect_uris:
            parsed = urllib.parse.urlparse(uri)
            if parsed.scheme == "https" and parsed.hostname:
                continue
            if parsed.scheme == "http" and parsed.hostname in {
                "localhost", "127.0.0.1", "::1",
            }:
                continue
            raise OidcConfigError(
                "Every OIDC redirect URI must be an absolute https URL "
                "(http is allowed only for localhost development).",
                code="OIDC_REDIRECT_CONFIG",
            )
        discovery = _parsed_https_url(self.discovery_url, "discovery URL")
        if issuer.hostname not in self.endpoint_hosts \
                and discovery.hostname not in self.endpoint_hosts:
            raise OidcConfigError(
                "The OIDC discovery endpoint host is not trusted for this "
                "provider.",
                code="OIDC_DISCOVERY",
            )
        if "openid" not in self.scopes:
            raise OidcConfigError(
                "The openid scope is required for OIDC sign-in.",
                code="OIDC_CLIENT_CONFIG",
            )

    def require_redirect_uri(self, redirect_uri: str) -> str:
        """Exact-match the redirect URI against the allowlist."""
        candidate = str(redirect_uri or "").strip()
        if candidate not in self.redirect_uris:
            raise OidcConfigError(
                "The OIDC redirect URI is not on the configured allowlist.",
                code="OIDC_REDIRECT_URI",
            )
        return candidate

    # -- factories ----------------------------------------------------------

    @classmethod
    def google(
        cls,
        *,
        client_id: str,
        client_secret: str,
        redirect_uris: tuple[str, ...],
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
    ) -> "ProviderConfig":
        return cls(
            name=PROVIDER_GOOGLE,
            issuer=GOOGLE_ISSUER,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uris=redirect_uris,
            discovery_url=GOOGLE_DISCOVERY_URL,
            scopes=scopes,
            tenant_claim="hd",
            endpoint_hosts=GOOGLE_ENDPOINT_HOSTS,
        )

    @classmethod
    def entra(
        cls,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        redirect_uris: tuple[str, ...],
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
        issuer: Optional[str] = None,
        discovery_url: Optional[str] = None,
    ) -> "ProviderConfig":
        quoted = _quote_tenant(tenant_id)
        resolved_issuer = (
            str(issuer).strip().rstrip("/")
            if issuer
            else ENTRA_ISSUER_TEMPLATE.format(tenant=quoted)
        )
        resolved_discovery = (
            str(discovery_url).strip()
            if discovery_url
            else resolved_issuer + "/.well-known/openid-configuration"
        )
        return cls(
            name=PROVIDER_ENTRA,
            issuer=resolved_issuer,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uris=redirect_uris,
            discovery_url=resolved_discovery,
            scopes=scopes,
            tenant_claim="tid",
        )


def _parsed_https_url(value: str, label: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(str(value or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise OidcConfigError(
            f"The OIDC {label} must be an absolute https URL.",
            code="OIDC_URL",
        )
    if parsed.username or parsed.password:
        raise OidcConfigError(
            f"The OIDC {label} must not contain credentials.",
            code="OIDC_URL",
        )
    return parsed


def provider_from_env(
    name: str,
    env: Optional[Mapping[str, str]] = None,
) -> ProviderConfig:
    """Build a provider from environment variables.

    Google: ``MSOE_OIDC_GOOGLE_CLIENT_ID``, ``_CLIENT_SECRET``,
    ``_REDIRECT_URIS`` (comma-separated), optional ``_SCOPES``.
    Entra: ``MSOE_OIDC_ENTRA_TENANT_ID``, ``_CLIENT_ID``, ``_CLIENT_SECRET``,
    ``_REDIRECT_URIS``, optional ``_SCOPES``, ``_ISSUER``, ``_DISCOVERY_URL``.
    """
    source = os.environ if env is None else env
    provider = str(name or "").strip().lower()
    if provider == PROVIDER_GOOGLE:
        prefix = "MSOE_OIDC_GOOGLE_"
        client_id = str(source.get(prefix + "CLIENT_ID") or "").strip()
        client_secret = str(source.get(prefix + "CLIENT_SECRET") or "").strip()
        redirects = _split_env_list(source.get(prefix + "REDIRECT_URIS"))
        scopes = _split_env_scopes(source.get(prefix + "SCOPES"))
        _require_provider_env(
            PROVIDER_GOOGLE,
            {
                prefix + "CLIENT_ID": client_id,
                prefix + "CLIENT_SECRET": client_secret,
                prefix + "REDIRECT_URIS": ",".join(redirects),
            },
        )
        return ProviderConfig.google(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uris=redirects,
            scopes=scopes,
        )
    if provider == PROVIDER_ENTRA:
        prefix = "MSOE_OIDC_ENTRA_"
        tenant_id = str(source.get(prefix + "TENANT_ID") or "").strip()
        client_id = str(source.get(prefix + "CLIENT_ID") or "").strip()
        client_secret = str(source.get(prefix + "CLIENT_SECRET") or "").strip()
        redirects = _split_env_list(source.get(prefix + "REDIRECT_URIS"))
        scopes = _split_env_scopes(source.get(prefix + "SCOPES"))
        _require_provider_env(
            PROVIDER_ENTRA,
            {
                prefix + "TENANT_ID": tenant_id,
                prefix + "CLIENT_ID": client_id,
                prefix + "CLIENT_SECRET": client_secret,
                prefix + "REDIRECT_URIS": ",".join(redirects),
            },
        )
        return ProviderConfig.entra(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uris=redirects,
            scopes=scopes,
            issuer=source.get(prefix + "ISSUER") or None,
            discovery_url=source.get(prefix + "DISCOVERY_URL") or None,
        )
    raise OidcConfigError(
        "The identity provider is not supported. Use Google or Microsoft "
        "Entra ID.",
        code="OIDC_PROVIDER",
    )


def _require_provider_env(provider: str, values: Mapping[str, str]) -> None:
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise OidcConfigError(
            f"{provider.title()} sign-in is not configured (need: "
            + ", ".join(missing) + ").",
            code="OIDC_CONFIG",
        )


def state_secret_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    """The HMAC secret for state/login cookies.

    Prefers ``MSOE_OIDC_STATE_SECRET`` and falls back to the already-required
    ``MSOE_GIBBON_SHARED_SECRET`` so one deployment secret can back both.
    """
    source = os.environ if env is None else env
    secret = str(
        source.get("MSOE_OIDC_STATE_SECRET")
        or source.get("MSOE_GIBBON_SHARED_SECRET")
        or ""
    ).strip()
    if len(secret) < 16:
        raise OidcConfigError(
            "OIDC state signing is not configured. Set MSOE_OIDC_STATE_SECRET "
            "to a random value of at least 16 characters.",
            code="OIDC_STATE_SECRET",
        )
    return secret


# ---------------------------------------------------------------------------
# Discovery document
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DiscoveryDocument:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: Optional[str] = None
    scopes_supported: tuple[str, ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


def _check_endpoint_host(
    label: str,
    url: str,
    allowed_hosts: tuple[str, ...],
    error_cls: type[OidcError] = DiscoveryError,
) -> str:
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme != "https" or not parsed.hostname:
        raise error_cls(
            f"The identity provider's {label} is not an https URL.",
            code="OIDC_DISCOVERY_ENDPOINT",
        )
    if parsed.username or parsed.password:
        raise error_cls(
            f"The identity provider's {label} contains credentials.",
            code="OIDC_DISCOVERY_ENDPOINT",
        )
    if allowed_hosts and parsed.hostname.lower() not in {
        host.lower() for host in allowed_hosts
    }:
        raise error_cls(
            f"The identity provider's {label} points at an untrusted host.",
            code="OIDC_DISCOVERY_ENDPOINT",
        )
    return str(url)


def _http_get_json(
    url: str,
    *,
    timeout_s: float,
    label: str,
    error_cls: type[OidcError],
    code: str,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url, headers={"Accept": "application/json"}, method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            status = int(getattr(response, "status", 200))
            raw = response.read(MAX_DOCUMENT_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise error_cls(
            f"The identity provider's {label} could not be loaded "
            f"(HTTP {exc.code}).",
            code=code,
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise error_cls(
            f"The identity provider's {label} could not be reached.",
            code=code,
        ) from exc
    if status != 200:
        raise error_cls(
            f"The identity provider's {label} could not be loaded "
            f"(HTTP {status}).",
            code=code,
        )
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise error_cls(
            f"The identity provider's {label} response is too large.",
            code=code,
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise error_cls(
            f"The identity provider's {label} response is not valid JSON.",
            code=code,
        ) from exc
    if not isinstance(payload, dict):
        raise error_cls(
            f"The identity provider's {label} response is not a JSON object.",
            code=code,
        )
    return payload


def _parse_discovery(
    payload: Mapping[str, Any],
    config: ProviderConfig,
) -> DiscoveryDocument:
    discovered_issuer = str(payload.get("issuer") or "").strip()
    if discovered_issuer.rstrip("/") != config.issuer.rstrip("/"):
        raise DiscoveryError(
            "The identity provider's discovery document names a different "
            "issuer than the configured one.",
            code="OIDC_DISCOVERY_ISSUER",
        )
    authorization = _check_endpoint_host(
        "authorization endpoint",
        str(payload.get("authorization_endpoint") or ""),
        config.endpoint_hosts,
    )
    token = _check_endpoint_host(
        "token endpoint",
        str(payload.get("token_endpoint") or ""),
        config.endpoint_hosts,
    )
    jwks = _check_endpoint_host(
        "signing-key endpoint",
        str(payload.get("jwks_uri") or ""),
        config.endpoint_hosts,
    )
    end_session: Optional[str] = None
    if payload.get("end_session_endpoint"):
        end_session = _check_endpoint_host(
            "sign-out endpoint",
            str(payload["end_session_endpoint"]),
            config.endpoint_hosts,
        )
    scopes = tuple(
        str(scope) for scope in (payload.get("scopes_supported") or [])
        if isinstance(scope, str)
    )
    return DiscoveryDocument(
        issuer=config.issuer,
        authorization_endpoint=authorization,
        token_endpoint=token,
        jwks_uri=jwks,
        end_session_endpoint=end_session,
        scopes_supported=scopes,
        raw=dict(payload),
    )


class DiscoveryCache:
    """Per-instance discovery cache (thread-safe, no module globals)."""

    def __init__(self, *, ttl_s: int = DISCOVERY_TTL_S) -> None:
        self._ttl_s = max(0, int(ttl_s))
        self._entries: dict[str, tuple[float, DiscoveryDocument]] = {}
        self._lock = threading.Lock()

    def get(
        self,
        config: ProviderConfig,
        *,
        now: Optional[float] = None,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> DiscoveryDocument:
        config.validate()
        current = time.time() if now is None else float(now)
        key = config.discovery_url
        with self._lock:
            entry = self._entries.get(key)
        if entry and current - entry[0] < self._ttl_s:
            return entry[1]
        payload = _http_get_json(
            key,
            timeout_s=timeout_s,
            label="configuration",
            error_cls=DiscoveryError,
            code="OIDC_DISCOVERY_FETCH",
        )
        document = _parse_discovery(payload, config)
        with self._lock:
            self._entries[key] = (current, document)
        return document

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def discover(
    config: ProviderConfig,
    *,
    cache: Optional[DiscoveryCache] = None,
    now: Optional[float] = None,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> DiscoveryDocument:
    """Fetch (or reuse) the provider's discovery document."""
    return (cache or DiscoveryCache()).get(
        config, now=now, timeout_s=timeout_s
    )


# ---------------------------------------------------------------------------
# PKCE (S256)
# ---------------------------------------------------------------------------


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(str(text) + "=" * (-len(str(text)) % 4))
    except (ValueError, TypeError) as exc:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        ) from exc


def generate_code_verifier() -> str:
    """A fresh RFC 7636 verifier (43–128 characters)."""
    return secrets.token_urlsafe(64)


def pkce_challenge(code_verifier: str) -> str:
    """S256 challenge for a verifier: base64url(sha256(verifier))."""
    verifier = str(code_verifier or "")
    if not _PKCE_VERIFIER_RE.match(verifier):
        raise OidcConfigError(
            "The PKCE code verifier must be 43–128 characters from the "
            "unreserved set.",
            code="OIDC_PKCE",
        )
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _b64url_encode(digest)


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)``."""
    verifier = generate_code_verifier()
    return verifier, pkce_challenge(verifier)


# ---------------------------------------------------------------------------
# Signed state (multi-worker safe: HMAC only, no process-global store)
# ---------------------------------------------------------------------------


def _validate_state_secret(secret: str) -> str:
    value = str(secret or "").strip()
    if len(value) < 16:
        raise OidcConfigError(
            "OIDC state signing needs a configured HMAC secret of at least "
            "16 characters.",
            code="OIDC_STATE_SECRET",
        )
    return value


def _normalise_state_ttl(ttl_s: int) -> int:
    ttl = int(ttl_s)
    if ttl <= 0 or ttl > MAX_STATE_TTL_S:
        raise OidcConfigError(
            "The OIDC state lifetime must be between 1 and "
            f"{MAX_STATE_TTL_S} seconds.",
            code="OIDC_STATE_TTL",
        )
    return ttl


def sign_state(
    secret: str,
    payload: Mapping[str, Any],
    *,
    now: Optional[float] = None,
    ttl_s: int = STATE_TTL_S,
) -> str:
    """HMAC-sign an OIDC state/login-cookie payload.

    The payload must declare ``purpose`` as ``oidc_state`` or ``oidc_login``.
    ``iat``/``exp``/``jti`` are added here.  The returned value is
    ``oidc1.<payload>.<signature>`` and needs no server-side storage, so every
    worker can verify it.
    """
    key = _validate_state_secret(secret)
    ttl = _normalise_state_ttl(ttl_s)
    if not isinstance(payload, Mapping):
        raise OidcConfigError(
            "The OIDC state payload must be a mapping.", code="OIDC_STATE"
        )
    body = dict(payload)
    if body.get("purpose") not in {STATE_PURPOSE, LOGIN_PURPOSE}:
        raise OidcConfigError(
            "The OIDC state payload has an unsupported purpose.",
            code="OIDC_STATE",
        )
    current = int(time.time() if now is None else float(now))
    body.setdefault("jti", secrets.token_hex(16))
    body["typ"] = _STATE_FORMAT
    body["iat"] = current
    body["exp"] = current + ttl
    encoded = _b64url_encode(
        json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = hmac.new(
        key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{_STATE_PREFIX}.{encoded}.{_b64url_encode(signature)}"


class ReplayGuard(Protocol):
    """Minimal single-use interface.

    A multi-worker deployment injects a shared implementation (Postgres row
    insert, Redis ``SET NX EX``).  :class:`MemoryReplayGuard` is per-process
    only but is enough for a single worker and for tests.
    """

    def claim(
        self, key: str, expires_at: int, *, now: Optional[float] = None
    ) -> bool: ...


class MemoryReplayGuard:
    """Per-instance, thread-safe replay set.

    Deliberately **not** a module singleton: constructing the guard (and its
    lifetime) belongs to the caller.  In a multi-worker deployment pass a
    shared store instead; the IdP's single-use authorization code remains the
    backstop when no shared guard is configured.
    """

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}
        self._lock = threading.Lock()

    def claim(
        self, key: str, expires_at: int, *, now: Optional[float] = None
    ) -> bool:
        name = str(key or "")
        if not name:
            return False
        current = int(time.time() if now is None else float(now))
        with self._lock:
            for seen_key, expiry in list(self._seen.items()):
                if expiry <= current:
                    self._seen.pop(seen_key, None)
            if name in self._seen:
                return False
            self._seen[name] = int(expires_at)
            return True

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


def verify_state(
    secret: str,
    token: str,
    *,
    purpose: str,
    now: Optional[float] = None,
    expected_provider: Optional[str] = None,
    expected_redirect_uri: Optional[str] = None,
    replay_guard: Optional[ReplayGuard] = None,
) -> dict[str, Any]:
    """Verify a signed state value, its TTL, and optionally consume its jti.

    Raising :class:`StateError` covers malformed, wrong-secret, tampered,
    expired, wrong-purpose and replayed values.
    """
    key = _validate_state_secret(secret)
    if purpose not in {STATE_PURPOSE, LOGIN_PURPOSE}:
        raise StateError(
            "The OIDC state purpose is not supported.", code="OIDC_STATE_PURPOSE"
        )
    text = str(token or "")
    if not text.isascii():
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        )
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != _STATE_PREFIX:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        )
    encoded, signature_b64 = parts[1], parts[2]
    try:
        signature = _b64url_decode(signature_b64)
    except StateError as exc:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        ) from exc
    expected = hmac.new(
        key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise StateError(
            "The OIDC sign-in state signature is not valid.",
            code="OIDC_STATE_SIGNATURE",
        )
    try:
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except (StateError, UnicodeDecodeError, ValueError) as exc:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        ) from exc
    if not isinstance(payload, dict) or payload.get("typ") != _STATE_FORMAT:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        )
    if payload.get("purpose") != purpose:
        raise StateError(
            "The OIDC sign-in state was issued for a different step.",
            code="OIDC_STATE_PURPOSE",
        )
    try:
        issued = int(payload["iat"])
        expires = int(payload["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError(
            "The OIDC sign-in state is malformed.", code="OIDC_STATE_MALFORMED"
        ) from exc
    current = float(time.time() if now is None else now)
    if issued > current + CLOCK_SKEW_S:
        raise StateError(
            "The OIDC sign-in state is not valid yet.",
            code="OIDC_STATE_NOT_YET_VALID",
        )
    if current > expires:
        raise StateError(
            "The OIDC sign-in request has expired. Start the sign-in again.",
            code="OIDC_STATE_EXPIRED",
        )
    if expected_provider is not None \
            and payload.get("provider") != expected_provider:
        raise StateError(
            "The OIDC sign-in state belongs to a different provider.",
            code="OIDC_STATE_PROVIDER",
        )
    if expected_redirect_uri is not None \
            and payload.get("redirect_uri") != expected_redirect_uri:
        raise StateError(
            "The OIDC sign-in state belongs to a different redirect URI.",
            code="OIDC_STATE_REDIRECT",
        )
    if replay_guard is not None:
        jti = payload.get("jti")
        if not isinstance(jti, str) or not jti:
            raise StateError(
                "The OIDC sign-in state has no replay identifier.",
                code="OIDC_STATE_MALFORMED",
            )
        if not replay_guard.claim(jti, expires, now=current):
            raise StateError(
                "This OIDC sign-in request has already been used. Start the "
                "sign-in again.",
                code="OIDC_STATE_REPLAYED",
            )
    return payload


# ---------------------------------------------------------------------------
# Authorization request / login round-trip helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoginStart:
    """What the route must send to the browser and set as a cookie."""

    authorization_url: str
    state: str
    state_cookie: str = field(repr=False)
    nonce: str
    redirect_uri: str
    code_challenge: str


@dataclass(frozen=True)
class LoginCallback:
    """Verified login data handed to the token-exchange step."""

    provider: str
    nonce: str
    code_verifier: str = field(repr=False)
    redirect_uri: str
    return_to: Optional[str]
    expires_at: int


def build_authorization_url(
    discovery: DiscoveryDocument,
    config: ProviderConfig,
    *,
    state: str,
    nonce: str,
    code_challenge: str,
    redirect_uri: str,
) -> str:
    """Build the provider authorization URL (PKCE S256 + nonce + state)."""
    config.require_redirect_uri(redirect_uri)
    if discovery.issuer.rstrip("/") != config.issuer.rstrip("/"):
        raise DiscoveryError(
            "The identity provider's discovery document does not match the "
            "configured issuer.",
            code="OIDC_DISCOVERY_ISSUER",
        )
    _check_endpoint_host(
        "authorization endpoint",
        discovery.authorization_endpoint,
        config.endpoint_hosts,
    )
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(config.scopes),
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    separator = "&" if "?" in discovery.authorization_endpoint else "?"
    return discovery.authorization_endpoint + separator + urllib.parse.urlencode(params)


def _safe_return_to(value: Optional[str]) -> Optional[str]:
    """Only same-origin paths are accepted; no scheme, host or ``//``."""
    if value is None:
        return None
    path = str(value).strip()
    if not path:
        return None
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise OidcConfigError(
            "The post-login return path must be a local path beginning with /.",
            code="OIDC_RETURN_TO",
        )
    return path


def start_login(
    config: ProviderConfig,
    discovery: DiscoveryDocument,
    *,
    state_secret: str,
    redirect_uri: str,
    return_to: Optional[str] = None,
    now: Optional[float] = None,
    ttl_s: int = STATE_TTL_S,
) -> LoginStart:
    """Create the state + login cookie + authorization URL for one attempt.

    The PKCE verifier only travels in the signed cookie; the URL-borne state
    carries the matching ``jti``/nonce so the callback can bind the two.
    """
    config.validate()
    redirect = config.require_redirect_uri(redirect_uri)
    if discovery.issuer.rstrip("/") != config.issuer.rstrip("/"):
        raise DiscoveryError(
            "The identity provider's discovery document does not match the "
            "configured issuer.",
            code="OIDC_DISCOVERY_ISSUER",
        )
    current = int(time.time() if now is None else float(now))
    verifier, challenge = generate_pkce_pair()
    nonce = secrets.token_urlsafe(32)
    jti = secrets.token_hex(16)
    safe_return = _safe_return_to(return_to)
    base = {
        "provider": config.name,
        "jti": jti,
        "nonce": nonce,
        "redirect_uri": redirect,
    }
    state_payload = dict(base, purpose=STATE_PURPOSE)
    if safe_return:
        state_payload["return_to"] = safe_return
    cookie_payload = dict(
        base, purpose=LOGIN_PURPOSE, code_verifier=verifier
    )
    state = sign_state(state_secret, state_payload, now=current, ttl_s=ttl_s)
    state_cookie = sign_state(
        state_secret, cookie_payload, now=current, ttl_s=ttl_s
    )
    return LoginStart(
        authorization_url=build_authorization_url(
            discovery,
            config,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            redirect_uri=redirect,
        ),
        state=state,
        state_cookie=state_cookie,
        nonce=nonce,
        redirect_uri=redirect,
        code_challenge=challenge,
    )


def finish_login(
    config: ProviderConfig,
    *,
    state: str,
    state_cookie: str,
    state_secret: str,
    now: Optional[float] = None,
    replay_guard: Optional[ReplayGuard] = None,
) -> LoginCallback:
    """Verify the callback's ``state`` and cookie, returning the verifier.

    Both values are HMAC-signed; the cookie is expected to have been set with
    ``HttpOnly``/``Secure``/``SameSite=Lax``.  Replay is refused when a guard
    is supplied, and always by the IdP because the authorization code is
    single-use.
    """
    config.validate()
    cookie = verify_state(
        state_secret,
        state_cookie,
        purpose=LOGIN_PURPOSE,
        now=now,
        expected_provider=config.name,
    )
    callback_state = verify_state(
        state_secret,
        state,
        purpose=STATE_PURPOSE,
        now=now,
        expected_provider=config.name,
        expected_redirect_uri=str(cookie.get("redirect_uri") or ""),
        replay_guard=replay_guard,
    )
    for field_name in ("jti", "nonce", "redirect_uri"):
        left = str(cookie.get(field_name) or "")
        right = str(callback_state.get(field_name) or "")
        if not left or not hmac.compare_digest(left, right):
            raise StateError(
                "The OIDC sign-in state does not match this browser session. "
                "Start the sign-in again.",
                code="OIDC_STATE_MISMATCH",
            )
    verifier = str(cookie.get("code_verifier") or "")
    if not _PKCE_VERIFIER_RE.match(verifier):
        raise StateError(
            "The OIDC sign-in state has no valid PKCE verifier.",
            code="OIDC_STATE_MALFORMED",
        )
    return LoginCallback(
        provider=config.name,
        nonce=str(callback_state["nonce"]),
        code_verifier=verifier,
        redirect_uri=str(callback_state["redirect_uri"]),
        return_to=(
            str(callback_state["return_to"])
            if callback_state.get("return_to")
            else None
        ),
        expires_at=int(callback_state["exp"]),
    )


def exchange_code(
    config: ProviderConfig,
    discovery: DiscoveryDocument,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    timeout_s: float = HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    """Exchange the authorization code for tokens (client secret in the body).

    Returns the parsed token response and requires an ``id_token`` — the route
    still has to verify it with :func:`verify_id_token`.
    """
    config.validate()
    config.require_redirect_uri(redirect_uri)
    if discovery.issuer.rstrip("/") != config.issuer.rstrip("/"):
        raise TokenExchangeError(
            "The sign-in response came from the wrong identity provider.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    _check_endpoint_host(
        "token endpoint",
        discovery.token_endpoint,
        config.endpoint_hosts,
    )
    if not str(code or "").strip():
        raise TokenExchangeError(
            "The identity provider did not return an authorization code.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    if not _PKCE_VERIFIER_RE.match(str(code_verifier or "")):
        raise TokenExchangeError(
            "The PKCE code verifier is malformed.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    form = {
        "grant_type": "authorization_code",
        "code": str(code),
        "redirect_uri": redirect_uri,
        "client_id": config.client_id,
        "client_secret": config.client_secret,
        "code_verifier": str(code_verifier),
    }
    body = urllib.parse.urlencode(form).encode("ascii")
    request = urllib.request.Request(
        discovery.token_endpoint,
        data=body,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            status = int(getattr(response, "status", 200))
            raw = response.read(MAX_DOCUMENT_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise TokenExchangeError(
            "The identity provider rejected the sign-in code "
            f"(HTTP {exc.code}). Start the sign-in again.",
            code="OIDC_TOKEN_EXCHANGE",
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TokenExchangeError(
            "The identity provider could not be reached to finish sign-in.",
            code="OIDC_TOKEN_EXCHANGE",
        ) from exc
    if status != 200:
        raise TokenExchangeError(
            "The identity provider rejected the sign-in code "
            f"(HTTP {status}). Start the sign-in again.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise TokenExchangeError(
            "The identity provider's token response is too large.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TokenExchangeError(
            "The identity provider's token response is not valid JSON.",
            code="OIDC_TOKEN_EXCHANGE",
        ) from exc
    if not isinstance(payload, dict):
        raise TokenExchangeError(
            "The identity provider's token response is malformed.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    error = payload.get("error")
    if error:
        safe_error = re.sub(r"[^a-z0-9_]", "", str(error).lower())[:64]
        raise TokenExchangeError(
            "The identity provider rejected the sign-in code"
            + (f" ({safe_error})." if safe_error else ".")
            + " Start the sign-in again.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    if not str(payload.get("id_token") or "").strip():
        raise TokenExchangeError(
            "The identity provider's token response has no ID token.",
            code="OIDC_TOKEN_EXCHANGE",
        )
    return payload


# ---------------------------------------------------------------------------
# JWKS cache and ID-token verification
# ---------------------------------------------------------------------------


@dataclass
class _JwksEntry:
    fetched_at: float
    keys: dict[str, dict[str, Any]]


class JwksCache:
    """Per-instance JWKS cache with rotation-aware refresh.

    A key that is not in a fresh cache triggers a refetch only once per
    ``min_refresh_s``; a bogus ``kid`` loop therefore cannot hammer the IdP.
    A genuine rotation is picked up by the next login after that window, or
    immediately when the cache TTL has elapsed.
    """

    def __init__(
        self,
        *,
        ttl_s: int = JWKS_TTL_S,
        min_refresh_s: int = JWKS_MIN_REFRESH_S,
    ) -> None:
        self._ttl_s = max(0, int(ttl_s))
        self._min_refresh_s = max(0, int(min_refresh_s))
        self._entries: dict[str, _JwksEntry] = {}
        self._lock = threading.Lock()

    def _fetch(
        self, jwks_uri: str, *, timeout_s: float
    ) -> dict[str, dict[str, Any]]:
        payload = _http_get_json(
            jwks_uri,
            timeout_s=timeout_s,
            label="signing keys",
            error_cls=DiscoveryError,
            code="OIDC_JWKS_FETCH",
        )
        raw_keys = payload.get("keys")
        if not isinstance(raw_keys, list):
            raise DiscoveryError(
                "The identity provider's signing-key document is malformed.",
                code="OIDC_JWKS_FORMAT",
            )
        keys: dict[str, dict[str, Any]] = {}
        for raw_key in raw_keys:
            if not isinstance(raw_key, dict):
                continue
            kid = raw_key.get("kid")
            if not isinstance(kid, str) or not kid:
                continue
            if raw_key.get("kty") not in {"RSA", "EC"}:
                continue
            keys[kid] = raw_key
        if not keys:
            raise DiscoveryError(
                "The identity provider's signing-key document has no usable "
                "keys.",
                code="OIDC_JWKS_FORMAT",
            )
        return keys

    def signing_key(
        self,
        jwks_uri: str,
        kid: str,
        algorithm: str,
        *,
        now: Optional[float] = None,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> Any:
        _require_jwt()
        _check_endpoint_host(
            "signing-key endpoint", jwks_uri, (), DiscoveryError
        )
        current = time.time() if now is None else float(now)
        with self._lock:
            entry = self._entries.get(jwks_uri)
        stale = entry is None or current - entry.fetched_at >= self._ttl_s
        missing = entry is not None and kid not in entry.keys
        can_refresh = (
            entry is None
            or stale
            or current - entry.fetched_at >= self._min_refresh_s
        )
        if stale or (missing and can_refresh):
            keys = self._fetch(jwks_uri, timeout_s=timeout_s)
            with self._lock:
                self._entries[jwks_uri] = _JwksEntry(current, keys)
            entry = self._entries[jwks_uri]
        if entry is None or kid not in entry.keys:
            raise TokenError(
                "The ID token is signed with a key the identity provider no "
                "longer publishes.",
                code="OIDC_TOKEN_KEY",
            )
        try:
            return PyJWK(entry.keys[kid], algorithm=algorithm).key
        except Exception as exc:
            raise TokenError(
                "The identity provider's signing key could not be used.",
                code="OIDC_TOKEN_KEY",
            ) from exc

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def _email_verified(value: Any) -> Optional[bool]:
    """Expose the claim without inventing it: unknown shapes become ``None``."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return None


def verify_id_token(
    id_token: str,
    *,
    config: ProviderConfig,
    discovery: DiscoveryDocument,
    expected_nonce: str,
    jwks_cache: JwksCache,
    now: Optional[float] = None,
    leeway_s: int = CLOCK_SKEW_S,
) -> dict[str, Any]:
    """Verify an OIDC ID token and return its validated claims.

    Checks signature (RS256/ES256 only), exact issuer, audience, exp/nbf/iat
    with ``leeway_s``, required claims and the login nonce.  ``email_verified``
    is normalised to ``True``/``False``/``None`` and never defaulted.
    """
    _require_jwt()
    config.validate()
    if str(discovery.issuer).rstrip("/") != config.issuer.rstrip("/"):
        raise TokenError(
            "The ID token was checked against the wrong issuer configuration.",
            code="OIDC_TOKEN_ISSUER",
        )
    _check_endpoint_host(
        "signing-key endpoint", discovery.jwks_uri, config.endpoint_hosts
    )
    token = str(id_token or "")
    if not token:
        raise TokenError(
            "Sign-in did not return an ID token.", code="OIDC_TOKEN_MALFORMED"
        )
    if not token.isascii():
        raise TokenError(
            "The ID token is malformed.", code="OIDC_TOKEN_MALFORMED"
        )
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise TokenError(
            "The ID token is malformed.", code="OIDC_TOKEN_MALFORMED"
        ) from exc
    if not isinstance(header, dict):
        raise TokenError(
            "The ID token is malformed.", code="OIDC_TOKEN_MALFORMED"
        )
    algorithm = str(header.get("alg") or "")
    if algorithm not in ALLOWED_ID_TOKEN_ALGORITHMS:
        raise TokenError(
            "The ID token uses a signing algorithm that is not accepted.",
            code="OIDC_TOKEN_ALGORITHM",
        )
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise TokenError(
            "The ID token has no signing key identifier.",
            code="OIDC_TOKEN_MALFORMED",
        )
    key = jwks_cache.signing_key(
        discovery.jwks_uri, kid, algorithm, now=now
    )
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[algorithm],
            audience=config.client_id,
            issuer=config.issuer,
            leeway=int(leeway_s),
            options={
                "require": ["iss", "aud", "exp", "iat", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError(
            "The ID token has expired. Start the sign-in again.",
            code="OIDC_TOKEN_EXPIRED",
        ) from exc
    except jwt.ImmatureSignatureError as exc:
        raise TokenError(
            "The ID token is not valid yet.", code="OIDC_TOKEN_NOT_YET_VALID"
        ) from exc
    except jwt.InvalidAudienceError as exc:
        raise TokenError(
            "The ID token was issued for a different application.",
            code="OIDC_TOKEN_AUDIENCE",
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise TokenError(
            "The ID token was issued by a different identity provider.",
            code="OIDC_TOKEN_ISSUER",
        ) from exc
    except jwt.InvalidSignatureError as exc:
        raise TokenError(
            "The ID token signature is not valid.",
            code="OIDC_TOKEN_SIGNATURE",
        ) from exc
    except jwt.MissingRequiredClaimError as exc:
        raise TokenError(
            "The ID token is missing a required claim.",
            code="OIDC_TOKEN_MISSING_CLAIM",
        ) from exc
    except jwt.DecodeError as exc:
        raise TokenError(
            "The ID token is malformed.", code="OIDC_TOKEN_MALFORMED"
        ) from exc
    except jwt.PyJWTError as exc:
        raise TokenError(
            "The ID token could not be verified.", code="OIDC_TOKEN_INVALID"
        ) from exc
    if not isinstance(claims, dict):
        raise TokenError(
            "The ID token is malformed.", code="OIDC_TOKEN_MALFORMED"
        )
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise TokenError(
            "The ID token has no subject identifier.",
            code="OIDC_TOKEN_MISSING_CLAIM",
        )
    token_nonce = claims.get("nonce")
    expected = str(expected_nonce or "")
    if not isinstance(token_nonce, str) or not expected \
            or not hmac.compare_digest(token_nonce, expected):
        raise TokenError(
            "The ID token does not match this sign-in attempt.",
            code="OIDC_TOKEN_NONCE",
        )
    claims["email_verified"] = _email_verified(claims.get("email_verified"))
    return claims


# ---------------------------------------------------------------------------
# Tenant mapping — explicit server-side allowlist only
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TenantRule:
    """One issuer's tenant→school allowlist.

    ``claim`` is Entra ``tid`` or Google Workspace ``hd``.  ``allowlist`` maps
    exact tenant values (aliases allowed) to the local ``school_id``.  Nothing
    here is derived from a user-supplied email or domain.
    """

    issuer: str
    claim: str
    allowlist: Mapping[str, str]

    def __post_init__(self) -> None:
        issuer = str(self.issuer or "").strip().rstrip("/")
        claim = str(self.claim or "").strip()
        if not issuer.startswith("https://"):
            raise OidcConfigError(
                "A tenant rule needs an absolute https issuer.",
                code="OIDC_TENANT_CONFIG",
            )
        if claim not in {"tid", "hd"}:
            raise OidcConfigError(
                "A tenant rule must map Entra tid or Google hd.",
                code="OIDC_TENANT_CONFIG",
            )
        cleaned: dict[str, str] = {}
        for tenant, school_id in dict(self.allowlist).items():
            tenant_key = str(tenant or "").strip()
            school = str(school_id or "").strip()
            if not tenant_key or not school:
                raise OidcConfigError(
                    "Tenant allowlist entries need a tenant value and a "
                    "school id.",
                    code="OIDC_TENANT_CONFIG",
                )
            cleaned[tenant_key] = school
        if not cleaned:
            raise OidcConfigError(
                "A tenant rule needs at least one allowlisted tenant.",
                code="OIDC_TENANT_CONFIG",
            )
        object.__setattr__(self, "issuer", issuer)
        object.__setattr__(self, "claim", claim)
        object.__setattr__(self, "allowlist", cleaned)


@dataclass(frozen=True)
class TenantResolution:
    school_id: str
    issuer: str
    claim: str
    claim_value: str = field(repr=False)
    email_verified: Optional[bool] = None


def resolve_tenant(
    claims: Mapping[str, Any],
    rules: Mapping[str, TenantRule],
) -> TenantResolution:
    """Resolve ``school_id`` from a verified token's issuer and tenant claim.

    The issuer must match a configured rule exactly; the tenant value must be
    in that rule's allowlist.  An explicitly unverified email is refused, while
    a missing ``email_verified`` claim stays ``None`` (Entra often omits it).
    Email/domain strings are never used for tenancy.
    """
    if not isinstance(claims, Mapping):
        raise TenantError(
            "The identity token has no verifiable claims.",
            code="OIDC_TOKEN_MALFORMED",
        )
    issuer = str(claims.get("iss") or "").strip()
    if not issuer:
        raise TenantError(
            "The identity token has no issuer.", code="OIDC_UNKNOWN_ISSUER"
        )
    rule = rules.get(issuer) or rules.get(issuer.rstrip("/"))
    if rule is None:
        rule = next(
            (
                candidate
                for key, candidate in rules.items()
                if str(key).rstrip("/") == issuer.rstrip("/")
            ),
            None,
        )
    if rule is None:
        raise TenantError(
            "Sign-in from this identity provider is not enabled for any "
            "school. Ask your IT administrator to enable it.",
            code="OIDC_UNKNOWN_ISSUER",
        )
    if _email_verified(claims.get("email_verified")) is False:
        raise TenantError(
            "The identity provider says this account's email address is not "
            "verified, so sign-in cannot continue. Contact your IT "
            "administrator.",
            code="OIDC_EMAIL_UNVERIFIED",
        )
    raw_value = claims.get(rule.claim)
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise TenantError(
            "This account does not carry the tenant information needed to "
            "choose a school. Ask your IT administrator to check the sign-in "
            "configuration.",
            code="OIDC_UNKNOWN_TENANT",
        )
    wanted = raw_value.strip().casefold()
    school_id: Optional[str] = None
    matched_value = raw_value.strip()
    for tenant_value, mapped_school in rule.allowlist.items():
        if str(tenant_value).strip().casefold() == wanted:
            school_id = str(mapped_school).strip()
            matched_value = str(tenant_value)
            break
    if not school_id:
        raise TenantError(
            "This account's organisation is not linked to a school in this "
            "deployment. Ask your IT administrator to add the school's "
            "identity-provider tenant.",
            code="OIDC_UNKNOWN_TENANT",
        )
    return TenantResolution(
        school_id=school_id,
        issuer=rule.issuer,
        claim=rule.claim,
        claim_value=matched_value,
        email_verified=_email_verified(claims.get("email_verified")),
    )


def _tenant_map_from_env(
    value: Optional[str], env_name: str
) -> dict[str, str]:
    text = str(value or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise OidcConfigError(
            f"{env_name} must be a JSON object mapping tenant values to "
            "school ids.",
            code="OIDC_TENANT_CONFIG",
        ) from exc
    if not isinstance(parsed, dict):
        raise OidcConfigError(
            f"{env_name} must be a JSON object mapping tenant values to "
            "school ids.",
            code="OIDC_TENANT_CONFIG",
        )
    return {
        tenant.strip(): school.strip()
        for tenant, school in parsed.items()
        if isinstance(tenant, str) and isinstance(school, str)
        and tenant.strip() and school.strip()
    }


def tenant_rules_from_env(
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, TenantRule]:
    """Build issuer-keyed tenant rules from server-side environment config.

    * ``MSOE_OIDC_GOOGLE_HD_MAP`` — JSON ``{"school.edu": "school-a"}``.
    * ``MSOE_OIDC_ENTRA_TENANT_MAP`` — JSON ``{"<tid>": "school-a"}``; aliases
      may map several tenant ids to the same school.

    Entra's issuer comes from ``MSOE_OIDC_ENTRA_ISSUER`` or
    ``MSOE_OIDC_ENTRA_TENANT_ID``.
    """
    source = os.environ if env is None else env
    rules: dict[str, TenantRule] = {}
    google_map = _tenant_map_from_env(
        source.get("MSOE_OIDC_GOOGLE_HD_MAP"), "MSOE_OIDC_GOOGLE_HD_MAP"
    )
    if google_map:
        rules[GOOGLE_ISSUER] = TenantRule(GOOGLE_ISSUER, "hd", google_map)
    entra_map = _tenant_map_from_env(
        source.get("MSOE_OIDC_ENTRA_TENANT_MAP"), "MSOE_OIDC_ENTRA_TENANT_MAP"
    )
    if entra_map:
        tenant_id = str(source.get("MSOE_OIDC_ENTRA_TENANT_ID") or "").strip()
        issuer = str(source.get("MSOE_OIDC_ENTRA_ISSUER") or "").strip()
        if not issuer:
            if not tenant_id:
                raise OidcConfigError(
                    "Microsoft Entra tenant mapping needs "
                    "MSOE_OIDC_ENTRA_TENANT_ID or MSOE_OIDC_ENTRA_ISSUER.",
                    code="OIDC_TENANT_CONFIG",
                )
            issuer = ENTRA_ISSUER_TEMPLATE.format(tenant=_quote_tenant(tenant_id))
        issuer = issuer.rstrip("/")
        rules[issuer] = TenantRule(issuer, "tid", entra_map)
    return rules


__all__ = [
    "ALLOWED_ID_TOKEN_ALGORITHMS",
    "CLOCK_SKEW_S",
    "DiscoveryCache",
    "DiscoveryDocument",
    "DiscoveryError",
    "GOOGLE_ISSUER",
    "JwksCache",
    "LOGIN_PURPOSE",
    "LoginCallback",
    "LoginStart",
    "MemoryReplayGuard",
    "OidcConfigError",
    "OidcError",
    "PROVIDERS",
    "PROVIDER_ENTRA",
    "PROVIDER_GOOGLE",
    "ProviderConfig",
    "ReplayGuard",
    "STATE_TTL_S",
    "STATE_PURPOSE",
    "StateError",
    "TenantError",
    "TenantResolution",
    "TenantRule",
    "TokenError",
    "TokenExchangeError",
    "build_authorization_url",
    "discover",
    "exchange_code",
    "finish_login",
    "generate_code_verifier",
    "generate_pkce_pair",
    "pkce_challenge",
    "provider_from_env",
    "resolve_tenant",
    "sign_state",
    "start_login",
    "state_secret_from_env",
    "tenant_rules_from_env",
    "verify_id_token",
    "verify_state",
]
