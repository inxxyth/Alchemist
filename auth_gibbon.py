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
    # RBAC Phase A1: a department head is a teacher plus a Phase B data-scope
    # marker.  The legacy flat tuple stays identical so no route breaks.
    "dept_head": ("dashboard", "chat", "curriculum", "graph", "timetable.self"),
    "front_office": ("dashboard", "chat", "front_office"),
    "pe_teacher": (
        "dashboard", "chat", "curriculum", "graph", "sports", "timetable.self",
    ),
    # RBAC Phase A1: school IT admin.  Chat opens the connector settings
    # surface; audit is the system audit log.  No student-content permission.
    "system_admin": ("chat", "audit"),
    # Unmapped: public policy + chat only.  Never silently promoted.
    "guest": ("chat",),
    "service": ALL_PERMISSIONS,
}
# RBAC Plan §2.3: an unknown host role is least privilege.  It is never
# silently promoted to the teacher default (which would open curriculum,
# grading and graph reads to an unmapped account).
DEFAULT_ROLE = "guest"

# ---------------------------------------------------------------------------
# RBAC Phase A1 — the domain:action scope model (docs/RBAC-PLAN.md §3).
#
# Scopes are the frontend/backend permission source of truth.  The legacy flat
# permissions above stay for route compatibility during the transition; every
# role resolves to both through :func:`permissions_for_role` and
# :func:`scopes_for_role`, so a caller never has to guess which one applies.
# ---------------------------------------------------------------------------

SCOPE_ACTIONS: tuple[str, ...] = ("read", "propose", "approve")
SCOPE_DOMAINS: tuple[str, ...] = (
    "attendance", "cover", "family", "clinic", "grading", "roster",
    "policy", "connector", "system", "audit", "rbac", "outbox",
)
#: One bump baseline for a session that predates role assignments.  The
#: role_assignments table is authoritative and `/me` overlays it.
DEFAULT_PERM_VERSION = 1
#: Phase B narrows these roles to their own department/classes.  The marker
#: travels in the session and `/me` so Phase B has a claim to consume.
DEPT_SCOPED_ROLES = frozenset({"dept_head"})


def _domain_scopes(*domains: str) -> tuple[str, ...]:
    return tuple(
        f"{domain}:{action}"
        for domain in domains
        for action in SCOPE_ACTIONS
    )


_ALL_DOMAIN_SCOPES = _domain_scopes(*SCOPE_DOMAINS)

ROLE_SCOPES: dict[str, tuple[str, ...]] = {
    # Principal / Head: every domain read/propose/approve + the two override
    # powers.  `audit:read` is already part of the all-domain tuple.
    "principal": _ALL_DOMAIN_SCOPES + ("policy:override", "rbac:admin"),
    "headmaster": _ALL_DOMAIN_SCOPES + ("policy:override", "rbac:admin"),
    "admin": _ALL_DOMAIN_SCOPES + ("policy:override", "rbac:admin"),
    # VP / Ops Lead: operational domains only.  No clinic, no grading
    # approval, no policy override.
    "vice_principal": _domain_scopes("attendance", "cover", "family")
    + ("audit:read",),
    # Front Office / Registrar: routine attendance + family notices and the
    # outbox queue.  Never clinic or grading.
    "front_office": (
        "roster:read",
        "attendance:read", "attendance:propose", "attendance:approve",
        "family:read", "family:propose", "family:approve",
        "outbox:read",
    ),
    # Nurse / Clinic Lead: the clinical subset plus audit read.  Phase B
    # narrows the audit/data scope to the clinic; the action scope is read.
    "nurse": (
        "clinic:read", "clinic:propose", "clinic:approve", "audit:read",
    ),
    # Teacher: grading (school-wide read until Phase B narrows it to own
    # classes), and propose-only attendance/cover.  No approve.
    "teacher": (
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    ),
    # Department Head: same scopes as teacher, plus the dept-scope marker.
    "dept_head": (
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    ),
    # School IT Admin: system/connector/RBAC/audit only.  Zero :approve.
    "system_admin": (
        "system:admin", "connector:configure", "rbac:admin", "audit:read",
    ),
    # Service key: the connector sync path.  Propose/sync only; never approve.
    "service": (
        "roster:read", "roster:propose",
        "attendance:propose", "grading:propose", "family:propose",
        "connector:propose",
    ),
    # Existing roles that the locked matrix does not otherwise name keep a
    # conservative, read-biased mapping rather than an empty scope set.
    "compliance": (
        "clinic:read", "audit:read", "policy:read", "family:read",
        "roster:read",
    ),
    "pe_teacher": (
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    ),
    "guest": (),
}

