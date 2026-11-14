"""Typed shapes for Alan rows.

Day 1 has no repository layer and no writer.  These dataclasses exist so the
chat spine (Day 2), the artifact service and the reconciler (Day 3) share one
shape, and so a row read with extra columns cannot silently change a caller's
field order.

``from_row`` ignores columns it does not know and never invents a value: a
missing column keeps the dataclass default.  Every model is school-scoped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional


def _row_get(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    return row[key] if key in row else default


@dataclass(frozen=True)
class ChatThread:
    thread_id: str
    school_id: str
    created_by: str
    title: str = "New conversation"
    status: str = "ACTIVE"
    last_message_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "ChatThread":
        return cls(
            thread_id=str(_row_get(row, "thread_id", "")),
            school_id=str(_row_get(row, "school_id", "default")),
            created_by=str(_row_get(row, "created_by", "unknown")),
            title=str(_row_get(row, "title", "New conversation")),
            status=str(_row_get(row, "status", "ACTIVE")),
            last_message_at=_row_get(row, "last_message_at"),
            created_at=_row_get(row, "created_at"),
            updated_at=_row_get(row, "updated_at"),
        )


@dataclass(frozen=True)
class ChatMessage:
    message_id: str
    thread_id: str
    school_id: str
    role: str
    content: str
    run_id: Optional[str] = None
    evidence: tuple[dict[str, Any], ...] = ()
    blocks: tuple[dict[str, Any], ...] = ()
    created_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "ChatMessage":
        raw_evidence = _row_get(row, "evidence", []) or []
        raw_blocks = _row_get(row, "blocks", []) or []
        return cls(
            message_id=str(_row_get(row, "message_id", "")),
            thread_id=str(_row_get(row, "thread_id", "")),
            school_id=str(_row_get(row, "school_id", "default")),
            role=str(_row_get(row, "role", "assistant")),
            content=str(_row_get(row, "content", "")),
            run_id=_row_get(row, "run_id"),
            evidence=tuple(raw_evidence) if isinstance(raw_evidence, list) else (),
            blocks=tuple(raw_blocks) if isinstance(raw_blocks, list) else (),
            created_at=_row_get(row, "created_at"),
        )


@dataclass(frozen=True)
class ChatArtifact:
    artifact_id: str
    school_id: str
    kind: str
    filename: str
    mime_type: str
    bytes: int = 0
    sha256: Optional[str] = None
    thread_id: Optional[str] = None
    run_id: Optional[str] = None
    template_id: Optional[int] = None
    template_version: Optional[int] = None
    spec_hash: Optional[str] = None
    status: str = "READY"
    expires_at: Optional[datetime] = None
    created_by: str = "unknown"
    created_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "ChatArtifact":
        return cls(
            artifact_id=str(_row_get(row, "artifact_id", "")),
            school_id=str(_row_get(row, "school_id", "default")),
            kind=str(_row_get(row, "kind", "")),
            filename=str(_row_get(row, "filename", "")),
            mime_type=str(_row_get(row, "mime_type", "")),
            bytes=int(_row_get(row, "bytes", 0) or 0),
            sha256=_row_get(row, "sha256"),
            thread_id=_row_get(row, "thread_id"),
            run_id=_row_get(row, "run_id"),
            template_id=_row_get(row, "template_id"),
            template_version=_row_get(row, "template_version"),
            spec_hash=_row_get(row, "spec_hash"),
            status=str(_row_get(row, "status", "READY")),
            expires_at=_row_get(row, "expires_at"),
            created_by=str(_row_get(row, "created_by", "unknown")),
            created_at=_row_get(row, "created_at"),
        )


@dataclass(frozen=True)
class MemoryRecord:
    """Non-authoritative preference.  Never student facts, never a secret."""

    school_id: str
    actor: str
    scope: str
    key: str
    value: Mapping[str, Any] = field(default_factory=dict)
    source: str = "explicit"
    confidence: float = 1.0
    memory_id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "MemoryRecord":
        raw_value = _row_get(row, "value", {}) or {}
        return cls(
            school_id=str(_row_get(row, "school_id", "default")),
            actor=str(_row_get(row, "actor", "unknown")),
            scope=str(_row_get(row, "scope", "user")),
            key=str(_row_get(row, "key", "")),
            value=raw_value if isinstance(raw_value, Mapping) else {},
            source=str(_row_get(row, "source", "explicit")),
            confidence=float(_row_get(row, "confidence", 1.0) or 1.0),
            memory_id=_row_get(row, "memory_id"),
            created_at=_row_get(row, "created_at"),
            updated_at=_row_get(row, "updated_at"),
        )


@dataclass(frozen=True)
class VoiceSession:
    voice_id: str
    school_id: str
    provider: str
    mode: str = "push_to_talk"
    status: str = "ACTIVE"
    thread_id: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    transcript: tuple[dict[str, Any], ...] = ()
    consent: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "VoiceSession":
        raw_transcript = _row_get(row, "transcript", []) or []
        raw_consent = _row_get(row, "consent", {}) or {}
        return cls(
            voice_id=str(_row_get(row, "voice_id", "")),
            school_id=str(_row_get(row, "school_id", "default")),
            provider=str(_row_get(row, "provider", "")),
            mode=str(_row_get(row, "mode", "push_to_talk")),
            status=str(_row_get(row, "status", "ACTIVE")),
            thread_id=_row_get(row, "thread_id"),
            started_at=_row_get(row, "started_at"),
            ended_at=_row_get(row, "ended_at"),
            transcript=(
                tuple(raw_transcript) if isinstance(raw_transcript, list) else ()
            ),
            consent=raw_consent if isinstance(raw_consent, Mapping) else {},
        )


__all__ = [
    "ChatArtifact",
    "ChatMessage",
    "ChatThread",
    "MemoryRecord",
    "VoiceSession",
]
