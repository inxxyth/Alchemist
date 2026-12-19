"""Deterministic school-data aggregate tools for the AI agents.

The model decides what to ask; these functions do the counting, filtering,
joining and arithmetic over the tenant-scoped connected dataset and return
verified facts with an as-of/source label. No PII names are returned.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any, Mapping, Optional

from alan_platform.policy import Domain, evaluate_access
from alan_platform.tenancy import ActorContext, TenantViolation


def _require_scope(dataset: Any, actor: ActorContext) -> None:
    if (
        getattr(dataset, "group_id", None) != actor.group_id
        or actor.school_id not in dataset.school_ids()
    ):
        raise TenantViolation("cross-tenant school data query denied")


def _as_of(dataset: Any, now: Optional[datetime] = None) -> datetime:
    value = getattr(dataset, "as_of", None)
    if isinstance(value, datetime):
        return value
    if now is not None:
        return now
    return datetime.now().astimezone()


def _iso(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value or "")


def _school_rows(rows: Any, actor: ActorContext) -> list[Any]:
    return [row for row in (rows or ()) if getattr(row, "school_id", None) == actor.school_id]


def _section_filter(dataset: Any, actor: ActorContext, section_label: Optional[str]) -> set[str]:
    if not section_label:
        return set()
    wanted = str(section_label).strip().lower()
    return {
        sec.section_id
        for sec in _school_rows(getattr(dataset, "sections", ()), actor)
        if str(sec.label).strip().lower() == wanted
    }


def _actor_section_scope(actor: ActorContext) -> Optional[set[str]]:
    scoped = {
        str(scope).split(":", 1)[1]
        for scope in tuple(getattr(actor, "scopes", ()) or ())
        if isinstance(scope, str) and scope.startswith("section:")
    }
    if scoped:
        return scoped
    if any(
        isinstance(scope, str) and scope.startswith("school:")
        for scope in tuple(getattr(actor, "scopes", ()) or ())
    ):
        return None
    return set()


def _student_ids_for(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str] = None,
    section_label: Optional[str] = None,
) -> set[str]:
    students = _school_rows(getattr(dataset, "students", ()), actor)
    sections = _section_filter(dataset, actor, section_label)
    scope_sections = _actor_section_scope(actor)
    if scope_sections is not None:
        if sections:
            sections &= scope_sections
        else:
            sections = set(scope_sections)
    selected = set()
    for student in students:
        if grade not in (None, "") and str(student.grade) != str(grade):
            continue
        if sections and student.section_id not in sections:
            continue
        if scope_sections is not None and student.section_id not in scope_sections:
            continue
        if getattr(student, "active", True):
            selected.add(student.student_id)
    return selected


DOMAIN_POLICY_MAP: dict[str, Domain] = {
    "roster": Domain.STUDENT,
    "attendance": Domain.ATTENDANCE,
    "assessment": Domain.GRADES,
    "finance": Domain.FINANCE,
    "staff": Domain.STAFF,
    "clinic": Domain.CLINIC,
    "compliance": Domain.COMMS,
}


def _policy_decision(actor: ActorContext, domain_key: str, now: Optional[datetime]) -> Any:
    if domain_key == "overview":
        return evaluate_access(
            actor, Domain.STUDENT, now=now or datetime.now(timezone.utc)
        )
    mapped = DOMAIN_POLICY_MAP.get(domain_key)
    if mapped is None:
        return None
    return evaluate_access(
        actor, mapped, now=now or datetime.now(timezone.utc)
    )


def _overview(
    dataset: Any,
    actor: ActorContext,
    now: Optional[datetime],
    *,
    allowed: Optional[Mapping[str, bool]] = None,
) -> dict[str, Any]:
    flags = {"roster": True, "staff": True, "assessment": True, "clinic": True, "finance": True}
    if allowed is not None:
        flags.update(allowed)
    facts: dict[str, Any] = {}
    if flags.get("roster", True):
        students = _student_ids_for(dataset, actor)
        facts["active_students"] = len(students)
        facts["sections"] = len(_school_rows(dataset.sections, actor))
    if flags.get("staff", True):
        facts["staff"] = len(_school_rows(dataset.staff, actor))
    if flags.get("assessment", True):
        facts["assessments_published"] = sum(
            1 for item in _school_rows(dataset.assessments, actor) if item.published
        )
    if flags.get("clinic", True):
        facts["clinic_visits"] = len(_school_rows(dataset.clinic_visits, actor))
    if flags.get("finance", True):
        invoices = _school_rows(dataset.fee_invoices, actor)
        facts["fee_invoices"] = len(invoices)
        facts["fees_outstanding_aed"] = round(
            sum(
                float(inv.amount_aed)
                for inv in invoices
                if str(inv.status).lower() not in ("paid", "settled")
            ),
            2,
        )
    return facts


def _roster(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
    subject: Optional[str],
) -> dict[str, Any]:
    selected = _student_ids_for(dataset, actor, grade=grade, section_label=section_label)
    students = [
        student
        for student in _school_rows(dataset.students, actor)
        if student.student_id in selected
    ]
    by_grade = Counter(str(student.grade) for student in students)
    by_section = Counter()
    section_labels = {
        sec.section_id: sec.label for sec in _school_rows(dataset.sections, actor)
    }
    for student in students:
        by_section[str(section_labels.get(student.section_id, student.section_id))] += 1
    staff = _school_rows(dataset.staff, actor)
    roles: Counter[str] = Counter()
    for member in staff:
        for role in member.role_ids:
            roles[str(role)] += 1
    return {
        "active_students": len(students),
        "by_grade": dict(sorted(by_grade.items())),
        "by_section": dict(sorted(by_section.items())),
        "staff_total": len(staff),
        "staff_roles": dict(sorted(roles.items())),
    }


def _attendance(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
) -> dict[str, Any]:
    selected = _student_ids_for(dataset, actor, grade=grade, section_label=section_label)
    events = [
        event
        for event in _school_rows(dataset.attendance_events, actor)
        if not selected or event.student_id in selected
    ]
    counts = Counter(str(event.code) for event in events)
    total = len(events)
    attended = counts.get("P", 0)
    rate = round(attended / total, 4) if total else None
    by_week = defaultdict(lambda: {"total": 0, "present": 0})
    for event in events:
        bucket = by_week[int(event.week)]
        bucket["total"] += 1
        if event.code == "P":
            bucket["present"] += 1
    weekly = {
        str(week): {
            "total": data["total"],
            "present": data["present"],
            "attendance_rate": round(data["present"] / data["total"], 4)
            if data["total"]
            else None,
        }
        for week, data in sorted(by_week.items())
    }
    sessions = _school_rows(dataset.sessions, actor)
    unmarked = sum(1 for session in sessions if not getattr(session, "marked", True))
    return {
        "events": total,
        "code_counts": dict(sorted(counts.items())),
        "attendance_rate": rate,
        "attendance_definition": "present (code P) divided by all marked attendance events",
        "weekly": weekly,
        "unmarked_sessions": unmarked,
    }


def _assessment(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
    subject: Optional[str],
) -> dict[str, Any]:
    assessments = {
        item.assessment_id: item
        for item in _school_rows(dataset.assessments, actor)
        if item.published
    }
    selected = _student_ids_for(dataset, actor, grade=grade, section_label=section_label)
    grades = [
        row
        for row in _school_rows(dataset.grades, actor)
        if row.assessment_id in assessments and (not selected or row.student_id in selected)
    ]
    filtered_assessments = []
    for item in assessments.values():
        if grade not in (None, "") and str(item.grade) != str(grade):
            continue
        if subject not in (None, "") and str(item.subject).lower() != str(subject).lower():
            continue
        filtered_assessments.append(item)
    filtered_ids = {item.assessment_id for item in filtered_assessments}
    grades = [row for row in grades if row.assessment_id in filtered_ids]
    percentages = [
        float(row.score) / float(row.max_score) * 100.0
        for row in grades
        if row.score is not None and float(row.max_score or 0) > 0
    ]
    by_subject: dict[str, list[float]] = defaultdict(list)
    for row in grades:
        item = assessments.get(row.assessment_id)
        if item is None or row.score is None or float(row.max_score or 0) <= 0:
            continue
        by_subject[str(item.subject)].append(float(row.score) / float(row.max_score) * 100.0)
    return {
        "published_assessments": len(filtered_assessments),
        "graded_records": len(grades),
        "average_percent": round(sum(percentages) / len(percentages), 2) if percentages else None,
        "by_subject_average_percent": {
            key: round(sum(vals) / len(vals), 2)
            for key, vals in sorted(by_subject.items())
            if vals
        },
        "assessment_definition": "mean score/max_score across published assessments with numeric scores",
        "unpublished_excluded": sum(
            1 for item in _school_rows(dataset.assessments, actor) if not item.published
        ),
    }


def _finance(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
) -> dict[str, Any]:
    selected = _student_ids_for(dataset, actor, grade=grade, section_label=section_label)
    invoices = [
        invoice
        for invoice in _school_rows(dataset.fee_invoices, actor)
        if not selected or invoice.student_id in selected
    ]
    by_status: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "amount_aed": 0.0})
    for invoice in invoices:
        status = str(invoice.status).lower()
        by_status[status]["count"] += 1
        by_status[status]["amount_aed"] += float(invoice.amount_aed)
    as_of = _as_of(dataset)
    as_of_date = as_of.date().isoformat()
    outstanding = [
        invoice
        for invoice in invoices
        if str(invoice.status).lower() not in ("paid", "settled")
    ]
    overdue = [
        invoice
        for invoice in outstanding
        if str(invoice.due_date)[:10] < as_of_date
    ]
    return {
        "invoice_count": len(invoices),
        "currency": "AED",
        "by_status": {
            status: {
                "count": data["count"],
                "amount_aed": round(data["amount_aed"], 2),
            }
            for status, data in sorted(by_status.items())
        },
        "outstanding_count": len(outstanding),
        "outstanding_aed": round(sum(float(inv.amount_aed) for inv in outstanding), 2),
        "overdue_count": len(overdue),
        "overdue_aed": round(sum(float(inv.amount_aed) for inv in overdue), 2),
        "finance_definition": f"invoices due before {as_of_date} and not paid are overdue",
    }


def _staff(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
) -> dict[str, Any]:
    staff = _school_rows(dataset.staff, actor)
    roles: Counter[str] = Counter()
    for member in staff:
        for role in member.role_ids:
            roles[str(role)] += 1
    sections = _school_rows(dataset.sections, actor)
    homeroom = sum(1 for section in sections if section.homeroom_staff_id)
    return {
        "staff_total": len(staff),
        "staff_by_role": dict(sorted(roles.items())),
        "sections_with_homeroom_staff": homeroom,
        "caveat": (
            "Connected records contain staff roster and role assignments only; "
            "teacher observation, evaluation and performance review data are not connected."
        ),
    }


def _clinic(
    dataset: Any,
    actor: ActorContext,
    *,
    grade: Optional[str],
    section_label: Optional[str],
) -> dict[str, Any]:
    selected = _student_ids_for(dataset, actor, grade=grade, section_label=section_label)
    visits = [
        visit
        for visit in _school_rows(dataset.clinic_visits, actor)
        if not selected or visit.student_id in selected
    ]
    by_category = Counter(str(visit.category) for visit in visits)
    return {
        "clinic_visits": len(visits),
        "by_category": dict(sorted(by_category.items())),
        "caveat": "Clinical notes are masked; only aggregate visit categories are exposed.",
    }


def _compliance(dataset: Any, actor: ActorContext) -> dict[str, Any]:
    consents = [c for c in _school_rows(dataset.consents, actor) if c.channel != "staff"]
    now = _as_of(dataset)
    by_channel: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "active": 0, "expired": 0, "withdrawn": 0}
    )
    for consent in consents:
        row = by_channel[str(consent.channel)]
        row["total"] += 1
        if consent.withdrawn or not consent.granted:
            row["withdrawn"] += 1
        elif consent.expires_at <= now:
            row["expired"] += 1
        else:
            row["active"] += 1
    sync_rows = [
        {
            "source_system": row.source_system,
            "dataset": row.dataset,
            "rows": row.rows,
            "as_of": _iso(row.as_of),
            "last_success_at": _iso(row.last_success_at),
        }
        for row in _school_rows(getattr(dataset, "sync_status", ()), actor)
    ]
    return {
        "consents": dict(sorted(by_channel.items())),
        "policy_note": "Live policy/compliance claims require the Policy MCP source; do not infer policy from this dataset.",
        "sync_status": sync_rows,
    }


def query_school_records(
    dataset: Any,
    actor: ActorContext,
    *,
    domain: str,
    grade: Optional[str] = None,
    section_label: Optional[str] = None,
    subject: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Return verified aggregate facts for a supported school-data domain."""
    _require_scope(dataset, actor)
    domain_key = str(domain or "").strip().lower()
    allowed = {
        "overview",
        "roster",
        "attendance",
        "assessment",
        "finance",
        "staff",
        "clinic",
        "compliance",
    }
    if domain_key not in allowed:
        return {
            "status": "error",
            "error": "domain must be one of: " + ", ".join(sorted(allowed)),
        }
    scope_label = {
        "grade": grade or "all",
        "section_label": section_label or "all",
        "subject": subject or "all",
    }
    decision = _policy_decision(actor, domain_key, now)
    if decision is not None and not decision.allowed:
        return {
            "status": "refusal",
            "code": "ACL_DENIED",
            "domain": domain_key,
            "message": (
                f"Your role cannot access {domain_key} records under the school access policy."
            ),
            "missing": [f"a role permitted to read {domain_key} records"],
            "next_steps": [
                "Ask a school administrator if your role needs this access",
                "Try a domain your role is authorised to view",
            ],
        }
    if domain_key == "overview":
        allowed_flags = {}
        for sub in ("roster", "staff", "assessment", "clinic", "finance"):
            sub_decision = _policy_decision(actor, sub, now)
            allowed_flags[sub] = bool(sub_decision is None or sub_decision.allowed)
        facts = _overview(dataset, actor, now, allowed=allowed_flags)
    elif domain_key == "roster":
        facts = _roster(dataset, actor, grade=grade, section_label=section_label, subject=subject)
    elif domain_key == "attendance":
        facts = _attendance(dataset, actor, grade=grade, section_label=section_label)
    elif domain_key == "assessment":
        facts = _assessment(dataset, actor, grade=grade, section_label=section_label, subject=subject)
    elif domain_key == "finance":
        facts = _finance(dataset, actor, grade=grade, section_label=section_label)
    elif domain_key == "staff":
        facts = _staff(dataset, actor, grade=grade, section_label=section_label)
    elif domain_key == "clinic":
        facts = _clinic(dataset, actor, grade=grade, section_label=section_label)
    else:
        facts = _compliance(dataset, actor)
    return {
        "status": "ok",
        "domain": domain_key,
        "scope": scope_label,
        "as_of": _iso(_as_of(dataset, now)),
        "source": "connected_school_records",
        "facts": facts,
    }


def school_data_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "query_school_records",
            "description": (
                "Deterministically compute verified read-only aggregates from the connected "
                "school ERP/records: roster counts, attendance, assessment averages, finance "
                "invoices/outstanding/overdue, staff roles/counts, clinic visit aggregates, "
                "consent/compliance sync counts, or an overview. Use for counts, totals, "
                "averages and high-level performance/finance/roster questions; numbers come "
                "from code, never from the model. Use run_investigation for deeper why/trend "
                "attendance or assessment investigations. No individual PII is returned."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "enum": [
                            "overview",
                            "roster",
                            "attendance",
                            "assessment",
                            "finance",
                            "staff",
                            "clinic",
                            "compliance",
                        ],
                        "description": "Which school-data domain to aggregate.",
                    },
                    "grade": {
                        "type": "string",
                        "description": "Optional grade filter from the connected catalog.",
                    },
                    "section_label": {
                        "type": "string",
                        "description": "Optional section label filter from the connected catalog.",
                    },
                    "subject": {
                        "type": "string",
                        "description": "Optional subject filter for assessment aggregates.",
                    },
                },
                "required": ["domain"],
                "additionalProperties": False,
            },
        },
    }
