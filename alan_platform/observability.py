"""P2.6 observability: Work Traces, connector health, error budgets and dashboard.

Tenant-scoped deterministic telemetry for plan -> tool -> evidence -> approval ->
outbox -> outcome traces, step cost/latency, connector freshness, error budgets,
approval latency, sentinel precision and security/memory/skill change counts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, TenantViolation

TRACE_STEPS = (
    "plan",
    "tool",
    "evidence",
    "approval",
    "outbox",
    "outcome",
    "reflection",
)
CONNECTOR_STATES = ("healthy", "degraded", "unhealthy")


class ObservabilityError(ValueError):
    """Invalid observability record."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TraceSpan:
    step: str
    name: str
    started_at: str
    duration_ms: float
    cost_usd: float
    status: str
    attributes: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "name": self.name,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "cost_usd": self.cost_usd,
            "status": self.status,
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True)
class WorkTrace:
    trace_id: str
    group_id: str
    school_id: str
    actor_id: str
    workflow_id: str
    intent: str
    created_at: str
    spans: tuple[TraceSpan, ...] = ()
    outcome: str = ""
    outcome_verified: bool = False

    @property
    def total_duration_ms(self) -> float:
        return round(sum(s.duration_ms for s in self.spans), 4)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(s.cost_usd for s in self.spans), 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "actor_id": self.actor_id,
            "workflow_id": self.workflow_id,
            "intent": self.intent,
            "created_at": self.created_at,
            "spans": [s.to_dict() for s in self.spans],
            "outcome": self.outcome,
            "outcome_verified": self.outcome_verified,
            "total_duration_ms": self.total_duration_ms,
            "total_cost_usd": self.total_cost_usd,
        }


@dataclass(frozen=True)
class ConnectorHealth:
    connector_id: str
    status: str
    freshness_minutes: float
    error_rate: float
    checked_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "status": self.status,
            "freshness_minutes": self.freshness_minutes,
            "error_rate": self.error_rate,
            "checked_at": self.checked_at,
        }


@dataclass(frozen=True)
class ErrorBudget:
    slo_name: str
    allowed_failures: int
    observed_failures: int
    remaining_ratio: float
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "slo_name": self.slo_name,
            "allowed_failures": self.allowed_failures,
            "observed_failures": self.observed_failures,
            "remaining_ratio": self.remaining_ratio,
            "status": self.status,
        }


