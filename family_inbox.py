"""Family-level unified inbox and multilingual digest (Play #5).

A UAE family with three children can receive the same absence alert from the
SIS, Alef Guardian, Seesaw, SchoolVoice and a WhatsApp group. This module
deduplicates those events by content hash, ranks them by compliance urgency and
renders one sibling-consolidated digest in English, Arabic (RTL), French or
Hindi — while running the same PDPL scrubber and messaging-curfew gate used by
the WhatsApp bridge.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

import audit_log
import curfew_guard
import messaging
import pii_guard

try:
    import psycopg2
except Exception:  # pragma: no cover
    psycopg2 = None

from db_config import pg_connect
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 3

PRIORITIES = (
    "URGENT_COMPLIANCE",
    "ATTENDANCE_ALERT",
    "GRADE_ANOMALY",
    "ROUTINE_DIGEST",
)
PRIORITY_RANK = {priority: index for index, priority in enumerate(PRIORITIES)}

SUPPORTED_LANGUAGES = ("en", "ar", "fr", "hi")
SOURCE_APPS = ("sis", "alef", "seesaw", "schoolvoice", "whatsapp", "clinic", "other")

_FAMILY_DDL = """
ALTER TABLE students ADD COLUMN IF NOT EXISTS family_id VARCHAR(64);
ALTER TABLE students ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(8) NOT NULL DEFAULT 'en';
CREATE INDEX IF NOT EXISTS idx_students_family ON students (school_id, family_id);
UPDATE students
SET family_id = school_id || ':' || regexp_replace(coalesce(parent_phone, ''), '[^0-9]', '', 'g')
WHERE family_id IS NULL
  AND coalesce(parent_phone, '') <> ''
  AND coalesce(parent_phone, '') NOT LIKE '%*%'
  AND length(regexp_replace(coalesce(parent_phone, ''), '[^0-9]', '', 'g')) >= 7;
