"""SIS Modular Integration Layer — bridges open-source SIS schemas to MSOE.

Translates standard open-source school-management table shapes (Gibbon /
OpenEduCat / Canvas-style) into the MSOE PostgreSQL relational store
(``msoe_db``) and the Neo4j knowledge graph (``msoe_neo4j``).

Canonical entities
------------------
``Student`` · ``Attendance`` · ``Fee`` · ``Staff`` · ``LeaveRequest``

Source dialects (normalised to canonical form)
----------------------------------------------
* **Gibbon-like**  — ``gibbonPerson``, ``gibbonAttendanceLogPerson``,
  ``gibbonFinanceInvoice``, ``gibbonStaff``
* **OpenEduCat-like** — ``op.student``, ``op.attendance``, ``op.fees``,
  ``op.faculty``
* **Canvas-like webhooks** — ``sis.student``, ``sis.student.score``,
  ``enrollment``, ``user``

Sync modes
----------
* **Batched**  — ``sync_*`` upserts from a list of canonical / dialect dicts.
* **Real-time** — ``handle_webhook`` routes a webhook event payload into the
  same upserts (mirrors LMS webhook contracts).

Safety
------
Writes go to MSOE tables only. All mapping is pure; no secret handling.
Neo4j sync creates/updates the same Student/RiskFlag shape the knowledge
graph builder produces, so executive RAG paths keep working.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from contextlib import contextmanager

import psycopg2
from neo4j import GraphDatabase

# Policy-pack library — the ADDRESSED_BY clause resolution (one source of
# truth, shared with build_knowledge_graph).  See policy_vault/FORMAT.md.
import policy_pack

# Connection settings mirror main.py / docker-compose (no import cycle).
from db_config import apply_tenant_guc, pg_connect
from tenant_context import school_scoped
NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "msoe_graph_2026")
PG_CONNECT_TIMEOUT = 5

# Client-configurable defaults (F.8 — env with fallback to current demo values).
DEFAULT_SCHOOL_ID = "default"
DEFAULT_SCHOOL_NAME = os.environ.get("MSOE_SCHOOL_NAME", "MSOE Academy")
DEFAULT_EMIRATE = os.environ.get("MSOE_EMIRATE", "Dubai")
DEFAULT_PARENT_EMAIL = os.environ.get("MSOE_PARENT_EMAIL", "parent@msoe.ae")
DEFAULT_STAFF_EMAIL = os.environ.get("MSOE_STAFF_EMAIL", "staff@msoe.ae")
DEFAULT_PARENT_PHONE = os.environ.get("MSOE_PARENT_PHONE", "+971500000000")
DEFAULT_CURRICULUM = os.environ.get("MSOE_CURRICULUM", "British")


@contextmanager
def get_pg_cursor():
    """Per-call PG cursor (same non-pooled pattern as main.py).

    Phase C: runtime-role connection with the tenant GUC transaction-local
    first — ambient ``tenant_context`` or, for decorated entry points, the
    function's own ``school_id`` argument.
    """
    conn = pg_connect()
    try:
        cur = conn.cursor()
        try:
            apply_tenant_guc(cur, local=True)
            yield cur, conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Canonical row shapes (docs / validation only — dicts are accepted as-is)
# ---------------------------------------------------------------------------
# Student:  student_id, emirates_id, first_name, last_name, grade_level,
#           curriculum_track, school_name, emirate, parent_full_name,
#           parent_email, vaccination_status, vaccination_expiry
# Attendance: student_id, attendance_date, status (present|absent|late|excused)
# Fee:      student_id, amount_due, amount_paid, due_date, status, days_overdue
# Staff:    staff_id, full_name, email, subjects[], is_available,
#           max_periods, assigned


RISK_TYPES = (
    "VACCINATION_EXPIRED",
    "CHRONIC_ATTENDANCE",
    "FEE_OVERDUE",
    "SEN_IEP_OVERDUE",
    "SEN_INTERVENTION_GAP",
    "SEN_PASS_UNSYNCED",
    "ATTENDANCE_STAGE_ESCALATION",
)

# Runtime mirror of the idempotent schema.sql block. Modules that connect
# directly to PostgreSQL call ensure_sen_schema() before first use so a fresh
# database can serve the endpoint without a manual migration step.
_SEN_DDL = """
CREATE TABLE IF NOT EXISTS sen_profiles (
    sen_id                      BIGSERIAL PRIMARY KEY,
    school_id                   VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id                  BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    sen_category                VARCHAR(64) NOT NULL,
    tier                        SMALLINT NOT NULL DEFAULT 1,
    iep_review_date             DATE NOT NULL,
    individual_assistant_hours  NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    accommodations              JSONB NOT NULL DEFAULT '[]',
    attendance_exempt           BOOLEAN NOT NULL DEFAULT FALSE,
    pass_sync_status            VARCHAR(24) NOT NULL DEFAULT 'PENDING_PASS_SYNC',
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT sen_profiles_tier_check CHECK (tier BETWEEN 1 AND 3),
    CONSTRAINT sen_profiles_pass_status_check CHECK (pass_sync_status IN ('PENDING_PASS_SYNC','SYNCED','EXEMPT'))
);
CREATE UNIQUE INDEX IF NOT EXISTS sen_profiles_school_student_uidx ON sen_profiles (school_id, student_id);
CREATE TABLE IF NOT EXISTS sen_interventions (
    intervention_id   BIGSERIAL PRIMARY KEY,
    school_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id        BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    staff_id          INTEGER REFERENCES staff(staff_id),
    intervention_date DATE NOT NULL,
    domain            VARCHAR(64) NOT NULL DEFAULT 'academic',
    notes             TEXT NOT NULL,
    outcome_metric    VARCHAR(128),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sen_interventions_student ON sen_interventions (school_id, student_id, intervention_date);
"""

_sen_schema_ready = False


def ensure_sen_schema(force: bool = False) -> None:
    """Create the SEN tables/indexes idempotently on first use."""
    global _sen_schema_ready
    if _sen_schema_ready and not force:
        return
    with get_pg_cursor() as (cur, _conn):
        cur.execute(_SEN_DDL)
    _sen_schema_ready = True

# ---------------------------------------------------------------------------
# Dialect field maps — source key → canonical key
# ---------------------------------------------------------------------------
# The per-dialect maps live in connectors/<dialect>/field_maps.py (C.1): the
# connector package owns the *source* shapes, this module owns the canonical
# normalisers and the upserts.  The dicts below are reassembled here so the
# public map_student()/map_staff()/… API keeps working for legacy callers.

from connectors.base import (  # noqa: E402
    CANONICAL_ATTENDANCE_MAP,
    CANONICAL_FEE_MAP,
    CANONICAL_LEAVE_MAP,
    CANONICAL_STAFF_MAP,
    CANONICAL_STUDENT_MAP,
)
from connectors.gibbon.field_maps import (  # noqa: E402
    ATTENDANCE_FIELD_MAP as _GIBBON_ATTENDANCE_MAP,
    FEE_FIELD_MAP as _GIBBON_FEE_MAP,
    LEAVE_FIELD_MAP as _GIBBON_LEAVE_MAP,
    STUDENT_FIELD_MAP as _GIBBON_STUDENT_MAP,
    STAFF_FIELD_MAP as _GIBBON_STAFF_MAP,
)
from connectors.openeducat.field_maps import (  # noqa: E402
    ATTENDANCE_FIELD_MAP as _OPENEDUCAT_ATTENDANCE_MAP,
    FEE_FIELD_MAP as _OPENEDUCAT_FEE_MAP,
    STUDENT_FIELD_MAP as _OPENEDUCAT_STUDENT_MAP,
    STAFF_FIELD_MAP as _OPENEDUCAT_STAFF_MAP,
)
from connectors.canvas.field_maps import (  # noqa: E402
    ATTENDANCE_FIELD_MAP as _CANVAS_ATTENDANCE_MAP,
    FEE_FIELD_MAP as _CANVAS_FEE_MAP,
    STUDENT_FIELD_MAP as _CANVAS_STUDENT_MAP,
    STAFF_FIELD_MAP as _CANVAS_STAFF_MAP,
)
from connectors.oneroster.field_maps import (  # noqa: E402
    STUDENT_FIELD_MAP as _ONEROSTER_STUDENT_MAP,
    STAFF_FIELD_MAP as _ONEROSTER_STAFF_MAP,
)

# "canonical" = connector output (identity map; normalisers still apply).
# "oneroster" = raw OneRoster CSV/REST row keys arriving via the HTTP contracts.
STUDENT_FIELD_MAPS: dict[str, dict[str, str]] = {
    "gibbon": _GIBBON_STUDENT_MAP,
    "openeducat": _OPENEDUCAT_STUDENT_MAP,
    "canvas": _CANVAS_STUDENT_MAP,
    "canonical": CANONICAL_STUDENT_MAP,
    "oneroster": _ONEROSTER_STUDENT_MAP,
}

ATTENDANCE_FIELD_MAPS: dict[str, dict[str, str]] = {
    "gibbon": _GIBBON_ATTENDANCE_MAP,
    "openeducat": _OPENEDUCAT_ATTENDANCE_MAP,
    "canvas": _CANVAS_ATTENDANCE_MAP,
    "canonical": CANONICAL_ATTENDANCE_MAP,
}

FEE_FIELD_MAPS: dict[str, dict[str, str]] = {
    "gibbon": _GIBBON_FEE_MAP,
    "openeducat": _OPENEDUCAT_FEE_MAP,
    "canvas": _CANVAS_FEE_MAP,
    "canonical": CANONICAL_FEE_MAP,
}

STAFF_FIELD_MAPS: dict[str, dict[str, str]] = {
    "gibbon": _GIBBON_STAFF_MAP,
    "openeducat": _OPENEDUCAT_STAFF_MAP,
    "canvas": _CANVAS_STAFF_MAP,
    "canonical": CANONICAL_STAFF_MAP,
    "oneroster": _ONEROSTER_STAFF_MAP,
}

LEAVE_FIELD_MAPS: dict[str, dict[str, str]] = {
    "gibbon": _GIBBON_LEAVE_MAP,
    "canonical": CANONICAL_LEAVE_MAP,
}

# Request ``dialect`` values that mean "rows are already canonical" (they come
# out of a SourceConnector, or out of the OneRoster mapper).
_CANONICAL_DIALECTS = frozenset({"canonical", "oneroster-csv", "oneroster-rest", "oneroster"})


# ---------------------------------------------------------------------------
# Pure mapping helpers
# ---------------------------------------------------------------------------

def _normalize_dialect(dialect: Optional[str]) -> str:
    """Map request dialect names onto field-map keys.

    Raw OneRoster rows (CSV headers / REST property names — the same
    identifiers in 1.2) use the ``oneroster`` column map.  Rows that already
    came out of a :class:`connectors.base.SourceConnector` use ``canonical``
    (identity map + normalisers) via :func:`ingest_batch`.
    """
    if not dialect:
        return ""
    if dialect in {"oneroster", "oneroster-csv", "oneroster-rest"}:
        return "oneroster"
    if dialect == "canonical":
        return "canonical"
    return dialect


def _detect_dialect(row: dict[str, Any]) -> Optional[str]:
    keys = set(row.keys())
    # OneRoster first — its keys (sourcedId/givenName) are distinctive and do
    # not collide with the legacy dialect maps.
    if keys & {"sourcedId", "classSourcedId", "userSourcedId"}:
        return "oneroster"
    for dialect, fmap in (
        ("gibbon", STUDENT_FIELD_MAPS["gibbon"]),
        ("openeducat", STUDENT_FIELD_MAPS["openeducat"]),
        ("canvas", STUDENT_FIELD_MAPS["canvas"]),
    ):
        if keys & set(fmap.keys()):
            return dialect
    return None


def _apply_map(row: dict[str, Any], field_map: dict[str, str],
               canonical_defaults: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    out = dict(canonical_defaults or {})
    for src, dest in field_map.items():
        if src in row and row[src] is not None:
            out[dest] = row[src]
    # Pass through already-canonical keys
    for key in field_map.values():
        if key in row and key not in out:
            out[key] = row[key]
    return out


def _as_grade(value: Any, default: int = 1) -> int:
    try:
        g = int(value)
        return min(12, max(1, g))
    except Exception:
        return default


def _as_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value)[:10]
    try:
        return date.fromisoformat(text)
    except Exception:
        return None


def _normalize_status(raw: Any) -> str:
    """Map LMS attendance verbs onto MSOE: present|absent|late|excused."""
    s = str(raw or "").strip().lower()
    if s in {"present", "p", "here", "checked_in", "checked-in", "active"}:
        return "present"
    if s in {"late", "tardy", "partial", "arrived_late"}:
        return "late"
    if s in {"excused", "excuse", "approved", "medical", "leave"}:
        return "excused"
    # Gibbon attendance-code names: "Present", "Present - Late", "Absent", "Left", ...
    if "late" in s or s in {"tardy", "partial"}:
        return "late"
    if "present" in s:
        return "present"
    if "excused" in s or "excuse" in s:
        return "excused"
    return "absent"


def _normalize_vaccination(raw: Any) -> str:
    s = str(raw or "missing").strip().lower().replace(" ", "_")
    if s in {"valid", "current", "up-to-date", "up_to_date", "complete", "ok"}:
        return "up_to_date"
    if s in {"partial", "incomplete"}:
        return "partial"
    if s in {"expired", "lapsed"}:
        return "expired"
    if s in {"missing", "none", "absent", "unknown"}:
        return "missing"
    # Unknown or absent source data is never proof of immunisation.
    return "missing"


def _normalize_curriculum(raw: Any) -> str:
    s = str(raw or "British").strip()
    for opt in ("British", "IB", "CBSE", "MoE"):
        if s.lower() == opt.lower():
            return opt
    return "British"


# Gibbon invoice statuses (gibbonFinanceInvoice.status enum) → MSOE CHECK values.
_GIBBON_FEE_STATUS = {
    "paid": "paid",
    "paid - partial": "partial",
    "part paid": "partial",
    "partial": "partial",
    "pending": "current",
    "issued": "current",
    "unpaid": "current",
    "open": "current",
    "overdue": "overdue",
    "cancelled": "waived",
    "canceled": "waived",
    "refunded": "waived",
    "waived": "waived",
}


def map_student(row: dict[str, Any], dialect: Optional[str] = None,
                school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Normalise a SIS student row to the MSOE ``students`` shape."""
    dialect = _normalize_dialect(dialect) or _detect_dialect(row) or "canvas"
    fmap = STUDENT_FIELD_MAPS.get(dialect, STUDENT_FIELD_MAPS["canvas"])
    canon = _apply_map(row, fmap)
    first = str(canon.get("first_name") or row.get("firstName") or row.get("first_name") or "").strip()
    last = str(canon.get("last_name") or row.get("surname") or row.get("last_name") or "").strip()
    raw_emirates = canon.get("emirates_id") or row.get("emirates_id") or ""
    emirates_id = str(raw_emirates).strip()[:15] or None
    # F.4: a missing national ID is NULL — never a fabricated one occupying
    # a unique key.  The old hash-synthesised mock is deliberately removed.
    source_student_id = canon.get("source_student_id") or row.get("source_student_id")
    if source_student_id is not None:
        source_student_id = str(source_student_id)[:64]
    # Legacy: callers that still send student_id as the source-native id.
    legacy_sid = canon.get("student_id") or row.get("student_id")
    if source_student_id is None and legacy_sid is not None:
        source_student_id = str(legacy_sid)[:64]
    # M1: never fabricate a date of birth.  A missing DOB is NULL (nullable
    # column); the old date(2015, 1, 1) default silently corrupted age-based
    # rules and audit trails.
    dob = _as_date(canon.get("date_of_birth") or row.get("date_of_birth") or row.get("dob"))
    enrollment = _as_date(canon.get("enrollment_date") or row.get("enrollment_date")) or date.today()
    raw_phone = canon.get("parent_phone") or row.get("parent_phone")
    phone = str(raw_phone or DEFAULT_PARENT_PHONE)[:20]
    family_id = canon.get("family_id") or row.get("family_id")
    sid_str = str(canon.get("school_id") or row.get("school_id") or school_id)[:64]
    if not family_id:
        digits = "".join(ch for ch in str(raw_phone or "") if ch.isdigit())
        if raw_phone and "*" not in str(raw_phone) and len(digits) >= 7:
            family_id = f"{sid_str}:{digits}"
        elif source_student_id:
            family_id = f"{sid_str}:student:{source_student_id}"
        else:
            family_id = None
    preferred_language = str(
        canon.get("preferred_language") or row.get("preferred_language") or "en"
    ).strip().lower()[:8] or "en"
    return {
        "school_id": str(canon.get("school_id") or row.get("school_id") or school_id)[:64],
        "source_student_id": source_student_id,
        "emirates_id": emirates_id,
        "first_name": first or "Unknown",
        "last_name": last or "Student",
        "gender": str(canon.get("gender") or row.get("gender") or "U")[:10],
        "date_of_birth": dob,
        "grade_level": _as_grade(canon.get("grade_level")),
        "curriculum_track": _normalize_curriculum(canon.get("curriculum_track")),
        "school_name": str(canon.get("school_name") or DEFAULT_SCHOOL_NAME)[:128],
        "emirate": str(canon.get("emirate") or DEFAULT_EMIRATE)[:32],
        "nationality": str(canon.get("nationality") or row.get("nationality") or "UAE")[:64],
        "parent_full_name": str(canon.get("parent_full_name") or "Parent/Guardian")[:128],
        "parent_email": str(canon.get("parent_email") or DEFAULT_PARENT_EMAIL)[:128],
        "parent_phone": phone,
        "family_id": str(family_id)[:64] if family_id else None,
        "preferred_language": preferred_language,
        "vaccination_status": _normalize_vaccination(canon.get("vaccination_status")),
        "vaccination_expiry": _as_date(canon.get("vaccination_expiry")),
        "enrollment_date": enrollment,
        "is_active": bool(canon.get("is_active", True)),
    }


def map_attendance(row: dict[str, Any], dialect: Optional[str] = None,
                   school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    dialect = _normalize_dialect(dialect) or _detect_dialect(row) or "canvas"
    fmap = ATTENDANCE_FIELD_MAPS.get(dialect, ATTENDANCE_FIELD_MAPS["canvas"])
    canon = _apply_map(row, fmap)
    source_sid = canon.get("source_student_id") or row.get("source_student_id")
    if source_sid is not None:
        source_sid = str(source_sid)[:64]
    legacy_sid = canon.get("student_id") or row.get("student_id")
    return {
        "school_id": str(canon.get("school_id") or row.get("school_id") or school_id)[:64],
        "source_student_id": source_sid,
        "student_id": legacy_sid,
        "attendance_date": _as_date(canon.get("attendance_date")) or date.today(),
        "status": _normalize_status(canon.get("status")),
    }


def map_fee(row: dict[str, Any], dialect: Optional[str] = None,
            school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    dialect = _normalize_dialect(dialect) or _detect_dialect(row) or "canvas"
    fmap = FEE_FIELD_MAPS.get(dialect, FEE_FIELD_MAPS["canvas"])
    canon = _apply_map(row, fmap)
    try:
        amount_due = float(canon.get("amount_due") or 0)
    except Exception:
        amount_due = 0.0
    try:
        amount_paid = float(canon.get("amount_paid") or 0)
    except Exception:
        amount_paid = 0.0
    status = str(canon.get("status") or "").strip().lower()
    status = _GIBBON_FEE_STATUS.get(status, status)
    # Live CHECK: current | partial | overdue | paid | waived
    if status in {"open", "pending", "unpaid"}:
        status = "current"
    if status not in {"current", "partial", "overdue", "paid", "waived"}:
        if amount_paid <= 0 and amount_due > 0:
            status = "overdue" if (canon.get("days_overdue") or 0) else "current"
        elif amount_paid < amount_due:
            status = "partial"
        else:
            status = "paid"
    days_overdue = canon.get("days_overdue")
    try:
        days_overdue = int(days_overdue)
    except Exception:
        days_overdue = 0
    due_date = _as_date(canon.get("due_date")) or date.today()
    invoice = canon.get("invoice_number") or row.get("invoice_number")
    if not invoice:
        sid = canon.get("source_student_id") or row.get("source_student_id") \
            or canon.get("student_id") or row.get("student_id") or "X"
        invoice = f"INV-{sid}-{due_date.isoformat()}"[:32]
    source_sid = canon.get("source_student_id") or row.get("source_student_id")
    if source_sid is not None:
        source_sid = str(source_sid)[:64]
    legacy_sid = canon.get("student_id") or row.get("student_id")
    return {
        "school_id": str(canon.get("school_id") or row.get("school_id") or school_id)[:64],
        "source_student_id": source_sid,
        "student_id": legacy_sid,
        "invoice_number": str(invoice)[:32],
        "term_label": str(canon.get("term_label") or row.get("term_label") or "Term 1")[:32],
        "amount_due": amount_due,
        "amount_paid": amount_paid,
        "due_date": due_date,
        "status": status,
        "days_overdue": max(0, days_overdue),
    }


def map_staff(row: dict[str, Any], dialect: Optional[str] = None,
              school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    dialect = _normalize_dialect(dialect) or _detect_dialect(row) or "canvas"
    fmap = STAFF_FIELD_MAPS.get(dialect, STAFF_FIELD_MAPS["canvas"])
    canon = _apply_map(row, fmap)
    subjects = canon.get("subjects") or row.get("subjects") or []
    if isinstance(subjects, str):
        subjects = [s.strip() for s in subjects.split(",") if s.strip()]
    if not isinstance(subjects, (list, tuple)):
        subjects = []
    source_sid = canon.get("source_staff_id") or row.get("source_staff_id")
    if source_sid is not None:
        source_sid = str(source_sid)[:64]
    legacy_sid = canon.get("staff_id") or row.get("staff_id")
    if source_sid is None and legacy_sid is not None:
        source_sid = str(legacy_sid)[:64]
    return {
        "school_id": str(canon.get("school_id") or row.get("school_id") or school_id)[:64],
        "source_staff_id": source_sid,
        "full_name": str(canon.get("full_name") or "Teacher")[:128],
        "email": str(canon.get("email") or DEFAULT_STAFF_EMAIL)[:128],
        "role": str(canon.get("role") or row.get("role") or "teacher")[:32],
        "subjects": list(subjects),
        "is_available": bool(canon.get("is_available", True)),
        "max_periods": int(canon.get("max_periods") or 6),
        "assigned": int(canon.get("assigned") or 0),
    }


def _normalize_leave_status(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in {"approved", "approve", "accepted"}:
        return "APPROVED"
    if s in {"declined", "rejected", "denied"}:
        return "REJECTED"
    if s in {"cancelled", "canceled"}:
        return "CANCELLED"
    return "PENDING_HUMAN_APPROVAL"


def map_leave(row: dict[str, Any], dialect: Optional[str] = None,
              school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Normalise a staff absence row to the MSOE ``leave_requests`` shape."""
    dialect = _normalize_dialect(dialect) or _detect_dialect(row) or "canonical"
    fmap = LEAVE_FIELD_MAPS.get(dialect, LEAVE_FIELD_MAPS["canonical"])
    canon = _apply_map(row, fmap)
    source_leave_id = canon.get("source_leave_id") or row.get("source_leave_id")
    if source_leave_id is not None:
        source_leave_id = str(source_leave_id)[:64]
    source_staff_id = canon.get("source_staff_id") or row.get("source_staff_id")
    if source_staff_id is not None:
        source_staff_id = str(source_staff_id)[:64]
    try:
        periods = float(canon.get("periods") if canon.get("periods") is not None else 1.0)
    except (TypeError, ValueError):
        periods = 1.0
    reason = canon.get("reason") or row.get("reason")
    subject = canon.get("subject_needed") or row.get("subject_needed")
    return {
        "school_id": str(canon.get("school_id") or row.get("school_id") or school_id)[:64],
        "source_leave_id": source_leave_id,
        "source_staff_id": source_staff_id,
        "staff_id": canon.get("staff_id") or row.get("staff_id"),
        "leave_date": _as_date(canon.get("leave_date")) or date.today(),
        "periods": max(0.0, periods),
        "reason": str(reason)[:255] if reason else None,
        "subject_needed": str(subject)[:64] if subject else None,
        "status": _normalize_leave_status(canon.get("status")),
    }


# ---------------------------------------------------------------------------
# PostgreSQL upserts (MSOE schema)
# ---------------------------------------------------------------------------

def _resolve_student_pk(cur, school_id: str,
                        source_student_id: Optional[str],
                        legacy_student_id: Any) -> Optional[int]:
    """Resolve a source-native student id to the surrogate ``student_id`` PK."""
    if source_student_id:
        cur.execute(
            "SELECT student_id FROM students WHERE school_id = %s AND source_student_id = %s LIMIT 1",
            (school_id, str(source_student_id)[:64]),
        )
        row = cur.fetchone()
        if row:
            return row[0]
    if legacy_student_id is not None:
        # Direct surrogate id supplied by the caller (API path).
        try:
            return int(legacy_student_id)
        except (TypeError, ValueError):
            pass
    return None


@school_scoped
def sync_students(rows: Iterable[dict[str, Any]],
                  dialect: Optional[str] = None,
                  school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Upsert students on ``(school_id, source_student_id)``.

    Keeps the surrogate ``student_id`` BIGSERIAL key but never treats the
    SIS-native id as the PK.  Returns upsert count plus a source→surrogate
    id map so downstream attendance/fee rows can resolve their FK.
    """
    mapped = [map_student(r, dialect, school_id) for r in rows]
    mapped = [m for m in mapped if m.get("source_student_id") or m.get("emirates_id")]
    if not mapped:
        return {"upserted": 0, "skipped": 0, "table": "students", "id_map": {}}
    id_map: dict[str, int] = {}
    with get_pg_cursor() as (cur, _conn):
        for m in mapped:
            cur.execute(
                """
                INSERT INTO students (
                    school_id, source_student_id, emirates_id, first_name, last_name,
                    gender, date_of_birth, grade_level, curriculum_track, school_name,
                    emirate, nationality, parent_full_name, parent_email,
                    parent_phone, vaccination_status, vaccination_expiry,
                    enrollment_date, is_active, family_id, preferred_language
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (school_id, source_student_id) DO UPDATE SET
                    emirates_id = EXCLUDED.emirates_id,
                    first_name = EXCLUDED.first_name,
                    last_name = EXCLUDED.last_name,
                    gender = EXCLUDED.gender,
                    date_of_birth = EXCLUDED.date_of_birth,
                    grade_level = EXCLUDED.grade_level,
                    curriculum_track = EXCLUDED.curriculum_track,
                    school_name = EXCLUDED.school_name,
                    emirate = EXCLUDED.emirate,
                    nationality = EXCLUDED.nationality,
                    parent_full_name = EXCLUDED.parent_full_name,
                    parent_email = EXCLUDED.parent_email,
                    parent_phone = EXCLUDED.parent_phone,
                    vaccination_status = EXCLUDED.vaccination_status,
                    vaccination_expiry = EXCLUDED.vaccination_expiry,
                    enrollment_date = EXCLUDED.enrollment_date,
                    is_active = EXCLUDED.is_active,
                    family_id = COALESCE(students.family_id, EXCLUDED.family_id),
                    preferred_language = CASE
                        WHEN EXCLUDED.preferred_language <> 'en'
                        THEN EXCLUDED.preferred_language
                        ELSE students.preferred_language
                    END
                RETURNING student_id
                """,
                (
                    m["school_id"], m["source_student_id"], m["emirates_id"],
                    m["first_name"], m["last_name"], m["gender"], m["date_of_birth"],
                    m["grade_level"], m["curriculum_track"], m["school_name"],
                    m["emirate"], m["nationality"], m["parent_full_name"],
                    m["parent_email"], m["parent_phone"], m["vaccination_status"],
                    m["vaccination_expiry"], m["enrollment_date"], m["is_active"],
                    m["family_id"], m["preferred_language"],
                ),
            )
            row = cur.fetchone()
            if row and m.get("source_student_id"):
                id_map[str(m["source_student_id"])] = row[0]
    return {"upserted": len(mapped), "skipped": 0, "table": "students", "id_map": id_map}


@school_scoped
def deactivate_students(school_id: str, source_ids: Iterable[Any]) -> dict[str, Any]:
    """Tombstones: flip ``is_active`` off for the given source-native ids.

    Only the flag moves — names, contacts and grades are deliberately left
    untouched, so a vanished source row can never blank a student record.
    """
    ids = [str(i)[:64] for i in source_ids if i is not None and str(i) != ""]
    if not ids:
        return {"deactivated": 0, "table": "students"}
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            UPDATE students SET is_active = FALSE
            WHERE school_id = %s AND source_student_id = ANY(%s) AND is_active = TRUE
            """,
            (school_id, ids),
        )
        return {"deactivated": cur.rowcount, "table": "students"}


@school_scoped
def deactivate_staff_members(school_id: str, source_ids: Iterable[Any]) -> dict[str, Any]:
    """Staff tombstones: flip ``is_available`` off for vanished source ids."""
    ids = [str(i)[:64] for i in source_ids if i is not None and str(i) != ""]
    if not ids:
        return {"deactivated": 0, "table": "staff"}
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            UPDATE staff SET is_available = FALSE
            WHERE school_id = %s AND source_staff_id = ANY(%s) AND is_available = TRUE
            """,
            (school_id, ids),
        )
        return {"deactivated": cur.rowcount, "table": "staff"}


@school_scoped
def sync_attendance(rows: Iterable[dict[str, Any]],
                    dialect: Optional[str] = None,
                    school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    mapped = [map_attendance(r, dialect, school_id) for r in rows]
    mapped = [m for m in mapped if m.get("source_student_id") or m.get("student_id")]
    if not mapped:
        return {"upserted": 0, "table": "attendance_logs"}
    inserted = 0
    with get_pg_cursor() as (cur, _conn):
        for m in mapped:
            pk = _resolve_student_pk(cur, m["school_id"],
                                     m.get("source_student_id"), m.get("student_id"))
            if pk is None:
                continue
            cur.execute(
                """
                INSERT INTO attendance_logs (school_id, student_id, attendance_date, status, source)
                VALUES (%s, %s, %s, %s, 'sis')
                ON CONFLICT (student_id, attendance_date) DO UPDATE
                SET status = EXCLUDED.status, source = 'sis'
                """,
                (m["school_id"], pk, m["attendance_date"], m["status"]),
            )
            inserted += 1
    try:
        from alan import events as alan_events
        alan_events.emit_event(
            school_id=str(school_id)[:64],
            source="sis",
            event_type="attendance.sync.completed",
            external_id=f"attendance-sync:{str(school_id)[:64]}:{date.today().isoformat()}",
            payload={"upserted": inserted, "table": "attendance_logs"},
            coalesce_key=(
                f"attendance-sync:{str(school_id)[:64]}:{date.today().isoformat()}"
            ),
        )
    except Exception:
        # The attendance upsert already committed; event capture must not
        # turn a successful sync into a failure.
        pass
    return {"upserted": inserted, "table": "attendance_logs"}


@school_scoped
def sync_fees(rows: Iterable[dict[str, Any]],
              dialect: Optional[str] = None,
              school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    mapped = [map_fee(r, dialect, school_id) for r in rows]
    mapped = [m for m in mapped if m.get("source_student_id") or m.get("student_id")]
    if not mapped:
        return {"upserted": 0, "table": "fee_ledgers"}
    inserted = 0
    with get_pg_cursor() as (cur, _conn):
        for m in mapped:
            pk = _resolve_student_pk(cur, m["school_id"],
                                     m.get("source_student_id"), m.get("student_id"))
            if pk is None:
                continue
            cur.execute(
                """
                INSERT INTO fee_ledgers (
                    school_id, student_id, invoice_number, term_label,
                    amount_due, amount_paid, due_date, status, days_overdue
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (school_id, invoice_number) DO UPDATE SET
                    student_id = EXCLUDED.student_id,
                    amount_due = EXCLUDED.amount_due,
                    amount_paid = EXCLUDED.amount_paid,
                    due_date = EXCLUDED.due_date,
                    status = EXCLUDED.status,
                    days_overdue = EXCLUDED.days_overdue
                """,
                (
                    m["school_id"], pk, m["invoice_number"], m["term_label"],
                    m["amount_due"], m["amount_paid"], m["due_date"],
                    m["status"], m["days_overdue"],
                ),
            )
            inserted += 1
    return {"upserted": inserted, "table": "fee_ledgers"}


@school_scoped
def sync_staff(rows: Iterable[dict[str, Any]],
               dialect: Optional[str] = None,
               school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    mapped = [map_staff(r, dialect, school_id) for r in rows]
    mapped = [m for m in mapped if m.get("email")]
    if not mapped:
        return {"upserted": 0, "table": "staff"}
    inserted = 0
    with get_pg_cursor() as (cur, _conn):
        for m in mapped:
            if m.get("source_staff_id"):
                cur.execute(
                    """
                    INSERT INTO staff (
                        school_id, source_staff_id, full_name, email, role, subjects,
                        is_available, max_periods, assigned
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (school_id, source_staff_id) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        email = EXCLUDED.email,
                        role = EXCLUDED.role,
                        subjects = EXCLUDED.subjects,
                        is_available = EXCLUDED.is_available,
                        max_periods = EXCLUDED.max_periods,
                        assigned = EXCLUDED.assigned
                    """,
                    (
                        m["school_id"], m["source_staff_id"], m["full_name"], m["email"],
                        m["role"], m["subjects"], m["is_available"],
                        m["max_periods"], m["assigned"],
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO staff (
                        school_id, full_name, email, role, subjects,
                        is_available, max_periods, assigned
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (school_id, email) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        role = EXCLUDED.role,
                        subjects = EXCLUDED.subjects,
                        is_available = EXCLUDED.is_available,
                        max_periods = EXCLUDED.max_periods,
                        assigned = EXCLUDED.assigned
                    """,
                    (
                        m["school_id"], m["full_name"], m["email"], m["role"],
                        m["subjects"], m["is_available"], m["max_periods"], m["assigned"],
                    ),
                )
            inserted += 1
    return {"upserted": inserted, "table": "staff"}


@school_scoped
def sync_leave_requests(rows: Iterable[dict[str, Any]],
                        dialect: Optional[str] = None,
                        school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Idempotent staff-leave upsert, keyed on the source absence id."""
    mapped = [map_leave(r, dialect, school_id) for r in rows]
    mapped = [m for m in mapped if m.get("source_staff_id") or m.get("staff_id")]
    if not mapped:
        return {"upserted": 0, "table": "leave_requests"}
    inserted = 0
    with get_pg_cursor() as (cur, _conn):
        for m in mapped:
            staff_pk = None
            if m.get("source_staff_id"):
                cur.execute(
                    "SELECT staff_id FROM staff WHERE school_id = %s AND source_staff_id = %s",
                    (m["school_id"], m["source_staff_id"]),
                )
                found = cur.fetchone()
                if found:
                    staff_pk = found[0]
            elif m.get("staff_id") is not None:
                try:
                    staff_pk = int(m["staff_id"])
                except (TypeError, ValueError):
                    staff_pk = None
            if staff_pk is None:
                continue
            if m.get("source_leave_id"):
                cur.execute(
                    """
                    INSERT INTO leave_requests (
                        school_id, staff_id, leave_date, periods, reason,
                        subject_needed, status, source_leave_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (school_id, source_leave_id) DO UPDATE SET
                        staff_id = EXCLUDED.staff_id,
                        leave_date = EXCLUDED.leave_date,
                        periods = EXCLUDED.periods,
                        reason = EXCLUDED.reason,
                        subject_needed = EXCLUDED.subject_needed,
                        status = EXCLUDED.status
                    """,
                    (
                        m["school_id"], staff_pk, m["leave_date"], m["periods"],
                        m["reason"], m["subject_needed"], m["status"],
                        m["source_leave_id"],
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO leave_requests (
                        school_id, staff_id, leave_date, periods, reason,
                        subject_needed, status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        m["school_id"], staff_pk, m["leave_date"], m["periods"],
                        m["reason"], m["subject_needed"], m["status"],
                    ),
                )
            inserted += 1
    return {"upserted": inserted, "table": "leave_requests"}


# ---------------------------------------------------------------------------
# SEN / inclusion canonical store (Play #4)
# ---------------------------------------------------------------------------

def _resolve_student_pk_any(cur, school_id: str, row: dict[str, Any]) -> Optional[int]:
    """Resolve a surrogate student_id from either id shape."""
    if row.get("student_id") not in (None, ""):
        try:
            pk = int(row["student_id"])
            cur.execute(
                "SELECT student_id FROM students WHERE student_id=%s AND school_id=%s",
                (pk, school_id),
            )
            if cur.fetchone():
                return pk
        except (TypeError, ValueError):
            pass
    source = row.get("source_student_id")
    if source not in (None, ""):
        cur.execute(
            "SELECT student_id FROM students WHERE school_id=%s AND source_student_id=%s",
            (school_id, str(source)[:64]),
        )
        found = cur.fetchone()
        if found:
            return int(found[0])
    return None


@school_scoped
def upsert_sen_profile(profile: dict[str, Any],
                       school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Idempotently upsert one Students of Determination profile.

    Accepts either ``student_id`` (surrogate) or ``source_student_id`` so an
    intake form can work without leaking database keys. The uniqueness key is
    ``(school_id, student_id)``; nothing is ever deleted.
    """
    ensure_sen_schema()
    sid = str(profile.get("school_id") or school_id)[:64]
    category = str(profile.get("sen_category") or "").strip()
    if not category:
        raise ValueError("sen_category is required")
    review = profile.get("iep_review_date")
    review_date = _as_date(review)
    if review_date is None:
        raise ValueError("iep_review_date must be a valid ISO date")
    tier = int(profile.get("tier") or 1)
    if tier < 1 or tier > 3:
        raise ValueError("tier must be between 1 and 3")
    try:
        ia_hours = float(profile.get("individual_assistant_hours") or 0)
    except (TypeError, ValueError):
        raise ValueError("individual_assistant_hours must be numeric")
    accommodations = profile.get("accommodations") or []
    if not isinstance(accommodations, list):
        accommodations = [str(accommodations)]
    pass_status = str(profile.get("pass_sync_status") or "PENDING_PASS_SYNC")
    if pass_status not in {"PENDING_PASS_SYNC", "SYNCED", "EXEMPT"}:
        raise ValueError("pass_sync_status must be PENDING_PASS_SYNC, SYNCED or EXEMPT")

    with get_pg_cursor() as (cur, _conn):
        pk = _resolve_student_pk_any(cur, sid, profile)
        if pk is None:
            raise ValueError("student not found for this school")
        cur.execute(
            """
            INSERT INTO sen_profiles (
                school_id, student_id, sen_category, tier, iep_review_date,
                individual_assistant_hours, accommodations, attendance_exempt,
                pass_sync_status, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,NOW())
            ON CONFLICT (school_id, student_id) DO UPDATE SET
                sen_category = EXCLUDED.sen_category,
                tier = EXCLUDED.tier,
                iep_review_date = EXCLUDED.iep_review_date,
                individual_assistant_hours = EXCLUDED.individual_assistant_hours,
                accommodations = EXCLUDED.accommodations,
                attendance_exempt = EXCLUDED.attendance_exempt,
                pass_sync_status = EXCLUDED.pass_sync_status,
                updated_at = NOW()
            RETURNING sen_id, school_id, student_id, sen_category, tier,
                      iep_review_date, individual_assistant_hours, accommodations,
                      attendance_exempt, pass_sync_status, updated_at
            """,
            (
                sid, pk, category, tier, review_date, ia_hours,
                json.dumps(accommodations),
                bool(profile.get("attendance_exempt", False)), pass_status,
            ),
        )
        cols = [d[0] for d in cur.description]
        record = dict(zip(cols, cur.fetchone()))
    record["iep_review_date"] = str(record["iep_review_date"])
    record["updated_at"] = record["updated_at"].isoformat()
    return record


@school_scoped
def record_sen_intervention(intervention: dict[str, Any],
                            school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Append one dated SEN intervention log row."""
    ensure_sen_schema()
    sid = str(intervention.get("school_id") or school_id)[:64]
    notes = str(intervention.get("notes") or "").strip()
    if not notes:
        raise ValueError("notes is required")
    when = _as_date(intervention.get("intervention_date"))
    if when is None:
        raise ValueError("intervention_date must be a valid ISO date")
    with get_pg_cursor() as (cur, _conn):
        pk = _resolve_student_pk_any(cur, sid, intervention)
        if pk is None:
            raise ValueError("student not found for this school")
        staff_pk = intervention.get("staff_id")
        if staff_pk in (None, ""):
            staff_pk = None
        else:
            try:
                staff_pk = int(staff_pk)
            except (TypeError, ValueError):
                staff_pk = None
        cur.execute(
            """
            INSERT INTO sen_interventions (
                school_id, student_id, staff_id, intervention_date, domain,
                notes, outcome_metric
            ) VALUES (%s,%s,%s,%s,%s,%s,%s)
            RETURNING intervention_id, school_id, student_id, staff_id,
                      intervention_date, domain, notes, outcome_metric, created_at
            """,
            (
                sid, pk, staff_pk, when,
                str(intervention.get("domain") or "academic")[:64], notes,
                (str(intervention.get("outcome_metric"))[:128]
                 if intervention.get("outcome_metric") else None),
            ),
        )
        cols = [d[0] for d in cur.description]
        row = dict(zip(cols, cur.fetchone()))
    row["intervention_date"] = str(row["intervention_date"])
    row["created_at"] = row["created_at"].isoformat()
    return row


@school_scoped
def get_sen_compliance_gaps(school_id: str = DEFAULT_SCHOOL_ID,
                            reference_date: Optional[date] = None,
                            *, intervention_lookback_days: int = 90) -> dict[str, Any]:
    """Return SEN profiles and the three regulator-visible exception classes."""
    ensure_sen_schema()
    ref = _as_date(reference_date) or date.today()
    lookback = max(1, int(intervention_lookback_days))
    cutoff = ref - timedelta(days=lookback)
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            SELECT p.sen_id, p.school_id, p.student_id, s.source_student_id,
                   s.first_name, s.last_name, s.grade_level, s.curriculum_track,
                   p.sen_category, p.tier, p.iep_review_date,
                   p.individual_assistant_hours, p.accommodations,
                   p.attendance_exempt, p.pass_sync_status, p.updated_at,
                   (SELECT MAX(i.intervention_date) FROM sen_interventions i
                     WHERE i.school_id = p.school_id AND i.student_id = p.student_id)
                       AS last_intervention_date
            FROM sen_profiles p
            JOIN students s ON s.student_id = p.student_id AND s.school_id = p.school_id
            WHERE p.school_id = %s
            ORDER BY p.iep_review_date, s.grade_level, s.last_name
            """,
            (str(school_id)[:64],),
        )
        cols = [d[0] for d in cur.description]
        profiles = []
        for raw in cur.fetchall():
            row = dict(zip(cols, raw))
            row["iep_review_date"] = str(row["iep_review_date"])
            row["updated_at"] = row["updated_at"].isoformat()
            row["last_intervention_date"] = (str(row["last_intervention_date"])
                                              if row["last_intervention_date"] else None)
            row["individual_assistant_hours"] = float(row["individual_assistant_hours"])
            row["student_name"] = f"{row['first_name']} {row['last_name']}".strip()
            profiles.append(row)

    gaps: list[dict[str, Any]] = []
    for row in profiles:
        base = {
            "student_id": row["student_id"],
            "source_student_id": row.get("source_student_id"),
            "student_name": row["student_name"],
            "grade_level": row["grade_level"],
            "curriculum_track": row.get("curriculum_track"),
            "sen_category": row["sen_category"],
            "tier": row["tier"],
            "iep_review_date": row["iep_review_date"],
            "individual_assistant_hours": float(row["individual_assistant_hours"]),
            "attendance_exempt": bool(row["attendance_exempt"]),
            "pass_sync_status": row["pass_sync_status"],
        }
        review = _as_date(row["iep_review_date"])
        if review is not None and review < ref:
            gaps.append({**base, "risk_type": "SEN_IEP_OVERDUE",
                         "detail": {"days_overdue": (ref - review).days}})
        last_log = _as_date(row.get("last_intervention_date"))
        if last_log is None or last_log < cutoff:
            gaps.append({**base, "risk_type": "SEN_INTERVENTION_GAP",
                         "detail": {"last_intervention_date": row.get("last_intervention_date"),
                                    "lookback_days": lookback}})
        if row["pass_sync_status"] == "PENDING_PASS_SYNC":
            gaps.append({**base, "risk_type": "SEN_PASS_UNSYNCED",
                         "detail": {"pass_sync_status": row["pass_sync_status"]}})

    counts: dict[str, int] = {}
    for gap in gaps:
        counts[gap["risk_type"]] = counts.get(gap["risk_type"], 0) + 1
    return {
        "status": "OK",
        "school_id": str(school_id)[:64],
        "reference_date": ref.isoformat(),
        "profiles": profiles,
        "gaps": gaps,
        "counts": counts,
        "profile_count": len(profiles),
    }


@school_scoped
def sync_sen_risk_flags(gaps: list[dict[str, Any]],
                        students: Optional[list[dict[str, Any]]] = None,
                        school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Mirror SEN exception flags into the same graph shape as other risks."""
    risk_by_student: dict[str, list[str]] = {}
    for gap in gaps:
        key = str(gap.get("source_student_id") or gap.get("student_id") or "")
        if not key:
            continue
        risk_by_student.setdefault(key, [])
        if gap["risk_type"] not in risk_by_student[key]:
            risk_by_student[key].append(gap["risk_type"])
    rows = students or [
        {
            "source_student_id": gap.get("source_student_id"),
            "student_id": gap.get("student_id"),
            "first_name": (gap.get("student_name") or "Student").split(" ")[0],
            "last_name": (gap.get("student_name") or "Student").split(" ")[-1],
            "grade_level": gap.get("grade_level") or 1,
            "school_id": gap.get("school_id") or school_id,
            "curriculum_track": gap.get("curriculum_track"),
        }
        for gap in gaps
        if gap.get("source_student_id")
    ]
    if not rows:
        return {"students_upserted": 0, "risk_edges": 0}
    return sync_students_to_graph(rows, risk_by_student, school_id=school_id)


# ---------------------------------------------------------------------------
# Neo4j bridge (Student / RiskFlag consistent with build_knowledge_graph.py)
# ---------------------------------------------------------------------------

def _neo4j_driver():
    return GraphDatabase.driver(
        NEO4J_URI,
        auth=(NEO4J_USER, NEO4J_PASSWORD),
        max_connection_pool_size=8,
        connection_acquisition_timeout=15,
    )


def compute_risk_flags(student: dict[str, Any],
                       attendance_rate: Optional[float] = None,
                       max_days_overdue: int = 0) -> list[str]:
    """Derive MSOE risk types from canonical student + derived metrics."""
    flags: list[str] = []
    vax = (student.get("vaccination_status") or "").lower()
    if vax in {"expired", "missing"}:
        flags.append("VACCINATION_EXPIRED")
    if attendance_rate is not None and float(attendance_rate) < 85:
        flags.append("CHRONIC_ATTENDANCE")
    if int(max_days_overdue or 0) > 60:
        flags.append("FEE_OVERDUE")
    return flags


def sync_students_to_graph(students: list[dict[str, Any]],
                           risk_by_student: Optional[dict[str, list[str]]] = None,
                           school_id: str = DEFAULT_SCHOOL_ID
                           ) -> dict[str, Any]:
    """Create/update Student nodes and HAS_RISK → RiskFlag edges in Neo4j."""
    if not students:
        return {"students_upserted": 0, "risk_edges": 0}
    risk_by_student = risk_by_student or {}
    rows = []
    for s in students:
        sid = s.get("source_student_id") or s.get("student_id")
        if not sid:
            continue
        sid = str(sid)
        full_name = f"{s.get('first_name', '')} {s.get('last_name', '')}".strip()
        rows.append({
            "student_id": sid,
            "school_id": s.get("school_id") or school_id,
            "full_name": full_name,
            "grade_level": int(s.get("grade_level") or 1),
            "school_name": s.get("school_name") or DEFAULT_SCHOOL_NAME,
            "emirate": s.get("emirate") or DEFAULT_EMIRATE,
            "risks": risk_by_student.get(sid, []),
        })

    driver = _neo4j_driver()
    risk_edges = 0
    try:
        with driver.session() as session:
            session.run(
                """
                UNWIND $rows AS row
                MERGE (s:Student {student_id: row.student_id, school_id: row.school_id})
                SET s.full_name = row.full_name,
                    s.grade_level = row.grade_level,
                    s.school_name = row.school_name,
                    s.emirate = row.emirate
                """,
                rows=rows,
            )
            for row in rows:
                for risk in row["risks"]:
                    session.run(
                        """
                        MATCH (s:Student {student_id: $sid, school_id: $school_id})
                        MERGE (rf:RiskFlag {type: $risk, school_id: $school_id})
                        MERGE (s)-[:HAS_RISK]->(rf)
                        """,
                        sid=row["student_id"], risk=risk, school_id=row["school_id"],
                    )
                    risk_edges += 1
                    # ADDRESSED_BY is resolved from the school's pack config
                    # (<pack>/pack.config.yml RISK_POLICY_MAP) through
                    # policy_pack.link_risk_to_clause — the same query
                    # build_knowledge_graph uses.  The clause heading is never
                    # hardcoded here, so a client pack with different headings
                    # still resolves; a school with no pack gets no edge rather
                    # than someone else's clause.
                    policy_pack.link_risk_to_clause(session, risk, row["school_id"])
    finally:
        driver.close()
    return {"students_upserted": len(rows), "risk_edges": risk_edges}


# ---------------------------------------------------------------------------
# Webhook router (real-time sync hooks)
# ---------------------------------------------------------------------------
# Mirrors common LMS webhook envelopes:
#   {"event": "sis.student.updated", "data": {...}}
#   {"event": "enrollment.created", "data": {...}}
#   {"event": "sis.user.updated", "data": {...}}

_EVENT_ROUTES = {
    "sis.student.updated": "student",
    "sis.student.created": "student",
    "student.updated": "student",
    "student.created": "student",
    "sis.user.updated": "student",
    "user.updated": "staff_or_student",
    "sis.attendance.updated": "attendance",
    "attendance.updated": "attendance",
    "sis.fees.updated": "fee",
    "fee.updated": "fee",
    "sis.staff.updated": "staff",
    "staff.updated": "staff",
    "enrollment.updated": "student",
}


def handle_webhook(payload: dict[str, Any],
                   dialect: Optional[str] = None,
                   school_id: str = DEFAULT_SCHOOL_ID) -> dict[str, Any]:
    """Route a webhook event into the appropriate SIS sync."""
    event = str(payload.get("event") or payload.get("type") or "").strip().lower()
    data = payload.get("data") or payload.get("object") or payload
    if not isinstance(data, dict):
        return {"status": "ERROR", "detail": "webhook data must be an object"}
    sid = str(payload.get("school_id") or data.get("school_id") or school_id)[:64]

    # Connector-owned dialects (C.6): map through the registered connector,
    # then upsert the canonical batch through the same target path.
    if dialect in _REGISTRY_DIALECTS:
        batch = _connector_batch(dialect, payload if any(
            k in payload for k in ("users", "orgs", "classes", "data")) else data, sid)
        summary = ingest_batch(batch, sync_graph=True)
        return {
            "status": "OK",
            "event": event or "inferred",
            "routed_to": f"connector:{dialect}",
            "school_id": sid,
            "result": summary,
        }

    kind = _EVENT_ROUTES.get(event)
    if kind is None:
        # Infer from payload keys
        if any(k in data for k in ("attendance_date", "status", "type")) and (
                "student_id" in data or "source_student_id" in data):
            kind = "attendance"
        elif any(k in data for k in ("amount_due", "amount", "due_date", "dueDate")):
            kind = "fee"
        elif any(k in data for k in ("subjects", "max_periods", "gibbonStaffID")):
            kind = "staff"
        else:
            kind = "student"

    if kind == "student":
        result = sync_students([data], dialect=dialect, school_id=sid)
        # keep graph consistent for real-time student updates
        mapped = map_student(data, dialect, sid)
        graph_key = mapped.get("source_student_id")
        if graph_key:
            risks = compute_risk_flags(mapped)
            graph = sync_students_to_graph(
                [mapped], {graph_key: risks}, school_id=sid,
            )
            result["graph"] = graph
    elif kind == "staff_or_student":
        if "subjects" in data or "max_periods" in data:
            result = sync_staff([data], dialect=dialect, school_id=sid)
        else:
            result = sync_students([data], dialect=dialect, school_id=sid)
    elif kind == "attendance":
        result = sync_attendance([data], dialect=dialect, school_id=sid)
    elif kind == "fee":
        result = sync_fees([data], dialect=dialect, school_id=sid)
    elif kind == "staff":
        result = sync_staff([data], dialect=dialect, school_id=sid)
    else:
        result = {"status": "ERROR", "detail": f"unhandled event '{event}'"}

    return {
        "status": "OK",
        "event": event or "inferred",
        "routed_to": kind,
        "school_id": sid,
        "result": result,
    }


def ingest_batch(batch: "Any", sync_graph: bool = True) -> dict[str, Any]:
    """Upsert a :class:`connectors.base.CanonicalBatch` (already-canonical rows).

    This is the target every connector maps into — the normalisers and the
    upserts live here, not in the connectors.  Returns the same summary shape
    :func:`batch_sync` produces.
    """
    sid = str(batch.school_id or DEFAULT_SCHOOL_ID)[:64]
    summary: dict[str, Any] = {
        "status": "OK",
        "dialect": getattr(batch, "source", "") or "canonical",
        "school_id": sid,
        "started_at": datetime.utcnow().isoformat() + "Z",
        "syncs": {},
        "connector_errors": list(getattr(batch, "errors", []) or []),
        "connector_meta": dict(getattr(batch, "meta", {}) or {}),
    }
    students = list(getattr(batch, "students", []) or [])
    if students:
        summary["syncs"]["students"] = sync_students(students, dialect="canonical", school_id=sid)
    attendance = list(getattr(batch, "attendance", []) or [])
    if attendance:
        summary["syncs"]["attendance"] = sync_attendance(
            attendance, dialect="canonical", school_id=sid)
    fees = list(getattr(batch, "fees", []) or [])
    if fees:
        summary["syncs"]["fees"] = sync_fees(fees, dialect="canonical", school_id=sid)
    staff = list(getattr(batch, "staff", []) or [])
    if staff:
        summary["syncs"]["staff"] = sync_staff(staff, dialect="canonical", school_id=sid)
    leave_requests = list(getattr(batch, "leave_requests", []) or [])
    if leave_requests:
        summary["syncs"]["leave_requests"] = sync_leave_requests(
            leave_requests, dialect="canonical", school_id=sid)

    if sync_graph and students:
        mapped = [map_student(s, "canonical", sid) for s in students]
        risk_map = {}
        for m in mapped:
            graph_key = m.get("source_student_id")
            if not graph_key:
                continue
            risk_map[graph_key] = compute_risk_flags(m)
        summary["syncs"]["graph"] = sync_students_to_graph(mapped, risk_map, school_id=sid)

    # Tombstones (N.3): source ids that vanished upstream flip is_active /
    # is_available off — never a full-row overwrite.
    meta = getattr(batch, "meta", {}) or {}
    vanished_students = [str(i) for i in meta.get("vanished_student_source_ids") or []]
    if vanished_students:
        summary["syncs"]["deactivated_students"] = deactivate_students(sid, vanished_students)
    vanished_staff = [str(i) for i in meta.get("vanished_staff_source_ids") or []]
    if vanished_staff:
        summary["syncs"]["deactivated_staff"] = deactivate_staff_members(sid, vanished_staff)

    sen_rows = list(meta.get("sen_profiles") or [])
    if sen_rows:
        sen_upserted = 0
        for sen_row in sen_rows:
            if not isinstance(sen_row, dict):
                continue
            try:
                upsert_sen_profile(sen_row, school_id=sid)
                sen_upserted += 1
            except Exception as exc:
                summary["connector_errors"].append(f"sen_profiles: {exc}")
        summary["syncs"]["sen_profiles"] = {"upserted": sen_upserted, "table": "sen_profiles"}

    summary["finished_at"] = datetime.utcnow().isoformat() + "Z"
    return summary


# Connector dialects routed through the registry (C.6): oneroster-csv,
# oneroster-rest, graph_education — plus the Phase 4 natives and fallback.
_CONNECTOR_DIALECTS = frozenset({"oneroster-csv", "oneroster-rest", "graph_education",
                                 "gibbon", "openeducat", "canvas",
                                 "isams", "powerschool", "csv_drop"})

# Dialects whose request payloads are mapped by the registered connector
# (not by the legacy field maps in this module).
_REGISTRY_DIALECTS = frozenset({"oneroster-csv", "oneroster-rest", "graph_education",
                                "isams", "powerschool", "csv_drop"})


def _connector_batch(dialect: str, payload: dict[str, Any],
                     sid: str) -> "Any":
    """Run a registered connector's webhook() over the request payload."""
    import connectors
    connector = connectors.create(dialect, school_id=sid)
    return connector.webhook(payload)


def batch_sync(payload: dict[str, Any]) -> dict[str, Any]:
    """Batched sync from a SIS export / nightly job.

    Accepts::
        {
          "dialect": "gibbon"|"openeducat"|"canvas"
                    |"oneroster-csv"|"oneroster-rest"|"graph_education"|null,
          "school_id": "default",
          "students": [...], "attendance": [...],
          "fees": [...], "staff": [...],
          "oneroster": {"orgs": [...], "users": [...], ...},   # bulk set
          "sync_graph": true
        }

    Connector dialects (oneroster-*) are mapped by the registered connector;
    legacy dialects map through the field maps in this module.
    """
    dialect = payload.get("dialect")
    sid = str(payload.get("school_id") or DEFAULT_SCHOOL_ID)[:64]

    # --- connector-owned dialects (OneRoster + Graph Education bindings) ---
    if dialect in _REGISTRY_DIALECTS:
        body = dict(payload)
        if isinstance(payload.get("oneroster"), dict):
            # bulk-set form: {"oneroster": {"orgs": …, "users": …, …}}
            body.update(payload["oneroster"])
        batch = _connector_batch(dialect, body, sid)
        summary = ingest_batch(batch, sync_graph=payload.get("sync_graph", True))
        summary["dialect"] = dialect
        return summary

    summary: dict[str, Any] = {
        "status": "OK",
        "dialect": dialect or "auto",
        "school_id": sid,
        "started_at": datetime.utcnow().isoformat() + "Z",
        "syncs": {},
    }
    students = payload.get("students") or []
    if students:
        summary["syncs"]["students"] = sync_students(students, dialect=dialect, school_id=sid)
    attendance = payload.get("attendance") or []
    if attendance:
        summary["syncs"]["attendance"] = sync_attendance(attendance, dialect=dialect, school_id=sid)
    fees = payload.get("fees") or []
    if fees:
        summary["syncs"]["fees"] = sync_fees(fees, dialect=dialect, school_id=sid)
    staff = payload.get("staff") or []
    if staff:
        summary["syncs"]["staff"] = sync_staff(staff, dialect=dialect, school_id=sid)

    if payload.get("sync_graph", True) and students:
        mapped = [map_student(s, dialect, sid) for s in students]
        risk_map = {}
        for m in mapped:
            graph_key = m.get("source_student_id")
            if not graph_key:
                continue
            risk_map[graph_key] = compute_risk_flags(m)
        summary["syncs"]["graph"] = sync_students_to_graph(mapped, risk_map, school_id=sid)

    summary["finished_at"] = datetime.utcnow().isoformat() + "Z"
    return summary


# ---------------------------------------------------------------------------
# Schema health probe
# ---------------------------------------------------------------------------

def _connector_health_snapshot(school_ids: Optional[list[str]] = None) -> dict[str, Any]:
    """Per-connector health from the registry (C.6 / N.5).  Never raises."""
    try:
        import connectors
        return connectors.connector_health(school_ids=school_ids)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}


def _known_school_ids(cur) -> list[str]:
    """School ids with rows in MSOE — the per-school health dimension (N.5)."""
    try:
        cur.execute("SELECT DISTINCT school_id FROM students ORDER BY school_id")
        return [str(r[0]) for r in cur.fetchall()]
    except Exception:
        return []


def _sync_snapshot(school_ids: Optional[list[str]] = None) -> dict[str, Any]:
    """Durable sync-loop health for the primary school (G5.2).  Never raises."""
    try:
        from connectors.state import default_store, read_sync_run
        school_id = (os.environ.get("MSOE_SCHOOL_ID")
                     or (school_ids[0] if school_ids else "default"))
        record = read_sync_run(default_store(), "gibbon", school_id)
        return {"connector": "gibbon", **record}
    except Exception as exc:
        return {"connector": "gibbon", "school_id": "default",
                "last_success_at": None, "last_error": None,
                "rows_in_last_sync": {}, "watermark": None, "failures": 0,
                "dead_letter": None,
                "detail": f"{type(exc).__name__}: {exc}"[:200]}


def schema_status() -> dict[str, Any]:
    """Describe what the adapter can currently write to."""
    tables = {"students": False, "attendance_logs": False,
              "fee_ledgers": False, "staff": False}
    school_ids: list[str] = []
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                """
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name IN %s
                """,
                (tuple(tables.keys()),),
            )
            found = {r[0] for r in cur.fetchall()}
            for t in tables:
                tables[t] = t in found
            school_ids = _known_school_ids(cur)
    except Exception as exc:
        return {"status": "ERROR", "detail": str(exc)[:200], "tables": tables,
                "sync": _sync_snapshot()}
    return {
        "status": "OK" if all(tables.values()) else "DEGRADED",
        "tables": tables,
        "dialects_supported": sorted(set(STUDENT_FIELD_MAPS) | _CONNECTOR_DIALECTS),
        "webhook_events": list(_EVENT_ROUTES.keys()),
        "connectors": _connector_health_snapshot(school_ids=school_ids),
        "sync": _sync_snapshot(school_ids),
    }
