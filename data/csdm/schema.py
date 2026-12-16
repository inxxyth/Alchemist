"""Canonical School Data Model (CSDM) v1 entity names and typed records.

Every record carries group_id and school_id; source of truth stays with the
source system and these are canonical projections for synthetic spike use.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

DOMAIN_ENTITIES: dict[str, tuple[str, ...]] = {
    "identity_people": (
        "Student",
        "Guardian",
        "Family",
        "Staff",
        "Role",
        "OrgUnit",
        "Assignment",
        "Delegation",
    ),
    "academic": (
        "Program",
        "Course",
        "Section",
        "Enrollment",
        "TimetableSlot",
        "Assessment",
        "Grade",
        "ReportPeriod",
        "AttendanceSession",
        "AttendanceCode",
        "AttendanceEvent",
        "BehaviourEvent",
    ),
    "wellbeing_inclusion": (
        "ClinicVisit",
        "MedicationOrder",
        "Consent",
        "CounselingCase",
        "SafeguardingConcern",
        "SENProfile",
        "Intervention",
        "RiskFlag",
    ),
    "admissions": (
        "AdmissionApplication",
        "Enquiry",
        "Tour",
        "Offer",
        "WaitlistEntry",
    ),
    "finance_ops": (
        "FeeInvoice",
        "Payment",
        "PaymentPlan",
        "BudgetLine",
        "Vendor",
        "PurchaseRequest",
        "Asset",
        "TransportRoute",
        "BusIncident",
    ),
    "communication_work": (
        "Communication",
        "MessageTemplate",
        "Campaign",
        "Task",
        "Meeting",
        "Decision",
        "ApprovalAction",
        "OutboxAction",
        "AuditEvent",
    ),
    "knowledge": (
        "PolicyDocument",
        "Clause",
        "Requirement",
        "Control",
        "EvidenceItem",
        "InspectionCriterion",
        "Template",
        "Skill",
        "Signal",
        "Investigation",
        "Insight",
        "MemoryEntry",
    ),
    "documents": ("Document", "DocumentVersion", "Extraction", "Citation"),
}

CANONICAL_ENTITY_NAMES: frozenset[str] = frozenset(
    name for names in DOMAIN_ENTITIES.values() for name in names
)

ATTENDANCE_CODES: frozenset[str] = frozenset({"P", "A", "L", "E", "H"})
PUBLISHED_ASSESSMENT_GRADES: tuple[str, ...] = ("A", "B", "C", "D", "F")


@dataclass(frozen=True)
class School:
    school_id: str
    group_id: str
    name: str
    timezone: str = "Asia/Dubai"


@dataclass(frozen=True)
class Staff:
    staff_id: str
    group_id: str
    school_id: str
    role_ids: tuple[str, ...]
    display_name: str


@dataclass(frozen=True)
class Family:
    family_id: str
    group_id: str
    school_id: str
    guardian_ids: tuple[str, ...]


@dataclass(frozen=True)
class Guardian:
    guardian_id: str
    group_id: str
    school_id: str
    family_id: str
    relationship: str
    display_name: str
    contact_email: str
    contact_phone: str


@dataclass(frozen=True)
class Section:
    section_id: str
    group_id: str
    school_id: str
    grade: str
    label: str
    homeroom_staff_id: str


@dataclass(frozen=True)
class Student:
    student_id: str
    group_id: str
    school_id: str
    section_id: str
    grade: str
    family_id: str
    display_name: str
    flags: tuple[str, ...] = ()
    active: bool = True


@dataclass(frozen=True)
class Enrollment:
    enrollment_id: str
    group_id: str
    school_id: str
    student_id: str
    section_id: str
    academic_year: str
    active: bool = True


@dataclass(frozen=True)
class AttendanceSession:
    session_id: str
    group_id: str
    school_id: str
    section_id: str
    session_date: str
    week: int
    marked: bool = True


@dataclass(frozen=True)
class AttendanceEvent:
    event_id: str
    group_id: str
    school_id: str
    student_id: str
    section_id: str
    session_id: str
    session_date: str
    week: int
    code: str
    minutes_late: Optional[int] = None


@dataclass(frozen=True)
class Assessment:
    assessment_id: str
    group_id: str
    school_id: str
    grade: str
    subject: str
    name: str
    unit: str
    max_score: float
    published: bool


@dataclass(frozen=True)
class Grade:
    grade_id: str
    group_id: str
    school_id: str
    student_id: str
    section_id: str
    assessment_id: str
    grade: str
    score: Optional[float]
    max_score: float


@dataclass(frozen=True)
class ClinicVisit:
    visit_id: str
    group_id: str
    school_id: str
    student_id: str
    section_id: str
    visit_date: str
    week: int
    category: str
    clinic_note: str = "[D4_MASKED]"


@dataclass(frozen=True)
class ConsentRecord:
    consent_id: str
    group_id: str
    school_id: str
    guardian_id: str
    family_id: str
    channel: str
    granted: bool
    expires_at: datetime
    withdrawn: bool = False


@dataclass(frozen=True)
class FeeInvoice:
    invoice_id: str
    group_id: str
    school_id: str
    family_id: str
    student_id: str
    amount_aed: float
    due_date: str
    status: str


@dataclass(frozen=True)
class SyncStatus:
    group_id: str
    school_id: str
    source_system: str
    dataset: str
    last_success_at: datetime
    as_of: datetime
    rows: int
    watermark: str


@dataclass(frozen=True)
class PolicyFixture:
    """Clearly labelled synthetic Policy MCP transport fixture."""

    document_id: str
    title: str
    source: str
    revision: str
    effective_date: str
    content: str
    clauses: tuple[dict[str, str], ...]
    content_hash: str

    def transport_response(self) -> dict[str, object]:
        return {
            "document_id": self.document_id,
            "title": self.title,
            "source": self.source,
            "revision": self.revision,
            "effective_date": self.effective_date,
            "content": self.content,
            "clauses": [dict(c) for c in self.clauses],
            "content_hash": self.content_hash,
        }


@dataclass(frozen=True)
class SyntheticDataset:
    seed: int
    generated_for_date: date
    as_of: datetime
    group_id: str
    schools: tuple[School, ...]
    staff: tuple[Staff, ...]
    families: tuple[Family, ...]
    guardians: tuple[Guardian, ...]
    sections: tuple[Section, ...]
    students: tuple[Student, ...]
    enrollments: tuple[Enrollment, ...]
    sessions: tuple[AttendanceSession, ...]
    attendance_events: tuple[AttendanceEvent, ...]
    assessments: tuple[Assessment, ...]
    grades: tuple[Grade, ...]
    clinic_visits: tuple[ClinicVisit, ...]
    consents: tuple[ConsentRecord, ...]
    fee_invoices: tuple[FeeInvoice, ...]
    sync_status: tuple[SyncStatus, ...]
    policy_fixtures: tuple[PolicyFixture, ...] = ()
    markers: dict[str, object] = field(default_factory=dict)

    def school_ids(self) -> tuple[str, ...]:
        return tuple(s.school_id for s in self.schools)
