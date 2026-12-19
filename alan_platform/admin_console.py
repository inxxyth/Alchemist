"""Phase 3 P3.5 admin console projections and Gate-gated admin writes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.compliance import RetentionService
from alan_platform.observability import ObservabilityService
from alan_platform.policy import DOMAIN_DATA_CLASS, ROLE_MATRIX, Domain, evaluate_access
from alan_platform.roi import ROILedger
from alan_platform.tenant_controls import TenantControlService
from alan_platform.tenancy import ActorContext
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalService, ApprovalStatus, GateError
from gate.audit import AuditLog
from gate.outbox import OutboxDispatcher
from gate.standing_rules import StandingRuleService


class AdminConsoleError(ValueError):
    """Admin console authorization or change-application failure."""

    def __init__(self, message: str, *, code: str = "ADMIN_CONSOLE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


ADMIN_CONSOLE_ROLES = (
    "principal",
    "deputy",
    "it_admin",
    "dpo",
    "group_director",
    "auditor",
)
ADMIN_WRITE_ROLES = ("principal", "it_admin", "dpo", "group_director")
ALLOWED_CHANGE_TYPES = frozenset(
    {
        "role_assignment",
        "connector_change",
        "school_config",
        "retention_policy",
        "feature_flag",
        "kill_switch",
    }
)
_FORBIDDEN_PAYLOAD_KEYS = ("secret", "password", "token", "api_key", "credential")


@dataclass(frozen=True)
class AppliedChange:
    change_id: str
    group_id: str
    school_id: str
    change_type: str
    approval_id: str
    applied_by: str
    applied_at: str
    payload_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "change_type": self.change_type,
            "approval_id": self.approval_id,
            "applied_by": self.applied_by,
            "applied_at": self.applied_at,
            "payload_digest": self.payload_digest,
        }


def _reject_secret_fields(payload: Mapping[str, Any]) -> None:
    for key in payload:
        lowered = str(key).lower()
        if any(token in lowered for token in _FORBIDDEN_PAYLOAD_KEYS):
            raise AdminConsoleError(
                "admin payloads must reference env variable names, never secrets",
                code="SECRET_IN_PAYLOAD",
            )


class AdminConsoleService:
    """Tenant-scoped live console projections plus gated admin mutations."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        approvals: ApprovalService,
        controls: TenantControlService,
        observability: Optional[ObservabilityService] = None,
        roi: Optional[ROILedger] = None,
        standing_rules: Optional[StandingRuleService] = None,
        retention: Optional[RetentionService] = None,
        outbox: Optional[OutboxDispatcher] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._controls = controls
        self._observability = observability
        self._roi = roi
        self._standing_rules = standing_rules
        self._retention = retention
        self._outbox = outbox
        self._clock = clock
        self._applied: list[AppliedChange] = []
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise AdminConsoleError("time must be timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _require_viewer(actor: ActorContext) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*ADMIN_CONSOLE_ROLES):
            raise AdminConsoleError(
                "admin console requires a leadership, IT admin, DPO or auditor role",
                code="AUTHORIZATION_DENIED",
            )

    @staticmethod
    def _require_writer(actor: ActorContext) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*ADMIN_WRITE_ROLES):
            raise AdminConsoleError(
                "admin changes require a leadership, IT admin or DPO role",
                code="AUTHORIZATION_DENIED",
            )

    def overview(self, actor: ActorContext, *, now: Optional[datetime] = None) -> dict[str, Any]:
        ts = self._now(now)
        self._require_viewer(actor)
        access_matrix: dict[str, Any] = {
            "roles": sorted(ROLE_MATRIX),
            "domains": {domain.value: DOMAIN_DATA_CLASS[domain] for domain in Domain},
            "evaluated_for_actor": {
                domain.value: evaluate_access(actor, domain, now=ts).allowed
                for domain in Domain
            },
        }
        dashboard: dict[str, Any] = {}
        if self._observability is not None:
            dashboard = self._observability.admin_dashboard(actor)
        connector_health = dashboard.get("connector_health", [])
        error_budgets = dashboard.get("error_budgets", [])
        traces = dashboard.get("traces", {})
        roi_report = None
        if self._roi is not None:
            roi_report = self._roi.monthly_roi_trust_report(actor, ts.year, ts.month)
        retention_policies = (
            [policy.to_dict() for policy in self._retention.policies(actor)]
            if self._retention is not None
            else []
        )
        autonomy = (
            self._standing_rules.report(actor, now=ts)
            if self._standing_rules is not None
            else {"generated_at": ts.isoformat(), "rules": []}
        )
        tenant_events = self._audit.for_tenant(actor.group_id, actor.school_id)
        outbox_records = []
        if self._outbox is not None:
            outbox_records = [record.to_dict() for record in self._outbox.records(actor)]
        controls = self._controls.snapshot(actor, now=ts)
        billing = {
            "plan": "synthetic-pilot",
            "monthly_budget_usd": controls["monthly_budget_usd"],
            "current_spend_usd": controls["current_spend_usd"],
            "billing_integration": "synthetic-not-connected",
        }
        break_glass = [
            event.to_dict()
            for event in tenant_events
            if event.event_type.startswith("security.break_glass")
        ]
        result = {
            "generated_at": ts.isoformat(),
            "access_matrix": access_matrix,
            "autonomy_rules": autonomy,
            "connector_data_health": {
                "connectors": connector_health,
                "error_budgets": error_budgets,
            },
            "retention_consent": {"retention_policies": retention_policies},
            "usage_cost": {
                "traces": {
                    "count": traces.get("count", 0),
                    "total_duration_ms": traces.get("total_duration_ms", 0),
                    "total_cost_usd": traces.get("total_cost_usd", 0),
                },
                "roi": roi_report,
            },
            "billing": billing,
            "audit": {
                "chain_verified": self._audit.verify_chain(
                    group_id=actor.group_id, school_id=actor.school_id
                ),
                "event_count": len(tenant_events),
                "recent": [event.to_dict() for event in tenant_events[-25:]],
            },
            "outbox": outbox_records,
            "break_glass_log": break_glass,
            "feature_flags": controls["feature_flags"],
            "kill_switch": {
                "engaged": controls["kill_switch"],
                "reason": controls["kill_reason"],
            },
            "tenant_limits": {
                "monthly_budget_usd": controls["monthly_budget_usd"],
                "rate_limit_per_minute": controls["rate_limit_per_minute"],
                "current_spend_usd": controls["current_spend_usd"],
            },
            "applied_changes": [change.to_dict() for change in self._applied_for(actor)],
        }
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="admin.console_viewed",
            subject_id="admin_console",
            payload={"sections": sorted(result)},
            occurred_at=ts,
        )
        return result

    def stage_change(
        self,
        actor: ActorContext,
        *,
        change_type: str,
        payload: Mapping[str, Any],
        idempotency_key: str,
        recommendation: str = "",
        now: Optional[datetime] = None,
    ) -> Any:
        ts = self._now(now)
        self._require_writer(actor)
        if change_type not in ALLOWED_CHANGE_TYPES:
            raise AdminConsoleError(f"unknown admin change type: {change_type}", code="INVALID_INPUT")
        if not isinstance(payload, Mapping):
            raise AdminConsoleError("payload must be a mapping", code="INVALID_INPUT")
        _reject_secret_fields(payload)
        try:
            return self._approvals.stage(
                actor,
                action_type="admin_change",
                action_class=ActionClass.ADMIN,
                autonomy_level=AutonomyLevel.L5,
                payload={
                    "change_type": change_type,
                    "payload": dict(payload),
                },
                destination="internal:admin_console",
                recipients=(),
                idempotency_key=idempotency_key,
                expires_at=ts.replace(microsecond=0) + timedelta(hours=8),
                recommendation=recommendation or f"Apply admin change: {change_type}",
                now=ts,
            )
        except GateError as exc:
            raise AdminConsoleError(str(exc), code=exc.code) from exc

    def apply_change(
        self,
        actor: ActorContext,
        *,
        approval_id: str,
        now: Optional[datetime] = None,
    ) -> AppliedChange:
        ts = self._now(now)
        self._require_writer(actor)
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise AdminConsoleError(str(exc), code=exc.code) from exc
        if approval.action_type != "admin_change":
            raise AdminConsoleError("approval is not an admin change", code="APPROVAL_MISMATCH")
        if approval.status is not ApprovalStatus.APPROVED:
            raise AdminConsoleError("admin change requires approved dual control", code="APPROVAL_REQUIRED")
        if len(set(approval.approver_ids)) < 2:
            raise AdminConsoleError("admin change requires two distinct approvers", code="DUAL_CONTROL_REQUIRED")
        change_type = str(approval.payload.get("change_type", ""))
        payload = approval.payload.get("payload", {})
        if change_type not in ALLOWED_CHANGE_TYPES or not isinstance(payload, Mapping):
            raise AdminConsoleError("approval payload is malformed", code="INVALID_INPUT")
        _reject_secret_fields(payload)
        if change_type == "feature_flag":
            flag = str(payload.get("flag", ""))
            enabled = bool(payload.get("enabled", False))
            self._controls.set_feature_flag(actor, flag=flag, enabled=enabled, now=ts)
        elif change_type == "kill_switch":
            engaged = bool(payload.get("engaged", False))
            reason = str(payload.get("reason", "admin change"))
            if engaged:
                self._controls.engage_kill_switch(actor, reason=reason, now=ts)
            else:
                self._controls.release_kill_switch(actor, reason=reason, now=ts)
        elif change_type == "retention_policy":
            if self._retention is None:
                raise AdminConsoleError("retention service is not configured", code="NOT_CONFIGURED")
            self._retention.set_policy(
                actor,
                data_class=str(payload.get("data_class", "")),
                retention_days=int(payload.get("retention_days", 0)),
                now=ts,
            )
        self._counter += 1
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        change = AppliedChange(
            change_id=f"adm_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            change_type=change_type,
            approval_id=approval_id,
            applied_by=actor.actor_id,
            applied_at=ts.isoformat(),
            payload_digest=digest,
        )
        self._applied.append(change)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="admin.change_applied",
            subject_id=change.change_id,
            payload={
                "change_type": change_type,
                "approval_id": approval_id,
                "payload_digest": digest,
            },
            occurred_at=ts,
        )
        return change

    def _applied_for(self, actor: ActorContext) -> tuple[AppliedChange, ...]:
        return tuple(
            change
            for change in self._applied
            if change.group_id == actor.group_id and change.school_id == actor.school_id
        )

    def applied_changes(self, actor: ActorContext) -> tuple[AppliedChange, ...]:
        self._require_viewer(actor)
        return self._applied_for(actor)