CREATE TABLE IF NOT EXISTS family_notifications (
    notification_id BIGSERIAL PRIMARY KEY,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    family_id       VARCHAR(64) NOT NULL,
    student_id      BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
    source_app      VARCHAR(32) NOT NULL DEFAULT 'sis',
    priority        VARCHAR(24) NOT NULL DEFAULT 'ROUTINE_DIGEST',
    dedup_hash      VARCHAR(64) NOT NULL,
    title           VARCHAR(255) NOT NULL,
    body            TEXT NOT NULL,
    dispatched      BOOLEAN NOT NULL DEFAULT FALSE,
    release_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT family_notifications_priority_check CHECK (
        priority IN ('URGENT_COMPLIANCE','ATTENDANCE_ALERT','GRADE_ANOMALY','ROUTINE_DIGEST')
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS family_notifications_dedup_uidx ON family_notifications (school_id, family_id, dedup_hash);
CREATE INDEX IF NOT EXISTS idx_family_notifications_inbox ON family_notifications (school_id, family_id, dispatched, created_at DESC);
"""

_family_schema_ready = False


def ensure_family_schema(force: bool = False) -> None:
    global _family_schema_ready
    if _family_schema_ready and not force:
        return
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    # Owner connection (Phase C4): _FAMILY_DDL is boot DDL plus a cross-school
    # family_id backfill; the DML-only runtime role must not run it.
    conn = _connect_owner()
    try:
        with conn.cursor() as cur:
            cur.execute(_FAMILY_DDL)
        conn.commit()
    finally:
        conn.close()
    _family_schema_ready = True


def _connect_owner():
    """Owner connection for DDL only (Phase C4): schema bootstrap (see
    :func:`ensure_family_schema`) must not run as the runtime role."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)


def _connect(school_id: Optional[str] = None):
    """Query connection (Phase C4): runtime role + tenant GUC from
    ``tenant_context`` (``@school_scoped`` on school entry points, else the
    ambient scope). ``school_id`` is passed only where the tenant is resolved
    in-body rather than from a same-named parameter — ``ingest_family_event``
    derives ``sid`` from the event payload — and stamps that tenant via
    ``pg_connect(tenant=...)`` instead of the ambient scope."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT, tenant=school_id)


def _norm_priority(priority: Optional[str]) -> str:
    upper = str(priority or "ROUTINE_DIGEST").strip().upper()
    return upper if upper in PRIORITY_RANK else "ROUTINE_DIGEST"


def priority_rank(priority: str) -> int:
    return PRIORITY_RANK.get(_norm_priority(priority), len(PRIORITY_RANK))


def sort_family_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank URGENT > ATTENDANCE > GRADE > ROUTINE, then newest first."""
    def key(event: dict[str, Any]) -> tuple[int, float]:
        created = event.get("created_at")
        stamp = 0.0
        if isinstance(created, datetime):
            stamp = created.timestamp()
        elif created:
            try:
                stamp = datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
            except ValueError:
                stamp = 0.0
        return (priority_rank(event.get("priority", "ROUTINE_DIGEST")), -stamp)
    return sorted(events or [], key=key)


def _dedup_hash(event: dict[str, Any], family_id: str, school_id: str) -> str:
    explicit = event.get("event_key") or event.get("dedup_hash")
    if explicit:
        raw = f"{school_id}:{family_id}:{explicit}"
    else:
        # Deliberately excludes source_app: the same absence alert arriving
        # from Alef, Seesaw and the SIS must collapse to one family event.
        parts = [
            school_id,
            family_id,
            re.sub(r"\s+", " ", str(event.get("title") or "").strip().lower()),
            re.sub(r"\s+", " ", str(event.get("body") or "").strip().lower()),
            str(event.get("student_id") or ""),
        ]
        raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


@school_scoped
def _family_names(family_id: str, school_id: str) -> tuple[list[str], list[str]]:
    """Return (all sibling names, sibling student ids) for PII allow-listing."""
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT student_id, first_name, last_name FROM students "
                    "WHERE school_id=%s AND family_id=%s",
                    (str(school_id)[:64], str(family_id)[:64]),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        return [], []
    names = [f"{str(a or '').strip()} {str(b or '').strip()}".strip()
             for _sid, a, b in rows]
    ids = [str(sid) for sid, _a, _b in rows]
    return [n for n in names if n], ids


@school_scoped
def family_preferred_language(family_id: str, school_id: str,
                              default: str = "en") -> str:
    """Return the family's preferred digest language, or the default."""
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT preferred_language FROM students "
                    "WHERE school_id=%s AND family_id=%s "
                    "ORDER BY student_id LIMIT 1",
                    (str(school_id)[:64], str(family_id)[:64]),
                )
                row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        return default
    lang = str(row[0] if row else default or "en").strip().lower()
    return lang if lang in SUPPORTED_LANGUAGES else default


@school_scoped
def _resolve_family_id(school_id: str, student_id: Any,
                       family_id: Optional[str]) -> Optional[str]:
    if family_id:
        return str(family_id)[:64]
    if student_id in (None, ""):
        return None
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT family_id, parent_phone FROM students "
                    "WHERE school_id=%s AND student_id=%s",
                    (str(school_id)[:64], int(student_id)),
                )
                row = cur.fetchone()
                if not row:
                    return None
                if row[0]:
                    return str(row[0])[:64]
                digits = "".join(ch for ch in str(row[1] or "") if ch.isdigit())
                if digits:
                    return f"{str(school_id)[:64]}:{digits}"[:64]
                return None
        finally:
            conn.close()
    except Exception:
        return None


