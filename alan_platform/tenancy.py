"""Server-injected actor and tenant context.

Tenant values come only from an authenticated session.  Client-, request- and
model-supplied tenant/role fields are rejected rather than trusted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence


class ActorContextError(ValueError):
    """Malformed actor context."""


class TenantViolation(PermissionError):
    """Cross-tenant read/write attempt."""


class PrivilegeViolation(PermissionError):
    """Untrusted attempt to supply or widen identity, role or scope."""


ACTOR_TYPES = ("staff", "service", "auditor", "external_recipient")
PROTECTED_CONTEXT_KEYS = frozenset(
    {"actor_id", "actor_type", "role_ids", "group_id", "school_id", "scopes"}
)


@dataclass(frozen=True)
class BreakGlassGrant:
    """Explicit, time-boxed emergency access grant."""

    reason: str
    granted_by: str
    expires_at: datetime
    mfa_verified: bool
    dpo_notified: bool

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ActorContextError("break-glass requires a reason")
        if not self.granted_by.strip():
            raise ActorContextError("break-glass requires a named granter")
        if self.expires_at.tzinfo is None:
            raise ActorContextError("break-glass expiry must be timezone-aware")

    def active_for(self, now: datetime) -> bool:
        if now.tzinfo is None:
            raise ActorContextError("now must be timezone-aware")
        return (
            self.mfa_verified
            and self.dpo_notified
            and now < self.expires_at
        )


@dataclass(frozen=True)
class ActorContext:
    actor_id: str
    actor_type: str
    role_ids: tuple[str, ...]
    group_id: str
    school_id: str
    scopes: tuple[str, ...]
    session_id: str
    locale: str = "en"
    timezone: str = "Asia/Dubai"
    purpose: str = ""
    break_glass: Optional[BreakGlassGrant] = None

    def __post_init__(self) -> None:
        for name in ("actor_id", "group_id", "school_id", "session_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ActorContextError(f"{name} must be a non-empty string")
        if self.actor_type not in ACTOR_TYPES:
            raise ActorContextError(f"unknown actor_type: {self.actor_type!r}")
        roles = _normalise_str_tuple(self.role_ids, "role_ids")
        scopes = _normalise_str_tuple(self.scopes, "scopes")
        if not roles:
            raise ActorContextError("role_ids must contain at least one role")
        if any(not r.strip() for r in roles):
            raise ActorContextError("role_ids must not contain blanks")
        object.__setattr__(self, "role_ids", roles)
        object.__setattr__(self, "scopes", scopes)
        if not self.locale.strip():
            raise ActorContextError("locale must be non-empty")

    def has_role(self, *roles: str) -> bool:
        return any(role in self.role_ids for role in roles)

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


def _normalise_str_tuple(values: Sequence[str], name: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ActorContextError(f"{name} must be a sequence of strings")
    return tuple(str(v) for v in values)


def ensure_tenant(actor: ActorContext, *, group_id: str, school_id: str) -> None:
    """Fail closed when a record is outside the actor's authenticated tenant."""
    if actor.group_id != group_id or actor.school_id != school_id:
        raise TenantViolation(
            "cross-tenant access denied for authenticated context"
        )


def reject_untrusted_context(supplied: Mapping[str, Any]) -> None:
    """Reject any client/model attempt to supply protected context fields."""
    bad = sorted(k for k in supplied if k in PROTECTED_CONTEXT_KEYS)
    if bad:
        raise PrivilegeViolation(
            "protected context fields cannot be supplied by client or model: "
            + ", ".join(bad)
        )


def assert_service_not_broader(
    service: ActorContext,
    owner: ActorContext,
) -> None:
    """Service identity scopes/roles must be a subset of its owner role."""
    if service.actor_type != "service":
        raise PrivilegeViolation("expected a service identity")
    if service.group_id != owner.group_id or service.school_id != owner.school_id:
        raise PrivilegeViolation("service identity tenant differs from owner")
    if not set(service.role_ids).issubset(set(owner.role_ids)):
        raise PrivilegeViolation("service identity roles exceed owner role")
    if not set(service.scopes).issubset(set(owner.scopes)):
        raise PrivilegeViolation("service identity scopes exceed owner role")
