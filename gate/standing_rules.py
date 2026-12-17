"""P2.5 standing-rule admin: explicit, scoped, time-bound, revocable, audited.

Standing rules are limited to internal reversible actions only and can never
bypass Gate approval for external sends, record writes, high-stakes or admin
actions.  Every create/revoke/apply/deny is audited and tenant-scoped.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional
from zoneinfo import ZoneInfo

from alan_platform.tenancy import ActorContext, TenantViolation
from gate.action_classifier import (
    HIGH_STAKES_ACTION_TYPES,
    ActionClass,
    RequestOrigin,
    check_matches_request,
    ActionProposal,
)

ALLOWED_STANDING_CLASSES = frozenset(
    {ActionClass.DRAFT_INTERNAL, ActionClass.INTERNAL_WRITE}
)
MAX_RULE_DAYS = 90


class StandingRuleError(ValueError):
    """Invalid standing rule configuration or state."""


@dataclass(frozen=True)
class StandingRule:
    rule_id: str
    group_id: str
    school_id: str
    action_type: str
    action_class: ActionClass
    destination: str
    scope_note: str
    max_uses_per_day: int
    created_by: str
    created_at: str
    valid_from: str
    expires_at: str
    reason: str
    revoked_at: Optional[str] = None
    revoked_by: Optional[str] = None
    revoke_reason: str = ""
    second_approver: Optional[str] = None

    def active_for(self, now: datetime) -> tuple[bool, str]:
        if self.revoked_at is not None:
            return False, "RULE_REVOKED"
        if now < datetime.fromisoformat(self.valid_from):
            return False, "RULE_NOT_YET_ACTIVE"
        if now >= datetime.fromisoformat(self.expires_at):
            return False, "RULE_EXPIRED"
        return True, "ACTIVE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "action_type": self.action_type,
            "action_class": self.action_class.value,
            "destination": self.destination,
            "scope_note": self.scope_note,
            "max_uses_per_day": self.max_uses_per_day,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "valid_from": self.valid_from,
            "expires_at": self.expires_at,
            "reason": self.reason,
            "revoked_at": self.revoked_at,
            "revoked_by": self.revoked_by,
            "revoke_reason": self.revoke_reason,
            "second_approver": self.second_approver,
        }


@dataclass(frozen=True)
class StandingRuleDecision:
    allowed: bool
    code: str
    reason: str
    rule_id: str
    action_type: str
    action_class: str
    destination: str
    approval_required: bool
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "rule_id": self.rule_id,
            "action_type": self.action_type,
            "action_class": self.action_class,
            "destination": self.destination,
            "approval_required": self.approval_required,
            "at": self.at,
        }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StandingRuleService:
    """Admin and authorizer for bounded internal-reversible standing rules."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._rules: dict[str, StandingRule] = {}
        self._counter = 0
        self._daily_uses: dict[tuple[str, str], int] = {}

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise StandingRuleError("standing rule clock must be timezone-aware")
        return ts

    def _require_admin(self, actor: ActorContext, action: str) -> None:
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids for r in ("principal", "it_admin")
        ):
            raise PermissionError(
                f"{action} requires principal or IT admin authority"
            )

    def _tenant_rule(
        self, actor: ActorContext, rule_id: str, *, ts: datetime
    ) -> StandingRule:
        rule = self._rules.get(rule_id)
        if rule is None:
            raise KeyError(f"unknown standing rule: {rule_id}")
        if rule.group_id != actor.group_id or rule.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=rule_id,
                payload={"why": "standing rule cross-tenant access"},
                occurred_at=ts,
            )
            raise TenantViolation("standing rule belongs to another tenant")
        return rule

    def create_rule(
        self,
        actor: ActorContext,
        *,
        action_type: str,
        action_class: ActionClass | str,
        destination: str,
        expires_at: datetime,
        reason: str,
        scope_note: str = "",
        max_uses_per_day: int = 10,
        second_actor: Optional[ActorContext] = None,
        now: Optional[datetime] = None,
    ) -> StandingRule:
        ts = self._now(now)
        self._require_admin(actor, "standing rule creation")
        if not action_type.strip() or not destination.strip():
            raise StandingRuleError("action_type and destination are required")
        if not reason.strip():
            raise StandingRuleError("standing rule requires a reason")
        if action_type in HIGH_STAKES_ACTION_TYPES:
            raise StandingRuleError(
                "high-stakes actions can never be covered by standing rules"
            )
        try:
            resolved_class = (
                action_class
                if isinstance(action_class, ActionClass)
                else ActionClass(action_class)
            )
        except ValueError as exc:
            raise StandingRuleError(f"unknown action class: {action_class!r}") from exc
        if resolved_class not in ALLOWED_STANDING_CLASSES:
            raise StandingRuleError(
                "standing rules are limited to internal reversible actions "
                "(DRAFT_INTERNAL or INTERNAL_WRITE)"
            )
        if expires_at.tzinfo is None:
            raise StandingRuleError("expires_at must be timezone-aware")
        if expires_at <= ts:
            raise StandingRuleError("expires_at must be in the future")
        if expires_at - ts > timedelta(days=MAX_RULE_DAYS):
            raise StandingRuleError(
                f"standing rules are time-bound to at most {MAX_RULE_DAYS} days"
            )
        if (
            not isinstance(max_uses_per_day, int)
            or isinstance(max_uses_per_day, bool)
            or not 1 <= max_uses_per_day <= 100
        ):
            raise StandingRuleError("max_uses_per_day must be an integer 1-100")
        second_approver: Optional[str] = None
        if second_actor is not None:
            if (
                second_actor.actor_type != "staff"
                or second_actor.group_id != actor.group_id
                or second_actor.school_id != actor.school_id
                or second_actor.actor_id == actor.actor_id
                or not any(
                    r in second_actor.role_ids for r in ("principal", "it_admin")
                )
            ):
                raise StandingRuleError(
                    "second approver must be a distinct authorised human in the same tenant"
                )
            second_approver = second_actor.actor_id
        # Ensure the independent classifier agrees this is an internal reversible action.
        decision = check_matches_request(
            ActionProposal(
                action_type=action_type,
                action_class=resolved_class,
                autonomy_level=__import__(
                    "gate.action_classifier", fromlist=["AutonomyLevel"]
                ).AutonomyLevel.L2,
                destination=destination,
                recipients=(),
            ),
            __import__(
                "gate.action_classifier", fromlist=["RequestRecord"]
            ).RequestRecord(
                origin=RequestOrigin.STANDING_RULE,
                action_type=action_type,
                destination=destination,
                recipients=(),
                actor_id=actor.actor_id,
            ),
        )
        if not decision.allowed:
            raise StandingRuleError(
                "action classifier refused standing rule coverage: "
                + decision.reason
            )
        self._counter += 1
        rule_id = f"rule_{self._counter:06d}"
        rule = StandingRule(
            rule_id=rule_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            action_type=action_type.strip(),
            action_class=resolved_class,
            destination=destination.strip(),
            scope_note=scope_note.strip(),
            max_uses_per_day=max_uses_per_day,
            created_by=actor.actor_id,
            created_at=ts.isoformat(),
            valid_from=ts.isoformat(),
            expires_at=expires_at.isoformat(),
            reason=reason.strip(),
            second_approver=second_approver,
        )
        self._rules[rule_id] = rule
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="standing_rule.created",
            subject_id=rule_id,
            payload={
                **rule.to_dict(),
                "action_class": resolved_class.value,
            },
            occurred_at=ts,
        )
        return rule

    def get_rule(
        self, actor: ActorContext, rule_id: str, *, now: Optional[datetime] = None
    ) -> StandingRule:
        return self._tenant_rule(actor, rule_id, ts=self._now(now))

    def list_rules(self, actor: ActorContext) -> tuple[StandingRule, ...]:
        return tuple(
            rule
            for rule_id, rule in sorted(self._rules.items())
            if rule.group_id == actor.group_id and rule.school_id == actor.school_id
        )

    def revoke_rule(
        self,
        actor: ActorContext,
        rule_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> StandingRule:
        ts = self._now(now)
        self._require_admin(actor, "standing rule revocation")
        if not reason.strip():
            raise StandingRuleError("revocation requires a reason")
        rule = self._tenant_rule(actor, rule_id, ts=ts)
        if rule.revoked_at is not None:
            raise StandingRuleError("standing rule is already revoked")
        updated = replace(
            rule,
            revoked_at=ts.isoformat(),
            revoked_by=actor.actor_id,
            revoke_reason=reason.strip(),
        )
        self._rules[rule_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="standing_rule.revoked",
            subject_id=rule_id,
            payload={"reason": reason.strip(), "revoked_at": ts.isoformat()},
            occurred_at=ts,
        )
        return updated

    def authorize(
        self,
        actor: ActorContext,
        rule_id: str,
        *,
        action_type: str,
        action_class: ActionClass | str,
        destination: str,
        now: Optional[datetime] = None,
    ) -> StandingRuleDecision:
        ts = self._now(now)
        rule = self._tenant_rule(actor, rule_id, ts=ts)
        resolved_class = (
            action_class
            if isinstance(action_class, ActionClass)
            else ActionClass(action_class)
        )
        local_date = ts.astimezone(ZoneInfo(actor.timezone)).date().isoformat()
        code: Optional[str] = None
        reason = ""
        if action_type in HIGH_STAKES_ACTION_TYPES or resolved_class not in ALLOWED_STANDING_CLASSES:
            code = "STANDING_RULE_LIMIT"
            reason = (
                "standing rules are limited to internal reversible actions; "
                "external sends, record writes, high-stakes and admin actions need Gate approval"
            )
        else:
            active, active_code = rule.active_for(ts)
            if not active:
                code = active_code
                reason = {
                    "RULE_REVOKED": "standing rule has been revoked",
                    "RULE_EXPIRED": "standing rule has expired",
                    "RULE_NOT_YET_ACTIVE": "standing rule is not active yet",
                }.get(active_code, "standing rule is not active")
            elif action_type != rule.action_type:
                code = "RULE_SCOPE_MISMATCH"
                reason = "action type is outside the standing rule scope"
            elif destination != rule.destination:
                code = "RULE_SCOPE_MISMATCH"
                reason = "destination is outside the standing rule scope"
            elif resolved_class != rule.action_class:
                code = "RULE_SCOPE_MISMATCH"
                reason = "action class does not match the standing rule"
            else:
                key = (rule_id, local_date)
                uses = self._daily_uses.get(key, 0)
                if uses >= rule.max_uses_per_day:
                    code = "RULE_RATE_LIMITED"
                    reason = "standing rule daily use limit reached"
                else:
                    self._daily_uses[key] = uses + 1
        allowed = code is None
        decision = StandingRuleDecision(
            allowed=allowed,
            code="ALLOWED" if allowed else (code or "DENIED"),
            reason=reason if not allowed else "internal reversible action covered by standing rule",
            rule_id=rule_id,
            action_type=action_type,
            action_class=resolved_class.value,
            destination=destination,
            approval_required=not allowed,
            at=ts.isoformat(),
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="standing_rule.applied" if allowed else "standing_rule.denied",
            subject_id=rule_id,
            payload={
                "allowed": allowed,
                "code": decision.code,
                "reason": decision.reason,
                "action_type": action_type,
                "action_class": resolved_class.value,
                "destination": destination,
                "local_date": local_date,
            },
            occurred_at=ts,
        )
        return decision

    def report(
        self, actor: ActorContext, *, now: Optional[datetime] = None
    ) -> dict[str, Any]:
        ts = self._now(now)
        local_date = ts.astimezone(ZoneInfo(actor.timezone)).date().isoformat()
        rows = []
        for rule in self.list_rules(actor):
            active, state = rule.active_for(ts)
            rows.append(
                {
                    **rule.to_dict(),
                    "state": "ACTIVE" if active else state,
                    "uses_today": self._daily_uses.get((rule.rule_id, local_date), 0),
                }
            )
        return {"generated_at": ts.isoformat(), "rules": rows}