def ingest_family_event(event: dict[str, Any],
                        school_id: str = "default") -> dict[str, Any]:
    """Deduplicate and store one upstream notification for a family."""
    ensure_family_schema()
    sid = str(event.get("school_id") or school_id)[:64]
    family_id = _resolve_family_id(sid, event.get("student_id"), event.get("family_id"))
    if not family_id:
        raise ValueError("family_id or student_id is required")
    priority = _norm_priority(event.get("priority"))
    source_app = str(event.get("source_app") or "sis").lower()[:32]
    if source_app not in SOURCE_APPS:
        source_app = "other"
    title = str(event.get("title") or "").strip()
    body = str(event.get("body") or "").strip()
    if not title or not body:
        raise ValueError("title and body are required")

    allowed_names, _ids = _family_names(family_id, sid)
    roster_names = pii_guard.load_known_student_names(sid)
    known_names = (set(allowed_names) | roster_names) if roster_names else set()
    scrubbed_title = pii_guard.strip_pii_for_broadcast(
        title, allowed_student_names=set(allowed_names), school_id=sid,
        actor="family_inbox_ingest", known_student_names=known_names,
    )
    scrubbed_body = pii_guard.strip_pii_for_broadcast(
        body, allowed_student_names=set(allowed_names), school_id=sid,
        actor="family_inbox_ingest", known_student_names=known_names,
    )
    dedup_hash = _dedup_hash(event, family_id, sid)

    conn = _connect(sid)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO family_notifications (
                    school_id, family_id, student_id, source_app, priority,
                    dedup_hash, title, body
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (school_id, family_id, dedup_hash) DO NOTHING
                RETURNING notification_id, school_id, family_id, student_id,
                          source_app, priority, dedup_hash, title, body,
                          dispatched, release_at, created_at
                """,
                (
                    sid, family_id,
                    int(event["student_id"]) if event.get("student_id") not in (None, "") else None,
                    source_app, priority, dedup_hash,
                    scrubbed_title["sanitized_text"][:255],
                    scrubbed_body["sanitized_text"],
                ),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "SELECT notification_id, school_id, family_id, student_id, "
                    "source_app, priority, dedup_hash, title, body, dispatched, "
                    "release_at, created_at FROM family_notifications "
                    "WHERE school_id=%s AND family_id=%s AND dedup_hash=%s",
                    (sid, family_id, dedup_hash),
                )
                row = cur.fetchone()
                deduplicated = True
            else:
                deduplicated = False
            cols = [d[0] for d in cur.description]
            record = dict(zip(cols, row))
            # A later, more urgent copy of the same alert must not be lost to
            # the first routine copy. Upgrade in place; do not duplicate.
            if deduplicated and priority_rank(priority) < priority_rank(record["priority"]):
                cur.execute(
                    "UPDATE family_notifications SET priority=%s "
                    "WHERE notification_id=%s "
                    "RETURNING notification_id, school_id, family_id, student_id, "
                    "source_app, priority, dedup_hash, title, body, dispatched, "
                    "release_at, created_at",
                    (priority, record["notification_id"]),
                )
                upgraded = cur.fetchone()
                if upgraded:
                    record = dict(zip(cols, upgraded))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if not deduplicated:
        try:
            from alan import events as alan_events
            alan_events.emit_event(
                school_id=str(record.get("school_id") or sid)[:64],
                source="family",
                event_type="family.notification.received",
                external_id=f"family-notification:{int(record['notification_id'])}",
                payload={
                    "notification_id": int(record["notification_id"]),
                    "source_app": record.get("source_app"),
                    "priority": record.get("priority"),
                },
            )
        except Exception:
            # The notification is stored and audited; capture is best-effort.
            pass
    if record.get("created_at"):
        record["created_at"] = record["created_at"].isoformat()
    if record.get("release_at"):
        record["release_at"] = record["release_at"].isoformat()
    record["deduplicated"] = deduplicated
    record["redaction_count"] = (
        scrubbed_title["redaction_count"] + scrubbed_body["redaction_count"]
    )
    return record


@school_scoped
def list_family_events(family_id: str, school_id: str = "default",
                       *, include_dispatched: bool = False,
                       limit: int = 200) -> list[dict[str, Any]]:
    ensure_family_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            clause = "" if include_dispatched else "AND dispatched = FALSE"
            cur.execute(
                f"""
                SELECT notification_id, school_id, family_id, student_id,
                       source_app, priority, dedup_hash, title, body,
                       dispatched, release_at, created_at
                FROM family_notifications
                WHERE school_id=%s AND family_id=%s {clause}
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (str(school_id)[:64], str(family_id)[:64],
                 max(1, min(int(limit), 1000))),
            )
            cols = [d[0] for d in cur.description]
            rows = []
            for raw in cur.fetchall():
                row = dict(zip(cols, raw))
                if row.get("created_at"):
                    row["created_at"] = row["created_at"].isoformat()
                if row.get("release_at"):
                    row["release_at"] = row["release_at"].isoformat()
                rows.append(row)
    finally:
        conn.close()
    return sort_family_events(rows)


