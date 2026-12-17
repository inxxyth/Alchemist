"""P2.1 — proactive rhythm, 5 sentinels, priority/push policy and case loop."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.proactive.engine import (
    CaseLoopService,
    CaseState,
    CaseTransitionError,
    AcademicSentinel,
    AdmissionsSentinel,
    AttendanceSentinel,
    ClinicSentinel,
    FinanceSentinel,
    PriorityEngine,
    PushPolicy,
    RhythmWindow,
    SchoolCalendarConfig,
    SignalPushService,
    TriggerFramework,
)
from evals.phase0.helpers import Clock, RecordingHandler, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel


def _calendar(actor, *, quiet=True):
    return SchoolCalendarConfig(
        group_id=actor.group_id,
        school_id=actor.school_id,
        timezone="Asia/Dubai",
        academic_year="2026-2027",
        school_days=(0, 1, 2, 3, 4),
        holidays=frozenset({"2026-12-02", "2026-12-03"}),
        short_days=frozenset({"2026-12-18"}),
        windows=(
            RhythmWindow("term", "Term 1", "2026-09-07", "2026-12-18"),
            RhythmWindow("exam", "Midterm exams", "2026-12-14", "2026-12-16"),
            RhythmWindow("report_cycle", "Term 1 reports", "2026-12-17", "2026-12-18"),
            RhythmWindow("parent_evening", "Parent evening", "2026-12-18"),
            RhythmWindow("fee_deadline", "Term 1 fees", "2026-11-01"),
            RhythmWindow("re_enrollment", "Re-enrollment", "2027-01-11", "2027-02-05"),
            RhythmWindow("admissions_cycle", "Admissions", "2027-01-04", "2027-03-31"),
            RhythmWindow("inspection", "Inspection window", "2027-02-08", "2027-02-12"),
            RhythmWindow("ramadan_short_day", "Ramadan short days", "2027-02-18", "2027-03-19"),
            RhythmWindow("policy_review", "Policy review", "2027-01-18", "2027-01-22"),
        ),
    )


def test_calendar_rhythm_and_trigger_framework_are_tenant_configurable_and_deduped():
    actor = make_actor(roles=("principal",))
    clock = Clock(AS_OF)
    audit, _, _ = gate_stack(clock)
    cal = _calendar(actor)
    assert cal.is_school_day("2026-12-10") is True
    assert cal.is_school_day("2026-12-02") is False  # holiday
    assert cal.is_school_day("2026-12-05") is False  # Saturday
    assert cal.is_short_day("2026-12-18") is True
    assert [w.kind for w in cal.active_windows("2026-12-15")] == ["term", "exam"]
    assert [w.kind for w in cal.upcoming_windows("2026-12-10", days=8)] == [
        "term",
        "exam",
        "report_cycle",
        "parent_evening",
    ]
    rhythm = cal.to_school_rhythm()
    assert rhythm.timezone == "Asia/Dubai"
    assert rhythm.next_school_day("2026-12-03").isoformat() == "2026-12-04"
    # Invalid config fails closed.
    with pytest.raises(ValueError):
        SchoolCalendarConfig(
            group_id=actor.group_id,
            school_id=actor.school_id,
            windows=(RhythmWindow("unknown_kind", "x", "2026-12-10"),),
        )
    with pytest.raises(ValueError):
        RhythmWindow("term", "bad", "2026-12-10", "2026-12-01")

    framework = TriggerFramework(calendar=cal, audit=audit, clock=clock)
    # On 2026-12-14 the exam window starts.
    exam_day = datetime(2026, 12, 14, 8, 0, tzinfo=AS_OF.tzinfo)
    fired = framework.due_triggers(exam_day)
    assert [e.kind for e in fired] == ["exam"]
    assert fired[0].group_id == actor.group_id
    # Deduped on second call.
    assert framework.due_triggers(exam_day) == ()
    # Event trigger deduped by key and audited.
    event1 = framework.emit_event(
        "policy.review_requested",
        {"policy_id": "syn-policy-1"},
        dedupe_key="policy-1:review",
        occurred_at=exam_day,
    )
    assert framework.emit_event(
        "policy.review_requested",
        {"policy_id": "syn-policy-1"},
        dedupe_key="policy-1:review",
        occurred_at=exam_day,
    ) == event1
    event_types = [e.event_type for e in audit.events()]
    assert "proactive.trigger.fired" in event_types
    assert sum(1 for t in event_types if t == "proactive.trigger.fired") == 2


def test_five_sentinels_are_read_only_deterministic_and_emit_justified_signals():
    dataset = generate()
    dataset = replace(
        dataset,
        markers={
            **dataset.markers,
            "admissions_funnel": {
                "enquiry": 40,
                "tour": 24,
                "application": 18,
                "offer": 8,
                "enrolled": 7,
            },
        },
    )
    before = copy.deepcopy(dataset)
    actor = make_actor(roles=("principal",))
    cal = _calendar(actor)
    sentinels = (
        AttendanceSentinel(),
        AcademicSentinel(),
        ClinicSentinel(),
        AdmissionsSentinel(),
        FinanceSentinel(),
    )
    assert [s.sentinel_id for s in sentinels] == [
        "attendance",
        "academic",
        "clinic",
        "admissions",
        "finance",
    ]
    signals_by_sentinel = {}
    for sentinel in sentinels:
        first = sentinel.evaluate(dataset, actor=actor, calendar=cal, now=AS_OF)
        second = sentinel.evaluate(dataset, actor=actor, calendar=cal, now=AS_OF)
        assert first == second
        assert first, f"{sentinel.sentinel_id} emitted no synthetic signal"
        for signal in first:
            assert signal.group_id == actor.group_id
            assert signal.school_id == actor.school_id
            assert signal.why_seeing_this.strip()
            assert signal.source_id.strip()
            assert signal.title.strip()
            assert 0.0 <= signal.impact <= 1.0
            assert 0.0 <= signal.urgency <= 1.0
            assert 0.0 < signal.effort <= 1.0
            assert 0.0 < signal.noise_risk <= 1.0
        signals_by_sentinel[sentinel.sentinel_id] = first
    # Dataset was not mutated by read-only sentinels.
    assert dataset == before
    # Cross-tenant sentinel execution is denied.
    other = make_actor(school_key="beta", roles=("principal",))
    other_cal = _calendar(other)
    with pytest.raises(TenantViolation):
        AttendanceSentinel().evaluate(dataset, actor=actor, calendar=other_cal, now=AS_OF)
    # Clinic never exposes free-text clinical notes.
    for signal in signals_by_sentinel["clinic"]:
        assert "[D4_MASKED]" not in signal.summary
        assert "flu_like" not in signal.summary
    # Finance is aggregate with small-cell protection.
    assert all("family_id" not in s.source_id for s in signals_by_sentinel["finance"])
    # Admissions funnel detects a low conversion stage and suppresses small cells.
    admissions = signals_by_sentinel["admissions"]
    assert all(s.source_id.startswith("admissions_funnel:") for s in admissions)
    # Removing the funnel marker yields no fabricated admissions signal.
    no_funnel = replace(
        dataset,
        markers={k: v for k, v in dataset.markers.items() if k != "admissions_funnel"},
    )
    assert AdmissionsSentinel().evaluate(no_funnel, actor=actor, calendar=cal, now=AS_OF) == ()


def test_priority_scoring_push_policy_digest_quiet_hours_urgent_feedback_and_telemetry():
    dataset = generate()
    actor = make_actor(roles=("attendance_officer", "principal"))
    clock = Clock(AS_OF)
    audit, _, _ = gate_stack(clock)
    cal = _calendar(actor)
    signals = AttendanceSentinel().evaluate(dataset, actor=actor, calendar=cal, now=AS_OF)
    engine = PriorityEngine()
    ranked = [engine.rank(s) for s in signals]
    first = ranked[0]
    expected = round(
        (first.signal.impact * first.signal.urgency * first.signal.role_relevance
         * first.signal.confidence * first.signal.actionability)
        / (first.signal.effort + first.signal.noise_risk),
        4,
    )
    assert first.score == expected
    assert first.bucket in ("DECIDE_NOW", "REVIEW_TODAY", "FYI", "WATCHING")
    # Bucket monotonicity.
    ordered = sorted(ranked, key=lambda r: r.score, reverse=True)
    buckets = [r.bucket for r in ordered]
    order = ["DECIDE_NOW", "REVIEW_TODAY", "FYI", "WATCHING"]
    assert [order.index(b) for b in buckets] == sorted(order.index(b) for b in buckets)

    policy = PushPolicy(
        max_push_per_role_per_day=1,
        max_per_family_per_day=1,
        quiet_start_hour=20,
        quiet_end_hour=7,
    )
    push = SignalPushService(audit=audit, calendar=cal, clock=clock, policy=policy)
    # First signal during school hours is pushed.
    morning = datetime(2026, 12, 10, 9, 0, tzinfo=AS_OF.tzinfo)
    d1 = push.submit(actor, first, now=morning)
    assert d1.disposition == "pushed"
    assert first.signal.role_ids
    # Second signal for same role/day is bundled into a digest, not silently dropped.
    second = ranked[1]
    d2 = push.submit(actor, second, now=morning)
    assert d2.disposition in ("digest_bundled", "family_anti_fatigue")
    assert d2.signal_id == second.signal.signal_id
    # Same family anti-fatigue blocks additional push for the family that day.
    if first.signal.family_id is not None:
        same_family = replace(
            second.signal,
            signal_id="sig-same-family",
            family_id=first.signal.family_id,
            role_ids=("attendance_officer",),
        )
        d_family = push.submit(
            actor, engine.rank(same_family), now=morning
        )
        assert d_family.disposition in ("family_anti_fatigue", "digest_bundled")
    # Quiet hours hold non-urgent pushes.
    night = datetime(2026, 12, 10, 20, 30, tzinfo=AS_OF.tzinfo)
    other_actor = make_actor(roles=("principal",))
    other_signals = FinanceSentinel().evaluate(
        dataset, actor=other_actor, calendar=_calendar(other_actor), now=AS_OF
    )
    night_signal = other_signals[0]
    push2 = SignalPushService(audit=audit, calendar=_calendar(other_actor), clock=clock, policy=policy)
    held = push2.submit(other_actor, engine.rank(night_signal), now=night)
    assert held.disposition == "held_quiet_hours"
    # Urgent bypass requires explicit reason and is audited.
    urgent_sig = replace(night_signal, signal_id="sig-urgent-1", urgent=True)
    no_reason = push2.submit(other_actor, engine.rank(urgent_sig), now=night)
    assert no_reason.disposition == "held_quiet_hours"
    bypass = push2.submit(
        other_actor,
        engine.rank(replace(urgent_sig, signal_id="sig-urgent-2")),
        now=night,
        urgent_bypass_reason="safeguarding immediate action",
    )
    assert bypass.disposition == "pushed"
    bypass_events = [e for e in audit.events() if e.event_type == "proactive.quiet_hours_bypass"]
    assert len(bypass_events) == 1
    assert bypass_events[0].payload["reason"] == "safeguarding immediate action"
    # Digest bundles held/budget signals for the role.
    digest = push.digest_for(actor, "attendance_officer", local_date="2026-12-10")
    assert any(item.signal.signal_id == second.signal.signal_id for item in digest)
    # Feedback accept/dismiss/snooze/correct.
    accepted = push.feedback(actor, first.signal.signal_id, "accept", now=morning)
    assert accepted.action == "accept"
    snoozed = push.feedback(actor, second.signal.signal_id, "snooze", snooze_hours=24, now=morning)
    assert snoozed.snoozed_until == (morning + timedelta(hours=24)).isoformat()
    third_sig = replace(ranked[1].signal, signal_id="sig-feedback-3", family_id=None)
    third = engine.rank(third_sig)
    push.submit(actor, third, now=datetime(2026, 12, 11, 9, 0, tzinfo=AS_OF.tzinfo))
    dismissed = push.feedback(actor, third_sig.signal_id, "dismiss", note="not actionable", now=morning)
    assert dismissed.action == "dismiss"
    corrected = push.feedback(
        actor, first.signal.signal_id, "correct", note="grade 8B only", now=morning
    )
    assert corrected.action == "correct"
    # Feedback and push decisions are audited and nothing silently dropped.
    event_types = [e.event_type for e in audit.events()]
    assert "proactive.feedback" in event_types
    assert "proactive.push.digest" in event_types or "proactive.signal.dispatched" in event_types
    report = push.report()
    assert report["total_signals"] == 1 + 1 + 1 + 1  # first, second, third on push
    assert sum(report["dispositions"].values()) == report["total_signals"]
    assert report["feedback"]["accept"] == 1
    assert report["feedback"]["dismiss"] == 1
    assert report["feedback"]["snooze"] == 1
    assert report["feedback"]["correct"] == 1
    # Telemetry precision/recall and throttling below 0.8 precision.
    metrics = push.evaluate_sentinel(
        "finance",
        predicted=("a", "b", "c", "d"),
        labelled=("a", "b", "x", "y"),
    )
    assert metrics.precision == 0.5 and metrics.recall == 0.5
    assert push.is_throttled("finance") is True
    report = push.report()
    assert "finance" in report["throttled_sentinels"]
    # A throttled sentinel keeps signals in shadow, never pushes.
    throttled_sig = replace(other_signals[0], signal_id="sig-throttle-check", sentinel_id="finance")
    push2.evaluate_sentinel("finance", predicted=("a", "b", "c", "d"), labelled=("a", "b", "x", "y"))
    shadow = push2.submit(
        other_actor,
        engine.rank(throttled_sig),
        now=datetime(2026, 12, 10, 9, 0, tzinfo=AS_OF.tzinfo),
    )
    assert shadow.disposition == "throttled_sentinel"
    # Cross-tenant feedback denied.
    beta_actor = make_actor(school_key="beta", roles=("principal",))
    with pytest.raises(TenantViolation):
        push.feedback(beta_actor, first.signal.signal_id, "accept", now=morning)


def test_closed_loop_case_requires_gate_outbox_owner_sla_and_learning(tmp_path=None):
    dataset = generate()
    actor = make_actor(roles=("principal",))
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    dispatcher.register(RecordingHandler("attendance_letter"))
    cal = _calendar(actor)
    signal = AttendanceSentinel().evaluate(dataset, actor=actor, calendar=cal, now=AS_OF)[0]
    cases = CaseLoopService(
        audit=audit,
        approvals=approvals,
        dispatcher=dispatcher,
        clock=clock,
    )
    with pytest.raises(ValueError):
        cases.open_case(
            actor,
            signal,
            owner_role="attendance_officer",
            owner_actor_id=None,
            sla_due_at=AS_OF + timedelta(days=2),
            now=clock(),
        )
    case = cases.open_case(
        actor,
        signal,
        owner_role="attendance_officer",
        owner_actor_id="syn-actor-alpha-attendance_officer",
        sla_due_at=AS_OF + timedelta(days=2),
        now=clock(),
    )
    assert case.state is CaseState.SIGNAL and case.thread_id.startswith("thread_case_")
    # Transition skipping is rejected.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.RECOMMEND, now=clock())
    clock.advance(minutes=5)
    case = cases.transition(actor, case.case_id, CaseState.INVESTIGATE, detail="evidence review", now=clock())
    case = cases.transition(actor, case.case_id, CaseState.RECOMMEND, detail="recommend notice", now=clock())
    # Owner task requires an owner.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.OWNER_TASK, now=clock())
    # Approval branch: stage, approve, dispatch through outbox.
    approval = approvals.stage(
        actor,
        action_type="attendance_letter",
        action_class=ActionClass.DRAFT_INTERNAL,
        autonomy_level=AutonomyLevel.L2,
        payload={"student_id": "synthetic"},
        destination="internal:draft",
        recipients=(),
        idempotency_key="case-loop-attendance-1",
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Draft attendance letter",
        now=clock(),
    )
    case = cases.transition(
        actor, case.case_id, CaseState.APPROVAL, approval_id=approval.id, now=clock()
    )
    # Execute is blocked until approval is approved and outbox succeeded.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.EXECUTE, now=clock())
    approvals.approve(actor, approval.id, reason="reviewed", now=clock())
    # Still blocked before actual outbox dispatch.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.EXECUTE, now=clock())
    dispatched = dispatcher.dispatch(
        actor, approval.id, approvals.get(actor, approval.id).approval_token, now=clock()
    )
    assert dispatched.record is not None and dispatched.record.status.value == "SUCCEEDED"
    case = cases.transition(
        actor,
        case.case_id,
        CaseState.EXECUTE,
        approval_id=approval.id,
        outbox_id=dispatched.record.id,
        now=clock(),
    )
    assert case.outbox_id == dispatched.record.id
    # Verify requires a verified outcome.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.VERIFY, now=clock())
    case = cases.transition(
        actor,
        case.case_id,
        CaseState.VERIFY,
        outcome="letter drafted and family contacted",
        verified=True,
        now=clock(),
    )
    # Follow-up requires a due date.
    with pytest.raises(CaseTransitionError):
        cases.transition(actor, case.case_id, CaseState.FOLLOW_UP, now=clock())
    case = cases.transition(
        actor,
        case.case_id,
        CaseState.FOLLOW_UP,
        follow_up_due_at=clock() + timedelta(days=7),
        now=clock(),
    )
    case = cases.transition(actor, case.case_id, CaseState.CLOSED, detail="follow-up complete", now=clock())
    case = cases.transition(
        actor,
        case.case_id,
        CaseState.LEARNED,
        learning_note="contact timing improved response",
        now=clock(),
    )
    assert case.state is CaseState.LEARNED
    assert len(case.decisions) == 8
    assert cases.learning_proposals(actor)[0].note == "contact timing improved response"
    event_types = [e.event_type for e in audit.events()]
    assert "case.opened" in event_types
    assert "case.transitioned" in event_types
    assert "case.learned" in event_types
    # Cross-tenant access denied.
    other = make_actor(school_key="beta", roles=("principal",))
    with pytest.raises(TenantViolation):
        cases.get_case(other, case.case_id)
    # SLA auto-escalation for an untouched case and no orphan tasks.
    clock.advance(hours=1)
    stale = cases.open_case(
        actor,
        signal,
        owner_role="attendance_officer",
        owner_actor_id="syn-actor-alpha-attendance_officer",
        sla_due_at=clock() + timedelta(hours=2),
        now=clock(),
    )
    escalated = cases.sweep_sla(now=clock() + timedelta(hours=3))
    assert len(escalated) == 1
    assert escalated[0].case_id == stale.case_id
    assert escalated[0].owner_role == "principal"
    assert escalated[0].escalation_level == 1
    assert any(e.event_type == "case.sla_escalated" for e in audit.events())
    assert len(cases.list_cases(actor)) == 2
