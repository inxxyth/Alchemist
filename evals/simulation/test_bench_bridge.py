"""Tests for the bench workspace bridge from the simulated ERP dataset."""

from __future__ import annotations

from alan_platform.tenancy import ActorContext
from bench.workspace_bridge import build_workspace_dataset
from domain_engines.investigation.planner import build_catalog, school_sections


def _actor(dataset) -> ActorContext:
    return ActorContext(
        actor_id="syn-actor-bench-principal",
        actor_type="staff",
        role_ids=("principal",),
        group_id=dataset.group_id,
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha",),
        session_id="syn-session-bench",
    )


def test_workspace_bridge_maps_erp_roster_and_school_data() -> None:
    dataset = build_workspace_dataset(profile="compact")
    assert dataset.group_id == "syn-group-001"
    assert dataset.school_ids() == ("syn-school-alpha", "syn-school-beta")
    assert len(dataset.students) == 22
    assert len(dataset.sections) == 4
    assert len(dataset.staff) > 0
    assert len(dataset.attendance_events) > 0
    assert len(dataset.grades) > 0
    assert len(dataset.clinic_visits) > 0
    assert len(dataset.fee_invoices) > 0
    assert len(dataset.consents) > 0
    assert all(student.family_id for student in dataset.students)
    assert all(student.section_id for student in dataset.students)
    assert all(guardian.contact_email.endswith("@example.invalid") for guardian in dataset.guardians)
    assert dataset.markers["roster_counts"] == {
        "syn-school-alpha": 18,
        "syn-school-beta": 4,
    }
    assert dataset.markers["erp_dataset_hash"]
    assert dataset.policy_fixtures


def test_workspace_bridge_sync_freshness_follows_injection_time() -> None:
    from datetime import timedelta

    from data.csdm.quality import preflight

    dataset = build_workspace_dataset(profile="compact")
    actor = _actor(dataset)
    injected_at = dataset.as_of + timedelta(days=3)
    fresh = build_workspace_dataset(profile="compact", synced_at=injected_at)
    stale_report = preflight(dataset, actor=actor, now=injected_at)
    fresh_report = preflight(fresh, actor=actor, now=injected_at)

    assert stale_report.stale_for("attendance") is not None
    assert fresh_report.stale_for("attendance") is None


def test_workspace_bridge_supports_planner_catalog_and_tenant_scope() -> None:
    dataset = build_workspace_dataset(profile="compact")
    actor = _actor(dataset)
    catalog = build_catalog(dataset, actor)
    assert catalog["grades"] == ["7", "8", "9"]
    assert catalog["max_week"] == 8
    sections = school_sections(dataset, actor)
    assert {section.section_id for section in sections} == {
        "syn-sec-alpha-7a",
        "syn-sec-alpha-8a",
        "syn-sec-alpha-9a",
    }
    assert "attendance" in {topic["id"] for topic in catalog["topics"]}
    assert "assessment" in {topic["id"] for topic in catalog["topics"]}
    assert catalog["examples"]
