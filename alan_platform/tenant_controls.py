"""P3.5/P3.7 tenant budgets, rate limits, feature flags and kill switch."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional

from alan_platform.settings import FEATURE_FLAG_NAMES
from alan_platform.tenancy import ActorContext
from gate.audit import AuditLog


class TenantControlsError(ValueError):
    """Tenant control input or authorization failure."""

    def __init__(self, message: str, *, code: str = "TENANT_CONTROLS_ERROR") -> None:
        super().__init__(message)
        self.code = code


class TenantPaused(PermissionError):
    """Tenant kill switch is engaged; operations must fail closed."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"tenant operations are paused: {reason}")
        self.code = "KILL_SWITCH_ENGAGED"


class RateLimitExceeded(PermissionError):
    code = "RATE_LIMITED"


class BudgetExceeded(PermissionError):
    code = "BUDGET_EXCEEDED"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


_ADMIN_ROLES = ("it_admin", "dpo", "principal", "group_director")


@dataclass(frozen=True)
class TenantControlState:
    group_id: str
    school_id: str
    monthly_budget_usd: float
    rate_limit_per_minute: int
    feature_flags: Mapping[str, bool]
    kill_switch: bool
    kill_reason: str
    updated_by: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "monthly_budget_usd": self.monthly_budget_usd,
            "rate_limit_per_minute": self.rate_limit_per_minute,
            "feature_flags": dict(self.feature_flags),
            "kill_switch": self.kill_switch,
            "kill_reason": self.kill_reason,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at,
        }


