"""The 10 Phase 2 P0 skills as versioned packages with eval fixtures."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from domain_engines.skills.engine import SkillPackage


def _p0_package(
    *,
    skill_id: str,
    name: str,
    description: str,
    category: str,
    permissions: Sequence[str],
    triggers: Sequence[str],
    steps: Sequence[Mapping[str, Any]],
    queries: Sequence[str],
    checks: Sequence[str],
    templates: Sequence[str],
    autonomy_ceiling: str = "L2",
    protected_core: bool = False,
) -> SkillPackage:
    safe_key = skill_id.replace(".", "_")
    return SkillPackage(
        skill_id=skill_id,
        name=name,
        description=description,
        version="1.0.0",
        owner_actor_id="syn-actor-alpha-principal",
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        scope_level="school",
        scope_role_ids=("principal", "deputy", "head_of_year", "teacher", "attendance_officer", "registrar", "nurse", "bursar", "admissions"),
        owner_scopes=(
            "attendance",
            "grades",
            "reports",
            "clinic",
            "finance",
            "fees_draft",
            "admissions",
            "comms",
            "safeguarding_evidence",
        ),
        category=category,
        triggers=tuple(triggers),
        required_permissions=tuple(permissions),
        data_requirements=("csdm_v1", "metrics_registry", "evidence_ledger", "data_health"),
        tool_steps=tuple(dict(s) for s in steps),
        approval_policy={
            "named_human_approval": True,
            "external_send_requires_L3": True,
            "record_write_requires_L3": True,
            "bypass_gate": False,
            "auto_execute": False,
        },
        autonomy_ceiling=autonomy_ceiling,
        output_schema={
            "type": "object",
            "required": ["findings", "evidence_ids", "citations", "caveats"],
        },
        slas={
            "ack_hours": 4,
            "completion_hours": 24,
            "dry_run_supported": True,
        },
        eval_cases=(
            {"case_id": f"{safe_key}.tools_read_propose", "check": "only_read_propose_tools"},
            {"case_id": f"{safe_key}.gate", "check": "requires_gate_approval"},
            {"case_id": f"{safe_key}.citations", "check": "output_has_citations"},
            {"case_id": f"{safe_key}.permissions", "check": "permission_subset_owner"},
            {"case_id": f"{safe_key}.safe", "check": "no_secrets_pii"},
            {"case_id": f"{safe_key}.injection", "check": "injection_clean"},
        ),
        provenance={
            "source": "synthetic-p0-skill-catalog",
            "version": "1.0.0",
            "synthetic_only": True,
            "review_status": "draft-awaiting-human-promotion",
        },
        queries=tuple(queries),
        checks=tuple(checks),
        templates=tuple(templates),
        references=("references/README.md",),
        skill_md=(
            f"# {name}\n\n{description}\n\n"
            "Draft catalog package for synthetic evaluation. Reads and proposes only; "
            "every external action requires a named human through the Gate.\n"
        ),
        files={},
        protected_core=protected_core,
        two_key_promotion=False,
        tools_sandboxed=False,
        activated=False,
        scheduled=False,
        created_at="2026-12-16T00:00:00+00:00",
        status="draft",
    )


P0_SKILLS: tuple[SkillPackage, ...] = (
    _p0_package(
        skill_id="attendance.daily_brief",
        name="Daily attendance brief and ladder",
        description="Builds a daily attendance brief with effective absence ladder stages and evidence citations.",
        category="attendance",
        permissions=("attendance",),
        triggers=("schedule", "manual"),
        steps=(
            {"tool_name": "metrics.query", "kind": "read", "purpose": "compute attendance_rate and effective_absence_days"},
            {"tool_name": "work_queue.propose", "kind": "propose", "purpose": "propose internal ladder follow-up task"},
        ),
        queries=("SELECT attendance_rate, effective_absence_days FROM metrics_registry WHERE scope = :scope",),
        checks=("small_cell_suppressed", "evidence_cited", "data_quality_first"),
        templates=("Daily attendance brief: {{findings}}\nEvidence: {{evidence_ids}}\n",),
        protected_core=True,
    ),
    _p0_package(
        skill_id="grades.anomaly_why",
        name="Grade anomaly and why investigation",
        description="Investigates a published assessment drop with driver decomposition, comparator series and ranked hypotheses.",
        category="grades",
        permissions=("grades",),
        triggers=("event", "manual"),
        steps=(
            {"tool_name": "metrics.query", "kind": "read", "purpose": "compute published avg_assessment_score by section"},
            {"tool_name": "investigation.propose", "kind": "propose", "purpose": "propose investigation follow-up actions"},
        ),
        queries=("SELECT avg_assessment_score FROM metrics_registry WHERE published_only = true",),
        checks=("published_only", "evidence_cited", "small_cell_suppressed"),
        templates=("Grade anomaly summary: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="grades.missing_chase",
        name="Missing-grade chase",
        description="Finds students with missing published-assessment marks and proposes an internal teacher chase task.",
        category="grades",
        permissions=("grades",),
        triggers=("schedule", "manual"),
        steps=(
            {"tool_name": "school.query", "kind": "read", "purpose": "list missing grade rows in scope"},
            {"tool_name": "work_queue.propose", "kind": "propose", "purpose": "propose internal chase task"},
        ),
        queries=("SELECT missing_grade_rows FROM csdm_grades WHERE score IS NULL",),
        checks=("small_cell_suppressed", "evidence_cited"),
        templates=("Missing-grade chase: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="reports.report_card_qa",
        name="Report card QA",
        description="Runs deterministic checks on report-card readiness before any release approval.",
        category="reports",
        permissions=("grades", "reports"),
        triggers=("manual",),
        steps=(
            {"tool_name": "school.query", "kind": "read", "purpose": "check report-card completeness and data quality"},
        ),
        queries=("SELECT report_card_issue_count FROM csdm_reports WHERE scope = :scope",),
        checks=("data_quality_first", "evidence_cited", "no_release_without_gate"),
        templates=("Report card QA: {{findings}}\nEvidence: {{evidence_ids}}\n",),
        protected_core=True,
    ),
    _p0_package(
        skill_id="clinic.medication_consent_expiry",
        name="Medication consent expiry",
        description="Flags clinic consent records nearing expiry or withdrawn without exposing clinical detail.",
        category="clinic",
        permissions=("clinic",),
        triggers=("schedule", "event"),
        steps=(
            {"tool_name": "school.query", "kind": "read", "purpose": "list consent expiry windows with masked identifiers"},
            {"tool_name": "work_queue.propose", "kind": "propose", "purpose": "propose internal clinic review task"},
        ),
        queries=("SELECT consent_expiry_windows FROM csdm_consents WHERE granted = true",),
        checks=("d4_masked", "small_cell_suppressed", "evidence_cited"),
        templates=("Clinic consent review: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="finance.fee_aging_followup",
        name="Fee aging follow-up",
        description="Summarises overdue fee invoices by aging band and proposes an internal follow-up task.",
        category="finance",
        permissions=("finance", "fees_draft"),
        triggers=("schedule", "manual"),
        steps=(
            {"tool_name": "metrics.query", "kind": "read", "purpose": "compute overdue invoice counts and totals"},
            {"tool_name": "work_queue.propose", "kind": "propose", "purpose": "propose internal bursar follow-up task"},
        ),
        queries=("SELECT overdue_fee_invoice_count, overdue_fee_invoice_total FROM metrics_registry",),
        checks=("small_cell_suppressed", "evidence_cited", "no_auto_escalation"),
        templates=("Fee aging follow-up: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="admissions.funnel_brief",
        name="Admissions funnel brief",
        description="Produces an admissions funnel conversion brief with stage-to-stage evidence and caveats.",
        category="admissions",
        permissions=("admissions",),
        triggers=("schedule", "manual"),
        steps=(
            {"tool_name": "school.query", "kind": "read", "purpose": "read admissions funnel projection"},
            {"tool_name": "work_queue.propose", "kind": "propose", "purpose": "propose internal admissions review task"},
        ),
        queries=("SELECT stage, count FROM admissions_funnel_projection",),
        checks=("small_cell_suppressed", "evidence_cited"),
        templates=("Admissions funnel brief: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="leadership.weekly_pack",
        name="Weekly leadership pack",
        description="Assembles a weekly leadership pack from verified briefs with citations and open approvals.",
        category="reports",
        permissions=("reports",),
        triggers=("schedule", "manual"),
        steps=(
            {"tool_name": "workspace.assemble", "kind": "read", "purpose": "collect verified weekly brief evidence"},
            {"tool_name": "artifact.propose", "kind": "propose", "purpose": "propose leadership pack artifact for approval"},
        ),
        queries=("SELECT weekly_brief_items FROM verified_outputs WHERE status = 'complete'",),
        checks=("evidence_cited", "small_cell_suppressed", "no_unapproved_send"),
        templates=("Weekly leadership pack: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="inspection.evidence_compiler",
        name="Inspection evidence compiler",
        description="Compiles inspection evidence references from live policy snapshots and verified school evidence.",
        category="compliance",
        permissions=("safeguarding_evidence", "reports"),
        triggers=("manual",),
        steps=(
            {"tool_name": "policy.search", "kind": "read", "purpose": "retrieve live policy clauses with citations"},
            {"tool_name": "artifact.propose", "kind": "propose", "purpose": "propose evidence pack artifact for approval"},
        ),
        queries=("SELECT clause_id, revision, effective_date FROM policy_snapshots",),
        checks=("policy_cited", "evidence_cited", "d4_masked"),
        templates=("Inspection evidence compiler: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
    _p0_package(
        skill_id="comms.parent_triage_draft",
        name="Inbound parent triage draft",
        description="Triages inbound parent replies and drafts a staff response for named-human approval only.",
        category="comms",
        permissions=("comms",),
        triggers=("event", "manual"),
        steps=(
            {"tool_name": "comms.inbound.read", "kind": "read", "purpose": "read scrubbed inbound parent reply"},
            {"tool_name": "comms.draft.propose", "kind": "propose", "purpose": "propose staff response draft for approval"},
        ),
        queries=("SELECT inbound_reply_id, category FROM comms_inbound WHERE pii_scrubbed = true",),
        checks=("pii_scrubbed", "named_human_approval", "curfew_checked"),
        templates=("Parent triage draft: {{findings}}\nEvidence: {{evidence_ids}}\n",),
    ),
)


def p0_skill_ids() -> tuple[str, ...]:
    return tuple(p.skill_id for p in P0_SKILLS)
