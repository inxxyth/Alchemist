"""Phase 1 P1.9 tenant-scoped Work Queue with append-only decision log."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional, Sequence

from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
    ensure_tenant,
)
from gate.approvals import ApprovalService, ApprovalStatus, GateError
from gate.audit import AuditLog
from gate.outbox import OutboxDispatcher, OutboxStatus

LEADERSHIP_ROLES = (
    "principal",
    "deputy",
    "head_of_year",
    "head_of_academic",
    "group_director",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkQueueError(ValueError):
    """Work queue state or verification failure."""

    def __init__(self, message: str, *, code: str = "WORK_QUEUE_ERROR") -> None:
        super().__init__(message)
        self.code = code


class WorkItemStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    BLOCKED = "BLOCKED"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


_ACTIVE_STATES = (
    WorkItemStatus.OPEN,
    WorkItemStatus.IN_PROGRESS,
    WorkItemStatus.WAITING_APPROVAL,
    WorkItemStatus.BLOCKED,
)


@dataclass(frozen=True)
class DecisionEntry:
    sequence: int
    at: str
    actor_id: str
    event: str
    note: str
    approval_id: Optional[str] = None
    outbox_id: Optional[str] = None
    outcome_ref: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "at": self.at,
            "actor_id": self.actor_id,
            "event": self.event,
            "note": self.note,
            "approval_id": self.approval_id,
            "outbox_id": self.outbox_id,
            "outcome_ref": self.outcome_ref,
        }


@dataclass(frozen=True)
class WorkItem:
    item_id: str
    group_id: str
    school_id: str
    title: str
    source: str
    owner_id: str
    status: WorkItemStatus
    due_at: Optional[datetime]
    evidence_refs: tuple[str, ...]
    approval_id: Optional[str]
    requires_gate: bool
    created_at: datetime
    updated_at: datetime
    decision_log: tuple[DecisionEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "title": self.title,
            "source": self.source,
            "owner_id": self.owner_id,
            "status": self.status.value,
            "due_at": self.due_at.isoformat() if self.due_at else None,
            "evidence_refs": list(self.evidence_refs),
            "approval_id": self.approval_id,
            "requires_gate": self.requires_gate,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "decision_log": [entry.to_dict() for entry in self.decision_log],
        }


class WorkQueueService:
    """Tenant-scoped staff work queue whose status mirrors real outcomes."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        approvals: Optional[ApprovalService] = None,
        outbox: Optional[OutboxDispatcher] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._outbox = outbox
        self._clock = clock
        self._items: dict[str, WorkItem] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise WorkQueueError("clock must be timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _require_staff(actor: ActorContext) -> None:
        if actor.actor_type != "staff":
            raise PrivilegeViolation(
                "the work queue is only available to staff workspace sessions"
            )

    @staticmethod
    def _is_leadership(actor: ActorContext) -> bool:
        return actor.has_role(*LEADERSHIP_ROLES)

    def _find(self, actor: ActorContext, item_id: str, *, now: datetime) -> WorkItem:
        item = self._items.get(item_id)
        if item is None:
            raise WorkQueueError("No work item matches this id.", code="NOT_FOUND")
        if item.group_id != actor.group_id or item.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=item_id,
                payload={
                    "operation": "work_item",
                    "target_group_id": item.group_id,
                    "target_school_id": item.school_id,
                },
                occurred_at=now,
            )
            raise TenantViolation("cross-tenant work item access denied")
        return item

    def _require_owner_or_leadership(
        self, actor: ActorContext, item: WorkItem, *, operation: str
    ) -> None:
        if actor.actor_id != item.owner_id and not self._is_leadership(actor):
            raise PrivilegeViolation(
                f"{operation} requires the current owner or a leadership role"
            )

    def _audit_item(
        self,
        item: WorkItem,
        *,
        actor: ActorContext,
        event_type: str,
        payload: dict[str, Any],
        ts: datetime,
    ) -> None:
        self._audit.append(
            group_id=item.group_id,
            school_id=item.school_id,
            actor_id=actor.actor_id,
            event_type=event_type,
            subject_id=item.item_id,
            payload=payload,
            occurred_at=ts,
        )

    def _append(
        self,
        item: WorkItem,
        *,
        actor: ActorContext,
        ts: datetime,
        event: str,
        note: str,
        status: Optional[WorkItemStatus] = None,
        approval_id: Optional[str] = None,
        outbox_id: Optional[str] = None,
        outcome_ref: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> WorkItem:
        entry = DecisionEntry(
            sequence=len(item.decision_log) + 1,
            at=ts.isoformat(),
            actor_id=actor.actor_id,
            event=event,
            note=note,
            approval_id=approval_id if approval_id is not None else item.approval_id,
            outbox_id=outbox_id,
            outcome_ref=outcome_ref,
        )
        updated = replace(
            item,
            status=status if status is not None else item.status,
            owner_id=owner_id if owner_id is not None else item.owner_id,
            approval_id=approval_id if approval_id is not None else item.approval_id,
            updated_at=ts,
            decision_log=item.decision_log + (entry,),
        )
        self._items[updated.item_id] = updated
        return updated

    def create(
        self,
        actor: ActorContext,
        *,
        title: str,
        source: str,
        owner_id: Optional[str] = None,
        due_at: Optional[datetime] = None,
        evidence_refs: Sequence[str] = (),
        approval_id: Optional[str] = None,
        requires_gate: bool = False,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        if not isinstance(title, str) or not title.strip():
            raise WorkQueueError("title is required", code="INVALID_INPUT")
        if not isinstance(source, str) or not source.strip():
            raise WorkQueueError("source is required", code="INVALID_INPUT")
        if due_at is not None and due_at.tzinfo is None:
            raise WorkQueueError("due_at must be timezone-aware", code="INVALID_INPUT")
        owner = owner_id.strip() if isinstance(owner_id, str) and owner_id.strip() else actor.actor_id
        if owner != actor.actor_id and not self._is_leadership(actor):
            raise PrivilegeViolation("only leadership can assign a work item to another owner")
        normalized_refs = tuple(
            sorted({str(ref).strip() for ref in evidence_refs if str(ref).strip()})
        )
        if approval_id is not None:
            if self._approvals is None:
                raise WorkQueueError(
                    "approval service is required to link an approval", code="CONFIG_ERROR"
                )
            try:
                approval = self._approvals.get(actor, approval_id)
            except GateError as exc:
                raise WorkQueueError(
                    "linked approval is unavailable for this tenant", code="GATE_BLOCKED"
                ) from exc
            ensure_tenant(actor, group_id=approval.group_id, school_id=approval.school_id)
            requires_gate = True
        self._counter += 1
        item = WorkItem(
            item_id=f"wrk_{self._counter:04d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            title=title.strip(),
            source=source.strip(),
            owner_id=owner,
            status=(
                WorkItemStatus.WAITING_APPROVAL
                if approval_id is not None
                else WorkItemStatus.OPEN
            ),
            due_at=due_at,
            evidence_refs=normalized_refs,
            approval_id=approval_id,
            requires_gate=requires_gate,
            created_at=ts,
            updated_at=ts,
            decision_log=(),
        )
        item = self._append(
            item,
            actor=actor,
            ts=ts,
            event="created",
            note=note or "Work item created",
        )
        self._audit_item(
            item,
            actor=actor,
            event_type="work_item.created",
            payload={
                "title": item.title,
                "source": item.source,
                "owner_id": item.owner_id,
                "requires_gate": item.requires_gate,
                "approval_id": item.approval_id,
            },
            ts=ts,
        )
        return item

    def get(self, actor: ActorContext, item_id: str, *, now: Optional[datetime] = None) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        return self._find(actor, item_id, now=ts)

    def list_items(
        self,
        actor: ActorContext,
        *,
        status: Optional[WorkItemStatus | str] = None,
        owner_id: Optional[str] = None,
    ) -> tuple[WorkItem, ...]:
        self._require_staff(actor)
        wanted: Optional[WorkItemStatus] = None
        if status is not None:
            try:
                wanted = status if isinstance(status, WorkItemStatus) else WorkItemStatus(str(status))
            except ValueError as exc:
                raise WorkQueueError("unknown work item status", code="INVALID_INPUT") from exc
        items = sorted(
            (
                item
                for item in self._items.values()
                if item.group_id == actor.group_id
                and item.school_id == actor.school_id
                and (wanted is None or item.status is wanted)
                and (owner_id is None or item.owner_id == owner_id)
            ),
            key=lambda item: item.item_id,
        )
        return tuple(items)

    def add_note(
        self,
        actor: ActorContext,
        item_id: str,
        note: str,
        *,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        if not isinstance(note, str) or not note.strip():
            raise WorkQueueError("note is required", code="INVALID_INPUT")
        item = self._find(actor, item_id, now=ts)
        if item.status in (WorkItemStatus.DONE, WorkItemStatus.CANCELLED):
            raise WorkQueueError("closed work items cannot be modified", code="INVALID_STATE")
        updated = self._append(item, actor=actor, ts=ts, event="note", note=note.strip())
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.note",
            payload={"note_length": len(note.strip())},
            ts=ts,
        )
        return updated

    def start(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        note: str = "Work started",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        self._require_owner_or_leadership(actor, item, operation="starting a work item")
        if item.status not in (WorkItemStatus.OPEN, WorkItemStatus.BLOCKED):
            raise WorkQueueError(
                f"cannot start a work item in status {item.status.value}",
                code="INVALID_STATE",
            )
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="started",
            note=note.strip() or "Work started",
            status=WorkItemStatus.IN_PROGRESS,
        )
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.started",
            payload={"status": updated.status.value},
            ts=ts,
        )
        return updated

    def handoff(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        to_owner_id: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        if item.status in (WorkItemStatus.DONE, WorkItemStatus.CANCELLED):
            raise WorkQueueError("closed work items cannot be handed off", code="INVALID_STATE")
        self._require_owner_or_leadership(actor, item, operation="handoff")
        if not isinstance(to_owner_id, str) or not to_owner_id.strip():
            raise WorkQueueError("to_owner_id is required", code="INVALID_INPUT")
        new_owner = to_owner_id.strip()
        if new_owner == item.owner_id:
            raise WorkQueueError("work item is already owned by that person", code="INVALID_INPUT")
        if not isinstance(reason, str) or not reason.strip():
            raise WorkQueueError("handoff reason is required", code="INVALID_INPUT")
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="handoff",
            note=reason.strip(),
            owner_id=new_owner,
        )
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.handoff",
            payload={"from_owner_id": item.owner_id, "to_owner_id": new_owner},
            ts=ts,
        )
        return updated

    def link_approval(
        self,
        actor: ActorContext,
        item_id: str,
        approval_id: str,
        *,
        note: str = "Approval linked",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        self._require_owner_or_leadership(actor, item, operation="linking an approval")
        if item.status in (WorkItemStatus.DONE, WorkItemStatus.CANCELLED):
            raise WorkQueueError("closed work items cannot change approval", code="INVALID_STATE")
        if self._approvals is None:
            raise WorkQueueError("approval service is required", code="CONFIG_ERROR")
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise WorkQueueError(
                "approval is unavailable for this tenant", code="GATE_BLOCKED"
            ) from exc
        ensure_tenant(actor, group_id=approval.group_id, school_id=approval.school_id)
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="approval_linked",
            note=note.strip() or "Approval linked",
            status=WorkItemStatus.WAITING_APPROVAL,
            approval_id=approval.id,
        )
        updated = replace(updated, requires_gate=True)
        self._items[updated.item_id] = updated
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.approval_linked",
            payload={"approval_id": approval.id},
            ts=ts,
        )
        return updated

    def block(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        if item.status not in _ACTIVE_STATES:
            raise WorkQueueError("only active work items can be blocked", code="INVALID_STATE")
        if not isinstance(reason, str) or not reason.strip():
            raise WorkQueueError("block reason is required", code="INVALID_INPUT")
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="blocked",
            note=reason.strip(),
            status=WorkItemStatus.BLOCKED,
        )
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.blocked",
            payload={"reason_length": len(reason.strip())},
            ts=ts,
        )
        return updated

    def cancel(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        self._require_owner_or_leadership(actor, item, operation="cancelling a work item")
        if item.status in (WorkItemStatus.DONE, WorkItemStatus.CANCELLED):
            raise WorkQueueError("work item is already closed", code="INVALID_STATE")
        if not isinstance(reason, str) or not reason.strip():
            raise WorkQueueError("cancel reason is required", code="INVALID_INPUT")
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="cancelled",
            note=reason.strip(),
            status=WorkItemStatus.CANCELLED,
        )
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.cancelled",
            payload={"reason_length": len(reason.strip())},
            ts=ts,
        )
        return updated

    def _verified_outcome(
        self, actor: ActorContext, item: WorkItem
    ) -> tuple[str, Optional[str]]:
        """Return (approval_id, outbox_id) only when Gate + outbox prove success."""
        if not item.requires_gate and item.approval_id is None:
            return "", None
        if item.approval_id is None:
            raise WorkQueueError(
                "Completing this item needs an approved Gate action first.",
                code="GATE_BLOCKED",
            )
        if self._approvals is None or self._outbox is None:
            raise WorkQueueError(
                "Gate and outbox services are required to verify completion.",
                code="GATE_BLOCKED",
            )
        try:
            approval = self._approvals.get(actor, item.approval_id)
        except GateError as exc:
            raise WorkQueueError(
                "The linked Gate approval is no longer available for this school.",
                code="GATE_BLOCKED",
            ) from exc
        ensure_tenant(actor, group_id=approval.group_id, school_id=approval.school_id)
        if approval.current_hash() != approval.content_hash:
            raise WorkQueueError(
                "The approval content no longer matches what was staged.",
                code="GATE_BLOCKED",
            )
        if approval.status is not ApprovalStatus.APPROVED:
            raise WorkQueueError(
                "A named human must approve this action before it can be completed.",
                code="GATE_BLOCKED",
            )
        matching = [
            record
            for record in self._outbox.records(actor)
            if record.approval_id == approval.id
        ]
        succeeded = [r for r in matching if r.status is OutboxStatus.SUCCEEDED]
        if not succeeded:
            raise WorkQueueError(
                "Completion needs a successful outbox execution for the approved action.",
                code="OUTCOME_UNVERIFIED",
            )
        return approval.id, succeeded[-1].id

    def complete(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        note: str = "",
        outcome_ref: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        ts = self._now(now)
        self._require_staff(actor)
        item = self._find(actor, item_id, now=ts)
        self._require_owner_or_leadership(actor, item, operation="completing a work item")
        if item.status in (WorkItemStatus.DONE, WorkItemStatus.CANCELLED):
            raise WorkQueueError("work item is already closed", code="INVALID_STATE")
        approval_id, outbox_id = self._verified_outcome(actor, item)
        entry_note = note.strip() or (
            "Completed after approved action executed"
            if approval_id
            else "Completed"
        )
        updated = self._append(
            item,
            actor=actor,
            ts=ts,
            event="completed",
            note=entry_note,
            status=WorkItemStatus.DONE,
            approval_id=approval_id or None,
            outbox_id=outbox_id,
            outcome_ref=outcome_ref,
        )
        self._audit_item(
            updated,
            actor=actor,
            event_type="work_item.completed",
            payload={
                "status": updated.status.value,
                "approval_id": approval_id or None,
                "outbox_id": outbox_id,
                "outcome_ref": outcome_ref,
            },
            ts=ts,
        )
        return updated