ASSERTION_TTL_S = 120
CLOCK_SKEW_S = 60
DEFAULT_SESSION_TTL_S = 1800
MAX_SESSION_TTL_S = 86400
#: Where the session's role provenance may come from.  ``oidc`` joins the host
#: launch path (docs/PROD-READINESS-PLAN.md §1) and ``password`` is the
#: per-person password sign-in (the password proves identity only; the role
#: still comes from role_assignments); an unrecognised source still
#: degrades to the least-privilege ``default``, never to a stronger role.
ROLE_SOURCES: frozenset[str] = frozenset(
    {"host", "session", "oidc", "password", "default"})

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


#: Host/display name -> canonical role.  Canonical role keys themselves are
#: included (``system_admin`` normalises to ``system admin`` first).
_ROLE_ALIASES: dict[str, str] = {
    "admin": "admin",
    "administrator": "admin",
    "superadmin": "admin",
    "principal": "principal",
    "head": "principal",
    "headteacher": "principal",
    "head teacher": "principal",
    "head of school": "principal",
    "headmaster": "headmaster",
    "head master": "headmaster",
    "vice principal": "vice_principal",
    "viceprincipal": "vice_principal",
    "deputy head": "vice_principal",
    "deputy headteacher": "vice_principal",
    "deputy head teacher": "vice_principal",
    "assistant principal": "vice_principal",
    "assistant head": "vice_principal",
    "front office": "front_office",
    "frontoffice": "front_office",
    "registrar": "front_office",
    "reception": "front_office",
    "pe teacher": "pe_teacher",
    "pe": "pe_teacher",
    "physical education": "pe_teacher",
    "sports teacher": "pe_teacher",
    "guest": "guest",
    "unmapped": "guest",
    "compliance": "compliance",
    "compliance officer": "compliance",
    "safeguarding": "compliance",
    "safeguarding lead": "compliance",
    "nurse": "nurse",
    "school nurse": "nurse",
    "lead nurse": "nurse",
    "health coordinator": "nurse",
    "teacher": "teacher",
    # RBAC Phase A1 roles.
    "dept head": "dept_head",
    "department head": "dept_head",
    "head of department": "dept_head",
    "head of dept": "dept_head",
    "hod": "dept_head",
    "system admin": "system_admin",
    "sysadmin": "system_admin",
    "system administrator": "system_admin",
    "it administrator": "system_admin",
    "it admin": "system_admin",
    "it manager": "system_admin",
    "it support": "system_admin",
    "service": "service",
}


def _role_key(role: Any) -> str:
    text = str(role or "").strip().lower().replace("-", " ").replace("_", " ")
    return " ".join(text.split())


def canonical_role(role: Any) -> Optional[str]:
    """Return the canonical role name, or ``None`` when the name is unknown.

    Unlike :func:`normalize_role` this never applies the least-privilege
    default.  The RBAC assignment endpoint uses it to reject a typo instead of
    silently writing ``guest``.
    """
    return _ROLE_ALIASES.get(_role_key(role))


def normalize_role(role: Any) -> str:
    """Resolve a role name, falling back to least privilege (``guest``).

    A host assertion is signed but its role string is still data.  An unmapped
    role must never inherit the old teacher default (curriculum/grading reads)
    and must never become admin.
    """
    return canonical_role(role) or DEFAULT_ROLE


def permissions_for_role(role: Any) -> tuple[str, ...]:
    return ROLE_PERMISSIONS.get(normalize_role(role), ROLE_PERMISSIONS[DEFAULT_ROLE])


def scopes_for_role(role: Any) -> tuple[str, ...]:
    """The single role -> ``domain:action`` map every surface derives from."""
    return ROLE_SCOPES.get(normalize_role(role), ROLE_SCOPES[DEFAULT_ROLE])


def has_scope(role: Any, scope: str) -> bool:
    """Convenience for modules that only hold a role string, never a Request."""
    return str(scope or "").strip() in scopes_for_role(role)


