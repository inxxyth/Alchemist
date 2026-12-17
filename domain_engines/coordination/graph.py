"""P3.6 coordination graph, task routing, commitments and shared briefs.

Workload views are advisory only: they expose open-task counts to route work
and explicitly never score, rank or monitor individual staff performance.
Every task has an owner and an SLA; expired SLAs escalate automatically.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

from alan_platform.tenancy import ActorContext, TenantViolation, ensure_tenant
from gate.audit import AuditLog


class CoordinationError(ValueError):
    """Invalid coordination graph or task operation."""

    def __init__(self, message: str, *, code: str = "COORDINATION_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise CoordinationError("time must be timezone-aware", code="CONFIG_ERROR")
    return value


_HHMM = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_LEADERSHIP = ("principal", "deputy", "group_director", "head_of_year")


@dataclass(frozen=True)
class StaffNode:
    group_id: str
    school_id: str
    staff_id: str
    display_name: str
    role: str
    department: str
    reports_to: Optional[str]
    work_start: str
    work_end: str
    timezone: str
    active: bool = True
    is_service: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "staff_id": self.staff_id,
            "display_name": self.display_name,
            "role": self.role,
            "department": self.department,
            "reports_to": self.reports_to,
            "work_start": self.work_start,
            "work_end": self.work_end,
            "timezone": self.timezone,
            "active": self.active,
            "is_service": self.is_service,
        }


@dataclass(frozen=True)
class Committee:
    committee_id: str
    name: str
    member_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "committee_id": self.committee_id,
            "name": self.name,
            "member_ids": list(self.member_ids),
        }


class OrgGraphService:
    """Staff, reporting lines, departments, committees and working hours."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._nodes: dict[tuple[str, str, str], StaffNode] = {}
        self._committees: dict[tuple[str, str, str], Committee] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        return _aware(now, self._clock)

    @staticmethod
    def _require_admin(actor: ActorContext, action: str) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP, "it_admin", "hr"):
            raise CoordinationError(f"{action} requires leadership or HR", code="AUTHORIZATION_DENIED")

    def add_staff(
        self,
        actor: ActorContext,
        *,
        staff_id: str,
        display_name: str,
        role: str,
        department: str,
        reports_to: Optional[str] = None,
        work_start: str = "07:00",
        work_end: str = "15:00",
        timezone_name: str = "Asia/Dubai",
        is_service: bool = False,
        now: Optional[datetime] = None,
    ) -> StaffNode:
        ts = self._now(now)
        self._require_admin(actor, "adding a staff node")
        if not staff_id.strip() or not display_name.strip() or not role.strip() or not department.strip():
            raise CoordinationError("staff id, name, role and department are required", code="INVALID_INPUT")
        if not _HHMM.match(work_start) or not _HHMM.match(work_end):
            raise CoordinationError("working hours must use HH:MM", code="INVALID_INPUT")
        try:
            ZoneInfo(timezone_name)
        except Exception as exc:
            raise CoordinationError("unknown timezone", code="INVALID_INPUT") from exc
        key = (actor.group_id, actor.school_id, staff_id.strip())
        if key in self._nodes:
            raise CoordinationError("staff already exists", code="ALREADY_EXISTS")
        if reports_to is not None:
            manager = self._nodes.get((actor.group_id, actor.school_id, reports_to))
            if manager is None:
                raise CoordinationError("reporting line manager not found", code="NOT_FOUND")
            # Prevent cycles by walking up the existing chain.
            seen = {staff_id.strip()}
            cursor: Optional[str] = reports_to
            while cursor is not None:
                if cursor in seen:
                    raise CoordinationError("reporting line cycle rejected", code="CYCLE")
                seen.add(cursor)
                parent = self._nodes.get((actor.group_id, actor.school_id, cursor))
                cursor = parent.reports_to if parent else None
        node = StaffNode(
            group_id=actor.group_id,
            school_id=actor.school_id,
            staff_id=staff_id.strip(),
            display_name=display_name.strip(),
            role=role.strip(),
            department=department.strip(),
            reports_to=reports_to,
            work_start=work_start,
            work_end=work_end,
            timezone=timezone_name,
            active=True,
            is_service=is_service,
        )
        self._nodes[key] = node
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.staff_added",
            subject_id=node.staff_id,
            payload={"role": node.role, "department": node.department, "is_service": is_service},
            occurred_at=ts,
        )
        return node

    def add_committee(
        self,
        actor: ActorContext,
        *,
        committee_id: str,
        name: str,
        member_ids: Sequence[str],
        now: Optional[datetime] = None,
    ) -> Committee:
        ts = self._now(now)
        self._require_admin(actor, "adding a committee")
        if not committee_id.strip() or not name.strip():
            raise CoordinationError("committee id and name are required", code="INVALID_INPUT")
        members = tuple(sorted(set(str(m).strip() for m in member_ids if str(m).strip())))
        if not members:
            raise CoordinationError("committee needs members", code="INVALID_INPUT")
        for member in members:
            if (actor.group_id, actor.school_id, member) not in self._nodes:
                raise CoordinationError(f"committee member not found: {member}", code="NOT_FOUND")
        key = (actor.group_id, actor.school_id, committee_id.strip())
        if key in self._committees:
            raise CoordinationError("committee already exists", code="ALREADY_EXISTS")
        committee = Committee(committee_id.strip(), name.strip(), members)
        self._committees[key] = committee
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.committee_added",
            subject_id=committee.committee_id,
            payload={"member_count": len(members)},
            occurred_at=ts,
        )
        return committee

    def get_staff(self, actor: ActorContext, staff_id: str) -> StaffNode:
        node = self._nodes.get((actor.group_id, actor.school_id, staff_id))
        if node is None:
            raise CoordinationError("staff member not found in this school", code="NOT_FOUND")
        return node

    def staff(self, actor: ActorContext) -> tuple[StaffNode, ...]:
        return tuple(
            sorted(
                (
                    node
                    for (gid, sid, _staff), node in self._nodes.items()
                    if gid == actor.group_id and sid == actor.school_id
                ),
                key=lambda n: n.staff_id,
            )
        )

    def committees(self, actor: ActorContext) -> tuple[Committee, ...]:
        return tuple(
            sorted(
                (
                    committee
                    for (gid, sid, _cid), committee in self._committees.items()
                    if gid == actor.group_id and sid == actor.school_id
                ),
                key=lambda c: c.committee_id,
            )
        )

    @staticmethod
    def within_working_hours(node: StaffNode, at: datetime) -> bool:
        local = at.astimezone(ZoneInfo(node.timezone))
        start = time.fromisoformat(node.work_start)
        end = time.fromisoformat(node.work_end)
        now_time = local.time()
        if start <= end:
            return start <= now_time < end
        return now_time >= start or now_time < end

    def active_at(self, node: StaffNode, at: datetime) -> bool:
        return node.active and not node.is_service and self.within_working_hours(node, at)

    def route_candidates(
        self,
        actor: ActorContext,
        *,
        required_role: str,
        department: Optional[str] = None,
        at: Optional[datetime] = None,
        exclude: Sequence[str] = (),
    ) -> tuple[StaffNode, ...]:
        ts = self._now(at)
        excluded = set(exclude)
        return tuple(
            node
            for node in self.staff(actor)
            if node.staff_id not in excluded
            and node.role == required_role
            and (department is None or node.department == department)
            and self.active_at(node, ts)
        )

    def manager_of(self, actor: ActorContext, staff_id: str) -> Optional[StaffNode]:
        node = self.get_staff(actor, staff_id)
        if node.reports_to is None:
            return None
        return self._nodes.get((actor.group_id, actor.school_id, node.reports_to))

    def deactivate_staff(self, actor: ActorContext, *, staff_id: str, now: Optional[datetime] = None) -> StaffNode:
        ts = self._now(now)
        self._require_admin(actor, "deactivating a staff node")
        node = self.get_staff(actor, staff_id)
        updated = replace(node, active=False)
        self._nodes[(actor.group_id, actor.school_id, staff_id)] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.staff_deactivated",
            subject_id=staff_id,
            payload={},
            occurred_at=ts,
        )
        return updated


