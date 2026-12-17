"""P3.7 — scale targets, backpressure, circuit breakers, SLA and runbooks."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.resilience import (
    BackpressureQueue,
    CapacityTargets,
    CircuitBreaker,
    DESIGN_TARGETS,
    LoadTestSample,
    QueueFull,
    ResilienceError,
    SlaMonitor,
    SupportMetricsService,
    operational_runbooks,
    p95,
    run_load_test,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def test_design_targets_validate_size_and_deterministic_load_simulation():
    targets = DESIGN_TARGETS
    assert targets.max_students == 10_000
    assert targets.max_events_per_day == 100_000
    assert targets.p95_simple_answer_seconds == 15.0
    assert targets.p95_deep_investigation_seconds == 120.0
    assert targets.rpo_minutes == 15.0 and targets.rto_hours == 4.0
    size = targets.validate_size(students=800, staff=90, documents=40_000, events_per_day=12_000)
    assert size["in_range"] is True and size["blockers"] == []
    too_big = targets.validate_size(
        students=20_000, staff=20, documents=100, events_per_day=200_000
    )
    assert too_big["in_range"] is False
    assert any("students" in b for b in too_big["blockers"])
    assert any("staff" in b for b in too_big["blockers"])
    assert any("events_per_day" in b for b in too_big["blockers"])
    with pytest.raises(ResilienceError):
        CapacityTargets(min_students=10, max_students=5)

    sample = LoadTestSample(
        simple_latencies_seconds=(2.0, 4.0, 8.0, 11.0, 14.0),
        deep_investigation_latencies_seconds=(40.0, 60.0, 90.0, 110.0, 118.0),
        students=800,
        staff=90,
        documents=40_000,
        events_per_day=20_000,
        worker_events_per_second=5.0,
        failed_requests=1,
        total_requests=10_000,
    )
    report = run_load_test(targets, sample)
    assert report["simulated"] is True and report["passed"] is True
    assert report["metrics"]["simple_p95_seconds"] == 14.0
    assert report["metrics"]["deep_p95_seconds"] == 118.0
    assert report["metrics"]["success_rate"] == 0.9999

    slow = LoadTestSample(
        simple_latencies_seconds=(20.0, 22.0),
        deep_investigation_latencies_seconds=(150.0, 160.0),
        students=800,
        staff=90,
        documents=40_000,
        events_per_day=200_000,
        worker_events_per_second=0.5,
        failed_requests=5,
        total_requests=100,
    )
    failed = run_load_test(targets, slow)
    assert failed["passed"] is False
    joined = " ".join(failed["blockers"])
    assert "simple p95" in joined and "deep investigation p95" in joined
    assert "worker throughput" in joined and "success rate" in joined
    with pytest.raises(ResilienceError):
        p95([])


def test_circuit_breaker_and_backpressure_queue_never_drop_silently():
    clock = Clock(AS_OF)
    breaker = CircuitBreaker(
        name="synthetic_sis",
        failure_threshold=2,
        recovery_timeout_seconds=30,
        clock=clock,
    )
    assert breaker.allow(now=clock()) is True
    breaker.record_failure(now=clock())
    assert breaker.state == "closed"
    breaker.record_failure(now=clock())
    assert breaker.state == "open"
    assert breaker.allow(now=clock() + timedelta(seconds=10)) is False
    assert breaker.allow(now=clock() + timedelta(seconds=31)) is True
    assert breaker.state == "half_open"
    # Only one probe is allowed while half-open.
    assert breaker.allow(now=clock() + timedelta(seconds=31)) is False
    breaker.record_success()
    assert breaker.state == "closed" and breaker.allow(now=clock()) is True

    audit, _approvals, _dispatcher = gate_stack(clock)
    actor = make_actor(roles=("principal",))
    queue = BackpressureQueue(max_size=2, max_attempts=2, audit=audit)
    queue.enqueue({"id": "a"}, actor=actor, now=clock())
    queue.enqueue({"id": "b"}, actor=actor, now=clock())
    with pytest.raises(QueueFull):
        queue.enqueue({"id": "c"}, actor=actor, now=clock())
    attempts: dict[str, int] = {}

    def handler(item: dict[str, str]) -> None:
        attempts[item["id"]] = attempts.get(item["id"], 0) + 1
        if item["id"] == "b":
            raise RuntimeError("synthetic transient failure")

    first = queue.drain(handler, now=clock())
    assert first == {"processed": 1, "retried": 1, "dead_lettered": 0, "pending": 1}
    second = queue.drain(handler, now=clock())
    assert second == {"processed": 0, "retried": 0, "dead_lettered": 1, "pending": 0}
    dead = queue.dead_letters()
    assert len(dead) == 1 and dead[0]["item"] == {"id": "b"}
    assert attempts == {"a": 1, "b": 2}
    assert queue.stats()["processed_total"] == 1
    assert audit.find(group_id=actor.group_id, school_id=actor.school_id, event_type="resilience.queue_full")
    assert audit.verify_chain() is True


def test_sla_monitor_support_metrics_and_operational_runbooks():
    clock = Clock(AS_OF)
    monitor = SlaMonitor(clock=clock)
    for latency in (2.0, 3.0, 4.0, 5.0, 6.0):
        monitor.record_request("simple", seconds=latency)
    for latency in (30.0, 50.0, 70.0, 90.0, 100.0):
        monitor.record_request("deep", seconds=latency)
    summary = monitor.summary()
    assert summary["within_sla"] is True
    assert summary["simple_p95_seconds"] == 6.0
    assert summary["deep_p95_seconds"] == 100.0
    assert summary["success_rate"] == 1.0
    monitor.record_request("simple", seconds=30.0, success=False)
    breached = monitor.summary()
    assert breached["within_sla"] is False
    assert any("simple p95" in b for b in breached["blockers"])
    with pytest.raises(ResilienceError):
        monitor.record_request("unknown", seconds=1.0)

    support = SupportMetricsService()
    support.record_incident(severity="SEV2", minutes=90, resolved=True)
    support.record_incident(severity="SEV3", minutes=10, resolved=False)
    support.record_ticket(response_minutes=15, resolved=True)
    support.record_ticket(response_minutes=25, resolved=False)
    support_summary = support.summary()
    assert support_summary["incidents_open"] == 1
    assert support_summary["mean_time_to_restore_minutes"] == 90.0
    assert support_summary["mean_first_response_minutes"] == 20.0
    assert support_summary["status"] == "synthetic-pilot-metrics"

    runbooks = operational_runbooks()
    assert runbooks["status"] == "synthetic-template"
    ids = {runbook["id"] for runbook in runbooks["runbooks"]}
    assert {
        "private-deployment",
        "kill-switch",
        "connector-schema-drift",
        "dr-restore",
        "breach-notification",
        "on-call-escalation",
    } <= ids
    assert all(runbook["steps"] for runbook in runbooks["runbooks"])