@school_scoped
def schedule_release(family_id: str, school_id: str,
                     notification_ids: list[int],
                     release_at_utc: str) -> int:
    """Persist the curfew release timestamp on queued notifications."""
    ids = [int(i) for i in notification_ids if i is not None]
    if not ids or not release_at_utc:
        return 0
    ensure_family_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE family_notifications SET release_at=%s "
                "WHERE school_id=%s AND family_id=%s AND notification_id = ANY(%s) "
                "AND dispatched=FALSE",
                (release_at_utc, str(school_id)[:64], str(family_id)[:64], ids),
            )
            updated = cur.rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return int(updated)


@school_scoped
def mark_dispatched(family_id: str, school_id: str,
                    notification_ids: list[int]) -> int:
    ids = [int(i) for i in notification_ids if i is not None]
    if not ids:
        return 0
    ensure_family_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE family_notifications SET dispatched=TRUE "
                "WHERE school_id=%s AND family_id=%s AND notification_id = ANY(%s) "
                "AND dispatched=FALSE",
                (str(school_id)[:64], str(family_id)[:64], ids),
            )
            updated = cur.rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return int(updated)


# ---------------------------------------------------------------------------
# Multilingual digest rendering
# ---------------------------------------------------------------------------

_COPY = {
    "en": {
        "subject": "Family digest for {family}",
        "greeting": "Dear Parent/Guardian of {students},",
        "intro": "Here is one consolidated summary for your family. Repeated alerts have been merged.",
        "events": "Updates",
        "footer": "This digest was generated by Alchemist. Reply through the school office if anything looks incorrect.",
        "priority": {
            "URGENT_COMPLIANCE": "Urgent compliance",
            "ATTENDANCE_ALERT": "Attendance",
            "GRADE_ANOMALY": "Grade review",
            "ROUTINE_DIGEST": "Routine",
        },
    },
    "ar": {
        "subject": "ملخص العائلة {family}",
        "greeting": "عزيزي ولي أمر {students}،",
        "intro": "هذا ملخص موحد لعائلتك. تم دمج التنبيهات المتكررة.",
        "events": "التحديثات",
        "footer": "تم إنشاء هذا الملخص بواسطة Alchemist. يرجى التواصل مع مكتب المدرسة عند وجود أي خطأ.",
        "priority": {
            "URGENT_COMPLIANCE": "امتثال عاجل",
            "ATTENDANCE_ALERT": "الحضور",
            "GRADE_ANOMALY": "مراجعة الدرجات",
            "ROUTINE_DIGEST": "اعتيادي",
        },
    },
    "fr": {
        "subject": "Résumé familial de {family}",
        "greeting": "Cher parent/tuteur de {students},",
        "intro": "Voici un résumé consolidé pour votre famille. Les alertes répétées ont été fusionnées.",
        "events": "Mises à jour",
        "footer": "Ce résumé a été généré par Alchemist. Contactez le secrétariat en cas d'erreur.",
        "priority": {
            "URGENT_COMPLIANCE": "Conformité urgente",
            "ATTENDANCE_ALERT": "Présence",
            "GRADE_ANOMALY": "Révision de note",
            "ROUTINE_DIGEST": "Routine",
        },
    },
    "hi": {
        "subject": "परिवार सारांश {family}",
        "greeting": "प्रिय अभिभावक, {students},",
        "intro": "यह आपके परिवार के लिए एक समेकित सारांश है। दोहराए गए अलर्ट जोड़ दिए गए हैं।",
        "events": "अपडेट",
        "footer": "यह सारांश Alchemist द्वारा बनाया गया है। किसी त्रुटि के लिए स्कूल कार्यालय से संपर्क करें।",
        "priority": {
            "URGENT_COMPLIANCE": "अत्यावश्यक अनुपालन",
            "ATTENDANCE_ALERT": "उपस्थिति",
            "GRADE_ANOMALY": "ग्रेड समीक्षा",
            "ROUTINE_DIGEST": "सामान्य",
        },
    },
}


