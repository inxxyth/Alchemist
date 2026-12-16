"""Phase 1 P1.1 identity, sessions, launch assertions and SCIM provisioning.

Tenant context is always derived from a verified identity assertion or a
server-issued session token.  Client/model-supplied tenant or role fields are
never trusted.  This module uses only the Python standard library; real OIDC /
SAML provider adapters implement ``AssertionVerifier`` in a later P1.1 slice
without changing the session and tenant contract.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence

from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
    assert_service_not_broader,
    ensure_tenant,
)
from gate.audit import AuditLog


class IdentityError(ValueError):
    """The identity, session or tenant scope contract was violated."""


class IdentityAssertionError(IdentityError):
    """A sign-in assertion could not be verified."""


class SessionError(IdentityError):
    """A session token is missing, revoked or expired."""


class ScimError(ValueError):
    """A SCIM provisioning request is invalid."""


@dataclass(frozen=True)
class RoleBundle:
    role_id: str
    label: str
    kind: str
    mfa_required: bool = True


# Canonical role ids align with the blueprint access matrix and the approval
# authority roles used by the Gate.  The full domain matrix is P1.2.
ROLE_BUNDLES: dict[str, RoleBundle] = {
    bundle.role_id: bundle
    for bundle in (
        RoleBundle("principal", "Principal / Head", "leadership"),
        RoleBundle("deputy", "Deputy / Academic", "leadership"),
        RoleBundle("head_of_year", "Head of Year", "leadership"),
        RoleBundle("head_of_academic", "Head of Academic", "leadership"),
        RoleBundle("head_of_clinic", "Head of Clinic", "leadership"),
        RoleBundle("designated_safeguarding_lead", "Designated Safeguarding Lead", "leadership"),
        RoleBundle("teacher", "Teacher", "staff"),
        RoleBundle("attendance_officer", "Attendance Officer", "staff"),
        RoleBundle("registrar", "Registrar", "staff"),
        RoleBundle("admissions", "Admissions", "staff"),
        RoleBundle("counselor", "Counselor", "specialist"),
        RoleBundle("nurse", "Nurse", "specialist"),
        RoleBundle("senco", "SENCO / Inclusion Lead", "specialist"),
        RoleBundle("finance", "Finance", "specialist"),
        RoleBundle("bursar", "Bursar", "specialist"),
        RoleBundle("hr", "HR / Operations", "staff"),
        RoleBundle("it_admin", "IT Admin", "admin"),
        RoleBundle("dpo", "Data Protection Officer", "specialist"),
        RoleBundle("group_director", "Group Director", "group"),
        RoleBundle("auditor", "Auditor / Inspector", "audit"),
    )
}


def validate_role_ids(role_ids: Sequence[str]) -> tuple[str, ...]:
    if isinstance(role_ids, (str, bytes)) or not isinstance(role_ids, Sequence):
        raise IdentityError("role_ids must be a sequence of known role ids")
    normalised: list[str] = []
    for role in role_ids:
        if not isinstance(role, str) or not role.strip():
            raise IdentityError("role ids must be non-empty strings")
        if role not in ROLE_BUNDLES:
            raise IdentityError(f"unknown role id: {role!r}")
        if role in normalised:
            raise IdentityError(f"duplicate role id: {role!r}")
        normalised.append(role)
    if not normalised:
        raise IdentityError("at least one role id is required")
    return tuple(normalised)


def validate_tenant_scopes(
    *,
    group_id: str,
    school_id: str,
    scopes: Sequence[str],
) -> tuple[str, ...]:
    if not group_id or not school_id:
        raise IdentityError("group_id and school_id are required")
    if isinstance(scopes, (str, bytes)) or not isinstance(scopes, Sequence):
        raise IdentityError("scopes must be a sequence")
    normalised: list[str] = []
    for scope in scopes:
        if not isinstance(scope, str) or not scope.strip():
            raise IdentityError("scopes must be non-empty strings")
        if scope in normalised:
            raise IdentityError(f"duplicate scope: {scope!r}")
        if "*" in scope:
            raise IdentityError("wildcard scopes are not allowed")
        kind, sep, value = scope.partition(":")
        if not sep or kind not in ("school", "group", "section") or not value.strip():
            raise IdentityError(f"unknown or malformed scope: {scope!r}")
        if kind == "school" and value != school_id:
            raise IdentityError("school scope does not match the authenticated school")
        if kind == "group" and value != group_id:
            raise IdentityError("group scope does not match the authenticated group")
        normalised.append(scope)
    if not normalised:
        raise IdentityError("at least one scope is required")
    return tuple(normalised)


@dataclass(frozen=True)
class IdentityClaims:
    provider: str
    subject_id: str
    actor_id: str
    group_id: str
    school_id: str
    role_ids: tuple[str, ...]
    scopes: tuple[str, ...]
    mfa_verified: bool
    actor_type: str = "staff"
    locale: str = "en"
    timezone: str = "Asia/Dubai"
    purpose: str = ""

    def __post_init__(self) -> None:
        for name in ("provider", "subject_id", "actor_id", "group_id", "school_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise IdentityError(f"{name} must be a non-empty string")
        if self.actor_type not in ("staff", "auditor"):
            raise IdentityError("self-service sessions are only for staff or auditors")
        if not isinstance(self.mfa_verified, bool):
            raise IdentityError("mfa_verified must be a boolean")
        if not self.locale.strip() or not self.timezone.strip():
            raise IdentityError("locale and timezone must be non-empty")
        object.__setattr__(self, "role_ids", validate_role_ids(self.role_ids))
        object.__setattr__(
            self,
            "scopes",
            validate_tenant_scopes(
                group_id=self.group_id,
                school_id=self.school_id,
                scopes=self.scopes,
            ),
        )


class AssertionVerifier(Protocol):
    """Provider adapter contract (HMAC embed, OIDC or SAML)."""

    def verify(self, raw_assertion: str) -> IdentityClaims: ...


@dataclass(frozen=True)
class Session:
    session_id: str
    actor: ActorContext
    provider: str
    subject_id: str
    token_hash: str
    issued_at: datetime
    expires_at: datetime
    mfa_verified: bool
    revoked_at: Optional[datetime] = None

    def active_for(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at


@dataclass(frozen=True)
class IssuedSession:
    session: Session
    token: str


class SessionService:
    """Issue, validate and revoke short-lived tenant-bound staff sessions."""

    def __init__(
        self,
        *,
        verifier: AssertionVerifier,
        clock: Callable[[], datetime],
        session_ttl: timedelta = timedelta(hours=8),
        audit: Optional[AuditLog] = None,
    ) -> None:
        if session_ttl <= timedelta(0):
            raise IdentityError("session_ttl must be positive")
        self._verifier = verifier
        self._clock = clock
        self._ttl = session_ttl
        self._audit = audit
        self._sessions: dict[str, Session] = {}
        self._sessions_by_id: dict[str, Session] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise IdentityError("now must be timezone-aware")
        return ts

    def establish_session(
        self,
        raw_assertion: str,
        *,
        now: Optional[datetime] = None,
    ) -> IssuedSession:
        ts = self._now(now)
        try:
            claims = self._verifier.verify(raw_assertion)
        except IdentityError:
            raise
        except Exception as exc:  # verifier adapter failure fails closed
            raise IdentityAssertionError(
                "The sign-in assertion could not be verified."
            ) from exc
        if not isinstance(claims, IdentityClaims):
            raise IdentityAssertionError("The sign-in assertion had no identity claims.")
        if not claims.mfa_verified:
            raise SessionError(
                "Multi-factor verification is required before this session can start."
            )
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        session_id = f"ses_{secrets.token_hex(8)}"
        expires_at = ts + self._ttl
        actor = ActorContext(
            actor_id=claims.actor_id,
            actor_type=claims.actor_type,
            role_ids=claims.role_ids,
            group_id=claims.group_id,
            school_id=claims.school_id,
            scopes=claims.scopes,
            session_id=session_id,
            locale=claims.locale,
            timezone=claims.timezone,
            purpose=claims.purpose,
        )
        session = Session(
            session_id=session_id,
            actor=actor,
            provider=claims.provider,
            subject_id=claims.subject_id,
            token_hash=token_hash,
            issued_at=ts,
            expires_at=expires_at,
            mfa_verified=True,
        )
        self._sessions[token_hash] = session
        self._sessions_by_id[session_id] = session
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="auth.session.created",
                subject_id=session_id,
                payload={
                    "provider": claims.provider,
                    "mfa_verified": True,
                    "role_count": len(claims.role_ids),
                },
                occurred_at=ts,
            )
        return IssuedSession(session=session, token=token)

    def authenticate(self, token: str, *, now: Optional[datetime] = None) -> ActorContext:
        ts = self._now(now)
        if not isinstance(token, str) or not token.strip():
            raise SessionError("Sign in is required to continue.")
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        session = self._sessions.get(token_hash)
        if session is None:
            raise SessionError("This session is not recognised. Sign in again.")
        if session.revoked_at is not None:
            raise SessionError("This session has been ended. Sign in again.")
        if ts >= session.expires_at:
            raise SessionError("This session has expired. Sign in again.")
        return session.actor

    def revoke(self, token: str, *, now: Optional[datetime] = None) -> bool:
        ts = self._now(now)
        token_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
        session = self._sessions.get(token_hash)
        if session is None or session.revoked_at is not None:
            return False
        updated = replace(session, revoked_at=ts)
        self._sessions[token_hash] = updated
        self._sessions_by_id[session.session_id] = updated
        if self._audit is not None:
            self._audit.append(
                group_id=session.actor.group_id,
                school_id=session.actor.school_id,
                actor_id=session.actor.actor_id,
                event_type="auth.session.revoked",
                subject_id=session.session_id,
                payload={"reason": "explicit"},
                occurred_at=ts,
            )
        return True

    def revoke_actor(
        self,
        actor_id: str,
        *,
        group_id: Optional[str] = None,
        school_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> int:
        ts = self._now(now)
        revoked = 0
        for token_hash, session in list(self._sessions.items()):
            if session.actor.actor_id != actor_id:
                continue
            if group_id is not None and session.actor.group_id != group_id:
                continue
            if school_id is not None and session.actor.school_id != school_id:
                continue
            if session.revoked_at is not None or ts >= session.expires_at:
                continue
            updated = replace(session, revoked_at=ts)
            self._sessions[token_hash] = updated
            self._sessions_by_id[session.session_id] = updated
            revoked += 1
            if self._audit is not None:
                self._audit.append(
                    group_id=session.actor.group_id,
                    school_id=session.actor.school_id,
                    actor_id=session.actor.actor_id,
                    event_type="auth.session.revoked",
                    subject_id=session.session_id,
                    payload={"reason": "actor_wide"},
                    occurred_at=ts,
                )
        return revoked

    def active_sessions(
        self,
        actor_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> tuple[Session, ...]:
        ts = self._now(now)
        return tuple(
            session
            for session in sorted(self._sessions_by_id.values(), key=lambda s: s.session_id)
            if session.actor.actor_id == actor_id and session.active_for(ts)
        )


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


class HmacLaunchAssertionVerifier:
    """Verify signed host/iframe launch assertions (embed launch path).

    This is the signed host-embed assertion used when a school SIS launches the
    workspace inside an iframe.  OIDC/SAML SSO adapters implement the same
    ``AssertionVerifier`` interface and produce the same ``IdentityClaims``.
    """

    def __init__(
        self,
        *,
        secret: str,
        clock: Callable[[], datetime],
        max_ttl: timedelta = timedelta(minutes=5),
        skew: timedelta = timedelta(seconds=30),
    ) -> None:
        if not isinstance(secret, str) or len(secret.encode("utf-8")) < 32:
            raise ValueError("launch assertion secret must be at least 32 bytes")
        if max_ttl <= timedelta(0):
            raise ValueError("max_ttl must be positive")
        self._secret = secret.encode("utf-8")
        self._clock = clock
        self._max_ttl = max_ttl
        self._skew = skew
        self._used_nonces: dict[str, datetime] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise IdentityError("now must be timezone-aware")
        return ts

    def sign(
        self,
        payload: Mapping[str, Any],
        *,
        now: Optional[datetime] = None,
    ) -> str:
        data = dict(payload)
        ts = self._now(now)
        data.setdefault("iat", int(ts.timestamp()))
        data.setdefault("exp", int((ts + self._max_ttl).timestamp()))
        data.setdefault("nonce", secrets.token_urlsafe(16))
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        encoded = _b64url_encode(raw)
        signature = hmac.new(
            self._secret, encoded.encode("ascii"), hashlib.sha256
        ).digest()
        return f"{encoded}.{_b64url_encode(signature)}"

    def verify(
        self,
        raw_assertion: str,
        *,
        now: Optional[datetime] = None,
    ) -> IdentityClaims:
        ts = self._now(now)
        if not isinstance(raw_assertion, str) or raw_assertion.count(".") != 1:
            raise IdentityAssertionError("The sign-in assertion is malformed.")
        encoded, supplied_sig = raw_assertion.split(".", 1)
        try:
            expected_sig = _b64url_encode(
                hmac.new(
                    self._secret, encoded.encode("ascii"), hashlib.sha256
                ).digest()
            )
            supplied_sig_bytes = _b64url_decode(supplied_sig)
        except Exception as exc:
            raise IdentityAssertionError("The sign-in assertion is malformed.") from exc
        if not hmac.compare_digest(
            supplied_sig.encode("ascii"), expected_sig.encode("ascii")
        ) or not supplied_sig_bytes:
            raise IdentityAssertionError("The sign-in assertion could not be verified.")
        try:
            payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
        except Exception as exc:
            raise IdentityAssertionError("The sign-in assertion is malformed.") from exc
        if not isinstance(payload, Mapping):
            raise IdentityAssertionError("The sign-in assertion is malformed.")
        iat = payload.get("iat")
        exp = payload.get("exp")
        if not isinstance(iat, int) or not isinstance(exp, int) or isinstance(iat, bool) or isinstance(exp, bool):
            raise IdentityAssertionError("The sign-in assertion has invalid times.")
        issued_at = datetime.fromtimestamp(iat, tz=timezone.utc)
        expires_at = datetime.fromtimestamp(exp, tz=timezone.utc)
        if ts >= expires_at:
            raise IdentityAssertionError("The sign-in assertion has expired.")
        if exp <= iat or (expires_at - issued_at) > self._max_ttl + self._skew:
            raise IdentityAssertionError("The sign-in assertion validity window is too long.")
        if ts < issued_at - self._skew:
            raise IdentityAssertionError("The sign-in assertion is not valid yet.")
        nonce = payload.get("nonce")
        if not isinstance(nonce, str) or not nonce.strip():
            raise IdentityAssertionError("The sign-in assertion is missing a nonce.")
        self._used_nonces = {
            key: expiry for key, expiry in self._used_nonces.items() if expiry > ts
        }
        if nonce in self._used_nonces:
            raise IdentityAssertionError("This sign-in assertion has already been used.")
        self._used_nonces[nonce] = expires_at

        provider = payload.get("provider", "host-embed")
        subject_id = payload.get("subject_id", payload.get("sub"))
        actor_id = payload.get("actor_id", subject_id)
        role_ids = payload.get("role_ids", payload.get("roles"))
        scopes = payload.get("scopes")
        mfa = payload.get("mfa_verified", payload.get("mfa", False))
        if not isinstance(provider, str) or not provider.strip():
            raise IdentityAssertionError("The sign-in assertion has no provider.")
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise IdentityAssertionError("The sign-in assertion has no subject.")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise IdentityAssertionError("The sign-in assertion has no actor.")
        if not isinstance(role_ids, (list, tuple)) or isinstance(role_ids, (str, bytes)):
            raise IdentityAssertionError("The sign-in assertion has invalid roles.")
        if not isinstance(scopes, (list, tuple)) or isinstance(scopes, (str, bytes)):
            raise IdentityAssertionError("The sign-in assertion has invalid scopes.")
        if not isinstance(mfa, bool):
            raise IdentityAssertionError("The sign-in assertion has an invalid MFA claim.")
        return IdentityClaims(
            provider=provider,
            subject_id=subject_id,
            actor_id=actor_id,
            group_id=str(payload.get("group_id", "")),
            school_id=str(payload.get("school_id", "")),
            role_ids=tuple(role_ids),
            scopes=tuple(scopes),
            mfa_verified=mfa,
            actor_type=str(payload.get("actor_type", "staff")),
            locale=str(payload.get("locale", "en")),
            timezone=str(payload.get("timezone", "Asia/Dubai")),
            purpose=str(payload.get("purpose", "")),
        )


@dataclass(frozen=True)
class ScimUser:
    external_id: str
    actor_id: str
    user_name: str
    group_id: str
    school_id: str
    role_ids: tuple[str, ...]
    scopes: tuple[str, ...]
    active: bool = True
    provider: str = "sso-synthetic"
    subject_id: str = ""
    mfa_required: bool = True

    def __post_init__(self) -> None:
        for name in ("external_id", "actor_id", "user_name", "group_id", "school_id", "provider"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ScimError(f"{name} must be a non-empty string")
        if not self.subject_id:
            object.__setattr__(self, "subject_id", self.actor_id)
        if not isinstance(self.active, bool) or not isinstance(self.mfa_required, bool):
            raise ScimError("active and mfa_required must be booleans")
        object.__setattr__(self, "role_ids", validate_role_ids(self.role_ids))
        object.__setattr__(
            self,
            "scopes",
            validate_tenant_scopes(
                group_id=self.group_id,
                school_id=self.school_id,
                scopes=self.scopes,
            ),
        )


class ScimDirectory:
    """SCIM provisioning contract for the enterprise directory.

    Provisioning is restricted to an IT Admin session inside the same tenant.
    Role/scope changes and deactivation revoke active sessions so stale
    privileges cannot survive a directory change.
    """

    def __init__(
        self,
        *,
        sessions: SessionService,
        clock: Callable[[], datetime],
        audit: Optional[AuditLog] = None,
    ) -> None:
        self._sessions = sessions
        self._clock = clock
        self._audit = audit
        self._users: dict[tuple[str, str, str], ScimUser] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ScimError("now must be timezone-aware")
        return ts

    @staticmethod
    def _require_admin(actor: ActorContext) -> None:
        if actor.actor_type != "staff" or "it_admin" not in actor.role_ids:
            raise PrivilegeViolation("SCIM provisioning requires an IT Admin staff session.")

    def upsert_user(
        self,
        actor: ActorContext,
        user: ScimUser,
        *,
        now: Optional[datetime] = None,
    ) -> ScimUser:
        ts = self._now(now)
        self._require_admin(actor)
        ensure_tenant(actor, group_id=user.group_id, school_id=user.school_id)
        key = (user.group_id, user.school_id, user.external_id)
        existing = self._users.get(key)
        if existing == user:
            return existing
        changed_authority = existing is not None and (
            existing.role_ids != user.role_ids or existing.scopes != user.scopes
        )
        self._users[key] = user
        revoked = 0
        if not user.active or changed_authority:
            revoked = self._sessions.revoke_actor(
                user.actor_id,
                group_id=user.group_id,
                school_id=user.school_id,
                now=ts,
            )
        if self._audit is not None:
            if not user.active:
                event_type = "scim.user.deactivated"
            elif existing is not None:
                event_type = "scim.user.updated"
            else:
                event_type = "scim.user.provisioned"
            self._audit.append(
                group_id=user.group_id,
                school_id=user.school_id,
                actor_id=actor.actor_id,
                event_type=event_type,
                subject_id=user.actor_id,
                payload={
                    "role_count": len(user.role_ids),
                    "active": user.active,
                    "sessions_revoked": revoked,
                },
                occurred_at=ts,
            )
        return user

    def deactivate_user(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
        external_id: str,
        now: Optional[datetime] = None,
    ) -> ScimUser:
        ts = self._now(now)
        self._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        key = (group_id, school_id, external_id)
        existing = self._users.get(key)
        if existing is None:
            raise ScimError("No provisioned user matches that external id.")
        if not existing.active:
            return existing
        updated = replace(existing, active=False)
        self._users[key] = updated
        revoked = self._sessions.revoke_actor(
            existing.actor_id,
            group_id=group_id,
            school_id=school_id,
            now=ts,
        )
        if self._audit is not None:
            self._audit.append(
                group_id=group_id,
                school_id=school_id,
                actor_id=actor.actor_id,
                event_type="scim.user.deactivated",
                subject_id=existing.actor_id,
                payload={"sessions_revoked": revoked},
                occurred_at=ts,
            )
        return updated

    def get_user(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
        external_id: str,
    ) -> ScimUser:
        self._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        user = self._users.get((group_id, school_id, external_id))
        if user is None:
            raise ScimError("No provisioned user matches that external id.")
        return user

    def list_users(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
    ) -> tuple[ScimUser, ...]:
        self._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        return tuple(
            sorted(
                (
                    user
                    for (gid, sid, _), user in self._users.items()
                    if gid == group_id and sid == school_id
                ),
                key=lambda item: item.external_id,
            )
        )


@dataclass(frozen=True)
class ServiceGrant:
    service: ActorContext
    owner_actor_id: str
    expires_at: datetime
    revoked: bool = False

    def active_for(self, now: datetime) -> bool:
        if self.revoked:
            return False
        if now.tzinfo is None:
            raise IdentityError("now must be timezone-aware")
        return now < self.expires_at


def register_service_identity(
    service: ActorContext,
    owner: ActorContext,
    *,
    expires_at: datetime,
    now: datetime,
) -> ServiceGrant:
    if now.tzinfo is None or expires_at.tzinfo is None:
        raise IdentityError("service grant timestamps must be timezone-aware")
    if expires_at <= now:
        raise IdentityError("service grant expiry must be in the future")
    assert_service_not_broader(service, owner)
    return ServiceGrant(
        service=service,
        owner_actor_id=owner.actor_id,
        expires_at=expires_at,
    )


def assert_service_grant_active(grant: ServiceGrant, now: datetime) -> ActorContext:
    if not grant.active_for(now):
        raise IdentityError("This service identity grant is not active.")
    return grant.service


def recertify_service_grant(
    grant: ServiceGrant,
    owner: ActorContext,
    *,
    expires_at: datetime,
    now: datetime,
) -> ServiceGrant:
    if now.tzinfo is None or expires_at.tzinfo is None:
        raise IdentityError("service grant timestamps must be timezone-aware")
    if owner.actor_id != grant.owner_actor_id:
        raise PrivilegeViolation("service grant can only be recertified by its owner role")
    if expires_at <= now:
        raise IdentityError("service grant expiry must be in the future")
    assert_service_not_broader(grant.service, owner)
    return replace(grant, expires_at=expires_at, revoked=False)