@dataclass(frozen=True)
class Delegation:
    delegation_id: str
    group_id: str
    school_id: str
    from_staff_id: str
    to_staff_id: str
    scopes: tuple[str, ...]
    granted_by: str
    granted_at: str
    expires_at: str
    reason: str
    revoked_at: Optional[str] = None
    revoked_by: Optional[str] = None

    def active_for(self, now: datetime) -> bool:
        if self.revoked_at is not None:
            return False
        return datetime.fromisoformat(self.granted_at) <= now < datetime.fromisoformat(self.expires_at)

    def to_dict(self) -> dict[str, Any]:
        return {
            "delegation_id": self.delegation_id,
            "from_staff_id": self.from_staff_id,
            "to_staff_id": self.to_staff_id,
            "scopes": list(self.scopes),
            "granted_by": self.granted_by,
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
            "reason": self.reason,
            "revoked_at": self.revoked_at,
            "revoked_by": self.revoked_by,
        }


class DelegationService:
    """Time-boxed, audited and revocable staff delegation."""

    MAX_DAYS = 30

    def __init__(self, *, graph: OrgGraphService, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._graph = graph
        self._audit = audit
        self._clock = clock
        self._delegations: dict[str, Delegation] = {}
        self._counter = 0

    def grant(
        self,
        actor: ActorContext,
        *,
        from_staff_id: str,
        to_staff_id: str,
        scopes: Sequence[str],
        expires_at: datetime,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Delegation:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP, "hr"):
            raise CoordinationError("only leadership or HR can grant delegation", code="AUTHORIZATION_DENIED")
        if not reason.strip():
            raise CoordinationError("delegation requires a reason", code="INVALID_INPUT")
        if expires_at.tzinfo is None or expires_at <= ts or expires_at > ts + timedelta(days=self.MAX_DAYS):
            raise CoordinationError(
                f"delegation must expire within {self.MAX_DAYS} days", code="INVALID_INPUT"
            )
        from_node = self._graph.get_staff(actor, from_staff_id)
        to_node = self._graph.get_staff(actor, to_staff_id)
        if not from_node.active or not to_node.active:
            raise CoordinationError("delegation requires active staff", code="INVALID_INPUT")
        normalized = tuple(sorted(set(str(s).strip() for s in scopes if str(s).strip())))
        if not normalized:
            raise CoordinationError("at least one delegated scope is required", code="INVALID_INPUT")
        self._counter += 1
        delegation = Delegation(
            delegation_id=f"delg_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            from_staff_id=from_staff_id,
            to_staff_id=to_staff_id,
            scopes=normalized,
            granted_by=actor.actor_id,
            granted_at=ts.isoformat(),
            expires_at=expires_at.isoformat(),
            reason=reason.strip(),
        )
        self._delegations[delegation.delegation_id] = delegation
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.delegation_granted",
            subject_id=delegation.delegation_id,
            payload={
                "from_staff_id": from_staff_id,
                "to_staff_id": to_staff_id,
                "scopes": list(normalized),
                "expires_at": expires_at.isoformat(),
                "reason": reason.strip(),
            },
            occurred_at=ts,
        )
        return delegation

    def revoke(
        self, actor: ActorContext, *, delegation_id: str, reason: str, now: Optional[datetime] = None
    ) -> Delegation:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP, "hr"):
            raise CoordinationError("only leadership or HR can revoke delegation", code="AUTHORIZATION_DENIED")
        delegation = self._delegations.get(delegation_id)
        if (
            delegation is None
            or delegation.group_id != actor.group_id
            or delegation.school_id != actor.school_id
        ):
            raise CoordinationError("delegation not found", code="NOT_FOUND")
        updated = replace(delegation, revoked_at=ts.isoformat(), revoked_by=actor.actor_id)
        self._delegations[delegation_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.delegation_revoked",
            subject_id=delegation_id,
            payload={"reason": reason.strip()},
            occurred_at=ts,
        )
        return updated

    def active_for(self, actor: ActorContext, *, staff_id: str, now: Optional[datetime] = None) -> tuple[Delegation, ...]:
        ts = _aware(now, self._clock)
        return tuple(
            delegation
            for delegation in sorted(self._delegations.values(), key=lambda d: d.delegation_id)
            if delegation.group_id == actor.group_id
            and delegation.school_id == actor.school_id
            and delegation.to_staff_id == staff_id
            and delegation.active_for(ts)
        )


