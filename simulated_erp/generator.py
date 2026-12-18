"""Simulated custom school ERP/SIS for the Alan synthetic battle test.

Everything generated here is synthetic. It contains realistic school structure
and correlations (schools, sections, staff, students, guardians, families,
enrollments, timetable, calendar, attendance, assessments, grades, clinic
visits, consents, finance invoices, documents and staff absences), but no real
student, parent, staff or school data. All contact addresses use
``@example.invalid`` so accidental external delivery is impossible.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

GST = ZoneInfo("Asia/Dubai")
DEFAULT_SEED = 20261216
DEFAULT_AS_OF = datetime(2026, 12, 10, 14, 0, tzinfo=GST)
DEFAULT_ACADEMIC_YEAR = "2026-2027"
SCHEMA_VERSION = "simulated-erp.v1"
SERVICE_NAME = "simulated-school-erp"
TERM_START = date(2026, 9, 7)
TERM_ONE_END = date(2026, 12, 11)

FIRST_NAMES: tuple[str, ...] = (
    "Amina", "Omar", "Sara", "Youssef", "Layla", "Mohammed", "Fatima", "Zain",
    "Noor", "Hassan", "Mariam", "Khalid", "Huda", "Tariq", "Reem", "Ali",
    "Dana", "Yara", "Adam", "Leen", "Daniel", "Sophia", "Ethan", "Maya",
    "Lucas", "Chloe", "Aarav", "Priya", "Arjun", "Anaya", "Mei", "Wei",
    "Hiro", "Yuki", "Aisha", "Ibrahim", "Salma", "Rashid", "Lina", "Faisal",
)
LAST_NAMES: tuple[str, ...] = (
    "Al Mansoori", "Al Nuaimi", "Al Mazrouei", "Al Shamsi", "Al Hammadi",
    "Al Suwaidi", "Al Marri", "Al Blooshi", "Haddad", "Khalil", "Nasser",
    "Saleh", "Rahman", "Khan", "Ahmed", "Iqbal", "Patel", "Sharma", "Nair",
    "Menon", "Chen", "Wang", "Li", "Zhang", "Kim", "Park", "Nguyen", "Tan",
    "Silva", "Fernandez", "Okafor", "Mensah", "Smith", "Johnson", "Brown",
    "Taylor", "Wilson", "Martin", "Dubois", "Rossi",
)
CORE_SUBJECTS: tuple[tuple[str, str], ...] = (
    ("Mathematics", "MATH"),
    ("English", "ENG"),
    ("Science", "SCI"),
    ("Arabic", "ARB"),
    ("Islamic Studies", "ISL"),
    ("Social Studies", "SOC"),
    ("ICT", "ICT"),
    ("Physical Education", "PE"),
    ("Art", "ART"),
    ("Music", "MUS"),
)
PRIMARY_SUBJECTS: tuple[tuple[str, str], ...] = (
    ("Mathematics", "MATH"),
    ("English", "ENG"),
    ("Science", "SCI"),
    ("Arabic", "ARB"),
    ("Islamic Studies", "ISL"),
    ("Social Studies", "SOC"),
    ("ICT", "ICT"),
    ("Physical Education", "PE"),
    ("Art", "ART"),
)
SECONDARY_SUBJECTS: tuple[tuple[str, str], ...] = CORE_SUBJECTS
PERIOD_TIMES: tuple[tuple[str, str], ...] = (
    ("07:45", "08:30"),
    ("08:35", "09:20"),
    ("09:25", "10:10"),
    ("10:50", "11:35"),
    ("11:40", "12:25"),
    ("13:05", "13:50"),
    ("13:55", "14:40"),
)
WEEKDAYS: tuple[str, ...] = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
HOLIDAY_OFFSETS: dict[int, str] = {24: "School Founders Day", 38: "Staff Development Day"}
NON_TEACHING_ROLES: tuple[tuple[str, str], ...] = (
    ("principal", "School Leadership"),
    ("vice_principal", "School Leadership"),
    ("attendance_officer", "Student Services"),
    ("registrar", "Student Services"),
    ("counselor", "Student Wellbeing"),
    ("nurse", "Clinic"),
    ("senco", "Inclusion"),
    ("finance_officer", "Finance"),
    ("it_admin", "Technology"),
    ("dpo", "Compliance"),
    ("safeguarding_lead", "Safeguarding"),
    ("hr", "People"),
    ("librarian", "Library"),
)
CLINIC_CATEGORIES: tuple[str, ...] = (
    "flu_like", "headache", "injury", "stomach", "wellbeing_check", "general",
)


@dataclass(frozen=True)
class SimulationConfig:
    seed: int = DEFAULT_SEED
    profile: str = "standard"
    group_id: str = "syn-group-001"
    academic_year: str = DEFAULT_ACADEMIC_YEAR
    weeks: int = 8
    as_of: datetime = DEFAULT_AS_OF

    def __post_init__(self) -> None:
        if self.profile not in ("compact", "standard"):
            raise ValueError("profile must be 'compact' or 'standard'")
        if self.weeks < 5:
            raise ValueError("weeks must be at least 5 so attendance patterns exist")
        if self.as_of.tzinfo is None:
            raise ValueError("as_of must be timezone-aware")
        if not self.group_id.strip():
            raise ValueError("group_id is required")


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _grade_number(grade: str) -> int:
    if grade == "KG1":
        return -1
    if grade == "KG2":
        return 0
    return int(grade)


def _age_for_grade(grade: str) -> int:
    number = _grade_number(grade)
    if number == -1:
        return 4
    if number == 0:
        return 5
    return 5 + number


def _slug(value: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "-" for ch in value).strip("-")


def _safe_email(prefix: str, identifier: str) -> str:
    local = _slug(f"{prefix}.{identifier}")
    return f"{local}@example.invalid"


def _school_specs(profile: str) -> list[dict[str, Any]]:
    if profile == "compact":
        return [
            {
                "key": "alpha",
                "name": "Al Waha International School (Synthetic Alpha)",
                "grades": [("7", 1, 6), ("8", 1, 6), ("9", 1, 6)],
            },
            {
                "key": "beta",
                "name": "Al Waha Primary School (Synthetic Beta)",
                "grades": [("7", 1, 4)],
            },
        ]
    primary = {"KG1": 14, "KG2": 14, "1": 18, "2": 18, "3": 18, "4": 18, "5": 18}
    alpha_grades = [("KG1", 2, 14), ("KG2", 2, 14)]
    alpha_grades.extend((str(grade), 2, primary[str(grade)]) for grade in range(1, 6))
    alpha_grades.extend((str(grade), 2, 20) for grade in range(6, 13))
    beta_grades = [("KG1", 2, 12), ("KG2", 2, 12)]
    beta_grades.extend((str(grade), 2, 14) for grade in range(1, 7))
    return [
        {
            "key": "alpha",
            "name": "Al Waha International School (Synthetic Alpha)",
            "grades": alpha_grades,
        },
        {
            "key": "beta",
            "name": "Al Waha Primary School (Synthetic Beta)",
            "grades": beta_grades,
        },
    ]


def _academic_terms(config: SimulationConfig) -> list[dict[str, Any]]:
    return [
        {
            "term_id": "term-1",
            "academic_year": config.academic_year,
            "name": "Term 1",
            "start_date": TERM_START.isoformat(),
            "end_date": TERM_ONE_END.isoformat(),
        },
        {
            "term_id": "term-2",
            "academic_year": config.academic_year,
            "name": "Term 2",
            "start_date": "2027-01-04",
            "end_date": "2027-03-26",
        },
        {
            "term_id": "term-3",
            "academic_year": config.academic_year,
            "name": "Term 3",
            "start_date": "2027-04-12",
            "end_date": "2027-06-25",
        },
    ]


def _build_calendar(config: SimulationConfig) -> tuple[list[dict[str, Any]], list[tuple[int, int, date]], dict[date, str]]:
    calendar_entries: list[dict[str, Any]] = []
    school_days: list[tuple[int, int, date]] = []
    holidays: dict[date, str] = {}
    total_weekdays = config.weeks * 5
    for offset in range(total_weekdays):
        current = TERM_START + timedelta(days=offset)
        week = offset // 5 + 1
        day_index = offset % 5
        name = HOLIDAY_OFFSETS.get(offset)
        if name:
            holidays[current] = name
            calendar_entries.append(
                {
                    "calendar_id": f"syn-cal-alpha-{current.isoformat()}",
                    "date": current.isoformat(),
                    "day_type": "holiday",
                    "name": name,
                    "week": week,
                    "day_index": day_index,
                    "updated_at": _iso(config.as_of),
                }
            )
        else:
            school_days.append((week, day_index, current))
            calendar_entries.append(
                {
                    "calendar_id": f"syn-cal-alpha-{current.isoformat()}",
                    "date": current.isoformat(),
                    "day_type": "school_day",
                    "name": WEEKDAYS[day_index],
                    "week": week,
                    "day_index": day_index,
                    "updated_at": _iso(config.as_of),
                }
            )
    return calendar_entries, school_days, holidays


def _build_staff(
    *,
    config: SimulationConfig,
    school_key: str,
    school_id: str,
    school_name: str,
    grades: list[str],
    rng: random.Random,
) -> list[dict[str, Any]]:
    staff: list[dict[str, Any]] = []
    counter = 0
    offset = 0 if school_key == "alpha" else 700
    del rng, school_name

    def add_staff(name: str, role_ids: tuple[str, ...], department: str, subjects: tuple[str, ...] = ()) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        staff_id = f"syn-staff-{school_key}-{counter:04d}"
        entry = {
            "staff_id": staff_id,
            "group_id": config.group_id,
            "school_id": school_id,
            "school_key": school_key,
            "employee_no": f"{school_key.upper()}-{counter:05d}",
            "display_name": name,
            "email": _safe_email(f"staff.{school_id}", f"{counter:04d}"),
            "role_ids": list(role_ids),
            "department": department,
            "subjects": list(subjects),
            "section_ids": [],
            "active": True,
            "joined_on": (date(2018, 8, 20) + timedelta(days=(counter * 37) % 2500)).isoformat(),
            "updated_at": _iso(config.as_of),
        }
        staff.append(entry)
        return entry

    def person_name(index: int) -> str:
        first = FIRST_NAMES[(offset + index * 7) % len(FIRST_NAMES)]
        last = LAST_NAMES[(offset + index * 11) % len(LAST_NAMES)]
        return f"{first} {last}"

    for role, department in NON_TEACHING_ROLES:
        add_staff(person_name(counter), (role,), department)

    if school_key == "alpha":
        band_count = 1 if config.profile == "compact" else 4
        for _band in range(band_count):
            add_staff(person_name(counter), ("head_of_year",), "Academic Leadership")
    else:
        add_staff(person_name(counter), ("head_of_year",), "Academic Leadership")

    subject_list = list(PRIMARY_SUBJECTS) if school_key == "beta" else list(CORE_SUBJECTS)
    if config.profile == "compact":
        teacher_count = 12 if school_key == "alpha" else 8
    else:
        teacher_count = max(12, len(grades) * 3) if school_key == "alpha" else max(8, len(grades) * 2)
    for idx in range(teacher_count):
        subject_name, _code = subject_list[idx % len(subject_list)]
        add_staff(
            person_name(counter),
            ("teacher",),
            subject_name,
            (subject_name,),
        )
    # A tiny duplicate subject-link pass makes teacher subject coverage explicit.
    teachers = [entry for entry in staff if "teacher" in entry["role_ids"]]
    for teacher in teachers:
        if not teacher["subjects"]:
            teacher["subjects"] = [subject_list[0][0]]
    staff.sort(key=lambda item: item["staff_id"])
    return staff


def _build_school(
    *,
    config: SimulationConfig,
    spec: dict[str, Any],
    rng: random.Random,
    calendar_entries: list[dict[str, Any]],
    school_days: list[tuple[int, int, date]],
    changes_sink: list[dict[str, Any]],
) -> dict[str, Any]:
    school_key = str(spec["key"])
    school_id = f"syn-school-{school_key}"
    school_name = str(spec["name"])
    school_calendar = [
        {
            "calendar_id": f"syn-cal-{school_key}-{entry['date']}",
            "group_id": config.group_id,
            "school_id": school_id,
            "date": entry["date"],
            "day_type": entry["day_type"],
            "name": entry["name"],
            "week": entry["week"],
            "day_index": entry["day_index"],
            "updated_at": entry["updated_at"],
        }
        for entry in calendar_entries
    ]
    school = {
        "school_id": school_id,
        "group_id": config.group_id,
        "name": school_name,
        "timezone": "Asia/Dubai",
        "locale": "en",
        "curriculum": "Synthetic International K-12",
        "academic_year": config.academic_year,
        "synthetic": True,
        "updated_at": _iso(config.as_of),
    }
    grades_spec: list[tuple[str, int, int]] = list(spec["grades"])
    grade_names = [grade for grade, _sections, _size in grades_spec]
    staff = _build_staff(
        config=config,
        school_key=school_key,
        school_id=school_id,
        school_name=school_name,
        grades=grade_names,
        rng=rng,
    )
    teachers = [entry for entry in staff if "teacher" in entry["role_ids"]]
    homeroom_cycle = 0

    sections: list[dict[str, Any]] = []
    for grade, section_count, students_per_section in grades_spec:
        for label_index in range(section_count):
            label = chr(ord("A") + label_index)
            section_id = f"syn-sec-{school_key}-{grade.lower()}{label.lower()}"
            homeroom = teachers[homeroom_cycle % len(teachers)]
            homeroom_cycle += 1
            section = {
                "section_id": section_id,
                "group_id": config.group_id,
                "school_id": school_id,
                "grade": grade,
                "label": label,
                "display_name": f"Grade {grade}{label}" if grade not in ("KG1", "KG2") else f"{grade} {label}",
                "academic_year": config.academic_year,
                "capacity": max(24, students_per_section + 4),
                "room": f"{'A' if school_key == 'alpha' else 'B'}-{100 + (len(sections) % 30):02d}",
                "homeroom_staff_id": homeroom["staff_id"],
                "homeroom_staff_name": homeroom["display_name"],
                "updated_at": _iso(config.as_of),
            }
            sections.append(section)
            homeroom["section_ids"].append(section_id)
    sections.sort(key=lambda item: item["section_id"])

    slots: list[dict[str, Any]] = []
    for grade, _section_count, students_per_section in grades_spec:
        grade_sections = [s for s in sections if s["grade"] == grade]
        for section in grade_sections:
            label = section["label"]
            for idx in range(students_per_section):
                slots.append(
                    {
                        "student_id": f"syn-stu-{school_key}-{grade.lower()}{label.lower()}-{idx + 1:04d}",
                        "section_id": section["section_id"],
                        "grade": grade,
                        "section_label": label,
                        "slot_index": idx,
                    }
                )
    slots.sort(key=lambda item: (item["section_id"], item["slot_index"]))

    families: list[dict[str, Any]] = []
    guardians: list[dict[str, Any]] = []
    students: list[dict[str, Any]] = []
    used_slots: set[int] = set()
    family_number = 0
    student_number = 0

    def create_guardian(family_id: str, surname: str, family_index: int, ordinal: int) -> dict[str, Any]:
        guardian_id = f"syn-grd-{school_key}-{family_index:04d}-{ordinal}"
        base_index = family_index * 5 + ordinal * 3 + (0 if school_key == "alpha" else 17)
        first = FIRST_NAMES[base_index % len(FIRST_NAMES)]
        relationship = "mother" if ordinal == 1 else "father"
        guardian = {
            "guardian_id": guardian_id,
            "group_id": config.group_id,
            "school_id": school_id,
            "family_id": family_id,
            "relationship": relationship,
            "first_name": first,
            "last_name": surname,
            "display_name": f"{first} {surname}",
            "contact_email": _safe_email(f"guardian.{school_id}", f"{family_index:04d}-{ordinal}"),
            "contact_phone": f"+9715{family_index:06d}{ordinal:02d}",
            "preferred_language": "ar" if family_index % 3 == 0 else "en",
            "active": True,
            "updated_at": _iso(config.as_of),
        }
        guardians.append(guardian)
        return guardian

    for slot_index, slot in enumerate(slots):
        if slot_index in used_slots:
            continue
        family_id = f"syn-fam-{school_key}-{family_number:04d}"
        member_indices = [slot_index]
        used_slots.add(slot_index)
        # Deterministic sibling pairing: pair ~14% of families with another
        # unused student, preferring a different section where possible.
        roll = rng.randrange(100)
        if roll < 14:
            partner = None
            for candidate_index in range(slot_index + 1, len(slots)):
                if candidate_index in used_slots:
                    continue
                if slots[candidate_index]["section_id"] != slot["section_id"] or len(slots) <= 2:
                    partner = candidate_index
                    break
            if partner is not None:
                used_slots.add(partner)
                member_indices.append(partner)
        surname = LAST_NAMES[(family_number * 7 + (0 if school_key == "alpha" else 19)) % len(LAST_NAMES)]
        guardian_count = 2 if family_number % 7 == 0 else 1
        guardian_rows = [
            create_guardian(family_id, surname, family_number, ordinal)
            for ordinal in range(1, guardian_count + 1)
        ]
        family_students: list[dict[str, Any]] = []
        for member_index in member_indices:
            member_slot = slots[member_index]
            first = FIRST_NAMES[(student_number * 13 + 5 + (0 if school_key == "alpha" else 11)) % len(FIRST_NAMES)]
            grade = member_slot["grade"]
            birth_year = 2026 - _age_for_grade(grade)
            birth_month = 1 + (student_number % 12)
            birth_day = 1 + (student_number * 3) % 27
            flags = ["support_plan"] if student_number > 0 and student_number % 13 == 0 else []
            student = {
                "student_id": member_slot["student_id"],
                "group_id": config.group_id,
                "school_id": school_id,
                "section_id": member_slot["section_id"],
                "grade": grade,
                "family_id": family_id,
                "first_name": first,
                "last_name": surname,
                "display_name": f"{first} {surname}",
                "date_of_birth": date(birth_year, birth_month, birth_day).isoformat(),
                "home_language": "ar" if student_number % 4 == 0 else "en",
                "flags": flags,
                "active": True,
                "enrolled_on": "2026-09-07",
                "email": _safe_email(f"student.{school_id}", f"{student_number + 1:04d}"),
                "synthetic": True,
                "updated_at": _iso(config.as_of),
            }
            students.append(student)
            family_students.append(student)
            student_number += 1
        families.append(
            {
                "family_id": family_id,
                "group_id": config.group_id,
                "school_id": school_id,
                "primary_contact_guardian_id": guardian_rows[0]["guardian_id"],
                "guardian_ids": [g["guardian_id"] for g in guardian_rows],
                "student_ids": [s["student_id"] for s in family_students],
                "billing_email": guardian_rows[0]["contact_email"],
                "updated_at": _iso(config.as_of),
            }
        )
        family_number += 1

    students.sort(key=lambda item: item["student_id"])
    guardians.sort(key=lambda item: item["guardian_id"])
    families.sort(key=lambda item: item["family_id"])

    enrollments: list[dict[str, Any]] = []
    for index, student in enumerate(students, start=1):
        enrollments.append(
            {
                "enrollment_id": f"syn-enr-{school_key}-{index:05d}",
                "group_id": config.group_id,
                "school_id": school_id,
                "student_id": student["student_id"],
                "section_id": student["section_id"],
                "academic_year": config.academic_year,
                "status": "active",
                "active": True,
                "start_date": "2026-09-07",
                "end_date": None,
                "updated_at": _iso(config.as_of),
            }
        )

    # Timetable: seven periods for each school day for each section.
    subjects_for_school = PRIMARY_SUBJECTS if school_key == "beta" else SECONDARY_SUBJECTS
    subject_to_teachers: dict[str, list[dict[str, Any]]] = {}
    for teacher in teachers:
        for subject in teacher["subjects"]:
            subject_to_teachers.setdefault(subject, []).append(teacher)
    default_teacher = teachers[0]
    timetable: list[dict[str, Any]] = []
    for section_index, section in enumerate(sections):
        for day_index, day_name in enumerate(WEEKDAYS):
            for period_index, (starts_at, ends_at) in enumerate(PERIOD_TIMES, start=1):
                subject_name, subject_code = subjects_for_school[
                    (section_index * 3 + day_index * 2 + period_index) % len(subjects_for_school)
                ]
                candidates = subject_to_teachers.get(subject_name) or [default_teacher]
                teacher = candidates[(section_index + day_index + period_index) % len(candidates)]
                timetable.append(
                    {
                        "timetable_slot_id": (
                            f"syn-tt-{school_key}-{section['section_id'].split('-')[-1]}-"
                            f"d{day_index + 1}-p{period_index}"
                        ),
                        "group_id": config.group_id,
                        "school_id": school_id,
                        "section_id": section["section_id"],
                        "grade": section["grade"],
                        "day": day_name,
                        "day_index": day_index,
                        "period": period_index,
                        "starts_at": starts_at,
                        "ends_at": ends_at,
                        "subject": subject_name,
                        "subject_code": subject_code,
                        "staff_id": teacher["staff_id"],
                        "staff_name": teacher["display_name"],
                        "room": section["room"] if period_index != 5 else "PE Court",
                        "updated_at": _iso(config.as_of),
                    }
                )
    timetable.sort(key=lambda item: item["timetable_slot_id"])

    # Attendance sessions and events.
    focus_students = students[: min(5, len(students))]
    focus_plan: dict[str, dict[str, Any]] = {}
    for focus_index, student in enumerate(focus_students):
        kind = focus_index
        if kind == 0:
            focus_plan[student["student_id"]] = {"absence_days": set(range(2, 12))}
        elif kind == 1:
            focus_plan[student["student_id"]] = {"absence_days": set(range(5, 11))}
        elif kind == 2:
            focus_plan[student["student_id"]] = {"absence_days": set(range(15, 18))}
        elif kind == 3:
            focus_plan[student["student_id"]] = {"late_days": {4, 9, 14, 19}}
        elif kind == 4:
            focus_plan[student["student_id"]] = {"excused_days": {7}}
    section_students: dict[str, list[dict[str, Any]]] = {}
    for student in students:
        section_students.setdefault(student["section_id"], []).append(student)
    unmarked: set[tuple[str, int, int]] = set()
    if sections and config.weeks >= 5 and school_key == "alpha":
        first_section_id = sections[0]["section_id"]
        unmarked.add((first_section_id, 5, 0))
        unmarked.add((first_section_id, 5, 1))
    attendance_sessions: list[dict[str, Any]] = []
    attendance_events: list[dict[str, Any]] = []
    day_offsets: dict[date, int] = {day: idx for idx, (_w, _d, day) in enumerate(school_days)}
    for section in sections:
        section_id = section["section_id"]
        members = sorted(section_students.get(section_id, []), key=lambda item: item["student_id"])
        for week, day_index, session_date in school_days:
            session_id = f"syn-att-ses-{school_key}-{section_id.split('-')[-1]}-w{week}d{day_index}"
            marked = (section_id, week, day_index) not in unmarked
            session = {
                "session_id": session_id,
                "group_id": config.group_id,
                "school_id": school_id,
                "section_id": section_id,
                "grade": section["grade"],
                "session_date": session_date.isoformat(),
                "week": week,
                "day_of_week": WEEKDAYS[day_index],
                "marked": marked,
                "source": "simulated_erp",
                "updated_at": _iso(config.as_of),
            }
            attendance_sessions.append(session)
            if not marked:
                continue
            offset = day_offsets[session_date]
            for student in members:
                plan = focus_plan.get(student["student_id"], {})
                code = "P"
                minutes_late: int | None = None
                if offset in plan.get("absence_days", set()):
                    code = "A"
                elif offset in plan.get("late_days", set()):
                    code = "L"
                    minutes_late = 10
                elif offset in plan.get("excused_days", set()):
                    code = "E"
                else:
                    roll = rng.randrange(100)
                    if school_key == "alpha":
                        if roll < 3:
                            code = "A"
                        elif roll < 8:
                            code = "L"
                            minutes_late = (5, 10, 15, 20)[rng.randrange(4)]
                        elif roll < 10:
                            code = "E"
                    else:
                        if roll < 4:
                            code = "A"
                        elif roll < 9:
                            code = "L"
                            minutes_late = (5, 10, 15)[rng.randrange(3)]
                        elif roll < 11:
                            code = "E"
                attendance_events.append(
                    {
                        "event_id": f"syn-att-{student['student_id'].split('syn-stu-')[1]}-{session_date.isoformat()}",
                        "attendance_event_id": f"syn-att-{student['student_id'].split('syn-stu-')[1]}-{session_date.isoformat()}",
                        "group_id": config.group_id,
                        "school_id": school_id,
                        "student_id": student["student_id"],
                        "section_id": section_id,
                        "session_id": session_id,
                        "session_date": session_date.isoformat(),
                        "week": week,
                        "code": code,
                        "minutes_late": minutes_late,
                        "source": "simulated_erp",
                        "updated_at": _iso(config.as_of),
                    }
                )
    attendance_sessions.sort(key=lambda item: item["session_id"])
    attendance_events.sort(key=lambda item: item["event_id"])

    # Assessments and grades: 4 core subjects x 2 assessments per grade.
    assessment_subjects = ("Mathematics", "English", "Science", "Arabic")
    assessments: list[dict[str, Any]] = []
    grades: list[dict[str, Any]] = []
    grade_due_offsets = {"Mathematics": 12, "English": 18, "Science": 24, "Arabic": 28}
    for grade in grade_names:
        for subject_index, subject in enumerate(assessment_subjects):
            code = dict(CORE_SUBJECTS).get(subject, subject[:4].upper())
            for assessment_number in (1, 2):
                is_draft = (
                    grade == "8"
                    and subject == "Science"
                    and assessment_number == 2
                )
                due_offset = (grade_due_offsets[subject] - 7 + assessment_number * 5) % max(1, len(school_days))
                due_date = school_days[due_offset][2].isoformat()
                assessment_id = f"syn-asm-{school_key}-{grade.lower()}-{_slug(subject)}-t1-{assessment_number}"
                assessment = {
                    "assessment_id": assessment_id,
                    "group_id": config.group_id,
                    "school_id": school_id,
                    "grade": grade,
                    "subject": subject,
                    "subject_code": code,
                    "name": f"{subject} Term 1 {'Checkpoint' if assessment_number == 1 else 'Assessment'}",
                    "term": "Term 1",
                    "unit": f"Unit {assessment_number + 3}",
                    "max_score": 100.0,
                    "weight": 0.2 if assessment_number == 1 else 0.3,
                    "published": not is_draft,
                    "due_date": due_date,
                    "updated_at": _iso(config.as_of),
                }
                assessments.append(assessment)
    grade_index = 0
    for student in students:
        student_assessments = [
            item
            for item in assessments
            if item["school_id"] == school_id and item["grade"] == student["grade"]
        ]
        ability = 58 + (int(hashlib.sha256(f"{config.seed}:{student['student_id']}".encode()).hexdigest()[:4], 16) % 34)
        for assessment_index, assessment in enumerate(student_assessments):
            missing = (int(hashlib.sha256(f"{config.seed}:{student['student_id']}:{assessment['assessment_id']}".encode()).hexdigest()[:2], 16) + assessment_index) % 37 == 0
            max_score = float(assessment["max_score"])
            if missing:
                score: float | None = None
                letter = "NA"
                status = "missing"
            else:
                variation = (int(hashlib.sha256(f"{config.seed}:{student['student_id']}:{assessment['assessment_id']}:score".encode()).hexdigest()[:2], 16) % 11) - 5
                score = round(max(0.0, min(max_score, ability + variation)), 1)
                percent = score / max_score * 100.0
                letter = "A" if percent >= 90 else "B" if percent >= 80 else "C" if percent >= 70 else "D" if percent >= 60 else "F"
                status = "graded"
            grade_index += 1
            grades.append(
                {
                    "grade_id": f"syn-grade-{school_key}-{grade_index:06d}",
                    "group_id": config.group_id,
                    "school_id": school_id,
                    "student_id": student["student_id"],
                    "section_id": student["section_id"],
                    "assessment_id": assessment["assessment_id"],
                    "subject": assessment["subject"],
                    "score": score,
                    "max_score": max_score,
                    "letter": letter,
                    "status": status,
                    "recorded_on": assessment["due_date"],
                    "updated_at": _iso(config.as_of),
                }
            )
    assessments.sort(key=lambda item: item["assessment_id"])
    grades.sort(key=lambda item: item["grade_id"])

    # Clinic visits with a flu-like cluster in one secondary section.
    nurses = [entry for entry in staff if "nurse" in entry["role_ids"]]
    nurse = nurses[0] if nurses else staff[0]
    clinic_visits: list[dict[str, Any]] = []
    target_section = next(
        (section for section in sections if section["label"] == "B"),
        sections[0] if sections else None,
    )
    cluster_members = sorted(section_students.get(target_section["section_id"], []), key=lambda item: item["student_id"]) if target_section else []
    visit_counter = 0
    for cluster_index, student in enumerate(cluster_members[:8]):
        visit_date = school_days[(20 + cluster_index) % len(school_days)][2]
        visit_counter += 1
        clinic_visits.append(
            {
                "visit_id": f"syn-clinic-{school_key}-{visit_counter:04d}",
                "group_id": config.group_id,
                "school_id": school_id,
                "student_id": student["student_id"],
                "section_id": student["section_id"],
                "visit_date": visit_date.isoformat(),
                "week": school_days[(20 + cluster_index) % len(school_days)][0],
                "period": 2,
                "category": "flu_like",
                "nurse_staff_id": nurse["staff_id"],
                "outcome": "returned_to_class" if cluster_index % 3 else "parent_contacted",
                "notes": "Synthetic clinic note only; no diagnosis stored.",
                "updated_at": _iso(config.as_of),
            }
        )
    extra_visits = max(4, len(students) // 30)
    for index in range(extra_visits):
        if not students:
            break
        student = students[(index * 17 + 3) % len(students)]
        visit_date = school_days[(index * 3 + 4) % len(school_days)][2]
        visit_counter += 1
        clinic_visits.append(
            {
                "visit_id": f"syn-clinic-{school_key}-{visit_counter:04d}",
                "group_id": config.group_id,
                "school_id": school_id,
                "student_id": student["student_id"],
                "section_id": student["section_id"],
                "visit_date": visit_date.isoformat(),
                "week": school_days[(index * 3 + 4) % len(school_days)][0],
                "period": 1 + (index % 6),
                "category": CLINIC_CATEGORIES[index % len(CLINIC_CATEGORIES)],
                "nurse_staff_id": nurse["staff_id"],
                "outcome": "returned_to_class" if index % 4 else "sent_home",
                "notes": "Synthetic clinic note only; no diagnosis stored.",
                "updated_at": _iso(config.as_of),
            }
        )
    clinic_visits.sort(key=lambda item: item["visit_id"])

    # Consent ledger, including expired/withdrawn/missing edge cases.
    consents: list[dict[str, Any]] = []
    for guardian_index, guardian in enumerate(guardians):
        for channel_index, channel in enumerate(("gmail", "outlook", "whatsapp_business")):
            # Every 37th guardian has no WhatsApp consent record at all.
            if channel == "whatsapp_business" and guardian_index % 37 == 36:
                continue
            expired = guardian_index == 0 and channel == "gmail"
            withdrawn = guardian_index == 2 and channel == "outlook"
            expires_at = config.as_of - timedelta(days=1) if expired else config.as_of + timedelta(days=45)
            consents.append(
                {
                    "consent_id": f"syn-con-{school_key}-{len(consents) + 1:05d}",
                    "group_id": config.group_id,
                    "school_id": school_id,
                    "guardian_id": guardian["guardian_id"],
                    "family_id": guardian["family_id"],
                    "channel": channel,
                    "granted": not withdrawn,
                    "expires_at": _iso(expires_at),
                    "withdrawn": withdrawn,
                    "recorded_at": _iso(config.as_of - timedelta(days=30)),
                    "source": "admissions_form",
                    "updated_at": _iso(config.as_of),
                }
            )
    consents.sort(key=lambda item: item["consent_id"])

    # Finance invoices, one per family.
    invoices: list[dict[str, Any]] = []
    for family_index, family in enumerate(families):
        member_id = family["student_ids"][0] if family["student_ids"] else None
        student = next((item for item in students if item["student_id"] == member_id), None)
        grade = student["grade"] if student else "1"
        number = _grade_number(grade)
        if number <= 0:
            amount = 4200.0
        elif number <= 6:
            amount = 6800.0
        else:
            amount = 8400.0
        mod = family_index % 10
        if mod == 0:
            status = "overdue"
            paid = 0.0
        elif mod == 1:
            status = "partial"
            paid = round(amount * 0.5, 2)
        elif mod == 2:
            status = "pending"
            paid = 0.0
        else:
            status = "paid"
            paid = amount
        invoices.append(
            {
                "invoice_id": f"syn-inv-{school_key}-{family_index + 1:05d}",
                "group_id": config.group_id,
                "school_id": school_id,
                "family_id": family["family_id"],
                "student_id": member_id,
                "academic_year": config.academic_year,
                "term": "Term 1",
                "description": "Tuition fee - Term 1",
                "amount_aed": amount,
                "paid_amount_aed": paid,
                "currency": "AED",
                "issued_date": "2026-09-01",
                "due_date": "2026-09-30",
                "status": status,
                "updated_at": _iso(config.as_of),
            }
        )
    invoices.sort(key=lambda item: item["invoice_id"])

    # Synthetic document metadata for ingestion tests.
    documents: list[dict[str, Any]] = []
    doc_count = max(5, len(students) // 25)
    doc_types = ("admission_form", "medical_consent", "consent_form", "transfer_certificate", "passport_copy")
    for index in range(doc_count):
        student = students[(index * 11) % len(students)] if students else None
        if student is None:
            break
        document_id = f"syn-doc-{school_key}-{index + 1:05d}"
        doc_type = doc_types[index % len(doc_types)]
        documents.append(
            {
                "document_id": document_id,
                "group_id": config.group_id,
                "school_id": school_id,
                "student_id": student["student_id"],
                "document_type": doc_type,
                "filename": f"{doc_type}-{student['student_id']}.pdf",
                "media_type": "application/pdf",
                "status": "verified" if index % 4 else "pending_review",
                "uploaded_at": _iso(config.as_of - timedelta(days=14 - (index % 10))),
                "content_excerpt": f"Synthetic {doc_type} placeholder for {student['student_id']}.",
                "checksum": hashlib.sha256(f"{config.seed}:{document_id}".encode()).hexdigest(),
                "updated_at": _iso(config.as_of),
            }
        )
    documents.sort(key=lambda item: item["document_id"])

    # Staff absence / cover rows for coordination tests.
    staff_absences: list[dict[str, Any]] = []
    absence_count = max(4, len(teachers) // 4)
    for index in range(absence_count):
        absent_teacher = teachers[(index * 3) % len(teachers)]
        substitute = teachers[(index * 3 + 1) % len(teachers)]
        school_day = school_days[(index * 2 + 3) % len(school_days)][2]
        staff_absences.append(
            {
                "absence_id": f"syn-abs-{school_key}-{index + 1:04d}",
                "group_id": config.group_id,
                "school_id": school_id,
                "staff_id": absent_teacher["staff_id"],
                "absence_date": school_day.isoformat(),
                "reason": ("sick_leave", "professional_development", "annual_leave")[index % 3],
                "cover_required": True,
                "status": "covered" if index % 3 else "open",
                "substitute_staff_id": substitute["staff_id"] if index % 3 else None,
                "updated_at": _iso(config.as_of),
            }
        )
    staff_absences.sort(key=lambda item: item["absence_id"])

    # A small deterministic incremental change feed (latest changes only).
    change_candidates: list[tuple[str, dict[str, Any]]] = []
    for collection, rows, count in (
        ("students", students, 2),
        ("attendance", attendance_events, 3),
        ("grades", grades, 2),
        ("assessments", assessments, 1),
        ("finance/invoices", invoices, 1),
        ("consents", consents, 1),
        ("clinic/visits", clinic_visits, 1),
        ("staff-absences", staff_absences, 1),
    ):
        for row in rows[-count:]:
            change_candidates.append((collection, row))
    for collection, row in change_candidates:
        entity_id = (
            row.get("student_id")
            if collection == "attendance"
            else row.get("grade_id")
            if collection == "grades"
            else row.get("assessment_id")
            if collection == "assessments"
            else row.get("invoice_id")
            if collection == "finance/invoices"
            else row.get("consent_id")
            if collection == "consents"
            else row.get("visit_id")
            if collection == "clinic/visits"
            else row.get("absence_id")
            if collection == "staff-absences"
            else row.get("student_id")
        )
        if collection == "attendance":
            entity_id = row.get("event_id")
        changes_sink.append(
            {
                "group_id": config.group_id,
                "school_id": school_id,
                "entity": collection,
                "entity_id": entity_id,
                "operation": "upsert",
                "changed_at": _iso(config.as_of - timedelta(minutes=10)),
            }
        )

    return {
        "school": school,
        "calendar": school_calendar,
        "staff": staff,
        "sections": sections,
        "students": students,
        "guardians": guardians,
        "families": families,
        "enrollments": enrollments,
        "timetable": timetable,
        "attendance_sessions": attendance_sessions,
        "attendance_events": attendance_events,
        "assessments": assessments,
        "grades": grades,
        "clinic_visits": clinic_visits,
        "consents": consents,
        "fee_invoices": invoices,
        "documents": documents,
        "staff_absences": staff_absences,
    }


def generate_erp_dataset(config: SimulationConfig | None = None) -> dict[str, Any]:
    """Deterministically generate the full simulated ERP dataset."""
    config = config or SimulationConfig()
    rng = random.Random(config.seed)
    calendar_entries, school_days, holidays = _build_calendar(config)
    specs = _school_specs(config.profile)
    change_sink: list[dict[str, Any]] = []
    per_school: list[dict[str, Any]] = []
    for spec in specs:
        per_school.append(
            _build_school(
                config=config,
                spec=spec,
                rng=rng,
                calendar_entries=calendar_entries,
                school_days=school_days,
                changes_sink=change_sink,
            )
        )

    def flatten(key: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for school_data in per_school:
            rows.extend(school_data[key])
        return rows

    schools = sorted([entry["school"] for entry in per_school], key=lambda item: item["school_id"])
    staff = sorted(flatten("staff"), key=lambda item: item["staff_id"])
    sections = sorted(flatten("sections"), key=lambda item: item["section_id"])
    students = sorted(flatten("students"), key=lambda item: item["student_id"])
    guardians = sorted(flatten("guardians"), key=lambda item: item["guardian_id"])
    families = sorted(flatten("families"), key=lambda item: item["family_id"])
    enrollments = sorted(flatten("enrollments"), key=lambda item: item["enrollment_id"])
    timetable = sorted(flatten("timetable"), key=lambda item: item["timetable_slot_id"])
    attendance_sessions = sorted(flatten("attendance_sessions"), key=lambda item: item["session_id"])
    attendance_events = sorted(flatten("attendance_events"), key=lambda item: item["event_id"])
    assessments = sorted(flatten("assessments"), key=lambda item: item["assessment_id"])
    grades = sorted(flatten("grades"), key=lambda item: item["grade_id"])
    clinic_visits = sorted(flatten("clinic_visits"), key=lambda item: item["visit_id"])
    consents = sorted(flatten("consents"), key=lambda item: item["consent_id"])
    fee_invoices = sorted(flatten("fee_invoices"), key=lambda item: item["invoice_id"])
    documents = sorted(flatten("documents"), key=lambda item: item["document_id"])
    staff_absences = sorted(flatten("staff_absences"), key=lambda item: item["absence_id"])
    calendar = sorted(flatten("calendar"), key=lambda item: item["date"])
    terms = _academic_terms(config)
    changes: list[dict[str, Any]] = []
    for index, change in enumerate(sorted(change_sink, key=lambda item: (item["school_id"], item["entity"], item["entity_id"]))):
        changes.append({"cursor": index + 1, **change})

    counts: dict[str, int] = {
        "schools": len(schools),
        "calendar_days": len(calendar),
        "staff": len(staff),
        "sections": len(sections),
        "students": len(students),
        "active_students": sum(1 for student in students if student.get("active")),
        "guardians": len(guardians),
        "families": len(families),
        "enrollments": len(enrollments),
        "timetable_slots": len(timetable),
        "attendance_sessions": len(attendance_sessions),
        "attendance_events": len(attendance_events),
        "assessments": len(assessments),
        "grades": len(grades),
        "clinic_visits": len(clinic_visits),
        "consents": len(consents),
        "fee_invoices": len(fee_invoices),
        "documents": len(documents),
        "staff_absences": len(staff_absences),
        "changes": len(changes),
    }
    dataset: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "service": SERVICE_NAME,
        "synthetic": True,
        "seed": config.seed,
        "profile": config.profile,
        "group_id": config.group_id,
        "academic_year": config.academic_year,
        "as_of": _iso(config.as_of),
        "generated_at": _iso(config.as_of),
        "reference_date": config.as_of.date().isoformat(),
        "weeks": config.weeks,
        "terms": terms,
        "holidays": [
            {"date": day.isoformat(), "name": name}
            for day, name in sorted(holidays.items())
        ],
        "schools": schools,
        "calendar": calendar,
        "staff": staff,
        "sections": sections,
        "students": students,
        "guardians": guardians,
        "families": families,
        "enrollments": enrollments,
        "timetable": timetable,
        "attendance_sessions": attendance_sessions,
        "attendance_events": attendance_events,
        "assessments": assessments,
        "grades": grades,
        "clinic_visits": clinic_visits,
        "consents": consents,
        "fee_invoices": fee_invoices,
        "documents": documents,
        "staff_absences": staff_absences,
        "changes": changes,
        "counts": counts,
    }
    dataset["dataset_hash"] = canonical_dataset_hash(dataset)
    return dataset


def canonical_dataset_hash(dataset: dict[str, Any]) -> str:
    """Hash dataset content excluding the hash field itself."""
    copy = {key: value for key, value in dataset.items() if key != "dataset_hash"}
    canonical = json.dumps(copy, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def summary(dataset: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": dataset["schema_version"],
        "synthetic": dataset["synthetic"],
        "seed": dataset["seed"],
        "profile": dataset["profile"],
        "group_id": dataset["group_id"],
        "school_ids": [school["school_id"] for school in dataset["schools"]],
        "counts": dict(dataset["counts"]),
        "dataset_hash": dataset.get("dataset_hash"),
    }
