"""Phase 5 P5.3 authentication, sessions, SSO adapters and host embed contract.

Reuses ``alan_platform.identity`` / ``alan_platform.tenancy`` guardrails:
claims validation, signed host-launch assertions, session semantics, SCIM
directory validation and bounded service grants are never duplicated here.
Tenant and role context always come from a verified assertion or server-issued
session; client-supplied tenant/role fields are rejected by the middleware.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence

import psycopg
from fastapi import APIRouter, Request, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from alan_platform.group_console import GroupConsoleError, GroupConsoleService, GroupSsoService
from alan_platform.identity import (
    HmacLaunchAssertionVerifier,
    IdentityAssertionError,
    IdentityClaims,
    IdentityError,
    IssuedSession,
    ServiceGrant,
    SessionError,
    SessionService,
    assert_service_grant_active,
    recertify_service_grant,
    register_service_identity,
)
from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
)
from app.config import Settings
from app.db import DatabaseError, tenant_cursor
from app.errors import ApiError
from gate.audit import AuditLog

logger = logging.getLogger(__name__)

SESSION_COOKIE = "alan_session"
CSRF_COOKIE = "alan_csrf"
CSRF_HEADER = "X-CSRF-Token"
DEFAULT_SESSION_TTL = timedelta(hours=8)
LAUNCH_ENDPOINT = "/api/enterprise/v1/auth/launch"


class AuthError(Exception):
    """Safe auth failure carrying plain-language text and optional tenant."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 401,
        group_id: str | None = None,
        school_id: str | None = None,
        actor_id: str | None = None,
    ) -> None:
        if not message.strip() or message.strip().upper() == code:
            raise ValueError("AuthError message must be plain language, not a bare code.")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.group_id = group_id
        self.school_id = school_id
        self.actor_id = actor_id


class ProviderNotConfiguredError(IdentityError):
    """The selected identity provider is not configured in this deployment."""


class SsoProviderAdapter(Protocol):
    """OIDC/SAML provider adapter contract (extends AssertionVerifier)."""

    provider_name: str
    protocol: str
    is_synthetic: bool

    def verify(self, raw_assertion: str, *, now: Optional[datetime] = None) -> IdentityClaims: ...


def _derive_hex(secret: str, label: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), label, hashlib.sha256).hexdigest()