@dataclass(frozen=True)
class TaskEvent:
    at: str
    actor_id: str
    event: str
    note: str
    owner_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "actor_id": self.actor_id,
            "event": self.event,
            "note": self.note,
            "owner_id": self.owner_id,
        }


@dataclass(frozen=True)
class CoordinationTask:
    task_id: str
    group_id: str
    school_id: str
    title: str
    required_role: str
    context: str
    evidence_refs: tuple[str, ...]
    owner_id: str
    sla_due_at: str
    status: str
    waiting_on: str
    escalated: bool
    escalated_to: str
    created_at: str
    updated_at: str
    history: tuple[TaskEvent, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "required_role": self.required_role,
            "context": self.context,
            "evidence_refs": list(self.evidence_refs),
            "owner_id": self.owner_id,
            "sla_due_at": self.sla_due_at,
            "status": self.status,
            "waiting_on": self.waiting_on,
            "escalated": self.escalated,
            "escalated_to": self.escalated_to,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "history": [event.to_dict() for event in self.history],
        }


class CoordinationService:
    """Task routing, handoffs with context/evidence/SLA and waiting-on views."""

    def __init__(
        self,
        *,
        graph: OrgGraphService,
        audit: AuditLog,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._graph = graph
        self._audit = audit
        self._clock = clock
        self._tasks: dict[str, CoordinationTask] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        return _aware(now, self._clock)

    def _task(self, actor: ActorContext, task_id: str) -> CoordinationTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise CoordinationError("task not found", code="NOT_FOUND")
        if task.group_id != actor.group_id or task.school_id != actor.school_id:
            raise TenantViolation("cross-tenant task access denied")
        return task

    @staticmethod
    def _require_owner_or_leadership(actor: ActorContext, task: CoordinationTask, action: str) -> None:
        if actor.actor_id != task.owner_id and not actor.has_role(*_LEADERSHIP):
            raise CoordinationError(
                f"{action} requires the task owner or leadership", code="AUTHORIZATION_DENIED"
            )

    @staticmethod
    def _evidence(evidence_refs: Sequence[str]) -> tuple[str, ...]:
        normalized = tuple(sorted({str(ref).strip() for ref in evidence_refs if str(ref).strip()}))
        if not normalized:
            raise CoordinationError("tasks and handoffs require evidence", code="EVIDENCE_REQUIRED")
        return normalized

    def _append_event(
        self,
        task: CoordinationTask,
        *,
        actor_id: str,
        event: str,
        note: str,
        owner_id: str,
        at: datetime,
        changes: Optional[Mapping[str, Any]] = None,
    ) -> CoordinationTask:
        history = task.history + (
            TaskEvent(at=at.isoformat(), actor_id=actor_id, event=event, note=note, owner_id=owner_id),
        )
        updates: dict[str, Any] = {
            "updated_at": at.isoformat(),
            "history": history,
        }
        if changes:
            updates.update(changes)
        return replace(task, **updates)

    def create_task(
        self,
        actor: ActorContext,
        *,
        title: str,
        required_role: str,
        context: str,
        evidence_refs: Sequence[str],
        sla_hours: float,
        owner_id: Optional[str] = None,
        department: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> CoordinationTask:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise CoordinationError("task creation requires staff", code="AUTHORIZATION_DENIED")
        if not title.strip() or not context.strip():
            raise CoordinationError("title and context are required", code="INVALID_INPUT")
        if sla_hours <= 0:
            raise CoordinationError("sla_hours must be positive", code="INVALID_INPUT")
        refs = self._evidence(evidence_refs)
        if owner_id is not None:
            owner_node = self._graph.get_staff(actor, owner_id)
            if not owner_node.active or owner_node.is_service:
                raise CoordinationError("task owner must be active staff", code="INVALID_INPUT")
            if owner_node.role != required_role:
                raise CoordinationError("task owner does not hold the required role", code="ROLE_MISMATCH")
            owner = owner_node.staff_id
        else:
            candidates = self._graph.route_candidates(
                actor, required_role=required_role, department=department, at=ts
            )
            if not candidates:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="coordination.task_unroutable",
                    subject_id="task",
                    payload={"required_role": required_role, "reason": "no active candidate"},
                    occurred_at=ts,
                )
                raise CoordinationError("no active staff available for this role", code="NO_OWNER")
            owner = candidates[0].staff_id
        self._counter += 1
        task = CoordinationTask(
            task_id=f"task_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            title=title.strip(),
            required_role=required_role,
            context=context.strip(),
            evidence_refs=refs,
            owner_id=owner,
            sla_due_at=(ts + timedelta(hours=float(sla_hours))).isoformat(),
            status="OPEN",
            waiting_on="",
            escalated=False,
            escalated_to="",
            created_at=ts.isoformat(),
            updated_at=ts.isoformat(),
            history=(),
        )
        task = self._append_event(
            task,
            actor_id=actor.actor_id,
            event="created",
            note="Task routed from coordination graph",
            owner_id=owner,
            at=ts,
        )
        self._tasks[task.task_id] = task
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.task_created",
            subject_id=task.task_id,
            payload={
                "required_role": required_role,
                "owner_id": owner,
                "sla_due_at": task.sla_due_at,
                "evidence_count": len(refs),
            },
            occurred_at=ts,
        )
        return task

    def handoff_task(
        self,
        actor: ActorContext,
        *,
        task_id: str,
        to_staff_id: str,
        context: str,
        evidence_refs: Sequence[str],
        now: Optional[datetime] = None,
    ) -> CoordinationTask:
        ts = self._now(now)
        task = self._task(actor, task_id)
        self._require_owner_or_leadership(actor, task, "task handoff")
        if task.status in ("DONE", "CANCELLED"):
            raise CoordinationError("closed tasks cannot be handed off", code="INVALID_STATE")
        if not context.strip():
            raise CoordinationError("handoff context is required", code="INVALID_INPUT")
        refs = self._evidence(evidence_refs)
        target = self._graph.get_staff(actor, to_staff_id)
        if not target.active or target.is_service:
            raise CoordinationError("handoff target must be active staff", code="INVALID_INPUT")
        if target.staff_id == task.owner_id:
            raise CoordinationError("task is already owned by that person", code="INVALID_INPUT")
        updated = self._append_event(
            task,
            actor_id=actor.actor_id,
            event="handoff",
            note=f"{context.strip()} | evidence={','.join(refs)}",
            owner_id=target.staff_id,
            at=ts,
            changes={
                "owner_id": target.staff_id,
                "context": context.strip(),
                "evidence_refs": refs,
                "status": "OPEN",
                "waiting_on": "",
            },
        )
        self._tasks[task_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.task_handed_off",
            subject_id=task_id,
            payload={
                "from_owner_id": task.owner_id,
                "to_owner_id": target.staff_id,
                "evidence_refs": list(refs),
            },
            occurred_at=ts,
        )
        return updated

    def set_waiting(
        self,
        actor: ActorContext,
        *,
        task_id: str,
        waiting_on: str,
        now: Optional[datetime] = None,
    ) -> CoordinationTask:
        ts = self._now(now)
        task = self._task(actor, task_id)
        self._require_owner_or_leadership(actor, task, "marking a task waiting")
        if not waiting_on.strip():
            raise CoordinationError("waiting_on is required", code="INVALID_INPUT")
        updated = self._append_event(
            task,
            actor_id=actor.actor_id,
            event="waiting",
            note=waiting_on.strip(),
            owner_id=task.owner_id,
            at=ts,
            changes={"status": "WAITING_ON", "waiting_on": waiting_on.strip()},
        )
        self._tasks[task_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.task_waiting",
            subject_id=task_id,
            payload={"waiting_on": waiting_on.strip()},
            occurred_at=ts,
        )
        return updated

    def complete_task(
        self,
        actor: ActorContext,
        *,
        task_id: str,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> CoordinationTask:
        ts = self._now(now)
        task = self._task(actor, task_id)
        self._require_owner_or_leadership(actor, task, "completing a task")
        if task.status == "DONE":
            return task
        updated = self._append_event(
            task,
            actor_id=actor.actor_id,
            event="completed",
            note=note.strip() or "Task completed",
            owner_id=task.owner_id,
            at=ts,
            changes={"status": "DONE", "waiting_on": ""},
        )
        self._tasks[task_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.task_completed",
            subject_id=task_id,
            payload={},
            occurred_at=ts,
        )
        return updated

    def waiting_on_view(self, actor: ActorContext) -> dict[str, Any]:
        rows = []
        for task in sorted(self._tasks.values(), key=lambda t: t.task_id):
            if task.group_id != actor.group_id or task.school_id != actor.school_id:
                continue
            if task.status == "WAITING_ON":
                rows.append(
                    {
                        "task_id": task.task_id,
                        "title": task.title,
                        "owner_id": task.owner_id,
                        "waiting_on": task.waiting_on,
                        "sla_due_at": task.sla_due_at,
                        "escalated": task.escalated,
                    }
                )
        return {"generated_at": self._now(None).isoformat(), "waiting": rows}

    def sla_sweep(self, *, now: Optional[datetime] = None) -> tuple[CoordinationTask, ...]:
        """Escalate every past-due open task; returns escalated tasks."""
        ts = self._now(now)
        escalated: list[CoordinationTask] = []
        for task_id, task in sorted(self._tasks.items()):
            if task.status in ("DONE", "CANCELLED") or task.escalated:
                continue
            if datetime.fromisoformat(task.sla_due_at) > ts:
                continue
            actor_probe = ActorContext(
                actor_id="system:sla",
                actor_type="staff",
                role_ids=("principal",),
                group_id=task.group_id,
                school_id=task.school_id,
                scopes=(f"school:{task.school_id}",),
                session_id="system:sla",
            )
            manager = self._graph.manager_of(actor_probe, task.owner_id)
            escalated_to = manager.staff_id if manager is not None and manager.active else task.owner_id
            updated = self._append_event(
                task,
                actor_id="system:sla",
                event="escalated",
                note=f"SLA overdue; escalated to {escalated_to}",
                owner_id=task.owner_id,
                at=ts,
                changes={"escalated": True, "escalated_to": escalated_to},
            )
            self._tasks[task_id] = updated
            self._audit.append(
                group_id=task.group_id,
                school_id=task.school_id,
                actor_id="system:sla",
                event_type="coordination.task_escalated",
                subject_id=task_id,
                payload={
                    "escalated_to": escalated_to,
                    "sla_due_at": task.sla_due_at,
                    "owner_id": task.owner_id,
                },
                occurred_at=ts,
            )
            escalated.append(updated)
        return tuple(escalated)

    def orphan_report(self, actor: ActorContext) -> dict[str, Any]:
        orphans = [
            task.task_id
            for task in self._tasks.values()
            if task.group_id == actor.group_id
            and task.school_id == actor.school_id
            and task.status not in ("DONE", "CANCELLED")
            and (not task.owner_id or not task.sla_due_at)
        ]
        return {"orphans": orphans, "no_orphans": not orphans}

    def workload_advisory(self, actor: ActorContext) -> dict[str, Any]:
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP):
            raise CoordinationError("workload advisory is leadership-only", code="AUTHORIZATION_DENIED")
        counts: dict[str, int] = {}
        for task in self._tasks.values():
            if task.group_id != actor.group_id or task.school_id != actor.school_id:
                continue
            if task.status in ("DONE", "CANCELLED"):
                continue
            counts[task.owner_id] = counts.get(task.owner_id, 0) + 1
        return {
            "advisory_only": True,
            "not_performance_monitoring": True,
            "open_tasks_by_owner": dict(sorted(counts.items())),
            "note": "Use only to balance routing; never for individual performance evaluation.",
        }

    def tasks(self, actor: ActorContext) -> tuple[CoordinationTask, ...]:
        return tuple(
            task
            for task in sorted(self._tasks.values(), key=lambda t: t.task_id)
            if task.group_id == actor.group_id and task.school_id == actor.school_id
        )


