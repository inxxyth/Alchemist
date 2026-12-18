"""P5.19 — remaining five sentinels and unified proactive pipeline.

Synthetic/sandbox data only.  Deterministic, offline, no network/LLM calls.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.proactive.engine import (
    CaseState,
    PriorityEngine,
    ProactiveError,
    PushPolicy,
    RhythmWindow,
    SchoolCalendarConfig,
)
from domain_engines.proactive.extended_sentinels import (
    SENTINEL_IDS,
    ComplianceSentinel,
    DataHealthSentinel,
    ProactivePipeline,
    StaffingSentinel,
    TimetableOpsSentinel,
    WellbeingSafeguardingSentinel,
    build_default_registry,
    data_health_claim_caveat,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate

SCENARIO_MARKER_KEYS = (
    "wellbeing_reviews",
    "staffing_items",
    "timetable_entries",
    "ops_events",
    "compliance_items",
    "sync_failures",
    "mapping_drift",
    "missing_fields",
)

ALL_ROLES = (
    "principal",
    "attendance_officer",
    "head_of_year",
    "nurse",
    "head_of_clinic",
    "senco",
    "admissions",
    "registrar",
    "bursar",
    "finance",
    "designated_safeguarding_lead",
    "counselor",
    "deputy",
    "exams_officer",
    "operations",
    "hr",
    "compliance_officer",
    "it_admin",
    "dpo",
)

GOLDEN_EXPECTED = {
    "attendance": ("sig-attendance-ladder-syn-stu-alpha-8b-0001",),
    "academic": ("sig-academic-drop-8-Mathematics-syn-sec-alpha-8b",),
    "clinic": ("sig-clinic-consent-syn-con-alpha-0001",),
    "admissions": ("sig-admissions-drop-application",),
    "finance": ("sig-finance-overdue-aging",),
    "wellbeing_safeguarding": ("sig-wellbeing-review-wb-alpha-1",),
    "staffing": ("sig-staffing-cover_gap-staff-alpha-1",),
    "timetable_ops": (
        "sig-timetable-room-clash-2026-12-14-Hall B-tt-alpha-a-tt-alpha-b",
    ),
    "compliance": ("sig-compliance-policy_update-comp-alpha-1",),
    "data_health": ("sig-datahealth-failure-fail-alpha-1",),
}


def _calendar(actor, *, inspection_window: bool = True) -> SchoolCalendarConfig:
    windows = [
        RhythmWindow("term", "Term 1", "2026-09-07", "2026-12-18"),
        RhythmWindow("exam", "Midterm exams", "2026-12-14", "2026-12-16"),
        RhythmWindow("report_cycle", "Term 1 reports", "2026-12-17", "2026-12-18"),
        RhythmWindow("policy_review", "Policy review", "2027-01-18", "2027-01-22"),
    ]
    if inspection_window:
        windows.append(
            RhythmWindow("inspection", "Inspection prep", "2026-12-10", "2026-12-12")
        )
    return SchoolCalendarConfig(
        group_id=actor.group_id,
        school_id=actor.school_id,
        timezone="Asia/Dubai",
        academic_year="2026-2027",
        school_days=(0, 1, 2, 3, 4),
        holidays=frozenset({"2026-12-02", "2026-12-03"}),
        short_days=frozenset({"2026-12-18"}),
        windows=tuple(windows),
    )


def _actor(
    *,
    school_key: str = "alpha",
    roles: tuple[str, ...] = ("principal",),
):
    return make_actor(
        school_key=school_key,
        roles=roles,
        scopes=(f"school:syn-school-{school_key}",),
    )


def _broad_actor(*, school_key: str = "alpha"):
    return _actor(school_key=school_key, roles=ALL_ROLES)


def _clean_dataset():
    """Quiet synthetic school: no planted scenarios, all syncs fresh."""
    base = generate()
    fresh_sync = tuple(
        replace(s, last_success_at=AS_OF - timedelta(hours=1), as_of=AS_OF)
        for s in base.sync_status
    )
    events = tuple(
        replace(
            e,
            code="P" if e.code == "A" else e.code,
            minutes_late=None if e.code == "A" else e.minutes_late,
        )
        for e in base.attendance_events
    )
    markers = {
        key: value
        for key, value in base.markers.items()
        if key not in SCENARIO_MARKER_KEYS and key != "admissions_funnel"
    }
    return replace(
        base,
        attendance_events=events,
        assessments=(),
        grades=(),
        clinic_visits=(),
        consents=(),
        fee_invoices=(),
        sync_status=fresh_sync,
        markers=markers,
    )


def _wellbeing_rows(school_key: str = "alpha") -> list[dict[str, Any]]:
    return [
        {
            "review_id": f"wb-{school_key}-1",
            "school_id": f"syn-school-{school_key}",
            "student_id": f"syn-stu-{school_key}-8b-0001",
            "section_id": f"syn-sec-{school_key}-8b",
            "indicators": ["attendance", "clinic", "behaviour"],
            # Poison fields must never appear in any emitted signal.
            "diagnosis": "SYNTHETIC-DIAGNOSIS-DO-NOT-USE",
            "risk_level": "HIGH-RISK-LABEL",
            "clinical_note": "D4-SECRET-CLINICAL-NOTE",
            "note": "synthetic free text not for output",
        }
    ]


def _staffing_rows(
    school_key: str = "alpha", *, count: int = 1
) -> list[dict[str, Any]]:
    return [
        {
            "item_id": f"staff-{school_key}-{idx}",
            "school_id": f"syn-school-{school_key}",
            "kind": "cover_gap",
            "staff_id": f"syn-staff-{school_key}-000{idx}",
            "date": "2026-12-11",
            "lessons_unassigned": idx,
            "section_id": f"syn-sec-{school_key}-8b",
        }
        for idx in range(1, count + 1)
    ]


def _timetable_markers(school_key: str = "alpha") -> dict[str, Any]:
    sid = f"syn-school-{school_key}"
    return {
        "timetable_entries": [
            {
                "entry_id": f"tt-{school_key}-a",
                "school_id": sid,
                "date": "2026-12-14",
                "room": "Hall B",
                "start": "09:00",
                "end": "10:00",
            },
            {
                "entry_id": f"tt-{school_key}-b",
                "school_id": sid,
                "date": "2026-12-14",
                "room": "Hall B",
                "start": "09:30",
                "end": "10:30",
            },
        ]
    }


def _compliance_rows(
    school_key: str = "alpha", *, item_id: str | None = None
) -> list[dict[str, Any]]:
    return [
        {
            "item_id": item_id or f"comp-{school_key}-1",
            "school_id": f"syn-school-{school_key}",
            "kind": "policy_update",
            "title": "Synthetic policy review",
            "due_date": "2026-12-15",
            "policy_document_id": "synthetic-policy-attendance",
            "clause_id": "C1",
        }
    ]


def _sync_failure_rows(school_key: str = "alpha") -> list[dict[str, Any]]:
    return [
        {
            "failure_id": f"fail-{school_key}-1",
            "school_id": f"syn-school-{school_key}",
            "source_system": "synthetic-sis",
            "dataset": "attendance",
            "error_code": "SYN_SYNC_TIMEOUT",
        }
    ]


def _scenario_dataset():
    base = _clean_dataset()
    markers = dict(base.markers)
    markers["wellbeing_reviews"] = _wellbeing_rows("alpha")
    markers["staffing_items"] = _staffing_rows("alpha")
    markers.update(_timetable_markers("alpha"))
    markers["compliance_items"] = _compliance_rows("alpha")
    markers["sync_failures"] = _sync_failure_rows("alpha")
    return replace(base, markers=markers)


def _golden_dataset():
    base = generate()
    events = tuple(
        e
        for e in base.attendance_events
        if e.school_id == "syn-school-alpha"
        and e.student_id == "syn-stu-alpha-8b-0001"
    )
    assessment_ids = (
        "syn-asm-alpha-8-math-u4",
        "syn-asm-alpha-8-math-u5",
    )
    assessments = tuple(
        a
        for a in base.assessments
        if a.school_id == "syn-school-alpha"
        and a.assessment_id in assessment_ids
    )
    grades = tuple(
        g
        for g in base.grades
        if g.school_id == "syn-school-alpha"
        and g.section_id == "syn-sec-alpha-8b"
        and g.assessment_id in assessment_ids
    )
    consents = tuple(
        c for c in base.consents if c.consent_id == "syn-con-alpha-0001"
    )
    fee_invoices = tuple(
        f
        for f in base.fee_invoices
        if f.school_id == "syn-school-alpha" and f.status == "overdue"
    )
    fresh_sync = tuple(
        replace(s, last_success_at=AS_OF - timedelta(hours=1), as_of=AS_OF)
        for s in base.sync_status
    )
    markers = {
        key: value
        for key, value in base.markers.items()
        if key not in SCENARIO_MARKER_KEYS
    }
    markers["admissions_funnel"] = {
        "enquiry": 20,
        "tour": 18,
        "application": 8,
        "offer": 8,
        "enrolled": 8,
    }
    markers["wellbeing_reviews"] = _wellbeing_rows("alpha")
    markers["staffing_items"] = _staffing_rows("alpha")
    markers.update(_timetable_markers("alpha"))
    markers["compliance_items"] = _compliance_rows("alpha")
    markers["sync_failures"] = _sync_failure_rows("alpha")
    return replace(
        base,
        attendance_events=events,
        assessments=assessments,
        grades=grades,
        clinic_visits=(),
        consents=consents,
        fee_invoices=fee_invoices,
        sync_status=fresh_sync,
        markers=markers,
    )


def test_all_ten_sentinels_emit_nothing_on_quiet_clean_data_and_are_registered():
    dataset = _clean_dataset()
    before = copy.deepcopy(dataset)
    actor = _broad_actor()
    calendar = _calendar(actor)
    registry = build_default_registry()
    assert registry.sentinel_ids == SENTINEL_IDS
    assert len(registry) == 10
    assert set(registry.sentinel_ids) == {
        "attendance",
        "academic",
        "clinic",
        "admissions",
        "finance",
        "wellbeing_safeguarding",
        "staffing",
        "timetable_ops",
        "compliance",
        "data_health",
    }
    for spec in registry:
        assert (
            spec.sentinel.evaluate(
                dataset, actor=actor, calendar=calendar, now=AS_OF
            )
            == ()
        )
    assert (
        registry.evaluate_all(dataset, actor=actor, calendar=calendar, now=AS_OF)
        == ()
    )
    assert dataset == before


def test_each_new_sentinel_emits_expected_signal_with_source_refs_and_why():
    dataset = _scenario_dataset()
    before = copy.deepcopy(dataset)
    actor = _broad_actor()
    calendar = _calendar(actor)
    registry = build_default_registry()
    expected_sources = {
        "wellbeing_safeguarding": "wellbeing_review:wb-alpha-1",
        "staffing": "staffing:staff-alpha-1",
        "timetable_ops": "room_clash:2026-12-14:Hall B:tt-alpha-a:tt-alpha-b",
        "compliance": "compliance:comp-alpha-1",
        "data_health": "sync_failure:synthetic-sis:attendance:fail-alpha-1",
    }
    for sentinel_id, expected_source in expected_sources.items():
        sentinel = registry.sentinel(sentinel_id)
        first = sentinel.evaluate(
            dataset, actor=actor, calendar=calendar, now=AS_OF
        )
        second = sentinel.evaluate(
            dataset, actor=actor, calendar=calendar, now=AS_OF
        )
        assert first == second
        assert len(first) == 1, f"{sentinel_id} emitted {len(first)} signals"
        signal = first[0]
        assert signal.sentinel_id == sentinel_id
        assert signal.group_id == actor.group_id
        assert signal.school_id == actor.school_id
        assert signal.why_seeing_this.strip()
        assert signal.source_type.strip()
        assert signal.source_id == expected_source
        assert signal.evidence_refs
        assert signal.title.strip() and signal.summary.strip()
        assert signal.labels
        for name in (
            "impact",
            "urgency",
            "role_relevance",
            "confidence",
            "actionability",
        ):
            assert 0.0 <= getattr(signal, name) <= 1.0
        assert 0.0 < signal.effort <= 1.0
        assert 0.0 < signal.noise_risk <= 1.0
    assert dataset == before


def test_wellbeing_safeguarding_is_human_led_advisory_and_suppresses_d4_for_roles():
    base = _clean_dataset()
    dataset = replace(base, markers={"wellbeing_reviews": _wellbeing_rows("alpha")})
    dsl = _actor(roles=("designated_safeguarding_lead",))
    calendar = _calendar(dsl)
    sentinel = WellbeingSafeguardingSentinel()
    signals = sentinel.evaluate(
        dataset, actor=dsl, calendar=calendar, now=AS_OF
    )
    assert len(signals) == 1
    signal = signals[0]
    assert set(signal.role_ids) == {
        "designated_safeguarding_lead",
        "counselor",
    }
    labels = set(signal.labels)
    assert {"human_led", "advisory_only", "no_automated_decision"} <= labels
    rendered = " ".join(
        (
            signal.title,
            signal.summary,
            signal.why_seeing_this,
            *signal.labels,
            *signal.evidence_refs,
        )
    ).lower()
    for banned in (
        "diagnosis",
        "d4-secret",
        "high-risk-label",
        "risk_level",
        "at risk",
        "problem student",
        "clinical_note",
    ):
        assert banned not in rendered
    assert "SYNTHETIC-DIAGNOSIS" not in str(signal.to_dict())

    # Unauthorised role (counseling = N) receives no student detail at all.
    teacher = _actor(roles=("teacher",))
    assert (
        sentinel.evaluate(
            dataset, actor=teacher, calendar=_calendar(teacher), now=AS_OF
        )
        == ()
    )
    # Principal has masked/trends access only: aggregate signal, no identifiers.
    principal = _actor(roles=("principal",))
    masked = sentinel.evaluate(
        dataset, actor=principal, calendar=_calendar(principal), now=AS_OF
    )
    assert len(masked) == 1
    masked_text = str(masked[0].to_dict())
    assert "syn-stu" not in masked_text
    assert "syn-sec" not in masked_text
    assert masked[0].source_id == "wellbeing_reviews"
    assert "d4_masked_for_role" in masked[0].labels

    # Pipeline creates a human-led case/handoff and no approval/auto-action.
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        approvals=approvals,
        dispatcher=dispatcher,
    )
    run = pipeline.run(dsl, now=AS_OF)
    assert len(run.signals) == 1
    assert len(run.cases) == 1
    case = run.cases[0]
    assert case.state is CaseState.SIGNAL
    assert case.owner_role == "designated_safeguarding_lead"
    assert case.decisions == ()
    assert len(run.handoffs) == 1
    assert run.handoffs[0].human_led is True
    assert approvals.list_pending(dsl) == ()
    assert not any(
        event.event_type.startswith("approval")
        for event in audit.events()
    )


def test_compliance_missing_policy_source_is_caveat_not_invented_clause():
    base = _clean_dataset()
    rows = [
        {
            "item_id": "comp-missing",
            "school_id": "syn-school-alpha",
            "kind": "policy_update",
            "title": "Synthetic policy update",
            "due_date": "2026-12-15",
            "policy_document_id": "missing-policy-source",
            "claimed_clause": "Synthetic Fake Clause 99.9: invented duty",
            "clause_text": "SYNTHETIC INVENTED CLAUSE TEXT DO NOT CITE",
        },
        {
            "item_id": "comp-valid",
            "school_id": "syn-school-alpha",
            "kind": "policy_update",
            "title": "Synthetic attendance policy review",
            "due_date": "2026-12-16",
            "policy_document_id": "synthetic-policy-attendance",
            "clause_id": "C1",
        },
        {
            "item_id": "comp-bad-clause",
            "school_id": "syn-school-alpha",
            "kind": "policy_update",
            "title": "Synthetic clause check",
            "due_date": "2026-12-15",
            "policy_document_id": "synthetic-policy-attendance",
            "clause_id": "C99",
        },
        {
            "item_id": "comp-inspection",
            "school_id": "syn-school-alpha",
            "kind": "inspection",
            "title": "Synthetic inspection preparation",
            "due_date": "2026-12-20",
        },
        {
            "item_id": "comp-far",
            "school_id": "syn-school-alpha",
            "kind": "reporting",
            "title": "Synthetic far future reporting",
            "due_date": "2027-02-01",
        },
    ]
    dataset = replace(base, markers={"compliance_items": rows})
    actor = _broad_actor()
    signals = ComplianceSentinel(horizon_days=14).evaluate(
        dataset, actor=actor, calendar=_calendar(actor), now=AS_OF
    )
    by_source = {s.source_id: s for s in signals}
    assert set(by_source) == {
        "compliance:comp-missing",
        "compliance:comp-valid",
        "compliance:comp-bad-clause",
        "compliance:comp-inspection",
    }
    assert "compliance:comp-far" not in by_source

    missing = by_source["compliance:comp-missing"]
    assert {
        "policy_source_unavailable",
        "caveat",
        "no_invented_clause",
        "refusal_no_policy_source",
    } <= set(missing.labels)
    missing_text = str(missing.to_dict())
    assert "Fake Clause" not in missing_text
    assert "99.9" not in missing_text
    assert "INVENTED CLAUSE" not in missing_text
    assert missing.evidence_refs == ("compliance_item:comp-missing",)
    assert "no policy clause is cited" in missing.summary.lower()

    bad_clause = by_source["compliance:comp-bad-clause"]
    assert {"clause_not_found", "caveat", "no_invented_clause"} <= set(
        bad_clause.labels
    )
    assert "C99" not in " ".join(
        (bad_clause.title, bad_clause.summary, bad_clause.why_seeing_this)
    )
    assert not any(ref.startswith("clause:") for ref in bad_clause.evidence_refs)

    valid = by_source["compliance:comp-valid"]
    assert "policy_source_verified" in valid.labels
    assert "C1" in valid.summary
    assert "revision 1.1" in valid.summary
    assert any(
        ref.startswith("policy:synthetic-policy-attendance:1.1")
        for ref in valid.evidence_refs
    )
    assert any(
        ref.startswith("clause:synthetic-policy-attendance:1.1:C1")
        for ref in valid.evidence_refs
    )

    inspection = by_source["compliance:comp-inspection"]
    assert set(inspection.labels) == {"compliance", "inspection"}
    assert "no policy clause is cited" in inspection.summary.lower()


def test_data_health_stale_failed_mapping_and_missing_fields_block_claims_with_caveat():
    base = _clean_dataset()
    sync_rows = tuple(
        replace(s, last_success_at=AS_OF - timedelta(hours=10))
        if s.school_id == "syn-school-alpha" and s.dataset == "attendance"
        else s
        for s in base.sync_status
    )
    markers = {
        "sync_failures": _sync_failure_rows("alpha"),
        "mapping_drift": [
            {
                "drift_id": "drift-alpha-1",
                "school_id": "syn-school-alpha",
                "dataset": "gradebook",
                "field": "grade_code",
            }
        ],
        "missing_fields": [
            {
                "issue_id": "missing-alpha-1",
                "school_id": "syn-school-alpha",
                "dataset": "fees",
                "entity": "invoice",
                "field": "due_date",
                "missing_count": 3,
            }
        ],
    }
    dataset = replace(base, sync_status=sync_rows, markers=markers)
    actor = _broad_actor()
    signals = DataHealthSentinel().evaluate(
        dataset, actor=actor, calendar=_calendar(actor), now=AS_OF
    )
    source_types = {s.source_type for s in signals}
    assert {
        "data_health_stale",
        "data_health_sync_failure",
        "data_health_mapping_drift",
        "data_health_missing_fields",
    } <= source_types
    assert len(signals) == 4
    for signal in signals:
        assert "claims_blocked" in signal.labels
        assert "caveat" in signal.labels
        assert any(label.startswith("blocks:") for label in signal.labels)
        assert "blocked with a caveat" in signal.summary.lower()
    caveat = data_health_claim_caveat(signals, dataset="attendance")
    assert caveat is not None
    assert "attendance" in caveat
    assert data_health_claim_caveat(signals, dataset="gradebook") is not None
    assert data_health_claim_caveat(signals, dataset="fees") is not None
    assert data_health_claim_caveat(signals, dataset="roster") is None
    # Fresh quiet data emits no data-health signal.
    fresh_actor = _broad_actor()
    assert (
        DataHealthSentinel().evaluate(
            _clean_dataset(),
            actor=fresh_actor,
            calendar=_calendar(fresh_actor),
            now=AS_OF,
        )
        == ()
    )


def test_priority_bucket_noise_budget_dedupe_and_no_silent_drops():
    base = _clean_dataset()
    dataset = replace(base, markers={"staffing_items": _staffing_rows("alpha", count=2)})
    actor = _broad_actor()
    calendar = _calendar(actor)
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        approvals=approvals,
        dispatcher=dispatcher,
        noise_budgets={"staffing": 1},
    )
    run = pipeline.run(actor, now=AS_OF)
    assert len(run.signals) == 2
    assert len(run.deliveries) == 1
    assert len(run.cases) == 1
    assert len(run.tasks) == 1
    assert len(run.handoffs) == 1
    assert run.suppressed == 1
    suppressed = [b for b in run.backlog if b.disposition == "noise_budget_suppressed"]
    assert len(suppressed) == 1
    assert "noise budget" in suppressed[0].reason.lower()
    assert len(pipeline.queued_signals(actor)) == 1
    assert any(
        e.event_type == "proactive.signal.queued" for e in audit.events()
    )

    ranked = run.ranked[0]
    expected_score = PriorityEngine.score(ranked.signal)
    assert ranked.score == expected_score
    assert ranked.bucket == PriorityEngine().bucket_for(expected_score)
    assert ranked.bucket in (
        "DECIDE_NOW",
        "REVIEW_TODAY",
        "FYI",
        "WATCHING",
    )
    card_ids = {card.card_id for card in run.today.cards}
    assert ranked.signal.signal_id in card_ids
    suppressed_signal = next(
        s for s in run.signals if s.signal_id == suppressed[0].signal_id
    )
    assert suppressed_signal.signal_id not in card_ids

    # Second run: all signals are deduped by dedupe key, never duplicated.
    run2 = pipeline.run(actor, now=AS_OF)
    assert run2.signals == ()
    assert run2.deliveries == ()
    assert run2.cases == ()
    assert run2.tasks == ()
    assert run2.today.empty is True
    assert run2.duplicates == 2
    assert all(b.disposition == "duplicate_suppressed" for b in run2.backlog)
    assert len(run2.backlog) == 2
    assert audit.count("proactive.signal.deduped") == 2
    assert len(pipeline.list_cases(actor)) == 1


def test_push_policy_budget_quiet_hours_and_antifatigue_record_dispositions():
    base = _clean_dataset()
    dataset = replace(
        base, markers={"staffing_items": _staffing_rows("alpha", count=2)}
    )
    actor = _broad_actor()
    calendar = _calendar(actor)
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    policy = PushPolicy(
        max_push_per_role_per_day=1,
        max_per_family_per_day=1,
        quiet_start_hour=20,
        quiet_end_hour=7,
    )
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        policy=policy,
        approvals=approvals,
        dispatcher=dispatcher,
    )
    run = pipeline.run(actor, now=AS_OF)
    assert len(run.deliveries) == 2
    assert run.deliveries[0].disposition == "pushed"
    assert run.deliveries[1].disposition == "digest_bundled"
    assert any(
        item.disposition == "digest_bundled" and "push budget" in item.reason.lower()
        for item in run.backlog
    )
    assert len(run.signals) == len(run.deliveries)

    # Quiet hours: held push still appears in Today and is queued in backlog.
    night = datetime(2026, 12, 10, 20, 30, tzinfo=AS_OF.tzinfo)
    clock2 = Clock(night)
    audit2, approvals2, dispatcher2 = gate_stack(clock2)
    night_sync = tuple(
        replace(
            s,
            last_success_at=night - timedelta(hours=1),
            as_of=night,
        )
        for s in base.sync_status
    )
    quiet_ds = replace(
        base,
        markers={"staffing_items": _staffing_rows("alpha", count=1)},
        sync_status=night_sync,
    )
    quiet_pipeline = ProactivePipeline(
        dataset=quiet_ds,
        calendar=calendar,
        audit=audit2,
        clock=clock2,
        policy=PushPolicy(quiet_start_hour=20, quiet_end_hour=7),
        approvals=approvals2,
        dispatcher=dispatcher2,
    )
    quiet_run = quiet_pipeline.run(actor, now=night)
    assert len(quiet_run.deliveries) == 1
    assert quiet_run.deliveries[0].disposition == "held_quiet_hours"
    assert len(quiet_run.backlog) == 1
    assert quiet_run.backlog[0].disposition == "held_quiet_hours"
    assert "quiet hours" in quiet_run.backlog[0].reason.lower()
    assert len(quiet_run.today.cards) >= 1
    assert any(
        e.event_type == "proactive.signal.queued" for e in audit2.events()
    )


def test_feedback_dispositions_update_sentinel_telemetry():
    base = _clean_dataset()
    dataset = replace(
        base, markers={"staffing_items": _staffing_rows("alpha", count=2)}
    )
    actor = _broad_actor()
    calendar = _calendar(actor)
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        approvals=approvals,
        dispatcher=dispatcher,
    )
    run = pipeline.run(actor, now=AS_OF)
    assert len(run.signals) == 2
    first, second = run.signals[0], run.signals[1]

    accepted = pipeline.feedback(
        actor, first.signal_id, "accept", note="useful", now=AS_OF
    )
    dismissed = pipeline.feedback(
        actor, second.signal_id, "dismiss", note="not actionable", now=AS_OF
    )
    corrected = pipeline.feedback(
        actor, first.signal_id, "correct", note="owner changed", now=AS_OF
    )
    snoozed = pipeline.feedback(
        actor, second.signal_id, "snooze", snooze_hours=24, now=AS_OF
    )
    assert [r.action for r in (accepted, dismissed, corrected, snoozed)] == [
        "accept",
        "dismiss",
        "correct",
        "snooze",
    ]
    assert snoozed.snoozed_until == (AS_OF + timedelta(hours=24)).isoformat()
    report = pipeline.report(actor)
    telemetry = report["feedback_telemetry"]["staffing"]
    assert telemetry["accept"] == 1
    assert telemetry["dismiss"] == 1
    assert telemetry["correct"] == 1
    assert telemetry["snooze"] == 1
    assert telemetry["total"] == 4
    assert telemetry["acceptance_rate"] == 0.5
    assert audit.count("proactive.feedback") == 4


def test_golden_labelled_precision_recall_gate_and_threshold_throttling():
    dataset = _golden_dataset()
    actor = _broad_actor()
    calendar = _calendar(actor)
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        policy=PushPolicy(precision_threshold=0.8, recall_threshold=0.8),
        approvals=approvals,
        dispatcher=dispatcher,
    )
    signals = pipeline.registry.evaluate_all(
        dataset, actor=actor, calendar=calendar, now=AS_OF
    )
    predicted: dict[str, tuple[str, ...]] = {}
    for signal in signals:
        predicted.setdefault(signal.sentinel_id, ())
        predicted[signal.sentinel_id] = predicted[signal.sentinel_id] + (
            signal.signal_id,
        )
    assert set(predicted) == set(SENTINEL_IDS)
    for sentinel_id, expected in GOLDEN_EXPECTED.items():
        assert set(predicted[sentinel_id]) == set(expected), sentinel_id
        metrics = pipeline.evaluate_golden(
            sentinel_id,
            predicted=predicted[sentinel_id],
            labelled=expected,
        )
        assert metrics.precision >= 0.8
        assert metrics.recall >= 0.8
        assert metrics.throttled is False
        assert pipeline.push_service.is_throttled(sentinel_id) is False

    # Below-threshold sentinel is throttled to shadow mode.
    bad = pipeline.evaluate_golden(
        "finance",
        predicted=("wrong-a", "wrong-b"),
        labelled=GOLDEN_EXPECTED["finance"],
    )
    assert bad.precision == 0.0 and bad.recall == 0.0
    assert bad.throttled is True
    assert pipeline.push_service.is_throttled("finance") is True

    run = pipeline.run(actor, now=AS_OF)
    finance_deliveries = [
        d for d in run.deliveries if d.sentinel_id == "finance"
    ]
    assert len(finance_deliveries) == 1
    assert finance_deliveries[0].disposition == "throttled_sentinel"
    finance_signal_ids = set(GOLDEN_EXPECTED["finance"])
    card_ids = {card.card_id for card in run.today.cards}
    assert card_ids.isdisjoint(finance_signal_ids)
    assert all(case.signal_id not in finance_signal_ids for case in run.cases)
    assert any(
        item.disposition == "throttled_sentinel"
        and "precision/recall" in item.reason
        for item in run.backlog
    )
    non_finance_cards = card_ids & {
        signal_id
        for ids in GOLDEN_EXPECTED.values()
        for signal_id in ids
        if signal_id not in finance_signal_ids
    }
    assert len(non_finance_cards) == 9
    report = pipeline.report(actor)
    assert report["sentinel_metrics"]["finance"]["throttled"] is True


def test_full_pipeline_wires_ten_sentinels_to_today_cases_tasks_handoffs():
    dataset = _golden_dataset()
    before = copy.deepcopy(dataset)
    actor = _broad_actor()
    calendar = _calendar(actor)
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=calendar,
        audit=audit,
        clock=clock,
        approvals=approvals,
        dispatcher=dispatcher,
    )
    run = pipeline.run(actor, now=AS_OF)
    assert any(trigger.kind == "inspection" for trigger in run.triggers)
    assert any(
        event.event_type == "proactive.trigger.fired" for event in audit.events()
    )
    assert {signal.sentinel_id for signal in run.signals} == set(SENTINEL_IDS)
    assert len(run.signals) == 10
    assert len(run.ranked) == 10
    assert len(run.deliveries) == 10
    for ranked in run.ranked:
        assert ranked.score == PriorityEngine.score(ranked.signal)
        assert ranked.bucket == PriorityEngine().bucket_for(ranked.score)
    signal_ids = {signal.signal_id for signal in run.signals}
    card_ids = {card.card_id for card in run.today.cards}
    assert len(card_ids & signal_ids) == 10
    assert run.today.empty is False
    assert sum(run.today.counts.values()) == len(run.today.cards)

    registry = pipeline.registry
    assert len(run.cases) == 10
    assert len(run.tasks) == 10
    assert len(run.handoffs) == 10
    cases_by_signal = {case.signal_id: case for case in run.cases}
    handoffs_by_signal = {handoff.signal_id: handoff for handoff in run.handoffs}
    tasks_by_signal = {task.source_id: task for task in run.tasks}
    for signal in run.signals:
        spec = registry.spec(signal.sentinel_id)
        case = cases_by_signal[signal.signal_id]
        assert case.state is CaseState.SIGNAL
        assert case.owner_role == spec.owner_role
        assert case.owner_actor_id
        assert datetime.fromisoformat(case.sla_due_at) > AS_OF
        assert case.thread_id == f"thread_{case.case_id}"
        handoff = handoffs_by_signal[signal.signal_id]
        assert handoff.case_id == case.case_id
        assert handoff.owner_role == spec.owner_role
        assert handoff.owner_actor_id == case.owner_actor_id
        assert handoff.sla_due_at == case.sla_due_at
        assert handoff.follow_up_days == spec.follow_up_days
        assert handoff.human_led == spec.human_led
        task = tasks_by_signal[signal.source_id]
        assert task.owner_role == spec.owner_role
        assert task.owner_actor_id == case.owner_actor_id
        assert task.status == "OPEN"
        assert task.due_date == calendar.local_date(
            datetime.fromisoformat(case.sla_due_at)
        ).isoformat()
    assert sum(1 for h in run.handoffs if h.human_led) == 1
    assert any(
        h.human_led and h.sentinel_id == "wellbeing_safeguarding"
        for h in run.handoffs
    )

    # No approvals staged/executed, no direct side effects, dataset immutable.
    assert approvals.list_pending(actor) == ()
    assert not any(
        event.event_type.startswith(("approval.", "outbox."))
        for event in audit.events()
    )
    assert dataset == before

    # SLA sweep escalates untouched cases to the principal, audited.
    escalated = pipeline.sweep_sla(now=AS_OF + timedelta(days=4))
    assert len(escalated) == 10
    assert all(
        case.owner_role == "principal" and case.escalation_level == 1
        for case in escalated
    )
    assert audit.count("case.sla_escalated") == 10


def test_tenant_isolation_between_schools_for_signals_today_and_cases():
    base = _clean_dataset()
    dataset = replace(
        base,
        markers={
            "staffing_items": [
                {
                    "item_id": "staff-alpha-iso",
                    "school_id": "syn-school-alpha",
                    "kind": "cover_gap",
                    "staff_id": "syn-staff-alpha-0001",
                    "date": "2026-12-11",
                    "lessons_unassigned": 1,
                },
                {
                    "item_id": "staff-beta-iso",
                    "school_id": "syn-school-beta",
                    "kind": "cover_gap",
                    "staff_id": "syn-staff-beta-0001",
                    "date": "2026-12-11",
                    "lessons_unassigned": 1,
                },
            ]
        },
    )
    alpha_actor = _actor(
        school_key="alpha", roles=("principal", "deputy", "hr")
    )
    beta_actor = _actor(
        school_key="beta", roles=("principal", "deputy", "hr")
    )
    alpha_clock = Clock(AS_OF)
    alpha_audit, alpha_approvals, alpha_dispatcher = gate_stack(alpha_clock)
    alpha_pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=_calendar(alpha_actor),
        audit=alpha_audit,
        clock=alpha_clock,
        approvals=alpha_approvals,
        dispatcher=alpha_dispatcher,
    )
    beta_clock = Clock(AS_OF)
    beta_audit, beta_approvals, beta_dispatcher = gate_stack(beta_clock)
    beta_pipeline = ProactivePipeline(
        dataset=dataset,
        calendar=_calendar(beta_actor),
        audit=beta_audit,
        clock=beta_clock,
        approvals=beta_approvals,
        dispatcher=beta_dispatcher,
    )
    alpha_run = alpha_pipeline.run(alpha_actor, now=AS_OF)
    beta_run = beta_pipeline.run(beta_actor, now=AS_OF)
    assert [s.source_id for s in alpha_run.signals] == [
        "staffing:staff-alpha-iso"
    ]
    assert [s.source_id for s in beta_run.signals] == [
        "staffing:staff-beta-iso"
    ]
    assert all(
        s.school_id == "syn-school-alpha" for s in alpha_run.signals
    )
    assert all(s.school_id == "syn-school-beta" for s in beta_run.signals)
    assert alpha_run.today.school_id == "syn-school-alpha"
    assert beta_run.today.school_id == "syn-school-beta"
    assert all(
        "beta" not in case.school_id and "beta" not in case.case_id
        for case in alpha_pipeline.list_cases(alpha_actor)
    )
    assert all(
        case.school_id == "syn-school-beta"
        for case in beta_pipeline.list_cases(beta_actor)
    )
    # Cross-tenant run and feedback are denied.
    with pytest.raises(TenantViolation):
        alpha_pipeline.run(beta_actor, now=AS_OF)
    with pytest.raises(TenantViolation):
        alpha_pipeline.feedback(
            beta_actor, alpha_run.signals[0].signal_id, "accept", now=AS_OF
        )
    with pytest.raises(TenantViolation):
        alpha_pipeline.queued_signals(beta_actor)
    # Unregistered sentinel / unknown signal fail closed without leaking.
    with pytest.raises(ProactiveError):
        alpha_pipeline.registry.spec("not_a_sentinel")
    with pytest.raises(ProactiveError):
        alpha_pipeline.feedback(
            alpha_actor, "sig-does-not-exist", "accept", now=AS_OF
        )
