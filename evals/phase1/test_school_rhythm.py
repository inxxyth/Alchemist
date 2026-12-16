"""Phase 1 P1.8 — configured SchoolRhythm calendar in Today."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from alan_platform.tenancy import TenantViolation
from domain_engines.proactive.rhythm import RhythmError, SchoolRhythm
from domain_engines.proactive.today import TodayService
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _rhythm() -> SchoolRhythm:
    return SchoolRhythm(
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        timezone="Asia/Dubai",
        school_days=(0, 1, 2, 3, 4),
        term_start=date(2026, 9, 1),
        term_end=date(2026, 12, 18),
        holidays=frozenset({"2026-12-02", "2026-12-03"}),
    )


def test_school_rhythm_handles_weekends_holidays_terms_and_timezone():
    rhythm = _rhythm()
    assert rhythm.is_school_day(date(2026, 12, 1)) is True  # Tuesday
    assert rhythm.is_school_day(date(2026, 12, 2)) is False  # configured holiday
    assert rhythm.is_school_day(date(2026, 12, 5)) is False  # Saturday
    assert rhythm.is_school_day(date(2026, 8, 31)) is False  # before term
    assert rhythm.is_school_day(date(2026, 12, 21)) is False  # after term
    assert rhythm.next_school_day(date(2026, 12, 4)) == date(2026, 12, 4)
    assert rhythm.next_school_day(date(2026, 12, 5)) == date(2026, 12, 7)
    assert rhythm.next_school_day(date(2026, 12, 1)) == date(2026, 12, 1)
    assert rhythm.school_days_between(date(2026, 12, 1), date(2026, 12, 8)) == 4
    # 21:00 UTC on Friday is already Saturday in Asia/Dubai.
    ts = datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc)
    assert rhythm.local_date(ts) == date(2026, 12, 5)
    assert rhythm.is_school_day(ts) is False
    with pytest.raises(RhythmError):
        rhythm.next_school_day(date(2026, 12, 21))
    with pytest.raises(RhythmError):
        SchoolRhythm(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            timezone="Not/AZone",
        )
    with pytest.raises(RhythmError):
        SchoolRhythm(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            school_days=(),
        )
    with pytest.raises(RhythmError):
        SchoolRhythm(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            term_start=date(2026, 12, 20),
            term_end=date(2026, 12, 1),
        )


def test_today_includes_school_rhythm_context_and_checks_tenant():
    rhythm = _rhythm()
    clock = Clock(AS_OF)
    _, approvals, _ = gate_stack(clock)
    principal = make_actor(roles=("principal",))
    service = TodayService(approvals=approvals, rhythm=rhythm, clock=clock)
    # AS_OF is 2026-12-10 (Thursday) -> school day.
    view = service.build(principal, now=AS_OF)
    data = view.to_dict()
    assert data["school_day"] is True
    assert data["rhythm_note"] == "School day"
    assert data["local_date"] == "2026-12-10"

    weekend = AS_OF + timedelta(days=2)  # Saturday 2026-12-12
    view2 = service.build(principal, now=weekend)
    data2 = view2.to_dict()
    assert data2["school_day"] is False
    assert "next school day" in data2["rhythm_note"].lower()
    assert "2026-12-14" in data2["rhythm_note"]

    other = make_actor(school_key="beta", roles=("principal",))
    with pytest.raises(TenantViolation):
        service.build(other, now=AS_OF)
