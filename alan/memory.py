"""ALAN-1 Day 23 — explicit, non-authoritative memory.

The settings drawer stores a small, closed set of preferences.  It is not a
free-text scratchpad and it never holds a student name, parent contact, clinic
detail, grade or secret: only these keys are accepted, and every value is
validated against a closed set.  Anything else is a typed refusal.

Memory is scoped by ``school_id`` + ``actor`` and is always ``scope='user'``.
The agent may read a preference, but safety, evidence and the approval rules
always win; memory is not authoritative school data.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import audit_log

from db_config import pg_connect
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 5

#: The only keys the drawer may write.  A closed schema is deliberate: it makes
#: it impossible to smuggle a student fact or a secret into a preference.
MEMORY_KEYS: dict[str, dict[str, Any]] = {
    "language": {"type": "enum", "values": ("en", "ar")},
    "tone": {"type": "enum", "values": ("formal", "concise", "friendly")},
    "report_format": {"type": "enum", "values": ("docx", "pdf", "xlsx", "pptx")},
    "slides": {"type": "int", "min": 1, "max": 40},
    "voice_locale": {"type": "enum", "values": ("en", "ar")},
}
MAX_KEY_CHARS = 128


class MemoryError(ValueError):
    """A preference key or value is outside the closed schema."""

    code = "MEMORY_INVALID"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def validate_preference(key: Any, value: Any) -> tuple[str, Any]:
    """Return the canonical ``(key, value)`` or raise a typed refusal."""
    clean_key = str(key or "").strip()
    if not clean_key or len(clean_key) > MAX_KEY_CHARS:
        raise MemoryError("A memory key is required and must be short.",
                          code="MEMORY_KEY_REQUIRED")
    spec = MEMORY_KEYS.get(clean_key)
    if spec is None:
        raise MemoryError(
            "Only explicit preferences (language, tone, report_format, slides, "
            "voice_locale) can be remembered.",
            code="MEMORY_KEY_UNSUPPORTED",
        )
    if spec["type"] == "enum":
        clean_value = str(value or "").strip().lower()
        if clean_value not in spec["values"]:
            raise MemoryError(
                f"{clean_key} must be one of: {', '.join(spec['values'])}.",
                code="MEMORY_VALUE_INVALID",
            )
        return clean_key, clean_value
    try:
        numeric = int(value)
    except (TypeError, ValueError) as exc:
        raise MemoryError(f"{clean_key} must be an integer.",
                          code="MEMORY_VALUE_INVALID") from exc
    if numeric < int(spec["min"]) or numeric > int(spec["max"]):
        raise MemoryError(
            f"{clean_key} must be between {spec['min']} and {spec['max']}.",
            code="MEMORY_VALUE_INVALID",
        )
    return clean_key, numeric


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "memory_id": row.get("memory_id"),
        "school_id": row.get("school_id"),
        "actor": row.get("actor"),
        "scope": row.get("scope"),
        "key": row.get("key"),
        "value": row.get("value"),
        "source": row.get("source"),
        "confidence": float(row.get("confidence") or 1.0),
        "created_at": _jsonable(row.get("created_at")),
        "updated_at": _jsonable(row.get("updated_at")),
    }


@school_scoped
def list_memories(school_id: str, actor: str) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT memory_id, school_id, actor, scope, key, value, source, "
                "confidence, created_at, updated_at FROM agent_memory "
                "WHERE school_id=%s AND actor=%s AND scope='user' "
                "ORDER BY key ASC",
                (str(school_id)[:64], str(actor)[:128]),
            )
            return [_record(dict(row)) for row in cur.fetchall()]
    finally:
        conn.close()


@school_scoped
def upsert_memory(school_id: str, actor: str, key: Any,
                  value: Any) -> dict[str, Any]:
    clean_key, clean_value = validate_preference(key, value)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO agent_memory
                    (school_id, actor, scope, key, value, source, confidence)
                VALUES (%s, %s, 'user', %s, %s::jsonb, 'explicit', 1.000)
                ON CONFLICT (school_id, actor, scope, key)
                DO UPDATE SET value=EXCLUDED.value, source='explicit',
                              confidence=1.000, updated_at=NOW()
                RETURNING memory_id, school_id, actor, scope, key, value,
                          source, confidence, created_at, updated_at
                """,
                (str(school_id)[:64], str(actor)[:128], clean_key,
                 json.dumps(clean_value)),
            )
            row = dict(cur.fetchone())
        conn.commit()
    finally:
        conn.close()
    audit_log.record(
        audit_log.EVENT_MEMORY,
        action="memory.set",
        outcome="memory_saved",
        actor=str(actor)[:128],
        school_id=str(school_id)[:64],
        detail={"key": clean_key, "scope": "user"},
    )
    return _record(row)


@school_scoped
def delete_memory(school_id: str, actor: str, key: Any) -> bool:
    clean_key = str(key or "").strip()[:MAX_KEY_CHARS]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM agent_memory WHERE school_id=%s AND actor=%s "
                "AND scope='user' AND key=%s",
                (str(school_id)[:64], str(actor)[:128], clean_key),
            )
            deleted = cur.rowcount > 0
        conn.commit()
    finally:
        conn.close()
    if deleted:
        audit_log.record(
            audit_log.EVENT_MEMORY,
            action="memory.delete",
            outcome="memory_deleted",
            actor=str(actor)[:128],
            school_id=str(school_id)[:64],
            detail={"key": clean_key, "scope": "user"},
        )
    return deleted


@school_scoped
def clear_memories(school_id: str, actor: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM agent_memory WHERE school_id=%s AND actor=%s "
                "AND scope='user'",
                (str(school_id)[:64], str(actor)[:128]),
            )
            deleted = int(cur.rowcount)
        conn.commit()
    finally:
        conn.close()
    audit_log.record(
        audit_log.EVENT_MEMORY,
        action="memory.clear",
        outcome="memory_cleared",
        actor=str(actor)[:128],
        school_id=str(school_id)[:64],
        detail={"scope": "user", "deleted": deleted},
    )
    return deleted


__all__ = [
    "MEMORY_KEYS",
    "MemoryError",
    "clear_memories",
    "delete_memory",
    "list_memories",
    "upsert_memory",
    "validate_preference",
]
