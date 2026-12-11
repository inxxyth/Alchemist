"""M3 — cross-silo welfare convergence (Day 5).

One deterministic scan joins four silos the school already owns:

* clinic episodes in the window (``clinic_episodes``),
* unexcused absence dates and the Friday/holiday pattern (``attendance_logs``
  plus ``school_calendar``),
* a grade drop against the recorded historical mean (``grade_submissions``),
* the SEN profile (``sen_profiles``).

A student is a **convergence case** when all three thresholds hold at once:

    >= 2 clinic visits in 14 days
    AND >= 1 unexcused absence in the window
    AND grade delta <= -15 percentage points

A convergence case suppresses the punitive attendance ladder and proposes a
safeguarding intervention instead.  The proposal cites the pack's Safeguarding
and Injury Review clause; when that clause cannot be resolved the case is
``NO_EVIDENCE`` and **nothing is suppressed** — an uncited case never cancels a
formal notice.

What this module does not do: it names no diagnosis, no presenting complaint and
no third-party person.  The parent draft is a non-punitive support offer,
scrubbed with the broadcast PII guard, and it is only a draft — staging and
sending remain the approval path of a later day.  No model is called.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import psycopg2
import psycopg2.extras

import pii_guard
import policy_pack
from attendance_policy import STAGE_SEN_SUPPORT_REVIEW

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence

RISK_TYPE = "CLINIC_SAFEGUARDING_REVIEW"
PG_CONNECT_TIMEOUT = 5

DEFAULT_WINDOW_DAYS = 14
DEFAULT_CLINIC_VISITS = 2
DEFAULT_GRADE_DELTA_PCT = -15.0

#: The ladder a convergence case suppresses.  The SEN support review is not a
#: punitive step and is never suppressed.
TRUANCY_STAGES: frozenset[str] = frozenset({
    "DAY_1", "DAY_3", "DAY_6", "DAY_10", "DAY_15", "LATE_PATTERN",
})

FAMILY_SUBJECT = "Attendance support — we would like to help"
FAMILY_BODY = (
    "Dear Parent or Guardian,\n\n"
    "Our records show repeated absences in the current attendance window, "
    "including days next to weekends and public holidays. We are not writing "
    "to issue a warning. We would like to offer support and agree a plan with "
    "you.\n\n"
    "A member of the pastoral team will contact you to arrange a conversation "
    "at a time that suits you. You may also contact the school office "
    "directly. Nothing in this message asks you to accept a decision, and no "
    "record has been changed.\n\n"
    "Kind regards,\n"
    "The Pastoral Team"
)


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def thresholds() -> dict[str, Any]:
    """The deterministic thresholds, overridable per school by env."""
    return {
        "window_days": _env_int("MSOE_WELFARE_WINDOW_DAYS", DEFAULT_WINDOW_DAYS),
        "clinic_visits": _env_int("MSOE_WELFARE_CLINIC_VISITS",
                                  DEFAULT_CLINIC_VISITS),
        "grade_delta_pct": _env_float("MSOE_WELFARE_GRADE_DELTA_PCT",
                                      DEFAULT_GRADE_DELTA_PCT),
        "risk_type": RISK_TYPE,
    }


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = [dict(row) for row in cur.fetchall()]
        conn.rollback()
        return rows
    finally:
        conn.close()


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _table_present(table: str) -> bool:
    rows = _rows("SELECT to_regclass(%s) AS reg", (f"public.{table}",))
    return bool(rows and rows[0].get("reg"))


# ---------------------------------------------------------------------------
# Signal collection
# ---------------------------------------------------------------------------

@school_scoped
def _clinic_visits(school_id: str, since: datetime) -> dict[int, dict[str, Any]]:
    if not _table_present("clinic_episodes"):
        return {}
    rows = _rows(
        """
        SELECT student_id, COUNT(*) AS visits, MAX(opened_at) AS last_visit
          FROM clinic_episodes
         WHERE school_id = %s AND opened_at >= %s
         GROUP BY student_id
        """,
        (school_id, since),
    )
    return {int(row["student_id"]): {
        "visits": int(row["visits"] or 0),
        "last_visit": _iso(row.get("last_visit")),
    } for row in rows}


@school_scoped
def _absences(school_id: str, since: date, until: date
              ) -> dict[int, dict[str, Any]]:
    rows = _rows(
        """
        SELECT student_id, attendance_date, status
          FROM attendance_logs
         WHERE school_id = %s AND attendance_date BETWEEN %s AND %s
           AND status IN ('absent','late')
         ORDER BY attendance_date ASC
        """,
        (school_id, since, until),
    )
    holidays = {
        row["calendar_date"]
        for row in _rows(
            "SELECT calendar_date FROM school_calendar "
            "WHERE school_id = %s AND calendar_date BETWEEN %s AND %s",
            (school_id, since - timedelta(days=1), until + timedelta(days=1)),
        )
    } if _table_present("school_calendar") else set()

    grouped: dict[int, dict[str, Any]] = {}
    for row in rows:
        student_id = int(row["student_id"])
        day = row["attendance_date"]
        bucket = grouped.setdefault(student_id, {
            "absent_dates": [], "late_count": 0,
            "friday_or_holiday": False,
        })
        if str(row["status"]) == "late":
            bucket["late_count"] += 1
            continue
        bucket["absent_dates"].append(day.isoformat())
        # The UAE framework double-counts a Friday and the school day next to a
        # public holiday; the pattern flag uses the same rule.
        adjacent = (day - timedelta(days=1)) in holidays \
            or (day + timedelta(days=1)) in holidays
        if day.weekday() == 4 or adjacent:
            bucket["friday_or_holiday"] = True
    return grouped


@school_scoped
def _grade_drops(school_id: str, since: datetime
                 ) -> dict[int, dict[str, Any]]:
    if not _table_present("grade_submissions"):
        return {}
    rows = _rows(
        """
        SELECT student_id, course_code, assessment_ref, raw_score, max_score,
               historical_mean, created_at
          FROM grade_submissions
         WHERE school_id = %s AND created_at >= %s
           AND historical_mean IS NOT NULL
           AND max_score IS NOT NULL AND max_score > 0
        """,
        (school_id, since),
    )
    worst: dict[int, dict[str, Any]] = {}
    for row in rows:
        max_score = float(row["max_score"] or 0)
        if max_score <= 0:
            continue
        current_pct = float(row["raw_score"] or 0) / max_score * 100.0
        baseline_pct = float(row["historical_mean"] or 0) / max_score * 100.0
        delta = round(current_pct - baseline_pct, 2)
        student_id = int(row["student_id"])
        if student_id not in worst or delta < worst[student_id]["delta_pct"]:
            worst[student_id] = {
                "delta_pct": delta,
                "course": str(row.get("course_code") or ""),
                "assessment": str(row.get("assessment_ref") or ""),
                "as_of": _iso(row.get("created_at")),
            }
    return worst


@school_scoped
def _sen_profiles(school_id: str) -> dict[int, dict[str, Any]]:
    if not _table_present("sen_profiles"):
        return {}
    rows = _rows(
        "SELECT student_id, tier, iep_review_date, pass_sync_status "
        "FROM sen_profiles WHERE school_id = %s",
        (school_id,),
    )
    return {int(row["student_id"]): {
        "tier": int(row["tier"] or 1),
        "iep_review_date": _iso(row.get("iep_review_date")),
        "pass_sync_status": row.get("pass_sync_status"),
    } for row in rows}


@school_scoped
def _roster(school_id: str, limit: int) -> dict[int, dict[str, Any]]:
    rows = _rows(
        "SELECT student_id, first_name, last_name, grade_level "
        "FROM students WHERE school_id = %s AND is_active "
        "ORDER BY student_id ASC LIMIT %s",
        (school_id, max(1, int(limit))),
    )
    return {int(row["student_id"]): {
        "student_id": int(row["student_id"]),
        "student_name": f"{row.get('first_name') or ''} "
                        f"{row.get('last_name') or ''}".strip(),
        "grade_level": int(row["grade_level"]),
    } for row in rows}


# ---------------------------------------------------------------------------
# The scan
# ---------------------------------------------------------------------------

def _pill(source: str, as_of: str, qhash: str, row_count: int,
          version: Optional[str], kind: str = "welfare_signal",
          **extra: Any) -> dict[str, Any]:
    pill: dict[str, Any] = {
        "kind": kind,
        "source": source,
        "as_of": as_of,
        "query_hash": qhash,
        "row_count": int(row_count),
    }
    if version:
        pill["policy_pack_version"] = version
    pill.update(extra)
    return pill


def _family_draft() -> dict[str, Any]:
    """A non-punitive support offer.  No diagnosis, no name, no complaint."""
    subject = pii_guard.strip_pii_for_broadcast(FAMILY_SUBJECT)["sanitized_text"]
    body = pii_guard.strip_pii_for_broadcast(FAMILY_BODY)["sanitized_text"]
    return {
        "subject": subject,
        "body": body,
        "language": "en",
        "tone": "non_punitive",
        "cites_diagnosis": False,
    }


@school_scoped
def scan_welfare_cases(
    school_id: str = "default",
    *,
    now_utc: Optional[datetime] = None,
    window_days: Optional[int] = None,
    min_clinic_visits: Optional[int] = None,
    grade_delta_pct: Optional[float] = None,
    limit: int = 200,
) -> dict[str, Any]:
    """Read-only composite scan.  Deterministic; no LLM, no write."""
    sid = str(school_id or "default")[:64]
    now = now_utc or datetime.now(timezone.utc)
    cfg = thresholds()
    window = int(window_days or cfg["window_days"])
    min_visits = int(min_clinic_visits or cfg["clinic_visits"])
    delta_floor = float(cfg["grade_delta_pct"]
                        if grade_delta_pct is None else grade_delta_pct)
    since_dt = now - timedelta(days=window)
    since_day = since_dt.date()
    today = now.date()
    as_of = now.isoformat()
    version = evidence.pack_version(sid)

    roster = _roster(sid, limit)
    clinics = _clinic_visits(sid, since_dt)
    absences = _absences(sid, since_day, today)
    grades = _grade_drops(sid, since_dt)
    sen = _sen_profiles(sid)
    clause = policy_pack.clause_for_risk(sid, RISK_TYPE)

    candidates = set(clinics) & set(absences)
    cases: list[dict[str, Any]] = []
    for student_id in sorted(candidates):
        student = roster.get(student_id)
        if student is None:
            continue
        clinic = clinics[student_id]
        attendance = absences[student_id]
        grade = grades.get(student_id)
        if clinic["visits"] < min_visits:
            continue
        if not attendance["absent_dates"]:
            continue
        if grade is None or grade["delta_pct"] > delta_floor:
            continue

        qhash = evidence.query_hash("welfare.convergence", {
            "student": "ref", "since": since_day.isoformat(),
            "until": today.isoformat(), "risk_type": RISK_TYPE,
        })
        flags = {
            "clinic_visits": clinic["visits"],
            "clinic_last_visit": clinic["last_visit"],
            "absent_days": len(attendance["absent_dates"]),
            "late_count": attendance["late_count"],
            "friday_or_holiday": attendance["friday_or_holiday"],
            "grade_delta_pct": grade["delta_pct"],
            "grade_course": grade["course"],
            "grade_assessment": grade["assessment"],
            "sen_tier": (sen.get(student_id) or {}).get("tier"),
        }
        case: dict[str, Any] = {
            "case_ref": f"wf-{student_id}-{today.isoformat()}",
            "student_id": student_id,
            "student_name": student["student_name"],
            "grade_level": student["grade_level"],
            "signals": flags,
            "recommended_action": "SAFEGUARDING_INTERVENTION",
            "truancy_suppressed": False,
            "family_draft": None,
            "policy": None,
            "evidence": [
                _pill("clinic_episodes", as_of, qhash, clinic["visits"],
                      version, signal="clinic_visits",
                      window_days=window),
                _pill("attendance_logs", as_of, qhash,
                      len(attendance["absent_dates"]), version,
                      signal="absent_days",
                      dates=list(attendance["absent_dates"])),
                _pill("grade_submissions", as_of, qhash, 1, version,
                      signal="grade_delta_pct",
                      delta_pct=grade["delta_pct"]),
            ],
            "as_of": as_of,
        }

        if clause is None:
            # No clause means no citation, and no citation means no
            # suppression: the attendance notice stands.
            case["status"] = "NO_EVIDENCE"
            case["reason"] = (
                f"No {RISK_TYPE} clause resolved from the loaded pack; the "
                "attendance notice was not suppressed."
            )
            cases.append(case)
            continue

        case["status"] = "OK"
        case["policy"] = {
            "risk_type": RISK_TYPE,
            "clause_id": clause["clause_id"],
            "clause_number": clause["clause_number"],
            "policy_title": clause["policy_title"],
            "policy_reference": clause.get("policy_reference"),
            "source_file": clause["source_file"],
            "heading": clause.get("heading"),
            "policy_pack_version": version,
        }
        case["truancy_suppressed"] = True
        case["family_draft"] = _family_draft()
        case["evidence"].append(_pill(
            clause["source_file"], as_of, qhash, 1, version,
            kind="policy", clause_id=clause["clause_id"],
            clause_number=clause["clause_number"],
            policy_title=clause["policy_title"],
        ))
        cases.append(case)

    suppressed = [case["case_ref"] for case in cases
                  if case["status"] == "OK" and case["truancy_suppressed"]]
    return {
        "status": "OK",
        "school_id": sid,
        "generated_at": as_of,
        "window": {"since": since_day.isoformat(), "until": today.isoformat(),
                   "days": window},
        "thresholds": {
            "clinic_visits": min_visits,
            "grade_delta_pct": delta_floor,
            "window_days": window,
        },
        "policy_pack_version": version,
        "count": len(cases),
        "suppressed_count": len(suppressed),
        "cases": cases,
        "alan_can_write": False,
    }


@school_scoped
def suppressed_student_ids(
    school_id: str = "default",
    *,
    now_utc: Optional[datetime] = None,
) -> dict[int, str]:
    """``{student_id: case_ref}`` for cases that may cancel a punitive notice.

    The attendance scanner calls this before it returns its issues.  Only a
    case with a resolved clause qualifies; a ``NO_EVIDENCE`` case suppresses
    nothing.
    """
    if os.environ.get("MSOE_WELFARE_SUPPRESSION", "on").lower() in {
        "off", "0", "false", "no",
    }:
        return {}
    try:
        scan = scan_welfare_cases(school_id, now_utc=now_utc)
    except Exception:
        # A broken welfare scan must never silently cancel a real notice.
        return {}
    return {
        int(case["student_id"]): str(case["case_ref"])
        for case in scan["cases"]
        if case.get("status") == "OK" and case.get("truancy_suppressed")
    }


__all__ = [
    "FAMILY_BODY",
    "FAMILY_SUBJECT",
    "RISK_TYPE",
    "TRUANCY_STAGES",
    "scan_welfare_cases",
    "suppressed_student_ids",
    "thresholds",
]
