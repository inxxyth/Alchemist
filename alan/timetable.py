"""M7 — timetable disruption repair and exam-date proposal (Day 8).

The timetable is read from the Day 1 ``timetable_slots`` rows; this module never
writes one.  Two deterministic drafts are produced:

* **Disruption repair** — given the day and the absent teacher refs, cover the
  uncovered lessons without double-booking anyone and without pulling a
  statutory-subject specialist into general cover.  Arabic, Islamic and UAE
  Social Studies lessons are covered first; the draft reports the protected
  statutory minutes.  A statutory lesson that cannot be covered stays visible
  as a gap rather than being silently dropped.
* **Exam-date proposal** — a bounded, deterministic proposal over a date
  window: weekend skip, one exam per day by default, room capacity, invigilator
  ratio, and the statutory lesson minutes the chosen dates displace.  Every
  rejected date carries its reason, so the trade-offs are visible to the human
  who owns the calendar.

There is no SIS write, no approval row and no artifact here.  A teacher's
self-view is read-only and cannot generate.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import audit_log

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence
from .constants import EVENT_CHAT

try:  # pragma: no cover - the connection path is exercised by the suite
    import psycopg2
    import psycopg2.extras
except Exception:  # pragma: no cover
    psycopg2 = None
    psycopg2.extras = None

PG_CONNECT_TIMEOUT = 5
PERIOD_MINUTES = 45

#: The statutory subjects whose minutes must not be lost to general cover.
STATUTORY_SUBJECTS: tuple[str, ...] = (
    "arabic",
    "islamic",
    "uae social studies",
)

EXAM_WINDOW_EXHAUSTED = "EXAM_WINDOW_EXHAUSTED"
STATUTORY_MINUTES_LOST = "STATUTORY_MINUTES_LOST"


def _norm(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def is_statutory(subject: Any) -> bool:
    """True for MoE Arabic, Islamic and UAE Social Studies lessons."""
    text = _norm(subject)
    if not text:
        return False
    if "arabic" in text:
        return True
    if "islam" in text:
        return True
    return "social studies" in text and ("uae" in text or "moe" in text)


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@school_scoped
def _slots(school_id: str, *, term: Optional[str] = None,
           day_of_week: Optional[int] = None,
           teacher_ref: Optional[str] = None) -> list[dict[str, Any]]:
    clauses = ["school_id = %s"]
    params: list[Any] = [school_id]
    if term:
        clauses.append("term = %s")
        params.append(term)
    if day_of_week is not None:
        clauses.append("day_of_week = %s")
        params.append(int(day_of_week))
    if teacher_ref:
        clauses.append("teacher_ref = %s")
        params.append(teacher_ref)
    rows = _rows(
        "SELECT slot_id, class_name, subject, teacher_ref, room, "
        "day_of_week, period, term FROM timetable_slots WHERE "
        + " AND ".join(clauses)
        + " ORDER BY day_of_week, period, class_name",
        params,
    )
    return rows


def _subject_teachers(slots: list[dict[str, Any]]) -> dict[str, set[str]]:
    teachers: dict[str, set[str]] = defaultdict(set)
    for slot in slots:
        ref = str(slot.get("teacher_ref") or "")
        if ref:
            teachers[_norm(slot.get("subject"))].add(ref)
    return teachers


def _day_teachers(slots: list[dict[str, Any]]) -> set[str]:
    return {str(slot.get("teacher_ref")) for slot in slots
            if slot.get("teacher_ref")}


def _audit(school_id: str, outcome: str, actor: str,
           action: str, detail: dict[str, Any]) -> None:
    audit_log.record(
        EVENT_CHAT,
        action=action,
        outcome=outcome,
        actor=str(actor or school_id),
        school_id=school_id,
        detail=detail,
    )


@school_scoped
def read_self(school_id: str = "default", *, teacher_ref: str,
              term: Optional[str] = None,
              day_of_week: Optional[int] = None) -> dict[str, Any]:
    """A teacher's own periods.  Read-only; never generation."""
    sid = str(school_id or "default")[:64]
    ref = str(teacher_ref or "").strip()
    as_of = datetime.now(timezone.utc).isoformat()
    if not ref:
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "as_of": as_of,
            "teacher_ref": "",
            "count": 0,
            "slots": [],
            "read_only": True,
            "can_generate": False,
            "message": "The session has no timetable identity.",
            "alan_can_write": False,
        }
    rows = _slots(sid, term=term, day_of_week=day_of_week,
                  teacher_ref=ref)
    return {
        "status": "OK" if rows else "NO_EVIDENCE",
        "school_id": sid,
        "as_of": as_of,
        "teacher_ref": ref,
        "count": len(rows),
        "slots": rows,
        "read_only": True,
        "can_generate": False,
        "message": ("" if rows else "No timetable slot is assigned to this teacher."),
        "evidence": {
            "source": "timetable_slots",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "timetable.self", {"teacher_ref": ref, "term": term,
                                   "day": day_of_week}),
            "row_count": len(rows),
        },
        "alan_can_write": False,
    }


