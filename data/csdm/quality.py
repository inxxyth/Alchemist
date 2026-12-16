"""Data-quality preflight over CSDM projections."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional

from alan_platform.tenancy import ActorContext, TenantViolation
from data.csdm.schema import ATTENDANCE_CODES
from data.csdm.semantic import SMALL_CELL_THRESHOLD


@dataclass(frozen=True)
class DataQualityFinding:
    code: str
    severity: str
    dataset: str
    message: str
    remediation: str
    affected_scope: Mapping[str, Any]
    stale_hours: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "dataset": self.dataset,
            "message": self.message,
            "remediation": self.remediation,
            "affected_scope": dict(self.affected_scope),
        }
        if self.stale_hours is not None:
            out["stale_hours"] = self.stale_hours
        return out


@dataclass(frozen=True)
class DataQualityReport:
    group_id: str
    school_id: str
    checked_at: str
    scope: dict[str, Any]
    findings: tuple[DataQualityFinding, ...]

    def by_code(self, code: str) -> tuple[DataQualityFinding, ...]:
        return tuple(f for f in self.findings if f.code == code)

    def has_code(self, code: str) -> bool:
        return any(f.code == code for f in self.findings)

    def stale_for(self, dataset_name: str) -> Optional[DataQualityFinding]:
        for finding in self.findings:
            if finding.code == "STALE_SYNC" and finding.dataset == dataset_name:
                return finding
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "checked_at": self.checked_at,
            "scope": dict(self.scope),
            "findings": [f.to_dict() for f in self.findings],
        }


def preflight(
    dataset: Any,
    *,
    actor: ActorContext,
    now: datetime,
    scope: Optional[Mapping[str, Any]] = None,
    freshness_max_hours: float = 6.0,
    small_cell_threshold: int = SMALL_CELL_THRESHOLD,
) -> DataQualityReport:
    if now.tzinfo is None:
        raise ValueError("preflight requires a timezone-aware now")
    if dataset.group_id != actor.group_id:
        raise TenantViolation("dataset group does not match actor group")
    if actor.school_id not in dataset.school_ids():
        raise TenantViolation("actor school is not in this dataset")
    scope_dict = dict(scope or {})
    grade = scope_dict.get("grade")
    section_id = scope_dict.get("section_id")
    subject = scope_dict.get("subject")
    student_id = scope_dict.get("student_id")
    subgroup = scope_dict.get("subgroup")
    findings: list[DataQualityFinding] = []
    affected_scope = {
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        **{k: v for k, v in scope_dict.items() if v is not None},
    }

    sections = {
        s.section_id
        for s in dataset.sections
        if s.group_id == actor.group_id
        and s.school_id == actor.school_id
        and (grade is None or s.grade == grade)
        and (section_id is None or s.section_id == section_id)
    }
    students = [
        s
        for s in dataset.students
        if s.group_id == actor.group_id
        and s.school_id == actor.school_id
        and s.active
        and s.section_id in sections
        and (student_id is None or s.student_id == student_id)
        and (subgroup is None or subgroup in s.flags)
    ]
    student_ids = {s.student_id for s in students}

    # Freshness / stale sync.
    for sync in sorted(
        dataset.sync_status,
        key=lambda s: (s.school_id, s.dataset, s.source_system),
    ):
        if sync.group_id != actor.group_id or sync.school_id != actor.school_id:
            continue
        age_hours = (now - sync.last_success_at).total_seconds() / 3600.0
        if age_hours > freshness_max_hours:
            rounded = round(age_hours, 1)
            findings.append(
                DataQualityFinding(
                    code="STALE_SYNC",
                    severity="high",
                    dataset=sync.dataset,
                    message=(
                        f"The {sync.dataset} sync from {sync.source_system} is "
                        f"{rounded} hours stale (watermark {sync.watermark})."
                    ),
                    remediation=(
                        f"Refresh the {sync.source_system} {sync.dataset} sync "
                        "or ask IT to re-run it."
                    ),
                    affected_scope=affected_scope,
                    stale_hours=rounded,
                )
            )

    if not students:
        findings.append(
            DataQualityFinding(
                code="NO_DATA",
                severity="high",
                dataset="roster",
                message=(
                    "No active students match the selected scope, so there is "
                    "not enough data to compute metrics."
                ),
                remediation="Adjust the scope or verify enrollment for this cohort.",
                affected_scope=affected_scope,
            )
        )

    # Unmarked attendance sessions in scope.
    if sections and students:
        unmarked = [
            s
            for s in dataset.sessions
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.section_id in sections
            and not s.marked
        ]
        if unmarked:
            findings.append(
                DataQualityFinding(
                    code="UNMARKED_SESSIONS",
                    severity="medium",
                    dataset="attendance",
                    message=(
                        f"{len(unmarked)} attendance session(s) in the selected "
                        "scope are unmarked and will be excluded from rates."
                    ),
                    remediation=(
                        "Mark attendance for the affected sessions and backfill "
                        "missing events before judging attendance trends."
                    ),
                    affected_scope=affected_scope,
                )
            )

    # Invalid attendance codes and orphan rows.
    invalid = [
        e
        for e in dataset.attendance_events
        if e.group_id == actor.group_id
        and e.school_id == actor.school_id
        and e.code not in ATTENDANCE_CODES
    ]
    if invalid:
        findings.append(
            DataQualityFinding(
                code="INVALID_ATTENDANCE_CODE",
                severity="high",
                dataset="attendance",
                message=(
                    f"{len(invalid)} attendance event(s) use an unmapped code."
                ),
                remediation="Map or correct the attendance codes at the source.",
                affected_scope=affected_scope,
            )
        )
    known_sections = {
        s.section_id
        for s in dataset.sections
        if s.group_id == actor.group_id and s.school_id == actor.school_id
    }
    orphans = [
        s
        for s in dataset.students
        if s.group_id == actor.group_id
        and s.school_id == actor.school_id
        and s.section_id not in known_sections
    ]
    if orphans:
        findings.append(
            DataQualityFinding(
                code="ORPHAN_RECORDS",
                severity="medium",
                dataset="roster",
                message=(
                    f"{len(orphans)} student record(s) reference a missing section."
                ),
                remediation="Repair the section mapping in the SIS sync.",
                affected_scope=affected_scope,
            )
        )

    # Duplicate enrollments.
    seen_enrollment: set[tuple[str, str, str]] = set()
    duplicates = 0
    for enrollment in sorted(dataset.enrollments, key=lambda e: e.enrollment_id):
        if (
            enrollment.group_id != actor.group_id
            or enrollment.school_id != actor.school_id
            or not enrollment.active
        ):
            continue
        key = (
            enrollment.student_id,
            enrollment.section_id,
            enrollment.academic_year,
        )
        if key in seen_enrollment:
            duplicates += 1
        else:
            seen_enrollment.add(key)
    if duplicates:
        findings.append(
            DataQualityFinding(
                code="DUPLICATE_ENROLLMENTS",
                severity="medium",
                dataset="enrollment",
                message=f"{duplicates} duplicate active enrollment row(s) found.",
                remediation="Deduplicate enrollments in the SIS sync mapping.",
                affected_scope=affected_scope,
            )
        )

    # Missing grade marks / unpublished assessments in scope.
    assessments_in_scope = [
        a
        for a in dataset.assessments
        if a.group_id == actor.group_id
        and a.school_id == actor.school_id
        and (grade is None or a.grade == grade)
        and (subject is None or a.subject == subject)
    ]
    assessments_by_id = {a.assessment_id: a for a in assessments_in_scope}
    scoped_grades = [
        g
        for g in dataset.grades
        if g.group_id == actor.group_id
        and g.school_id == actor.school_id
        and g.student_id in student_ids
        and g.section_id in sections
        and g.assessment_id in assessments_by_id
    ]
    missing = [g for g in scoped_grades if g.score is None]
    if missing:
        findings.append(
            DataQualityFinding(
                code="MISSING_GRADES",
                severity="medium",
                dataset="grades",
                message=(
                    f"{len(missing)} grade mark(s) are missing in the selected "
                    "scope and will be excluded from averages."
                ),
                remediation="Backfill the missing grade marks and re-sync.",
                affected_scope=affected_scope,
            )
        )
    unpublished = sorted(
        {
            g.assessment_id
            for g in scoped_grades
            if not assessments_by_id[g.assessment_id].published
        }
    )
    if unpublished:
        findings.append(
            DataQualityFinding(
                code="UNPUBLISHED_ASSESSMENT",
                severity="low",
                dataset="assessments",
                message=(
                    f"{len(unpublished)} assessment(s) in scope are unpublished "
                    "and are excluded from average score metrics."
                ),
                remediation="Publish the assessment if it should be counted.",
                affected_scope={**affected_scope, "assessment_ids": unpublished},
            )
        )

    findings.sort(key=lambda f: (f.code, f.dataset, f.message))
    return DataQualityReport(
        group_id=actor.group_id,
        school_id=actor.school_id,
        checked_at=now.isoformat(),
        scope=scope_dict,
        findings=tuple(findings),
    )
