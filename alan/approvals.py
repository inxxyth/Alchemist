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
import rbac_domains

from db_config import pg_connect, system_connect
from tenant_context import school_scoped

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

@school_scoped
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
    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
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


@school_scoped
def rejection_chip(school_id: str, action: str,
                   action_id: str | None = None) -> Optional[dict[str, Any]]:
    """The chip for one rejection, or ``None`` when none was written.

    The chip key is per action *type* (``rejection:<action>``), so there is at
    most one chip per type and the newest rejection wins. When ``action_id`` is
    given the chip must describe that exact action: an older rejection must
    never be explained with a newer reviewer's words. Pass ``None`` only to ask
    "was this action type ever rejected?".
    """
    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if action_id is None:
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
            else:
                cur.execute(
                    """
                    SELECT memory_id, school_id, actor, scope, key, value, source,
                           confidence, created_at, updated_at
                      FROM agent_memory
                     WHERE school_id = %s AND scope = %s AND key = %s
                       AND value->>'action_id' = %s
                     ORDER BY updated_at DESC, memory_id DESC
                     LIMIT 1
                    """,
                    (school_id, MEMORY_SCOPE, chip_key(action), action_id),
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
    action_id = str(record.get("action_id") or "")
    # Only the chip that describes *this* action may speak for it.
    chip = rejection_chip(school_id, action, action_id=action_id)
    row_note = record.get("rejection_reason")
    chip_value = (chip or {}).get("value") or {}
    # The row is authoritative. A legacy row with no persisted reason is
    # reported as the fixed default, never as a newer rejection's note.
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
# Recently rejected actions (read only)
# ---------------------------------------------------------------------------

@school_scoped
def rejected_actions(school_id: str, limit: int = 10) -> list[dict[str, Any]]:
    """The most recently rejected actions, each with its rejection block.

    The approval inbox lists only pending work, so this is how an operator
    comes back to a rejection they want to re-stage. Read-only: it selects
    rows and never changes one.
    """
    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT action_id, school_id, action, category, reason, payload,
                       status, created_at, resolved_at, resolution,
                       executed_result, rejection_reason, domain, created_by
                  FROM approval_actions
                 WHERE school_id = %s AND status = 'REJECTED'
                 ORDER BY resolved_at DESC NULLS LAST, action_id DESC
                 LIMIT %s
                """,
                (school_id, max(1, min(int(limit), 50))),
            )
            rows = [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()
    return [{**row, "rejection": rejection_block(row)} for row in rows]


# ---------------------------------------------------------------------------
# Re-stage bookkeeping (reads only — the insert belongs to ApprovalStore)
# ---------------------------------------------------------------------------

@school_scoped
def restage_children(school_id: str,
                     source_action_id: str) -> list[dict[str, Any]]:
    """Every approval staged from ``source_action_id``, newest first."""
    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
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


@school_scoped
def active_restage(school_id: str,
                   source_action_id: str) -> Optional[dict[str, Any]]:
    """The pending re-stage for this action, if one is already waiting.

    Used for idempotency: a second click returns the same row instead of
    staging a duplicate.
    """
    for child in restage_children(school_id, source_action_id):
        if str(child.get("status")) == "PENDING_HUMAN_APPROVAL":
            return child
    return None


@school_scoped
def stage_restage(*, school_id: str, source_action_id: str, source: Mapping[str, Any],
                  note: str, actor: str) -> tuple[dict[str, Any], bool]:
    """Stage a rejected action again as a new pending row.

    Returns ``(row, created)``. ``created=False`` means a pending re-stage for
    this source already existed and is returned unchanged — a double click
    cannot double the queue.

    The idempotency check and the insert share one transaction guarded by a
    transaction-scoped advisory lock, so two concurrent clicks serialise
    instead of racing. The id comes from the same ``approval_actions_seq`` the
    normal staging path uses, so a re-stage can never collide with a staged id.

    This is a queue row and nothing else: no execution, no send, no approval.
    """
    payload = {**(source.get("payload") or {})}
    # Tenant comes from the stored record, never from a request body.
    payload["school_id"] = school_id
    payload[RESTAGE_MARKER] = source_action_id
    payload["restage_note"] = note
    payload["restaged_by"] = actor
    payload["restaged_at"] = _now()
    original_reason = str(source.get("reason") or "Re-staged by a human reviewer.")
    reason = f"Re-staged from {source_action_id}: {original_reason}"[:2000]
    category = str(source.get("category") or "WRITE")
    action = str(source.get("action") or "")
    lock_key = f"restage:{school_id}:{source_action_id}"

    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (lock_key,))
            cur.execute(
                """
                SELECT * FROM approval_actions
                 WHERE school_id = %s AND payload->>%s = %s
                   AND status = 'PENDING_HUMAN_APPROVAL'
                 ORDER BY created_at DESC, action_id DESC
                 LIMIT 1
                """,
                (school_id, RESTAGE_MARKER, source_action_id),
            )
            existing = cur.fetchone()
            if existing is not None:
                return dict(existing), False
            cur.execute("SELECT nextval('approval_actions_seq') AS seq")
            new_id = f"ACT-{int(cur.fetchone()['seq']):05d}"
            restaged_domain = rbac_domains.resolve_domain(action, payload)
            cur.execute(
                """
                INSERT INTO approval_actions
                    (action_id, school_id, action, category, reason, payload,
                     domain, created_by)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                RETURNING *
                """,
                (new_id, school_id, action, category, reason,
                 psycopg2.extras.Json(payload), restaged_domain,
                 str(actor or "")[:128] or None),
            )
            created = dict(cur.fetchone())
        conn.commit()
        return created, True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Read-only reconciler
# ---------------------------------------------------------------------------

#: Findings are reported, never repaired. A human decides.
MISMATCH_KINDS: tuple[str, ...] = (
    "REJECTED_WITH_OUTBOX",          # a rejection must never reach the outbox
    "PENDING_WITH_SUCCEEDED_OUTBOX", # a pending action already wrote something
    "EXECUTED_WITHOUT_OUTBOX",       # an approved write left no replay-safe row
    "ORPHAN_OUTBOX",                 # an outbox row with no approval
    "DUPLICATE_RESTAGE",             # two pending re-stages of one action
)


@school_scoped
def reconcile(school_id: str) -> dict[str, Any]:
    """Report approval/outbox disagreements for one school.

    Strictly read-only: no update, no delete, no retry. A ``FAILED`` outbox row
    is *not* a mismatch — it is a visible, retryable row, and silently retrying
    or repairing it here would hide the very failure the outbox exists to show.
    """
    findings: list[dict[str, Any]] = []
    conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor() as cur:
            # A rejected action is a human "no". Nothing may have been written.
            cur.execute(
                """
                SELECT a.action_id, a.action, a.status, o.id AS outbox_id,
                       o.status AS outbox_status
                  FROM approval_actions a
                  JOIN action_outbox o ON o.action_id = a.action_id
                 WHERE a.school_id = %s AND a.status = 'REJECTED'
                 ORDER BY a.action_id
                """,
                (school_id,),
            )
            for action_id, action, status, outbox_id, outbox_status in cur.fetchall():
                findings.append({
                    "kind": "REJECTED_WITH_OUTBOX",
                    "action_id": action_id,
                    "action": action,
                    "detail": (f"rejected action has outbox #{outbox_id} "
                               f"({outbox_status})"),
                })

            # A pending action must not already have a successful side effect.
            cur.execute(
                """
                SELECT a.action_id, a.action, o.id AS outbox_id
                  FROM approval_actions a
                  JOIN action_outbox o ON o.action_id = a.action_id
                 WHERE a.school_id = %s
                   AND a.status = 'PENDING_HUMAN_APPROVAL'
                   AND o.status = 'SUCCEEDED'
                 ORDER BY a.action_id
                """,
                (school_id,),
            )
            for action_id, action, outbox_id in cur.fetchall():
                findings.append({
                    "kind": "PENDING_WITH_SUCCEEDED_OUTBOX",
                    "action_id": action_id,
                    "action": action,
                    "detail": (f"pending action already has succeeded outbox "
                               f"#{outbox_id}"),
                })

            # An executed write must have a replay-safe row unless the side
            # effect was explicitly simulated (no external target).
            cur.execute(
                """
                SELECT a.action_id, a.action, a.executed_result
                  FROM approval_actions a
                 WHERE a.school_id = %s AND a.status = 'EXECUTED'
                   AND NOT EXISTS (
                       SELECT 1 FROM action_outbox o
                        WHERE o.action_id = a.action_id
                   )
                 ORDER BY a.action_id
                """,
                (school_id,),
            )
            for action_id, action, result in cur.fetchall():
                if isinstance(result, Mapping) and result.get("simulated"):
                    continue
                findings.append({
                    "kind": "EXECUTED_WITHOUT_OUTBOX",
                    "action_id": action_id,
                    "action": action,
                    "detail": "executed action has no outbox row",
                })

            # An outbox row whose approval does not exist cannot be explained.
            # ``action_outbox`` has no school column, so the row is attributed
            # by the ``school_id`` inside its payload. A row whose payload
            # carries no school cannot be attributed to a tenant and is
            # therefore never shown to one — reporting it here would leak
            # another school's action id.
            #
            # Final wave: this one scan runs on the system connection —
            # approval existence must be judged globally, or an action_id
            # belonging to another tenant would false-positive as orphan
            # under strict RLS (the NOT EXISTS subquery would not see it).
            # The payload filter still confines results to this scoped
            # school; every other reconcile query stays on the runtime
            # connection under @school_scoped.
            sys_conn = system_connect()
            try:
                with sys_conn.cursor() as sys_cur:
                    sys_cur.execute(
                        """
                        SELECT o.id AS outbox_id, o.action_id, o.status,
                               o.last_error, o.dead_letter
                          FROM action_outbox o
                         WHERE o.payload->>'school_id' = %s
                           AND NOT EXISTS (
                               SELECT 1 FROM approval_actions a
                                WHERE a.action_id = o.action_id
                           )
                         ORDER BY o.id
                        """,
                        (school_id,),
                    )
                    orphan_rows = sys_cur.fetchall()
            finally:
                sys_conn.close()
            for outbox_id, action_id, status, last_error, dead_letter in orphan_rows:
                findings.append({
                    "kind": "ORPHAN_OUTBOX",
                    "action_id": action_id,
                    "outbox_id": outbox_id,
                    "detail": (f"outbox #{outbox_id} ({status}"
                               f"{', dead letter' if dead_letter else ''}) has no "
                               "approval row"),
                })

            # Two live re-stages of the same rejection would double the queue.
            cur.execute(
                """
                SELECT payload->>%s AS source_action_id,
                       COUNT(*) AS pending_count,
                       ARRAY_AGG(action_id ORDER BY action_id) AS action_ids
                  FROM approval_actions
                 WHERE school_id = %s
                   AND status = 'PENDING_HUMAN_APPROVAL'
                   AND payload ? %s
                 GROUP BY payload->>%s
                HAVING COUNT(*) > 1
                 ORDER BY source_action_id
                """,
                (RESTAGE_MARKER, school_id, RESTAGE_MARKER, RESTAGE_MARKER),
            )
            for source_action_id, pending_count, action_ids in cur.fetchall():
                findings.append({
                    "kind": "DUPLICATE_RESTAGE",
                    "action_id": source_action_id,
                    "detail": (f"{pending_count} pending re-stages: "
                               + ", ".join(action_ids or [])),
                })

        # Visibility, not a finding: a failed row is expected to stay visible
        # and retryable through POST /api/v1/outbox/{id}/retry.
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) FROM action_outbox
                 WHERE status = 'FAILED'
                   AND action_id IN (
                       SELECT action_id FROM approval_actions WHERE school_id = %s
                   )
                """,
                (school_id,),
            )
            failed_visible = int(cur.fetchone()[0])
    finally:
        conn.close()

    by_kind: dict[str, int] = {kind: 0 for kind in MISMATCH_KINDS}
    for finding in findings:
        by_kind[finding["kind"]] = by_kind.get(finding["kind"], 0) + 1
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "read_only": True,
        "repaired": False,
        "mismatch_count": len(findings),
        "by_kind": by_kind,
        "findings": findings,
        "failed_outbox_visible": failed_visible,
    }


__all__ = [
    "DEFAULT_REJECTION_NOTE",
    "MAX_NOTE_CHARS",
    "MEMORY_CONFIDENCE",
    "MEMORY_SCOPE",
    "MEMORY_SOURCE",
    "MISMATCH_KINDS",
    "RESTAGE_MARKER",
    "active_restage",
    "chip_key",
    "reconcile",
    "rejected_actions",
    "rejection_block",
    "rejection_chip",
    "restage_children",
    "scrub_note",
    "stage_restage",
    "store_rejection_chip",
]
