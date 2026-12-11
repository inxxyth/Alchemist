"""Attendance outreach: scan, render, stage and reconcile parent notices.

The module turns ``attendance_logs`` into approval-gated outbound WhatsApp or
email.  It deliberately mirrors the family-digest flow in :mod:`family_inbox`:

    scan  ->  render  ->  stage PENDING_HUMAN_APPROVAL  ->  (human)  ->  send

Nothing here sends a message.  The only send path is the existing approval
executor in ``main.py``, which calls the host adapter (email) or
:mod:`messaging` (WhatsApp) through a replay-safe outbox row.

The attendance policy itself lives in :mod:`attendance_policy`; this module
owns the operational layer around it: evidence, recipients, deduplication,
escalation monotonicity, the curfew decision, the ledger and audit rows.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import attendance_policy
import audit_log
import curfew_guard
import messaging
import pii_guard

from alan import whatsapp_templates

try:
    import psycopg2
    from psycopg2 import errors as pg_errors
except Exception:  # pragma: no cover - tests may import without psycopg2
    psycopg2 = None
    pg_errors = None

try:
    import policy_pack
except Exception:  # pragma: no cover - policy pack is optional in tests
    policy_pack = None

from db_config import PG_CONFIG, pg_connect, system_connect  # noqa: F401  (PG_CONFIG kept for caller compatibility)
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 3

ACTION = "SEND_PARENT_NOTIFICATION"
CATEGORY = "ATTENDANCE"
OUTREACH_KIND = "ATTENDANCE_ESCALATION"
DEFAULT_PRIORITY = "ATTENDANCE_ALERT"
DEFAULT_MIN_STAGE = attendance_policy.STAGE_DAY_1
DEFAULT_WINDOW_DAYS = int(os.environ.get("MSOE_ATTENDANCE_WINDOW_DAYS", "90"))
DEFAULT_COOLDOWN_HOURS = int(
    os.environ.get("MSOE_ATTENDANCE_OUTREACH_COOLDOWN_HOURS", "72")
)
MAX_BATCH = int(os.environ.get("MSOE_ATTENDANCE_MAX_PER_BATCH", "200"))

SUPPORTED_LANGUAGES = ("en", "ar")
CHANNELS = ("email", "whatsapp")
_RECIPIENT_COLUMNS = {"email": "parent_email", "whatsapp": "parent_phone"}

# Lateness is a separate, non-punitive notice family. It never participates in
# the Day 1–15 ladder, so it has its own stage key and its own ledger namespace.
STAGE_LATE_PATTERN = "LATE_PATTERN_NOTICE"
DEFAULT_LATE_THRESHOLD = int(
    os.environ.get("MSOE_ATTENDANCE_LATE_THRESHOLD", "3"))
CALENDAR_KINDS = ("PUBLIC_HOLIDAY", "SCHOOL_HOLIDAY", "EXAM_DAY")

STAGE_LABELS = {
    attendance_policy.STAGE_DAY_1: "Day 1 notice",
    attendance_policy.STAGE_DAY_3: "Day 3 first written warning",
    attendance_policy.STAGE_DAY_6: "Day 6 second warning (counsellor)",
    attendance_policy.STAGE_DAY_10: "Day 10 final warning (guardian pledge)",
    attendance_policy.STAGE_DAY_15: "Day 15 regulator referral (eSIS)",
    attendance_policy.STAGE_SEN_SUPPORT_REVIEW: (
        "Students of Determination support review"
    ),
    STAGE_LATE_PATTERN: "Lateness pattern notice",
}

# A SEN review is a support action, not a rung on the punitive ladder. It sorts
# above every punitive stage so a later SEN status never looks like a regression.
_SEN_INDEX = len(attendance_policy.STAGE_ORDER)

_ATTENDANCE_DDL = """
CREATE TABLE IF NOT EXISTS attendance_outreach (
    outreach_id      BIGSERIAL PRIMARY KEY,
    batch_id         VARCHAR(32)  NOT NULL,
    school_id        VARCHAR(64)  NOT NULL DEFAULT 'default',
    student_id       BIGINT       NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    outreach_key     VARCHAR(64)  NOT NULL UNIQUE,
    channel          VARCHAR(16)  NOT NULL,
    escalation_stage VARCHAR(40)  NOT NULL,
    effective_days   NUMERIC(5,2) NOT NULL,
    absence_dates    JSONB        NOT NULL DEFAULT '[]',
    language         VARCHAR(8)   NOT NULL DEFAULT 'en',
    status           VARCHAR(24)  NOT NULL DEFAULT 'STAGED',
    approval_id      VARCHAR(16),
    outbox_id        BIGINT,
    provider_message_id VARCHAR(128),
    last_error       TEXT,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    sent_at          TIMESTAMPTZ,
    delivered_at     TIMESTAMPTZ,
    read_at          TIMESTAMPTZ
);
ALTER TABLE attendance_outreach
    ADD COLUMN IF NOT EXISTS provider_message_id VARCHAR(128);
ALTER TABLE attendance_outreach
    ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
ALTER TABLE attendance_outreach
    ADD COLUMN IF NOT EXISTS read_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_student
    ON attendance_outreach (school_id, student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_batch
    ON attendance_outreach (batch_id);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_status
    ON attendance_outreach (school_id, status);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_provider
    ON attendance_outreach (school_id, provider_message_id);

CREATE TABLE IF NOT EXISTS school_calendar (
    calendar_id     BIGSERIAL PRIMARY KEY,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    calendar_date   DATE        NOT NULL,
    kind            VARCHAR(24) NOT NULL DEFAULT 'PUBLIC_HOLIDAY',
    label           VARCHAR(128),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (school_id, calendar_date, kind)
);
CREATE INDEX IF NOT EXISTS idx_school_calendar_window
    ON school_calendar (school_id, calendar_date);
"""

_schema_ready = False

_LEDGER_COLUMNS = (
    "outreach_id, batch_id, school_id, student_id, outreach_key, channel, "
    "escalation_stage, effective_days, absence_dates, language, status, "
    "approval_id, outbox_id, provider_message_id, last_error, created_at, "
    "sent_at, delivered_at, read_at"
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _connect():
    """Query connection (Phase C2): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _connect_owner():
    """Owner connection for DDL only (Phase C2): schema bootstrap must not
    run as the DML-only runtime role."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _iso(value: Any) -> Optional[str]:
    parsed = _as_date(value)
    return parsed.isoformat() if parsed else None


def _norm_channel(channel: Optional[str]) -> str:
    value = str(channel or "email").strip().lower()
    if value in {"email", "smtp"}:
        return "email"
    if value in {"whatsapp", "sms", "phone", "mobile"}:
        return "whatsapp"
    raise ValueError(
        f"unknown attendance channel {channel!r}; use 'email' or 'whatsapp' "
        "(stage the two channels as separate batches)"
    )


def _norm_language(language: Optional[str], default: str = "en") -> str:
    value = str(language or default or "en").strip().lower()
    return value if value in SUPPORTED_LANGUAGES else "en"


def _norm_stage(stage: Optional[str]) -> str:
    value = str(stage or DEFAULT_MIN_STAGE).strip().upper()
    known = set(attendance_policy.STAGE_ORDER) | {
        attendance_policy.STAGE_SEN_SUPPORT_REVIEW, STAGE_LATE_PATTERN,
    }
    if value not in known:
        raise ValueError(
            f"unknown attendance stage {stage!r}; expected one of {sorted(known)}"
        )
    return value


def _stage_index(stage: Optional[str]) -> int:
    if stage == attendance_policy.STAGE_SEN_SUPPORT_REVIEW:
        return _SEN_INDEX
    try:
        return attendance_policy.STAGE_ORDER.index(str(stage))
    except (ValueError, TypeError):
        return -1


def _outreach_enabled() -> bool:
    value = str(os.environ.get("MSOE_ATTENDANCE_OUTREACH_ENABLED", "1"))
    return value.strip().lower() not in {"0", "false", "off", "no", "disabled"}


def _parse_date_values(values: Optional[Iterable[Any]]) -> set[date]:
    raw: list[Any]
    if values is None:
        raw = str(os.environ.get("MSOE_PUBLIC_HOLIDAYS") or "").split(",")
    elif isinstance(values, (str, bytes)):
        raw = str(values).split(",")
    else:
        raw = list(values)
    holidays: set[date] = set()
    for item in raw:
        parsed = _as_date(str(item).strip() if item is not None else None)
        if parsed:
            holidays.add(parsed)
    return holidays


@school_scoped
def load_public_holidays(
    values: Optional[Iterable[Any]] = None, *,
    school_id: Optional[str] = None,
    since: Any = None,
    until: Any = None,
) -> set[date]:
    """Resolve the holiday calendar.

    Precedence: an explicit argument (request override) → the school's
    ``school_calendar`` table → ``MSOE_PUBLIC_HOLIDAYS``.  A DB outage falls
    back to the environment rather than silently treating holidays as school
    days.
    """
    if values is not None:
        return _parse_date_values(values)
    if school_id:
        try:
            clauses = ["school_id=%s", "kind='PUBLIC_HOLIDAY'"]
            params: list[Any] = [str(school_id)[:64]]
            since_date = _as_date(since)
            until_date = _as_date(until)
            if since_date:
                clauses.append("calendar_date >= %s")
                params.append(since_date)
            if until_date:
                clauses.append("calendar_date <= %s")
                params.append(until_date)
            conn = _connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT calendar_date FROM school_calendar WHERE "
                        + " AND ".join(clauses),
                        tuple(params),
                    )
                    found = {row[0] for row in cur.fetchall() if row[0]}
            finally:
                conn.close()
            if found:
                return found
        except Exception:
            pass
    return _parse_date_values(None)


def _digits(value: Any) -> str:
    return re.sub(r"[^0-9]", "", str(value or ""))


def _recipient_for(row: dict[str, Any], channel: str) -> Optional[str]:
    column = _RECIPIENT_COLUMNS[channel]
    value = str(row.get(column) or "").strip()
    if not value or "*" in value:
        return None
    if channel == "email":
        return value if "@" in value and "." in value.rsplit("@", 1)[-1] else None
    return value if 8 <= len(_digits(value)) <= 15 else None


def _student_name(row: dict[str, Any]) -> str:
    return f"{str(row.get('first_name') or '').strip()} " \
           f"{str(row.get('last_name') or '').strip()}".strip()


def _outreach_key(school_id: str, student_id: int, stage: str,
                  absence_dates: Iterable[str], channel: str,
                  language: str) -> str:
    raw = "|".join([
        str(school_id)[:64],
        str(int(student_id)),
        str(stage),
        ",".join(sorted(str(d) for d in absence_dates or [])),
        str(channel).lower(),
        str(language).lower(),
    ])
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def _new_batch_id(now_utc: Optional[datetime] = None) -> str:
    stamp = (now_utc or datetime.now(timezone.utc)).strftime("%Y%m%d")
    return f"ATTB-{stamp}-{uuid.uuid4().hex[:6].upper()}"


def _json_dates(dates: Iterable[Any]) -> list[str]:
    parsed = sorted({_iso(d) for d in dates or [] if _iso(d)})
    return parsed


# ---------------------------------------------------------------------------
# Schema and low-level reads
# ---------------------------------------------------------------------------

def ensure_attendance_schema(force: bool = False) -> None:
    global _schema_ready
    if _schema_ready and not force:
        return
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    conn = _connect_owner()
    try:
        with conn.cursor() as cur:
            cur.execute(_ATTENDANCE_DDL)
        conn.commit()
    finally:
        conn.close()
    _schema_ready = True


@school_scoped
def list_calendar(school_id: str = "default", *, since: Any = None,
                  until: Any = None, kind: Optional[str] = None,
                  limit: int = 500) -> dict[str, Any]:
    """Read the school calendar window used by the attendance scanner."""
    ensure_attendance_schema()
    clauses = ["school_id=%s"]
    params: list[Any] = [str(school_id or "default")[:64]]
    if since:
        clauses.append("calendar_date >= %s")
        params.append(_as_date(since))
    if until:
        clauses.append("calendar_date <= %s")
        params.append(_as_date(until))
    if kind:
        clauses.append("kind=%s")
        params.append(str(kind).upper())
    params.append(max(1, min(int(limit), 2000)))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT calendar_id, school_id, calendar_date, kind, label,
                       created_at
                FROM school_calendar
                WHERE """ + " AND ".join(clauses) + """
                ORDER BY calendar_date, kind
                LIMIT %s
                """,
                tuple(params),
            )
            rows = [_row_dict(row, cur) for row in cur.fetchall()]
    finally:
        conn.close()
    for row in rows:
        row["calendar_date"] = _iso(row.get("calendar_date"))
        if row.get("created_at") is not None:
            row["created_at"] = row["created_at"].isoformat()
    return {
        "status": "OK",
        "school_id": str(school_id or "default")[:64],
        "count": len(rows),
        "entries": rows,
    }


