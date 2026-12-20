"""Approved memory-erasure outbox handler.

Runs only through the Gate outbox after the dual-approval ``data_deletion``
action approved. ``MemoryForgetHandler`` never deletes directly from a route;
it erases the subject from the tenant memory stores and knowledge graph,
creates a deletion receipt, and persists the deleted state when a durable store
is attached.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from alan_platform.tenancy import ActorContext
from domain_engines.memory.graph import SchoolKnowledgeGraph
from domain_engines.memory.service import MemoryService
from gate.outbox import GuardedHandler

_FORBIDDEN_PREFIXES = ("student:", "student_", "syn-stu", "policy:", "evidence:")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _required_text(payload: Mapping[str, Any], name: str) -> str:
    value = str(payload.get(name) or "").strip()
    if not value:
        raise ValueError(f"approved memory erasure is missing {name}")
    return value


class MemoryForgetHandler(GuardedHandler):
    """Erase one subject from memory and the knowledge graph after approval."""

    def __init__(
        self,
        *,
        name: str = "data_deletion",
        memory: MemoryService,
        graph: SchoolKnowledgeGraph,
        store: Optional[Any] = None,
        ensure_loaded: Optional[Callable[[ActorContext], None]] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.name = name
        self._memory = memory
        self._graph = graph
        self._store = store
        self._ensure_loaded = ensure_loaded
        self._clock = clock

    def _actor_from_payload(self, payload: Mapping[str, Any]) -> ActorContext:
        group_id = _required_text(payload, "group_id")
        school_id = _required_text(payload, "school_id")
        requested_by = _required_text(payload, "requested_by")
        raw_roles = payload.get("requested_by_roles")
        roles = tuple(str(role) for role in raw_roles) if isinstance(raw_roles, (list, tuple)) else ()
        if not roles:
            raise ValueError("approved memory erasure is missing requested_by_roles")
        raw_scopes = payload.get("requested_by_scopes")
        scopes = (
            tuple(str(scope) for scope in raw_scopes)
            if isinstance(raw_scopes, (list, tuple))
            else ()
        )
        if not scopes:
            scopes = (f"school:{school_id}",)
        return ActorContext(
            actor_id=requested_by,
            actor_type="staff",
            role_ids=roles,
            group_id=group_id,
            school_id=school_id,
            scopes=scopes,
            session_id="gate:memory_forget",
        )

    def _preview(self, actor: ActorContext, subject_ref: str) -> dict[str, int]:
        entries = self._memory.export_state(actor)["entries"]
        matching = 0
        for entry in entries:
            if subject_ref in (
                entry.get("subject_ref"),
                entry.get("subject"),
                entry.get("owner_actor_id"),
            ):
                matching += 1
        graph = self._graph.export_state(actor)
        nodes = sum(
            1
            for node in graph["nodes"]
            if node.get("node_id") == subject_ref
            or subject_ref
            in {
                str(value)
                for value in dict(node.get("properties") or {}).values()
                if isinstance(value, str)
            }
        )
        return {"matching_entries": matching, "matching_graph_nodes": nodes}

    def _run(self, payload: Mapping[str, Any], *, dry_run: bool) -> Any:
        if str(payload.get("operation") or "") != "memory_forget":
            raise ValueError("data_deletion handler requires operation memory_forget")
        subject_ref = _required_text(payload, "subject_ref")
        if subject_ref.lower().startswith(_FORBIDDEN_PREFIXES):
            raise ValueError("this subject cannot be erased through memory forget")
        reason = str(payload.get("reason") or "").strip() or "right_to_erasure"
        actor = self._actor_from_payload(payload)
        if self._ensure_loaded is not None:
            self._ensure_loaded(actor)
        elif self._store is not None:
            self._store.hydrate(actor, self._memory, self._graph)
        if dry_run:
            plan = self._preview(actor, subject_ref)
            return {
                "would_delete": True,
                "subject_ref": subject_ref,
                "handler": self.name,
                **plan,
            }
        receipt = self._memory.erase_subject(
            actor,
            subject_ref,
            reason=reason,
            now=self._clock(),
        )
        if self._store is not None:
            self._store.save(actor, self._memory, self._graph)
        return {
            "deleted": True,
            "subject_ref": subject_ref,
            "receipt": receipt.to_dict(),
            "handler": self.name,
        }