@dataclass(frozen=True)
class Commitment:
    commitment_id: str
    group_id: str
    school_id: str
    source_ref: str
    owner_id: str
    commitment: str
    due_at: str
    status: str
    created_by: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "commitment_id": self.commitment_id,
            "source_ref": self.source_ref,
            "owner_id": self.owner_id,
            "commitment": self.commitment,
            "due_at": self.due_at,
            "status": self.status,
            "created_by": self.created_by,
            "created_at": self.created_at,
        }


class CommitmentTracker:
    """Commitment tracker fed by synthetic meeting/message references."""

    def __init__(self, *, graph: OrgGraphService, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._graph = graph
        self._audit = audit
        self._clock = clock
        self._items: dict[str, Commitment] = {}
        self._counter = 0

    def record(
        self,
        actor: ActorContext,
        *,
        source_ref: str,
        owner_id: str,
        commitment: str,
        due_at: datetime,
        now: Optional[datetime] = None,
    ) -> Commitment:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff":
            raise CoordinationError("commitments require a staff session", code="AUTHORIZATION_DENIED")
        if not source_ref.strip() or not commitment.strip():
            raise CoordinationError("source_ref and commitment are required", code="INVALID_INPUT")
        owner = self._graph.get_staff(actor, owner_id)
        if not owner.active:
            raise CoordinationError("commitment owner must be active", code="INVALID_INPUT")
        if due_at.tzinfo is None or due_at <= ts:
            raise CoordinationError("commitment due date must be in the future", code="INVALID_INPUT")
        self._counter += 1
        item = Commitment(
            commitment_id=f"comm_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            source_ref=source_ref.strip(),
            owner_id=owner_id,
            commitment=commitment.strip(),
            due_at=due_at.isoformat(),
            status="OPEN",
            created_by=actor.actor_id,
            created_at=ts.isoformat(),
        )
        self._items[item.commitment_id] = item
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.commitment_recorded",
            subject_id=item.commitment_id,
            payload={"owner_id": owner_id, "source_ref": item.source_ref},
            occurred_at=ts,
        )
        return item

    def complete(self, actor: ActorContext, commitment_id: str, *, now: Optional[datetime] = None) -> Commitment:
        ts = _aware(now, self._clock)
        item = self._items.get(commitment_id)
        if item is None:
            raise CoordinationError("commitment not found", code="NOT_FOUND")
        owner = self._graph.get_staff(actor, item.owner_id)
        if actor.actor_id not in (item.owner_id, item.created_by) and not actor.has_role(*_LEADERSHIP):
            raise CoordinationError("only owner, creator or leadership can close a commitment", code="AUTHORIZATION_DENIED")
        if item.group_id != actor.group_id or item.school_id != actor.school_id:
            raise TenantViolation("cross-tenant commitment access denied")
        updated = replace(item, status="DONE")
        self._items[commitment_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.commitment_completed",
            subject_id=commitment_id,
            payload={},
            occurred_at=ts,
        )
        return updated

    def list(self, actor: ActorContext) -> tuple[Commitment, ...]:
        return tuple(
            item
            for item in sorted(self._items.values(), key=lambda c: c.commitment_id)
            if item.group_id == actor.group_id and item.school_id == actor.school_id
        )


