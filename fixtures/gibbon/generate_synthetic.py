#!/usr/bin/env python3
"""Generate the deterministic G6 synthetic Gibbon dataset.

Every identity is obviously fake (``Synthetic`` names, ``@synthetic.example``
addresses, ``SYN-`` identifiers) and the output is reproducible from the seed:

    python3 fixtures/gibbon/generate_synthetic.py

Writes ``fixtures/gibbon/synthetic_dataset.json``.
"""

from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

SEED = 20261101
OUT = Path(__file__).resolve().parent / "synthetic_dataset.json"

STUDENTS = 50
STAFF = 10
ATTENDANCE_DAYS = 10
SUBJECTS = ["Mathematics", "English", "Science", "Arabic", "Humanities"]


def school_days(count: int) -> list[dt.date]:
    day = dt.date(2026, 10, 5)
    days: list[dt.date] = []
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def build() -> dict:
    rng = random.Random(SEED)
    days = school_days(ATTENDANCE_DAYS)
    staff = [
        {
            "staff_id": f"SYN-T-{index:02d}",
            "full_name": f"Synthetic Teacher {index:02d}",
            "email": f"teacher{index:02d}@synthetic.example",
            "phone": f"+97150000{index:04d}",
            "role": "leader" if index == 1 else "teacher",
            "subjects": [SUBJECTS[(index - 1) % len(SUBJECTS)]],
        }
        for index in range(1, STAFF + 1)
    ]

    students = []
    parents = []
    for index in range(1, STUDENTS + 1):
        student_id = f"SYN-S-{index:04d}"
        parent_id = f"SYN-P-{index:04d}"
        grade = (index - 1) % 12 + 1
        students.append({
            "source_student_id": student_id,
            "first_name": "Synthetic",
            "last_name": f"Student {index:04d}",
            "gender": "F" if index % 2 == 0 else "M",
            "date_of_birth": f"{2016 - (grade - 1) // 2:04d}-09-01",
            "grade_level": grade,
            "emirates_id": f"SYN-EMIRATES-{index:04d}",
            "nationality": "Synthetic",
            "parent_id": parent_id,
            "is_active": True,
        })
        parents.append({
            "parent_id": parent_id,
            "full_name": f"Synthetic Parent {index:04d}",
            "email": f"parent{index:04d}@synthetic.example",
            "phone": f"+97150000{index:04d}",
            "relationship": "Parent/Guardian",
            "student_ids": [student_id],
        })

    attendance = []
    for student in students:
        for day in days:
            status = rng.choices(
                ["present", "late", "absent", "left"],
                weights=[80, 10, 8, 2], k=1,
            )[0]
            attendance.append({
                "student_id": student["source_student_id"],
                "date": day.isoformat(),
                "status": status,
                "period": rng.randint(1, 6),
            })

    fees = []
    for student in students:
        overdue = student["grade_level"] % 4 == 0
        fees.append({
            "invoice_id": f"SYN-FEE-{student['source_student_id'][-4:]}",
            "student_id": student["source_student_id"],
            "amount": 18000.00,
            "currency": "AED",
            "status": "Overdue" if overdue else "Issued",
            "issue_date": "2026-09-01",
            "due_date": "2026-09-30" if overdue else "2026-11-30",
        })

    absences = [
        {
            "staff_id": staff_member["staff_id"],
            "date": days[(index * 2) % len(days)].isoformat(),
            "reason": f"Synthetic planned leave {index:02d}",
            "coverage_required": "Y",
        }
        for index, staff_member in enumerate(staff, start=1)
    ]

    timetable = []
    for index, student in enumerate(students, start=1):
        for day_index, day in enumerate(days[:5]):
            teacher = staff[(index + day_index) % len(staff)]
            timetable.append({
                "slot_id": f"SYN-SLOT-{index:04d}-{day_index + 1}",
                "student_id": student["source_student_id"],
                "teacher_id": teacher["staff_id"],
                "subject": teacher["subjects"][0],
                "day": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"][day_index],
                "period": day_index + 2,
                "room": f"SYN-ROOM-{100 + day_index}",
            })

    return {
        "schema_version": 1,
        "is_synthetic": True,
        "seed": SEED,
        "school_id": "default",
        "school_name": "MSOE Synthetic Test School",
        "generated_at": "2026-11-01T00:00:00Z",
        "counts": {
            "students": len(students),
            "parents": len(parents),
            "staff": len(staff),
            "attendance": len(attendance),
            "fees": len(fees),
            "absences": len(absences),
            "timetable": len(timetable),
        },
        "students": students,
        "parents": parents,
        "staff": staff,
        "attendance": attendance,
        "fees": fees,
        "absences": absences,
        "timetable": timetable,
    }


def main() -> int:
    data = build()
    OUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({', '.join(f'{k}={v}' for k, v in data['counts'].items())})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
