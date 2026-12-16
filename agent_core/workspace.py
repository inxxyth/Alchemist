"""Ask & Work shared persisted workspace: threads, modes, outputs, sources."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, TenantViolation
from gate.approvals import ApprovalService, ApprovalStatus
from gate.audit import AuditLog


class WorkspaceError(ValueError):
    def __init__(self, message: str, *, code: str = "WORKSPACE_ERROR") -> None:
        super().__init__(message)
        self.code = code


class ThreadMode(str, Enum):
    CHAT_RESEARCH = "chat_research"
    WORK = "work"


ALLOWED_TOOL_KINDS = ("read", "propose")


@dataclass(frozen=True)
class Citation:
    source: str
    revision: str = ""
    effective_date: str = ""
    document_id: str = ""
    clause_id: str = ""
    snapshot_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "revision": self.revision,
            "effective_date": self.effective_date,
            "document_id": self.document_id,
            "clause_id": self.clause_id,
            "snapshot_id": self.snapshot_id,
        }


@dataclass(frozen=True)
class ToolTrace:
    tool_name: str
    kind: str
    status: str = "completed"
    detail: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ALLOWED_TOOL_KINDS:
            raise WorkspaceError(
                f"tool trace kind must be read or propose, got {self.kind!r}",
                code="WRITE_TOOL_FORBIDDEN",
            )

    def to_dict(self) -> dict[str, str]:
        return {
            "tool_name": self.tool_name,
            "kind": self.kind,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Message:
    message_id: str
    role: str
    content: str
    citations: tuple[Citation, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    approval_ids: tuple[str, ...] = ()
    tool_trace: tuple[ToolTrace, ...] = ()
    follow_ups: tuple[str, ...] = ()
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "role": self.role,
            "content": self.content,
            "citations": [c.to_dict() for c in self.citations],
            "evidence_ids": list(self.evidence_ids),
            "approval_ids": list(self.approval_ids),
            "tool_trace": [t.to_dict() for t in self.tool_trace],
            "follow_ups": list(self.follow_ups),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class Output:
    output_id: str
    title: str
    kind: str
    evidence_ids: tuple[str, ...] = ()
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_id": self.output_id,
            "title": self.title,
            "kind": self.kind,
            "evidence_ids": list(self.evidence_ids),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class Source:
    source_id: str
    kind: str
    ref: str
    title: str
    as_of: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "ref": self.ref,
            "title": self.title,
            "as_of": self.as_of,
        }


@dataclass(frozen=True)
class Thread:
    thread_id: str
    group_id: str
    school_id: str
    owner_actor_id: str
    mode: ThreadMode
    title: str
    project_id: Optional[str]
    messages: tuple[Message, ...]
    outputs: tuple[Output, ...]
    sources: tuple[Source, ...]
    approval_ids: tuple[str, ...]
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "owner_actor_id": self.owner_actor_id,
            "mode": self.mode.value,
            "title": self.title,
            "project_id": self.project_id,
            "messages": [m.to_dict() for m in self.messages],
            "outputs": [o.to_dict() for o in self.outputs],
            "sources": [s.to_dict() for s in self.sources],
            "approval_ids": list(self.approval_ids),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ThreadStore:
    """Shared persisted thread store for Chat/Research and Work modes."""

    def __init__(self) -> None:
        self._threads: dict[str, Thread] = {}
        self._counter = 0

    def next_id(self) -> str:
        self._counter += 1
        return f"thr_{self._counter:06d}"

    def put(self, thread: Thread) -> Thread:
        self._threads[thread.thread_id] = thread
        return thread

    def get(self, thread_id: str) -> Optional[Thread]:
        return self._threads.get(thread_id)

    def all(self) -> tuple[Thread, ...]:
        return tuple(self._threads[k] for k in sorted(self._threads))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkspaceService:
    def __init__(
        self,
        *,
        store: Optional[ThreadStore] = None,
        approvals: Optional[ApprovalService] = None,
        audit: Optional[AuditLog] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.store = store or ThreadStore()
        self._approvals = approvals
        self._audit = audit
        self._clock = clock
        self._message_counter: dict[str, int] = {}
        self._output_counter: dict[str, int] = {}
        self._source_counter: dict[str, int] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise WorkspaceError("workspace clock must be timezone-aware")
        return ts

    def _load(self, actor: ActorContext, thread_id: str) -> Thread:
        thread = self.store.get(thread_id)
        if thread is None:
            raise WorkspaceError(f"thread not found: {thread_id}", code="NOT_FOUND")
        if thread.group_id != actor.group_id or thread.school_id != actor.school_id:
            if self._audit is not None:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="tenant.cross_denied",
                    subject_id=thread_id,
                    payload={"operation": "workspace"},
                )
            raise TenantViolation("cross-tenant workspace access denied")
        if thread.owner_actor_id != actor.actor_id:
            raise WorkspaceError(
                "workspace thread belongs to another actor", code="ACL_DENIED"
            )
        return thread

    def start_thread(
        self,
        actor: ActorContext,
        *,
        mode: ThreadMode | str,
        title: str,
        project_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Thread:
        if actor.actor_type not in ("staff", "service"):
            raise WorkspaceError(
                "only staff or service identities can open threads",
                code="AUTHORIZATION_DENIED",
            )
        ts = self._now(now)
        mode_enum = ThreadMode(mode)
        thread_id = self.store.next_id()
        thread = Thread(
            thread_id=thread_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            owner_actor_id=actor.actor_id,
            mode=mode_enum,
            title=title.strip() or "Untitled thread",
            project_id=project_id,
            messages=(),
            outputs=(),
            sources=(),
            approval_ids=(),
            created_at=ts.isoformat(),
            updated_at=ts.isoformat(),
        )
        self.store.put(thread)
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="thread.created",
                subject_id=thread_id,
                payload={"mode": mode_enum.value},
                occurred_at=ts,
            )
        return thread

    def get_thread(self, actor: ActorContext, thread_id: str) -> Thread:
        return self._load(actor, thread_id)

    def list_threads(
        self,
        actor: ActorContext,
        *,
        mode: Optional[ThreadMode | str] = None,
    ) -> tuple[Thread, ...]:
        mode_filter = ThreadMode(mode) if mode is not None else None
        out = []
        for thread in self.store.all():
            if (
                thread.group_id != actor.group_id
                or thread.school_id != actor.school_id
                or thread.owner_actor_id != actor.actor_id
            ):
                continue
            if mode_filter is not None and thread.mode is not mode_filter:
                continue
            out.append(thread)
        return tuple(out)

    def _check_citations(self, citations: Sequence[Mapping[str, Any]]) -> tuple[Citation, ...]:
        out: list[Citation] = []
        for item in citations:
            if not isinstance(item, Mapping) or not str(item.get("source", "")).strip():
                raise WorkspaceError(
                    "citation requires a non-empty source", code="INVALID_CITATION"
                )
            out.append(
                Citation(
                    source=str(item["source"]),
                    revision=str(item.get("revision", "")),
                    effective_date=str(item.get("effective_date", "")),
                    document_id=str(item.get("document_id", "")),
                    clause_id=str(item.get("clause_id", "")),
                    snapshot_id=str(item.get("snapshot_id", "")),
                )
            )
        return tuple(out)

    def _check_tool_trace(
        self, tool_trace: Sequence[Mapping[str, Any] | ToolTrace]
    ) -> tuple[ToolTrace, ...]:
        out: list[ToolTrace] = []
        for item in tool_trace:
            if isinstance(item, ToolTrace):
                out.append(item)
                continue
            if not isinstance(item, Mapping):
                raise WorkspaceError("tool trace must be a mapping")
            kind = str(item.get("kind", ""))
            if kind not in ALLOWED_TOOL_KINDS:
                raise WorkspaceError(
                    f"tool trace kind must be read or propose, got {kind!r}",
                    code="WRITE_TOOL_FORBIDDEN",
                )
            out.append(
                ToolTrace(
                    tool_name=str(item.get("tool_name", "")),
                    kind=kind,
                    status=str(item.get("status", "completed")),
                    detail=str(item.get("detail", "")),
                )
            )
        return tuple(out)

    def append_message(
        self,
        actor: ActorContext,
        thread_id: str,
        *,
        role: str,
        content: str,
        citations: Sequence[Mapping[str, Any]] = (),
        evidence_ids: Sequence[str] = (),
        approval_ids: Sequence[str] = (),
        tool_trace: Sequence[Mapping[str, Any] | ToolTrace] = (),
        follow_ups: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Thread:
        if role not in ("user", "assistant", "system"):
            raise WorkspaceError(f"unknown message role: {role!r}")
        ts = self._now(now)
        thread = self._load(actor, thread_id)
        parsed_citations = self._check_citations(citations)
        parsed_trace = self._check_tool_trace(tool_trace)
        checked_approvals: list[str] = []
        for approval_id in approval_ids:
            if self._approvals is not None:
                approval = self._approvals.get(actor, approval_id)
                if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
                    raise WorkspaceError(
                        "approval card must reference a pending approval",
                        code="INVALID_APPROVAL_CARD",
                    )
            checked_approvals.append(approval_id)
        count = self._message_counter.get(thread_id, 0) + 1
        self._message_counter[thread_id] = count
        message = Message(
            message_id=f"msg_{count:06d}",
            role=role,
            content=content,
            citations=parsed_citations,
            evidence_ids=tuple(evidence_ids),
            approval_ids=tuple(checked_approvals),
            tool_trace=parsed_trace,
            follow_ups=tuple(follow_ups),
            created_at=ts.isoformat(),
        )
        updated = replace(
            thread,
            messages=thread.messages + (message,),
            approval_ids=tuple(
                dict.fromkeys(thread.approval_ids + tuple(checked_approvals))
            ),
            updated_at=ts.isoformat(),
        )
        self.store.put(updated)
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="thread.message_appended",
                subject_id=thread_id,
                payload={
                    "message_id": message.message_id,
                    "role": role,
                    "citation_count": len(parsed_citations),
                    "evidence_count": len(evidence_ids),
                    "approval_card_count": len(checked_approvals),
                },
                occurred_at=ts,
            )
        return updated

    def attach_output(
        self,
        actor: ActorContext,
        thread_id: str,
        *,
        title: str,
        kind: str = "artifact",
        evidence_ids: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> Thread:
        ts = self._now(now)
        thread = self._load(actor, thread_id)
        count = self._output_counter.get(thread_id, 0) + 1
        self._output_counter[thread_id] = count
        output = Output(
            output_id=f"out_{count:06d}",
            title=title,
            kind=kind,
            evidence_ids=tuple(evidence_ids),
            created_at=ts.isoformat(),
        )
        updated = replace(
            thread,
            outputs=thread.outputs + (output,),
            updated_at=ts.isoformat(),
        )
        self.store.put(updated)
        return updated

    def add_source(
        self,
        actor: ActorContext,
        thread_id: str,
        *,
        kind: str,
        ref: str,
        title: str,
        as_of: str = "",
        now: Optional[datetime] = None,
    ) -> Thread:
        ts = self._now(now)
        if not ref.strip():
            raise WorkspaceError("source ref is required")
        thread = self._load(actor, thread_id)
        count = self._source_counter.get(thread_id, 0) + 1
        self._source_counter[thread_id] = count
        source = Source(
            source_id=f"src_{count:06d}",
            kind=kind,
            ref=ref,
            title=title,
            as_of=as_of,
        )
        updated = replace(
            thread,
            sources=thread.sources + (source,),
            updated_at=ts.isoformat(),
        )
        self.store.put(updated)
        return updated

    def record_follow_ups(
        self,
        actor: ActorContext,
        thread_id: str,
        message_id: str,
        follow_ups: Sequence[str],
        *,
        now: Optional[datetime] = None,
    ) -> Thread:
        ts = self._now(now)
        thread = self._load(actor, thread_id)
        found = False
        messages: list[Message] = []
        for message in thread.messages:
            if message.message_id == message_id:
                found = True
                messages.append(
                    replace(message, follow_ups=tuple(str(f) for f in follow_ups))
                )
            else:
                messages.append(message)
        if not found:
            raise WorkspaceError("message not found", code="NOT_FOUND")
        updated = replace(
            thread, messages=tuple(messages), updated_at=ts.isoformat()
        )
        self.store.put(updated)
        return updated


def refusal_payload_for_message(
    envelope: Mapping[str, Any],
) -> dict[str, Any]:
    """UI-level refusal payload: message first, code only for data attributes."""
    return {
        "status": envelope.get("status", "refused"),
        "message": envelope.get("message", ""),
        "missing": list(envelope.get("missing", [])),
        "next_steps": list(envelope.get("next_steps", [])),
        "data_refusal_code": envelope.get("code", ""),
    }


def dump_thread(thread: Thread) -> str:
    return json.dumps(thread.to_dict(), sort_keys=True)