@dataclass(frozen=True)
class DecisionEntry:
    sequence: int
    entry_id: str
    subject_ref: str
    decision: str
    rationale: str
    actor_id: str
    decided_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "entry_id": self.entry_id,
            "subject_ref": self.subject_ref,
            "decision": self.decision,
            "rationale": self.rationale,
            "actor_id": self.actor_id,
            "decided_at": self.decided_at,
        }


class DecisionLog:
    """Append-only decision log; exposes no update or delete methods."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._entries: list[tuple[str, str, DecisionEntry]] = []

    def append(
        self,
        actor: ActorContext,
        *,
        subject_ref: str,
        decision: str,
        rationale: str,
        now: Optional[datetime] = None,
    ) -> DecisionEntry:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff":
            raise CoordinationError("decision log requires staff", code="AUTHORIZATION_DENIED")
        if not subject_ref.strip() or not decision.strip() or not rationale.strip():
            raise CoordinationError("subject_ref, decision and rationale are required", code="INVALID_INPUT")
        entry = DecisionEntry(
            sequence=len(self._entries) + 1,
            entry_id=f"dec_{len(self._entries) + 1:05d}",
            subject_ref=subject_ref.strip(),
            decision=decision.strip(),
            rationale=rationale.strip(),
            actor_id=actor.actor_id,
            decided_at=ts.isoformat(),
        )
        self._entries.append((actor.group_id, actor.school_id, entry))
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.decision_logged",
            subject_id=entry.entry_id,
            payload={"subject_ref": entry.subject_ref},
            occurred_at=ts,
        )
        return entry

    def entries(self, actor: ActorContext) -> tuple[DecisionEntry, ...]:
        return tuple(
            entry
            for group_id, school_id, entry in self._entries
            if group_id == actor.group_id and school_id == actor.school_id
        )


class RollingBriefService:
    """Shared rolling briefs with content-hash deduplication across staff."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._seen: dict[tuple[str, str], set[str]] = {}
        self._briefs: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def publish(
        self,
        actor: ActorContext,
        *,
        title: str,
        items: Sequence[Mapping[str, Any]],
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff":
            raise CoordinationError("brief publishing requires staff", code="AUTHORIZATION_DENIED")
        if not title.strip() or not items:
            raise CoordinationError("title and items are required", code="INVALID_INPUT")
        key = (actor.group_id, actor.school_id)
        seen = self._seen.setdefault(key, set())
        fresh: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, Mapping) or not item:
                raise CoordinationError("brief items must be mappings", code="INVALID_INPUT")
            canonical = json.dumps(dict(item), sort_keys=True, default=str, separators=(",", ":"))
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            fresh.append({"item": dict(item), "content_hash": digest})
        entry = {
            "brief_id": f"brief_{len(self._briefs.get(key, [])) + 1:04d}",
            "title": title.strip(),
            "published_by": actor.actor_id,
            "published_at": ts.isoformat(),
            "items": fresh,
            "duplicate_items_skipped": len(items) - len(fresh),
        }
        self._briefs.setdefault(key, []).append(entry)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.brief_published",
            subject_id=entry["brief_id"],
            payload={"fresh_items": len(fresh), "duplicates_skipped": len(items) - len(fresh)},
            occurred_at=ts,
        )
        return entry

    def latest(self, actor: ActorContext) -> Optional[dict[str, Any]]:
        briefs = self._briefs.get((actor.group_id, actor.school_id), [])
        return briefs[-1] if briefs else None


