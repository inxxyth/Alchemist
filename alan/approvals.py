"""M1 — the human's rejection, and the human's re-stage (Day 3).

Two jobs, both narrow:

1. **Remember why.** When a named human rejects a staged action, the note they
   typed is persisted on the approval row and mirrored into ``agent_memory`` as
   a ``workflow`` memory chip. The chip lets a later operator see the human's
   reason without reading an audit blob, and it is the context a re-stage
   carries forward.

2. **Re-stage, on a human click.** A rejected action can be staged again as a
   *new* ``PENDING_HUMAN_APPROVAL`` row. That is the entire effect: no
   execution, no send, no approve. The old row stays readable as history.

Everything here is read-only apart from one approval insert (done by the
caller's store) and the chip upsert. Nothing in this module calls a transport,
runs an approval or writes school data.

What the chip must never hold: a student name, a guardian contact, a grade, a
clinic detail or a secret. The note is PII-scrubbed before it is stored, and
the chip's value carries only the action, its id, the reason and the timestamp.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import psycopg2
import psycopg2.extras

import pii_guard

from .ddl import PG_CONFIG

PG_CONNECT_TIMEOUT = 5

MEMORY_SCOPE = "workflow"
MEMORY_SOURCE = "explicit"
MEMORY_CONFIDENCE = 1.0
#: A rejection reason is a sentence, not a transcript. It is also the only
#: free text this module stores, so the ceiling is deliberately small.
MAX_NOTE_CHARS = 500
MAX_CHIP_KEY_CHARS = 128
DEFAULT_REJECTION_NOTE = "Rejected by human reviewer."

#: The payload marker that links a re-staged row back to the action it came
#: from. It is inside ``payload`` so no new column (and no new table) is needed.
RESTAGE_MARKER = "restaged_from"


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------

def scrub_note(note: Any, *, school_id: str = "default",
               actor: str = "system", limit: int = MAX_NOTE_CHARS) -> str:
    """PII-scrub and normalise the human's note.

    A rejection note is free text typed by a human, so it can name a child or
    paste a phone number. ``strip_pii_for_broadcast`` is the same guard the
    outbound paths use: it removes phones, Emirates IDs, e-mails and known
    student names, and it audits a redaction when it changes anything. An
    empty note becomes the fixed default sentence rather than NULL, so the
    approval row and the chip always say something.
    """
    raw = " ".join(str(note or "").split())
    result = pii_guard.strip_pii_for_broadcast(
        raw,
        school_id=str(school_id or "default")[:64],
        actor=str(actor or "system"),
    )
    cleaned = str(result.get("sanitized_text") or "").strip()[:limit]
    return cleaned or DEFAULT_REJECTION_NOTE


def chip_key(action: str) -> str:
    """The workflow memory key for one action type."""
    return f"rejection:{str(action or 'UNKNOWN')}"[:MAX_CHIP_KEY_CHARS]


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# The rejection chip
# ---------------------------------------------------------------------------

def store_rejection_chip(*, school_id: str, actor: str, action: str,
                         action_id: str, note: str,
                         rejected_at: str | None = None) -> dict[str, Any]:
    """Upsert the ``workflow`` memory chip for a rejection.

    One chip per ``(school, actor, action)``: the newest rejection wins, so the
    approval inbox never shows a stale reason. The value is data only — no
    student fact is copied out of the staged payload.
    """
    value = {
        "action": str(action or ""),
        "action_id": str(action_id or ""),
        "note": scrub_note(note),
        "rejected_at": rejected_at or _now(),
    }
    key = chip_key(action)
    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO agent_memory
                    (school_id, actor, scope, key, value, source, confidence)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (school_id, actor, scope, key) DO UPDATE
                   SET value = EXCLUDED.value,
                       source = EXCLUDED.source,
                       confidence = EXCLUDED.confidence,
                       updated_at = NOW()
                RETURNING *
                """,
                (school_id, actor, MEMORY_SCOPE, key,
                 psycopg2.extras.Json(value), MEMORY_SOURCE, MEMORY_CONFIDENCE),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rejection_chip(school_id: str, action: str) -> Optional[dict[str, Any]]:
    """The newest chip for an action type, or ``None`` when nothing was rejected."""
    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT memory_id, school_id, actor, scope, key, value, source,
                       confidence, created_at, updated_at
                  FROM agent_memory
                 WHERE school_id = %s AND scope = %s AND key = %s
                 ORDER BY updated_at DESC, memory_id DESC
                 LIMIT 1
                """,
                (school_id, MEMORY_SCOPE, chip_key(action)),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def rejection_block(record: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """The read-only ``rejection`` block returned on an approval detail.

    The reason on the row is authoritative; the chip adds provenance (who
    rejected it, when the memory was written). A pending or approved action
    returns ``None`` so the inbox never shows a rejection that did not happen.
    """
    if str(record.get("status") or "") != "REJECTED":
        return None
    school_id = str(record.get("school_id") or "default")
    action = str(record.get("action") or "")
    chip = rejection_chip(school_id, action)
    row_note = record.get("rejection_reason")
    chip_value = (chip or {}).get("value") or {}
    note = str(row_note or chip_value.get("note") or DEFAULT_REJECTION_NOTE)
    block: dict[str, Any] = {
        "action_id": record.get("action_id"),
        "action": action,
        "note": scrub_note(note, school_id=school_id),
        "rejected_at": _iso(record.get("resolved_at"))
                        or chip_value.get("rejected_at"),
        "memory": None,
    }
    if chip is not None:
        block["memory"] = {
            "memory_id": chip.get("memory_id"),
            "scope": chip.get("scope"),
            "key": chip.get("key"),
            "actor": chip.get("actor"),
            "source": chip.get("source"),
            "confidence": float(chip.get("confidence") or 0),
            "note": scrub_note(chip_value.get("note"), school_id=school_id),
            "action_id": chip_value.get("action_id"),
            "rejected_at": chip_value.get("rejected_at"),
            "created_at": _iso(chip.get("created_at")),
            "updated_at": _iso(chip.get("updated_at")),
        }
    restaged = restage_children(school_id, str(record.get("action_id") or ""))
    block["restaged_as"] = [child["action_id"] for child in restaged]
    return block


# ---------------------------------------------------------------------------
# Re-stage back-reference (read only)
# ---------------------------------------------------------------------------

def restage_children(school_id: str,
                     source_action_id: str) -> list[dict[str, Any]]:
    """Every approval staged from ``source_action_id``, newest first."""
    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT action_id, school_id, action, category, reason, payload,
                       status, created_at, resolved_at, resolution
                  FROM approval_actions
                 WHERE school_id = %s AND payload->>%s = %s
                 ORDER BY created_at DESC, action_id DESC
                """,
                (school_id, RESTAGE_MARKER, source_action_id),
            )
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


__all__ = [
    "DEFAULT_REJECTION_NOTE",
    "MAX_NOTE_CHARS",
    "MEMORY_CONFIDENCE",
    "MEMORY_SCOPE",
    "MEMORY_SOURCE",
    "RESTAGE_MARKER",
    "chip_key",
    "rejection_block",
    "rejection_chip",
    "restage_children",
    "scrub_note",
    "store_rejection_chip",
]