@school_scoped
def upsert_calendar_entries(
    school_id: str = "default", *,
    dates: Iterable[Any],
    kind: str = "PUBLIC_HOLIDAY",
    label: Optional[str] = None,
    actor: str = "attendance_comms",
) -> dict[str, Any]:
    """Add or update calendar dates. Reference data; audited, not approval-gated."""
    ensure_attendance_schema()
    kind_norm = str(kind or "PUBLIC_HOLIDAY").strip().upper()
    if kind_norm not in CALENDAR_KINDS:
        raise ValueError(
            f"unknown calendar kind {kind!r}; expected one of {list(CALENDAR_KINDS)}")
    parsed = sorted({d for d in (_as_date(v) for v in dates or []) if d})
    if not parsed:
        raise ValueError("at least one valid calendar date is required")
    sid = str(school_id or "default")[:64]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for day in parsed:
                cur.execute(
                    """
                    INSERT INTO school_calendar (school_id, calendar_date, kind, label)
                    VALUES (%s,%s,%s,%s)
                    ON CONFLICT (school_id, calendar_date, kind)
                    DO UPDATE SET label=EXCLUDED.label
                    """,
                    (sid, day, kind_norm, (label or "")[:128] or None),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    audit_log.record(
        audit_log.EVENT_SYNC, action="attendance.calendar.upsert",
        outcome="OK", actor=actor, school_id=sid,
        detail={"dates": [d.isoformat() for d in parsed],
                "kind": kind_norm, "label": label},
    )
    return {
        "status": "OK",
        "school_id": sid,
        "kind": kind_norm,
        "updated": len(parsed),
        "dates": [d.isoformat() for d in parsed],
    }


@school_scoped
def remove_calendar_entry(
    school_id: str = "default", *, day: Any,
    kind: str = "PUBLIC_HOLIDAY", actor: str = "attendance_comms",
) -> dict[str, Any]:
    """Remove one calendar date. Reference data; audited."""
    ensure_attendance_schema()
    kind_norm = str(kind or "PUBLIC_HOLIDAY").strip().upper()
    if kind_norm not in CALENDAR_KINDS:
        raise ValueError(
            f"unknown calendar kind {kind!r}; expected one of {list(CALENDAR_KINDS)}")
    parsed = _as_date(day)
    if not parsed:
        raise ValueError("a valid calendar date is required")
    sid = str(school_id or "default")[:64]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM school_calendar WHERE school_id=%s "
                "AND calendar_date=%s AND kind=%s",
                (sid, parsed, kind_norm),
            )
            removed = cur.rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    audit_log.record(
        audit_log.EVENT_SYNC, action="attendance.calendar.remove",
        outcome="OK" if removed else "NOT_FOUND", actor=actor, school_id=sid,
        detail={"date": parsed.isoformat(), "kind": kind_norm, "removed": removed},
    )
    return {
        "status": "OK",
        "school_id": sid,
        "date": parsed.isoformat(),
        "kind": kind_norm,
        "removed": int(removed),
    }


def _row_dict(row: tuple, cur: Any) -> dict[str, Any]:
    return dict(zip([d[0] for d in cur.description], row))


@school_scoped
def _scan_rows(school_id: str, since: date, until: date,
               grade_level: Optional[int], limit: int) -> list[dict[str, Any]]:
    grade_clause = "AND s.grade_level = %s" if grade_level is not None else ""
    sid = str(school_id)[:64]
    params: list[Any] = [sid, since, until, sid, since, until, sid]
    if grade_level is not None:
        params.append(int(grade_level))
    params.append(max(1, min(int(limit), 500)))
    sql = f"""
        WITH att AS (
            SELECT student_id,
                   array_agg(attendance_date ORDER BY attendance_date) AS absent_dates
            FROM attendance_logs
            WHERE school_id = %s
              AND status = 'absent'
              AND attendance_date BETWEEN %s AND %s
            GROUP BY student_id
        ),
        late AS (
            SELECT student_id,
                   array_agg(attendance_date ORDER BY attendance_date) AS late_dates
            FROM attendance_logs
            WHERE school_id = %s
              AND status = 'late'
              AND attendance_date BETWEEN %s AND %s
            GROUP BY student_id
        )
        SELECT s.student_id, s.school_id, s.first_name, s.last_name,
               s.grade_level, s.school_name, s.parent_full_name,
               s.parent_email, s.parent_phone, s.preferred_language,
               s.family_id,
               COALESCE(sp.attendance_exempt, FALSE) AS sen_exempt,
               att.absent_dates,
               COALESCE(late.late_dates, ARRAY[]::date[]) AS late_dates
        FROM students s
        LEFT JOIN att ON att.student_id = s.student_id
        LEFT JOIN late ON late.student_id = s.student_id
        LEFT JOIN sen_profiles sp
               ON sp.student_id = s.student_id AND sp.school_id = s.school_id
        WHERE s.school_id = %s
          AND s.is_active = TRUE
          AND (att.absent_dates IS NOT NULL OR late.late_dates IS NOT NULL)
          {grade_clause}
        ORDER BY s.grade_level, s.student_id
        LIMIT %s
    """
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return [_row_dict(row, cur) for row in cur.fetchall()]
    finally:
        conn.close()