class FamilyAntiFatigueService:
    """Cross-staff family messaging fatique check with daily caps."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._sent: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    def record(
        self,
        actor: ActorContext,
        *,
        family_id: str,
        channel: str,
        now: Optional[datetime] = None,
        staff_id: Optional[str] = None,
    ) -> dict[str, Any]:
        ts = _aware(now, self._clock)
        if actor.actor_type not in ("staff", "service"):
            raise CoordinationError("recording a family message requires staff or service", code="AUTHORIZATION_DENIED")
        if not family_id.strip() or not channel.strip():
            raise CoordinationError("family_id and channel are required", code="INVALID_INPUT")
        key = (actor.group_id, actor.school_id, family_id.strip())
        self._sent.setdefault(key, []).append(
            {
                "sent_at": ts.isoformat(),
                "channel": channel.strip(),
                "staff_id": staff_id or actor.actor_id,
            }
        )
        return {"recorded": True, "family_id": family_id.strip(), "channel": channel.strip()}

    def view(
        self,
        actor: ActorContext,
        *,
        family_id: str,
        day: Optional[datetime] = None,
        daily_limit: int = 2,
    ) -> dict[str, Any]:
        if actor.actor_type != "staff":
            raise CoordinationError("family fatique view requires staff", code="AUTHORIZATION_DENIED")
        ts = _aware(day, self._clock)
        target_date = ts.date().isoformat()
        key = (actor.group_id, actor.school_id, family_id.strip())
        items = [
            item
            for item in self._sent.get(key, [])
            if datetime.fromisoformat(item["sent_at"]).date().isoformat() == target_date
        ]
        by_channel: dict[str, int] = {}
        by_staff: dict[str, int] = {}
        for item in items:
            by_channel[item["channel"]] = by_channel.get(item["channel"], 0) + 1
            by_staff[item["staff_id"]] = by_staff.get(item["staff_id"], 0) + 1
        return {
            "family_id": family_id.strip(),
            "date": target_date,
            "total_today": len(items),
            "by_channel": by_channel,
            "by_staff": by_staff,
            "daily_limit": daily_limit,
            "at_risk": len(items) >= daily_limit,
        }

    def should_hold(
        self,
        actor: ActorContext,
        *,
        family_id: str,
        now: Optional[datetime] = None,
        daily_limit: int = 2,
    ) -> dict[str, Any]:
        view = self.view(actor, family_id=family_id, day=now, daily_limit=daily_limit)
        if view["at_risk"]:
            return {
                "hold": True,
                "reason": "family has reached the daily message limit across staff",
                "total_today": view["total_today"],
            }
        return {"hold": False, "reason": "", "total_today": view["total_today"]}


@dataclass(frozen=True)
class ServiceIdentityRecord:
    service_actor_id: str
    owner_id: str
    scopes: tuple[str, ...]
    active: bool
    last_reviewed_at: Optional[str]
    review_due_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "service_actor_id": self.service_actor_id,
            "owner_id": self.owner_id,
            "scopes": list(self.scopes),
            "active": self.active,
            "last_reviewed_at": self.last_reviewed_at,
            "review_due_at": self.review_due_at,
        }


class ServiceIdentityReviewService:
    """Periodic review ledger for service identities and their owners."""

    def __init__(self, *, graph: OrgGraphService, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._graph = graph
        self._audit = audit
        self._clock = clock
        self._records: dict[tuple[str, str, str], ServiceIdentityRecord] = {}

    def register(
        self,
        actor: ActorContext,
        *,
        service_actor_id: str,
        owner_id: str,
        scopes: Sequence[str],
        review_days: int = 90,
        now: Optional[datetime] = None,
    ) -> ServiceIdentityRecord:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP, "it_admin", "dpo"):
            raise CoordinationError("service identity registration requires admin", code="AUTHORIZATION_DENIED")
        owner = self._graph.get_staff(actor, owner_id)
        if not owner.active:
            raise CoordinationError("service identity owner must be active", code="INVALID_INPUT")
        if not 1 <= review_days <= 365:
            raise CoordinationError("review_days must be between 1 and 365", code="INVALID_INPUT")
        normalized = tuple(sorted(set(str(s).strip() for s in scopes if str(s).strip())))
        if not normalized:
            raise CoordinationError("service identity needs scopes", code="INVALID_INPUT")
        record = ServiceIdentityRecord(
            service_actor_id=service_actor_id.strip(),
            owner_id=owner_id,
            scopes=normalized,
            active=True,
            last_reviewed_at=ts.isoformat(),
            review_due_at=(ts + timedelta(days=review_days)).isoformat(),
        )
        self._records[(actor.group_id, actor.school_id, record.service_actor_id)] = record
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.service_identity_registered",
            subject_id=record.service_actor_id,
            payload={"owner_id": owner_id, "scopes": list(normalized)},
            occurred_at=ts,
        )
        return record

    def review(
        self,
        actor: ActorContext,
        *,
        service_actor_id: str,
        confirm_active: bool,
        review_days: int = 90,
        now: Optional[datetime] = None,
    ) -> ServiceIdentityRecord:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role(*_LEADERSHIP, "it_admin", "dpo"):
            raise CoordinationError("service identity review requires admin", code="AUTHORIZATION_DENIED")
        key = (actor.group_id, actor.school_id, service_actor_id)
        record = self._records.get(key)
        if record is None:
            raise CoordinationError("service identity not found", code="NOT_FOUND")
        updated = replace(
            record,
            active=bool(confirm_active),
            last_reviewed_at=ts.isoformat(),
            review_due_at=(ts + timedelta(days=review_days)).isoformat(),
        )
        self._records[key] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="coordination.service_identity_reviewed",
            subject_id=service_actor_id,
            payload={"confirm_active": bool(confirm_active)},
            occurred_at=ts,
        )
        return updated

    def due_for_review(self, actor: ActorContext, *, now: Optional[datetime] = None) -> tuple[ServiceIdentityRecord, ...]:
        ts = _aware(now, self._clock)
        return tuple(
            record
            for (gid, sid, _id), record in sorted(self._records.items())
            if gid == actor.group_id
            and sid == actor.school_id
            and record.active
            and datetime.fromisoformat(record.review_due_at) <= ts
        )
