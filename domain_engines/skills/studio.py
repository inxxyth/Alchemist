"""Skill Studio: draft packages derived from verified thread context.

Creation never activates or schedules anything.  A draft is invalid until its
deterministic checks, evaluation cases and security/PII scan all pass, and
even a valid draft stays in `draft` status for human promotion later.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from agent_core.workspace import Thread
from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext, TenantViolation

SKILL_STATUSES = ("draft", "shadow", "active", "deprecated", "archived")
DEFAULT_EVAL_CHECKS = (
    ("only_read_propose_tools", "only_read_propose_tools"),
    ("requires_gate_approval", "requires_gate_approval"),
    ("output_has_citations", "output_has_citations"),
    ("no_pii", "no_pii"),
)

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{6,}", re.IGNORECASE),
)
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_VALID_AUTONOMY = ("L0", "L1", "L2", "L3", "L4", "L5")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class SkillDraft:
    skill_id: str
    name: str
    description: str
    version: str
    owner_actor_id: str
    group_id: str
    school_id: str
    scope_role_ids: tuple[str, ...]
    owner_scopes: tuple[str, ...]
    requested_permissions: tuple[str, ...]
    provenance: Mapping[str, Any]
    steps: tuple[Mapping[str, Any], ...]
    deterministic_checks: tuple[str, ...]
    guardrails: tuple[str, ...]
    approval_policy: Mapping[str, Any]
    autonomy_ceiling: str
    triggers: tuple[str, ...]
    output_schema: Mapping[str, Any]
    templates: tuple[Mapping[str, Any], ...]
    eval_cases: tuple[Mapping[str, Any], ...]
    status: str = "draft"
    draft_only: bool = True
    activated: bool = False
    scheduled: bool = False
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "owner_actor_id": self.owner_actor_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "scope_role_ids": list(self.scope_role_ids),
            "owner_scopes": list(self.owner_scopes),
            "requested_permissions": list(self.requested_permissions),
            "provenance": dict(self.provenance),
            "steps": [dict(s) for s in self.steps],
            "deterministic_checks": list(self.deterministic_checks),
            "guardrails": list(self.guardrails),
            "approval_policy": dict(self.approval_policy),
            "autonomy_ceiling": self.autonomy_ceiling,
            "triggers": list(self.triggers),
            "output_schema": dict(self.output_schema),
            "templates": [dict(t) for t in self.templates],
            "eval_cases": [dict(c) for c in self.eval_cases],
            "status": self.status,
            "draft_only": self.draft_only,
            "activated": self.activated,
            "scheduled": self.scheduled,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class SkillValidationReport:
    valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    scan_findings: tuple[str, ...]
    eval_results: tuple[Mapping[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "scan_findings": list(self.scan_findings),
            "eval_results": [dict(r) for r in self.eval_results],
        }


def scan_draft(draft: SkillDraft) -> tuple[str, ...]:
    """Security/PII scan over the draft serialisation (never logs values)."""
    findings: list[str] = []
    serialised = json.dumps(draft.to_dict(), sort_keys=True, default=str)
    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if pattern.search(serialised):
            findings.append(f"secret_pattern_{idx}")
    if scrub_text(serialised).redaction_count:
        findings.append("pii_pattern_detected")
    return tuple(findings)


def _check_named_pii(draft: SkillDraft) -> bool:
    return "pii_pattern_detected" not in scan_draft(draft)


def _steps_read_only(draft: SkillDraft) -> bool:
    if not draft.steps:
        return False
    for step in draft.steps:
        kind = str(step.get("kind", ""))
        tool_name = str(step.get("tool_name", ""))
        if kind not in ("read", "propose") or tool_name.lower().startswith("write"):
            return False
    return True


def _approval_policy_safe(draft: SkillDraft) -> bool:
    policy = draft.approval_policy
    if policy.get("named_human_approval") is not True:
        return False
    for forbidden in ("bypass_gate", "auto_execute", "auto_send", "skip_approval"):
        if policy.get(forbidden):
            return False
    return True


def _output_has_citations(draft: SkillDraft) -> bool:
    required = draft.output_schema.get("required", [])
    return "evidence_ids" in required or "citations" in required


def run_skill_evals(draft: SkillDraft) -> tuple[dict[str, Any], ...]:
    """Deterministic structural evals declared by the draft's eval_cases."""
    results: list[dict[str, Any]] = []
    for case in draft.eval_cases:
        case_id = str(case.get("case_id", ""))
        check = str(case.get("check", ""))
        if check == "only_read_propose_tools":
            passed = _steps_read_only(draft)
            detail = "read/propose tool steps only"
        elif check == "requires_gate_approval":
            passed = _approval_policy_safe(draft)
            detail = "named-human approval policy is required"
        elif check == "output_has_citations":
            passed = _output_has_citations(draft)
            detail = "output schema requires evidence citations"
        elif check == "no_pii":
            passed = _check_named_pii(draft)
            detail = "no PII or secret patterns detected"
        else:
            passed = False
            detail = "unknown eval check"
        results.append(
            {
                "case_id": case_id,
                "check": check,
                "passed": passed,
                "detail": detail,
            }
        )
    return tuple(results)


