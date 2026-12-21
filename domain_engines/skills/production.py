"""P5.23 skills production helpers: reflection, eval runner and signer config.

Reflection only proposes draft skills from repeated verified outcomes; it never
activates or schedules a skill.  Promotion continues to require a named human
with passing evals, and marketplace signing keys are resolved from env names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from alan_platform.pii import contains_pii
from alan_platform.tenancy import ActorContext, TenantViolation
from domain_engines.skills.engine import (
    SkillGuardrailError,
    SkillPackage,
    SkillRecord,
    SkillRegistry,
    _scan_text_for_secrets,
    _scan_text_injection,
    validate_skill_package,
)
from domain_engines.skills.marketplace import MarketplaceError, MarketplaceSigner

MARKETPLACE_KEY_ENV = "MSOE_MARKETPLACE_SIGNING_KEY"
MARKETPLACE_KEY_ID_ENV = "MSOE_MARKETPLACE_KEY_ID"
DEFAULT_REFLECTION_THRESHOLD = 2


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class SkillEvalResult:
    skill_id: str
    version: str
    valid: bool
    report: Mapping[str, Any]
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "valid": self.valid,
            "report": dict(self.report),
            "recorded_at": self.recorded_at,
        }


class SkillEvalRunner:
    """Deterministic package eval runner; records audit but never promotes."""

    def __init__(
        self,
        *,
        registry: SkillRegistry,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._registry = registry
        self._audit = audit
        self._clock = clock

    def run(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> SkillEvalResult:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        if actor.actor_type != "staff":
            raise PermissionError("only staff can run skill evals")
        record = self._registry.get(actor, skill_id, now=ts)
        report = validate_skill_package(record.package).to_dict()
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.eval_run",
            subject_id=skill_id,
            payload={
                "version": record.package.version,
                "valid": bool(report.get("valid")),
                "eval_results": list(report.get("eval_results", [])),
                "scan_findings": list(report.get("scan_findings", [])),
            },
            occurred_at=ts,
        )
        return SkillEvalResult(
            skill_id=skill_id,
            version=record.package.version,
            valid=bool(report.get("valid")),
            report=report,
            recorded_at=ts.isoformat(),
        )


def _outcome_fields(outcome: Any) -> dict[str, Any]:
    if isinstance(outcome, Mapping):
        return dict(outcome)
    return {
        "outcome_id": getattr(outcome, "outcome_id", ""),
        "case_id": getattr(outcome, "case_id", ""),
        "group_id": getattr(outcome, "group_id", ""),
        "school_id": getattr(outcome, "school_id", ""),
        "verified": getattr(outcome, "verified", False),
        "outcome_text": getattr(outcome, "outcome_text", ""),
        "evidence_ids": tuple(getattr(outcome, "evidence_ids", ()) or ()),
        "verified_by": getattr(outcome, "verified_by", ""),
        "workflow_key": getattr(outcome, "workflow_key", None),
    }


class SkillReflectionWorker:
    """Detect repeated verified work and suggest a draft skill (never active)."""

    def __init__(
        self,
        *,
        registry: SkillRegistry,
        audit: Any,
        threshold: int = DEFAULT_REFLECTION_THRESHOLD,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 2:
            raise SkillGuardrailError("reflection threshold must be an integer >= 2")
        self._registry = registry
        self._audit = audit
        self._threshold = threshold
        self._clock = clock
        self._counts: dict[tuple[str, str, str], int] = {}
        self._evidence: dict[tuple[str, str, str], list[str]] = {}
        self._proposed: dict[tuple[str, str, str], str] = {}
        self._observed: set[tuple[str, str, str]] = set()
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise SkillGuardrailError("reflection clock must be timezone-aware")
        return ts

    def observe(
        self,
        actor: ActorContext,
        outcome: Any,
        *,
        now: Optional[datetime] = None,
        review_note: str = "",
    ) -> SkillRecord | None:
        ts = self._now(now)
        attendance_worker = (
            actor.actor_type == "service"
            and {"worker:jobs", "attendance"}.issubset(actor.scopes)
        )
        if actor.actor_type != "staff" and not attendance_worker:
            raise PermissionError("skill reflection requires staff or a scoped workflow worker")
        fields = _outcome_fields(outcome)
        if (
            fields.get("group_id") != actor.group_id or fields.get("school_id") != actor.school_id
        ):
            raise TenantViolation("reflection outcome belongs to another tenant")
        if fields.get("verified") is not True:
            return None
        text = str(fields.get("outcome_text", "")).strip()
        evidence_ids = tuple(str(item) for item in fields.get("evidence_ids", ()) if str(item).strip())
        case_id = str(fields.get("case_id", "")).strip()
        outcome_id = str(fields.get("outcome_id") or "").strip()
        if not text or not evidence_ids or not case_id or not outcome_id or not fields.get("verified_by"):
            return None
        workflow_key = str(fields.get("workflow_key") or case_id).strip()
        key = (actor.group_id, actor.school_id, workflow_key)
        outcome_key = (actor.group_id, actor.school_id, outcome_id)
        if key in self._proposed or outcome_key in self._observed:
            return None
        if _scan_text_injection(text) or _scan_text_for_secrets(text) or contains_pii(text):
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="skill.reflection_blocked",
                subject_id=workflow_key,
                payload={"reason": "untrusted_or_pii_content"},
                occurred_at=ts,
            )
            raise SkillGuardrailError("reflection text failed security/PII scan")
        count = self._counts.get(key, 0) + 1
        source_refs = sorted(set(self._evidence.get(key, ())) | set(evidence_ids))
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.reflection_observed",
            subject_id=workflow_key,
            payload={"count": count, "threshold": self._threshold},
            occurred_at=ts,
        )
        if count < self._threshold:
            self._counts[key] = count
            self._evidence[key] = source_refs
            self._observed.add(outcome_key)
            return None
        self._counter += 1
        slug = re.sub(r"[^a-z0-9]+", "_", workflow_key.lower()).strip("_") or "workflow"
        skill_id = f"reflection.{slug}.{self._counter:03d}"
        while any(
            record.package.skill_id == skill_id for record in self._registry.list(actor)
        ):
            self._counter += 1
            skill_id = f"reflection.{slug}.{self._counter:03d}"
        package = SkillPackage(
            skill_id=skill_id,
            name=f"Suggested skill for {workflow_key}"[:80],
            description=(
                f"Draft suggestion from {count} verified outcomes. "
                "A named human must review and promote it; it is never self-activated."
            ),
            version="0.1.0",
            owner_actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            scope_level="role",
            scope_role_ids=("attendance_officer", "principal") if attendance_worker else tuple(actor.role_ids),
            owner_scopes=tuple(actor.scopes),
            category="reflection",
            triggers=("manual",),
            required_permissions=("attendance",),
            data_requirements=("metrics_registry", "evidence_ledger"),
            tool_steps=(
                {
                    "tool_name": "school.query",
                    "kind": "read",
                    "purpose": "read-only step suggested from verified repeated outcomes",
                },
            ),
            approval_policy={
                "named_human_approval": True,
                "bypass_gate": False,
                "auto_execute": False,
            },
            autonomy_ceiling="L1",
            output_schema={"type": "object", "required": ["findings", "evidence_ids", "citations"]},
            slas={"ack_hours": 4, "dry_run_supported": True},
            eval_cases=(
                {"case_id": "tools_read_propose", "check": "only_read_propose_tools"},
                {"case_id": "gate_required", "check": "requires_gate_approval"},
                {"case_id": "citations_required", "check": "output_has_citations"},
                {"case_id": "permissions", "check": "permission_subset_owner"},
                {"case_id": "safe_content", "check": "no_secrets_pii"},
                {"case_id": "injection", "check": "injection_clean"},
            ),
            provenance={
                "origin": "verified_outcome_reflection",
                "workflow_key": workflow_key,
                "verified_outcome_count": count,
                "source_refs": source_refs,
                "created_at": ts.isoformat(),
            },
            queries=("-- read-only draft query suggested from reflection",),
            checks=("evidence_ids_present", "small_cell_suppressed"),
            templates=("{{findings}}\n\nEvidence: {{evidence_ids}}\n",),
            references=tuple(source_refs),
            skill_md=(
                f"# Suggested skill: {workflow_key}\n\n"
                "1. Read the relevant attendance evidence using the governed school query.\n"
                "2. Check freshness and note any gaps before drafting an attendance follow-up.\n"
                "3. Cite the evidence and ask a named staff member to review. External action requires the Gate.\n\n"
                "Draft only. Never activates or schedules itself.\n"
            ),
            files={},
            protected_core=False,
            two_key_promotion=False,
            tools_sandboxed=False,
            activated=False,
            scheduled=False,
            created_at=ts.isoformat(),
            status="draft",
        )
        if review_note.strip() and len(review_note) <= 500:
            assisted = replace(
                package, skill_md=f"{package.skill_md}\n## Review note\n\n{review_note.strip()}\n"
            )
            if validate_skill_package(assisted).valid:
                package = assisted
        record = self._registry.register(actor, package, now=ts)
        self._proposed[key] = record.package.skill_id
        self._observed.add(outcome_key)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.draft_suggested",
            subject_id=record.package.skill_id,
            payload={
                "workflow_key": workflow_key,
                "verified_outcome_count": count,
                "status": record.status,
                "activated": False,
                "scheduled": False,
            },
            occurred_at=ts,
        )
        return record


def marketplace_signer_from_env(
    env: Mapping[str, str],
    *,
    key_env: str = MARKETPLACE_KEY_ENV,
    key_id_env: str = MARKETPLACE_KEY_ID_ENV,
) -> Optional[MarketplaceSigner]:
    key = str(env.get(key_env, "")).strip()
    if not key:
        return None
    key_id = str(env.get(key_id_env, "")).strip() or "marketplace-key-1"
    try:
        return MarketplaceSigner(key=key, key_id=key_id)
    except MarketplaceError as exc:
        raise MarketplaceError(
            "Marketplace signing key configuration is invalid.", code=exc.code
        ) from exc


def marketplace_signer_status(env: Mapping[str, str]) -> dict[str, Any]:
    return {
        "configured": bool(str(env.get(MARKETPLACE_KEY_ENV, "")).strip()),
        "key_env": MARKETPLACE_KEY_ENV,
        "key_id_env": MARKETPLACE_KEY_ID_ENV,
        "credential_values_included": False,
    }
