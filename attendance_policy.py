"""UAE 2025–26 attendance decision engine.

Encodes the parts of the federal attendance framework that generic parent-app
vendors do not compute end-to-end:

* Friday / holiday-adjacent **double-counting** of effective absence days;
* the staged warning ladder **Day 1 → 3 → 6 → 10 → 15**;
* Students of Determination exemptions that route to support review instead of
  punitive escalation;
* the excuse-document submission window and mobile-safe file formats.

Everything is deterministic and needs no network or database.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

FRIDAY = 4  # date.weekday(): Monday == 0
ALLOWED_EXCUSE_MIME = frozenset({
    "application/pdf",
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/heic",
    "image/heif",
})

STAGE_NONE = "NONE"
STAGE_DAY_1 = "DAY_1_NOTICE"
STAGE_DAY_3 = "DAY_3_FIRST_WARNING"
STAGE_DAY_6 = "DAY_6_SECOND_WARNING_COUNSELOR"
STAGE_DAY_10 = "DAY_10_FINAL_WARNING_GUARDIAN_PLEDGE"
STAGE_DAY_15 = "DAY_15_REGULATOR_REFERRAL_ESIS"
STAGE_SEN_SUPPORT_REVIEW = "STAGE_SEN_SUPPORT_REVIEW"

STAGE_ORDER = (
    STAGE_NONE,
    STAGE_DAY_1,
    STAGE_DAY_3,
    STAGE_DAY_6,
    STAGE_DAY_10,
    STAGE_DAY_15,
)


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def compute_effective_absence_days(
    absence_dates: Iterable[Any],
    public_holidays: Optional[Iterable[Any]] = None,
) -> dict[str, Any]:
    """Compute effective absence with Friday / holiday-adjacent double-counting.

    An unexcused absence on a Friday, or on a calendar day immediately before
    or after a declared public holiday, counts as ``2.0``; every other date
    counts as ``1.0``. Duplicate dates are counted once.
    """
    holidays = {d for d in (_as_date(v) for v in (public_holidays or [])) if d}
    parsed: list[date] = []
    invalid: list[str] = []
    for raw in absence_dates or []:
        day = _as_date(raw)
        if day is None:
            invalid.append(str(raw))
        else:
            parsed.append(day)
    unique_days = sorted(set(parsed))

    total = 0.0
    double_counted: list[str] = []
    regular: list[str] = []
    breakdown: list[dict[str, Any]] = []
    for day in unique_days:
        reasons: list[str] = []
        if day.weekday() == FRIDAY:
            reasons.append("FRIDAY")
        if (day - timedelta(days=1)) in holidays or (day + timedelta(days=1)) in holidays:
            reasons.append("HOLIDAY_ADJACENT")
        effective = 2.0 if reasons else 1.0
        total += effective
        if reasons:
            double_counted.append(day.isoformat())
        else:
            regular.append(day.isoformat())
        breakdown.append({
            "date": day.isoformat(),
            "weekday": day.strftime("%A"),
            "effective_days": effective,
            "double_count_reasons": reasons,
        })

    return {
        "effective_days": round(total, 2),
        "total_effective_days": round(total, 2),
        "effective_absence_days": round(total, 2),
        "raw_days": len(unique_days),
        "duplicate_dates_ignored": len(parsed) - len(unique_days),
        "double_counted_dates": double_counted,
        "regular_dates": regular,
        "breakdown": breakdown,
        "invalid_dates": invalid,
        "public_holidays": sorted(d.isoformat() for d in holidays),
    }


def resolve_escalation_stage(effective_days: float,
                             *, is_sen_exempt: bool = False) -> dict[str, Any]:
    """Resolve the federal staged warning level from effective absence days."""
    try:
        days = max(0.0, float(effective_days))
    except (TypeError, ValueError):
        days = 0.0

    if days < 1.0:
        stage = STAGE_NONE
    elif days < 3.0:
        stage = STAGE_DAY_1
    elif days < 6.0:
        stage = STAGE_DAY_3
    elif days < 10.0:
        stage = STAGE_DAY_6
    elif days < 15.0:
        stage = STAGE_DAY_10
    else:
        stage = STAGE_DAY_15

    sen_capped = bool(is_sen_exempt and stage not in {STAGE_NONE})
    if sen_capped:
        stage = STAGE_SEN_SUPPORT_REVIEW

    descriptions = {
        STAGE_NONE: "No escalation; absence is below the first threshold.",
        STAGE_DAY_1: "Day 1 notice to the guardian.",
        STAGE_DAY_3: "Day 3 first written warning.",
        STAGE_DAY_6: "Day 6 second warning with counsellor involvement.",
        STAGE_DAY_10: "Day 10 final warning with guardian pledge.",
        STAGE_DAY_15: "Day 15 regulator referral via eSIS / emirate portal.",
        STAGE_SEN_SUPPORT_REVIEW: (
            "Students of Determination support review — no punitive "
            "expulsion, retention or transcript-withholding trigger."
        ),
    }
    return {
        "stage": stage,
        "escalation_stage": stage,
        "effective_days": round(days, 2),
        "description": descriptions[stage],
        "is_sen_exempt": bool(is_sen_exempt),
        "sen_cap_applied": sen_capped,
        "cap_applied": sen_capped,
        "punitive_actions_allowed": stage not in {
            STAGE_SEN_SUPPORT_REVIEW, STAGE_NONE
        },
        "requires_guardian_pledge": stage == STAGE_DAY_10,
        "regulator_referral": stage == STAGE_DAY_15,
        "stage_index": STAGE_ORDER.index(stage) if stage in STAGE_ORDER else -1,
    }


def validate_excuse_submission(
    absence_date: Any,
    submitted_at: Any,
    *,
    max_window_days: int = 3,
    document_mime: Optional[str] = None,
) -> dict[str, Any]:
    """Validate the excuse window and mobile-safe document format.

    A medical excuse must arrive within ``max_window_days`` calendar days of
    the student's return. A PDF/JPEG/PNG/HEIC document is accepted; a
    desktop-only or executable format is rejected. When no document is supplied
    the excuse can still be logged, but a document follow-up is flagged.
    """
    absence = _as_date(absence_date)
    submitted = _as_date(submitted_at)
    if absence is None or submitted is None:
        return {
            "accepted": False,
            "valid": False,
            "reason": "INVALID_DATE",
            "detail": "absence_date and submitted_at must be valid ISO dates",
            "days_after_absence": None,
            "document_valid": False,
        }

    days_after = (submitted - absence).days
    window = max(0, int(max_window_days))
    if days_after > window:
        return {
            "accepted": False,
            "valid": False,
            "reason": "EXCUSE_WINDOW_EXCEEDED",
            "detail": (f"Excuse submitted {days_after} day(s) after the absence; "
                       f"the maximum window is {window} day(s)."),
            "days_after_absence": days_after,
            "max_window_days": window,
            "document_valid": False,
        }

    mime = (str(document_mime).strip().lower() if document_mime else "")
    if mime and mime not in ALLOWED_EXCUSE_MIME:
        return {
            "accepted": False,
            "valid": False,
            "reason": "UNSAFE_DOCUMENT_FORMAT",
            "detail": (f"Document type '{mime}' is not a mobile-safe PDF/JPEG/"
                       "PNG/HEIC file."),
            "days_after_absence": days_after,
            "max_window_days": window,
            "document_valid": False,
            "allowed_mime": sorted(ALLOWED_EXCUSE_MIME),
        }

    return {
        "accepted": True,
        "valid": True,
        "reason": "ACCEPTED",
        "detail": ("Excuse is inside the submission window."
                   if mime else
                   "Excuse is inside the submission window; no document attached."),
        "days_after_absence": days_after,
        "max_window_days": window,
        "within_window": True,
        "document_valid": bool(mime),
        "document_ok": bool(mime),
        "document_mime": mime or None,
        "requires_document_followup": not bool(mime),
        "pre_submitted": days_after < 0,
    }
