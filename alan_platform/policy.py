"""Phase 1 P1.2 typed policy-as-code access matrix and obligations.

This module is the deterministic policy layer: it returns allow/deny plus
obligations (field masks, small-cell suppression, approvals, audit, DPO
notification) for the blueprint role x domain matrix.  It does not perform IO
and is independent of any model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from alan_platform.tenancy import ActorContext

DEFAULT_SMALL_CELL_THRESHOLD = 5
MASKED_IDENTITY_FIELDS = ("student_name", "student_id", "parent_contact")
MASKED_D4_FIELDS = (
    "student_name",
    "student_id",
    "parent_contact",
    "clinical_detail",
    "medication",
    "safeguarding_detail",
)


class Domain(str, Enum):
    STUDENT = "student"
    ATTENDANCE = "attendance"
    GRADES = "grades"
    BEHAVIOUR = "behaviour"
    CLINIC = "clinic"
    COUNSELING = "counseling"
    SEN = "sen"
    ADMISSIONS = "admissions"
    FINANCE = "finance"
    STAFF = "staff"
    COMMS = "comms"
    CONFIG_AUDIT = "config_audit"


DOMAIN_DATA_CLASS: dict[Domain, str] = {
    Domain.STUDENT: "D3",
    Domain.ATTENDANCE: "D3",
    Domain.GRADES: "D3",
    Domain.BEHAVIOUR: "D3",
    Domain.CLINIC: "D4",
    Domain.COUNSELING: "D4",
    Domain.SEN: "D3",
    Domain.ADMISSIONS: "D3",
    Domain.FINANCE: "D2",
    Domain.STAFF: "D1",
    Domain.COMMS: "D2",
    Domain.CONFIG_AUDIT: "D1",
}
D4_DOMAINS = frozenset({Domain.CLINIC, Domain.COUNSELING})


@dataclass(frozen=True)
class Obligation:
    kind: str
    detail: str = ""


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    level: str
    domain: str
    reason: str
    obligations: tuple[Obligation, ...] = ()
    matched_role: str = ""
    break_glass_used: bool = False
    break_glass_available: bool = False


# Exhaustive summary matrix from the blueprint access matrix (role x domain).
ROLE_MATRIX: dict[str, dict[str, str]] = {
    "principal": {
        "student": "F",
        "attendance": "F",
        "grades": "F",
        "behaviour": "F",
        "clinic": "M*",
        "counseling": "M*",
        "sen": "F",
        "admissions": "F",
        "finance": "A",
        "staff": "F",
        "comms": "Approve",
        "config_audit": "Audit",
    },
    "deputy": {
        "student": "C",
        "attendance": "F",
        "grades": "F",
        "behaviour": "C",
        "clinic": "M",
        "counseling": "N",
        "sen": "C",
        "admissions": "A",
        "finance": "N",
        "staff": "C",
        "comms": "Approve",
        "config_audit": "N",
    },
    "head_of_year": {
        "student": "C",
        "attendance": "C",
        "grades": "C",
        "behaviour": "C",
        "clinic": "M",
        "counseling": "N",
        "sen": "C",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft",
        "config_audit": "N",
    },
    "teacher": {
        "student": "C",
        "attendance": "C",
        "grades": "C",
        "behaviour": "C",
        "clinic": "M (safety flags)",
        "counseling": "N",
        "sen": "C (accommodations)",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft only",
        "config_audit": "N",
    },
    "attendance_officer": {
        "student": "C",
        "attendance": "F",
        "grades": "A",
        "behaviour": "M",
        "clinic": "N",
        "counseling": "N",
        "sen": "N",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft (attendance)",
        "config_audit": "N",
    },
    "registrar": {
        "student": "F (records)",
        "attendance": "C",
        "grades": "A",
        "behaviour": "N",
        "clinic": "N",
        "counseling": "N",
        "sen": "C (status)",
        "admissions": "C",
        "finance": "N",
        "staff": "N",
        "comms": "Draft",
        "config_audit": "N",
    },
    "admissions": {
        "student": "Applicant only",
        "attendance": "N",
        "grades": "N",
        "behaviour": "N",
        "clinic": "N",
        "counseling": "N",
        "sen": "N",
        "admissions": "F",
        "finance": "A (application fees)",
        "staff": "N",
        "comms": "Draft",
        "config_audit": "N",
    },
    "counselor": {
        "student": "C",
        "attendance": "C",
        "grades": "C",
        "behaviour": "C",
        "clinic": "M",
        "counseling": "C",
        "sen": "C",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft",
        "config_audit": "N",
    },
    "nurse": {
        "student": "C",
        "attendance": "C (health-related)",
        "grades": "N",
        "behaviour": "N",
        "clinic": "F",
        "counseling": "N (protocol only)",
        "sen": "C",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft/Approve (clinic)",
        "config_audit": "N",
    },
    "senco": {
        "student": "C",
        "attendance": "C",
        "grades": "C",
        "behaviour": "C",
        "clinic": "M",
        "counseling": "N",
        "sen": "F",
        "admissions": "N",
        "finance": "N",
        "staff": "N",
        "comms": "Draft",
        "config_audit": "N",
    },
    "finance": {
        "student": "C (billing)",
        "attendance": "N",
        "grades": "N",
        "behaviour": "N",
        "clinic": "N",
        "counseling": "N",
        "sen": "N",
        "admissions": "A",
        "finance": "F",
        "staff": "N",
        "comms": "Draft/Approve (fees)",
        "config_audit": "N",
    },
    "hr": {
        "student": "N (counts)",
        "attendance": "A",
        "grades": "N",
        "behaviour": "N",
        "clinic": "N",
        "counseling": "N",
        "sen": "N",
        "admissions": "N",
        "finance": "A",
        "staff": "F",
        "comms": "Draft",
        "config_audit": "N",
    },
    "it_admin": {
        "student": "N (counts)",
        "attendance": "N",
        "grades": "N",
        "behaviour": "N",
        "clinic": "N",
        "counseling": "N",
        "sen": "N",
        "admissions": "N",
        "finance": "N",
        "staff": "N (counts)",
        "comms": "N",
        "config_audit": "F",
    },
    "group_director": {
        "student": "A (drill-down per assigned school)",
        "attendance": "A",
        "grades": "A",
        "behaviour": "A",
        "clinic": "A",
        "counseling": "A",
        "sen": "A",
        "admissions": "A",
        "finance": "A",
        "staff": "A",
        "comms": "Approve (group policy)",
        "config_audit": "Audit",
    },
    "auditor": {
        "student": "Pseudonymised sample",
        "attendance": "A",
        "grades": "A",
        "behaviour": "A",
        "clinic": "A",
        "counseling": "A",
        "sen": "A",
        "admissions": "A",
        "finance": "A",
        "staff": "A",
        "comms": "Read evidence packs",
        "config_audit": "Read audit",
    },
}

# Identity role bundles that map onto a blueprint matrix row.
ROLE_ALIASES: dict[str, str] = {
    "head_of_academic": "deputy",
    "head_of_clinic": "nurse",
    "designated_safeguarding_lead": "counselor",
    "bursar": "finance",
    "dpo": "auditor",
}

_LEVEL_RANK = {
    "full": 5,
    "cohort": 4,
    "masked": 3,
    "pseudonymised": 2,
    "aggregate": 2,
    "workflow": 1,
    "audit": 1,
    "none": 0,
}

_PAREN_RE = re.compile(r"\(([^)]+)\)")


def small_cell_allowed(count: int, threshold: int = DEFAULT_SMALL_CELL_THRESHOLD) -> bool:
    if threshold < 1:
        raise ValueError("threshold must be at least 1")
    return count >= threshold


def _scope_detail(cell: str) -> str:
    match = _PAREN_RE.search(cell)
    return match.group(1).strip().lower() if match else ""


def _masked_fields(domain: Domain) -> str:
    fields = MASKED_D4_FIELDS if domain in D4_DOMAINS else MASKED_IDENTITY_FIELDS
    return ",".join(fields)


def _dedupe(obligations: list[Obligation]) -> tuple[Obligation, ...]:
    seen: set[tuple[str, str]] = set()
    out: list[Obligation] = []
    for item in obligations:
        key = (item.kind, item.detail)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return tuple(out)


def _resolve_row(role_id: str) -> Optional[dict[str, str]]:
    canonical = ROLE_ALIASES.get(role_id, role_id)
    return ROLE_MATRIX.get(canonical)


def _cell_decision(
    raw_cell: str,
    *,
    domain: Domain,
    actor: ActorContext,
    now: datetime,
    needs_detail: bool,
    matched_role: str,
) -> PolicyDecision:
    cell = " ".join(raw_cell.split())
    lower = cell.lower()
    base = dict(domain=domain.value, matched_role=matched_role)

    if cell == "N" or cell.startswith("N "):
        if "(counts)" in lower:
            return PolicyDecision(
                allowed=True,
                level="aggregate",
                reason="This role may see aggregate counts only, with small-cell suppression.",
                obligations=(
                    Obligation("aggregate_only"),
                    Obligation("suppress_small_cells", str(DEFAULT_SMALL_CELL_THRESHOLD)),
                    Obligation("scope", "counts"),
                ),
                **base,
            )
        return PolicyDecision(
            allowed=False,
            level="none",
            reason=f"This role does not have access to {domain.value} records.",
            obligations=(Obligation("deny", "matrix"),),
            **base,
        )

    if cell == "Pseudonymised sample":
        return PolicyDecision(
            allowed=True,
            level="pseudonymised",
            reason="This role receives a pseudonymised sample only.",
            obligations=(
                Obligation("pseudonymise", ",".join(MASKED_IDENTITY_FIELDS)),
                Obligation("scope", "sample"),
                Obligation("audit", "read"),
            ),
            **base,
        )

    if cell == "Applicant only":
        return PolicyDecision(
            allowed=True,
            level="cohort",
            reason="This role is scoped to applicant records only.",
            obligations=(
                Obligation("cohort_scope", "assigned"),
                Obligation("scope", "applicant only"),
            ),
            **base,
        )

    if cell == "Approve" or cell.startswith("Approve ("):
        scope = _scope_detail(cell)
        if "group" in lower:
            scope = "group_policy"
        else:
            scope = "communications"
        return PolicyDecision(
            allowed=True,
            level="workflow",
            reason="This role approves communications through the named-human Gate.",
            obligations=(
                Obligation("workflow", "approve"),
                Obligation("approval_required", scope),
            ),
            **base,
        )

    if cell.startswith("Draft"):
        if "attendance" in lower:
            scope = "attendance"
        elif "clinic" in lower:
            scope = "clinic"
        elif "fees" in lower:
            scope = "fees"
        else:
            scope = "communications"
        obligations = [
            Obligation("workflow", "draft"),
            Obligation("draft_only", scope),
        ]
        if "approve" in lower:
            obligations.append(Obligation("approval_required", scope))
        return PolicyDecision(
            allowed=True,
            level="workflow",
            reason="This role can prepare drafts; dispatch stays behind approval.",
            obligations=tuple(obligations),
            **base,
        )

    if cell == "Read evidence packs":
        return PolicyDecision(
            allowed=True,
            level="workflow",
            reason="This role may read evidence packs only.",
            obligations=(
                Obligation("read_scope", "evidence_packs"),
                Obligation("audit", "read"),
            ),
            **base,
        )

    if cell in ("Audit", "Read audit"):
        return PolicyDecision(
            allowed=True,
            level="audit",
            reason="This role may read the audit record.",
            obligations=(
                Obligation("read_scope", "audit"),
                Obligation("audit", "decision"),
            ),
            **base,
        )

    if cell == "M*":
        if needs_detail:
            grant = actor.break_glass
            if grant is not None and grant.active_for(now):
                return PolicyDecision(
                    allowed=True,
                    level="full",
                    reason="Break-glass access was granted for detailed restricted records.",
                    obligations=(
                        Obligation("break_glass", "reason_recorded"),
                        Obligation("audit", "break_glass_read"),
                        Obligation("notify_dpo", "break_glass_read"),
                    ),
                    break_glass_used=True,
                    break_glass_available=True,
                    **base,
                )
            return PolicyDecision(
                allowed=False,
                level="none",
                reason=(
                    "Detailed clinic or counseling records require an active "
                    "break-glass grant."
                ),
                obligations=(
                    Obligation(
                        "break_glass_required",
                        "reason,mfa,dpo_notification,time_boxed",
                    ),
                ),
                break_glass_available=True,
                **base,
            )
        return PolicyDecision(
            allowed=True,
            level="masked",
            reason="This role sees flags and aggregate trends only by default.",
            obligations=(
                Obligation("mask_fields", _masked_fields(domain)),
                Obligation("scope", "flags_and_trends"),
            ),
            break_glass_available=True,
            **base,
        )

    if cell.startswith("M"):
        obligations = [Obligation("mask_fields", _masked_fields(domain))]
        scope = _scope_detail(cell)
        if scope:
            obligations.append(Obligation("scope", scope))
        return PolicyDecision(
            allowed=True,
            level="masked",
            reason="This role sees masked or flag-only records.",
            obligations=tuple(obligations),
            **base,
        )

    if cell.startswith("A"):
        obligations = [
            Obligation("aggregate_only"),
            Obligation("suppress_small_cells", str(DEFAULT_SMALL_CELL_THRESHOLD)),
        ]
        scope = _scope_detail(cell)
        if scope:
            obligations.append(Obligation("scope", scope))
        return PolicyDecision(
            allowed=True,
            level="aggregate",
            reason="This role sees aggregates only, with small-cell suppression.",
            obligations=tuple(obligations),
            **base,
        )

    if cell.startswith("C"):
        obligations = [Obligation("cohort_scope", "assigned")]
        scope = _scope_detail(cell)
        if scope:
            obligations.append(Obligation("scope", scope))
        return PolicyDecision(
            allowed=True,
            level="cohort",
            reason="This role is scoped to assigned cohort records.",
            obligations=tuple(obligations),
            **base,
        )

    if cell.startswith("F"):
        obligations = []
        scope = _scope_detail(cell)
        if scope:
            obligations.append(Obligation("scope", scope))
        return PolicyDecision(
            allowed=True,
            level="full",
            reason="This role has full access within its assigned scope.",
            obligations=tuple(obligations),
            **base,
        )

    return PolicyDecision(
        allowed=False,
        level="none",
        reason=f"This role does not have access to {domain.value} records.",
        obligations=(Obligation("deny", "matrix"),),
        **base,
    )


def evaluate_access(
    actor: ActorContext,
    domain: Domain | str,
    *,
    action: str = "read",
    resource_school_id: Optional[str] = None,
    resource_group_id: Optional[str] = None,
    needs_detail: bool = False,
    now: Optional[datetime] = None,
) -> PolicyDecision:
    """Evaluate a role x domain access request and return allow/deny + obligations."""
    resolved_domain = domain if isinstance(domain, Domain) else Domain(domain)
    ts = now if now is not None else datetime.now(timezone.utc)
    if ts.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    if action != "read":
        return PolicyDecision(
            allowed=False,
            level="none",
            domain=resolved_domain.value,
            reason=(
                "Direct changes are not allowed by the policy matrix; every action "
                "must be staged for named-human approval through the approval gate."
            ),
            obligations=(
                Obligation("require_approval", action),
                Obligation("audit", "denied_direct_change"),
            ),
        )

    if resource_school_id is not None and resource_school_id != actor.school_id:
        return PolicyDecision(
            allowed=False,
            level="none",
            domain=resolved_domain.value,
            reason="Cross-school access is not permitted for this session.",
            obligations=(Obligation("audit", "denied_cross_tenant"),),
        )
    if resource_group_id is not None and resource_group_id != actor.group_id:
        return PolicyDecision(
            allowed=False,
            level="none",
            domain=resolved_domain.value,
            reason="Cross-group access is not permitted for this session.",
            obligations=(Obligation("audit", "denied_cross_tenant"),),
        )

    candidates: list[PolicyDecision] = []
    for role_id in actor.role_ids:
        row = _resolve_row(role_id)
        if row is None:
            continue
        cell = row[resolved_domain.value]
        candidates.append(
            _cell_decision(
                cell,
                domain=resolved_domain,
                actor=actor,
                now=ts,
                needs_detail=needs_detail,
                matched_role=ROLE_ALIASES.get(role_id, role_id),
            )
        )
    if not candidates:
        return PolicyDecision(
            allowed=False,
            level="none",
            domain=resolved_domain.value,
            reason="No assigned role grants access to this domain.",
            obligations=(Obligation("deny", "no_role"),),
        )

    chosen = max(candidates, key=lambda item: _LEVEL_RANK.get(item.level, 0))
    if chosen.level == "none" or not chosen.allowed:
        return chosen

    obligations = list(chosen.obligations)
    data_class = DOMAIN_DATA_CLASS[resolved_domain]
    if data_class in ("D3", "D4"):
        obligations.append(Obligation("audit", "read"))
    if data_class == "D4":
        obligations.append(Obligation("field_encryption", "D4"))
    return PolicyDecision(
        allowed=chosen.allowed,
        level=chosen.level,
        domain=chosen.domain,
        reason=chosen.reason,
        obligations=_dedupe(obligations),
        matched_role=chosen.matched_role,
        break_glass_used=chosen.break_glass_used,
        break_glass_available=chosen.break_glass_available,
    )
