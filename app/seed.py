"""Deterministic synthetic PostgreSQL seed for Phase 5 acceptance (P5.30).

Synthetic/sandbox data only: every person/school/contact is invented with
``example.invalid`` addresses and ``syn-`` identifiers. No real PII, secrets or
external network calls are involved. Seeding is idempotent (``ON CONFLICT DO
NOTHING`` with fixed IDs) and reset deletes only rows belonging to the
synthetic demo tenants before re-seeding; the append-only audit log is never
mutated or deleted. No DROP/TRUNCATE/DDL is executed here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from typing import Any, Iterable, Mapping

import psycopg
from psycopg.types.json import Jsonb

from app.config import load_settings
from app.db import tenant_cursor
from domain_engines.skills.engine import SkillPackage, skill_package_to_state

SEED_VERSION = "phase5-synthetic-seed-v1"
SEED_GROUP_ID = "syn-group-001"
SEED_SCHOOLS: tuple[tuple[str, str, str], ...] = (
    ("syn-school-alpha", SEED_GROUP_ID, "Synthetic Alpha School"),
    ("syn-school-beta", SEED_GROUP_ID, "Synthetic Beta School"),
)
SEED_NOW = "2026-12-18T08:00:00+00:00"
SEED_EXPIRY = "2030-01-01T00:00:00+00:00"
SEED_ACTORS: tuple[tuple[str, str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "syn-actor-principal",
        "syn-school-alpha",
        "syn-subject-principal",
        "principal@example.invalid",
        ("principal", "it_admin"),
        ("school:syn-school-alpha",),
    ),
    (
        "syn-actor-attendance",
        "syn-school-alpha",
        "syn-subject-attendance",
        "attendance@example.invalid",
        ("attendance_officer",),
        ("school:syn-school-alpha",),
    ),
    (
        "syn-actor-teacher",
        "syn-school-alpha",
        "syn-subject-teacher",
        "teacher@example.invalid",
        ("teacher",),
        ("school:syn-school-alpha",),
    ),
    (
        "syn-actor-beta-director",
        "syn-school-beta",
        "syn-subject-beta-director",
        "director@example.invalid",
        ("group_director", "principal"),
        ("group:syn-group-001", "school:syn-school-beta"),
    ),
)


def _digest(label: str) -> str:
    return hashlib.sha256(f"{SEED_VERSION}:{label}".encode("utf-8")).hexdigest()


def _insert(cur: Any, sql: str, params: Mapping[str, Any] | tuple[Any, ...]) -> None:
    cur.execute(sql, params)


def seed_plan() -> dict[str, Any]:
    """Return the deterministic synthetic seed plan (no database required)."""
    return {
        "version": SEED_VERSION,
        "group_id": SEED_GROUP_ID,
        "schools": [
            {"school_id": school_id, "group_id": group_id, "name": name}
            for school_id, group_id, name in SEED_SCHOOLS
        ],
        "actors": [
            {
                "actor_id": actor_id,
                "school_id": school_id,
                "subject_id": subject_id,
                "user_name": user_name,
                "roles": list(roles),
                "scopes": list(scopes),
            }
            for actor_id, school_id, subject_id, user_name, roles, scopes in SEED_ACTORS
        ],
        "approval_id": "syn-approval-001",
        "job_id": "syn-job-001",
        "engine": "postgresql",
    }


def _seed_group_schools(cur: Any) -> None:
    _insert(
        cur,
        "INSERT INTO ent_group (group_id, name, created_at) VALUES (%s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (SEED_GROUP_ID, "Synthetic Demo Group", SEED_NOW),
    )
    for school_id, group_id, name in SEED_SCHOOLS:
        _insert(
            cur,
            "INSERT INTO ent_school (school_id, group_id, name, timezone, locale, created_at) "
            "VALUES (%s, %s, %s, 'Asia/Dubai', 'en', %s) ON CONFLICT DO NOTHING",
            (school_id, group_id, name, SEED_NOW),
        )


def _seed_identities(cur: Any, school_id: str) -> None:
    for actor_id, actor_school, subject_id, user_name, roles, scopes in SEED_ACTORS:
        if actor_school != school_id:
            continue
        _insert(
            cur,
            "INSERT INTO ent_identity (actor_id, group_id, school_id, provider, subject_id, "
            "user_name, display_name, active, mfa_required, created_at, updated_at) "
            "VALUES (%s, %s, %s, 'local-synthetic', %s, %s, %s, true, true, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (
                actor_id,
                SEED_GROUP_ID,
                school_id,
                subject_id,
                user_name,
                f"Synthetic {actor_id.removeprefix('syn-actor-').replace('-', ' ')}",
                SEED_NOW,
                SEED_NOW,
            ),
        )
        for role_id in roles:
            scope = scopes[0]
            _insert(
                cur,
                "INSERT INTO ent_role_assignment (group_id, school_id, actor_id, role_id, scope, "
                "assigned_by, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (
                    SEED_GROUP_ID,
                    school_id,
                    actor_id,
                    role_id,
                    scope,
                    "syn-actor-principal",
                    SEED_NOW,
                ),
            )
        if actor_id == "syn-actor-principal":
            _insert(
                cur,
                "INSERT INTO ent_scim_identity (external_id, group_id, school_id, actor_id, "
                "active, mfa_required, updated_at, provider, subject_id, user_name, role_ids, "
                "scopes, updated_by) VALUES (%s, %s, %s, %s, true, true, %s, "
                "'sso-synthetic', %s, %s, %s, %s, 'seed') ON CONFLICT DO NOTHING",
                (
                    "syn-ext-principal",
                    SEED_GROUP_ID,
                    school_id,
                    actor_id,
                    SEED_NOW,
                    subject_id,
                    user_name,
                    Jsonb(list(roles)),
                    Jsonb(list(scopes)),
                ),
            )
            _insert(
                cur,
                "INSERT INTO ent_service_identity (service_id, group_id, school_id, "
                "owner_actor_id, scopes, expires_at, created_at, role_ids) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    "syn-svc-observability",
                    SEED_GROUP_ID,
                    school_id,
                    actor_id,
                    Jsonb(["observability:read"]),
                    SEED_EXPIRY,
                    SEED_NOW,
                    Jsonb(["service"]),
                ),
            )


def _seed_alpha_domain(cur: Any) -> None:
    group_id = SEED_GROUP_ID
    school_id = "syn-school-alpha"
    actor = "syn-actor-principal"
    approval_id = "syn-approval-001"
    evidence_id = "syn-evidence-001"
    seed_payload = {"synthetic": True, "template": "synthetic_attendance_notice"}
    seed_destination = "synthetic-channel"
    seed_content_hash = hashlib.sha256(
        json.dumps(
            {
                "action_type": "SEND_PARENT_NOTIFICATION",
                "payload": seed_payload,
                "destination": seed_destination,
                "recipients": [],
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    ).hexdigest()
    _insert(
        cur,
        "INSERT INTO ent_approval_action (approval_id, group_id, school_id, action_type, "
        "action_class, autonomy_level, proposer_actor_id, payload, content_hash, "
        "destination, evidence_ids, metric_definitions, policy_checks, recommendation, "
        "risk_notes, expires_at, status, approver_ids, idempotency_key, "
        "requires_dual_approval, required_approver_roles, version, created_at, updated_at) "
        "VALUES (%s, %s, %s, 'SEND_PARENT_NOTIFICATION', 'EXTERNAL_SEND', 'L3', %s, %s, %s, "
        "%s, %s, '[]'::jsonb, %s, %s, %s, %s, 'PENDING_HUMAN_APPROVAL', "
        "'[]'::jsonb, %s, true, %s, 1, %s, %s) ON CONFLICT DO NOTHING",
        (
            approval_id,
            group_id,
            school_id,
            actor,
            Jsonb(seed_payload),
            seed_content_hash,
            seed_destination,
            Jsonb([evidence_id]),
            Jsonb([{"check": "consent", "ok": True}, {"check": "curfew", "ok": True}]),
            "Synthetic staged notice for demo review",
            "Synthetic seed item; requires human approval and execution through the Gate.",
            SEED_EXPIRY,
            "syn-idem-approval-001",
            Jsonb(["principal"]),
            SEED_NOW,
            SEED_NOW,
        ),
    )
    latest = cur.execute(
        "SELECT record_hash FROM ent_audit_log "
        "WHERE group_id = %s AND school_id = %s ORDER BY seq DESC LIMIT 1",
        (group_id, school_id),
    ).fetchone()
    prev_hash = str(latest[0]) if latest is not None else "0" * 64
    for event_id, event_type, subject_id, payload in (
        (
            "syn-audit-001",
            "seed.completed",
            "synthetic-seed",
            {"version": SEED_VERSION, "synthetic": True},
        ),
        (
            "syn-audit-002",
            "gate.staged",
            approval_id,
            {"action_type": "SEND_PARENT_NOTIFICATION", "synthetic": True},
        ),
    ):
        existing = cur.execute(
            "SELECT seq, record_hash FROM ent_audit_log "
            "WHERE group_id = %s AND school_id = %s AND event_id = %s",
            (group_id, school_id, event_id),
        ).fetchone()
        if existing is not None:
            continue
        seq = int(
            cur.execute(
                "SELECT nextval(pg_get_serial_sequence('ent_audit_log', 'seq'))"
            ).fetchone()[0]
        )
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        canonical = "|".join(
            (
                str(seq),
                event_id,
                SEED_NOW,
                group_id,
                school_id,
                actor,
                event_type,
                subject_id,
                payload_json,
                prev_hash,
            )
        )
        record_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        _insert(
            cur,
            "INSERT INTO ent_audit_log (seq, event_id, occurred_at, group_id, school_id, "
            "actor_id, event_type, subject_id, payload_json, prev_hash, record_hash) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                seq,
                event_id,
                SEED_NOW,
                group_id,
                school_id,
                actor,
                event_type,
                subject_id,
                Jsonb(payload),
                prev_hash,
                record_hash,
            ),
        )
        prev_hash = record_hash
    _insert(
        cur,
        "INSERT INTO ent_evidence_item (evidence_id, group_id, school_id, metric_id, "
        "metric_version, query_id, query_plan_hash, source_system, source_scope, as_of, "
        "row_range_or_aggregate_hash, access_check, calculation, value, unit, caveats, "
        "citations, created_at) VALUES (%s, %s, %s, 'attendance_rate', '1.0', "
        "'syn-query-001', %s, 'synthetic_sis', 'school', %s, %s, %s, %s, %s, 'ratio', %s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (
            evidence_id,
            group_id,
            school_id,
            _digest("query:syn-query-001"),
            SEED_NOW,
            _digest("rows:syn-query-001"),
            Jsonb({"tenant": school_id, "synthetic": True}),
            Jsonb({"numerator": 90, "denominator": 100}),
            Jsonb({"rate": 0.9}),
            Jsonb(["Synthetic dataset for demo only."]),
            Jsonb([{"source_ref": "synthetic:sis:attendance", "clause": None}]),
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_csdm_entity (entity_id, group_id, school_id, entity_type, "
        "source_system, source_id, data_class, payload, effective_from, source_updated_at, "
        "ingested_at, content_hash) VALUES (%s, %s, %s, 'Student', 'synthetic_sis', "
        "'syn-student-001', 'D3', %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (
            "syn-entity-student-001",
            group_id,
            school_id,
            Jsonb(
                {
                    "synthetic": True,
                    "display": "Synthetic Student 001",
                    "section_id": "syn-section-001",
                }
            ),
            SEED_NOW,
            SEED_NOW,
            SEED_NOW,
            _digest("entity:syn-student-001"),
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_csdm_bronze_batch (batch_id, group_id, school_id, source_system, "
        "entity_type, received_at, watermark, row_count, skipped_count, content_hash, status, "
        "drift_fields, metadata) VALUES (%s, %s, %s, 'synthetic_sis', 'Student', %s, %s, 1, 0, "
        "%s, 'RECEIVED', '[]'::jsonb, %s) ON CONFLICT DO NOTHING",
        (
            "syn-batch-001",
            group_id,
            school_id,
            SEED_NOW,
            "wm-syn-001",
            _digest("batch:syn-batch-001"),
            Jsonb({"synthetic": True}),
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_csdm_watermark (group_id, school_id, source_system, entity_type, "
        "watermark, last_digest, revision, last_success_at, updated_at) "
        "VALUES (%s, %s, 'synthetic_sis', 'Student', 'wm-syn-001', %s, '1', %s, %s) "
        "ON CONFLICT DO NOTHING",
        (group_id, school_id, _digest("watermark:wm-syn-001"), SEED_NOW, SEED_NOW),
    )
    _insert(
        cur,
        "INSERT INTO ent_data_health (health_id, group_id, school_id, dataset, score, grade, "
        "reasons, remediation, freshness_minutes, checked_at) VALUES (%s, %s, %s, 'roster', "
        "1.0, 'A', '[]'::jsonb, '[]'::jsonb, 0, %s) ON CONFLICT DO NOTHING",
        ("syn-health-001", group_id, school_id, SEED_NOW),
    )
    _insert(
        cur,
        "INSERT INTO ent_metric_definition (group_id, school_id, metric_id, version, title, "
        "definition, unit, aggregation, required_entities, published_only, definition_hash, "
        "created_at) VALUES (%s, %s, 'attendance_rate', '1.0', 'Attendance rate', "
        "'Present days divided by eligible school days (synthetic definition).', 'ratio', "
        "'weighted_mean', %s, true, %s, %s) ON CONFLICT DO NOTHING",
        (
            group_id,
            school_id,
            Jsonb(["Student", "Attendance"]),
            _digest("metric:attendance_rate:1.0"),
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_metric_result (result_id, group_id, school_id, metric_id, "
        "metric_version, scope, value, unit, numerator, denominator, sample_size, suppressed, "
        "calculation, query_plan, aggregate_descriptor, caveats, computed_at) "
        "VALUES (%s, %s, %s, 'attendance_rate', '1.0', %s, %s, 'ratio', 90, 100, 100, false, "
        "%s, %s, 'school-level synthetic', %s, %s) ON CONFLICT DO NOTHING",
        (
            "syn-result-001",
            group_id,
            school_id,
            Jsonb({"school_id": school_id, "synthetic": True}),
            Jsonb({"rate": 0.9}),
            Jsonb({"numerator": 90, "denominator": 100}),
            Jsonb({"synthetic": True}),
            Jsonb(["Synthetic demo value; not a real school measurement."]),
            SEED_NOW,
        ),
    )
    skill_package = SkillPackage(
        skill_id="attendance_outreach",
        name="Attendance outreach",
        description="Synthetic demo skill for staged attendance notices.",
        version="1.0.0",
        owner_actor_id=actor,
        group_id=group_id,
        school_id=school_id,
        scope_level="school",
        scope_role_ids=("principal", "attendance_officer"),
        owner_scopes=(f"school:{school_id}", "attendance"),
        category="attendance",
        triggers=("schedule",),
        required_permissions=("attendance",),
        data_requirements=("csdm_v1", "evidence_ledger"),
        tool_steps=(
            {"tool_name": "school.query", "kind": "read", "purpose": "read attendance signals"},
            {"tool_name": "approval.stage", "kind": "propose", "purpose": "stage outreach draft"},
        ),
        approval_policy={
            "named_human_approval": True,
            "bypass_gate": False,
            "auto_execute": False,
        },
        autonomy_ceiling="L2",
        output_schema={
            "type": "object",
            "required": ["findings", "evidence_ids", "citations"],
        },
        slas={"ack_hours": 4, "dry_run_supported": True},
        eval_cases=(
            {"case_id": "tools", "check": "only_read_propose_tools"},
            {"case_id": "gate", "check": "requires_gate_approval"},
            {"case_id": "cite", "check": "output_has_citations"},
            {"case_id": "perms", "check": "permission_subset_owner"},
            {"case_id": "safe", "check": "no_secrets_pii"},
            {"case_id": "inject", "check": "injection_clean"},
        ),
        provenance={"source": "synthetic-seed", "synthetic": True},
        queries=("SELECT 1",),
        checks=("evidence_cited",),
        templates=("{{findings}}",),
        references=("references/README.md",),
        skill_md="# Attendance outreach\n\nSynthetic seeded procedural skill.\n",
        created_at=SEED_NOW,
        status="active",
        activated=True,
        scheduled=False,
        two_key_promotion=True,
    )
    skill_snapshot = skill_package_to_state(skill_package)
    skill_wrapped = {
        "snapshot_format": "json_text_v1",
        "package_snapshot_json": json.dumps(
            skill_snapshot, ensure_ascii=True
        ),
        "record_meta": {
            "updated_by": actor,
            "last_note": "",
            "last_diff": {},
        },
    }
    _insert(
        cur,
        "INSERT INTO ent_skill (group_id, school_id, skill_id, version, name, description, "
        "owner_actor_id, scope_level, scope_role_ids, category, status, protected_core, "
        "two_key_promotion, activated, scheduled, checksum, package, created_at, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (group_id, school_id, skill_id, version) DO UPDATE SET "
        "package = EXCLUDED.package, checksum = EXCLUDED.checksum "
        "WHERE ent_skill.package = %s AND ent_skill.owner_actor_id = EXCLUDED.owner_actor_id",
        (
            group_id,
            school_id,
            skill_package.skill_id,
            skill_package.version,
            skill_package.name,
            skill_package.description,
            skill_package.owner_actor_id,
            skill_package.scope_level,
            Jsonb(list(skill_package.scope_role_ids)),
            skill_package.category,
            skill_package.status,
            skill_package.protected_core,
            skill_package.two_key_promotion,
            skill_package.activated,
            skill_package.scheduled,
            skill_package.checksum(),
            Jsonb(skill_wrapped),
            SEED_NOW,
            SEED_NOW,
            # Earlier bench seeds stored only the identity; leave full packages alone.
            Jsonb({"skill_id": skill_package.skill_id, "version": skill_package.version}),
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_skill_eval (eval_id, group_id, school_id, skill_id, version, status, "
        "results, validated_at) VALUES (%s, %s, %s, 'attendance_outreach', '1.0.0', 'passed', "
        "%s, %s) ON CONFLICT DO NOTHING",
        (
            "syn-eval-001",
            group_id,
            school_id,
            Jsonb({"cases": 3, "passed": 3}),
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_proactive_signal (signal_id, group_id, school_id, sentinel_id, "
        "role_ids, section_id, bucket, title, summary, why_seeing_this, source_type, "
        "source_id, priority_score, impact, urgency, role_relevance, confidence, "
        "actionability, effort, noise_risk, urgent, evidence_refs, labels, payload, "
        "dedupe_key, status, created_at, updated_at) VALUES (%s, %s, %s, "
        "'attendance_pattern', %s, 'syn-section-001', 'REVIEW_TODAY', "
        "'Synthetic attendance check', 'Synthetic summary for demo review.', "
        "'Synthetic evidence is present for demo data.', 'synthetic', 'syn-source-001', "
        "0.8, 0.7, 0.6, 0.9, 0.95, 0.8, 0.3, 0.1, false, %s, %s, %s, 'syn-signal-001', "
        "'open', %s, %s) ON CONFLICT DO NOTHING",
        (
            "syn-signal-001",
            group_id,
            school_id,
            Jsonb(["principal"]),
            Jsonb([evidence_id]),
            Jsonb(["synthetic"]),
            Jsonb({"synthetic": True}),
            SEED_NOW,
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_proactive_case (case_id, group_id, school_id, signal_id, title, "
        "state, owner_role, owner_actor_id, evidence_ids, sla_due_at, escalation_level, "
        "payload, created_at, updated_at) VALUES (%s, %s, %s, 'syn-signal-001', "
        "'Synthetic attendance review', 'SIGNAL', 'principal', %s, %s, %s, 0, %s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (
            "syn-case-001",
            group_id,
            school_id,
            actor,
            Jsonb([evidence_id]),
            SEED_EXPIRY,
            Jsonb({"synthetic": True}),
            SEED_NOW,
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_today_brief (brief_id, group_id, school_id, actor_id, brief_date, "
        "payload, created_at) VALUES (%s, %s, %s, %s, '2026-12-18', %s, %s) "
        "ON CONFLICT DO NOTHING",
        (
            "syn-brief-001",
            group_id,
            school_id,
            actor,
            Jsonb({"synthetic": True, "signals": ["syn-signal-001"]}),
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_proactive_task (task_id, group_id, school_id, title, owner_role, "
        "owner_actor_id, status, due_date, source_type, source_id, section_id, evidence_ids, "
        "payload, created_at, updated_at) VALUES (%s, %s, %s, "
        "'Review synthetic attendance evidence', 'principal', %s, 'OPEN', '2026-12-19', "
        "'synthetic', 'syn-source-001', 'syn-section-001', %s, %s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (
            "syn-task-001",
            group_id,
            school_id,
            actor,
            Jsonb([evidence_id]),
            Jsonb({"synthetic": True}),
            SEED_NOW,
            SEED_NOW,
        ),
    )
    _insert(
        cur,
        "INSERT INTO ent_worker_job (job_id, group_id, school_id, job_type, payload, status, "
        "attempts, max_attempts, visible_at, idempotency_key, created_at, updated_at) "
        "VALUES (%s, %s, %s, 'synthetic.demo', %s, 'PENDING', 0, 3, %s, "
        "'syn-idem-job-001', %s, %s) ON CONFLICT DO NOTHING",
        (
            "syn-job-001",
            group_id,
            school_id,
            Jsonb({"synthetic": True, "note": "demo worker job"}),
            SEED_NOW,
            SEED_NOW,
            SEED_NOW,
        ),
    )


def _seed_alpha_memory(cur: Any) -> None:
    entry = {
        "entry_id": "syn-memory-001",
        "group_id": SEED_GROUP_ID,
        "school_id": "syn-school-alpha",
        "store": "organizational",
        "kind": "procedure",
        "subject": "attendance_escalation",
        "content": "Synthetic attendance escalation follows the configured ladder.",
        "structured": {},
        "acl_domains": ["attendance"],
        "acl_roles": ["principal", "attendance_officer"],
        "sensitivity": "internal",
        "provenance": {
            "source_ref": "synthetic:memory:attendance",
            "source_type": "verified_workflow",
        },
        "confidence": 0.95,
        "source_priority": 1,
        "effective_from": SEED_NOW,
        "effective_to": None,
        "expires_at": None,
        "subject_ref": None,
        "owner_actor_id": None,
        "status": "active",
        "quarantined": False,
        "quarantine_reason": "",
        "conflict_with": [],
        "checksum": _digest("memory:syn-memory-001"),
        "version": 1,
        "created_at": SEED_NOW,
        "is_evidence": False,
    }
    _insert(
        cur,
        "INSERT INTO ent_memory_entry (group_id, school_id, entry_id, store, subject, "
        "content, payload, checksum, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (
            SEED_GROUP_ID,
            "syn-school-alpha",
            entry["entry_id"],
            entry["store"],
            entry["subject"],
            entry["content"],
            Jsonb(entry),
            entry["checksum"],
            SEED_NOW,
        ),
    )
    standard_node = {
        "group_id": SEED_GROUP_ID,
        "school_id": "syn-school-alpha",
        "node_id": "syn-node-attendance-001",
        "node_type": "Standard",
        "domain": "core",
        "properties": {
            "code": "ATT-FOLLOWUP-1",
            "label": "Attendance follow-up ladder",
        },
        "source_ref": "synthetic:graph:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": SEED_NOW,
    }
    policy_node = {
        "group_id": SEED_GROUP_ID,
        "school_id": "syn-school-alpha",
        "node_id": "syn-policy-attendance-001",
        "node_type": "PolicyDocument",
        "domain": "policy",
        "properties": {
            "document_id": "syn-policy-attendance",
            "snapshot_id": "synthetic",
            "title": "Synthetic attendance follow-up policy",
            "source": "synthetic",
            "revision": "1",
            "status": "active",
        },
        "source_ref": "synthetic:policy:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": SEED_NOW,
    }
    edge = {
        "group_id": SEED_GROUP_ID,
        "school_id": "syn-school-alpha",
        "edge_id": "syn-edge-standard-policy-001",
        "source_id": "syn-node-attendance-001",
        "target_id": "syn-policy-attendance-001",
        "edge_type": "GOVERNED_BY_POLICY",
        "source_ref": "synthetic:policy:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": SEED_NOW,
    }
    for node in (standard_node, policy_node):
        _insert(
            cur,
            "INSERT INTO ent_kg_node (group_id, school_id, node_id, node_type, domain, "
            "source_ref, payload, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (
                node["group_id"],
                node["school_id"],
                node["node_id"],
                node["node_type"],
                node["domain"],
                node["source_ref"],
                Jsonb(node),
                SEED_NOW,
            ),
        )
    _insert(
        cur,
        "INSERT INTO ent_kg_edge (group_id, school_id, edge_id, source_id, target_id, "
        "edge_type, source_ref, payload, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (
            edge["group_id"],
            edge["school_id"],
            edge["edge_id"],
            edge["source_id"],
            edge["target_id"],
            edge["edge_type"],
            edge["source_ref"],
            Jsonb(edge),
            SEED_NOW,
        ),
    )


def _seed_connection(conn: Any) -> dict[str, int]:
    counts = {
        "groups": 0,
        "schools": 0,
        "identities": 0,
        "approvals": 0,
        "skills": 0,
        "signals": 0,
        "memory_entries": 0,
        "jobs": 0,
    }
    with tenant_cursor(conn, SEED_GROUP_ID, "syn-school-alpha") as cur:
        _seed_group_schools(cur)
        _seed_identities(cur, "syn-school-alpha")
        _seed_alpha_domain(cur)
        _seed_alpha_memory(cur)
        counts["groups"] = 1
        counts["schools"] = 2
        counts["identities"] = 3
        counts["approvals"] = 1
        counts["skills"] = 1
        counts["signals"] = 1
        counts["memory_entries"] = 1
        counts["jobs"] = 1
    with tenant_cursor(conn, SEED_GROUP_ID, "syn-school-beta") as cur:
        _seed_identities(cur, "syn-school-beta")
        counts["identities"] += 1
    return counts


def reset_synthetic_tenants(conn: Any) -> dict[str, int]:
    """Delete mutable demo rows for the synthetic seed tenants only.

    Tenancy rows (`ent_group`, `ent_school`) and the append-only audit log are
    retained because audit rows reference the tenants and must never be mutated.
    Other tenants are never touched. No DDL/DROP/TRUNCATE is executed.
    """
    school_tables = (
        "ent_conversation_message",
        "ent_conversation_thread",
        "ent_event_inbox",
        "ent_work_item",
        "ent_investigation_record",
        "ent_approval_notification_state",
        "ent_worker_job",
        "ent_scheduler_run",
        "ent_worker_heartbeat",
        "ent_case_decision",
        "ent_proactive_case",
        "ent_proactive_signal",
        "ent_today_brief",
        "ent_proactive_task",
        "ent_skill_registry_state",
        "ent_skill_telemetry",
        "ent_skill_eval",
        "ent_skill",
        "ent_metric_result",
        "ent_metric_definition",
        "ent_data_health",
        "ent_csdm_watermark",
        "ent_csdm_bronze_batch",
        "ent_csdm_entity",
        "ent_evidence_item",
        "ent_action_outbox",
        "ent_approval_token",
        "ent_approval_decision",
        "ent_approval_action",
        "ent_service_identity",
        "ent_scim_identity",
        "ent_role_assignment",
        "ent_session",
        "ent_identity",
        "ent_memory_receipt",
        "ent_memory_entry",
        "ent_kg_edge",
        "ent_kg_node",
    )
    deleted: dict[str, int] = {}
    for school_id, _group_id, _name in SEED_SCHOOLS:
        with tenant_cursor(conn, SEED_GROUP_ID, school_id) as cur:
            for table in school_tables:
                cur.execute(
                    f"DELETE FROM {table} WHERE group_id = %s AND school_id = %s",
                    (SEED_GROUP_ID, school_id),
                )
                deleted[table] = deleted.get(table, 0) + int(cur.rowcount or 0)
    with tenant_cursor(conn, SEED_GROUP_ID, "syn-school-alpha") as cur:
        cur.execute("DELETE FROM ent_marketplace_pack WHERE group_id = %s", (SEED_GROUP_ID,))
        deleted["ent_marketplace_pack"] = int(cur.rowcount or 0)
    return {key: value for key, value in sorted(deleted.items()) if value}


def seed_database(dsn: str, *, reset: bool = False) -> dict[str, Any]:
    """Apply the deterministic synthetic seed; optionally reset demo rows first."""
    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError("A PostgreSQL URL is required to seed synthetic data.")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        reset_counts: dict[str, int] = {}
        if reset:
            reset_counts = reset_synthetic_tenants(conn)
        counts = _seed_connection(conn)
        conn.commit()
    return {
        "version": SEED_VERSION,
        "group_id": SEED_GROUP_ID,
        "schools": [school_id for school_id, _group_id, _name in SEED_SCHOOLS],
        "reset": reset_counts,
        "counts": counts,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seed deterministic synthetic demo data")
    parser.add_argument("--database-url", default=None)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete mutable rows for the synthetic demo tenants before seeding",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    dsn = args.database_url or load_settings().database_url
    if not dsn:
        raise SystemExit("MSOE_DATABASE_URL or --database-url is required to seed.")
    summary = seed_database(dsn, reset=bool(args.reset))
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
