"""P3.7 scale targets, backpressure, circuit breakers, SLA and runbooks."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext
from gate.audit import AuditLog


class ResilienceError(ValueError):
    """Invalid capacity, queue or SLA configuration."""

    def __init__(self, message: str, *, code: str = "RESILIENCE_ERROR") -> None:
        super().__init__(message)
        self.code = code


class QueueFull(ResilienceError):
    def __init__(self) -> None:
        super().__init__("backpressure queue is full", code="QUEUE_FULL")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise ResilienceError("time must be timezone-aware", code="CONFIG_ERROR")
    return value


def p95(values: Sequence[float]) -> float:
    if not values:
        raise ResilienceError("no latency samples", code="NO_EVIDENCE")
    ordered = sorted(float(v) for v in values)
    index = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[index], 4)


@dataclass(frozen=True)
class CapacityTargets:
    min_students: int = 1
    max_students: int = 10_000
    min_staff: int = 50
    max_staff: int = 500
    min_documents: int = 10_000
    max_documents: int = 500_000
    min_events_per_day: int = 1_000
    max_events_per_day: int = 100_000
    p95_simple_answer_seconds: float = 15.0
    p95_deep_investigation_seconds: float = 120.0
    pilot_sla_target: float = 0.999
    rpo_minutes: float = 15.0
    rto_hours: float = 4.0

    def __post_init__(self) -> None:
        for low, high in (
            (self.min_students, self.max_students),
            (self.min_staff, self.max_staff),
            (self.min_documents, self.max_documents),
            (self.min_events_per_day, self.max_events_per_day),
        ):
            if low < 1 or low > high:
                raise ResilienceError("invalid capacity range", code="CONFIG_ERROR")
        for name in (
            "p95_simple_answer_seconds",
            "p95_deep_investigation_seconds",
            "rpo_minutes",
            "rto_hours",
        ):
            if getattr(self, name) <= 0:
                raise ResilienceError(f"{name} must be positive", code="CONFIG_ERROR")
        if not 0.0 < self.pilot_sla_target <= 1.0:
            raise ResilienceError("pilot_sla_target must be in (0, 1]", code="CONFIG_ERROR")

    def validate_size(
        self, *, students: int, staff: int, documents: int, events_per_day: int
    ) -> dict[str, Any]:
        blockers: list[str] = []
        checks = (
            ("students", students, self.min_students, self.max_students),
            ("staff", staff, self.min_staff, self.max_staff),
            ("documents", documents, self.min_documents, self.max_documents),
            ("events_per_day", events_per_day, self.min_events_per_day, self.max_events_per_day),
        )
        for name, value, low, high in checks:
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                blockers.append(f"{name} outside supported range [{low}, {high}]")
        return {
            "in_range": not blockers,
            "blockers": blockers,
            "values": {
                "students": students,
                "staff": staff,
                "documents": documents,
                "events_per_day": events_per_day,
            },
            "targets": self.to_dict(),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "students": [self.min_students, self.max_students],
            "staff": [self.min_staff, self.max_staff],
            "documents": [self.min_documents, self.max_documents],
            "events_per_day": [self.min_events_per_day, self.max_events_per_day],
            "p95_simple_answer_seconds": self.p95_simple_answer_seconds,
            "p95_deep_investigation_seconds": self.p95_deep_investigation_seconds,
            "pilot_sla_target": self.pilot_sla_target,
            "rpo_minutes": self.rpo_minutes,
            "rto_hours": self.rto_hours,
        }


DESIGN_TARGETS = CapacityTargets()


class CircuitBreaker:
    """Closed/open/half-open breaker with bounded half-open probes."""

    def __init__(
        self,
        *,
        name: str,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if failure_threshold < 1 or recovery_timeout_seconds <= 0:
            raise ResilienceError("invalid circuit breaker settings", code="CONFIG_ERROR")
        self._name = name
        self._threshold = failure_threshold
        self._recovery = float(recovery_timeout_seconds)
        self._clock = clock
        self._state = "closed"
        self._failures = 0
        self._opened_at: Optional[datetime] = None
        self._half_open_probe = False

    @property
    def state(self) -> str:
        return self._state

    def allow(self, *, now: Optional[datetime] = None) -> bool:
        ts = _aware(now, self._clock)
        if self._state == "closed":
            return True
        if self._state == "open":
            if self._opened_at is not None and (ts - self._opened_at).total_seconds() >= self._recovery:
                self._state = "half_open"
                self._half_open_probe = True
                return True
            return False
        # half_open: allow a single probe at a time
        if self._half_open_probe:
            return False
        self._half_open_probe = True
        return True

    def record_success(self) -> None:
        self._state = "closed"
        self._failures = 0
        self._opened_at = None
        self._half_open_probe = False

    def record_failure(self, *, now: Optional[datetime] = None) -> str:
        ts = _aware(now, self._clock)
        if self._state == "half_open":
            self._state = "open"
            self._opened_at = ts
            self._half_open_probe = False
            return self._state
        self._failures += 1
        if self._failures >= self._threshold:
            self._state = "open"
            self._opened_at = ts
        return self._state


@dataclass
class _QueueItem:
    item: Any
    attempts: int = 0


class BackpressureQueue:
    """Bounded queue with retry and visible dead letters (never drops)."""

    def __init__(
        self,
        *,
        max_size: int = 100,
        max_attempts: int = 3,
        audit: Optional[AuditLog] = None,
    ) -> None:
        if max_size < 1 or max_attempts < 1:
            raise ResilienceError("queue settings must be positive", code="CONFIG_ERROR")
        self._max_size = max_size
        self._max_attempts = max_attempts
        self._audit = audit
        self._queue: deque[_QueueItem] = deque()
        self._dead: list[dict[str, Any]] = []
        self._processed = 0
        self._retried = 0

    def enqueue(self, item: Any, *, actor: Optional[ActorContext] = None, now: Optional[datetime] = None) -> None:
        if len(self._queue) >= self._max_size:
            if self._audit is not None and actor is not None:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="resilience.queue_full",
                    subject_id="backpressure",
                    payload={"pending": len(self._queue), "max_size": self._max_size},
                    occurred_at=now if now is not None else self._clock(),
                )
            raise QueueFull()
        self._queue.append(_QueueItem(item=item))

    def _clock(self) -> datetime:
        return _utcnow()

    def drain(
        self,
        handler: Callable[[Any], Any],
        *,
        limit: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        max_items = self._max_size if limit is None else max(0, int(limit))
        processed = 0
        retried = 0
        dead = 0
        for _ in range(max_items):
            if not self._queue:
                break
            entry = self._queue.popleft()
            entry.attempts += 1
            try:
                handler(entry.item)
                processed += 1
            except Exception:
                if entry.attempts >= self._max_attempts:
                    self._dead.append(
                        {
                            "item": entry.item,
                            "attempts": entry.attempts,
                            "dead_at": (now if now is not None else self._clock()).isoformat(),
                        }
                    )
                    dead += 1
                else:
                    self._queue.append(entry)
                    retried += 1
        self._processed += processed
        self._retried += retried
        return {
            "processed": processed,
            "retried": retried,
            "dead_lettered": dead,
            "pending": len(self._queue),
        }

    def dead_letters(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._dead)

    def stats(self) -> dict[str, Any]:
        return {
            "pending": len(self._queue),
            "max_size": self._max_size,
            "processed_total": self._processed,
            "retried_total": self._retried,
            "dead_letters": len(self._dead),
        }


@dataclass(frozen=True)
class LoadTestSample:
    simple_latencies_seconds: tuple[float, ...]
    deep_investigation_latencies_seconds: tuple[float, ...]
    students: int
    staff: int
    documents: int
    events_per_day: int
    worker_events_per_second: float
    failed_requests: int = 0
    total_requests: int = 0


def run_load_test(targets: CapacityTargets, sample: LoadTestSample) -> dict[str, Any]:
    """Deterministic capacity check against the agreed design targets.

    This is a synthetic planning simulation, not a production benchmark; a
    real environment load test still has to run against the deployed profile.
    """
    size = targets.validate_size(
        students=sample.students,
        staff=sample.staff,
        documents=sample.documents,
        events_per_day=sample.events_per_day,
    )
    blockers = list(size["blockers"])
    simple_p95 = p95(sample.simple_latencies_seconds)
    deep_p95 = p95(sample.deep_investigation_latencies_seconds)
    if simple_p95 > targets.p95_simple_answer_seconds:
        blockers.append(
            f"simple p95 {simple_p95}s exceeds {targets.p95_simple_answer_seconds}s"
        )
    if deep_p95 > targets.p95_deep_investigation_seconds:
        blockers.append(
            f"deep investigation p95 {deep_p95}s exceeds {targets.p95_deep_investigation_seconds}s"
        )
    if sample.worker_events_per_second <= 0:
        blockers.append("worker throughput must be positive")
        sustained_daily = 0.0
    else:
        sustained_daily = sample.worker_events_per_second * 86400
        if sustained_daily < sample.events_per_day:
            blockers.append("worker throughput below target events/day")
    success_rate = 1.0
    if sample.total_requests > 0:
        success_rate = round(1.0 - sample.failed_requests / sample.total_requests, 6)
        if success_rate < targets.pilot_sla_target:
            blockers.append(
                f"success rate {success_rate} below pilot SLA {targets.pilot_sla_target}"
            )
    return {
        "simulated": True,
        "passed": not blockers,
        "blockers": blockers,
        "metrics": {
            "simple_p95_seconds": simple_p95,
            "deep_p95_seconds": deep_p95,
            "success_rate": success_rate,
            "sustained_events_per_day": round(sustained_daily, 2),
            "size_in_range": size["in_range"],
        },
        "targets": targets.to_dict(),
    }


class SlaMonitor:
    """Latency and outcome tracking against the pilot SLA target."""

    def __init__(self, *, targets: CapacityTargets = DESIGN_TARGETS, clock: Callable[[], datetime] = _utcnow) -> None:
        self._targets = targets
        self._clock = clock
        self._latencies: dict[str, list[float]] = {"simple": [], "deep": []}
        self._outcomes: list[bool] = []

    def record_request(self, kind: str, *, seconds: float, success: bool = True) -> None:
        if kind not in self._latencies:
            raise ResilienceError(f"unknown request kind: {kind}", code="INVALID_INPUT")
        if seconds < 0:
            raise ResilienceError("latency cannot be negative", code="INVALID_INPUT")
        self._latencies[kind].append(float(seconds))
        self._outcomes.append(bool(success))

    def summary(self) -> dict[str, Any]:
        simple = self._latencies["simple"]
        deep = self._latencies["deep"]
        simple_p95 = p95(simple) if simple else None
        deep_p95 = p95(deep) if deep else None
        total = len(self._outcomes)
        success_rate = round(sum(1 for ok in self._outcomes if ok) / total, 6) if total else None
        blockers: list[str] = []
        if simple_p95 is not None and simple_p95 > self._targets.p95_simple_answer_seconds:
            blockers.append("simple p95 exceeds target")
        if deep_p95 is not None and deep_p95 > self._targets.p95_deep_investigation_seconds:
            blockers.append("deep p95 exceeds target")
        if success_rate is not None and success_rate < self._targets.pilot_sla_target:
            blockers.append("success rate below pilot SLA")
        return {
            "generated_at": self._now().isoformat(),
            "simple_p95_seconds": simple_p95,
            "deep_p95_seconds": deep_p95,
            "success_rate": success_rate,
            "pilot_sla_target": self._targets.pilot_sla_target,
            "within_sla": not blockers,
            "blockers": blockers,
        }

    def _now(self) -> datetime:
        ts = self._clock()
        if ts.tzinfo is None:
            raise ResilienceError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts


class SupportMetricsService:
    """Synthetic support metrics for pilot operations review."""

    def __init__(self) -> None:
        self._incidents: list[dict[str, Any]] = []
        self._tickets: list[dict[str, Any]] = []

    def record_incident(self, *, severity: str, minutes: float, resolved: bool) -> None:
        if not severity.strip() or minutes < 0:
            raise ResilienceError("invalid incident record", code="INVALID_INPUT")
        self._incidents.append(
            {"severity": severity.strip(), "minutes": float(minutes), "resolved": bool(resolved)}
        )

    def record_ticket(self, *, response_minutes: float, resolved: bool) -> None:
        if response_minutes < 0:
            raise ResilienceError("invalid ticket record", code="INVALID_INPUT")
        self._tickets.append(
            {"response_minutes": float(response_minutes), "resolved": bool(resolved)}
        )

    def summary(self) -> dict[str, Any]:
        incidents = self._incidents
        tickets = self._tickets
        return {
            "incidents_open": sum(1 for i in incidents if not i["resolved"]),
            "incidents_total": len(incidents),
            "mean_time_to_restore_minutes": (
                round(sum(i["minutes"] for i in incidents if i["resolved"]) / max(1, sum(1 for i in incidents if i["resolved"])), 2)
                if any(i["resolved"] for i in incidents)
                else None
            ),
            "tickets_total": len(tickets),
            "tickets_open": sum(1 for t in tickets if not t["resolved"]),
            "mean_first_response_minutes": (
                round(sum(t["response_minutes"] for t in tickets) / len(tickets), 2)
                if tickets
                else None
            ),
            "status": "synthetic-pilot-metrics",
        }


def operational_runbooks() -> dict[str, Any]:
    return {
        "status": "synthetic-template",
        "runbooks": [
            {
                "id": "private-deployment",
                "title": "Private-cloud / on-prem deployment profile",
                "steps": [
                    "provision control plane inside group tenancy",
                    "configure BYOK/KMS key reference (env name only)",
                    "disable inbound ports; verify outbound-only Bridge",
                    "run profile validation and DR restore drill",
                ],
            },
            {
                "id": "kill-switch",
                "title": "Tenant kill switch",
                "steps": [
                    "engage switch with reason through admin console",
                    "confirm queues fail closed and no outbound send starts",
                    "investigate, restore from verified backup if needed",
                    "release with reason and record post-incident review",
                ],
            },
            {
                "id": "connector-schema-drift",
                "title": "Connector schema drift",
                "steps": [
                    "claims pause automatically on drift",
                    "review change request and mapped fields with data owner",
                    "re-run shadow sync and reconciliation",
                    "approve and publish new mapping version to resume claims",
                ],
            },
            {
                "id": "dr-restore",
                "title": "Backup restore drill",
                "steps": [
                    "restore from encrypted backup and verify digest",
                    "measure data-loss minutes against RPO 15 minutes",
                    "measure restore time against RTO 4 hours",
                    "record drill report; remediate any failure",
                ],
            },
            {
                "id": "breach-notification",
                "title": "Breach notification",
                "steps": [
                    "confirm scope and affected tenants",
                    "assess risk to data subjects",
                    "notify DPO and regulator within statutory window (72h target)",
                    "record breach register entry",
                ],
            },
            {
                "id": "on-call-escalation",
                "title": "On-call support escalation",
                "steps": [
                    "acknowledge page and classify severity",
                    "apply circuit breaker / backpressure as needed",
                    "escalate to owner for business-impacting incidents",
                    "record support metrics and follow-up actions",
                ],
            },
        ],
        "support_metrics": [
            "uptime / pilot SLA",
            "mean first response minutes",
            "mean time to restore",
            "open incidents and tickets",
        ],
    }
