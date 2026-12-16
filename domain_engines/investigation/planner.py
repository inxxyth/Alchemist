"""Shared catalog and scope utilities for AI-planned investigations.

The AI planner decides what the person is asking and which investigation
tools to call.  This module supplies the grounded scope vocabulary (grades,
sections, subjects, assessments, week windows, metric definitions) and
validates every tool argument against the tenant's actual synthetic records.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from alan_platform.tenancy import (
    PROTECTED_CONTEXT_KEYS,
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
)
from data.csdm.metrics import default_registry
from data.csdm.schema import Assessment, Section, SyntheticDataset
from domain_engines.investigation.engine import (
    INVESTIGATION_TOPICS,
    _parse_week_window,
)

ALLOWED_OVERRIDE_KEYS = frozenset(
    {
        "topic",
        "grade",
        "subject",
        "section_label",
        "assessment_unit",
        "baseline_weeks",
        "current_weeks",
    }
)


class ScopeError(ValueError):
    """Tool argument did not match the tenant's available records."""


@dataclass(frozen=True)
class ValidatedScope:
    topic: str
    scope: Mapping[str, Any]
    summary: str


def require_tenant(dataset: SyntheticDataset, actor: ActorContext) -> None:
    if dataset.group_id != actor.group_id or actor.school_id not in dataset.school_ids():
        raise TenantViolation("cross-tenant investigation denied")


def school_sections(
    dataset: SyntheticDataset, actor: ActorContext
) -> tuple[Section, ...]:
    return tuple(
        sorted(
            (
                s
                for s in dataset.sections
                if s.group_id == actor.group_id and s.school_id == actor.school_id
            ),
            key=lambda s: (
                0 if s.grade.isdigit() else 1,
                int(s.grade) if s.grade.isdigit() else 0,
                s.grade,
                s.label,
            ),
        )
    )


def school_assessments(
    dataset: SyntheticDataset, actor: ActorContext
) -> tuple[Assessment, ...]:
    return tuple(
        sorted(
            (
                a
                for a in dataset.assessments
                if a.group_id == actor.group_id and a.school_id == actor.school_id
            ),
            key=lambda a: (a.grade, a.subject, a.unit, a.assessment_id),
        )
    )


def max_week(dataset: SyntheticDataset, actor: ActorContext) -> int:
    weeks = [
        s.week
        for s in dataset.sessions
        if s.group_id == actor.group_id and s.school_id == actor.school_id
    ]
    return max(weeks, default=0)


def grades_for(
    sections: tuple[Section, ...],
) -> list[str]:
    return sorted(
        {s.grade for s in sections},
        key=lambda g: (0 if g.isdigit() else 1, int(g) if g.isdigit() else 0, g),
    )


def subjects_for(
    assessments: tuple[Assessment, ...], grade: Optional[str] = None
) -> list[str]:
    return sorted(
        {
            a.subject
            for a in assessments
            if grade is None or a.grade == grade
        }
    )


def validate_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
    protected = sorted(k for k in overrides if k in PROTECTED_CONTEXT_KEYS)
    if protected:
        raise PrivilegeViolation(
            f"client cannot supply identity or tenant fields: {', '.join(protected)}"
        )
    unknown = sorted(k for k in overrides if k not in ALLOWED_OVERRIDE_KEYS)
    if unknown:
        raise ValueError(f"unknown investigation scope field: {', '.join(unknown)}")
    cleaned: dict[str, Any] = {}
    for key, value in overrides.items():
        if value is None or value == "":
            continue
        cleaned[key] = value
    return cleaned


