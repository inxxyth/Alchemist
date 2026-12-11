"""Google OAuth 2.0 for read-only Google Classroom access.

This is the credential half of the Classroom integration
(docs/PROD-READINESS-PLAN.md §2, Phase I1).  It builds an authorization-code
consent URL with PKCE (S256), exchanges the code for a token bundle and
refreshes an access token.  It deliberately contains no FastAPI imports, no
routes, no environment reads, no logging and no process-global state; a later
wave wires it into ``main.py`` and ``connectors/classroom/connector.py``.

Scope posture
-------------
:meth:`GoogleOAuthConfig.classroom_readonly` requests exactly three read-only
scopes::

    https://www.googleapis.com/auth/classroom.courses.readonly
    https://www.googleapis.com/auth/classroom.rosters.readonly
    https://www.googleapis.com/auth/classroom.coursework.students.readonly

No Gmail, Drive, Calendar or Classroom write scope is requested.  There is no
method here that reads school data or writes to Google.

Token handling
--------------
Tokens are returned to the caller and then forgotten.  This module does not
cache, persist or log them.  The caller must store them behind a ``token_ref``
(a reference to a server-side secret store), exactly as
``alan/connector_accounts.py`` does — never a raw token in a database row,
fixture, filename or log line.  Refresh scheduling belongs to the caller:
renew before ``expires_in`` elapses (a 60-second margin is reasonable), and
keep the existing refresh token when a refresh response omits a replacement.

Transport
---------
Every network call goes through an injectable transport::

    transport(method, url, headers, body, timeout) -> (status, headers, body)

The default implementation uses stdlib ``urllib`` (no new dependency).  The
timeout is clamped to 1–30 seconds.  The client secret is sent only in the
form-encoded POST body to ``token_uri``; it never appears in a URL, header,
error message or ``repr``.

Typed errors
------------
:class:`GoogleOAuthConfigError`, :class:`GoogleOAuthExchangeError`,
:class:`GoogleOAuthRefreshError` and :class:`GoogleOAuthMalformedError` carry
a stable ``code`` and a plain-English message safe to show a user.  Raw
tokens, authorization codes, client secrets and response bodies are never
included in an exception message or ``repr``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"

#: Read-only scopes only.  No ``classroom.coursework.students`` write scope,
#: and no Gmail/Drive scope.
CLASSROOM_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.rosters.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.students.readonly",
)

DEFAULT_TIMEOUT_S = 10.0
MIN_TIMEOUT_S = 1.0
MAX_TIMEOUT_S = 30.0
MAX_RESPONSE_BYTES = 64 * 1024
MAX_STATE_LENGTH = 512
MAX_SCOPE_COUNT = 20
MAX_SCOPE_LENGTH = 256
MAX_SECRET_LENGTH = 4096

_PKCE_VERIFIER_RE = re.compile(r"\A[A-Za-z0-9\-._~]{43,128}\Z")

#: ``(method, url, headers, body, timeout)`` -> ``(status, headers, body)``.
Transport = Callable[
    [str, str, dict[str, str], bytes, float],
    tuple[int, dict[str, str], bytes],
]


# ---------------------------------------------------------------------------
# Typed errors — stable codes, plain English, no credential contents
# ---------------------------------------------------------------------------


class GoogleOAuthError(Exception):
    """Base refusal for every Google OAuth path.

    ``code`` is stable for audit rows and API mapping.  Messages never contain
    an access token, refresh token, authorization code, client secret or raw
    provider response body.
    """

    code = "GOOGLE_OAUTH_ERROR"

    def __init__(self, message: str, *, code: Optional[str] = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class GoogleOAuthConfigError(GoogleOAuthError):
    """The OAuth client configuration or a requested value is invalid."""

    code = "GOOGLE_OAUTH_CONFIG"


class GoogleOAuthExchangeError(GoogleOAuthError):
    """The authorization code could not be exchanged for tokens."""

    code = "GOOGLE_OAUTH_EXCHANGE"


class GoogleOAuthRefreshError(GoogleOAuthError):
    """The refresh token was rejected or the refresh request failed."""

    code = "GOOGLE_OAUTH_REFRESH"


class GoogleOAuthMalformedError(GoogleOAuthError):
    """The token response was unreadable or broke the documented contract."""

    code = "GOOGLE_OAUTH_MALFORMED"


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _clean_text(value: Any, label: str, *, max_length: int = 512) -> str:
    text = str(value or "").strip()
    if not text:
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} is not configured.",
            code="GOOGLE_OAUTH_CONFIG",
        )
    if len(text) > max_length:
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} is too long.",
            code="GOOGLE_OAUTH_CONFIG",
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} contains control characters.",
            code="GOOGLE_OAUTH_CONFIG",
        )
    return text


def _normalise_scopes(scopes: Sequence[str] | str) -> tuple[str, ...]:
    if isinstance(scopes, str):
        parts: list[Any] = scopes.replace(",", " ").split()
    else:
        try:
            parts = list(scopes)
        except TypeError:
            raise GoogleOAuthConfigError(
                "Google OAuth scopes must be a sequence of scope strings.",
                code="GOOGLE_OAUTH_SCOPES",
            ) from None
    cleaned: list[str] = []
    for part in parts:
        scope = str(part or "").strip()
        if not scope:
            continue
        if any(char.isspace() for char in scope):
            raise GoogleOAuthConfigError(
                "Each Google OAuth scope must be one token with no whitespace.",
                code="GOOGLE_OAUTH_SCOPES",
            )
        if len(scope) > MAX_SCOPE_LENGTH:
            raise GoogleOAuthConfigError(
                "A Google OAuth scope is too long.",
                code="GOOGLE_OAUTH_SCOPES",
            )
        if scope not in cleaned:
            cleaned.append(scope)
    if not cleaned:
        raise GoogleOAuthConfigError(
            "At least one Google OAuth scope must be configured.",
            code="GOOGLE_OAUTH_SCOPES",
        )
    if len(cleaned) > MAX_SCOPE_COUNT:
        raise GoogleOAuthConfigError(
            "Too many Google OAuth scopes were requested.",
            code="GOOGLE_OAUTH_SCOPES",
        )
    return tuple(cleaned)


def _parsed_https_url(value: Any, label: str) -> str:
    text = str(value or "").strip()
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} must be an absolute http(s) URL.",
            code="GOOGLE_OAUTH_URL",
        )
    if parsed.scheme == "http" and parsed.hostname not in {
        "localhost", "127.0.0.1", "::1",
    }:
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} must use https (http is allowed only "
            "for localhost development).",
            code="GOOGLE_OAUTH_URL",
        )
    if parsed.username or parsed.password:
        raise GoogleOAuthConfigError(
            f"The Google OAuth {label} must not contain credentials.",
            code="GOOGLE_OAUTH_URL",
        )
    return text


def _bounded_timeout(value: Any) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise GoogleOAuthConfigError(
            "The Google OAuth timeout must be a number of seconds.",
            code="GOOGLE_OAUTH_TIMEOUT",
        ) from None
    if seconds != seconds:  # NaN
        raise GoogleOAuthConfigError(
            "The Google OAuth timeout must be a number of seconds.",
            code="GOOGLE_OAUTH_TIMEOUT",
        )
    return max(MIN_TIMEOUT_S, min(seconds, MAX_TIMEOUT_S))


def _clean_state(state: Any) -> str:
    text = str(state or "")
    if not text or len(text) > MAX_STATE_LENGTH:
        raise GoogleOAuthConfigError(
            "state must be 1..512 printable ASCII characters supplied by the "
            "caller; refusing to build a consent URL without it.",
            code="GOOGLE_OAUTH_STATE",
        )
    if any(ord(char) < 32 or ord(char) > 126 for char in text):
        raise GoogleOAuthConfigError(
            "state must be printable ASCII; refusing to build a consent URL.",
            code="GOOGLE_OAUTH_STATE",
        )
    return text


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GoogleOAuthConfig:
    """One Google OAuth client.

    Construct with explicit values or with :meth:`classroom_readonly`.  The
    secret is excluded from ``repr``; constructing an invalid configuration
    raises :class:`GoogleOAuthConfigError` immediately.
    """

    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str
    scopes: tuple[str, ...] = CLASSROOM_SCOPES
    auth_uri: str = GOOGLE_AUTH_URI
    token_uri: str = GOOGLE_TOKEN_URI
    timeout_s: float = DEFAULT_TIMEOUT_S

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "client_id", _clean_text(self.client_id, "client id")
        )
        object.__setattr__(
            self, "client_secret",
            _clean_text(
                self.client_secret, "client secret",
                max_length=MAX_SECRET_LENGTH,
            ),
        )
        object.__setattr__(
            self, "redirect_uri",
            _parsed_https_url(self.redirect_uri, "redirect URI"),
        )
        object.__setattr__(self, "scopes", _normalise_scopes(self.scopes))
        object.__setattr__(
            self, "auth_uri",
            _parsed_https_url(self.auth_uri, "authorization endpoint"),
        )
        object.__setattr__(
            self, "token_uri",
            _parsed_https_url(self.token_uri, "token endpoint"),
        )
        object.__setattr__(self, "timeout_s", _bounded_timeout(self.timeout_s))

    def validate(self) -> None:
        """Re-check the configuration without performing any I/O."""
        _clean_text(self.client_id, "client id")
        _clean_text(
            self.client_secret, "client secret", max_length=MAX_SECRET_LENGTH
        )
        _parsed_https_url(self.redirect_uri, "redirect URI")
        _normalise_scopes(self.scopes)
        _parsed_https_url(self.auth_uri, "authorization endpoint")
        _parsed_https_url(self.token_uri, "token endpoint")
        _bounded_timeout(self.timeout_s)

    @classmethod
    def classroom_readonly(
        cls,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
    ) -> "GoogleOAuthConfig":
        """The sanctioned read-only Classroom client.

        Requests exactly :data:`CLASSROOM_SCOPES` and nothing else.
        """
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scopes=CLASSROOM_SCOPES,
        )


# ---------------------------------------------------------------------------
# PKCE (S256)
# ---------------------------------------------------------------------------


def generate_code_verifier() -> str:
    """A fresh RFC 7636 verifier (43–128 unreserved characters)."""
    return secrets.token_urlsafe(64)


def pkce_challenge(code_verifier: str) -> str:
    """S256 challenge: base64url(sha256(verifier)) without padding."""
    verifier = str(code_verifier or "")
    if not _PKCE_VERIFIER_RE.match(verifier):
        raise GoogleOAuthConfigError(
            "The PKCE code verifier must be 43–128 characters from the "
            "unreserved set.",
            code="GOOGLE_OAUTH_PKCE",
        )
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)``."""
    verifier = generate_code_verifier()
    return verifier, pkce_challenge(verifier)