def _event_names(events: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for event in events:
        for key in ("student_name", "student"):
            value = str(event.get(key) or "").strip()
            if value and value not in names:
                names.append(value)
    return names


@school_scoped
def render_family_digest(family_id: str, events: list[dict[str, Any]], *,
                         language: str = "en",
                         school_id: str = "default",
                         now_utc: Optional[datetime] = None,
                         priority: Optional[str] = None) -> dict[str, Any]:
    """Render one localized, PII-scrubbed, curfew-aware family digest."""
    lang = str(language or "en").strip().lower()
    lang = lang if lang in SUPPORTED_LANGUAGES else "en"
    ordered = sort_family_events([dict(e) for e in events or []])
    copy = _COPY[lang]

    sibling_names, _ids = _family_names(family_id, school_id)
    event_names = _event_names(ordered)
    # Only actual siblings may remain unmasked. If the roster lookup failed
    # (offline/new family), fall back to the names carried by this family's
    # own events rather than blocking the digest entirely.
    allowed_names = set(sibling_names) if sibling_names else set(event_names)
    student_label = ", ".join(event_names or sibling_names) or family_id
    top_priority = _norm_priority(priority) if priority else (
        _norm_priority(ordered[0].get("priority")) if ordered else "ROUTINE_DIGEST"
    )

    lines = [
        copy["greeting"].format(students=student_label),
        "",
        copy["intro"],
        "",
        f"{copy['events']}:",
    ]
    for event in ordered:
        event_priority = _norm_priority(event.get("priority"))
        label = copy["priority"][event_priority]
        title = str(event.get("title") or "").strip()
        body = str(event.get("body") or "").strip()
        source = str(event.get("source_app") or "sis")
        lines.append(f"• [{label}] {title} ({source})")
        if body:
            lines.append(f"  {body}")
    lines.extend(["", copy["footer"]])
    body_text = "\n".join(lines)
    subject = copy["subject"].format(family=family_id)

    roster_names = pii_guard.load_known_student_names(school_id)
    known_names = (set(allowed_names) | roster_names) if roster_names else set()
    scrubbed = pii_guard.strip_pii_for_broadcast(
        body_text,
        allowed_student_names=allowed_names,
        school_id=school_id,
        actor="family_digest",
        known_student_names=known_names,
    )
    sanitized = scrubbed["sanitized_text"]
    if lang == "ar":
        sanitized = "\u202B" + sanitized + "\u202C"
    curfew = curfew_guard.evaluate_curfew_window(now_utc, priority=top_priority)

    html_body = (
        f'<div dir="{"rtl" if lang == "ar" else "ltr"}" lang="{lang}">'
        f"{html.escape(sanitized).replace(chr(10), '<br>')}</div>"
    )
    return {
        "status": "OK",
        "family_id": family_id,
        "school_id": school_id,
        "language": lang,
        "direction": "rtl" if lang == "ar" else "ltr",
        "subject": subject,
        "body": sanitized,
        "html_body": html_body,
        "priority": top_priority,
        "event_count": len(ordered),
        "events": ordered,
        "allowed_now": curfew["allowed_now"],
        "release_at_utc": curfew["release_at_utc"],
        "curfew_reason": curfew["reason"],
        "redaction_count": scrubbed["redaction_count"],
        "redacted_types": scrubbed["redacted_types"],
        "sibling_names": sibling_names,
    }


def notification_ids(events: list[dict[str, Any]]) -> list[int]:
    return [int(e["notification_id"]) for e in events
            if e.get("notification_id") is not None]


# ---------------------------------------------------------------------------
# Outbound staging — a digest becomes a human-approved message
# ---------------------------------------------------------------------------

DIGEST_ACTION = "SEND_FAMILY_DIGEST"
SUPPORTED_CHANNELS = ("email", "whatsapp")
_RECIPIENT_COLUMNS = {"email": "parent_email", "whatsapp": "parent_phone"}


def _norm_channel(channel: Optional[str]) -> str:
    value = str(channel or "email").strip().lower()
    if value in {"sms", "phone", "whatsapp"}:
        return "whatsapp"
    return "email" if value not in _RECIPIENT_COLUMNS else value


def digest_key(school_id: str, family_id: str, ids: list[int], *,
               language: str, channel: str) -> str:
    """Stable identity for one digest of one event set."""
    raw = "|".join([
        str(school_id)[:64],
        str(family_id)[:64],
        ",".join(str(int(i)) for i in sorted(int(x) for x in ids or [])),
        str(language or "en").lower(),
        str(channel or "email").lower(),
    ])
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


@school_scoped
def _family_recipient(family_id: str, school_id: str,
                      channel: str = "email") -> Optional[str]:
    """Resolve the family's real parent contact for the chosen channel.

    Returns ``None`` when no active student in the family has one — the caller
    must refuse rather than invent an address.
    """
    column = _RECIPIENT_COLUMNS.get(_norm_channel(channel))
    if column is None:  # pragma: no cover - guarded by _norm_channel
        return None
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {column} FROM students "
                    "WHERE school_id=%s AND family_id=%s AND is_active=TRUE "
                    "ORDER BY student_id LIMIT 1",
                    (str(school_id)[:64], str(family_id)[:64]),
                )
                row = cur.fetchone()
                if row is None:
                    cur.execute(
                        f"SELECT {column} FROM students "
                        "WHERE school_id=%s AND family_id=%s "
                        "ORDER BY student_id LIMIT 1",
                        (str(school_id)[:64], str(family_id)[:64]),
                    )
                    row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    value = str(row[0]).strip() if row and row[0] else ""
    return value or None


