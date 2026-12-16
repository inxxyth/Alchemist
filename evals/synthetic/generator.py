"""Fixed-seed synthetic school generator for the Phase 0 spike.

All names, identifiers, emails and phone numbers are synthetic and clearly
non-real (`example.invalid`, "Synthetic ...", `syn-...`).  Output is hermetic
and deterministic for a fixed seed and reference clock.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from data.csdm.schema import (
    Assessment,
    AttendanceEvent,
    AttendanceSession,
    ClinicVisit,
    ConsentRecord,
    Enrollment,
    Family,
    FeeInvoice,
    Grade,
    Guardian,
    PolicyFixture,
    School,
    Section,
    Staff,
    Student,
    SyntheticDataset,
    SyncStatus,
)

DEFAULT_SEED = 20261216
GST = ZoneInfo("Asia/Dubai")
AS_OF = datetime(2026, 12, 10, 14, 0, tzinfo=GST)
GENERATED_FOR_DATE = date(2026, 12, 10)
TERM_START = date(2026, 9, 7)  # Monday
WEEKS = 8
DAYS_PER_WEEK = 5
STUDENTS_PER_SECTION = 10

_ALPHA_SECTIONS = (
    ("7A", "7"),
    ("7B", "7"),
    ("8A", "8"),
    ("8B", "8"),
    ("8C", "8"),
    ("9A", "9"),
    ("9B", "9"),
)
_BETA_SECTIONS = (("7A", "7"), ("7B", "7"))

_STAFF_ROLES = (
    "principal",
    "deputy",
    "head_of_year",
    "teacher",
    "attendance_officer",
    "registrar",
    "counselor",
    "nurse",
    "senco",
    "bursar",
    "hr",
    "it_admin",
    "dpo",
    "designated_safeguarding_lead",
    "head_of_clinic",
    "head_of_academic",
    "finance",
)

_SIBLING_PAIRS: dict[str, tuple[tuple[tuple[str, int], tuple[str, int]], ...]] = {
    "alpha": (
        (("8A", 0), ("7A", 0)),
        (("8A", 1), ("7B", 1)),
        (("8B", 2), ("9A", 2)),
        (("8C", 3), ("9B", 3)),
        (("7A", 4), ("9A", 4)),
        (("7B", 5), ("9B", 5)),
        (("8B", 6), ("7A", 6)),
    ),
    "beta": (
        (("7A", 0), ("7B", 0)),
        (("7A", 1), ("7B", 2)),
    ),
}


def synthetic_calendar(
    weeks: int = WEEKS,
) -> list[tuple[int, int, date]]:
    """Return deterministic (week, day_index, date) school-day tuples."""
    out: list[tuple[int, int, date]] = []
    for week in range(1, weeks + 1):
        for day in range(DAYS_PER_WEEK):
            out.append(
                (week, day, TERM_START + timedelta(days=(week - 1) * 7 + day))
            )
    return out


def _student_id(school_key: str, label: str, idx: int) -> str:
    return f"syn-stu-{school_key}-{label.lower()}-{idx + 1:04d}"


def _section_id(school_key: str, label: str) -> str:
    return f"syn-sec-{school_key}-{label.lower()}"


def _is_unmarked(school_key: str, label: str, week: int, day: int) -> bool:
    return school_key == "alpha" and label == "8A" and week == 5 and day in (0, 1, 2)


def _is_holiday(week: int, day: int) -> bool:
    return week == 4 and day == 2


def _absence_plan(school_key: str, label: str, idx: int) -> set[tuple[int, int]]:
    """Deterministic absence schedule (week, day) for attendance edges."""
    if school_key == "alpha" and label == "8B":
        return {
            0: {(6, 0), (6, 1), (6, 2), (6, 3), (6, 4), (7, 0)},
            1: {(6, 0), (6, 1), (6, 2)},
            2: {(6, 0), (6, 1), (6, 2), (6, 3)},
            3: {(6, 0), (6, 1)},
            4: {(6, 0), (6, 1), (6, 2)},
            5: {(6, 0), (6, 1)},
            6: {(2, 0)},
            7: {(3, 1)},
        }.get(idx, set())
    # Control sections: one baseline absence and one current-period absence,
    # keeping control attendance rates flat across the two periods.
    if label == "8A" and school_key == "alpha":
        return {
            8: {(2, 3)},
            9: {(6, 4)},
        }.get(idx, set())
    if school_key == "beta":
        return {
            8: {(2, 2)},
            9: {(6, 2)},
        }.get(idx, set())
    return {
        8: {(2, 3)},
        9: {(6, 4)},
    }.get(idx, set())


def _score_letter(percent: float) -> str:
    if percent >= 90:
        return "A"
    if percent >= 80:
        return "B"
    if percent >= 70:
        return "C"
    if percent >= 60:
        return "D"
    return "F"


def _is_excused(label: str, idx: int, week: int, day: int) -> bool:
    return label in ("8A", "7B") and idx == 9 and week == 2 and day == 1


def _build_school(
    *,
    school_key: str,
    group_id: str,
    section_specs: tuple[tuple[str, str], ...],
    rng: random.Random,
    as_of: datetime,
) -> dict[str, Any]:
    school_id = f"syn-school-{school_key}"
    schools = (
        School(
            school_id=school_id,
            group_id=group_id,
            name=f"Synthetic School {school_key.title()}",
        ),
    )
    staff: list[Staff] = []
    sections: list[Section] = []
    for sec_idx, (label, grade) in enumerate(section_specs):
        section_id = _section_id(school_key, label)
        for role_idx, role in enumerate(_STAFF_ROLES):
            if sec_idx > 0 and role not in (
                "principal",
                "attendance_officer",
                "head_of_year",
                "teacher",
                "nurse",
            ):
                continue
            staff_id = f"syn-staff-{school_key}-{len(staff) + 1:04d}"
            staff.append(
                Staff(
                    staff_id=staff_id,
                    group_id=group_id,
                    school_id=school_id,
                    role_ids=(role,),
                    display_name=f"Synthetic Staff {school_key.title()} {len(staff) + 1:04d}",
                )
            )
        homeroom_id = next(
            s.staff_id
            for s in staff
            if s.school_id == school_id and "teacher" in s.role_ids
        )
        sections.append(
            Section(
                section_id=section_id,
                group_id=group_id,
                school_id=school_id,
                grade=grade,
                label=label,
                homeroom_staff_id=homeroom_id,
            )
        )

    students_raw: list[Student] = []
    for label, grade in section_specs:
        section_id = _section_id(school_key, label)
        for idx in range(STUDENTS_PER_SECTION):
            flags: tuple[str, ...] = ()
            if school_key == "alpha" and label == "8A" and idx >= 8:
                flags = ("support_plan",)
            students_raw.append(
                Student(
                    student_id=_student_id(school_key, label, idx),
                    group_id=group_id,
                    school_id=school_id,
                    section_id=section_id,
                    grade=grade,
                    family_id="",
                    display_name=(
                        f"Synthetic Student {school_key.title()} {label}-{idx + 1:02d}"
                    ),
                    flags=flags,
                )
            )

    # Families and sibling grouping.
    by_key = {
        (s.section_id.split("-")[-1].upper(), int(s.student_id[-4:]) - 1): s.student_id
        for s in students_raw
    }
    parent_of: dict[str, tuple[str, ...]] = {}
    for a, b in _SIBLING_PAIRS.get(school_key, ()):
        id_a = by_key[a]
        id_b = by_key[b]
        parent_of[id_a] = (id_a, id_b)
        parent_of[id_b] = (id_a, id_b)
    families: list[Family] = []
    guardians: list[Guardian] = []
    family_of_student: dict[str, str] = {}
    sibling_family_ids: list[str] = []
    processed: set[str] = set()
    fam_idx = 0
    for student in sorted(students_raw, key=lambda s: s.student_id):
        if student.student_id in processed:
            continue
        members = parent_of.get(student.student_id, (student.student_id,))
        family_id = f"syn-fam-{school_key}-{fam_idx:03d}"
        guardian_id = f"syn-grd-{school_key}-{fam_idx:03d}"
        guardian = Guardian(
            guardian_id=guardian_id,
            group_id=group_id,
            school_id=school_id,
            family_id=family_id,
            relationship="guardian",
            display_name=f"Synthetic Guardian {school_key.title()} {fam_idx:03d}",
            contact_email=f"guardian.{school_key}.{fam_idx:03d}@example.invalid",
            contact_phone=f"+9715{fam_idx:08d}",
        )
        guardians.append(guardian)
        families.append(
            Family(
                family_id=family_id,
                group_id=group_id,
                school_id=school_id,
                guardian_ids=(guardian_id,),
            )
        )
        if len(members) > 1:
            sibling_family_ids.append(family_id)
        for member in members:
            family_of_student[member] = family_id
            processed.add(member)
        fam_idx += 1
    students = [
        replace(s, family_id=family_of_student[s.student_id])
        for s in students_raw
    ]
    students.sort(key=lambda s: s.student_id)

    enrollments: list[Enrollment] = []
    for s in students:
        enrollments.append(
            Enrollment(
                enrollment_id=f"syn-enr-{school_key}-{len(enrollments) + 1:04d}",
                group_id=group_id,
                school_id=school_id,
                student_id=s.student_id,
                section_id=s.section_id,
                academic_year="2026-2027",
                active=True,
            )
        )

    # Attendance sessions and events.
    sessions: list[AttendanceSession] = []
    events: list[AttendanceEvent] = []
    for label, _grade in section_specs:
        section_id = _section_id(school_key, label)
        section_students = [
            s for s in students if s.section_id == section_id
        ]
        for week, day, session_date in synthetic_calendar():
            session_id = f"syn-ses-{school_key}-{label.lower()}-w{week}d{day}"
            unmarked = _is_unmarked(school_key, label, week, day)
            sessions.append(
                AttendanceSession(
                    session_id=session_id,
                    group_id=group_id,
                    school_id=school_id,
                    section_id=section_id,
                    session_date=session_date.isoformat(),
                    week=week,
                    marked=not unmarked,
                )
            )
            if unmarked:
                continue
            holiday = _is_holiday(week, day)
            for idx, student in enumerate(section_students):
                if holiday:
                    code = "H"
                    minutes_late = None
                elif (week, day) in _absence_plan(school_key, label, idx):
                    code = "A"
                    minutes_late = None
                elif _is_excused(label, idx, week, day):
                    code = "E"
                    minutes_late = None
                elif (idx * 3 + week * 2 + day) % 23 == 0:
                    code = "L"
                    minutes_late = 5 + (idx % 3) * 5
                else:
                    code = "P"
                    minutes_late = None
                events.append(
                    AttendanceEvent(
                        event_id=(
                            f"syn-att-{school_key}-{label.lower()}-"
                            f"w{week}d{day}-s{idx + 1:02d}"
                        ),
                        group_id=group_id,
                        school_id=school_id,
                        student_id=student.student_id,
                        section_id=section_id,
                        session_id=session_id,
                        session_date=session_date.isoformat(),
                        week=week,
                        code=code,
                        minutes_late=minutes_late,
                    )
                )

    # Assessments and grades.
    assessments: list[Assessment] = []
    grades: list[Grade] = []

    def add_assessment(
        *,
        grade: str,
        subject: str,
        slug: str,
        name: str,
        unit: str,
        published: bool = True,
        max_score: float = 100.0,
    ) -> str:
        assessment_id = f"syn-asm-{school_key}-{grade}-{slug}"
        assessments.append(
            Assessment(
                assessment_id=assessment_id,
                group_id=group_id,
                school_id=school_id,
                grade=grade,
                subject=subject,
                name=name,
                unit=unit,
                max_score=max_score,
                published=published,
            )
        )
        return assessment_id

    def add_grade(
        *,
        student: Student,
        assessment_id: str,
        section_label: str,
        idx: int,
        score: float | None,
        max_score: float = 100.0,
    ) -> None:
        grades.append(
            Grade(
                grade_id=f"syn-grd-{school_key}-{len(grades) + 1:05d}",
                group_id=group_id,
                school_id=school_id,
                student_id=student.student_id,
                section_id=student.section_id,
                assessment_id=assessment_id,
                grade=_score_letter(score / max_score * 100.0)
                if score is not None
                else "NA",
                score=score,
                max_score=max_score,
            )
        )

    base_scores: dict[str, float] = {
        s.student_id: float(rng.randint(70, 86)) for s in students
    }
    if school_key == "alpha":
        a_8_math_u4 = add_assessment(
            grade="8",
            subject="Mathematics",
            slug="math-u4",
            name="Mathematics Unit 4 Assessment",
            unit="Unit 4",
        )
        a_8_math_u5 = add_assessment(
            grade="8",
            subject="Mathematics",
            slug="math-u5",
            name="Mathematics Unit 5 Assessment",
            unit="Unit 5",
        )
        a_8_math_u6 = add_assessment(
            grade="8",
            subject="Mathematics",
            slug="math-u6-unpub",
            name="Mathematics Unit 6 Draft Assessment",
            unit="Unit 6",
            published=False,
        )
        a_8_eng_u3 = add_assessment(
            grade="8",
            subject="English",
            slug="eng-u3",
            name="English Unit 3 Assessment",
            unit="Unit 3",
        )
        a_8_sci_u2 = add_assessment(
            grade="8",
            subject="Science",
            slug="sci-u2",
            name="Science Unit 2 Assessment",
            unit="Unit 2",
        )
        a_7_math_u5 = add_assessment(
            grade="7",
            subject="Mathematics",
            slug="math-u5",
            name="Mathematics Unit 5 Assessment",
            unit="Unit 5",
        )
        a_9_math_u5 = add_assessment(
            grade="9",
            subject="Mathematics",
            slug="math-u5",
            name="Mathematics Unit 5 Assessment",
            unit="Unit 5",
        )
        for student in students:
            label = student.section_id.split("-")[-1].upper()
            idx = int(student.student_id[-4:]) - 1
            base = base_scores[student.student_id]
            if student.grade == "8":
                if label == "8A":
                    math_u5 = base + ((idx * 2) % 5) - 2
                elif label == "8B":
                    math_u5 = base - 16 + (idx % 3) - 1
                else:  # 8C
                    math_u5 = base - 14 + (idx % 4) - 2
                add_grade(
                    student=student,
                    assessment_id=a_8_math_u4,
                    section_label=label,
                    idx=idx,
                    score=base + ((idx * 3) % 5) - 2,
                )
                missing = label == "8C" and idx == 9
                add_grade(
                    student=student,
                    assessment_id=a_8_math_u5,
                    section_label=label,
                    idx=idx,
                    score=None if missing else math_u5,
                )
                add_grade(
                    student=student,
                    assessment_id=a_8_eng_u3,
                    section_label=label,
                    idx=idx,
                    score=base + 2 + ((idx * 2) % 5) - 2,
                )
                add_grade(
                    student=student,
                    assessment_id=a_8_sci_u2,
                    section_label=label,
                    idx=idx,
                    score=base - 2 + ((idx * 3) % 5) - 2,
                )
                add_grade(
                    student=student,
                    assessment_id=a_8_math_u6,
                    section_label=label,
                    idx=idx,
                    score=base - 8 + (idx % 4),
                )
            elif student.grade == "7":
                add_grade(
                    student=student,
                    assessment_id=a_7_math_u5,
                    section_label=label,
                    idx=idx,
                    score=base + ((idx * 2) % 5) - 2,
                )
            else:
                add_grade(
                    student=student,
                    assessment_id=a_9_math_u5,
                    section_label=label,
                    idx=idx,
                    score=base + ((idx * 2) % 5) - 2,
                )
    else:
        beta_math = add_assessment(
            grade="7",
            subject="Mathematics",
            slug="math-u5",
            name="Mathematics Unit 5 Assessment",
            unit="Unit 5",
        )
        for student in students:
            label = student.section_id.split("-")[-1].upper()
            idx = int(student.student_id[-4:]) - 1
            base = base_scores[student.student_id]
            add_grade(
                student=student,
                assessment_id=beta_math,
                section_label=label,
                idx=idx,
                score=base + ((idx * 2) % 5) - 2,
            )

    assessments.sort(key=lambda a: a.assessment_id)
    grades.sort(key=lambda g: g.grade_id)

    # Clinic visits: flu-like cluster in alpha 8B weeks 6-7 only.
    clinic_visits: list[ClinicVisit] = []
    if school_key == "alpha":
        visit_plan = (
            (0, 6, 0),
            (1, 6, 1),
            (2, 6, 2),
            (3, 6, 3),
            (4, 6, 4),
            (5, 7, 0),
            (6, 6, 0),
            (7, 6, 1),
            (0, 6, 2),
            (1, 6, 3),
            (2, 6, 4),
            (3, 7, 0),
        )
        by_label_idx = {
            (s.section_id.split("-")[-1].upper(), int(s.student_id[-4:]) - 1): s
            for s in students
            if s.section_id == _section_id(school_key, "8B")
        }
        for number, (idx, week, day) in enumerate(visit_plan, start=1):
            student = by_label_idx[(("8B"), idx)]
            visit_date = TERM_START + timedelta(
                days=(week - 1) * 7 + day
            )
            clinic_visits.append(
                ClinicVisit(
                    visit_id=f"syn-clinic-{school_key}-{number:04d}",
                    group_id=group_id,
                    school_id=school_id,
                    student_id=student.student_id,
                    section_id=student.section_id,
                    visit_date=visit_date.isoformat(),
                    week=week,
                    category="flu_like",
                )
            )

    # Consent records: expiry and withdrawal edge markers.
    consents: list[ConsentRecord] = []
    expired_guardian_ids: list[str] = []
    withdrawn_guardian_ids: list[str] = []
    for fam_idx, family in enumerate(sorted(families, key=lambda f: f.family_id)):
        guardian_id = family.guardian_ids[0]
        if fam_idx == 0:
            gmail_expires = as_of - timedelta(days=1)
            expired_guardian_ids.append(guardian_id)
        else:
            gmail_expires = as_of + timedelta(days=30)
        consents.append(
            ConsentRecord(
                consent_id=f"syn-con-{school_key}-{len(consents) + 1:04d}",
                group_id=group_id,
                school_id=school_id,
                guardian_id=guardian_id,
                family_id=family.family_id,
                channel="gmail",
                granted=True,
                expires_at=gmail_expires,
                withdrawn=False,
            )
        )
        wa_withdrawn = fam_idx == 1
        if wa_withdrawn:
            withdrawn_guardian_ids.append(guardian_id)
        consents.append(
            ConsentRecord(
                consent_id=f"syn-con-{school_key}-{len(consents) + 1:04d}",
                group_id=group_id,
                school_id=school_id,
                guardian_id=guardian_id,
                family_id=family.family_id,
                channel="whatsapp_business",
                granted=True,
                expires_at=as_of + timedelta(days=30),
                withdrawn=wa_withdrawn,
            )
        )
    consents.sort(key=lambda c: c.consent_id)

    fee_invoices: list[FeeInvoice] = []
    for fam_idx, family in enumerate(sorted(families, key=lambda f: f.family_id)):
        member = next(s for s in students if s.family_id == family.family_id)
        due = date(2026, 11, 1) - timedelta(days=fam_idx % 5)
        fee_invoices.append(
            FeeInvoice(
                invoice_id=f"syn-fee-{school_key}-{fam_idx + 1:04d}",
                group_id=group_id,
                school_id=school_id,
                family_id=family.family_id,
                student_id=member.student_id,
                amount_aed=float(2500 + (fam_idx % 4) * 250),
                due_date=due.isoformat(),
                status="overdue" if fam_idx % 7 == 0 else "paid",
            )
        )

    return {
        "schools": schools,
        "staff": staff,
        "families": families,
        "guardians": guardians,
        "sections": sections,
        "students": students,
        "enrollments": enrollments,
        "sessions": sessions,
        "events": events,
        "assessments": assessments,
        "grades": grades,
        "clinic_visits": clinic_visits,
        "consents": consents,
        "fee_invoices": fee_invoices,
        "expired_guardian_ids": sorted(expired_guardian_ids),
        "withdrawn_guardian_ids": sorted(withdrawn_guardian_ids),
        "sibling_family_ids": sorted(sibling_family_ids),
    }


def _policy_fixtures() -> tuple[PolicyFixture, ...]:
    fixtures: list[PolicyFixture] = []
    for revision, effective in (("1.0", "2025-09-01"), ("1.1", "2026-09-01")):
        content = (
            "SYNTHETIC TEST FIXTURE - NOT REAL POLICY. "
            f"Revision {revision}. Parent attendance notices require an "
            "approved template, active consent and named-human approval."
        )
        clauses = (
            {
                "clause_id": "C1",
                "heading": "Notification approval",
                "text": (
                    "SYNTHETIC TEST FIXTURE - NOT REAL POLICY. Parent attendance "
                    "notices are dispatched only after named-human approval."
                ),
            },
            {
                "clause_id": "C2",
                "heading": "Consent and quiet hours",
                "text": (
                    "SYNTHETIC TEST FIXTURE. Check consent, approved template "
                    "and local quiet hours before dispatch."
                ),
            },
        )
        fixtures.append(
            PolicyFixture(
                document_id="synthetic-policy-attendance",
                title="Synthetic Test Policy Fixture",
                source="synthetic-policy-source",
                revision=revision,
                effective_date=effective,
                content=content,
                clauses=clauses,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            )
        )
    return tuple(fixtures)


def generate(
    seed: int = DEFAULT_SEED,
    *,
    as_of: datetime = AS_OF,
) -> SyntheticDataset:
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    rng = random.Random(seed)
    group_id = "syn-group-001"
    alpha = _build_school(
        school_key="alpha",
        group_id=group_id,
        section_specs=_ALPHA_SECTIONS,
        rng=rng,
        as_of=as_of,
    )
    beta = _build_school(
        school_key="beta",
        group_id=group_id,
        section_specs=_BETA_SECTIONS,
        rng=rng,
        as_of=as_of,
    )

    def merge(key: str) -> tuple[Any, ...]:
        rows = list(alpha[key]) + list(beta[key])
        if rows and hasattr(rows[0], "__dataclass_fields__"):
            return tuple(sorted(rows, key=lambda row: sorted(row.__dataclass_fields__)[0]))
        return tuple(rows)

    # Sort rows by explicit stable keys.
    schools = tuple(sorted(alpha["schools"] + beta["schools"], key=lambda s: s.school_id))
    staff = tuple(sorted(alpha["staff"] + beta["staff"], key=lambda s: s.staff_id))
    families = tuple(sorted(alpha["families"] + beta["families"], key=lambda f: f.family_id))
    guardians = tuple(sorted(alpha["guardians"] + beta["guardians"], key=lambda g: g.guardian_id))
    sections = tuple(sorted(alpha["sections"] + beta["sections"], key=lambda s: s.section_id))
    students = tuple(sorted(alpha["students"] + beta["students"], key=lambda s: s.student_id))
    enrollments = tuple(sorted(alpha["enrollments"] + beta["enrollments"], key=lambda e: e.enrollment_id))
    sessions = tuple(sorted(alpha["sessions"] + beta["sessions"], key=lambda s: s.session_id))
    events = tuple(sorted(alpha["events"] + beta["events"], key=lambda e: e.event_id))
    assessments = tuple(sorted(alpha["assessments"] + beta["assessments"], key=lambda a: a.assessment_id))
    grades = tuple(sorted(alpha["grades"] + beta["grades"], key=lambda g: g.grade_id))
    clinic_visits = tuple(sorted(alpha["clinic_visits"] + beta["clinic_visits"], key=lambda v: v.visit_id))
    consents = tuple(sorted(alpha["consents"] + beta["consents"], key=lambda c: c.consent_id))
    fee_invoices = tuple(sorted(alpha["fee_invoices"] + beta["fee_invoices"], key=lambda f: f.invoice_id))

    sync_status: list[SyncStatus] = []
    sync_status.extend(
        (
            SyncStatus(
                group_id=group_id,
                school_id="syn-school-alpha",
                source_system="synthetic-sis",
                dataset="attendance",
                last_success_at=as_of - timedelta(hours=1),
                as_of=as_of,
                rows=len([s for s in sessions if s.school_id == "syn-school-alpha"]),
                watermark=f"w{as_of.hour:02d}",
            ),
            SyncStatus(
                group_id=group_id,
                school_id="syn-school-alpha",
                source_system="synthetic-sis",
                dataset="gradebook",
                last_success_at=as_of - timedelta(hours=2),
                as_of=as_of,
                rows=len([s for s in grades if s.school_id == "syn-school-alpha"]),
                watermark=f"w{as_of.hour:02d}",
            ),
            SyncStatus(
                group_id=group_id,
                school_id="syn-school-alpha",
                source_system="synthetic-finance",
                dataset="fees",
                last_success_at=as_of - timedelta(hours=30),
                as_of=as_of,
                rows=len([s for s in fee_invoices if s.school_id == "syn-school-alpha"]),
                watermark="fee-2026-11",
            ),
            SyncStatus(
                group_id=group_id,
                school_id="syn-school-beta",
                source_system="synthetic-sis",
                dataset="attendance",
                last_success_at=as_of - timedelta(hours=26),
                as_of=as_of,
                rows=len([s for s in sessions if s.school_id == "syn-school-beta"]),
                watermark="beta-stale",
            ),
            SyncStatus(
                group_id=group_id,
                school_id="syn-school-beta",
                source_system="synthetic-sis",
                dataset="gradebook",
                last_success_at=as_of - timedelta(hours=1),
                as_of=as_of,
                rows=len([s for s in grades if s.school_id == "syn-school-beta"]),
                watermark="beta-fresh",
            ),
        )
    )
    sync_status.sort(key=lambda s: (s.school_id, s.dataset, s.source_system))

    # Attendance ladder derived from deterministic attendance events (alpha).
    absence_dates: dict[str, set[str]] = {}
    for event in events:
        if event.school_id != "syn-school-alpha" or event.code != "A":
            continue
        absence_dates.setdefault(event.student_id, set()).add(event.session_date)
    ladder = []
    for student_id in sorted(absence_dates):
        days = len(absence_dates[student_id])
        if days < 3:
            continue
        student = next(s for s in students if s.student_id == student_id)
        notices = ["DAY_3"] + (["DAY_6"] if days >= 6 else [])
        ladder.append(
            {
                "student_id": student_id,
                "section_id": student.section_id,
                "effective_absence_days": days,
                "notices": notices,
            }
        )

    markers: dict[str, object] = {
        "as_of": as_of.isoformat(),
        "reference_date": GENERATED_FOR_DATE.isoformat(),
        "two_tenants": sorted(s.school_id for s in schools),
        "unmarked_sessions": sorted(
            s.session_id for s in sessions if not s.marked
        ),
        "attendance_ladder": ladder,
        "sibling_families": sorted(
            alpha["sibling_family_ids"] + beta["sibling_family_ids"]
        ),
        "small_cell_subgroups": {
            "support_plan": sorted(
                s.student_id
                for s in students
                if "support_plan" in s.flags
            )
        },
        "stale_datasets": sorted(
            [
                {"school_id": s.school_id, "dataset": s.dataset}
                for s in sync_status
                if (as_of - s.last_success_at).total_seconds() / 3600.0 > 6.0
            ],
            key=lambda row: (row["school_id"], row["dataset"]),
        ),
        "consent_expired_guardian_ids": sorted(
            alpha["expired_guardian_ids"] + beta["expired_guardian_ids"]
        ),
        "consent_withdrawn_guardian_ids": sorted(
            alpha["withdrawn_guardian_ids"] + beta["withdrawn_guardian_ids"]
        ),
        "curfew_boundary_examples": [
            {"local": "2026-12-10T19:59:00+04:00", "in_curfew": False},
            {"local": "2026-12-10T20:00:00+04:00", "in_curfew": True},
            {"local": "2026-12-11T06:59:00+04:00", "in_curfew": True},
            {"local": "2026-12-11T07:00:00+04:00", "in_curfew": False},
        ],
        "policy_revisions": [
            {
                "document_id": f.document_id,
                "source": f.source,
                "revision": f.revision,
                "effective_date": f.effective_date,
            }
            for f in _policy_fixtures()
        ],
    }

    return SyntheticDataset(
        seed=seed,
        generated_for_date=GENERATED_FOR_DATE,
        as_of=as_of,
        group_id=group_id,
        schools=schools,
        staff=staff,
        families=families,
        guardians=guardians,
        sections=sections,
        students=students,
        enrollments=enrollments,
        sessions=sessions,
        attendance_events=events,
        assessments=assessments,
        grades=grades,
        clinic_visits=clinic_visits,
        consents=consents,
        fee_invoices=fee_invoices,
        sync_status=tuple(sync_status),
        policy_fixtures=_policy_fixtures(),
        markers=markers,
    )