def _examples(dataset: SyntheticDataset, actor: ActorContext) -> tuple[str, ...]:
    sections = school_sections(dataset, actor)
    assessments = school_assessments(dataset, actor)
    if not sections:
        return ()
    by_grade: dict[str, list[Section]] = {}
    for section in sections:
        by_grade.setdefault(section.grade, []).append(section)
    grades = grades_for(sections)
    focus_grade = max(
        grades, key=lambda g: (len(by_grade[g]), grades.index(g))
    )
    grade_sections = by_grade[focus_grade]
    section_label = grade_sections[len(grade_sections) // 2].label
    week_max = max_week(dataset, actor)
    half = max(1, week_max // 2)
    start_current = min(week_max, max(1, week_max - 2))

    examples = [f"Why did attendance change in Grade {focus_grade}?"]
    if week_max >= 4:
        examples.append(
            f"Compare attendance for Section {section_label} in weeks 1-{half} and weeks {start_current}-{week_max}"
        )
    subject_choice: Optional[tuple[str, str]] = None
    for grade in grades:
        for subject in sorted(
            {a.subject for a in assessments if a.grade == grade and a.published}
        ):
            published_count = sum(
                1
                for a in assessments
                if a.grade == grade and a.subject == subject and a.published
            )
            if published_count >= 2:
                subject_choice = (grade, subject)
                break
        if subject_choice is not None:
            break
    if subject_choice is not None:
        examples.append(
            f"Why did {subject_choice[1]} scores change in Grade {subject_choice[0]}?"
        )
    for grade in grades:
        if grade != focus_grade:
            examples.append(f"How did attendance change in Grade {grade}?")
            break
    return tuple(examples[:5])


def build_catalog(dataset: SyntheticDataset, actor: ActorContext) -> dict[str, Any]:
    """Return the scopes, metric definitions and examples available to the planner."""
    require_tenant(dataset, actor)
    sections = school_sections(dataset, actor)
    assessments = school_assessments(dataset, actor)
    grades = grades_for(sections)
    sections_by_grade: dict[str, list[str]] = {
        grade: [s.label for s in sections if s.grade == grade]
        for grade in grades
    }
    subjects_by_grade: dict[str, list[str]] = {
        grade: subjects_for(assessments, grade) for grade in grades
    }
    week_max = max_week(dataset, actor)
    registry = default_registry()
    metrics = [
        {
            "id": definition.metric_id,
            "title": definition.title,
            "definition": definition.definition,
            "unit": definition.unit,
        }
        for definition in registry.definitions()
    ]
    return {
        "grades": grades,
        "sections_by_grade": sections_by_grade,
        "subjects_by_grade": subjects_by_grade,
        "assessments": [
            {
                "grade": a.grade,
                "subject": a.subject,
                "unit": a.unit,
                "name": a.name,
                "published": a.published,
            }
            for a in assessments
        ],
        "max_week": week_max,
        "topics": [
            {
                "id": "attendance",
                "label": "Attendance",
                "description": (
                    "Why attendance changed in a grade or section, comparing two week "
                    "windows and using other grades as a control. Includes section "
                    "breakdowns, data-quality checks and clinic-visit context."
                ),
                "required": ["grade"],
                "optional": ["section_label", "baseline_weeks", "current_weeks"],
            },
            {
                "id": "assessment",
                "label": "Assessment",
                "description": (
                    "Why assessment scores changed for a grade and subject, comparing "
                    "a named or latest published assessment with the previous published "
                    "one, broken down by section and compared with control subjects."
                ),
                "required": ["grade", "subject"],
                "optional": ["section_label", "assessment_unit"],
            },
        ],
        "metrics": metrics,
        "examples": list(_examples(dataset, actor)),
    }


def _normalize_unit(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.lower().startswith("unit"):
        digits = "".join(ch for ch in cleaned if ch.isdigit())
        return f"Unit {digits}" if digits else cleaned
    if cleaned.isdigit():
        return f"Unit {cleaned}"
    return cleaned


def scope_summary(
    topic: str,
    scope: Mapping[str, Any],
    assessments: tuple[Assessment, ...],
) -> str:
    parts: list[str] = ["Attendance" if topic == "attendance" else "Assessment"]
    if scope.get("grade"):
        parts.append(f"Grade {scope['grade']}")
    if scope.get("section_label"):
        parts.append(f"Section {scope['section_label']}")
    if scope.get("subject"):
        parts.append(str(scope["subject"]))
    if topic == "attendance":
        baseline = scope.get("baseline_weeks")
        current = scope.get("current_weeks")
        if isinstance(baseline, (list, tuple)) and isinstance(current, (list, tuple)):
            parts.append(
                f"weeks {current[0]}–{current[1]} compared with weeks "
                f"{baseline[0]}–{baseline[1]}"
            )
    if topic == "assessment" and scope.get("assessment_id"):
        target = next(
            (a for a in assessments if a.assessment_id == scope["assessment_id"]),
            None,
        )
        if target is not None:
            parts.append(f"{target.unit} ({target.name})")
    return " · ".join(parts)


def build_scope(
    dataset: SyntheticDataset,
    actor: ActorContext,
    *,
    topic: str,
    grade: str,
    subject: Optional[str] = None,
    section_label: Optional[str] = None,
    assessment_unit: Optional[str] = None,
    baseline_weeks: Optional[Any] = None,
    current_weeks: Optional[Any] = None,
) -> ValidatedScope:
    """Validate tool arguments against the tenant records and build an engine scope."""
    require_tenant(dataset, actor)
    if topic not in INVESTIGATION_TOPICS:
        raise ScopeError(
            "unknown topic; available topics are attendance and assessment"
        )
    sections = school_sections(dataset, actor)
    assessments = school_assessments(dataset, actor)
    grades = grades_for(sections)
    grade_value = str(grade).strip()
    if grade_value not in grades:
        raise ScopeError(
            f"grade {grade_value} is not in the connected records; available grades: "
            + ", ".join(grades)
        )
    scope: dict[str, Any] = {"grade": grade_value}
    if section_label not in (None, ""):
        wanted = str(section_label).strip().lower()
        section = next(
            (
                s
                for s in sections
                if s.grade == grade_value and s.label.lower() == wanted
            ),
            None,
        )
        if section is None:
            available = [
                s.label for s in sections if s.grade == grade_value
            ]
            raise ScopeError(
                f"section {section_label} is not in grade {grade_value}; available sections: "
                + ", ".join(available)
            )
        scope["section_id"] = section.section_id
        scope["section_label"] = section.label

    week_max = max_week(dataset, actor)
    if topic == "attendance":
        if baseline_weeks is not None:
            parsed = _parse_week_window(baseline_weeks, week_max)
            if parsed is None:
                raise ScopeError(
                    f"baseline_weeks must be a two-number week range between 1 and {week_max}"
                )
            scope["baseline_weeks"] = list(parsed)
        if current_weeks is not None:
            parsed = _parse_week_window(current_weeks, week_max)
            if parsed is None:
                raise ScopeError(
                    f"current_weeks must be a two-number week range between 1 and {week_max}"
                )
            scope["current_weeks"] = list(parsed)
        return ValidatedScope(
            topic=topic,
            scope=scope,
            summary=scope_summary(topic, scope, assessments),
        )

    # Assessment topic.
    if subject in (None, ""):
        raise ScopeError(
            "assessment investigations need a subject; available subjects for grade "
            f"{grade_value}: "
            + (", ".join(subjects_for(assessments, grade_value)) or "none")
        )
    subject_value = str(subject).strip()
    grade_assessments = [
        a
        for a in assessments
        if a.grade == grade_value and a.subject.lower() == subject_value.lower()
    ]
    if not grade_assessments:
        raise ScopeError(
            f"subject {subject_value} has no assessments in grade {grade_value}; "
            "available subjects: "
            + (", ".join(subjects_for(assessments, grade_value)) or "none")
        )
    canonical_subject = grade_assessments[0].subject
    scope["subject"] = canonical_subject
    if assessment_unit not in (None, ""):
        unit = _normalize_unit(str(assessment_unit))
        target = next(
            (a for a in grade_assessments if a.unit.lower() == unit.lower()),
            None,
        )
        if target is None:
            units = sorted({a.unit for a in grade_assessments})
            raise ScopeError(
                f"{unit} is not an assessment for grade {grade_value} {canonical_subject}; "
                "available units: " + ", ".join(units)
            )
        scope["assessment_id"] = target.assessment_id
    return ValidatedScope(
        topic=topic,
        scope=scope,
        summary=scope_summary(topic, scope, assessments),
    )


def examples_for(dataset: SyntheticDataset, actor: ActorContext) -> tuple[str, ...]:
    return _examples(dataset, actor)


def available_data_for_planner(
    dataset: SyntheticDataset, actor: ActorContext
) -> dict[str, Any]:
    catalog = build_catalog(dataset, actor)
    return {
        "topics": catalog["topics"],
        "grades": catalog["grades"],
        "sections_by_grade": catalog["sections_by_grade"],
        "subjects_by_grade": catalog["subjects_by_grade"],
        "assessments": catalog["assessments"],
        "max_week": catalog["max_week"],
        "metrics": catalog["metrics"],
        "examples": catalog["examples"],
    }
