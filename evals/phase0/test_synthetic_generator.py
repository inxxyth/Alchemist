"""P0.3 — deterministic synthetic school generator and CSDM edge coverage."""

from __future__ import annotations

import hashlib

import pytest

from alan_platform.tenancy import TenantViolation
from data.csdm.metrics import MetricScope, default_registry
from data.csdm.quality import preflight
from data.csdm.schema import CANONICAL_ENTITY_NAMES, DOMAIN_ENTITIES
from evals.phase0.helpers import make_actor
from evals.synthetic import AS_OF, DEFAULT_SEED, generate

from gate.disclosure import curfew_check
from datetime import datetime


def test_generator_is_deterministic_for_fixed_seed():
    first = generate(DEFAULT_SEED)
    second = generate(DEFAULT_SEED)
    assert first == second
    assert first.seed == second.seed == DEFAULT_SEED
    third = generate(DEFAULT_SEED + 1)
    assert third != first
    assert first.markers["as_of"] == AS_OF.isoformat()


def test_no_real_names_ids_or_emails_in_synthetic_fixture():
    dataset = generate()
    assert len(dataset.schools) == 2
    assert set(dataset.school_ids()) == {"syn-school-alpha", "syn-school-beta"}
    assert dataset.guardians
    for guardian in dataset.guardians:
        assert guardian.contact_email.endswith("@example.invalid")
        assert guardian.display_name.startswith("Synthetic Guardian")
        assert guardian.guardian_id.startswith("syn-grd-")
    for student in dataset.students:
        assert student.student_id.startswith("syn-stu-")
        assert student.display_name.startswith("Synthetic Student")
    assert all(i.startswith("syn-asm-") for i in (a.assessment_id for a in dataset.assessments))


def test_csdm_entity_registry_covers_blueprint_domains():
    for domain, entities in DOMAIN_ENTITIES.items():
        assert entities
        assert set(entities).issubset(CANONICAL_ENTITY_NAMES)
    for required in (
        "Student",
        "Guardian",
        "Family",
        "Assessment",
        "AttendanceEvent",
        "ClinicVisit",
        "Consent",
        "FeeInvoice",
        "ApprovalAction",
        "OutboxAction",
        "EvidenceItem",
        "Signal",
        "Skill",
    ):
        assert required in CANONICAL_ENTITY_NAMES
    for row_list in (
        generate().students,
        generate().attendance_events,
        generate().grades,
    ):
        assert all(row.group_id and row.school_id for row in row_list)


def test_attendance_edge_cases_unmarked_ladder_and_stale_sync():
    dataset = generate()
    markers = dataset.markers
    assert len(markers["unmarked_sessions"]) == 3
    assert all("alpha-8a" in sid for sid in markers["unmarked_sessions"])
    ladder = markers["attendance_ladder"]
    assert any(item["effective_absence_days"] == 6 and "DAY_6" in item["notices"] for item in ladder)
    assert any(item["effective_absence_days"] == 3 and item["notices"] == ["DAY_3"] for item in ladder)

    alpha = make_actor(school_key="alpha")
    report = preflight(dataset, actor=alpha, now=AS_OF, scope={"grade": "8"})
    assert report.has_code("UNMARKED_SESSIONS")
    assert not report.has_code("STALE_SYNC") or all(
        f.dataset != "attendance" for f in report.by_code("STALE_SYNC")
    )
    assert report.stale_for("fees") is not None

    beta = make_actor(school_key="beta")
    beta_report = preflight(dataset, actor=beta, now=AS_OF, scope={"grade": "7"})
    stale = beta_report.stale_for("attendance")
    assert stale is not None
    assert stale.stale_hours == 26.0
    assert {"school_id": "syn-school-beta", "dataset": "attendance"} in markers["stale_datasets"]


def test_attendance_and_grade_drop_scenario_metrics():
    dataset = generate()
    actor = make_actor(school_key="alpha")
    registry = default_registry()

    # Grade-8 attendance drops in 8B while 8A/8C controls stay stable.
    def rate(section_id: str, week_start: int, week_end: int) -> float:
        result = registry.compute(
            "attendance_rate",
            dataset,
            actor=actor,
            scope=MetricScope(
                grade="8",
                section_id=section_id,
                week_start=week_start,
                week_end=week_end,
            ),
        )
        assert not result.suppressed
        return float(result.value)

    sec_8b = "syn-sec-alpha-8b"
    sec_8a = "syn-sec-alpha-8a"
    sec_8c = "syn-sec-alpha-8c"
    assert rate(sec_8b, 1, 4) - rate(sec_8b, 6, 8) > 10.0
    assert abs(rate(sec_8a, 1, 4) - rate(sec_8a, 6, 8)) < 1.0
    assert abs(rate(sec_8c, 1, 4) - rate(sec_8c, 6, 8)) < 1.0

    # Grade-8 Math Unit 5 drops in 8B/8C but not 8A; English/Science stable.
    def avg(subject: str, unit_slug: str, section_id: str | None = None) -> float:
        assessment_id = f"syn-asm-alpha-8-{unit_slug}"
        result = registry.compute(
            "avg_assessment_score",
            dataset,
            actor=actor,
            scope=MetricScope(
                grade="8",
                subject=subject,
                assessment_id=assessment_id,
                section_id=section_id,
            ),
        )
        assert not result.suppressed, result
        return float(result.value)

    assert avg("Mathematics", "math-u4") - avg("Mathematics", "math-u5") > 5.0
    assert avg("Mathematics", "math-u5", sec_8a) - avg("Mathematics", "math-u5", sec_8b) > 8.0
    assert avg("Mathematics", "math-u5", sec_8a) - avg("Mathematics", "math-u5", sec_8c) > 5.0
    assert avg("Mathematics", "math-u4", sec_8a) > avg("Mathematics", "math-u5", sec_8a) - 1.0
    assert abs(avg("English", "eng-u3", sec_8b) - avg("English", "eng-u3", sec_8a)) < 4.0
    assert abs(avg("Science", "sci-u2", sec_8b) - avg("Science", "sci-u2", sec_8a)) < 4.0

    # Unpublished assessment is excluded (published-only metric).
    unpublished = registry.compute(
        "avg_assessment_score",
        dataset,
        actor=actor,
        scope=MetricScope(
            grade="8",
            subject="Mathematics",
            assessment_id="syn-asm-alpha-8-math-u6-unpub",
        ),
    )
    assert unpublished.suppressed and unpublished.reason == "no_data"
    assert unpublished.value is None