# ---------------------------------------------------------------------------
# Consent URL
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConsentRequest:
    """What the route must send to the browser and remember per attempt.

    ``code_verifier`` is secret-like: keep it server-side (the OIDC login
    cookie pattern) and never put it in the authorization URL.
    """

    url: str
    state: str
    code_verifier: str = field(repr=False)
    code_challenge: str
    redirect_uri: str

    @property
    def consent_url(self) -> str:
        """Alias for :attr:`url`."""
        return self.url

    def __str__(self) -> str:
        return self.url


def build_consent_url(
    config: GoogleOAuthConfig,
    state: str,
    *,
    access_type: str = "offline",
    prompt: str = "consent",
    include_granted_scopes: str = "true",
) -> ConsentRequest:
    """Build the Google authorization URL with PKCE S256.

    ``state`` is caller-supplied and echoed exactly; this module neither
    generates nor verifies it.  ``access_type="offline"`` plus
    ``prompt="consent"`` is what makes Google return a refresh token on the
    exchange.
    """
    config.validate()
    safe_state = _clean_state(state)

    grant = str(access_type or "").strip().lower()
    if grant not in {"online", "offline"}:
        raise GoogleOAuthConfigError(
            "access_type must be 'online' or 'offline'.",
            code="GOOGLE_OAUTH_ACCESS_TYPE",
        )
    prompt_value = str(prompt or "").strip()
    if not prompt_value or any(
        ord(char) < 32 or ord(char) == 127 for char in prompt_value
    ):
        raise GoogleOAuthConfigError(
            "prompt must be a non-empty Google prompt value.",
            code="GOOGLE_OAUTH_PROMPT",
        )
    granted = str(include_granted_scopes or "").strip().lower()
    if granted not in {"true", "false"}:
        raise GoogleOAuthConfigError(
            "include_granted_scopes must be 'true' or 'false'.",
            code="GOOGLE_OAUTH_GRANTED_SCOPES",
        )

    verifier, challenge = generate_pkce_pair()
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": config.redirect_uri,
        "scope": " ".join(config.scopes),
        "state": safe_state,
        "access_type": grant,
        "prompt": prompt_value,
        "include_granted_scopes": granted,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    separator = "&" if "?" in config.auth_uri else "?"
    return ConsentRequest(
        url=config.auth_uri + separator + urllib.parse.urlencode(params),
        state=safe_state,
        code_verifier=verifier,
        code_challenge=challenge,
        redirect_uri=config.redirect_uri,
    )


