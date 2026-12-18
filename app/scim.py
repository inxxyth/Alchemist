"""Phase 5 P5.3 persisted SCIM provisioning routes and Postgres store.

Reuses ``alan_platform.identity.ScimDirectory`` guardrails (IT Admin staff
session in the same tenant, idempotent upsert, session revocation on role/scope
change or deactivation) and persists the directory to the additive 0001/0003
identity tables using tenant-scoped RLS transactions.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Optional

import psycopg
from fastapi import APIRouter, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from alan_platform.identity import (
    IdentityError,
    ScimDirectory,
    ScimError,
    ScimUser,
    SessionService,
)
from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation, ensure_tenant
from app.auth import AuthRuntime
from app.auth_middleware import current_actor
from app.db import DatabaseError, tenant_cursor
from app.errors import ApiError

_ENT_IDENTITY_UPSERT = """
INSERT INTO ent_identity
  (actor_id, group_id, school_id, provider, subject_id, user_name, active,
   mfa_required, external_id, updated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (actor_id) DO UPDATE SET
  provider = EXCLUDED.provider,
  subject_id = EXCLUDED.subject_id,
  user_name = EXCLUDED.user_name,
  active = EXCLUDED.active,
  mfa_required = EXCLUDED.mfa_required,
  external_id = EXCLUDED.external_id,
  updated_at = EXCLUDED.updated_at
WHERE ent_identity.group_id = EXCLUDED.group_id
  AND ent_identity.school_id = EXCLUDED.school_id
"""

_ENT_SCIM_UPSERT = """
INSERT INTO ent_scim_identity
  (external_id, group_id, school_id, actor_id, active, mfa_required,
   provider, subject_id, user_name, role_ids, scopes, updated_by, updated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (group_id, school_id, external_id) DO UPDATE SET
  actor_id = EXCLUDED.actor_id,
  active = EXCLUDED.active,
  mfa_required = EXCLUDED.mfa_required,
  provider = EXCLUDED.provider,
  subject_id = EXCLUDED.subject_id,
  user_name = EXCLUDED.user_name,
  role_ids = EXCLUDED.role_ids,
  scopes = EXCLUDED.scopes,
  updated_by = EXCLUDED.updated_by,
  updated_at = EXCLUDED.updated_at
"""

_SCIM_SELECT = (
    "SELECT external_id, actor_id, user_name, group_id, school_id, active, "
    "mfa_required, provider, subject_id, role_ids, scopes FROM ent_scim_identity"
)


def _row_to_user(row: tuple[Any, ...]) -> ScimUser:
    (
        external_id,
        actor_id,
        user_name,
        group_id,
        school_id,
        active,
        mfa_required,
        provider,
        subject_id,
        role_ids,
        scopes,
    ) = row
    return ScimUser(
        external_id=external_id,
        actor_id=actor_id,
        user_name=user_name or actor_id,
        group_id=group_id,
        school_id=school_id,
        role_ids=tuple(role_ids or ()),
        scopes=tuple(scopes or ()),
        active=bool(active),
        provider=provider or "sso-synthetic",
        subject_id=subject_id or "",
        mfa_required=bool(mfa_required),
    )


class ScimStore:
    """Tenant-scoped Postgres persistence for the SCIM directory."""

    def __init__(self, *, dsn: str) -> None:
        self._dsn = dsn

    def __repr__(self) -> str:
        return "ScimStore(dsn=<redacted>)"

    def persist_user(self, actor: ActorContext, user: ScimUser, *, now: datetime) -> None:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, user.group_id, user.school_id) as cur:
                    cur.execute(
                        _ENT_IDENTITY_UPSERT,
                        (
                            user.actor_id,
                            user.group_id,
                            user.school_id,
                            user.provider,
                            user.subject_id,
                            user.user_name,
                            user.active,
                            user.mfa_required,
                            user.external_id,
                            now,
                        ),
                    )
                    if cur.rowcount == 0:
                        raise TenantViolation("identity belongs to another tenant")
                    cur.execute(
                        _ENT_SCIM_UPSERT,
                        (
                            user.external_id,
                            user.group_id,
                            user.school_id,
                            user.actor_id,
                            user.active,
                            user.mfa_required,
                            user.provider,
                            user.subject_id,
                            user.user_name,
                            Jsonb(list(user.role_ids)),
                            Jsonb(list(user.scopes)),
                            actor.actor_id,
                            now,
                        ),
                    )
                    cur.execute(
                        "DELETE FROM ent_role_assignment WHERE group_id = %s "
                        "AND school_id = %s AND actor_id = %s",
                        (user.group_id, user.school_id, user.actor_id),
                    )
                    for role_id in user.role_ids:
                        for scope in user.scopes:
                            cur.execute(
                                "INSERT INTO ent_role_assignment "
                                "(group_id, school_id, actor_id, role_id, scope, assigned_by, created_at) "
                                "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                                "ON CONFLICT (group_id, school_id, actor_id, role_id, scope) DO NOTHING",
                                (
                                    user.group_id,
                                    user.school_id,
                                    user.actor_id,
                                    role_id,
                                    scope,
                                    actor.actor_id,
                                    now,
                                ),
                            )
        except psycopg.Error as exc:
            raise DatabaseError("SCIM persistence failed.") from exc

    def mark_inactive(
        self,
        *,
        actor: ActorContext,
        group_id: str,
        school_id: str,
        external_id: str,
        actor_id: str,
        now: datetime,
    ) -> None:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, group_id, school_id) as cur:
                    cur.execute(
                        "UPDATE ent_scim_identity SET active = false, updated_by = %s, "
                        "updated_at = %s WHERE group_id = %s AND school_id = %s AND external_id = %s",
                        (actor.actor_id, now, group_id, school_id, external_id),
                    )
                    if cur.rowcount == 0:
                        raise ScimError("No provisioned user matches that external id.")
                    cur.execute(
                        "UPDATE ent_identity SET active = false, updated_at = %s "
                        "WHERE group_id = %s AND school_id = %s AND actor_id = %s",
                        (now, group_id, school_id, actor_id),
                    )
                    cur.execute(
                        "UPDATE ent_session SET revoked_at = %s WHERE group_id = %s "
                        "AND school_id = %s AND actor_id = %s AND revoked_at IS NULL",
                        (now, group_id, school_id, actor_id),
                    )
        except psycopg.Error as exc:
            raise DatabaseError("SCIM persistence failed.") from exc

    def mark_sessions_revoked(
        self,
        group_id: str,
        school_id: str,
        actor_id: str,
        now: datetime,
    ) -> None:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, group_id, school_id) as cur:
                    cur.execute(
                        "UPDATE ent_session SET revoked_at = %s WHERE group_id = %s "
                        "AND school_id = %s AND actor_id = %s AND revoked_at IS NULL",
                        (now, group_id, school_id, actor_id),
                    )
        except psycopg.Error as exc:
            raise DatabaseError("SCIM persistence failed.") from exc

    def fetch_user(self, group_id: str, school_id: str, external_id: str) -> ScimUser:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, group_id, school_id) as cur:
                    row = cur.execute(
                        _SCIM_SELECT + " WHERE group_id = %s AND school_id = %s "
                        "AND external_id = %s",
                        (group_id, school_id, external_id),
                    ).fetchone()
        except psycopg.Error as exc:
            raise DatabaseError("SCIM persistence failed.") from exc
        if row is None:
            raise ScimError("No provisioned user matches that external id.")
        return _row_to_user(row)

    def list_users(self, group_id: str, school_id: str) -> tuple[ScimUser, ...]:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                with tenant_cursor(conn, group_id, school_id) as cur:
                    rows = cur.execute(
                        _SCIM_SELECT + " WHERE group_id = %s AND school_id = %s "
                        "ORDER BY external_id",
                        (group_id, school_id),
                    ).fetchall()
        except psycopg.Error as exc:
            raise DatabaseError("SCIM persistence failed.") from exc
        return tuple(_row_to_user(row) for row in rows)


class ScimProvisioningService:
    """Directory service reusing ScimDirectory guardrails with persistence."""

    def __init__(
        self,
        *,
        sessions: SessionService,
        audit: Any,
        store: ScimStore | None,
        clock: Callable[[], datetime],
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._store = store
        self._clock = clock
        self._directory = ScimDirectory(sessions=sessions, clock=clock, audit=None)

    @property
    def persisted(self) -> bool:
        return self._store is not None

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ScimError("now must be timezone-aware")
        return ts

    def _load_existing(
        self, actor: ActorContext, group_id: str, school_id: str, external_id: str
    ) -> ScimUser | None:
        if self._store is not None:
            try:
                return self._store.fetch_user(group_id, school_id, external_id)
            except ScimError:
                return None
        try:
            return self._directory.get_user(
                actor, group_id=group_id, school_id=school_id, external_id=external_id
            )
        except ScimError:
            return None

    def upsert_user(
        self,
        actor: ActorContext,
        user: ScimUser,
        *,
        now: Optional[datetime] = None,
    ) -> ScimUser:
        ts = self._now(now)
        ScimDirectory._require_admin(actor)
        ensure_tenant(actor, group_id=user.group_id, school_id=user.school_id)
        existing = self._load_existing(
            actor, user.group_id, user.school_id, user.external_id
        )
        if existing == user:
            return existing
        if existing is not None:
            # Hydrate the in-memory contract so authority-change revocation works
            # even after a process restart.
            self._directory.upsert_user(actor, existing, now=ts)
        before = len(self._sessions.active_sessions(user.actor_id, now=ts))
        result = self._directory.upsert_user(actor, user, now=ts)
        after = len(self._sessions.active_sessions(user.actor_id, now=ts))
        revoked = max(0, before - after)
        if self._store is not None:
            self._store.persist_user(actor, user, now=ts)
            changed_authority = existing is not None and (
                existing.role_ids != user.role_ids or existing.scopes != user.scopes
            )
            if not user.active or changed_authority:
                self._store.mark_sessions_revoked(
                    user.group_id, user.school_id, user.actor_id, ts
                )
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
        return result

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
        ScimDirectory._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        existing = self._load_existing(actor, group_id, school_id, external_id)
        if existing is None:
            raise ScimError("No provisioned user matches that external id.")
        if not existing.active:
            return existing
        self._directory.upsert_user(actor, existing, now=ts)
        before = len(self._sessions.active_sessions(existing.actor_id, now=ts))
        updated = self._directory.deactivate_user(
            actor,
            group_id=group_id,
            school_id=school_id,
            external_id=external_id,
            now=ts,
        )
        after = len(self._sessions.active_sessions(existing.actor_id, now=ts))
        revoked = max(0, before - after)
        if self._store is not None:
            self._store.mark_inactive(
                actor=actor,
                group_id=group_id,
                school_id=school_id,
                external_id=external_id,
                actor_id=existing.actor_id,
                now=ts,
            )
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

    def revoke_user(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
        external_id: str,
        now: Optional[datetime] = None,
    ) -> ScimUser:
        return self.deactivate_user(
            actor,
            group_id=group_id,
            school_id=school_id,
            external_id=external_id,
            now=now,
        )

    def get_user(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
        external_id: str,
    ) -> ScimUser:
        ScimDirectory._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        if self._store is not None:
            return self._store.fetch_user(group_id, school_id, external_id)
        return self._directory.get_user(
            actor, group_id=group_id, school_id=school_id, external_id=external_id
        )

    def list_users(
        self,
        actor: ActorContext,
        *,
        group_id: str,
        school_id: str,
    ) -> tuple[ScimUser, ...]:
        ScimDirectory._require_admin(actor)
        ensure_tenant(actor, group_id=group_id, school_id=school_id)
        if self._store is not None:
            return self._store.list_users(group_id, school_id)
        return self._directory.list_users(
            actor, group_id=group_id, school_id=school_id
        )


class ScimUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: str = Field(min_length=1, max_length=200)
    actor_id: str = Field(min_length=1, max_length=200)
    user_name: str = Field(min_length=1, max_length=320)
    role_ids: list[str] = Field(min_length=1)
    scopes: list[str] = Field(min_length=1)
    active: bool = True
    mfa_required: bool = True
    provider: str = Field(default="sso-synthetic", min_length=1, max_length=100)
    subject_id: str = Field(default="", max_length=200)


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "req_unavailable"))


def _user_dict(user: ScimUser) -> dict[str, Any]:
    return {
        "external_id": user.external_id,
        "actor_id": user.actor_id,
        "user_name": user.user_name,
        "group_id": user.group_id,
        "school_id": user.school_id,
        "role_ids": list(user.role_ids),
        "scopes": list(user.scopes),
        "active": user.active,
        "mfa_required": user.mfa_required,
        "provider": user.provider,
        "subject_id": user.subject_id,
    }


def _to_scim_user(payload: ScimUserRequest, actor: ActorContext) -> ScimUser:
    try:
        return ScimUser(
            external_id=payload.external_id,
            actor_id=payload.actor_id,
            user_name=payload.user_name,
            group_id=actor.group_id,
            school_id=actor.school_id,
            role_ids=tuple(payload.role_ids),
            scopes=tuple(payload.scopes),
            active=payload.active,
            provider=payload.provider,
            subject_id=payload.subject_id,
            mfa_required=payload.mfa_required,
        )
    except (ScimError, IdentityError) as exc:
        raise ApiError("INVALID_REQUEST", str(exc), status_code=422) from exc


def _require_persisted(service: ScimProvisioningService) -> None:
    if not service.persisted:
        raise ApiError(
            "SCIM_NOT_CONFIGURED",
            "Directory provisioning is not configured for this deployment yet.",
            status_code=503,
        )


def _run_scim(
    runtime: AuthRuntime,
    actor: ActorContext,
    request_id: str,
    operation: Callable[[], Any],
) -> Any:
    try:
        return operation()
    except PrivilegeViolation as exc:
        runtime.audit_failure(
            event_type="auth.role_denied",
            reason="scim_requires_it_admin",
            request_id=request_id,
            actor=actor,
        )
        raise ApiError(
            "FORBIDDEN",
            "Directory provisioning requires an IT Admin staff session.",
            status_code=403,
        ) from exc
    except TenantViolation as exc:
        runtime.audit_failure(
            event_type="auth.tenant_denied",
            reason="cross_tenant_denied",
            request_id=request_id,
            actor=actor,
        )
        raise ApiError(
            "FORBIDDEN",
            "That request is outside your school or group.",
            status_code=403,
        ) from exc
    except ScimError as exc:
        raise ApiError("INVALID_REQUEST", str(exc), status_code=422) from exc
    except DatabaseError as exc:
        raise ApiError(
            "SERVICE_UNAVAILABLE",
            "Directory provisioning is temporarily unavailable. Try again shortly.",
            status_code=503,
        ) from exc


def build_scim_router(
    runtime: AuthRuntime, service: ScimProvisioningService
) -> APIRouter:
    router = APIRouter(prefix="/api/enterprise/v1/scim/v2", tags=["scim"])

    def _actor(request: Request) -> ActorContext:
        actor = current_actor(request)
        if actor is None:
            raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
        return actor

    @router.post("/Users")
    def create_user(payload: ScimUserRequest, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        user = _to_scim_user(payload, actor)
        created = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.upsert_user(actor, user),
        )
        return _user_dict(created)

    @router.get("/Users")
    def list_users(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        users = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.list_users(
                actor, group_id=actor.group_id, school_id=actor.school_id
            ),
        )
        return {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"],
            "totalResults": len(users),
            "Resources": [_user_dict(user) for user in users],
        }

    @router.get("/Users/{external_id}")
    def get_user(external_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        user = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.get_user(
                actor,
                group_id=actor.group_id,
                school_id=actor.school_id,
                external_id=external_id,
            ),
        )
        return _user_dict(user)

    @router.put("/Users/{external_id}")
    def update_user(
        external_id: str, payload: ScimUserRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        if payload.external_id != external_id:
            raise ApiError(
                "INVALID_REQUEST",
                "The user identifier in the body does not match the request.",
                status_code=400,
            )
        user = _to_scim_user(payload, actor)
        updated = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.upsert_user(actor, user),
        )
        return _user_dict(updated)

    @router.delete("/Users/{external_id}")
    def deactivate_user(external_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        updated = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.deactivate_user(
                actor,
                group_id=actor.group_id,
                school_id=actor.school_id,
                external_id=external_id,
            ),
        )
        return _user_dict(updated)

    @router.post("/Users/{external_id}/revoke")
    def revoke_user(external_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_persisted(service)
        updated = _run_scim(
            runtime,
            actor,
            _request_id(request),
            lambda: service.revoke_user(
                actor,
                group_id=actor.group_id,
                school_id=actor.school_id,
                external_id=external_id,
            ),
        )
        return _user_dict(updated)

    return router