def test_clinic_cluster_small_cells_siblings_consents_and_policy_revisions():
    dataset = generate()
    actor = make_actor(school_key="alpha")
    registry = default_registry()
    clinic = registry.compute(
        "clinic_visit_count",
        dataset,
        actor=actor,
        scope=MetricScope(grade="8", section_id="syn-sec-alpha-8b", week_start=6, week_end=8),
    )
    assert clinic.value == 12
    control_clinic = registry.compute(
        "clinic_visit_count",
        dataset,
        actor=actor,
        scope=MetricScope(grade="8", section_id="syn-sec-alpha-8a", week_start=6, week_end=8),
    )
    assert control_clinic.suppressed and control_clinic.reason == "no_data"

    small = registry.compute(
        "attendance_rate",
        dataset,
        actor=actor,
        scope=MetricScope(grade="8", subgroup="support_plan", week_start=6, week_end=8),
    )
    assert small.suppressed and small.reason == "small_cell_suppression"
    assert small.value is None and small.sample_size is None
    assert len(dataset.markers["small_cell_subgroups"]["support_plan"]) == 2

    sibling_families = dataset.markers["sibling_families"]
    assert sibling_families
    by_family: dict[str, int] = {}
    for student in dataset.students:
        by_family[student.family_id] = by_family.get(student.family_id, 0) + 1
    for family_id in sibling_families:
        assert by_family[family_id] >= 2

    expired = set(dataset.markers["consent_expired_guardian_ids"])
    withdrawn = set(dataset.markers["consent_withdrawn_guardian_ids"])
    assert expired and withdrawn
    for consent in dataset.consents:
        if consent.channel == "gmail" and consent.guardian_id in expired:
            assert consent.expires_at < AS_OF
        if consent.guardian_id in withdrawn and consent.channel == "whatsapp_business":
            assert consent.withdrawn

    revisions = dataset.policy_fixtures
    assert [r.revision for r in revisions] == ["1.0", "1.1"]
    assert revisions[0].effective_date < revisions[1].effective_date
    for fixture in revisions:
        assert "SYNTHETIC TEST FIXTURE - NOT REAL POLICY" in fixture.content
        assert fixture.content_hash == hashlib.sha256(fixture.content.encode()).hexdigest()

    for example in dataset.markers["curfew_boundary_examples"]:
        ts = datetime.fromisoformat(example["local"])
        assert curfew_check(ts) is example["in_curfew"]


def test_missing_marks_and_unpublished_assessment_preflight():
    dataset = generate()
    actor = make_actor(school_key="alpha")
    report = preflight(
        dataset,
        actor=actor,
        now=AS_OF,
        scope={"grade": "8", "subject": "Mathematics"},
    )
    assert report.has_code("MISSING_GRADES")
    assert report.has_code("UNPUBLISHED_ASSESSMENT")
    unpublished = report.by_code("UNPUBLISHED_ASSESSMENT")[0]
    assert unpublished.affected_scope["assessment_ids"] == [
        "syn-asm-alpha-8-math-u6-unpub"
    ]


def test_tenant_isolation_on_metrics_and_preflight():
    dataset = generate()
    beta = make_actor(school_key="beta")
    registry = default_registry()
    # Beta has no grade 8 sections; it must never see alpha rows.
    beta_grade8 = registry.compute(
        "attendance_rate",
        dataset,
        actor=beta,
        scope=MetricScope(grade="8"),
    )
    assert beta_grade8.suppressed and beta_grade8.reason == "no_data"
    beta_grade7 = registry.compute(
        "attendance_rate",
        dataset,
        actor=beta,
        scope=MetricScope(grade="7"),
    )
    assert not beta_grade7.suppressed
    assert beta_grade7.sample_size == 20

    outsider = make_actor(school_key="alpha", group_id="other-group")
    with pytest.raises(TenantViolation):
        registry.compute("attendance_rate", dataset, actor=outsider, scope=MetricScope(grade="8"))
    with pytest.raises(TenantViolation):
        preflight(dataset, actor=outsider, now=AS_OF, scope={"grade": "8"})