#: The frontend's rank ladder: approve beats propose beats read, and the
#: non-standard action names are at least as strong as approve but stay inside
#: their own domain.  ``system:admin`` never opens a student screen.
SCOPE_ACTION_RANK: dict[str, int] = {
    "read": 1,
    "propose": 2,
    "approve": 3,
    "admin": 3,
    "configure": 3,
    "manage": 3,
    "override": 3,
}

#: Domains that carry student/school content.
CONTENT_DOMAINS: frozenset[str] = frozenset({
    "attendance", "cover", "family", "clinic", "grading", "roster",
    "policy", "outbox",
})
#: The IT-admin identity is the one role that never reads school content.
#: A service key is a narrow machine identity: its scopes already exclude
#: clinic/policy/system/audit/outbox/rbac and every ``:approve``, so it may
#: read the sync domains its propose scopes cover (decision 5).
CONTENT_EXCLUDED_ROLES: frozenset[str] = frozenset({"system_admin"})
#: Proposal-workflow actions are never available to machine/IT identities,
#: even when a propose scope would otherwise satisfy the rank ladder.
PROPOSAL_BLOCKED_ROLES: frozenset[str] = frozenset({"service", "system_admin"})


def _split_scope(scope: str) -> tuple[str, str]:
    domain, separator, action = str(scope or "").partition(":")
    return (domain, action) if separator else (domain, "")


def scope_satisfies(held_scopes: Any, required_scope: str) -> bool:
    """Does one held scope satisfy ``required_scope``?

    Matching is by domain plus the action rank, so ``clinic:approve`` satisfies
    ``clinic:read`` while ``clinic:read`` never satisfies ``clinic:approve``.
    A scope from another domain never grants anything.
    """
    required = str(required_scope or "").strip()
    if not required:
        return True
    if not isinstance(held_scopes, (list, tuple, set, frozenset)):
        return False
    required_domain, required_action = _split_scope(required)
    if not required_action:
        return required in held_scopes
    needed_rank = SCOPE_ACTION_RANK.get(required_action)
    for held in held_scopes:
        held_domain, held_action = _split_scope(str(held or ""))
        if held_domain != required_domain:
            continue
        if held_action == required_action:
            return True
        held_rank = SCOPE_ACTION_RANK.get(held_action)
        if (needed_rank is not None and held_rank is not None
                and held_rank >= needed_rank):
            return True
    return False


def scope_satisfies_any(held_scopes: Any, required_scopes: Any) -> bool:
    """True when at least one required scope is satisfied."""
    return any(
        scope_satisfies(held_scopes, required)
        for required in (required_scopes or ())
    )


def has_any_approve(held_scopes: Any) -> bool:
    """True when the caller can approve at least one domain."""
    if not isinstance(held_scopes, (list, tuple, set, frozenset)):
        return False
    return any(
        _split_scope(str(scope or ""))[1] == "approve"
        for scope in held_scopes
    )


def has_content_read(held_scopes: Any) -> bool:
    """Any content-domain read, satisfied by propose/approve via the ladder."""
    return any(
        scope_satisfies(held_scopes, f"{domain}:read")
        for domain in CONTENT_DOMAINS
    )


def may_read_content(role: Any, held_scopes: Any) -> bool:
    """Content-read gate: excluded roles never pass, whatever their scopes."""
    if normalize_role(role) in CONTENT_EXCLUDED_ROLES:
        return False
    return has_content_read(held_scopes)


def role_can_approve(role: Any, domain: str) -> bool:
    """True when a role's current scopes include ``<domain>:approve``.

    Used by execution provenance checks (sinker, automatic outbox retry) where
    only the recorded approver role, not a live request scope set, is available.
    """
    return scope_satisfies(
        scopes_for_role(role), f"{str(domain or '').strip()}:approve")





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
    back to :func:`normalize_role` and never to admin.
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