def _decode_assertion_payload(raw_assertion: str) -> Mapping[str, Any]:
    encoded = raw_assertion.split(".", 1)[0]
    padded = encoded + "=" * (-len(encoded) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception as exc:
        raise IdentityAssertionError("The sign-in assertion is malformed.") from exc
    if not isinstance(payload, Mapping):
        raise IdentityAssertionError("The sign-in assertion is malformed.")
    return payload


class _SyntheticSsoAdapter:
    """Synthetic local provider built on the signed assertion verifier."""

    provider_name = "sso-synthetic"
    protocol = "synthetic"
    is_synthetic = True
    default_issuer = "synthetic-idp"
    default_audience = "alan-enterprise"

    def __init__(
        self,
        *,
        secret: str,
        clock: Callable[[], datetime],
        expected_issuer: str | None = None,
        expected_audience: str | None = None,
        max_ttl: timedelta = timedelta(minutes=5),
        skew: timedelta = timedelta(seconds=30),
    ) -> None:
        self._launch = HmacLaunchAssertionVerifier(
            secret=secret,
            clock=clock,
            max_ttl=max_ttl,
            skew=skew,
        )
        self._expected_issuer = expected_issuer or self.default_issuer
        self._expected_audience = expected_audience or self.default_audience

    def __repr__(self) -> str:
        return f"<{type(self).__name__} protocol={self.protocol} synthetic={self.is_synthetic}>"

    def sign(self, payload: Mapping[str, Any], *, now: Optional[datetime] = None) -> str:
        data = dict(payload)
        data.setdefault("provider", self.provider_name)
        data.setdefault("iss", self._expected_issuer)
        data.setdefault("aud", self._expected_audience)
        data.setdefault("protocol", self.protocol)
        return self._launch.sign(data, now=now)

    def verify(
        self, raw_assertion: str, *, now: Optional[datetime] = None
    ) -> IdentityClaims:
        claims = self._launch.verify(raw_assertion, now=now)
        payload = _decode_assertion_payload(raw_assertion)
        if payload.get("iss") != self._expected_issuer:
            raise IdentityAssertionError("The identity provider issuer is not recognised.")
        if payload.get("aud") != self._expected_audience:
            raise IdentityAssertionError("The identity provider audience is not recognised.")
        if payload.get("provider") != self.provider_name:
            raise IdentityAssertionError(
                "The sign-in assertion does not match the configured identity provider."
            )
        if payload.get("protocol", self.protocol) != self.protocol:
            raise IdentityAssertionError(
                "The sign-in assertion does not match the configured sign-in method."
            )
        return claims


class SyntheticOidcAdapter(_SyntheticSsoAdapter):
    provider_name = "oidc-synthetic"
    protocol = "oidc"
    default_issuer = "synthetic-oidc-idp"


class SyntheticSamlAdapter(_SyntheticSsoAdapter):
    provider_name = "saml-synthetic"
    protocol = "saml"
    default_issuer = "synthetic-saml-idp"


class SyntheticLocalAdapter(_SyntheticSsoAdapter):
    provider_name = "local-synthetic"
    protocol = "local_synthetic"
    default_issuer = "synthetic-local-idp"


class UnconfiguredSsoAdapter:
    """Fail-closed placeholder until real provider credentials are approved."""

    is_synthetic = False

    def __init__(self, *, protocol: str) -> None:
        self.protocol = protocol
        self.provider_name = f"{protocol}-unconfigured"

    def __repr__(self) -> str:
        return f"<UnconfiguredSsoAdapter protocol={self.protocol}>"

    def _fail(self) -> IdentityClaims:
        raise ProviderNotConfiguredError(
            "Identity provider sign-in is not configured for this deployment yet."
        )

    def verify(self, raw_assertion: str, *, now: Optional[datetime] = None) -> IdentityClaims:
        return self._fail()

    def sign(self, payload: Mapping[str, Any], *, now: Optional[datetime] = None) -> str:
        self._fail()
        raise AssertionError("unreachable")


class PostgresAuditSink:
    """Append-only audit rows in ent_audit_log, tenant-scoped by RLS."""

    def __init__(self, *, dsn: str) -> None:
        self._dsn = dsn

    def __repr__(self) -> str:
        return "PostgresAuditSink(dsn=<redacted>)"

    def append(
        self,
        *,
        group_id: str,
        school_id: str,
        actor_id: str,
        event_type: str,
        subject_id: str = "",
        payload: Optional[Mapping[str, Any]] = None,
        occurred_at: Optional[datetime] = None,
    ) -> None:
        if not group_id or not school_id:
            raise DatabaseError("audit events require group_id and school_id")
        if not actor_id or not event_type:
            raise DatabaseError("audit events require actor_id and event_type")
        ts = occurred_at if occurred_at is not None else datetime.now(timezone.utc)
        if ts.tzinfo is None:
            raise DatabaseError("audit timestamp must be timezone-aware")
        body = dict(payload or {})
        event_id = f"aud_{uuid.uuid4().hex}"
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, group_id, school_id) as cur:
                    prev = cur.execute(
                        "SELECT record_hash FROM ent_audit_log "
                        "WHERE group_id = %s AND school_id = %s ORDER BY seq DESC LIMIT 1",
                        (group_id, school_id),
                    ).fetchone()
                    prev_hash = prev[0] if prev else None
                    canonical = json.dumps(
                        {
                            "event_id": event_id,
                            "occurred_at": ts.isoformat(),
                            "group_id": group_id,
                            "school_id": school_id,
                            "actor_id": actor_id,
                            "event_type": event_type,
                            "subject_id": subject_id,
                            "payload": body,
                            "prev_hash": prev_hash,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    )
                    record_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
                    cur.execute(
                        "INSERT INTO ent_audit_log (event_id, occurred_at, group_id, "
                        "school_id, actor_id, event_type, subject_id, payload_json, "
                        "prev_hash, record_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            event_id,
                            ts,
                            group_id,
                            school_id,
                            actor_id,
                            event_type,
                            subject_id,
                            Jsonb(body),
                            prev_hash,
                            record_hash,
                        ),
                    )
        except psycopg.Error as exc:
            raise DatabaseError("Auth audit persistence failed.") from exc