class TenantControlService:
    """Tenant-scoped operational controls; every mutation is audited."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._states: dict[tuple[str, str], TenantControlState] = {}
        self._requests: dict[tuple[str, str], deque[datetime]] = {}
        self._spend: dict[tuple[str, str], float] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise TenantControlsError("time must be timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _require_admin(actor: ActorContext, action: str) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*_ADMIN_ROLES):
            raise TenantControlsError(
                f"{action} requires an authorised staff admin", code="AUTHORIZATION_DENIED"
            )

    def _key(self, actor: ActorContext) -> tuple[str, str]:
        return (actor.group_id, actor.school_id)

    def _state(self, actor: ActorContext, now: datetime) -> TenantControlState:
        state = self._states.get(self._key(actor))
        if state is not None:
            return state
        return TenantControlState(
            group_id=actor.group_id,
            school_id=actor.school_id,
            monthly_budget_usd=500.0,
            rate_limit_per_minute=120,
            feature_flags={name: False for name in FEATURE_FLAG_NAMES},
            kill_switch=False,
            kill_reason="",
            updated_by="system-default",
            updated_at=now.isoformat(),
        )

    def set_limits(
        self,
        actor: ActorContext,
        *,
        monthly_budget_usd: float,
        rate_limit_per_minute: int,
        now: Optional[datetime] = None,
    ) -> TenantControlState:
        ts = self._now(now)
        self._require_admin(actor, "setting tenant limits")
        if monthly_budget_usd < 0:
            raise TenantControlsError("budget must be non-negative", code="INVALID_INPUT")
        if not isinstance(rate_limit_per_minute, int) or rate_limit_per_minute < 1:
            raise TenantControlsError("rate limit must be a positive integer", code="INVALID_INPUT")
        current = self._state(actor, ts)
        updated = TenantControlState(
            group_id=actor.group_id,
            school_id=actor.school_id,
            monthly_budget_usd=float(monthly_budget_usd),
            rate_limit_per_minute=rate_limit_per_minute,
            feature_flags=current.feature_flags,
            kill_switch=current.kill_switch,
            kill_reason=current.kill_reason,
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._states[self._key(actor)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.limits_updated",
            subject_id="tenant_limits",
            payload={
                "monthly_budget_usd": updated.monthly_budget_usd,
                "rate_limit_per_minute": updated.rate_limit_per_minute,
            },
            occurred_at=ts,
        )
        return updated

    def set_feature_flag(
        self,
        actor: ActorContext,
        *,
        flag: str,
        enabled: bool,
        now: Optional[datetime] = None,
    ) -> TenantControlState:
        ts = self._now(now)
        self._require_admin(actor, "changing a feature flag")
        if flag not in FEATURE_FLAG_NAMES:
            raise TenantControlsError(f"unknown feature flag: {flag}", code="UNKNOWN_FLAG")
        current = self._state(actor, ts)
        flags = dict(current.feature_flags)
        flags[flag] = bool(enabled)
        updated = TenantControlState(
            group_id=actor.group_id,
            school_id=actor.school_id,
            monthly_budget_usd=current.monthly_budget_usd,
            rate_limit_per_minute=current.rate_limit_per_minute,
            feature_flags=flags,
            kill_switch=current.kill_switch,
            kill_reason=current.kill_reason,
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._states[self._key(actor)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.flag_updated",
            subject_id=flag,
            payload={"flag": flag, "enabled": bool(enabled)},
            occurred_at=ts,
        )
        return updated

    def engage_kill_switch(
        self, actor: ActorContext, *, reason: str, now: Optional[datetime] = None
    ) -> TenantControlState:
        ts = self._now(now)
        self._require_admin(actor, "engaging the kill switch")
        if not reason.strip():
            raise TenantControlsError("kill switch requires a reason", code="INVALID_INPUT")
        current = self._state(actor, ts)
        updated = TenantControlState(
            group_id=actor.group_id,
            school_id=actor.school_id,
            monthly_budget_usd=current.monthly_budget_usd,
            rate_limit_per_minute=current.rate_limit_per_minute,
            feature_flags=current.feature_flags,
            kill_switch=True,
            kill_reason=reason.strip(),
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._states[self._key(actor)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.kill_switch_engaged",
            subject_id="tenant",
            payload={"reason": reason.strip()},
            occurred_at=ts,
        )
        return updated

    def release_kill_switch(
        self, actor: ActorContext, *, reason: str, now: Optional[datetime] = None
    ) -> TenantControlState:
        ts = self._now(now)
        self._require_admin(actor, "releasing the kill switch")
        if not reason.strip():
            raise TenantControlsError("release requires a reason", code="INVALID_INPUT")
        current = self._state(actor, ts)
        updated = TenantControlState(
            group_id=actor.group_id,
            school_id=actor.school_id,
            monthly_budget_usd=current.monthly_budget_usd,
            rate_limit_per_minute=current.rate_limit_per_minute,
            feature_flags=current.feature_flags,
            kill_switch=False,
            kill_reason="",
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._states[self._key(actor)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.kill_switch_released",
            subject_id="tenant",
            payload={"reason": reason.strip()},
            occurred_at=ts,
        )
        return updated

    def require_operational(self, actor: ActorContext) -> None:
        state = self._states.get(self._key(actor))
        if state is not None and state.kill_switch:
            raise TenantPaused(state.kill_reason)

    def check_rate(self, actor: ActorContext, *, now: Optional[datetime] = None) -> int:
        ts = self._now(now)
        self.require_operational(actor)
        state = self._state(actor, ts)
        window = self._requests.setdefault(self._key(actor), deque())
        cutoff = ts - timedelta(minutes=1)
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= state.rate_limit_per_minute:
            raise RateLimitExceeded("tenant rate limit exceeded")
        window.append(ts)
        return len(window)

    def charge(self, actor: ActorContext, *, cost_usd: float, now: Optional[datetime] = None) -> float:
        ts = self._now(now)
        self.require_operational(actor)
        if cost_usd < 0:
            raise TenantControlsError("cost must be non-negative", code="INVALID_INPUT")
        state = self._state(actor, ts)
        current = self._spend.get(self._key(actor), 0.0)
        if current + cost_usd > state.monthly_budget_usd:
            raise BudgetExceeded("tenant monthly budget exceeded")
        updated = round(current + cost_usd, 6)
        self._spend[self._key(actor)] = updated
        return updated

    def spend(self, actor: ActorContext) -> float:
        return round(self._spend.get(self._key(actor), 0.0), 6)

    def snapshot(self, actor: ActorContext, *, now: Optional[datetime] = None) -> dict[str, Any]:
        ts = self._now(now)
        state = self._state(actor, ts)
        result = state.to_dict()
        result["current_spend_usd"] = self.spend(actor)
        return result

    def flags(self, actor: ActorContext, *, now: Optional[datetime] = None) -> dict[str, bool]:
        return dict(self._state(actor, self._now(now)).feature_flags)
