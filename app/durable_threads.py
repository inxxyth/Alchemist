"""PostgreSQL-backed durable Workspace thread/message store (additive 0007)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import psycopg
from psycopg.types.json import Jsonb

from agent_core.workspace import (
    Citation,
    Message,
    Output,
    Source,
    Thread,
    ThreadMode,
    ThreadStore,
    ToolTrace,
)
from app.db import tenant_cursor


def _dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: Any) -> str:
    return _dt(value).isoformat()


class PgThreadStore(ThreadStore):
    """Durable store used when MSOE_DURABLE_THREADS=on and Postgres configured."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection[Any]]:
        conn = psycopg.connect(self._dsn, connect_timeout=5)
        try:
            yield conn
        finally:
            conn.close()

    def next_id(self) -> str:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT nextval('ent_thread_id_seq')")
                value = int(cur.fetchone()[0])
            conn.commit()
        return f"thr_{value:06d}"

    @staticmethod
    def _thread(row: Any, messages: tuple[Message, ...]) -> Thread:
        outputs = tuple(
            Output(
                output_id=str(item.get("output_id", "")),
                title=str(item.get("title", "")),
                kind=str(item.get("kind", "artifact")),
                evidence_ids=tuple(str(x) for x in item.get("evidence_ids", ())),
                created_at=str(item.get("created_at", "")),
            )
            for item in (row[6] or [])
        )
        sources = tuple(
            Source(
                source_id=str(item.get("source_id", "")),
                kind=str(item.get("kind", "")),
                ref=str(item.get("ref", "")),
                title=str(item.get("title", "")),
                as_of=str(item.get("as_of", "")),
            )
            for item in (row[7] or [])
        )
        return Thread(
            thread_id=str(row[0]),
            group_id=str(row[1]),
            school_id=str(row[2]),
            owner_actor_id=str(row[3]),
            mode=ThreadMode(str(row[4])),
            title=str(row[5]),
            project_id=row[8],
            messages=messages,
            outputs=outputs,
            sources=sources,
            approval_ids=tuple(str(x) for x in (row[9] or [])),
            created_at=_iso(row[10]),
            updated_at=_iso(row[11]),
        )

    def _load(self, conn: psycopg.Connection[Any], thread_id: str) -> Thread | None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT thread_id, group_id, school_id, owner_actor_id, mode, title, "
                "outputs, sources, project_id, approval_ids, created_at, updated_at "
                "FROM ent_conversation_thread WHERE thread_id = %s",
                (thread_id,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                "SELECT message_id, role, content, citations, evidence_ids, approval_ids, "
                "tool_trace, follow_ups, created_at FROM ent_conversation_message "
                "WHERE group_id = %s AND school_id = %s AND thread_id = %s "
                "ORDER BY sequence",
                (row[1], row[2], row[0]),
            )
            messages = []
            for m in cur.fetchall():
                citations = tuple(
                    Citation(
                        source=str(c.get("source", "")),
                        revision=str(c.get("revision", "")),
                        effective_date=str(c.get("effective_date", "")),
                        document_id=str(c.get("document_id", "")),
                        clause_id=str(c.get("clause_id", "")),
                        snapshot_id=str(c.get("snapshot_id", "")),
                    )
                    for c in (m[3] or [])
                )
                trace = tuple(
                    ToolTrace(
                        tool_name=str(t.get("tool_name", "")),
                        kind=str(t.get("kind", "read")),
                        status=str(t.get("status", "completed")),
                        detail=str(t.get("detail", "")),
                    )
                    for t in (m[6] or [])
                )
                messages.append(
                    Message(
                        message_id=str(m[0]),
                        role=str(m[1]),
                        content=str(m[2]),
                        citations=citations,
                        evidence_ids=tuple(str(x) for x in (m[4] or [])),
                        approval_ids=tuple(str(x) for x in (m[5] or [])),
                        tool_trace=trace,
                        follow_ups=tuple(str(x) for x in (m[7] or [])),
                        created_at=_iso(m[8]),
                    )
                )
        return self._thread(row, tuple(messages))

    def get(self, thread_id: str) -> Thread | None:
        with self._conn() as conn:
            return self._load(conn, thread_id)

    def all(self) -> tuple[Thread, ...]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT thread_id FROM ent_conversation_thread ORDER BY thread_id")
                ids = [row[0] for row in cur.fetchall()]
            return tuple(t for t in (self._load(conn, tid) for tid in ids) if t is not None)

    def put(self, thread: Thread) -> Thread:
        with self._conn() as conn:
            with tenant_cursor(conn, thread.group_id, thread.school_id) as cur:
                cur.execute(
                    "INSERT INTO ent_conversation_thread (thread_id, group_id, school_id, "
                    "owner_actor_id, mode, title, project_id, outputs, sources, approval_ids, "
                    "created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (group_id, school_id, thread_id) DO UPDATE SET "
                    "title = EXCLUDED.title, project_id = EXCLUDED.project_id, "
                    "outputs = EXCLUDED.outputs, sources = EXCLUDED.sources, "
                    "approval_ids = EXCLUDED.approval_ids, updated_at = EXCLUDED.updated_at",
                    (
                        thread.thread_id,
                        thread.group_id,
                        thread.school_id,
                        thread.owner_actor_id,
                        thread.mode.value,
                        thread.title,
                        thread.project_id,
                        Jsonb([o.to_dict() for o in thread.outputs]),
                        Jsonb([s.to_dict() for s in thread.sources]),
                        Jsonb(list(thread.approval_ids)),
                        _dt(thread.created_at),
                        _dt(thread.updated_at),
                    ),
                )
                for sequence, message in enumerate(thread.messages, start=1):
                    cur.execute(
                        "INSERT INTO ent_conversation_message (group_id, school_id, thread_id, "
                        "message_id, sequence, role, content, citations, evidence_ids, "
                        "approval_ids, tool_trace, follow_ups, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT (group_id, school_id, thread_id, message_id) DO UPDATE SET "
                        "sequence = EXCLUDED.sequence, content = EXCLUDED.content, "
                        "citations = EXCLUDED.citations, evidence_ids = EXCLUDED.evidence_ids, "
                        "approval_ids = EXCLUDED.approval_ids, tool_trace = EXCLUDED.tool_trace, "
                        "follow_ups = EXCLUDED.follow_ups",
                        (
                            thread.group_id,
                            thread.school_id,
                            thread.thread_id,
                            message.message_id,
                            sequence,
                            message.role,
                            message.content,
                            Jsonb([c.to_dict() for c in message.citations]),
                            Jsonb(list(message.evidence_ids)),
                            Jsonb(list(message.approval_ids)),
                            Jsonb([t.to_dict() for t in message.tool_trace]),
                            Jsonb(list(message.follow_ups)),
                            _dt(message.created_at),
                        ),
                    )
            conn.commit()
        return thread
