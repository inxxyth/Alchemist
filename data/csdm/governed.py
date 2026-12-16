"""Phase 1 governed views applying policy masks, pseudonymisation and suppression."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence

from alan_platform.policy import (
    DEFAULT_SMALL_CELL_THRESHOLD,
    Domain,
    PolicyDecision,
    evaluate_access,
)
from alan_platform.tenancy import ActorContext
from data.csdm.semantic import Cell, suppress_cell


@dataclass(frozen=True)
class ViewResult:
    allowed: bool
    decision: PolicyDecision
    records: tuple[dict[str, Any], ...]
    audit_required: bool
    break_glass_used: bool


@dataclass(frozen=True)
class AggregateResult:
    allowed: bool
    decision: PolicyDecision
    cell: Cell
    audit_required: bool
    break_glass_used: bool


def _obligation_fields(decision: PolicyDecision, kind: str) -> tuple[str, ...]:
    fields: list[str] = []
    for obligation in decision.obligations:
        if obligation.kind == kind and obligation.detail:
            fields.extend(
                item.strip() for item in obligation.detail.split(",") if item.strip()
            )
    return tuple(fields)


def _suppression_threshold(decision: PolicyDecision) -> int:
    for obligation in decision.obligations:
        if obligation.kind == "suppress_small_cells":
            try:
                return int(obligation.detail)
            except ValueError:
                break
    return DEFAULT_SMALL_CELL_THRESHOLD


class GovernedViewService:
    """Apply policy obligations before returning records or aggregates."""

    def __init__(self, *, actor: ActorContext) -> None:
        self.actor = actor

    def records(
        self,
        domain: Domain | str,
        records: Sequence[Mapping[str, Any]],
        *,
        resource_school_id: Optional[str] = None,
        resource_group_id: Optional[str] = None,
        needs_detail: bool = False,
        now: Optional[datetime] = None,
    ) -> ViewResult:
        decision = evaluate_access(
            self.actor,
            domain,
            action="read",
            resource_school_id=resource_school_id,
            resource_group_id=resource_group_id,
            needs_detail=needs_detail,
            now=now,
        )
        audit_required = any(o.kind == "audit" for o in decision.obligations)
        if not decision.allowed:
            return ViewResult(
                allowed=False,
                decision=decision,
                records=(),
                audit_required=audit_required,
                break_glass_used=decision.break_glass_used,
            )
        mask_fields = set(_obligation_fields(decision, "mask_fields"))
        pseudo_fields = set(_obligation_fields(decision, "pseudonymise"))
        projected: list[dict[str, Any]] = []
        for record in records:
            item = dict(record)
            for field in mask_fields:
                if field in item:
                    item[field] = "[masked]"
            for field in pseudo_fields:
                if field in item:
                    digest = hashlib.sha256(str(item[field]).encode("utf-8")).hexdigest()
                    item[field] = f"pseudo_{digest[:10]}"
            projected.append(item)
        return ViewResult(
            allowed=True,
            decision=decision,
            records=tuple(projected),
            audit_required=audit_required,
            break_glass_used=decision.break_glass_used,
        )

    def aggregate(
        self,
        domain: Domain | str,
        *,
        value: Any,
        count: int,
        unit: Optional[str] = None,
        resource_school_id: Optional[str] = None,
        resource_group_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> AggregateResult:
        decision = evaluate_access(
            self.actor,
            domain,
            action="read",
            resource_school_id=resource_school_id,
            resource_group_id=resource_group_id,
            now=now,
        )
        audit_required = any(o.kind == "audit" for o in decision.obligations)
        if not decision.allowed:
            return AggregateResult(
                allowed=False,
                decision=decision,
                cell=Cell(value=None, suppressed=True, reason="access_denied", unit=unit),
                audit_required=audit_required,
                break_glass_used=decision.break_glass_used,
            )
        threshold = _suppression_threshold(decision)
        cell = suppress_cell(value, count, threshold=threshold, unit=unit)
        return AggregateResult(
            allowed=True,
            decision=decision,
            cell=cell,
            audit_required=audit_required,
            break_glass_used=decision.break_glass_used,
        )