@school_scoped
def _ledger_rows(school_id: str,
                 student_ids: Iterable[int]) -> list[dict[str, Any]]:
    ids = sorted({int(i) for i in student_ids or []})
    if not ids:
        return []
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT outreach_id, student_id, outreach_key, channel,
                           escalation_stage, effective_days, absence_dates,
                           language, status, approval_id, outbox_id,
                           provider_message_id, last_error, created_at,
                           sent_at, delivered_at, read_at
                    FROM attendance_outreach
                    WHERE school_id=%s AND student_id = ANY(%s)
                    ORDER BY created_at DESC
                    """,
                    (str(school_id)[:64], ids),
                )
                return [_row_dict(row, cur) for row in cur.fetchall()]
        finally:
            conn.close()
    except Exception as exc:  # table may not exist before the first stage
        if pg_errors is not None and isinstance(
                exc, getattr(pg_errors, "UndefinedTable", ())):
            return []
        raise


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

def _ledger_index(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    index: dict[int, dict[str, Any]] = {}
    for row in rows:
        student_id = int(row.get("student_id") or 0)
        if not student_id:
            continue
        entry = index.setdefault(student_id, {
            "rows": [], "keys": {}, "late_keys": {}, "late_rows": [],
            "max_stage_index": -1, "max_row": None,
        })
        entry["rows"].append(row)
        status = str(row.get("status") or "").upper()
        key = str(row.get("outreach_key") or "")
        stage = str(row.get("escalation_stage") or "")
        if key and status in {"STAGED", "SENT"}:
            if stage == STAGE_LATE_PATTERN:
                entry["late_keys"][key] = row
                entry["late_rows"].append(row)
            else:
                entry["keys"][key] = row
        idx = _stage_index(stage)
        if (status in {"STAGED", "SENT"}
                and stage != STAGE_LATE_PATTERN
                and idx > entry["max_stage_index"]):
            entry["max_stage_index"] = idx
            entry["max_row"] = row
    return index


def _row_dates(row: Optional[dict[str, Any]]) -> set[str]:
    if not row:
        return set()
    raw = row.get("absence_dates") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = []
    return {str(d)[:10] for d in raw if d}


def _created_at(row: Optional[dict[str, Any]]) -> Optional[datetime]:
    if not row:
        return None
    value = row.get("sent_at") or row.get("created_at")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _classify_issue(row: dict[str, Any], *, stage: str, absence_dates: list[str],
                    channel: str, language: str, ledger: dict[int, dict[str, Any]],
                    now_utc: Optional[datetime],
                    cooldown_hours: int) -> dict[str, Any]:
    """Return the outreach status for one student and its supporting fields."""
    recipient = _recipient_for(row, channel)
    if not recipient:
        return {
            "status": "RECIPIENT_MISSING",
            "reason_code": (
                "NO_EMAIL_RECIPIENT" if channel == "email"
                else "NO_WHATSAPP_RECIPIENT"
            ),
        }

    entry = ledger.get(int(row.get("student_id") or 0)) or {}
    key = _outreach_key(str(row.get("school_id") or ""), int(row["student_id"]),
                        stage, absence_dates, channel, language)
    is_late = stage == STAGE_LATE_PATTERN
    same = ((entry.get("late_keys") if is_late else entry.get("keys")) or {}).get(key)
    if same:
        status = str(same.get("status") or "").upper()
        if status == "STAGED":
            return {"status": "DUPLICATE",
                    "reason_code": "ALREADY_STAGED",
                    "existing_approval_id": same.get("approval_id")}
        if status == "SENT":
            return {"status": "DUPLICATE",
                    "reason_code": "ALREADY_SENT",
                    "existing_approval_id": same.get("approval_id")}

    if is_late:
        late_rows = entry.get("late_rows") or []
        latest = late_rows[0] if late_rows else None
        if latest is not None:
            previous_dates = _row_dates(latest)
            new_dates = set(absence_dates) - previous_dates
            if not new_dates:
                return {"status": "DUPLICATE",
                        "reason_code": "SAME_EVIDENCE",
                        "existing_approval_id": latest.get("approval_id"),
                        "last_sent_stage": latest.get("escalation_stage")}
            stamp = _created_at(latest)
            now = now_utc or datetime.now(timezone.utc)
            if stamp and now - stamp < timedelta(hours=cooldown_hours):
                return {"status": "COOLDOWN",
                        "reason_code": "COOLDOWN_ACTIVE",
                        "cooldown_until": (stamp + timedelta(
                            hours=cooldown_hours)).isoformat(),
                        "last_sent_stage": latest.get("escalation_stage"),
                        "last_sent_at": stamp.isoformat()}
        return {"status": "ELIGIBLE", "reason_code": None}

    max_row = entry.get("max_row")
    max_index = int(entry.get("max_stage_index", -1))
    current_index = _stage_index(stage)
    if max_row is not None and current_index < max_index:
        return {"status": "STAGE_REGRESSION",
                "reason_code": "STAGE_REGRESSION",
                "last_sent_stage": max_row.get("escalation_stage"),
                "last_sent_at": _iso(_created_at(max_row))}

    if max_row is not None and current_index == max_index:
        previous_dates = _row_dates(max_row)
        new_dates = set(absence_dates) - previous_dates
        if not new_dates:
            return {"status": "DUPLICATE",
                    "reason_code": "SAME_EVIDENCE",
                    "existing_approval_id": max_row.get("approval_id"),
                    "last_sent_stage": max_row.get("escalation_stage")}
        stamp = _created_at(max_row)
        now = now_utc or datetime.now(timezone.utc)
        if stamp and now - stamp < timedelta(hours=cooldown_hours):
            release = (stamp + timedelta(hours=cooldown_hours)).isoformat()
            return {"status": "COOLDOWN",
                    "reason_code": "COOLDOWN_ACTIVE",
                    "cooldown_until": release,
                    "last_sent_stage": max_row.get("escalation_stage"),
                    "last_sent_at": stamp.isoformat()}

    return {"status": "ELIGIBLE", "reason_code": None}


@school_scoped
def scan_attendance_issues(
    school_id: str = "default", *,
    since: Any = None,
    until: Any = None,
    grade_level: Optional[int] = None,
    min_stage: str = DEFAULT_MIN_STAGE,
    channel: str = "email",
    include_sen_support: bool = True,
    include_lateness: bool = True,
    late_threshold: Optional[int] = None,
    public_holidays: Optional[Iterable[Any]] = None,
    language: Optional[str] = None,
    limit: int = 500,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Read-only scan of unexcused absences and lateness patterns."""
    sid = str(school_id or "default")[:64]
    chan = _norm_channel(channel)
    min_stage_norm = _norm_stage(min_stage)
    min_index = _stage_index(min_stage_norm)
    today = (now_utc or datetime.now(timezone.utc)).date()
    since_date = _as_date(since) or (today - timedelta(days=DEFAULT_WINDOW_DAYS))
    until_date = _as_date(until) or today
    if since_date > until_date:
        raise ValueError("since must be on or before until")

    rows = _scan_rows(sid, since_date, until_date, grade_level, limit)
    ledger = _ledger_index(
        _ledger_rows(sid, [int(r["student_id"]) for r in rows])
    )
    holidays = load_public_holidays(
        public_holidays, school_id=sid, since=since_date, until=until_date)
    cooldown_hours = int(os.environ.get(
        "MSOE_ATTENDANCE_OUTREACH_COOLDOWN_HOURS", DEFAULT_COOLDOWN_HOURS))

    include_lateness = bool(include_lateness) or min_stage_norm == STAGE_LATE_PATTERN
    late_threshold_value = max(1, int(late_threshold or DEFAULT_LATE_THRESHOLD))

    def _base_issue(row: dict[str, Any], lang: str) -> dict[str, Any]:
        return {
            "student_id": int(row["student_id"]),
            "student_name": _student_name(row),
            "first_name": row.get("first_name"),
            "last_name": row.get("last_name"),
            "grade_level": row.get("grade_level"),
            "school_name": row.get("school_name"),
            "parent_full_name": row.get("parent_full_name"),
            "family_id": row.get("family_id"),
            "preferred_language": lang,
            "channel": chan,
            "to": _recipient_for(row, chan),
            "sen_exempt": bool(row.get("sen_exempt")),
            "priority": DEFAULT_PRIORITY,
            "window": {"since": since_date.isoformat(),
                       "until": until_date.isoformat()},
        }

    def _apply_status(issue: dict[str, Any],
                      status: dict[str, Any]) -> dict[str, Any]:
        issue.update({
            "recipient_present": status["status"] != "RECIPIENT_MISSING",
            "outreach_status": status["status"],
            "reason_code": status.get("reason_code"),
            "existing_approval_id": status.get("existing_approval_id"),
            "last_sent_stage": status.get("last_sent_stage"),
            "last_sent_at": status.get("last_sent_at"),
            "cooldown_until": status.get("cooldown_until"),
        })
        return issue

    issues: list[dict[str, Any]] = []
    for row in rows:
        lang = _norm_language(language, str(row.get("preferred_language") or "en"))
        absent_dates = _json_dates(row.get("absent_dates") or [])
        late_dates = _json_dates(row.get("late_dates") or [])

        if absent_dates and min_stage_norm != STAGE_LATE_PATTERN:
            effective = attendance_policy.compute_effective_absence_days(
                absent_dates, public_holidays=holidays)
            stage = attendance_policy.resolve_escalation_stage(
                effective["effective_days"],
                is_sen_exempt=bool(row.get("sen_exempt")),
            )["stage"]
            if (stage == attendance_policy.STAGE_SEN_SUPPORT_REVIEW
                    and not include_sen_support):
                stage = None
            if stage is not None and _stage_index(stage) >= min_index:
                status = _classify_issue(
                    row, stage=stage, absence_dates=absent_dates,
                    channel=chan, language=lang, ledger=ledger,
                    now_utc=now_utc, cooldown_hours=cooldown_hours,
                )
                issue = _base_issue(row, lang)
                issue.update({
                    "issue_type": "ABSENCE",
                    "late_count": 0,
                    "effective_days": effective["effective_days"],
                    "raw_days": effective["raw_days"],
                    "double_counted_dates": effective["double_counted_dates"],
                    "absence_dates": absent_dates,
                    "last_absence_date": absent_dates[-1],
                    "stage": stage,
                    "stage_label": STAGE_LABELS.get(stage, stage),
                    "stage_description": attendance_policy.resolve_escalation_stage(
                        effective["effective_days"],
                        is_sen_exempt=bool(row.get("sen_exempt")),
                    )["description"],
                })
                issues.append(_apply_status(issue, status))

        if include_lateness and len(late_dates) >= late_threshold_value:
            status = _classify_issue(
                row, stage=STAGE_LATE_PATTERN, absence_dates=late_dates,
                channel=chan, language=lang, ledger=ledger,
                now_utc=now_utc, cooldown_hours=cooldown_hours,
            )
            issue = _base_issue(row, lang)
            issue.update({
                "issue_type": "LATENESS",
                "late_count": len(late_dates),
                "effective_days": 0.0,
                "raw_days": 0,
                "double_counted_dates": [],
                "absence_dates": late_dates,
                "last_absence_date": late_dates[-1],
                "stage": STAGE_LATE_PATTERN,
                "stage_label": STAGE_LABELS[STAGE_LATE_PATTERN],
                "stage_description": (
                    f"{len(late_dates)} late arrival(s) in the current window. "
                    "A pattern notice, not a punitive escalation."
                ),
            })
            issues.append(_apply_status(issue, status))

    # ALAN-1 Day 5 (M3): a converging welfare case cancels the punitive ladder.
    # The scan stays read-only; staging applies the same rule again and `force`
    # cannot bypass it. An uncited case never suppresses anything.
    if issues:
        try:
            from alan.welfare import suppressed_student_ids
            suppressed = suppressed_student_ids(sid, now_utc=now_utc)
        except Exception:
            suppressed = {}
        if suppressed:
            for issue in issues:
                if str(issue.get("stage")) == attendance_policy.STAGE_SEN_SUPPORT_REVIEW:
                    continue
                case_ref = suppressed.get(int(issue["student_id"]))
                if not case_ref:
                    continue
                issue["outreach_status"] = "SUPPRESSED_WELFARE"
                issue["reason_code"] = "WELFARE_CONVERGENCE"
                issue["welfare_case_ref"] = case_ref

    issues.sort(key=lambda item: (-float(item["effective_days"]),
                                  int(item["student_id"])))
    by_stage: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for issue in issues:
        by_stage[issue["stage"]] = by_stage.get(issue["stage"], 0) + 1
        by_status[issue["outreach_status"]] = (
            by_status.get(issue["outreach_status"], 0) + 1
        )
    return {
        "status": "OK",
        "school_id": sid,
        "generated_at": (now_utc or datetime.now(timezone.utc)).isoformat(),
        "window": {"since": since_date.isoformat(),
                   "until": until_date.isoformat()},
        "channel": chan,
        "min_stage": min_stage_norm,
        "include_lateness": include_lateness,
        "late_threshold": late_threshold_value,
        "public_holidays": sorted(d.isoformat() for d in holidays),
        "count": len(issues),
        "counts_by_stage": by_stage,
        "counts_by_status": by_status,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

_COPY: dict[str, dict[str, Any]] = {
    "en": {
        "subject": {
            attendance_policy.STAGE_DAY_1: "[Attendance] Absence notice — {student} (Grade {grade})",
            attendance_policy.STAGE_DAY_3: "[Attendance] First written warning — {student} (Grade {grade})",
            attendance_policy.STAGE_DAY_6: "[Attendance] Second warning and counsellor meeting — {student} (Grade {grade})",
            attendance_policy.STAGE_DAY_10: "[Attendance] Final warning and guardian pledge — {student} (Grade {grade})",
            attendance_policy.STAGE_DAY_15: "[Attendance] Regulatory referral — {student} (Grade {grade})",
            attendance_policy.STAGE_SEN_SUPPORT_REVIEW: "[Attendance] Support review — {student} (Grade {grade})",
            STAGE_LATE_PATTERN: "[Attendance] Lateness pattern — {student} (Grade {grade})",
        },
        "opening": "Dear {parent},",
        "family_subject": "[Attendance] Family notice — {students}",
        "family_intro": (
            "Our records show attendance concerns for your children in the "
            "current attendance window ({since} to {until}):"
        ),
        "family_line": "• {student} (Grade {grade}): {evidence} — {stage}",
        "family_closing": (
            "Please contact the school office to discuss the next step. One "
            "consolidated notice covers all listed siblings."
        ),
        "evidence": (
            "Our records show that {student} (Grade {grade}, {school}) has "
            "{effective_days} effective absence day(s) across {raw_days} "
            "unexcused date(s) in the current attendance window "
            "({since} to {until})."
        ),
        "evidence_late": (
            "Our records show that {student} (Grade {grade}, {school}) has "
            "{late_count} late arrival(s) in the current attendance window "
            "({since} to {until})."
        ),
        "double": (
            "{count} date(s) are counted at double weight under the UAE "
            "attendance framework (a Friday or the school day adjacent to a "
            "public holiday)."
        ),
        "dates": "Absence dates: {dates}.",
        "dates_late": "Late arrival dates: {dates}.",
        "stage": {
            attendance_policy.STAGE_DAY_1: (
                "Under {policy}{clause}, this is the Day 1 notice. Please "
                "confirm the reason for the absence and submit an excuse "
                "through the school office if applicable."
            ),
            attendance_policy.STAGE_DAY_3: (
                "Under {policy}{clause}, this is the Day 3 first written "
                "warning. Please contact the attendance officer within 2 "
                "school days to confirm the reason and submit any medical or "
                "other excuse."
            ),
            attendance_policy.STAGE_DAY_6: (
                "Under {policy}{clause}, this is the Day 6 second warning. A "
                "school counsellor will contact you to agree an attendance "
                "support plan and review any barriers to attendance."
            ),
            attendance_policy.STAGE_DAY_10: (
                "Under {policy}{clause}, this is the Day 10 final warning. A "
                "guardian pledge meeting is required before any further "
                "escalation. Please contact the school office immediately."
            ),
            attendance_policy.STAGE_DAY_15: (
                "Under {policy}{clause}, this is the Day 15 regulatory "
                "referral stage. The school is required to refer the case "
                "through the emirate education portal (eSIS). Please contact "
                "the school immediately so we can discuss next steps."
            ),
            attendance_policy.STAGE_SEN_SUPPORT_REVIEW: (
                "This is a support review under the Students of Determination "
                "framework. The school will work with you on an individual "
                "support plan. This notice is not a punitive step and does not "
                "threaten enrolment, retention or transcripts."
            ),
            STAGE_LATE_PATTERN: (
                "Repeated late arrival reduces learning time and can affect the "
                "school day. Please contact the school office if there is a "
                "transport, work or family circumstance we should consider. "
                "This is a pattern notice, not a punitive escalation."
            ),
        },
        "closing": (
            "If you believe this record is incorrect, or you have a medical "
            "or other excuse to submit, please contact the school office "
            "promptly."
        ),
        "footer": (
            "This message was generated by Alchemist and approved by a named "
            "staff member before sending."
        ),
    },
    "ar": {
        "subject": {
            attendance_policy.STAGE_DAY_1: "[الحضور] إشعار غياب — {student} (الصف {grade})",
            attendance_policy.STAGE_DAY_3: "[الحضور] التحذير الكتابي الأول — {student} (الصف {grade})",
            attendance_policy.STAGE_DAY_6: "[الحضور] التحذير الثاني واجتماع المرشد — {student} (الصف {grade})",
            attendance_policy.STAGE_DAY_10: "[الحضور] التحذير النهائي وتعهد ولي الأمر — {student} (الصف {grade})",
            attendance_policy.STAGE_DAY_15: "[الحضور] إحالة تنظيمية — {student} (الصف {grade})",
            attendance_policy.STAGE_SEN_SUPPORT_REVIEW: "[الحضور] مراجعة دعم — {student} (الصف {grade})",
            STAGE_LATE_PATTERN: "[الحضور] نمط التأخر — {student} (الصف {grade})",
        },
        "opening": "عزيزي ولي الأمر {parent}،",
        "family_subject": "[الحضور] إشعار عائلي — {students}",
        "family_intro": (
            "تشير سجلاتنا إلى وجود ملاحظات حضور لأبنائكم في فترة الحضور "
            "الحالية ({since} إلى {until}):"
        ),
        "family_line": "• {student} (الصف {grade}): {evidence} — {stage}",
        "family_closing": (
            "يرجى التواصل مع مكتب المدرسة لمناقشة الخطوة التالية. يغطي هذا "
            "الإشعار الموحد جميع الأشقاء المذكورين."
        ),
        "evidence": (
            "تشير سجلاتنا إلى أن {student} (الصف {grade}، {school}) لديه "
            "{effective_days} يوم غياب فعلي عبر {raw_days} تاريخ غياب غير "
            "مبرر في فترة الحضور الحالية ({since} إلى {until})."
        ),
        "evidence_late": (
            "تشير سجلاتنا إلى أن {student} (الصف {grade}، {school}) لديه "
            "{late_count} حالة تأخر في فترة الحضور الحالية "
            "({since} إلى {until})."
        ),
        "double": (
            "يُحتسب {count} تاريخ بوزن مضاعف وفق إطار الحضور الاتحادي (يوم "
            "جمعة أو يوم مدرسي مجاور لعطلة رسمية)."
        ),
        "dates": "تواريخ الغياب: {dates}.",
        "dates_late": "تواريخ التأخر: {dates}.",
        "stage": {
            attendance_policy.STAGE_DAY_1: (
                "وفقاً لـ {policy}{clause}، هذا إشعار اليوم الأول. يرجى تأكيد "
                "سبب الغياب وتقديم العذر عبر مكتب المدرسة عند الاقتضاء."
            ),
            attendance_policy.STAGE_DAY_3: (
                "وفقاً لـ {policy}{clause}، هذا التحذير الكتابي الأول (اليوم "
                "الثالث). يرجى التواصل مع مسؤول الحضور خلال يومي دراسيين "
                "لتأكيد السبب وتقديم أي عذر طبي أو غيره."
            ),
            attendance_policy.STAGE_DAY_6: (
                "وفقاً لـ {policy}{clause}، هذا التحذير الثاني (اليوم السادس). "
                "سيتواصل معك مرشد المدرسة لاتفاق خطة دعم الحضور ومراجعة أي "
                "عوائق تحول دون الانتظام."
            ),
            attendance_policy.STAGE_DAY_10: (
                "وفقاً لـ {policy}{clause}، هذا التحذير النهائي (اليوم العاشر). "
                "يلزم عقد اجتماع تعهد ولي الأمر قبل أي تصعيد إضافي. يرجى "
                "التواصل مع مكتب المدرسة فوراً."
            ),
            attendance_policy.STAGE_DAY_15: (
                "وفقاً لـ {policy}{clause}، هذه مرحلة الإحالة التنظيمية (اليوم "
                "الخامس عشر). يتعين على المدرسة إحالة الحالة عبر بوابة التعليم "
                "في الإمارة (eSIS). يرجى التواصل مع المدرسة فوراً."
            ),
            attendance_policy.STAGE_SEN_SUPPORT_REVIEW: (
                "هذه مراجعة دعم ضمن إطار طلبة أصحاب الهمم. ستعمل المدرسة معك "
                "على خطة دعم فردية. هذا الإشعار ليس خطوة عقابية ولا يهدد "
                "الالتحاق أو الاستمرار أو كشوف الدرجات."
            ),
            STAGE_LATE_PATTERN: (
                "التأخر المتكرر يقلل من وقت التعلم وقد يؤثر على اليوم الدراسي. "
                "يرجى التواصل مع مكتب المدرسة إذا كانت هناك ظروف نقل أو عمل أو "
                "ظروف أسرية ينبغي مراعاتها. هذا إشعار بنمط التأخر وليس تصعيداً "
                "عقابياً."
            ),
        },
        "closing": (
            "إذا كنت تعتقد أن هذا السجل غير صحيح، أو لديك عذر طبي أو غيره، "
            "يرجى التواصل مع مكتب المدرسة في أقرب وقت."
        ),
        "footer": (
            "تم إنشاء هذه الرسالة بواسطة Alchemist واعتمدها موظف محدد بالاسم "
            "قبل الإرسال."
        ),
    },
}


def _format_dates(dates: Iterable[str], language: str) -> str:
    out: list[str] = []
    for raw in dates:
        parsed = _as_date(raw)
        if not parsed:
            continue
        if language == "ar":
            out.append(parsed.strftime("%d/%m/%Y"))
        else:
            out.append(parsed.strftime("%d %b %Y"))
    return ", ".join(out) or "—"


def _policy_clause(school_id: str) -> dict[str, Any]:
    if policy_pack is None:
        return {}
    try:
        return policy_pack.clause_for_risk(school_id, "CHRONIC_ATTENDANCE") or {}
    except Exception:
        return {}


def _template_facts(issue: dict[str, Any], *, stage: str, school_id: str,
                    family_student_ids: Optional[list[int]] = None) -> dict[str, str]:
    """Allowlisted template facts for one notice.

    Student identity is always an opaque tenant-scoped reference; the student
    name never enters this mapping.
    """
    if family_student_ids:
        student_ref = ", ".join(
            whatsapp_templates.opaque_student_ref(school_id, student_id)
            for student_id in family_student_ids
        )
    else:
        student_ref = whatsapp_templates.opaque_student_ref(
            school_id, issue.get("student_id"))
    dates = [str(value)[:10] for value in (issue.get("absence_dates") or [])
             if value]
    window = issue.get("window") or {}
    return {
        "student_ref": student_ref,
        "student_refs": student_ref,
        "stage": str(stage),
        "date": (dates[-1] if dates else str(window.get("until") or ""))[:10],
        "effective_days": f"{float(issue.get('effective_days') or 0):.1f}",
        "late_count": str(int(issue.get("late_count") or 0)),
        "window_start": str(window.get("since") or "")[:10],
        "window_end": str(window.get("until") or "")[:10],
    }


@school_scoped
def _resolve_provider_template(
    school_id: str, stage: str, language: str, issue: dict[str, Any], *,
    kind: str = "attendance",
    family_student_ids: Optional[list[int]] = None,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Resolve the tenant's APPROVED template and build safe variables.

    Returns ``(provider_template, refusal)``.  A refusal is a plain-English
    typed detail; callers must not stage a WhatsApp send when it is present.
    """
    result = whatsapp_templates.lookup(
        school_id, stage, language, kind=kind)
    if not result.approved:
        return None, {
            "code": "WHATSAPP_TEMPLATE_NOT_APPROVED",
            "registry_code": result.code,
            "detail": (
                f"{result.detail} Nothing was staged or sent. Ask the WhatsApp "
                "administrator to approve the template in Meta Business "
                "Manager, record it as APPROVED in the template registry, and "
                "retry."
            ),
            "school_id": str(school_id)[:64],
            "stage": str(stage),
            "language": str(language),
            "kind": kind,
        }
    record = result.record
    try:
        values = whatsapp_templates.build_variables(
            record,
            _template_facts(issue, stage=stage, school_id=school_id,
                            family_student_ids=family_student_ids),
        )
    except whatsapp_templates.TemplateVariableError as exc:
        return None, {
            "code": "WHATSAPP_TEMPLATE_VARIABLE_REFUSED",
            "registry_code": exc.code,
            "detail": exc.message,
            "school_id": str(school_id)[:64],
            "stage": str(stage),
            "language": str(language),
            "kind": kind,
        }
    return {
        "name": record.name,
        "language": record.language,
        "stage": str(stage),
        "kind": kind,
        "status": record.status,
        "variable_names": list(record.variables),
        "variables": list(values),
        "source": record.source,
    }, None


_TEMPLATE_REFUSAL_CODES = frozenset({
    "WHATSAPP_TEMPLATE_NOT_APPROVED",
    "WHATSAPP_TEMPLATE_VARIABLE_REFUSED",
})


def _template_refusal_events(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in items
            if str(item.get("reason_code")) in _TEMPLATE_REFUSAL_CODES]


def _apply_template_refusal(outcome: dict[str, Any],
                            items: list[dict[str, Any]]) -> dict[str, Any]:
    """Add a typed batch-level refusal while keeping per-item detail."""
    refusals = _template_refusal_events(items)
    if refusals and "refusal_code" not in outcome:
        refusal = refusals[0]
        outcome["refusal_code"] = "WHATSAPP_TEMPLATE_NOT_APPROVED"
        outcome["detail"] = str(
            (refusal.get("template_refusal") or {}).get("detail")
            or refusal.get("detail")
            or "No APPROVED WhatsApp template is registered; nothing was "
               "staged or sent."
        )
    return outcome


@school_scoped
def render_attendance_notice(
    issue: dict[str, Any], *,
    channel: str,
    language: str,
    school_id: str,
    now_utc: Optional[datetime] = None,
    priority: str = DEFAULT_PRIORITY,
    known_student_names: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Render one deterministic attendance notice in the requested language."""
    chan = _norm_channel(channel)
    lang = _norm_language(language)
    stage = str(issue.get("stage") or DEFAULT_MIN_STAGE)
    copy = _COPY[lang]
    clause = _policy_clause(school_id)
    policy_title = str(clause.get("policy_title") or "the school attendance policy")
    clause_no = str(clause.get("clause_number") or "").strip()
    clause_ref = f", clause {clause_no}" if clause_no else ""
    student = str(issue.get("student_name") or "the student").strip()
    parent = str(issue.get("parent_full_name") or "Parent/Guardian").strip()
    grade = issue.get("grade_level")
    grade_text = str(grade) if grade is not None else "—"
    school = str(issue.get("school_name") or "the school")
    effective_days = float(issue.get("effective_days") or 0.0)
    raw_days = int(issue.get("raw_days") or len(issue.get("absence_dates") or []))
    dates = list(issue.get("absence_dates") or [])
    window = issue.get("window") or {}
    since = str(window.get("since") or "—")
    until = str(window.get("until") or "—")
    double_count = len(issue.get("double_counted_dates") or [])
    late_count = int(issue.get("late_count") or 0)
    is_late = stage == STAGE_LATE_PATTERN

    lines = [copy["opening"].format(parent=parent), ""]
    if is_late:
        lines.append(copy["evidence_late"].format(
            student=student, grade=grade_text, school=school,
            late_count=late_count, since=since, until=until,
        ))
    else:
        lines.append(copy["evidence"].format(
            student=student, grade=grade_text, school=school,
            effective_days=f"{effective_days:.1f}", raw_days=raw_days,
            since=since, until=until,
        ))
        if double_count:
            lines.append(copy["double"].format(count=double_count))
    lines.extend([
        "",
        copy["stage"][stage].format(
            policy=policy_title, clause=clause_ref,
        ),
        "",
        (copy["dates_late"] if is_late else copy["dates"]).format(
            dates=_format_dates(dates, lang)),
        "",
        copy["closing"],
    ])
    if chan == "email":
        lines.extend(["", copy["footer"]])
    body_text = "\n".join(lines)

    allowed = {student, parent} - {""}
    scrubbed = pii_guard.strip_pii_for_broadcast(
        body_text,
        allowed_student_names=allowed,
        school_id=str(school_id)[:64],
        actor="attendance_comms",
        known_student_names=known_student_names,
    )
    sanitized = scrubbed["sanitized_text"]
    if lang == "ar":
        sanitized = "\u202B" + sanitized + "\u202C"
    html_body = (
        f'<div dir="{"rtl" if lang == "ar" else "ltr"}" lang="{lang}">'
        f"{html.escape(sanitized).replace(chr(10), '<br>')}</div>"
    )
    subject = copy["subject"][stage].format(
        student=student, grade=grade_text)
    curfew = curfew_guard.evaluate_curfew_window(
        now_utc, priority=priority)
    provider_template, template_refusal = _resolve_provider_template(
        school_id, stage, lang, issue, kind="attendance")
    return {
        "status": "OK",
        "channel": chan,
        "language": lang,
        "direction": "rtl" if lang == "ar" else "ltr",
        "subject": subject,
        "body": sanitized,
        "html_body": html_body,
        "priority": str(priority or DEFAULT_PRIORITY).upper(),
        "stage": stage,
        "allowed_now": curfew["allowed_now"],
        "release_at_utc": curfew.get("release_at_utc"),
        "curfew_reason": curfew.get("reason"),
        "redaction_count": scrubbed["redaction_count"],
        "redacted_types": scrubbed["redacted_types"],
        "policy_title": policy_title,
        "clause_number": clause_no or None,
        "provider_template": provider_template,
        "template_refusal": template_refusal,
    }


@school_scoped
def render_family_attendance_notice(
    issues: list[dict[str, Any]], *,
    channel: str,
    language: str,
    school_id: str,
    now_utc: Optional[datetime] = None,
    priority: str = DEFAULT_PRIORITY,
    known_student_names: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Render one consolidated notice for same-stage siblings."""
    if not issues:
        raise ValueError("at least one sibling issue is required")
    chan = _norm_channel(channel)
    lang = _norm_language(language)
    first = issues[0]
    copy = _COPY[lang]
    stage = str(first.get("stage") or DEFAULT_MIN_STAGE)
    clause = _policy_clause(school_id)
    policy_title = str(clause.get("policy_title") or "the school attendance policy")
    clause_no = str(clause.get("clause_number") or "").strip()
    clause_ref = f", clause {clause_no}" if clause_no else ""
    parent = str(first.get("parent_full_name") or "Parent/Guardian").strip()
    window = first.get("window") or {}
    since = str(window.get("since") or "—")
    until = str(window.get("until") or "—")
    names = [str(issue.get("student_name") or "the student") for issue in issues]

    lines = [
        copy["opening"].format(parent=parent),
        "",
        copy["family_intro"].format(since=since, until=until),
        "",
    ]
    evidence_summary: list[str] = []
    for issue in issues:
        if issue.get("issue_type") == "LATENESS":
            evidence = (
                f"{int(issue.get('late_count') or 0)} late arrival(s)")
        else:
            evidence = (
                f"{float(issue.get('effective_days') or 0):.1f} effective "
                f"absence day(s) across {int(issue.get('raw_days') or 0)} "
                "unexcused date(s)")
        evidence_summary.append(evidence)
        lines.append(copy["family_line"].format(
            student=str(issue.get("student_name") or "the student"),
            grade=str(issue.get("grade_level") or "—"),
            evidence=evidence,
            stage=STAGE_LABELS.get(stage, stage),
        ))
    lines.extend([
        "",
        copy["stage"][stage].format(policy=policy_title, clause=clause_ref),
        "",
        copy["family_closing"],
    ])
    if chan == "email":
        lines.extend(["", copy["footer"]])
    body_text = "\n".join(lines)

    allowed = {str(issue.get("student_name") or "") for issue in issues}
    allowed.add(parent)
    allowed.discard("")
    scrubbed = pii_guard.strip_pii_for_broadcast(
        body_text,
        allowed_student_names=allowed,
        school_id=str(school_id)[:64],
        actor="attendance_comms_family",
        known_student_names=known_student_names,
    )
    sanitized = scrubbed["sanitized_text"]
    if lang == "ar":
        sanitized = "\u202B" + sanitized + "\u202C"
    html_body = (
        f'<div dir="{"rtl" if lang == "ar" else "ltr"}" lang="{lang}">'
        f"{html.escape(sanitized).replace(chr(10), '<br>')}</div>"
    )
    subject = copy["family_subject"].format(students=", ".join(names))
    curfew = curfew_guard.evaluate_curfew_window(now_utc, priority=priority)
    provider_template, template_refusal = _resolve_provider_template(
        school_id, stage, lang, first, kind="family",
        family_student_ids=[int(issue["student_id"]) for issue in issues])
    return {
        "status": "OK",
        "channel": chan,
        "language": lang,
        "direction": "rtl" if lang == "ar" else "ltr",
        "subject": subject,
        "body": sanitized,
        "html_body": html_body,
        "priority": str(priority or DEFAULT_PRIORITY).upper(),
        "stage": stage,
        "allowed_now": curfew["allowed_now"],
        "release_at_utc": curfew.get("release_at_utc"),
        "curfew_reason": curfew.get("reason"),
        "redaction_count": scrubbed["redaction_count"],
        "redacted_types": scrubbed["redacted_types"],
        "policy_title": policy_title,
        "clause_number": clause_no or None,
        "consolidated": True,
        "student_ids": [int(issue["student_id"]) for issue in issues],
        "students": [
            {
                "student_id": int(issue["student_id"]),
                "student_name": issue.get("student_name"),
                "grade_level": issue.get("grade_level"),
                "stage": stage,
                "effective_days": issue.get("effective_days"),
                "late_count": int(issue.get("late_count") or 0),
                "absence_dates": issue.get("absence_dates") or [],
                "outreach_key": issue.get("outreach_key"),
            }
            for issue in issues
        ],
        "provider_template": provider_template,
        "template_refusal": template_refusal,
    }


# ---------------------------------------------------------------------------
# Ledger writes
# ---------------------------------------------------------------------------

def stage_index(stage: Optional[str]) -> int:
    """Public wrapper for the escalation ordering used by preflight."""
    return _stage_index(stage)


@school_scoped
def lookup_outreach(school_id: str, key: str) -> Optional[dict[str, Any]]:
    """Read one ledger row, or ``None`` when the ledger is unavailable."""
    if not key:
        return None
    try:
        return _fetch_ledger_by_key(school_id, key)
    except Exception:
        return None


@school_scoped
def _fetch_ledger_by_key(school_id: str, key: str) -> Optional[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT outreach_id, student_id, outreach_key, channel,
                       escalation_stage, effective_days, absence_dates,
                       language, status, approval_id, outbox_id,
                       provider_message_id, last_error, created_at, sent_at,
                       delivered_at, read_at
                FROM attendance_outreach
                WHERE school_id=%s AND outreach_key=%s
                """,
                (str(school_id)[:64], key),
            )
            row = cur.fetchone()
            return _row_dict(row, cur) if row else None
    finally:
        conn.close()


@school_scoped
def _claim_ledger(school_id: str, *, batch_id: str, student_id: int,
                  outreach_key: str, channel: str, stage: str,
                  effective_days: float, absence_dates: list[str],
                  language: str) -> tuple[bool, dict[str, Any]]:
    """Claim the ledger row for this outreach, or report the existing one.

    A ``FAILED``/``REJECTED`` row may be re-claimed for a retry. A ``STAGED``
    or ``SENT`` row blocks the stage call, which is what prevents duplicate
    approvals under a concurrent scan.
    """
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO attendance_outreach (
                    batch_id, school_id, student_id, outreach_key, channel,
                    escalation_stage, effective_days, absence_dates, language,
                    status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,'STAGED')
                ON CONFLICT (outreach_key) DO NOTHING
                RETURNING outreach_id, batch_id, school_id, student_id,
                          outreach_key, channel, escalation_stage,
                          effective_days, absence_dates, language, status,
                          approval_id, outbox_id, provider_message_id,
                          last_error, created_at, sent_at, delivered_at,
                          read_at
                """,
                (batch_id, str(school_id)[:64], int(student_id),
                 outreach_key, channel, stage, float(effective_days),
                 json.dumps(sorted(absence_dates)), language),
            )
            row = cur.fetchone()
            if row is not None:
                conn.commit()
                return True, _row_dict(row, cur)
            cur.execute(
                """
                UPDATE attendance_outreach
                SET batch_id=%s, status='STAGED', approval_id=NULL,
                    outbox_id=NULL, last_error=NULL, updated_at=NOW()
                WHERE school_id=%s AND outreach_key=%s
                  AND status IN ('FAILED','REJECTED')
                RETURNING outreach_id, batch_id, school_id, student_id,
                          outreach_key, channel, escalation_stage,
                          effective_days, absence_dates, language, status,
                          approval_id, outbox_id, provider_message_id,
                          last_error, created_at, sent_at, delivered_at,
                          read_at
                """,
                (batch_id, str(school_id)[:64], outreach_key),
            )
            row = cur.fetchone()
            conn.commit()
            if row is not None:
                return True, _row_dict(row, cur)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    existing = _fetch_ledger_by_key(school_id, outreach_key)
    if existing is None:
        raise RuntimeError(
            f"attendance_outreach row {outreach_key} disappeared during claim")
    return False, existing


@school_scoped
def _claim_ledger_batch(
    school_id: str, *, batch_id: str, items: list[dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], Optional[str]]:
    """Claim every ledger row for a consolidated sibling notice atomically.

    Returns ``(claimed, rows, duplicate_key)``.  A ``STAGED`` or ``SENT`` row
    for any sibling blocks the whole family notice, so a partial family send is
    impossible.
    """
    if not items:
        return True, [], None
    sid = str(school_id or "default")[:64]
    keys = [str(item["outreach_key"]) for item in items]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_LEDGER_COLUMNS} FROM attendance_outreach "
                "WHERE school_id=%s AND outreach_key = ANY(%s) FOR UPDATE",
                (sid, keys),
            )
            existing_rows = [_row_dict(row, cur) for row in cur.fetchall()]
            existing = {str(row["outreach_key"]): row for row in existing_rows}
            for item in items:
                row = existing.get(str(item["outreach_key"]))
                if row and str(row.get("status") or "").upper() in {
                        "STAGED", "SENT"}:
                    conn.rollback()
                    return False, existing_rows, str(item["outreach_key"])
            for item in items:
                key = str(item["outreach_key"])
                row = existing.get(key)
                if row and str(row.get("status") or "").upper() in {
                        "FAILED", "REJECTED"}:
                    cur.execute(
                        """
                        UPDATE attendance_outreach
                        SET batch_id=%s, status='STAGED', approval_id=NULL,
                            outbox_id=NULL, last_error=NULL, updated_at=NOW()
                        WHERE school_id=%s AND outreach_key=%s
                        """,
                        (batch_id, sid, key),
                    )
                elif row is None:
                    cur.execute(
                        """
                        INSERT INTO attendance_outreach (
                            batch_id, school_id, student_id, outreach_key,
                            channel, escalation_stage, effective_days,
                            absence_dates, language, status
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,'STAGED')
                        ON CONFLICT (outreach_key) DO NOTHING
                        """,
                        (batch_id, sid, int(item["student_id"]), key,
                         item["channel"], item["stage"],
                         float(item["effective_days"]),
                         json.dumps(sorted(item["absence_dates"])),
                         item["language"]),
                    )
            cur.execute(
                f"SELECT {_LEDGER_COLUMNS} FROM attendance_outreach "
                "WHERE school_id=%s AND outreach_key = ANY(%s) "
                "ORDER BY outreach_id FOR UPDATE",
                (sid, keys),
            )
            claimed_rows = [_row_dict(row, cur) for row in cur.fetchall()]
            conflict = [
                row for row in claimed_rows
                if str(row.get("batch_id") or "") != batch_id
                or str(row.get("status") or "").upper() != "STAGED"
            ]
            if conflict:
                conn.rollback()
                return False, claimed_rows, str(
                    conflict[0].get("outreach_key") or "")
            conn.commit()
            return True, claimed_rows, None
    except Exception as exc:
        conn.rollback()
        if (pg_errors is not None
                and isinstance(exc, getattr(pg_errors, "UniqueViolation", ()))):
            return False, [], None
        raise
    finally:
        conn.close()


@school_scoped
def _attach_approval(school_id: str, key: str, approval_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE attendance_outreach SET approval_id=%s, updated_at=NOW() "
                "WHERE school_id=%s AND outreach_key=%s",
                (approval_id, str(school_id)[:64], key),
            )
        conn.commit()
    finally:
        conn.close()


@school_scoped
def _set_status_by_key(school_id: str, key: str, status: str, *,
                       outbox_id: Optional[int] = None,
                       approval_id: Optional[str] = None,
                       provider_message_id: Optional[str] = None,
                       error: Optional[str] = None) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE attendance_outreach
                SET status=%s, updated_at=NOW(),
                    outbox_id=COALESCE(%s, outbox_id),
                    approval_id=COALESCE(%s, approval_id),
                    provider_message_id=COALESCE(%s, provider_message_id),
                    last_error=%s,
                    sent_at=CASE WHEN %s='SENT' THEN NOW() ELSE sent_at END
                WHERE school_id=%s AND outreach_key=%s
                """,
                (status, outbox_id, approval_id, provider_message_id, error,
                 status, str(school_id)[:64], key),
            )
            changed = cur.rowcount
        conn.commit()
        return int(changed)
    finally:
        conn.close()


def _outreach_keys(payload: dict[str, Any]) -> list[str]:
    keys = payload.get("outreach_keys") or []
    if keys:
        return [str(key) for key in keys if key]
    key = str(payload.get("outreach_key") or "")
    return [key] if key else []


# Phase C2: mark_outreach_* take no school_id parameter (payload-derived
# sid); they delegate to @_set_status_by_key(sid, ...) below/above, which
# is @school_scoped — the tenant scope comes from that decorated helper,
# not from a new parameter threaded in here.
def mark_outreach_sent(payload: dict[str, Any], action_id: str,
                       outbox_id: int,
                       provider_message_id: Optional[str] = None) -> int:
    """Flip a staged outreach (or a consolidated sibling set) to SENT."""
    sid = str(payload.get("school_id") or "default")
    total = 0
    for key in _outreach_keys(payload):
        total += _set_status_by_key(
            sid, key, "SENT", outbox_id=outbox_id, approval_id=action_id,
            provider_message_id=provider_message_id,
        )
    return total


def mark_outreach_failed(payload: dict[str, Any], error: str) -> int:
    sid = str(payload.get("school_id") or "default")
    total = 0
    for key in _outreach_keys(payload):
        total += _set_status_by_key(
            sid, key, "FAILED",
            approval_id=str(payload.get("approval_id") or "") or None,
            error=str(error)[:4000],
        )
    return total


def mark_outreach_rejected(payload: dict[str, Any]) -> int:
    sid = str(payload.get("school_id") or "default")
    total = 0
    for key in _outreach_keys(payload):
        total += _set_status_by_key(
            sid, key, "REJECTED",
            approval_id=str(payload.get("approval_id") or "") or None,
        )
    return total


def _receipt_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value not in (None, ""):
        text = str(value).strip()
        if text.isdigit():
            try:
                return datetime.fromtimestamp(int(text), tz=timezone.utc)
            except (OSError, OverflowError, ValueError):
                pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def school_for_provider_message(provider_message_id: str) -> Optional[str]:
    """Resolve the school that owns a provider message id.

    A webhook receipt must never trust a body-supplied ``school_id``: the
    provider id is the only fact the signature actually vouches for. Returns
    ``None`` when the id is unknown to every school.

    Genuinely cross-tenant discovery on the system connection — the
    tenant is the *result* of this lookup, so no school scope can be set
    before it. Returns only the owning ``school_id``; callers then apply
    the receipt under ``tenant_scope`` of that school (see
    :func:`record_delivery_receipt`'s ``@school_scoped``).
    """
    key = str(provider_message_id or "").strip()
    if not key:
        return None
    conn = system_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school_id FROM attendance_outreach "
                "WHERE provider_message_id=%s ORDER BY outreach_id LIMIT 1",
                (key,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return str(row[0])[:64] if row and row[0] else None


@school_scoped
def record_delivery_receipt(
    school_id: str, provider_message_id: str, status: str, *,
    occurred_at: Any = None, actor: str = "whatsapp_receipt",
) -> dict[str, Any]:
    """Apply a provider receipt without ever downgrading a later state.

    ``SENT`` → ``DELIVERED`` → ``READ`` is monotonic. A ``FAILED`` receipt is
    applied only while the row is still ``SENT``; a read receipt is terminal.
    """
    key = str(provider_message_id or "").strip()
    if not key:
        return {"updated": 0, "reason": "MISSING_MESSAGE_ID"}
    status_norm = str(status or "").strip().upper()
    if status_norm not in {"SENT", "DELIVERED", "READ", "FAILED"}:
        return {"updated": 0, "reason": "UNKNOWN_STATUS"}
    sid = str(school_id or "default")[:64]
    stamp = _receipt_time(occurred_at)
    conn = _connect()
    updated_ids: list[int] = []
    previous_states: dict[int, str] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT outreach_id, status FROM attendance_outreach
                WHERE school_id=%s AND provider_message_id=%s
                ORDER BY outreach_id
                """,
                (sid, key),
            )
            rows = cur.fetchall()
            if not rows:
                return {"updated": 0, "reason": "NOT_FOUND",
                        "provider_message_id": key}
            for raw_id, raw_status in rows:
                outreach_id = int(raw_id)
                current = str(raw_status or "").upper()
                if status_norm == "FAILED" and current in {"READ", "DELIVERED"}:
                    continue
                if status_norm == "DELIVERED" and current == "READ":
                    continue
                cur.execute(
                    """
                    UPDATE attendance_outreach
                    SET status=%s,
                        delivered_at=CASE
                            WHEN %s IN ('DELIVERED','READ')
                            THEN COALESCE(delivered_at, %s)
                            ELSE delivered_at END,
                        read_at=CASE
                            WHEN %s='READ' THEN COALESCE(read_at, %s)
                            ELSE read_at END,
                        updated_at=NOW()
                    WHERE outreach_id=%s
                    """,
                    (status_norm, status_norm, stamp, status_norm, stamp,
                     outreach_id),
                )
                updated_ids.append(outreach_id)
                previous_states[outreach_id] = current
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if not updated_ids:
        return {"updated": 0, "reason": "TERMINAL", "status": status_norm,
                "provider_message_id": key}
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT, action="attendance.outreach.receipt",
        outcome=status_norm, actor=actor, school_id=sid,
        detail={"outreach_ids": updated_ids,
                "provider_message_id": key,
                "previous_statuses": previous_states,
                "status": status_norm,
                "occurred_at": stamp.isoformat()},
    )
    return {"updated": len(updated_ids), "outreach_ids": updated_ids,
            "provider_message_id": key, "status": status_norm}


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def _preview_item(issue: dict[str, Any], *, channel: str, language: str,
                  school_id: str, now_utc: Optional[datetime],
                  known_names: Optional[set[str]],
                  priority: str) -> dict[str, Any]:
    notice = render_attendance_notice(
        issue, channel=channel, language=language, school_id=school_id,
        now_utc=now_utc, priority=priority,
        known_student_names=known_names,
    )
    return {
        "student_id": issue["student_id"],
        "student_name": issue["student_name"],
        "grade_level": issue.get("grade_level"),
        "stage": issue["stage"],
        "channel": channel,
        "language": language,
        "to": issue.get("to"),
        "effective_days": issue["effective_days"],
        "absence_dates": issue["absence_dates"],
        "outreach_status": issue["outreach_status"],
        "reason_code": issue.get("reason_code"),
        "allowed_now": notice["allowed_now"],
        "release_at_utc": notice["release_at_utc"],
        "subject": notice["subject"] if channel == "email" else None,
        "body": notice["body"],
        "notice": notice,
    }


@school_scoped
def stage_attendance_outreach(
    school_id: str = "default", *,
    approval_store: Any,
    actor: str = "attendance_comms",
    student_ids: Optional[list[int]] = None,
    grade_level: Optional[int] = None,
    since: Any = None,
    until: Any = None,
    min_stage: str = DEFAULT_MIN_STAGE,
    channel: str = "email",
    language: Optional[str] = None,
    priority: str = DEFAULT_PRIORITY,
    include_sen_support: bool = True,
    include_lateness: bool = True,
    late_threshold: Optional[int] = None,
    consolidate_family: bool = False,
    dry_run: bool = False,
    force: bool = False,
    batch_label: Optional[str] = None,
    public_holidays: Optional[Iterable[Any]] = None,
    now_utc: Optional[datetime] = None,
    consent_policy_slug: Optional[str] = None,
    data_health: bool = False,
) -> dict[str, Any]:
    """Stage a batch of attendance notices for human approval.

    The function never sends. ``dry_run`` (or the
    ``MSOE_ATTENDANCE_OUTREACH_ENABLED=0`` switch) returns the rendered previews
    without creating approval or ledger rows.

    ``data_health=True`` (or ``MSOE_DATA_HEALTH_BREAKER=on``) adds the M5
    bad-data-day check: a grade whose register is incomplete, and a school
    whose SIS sync is stale, are refused by name. ``force`` cannot bypass it.

    ``consent_policy_slug`` is an ALAN-1 Day 15 addition: when supplied it is
    copied into the staged payload so approval time re-checks the same consent
    record. It defaults to ``None``, so the attendance page's payloads are
    unchanged.
    """
    ensure_attendance_schema()
    sid = str(school_id or "default")[:64]
    chan = _norm_channel(channel)
    priority_norm = str(priority or DEFAULT_PRIORITY).strip().upper()
    min_stage_norm = _norm_stage(min_stage)
    if student_ids and len(student_ids) > MAX_BATCH:
        raise ValueError(
            f"student_ids has {len(student_ids)} entries; the batch limit is "
            f"{MAX_BATCH}."
        )
    preview_only = bool(dry_run) or not _outreach_enabled()
    batch_id = _new_batch_id(now_utc)
    scan = scan_attendance_issues(
        sid, since=since, until=until, grade_level=grade_level,
        min_stage=min_stage_norm, channel=chan,
        include_sen_support=include_sen_support,
        include_lateness=include_lateness, late_threshold=late_threshold,
        public_holidays=public_holidays, language=language, now_utc=now_utc,
    )
    issues = scan["issues"]
    if student_ids:
        wanted = {int(i) for i in student_ids}
        issues = [i for i in issues if int(i["student_id"]) in wanted]
    truncated = len(issues) > MAX_BATCH
    if truncated:
        issues = issues[:MAX_BATCH]

    # ALAN-1 Day 5 (M5): bad-data-day circuit breaker. Off unless requested in
    # code or enabled by MSOE_DATA_HEALTH_BREAKER=on. It refuses the affected
    # grades only; other grades in the same batch still process.
    try:
        from alan.data_health import NON_BYPASSABLE as _UPSTREAM_CODES
        from alan.data_health import blocked_grades, enabled as _health_enabled
        breaker_on = bool(data_health) or _health_enabled(None)
    except Exception:  # pragma: no cover - the module ships with the repo
        _UPSTREAM_CODES = frozenset({"UPSTREAM_REGISTER_INCOMPLETE",
                                     "SIS_SYNC_STALE"})
        blocked_grades = None
        breaker_on = bool(data_health)
    blocked_codes: set[str] = set()
    if breaker_on and issues and blocked_grades is not None:
        try:
            blocked = blocked_grades(
                sid,
                sorted({int(i.get("grade_level") or 0) for i in issues}),
                now_utc=now_utc,
            )
        except Exception:
            blocked = {}
        if blocked:
            for issue in issues:
                code = blocked.get(int(issue.get("grade_level") or 0))
                if not code:
                    continue
                issue["outreach_status"] = "REFUSED_UPSTREAM"
                issue["reason_code"] = code
                issue["data_health_blocked"] = True
                blocked_codes.add(str(code))
    if not issues:
        return {
            "status": "EMPTY", "batch_id": batch_id, "school_id": sid,
            "channel": chan, "dry_run": preview_only, "count": 0,
            "truncated": truncated,
            "counts": {"staged": 0, "duplicate": 0, "refused": 0,
                       "skipped": 0, "error": 0},
            "items": [],
            "detail": "No attendance issues matched the requested window.",
        }

    channel_status = messaging.channel_status(chan)
    known_names = pii_guard.load_known_student_names(sid)
    counts = {"staged": 0, "duplicate": 0, "refused": 0, "skipped": 0,
              "error": 0, "suppressed": 0}
    suppressed_refs: list[str] = []
    items: list[dict[str, Any]] = []

    if preview_only or not channel_status["configured"]:
        for issue in issues:
            lang = _norm_language(language, issue.get("preferred_language") or "en")
            item = _preview_item(
                issue, channel=chan, language=lang, school_id=sid,
                now_utc=now_utc, known_names=known_names,
                priority=priority_norm,
            )
            template_refusal = (item.get("notice") or {}).get("template_refusal")
            item["template_refusal"] = template_refusal
            if (channel_status["configured"] and chan == "whatsapp"
                    and (template_refusal
                         or not (item.get("notice") or {}).get(
                             "provider_template"))):
                # No approved Meta template = no staging, not free text.
                refusal = template_refusal or {
                    "code": "WHATSAPP_TEMPLATE_NOT_APPROVED",
                    "detail": "No APPROVED WhatsApp template was resolved; "
                              "nothing was staged or sent.",
                }
                item["status"] = "REFUSED"
                item["reason_code"] = str(
                    refusal.get("code")
                    or "WHATSAPP_TEMPLATE_NOT_APPROVED")
                item["detail"] = refusal.get("detail")
                counts["refused"] += 1
            elif channel_status["configured"]:
                item["status"] = issue["outreach_status"]
                if item["status"] == "ELIGIBLE":
                    counts["staged"] += 1
                elif item["status"] == "DUPLICATE":
                    counts["duplicate"] += 1
                elif item["status"] == "SUPPRESSED_WELFARE":
                    # A welfare convergence case cancels the punitive notice.
                    item["reason_code"] = "WELFARE_CONVERGENCE"
                    counts["suppressed"] += 1
                    ref = issue.get("welfare_case_ref")
                    if ref and ref not in suppressed_refs:
                        suppressed_refs.append(str(ref))
                elif item["status"] == "REFUSED_UPSTREAM":
                    # M5: the register or the SIS is not fit to send from.
                    counts["refused"] += 1
                elif item["status"] == "RECIPIENT_MISSING":
                    counts["refused"] += 1
                else:
                    counts["skipped"] += 1
            else:
                item["status"] = "REFUSED"
                item["reason_code"] = "CHANNEL_NOT_CONFIGURED"
                counts["refused"] += 1
            items.append(item)
        outcome = {
            "status": "DRY_RUN" if preview_only else "REFUSED",
            "batch_id": batch_id, "school_id": sid, "channel": chan,
            "dry_run": preview_only, "batch_label": batch_label,
            "truncated": truncated,
            "count": len(items), "counts": counts, "items": items,
        }
        if not channel_status["configured"]:
            outcome["refusal_code"] = "CHANNEL_NOT_CONFIGURED"
            outcome["detail"] = channel_status["detail"]
        _apply_template_refusal(outcome, items)
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="attendance.outreach.stage",
            outcome=outcome["status"], actor=actor, school_id=sid,
            detail={"batch_id": batch_id, "channel": chan,
                    "count": len(items), "counts": counts,
                    "suppressed_cases": suppressed_refs,
                    "blocked_codes": sorted(blocked_codes),
                    "template_refused": len(
                        _template_refusal_events(items)),
                    "dry_run": preview_only,
                    "batch_label": batch_label},
        )
        return outcome

    units: list[list[dict[str, Any]]] = [[issue] for issue in issues]
    if consolidate_family:
        groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        units = []
        for issue in issues:
            lang = _norm_language(language, issue.get("preferred_language") or "en")
            family_id = issue.get("family_id")
            if (family_id and issue.get("issue_type") == "ABSENCE"
                    and issue.get("outreach_status") == "ELIGIBLE"):
                key_tuple = (family_id, issue.get("stage"), issue.get("to"), lang)
                groups.setdefault(key_tuple, []).append(issue)
            else:
                units.append([issue])
        for group in groups.values():
            units.append(group)

    for unit in units:
        issue = unit[0]
        lang = _norm_language(language, issue.get("preferred_language") or "en")
        status = issue["outreach_status"]

        if len(unit) > 1:
            student_ids = [int(item["student_id"]) for item in unit]
            keys: list[str] = []
            ledger_items: list[dict[str, Any]] = []
            for item in unit:
                item_key = _outreach_key(
                    sid, int(item["student_id"]), item["stage"],
                    item["absence_dates"], chan, lang,
                )
                item["outreach_key"] = item_key
                keys.append(item_key)
                ledger_items.append({
                    "student_id": int(item["student_id"]),
                    "outreach_key": item_key,
                    "channel": chan,
                    "stage": item["stage"],
                    "effective_days": float(item["effective_days"]),
                    "absence_dates": item["absence_dates"],
                    "language": lang,
                })
            notice = render_family_attendance_notice(
                unit, channel=chan, language=lang, school_id=sid,
                now_utc=now_utc, priority=priority_norm,
                known_student_names=known_names,
            )
            if chan == "whatsapp" and not notice.get("provider_template"):
                # No approved Meta template: refuse before the ledger claim,
                # so no approval, no ledger row and no free-text fallback.
                refusal = notice.get("template_refusal") or {
                    "code": "WHATSAPP_TEMPLATE_NOT_APPROVED",
                    "detail": "No APPROVED WhatsApp template was resolved; "
                              "nothing was staged or sent.",
                }
                counts["refused"] += 1
                items.append({
                    "student_ids": student_ids,
                    "student_names": [item["student_name"] for item in unit],
                    "status": "REFUSED",
                    "reason_code": str(
                        refusal.get("code")
                        or "WHATSAPP_TEMPLATE_NOT_APPROVED"),
                    "detail": refusal.get("detail"),
                    "template_refusal": refusal,
                })
                continue
            try:
                claimed, _ledger_rows_out, duplicate_key = _claim_ledger_batch(
                    sid, batch_id=batch_id, items=ledger_items)
            except Exception as exc:
                counts["error"] += 1
                items.append({
                    "student_ids": student_ids,
                    "student_names": [item["student_name"] for item in unit],
                    "status": "ERROR",
                    "reason_code": "LEDGER_WRITE_FAILED",
                    "detail": f"{type(exc).__name__}: {exc}",
                })
                continue
            if not claimed:
                counts["duplicate"] += 1
                items.append({
                    "student_ids": student_ids,
                    "student_names": [item["student_name"] for item in unit],
                    "status": "DUPLICATE",
                    "reason_code": "ALREADY_STAGED",
                    "duplicate_outreach_key": duplicate_key,
                })
                continue
            family_id = str(issue.get("family_id") or "")
            first_issue = unit[0]
            payload = {
                "school_id": sid,
                "channel": chan,
                "to": issue.get("to"),
                "student_id": int(first_issue["student_id"]),
                "student_ids": student_ids,
                "student_name": first_issue["student_name"],
                "student_names": [item["student_name"] for item in unit],
                "grade_level": first_issue.get("grade_level"),
                "parent_full_name": first_issue.get("parent_full_name"),
                "family_id": family_id,
                "consolidated": True,
                "outreach_kind": OUTREACH_KIND,
                "issue_type": "ABSENCE",
                "escalation_stage": first_issue["stage"],
                "late_count": 0,
                "effective_days": first_issue["effective_days"],
                "raw_days": first_issue["raw_days"],
                "absence_dates": first_issue["absence_dates"],
                "double_counted_dates": first_issue["double_counted_dates"],
                "attendance_window": first_issue["window"],
                "public_holidays": scan.get("public_holidays") or [],
                "sen_exempt": any(bool(item.get("sen_exempt")) for item in unit),
                "language": lang,
                "direction": notice["direction"],
                "subject": notice["subject"],
                "body": notice["body"],
                "html_body": notice["html_body"],
                "priority": notice["priority"],
                "allowed_now": notice["allowed_now"],
                "release_at_utc": notice["release_at_utc"],
                "curfew_reason": notice["curfew_reason"],
                "redaction_count": notice["redaction_count"],
                "outreach_key": keys[0],
                "outreach_keys": keys,
                "batch_id": batch_id,
                "batch_label": batch_label,
                "source": "attendance_comms",
                "provider_template": notice["provider_template"],
                **({"consent_policy_slug": consent_policy_slug}
                   if consent_policy_slug else {}),
                "students": notice.get("students") or [],
                "basis": {
                    "source": "Attendance escalation — consolidated siblings",
                    "policy_title": notice["policy_title"],
                    "clause_number": notice["clause_number"],
                    "stage": first_issue["stage"],
                    "attendance_window": first_issue["window"],
                    "public_holidays": scan.get("public_holidays") or [],
                    "student_ids": student_ids,
                    "channel": chan,
                    "language": lang,
                    "curfew": notice["curfew_reason"],
                },
            }
            reason = (
                f"{STAGE_LABELS.get(first_issue['stage'], first_issue['stage'])} "
                f"family notice for {', '.join(item['student_name'] for item in unit)} "
                f"({len(unit)} siblings, same stage). Parent {chan} contact on "
                "file; one consolidated message rendered and staged. Awaiting "
                "human approval — nothing sent."
            )
            try:
                approval_id = approval_store.stage(
                    ACTION, CATEGORY, reason, payload, created_by=actor)
            except Exception as exc:
                mark_outreach_failed(payload, f"{type(exc).__name__}: {exc}")
                counts["error"] += 1
                items.append({
                    "student_ids": student_ids,
                    "student_names": payload["student_names"],
                    "status": "ERROR",
                    "reason_code": "APPROVAL_WRITE_FAILED",
                    "detail": f"{type(exc).__name__}: {exc}",
                })
                continue
            for key in keys:
                try:
                    _attach_approval(sid, key, approval_id)
                except Exception:
                    pass
            counts["staged"] += 1
            items.append({
                "student_ids": student_ids,
                "student_names": payload["student_names"],
                "grade_level": first_issue.get("grade_level"),
                "stage": first_issue["stage"],
                "channel": chan,
                "language": lang,
                "to": issue.get("to"),
                "effective_days": first_issue["effective_days"],
                "status": "STAGED",
                "approval_id": approval_id,
                "outreach_keys": keys,
                "consolidated": True,
                "allowed_now": notice["allowed_now"],
                "release_at_utc": notice["release_at_utc"],
                "subject": notice["subject"] if chan == "email" else None,
                "body": notice["body"],
            })
            audit_log.record(
                audit_log.EVENT_APPROVAL, action="attendance.outreach.stage",
                outcome="STAGED", actor=actor, school_id=sid,
                detail={"batch_id": batch_id, "approval_id": approval_id,
                        "student_ids": student_ids,
                        "student_names": payload["student_names"],
                        "stage": first_issue["stage"], "channel": chan,
                        "language": lang, "consolidated": True,
                        "outreach_keys": keys,
                        "curfew_reason": notice["curfew_reason"],
                        "redaction_count": notice["redaction_count"]},
            )
            continue

        if status == "RECIPIENT_MISSING":
            counts["refused"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "REFUSED",
                "reason_code": issue.get("reason_code") or "NO_RECIPIENT",
            })
            continue
        if status == "DUPLICATE":
            counts["duplicate"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "DUPLICATE",
                "reason_code": issue.get("reason_code"),
                "approval_id": issue.get("existing_approval_id"),
            })
            continue
        if (issue.get("outreach_status") == "SUPPRESSED_WELFARE"
                or issue.get("reason_code") == "WELFARE_CONVERGENCE"):
            # M3: a converging welfare case is not a truancy case. This check
            # sits before the force bypass on purpose - a human override cannot
            # turn a safeguarding case into a punitive notice.
            counts["suppressed"] += 1
            ref = issue.get("welfare_case_ref")
            if ref and ref not in suppressed_refs:
                suppressed_refs.append(str(ref))
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "SUPPRESSED",
                "reason_code": "WELFARE_CONVERGENCE",
                "welfare_case_ref": ref,
            })
            continue
        reason = str(issue.get("reason_code") or "")
        if (issue.get("outreach_status") == "REFUSED_UPSTREAM"
                or reason in _UPSTREAM_CODES):
            # M5: a grade with an incomplete register, or a stale SIS, is
            # refused by name before the force bypass.
            counts["refused"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "REFUSED",
                "reason_code": reason or "UPSTREAM_REGISTER_INCOMPLETE",
            })
            continue
        if status in {"COOLDOWN", "STAGE_REGRESSION"} and not force:
            counts["skipped"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "SKIPPED",
                "reason_code": issue.get("reason_code"),
                "cooldown_until": issue.get("cooldown_until"),
                "last_sent_stage": issue.get("last_sent_stage"),
            })
            continue
        if status != "ELIGIBLE" and not force:
            counts["skipped"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "SKIPPED",
                "reason_code": issue.get("reason_code"),
            })
            continue

        key = _outreach_key(
            sid, int(issue["student_id"]), issue["stage"],
            issue["absence_dates"], chan, lang,
        )
        notice = render_attendance_notice(
            issue, channel=chan, language=lang, school_id=sid,
            now_utc=now_utc, priority=priority_norm,
            known_student_names=known_names,
        )
        if chan == "whatsapp" and not notice.get("provider_template"):
            # No approved Meta template: refuse before the ledger claim, so no
            # approval, no ledger row and no free-text fallback.
            refusal = notice.get("template_refusal") or {
                "code": "WHATSAPP_TEMPLATE_NOT_APPROVED",
                "detail": "No APPROVED WhatsApp template was resolved; "
                          "nothing was staged or sent.",
            }
            counts["refused"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "REFUSED",
                "reason_code": str(
                    refusal.get("code") or "WHATSAPP_TEMPLATE_NOT_APPROVED"),
                "detail": refusal.get("detail"),
                "template_refusal": refusal,
            })
            continue
        try:
            claimed, ledger_row = _claim_ledger(
                sid, batch_id=batch_id, student_id=int(issue["student_id"]),
                outreach_key=key, channel=chan, stage=issue["stage"],
                effective_days=float(issue["effective_days"]),
                absence_dates=issue["absence_dates"], language=lang,
            )
        except Exception as exc:
            counts["error"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "ERROR",
                "reason_code": "LEDGER_WRITE_FAILED",
                "detail": f"{type(exc).__name__}: {exc}",
            })
            continue
        if not claimed:
            counts["duplicate"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "DUPLICATE",
                "reason_code": "ALREADY_STAGED",
                "approval_id": ledger_row.get("approval_id"),
            })
            continue

        payload = {
            "school_id": sid,
            "channel": chan,
            "to": issue.get("to"),
            "student_id": int(issue["student_id"]),
            "student_person_id": None,
            "student_name": issue["student_name"],
            "grade_level": issue.get("grade_level"),
            "parent_full_name": issue.get("parent_full_name"),
            "family_id": issue.get("family_id"),
            "outreach_kind": OUTREACH_KIND,
            "issue_type": issue.get("issue_type") or "ABSENCE",
            "escalation_stage": issue["stage"],
            "late_count": int(issue.get("late_count") or 0),
            "effective_days": issue["effective_days"],
            "raw_days": issue["raw_days"],
            "absence_dates": issue["absence_dates"],
            "double_counted_dates": issue["double_counted_dates"],
            "attendance_window": issue["window"],
            "public_holidays": scan.get("public_holidays") or [],
            "sen_exempt": issue["sen_exempt"],
            "language": lang,
            "direction": notice["direction"],
            "subject": notice["subject"],
            "body": notice["body"],
            "html_body": notice["html_body"],
            "priority": notice["priority"],
            "allowed_now": notice["allowed_now"],
            "release_at_utc": notice["release_at_utc"],
            "curfew_reason": notice["curfew_reason"],
            "redaction_count": notice["redaction_count"],
            "outreach_key": key,
            "batch_id": batch_id,
            "batch_label": batch_label,
            "source": "attendance_comms",
            "provider_template": notice["provider_template"],
            **({"consent_policy_slug": consent_policy_slug}
               if consent_policy_slug else {}),
            "basis": {
                "source": "Attendance escalation — effective absence ladder",
                "policy_title": notice["policy_title"],
                "clause_number": notice["clause_number"],
                "issue_type": issue.get("issue_type") or "ABSENCE",
                "late_count": int(issue.get("late_count") or 0),
                "effective_days": issue["effective_days"],
                "raw_days": issue["raw_days"],
                "stage": issue["stage"],
                "attendance_window": issue["window"],
                "public_holidays": scan.get("public_holidays") or [],
                "absence_dates": issue["absence_dates"],
                "double_counted_dates": issue["double_counted_dates"],
                "sen_exempt": issue["sen_exempt"],
                "channel": chan,
                "language": lang,
                "curfew": notice["curfew_reason"],
            },
        }
        if issue.get("issue_type") == "LATENESS":
            evidence = (
                f"{int(issue.get('late_count') or 0)} late arrival(s) in the "
                f"current window"
            )
        else:
            evidence = (
                f"{float(issue['effective_days']):.1f} effective absence "
                f"day(s) across {int(issue['raw_days'])} unexcused date(s), "
                f"including {len(issue['double_counted_dates'])} "
                "Friday/holiday double-counted date(s)"
            )
        reason = (
            f"{STAGE_LABELS.get(issue['stage'], issue['stage'])} for "
            f"{issue['student_name']} (Grade {issue.get('grade_level')}): "
            f"{evidence}. Parent {chan} contact on file; message rendered and "
            "staged. Awaiting human approval — nothing sent."
        )
        try:
            approval_id = approval_store.stage(
                ACTION, CATEGORY, reason, payload, created_by=actor)
        except Exception as exc:
            mark_outreach_failed(payload, f"{type(exc).__name__}: {exc}")
            counts["error"] += 1
            items.append({
                "student_id": issue["student_id"],
                "student_name": issue["student_name"],
                "status": "ERROR",
                "reason_code": "APPROVAL_WRITE_FAILED",
                "detail": f"{type(exc).__name__}: {exc}",
            })
            continue
        try:
            _attach_approval(sid, key, approval_id)
        except Exception:
            # The approval row exists; the ledger can be repaired on the next
            # stage by outreach_key. Do not hide a successfully staged action.
            pass
        counts["staged"] += 1
        items.append({
            "student_id": issue["student_id"],
            "student_name": issue["student_name"],
            "grade_level": issue.get("grade_level"),
            "stage": issue["stage"],
            "channel": chan,
            "language": lang,
            "to": issue.get("to"),
            "effective_days": issue["effective_days"],
            "status": "STAGED",
            "approval_id": approval_id,
            "outreach_key": key,
            "allowed_now": notice["allowed_now"],
            "release_at_utc": notice["release_at_utc"],
            "subject": notice["subject"] if chan == "email" else None,
            "body": notice["body"],
        })
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="attendance.outreach.stage",
            outcome="STAGED", actor=actor, school_id=sid,
            detail={"batch_id": batch_id, "approval_id": approval_id,
                    "student_id": issue["student_id"],
                    "student_name": issue["student_name"],
                    "stage": issue["stage"], "channel": chan,
                    "language": lang,
                    "effective_days": issue["effective_days"],
                    "absence_dates": issue["absence_dates"],
                    "outreach_key": key,
                    "curfew_reason": notice["curfew_reason"],
                    "redaction_count": notice["redaction_count"]},
        )

    audit_log.record(
        audit_log.EVENT_APPROVAL, action="attendance.outreach.stage",
        outcome="STAGED" if counts["staged"] else "NO_STAGE",
        actor=actor, school_id=sid,
        detail={"batch_id": batch_id, "channel": chan,
                "batch_label": batch_label, "counts": counts,
                "suppressed_cases": suppressed_refs,
                "blocked_codes": sorted(blocked_codes),
                "template_refused": len(_template_refusal_events(items)),
                "force": bool(force)},
    )
    return _apply_template_refusal({
        "status": "STAGED" if counts["staged"] else "NO_STAGE",
        "batch_id": batch_id,
        "school_id": sid,
        "channel": chan,
        "dry_run": False,
        "batch_label": batch_label,
        "truncated": truncated,
        "count": len(items),
        "counts": counts,
        "items": items,
    }, items)


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------

@school_scoped
def list_outreach(school_id: str = "default", *, status: Optional[str] = None,
                  student_id: Optional[int] = None,
                  batch_id: Optional[str] = None,
                  limit: int = 200) -> dict[str, Any]:
    ensure_attendance_schema()
    clauses = ["o.school_id=%s"]
    params: list[Any] = [str(school_id)[:64]]
    if status:
        clauses.append("o.status=%s")
        params.append(str(status).upper())
    if student_id is not None:
        clauses.append("o.student_id=%s")
        params.append(int(student_id))
    if batch_id:
        clauses.append("o.batch_id=%s")
        params.append(str(batch_id))
    params.append(max(1, min(int(limit), 1000)))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT o.outreach_id, o.batch_id, o.school_id, o.student_id,
                       o.outreach_key, o.channel, o.escalation_stage,
                       o.effective_days, o.absence_dates, o.language,
                       o.status, o.approval_id, o.outbox_id,
                       o.provider_message_id, o.last_error,
                       o.created_at, o.updated_at, o.sent_at,
                       o.delivered_at, o.read_at,
                       a.status AS approval_status
                FROM attendance_outreach o
                LEFT JOIN approval_actions a ON a.action_id = o.approval_id
                WHERE {' AND '.join(clauses)}
                ORDER BY o.created_at DESC
                LIMIT %s
                """,
                tuple(params),
            )
            rows = [_row_dict(row, cur) for row in cur.fetchall()]
    finally:
        conn.close()
    for row in rows:
        row["effective_days"] = float(row["effective_days"] or 0)
        for key in ("created_at", "updated_at", "sent_at",
                    "delivered_at", "read_at"):
            if row.get(key) is not None:
                row[key] = row[key].isoformat() if hasattr(
                    row[key], "isoformat") else str(row[key])
    return {
        "status": "OK",
        "school_id": str(school_id)[:64],
        "count": len(rows),
        "items": rows,
    }