@dataclass(frozen=True)
class IssuedServiceToken:
    grant: ServiceGrant
    token: str = field(repr=False)
    token_hash: str = field(repr=False)


class AuthRuntime:
    """Per-app authentication runtime reusing Phase 1 identity contracts."""

    def __init__(
        self,
        *,
        settings: Settings,
        clock: Optional[Callable[[], datetime]] = None,
        session_ttl: timedelta = DEFAULT_SESSION_TTL,
        audit: Any | None = None,
    ) -> None:
        self.settings = settings
        self.clock = clock if clock is not None else (lambda: datetime.now(timezone.utc))
        self._session_ttl = session_ttl
        self._secret = settings.session_secret
        if audit is not None:
            self.audit = audit
        elif settings.database_url:
            self.audit = PostgresAuditSink(dsn=settings.database_url)
        else:
            self.audit = AuditLog(clock=self.clock)
        self.group_console = GroupConsoleService(audit=self.audit, clock=self.clock)
        self.group_sso = GroupSsoService(console=self.group_console)
        self._unavailable_reason: str | None = None
        if self._secret is None:
            self.verifier: Any = UnconfiguredSsoAdapter(protocol=settings.auth_mode)
            self._unavailable_reason = "session_secret_missing"
        elif settings.auth_mode == "host_launch":
            self.verifier = HmacLaunchAssertionVerifier(
                secret=_derive_hex(self._secret, b"host-launch"),
                clock=self.clock,
            )
        elif settings.auth_mode == "local_synthetic":
            self.verifier = SyntheticLocalAdapter(
                secret=_derive_hex(self._secret, b"local-synthetic"),
                clock=self.clock,
            )
        elif settings.auth_mode == "oidc":
            if settings.is_production:
                self.verifier = UnconfiguredSsoAdapter(protocol="oidc")
                self._unavailable_reason = "external_provider_credentials_missing"
            else:
                self.verifier = SyntheticOidcAdapter(
                    secret=_derive_hex(self._secret, b"oidc-synthetic"),
                    clock=self.clock,
                )
        elif settings.auth_mode == "saml":
            if settings.is_production:
                self.verifier = UnconfiguredSsoAdapter(protocol="saml")
                self._unavailable_reason = "external_provider_credentials_missing"
            else:
                self.verifier = SyntheticSamlAdapter(
                    secret=_derive_hex(self._secret, b"saml-synthetic"),
                    clock=self.clock,
                )
        else:
            self.verifier = UnconfiguredSsoAdapter(protocol=settings.auth_mode)
            self._unavailable_reason = "unknown_auth_mode"
        self.sessions = SessionService(
            verifier=self.verifier,
            clock=self.clock,
            session_ttl=session_ttl,
            audit=self.audit,
        )
        self._service_grants: dict[str, ServiceGrant] = {}

    def __repr__(self) -> str:
        return (
            f"<AuthRuntime mode={self.settings.auth_mode} "
            f"env={self.settings.app_env} available={self.available}>"
        )

    @property
    def available(self) -> bool:
        return self._unavailable_reason is None

    def now(self) -> datetime:
        ts = self.clock()
        if ts.tzinfo is None:
            raise IdentityError("now must be timezone-aware")
        return ts

    # ---- audit helpers -------------------------------------------------

    def audit_failure(
        self,
        *,
        event_type: str,
        reason: str,
        request_id: str,
        actor: ActorContext | None = None,
        group_id: str | None = None,
        school_id: str | None = None,
        actor_id: str | None = None,
    ) -> None:
        gid = actor.group_id if actor is not None else group_id
        sid = actor.school_id if actor is not None else school_id
        aid = actor.actor_id if actor is not None else actor_id
        if gid and sid and aid:
            self.audit.append(
                group_id=gid,
                school_id=sid,
                actor_id=aid,
                event_type=event_type,
                subject_id=request_id,
                payload={"reason": reason, "request_id": request_id},
                occurred_at=self.now(),
            )
            return
        logger.warning(
            "auth_failure event_type=%s reason=%s request_id=%s",
            event_type,
            reason,
            request_id,
        )

    def record_auth_error(
        self, error: AuthError, request_id: str, *, event_type: str = "auth.failure"
    ) -> None:
        self.audit_failure(
            event_type=event_type,
            reason=error.code,
            request_id=request_id,
            group_id=error.group_id,
            school_id=error.school_id,
            actor_id=error.actor_id,
        )

    # ---- session helpers ----------------------------------------------

    def establish_session(
        self, raw_assertion: str, *, now: Optional[datetime] = None
    ) -> IssuedSession:
        ts = now if now is not None else self.now()
        try:
            return self.sessions.establish_session(raw_assertion, now=ts)
        except ProviderNotConfiguredError as exc:
            raise AuthError(
                "AUTH_NOT_CONFIGURED",
                "Sign-in is not configured for this deployment yet. Contact your administrator.",
                status_code=503,
            ) from exc
        except IdentityAssertionError as exc:
            raise AuthError(
                "AUTH_ASSERTION_INVALID",
                str(exc) or "The sign-in assertion could not be verified.",
                status_code=401,
            ) from exc
        except SessionError as exc:
            text = str(exc)
            if "multi-factor" in text.lower():
                raise AuthError("MFA_REQUIRED", text, status_code=403) from exc
            raise AuthError(
                "AUTH_REQUIRED", text or "Sign in to continue.", status_code=401
            ) from exc
        except IdentityError as exc:
            raise AuthError(
                "AUTH_ASSERTION_INVALID",
                "The sign-in assertion could not be verified.",
                status_code=401,
            ) from exc

    def authenticate_session_cookie(
        self, token: str, *, now: Optional[datetime] = None
    ) -> ActorContext:
        ts = now if now is not None else self.now()
        try:
            return self.sessions.authenticate(token, now=ts)
        except SessionError as exc:
            raise AuthError(
                "AUTH_REQUIRED", str(exc) or "Sign in to continue.", status_code=401
            ) from exc
        except IdentityError as exc:
            raise AuthError("AUTH_REQUIRED", "Sign in to continue.", status_code=401) from exc

    def revoke_session(self, token: str, *, now: Optional[datetime] = None) -> bool:
        ts = now if now is not None else self.now()
        return self.sessions.revoke(token, now=ts)

    def csrf_token_for(self, token: str) -> str:
        if not self._secret:
            raise AuthError(
                "AUTH_NOT_CONFIGURED",
                "Sign-in is not configured for this deployment yet. Contact your administrator.",
                status_code=503,
            )
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        key = hmac.new(self._secret.encode("utf-8"), b"csrf", hashlib.sha256).digest()
        return hmac.new(key, token_hash.encode("ascii"), hashlib.sha256).hexdigest()

    def verify_csrf(
        self,
        token: str,
        header_value: Optional[str],
        cookie_value: Optional[str],
    ) -> bool:
        if not header_value or not token:
            return False
        try:
            expected = self.csrf_token_for(token)
        except AuthError:
            return False
        if not hmac.compare_digest(header_value.strip(), expected):
            return False
        if cookie_value is not None and not hmac.compare_digest(cookie_value.strip(), expected):
            return False
        return True

    def origin_allowed(self, origin: Optional[str]) -> bool:
        if origin is None or not origin.strip():
            return True
        allowed = set(self.settings.cors_origins) | set(self.settings.host_embed_origins)
        return origin.strip() in allowed

    # ---- service identities -------------------------------------------

    def _persist_service_grant(
        self,
        grant: ServiceGrant,
        *,
        token_hash: str,
        now: datetime,
        revoked_at: datetime | None,
        recertified_at: datetime | None,
        recertified_by: str | None,
    ) -> None:
        dsn = self.settings.database_url
        if not dsn:
            return
        service = grant.service
        try:
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, service.group_id, service.school_id) as cur:
                    cur.execute(
                        "INSERT INTO ent_service_identity (service_id, group_id, school_id, "
                        "owner_actor_id, scopes, role_ids, token_hash, expires_at, revoked_at, "
                        "recertified_at, recertified_by, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (service_id) DO UPDATE SET "
                        "owner_actor_id = EXCLUDED.owner_actor_id, "
                        "scopes = EXCLUDED.scopes, role_ids = EXCLUDED.role_ids, "
                        "token_hash = EXCLUDED.token_hash, expires_at = EXCLUDED.expires_at, "
                        "revoked_at = EXCLUDED.revoked_at, "
                        "recertified_at = EXCLUDED.recertified_at, "
                        "recertified_by = EXCLUDED.recertified_by "
                        "WHERE ent_service_identity.group_id = EXCLUDED.group_id "
                        "AND ent_service_identity.school_id = EXCLUDED.school_id",
                        (
                            service.actor_id,
                            service.group_id,
                            service.school_id,
                            grant.owner_actor_id,
                            Jsonb(list(service.scopes)),
                            Jsonb(list(service.role_ids)),
                            token_hash,
                            grant.expires_at,
                            revoked_at,
                            recertified_at,
                            recertified_by,
                            now,
                        ),
                    )
                    if cur.rowcount == 0:
                        raise TenantViolation("service identity belongs to another tenant")
        except psycopg.Error as exc:
            raise DatabaseError("Service identity persistence failed.") from exc

    def issue_service_token(
        self,
        *,
        owner: ActorContext,
        service_id: str,
        role_ids: Sequence[str],
        scopes: Sequence[str],
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> IssuedServiceToken:
        ts = now if now is not None else self.now()
        if owner.actor_type != "staff":
            raise PrivilegeViolation("service identity owner must be an active staff actor")
        service_actor = ActorContext(
            actor_id=service_id,
            actor_type="service",
            role_ids=tuple(role_ids),
            group_id=owner.group_id,
            school_id=owner.school_id,
            scopes=tuple(scopes),
            session_id=f"service:{service_id}",
        )
        grant = register_service_identity(
            service_actor,
            owner,
            expires_at=expires_at,
            now=ts,
        )
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self._service_grants[token_hash] = grant
        self._persist_service_grant(
            grant,
            token_hash=token_hash,
            now=ts,
            revoked_at=None,
            recertified_at=None,
            recertified_by=None,
        )
        self.audit.append(
            group_id=service_actor.group_id,
            school_id=service_actor.school_id,
            actor_id=owner.actor_id,
            event_type="service_identity.registered",
            subject_id=service_actor.actor_id,
            payload={
                "service_id": service_actor.actor_id,
                "role_count": len(service_actor.role_ids),
                "scope_count": len(service_actor.scopes),
                "expires_at": grant.expires_at.isoformat(),
            },
            occurred_at=ts,
        )
        return IssuedServiceToken(grant=grant, token=token, token_hash=token_hash)

    def _service_grant_for_token(self, token: str) -> tuple[str, ServiceGrant | None]:
        if not isinstance(token, str) or not token.strip():
            return "", None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return token_hash, self._service_grants.get(token_hash)

    def authenticate_service_token(
        self, token: str, *, now: Optional[datetime] = None
    ) -> ActorContext:
        ts = now if now is not None else self.now()
        _, grant = self._service_grant_for_token(token)
        if grant is None:
            raise AuthError(
                "AUTH_REQUIRED",
                "This service credential is not recognised. Sign in again.",
                status_code=401,
            )
        try:
            return assert_service_grant_active(grant, ts)
        except IdentityError as exc:
            raise AuthError(
                "AUTH_REQUIRED",
                str(exc) or "This service identity grant is not active.",
                status_code=401,
                group_id=grant.service.group_id,
                school_id=grant.service.school_id,
                actor_id=grant.service.actor_id,
            ) from exc

    def revoke_service_token(
        self,
        token: str,
        *,
        owner: ActorContext,
        now: Optional[datetime] = None,
    ) -> ServiceGrant:
        ts = now if now is not None else self.now()
        token_hash, grant = self._service_grant_for_token(token)
        if grant is None:
            raise IdentityError("This service credential is not recognised.")
        if (
            owner.actor_id != grant.owner_actor_id
            or owner.group_id != grant.service.group_id
            or owner.school_id != grant.service.school_id
        ):
            raise PrivilegeViolation("service grant can only be revoked by its owner role")
        updated = replace(grant, revoked=True)
        self._service_grants[token_hash] = updated
        self._persist_service_grant(
            updated,
            token_hash=token_hash,
            now=ts,
            revoked_at=ts,
            recertified_at=None,
            recertified_by=None,
        )
        self.audit.append(
            group_id=updated.service.group_id,
            school_id=updated.service.school_id,
            actor_id=owner.actor_id,
            event_type="service_identity.revoked",
            subject_id=updated.service.actor_id,
            payload={"service_id": updated.service.actor_id, "reason": "owner_revoked"},
            occurred_at=ts,
        )
        return updated

    def recertify_service_token(
        self,
        token: str,
        *,
        owner: ActorContext,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> ServiceGrant:
        ts = now if now is not None else self.now()
        token_hash, grant = self._service_grant_for_token(token)
        if grant is None:
            raise IdentityError("This service credential is not recognised.")
        updated = recertify_service_grant(
            grant,
            owner,
            expires_at=expires_at,
            now=ts,
        )
        self._service_grants[token_hash] = updated
        self._persist_service_grant(
            updated,
            token_hash=token_hash,
            now=ts,
            revoked_at=None,
            recertified_at=ts,
            recertified_by=owner.actor_id,
        )
        self.audit.append(
            group_id=updated.service.group_id,
            school_id=updated.service.school_id,
            actor_id=owner.actor_id,
            event_type="service_identity.recertified",
            subject_id=updated.service.actor_id,
            payload={
                "service_id": updated.service.actor_id,
                "expires_at": updated.expires_at.isoformat(),
            },
            occurred_at=ts,
        )
        return updated

    # ---- group SSO -----------------------------------------------------

    def select_group_school(
        self,
        raw_assertion: str,
        school_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> ActorContext:
        ts = now if now is not None else self.now()
        try:
            claims = self.verifier.verify(raw_assertion, now=ts)
        except ProviderNotConfiguredError as exc:
            raise AuthError(
                "AUTH_NOT_CONFIGURED",
                "Sign-in is not configured for this deployment yet. Contact your administrator.",
                status_code=503,
            ) from exc
        except IdentityAssertionError as exc:
            raise AuthError(
                "AUTH_ASSERTION_INVALID",
                str(exc) or "The sign-in assertion could not be verified.",
                status_code=401,
            ) from exc
        except IdentityError as exc:
            raise AuthError(
                "AUTH_ASSERTION_INVALID",
                "The sign-in assertion could not be verified.",
                status_code=401,
            ) from exc
        try:
            selected = self.group_sso.select_school(claims, school_id=school_id, now=ts)
        except GroupConsoleError as exc:
            message = str(exc)
            if "mfa" in message.lower():
                raise AuthError(
                    "MFA_REQUIRED",
                    "Multi-factor verification is required for group single sign-on.",
                    status_code=403,
                    group_id=claims.group_id,
                    school_id=claims.school_id,
                    actor_id=claims.actor_id,
                ) from exc
            raise AuthError(
                "FORBIDDEN",
                message or "Your role does not allow that action.",
                status_code=403,
                group_id=claims.group_id,
                school_id=claims.school_id,
                actor_id=claims.actor_id,
            ) from exc
        except TenantViolation as exc:
            raise AuthError(
                "FORBIDDEN",
                "That request is outside your school or group.",
                status_code=403,
                group_id=claims.group_id,
                school_id=claims.school_id,
                actor_id=claims.actor_id,
            ) from exc
        self.audit.append(
            group_id=selected.group_id,
            school_id=selected.school_id,
            actor_id=selected.actor_id,
            event_type="auth.group_sso.selected",
            subject_id=selected.session_id,
            payload={"role_count": len(selected.role_ids), "mfa_verified": True},
            occurred_at=ts,
        )
        return selected

    # ---- host / response summaries ------------------------------------

    def actor_summary(self, actor: ActorContext) -> dict[str, Any]:
        return {
            "actor_id": actor.actor_id,
            "actor_type": actor.actor_type,
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "roles": list(actor.role_ids),
            "scopes": list(actor.scopes),
            "theme": {"locale": actor.locale, "timezone": actor.timezone},
        }

    def host_contract(self, actor: ActorContext | None = None) -> dict[str, Any]:
        origins = list(self.settings.host_embed_origins)
        frame_ancestors = "'self' " + " ".join(origins) if origins else "'none'"
        return {
            "host_embed": {
                "enabled": bool(origins),
                "frame_ancestors": origins,
                "csp_frame_ancestors": frame_ancestors,
                "x_frame_options": False,
            },
            "session": {
                "cookie_name": SESSION_COOKIE,
                "cookie_http_only": True,
                "cookie_same_site": "none" if self.settings.is_production else "lax",
                "cookie_secure": self.settings.is_production,
                "csrf_cookie_name": CSRF_COOKIE,
                "csrf_header": CSRF_HEADER,
                "session_ttl_seconds": int(self._session_ttl.total_seconds()),
            },
            "theme": (
                {"locale": actor.locale, "timezone": actor.timezone}
                if actor is not None
                else None
            ),
            "launch_endpoint": LAUNCH_ENDPOINT,
        }


class LaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assertion: str = Field(min_length=1, max_length=8192)


class GroupSsoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assertion: str = Field(min_length=1, max_length=8192)
    school_id: str = Field(min_length=1, max_length=200)


class EmptyMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "req_unavailable"))


def _actor_for(request: Request) -> ActorContext:
    from app.auth_middleware import current_actor

    actor = current_actor(request)
    if actor is None:
        raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
    return actor


def _auth_method(request: Request) -> str:
    from app.auth_middleware import current_auth_method

    return current_auth_method(request) or "unknown"


def _auth_token(request: Request) -> str | None:
    from app.auth_middleware import current_auth_token

    return current_auth_token(request)


def build_auth_router(runtime: AuthRuntime) -> APIRouter:
    router = APIRouter(prefix="/api/enterprise/v1/auth", tags=["auth"])

    @router.post("/launch")
    def launch(payload: LaunchRequest, request: Request, response: Response) -> dict[str, Any]:
        rid = _request_id(request)
        try:
            issued = runtime.establish_session(payload.assertion)
        except AuthError as exc:
            runtime.record_auth_error(exc, rid, event_type="auth.launch_failed")
            raise ApiError(exc.code, exc.message, status_code=exc.status_code) from exc
        ts = runtime.now()
        token = issued.token
        csrf = runtime.csrf_token_for(token)
        max_age = max(0, int((issued.session.expires_at - ts).total_seconds()))
        secure = runtime.settings.is_production
        samesite = "none" if secure else "lax"
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=max_age,
            httponly=True,
            secure=secure,
            samesite=samesite,
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            csrf,
            max_age=max_age,
            httponly=False,
            secure=secure,
            samesite=samesite,
            path="/",
        )
        return {
            "status": "authenticated",
            **runtime.actor_summary(issued.session.actor),
            "expires_at": issued.session.expires_at.isoformat(),
        }

    @router.post("/group-sso")
    def group_sso(payload: GroupSsoRequest, request: Request) -> dict[str, Any]:
        rid = _request_id(request)
        try:
            selected = runtime.select_group_school(payload.assertion, payload.school_id)
        except AuthError as exc:
            runtime.record_auth_error(exc, rid, event_type="auth.group_sso_denied")
            raise ApiError(exc.code, exc.message, status_code=exc.status_code) from exc
        return {"status": "selected", **runtime.actor_summary(selected)}

    @router.get("/whoami")
    def whoami(request: Request) -> dict[str, Any]:
        actor = _actor_for(request)
        return {
            "status": "authenticated",
            **runtime.actor_summary(actor),
            "auth_method": _auth_method(request),
        }

    @router.post("/verify")
    def verify(
        request: Request,
        payload: EmptyMutationRequest | None = None,
    ) -> dict[str, Any]:
        actor = _actor_for(request)
        return {
            "ok": True,
            "status": "authenticated",
            **runtime.actor_summary(actor),
            "auth_method": _auth_method(request),
        }

    @router.post("/revoke")
    def revoke(
        request: Request,
        response: Response,
        payload: EmptyMutationRequest | None = None,
    ) -> dict[str, str]:
        actor = _actor_for(request)
        if _auth_method(request) != "cookie":
            raise ApiError(
                "INVALID_REQUEST",
                "Only interactive sessions can be revoked from this endpoint.",
                status_code=400,
            )
        token = _auth_token(request)
        if not token:
            raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
        rid = _request_id(request)
        try:
            runtime.revoke_session(token)
        except AuthError as exc:
            runtime.record_auth_error(exc, rid, event_type="auth.revoke_failed")
            raise ApiError(exc.code, exc.message, status_code=exc.status_code) from exc
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(CSRF_COOKIE, path="/")
        return {"status": "revoked", "actor_id": actor.actor_id}

    return router


def build_host_router(runtime: AuthRuntime) -> APIRouter:
    router = APIRouter(prefix="/api/enterprise/v1", tags=["host"])

    @router.get("/host")
    def host(request: Request) -> dict[str, Any]:
        from app.auth_middleware import current_actor

        return runtime.host_contract(current_actor(request))

    return router
