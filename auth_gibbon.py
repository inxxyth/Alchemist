"""Gibbon SSO — signed assertions, short-lived sessions, role permissions.

Wire contract shared with ``gibbon/modules/MSOE Dashboard/moduleFunctions.php``:

    token = base64url(payload_json) "." base64url(HMAC-SHA256(secret, payload_b64))

The payload is never re-encoded when verifying: the signature covers the exact
base64url bytes, so PHP only has to sign the same string.  Assertions carry
``person_id, role, school_id, ts, nonce`` and are single-use; sessions carry
``typ="session"`` and an absolute ``exp``.

Replay protection is process-local.  The API runs as a single uvicorn worker in
this stack; a multi-worker deployment should move ``_SEEN_NONCES`` to Redis.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from typing import Any, Optional

ASSERTION_FIELDS = ("person_id", "role", "school_id", "ts", "nonce")
ALL_PERMISSIONS = (
    "dashboard",
    "compliance",
    "curriculum",
    "substitutes",
    "executive",
    "approvals",
    "audit",
    "graph",
    "clinic",
    # ALAN-1 additions.  ``timetable.generate`` is deliberately separate from
    # ``timetable.self`` so a teacher can never inherit generation.
    "chat",
    "front_office",
    "timetable.generate",
    "timetable.self",
    "sports",
    # ALAN-1 Day 11: school-owned artifact template management.  Granted to
    # leadership/admin/service through ALL_PERMISSIONS, never to a teacher.
    "templates.manage",
    # ALAN-1 Day 12: circular campaign composer/stager.  Leadership only.
    "campaigns.manage",
)
ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "admin": ALL_PERMISSIONS,
    "principal": ALL_PERMISSIONS,
    # ALAN-1 roles (PLAN.md §3.3).  Existing role tuples only gain the
    # additive capabilities the plan grants them; nothing is removed.
    "headmaster": ALL_PERMISSIONS,
    "vice_principal": tuple(
        permission for permission in ALL_PERMISSIONS
        if permission != "front_office"
    ),
    "compliance": ("dashboard", "chat", "compliance", "clinic", "audit", "graph"),
    "nurse": ("dashboard", "chat", "clinic"),
    "teacher": ("dashboard", "chat", "curriculum", "graph", "timetable.self"),
    "front_office": ("dashboard", "chat", "front_office"),
    "pe_teacher": (
        "dashboard", "chat", "curriculum", "graph", "sports", "timetable.self",
    ),
    # Unmapped: public policy + chat only.  Never silently promoted.
    "guest": ("chat",),
    "service": ALL_PERMISSIONS,
}
DEFAULT_ROLE = "teacher"

ASSERTION_TTL_S = 120
CLOCK_SKEW_S = 60
DEFAULT_SESSION_TTL_S = 1800
MAX_SESSION_TTL_S = 86400

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_LOCK = threading.Lock()
_SEEN_NONCES: dict[str, int] = {}


class AuthError(ValueError):
    """A token is malformed, forged, expired, or replayed.

    ``code`` is a stable, typed refusal the API can return and audit without
    echoing the token or any claim.  It defaults to a generic value so existing
    callers that only raise ``AuthError("...")`` keep working.
    """

    code = "AUTH_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


def _secret(secret: Optional[str] = None) -> str:
    if secret is None:
        secret = os.environ.get("MSOE_GIBBON_SHARED_SECRET", "")
    secret = secret.strip()
    if not secret:
        raise AuthError("Gibbon SSO is not configured (MSOE_GIBBON_SHARED_SECRET)")
    return secret


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    if not text or not _B64URL_RE.match(text):
        raise AuthError("Malformed base64url segment",
                        code="MALFORMED_ASSERTION")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except Exception as exc:  # binascii.Error is not stable across Python versions
        raise AuthError("Malformed base64url segment",
                        code="MALFORMED_ASSERTION") from exc


def sign_payload(payload: dict[str, Any], secret: Optional[str] = None) -> str:
    """Encode + sign a JSON payload.  Used by tests and service-side sessions."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = b64url_encode(body)
    signature = hmac.new(
        _secret(secret).encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{payload_b64}.{b64url_encode(signature)}"


def _decode_verified(token: str, secret: Optional[str] = None) -> dict[str, Any]:
    if not isinstance(token, str) or token.count(".") != 1:
        raise AuthError("Malformed token", code="MALFORMED_ASSERTION")
    payload_b64, signature_b64 = token.split(".", 1)
    signature = b64url_decode(signature_b64)
    expected = hmac.new(
        _secret(secret).encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise AuthError("Invalid token signature", code="BAD_SIGNATURE")
    try:
        claims = json.loads(b64url_decode(payload_b64).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthError("Malformed token payload",
                        code="MALFORMED_ASSERTION") from exc
    if not isinstance(claims, dict):
        raise AuthError("Malformed token payload",
                        code="MALFORMED_ASSERTION")
    return claims


def normalize_role(role: Any) -> str:
    text = str(role or "").strip().lower().replace("-", " ").replace("_", " ")
    if text == "service":
        # `/api/v1/auth/session` already validated an X-API-Key; a service
        # session keeps the full permission set ROLE_PERMISSIONS grants it.
        return "service"
    if text in {"admin", "administrator", "system administrator", "superadmin"}:
        return "admin"
    if text in {"headmaster", "head master"}:
        return "headmaster"
    if text in {
        "vice principal", "viceprincipal", "deputy head", "deputy headteacher",
        "deputy head teacher",
    }:
        return "vice_principal"
    if text in {"principal", "head", "headteacher", "head teacher", "head of school"}:
        return "principal"
    if text in {"front office", "frontoffice", "registrar", "reception"}:
        return "front_office"
    if text in {"pe teacher", "pe", "physical education", "sports teacher"}:
        return "pe_teacher"
    if text in {"guest", "unmapped"}:
        return "guest"
    if text in {"compliance", "compliance officer", "safeguarding", "safeguarding lead"}:
        return "compliance"
    if text in {"nurse", "school nurse", "lead nurse", "health coordinator"}:
        return "nurse"
    return DEFAULT_ROLE


def permissions_for_role(role: Any) -> tuple[str, ...]:
    return ROLE_PERMISSIONS.get(normalize_role(role), ROLE_PERMISSIONS[DEFAULT_ROLE])


#: Roles a host assertion may name directly.  ``service`` is deliberately
#: excluded: only the API-key exchange issues it, never a host token.
_HOST_ROLE_NAMES: frozenset[str] = frozenset(ROLE_PERMISSIONS) - {"service"}


def resolve_host_role(
    host_role: Any, role_map: Optional[dict[str, str]] = None,
) -> tuple[str, str]:
    """Resolve a host role string to ``(alan_role, role_source)``.

    The manifest map is authoritative.  A role that is already an Alan role
    name (``teacher``, ``principal``, ``nurse``, ...) is accepted as-is because
    it arrived in a signed host token.  Anything else is **unmapped** and gets
    least privilege: ``guest`` with ``role_source="default"``.  It never falls
    back to :func:`normalize_role`'s teacher default and never to admin.
    """
    text = str(host_role or "").strip()
    if not text:
        return "guest", "default"
    for key in (text, text.lower()):
        mapped = (role_map or {}).get(key)
        if mapped:
            role = normalize_role(mapped)
            return (role, "host") if role in ROLE_PERMISSIONS else ("guest", "default")
    canonical = text.lower().replace("-", "_").replace(" ", "_")
    if canonical in _HOST_ROLE_NAMES:
        return canonical, "host"
    return "guest", "default"


def _purge_nonces(now: int) -> None:
    expired = [nonce for nonce, expires in _SEEN_NONCES.items() if expires <= now]
    for nonce in expired:
        _SEEN_NONCES.pop(nonce, None)


def _consume_nonce(nonce: str, expires: int, now: int, *,
                   replay_code: str = "REPLAYED_ASSERTION") -> None:
    with _LOCK:
        _purge_nonces(now)
        if nonce in _SEEN_NONCES:
            raise AuthError("Assertion replay detected", code=replay_code)
        _SEEN_NONCES[nonce] = expires


def reset_replay_cache() -> None:
    """Test hook — production never calls this."""
    with _LOCK:
        _SEEN_NONCES.clear()


def verify_assertion(
    token: str,
    secret: Optional[str] = None,
    *,
    now: Optional[float] = None,
    ttl_s: int = ASSERTION_TTL_S,
    skew_s: int = CLOCK_SKEW_S,
    role_map: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Verify a single-use Gibbon assertion and consume its nonce."""
    current = int(time.time() if now is None else now)
    if not isinstance(token, str) or not token.strip():
        raise AuthError("Launch assertion is required",
                        code="UNSIGNED_ASSERTION")
    claims = _decode_verified(token, secret)
    missing = [field for field in ASSERTION_FIELDS if not claims.get(field)]
    if missing:
        raise AuthError("Assertion missing fields: " + ", ".join(missing),
                        code="MISSING_FIELDS")
    if claims.get("typ") not in (None, "assertion"):
        raise AuthError("Wrong token type", code="WRONG_TOKEN_TYPE")
    try:
        issued = int(claims["ts"])
    except (TypeError, ValueError) as exc:
        raise AuthError("Assertion timestamp is invalid",
                        code="INVALID_TIMESTAMP") from exc
    if issued > current + skew_s:
        raise AuthError("Assertion timestamp is in the future",
                        code="FUTURE_ASSERTION")
    if current - issued > ttl_s:
        raise AuthError("Assertion has expired", code="EXPIRED_ASSERTION")
    if not isinstance(claims["nonce"], str) or len(claims["nonce"]) < 8:
        raise AuthError("Assertion nonce is invalid", code="INVALID_NONCE")
    raw_role = str(claims.get("role") or "").strip()
    if role_map is None:
        # Legacy callers that verify a token without the manifest map keep the
        # historical normalisation; the host adapters always pass the map.
        claims["role"] = normalize_role(raw_role)
        claims["role_source"] = "host"
    else:
        claims["role"], claims["role_source"] = resolve_host_role(
            raw_role, role_map)
    claims["host_role"] = raw_role
    _consume_nonce(claims["nonce"], issued + ttl_s + skew_s, current,
                   replay_code="REPLAYED_ASSERTION")
    return claims


def _session_ttl() -> int:
    try:
        value = int(os.environ.get("MSOE_SESSION_TTL_S", str(DEFAULT_SESSION_TTL_S)))
    except ValueError:
        value = DEFAULT_SESSION_TTL_S
    return max(60, min(value, MAX_SESSION_TTL_S))


def issue_session(
    claims: dict[str, Any],
    secret: Optional[str] = None,
    *,
    now: Optional[float] = None,
    ttl_s: Optional[int] = None,
) -> str:
    current = int(time.time() if now is None else now)
    ttl = _session_ttl() if ttl_s is None else ttl_s
    role_source = str(claims.get("role_source") or "session").strip()
    if role_source not in {"host", "session", "default"}:
        role_source = "default"
    role = normalize_role(claims.get("role"))
    if role_source == "default":
        # An unmapped host role is least privilege.  Never persist a stronger
        # role just because a caller paired it with the default source.
        role = "guest"
    payload = {
        "typ": "session",
        "person_id": str(claims.get("person_id", "")),
        "role": role,
        # Provenance travels with the session so /me and the audit row can say
        # whether the role came from the host map, the session itself, or the
        # least-privilege default (PLAN §3.4).
        "role_source": role_source,
        "host_role": str(claims.get("host_role") or "")[:120],
        "school_id": str(claims.get("school_id") or "default"),
        "iat": current,
        "exp": current + ttl,
        "nonce": os.urandom(16).hex(),
    }
    for optional in ("name", "email"):
        if claims.get(optional):
            payload[optional] = str(claims[optional])
    return sign_payload(payload, secret)


def verify_session(
    token: str,
    secret: Optional[str] = None,
    *,
    now: Optional[float] = None,
) -> dict[str, Any]:
    current = int(time.time() if now is None else now)
    claims = _decode_verified(token, secret)
    if claims.get("typ") != "session":
        raise AuthError("Not a session token")
    for field in ("person_id", "role", "school_id", "exp"):
        if not claims.get(field):
            raise AuthError(f"Session missing field: {field}")
    try:
        expires = int(claims["exp"])
    except (TypeError, ValueError) as exc:
        raise AuthError("Session expiry is invalid") from exc
    if expires <= current:
        raise AuthError("Session has expired", code="EXPIRED_SESSION")
    role_source = str(claims.get("role_source") or "session")
    if role_source not in {"host", "session", "default"}:
        role_source = "default"
    claims["role_source"] = role_source
    claims["host_role"] = str(claims.get("host_role") or "")[:120]
    claims["role"] = normalize_role(claims["role"])
    if role_source == "default":
        claims["role"] = "guest"
    claims["permissions"] = list(permissions_for_role(claims["role"]))
    return claims