@school_scoped
def _pending_digest(school_id: str, key: str) -> Optional[dict[str, Any]]:
    """Return an existing PENDING_HUMAN_APPROVAL digest for this event set."""
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT action_id, payload FROM approval_actions "
                    "WHERE school_id=%s AND action=%s "
                    "AND status='PENDING_HUMAN_APPROVAL' "
                    "AND payload->>'digest_key'=%s "
                    "ORDER BY created_at DESC LIMIT 1",
                    (str(school_id)[:64], DIGEST_ACTION, key),
                )
                row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    if not row:
        return None
    return {"action_id": row[0], "payload": row[1] or {}}


@school_scoped
def stage_family_digest(family_id: str, school_id: str = "default", *,
                        approval_store: Any,
                        channel: str = "email",
                        language: Optional[str] = None,
                        priority: Optional[str] = None,
                        include_dispatched: bool = False,
                        now_utc: Optional[datetime] = None,
                        actor: str = "family_digest") -> dict[str, Any]:
    """Stage one sibling-consolidated digest as PENDING_HUMAN_APPROVAL.

    Nothing is sent here. The digest becomes an approval row carrying the
    rendered message, its recipients, the source notification ids and the
    curfew decision. Execution (and only execution) sends it through the host
    adapter and then marks the source notifications dispatched.
    """
    ensure_family_schema()
    sid = str(school_id)[:64]
    fid = str(family_id)[:64]
    events = list_family_events(fid, sid, include_dispatched=include_dispatched)
    if not events:
        return {"status": "EMPTY", "school_id": sid, "family_id": fid,
                "event_count": 0,
                "detail": "No undispatched notifications for this family."}

    lang = str(language or family_preferred_language(fid, sid)).lower()
    if lang not in SUPPORTED_LANGUAGES:
        lang = "en"
    chan = _norm_channel(channel)
    channel_status = messaging.channel_status(chan)
    if not channel_status["configured"]:
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="family.digest.stage",
            outcome="REFUSED", actor=actor or sid, school_id=sid,
            detail={"family_id": fid, "channel": chan,
                    "refusal_code": "CHANNEL_NOT_CONFIGURED",
                    "event_count": len(events)},
        )
        return {"status": "REFUSED", "refusal_code": "CHANNEL_NOT_CONFIGURED",
                "school_id": sid, "family_id": fid, "channel": chan,
                "event_count": len(events),
                "detail": channel_status["detail"]}
    digest = render_family_digest(fid, events, language=lang, school_id=sid,
                                  now_utc=now_utc, priority=priority)
    ids = notification_ids(events)
    key = digest_key(sid, fid, ids, language=lang, channel=chan)

    existing = _pending_digest(sid, key)
    if existing:
        return {"status": "STAGED", "idempotent": True,
                "approval_id": existing["action_id"], "school_id": sid,
                "family_id": fid, "channel": chan, "language": lang,
                "event_count": digest["event_count"],
                "notification_ids": ids, "digest_key": key,
                "digest": digest}

    to = _family_recipient(fid, sid, chan)
    if not to:
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="family.digest.stage",
            outcome="REFUSED", actor=actor or sid, school_id=sid,
            detail={"family_id": fid, "channel": chan,
                    "refusal_code": "NO_RECIPIENT", "event_count": len(ids)},
        )
        return {"status": "REFUSED", "refusal_code": "NO_RECIPIENT",
                "school_id": sid, "family_id": fid, "channel": chan,
                "event_count": len(ids),
                "detail": (f"The family has no {chan} contact on file; "
                           "nothing was staged.")}

    payload = {
        "school_id": sid,
        "channel": chan,
        "to": to,
        "family_id": fid,
        "language": lang,
        "direction": digest["direction"],
        "subject": digest["subject"],
        "body": digest["body"],
        "html_body": digest["html_body"],
        "priority": digest["priority"],
        "event_count": digest["event_count"],
        "notification_ids": ids,
        "digest_key": key,
        "allowed_now": digest["allowed_now"],
        "release_at_utc": digest["release_at_utc"],
        "curfew_reason": digest["curfew_reason"],
        "redaction_count": digest["redaction_count"],
        "source_apps": sorted({str(e.get("source_app") or "sis")
                               for e in digest["events"]}),
        "basis": {
            "source": "Family digest — deduplicated, ranked, localized",
            "dedup": "content-hash across SIS/Alef/Seesaw/SchoolVoice/WhatsApp",
            "notification_ids": ids,
            "language": lang,
            "curfew": digest["curfew_reason"],
        },
    }
    approval_id = approval_store.stage(
        DIGEST_ACTION, "WRITE",
        (f"Family digest for {fid} covering {digest['event_count']} "
         f"deduplicated event(s) in {lang}; rendered and staged. "
         "Awaiting human approval — nothing sent."),
        payload, created_by=actor,
    )
    queued_until = None
    if not digest["allowed_now"]:
        schedule_release(fid, sid, ids, digest["release_at_utc"])
        queued_until = digest["release_at_utc"]
    audit_log.record(
        audit_log.EVENT_APPROVAL, action="family.digest.stage",
        outcome="STAGED", actor=actor or sid, school_id=sid,
        detail={"family_id": fid, "approval_id": approval_id,
                "channel": chan, "language": lang,
                "event_count": digest["event_count"],
                "notification_ids": ids,
                "curfew_reason": digest["curfew_reason"],
                "redaction_count": digest["redaction_count"]},
    )
    return {"status": "STAGED", "idempotent": False,
            "approval_id": approval_id, "school_id": sid,
            "family_id": fid, "channel": chan, "language": lang,
            "event_count": digest["event_count"],
            "notification_ids": ids, "digest_key": key,
            "queued_until": queued_until, "digest": digest,
            "payload": payload}


def mark_digest_dispatched(payload: dict[str, Any]) -> int:
    """Flip source notifications to dispatched after a successful send.

    Called only from the approved side-effect path. Returns the row count.
    """
    ids = payload.get("notification_ids") or []
    if not ids:
        return 0
    return mark_dispatched(
        str(payload.get("family_id") or ""),
        str(payload.get("school_id") or "default"),
        [int(i) for i in ids],
    )