@school_scoped
def repair(school_id: str = "default", *, day_of_week: int,
           absent_teacher_refs: Iterable[str],
           term: str = "TERM-1", actor: str = "") -> dict[str, Any]:
    """Cover one day's absent lessons without losing statutory minutes."""
    sid = str(school_id or "default")[:64]
    day = int(day_of_week)
    if day < 0 or day > 6:
        raise ValueError("day_of_week must be between 0 and 6")
    absent = {str(ref).strip() for ref in absent_teacher_refs if str(ref).strip()}
    if not absent:
        raise ValueError("absent_teacher_refs must name at least one teacher")

    as_of = datetime.now(timezone.utc).isoformat()
    slots = _slots(sid, term=term, day_of_week=day)
    if not slots:
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "as_of": as_of,
            "day_of_week": day,
            "term": term,
            "message": "No timetable slot exists for this day and term.",
            "assignments": [],
            "uncovered": [],
            "statutory": {"total": 0, "covered": 0, "percent": 0.0,
                          "minutes_total": 0, "minutes_covered": 0},
            "alan_can_write": False,
        }

    subject_teachers = _subject_teachers(slots)
    day_teachers = _day_teachers(slots)
    scheduled = {(int(slot["period"]), str(slot["teacher_ref"]))
                 for slot in slots}
    statutory_teachers = {
        str(slot["teacher_ref"]) for slot in slots
        if slot.get("teacher_ref") and is_statutory(slot.get("subject"))
    }
    cover_by_period: dict[int, set[str]] = defaultdict(set)
    cover_load: dict[str, int] = defaultdict(int)
    assignments: list[dict[str, Any]] = []
    uncovered_after: list[dict[str, Any]] = []
    trade_offs: list[str] = []

    uncovered = [slot for slot in slots
                 if str(slot.get("teacher_ref") or "") in absent]
    uncovered.sort(key=lambda slot: (not is_statutory(slot.get("subject")),
                                     int(slot["period"]),
                                     str(slot["class_name"])))

    for slot in uncovered:
        period = int(slot["period"])
        statutory = is_statutory(slot.get("subject"))
        candidates = [
            ref for ref in day_teachers
            if ref and ref not in absent
            and (period, ref) not in scheduled
            and ref not in cover_by_period[period]
        ]
        if statutory:
            preferred = [ref for ref in candidates
                         if ref in subject_teachers[_norm(slot.get("subject"))]]
            pool = preferred or candidates
        else:
            # Never pull a statutory-subject specialist into general cover.
            pool = [ref for ref in candidates if ref not in statutory_teachers]
        pool.sort(key=lambda ref: (cover_load[ref], ref))
        if not pool:
            reason = ("NO_QUALIFIED_COVER" if statutory
                      else "NO_NON_STATUTORY_COVER")
            uncovered_after.append({
                "slot_id": int(slot["slot_id"]),
                "class_name": slot["class_name"],
                "subject": slot["subject"],
                "period": period,
                "absent_teacher_ref": slot.get("teacher_ref"),
                "statutory": statutory,
                "reason_code": reason,
            })
            trade_offs.append(
                f"{slot['class_name']} {slot['subject']} period {period}: "
                f"{reason.replace('_', ' ').lower()}."
            )
            continue
        ref = pool[0]
        cover_by_period[period].add(ref)
        cover_load[ref] += 1
        assignments.append({
            "slot_id": int(slot["slot_id"]),
            "class_name": slot["class_name"],
            "subject": slot["subject"],
            "period": period,
            "absent_teacher_ref": slot.get("teacher_ref"),
            "cover_teacher_ref": ref,
            "statutory": statutory,
            "subject_match": ref in subject_teachers[_norm(slot.get("subject"))],
        })
        if statutory:
            trade_offs.append(
                f"{slot['class_name']} {slot['subject']} period {period}: "
                f"covered by {ref} so statutory minutes are protected."
            )

    statutory_all = [slot for slot in slots if is_statutory(slot.get("subject"))]
    gap_ids = {int(slot["slot_id"]) for slot in uncovered_after}
    statutory_covered = [
        slot for slot in statutory_all
        if int(slot["slot_id"]) not in gap_ids
    ]
    percent = (round(len(statutory_covered) / len(statutory_all) * 100, 1)
               if statutory_all else 100.0)
    result = {
        "status": "OK" if not uncovered_after else "PARTIAL",
        "school_id": sid,
        "as_of": as_of,
        "day_of_week": day,
        "term": term,
        "absent_teacher_refs": sorted(absent),
        "assignments": assignments,
        "uncovered": uncovered_after,
        "cover_load": dict(sorted(cover_load.items())),
        "statutory": {
            "total": len(statutory_all),
            "covered": len(statutory_covered),
            "percent": percent,
            "minutes_total": len(statutory_all) * PERIOD_MINUTES,
            "minutes_covered": len(statutory_covered) * PERIOD_MINUTES,
        },
        "trade_offs": trade_offs,
        "save_clicked": False,
        "submit_clicked": False,
        "evidence": {
            "source": "timetable_slots",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "timetable.repair", {"day": day, "term": term,
                                     "absent": len(absent)}),
            "row_count": len(slots),
        },
        "alan_can_write": False,
    }
    if percent < 100.0:
        _audit(sid, STATUTORY_MINUTES_LOST, actor,
               "timetable.repair", {
                   "day_of_week": day,
                   "term": term,
                   "absent_count": len(absent),
                   "statutory_percent": percent,
                   "gap_count": len(uncovered_after),
               })
    return result


