"""Orientation context for the agentic planner.

The planner may know the date; it must not receive pre-run counts it cannot
cite. Every school fact comes from an executed tool.
"""

from __future__ import annotations

from datetime import datetime

from agent.context import GST, build_orientation, render_orientation


def test_orientation_has_the_date_but_no_school_counts():
    when = datetime(2026, 12, 4, 9, 15, tzinfo=GST)
    context = build_orientation(when)
    assert context["local_date"] == "2026-12-04"
    assert context["weekday"] == "Friday"
    text = render_orientation(context)
    assert "2026-12-04" in text
    assert "Use tools for every count and school fact." in text
    for forbidden in ("active student", "approvals", "episodes", "leave day"):
        assert forbidden not in text.lower()


def test_orientation_naive_datetime_is_treated_as_gst():
    context = build_orientation(datetime(2026, 12, 4, 9, 15))
    assert context["local_date"] == "2026-12-04"
    assert context["weekday"] == "Friday"