class ObservabilityService:
    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._traces: dict[str, WorkTrace] = {}
        self._trace_counter = 0
        self._connectors: dict[tuple[str, str, str], ConnectorHealth] = {}
        self._budgets: dict[tuple[str, str, str], ErrorBudget] = {}
        self._approval_latencies: list[dict[str, Any]] = []
        self._sentinel_precision: dict[tuple[str, str, str], dict[str, float]] = {}

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ObservabilityError("observability clock must be timezone-aware")
        return ts

    def _deny_cross(self, actor: ActorContext, subject: str, ts: datetime) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.cross_denied",
            subject_id=subject,
            payload={"why": "observability cross-tenant access"},
            occurred_at=ts,
        )

    def start_trace(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        intent: str,
        now: Optional[datetime] = None,
    ) -> WorkTrace:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can start work traces")
        if not workflow_id.strip() or not intent.strip():
            raise ObservabilityError("workflow_id and intent are required")
        self._trace_counter += 1
        trace_id = f"trc_{self._trace_counter:06d}"
        trace = WorkTrace(
            trace_id=trace_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            workflow_id=workflow_id.strip(),
            intent=intent.strip(),
            created_at=ts.isoformat(),
        )
        self._traces[trace_id] = trace
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.trace.started",
            subject_id=trace_id,
            payload={"workflow_id": trace.workflow_id, "intent": trace.intent},
            occurred_at=ts,
        )
        return trace

    def add_span(
        self,
        actor: ActorContext,
        trace_id: str,
        *,
        step: str,
        name: str,
        duration_ms: float = 0.0,
        cost_usd: float = 0.0,
        status: str = "completed",
        attributes: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> WorkTrace:
        ts = self._now(now)
        trace = self.work_trace(actor, trace_id, now=ts)
        if step not in TRACE_STEPS:
            raise ObservabilityError(f"unknown trace step: {step!r}")
        if not name.strip():
            raise ObservabilityError("span name is required")
        if not math.isfinite(float(duration_ms)) or float(duration_ms) < 0:
            raise ObservabilityError("duration_ms must be finite and >= 0")
        if not math.isfinite(float(cost_usd)) or float(cost_usd) < 0:
            raise ObservabilityError("cost_usd must be finite and >= 0")
        span = TraceSpan(
            step=step,
            name=name.strip(),
            started_at=ts.isoformat(),
            duration_ms=round(float(duration_ms), 4),
            cost_usd=round(float(cost_usd), 6),
            status=status.strip() or "completed",
            attributes=dict(attributes or {}),
        )
        updated = replace(trace, spans=trace.spans + (span,))
        self._traces[trace_id] = updated
        return updated

    def complete_trace(
        self,
        actor: ActorContext,
        trace_id: str,
        *,
        outcome: str,
        verified: bool = False,
        now: Optional[datetime] = None,
    ) -> WorkTrace:
        ts = self._now(now)
        trace = self.work_trace(actor, trace_id, now=ts)
        if not outcome.strip():
            raise ObservabilityError("trace outcome is required")
        updated = replace(trace, outcome=outcome.strip(), outcome_verified=bool(verified))
        self._traces[trace_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.trace.completed",
            subject_id=trace_id,
            payload={
                "outcome": updated.outcome,
                "verified": updated.outcome_verified,
                "duration_ms": updated.total_duration_ms,
                "cost_usd": updated.total_cost_usd,
            },
            occurred_at=ts,
        )
        return updated

    def work_trace(
        self,
        actor: ActorContext,
        trace_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> WorkTrace:
        ts = self._now(now)
        trace = self._traces.get(trace_id)
        if trace is None:
            raise KeyError(f"unknown work trace: {trace_id}")
        if trace.group_id != actor.group_id or trace.school_id != actor.school_id:
            self._deny_cross(actor, trace_id, ts)
            raise TenantViolation("work trace belongs to another tenant")
        return trace

    def render_work_trace(
        self, actor: ActorContext, trace_id: str
    ) -> str:
        trace = self.work_trace(actor, trace_id)
        lines = [
            f"Work Trace {trace.trace_id} [{trace.workflow_id}]",
            f"Intent: {trace.intent}",
            f"Actor: {trace.actor_id}",
        ]
        for idx, span in enumerate(trace.spans, start=1):
            lines.append(
                f"{idx}. {span.step} — {span.name} "
                f"({span.duration_ms} ms, ${span.cost_usd:.6f}) [{span.status}]"
            )
        lines.append(
            f"Outcome: {trace.outcome or 'in_progress'} "
            f"(verified={trace.outcome_verified})"
        )
        lines.append(
            f"Totals: {trace.total_duration_ms} ms, ${trace.total_cost_usd:.6f}"
        )
        return "\n".join(lines)

    def record_connector_health(
        self,
        actor: ActorContext,
        connector_id: str,
        *,
        status: str,
        freshness_minutes: float,
        error_rate: float = 0.0,
        now: Optional[datetime] = None,
    ) -> ConnectorHealth:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can record connector health")
        if not connector_id.strip():
            raise ObservabilityError("connector_id is required")
        if status not in CONNECTOR_STATES:
            raise ObservabilityError(f"unknown connector status: {status!r}")
        if not math.isfinite(float(freshness_minutes)) or float(freshness_minutes) < 0:
            raise ObservabilityError("freshness_minutes must be >= 0")
        if not 0.0 <= float(error_rate) <= 1.0:
            raise ObservabilityError("error_rate must be between 0 and 1")
        health = ConnectorHealth(
            connector_id=connector_id.strip(),
            status=status,
            freshness_minutes=round(float(freshness_minutes), 2),
            error_rate=round(float(error_rate), 4),
            checked_at=ts.isoformat(),
        )
        self._connectors[(actor.group_id, actor.school_id, health.connector_id)] = health
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.connector_health",
            subject_id=connector_id,
            payload=health.to_dict(),
            occurred_at=ts,
        )
        return health

    def set_error_budget(
        self,
        actor: ActorContext,
        slo_name: str,
        *,
        allowed_failures: int,
        observed_failures: int,
        now: Optional[datetime] = None,
    ) -> ErrorBudget:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can set error budgets")
        if not slo_name.strip():
            raise ObservabilityError("slo_name is required")
        if allowed_failures < 1:
            raise ObservabilityError("allowed_failures must be >= 1")
        if observed_failures < 0:
            raise ObservabilityError("observed_failures must be >= 0")
        remaining = max(0.0, (allowed_failures - observed_failures) / allowed_failures)
        budget = ErrorBudget(
            slo_name=slo_name.strip(),
            allowed_failures=allowed_failures,
            observed_failures=observed_failures,
            remaining_ratio=round(remaining, 4),
            status="healthy" if remaining > 0.0 else "exhausted",
        )
        self._budgets[(actor.group_id, actor.school_id, budget.slo_name)] = budget
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.error_budget",
            subject_id=slo_name,
            payload=budget.to_dict(),
            occurred_at=ts,
        )
        return budget

    def record_approval_latency(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        staged_at: datetime,
        decided_at: datetime,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if staged_at.tzinfo is None or decided_at.tzinfo is None:
            raise ObservabilityError("approval timestamps must be timezone-aware")
        if decided_at < staged_at:
            raise ObservabilityError("decided_at must not precede staged_at")
        latency_hours = round((decided_at - staged_at).total_seconds() / 3600.0, 4)
        item = {
            "approval_id": approval_id,
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "latency_hours": latency_hours,
            "recorded_at": ts.isoformat(),
        }
        self._approval_latencies.append(item)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.approval_latency",
            subject_id=approval_id,
            payload={"latency_hours": latency_hours},
            occurred_at=ts,
        )
        return item

    def record_sentinel_precision(
        self,
        actor: ActorContext,
        sentinel_id: str,
        *,
        precision: float,
        recall: float,
        noise_budget: float = 0.2,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if not sentinel_id.strip():
            raise ObservabilityError("sentinel_id is required")
        for name, value in (("precision", precision), ("recall", recall), ("noise_budget", noise_budget)):
            if not 0.0 <= float(value) <= 1.0:
                raise ObservabilityError(f"{name} must be between 0 and 1")
        payload = {
            "sentinel_id": sentinel_id,
            "precision": round(float(precision), 4),
            "recall": round(float(recall), 4),
            "noise_budget": round(float(noise_budget), 4),
            "recorded_at": ts.isoformat(),
        }
        self._sentinel_precision[(actor.group_id, actor.school_id, sentinel_id)] = payload
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="observability.sentinel_precision",
            subject_id=sentinel_id,
            payload=payload,
            occurred_at=ts,
        )
        return payload

    def _approval_latency_summary(self, actor: ActorContext) -> dict[str, Any]:
        values = sorted(
            item["latency_hours"]
            for item in self._approval_latencies
            if item["group_id"] == actor.group_id and item["school_id"] == actor.school_id
        )
        if not values:
            return {"count": 0, "avg_hours": 0.0, "p95_hours": 0.0}
        avg = sum(values) / len(values)
        idx = min(len(values) - 1, math.ceil(0.95 * len(values)) - 1)
        return {
            "count": len(values),
            "avg_hours": round(avg, 4),
            "p95_hours": round(values[idx], 4),
        }

    def admin_dashboard(self, actor: ActorContext) -> dict[str, Any]:
        if actor.actor_type != "staff":
            raise PermissionError("dashboard is only available to staff")
        if not any(
            r in actor.role_ids for r in ("principal", "it_admin", "dpo", "deputy")
        ):
            raise PermissionError("dashboard requires leadership, IT admin or DPO role")
        traces = [
            t
            for t in self._traces.values()
            if t.group_id == actor.group_id and t.school_id == actor.school_id
        ]
        traces.sort(key=lambda t: t.trace_id)
        connectors = sorted(
            (
                h
                for (g, s, _cid), h in self._connectors.items()
                if g == actor.group_id and s == actor.school_id
            ),
            key=lambda h: h.connector_id,
        )
        budgets = sorted(
            (
                b
                for (g, s, _name), b in self._budgets.items()
                if g == actor.group_id and s == actor.school_id
            ),
            key=lambda b: b.slo_name,
        )
        sentinels = {
            key[2]: dict(value)
            for key, value in sorted(self._sentinel_precision.items())
            if key[0] == actor.group_id and key[1] == actor.school_id
        }
        security_prefixes = (
            "tenant.cross_denied",
            "action.classifier_denied",
            "approval.tampered",
            "memory.write_quarantined",
            "model.budget",
            "security.",
        )
        memory_changes = 0
        skill_changes = 0
        security_events = 0
        for event in self._audit.events():
            if event.group_id != actor.group_id or event.school_id != actor.school_id:
                continue
            if event.event_type.startswith("memory."):
                memory_changes += 1
            if event.event_type.startswith("skill."):
                skill_changes += 1
            if event.event_type.startswith(security_prefixes):
                security_events += 1
        return {
            "generated_at": self._now().isoformat(),
            "traces": {
                "count": len(traces),
                "verified_outcomes": sum(1 for t in traces if t.outcome_verified),
                "total_duration_ms": round(sum(t.total_duration_ms for t in traces), 4),
                "total_cost_usd": round(sum(t.total_cost_usd for t in traces), 6),
                "recent": [t.to_dict() for t in traces[-5:]],
            },
            "connector_health": [h.to_dict() for h in connectors],
            "error_budgets": [b.to_dict() for b in budgets],
            "approval_latency": self._approval_latency_summary(actor),
            "sentinel_precision": sentinels,
            "memory_change_count": memory_changes,
            "skill_change_count": skill_changes,
            "security_event_count": security_events,
        }