#: Per-person password hashing (stdlib only, no new dependency): PBKDF2-HMAC-
#: SHA256 stored PHC-style as ``pbkdf2_sha256$<iter>$<b64 salt>$<b64 hash>``.
#: The iteration count travels with the stored string so it can be raised
#: later without a flag day; verification parses it (bounded, so a tampered
#: stored string cannot turn sign-in into a denial of service).
PASSWORD_HASH_SCHEME = "pbkdf2_sha256"
PASSWORD_HASH_ITERATIONS = 600_000
_PASSWORD_SALT_BYTES = 16
_PASSWORD_DIGEST_BYTES = 32
_PASSWORD_MAX_ITERATIONS = 2_000_000


def hash_password(password: str) -> str:
    """Hash one password for storage; the salt is fresh randomness per call."""
    salt = os.urandom(_PASSWORD_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), salt,
        PASSWORD_HASH_ITERATIONS, dklen=_PASSWORD_DIGEST_BYTES,
    )
    return "$".join((
        PASSWORD_HASH_SCHEME,
        str(PASSWORD_HASH_ITERATIONS),
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    ))


def verify_password(password: str, stored: Any) -> bool:
    """Constant-time check of ``password`` against a stored PHC-style hash.

    Any malformed stored value (wrong scheme, unparsable iteration count,
    bad base64, empty parts) is simply ``False`` — never an exception the
    caller could distinguish from a wrong password.
    """
    if not isinstance(stored, str) or not stored:
        return False
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != PASSWORD_HASH_SCHEME:
        return False
    try:
        iterations = int(parts[1])
        salt = base64.b64decode(parts[2], validate=True)
        expected = base64.b64decode(parts[3], validate=True)
    except Exception:
        return False
    if not (1 <= iterations <= _PASSWORD_MAX_ITERATIONS) or not salt or not expected:
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password or "").encode("utf-8"), salt,
        iterations, dklen=len(expected),
    )
    return hmac.compare_digest(digest, expected)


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
    if role_source not in ROLE_SOURCES:
        role_source = "default"
    role = normalize_role(claims.get("role"))
    if role_source == "default":
        # An unmapped host role is least privilege.  Never persist a stronger
        # role just because a caller paired it with the default source.
        role = "guest"
    try:
        perm_version = max(
            1, int(claims.get("perm_version") or DEFAULT_PERM_VERSION)
        )
    except (TypeError, ValueError):
        perm_version = DEFAULT_PERM_VERSION
    payload = {
        "typ": "session",
        "person_id": str(claims.get("person_id", "")),
        "role": role,
        # Provenance travels with the session so /me and the audit row can say
        # whether the role came from the host map, an OIDC sign-in, the session
        # itself, or the least-privilege default (PLAN §3.4).
        "role_source": role_source,
        "host_role": str(claims.get("host_role") or "")[:120],
        "school_id": str(claims.get("school_id") or "default"),
        # RBAC Phase A1 — the signed scope claim.  Derived from the resolved
        # role here and re-derived in verify_session, so a legacy session
        # without the claim still lands on the same permissions.
        "scopes": list(scopes_for_role(role)),
        "perm_version": perm_version,
        "dept_scope": role in DEPT_SCOPED_ROLES,
        # Password sign-in only: the account row is authoritative and /me
        # re-reads it, but the claim at issue time keeps the exchange
        # response and the signed session honest.  Legacy sessions simply
        # default to False on verify.
        "must_change_password": bool(claims.get("must_change_password", False)),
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
    if role_source not in ROLE_SOURCES:
        role_source = "default"
    claims["role_source"] = role_source
    claims["host_role"] = str(claims.get("host_role") or "")[:120]
    claims["role"] = normalize_role(claims["role"])
    if role_source == "default":
        claims["role"] = "guest"
    claims["permissions"] = list(permissions_for_role(claims["role"]))
    # RBAC Phase A1 — scopes are always re-derived from the resolved role.
    # A legacy session (issued before this claim existed) therefore gets the
    # same least-privilege translation, and a tampered-but-signed future claim
    # still cannot exceed its role.
    claims["scopes"] = list(scopes_for_role(claims["role"]))
    try:
        perm_version = int(claims.get("perm_version") or DEFAULT_PERM_VERSION)
    except (TypeError, ValueError):
        perm_version = DEFAULT_PERM_VERSION
    claims["perm_version"] = max(1, perm_version)
    claims["dept_scope"] = claims["role"] in DEPT_SCOPED_ROLES
    claims["must_change_password"] = bool(
        claims.get("must_change_password", False))
    return claims