def _weekdays(start: date, end: date) -> list[date]:
    days: list[date] = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def _statutory_displacement(slots: list[dict[str, Any]],
                            chosen_dates: list[date]) -> tuple[int, int]:
    """Statutory lessons on the chosen exam days, and their minutes."""
    by_day: dict[int, int] = defaultdict(int)
    for slot in slots:
        if is_statutory(slot.get("subject")):
            by_day[int(slot["day_of_week"])] += 1
    lessons = sum(by_day[chosen.weekday()] for chosen in chosen_dates)
    return lessons, lessons * PERIOD_MINUTES


@school_scoped
def exam_proposal(
    school_id: str = "default",
    *,
    window_start: date,
    window_end: date,
    exams: Iterable[dict[str, Any]],
    rooms: Iterable[dict[str, Any]],
    invigilators: Iterable[str],
    term: str = "TERM-1",
    max_per_day: int = 1,
    actor: str = "",
) -> dict[str, Any]:
    """Propose a date + room + invigilators per exam, with trade-offs."""
    sid = str(school_id or "default")[:64]
    start = window_start
    end = window_end
    if not isinstance(start, date) or not isinstance(end, date) or start > end:
        raise ValueError("window_start must be on or before window_end")
    exam_list = [dict(exam) for exam in exams or [] if isinstance(exam, dict)]
    if not exam_list:
        raise ValueError("at least one exam is required")
    room_list = [dict(room) for room in rooms or [] if isinstance(room, dict)]
    invigilator_list = [str(ref).strip() for ref in invigilators or []
                        if str(ref).strip()]
    if not room_list:
        raise ValueError("at least one room is required")
    if not invigilator_list:
        raise ValueError("at least one invigilator is required")
    cap = max(1, min(int(max_per_day), 6))

    as_of = datetime.now(timezone.utc).isoformat()
    days = _weekdays(start, end)
    slots = _slots(sid, term=term)
    exams_per_day: dict[date, int] = defaultdict(int)
    rooms_booked: dict[date, set[str]] = defaultdict(set)
    invigilators_used: dict[date, set[str]] = defaultdict(set)
    proposal: list[dict[str, Any]] = []
    unscheduled: list[dict[str, Any]] = []

    for exam in exam_list:
        subject = str(exam.get("subject") or "").strip()
        grade = _int(exam.get("grade_level"), 0)
        candidates = max(1, _int(exam.get("candidates"), 1))
        required_invigilators = max(1, math.ceil(candidates / 30))
        rejected: list[dict[str, str]] = []
        chosen_date: Optional[date] = None
        chosen_room: Optional[dict[str, Any]] = None
        chosen_invigilators: list[str] = []

        for day in days:
            if day.weekday() >= 5:
                rejected.append({"date": day.isoformat(), "reason": "WEEKEND"})
                continue
            if exams_per_day[day] >= cap:
                rejected.append({"date": day.isoformat(), "reason": "DAILY_CAP"})
                continue
            room = next(
                (room for room in room_list
                 if _int(room.get("capacity"), 0) >= candidates
                 and str(room.get("name") or "") not in rooms_booked[day]),
                None,
            )
            if room is None:
                reason = ("ROOM_CAPACITY" if room_list else "ROOM_UNAVAILABLE")
                rejected.append({"date": day.isoformat(), "reason": reason})
                continue
            free = [ref for ref in invigilator_list
                    if ref not in invigilators_used[day]]
            if len(free) < required_invigilators:
                rejected.append({"date": day.isoformat(),
                                 "reason": "INVIGILATOR_SHORTAGE"})
                continue
            chosen_date = day
            chosen_room = room
            chosen_invigilators = free[:required_invigilators]
            break

        if chosen_date is None:
            unscheduled.append({
                "subject": subject,
                "grade_level": grade,
                "candidates": candidates,
                "rejected_dates": rejected,
                "reason_code": EXAM_WINDOW_EXHAUSTED,
            })
            continue

        exams_per_day[chosen_date] += 1
        rooms_booked[chosen_date].add(str(chosen_room.get("name") or ""))
        invigilators_used[chosen_date].update(chosen_invigilators)
        proposal.append({
            "subject": subject,
            "grade_level": grade,
            "candidates": candidates,
            "date": chosen_date.isoformat(),
            "room": str(chosen_room.get("name") or ""),
            "room_capacity": _int(chosen_room.get("capacity"), 0),
            "invigilators": chosen_invigilators,
            "rejected_dates": rejected,
        })

    chosen_dates = [date.fromisoformat(item["date"]) for item in proposal]
    displaced_lessons, displaced_minutes = _statutory_displacement(
        slots, chosen_dates)
    chosen_count = len(proposal)
    total = len(exam_list)
    status = ("OK" if chosen_count == total
              else ("REFUSED" if chosen_count == 0 else "PARTIAL"))
    trade_offs = [
        f"{item['subject']} Grade {item['grade_level']}: "
        f"{len(item['rejected_dates'])} date(s) rejected before "
        f"{item['date']}."
        for item in proposal
        if item["rejected_dates"]
    ]
    if displaced_lessons:
        trade_offs.append(
            f"{displaced_lessons} statutory lesson(s) "
            f"({displaced_minutes} minutes) fall on the chosen exam "
            "date(s); a human must confirm the make-up."
        )
    result = {
        "status": status,
        "school_id": sid,
        "as_of": as_of,
        "term": term,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "max_per_day": cap,
        "proposal": proposal,
        "unscheduled": unscheduled,
        "scheduled": chosen_count,
        "total": total,
        "statutory_displaced": {
            "lessons": displaced_lessons,
            "minutes": displaced_minutes,
        },
        "trade_offs": trade_offs,
        "save_clicked": False,
        "submit_clicked": False,
        "evidence": {
            "source": "timetable_slots",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "exams.proposal", {"term": term, "exams": total,
                                   "start": start.isoformat(),
                                   "end": end.isoformat()}),
            "row_count": len(slots),
        },
        "alan_can_write": False,
    }
    if status != "OK":
        result["refusal_code"] = EXAM_WINDOW_EXHAUSTED
        _audit(sid, status, actor, "exams.proposal", {
            "term": term,
            "scheduled": chosen_count,
            "total": total,
            "refusal_code": EXAM_WINDOW_EXHAUSTED,
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
        })
    return result


__all__ = [
    "EXAM_WINDOW_EXHAUSTED",
    "PERIOD_MINUTES",
    "STATUTORY_MINUTES_LOST",
    "STATUTORY_SUBJECTS",
    "exam_proposal",
    "is_statutory",
    "read_self",
    "repair",
]
