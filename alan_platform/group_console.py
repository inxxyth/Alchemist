"""Phase 3 P3.1 group console and multi-school tenancy contracts.

Every read and write is scoped to the authenticated group and to a school the
actor owns or has been explicitly delegated.  Group-level views are aggregate
only and suppress small cells so no individual student or staff member can be
re-identified.  Group policy, skills and benchmarks are never copied into a
school's data plane.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, TenantViolation, ensure_tenant
from gate.audit import AuditLog

DEFAULT_SMALL_CELL_THRESHOLD = 5
MAX_DELEGATION_DAYS = 90
GROUP_ADMIN_ROLES = ("group_director", "it_admin")
SCHOOL_CONFIG_ROLES = ("principal", "group_director", "it_admin")
DELEGATABLE_PERMISSIONS = frozenset(
    {
        "group_aggregate",
        "school_config_read",
        "school_config_write",
        "delegated_admin",
        "operations_read",
    }
)
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_ALLOWED_LOCALES = frozenset({"en", "ar"})


class GroupConsoleError(ValueError):
    """Invalid group console configuration or request."""

    def __init__(self, message: str, *, code: str = "GROUP_CONSOLE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: datetime, field: str = "time") -> datetime:
    if ts.tzinfo is None:
        raise GroupConsoleError(f"{field} must be timezone-aware", code="CONFIG_ERROR")
    return ts


@dataclass(frozen=True)
class SchoolConfig:
    group_id: str
    school_id: str
    rhythm: Mapping[str, Any]
    curfew_start: str
    curfew_end: str
    locale: str
    retention_days: int
    monthly_budget_usd: float
    push_budget_per_role_day: int
    updated_by: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "rhythm": dict(self.rhythm),
            "curfew_start": self.curfew_start,
            "curfew_end": self.curfew_end,
            "locale": self.locale,
            "retention_days": self.retention_days,
            "monthly_budget_usd": self.monthly_budget_usd,
            "push_budget_per_role_day": self.push_budget_per_role_day,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at,
        }


def _validate_school_config(
    *,
    group_id: str,
    school_id: str,
    rhythm: Mapping[str, Any],
    curfew_start: str,
    curfew_end: str,
    locale: str,
    retention_days: int,
    monthly_budget_usd: float,
    push_budget_per_role_day: int,
) -> None:
    if not group_id.strip() or not school_id.strip():
        raise GroupConsoleError("group_id and school_id are required", code="INVALID_INPUT")
    if not _TIME_RE.match(curfew_start) or not _TIME_RE.match(curfew_end):
        raise GroupConsoleError("curfew times must use HH:MM", code="INVALID_INPUT")
    if curfew_start == curfew_end:
        raise GroupConsoleError("curfew window cannot be empty", code="INVALID_INPUT")
    if locale not in _ALLOWED_LOCALES:
        raise GroupConsoleError(f"unsupported school locale: {locale}", code="INVALID_INPUT")
    if not isinstance(retention_days, int) or isinstance(retention_days, bool):
        raise GroupConsoleError("retention_days must be an integer", code="INVALID_INPUT")
    if not 30 <= retention_days <= 3650:
        raise GroupConsoleError("retention_days must be between 30 and 3650", code="INVALID_INPUT")
    if (
        not isinstance(monthly_budget_usd, (int, float))
        or isinstance(monthly_budget_usd, bool)
        or monthly_budget_usd < 0
    ):
        raise GroupConsoleError("monthly_budget_usd must be non-negative", code="INVALID_INPUT")
    if (
        not isinstance(push_budget_per_role_day, int)
        or isinstance(push_budget_per_role_day, bool)
        or push_budget_per_role_day < 0
    ):
        raise GroupConsoleError(
            "push_budget_per_role_day must be a non-negative integer",
            code="INVALID_INPUT",
        )
    if not isinstance(rhythm, Mapping):
        raise GroupConsoleError("rhythm must be a mapping", code="INVALID_INPUT")


@dataclass(frozen=True)
class DelegatedAdminGrant:
    grant_id: str
    group_id: str
    actor_id: str
    school_ids: tuple[str, ...]
    permissions: tuple[str, ...]
    granted_by: str
    granted_at: str
    expires_at: str
    reason: str
    revoked_at: Optional[str] = None
    revoked_by: Optional[str] = None

    def active_for(self, now: datetime) -> bool:
        if self.revoked_at is not None:
            return False
        return (
            datetime.fromisoformat(self.granted_at) <= now < datetime.fromisoformat(self.expires_at)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "group_id": self.group_id,
            "actor_id": self.actor_id,
            "school_ids": list(self.school_ids),
            "permissions": list(self.permissions),
            "granted_by": self.granted_by,
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
            "reason": self.reason,
            "revoked_at": self.revoked_at,
            "revoked_by": self.revoked_by,
        }


class GroupConsoleService:
    """Group registry, per-school configuration and delegated administration."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._schools: dict[tuple[str, str], str] = {}
        self._configs: dict[tuple[str, str], SchoolConfig] = {}
        self._grants: dict[str, DelegatedAdminGrant] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        return _aware(now if now is not None else self._clock())

    @staticmethod
    def _is_group_admin(actor: ActorContext) -> bool:
        return actor.actor_type == "staff" and actor.has_role(*GROUP_ADMIN_ROLES)

    def register_school(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        name: str,
        now: Optional[datetime] = None,
    ) -> None:
        ts = self._now(now)
        if actor.actor_type != "staff" or not actor.has_role("group_director"):
            raise GroupConsoleError(
                "only a group director can register a school", code="AUTHORIZATION_DENIED"
            )
        if not school_id.strip() or not name.strip():
            raise GroupConsoleError("school_id and name are required", code="INVALID_INPUT")
        key = (actor.group_id, school_id)
        if key in self._schools:
            raise GroupConsoleError("school already registered", code="ALREADY_EXISTS")
        self._schools[key] = name.strip()
        self._audit.append(
            group_id=actor.group_id,
            school_id=school_id,
            actor_id=actor.actor_id,
            event_type="group.school_registered",
            subject_id=school_id,
            payload={"name": name.strip()},
            occurred_at=ts,
        )

    def schools(self, actor: ActorContext) -> tuple[str, ...]:
        return tuple(
            sorted(sid for (gid, sid) in self._schools if gid == actor.group_id)
        )

    def _require_school(self, group_id: str, school_id: str) -> None:
        if (group_id, school_id) not in self._schools:
            raise GroupConsoleError(
                "school does not belong to the authenticated group", code="UNKNOWN_SCHOOL"
            )

    def _active_grants(self, actor: ActorContext, ts: datetime) -> tuple[DelegatedAdminGrant, ...]:
        return tuple(
            grant
            for grant in sorted(self._grants.values(), key=lambda item: item.grant_id)
            if grant.group_id == actor.group_id
            and grant.actor_id == actor.actor_id
            and grant.active_for(ts)
        )

    def _permissions_for_school(
        self, actor: ActorContext, school_id: str, ts: datetime
    ) -> set[str]:
        perms: set[str] = set()
        if actor.school_id == school_id:
            perms.update({"school_config_read", "operations_read"})
        for grant in self._active_grants(actor, ts):
            if school_id in grant.school_ids:
                perms.update(grant.permissions)
        return perms

    def _require_school_permission(
        self, actor: ActorContext, school_id: str, permission: str, ts: datetime
    ) -> None:
        if actor.group_id == "" or actor.school_id == "":
            raise GroupConsoleError("authenticated context missing tenant", code="AUTHORIZATION_DENIED")
        if actor.actor_type != "staff":
            raise GroupConsoleError("group console requires a staff session", code="AUTHORIZATION_DENIED")
        if (actor.group_id, school_id) not in self._schools:
            # Never reveal whether the school exists in another group.
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=school_id,
                payload={"operation": "group_console", "permission": permission},
                occurred_at=ts,
            )
            raise TenantViolation("cross-tenant school access denied")
        perms = self._permissions_for_school(actor, school_id, ts)
        if permission not in perms:
            raise GroupConsoleError(
                f"missing delegation for {permission} on this school",
                code="AUTHORIZATION_DENIED",
            )

    def delegate_admin(
        self,
        actor: ActorContext,
        *,
        target_actor_id: str,
        school_ids: Sequence[str],
        permissions: Sequence[str],
        expires_at: datetime,
        reason: str,
        now: Optional[datetime] = None,
    ) -> DelegatedAdminGrant:
        ts = self._now(now)
        if not actor.has_role("group_director"):
            raise GroupConsoleError(
                "only a group director can delegate administration",
                code="AUTHORIZATION_DENIED",
            )
        if not target_actor_id.strip() or not reason.strip():
            raise GroupConsoleError("target and reason are required", code="INVALID_INPUT")
        _aware(expires_at, "expires_at")
        if expires_at <= ts:
            raise GroupConsoleError("delegation must expire in the future", code="INVALID_INPUT")
        if expires_at > ts + timedelta(days=MAX_DELEGATION_DAYS):
            raise GroupConsoleError(
                f"delegation cannot exceed {MAX_DELEGATION_DAYS} days", code="INVALID_INPUT"
            )
        normalized_schools = tuple(sorted(set(str(s) for s in school_ids)))
        if not normalized_schools:
            raise GroupConsoleError("at least one school is required", code="INVALID_INPUT")
        for school_id in normalized_schools:
            if (actor.group_id, school_id) not in self._schools:
                raise TenantViolation("cannot delegate access to a school outside the group")
        normalized_perms = tuple(sorted(set(str(p) for p in permissions)))
        if not normalized_perms:
            raise GroupConsoleError("at least one permission is required", code="INVALID_INPUT")
        unknown = set(normalized_perms) - DELEGATABLE_PERMISSIONS
        if unknown:
            raise GroupConsoleError(
                f"unrecognised delegation permission: {sorted(unknown)}",
                code="INVALID_INPUT",
            )
        self._counter += 1
        grant = DelegatedAdminGrant(
            grant_id=f"grant_{self._counter:05d}",
            group_id=actor.group_id,
            actor_id=target_actor_id,
            school_ids=normalized_schools,
            permissions=normalized_perms,
            granted_by=actor.actor_id,
            granted_at=ts.isoformat(),
            expires_at=expires_at.isoformat(),
            reason=reason.strip(),
        )
        self._grants[grant.grant_id] = grant
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="group.admin_delegated",
            subject_id=grant.grant_id,
            payload={
                "target_actor_id": target_actor_id,
                "school_ids": list(normalized_schools),
                "permissions": list(normalized_perms),
                "expires_at": expires_at.isoformat(),
                "reason": reason.strip(),
            },
            occurred_at=ts,
        )
        return grant

    def revoke_delegation(
        self,
        actor: ActorContext,
        *,
        grant_id: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> DelegatedAdminGrant:
        ts = self._now(now)
        if not actor.has_role("group_director"):
            raise GroupConsoleError(
                "only a group director can revoke a delegation",
                code="AUTHORIZATION_DENIED",
            )
        grant = self._grants.get(grant_id)
        if grant is None or grant.group_id != actor.group_id:
            raise GroupConsoleError("delegation not found", code="NOT_FOUND")
        if grant.revoked_at is not None:
            return grant
        updated = DelegatedAdminGrant(
            **{
                **grant.to_dict(),
                "school_ids": tuple(grant.school_ids),
                "permissions": tuple(grant.permissions),
                "revoked_at": ts.isoformat(),
                "revoked_by": actor.actor_id,
            }
        )
        self._grants[grant_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="group.delegation_revoked",
            subject_id=grant_id,
            payload={"reason": reason.strip()},
            occurred_at=ts,
        )
        return updated

    def list_delegations(self, actor: ActorContext) -> tuple[DelegatedAdminGrant, ...]:
        if actor.actor_type != "staff":
            raise GroupConsoleError("group console requires a staff session", code="AUTHORIZATION_DENIED")
        return tuple(
            grant
            for grant in sorted(self._grants.values(), key=lambda g: g.grant_id)
            if grant.group_id == actor.group_id
            and (
                actor.has_role("group_director")
                or grant.actor_id == actor.actor_id
            )
        )

    def visible_schools(self, actor: ActorContext, *, now: Optional[datetime] = None) -> tuple[str, ...]:
        ts = self._now(now)
        if actor.actor_type != "staff":
            return ()
        visible = {actor.school_id}
        for grant in self._active_grants(actor, ts):
            visible.update(sid for sid in grant.school_ids if sid in grant.school_ids)
        return tuple(
            sorted(
                sid
                for sid in visible
                if (actor.group_id, sid) in self._schools
            )
        )

    def set_school_config(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        rhythm: Mapping[str, Any],
        curfew_start: str = "20:00",
        curfew_end: str = "07:00",
        locale: str = "en",
        retention_days: int = 365,
        monthly_budget_usd: float = 500.0,
        push_budget_per_role_day: int = 3,
        now: Optional[datetime] = None,
    ) -> SchoolConfig:
        ts = self._now(now)
        _validate_school_config(
            group_id=actor.group_id,
            school_id=school_id,
            rhythm=rhythm,
            curfew_start=curfew_start,
            curfew_end=curfew_end,
            locale=locale,
            retention_days=retention_days,
            monthly_budget_usd=float(monthly_budget_usd),
            push_budget_per_role_day=push_budget_per_role_day,
        )
        # Principals configure only their own school; delegates need explicit permission.
        allowed = False
        if actor.has_role("principal") and actor.school_id == school_id:
            allowed = True
        elif actor.has_role(*GROUP_ADMIN_ROLES):
            try:
                self._require_school_permission(actor, school_id, "school_config_write", ts)
                allowed = True
            except (GroupConsoleError, TenantViolation):
                if actor.has_role("group_director") and (actor.group_id, school_id) in self._schools:
                    allowed = True
                else:
                    raise
        elif not actor.has_role("principal"):
            self._require_school_permission(actor, school_id, "school_config_write", ts)
            allowed = True
        if not allowed:
            raise GroupConsoleError(
                "not authorised to change this school's configuration",
                code="AUTHORIZATION_DENIED",
            )
        if (actor.group_id, school_id) not in self._schools:
            raise TenantViolation("school is outside the authenticated group")
        config = SchoolConfig(
            group_id=actor.group_id,
            school_id=school_id,
            rhythm=dict(rhythm),
            curfew_start=curfew_start,
            curfew_end=curfew_end,
            locale=locale,
            retention_days=retention_days,
            monthly_budget_usd=float(monthly_budget_usd),
            push_budget_per_role_day=push_budget_per_role_day,
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._configs[(actor.group_id, school_id)] = config
        self._audit.append(
            group_id=actor.group_id,
            school_id=school_id,
            actor_id=actor.actor_id,
            event_type="group.school_config_updated",
            subject_id=school_id,
            payload={
                "curfew_start": curfew_start,
                "curfew_end": curfew_end,
                "locale": locale,
                "retention_days": retention_days,
                "monthly_budget_usd": float(monthly_budget_usd),
                "push_budget_per_role_day": push_budget_per_role_day,
                "rhythm_keys": sorted(str(k) for k in rhythm),
            },
            occurred_at=ts,
        )
        return config

    def school_config(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        now: Optional[datetime] = None,
    ) -> SchoolConfig:
        ts = self._now(now)
        if not actor.has_role(*GROUP_ADMIN_ROLES) and not actor.has_role("principal") and not actor.has_role("dpo"):
            self._require_school_permission(actor, school_id, "school_config_read", ts)
        elif (actor.group_id, school_id) not in self._schools:
            raise TenantViolation("school is outside the authenticated group")
        elif actor.school_id != school_id and not actor.has_role("group_director"):
            self._require_school_permission(actor, school_id, "school_config_read", ts)
        key = (actor.group_id, school_id)
        if key not in self._schools:
            raise TenantViolation("school is outside the authenticated group")
        existing = self._configs.get(key)
        if existing is not None:
            return existing
        return SchoolConfig(
            group_id=actor.group_id,
            school_id=school_id,
            rhythm={},
            curfew_start="20:00",
            curfew_end="07:00",
            locale="en",
            retention_days=365,
            monthly_budget_usd=500.0,
            push_budget_per_role_day=3,
            updated_by="system-default",
            updated_at=ts.isoformat(),
        )


class GroupBenchmarkService:
    """Aggregate-only cross-school benchmarks with small-cell suppression."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        console: GroupConsoleService,
        threshold: int = DEFAULT_SMALL_CELL_THRESHOLD,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if threshold < 1:
            raise GroupConsoleError("small-cell threshold must be at least 1", code="CONFIG_ERROR")
        self._audit = audit
        self._console = console
        self.threshold = threshold
        self._clock = clock
        self._metrics: dict[tuple[str, str, str], float] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        return _aware(now if now is not None else self._clock())

    def export_metrics(self) -> list[dict[str, Any]]:
        return [
            {"group_id": group_id, "school_id": school_id, "metric": metric, "value": float(value)}
            for (group_id, school_id, metric), value in sorted(self._metrics.items())
        ]

    def import_metrics(self, rows: Sequence[Mapping[str, Any]]) -> int:
        restored: dict[tuple[str, str, str], float] = {}
        for raw in rows:
            if not isinstance(raw, Mapping):
                raise GroupConsoleError("persisted benchmark metric is malformed", code="INVALID_INPUT")
            try:
                key = (str(raw["group_id"]), str(raw["school_id"]), str(raw["metric"]))
                value = float(raw["value"])
            except (KeyError, TypeError, ValueError) as exc:
                raise GroupConsoleError("persisted benchmark metric is invalid", code="INVALID_INPUT") from exc
            if value < 0:
                raise GroupConsoleError("persisted benchmark value must be non-negative", code="INVALID_INPUT")
            restored[key] = value
        self._metrics.update(restored)
        return len(restored)

    def record_school_metric(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        metric: str,
        value: float,
        now: Optional[datetime] = None,
    ) -> None:
        ts = self._now(now)
        ensure_tenant(actor, group_id=actor.group_id, school_id=actor.school_id)
        self._console._require_school(actor.group_id, school_id)
        if actor.school_id != school_id and not actor.has_role("group_director"):
            raise TenantViolation("school metric write outside authenticated school")
        if not metric.strip() or "." in metric:
            raise GroupConsoleError(
                "metric names must be simple identifiers (no free-text PII)",
                code="INVALID_INPUT",
            )
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise GroupConsoleError("metric value must be a non-negative number", code="INVALID_INPUT")
        self._metrics[(actor.group_id, school_id, metric)] = float(value)
        self._audit.append(
            group_id=actor.group_id,
            school_id=school_id,
            actor_id=actor.actor_id,
            event_type="group.metric_recorded",
            subject_id=metric,
            payload={"metric": metric},
            occurred_at=ts,
        )

    def _authorized_schools(
        self,
        actor: ActorContext,
        requested: Optional[Sequence[str]],
        ts: datetime,
    ) -> tuple[str, ...]:
        if actor.actor_type != "staff":
            raise GroupConsoleError("aggregate views require a staff session", code="AUTHORIZATION_DENIED")
        if actor.has_role("group_director"):
            allowed = set(self._console.visible_schools(actor, now=ts))
        else:
            allowed = set()
        for school_id in self._console.visible_schools(actor, now=ts):
            perms = self._console._permissions_for_school(actor, school_id, ts)
            if "group_aggregate" in perms or "operations_read" in perms:
                allowed.add(school_id)
        if not allowed:
            raise GroupConsoleError(
                "no schools are assigned for aggregate access", code="AUTHORIZATION_DENIED"
            )
        if requested is not None:
            wanted = {str(s) for s in requested}
            outside = wanted - allowed
            if outside:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="tenant.cross_denied",
                    subject_id="group_benchmark",
                    payload={"operation": "benchmark", "requested_count": len(outside)},
                    occurred_at=ts,
                )
                raise TenantViolation("benchmark requested schools outside assignment")
            return tuple(sorted(wanted))
        return tuple(sorted(allowed))

    def aggregate(
        self,
        actor: ActorContext,
        *,
        metrics: Optional[Sequence[str]] = None,
        school_ids: Optional[Sequence[str]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        schools = self._authorized_schools(actor, school_ids, ts)
        names = sorted(
            metrics
            if metrics is not None
            else {
                metric
                for (gid, _sid, metric) in self._metrics
                if gid == actor.group_id
            }
        )
        if not names:
            raise GroupConsoleError("no aggregate metrics available", code="NO_EVIDENCE")
        result: dict[str, Any] = {
            "generated_at": ts.isoformat(),
            "group_id": actor.group_id,
            "threshold": self.threshold,
            "school_count": len(schools),
            "metrics": {},
            "aggregate_only": True,
            "no_reidentification": True,
        }
        suppressed_total = 0
        for metric in names:
            cells: list[dict[str, Any]] = []
            raw: list[tuple[str, Optional[float]]] = []
            for school_id in schools:
                value = self._metrics.get((actor.group_id, school_id, metric))
                raw.append((school_id, value))
            small = [
                (sid, val)
                for sid, val in raw
                if val is not None and val < self.threshold
            ]
            # Complementary suppression when exactly one small cell would be
            # recoverable from a visible total.
            complementary: set[str] = set()
            visible_values = [
                (sid, val) for sid, val in raw if val is not None and val >= self.threshold
            ]
            if len(small) == 1 and visible_values:
                smallest_visible = min(visible_values, key=lambda item: (item[1], item[0]))
                complementary.add(smallest_visible[0])
            any_suppressed = False
            for sid, val in raw:
                if val is None:
                    cells.append({"school_id": sid, "value": None, "suppressed": False, "missing": True})
                    continue
                is_suppressed = val < self.threshold or sid in complementary
                if is_suppressed:
                    any_suppressed = True
                    suppressed_total += 1
                    cells.append({"school_id": sid, "value": None, "suppressed": True})
                else:
                    cells.append({"school_id": sid, "value": val, "suppressed": False})
            total: Optional[float]
            if len(small) == 1 and not visible_values:
                total = None
            elif any_suppressed and len(
                [c for c in cells if c.get("suppressed")]
            ) < 2 and len(small) == 1:
                total = None
            else:
                present = [val for _sid, val in raw if val is not None]
                total = round(sum(present), 6) if present else None
            result["metrics"][metric] = {
                "cells": cells,
                "group_total": total,
                "suppressed_cells": sum(1 for c in cells if c.get("suppressed")),
            }
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="group.benchmark_viewed",
            subject_id="group_benchmark",
            payload={
                "metrics": names,
                "school_count": len(schools),
                "suppressed_cells": suppressed_total,
            },
            occurred_at=ts,
        )
        return result


class GroupSsoService:
    """Group-scoped SSO session selection into one assigned school."""

    def __init__(self, *, console: GroupConsoleService) -> None:
        self._console = console

    def select_school(
        self,
        claims: Any,
        *,
        school_id: str,
        now: Optional[datetime] = None,
    ) -> ActorContext:
        group_id = str(getattr(claims, "group_id", ""))
        if not group_id or (group_id, school_id) not in self._console._schools:
            raise GroupConsoleError(
                "school is not part of the authenticated group", code="AUTHORIZATION_DENIED"
            )
        scopes = tuple(str(scope) for scope in getattr(claims, "scopes", ()))
        roles = tuple(str(role) for role in getattr(claims, "role_ids", ()))
        has_group_scope = f"group:{group_id}" in scopes
        same_school = str(getattr(claims, "school_id", "")) == school_id
        if not same_school:
            if not has_group_scope or "group_director" not in roles:
                raise GroupConsoleError(
                    "group SSO requires a group-scoped director assertion for another school",
                    code="AUTHORIZATION_DENIED",
                )
            ts = now if now is not None else self._console._clock()
            _aware(ts)
            actor_probe = ActorContext(
                actor_id=str(getattr(claims, "actor_id", "")),
                actor_type="staff",
                role_ids=roles,
                group_id=group_id,
                school_id=str(getattr(claims, "school_id", "")) or school_id,
                scopes=(f"school:{getattr(claims, 'school_id', '') or school_id}",),
                session_id="group-sso-probe",
            )
            assigned = any(
                school_id in grant.school_ids
                for grant in self._console._active_grants(actor_probe, ts)
            )
            if not assigned:
                raise GroupConsoleError(
                    "director is not assigned to this school", code="AUTHORIZATION_DENIED"
                )
        elif not has_group_scope and f"school:{school_id}" not in scopes:
            raise GroupConsoleError(
                "assertion does not cover the requested school", code="AUTHORIZATION_DENIED"
            )
        if getattr(claims, "mfa_verified", False) is not True:
            raise GroupConsoleError("group SSO requires MFA", code="AUTHORIZATION_DENIED")
        return ActorContext(
            actor_id=str(getattr(claims, "actor_id", "")),
            actor_type="staff",
            role_ids=roles,
            group_id=group_id,
            school_id=school_id,
            scopes=(f"school:{school_id}",),
            session_id=f"group-sso-{getattr(claims, 'subject_id', 'unknown')}-{school_id}",
            locale=str(getattr(claims, "locale", "en")),
            timezone=str(getattr(claims, "timezone", "Asia/Dubai")),
        )