# ---------------------------------------------------------------------------
# Transport and token responses
# ---------------------------------------------------------------------------


def _urllib_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
) -> tuple[int, dict[str, str], bytes]:
    """Default transport (stdlib; no new dependency)."""
    request = urllib.request.Request(
        url, data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                int(getattr(response, "status", 200)),
                dict(response.headers.items()),
                response.read(MAX_RESPONSE_BYTES + 1),
            )
    except urllib.error.HTTPError as exc:
        return (
            int(exc.code),
            dict(exc.headers.items()) if exc.headers else {},
            exc.read(MAX_RESPONSE_BYTES + 1) or b"",
        )


@dataclass(frozen=True)
class TokenBundle:
    """One token response.

    Both tokens are excluded from ``repr``.  The caller must persist them via
    a ``token_ref`` indirection, never as raw values in a row or log.
    """

    access_token: str = field(repr=False)
    refresh_token: Optional[str] = field(repr=False)
    expires_in: Optional[int]
    scope: str
    token_type: str


def _sanitize_error_code(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("status") or value.get("code") or ""
    text = re.sub(r"[^a-z0-9_]", "", str(value or "").lower())
    return text[:64]


def _error_code_from_body(raw: bytes) -> str:
    """Best-effort Google error code; never returns or logs the body."""
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        return ""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return _sanitize_error_code(payload.get("error"))


def _response_bytes(raw: Any) -> bytes:
    if raw is None:
        return b""
    if isinstance(raw, bytes):
        return raw
    if isinstance(raw, bytearray):
        return bytes(raw)
    if isinstance(raw, str):
        return raw.encode("utf-8", "replace")
    raise GoogleOAuthMalformedError(
        "The Google OAuth transport returned an unreadable response body.",
        code="GOOGLE_OAUTH_TRANSPORT",
    )


def _post_form(
    config: GoogleOAuthConfig,
    form: Mapping[str, str],
    *,
    transport: Optional[Transport],
    error_cls: type[GoogleOAuthError],
    operation: str,
) -> dict[str, Any]:
    """POST a form to ``token_uri`` through the injected transport.

    The client secret travels only in ``body``.  Non-200 responses use
    ``error_cls``; unreadable bodies use :class:`GoogleOAuthMalformedError`.
    """
    sender = transport or _urllib_transport
    if not callable(sender):
        raise GoogleOAuthConfigError(
            "The Google OAuth transport must be callable.",
            code="GOOGLE_OAUTH_TRANSPORT",
        )

    body = urllib.parse.urlencode(dict(form)).encode("ascii")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }

    try:
        result = sender(
            "POST", config.token_uri, headers, body, config.timeout_s
        )
    except Exception:
        # A transport exception may embed the request; never chain it.
        raise error_cls(
            f"Google's token endpoint could not be reached during the "
            f"{operation}. Check network access, then retry; no token was "
            f"stored.",
            code="GOOGLE_OAUTH_TRANSPORT",
        ) from None

    try:
        status, _response_headers, raw = result
    except (TypeError, ValueError):
        raise GoogleOAuthMalformedError(
            "The Google OAuth transport returned an unreadable response.",
            code="GOOGLE_OAUTH_TRANSPORT",
        ) from None
    try:
        status = int(status)
    except (TypeError, ValueError):
        raise GoogleOAuthMalformedError(
            "The Google OAuth transport returned an unreadable HTTP status.",
            code="GOOGLE_OAUTH_TRANSPORT",
        ) from None

    payload_bytes = _response_bytes(raw)

    if status != 200:
        safe_error = _error_code_from_body(payload_bytes)
        detail = f", {safe_error}" if safe_error else ""
        raise error_cls(
            f"Google rejected the {operation} (HTTP {status}{detail}). "
            f"Check the Google configuration or re-run the consent flow, "
            f"then retry; no token was stored.",
            code="GOOGLE_OAUTH_TOKEN_REJECTED",
        )

    if len(payload_bytes) > MAX_RESPONSE_BYTES:
        raise GoogleOAuthMalformedError(
            "Google's token response was too large to read; no token was "
            "stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise GoogleOAuthMalformedError(
            "Google's token response was not valid JSON; no token was stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        ) from None
    if not isinstance(payload, dict):
        raise GoogleOAuthMalformedError(
            "Google's token response was not a JSON object; no token was "
            "stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )

    if payload.get("error"):
        safe_error = _sanitize_error_code(payload.get("error"))
        detail = f" ({safe_error})" if safe_error else ""
        raise error_cls(
            f"Google rejected the {operation}{detail}. Check the Google "
            f"configuration or re-run the consent flow, then retry; no token "
            f"was stored.",
            code="GOOGLE_OAUTH_TOKEN_REJECTED",
        )
    return payload


def _coerce_expires_in(value: Any) -> int:
    if isinstance(value, bool):
        raise GoogleOAuthMalformedError(
            "Google's token response had an unreadable expiry.",
            code="GOOGLE_OAUTH_MALFORMED",
        )
    if isinstance(value, int):
        seconds = value
    elif isinstance(value, float) and value.is_integer():
        seconds = int(value)
    elif isinstance(value, str) and value.strip().isdigit():
        seconds = int(value.strip())
    else:
        raise GoogleOAuthMalformedError(
            "Google's token response had an unreadable expiry.",
            code="GOOGLE_OAUTH_MALFORMED",
        )
    if seconds < 0:
        raise GoogleOAuthMalformedError(
            "Google's token response had a negative expiry.",
            code="GOOGLE_OAUTH_MALFORMED",
        )
    return seconds


def _bundle_from_payload(payload: Mapping[str, Any]) -> TokenBundle:
    access_raw = payload.get("access_token")
    if not isinstance(access_raw, str) or not access_raw.strip():
        raise GoogleOAuthMalformedError(
            "Google's token response did not include an access token; no "
            "token was stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )

    refresh_raw = payload.get("refresh_token")
    if refresh_raw is None:
        refresh_token: Optional[str] = None
    elif isinstance(refresh_raw, str) and not refresh_raw.strip():
        refresh_token = None
    elif isinstance(refresh_raw, str):
        refresh_token = refresh_raw.strip()
    else:
        raise GoogleOAuthMalformedError(
            "Google's token response had an unreadable refresh token; no "
            "token was stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )

    expires_raw = payload.get("expires_in")
    expires_in = (
        None if expires_raw is None else _coerce_expires_in(expires_raw)
    )

    scope_raw = payload.get("scope")
    if scope_raw is None:
        scope = ""
    elif isinstance(scope_raw, str):
        scope = scope_raw
    else:
        raise GoogleOAuthMalformedError(
            "Google's token response had an unreadable scope; no token was "
            "stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )

    token_type_raw = payload.get("token_type")
    if token_type_raw is None or (
        isinstance(token_type_raw, str) and not token_type_raw.strip()
    ):
        token_type = "Bearer"
    elif isinstance(token_type_raw, str):
        token_type = token_type_raw.strip()
    else:
        raise GoogleOAuthMalformedError(
            "Google's token response had an unreadable token type; no token "
            "was stored.",
            code="GOOGLE_OAUTH_MALFORMED",
        )

    return TokenBundle(
        access_token=access_raw.strip(),
        refresh_token=refresh_token,
        expires_in=expires_in,
        scope=scope,
        token_type=token_type,
    )


# ---------------------------------------------------------------------------
# Exchange and refresh
# ---------------------------------------------------------------------------


def exchange_code(
    config: GoogleOAuthConfig,
    code: str,
    code_verifier: str,
    *,
    transport: Optional[Transport] = None,
) -> TokenBundle:
    """Exchange an authorization code for a token bundle.

    Raises :class:`GoogleOAuthExchangeError` when Google rejects the code or
    does not return a refresh token (a repeat consent needs
    ``access_type=offline`` and ``prompt=consent``).  A response missing an
    access token raises :class:`GoogleOAuthMalformedError`.
    """
    config.validate()
    clean_code = str(code or "")
    if not clean_code:
        raise GoogleOAuthExchangeError(
            "Google did not return an authorization code; no token was "
            "stored. Start the consent flow again.",
            code="GOOGLE_OAUTH_EXCHANGE",
        )
    verifier = str(code_verifier or "")
    if not _PKCE_VERIFIER_RE.match(verifier):
        raise GoogleOAuthExchangeError(
            "The PKCE code verifier is malformed; no token was stored. Start "
            "the consent flow again.",
            code="GOOGLE_OAUTH_PKCE",
        )

    payload = _post_form(
        config,
        {
            "grant_type": "authorization_code",
            "code": clean_code,
            "redirect_uri": config.redirect_uri,
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "code_verifier": verifier,
        },
        transport=transport,
        error_cls=GoogleOAuthExchangeError,
        operation="authorization-code exchange",
    )
    bundle = _bundle_from_payload(payload)
    if not bundle.refresh_token:
        raise GoogleOAuthExchangeError(
            "Google did not return a refresh token; no token was stored. "
            "Re-run the consent flow with access_type=offline and "
            "prompt=consent, then retry.",
            code="GOOGLE_OAUTH_NO_REFRESH_TOKEN",
        )
    return bundle


def refresh_access_token(
    config: GoogleOAuthConfig,
    refresh_token: str,
    *,
    transport: Optional[Transport] = None,
) -> TokenBundle:
    """Renew an access token with a stored refresh token.

    Google normally omits ``refresh_token`` here; the returned bundle then
    has ``refresh_token=None`` and the caller keeps the existing one.
    """
    config.validate()
    token = str(refresh_token or "").strip()
    if not token:
        raise GoogleOAuthRefreshError(
            "No refresh token is available for this school; no token was "
            "stored. Reconnect the school's Google Workspace account.",
            code="GOOGLE_OAUTH_REFRESH",
        )

    payload = _post_form(
        config,
        {
            "grant_type": "refresh_token",
            "refresh_token": token,
            "client_id": config.client_id,
            "client_secret": config.client_secret,
        },
        transport=transport,
        error_cls=GoogleOAuthRefreshError,
        operation="token refresh",
    )
    return _bundle_from_payload(payload)


__all__ = [
    "CLASSROOM_SCOPES",
    "DEFAULT_TIMEOUT_S",
    "GOOGLE_AUTH_URI",
    "GOOGLE_TOKEN_URI",
    "ConsentRequest",
    "GoogleOAuthConfig",
    "GoogleOAuthConfigError",
    "GoogleOAuthError",
    "GoogleOAuthExchangeError",
    "GoogleOAuthMalformedError",
    "GoogleOAuthRefreshError",
    "MAX_TIMEOUT_S",
    "MIN_TIMEOUT_S",
    "TokenBundle",
    "Transport",
    "build_consent_url",
    "exchange_code",
    "generate_code_verifier",
    "generate_pkce_pair",
    "pkce_challenge",
    "refresh_access_token",
]