def validate_skill_draft(draft: SkillDraft) -> SkillValidationReport:
    errors: list[str] = []
    warnings: list[str] = []
    if not draft.skill_id.strip() or not draft.name.strip():
        errors.append("skill_id and name are required")
    if not _VERSION_RE.match(draft.version):
        errors.append("version must be semver like 0.1.0")
    if draft.status != "draft":
        errors.append("newly created skill must stay in draft status")
    if draft.activated or draft.scheduled or not draft.draft_only:
        errors.append("draft skills must never be activated or scheduled")
    if not draft.owner_actor_id or not draft.group_id or not draft.school_id:
        errors.append("owner and tenant fields are required")
    if not draft.steps:
        errors.append("at least one read/propose step is required")
    if not _steps_read_only(draft):
        errors.append("skill steps must use read or propose tools only")
    extra_permissions = set(draft.requested_permissions) - set(draft.owner_scopes)
    if extra_permissions:
        errors.append("skill requests permissions wider than the owner")
    if not _approval_policy_safe(draft):
        errors.append("approval policy must require named-human approval without bypass")
    if draft.autonomy_ceiling not in _VALID_AUTONOMY:
        errors.append("autonomy ceiling is invalid")
    if not _output_has_citations(draft):
        errors.append("output schema must require evidence citations")
    if not draft.eval_cases:
        errors.append("at least one eval case is required")
    scan_findings = scan_draft(draft)
    if scan_findings:
        errors.append("security/PII scan failed")
    eval_results = run_skill_evals(draft)
    if draft.eval_cases and (not eval_results or not all(r["passed"] for r in eval_results)):
        errors.append("eval cases did not all pass")
    if not draft.eval_cases:
        eval_results = ()
    valid = not errors
    if valid and scan_findings:
        valid = False
    return SkillValidationReport(
        valid=valid,
        errors=tuple(errors),
        warnings=tuple(warnings),
        scan_findings=scan_findings,
        eval_results=eval_results,
    )


class SkillStudio:
    """Drafts versioned skill packages from verified thread context."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._clock = clock
        self._counter = 0

    def create_draft_from_thread(
        self,
        actor: ActorContext,
        thread: Thread,
        *,
        name: str,
        description: str = "",
        requested_permissions: Sequence[str] = (),
        extra_steps: Sequence[Mapping[str, Any]] = (),
        eval_cases: Optional[Sequence[Mapping[str, Any]]] = None,
        now: Optional[datetime] = None,
    ) -> SkillDraft:
        if thread.group_id != actor.group_id or thread.school_id != actor.school_id:
            raise TenantViolation("cannot draft a skill from another tenant's thread")
        if thread.owner_actor_id != actor.actor_id:
            raise PermissionError("thread belongs to another actor")
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        steps: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for message in thread.messages:
            for trace in message.tool_trace:
                key = (trace.tool_name, trace.kind)
                if key in seen:
                    continue
                seen.add(key)
                steps.append(
                    {
                        "tool_name": trace.tool_name,
                        "kind": trace.kind,
                        "purpose": "derived from verified thread tool trace",
                    }
                )
        for step in extra_steps:
            entry = {
                "tool_name": str(step.get("tool_name", "")),
                "kind": str(step.get("kind", "")),
                "purpose": str(step.get("purpose", "")),
            }
            key = (entry["tool_name"], entry["kind"])
            if key not in seen:
                seen.add(key)
                steps.append(entry)
        steps.sort(key=lambda s: (s["tool_name"], s["kind"]))
        cases = (
            tuple(dict(c) for c in eval_cases)
            if eval_cases is not None
            else tuple(
                {"case_id": case_id, "check": check}
                for case_id, check in DEFAULT_EVAL_CHECKS
            )
        )
        self._counter += 1
        skill_id = f"skl_{self._counter:04d}"
        return SkillDraft(
            skill_id=skill_id,
            name=name.strip(),
            description=description.strip(),
            version="0.1.0",
            owner_actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            scope_role_ids=tuple(actor.role_ids),
            owner_scopes=tuple(actor.scopes),
            requested_permissions=tuple(str(p) for p in requested_permissions),
            provenance={
                "thread_id": thread.thread_id,
                "message_ids": [m.message_id for m in thread.messages],
                "source_refs": [s.source_id for s in thread.sources],
                "created_at": ts.isoformat(),
            },
            steps=tuple(steps),
            deterministic_checks=(
                "metrics_registry_definitions_only",
                "small_cell_threshold_applied",
            ),
            guardrails=(
                "named_human_approval",
                "refusal_on_missing_evidence",
                "no_write_tools",
            ),
            approval_policy={
                "named_human_approval": True,
                "external_send_requires_L3": True,
                "record_write_requires_L3": True,
            },
            autonomy_ceiling="L1",
            triggers=("manual",),
            output_schema={
                "type": "object",
                "required": ["findings", "evidence_ids", "citations"],
            },
            templates=(
                {"template_id": "default", "format": "markdown"},
            ),
            eval_cases=cases,
            status="draft",
            draft_only=True,
            activated=False,
            scheduled=False,
            created_at=ts.isoformat(),
        )
