"""Bench bridge from the simulated school ERP to Alan's workspace dataset."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from typing import Any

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
from simulated_erp.generator import (
    DEFAULT_SEED,
    SimulationConfig,
    generate_erp_dataset,
)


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
                content_hash=sha256(content.encode("utf-8")).hexdigest(),
            )
        )
    return tuple(fixtures)


def workspace_dataset_from_erp(
    erp: dict[str, Any],
    *,
    synced_at: datetime | None = None,
) -> SyntheticDataset:
    """Convert a simulated ERP snapshot into the canonical workspace dataset.

    ``synced_at`` is when the bench last pulled the snapshot from the simulated
    ERP.  It defaults to the dataset's own ``as_of`` so generation stays
    deterministic; the live review backend passes the injection time so its
    freshness gate reflects the actual sync rather than the seed date.
    """
    as_of = datetime.fromisoformat(erp["as_of"])
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=timezone.utc)
    if synced_at is None:
        synced_at = as_of
    elif synced_at.tzinfo is None:
        synced_at = synced_at.replace(tzinfo=timezone.utc)
    group_id = erp["group_id"]
    schools = tuple(
        School(
            school_id=row["school_id"],
            group_id=row["group_id"],
            name=row["name"],
            timezone=row.get("timezone", "Asia/Dubai"),
        )
        for row in erp["schools"]
    )
    staff = tuple(
        Staff(
            staff_id=row["staff_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            role_ids=tuple(row.get("role_ids", [])),
            display_name=row["display_name"],
        )
        for row in erp["staff"]
    )
    families = tuple(
        Family(
            family_id=row["family_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            guardian_ids=tuple(row.get("guardian_ids", [])),
        )
        for row in erp["families"]
    )
    guardians = tuple(
        Guardian(
            guardian_id=row["guardian_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            family_id=row["family_id"],
            relationship=row["relationship"],
            display_name=row["display_name"],
            contact_email=row["contact_email"],
            contact_phone=row["contact_phone"],
        )
        for row in erp["guardians"]
    )
    sections = tuple(
        Section(
            section_id=row["section_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            grade=row["grade"],
            label=row["label"],
            homeroom_staff_id=row["homeroom_staff_id"],
        )
        for row in erp["sections"]
    )
    students = tuple(
        Student(
            student_id=row["student_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            section_id=row["section_id"],
            grade=row["grade"],
            family_id=row["family_id"],
            display_name=row["display_name"],
            flags=tuple(row.get("flags", [])),
            active=bool(row.get("active", True)),
        )
        for row in erp["students"]
    )
    enrollments = tuple(
        Enrollment(
            enrollment_id=row["enrollment_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            student_id=row["student_id"],
            section_id=row["section_id"],
            academic_year=row["academic_year"],
            active=bool(row.get("active", True)),
        )
        for row in erp["enrollments"]
    )
    sessions = tuple(
        AttendanceSession(
            session_id=row["session_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            section_id=row["section_id"],
            session_date=row["session_date"],
            week=int(row["week"]),
            marked=bool(row.get("marked", True)),
        )
        for row in erp["attendance_sessions"]
    )
    attendance_events = tuple(
        AttendanceEvent(
            event_id=row["event_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            student_id=row["student_id"],
            section_id=row["section_id"],
            session_id=row["session_id"],
            session_date=row["session_date"],
            week=int(row["week"]),
            code=row["code"],
            minutes_late=row.get("minutes_late"),
        )
        for row in erp["attendance_events"]
    )
    assessments = tuple(
        Assessment(
            assessment_id=row["assessment_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            grade=row["grade"],
            subject=row["subject"],
            name=row["name"],
            unit=row["unit"],
            max_score=float(row["max_score"]),
            published=bool(row.get("published", True)),
        )
        for row in erp["assessments"]
    )
    grades = tuple(
        Grade(
            grade_id=row["grade_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            student_id=row["student_id"],
            section_id=row["section_id"],
            assessment_id=row["assessment_id"],
            grade=row["letter"],
            score=row.get("score"),
            max_score=float(row["max_score"]),
        )
        for row in erp["grades"]
    )
    clinic_visits = tuple(
        ClinicVisit(
            visit_id=row["visit_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            student_id=row["student_id"],
            section_id=row["section_id"],
            visit_date=row["visit_date"],
            week=int(row["week"]),
            category=row["category"],
            clinic_note=row.get("notes", "[D4_MASKED]"),
        )
        for row in erp["clinic_visits"]
    )
    consents = tuple(
        ConsentRecord(
            consent_id=row["consent_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            guardian_id=row["guardian_id"],
            family_id=row["family_id"],
            channel=row["channel"],
            granted=bool(row["granted"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            withdrawn=bool(row["withdrawn"]),
        )
        for row in erp["consents"]
    )
    fee_invoices = tuple(
        FeeInvoice(
            invoice_id=row["invoice_id"],
            group_id=row["group_id"],
            school_id=row["school_id"],
            family_id=row["family_id"],
            student_id=row["student_id"],
            amount_aed=float(row["amount_aed"]),
            due_date=row["due_date"],
            status=row["status"],
        )
        for row in erp["fee_invoices"]
    )

    sync_status: list[SyncStatus] = []
    for school in schools:
        school_events = [e for e in attendance_events if e.school_id == school.school_id]
        school_grades = [g for g in grades if g.school_id == school.school_id]
        school_fees = [f for f in fee_invoices if f.school_id == school.school_id]
        sync_status.extend(
            [
                SyncStatus(
                    group_id=group_id,
                    school_id=school.school_id,
                    source_system="simulated-sis",
                    dataset="attendance",
                    last_success_at=synced_at - timedelta(hours=1),
                    as_of=synced_at,
                    rows=len(school_events),
                    watermark="erp-bench",
                ),
                SyncStatus(
                    group_id=group_id,
                    school_id=school.school_id,
                    source_system="simulated-sis",
                    dataset="gradebook",
                    last_success_at=synced_at - timedelta(hours=2),
                    as_of=synced_at,
                    rows=len(school_grades),
                    watermark="erp-bench",
                ),
                SyncStatus(
                    group_id=group_id,
                    school_id=school.school_id,
                    source_system="simulated-finance",
                    dataset="fees",
                    last_success_at=synced_at - timedelta(hours=3),
                    as_of=synced_at,
                    rows=len(school_fees),
                    watermark="erp-bench",
                ),
            ]
        )
    sync_status.sort(key=lambda item: (item.school_id, item.dataset, item.source_system))

    absence_counts: dict[str, int] = {}
    for event in attendance_events:
        if event.code == "A":
            absence_counts[event.student_id] = absence_counts.get(event.student_id, 0) + 1
    attendance_ladder = []
    for student in students:
        days = absence_counts.get(student.student_id, 0)
        if days < 3:
            continue
        notices = ["DAY_3"] + (["DAY_6"] if days >= 6 else []) + (["DAY_10"] if days >= 10 else [])
        attendance_ladder.append(
            {
                "student_id": student.student_id,
                "section_id": student.section_id,
                "effective_absence_days": days,
                "notices": notices,
            }
        )
    unmarked = sorted(s.session_id for s in sessions if not s.marked)
    sibling_families = sorted(f.family_id for f in families if len(f.guardian_ids) >= 1 and sum(1 for st in students if st.family_id == f.family_id) > 1)
    expired_guardians = sorted(
        {c.guardian_id for c in consents if c.channel in ("gmail", "outlook") and c.expires_at < as_of}
    )
    withdrawn_guardians = sorted(
        {c.guardian_id for c in consents if c.withdrawn}
    )
    policy_fixtures = _policy_fixtures()
    markers: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "reference_date": erp["reference_date"],
        "two_tenants": sorted(school.school_id for school in schools),
        "unmarked_sessions": unmarked,
        "attendance_ladder": attendance_ladder,
        "sibling_families": sibling_families,
        "small_cell_subgroups": {
            "support_plan": sorted(
                student.student_id for student in students if "support_plan" in student.flags
            )
        },
        "stale_datasets": [],
        "consent_expired_guardian_ids": expired_guardians,
        "consent_withdrawn_guardian_ids": withdrawn_guardians,
        "curfew_boundary_examples": [
            {"local": "2026-12-10T19:59:00+04:00", "in_curfew": False},
            {"local": "2026-12-10T20:00:00+04:00", "in_curfew": True},
            {"local": "2026-12-11T06:59:00+04:00", "in_curfew": True},
            {"local": "2026-12-11T07:00:00+04:00", "in_curfew": False},
        ],
        "policy_revisions": [
            {
                "document_id": fixture.document_id,
                "source": fixture.source,
                "revision": fixture.revision,
                "effective_date": fixture.effective_date,
            }
            for fixture in policy_fixtures
        ],
        "erp_dataset_hash": erp.get("dataset_hash"),
        "erp_profile": erp.get("profile"),
        "roster_counts": {
            school.school_id: sum(
                1
                for student in students
                if student.school_id == school.school_id and student.active
            )
            for school in schools
        },
    }

    return SyntheticDataset(
        seed=int(erp["seed"]),
        generated_for_date=date.fromisoformat(erp["reference_date"]),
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
        attendance_events=attendance_events,
        assessments=assessments,
        grades=grades,
        clinic_visits=clinic_visits,
        consents=consents,
        fee_invoices=fee_invoices,
        sync_status=tuple(sync_status),
        policy_fixtures=policy_fixtures,
        markers=markers,
    )


def build_workspace_dataset(
    *,
    profile: str = "standard",
    seed: int = DEFAULT_SEED,
    synced_at: datetime | None = None,
) -> SyntheticDataset:
    erp = generate_erp_dataset(SimulationConfig(profile=profile, seed=seed))
    return workspace_dataset_from_erp(erp, synced_at=synced_at)
