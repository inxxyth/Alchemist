"""Clinic episode service.

A clinic episode is a closed record: coded complaint, observations, actions,
medication, notification, attendance effect, outcome and follow-up. Nothing
leaves the system without a human approval; medication safety is checked before
staging and again before approval.

The module deliberately does not import ``main``. Callers pass the existing
``approval_store`` where a consequential write must be staged.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Optional

import psycopg2
from psycopg2.extras import Json, RealDictCursor

import audit_log
import family_inbox
import pii_guard
import policy_pack

from db_config import pg_connect
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 5

GST = timezone(timedelta(hours=4))

ARRIVAL_SOURCES = ("walk_in", "teacher_referral", "self_referral", "emergency")
TRIAGE_LEVELS = ("routine", "urgent", "emergency")
ATTENDANCE_EFFECTS = ("none", "medical_excused", "partial_day", "sent_home")
OUTCOMES = ("returned_to_class", "collected_by_parent", "hospital",
            "sent_home_alone", "referred_external")
ACTION_CODES = ("rest", "medication", "first_aid", "contact_parent",
                "send_home", "return_to_class", "refer_external",
                "emergency_response")
EPISODE_STATUSES = ("OPEN", "AWAITING_ATTENDANCE", "AWAITING_NOTIFICATION",
                    "CLOSED", "INCOMPLETE")
MEDICATION_ROUTES = ("oral", "topical", "inhaled", "injected", "nasal", "other")
FOLLOWUP_SOURCES = ("manual", "repeat_visit", "outbreak", "safeguarding",
                    "incomplete_episode", "medication", "absence_correlation")
FOLLOWUP_OWNERS = ("school_nurse", "wellbeing_team", "inclusion_team",
                   "designated_safeguarding_lead", "principal")
FOLLOWUP_REASONS = ("REPEAT_VISIT_REVIEW", "OUTBREAK_REVIEW",
                    "SAFEGUARDING_REVIEW", "INCOMPLETE_EPISODE",
                    "MEDICATION_REVIEW", "ABSENCE_CORRELATION",
                    "CLINIC_FOLLOW_UP", "INCIDENT_REPORT")

CLINIC_COMPLAINTS = {
    "headache": "Headache",
    "fever": "Fever / high temperature",
    "gastro": "Gastrointestinal symptoms",
    "vomiting": "Vomiting",
    "cough": "Cough / cold",
    "sore_throat": "Sore throat",
    "rash": "Rash",
    "conjunctivitis": "Eye redness / conjunctivitis",
    "injury": "Injury",
    "fall": "Fall",
    "burn": "Burn",
    "head_injury": "Head injury",
    "bruise": "Bruising",
    "asthma": "Asthma / breathing difficulty",
    "allergic_reaction": "Allergic reaction",
    "diabetes": "Diabetes / low blood sugar",
    "epilepsy": "Seizure",
    "menstrual": "Menstrual symptoms",
    "dental": "Dental",
    "other": "Other (see coded notes)",
}
OUTBREAK_COMPLAINTS = frozenset({"fever", "gastro", "vomiting", "cough",
                                 "sore_throat", "rash", "conjunctivitis"})
INJURY_COMPLAINTS = frozenset({"injury", "fall", "burn", "head_injury", "bruise"})
URGENT_COMPLAINTS = frozenset({"head_injury", "allergic_reaction", "asthma",
                               "epilepsy"})

MEDICATIONS = {
    "paracetamol": "Paracetamol",
    "ibuprofen": "Ibuprofen",
    "antihistamine": "Antihistamine",
    "salbutamol": "Salbutamol inhaler",
    "adrenaline_autoinjector": "Adrenaline auto-injector",
    "insulin": "Insulin",
    "oral_rehydration": "Oral rehydration solution",
    "other": "Other (named by the nurse)",
}

MEDICATION_CONSENT_PREFIX = "clinic_medication:"
MEDICATION_CONSENT_ANY = "clinic_medication:any"

CLINIC_RISK_TYPES = (
    "CLINIC_DISPOSITION",
    "CLINIC_PARENT_NOTIFICATION",
    "CLINIC_REPEAT_VISIT",
    "CLINIC_EPISODE_INCOMPLETE",
    "CLINIC_MEDICATION_CONSENT",
    "CLINIC_OUTBREAK_CLUSTER",
    "CLINIC_SAFEGUARDING_REVIEW",
    "CLINIC_INCIDENT_REPORTING",
)

_ACTION_LABELS = {
    "rest": "Rest in the clinic",
    "medication": "Medication administered",
    "first_aid": "First aid",
    "contact_parent": "Parent contacted",
    "send_home": "Sent home",
    "return_to_class": "Returned to class",
    "refer_external": "External referral",
    "emergency_response": "Emergency response",
}
_ATTENDANCE_LABELS = {
    "none": "No attendance change",
    "medical_excused": "Medically excused",
    "partial_day": "Partial day",
    "sent_home": "Sent home",
}
_OUTCOME_LABELS = {
    "returned_to_class": "Returned to class",
    "collected_by_parent": "Collected by a parent",
    "hospital": "Hospital",
    "sent_home_alone": "Sent home",
    "referred_external": "Referred externally",
}

_NOTIFICATION_COPY = {
    "en": {
        "subject": "Clinic visit update for {name}",
        "body": (
            "Dear Parent/Guardian,\n\n"
            "{name} visited the school clinic at {time} with {complaint}.\n"
            "Triage: {triage}.\n"
            "{actions}\n"
            "Outcome: {outcome}.\n"
            "Attendance: {attendance}.\n\n"
            "{collect_line}\n"
            "This message records the clinic visit; it is not a diagnosis. "
            "Please contact the school clinic if you have any questions.\n\n"
            "School Clinic"
        ),
        "collect": "Please collect your child from the school clinic.",
    },
    "ar": {
        "subject": "تحديث زيارة العيادة لـ {name}",
        "body": (
            "عزيزي ولي الأمر،\n\n"
            "زار {name} عيادة المدرسة الساعة {time} بسبب {complaint}.\n"
            "درجة الأولوية: {triage}.\n"
            "{actions}\n"
            "النتيجة: {outcome}.\n"
            "الحضور: {attendance}.\n\n"
            "{collect_line}\n"
            "هذه الرسالة توثق زيارة العيادة وليست تشخيصاً طبياً. "
            "يرجى التواصل مع عيادة المدرسة عند وجود أي استفسار.\n\n"
            "عيادة المدرسة"
        ),
        "collect": "يرجى الحضور لاستلام طفلك من عيادة المدرسة.",
    },
}

CLINIC_DDL = """
CREATE TABLE IF NOT EXISTS clinic_student_profiles (
    profile_id              BIGSERIAL PRIMARY KEY,
    school_id               VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id              BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    allergies               JSONB NOT NULL DEFAULT '[]'::jsonb,
    chronic_conditions      JSONB NOT NULL DEFAULT '[]'::jsonb,
    emergency_contact_name  VARCHAR(128),
    emergency_contact_phone VARCHAR(32),
    notes                   TEXT,
    updated_by              VARCHAR(128),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_student_profiles_school_student_uidx
    ON clinic_student_profiles (school_id, student_id);

CREATE TABLE IF NOT EXISTS clinic_episodes (
    episode_id                BIGSERIAL PRIMARY KEY,
    school_id                 VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id                BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    opened_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at                 TIMESTAMPTZ,
    opened_by                 VARCHAR(128) NOT NULL,
    arrival_source            VARCHAR(32) NOT NULL DEFAULT 'walk_in',
    presenting_complaint      VARCHAR(64) NOT NULL,
    complaint_detail          TEXT,
    triage_level              VARCHAR(16) NOT NULL DEFAULT 'routine',
    temperature_c             NUMERIC(3,1),
    observations              JSONB NOT NULL DEFAULT '{}'::jsonb,
    disposition_recommendation JSONB NOT NULL DEFAULT '{}'::jsonb,
    disposition_reason        TEXT,
    attendance_effect         VARCHAR(24) NOT NULL DEFAULT 'none',
    attendance_minutes        SMALLINT,
    attendance_approval_id    VARCHAR(16),
    notification_required     BOOLEAN NOT NULL DEFAULT FALSE,
    notification_approval_id  VARCHAR(16),
    outcome                   VARCHAR(32),
    follow_up_due             DATE,
    safeguarding_flag         BOOLEAN NOT NULL DEFAULT FALSE,
    status                    VARCHAR(24) NOT NULL DEFAULT 'OPEN',
    incomplete_reason         TEXT,
    episode_hash              VARCHAR(64),
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_episodes_arrival_check CHECK (
        arrival_source IN ('walk_in','teacher_referral','self_referral','emergency')),
    CONSTRAINT clinic_episodes_triage_check CHECK (
        triage_level IN ('routine','urgent','emergency')),
    CONSTRAINT clinic_episodes_temperature_check CHECK (
        temperature_c IS NULL OR temperature_c BETWEEN 30.0 AND 45.0),
    CONSTRAINT clinic_episodes_attendance_check CHECK (
        attendance_effect IN ('none','medical_excused','partial_day','sent_home')),
    CONSTRAINT clinic_episodes_outcome_check CHECK (
        outcome IS NULL OR outcome IN ('returned_to_class','collected_by_parent',
                                       'hospital','sent_home_alone','referred_external')),
    CONSTRAINT clinic_episodes_status_check CHECK (
        status IN ('OPEN','AWAITING_ATTENDANCE','AWAITING_NOTIFICATION',
                   'CLOSED','INCOMPLETE'))
);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_student_opened_idx
    ON clinic_episodes (school_id, student_id, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_status_opened_idx
    ON clinic_episodes (school_id, status, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_complaint_opened_idx
    ON clinic_episodes (school_id, presenting_complaint, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_followup_due_idx
    ON clinic_episodes (school_id, follow_up_due) WHERE follow_up_due IS NOT NULL;

CREATE TABLE IF NOT EXISTS clinic_observations (
    observation_id BIGSERIAL PRIMARY KEY,
    school_id      VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id     BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id     BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    observed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    kind           VARCHAR(24) NOT NULL DEFAULT 'symptom',
    code           VARCHAR(64) NOT NULL,
    value_text     TEXT,
    value_num      NUMERIC(8,2),
    unit           VARCHAR(16),
    recorded_by    VARCHAR(128) NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_observations_kind_check CHECK (
        kind IN ('symptom','vital','note','injury','exposure'))
);
CREATE INDEX IF NOT EXISTS clinic_observations_school_student_idx
    ON clinic_observations (school_id, student_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS clinic_observations_episode_idx
    ON clinic_observations (school_id, episode_id, observed_at);

CREATE TABLE IF NOT EXISTS clinic_actions (
    clinic_action_id BIGSERIAL PRIMARY KEY,
    school_id        VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id       BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id       BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    action_code      VARCHAR(32) NOT NULL,
    status           VARCHAR(24) NOT NULL DEFAULT 'DONE',
    detail           JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_id      VARCHAR(16),
    acted_by         VARCHAR(128) NOT NULL,
    acted_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_actions_code_check CHECK (
        action_code IN ('rest','medication','first_aid','contact_parent',
                        'send_home','return_to_class','refer_external',
                        'emergency_response')),
    CONSTRAINT clinic_actions_status_check CHECK (
        status IN ('DONE','PENDING_APPROVAL','REFUSED','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_actions_episode_idx
    ON clinic_actions (school_id, episode_id, acted_at);
CREATE INDEX IF NOT EXISTS clinic_actions_school_student_idx
    ON clinic_actions (school_id, student_id, acted_at DESC);

CREATE TABLE IF NOT EXISTS clinic_medications (
    medication_id       BIGSERIAL PRIMARY KEY,
    school_id           VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id          BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id          BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    medication_code     VARCHAR(64) NOT NULL,
    medication_name     VARCHAR(128) NOT NULL,
    dose                VARCHAR(64) NOT NULL,
    route               VARCHAR(24) NOT NULL DEFAULT 'oral',
    consent_token_hash  VARCHAR(64),
    consent_policy_slug VARCHAR(128),
    allergy_check       JSONB NOT NULL DEFAULT '{}'::jsonb,
    status              VARCHAR(24) NOT NULL DEFAULT 'PENDING_APPROVAL',
    refusal_code        VARCHAR(48),
    refusal_reason      TEXT,
    approval_id         VARCHAR(16),
    administered_by     VARCHAR(128),
    administered_at     TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_medications_route_check CHECK (
        route IN ('oral','topical','inhaled','injected','nasal','other')),
    CONSTRAINT clinic_medications_status_check CHECK (
        status IN ('PENDING_APPROVAL','ADMINISTERED','REFUSED','REJECTED','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_medications_school_student_idx
    ON clinic_medications (school_id, student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS clinic_medications_episode_idx
    ON clinic_medications (school_id, episode_id, created_at);
CREATE INDEX IF NOT EXISTS clinic_medications_school_status_idx
    ON clinic_medications (school_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS clinic_followups (
    followup_id   BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id    BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
    episode_id    BIGINT REFERENCES clinic_episodes(episode_id) ON DELETE SET NULL,
    source        VARCHAR(24) NOT NULL DEFAULT 'manual',
    reason_code   VARCHAR(64) NOT NULL,
    reason        TEXT NOT NULL,
    detail        JSONB NOT NULL DEFAULT '{}'::jsonb,
    owner         VARCHAR(64) NOT NULL DEFAULT 'wellbeing_team',
    due_date      DATE NOT NULL,
    status        VARCHAR(24) NOT NULL DEFAULT 'OPEN',
    completed_at  TIMESTAMPTZ,
    completed_by  VARCHAR(128),
    created_by    VARCHAR(128) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_followups_source_check CHECK (
        source IN ('manual','repeat_visit','outbreak','safeguarding',
                   'incomplete_episode','medication','absence_correlation')),
    CONSTRAINT clinic_followups_status_check CHECK (
        status IN ('OPEN','DONE','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_followups_school_status_due_idx
    ON clinic_followups (school_id, status, due_date);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_followups_open_uidx
    ON clinic_followups (school_id, COALESCE(student_id, 0), reason_code)
    WHERE status = 'OPEN';

DO $$
BEGIN
    IF to_regclass('public.consent_tokens') IS NOT NULL THEN
        ALTER TABLE consent_tokens
            ADD COLUMN IF NOT EXISTS consent_given BOOLEAN NOT NULL DEFAULT FALSE;
    END IF;
END $$;
"""

_SCHEMA_READY = False


class ClinicError(ValueError):
    """A typed clinic refusal for the API layer."""

    def __init__(self, code: str, message: str, *, status_code: int = 409,
                 detail: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail or {}

    def as_detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.detail}


# ---------------------------------------------------------------------------
# Connection and serialisation helpers
# ---------------------------------------------------------------------------

def _connect():
    return pg_connect()


def ensure_schema(force: bool = False) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY and not force:
        return
    conn = pg_connect(owner=True)  # DDL stays on the owner connection
    try:
        with conn.cursor() as cur:
            cur.execute(CLINIC_DDL)
        conn.commit()
        _SCHEMA_READY = True
    finally:
        conn.close()


def _fetch(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _fetch_one(sql: str, params: Iterable[Any] = ()) -> Optional[dict[str, Any]]:
    rows = _fetch(sql, params)
    return rows[0] if rows else None


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


@school_scoped
def _audit(action: str, outcome: str, actor: str, school_id: str,
           detail: Optional[dict[str, Any]] = None) -> None:
    audit_log.record(
        audit_log.EVENT_CLINIC,
        action=action,
        outcome=outcome,
        actor=actor or school_id,
        school_id=school_id,
        detail=detail or {},
    )


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def thresholds() -> dict[str, int | str]:
    owner = str(os.environ.get("MSOE_CLINIC_SAFEGUARDING_OWNER",
                               "designated_safeguarding_lead")).strip()
    if owner not in FOLLOWUP_OWNERS:
        owner = "designated_safeguarding_lead"
    return {
        "repeat_visit_days": _env_int("MSOE_CLINIC_REPEAT_VISIT_DAYS", 30),
        "repeat_visit_min": _env_int("MSOE_CLINIC_REPEAT_VISIT_MIN", 3),
        "outbreak_days": _env_int("MSOE_CLINIC_OUTBREAK_DAYS", 7),
        "outbreak_min_students": _env_int("MSOE_CLINIC_OUTBREAK_MIN_STUDENTS", 5),
        "safeguarding_days": _env_int("MSOE_CLINIC_SAFEGUARDING_DAYS", 60),
        "safeguarding_min": _env_int("MSOE_CLINIC_SAFEGUARDING_MIN", 2),
        "absence_days": _env_int("MSOE_CLINIC_ABSENCE_DAYS", 30),
        "absence_min_visits": _env_int("MSOE_CLINIC_ABSENCE_MIN_VISITS", 2),
        "absence_min_absences": _env_int("MSOE_CLINIC_ABSENCE_MIN_ABSENCES", 3),
        "incomplete_hours": _env_int("MSOE_CLINIC_INCOMPLETE_HOURS", 24),
        "safeguarding_owner": owner,
    }


def catalog() -> dict[str, Any]:
    return {
        "arrival_sources": list(ARRIVAL_SOURCES),
        "triage_levels": list(TRIAGE_LEVELS),
        "attendance_effects": list(ATTENDANCE_EFFECTS),
        "outcomes": list(OUTCOMES),
        "action_codes": list(ACTION_CODES),
        "episode_statuses": list(EPISODE_STATUSES),
        "medication_routes": list(MEDICATION_ROUTES),
        "followup_sources": list(FOLLOWUP_SOURCES),
        "followup_owners": list(FOLLOWUP_OWNERS),
        "followup_reasons": list(FOLLOWUP_REASONS),
        "complaints": [{"code": k, "label": v} for k, v in CLINIC_COMPLAINTS.items()],
        "outbreak_complaints": sorted(OUTBREAK_COMPLAINTS),
        "injury_complaints": sorted(INJURY_COMPLAINTS),
        "medications": [{"code": k, "label": v} for k, v in MEDICATIONS.items()],
        "medication_consent_prefix": MEDICATION_CONSENT_PREFIX,
        "medication_consent_any": MEDICATION_CONSENT_ANY,
        "languages": ["en", "ar"],
        "pattern_kinds": ["repeat_visit", "possible_outbreak",
                          "safeguarding_review", "incomplete_episode",
                          "medication_safety", "absence_correlation",
                          "overdue_followup"],
        "thresholds": thresholds(),
    }


@school_scoped
def _clause(risk_type: str, school_id: str = "default") -> Optional[dict[str, Any]]:
    try:
        return policy_pack.clause_for_risk(school_id, risk_type)
    except Exception:
        return None


@school_scoped
def _citation(risk_type: str, school_id: str) -> dict[str, Any]:
    clause = _clause(risk_type, school_id)
    if not clause:
        return {}
    return {
        "risk_type": risk_type,
        "policy_title": clause.get("policy_title"),
        "policy_reference": clause.get("policy_reference"),
        "clause_number": clause.get("clause_number"),
        "heading": clause.get("heading"),
        "source_file": clause.get("source_file"),
    }


# ---------------------------------------------------------------------------
# Student and profile reads
# ---------------------------------------------------------------------------

_STUDENT_COLUMNS = """
    student_id, source_student_id, first_name, last_name, gender,
    grade_level, curriculum_track, school_name, emirate, nationality,
    parent_full_name, parent_email, parent_phone, preferred_language,
    vaccination_status, vaccination_expiry, family_id, is_active,
    date_of_birth, enrollment_date
"""


@school_scoped
def get_student(school_id: str, student_id: int) -> Optional[dict[str, Any]]:
    row = _fetch_one(
        f"SELECT {_STUDENT_COLUMNS} FROM students "
        "WHERE school_id = %s AND student_id = %s",
        (str(school_id)[:64], int(student_id)),
    )
    return _jsonable(row) if row else None


@school_scoped
def search_students(school_id: str, query: Optional[str] = None,
                    grade_level: Optional[int] = None,
                    limit: int = 50) -> list[dict[str, Any]]:
    params: list[Any] = [str(school_id)[:64]]
    where = ["school_id = %s", "is_active = TRUE"]
    if query:
        like = f"%{str(query).strip()[:80]}%"
        where.append("(first_name ILIKE %s OR last_name ILIKE %s "
                     "OR (first_name || ' ' || last_name) ILIKE %s "
                     "OR source_student_id ILIKE %s)")
        params.extend([like, like, like, like])
    if grade_level is not None:
        where.append("grade_level = %s")
        params.append(int(grade_level))
    params.append(max(1, min(int(limit), 50)))
    rows = _fetch(
        f"SELECT {_STUDENT_COLUMNS} FROM students WHERE {' AND '.join(where)} "
        "ORDER BY grade_level, last_name, first_name LIMIT %s",
        params,
    )
    return [_jsonable(r) for r in rows]


@school_scoped
def get_profile(school_id: str, student_id: int) -> dict[str, Any]:
    row = _fetch_one(
        "SELECT * FROM clinic_student_profiles "
        "WHERE school_id = %s AND student_id = %s",
        (str(school_id)[:64], int(student_id)),
    )
    if row:
        return _jsonable(row)
    return {
        "school_id": str(school_id)[:64],
        "student_id": int(student_id),
        "allergies": [],
        "chronic_conditions": [],
        "emergency_contact_name": None,
        "emergency_contact_phone": None,
        "notes": None,
    }


def _validate_allergy_list(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ClinicError("ARGS_INVALID", "allergies must be a list",
                          status_code=422)
    cleaned: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ClinicError("ARGS_INVALID",
                              "each allergy must be an object", status_code=422)
        unknown = set(item) - {"code", "label", "severity", "class"}
        if unknown:
            raise ClinicError(
                "ARGS_INVALID",
                f"unknown allergy key(s): {', '.join(sorted(unknown))}",
                status_code=422,
            )
        entry = {k: str(v)[:128] for k, v in item.items() if v is not None}
        if not entry.get("code") and not entry.get("label"):
            raise ClinicError("ARGS_INVALID",
                              "allergy needs a code or label", status_code=422)
        cleaned.append(entry)
    return cleaned


def _validate_condition_list(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ClinicError("ARGS_INVALID",
                          "chronic_conditions must be a list", status_code=422)
    cleaned: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ClinicError("ARGS_INVALID",
                              "each condition must be an object", status_code=422)
        unknown = set(item) - {"code", "label"}
        if unknown:
            raise ClinicError(
                "ARGS_INVALID",
                f"unknown condition key(s): {', '.join(sorted(unknown))}",
                status_code=422,
            )
        entry = {k: str(v)[:128] for k, v in item.items() if v is not None}
        if not entry.get("code") and not entry.get("label"):
            raise ClinicError("ARGS_INVALID",
                              "condition needs a code or label", status_code=422)
        cleaned.append(entry)
    return cleaned


@school_scoped
def upsert_profile(school_id: str, student_id: int, *, actor: str,
                   allergies: Any = None, chronic_conditions: Any = None,
                   emergency_contact_name: Optional[str] = None,
                   emergency_contact_phone: Optional[str] = None,
                   notes: Optional[str] = None) -> dict[str, Any]:
    student = get_student(school_id, student_id)
    if student is None:
        raise ClinicError("NO_EVIDENCE", f"Student {student_id} not found",
                          status_code=404)
    allergy_rows = _validate_allergy_list(allergies)
    condition_rows = _validate_condition_list(chronic_conditions)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_student_profiles (
                    school_id, student_id, allergies, chronic_conditions,
                    emergency_contact_name, emergency_contact_phone, notes,
                    updated_by, updated_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                ON CONFLICT (school_id, student_id) DO UPDATE SET
                    allergies = EXCLUDED.allergies,
                    chronic_conditions = EXCLUDED.chronic_conditions,
                    emergency_contact_name = EXCLUDED.emergency_contact_name,
                    emergency_contact_phone = EXCLUDED.emergency_contact_phone,
                    notes = EXCLUDED.notes,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = NOW()
                RETURNING *
                """,
                (str(school_id)[:64], int(student_id), Json(allergy_rows),
                 Json(condition_rows), emergency_contact_name,
                 emergency_contact_phone, notes, actor),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.profile.upsert", "UPSERTED", actor, str(school_id)[:64],
           {"student_id": int(student_id),
            "allergy_count": len(allergy_rows),
            "condition_count": len(condition_rows)})
    return _jsonable(row)


@school_scoped
def student_health_summary(school_id: str, student_id: int) -> dict[str, Any]:
    student = get_student(school_id, student_id)
    if student is None:
        raise ClinicError("NO_EVIDENCE", f"Student {student_id} not found",
                          status_code=404)
    profile = get_profile(school_id, student_id)
    consents = list_medication_consents(school_id, student_id)
    episodes = list_episodes(school_id, student_id=student_id, limit=10,
                             include_student_name=False)
    followups = list_followups(school_id, status="OPEN", limit=50)
    followups = [f for f in followups if int(f.get("student_id") or 0) == int(student_id)]
    recent = _fetch_one(
        "SELECT COUNT(*) AS visit_count FROM clinic_episodes "
        "WHERE school_id=%s AND student_id=%s AND opened_at >= NOW() - INTERVAL '30 days'",
        (str(school_id)[:64], int(student_id)),
    ) or {"visit_count": 0}
    vaccination = {
        "status": student.get("vaccination_status"),
        "expiry": student.get("vaccination_expiry"),
        "policy_clause": _citation("VACCINATION_EXPIRED", school_id),
    }
    return {
        "student": student,
        "profile": profile,
        "consents": consents,
        "recent_episodes": episodes,
        "recent_visit_count_30d": int(recent.get("visit_count") or 0),
        "vaccination": vaccination,
        "open_followups": followups,
    }


# ---------------------------------------------------------------------------
# Episode core
# ---------------------------------------------------------------------------

@school_scoped
def _episode_row(school_id: str, episode_id: int) -> Optional[dict[str, Any]]:
    return _fetch_one(
        "SELECT * FROM clinic_episodes WHERE school_id=%s AND episode_id=%s",
        (str(school_id)[:64], int(episode_id)),
    )


@school_scoped
def _require_episode(school_id: str, episode_id: int) -> dict[str, Any]:
    row = _episode_row(school_id, episode_id)
    if row is None:
        raise ClinicError("NO_EVIDENCE", f"Clinic episode {episode_id} not found",
                          status_code=404)
    return row


def _validate_code(value: Any, allowed: Iterable[str], field: str) -> str:
    text = str(value or "").strip()
    if text not in allowed:
        raise ClinicError(
            "ARGS_INVALID",
            f"{field} must be one of {list(allowed)}",
            status_code=422,
        )
    return text


def _observation_rows(observations: Any) -> list[dict[str, Any]]:
    if observations in (None, ""):
        return []
    if not isinstance(observations, dict):
        raise ClinicError("ARGS_INVALID", "observations must be an object",
                          status_code=422)
    allowed = {"onset", "duration_minutes", "witnessed", "injury_site",
               "reported_by", "notes"}
    unknown = set(observations) - allowed
    if unknown:
        raise ClinicError(
            "ARGS_INVALID",
            f"unknown observation key(s): {', '.join(sorted(unknown))}",
            status_code=422,
        )
    rows: list[dict[str, Any]] = []
    for key, value in observations.items():
        if value in (None, ""):
            continue
        kind = "note"
        if key in {"onset", "duration_minutes", "witnessed"}:
            kind = "symptom"
        elif key == "injury_site":
            kind = "injury"
        row = {"kind": kind, "code": key, "value_text": None,
               "value_num": None, "unit": None}
        if key == "duration_minutes":
            try:
                row["value_num"] = float(value)
                row["unit"] = "minutes"
            except (TypeError, ValueError):
                raise ClinicError("ARGS_INVALID",
                                  "duration_minutes must be numeric",
                                  status_code=422)
        else:
            row["value_text"] = str(value)[:2000]
        rows.append(row)
    return rows


def recommend_disposition(student: dict[str, Any],
                          episode: dict[str, Any]) -> dict[str, Any]:
    complaint = str(episode.get("presenting_complaint") or "")
    triage = str(episode.get("triage_level") or "routine")
    temp = episode.get("temperature_c")
    try:
        temp_value = float(temp) if temp is not None else None
    except (TypeError, ValueError):
        temp_value = None

    why: list[str] = []
    if triage == "emergency":
        action = "emergency_protocol"
        why.append("Triage is emergency.")
    elif complaint in URGENT_COMPLAINTS:
        action = "urgent_review"
        why.append(f"Complaint '{complaint}' requires urgent human review.")
    elif temp_value is not None and temp_value >= 39.5:
        action = "emergency_protocol"
        why.append("Temperature at or above 39.5 C.")
    elif temp_value is not None and temp_value >= 38.0:
        action = "send_home"
        why.append("Temperature at or above 38.0 C.")
    elif temp_value is not None and temp_value >= 37.5:
        action = "rest_and_recheck"
        why.append("Temperature at or above 37.5 C; rest and recheck.")
    else:
        action = "return_to_class"
        why.append("No coded urgent trigger in the recorded observations.")

    if triage == "urgent" and action == "return_to_class":
        action = "urgent_review"
        why.append("Triage is urgent; a human must review before return.")

    return {
        "recommended_action": action,
        "human_decision_required": True,
        "why": why,
        "temperature_c": temp_value,
        "triage_level": triage,
        "policy_clause": _clause("CLINIC_DISPOSITION", student.get("school_id", "default")),
        "student_id": student.get("student_id"),
        "episode_id": episode.get("episode_id"),
    }


@school_scoped
def open_episode(school_id: str, student_id: int, *, opened_by: str,
                 arrival_source: str, presenting_complaint: str,
                 triage_level: str = "routine", temperature_c: Any = None,
                 complaint_detail: Optional[str] = None,
                 observations: Any = None) -> dict[str, Any]:
    student = get_student(school_id, student_id)
    if student is None:
        raise ClinicError("NO_EVIDENCE", f"Student {student_id} not found",
                          status_code=404)
    if not student.get("is_active", True):
        raise ClinicError("ARGS_INVALID", f"Student {student_id} is inactive",
                          status_code=422)
    arrival = _validate_code(arrival_source, ARRIVAL_SOURCES, "arrival_source")
    triage = _validate_code(triage_level, TRIAGE_LEVELS, "triage_level")
    complaint = _validate_code(presenting_complaint, CLINIC_COMPLAINTS,
                               "presenting_complaint")
    if temperature_c not in (None, ""):
        try:
            temperature = round(float(temperature_c), 1)
        except (TypeError, ValueError):
            raise ClinicError("ARGS_INVALID", "temperature_c must be numeric",
                              status_code=422)
        if not 30.0 <= temperature <= 45.0:
            raise ClinicError("ARGS_INVALID", "temperature_c must be 30.0-45.0",
                              status_code=422)
    else:
        temperature = None
    obs_rows = _observation_rows(observations)
    notification_required = triage in {"urgent", "emergency"} or arrival == "emergency"

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_episodes (
                    school_id, student_id, opened_by, arrival_source,
                    presenting_complaint, complaint_detail, triage_level,
                    temperature_c, observations, notification_required
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING *
                """,
                (str(school_id)[:64], int(student_id), opened_by, arrival,
                 complaint, complaint_detail, triage, temperature,
                 Json(observations or {}), notification_required),
            )
            episode = dict(cur.fetchone())
            if temperature is not None:
                cur.execute(
                    "INSERT INTO clinic_observations "
                    "(school_id, episode_id, student_id, kind, code, value_num, unit, recorded_by) "
                    "VALUES (%s,%s,%s,'vital','temperature_c',%s,'C',%s)",
                    (str(school_id)[:64], episode["episode_id"], int(student_id),
                     temperature, opened_by),
                )
            for row in obs_rows:
                cur.execute(
                    "INSERT INTO clinic_observations "
                    "(school_id, episode_id, student_id, kind, code, value_text, "
                    " value_num, unit, recorded_by) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (str(school_id)[:64], episode["episode_id"], int(student_id),
                     row["kind"], row["code"], row["value_text"],
                     row["value_num"], row["unit"], opened_by),
                )
            recommendation = recommend_disposition(
                {**student, "school_id": str(school_id)[:64]}, episode)
            cur.execute(
                "UPDATE clinic_episodes SET disposition_recommendation=%s, "
                "updated_at=NOW() WHERE episode_id=%s",
                (Json(recommendation), episode["episode_id"]),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.episode.open", "OPENED", opened_by, str(school_id)[:64],
           {"episode_id": int(episode["episode_id"]),
            "student_id": int(student_id), "complaint": complaint,
            "triage_level": triage, "arrival_source": arrival,
            "temperature_c": temperature})
    try:
        from alan import events as alan_events
        alan_events.emit_event(
            school_id=str(school_id)[:64],
            source="clinic",
            event_type="clinic.episode.opened",
            external_id=f"clinic:{int(episode['episode_id'])}",
            payload={
                "episode_id": int(episode["episode_id"]),
                "triage_level": triage,
                "status": "OPEN",
                "arrival_source": arrival,
            },
        )
    except Exception:
        # Event capture is best-effort: the clinic write and audit already
        # committed and must not be undone by an inbox failure.
        pass
    return get_episode(school_id, int(episode["episode_id"])) or {}


@school_scoped
def list_episodes(school_id: str, *, student_id: Optional[int] = None,
                  status: Optional[str] = None, since: Any = None,
                  until: Any = None, complaint: Optional[str] = None,
                  limit: int = 100, offset: int = 0,
                  include_student_name: bool = False) -> list[dict[str, Any]]:
    where = ["e.school_id = %s"]
    params: list[Any] = [str(school_id)[:64]]
    if student_id is not None:
        where.append("e.student_id = %s")
        params.append(int(student_id))
    if status:
        where.append("e.status = %s")
        params.append(str(status)[:24])
    if complaint:
        where.append("e.presenting_complaint = %s")
        params.append(str(complaint)[:64])
    since_date = _as_date(since)
    until_date = _as_date(until)
    if since_date:
        where.append("e.opened_at >= %s")
        params.append(since_date)
    if until_date:
        where.append("e.opened_at < (%s::date + INTERVAL '1 day')")
        params.append(until_date)
    params.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
    name_cols = (", s.first_name, s.last_name" if include_student_name else "")
    rows = _fetch(
        f"""
        SELECT e.*, s.grade_level, s.preferred_language{name_cols}
        FROM clinic_episodes e
        JOIN students s ON s.student_id = e.student_id
         AND s.school_id = e.school_id
        WHERE {' AND '.join(where)}
        ORDER BY e.opened_at DESC, e.episode_id DESC
        LIMIT %s OFFSET %s
        """,
        params,
    )
    return [_jsonable(r) for r in rows]


@school_scoped
def get_episode(school_id: str, episode_id: int) -> Optional[dict[str, Any]]:
    row = _fetch_one(
        """
        SELECT e.*, s.first_name, s.last_name, s.grade_level,
               s.preferred_language, s.vaccination_status,
               s.vaccination_expiry, s.source_student_id,
               s.parent_full_name, s.parent_email
        FROM clinic_episodes e
        JOIN students s ON s.student_id = e.student_id
         AND s.school_id = e.school_id
        WHERE e.school_id=%s AND e.episode_id=%s
        """,
        (str(school_id)[:64], int(episode_id)),
    )
    if row is None:
        return None
    episode = dict(row)
    observations = _fetch(
        "SELECT * FROM clinic_observations WHERE school_id=%s AND episode_id=%s "
        "ORDER BY observed_at, observation_id",
        (str(school_id)[:64], int(episode_id)),
    )
    actions = _fetch(
        "SELECT * FROM clinic_actions WHERE school_id=%s AND episode_id=%s "
        "ORDER BY acted_at, clinic_action_id",
        (str(school_id)[:64], int(episode_id)),
    )
    medications = _fetch(
        "SELECT * FROM clinic_medications WHERE school_id=%s AND episode_id=%s "
        "ORDER BY created_at, medication_id",
        (str(school_id)[:64], int(episode_id)),
    )
    followups = _fetch(
        "SELECT * FROM clinic_followups WHERE school_id=%s AND episode_id=%s "
        "ORDER BY due_date, followup_id",
        (str(school_id)[:64], int(episode_id)),
    )
    approvals: dict[str, Any] = {}
    for key in ("attendance_approval_id", "notification_approval_id"):
        approval_id = episode.get(key)
        if not approval_id:
            continue
        approval = _fetch_one(
            "SELECT action_id, action, status, resolution, created_at, "
            "resolved_at, executed_result FROM approval_actions "
            "WHERE action_id=%s AND school_id=%s",
            (str(approval_id), str(school_id)[:64]),
        )
        approvals[key] = _jsonable(approval) if approval else None
    student = {
        "student_id": int(episode["student_id"]),
        "source_student_id": episode.get("source_student_id"),
        "first_name": episode.get("first_name"),
        "last_name": episode.get("last_name"),
        "grade_level": episode.get("grade_level"),
        "preferred_language": episode.get("preferred_language"),
        "vaccination_status": episode.get("vaccination_status"),
        "vaccination_expiry": episode.get("vaccination_expiry"),
        "parent_full_name": episode.get("parent_full_name"),
        "parent_email_present": bool(episode.get("parent_email")),
    }
    result = {
        **episode,
        "student": student,
        "observations": _jsonable(observations),
        "actions": _jsonable(actions),
        "medications": _jsonable(medications),
        "followups": _jsonable(followups),
        "approvals": approvals,
    }
    result.pop("parent_email", None)
    result["recommendation"] = _jsonable(
        recommend_disposition({**student, "school_id": school_id}, episode)
    )
    result["completeness"] = completeness(school_id, episode_id)
    return _jsonable(result)


@school_scoped
def add_observation(school_id: str, episode_id: int, *, recorded_by: str,
                    kind: str, code: str, value_text: Optional[str] = None,
                    value_num: Any = None, unit: Optional[str] = None) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    kind = _validate_code(kind, ("symptom", "vital", "note", "injury", "exposure"),
                         "kind")
    if not str(code or "").strip():
        raise ClinicError("ARGS_INVALID", "code is required", status_code=422)
    number = None
    if value_num not in (None, ""):
        try:
            number = float(value_num)
        except (TypeError, ValueError):
            raise ClinicError("ARGS_INVALID", "value_num must be numeric",
                              status_code=422)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_observations (
                    school_id, episode_id, student_id, kind, code,
                    value_text, value_num, unit, recorded_by
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING *
                """,
                (str(school_id)[:64], int(episode_id), int(episode["student_id"]),
                 kind, str(code)[:64], value_text, number, unit, recorded_by),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.observation.add", "RECORDED", recorded_by,
           str(school_id)[:64],
           {"episode_id": int(episode_id), "kind": kind, "code": str(code)[:64]})
    return _jsonable(row)


@school_scoped
def add_action(school_id: str, episode_id: int, *, acted_by: str,
               action_code: str, detail: Any = None) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    code = _validate_code(action_code, ACTION_CODES, "action_code")
    if code == "medication":
        raise ClinicError(
            "ARGS_INVALID",
            "medication must be staged through the medication safety gate",
            status_code=422,
        )
    if episode.get("status") in {"CLOSED", "INCOMPLETE"}:
        raise ClinicError("EPISODE_CLOSED",
                          "Cannot add an action to a closed episode.",
                          status_code=409)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_actions (
                    school_id, episode_id, student_id, action_code,
                    status, detail, acted_by
                ) VALUES (%s,%s,%s,%s,'DONE',%s,%s)
                RETURNING *
                """,
                (str(school_id)[:64], int(episode_id), int(episode["student_id"]),
                 code, Json(detail or {}), acted_by),
            )
            row = dict(cur.fetchone())
            if code in {"contact_parent", "send_home"}:
                cur.execute(
                    "UPDATE clinic_episodes SET notification_required=TRUE, "
                    "updated_at=NOW() WHERE episode_id=%s",
                    (int(episode_id),),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.action.add", "RECORDED", acted_by, str(school_id)[:64],
           {"episode_id": int(episode_id), "action_code": code})
    return _jsonable(row)


@school_scoped
def _approval_status(school_id: str, action_id: Optional[str]) -> Optional[str]:
    if not action_id:
        return None
    row = _fetch_one(
        "SELECT status FROM approval_actions WHERE action_id=%s AND school_id=%s",
        (str(action_id), str(school_id)[:64]),
    )
    return str(row["status"]) if row else None


@school_scoped
def completeness(school_id: str, episode_id: int) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    attendance_status = _approval_status(school_id,
                                         episode.get("attendance_approval_id"))
    notification_status = _approval_status(school_id,
                                           episode.get("notification_approval_id"))
    unsettled_meds = _fetch_one(
        "SELECT COUNT(*) AS n FROM clinic_medications "
        "WHERE school_id=%s AND episode_id=%s AND status='PENDING_APPROVAL'",
        (str(school_id)[:64], int(episode_id)),
    ) or {"n": 0}
    checks = [
        {
            "code": "OUTCOME_RECORDED",
            "ok": episode.get("outcome") in OUTCOMES,
            "detail": "Outcome is recorded." if episode.get("outcome") in OUTCOMES
                      else "Outcome is missing.",
        },
        {
            "code": "COMPLAINT_CODED",
            "ok": episode.get("presenting_complaint") in CLINIC_COMPLAINTS,
            "detail": "Presenting complaint is coded.",
        },
        {
            "code": "ATTENDANCE_SETTLED",
            "ok": (episode.get("attendance_effect") == "none"
                   or attendance_status in {"EXECUTED", "REJECTED"}),
            "detail": ("No attendance effect." if episode.get("attendance_effect") == "none"
                       else f"Attendance approval status: {attendance_status or 'not staged'}."),
            "approval_status": attendance_status,
        },
        {
            "code": "NOTIFICATION_SETTLED",
            "ok": (not episode.get("notification_required")
                   or notification_status in {"EXECUTED", "REJECTED"}),
            "detail": ("No parent message required."
                       if not episode.get("notification_required")
                       else f"Notification approval status: {notification_status or 'not staged'}."),
            "approval_status": notification_status,
        },
        {
            "code": "MEDICATION_SETTLED",
            "ok": int(unsettled_meds.get("n") or 0) == 0,
            "detail": ("No unsettled medication."
                       if int(unsettled_meds.get("n") or 0) == 0
                       else f"{int(unsettled_meds.get('n'))} medication row(s) pending approval."),
        },
        {
            "code": "DISPOSITION_REASON",
            "ok": (episode.get("outcome") == "returned_to_class"
                   and not episode.get("safeguarding_flag"))
                  or bool(episode.get("disposition_reason")),
            "detail": ("Reason not required for return to class."
                       if episode.get("outcome") == "returned_to_class"
                       and not episode.get("safeguarding_flag")
                       else "A disposition reason is required."),
        },
    ]
    missing = [c["code"] for c in checks if not c["ok"]]
    return {
        "checks": checks,
        "missing": missing,
        "ready_to_close": not missing,
        "status": episode.get("status"),
    }


@school_scoped
def recompute_status(school_id: str, episode_id: int) -> str:
    episode = _episode_row(school_id, episode_id)
    if episode is None:
        return ""
    if episode.get("status") in {"CLOSED", "INCOMPLETE"}:
        return str(episode["status"])
    attendance_status = _approval_status(school_id,
                                         episode.get("attendance_approval_id"))
    notification_status = _approval_status(school_id,
                                           episode.get("notification_approval_id"))
    if attendance_status == "PENDING_HUMAN_APPROVAL":
        status = "AWAITING_ATTENDANCE"
    elif (episode.get("notification_required")
          and notification_status == "PENDING_HUMAN_APPROVAL"):
        status = "AWAITING_NOTIFICATION"
    else:
        status = "OPEN"
    if status != episode.get("status"):
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE clinic_episodes SET status=%s, updated_at=NOW() "
                    "WHERE school_id=%s AND episode_id=%s",
                    (status, str(school_id)[:64], int(episode_id)),
                )
            conn.commit()
        finally:
            conn.close()
    return status


@school_scoped
def _episode_hash(conn, school_id: str, episode_id: int,
                  episode: dict[str, Any]) -> str:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM clinic_episodes WHERE episode_id=%s",
                    (int(episode_id),))
        ep = dict(cur.fetchone())
        cur.execute("SELECT * FROM clinic_observations WHERE episode_id=%s "
                    "ORDER BY observation_id", (int(episode_id),))
        obs = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM clinic_actions WHERE episode_id=%s "
                    "ORDER BY clinic_action_id", (int(episode_id),))
        acts = [dict(r) for r in cur.fetchall()]
        cur.execute("SELECT * FROM clinic_medications WHERE episode_id=%s "
                    "ORDER BY medication_id", (int(episode_id),))
        meds = [dict(r) for r in cur.fetchall()]
    for mutable in ("updated_at", "closed_at", "episode_hash"):
        ep.pop(mutable, None)
    payload = {
        "episode": _jsonable(ep),
        "observations": _jsonable(obs),
        "actions": _jsonable(acts),
        "medications": _jsonable(meds),
        "attendance_approval_id": ep.get("attendance_approval_id"),
        "notification_approval_id": ep.get("notification_approval_id"),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@school_scoped
def close_episode(school_id: str, episode_id: int, *, closed_by: str,
                  outcome: str, disposition_reason: Optional[str] = None,
                  follow_up_due: Any = None,
                  safeguarding_flag: bool = False) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    if episode.get("status") == "CLOSED":
        result = get_episode(school_id, episode_id) or {}
        result["already_closed"] = True
        return result
    if episode.get("status") == "INCOMPLETE":
        raise ClinicError("EPISODE_INCOMPLETE",
                          "Reopen the episode before closing it.",
                          status_code=409)
    outcome = _validate_code(outcome, OUTCOMES, "outcome")
    due = _as_date(follow_up_due)
    if follow_up_due not in (None, "") and due is None:
        raise ClinicError("ARGS_INVALID", "follow_up_due must be an ISO date",
                          status_code=422)
    if outcome != "returned_to_class" and not (disposition_reason or "").strip():
        raise ClinicError(
            "EPISODE_INCOMPLETE",
            "A disposition reason is required for this outcome.",
            status_code=409,
            detail={"missing": ["DISPOSITION_REASON"]},
        )
    if safeguarding_flag and not (disposition_reason or "").strip():
        raise ClinicError(
            "EPISODE_INCOMPLETE",
            "A disposition reason is required when safeguarding is flagged.",
            status_code=409,
            detail={"missing": ["DISPOSITION_REASON"]},
        )
    notification_required = outcome in {"hospital", "sent_home_alone",
                                        "referred_external"}
    # Persist the proposed disposition BEFORE checking completeness so the
    # OUTCOME_RECORDED / DISPOSITION_REASON checks evaluate the human's actual
    # decision. If another check is still pending, the episode stays open with
    # the outcome recorded and the API returns the missing list.
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE clinic_episodes SET outcome=%s, disposition_reason=%s, "
                "follow_up_due=%s, safeguarding_flag=%s, "
                "notification_required=(notification_required OR %s), "
                "updated_at=NOW() WHERE school_id=%s AND episode_id=%s",
                (outcome, disposition_reason, due, bool(safeguarding_flag),
                 bool(notification_required), str(school_id)[:64],
                 int(episode_id)),
            )
        conn.commit()
    finally:
        conn.close()

    check = completeness(school_id, episode_id)
    if not check["ready_to_close"]:
        raise ClinicError(
            "EPISODE_INCOMPLETE",
            "Clinic episode is not complete.",
            status_code=409,
            detail={"missing": check["missing"], "completeness": check,
                    "episode_id": int(episode_id)},
        )

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM clinic_episodes WHERE episode_id=%s",
                        (int(episode_id),))
            current = dict(cur.fetchone())
            digest = _episode_hash(conn, school_id, episode_id, current)
            cur.execute(
                """
                UPDATE clinic_episodes SET outcome=%s, disposition_reason=%s,
                    follow_up_due=%s, safeguarding_flag=%s, closed_at=NOW(),
                    status='CLOSED', episode_hash=%s, updated_at=NOW()
                WHERE school_id=%s AND episode_id=%s
                RETURNING *
                """,
                (outcome, disposition_reason, due, bool(safeguarding_flag),
                 digest, str(school_id)[:64], int(episode_id)),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _audit("clinic.episode.close", "CLOSED", closed_by, str(school_id)[:64],
           {"episode_id": int(episode_id), "outcome": outcome,
            "attendance_effect": episode.get("attendance_effect"),
            "safeguarding_flag": bool(safeguarding_flag),
            "episode_hash": digest})
    try:
        from alan import events as alan_events
        alan_events.emit_event(
            school_id=str(school_id)[:64],
            source="clinic",
            event_type="clinic.episode.closed",
            external_id=f"clinic:{int(episode_id)}:closed",
            payload={
                "episode_id": int(episode_id),
                "outcome": outcome,
                "status": "CLOSED",
                "safeguarding_flag": bool(safeguarding_flag),
            },
        )
    except Exception:
        pass
    if safeguarding_flag:
        try:
            create_followup(
                school_id, student_id=int(episode["student_id"]),
                episode_id=int(episode_id), source="safeguarding",
                reason_code="SAFEGUARDING_REVIEW",
                reason="Safeguarding flag raised on a closed clinic episode.",
                owner=str(thresholds()["safeguarding_owner"]),
                due_date=(date.today() + timedelta(days=1)),
                created_by=closed_by,
            )
        except Exception:
            pass
    if outcome in {"hospital", "sent_home_alone"}:
        try:
            create_followup(
                school_id, student_id=int(episode["student_id"]),
                episode_id=int(episode_id), source="manual",
                reason_code="INCIDENT_REPORT",
                reason=f"Outcome '{outcome}' requires an incident report review.",
                owner="principal",
                due_date=(date.today() + timedelta(days=1)),
                created_by=closed_by,
            )
        except Exception:
            pass
    if due is not None:
        try:
            create_followup(
                school_id, student_id=int(episode["student_id"]),
                episode_id=int(episode_id), source="manual",
                reason_code="CLINIC_FOLLOW_UP",
                reason="Clinic follow-up due.",
                owner="school_nurse", due_date=due, created_by=closed_by,
            )
        except Exception:
            pass
    return get_episode(school_id, episode_id) or _jsonable(row)


@school_scoped
def mark_incomplete(school_id: str, episode_id: int, *, actor: str,
                    reason: str) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    if not str(reason or "").strip():
        raise ClinicError("ARGS_INVALID", "reason is required", status_code=422)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM clinic_episodes WHERE episode_id=%s",
                        (int(episode_id),))
            current = dict(cur.fetchone())
            digest = _episode_hash(conn, school_id, episode_id, current)
            cur.execute(
                "UPDATE clinic_episodes SET status='INCOMPLETE', "
                "incomplete_reason=%s, closed_at=NOW(), episode_hash=%s, "
                "updated_at=NOW() WHERE school_id=%s AND episode_id=%s "
                "RETURNING *",
                (str(reason)[:2000], digest, str(school_id)[:64],
                 int(episode_id)),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.episode.close", "INCOMPLETE", actor, str(school_id)[:64],
           {"episode_id": int(episode_id), "reason_present": True})
    return get_episode(school_id, episode_id) or _jsonable(row)


@school_scoped
def reopen_episode(school_id: str, episode_id: int, *, actor: str) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    if episode.get("status") not in {"CLOSED", "INCOMPLETE"}:
        raise ClinicError("ARGS_INVALID",
                          "Only a CLOSED or INCOMPLETE episode can be reopened",
                          status_code=409)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE clinic_episodes SET status='OPEN', closed_at=NULL, "
                "episode_hash=NULL, incomplete_reason=NULL, outcome=NULL, "
                "updated_at=NOW() WHERE school_id=%s AND episode_id=%s",
                (str(school_id)[:64], int(episode_id)),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.episode.reopen", "REOPENED", actor, str(school_id)[:64],
           {"episode_id": int(episode_id)})
    return get_episode(school_id, episode_id) or {}


# ---------------------------------------------------------------------------
# Follow-ups
# ---------------------------------------------------------------------------

@school_scoped
def create_followup(school_id: str, *, student_id: Optional[int] = None,
                    episode_id: Optional[int] = None, source: str,
                    reason_code: str, reason: str, detail: Any = None,
                    owner: str, due_date: Any, created_by: str) -> dict[str, Any]:
    source = _validate_code(source, FOLLOWUP_SOURCES, "source")
    reason_code = _validate_code(reason_code, FOLLOWUP_REASONS, "reason_code")
    owner = _validate_code(owner, FOLLOWUP_OWNERS, "owner")
    if student_id is None and source != "outbreak":
        raise ClinicError("ARGS_INVALID",
                          "student_id is required for this follow-up source",
                          status_code=422)
    if student_id is not None:
        if get_student(school_id, int(student_id)) is None:
            raise ClinicError("NO_EVIDENCE", f"Student {student_id} not found",
                              status_code=404)
    due = _as_date(due_date)
    if due is None:
        raise ClinicError("ARGS_INVALID", "due_date must be an ISO date",
                          status_code=422)
    if not str(reason or "").strip():
        raise ClinicError("ARGS_INVALID", "reason is required", status_code=422)
    existing = _fetch_one(
        "SELECT * FROM clinic_followups WHERE school_id=%s "
        "AND COALESCE(student_id, 0) = COALESCE(%s, 0) "
        "AND reason_code=%s AND status='OPEN'",
        (str(school_id)[:64], student_id, reason_code),
    )
    if existing:
        return {**_jsonable(existing), "idempotent": True}
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_followups (
                    school_id, student_id, episode_id, source, reason_code,
                    reason, detail, owner, due_date, created_by
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING *
                """,
                (str(school_id)[:64], student_id, episode_id, source,
                 reason_code, str(reason)[:2000], Json(detail or {}), owner,
                 due, created_by),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.followup.create", "CREATED", created_by, str(school_id)[:64],
           {"followup_id": int(row["followup_id"]), "source": source,
            "reason_code": reason_code, "owner": owner,
            "student_id": student_id, "episode_id": episode_id})
    return _jsonable(row)


@school_scoped
def list_followups(school_id: str, *, status: str = "OPEN",
                   limit: int = 100) -> list[dict[str, Any]]:
    rows = _fetch(
        "SELECT * FROM clinic_followups WHERE school_id=%s AND status=%s "
        "ORDER BY due_date, followup_id LIMIT %s",
        (str(school_id)[:64], str(status)[:24], max(1, min(int(limit), 500))),
    )
    return [_jsonable(r) for r in rows]


@school_scoped
def complete_followup(school_id: str, followup_id: int, *, actor: str) -> dict[str, Any]:
    row = _fetch_one(
        "SELECT * FROM clinic_followups WHERE school_id=%s AND followup_id=%s",
        (str(school_id)[:64], int(followup_id)),
    )
    if row is None:
        raise ClinicError("NO_EVIDENCE", f"Follow-up {followup_id} not found",
                          status_code=404)
    if row.get("status") == "DONE":
        return {**_jsonable(row), "idempotent": True}
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE clinic_followups SET status='DONE', completed_at=NOW(), "
                "completed_by=%s WHERE school_id=%s AND followup_id=%s "
                "RETURNING *",
                (actor, str(school_id)[:64], int(followup_id)),
            )
            updated = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.followup.complete", "DONE", actor, str(school_id)[:64],
           {"followup_id": int(followup_id)})
    return _jsonable(updated)


# ---------------------------------------------------------------------------
# Medication safety and administration
# ---------------------------------------------------------------------------

def _allergy_conflict(profile: dict[str, Any], medication_code: str,
                      medication_name: str) -> Optional[dict[str, Any]]:
    needles = {str(medication_code).lower(), str(medication_name).lower()}
    for allergy in profile.get("allergies") or []:
        if not isinstance(allergy, dict):
            continue
        haystacks = {str(allergy.get(k) or "").lower()
                     for k in ("code", "label", "class")}
        if haystacks & needles:
            return allergy
        if any(n and h and (n in h or h in n) for n in needles for h in haystacks):
            return allergy
    return None


@school_scoped
def _valid_consent(school_id: str, student_id: int,
                   medication_code: str) -> tuple[Optional[dict[str, Any]], bool]:
    rows = _fetch(
        "SELECT token_hash, policy_slug, expires_at, consumed_at, consent_given "
        "FROM consent_tokens WHERE school_id=%s AND student_id=%s "
        "AND policy_slug IN (%s, %s) ORDER BY expires_at DESC",
        (str(school_id)[:64], int(student_id),
         f"{MEDICATION_CONSENT_PREFIX}{medication_code}",
         MEDICATION_CONSENT_ANY),
    )
    now = datetime.now(timezone.utc)
    expired = False
    for row in rows:
        if not row.get("consent_given") or not row.get("consumed_at"):
            continue
        expires = row.get("expires_at")
        if isinstance(expires, datetime) and expires > now:
            return row, False
        expired = True
    return None, expired


@school_scoped
def check_medication_safety(school_id: str, student_id: int,
                            medication_code: str,
                            medication_name: Optional[str] = None) -> dict[str, Any]:
    student = get_student(school_id, student_id)
    if student is None:
        return {
            "allowed": False, "refusal_code": "NO_EVIDENCE",
            "reason": f"Student {student_id} not found",
            "evidence": [], "consent": None, "allergies": [],
            "profile_id": None,
            "policy_clause": _clause("CLINIC_MEDICATION_CONSENT", school_id),
        }
    code = str(medication_code or "").strip().lower()
    if code not in MEDICATIONS:
        return {
            "allowed": False, "refusal_code": "MEDICATION_UNKNOWN",
            "reason": f"Unknown medication code '{medication_code}'",
            "evidence": [], "consent": None, "allergies": [],
            "profile_id": None,
            "policy_clause": _clause("CLINIC_MEDICATION_CONSENT", school_id),
        }
    name = medication_name or MEDICATIONS[code]
    profile = get_profile(school_id, student_id)
    profile_id = profile.get("profile_id")
    conflict = _allergy_conflict(profile, code, name)
    consent, expired = _valid_consent(school_id, student_id, code)
    clause = _clause("CLINIC_MEDICATION_CONSENT", school_id)
    consent_summary = None
    if consent:
        consent_summary = {
            "token_hash_prefix": str(consent.get("token_hash") or "")[:12],
            "policy_slug": consent.get("policy_slug"),
            "expires_at": _jsonable(consent.get("expires_at")),
            "consumed_at": _jsonable(consent.get("consumed_at")),
        }
    path = [
        f"Student:{student_id}",
        f"ClinicProfile:{profile.get('profile_id') or 'none'}",
        f"Consent:{consent_summary['token_hash_prefix'] if consent_summary else ('expired' if expired else 'none')}",
        f"Policy:{clause.get('clause_number') if clause else 'none'}",
    ]
    evidence = [{
        "kind": "clinic_medication_check",
        "id": f"medication_check:{student_id}:{code}",
        "student_id": int(student_id),
        "medication_code": code,
        "allowed": False,
        "path": path,
    }]
    if conflict:
        evidence[0]["allergy_code"] = conflict.get("code") or conflict.get("label")
        return {
            "allowed": False, "refusal_code": "ALLERGY_CONFLICT",
            "reason": (f"Allergy conflict: {conflict.get('label') or conflict.get('code')} "
                       f"blocks {name}."),
            "evidence": evidence, "consent": consent_summary,
            "allergies": profile.get("allergies") or [],
            "profile_id": profile_id,
            "policy_clause": clause,
        }
    if consent is None:
        code_out = "CONSENT_EXPIRED" if expired else "NO_CONSENT"
        reason = ("Parental medication consent has expired."
                  if expired else "No signed parental medication consent.")
        return {
            "allowed": False, "refusal_code": code_out, "reason": reason,
            "evidence": evidence, "consent": None,
            "allergies": profile.get("allergies") or [],
            "profile_id": profile_id,
            "policy_clause": clause,
        }
    evidence[0]["allowed"] = True
    evidence[0]["consent_policy_slug"] = consent_summary["policy_slug"]
    return {
        "allowed": True, "refusal_code": None, "reason": "Consent and allergy checks passed.",
        "evidence": evidence, "consent": consent_summary,
        "allergies": profile.get("allergies") or [],
        "profile_id": profile_id,
        "policy_clause": clause,
    }


@school_scoped
def stage_medication(school_id: str, episode_id: int, *, actor: str,
                     medication_code: str, medication_name: Optional[str] = None,
                     dose: str, route: str = "oral",
                     approval_store: Any) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    if episode.get("status") in {"CLOSED", "INCOMPLETE"}:
        raise ClinicError("EPISODE_CLOSED",
                          "Cannot stage medication on a closed episode.",
                          status_code=409)
    code = str(medication_code or "").strip().lower()
    route = _validate_code(route, MEDICATION_ROUTES, "route")
    if not str(dose or "").strip():
        raise ClinicError("ARGS_INVALID", "dose is required", status_code=422)
    name = medication_name or MEDICATIONS.get(code, code)
    safety = check_medication_safety(school_id, int(episode["student_id"]),
                                     code, name)
    if not safety["allowed"]:
        conn = _connect()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    INSERT INTO clinic_medications (
                        school_id, episode_id, student_id, medication_code,
                        medication_name, dose, route, allergy_check, status,
                        refusal_code, refusal_reason
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'REFUSED',%s,%s)
                    RETURNING *
                    """,
                    (str(school_id)[:64], int(episode_id),
                     int(episode["student_id"]), code, name, str(dose)[:64],
                     route, Json(safety), safety["refusal_code"],
                     safety["reason"]),
                )
                medication = dict(cur.fetchone())
                cur.execute(
                    "INSERT INTO clinic_actions (school_id, episode_id, "
                    "student_id, action_code, status, detail, acted_by) "
                    "VALUES (%s,%s,%s,'medication','REFUSED',%s,%s) RETURNING *",
                    (str(school_id)[:64], int(episode_id),
                     int(episode["student_id"]),
                     Json({"refusal_code": safety["refusal_code"],
                           "medication_code": code}), actor),
                )
                action = dict(cur.fetchone())
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        _audit("clinic.medication.refuse", "REFUSED", actor,
               str(school_id)[:64],
               {"episode_id": int(episode_id), "medication_code": code,
                "refusal_code": safety["refusal_code"]})
        return {
            "allowed": False, "refusal_code": safety["refusal_code"],
            "reason": safety["reason"], "evidence": safety["evidence"],
            "medication": _jsonable(medication), "action": _jsonable(action),
            "approval_id": None,
        }

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO clinic_medications (
                    school_id, episode_id, student_id, medication_code,
                    medication_name, dose, route, consent_token_hash,
                    consent_policy_slug, allergy_check, status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_APPROVAL')
                RETURNING *
                """,
                (str(school_id)[:64], int(episode_id), int(episode["student_id"]),
                 code, name, str(dose)[:64], route,
                 safety["consent"]["token_hash_prefix"] if safety.get("consent") else None,
                 safety["consent"]["policy_slug"] if safety.get("consent") else None,
                 Json(safety)),
            )
            medication = dict(cur.fetchone())
            cur.execute(
                "INSERT INTO clinic_actions (school_id, episode_id, student_id, "
                "action_code, status, detail, acted_by) "
                "VALUES (%s,%s,%s,'medication','PENDING_APPROVAL',%s,%s) "
                "RETURNING *",
                (str(school_id)[:64], int(episode_id), int(episode["student_id"]),
                 Json({"medication_id": int(medication["medication_id"]),
                       "medication_code": code}), actor),
            )
            action = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    payload = {
        "school_id": str(school_id)[:64],
        "episode_id": int(episode_id),
        "student_id": int(episode["student_id"]),
        "medication_id": int(medication["medication_id"]),
        "medication_code": code,
        "medication_name": name,
        "dose": str(dose)[:64],
        "route": route,
        "administered_by": actor,
        "consent_token_hash_prefix": (safety["consent"]["token_hash_prefix"]
                                      if safety.get("consent") else None),
        "consent_policy_slug": (safety["consent"]["policy_slug"]
                                if safety.get("consent") else None),
        "allergy_check": safety.get("allergies") or [],
    }
    try:
        approval_id = approval_store.stage(
            "CLINIC_ADMINISTER_MEDICATION", "WRITE",
            (f"Medication administration for episode {episode_id}; consent and "
             "allergy checks passed. Awaiting human approval."),
            payload, created_by=actor,
        )
    except Exception:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE clinic_medications SET status='CANCELLED' "
                    "WHERE medication_id=%s", (int(medication["medication_id"]),))
                cur.execute(
                    "UPDATE clinic_actions SET status='CANCELLED' "
                    "WHERE clinic_action_id=%s", (int(action["clinic_action_id"]),))
            conn.commit()
        finally:
            conn.close()
        raise
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE clinic_medications SET approval_id=%s WHERE medication_id=%s",
                (approval_id, int(medication["medication_id"])),
            )
            cur.execute(
                "UPDATE clinic_actions SET approval_id=%s WHERE clinic_action_id=%s",
                (approval_id, int(action["clinic_action_id"])),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("clinic.medication.stage", "STAGED", actor, str(school_id)[:64],
           {"episode_id": int(episode_id), "medication_code": code,
            "approval_id": approval_id})
    return {
        "allowed": True, "refusal_code": None,
        "reason": "Medication staged for human approval.",
        "evidence": safety["evidence"],
        "medication": _jsonable({**medication, "approval_id": approval_id}),
        "action": _jsonable({**action, "approval_id": approval_id}),
        "approval_id": approval_id,
    }


def apply_medication_administration(payload: dict[str, Any],
                                    action_id: str) -> dict[str, Any]:
    medication_id = int(payload["medication_id"])
    school_id = str(payload.get("school_id") or "default")[:64]
    student_id = int(payload.get("student_id") or 0)
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM clinic_medications WHERE medication_id=%s "
                "AND school_id=%s AND student_id=%s",
                (medication_id, school_id, student_id),
            )
            row = cur.fetchone()
            if row is None:
                raise ClinicError("NO_EVIDENCE",
                                  f"Medication {medication_id} not found",
                                  status_code=404)
            if row["status"] == "ADMINISTERED":
                return {**_jsonable(dict(row)), "idempotent": True,
                        "applied": True}
            cur.execute(
                "UPDATE clinic_medications SET status='ADMINISTERED', "
                "administered_by=%s, administered_at=NOW() "
                "WHERE medication_id=%s AND school_id=%s AND student_id=%s "
                "AND status='PENDING_APPROVAL' RETURNING *",
                (payload.get("administered_by") or "approval", medication_id,
                 school_id, student_id),
            )
            updated = cur.fetchone()
            if updated is None:
                raise ClinicError("ARGS_INVALID",
                                  "Medication is not pending approval",
                                  status_code=409)
            cur.execute(
                "UPDATE clinic_actions SET status='DONE' "
                "WHERE approval_id=%s AND action_code='medication'",
                (str(action_id),),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {**_jsonable(dict(updated)), "applied": True, "idempotent": False}


# ---------------------------------------------------------------------------
# Attendance reconciliation
# ---------------------------------------------------------------------------

@school_scoped
def stage_attendance_effect(school_id: str, episode_id: int, *, actor: str,
                            effect: str, minutes_present: Any = None,
                            attendance_date: Any = None,
                            approval_store: Any) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    if episode.get("status") in {"CLOSED", "INCOMPLETE"}:
        raise ClinicError("EPISODE_CLOSED",
                          "Cannot stage attendance on a closed episode.",
                          status_code=409)
    effect = _validate_code(effect, ATTENDANCE_EFFECTS, "effect")
    minutes = None
    if minutes_present not in (None, ""):
        try:
            minutes = max(0, min(int(minutes_present), 1440))
        except (TypeError, ValueError):
            raise ClinicError("ARGS_INVALID", "minutes_present must be an integer",
                              status_code=422)
    when = _as_date(attendance_date)
    if attendance_date not in (None, "") and when is None:
        raise ClinicError("ARGS_INVALID", "attendance_date must be an ISO date",
                          status_code=422)
    if when is None:
        opened = episode.get("opened_at")
        when = opened.date() if isinstance(opened, datetime) else _as_date(opened)
    if when is None:
        when = date.today()
    existing = _fetch_one(
        "SELECT action_id, payload, status FROM approval_actions "
        "WHERE school_id=%s AND action='APPLY_CLINIC_ATTENDANCE_EFFECT' "
        "AND status='PENDING_HUMAN_APPROVAL' "
        "AND payload->>'clinic_episode_id' = %s LIMIT 1",
        (str(school_id)[:64], str(episode_id)),
    )
    if existing:
        return {"approval_id": existing["action_id"], "idempotent": True,
                "effect": (existing.get("payload") or {}).get("effect", effect),
                "attendance_date": str(when)}
    payload = {
        "school_id": str(school_id)[:64],
        "clinic_episode_id": int(episode_id),
        "episode_id": int(episode_id),
        "student_id": int(episode["student_id"]),
        "attendance_date": when.isoformat(),
        "effect": effect,
        "minutes_present": minutes,
    }
    approval_id = approval_store.stage(
        "APPLY_CLINIC_ATTENDANCE_EFFECT", "WRITE",
        (f"Attendance reconciliation for clinic episode {episode_id}: "
         f"{effect}. Awaiting human approval."),
        payload, created_by=actor,
    )
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE clinic_episodes SET attendance_effect=%s, "
                "attendance_minutes=%s, attendance_approval_id=%s, "
                "status='AWAITING_ATTENDANCE', updated_at=NOW() "
                "WHERE school_id=%s AND episode_id=%s",
                (effect, minutes, approval_id, str(school_id)[:64],
                 int(episode_id)),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("clinic.attendance.stage", "STAGED", actor, str(school_id)[:64],
           {"episode_id": int(episode_id), "effect": effect,
            "approval_id": approval_id})
    return {"approval_id": approval_id, "idempotent": False, "effect": effect,
            "attendance_date": when.isoformat(), "payload": payload}


def apply_attendance_effect(payload: dict[str, Any],
                            action_id: str) -> dict[str, Any]:
    effect = _validate_code(payload.get("effect"), ATTENDANCE_EFFECTS, "effect")
    if effect == "none":
        return {"applied": False, "effect": "none", "idempotent": False}
    student_id = int(payload["student_id"])
    school_id = str(payload.get("school_id") or "default")[:64]
    if _fetch_one(
        "SELECT 1 AS ok FROM students WHERE school_id=%s AND student_id=%s",
        (school_id, student_id),
    ) is None:
        raise ClinicError("NO_EVIDENCE",
                          f"Student {student_id} not found in tenant",
                          status_code=404)
    when = _as_date(payload.get("attendance_date"))
    if when is None:
        raise ClinicError("ARGS_INVALID", "attendance_date is required",
                          status_code=422)
    minutes = payload.get("minutes_present")
    minutes = int(minutes) if minutes not in (None, "") else 0
    status = "present" if effect == "partial_day" else "excused"
    note = f"Clinic episode {payload.get('clinic_episode_id') or payload.get('episode_id')}"
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                INSERT INTO attendance_logs (
                    school_id, student_id, attendance_date, status,
                    minutes_present, notes, source
                ) VALUES (%s,%s,%s,%s,%s,%s,'clinic')
                ON CONFLICT (student_id, attendance_date) DO UPDATE SET
                    status = EXCLUDED.status,
                    source = 'clinic',
                    minutes_present = CASE %s
                        WHEN 'medical_excused' THEN COALESCE(attendance_logs.minutes_present, 0)
                        WHEN 'partial_day' THEN GREATEST(COALESCE(attendance_logs.minutes_present, 0), EXCLUDED.minutes_present)
                        WHEN 'sent_home' THEN LEAST(COALESCE(attendance_logs.minutes_present, 0), EXCLUDED.minutes_present)
                        ELSE attendance_logs.minutes_present END,
                    notes = LEFT(COALESCE(attendance_logs.notes || ' | ', '') || EXCLUDED.notes, 255)
                RETURNING *
                """,
                (school_id, student_id, when, status, minutes, note, effect),
            )
            row = dict(cur.fetchone())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {**_jsonable(row), "applied": True, "effect": effect,
            "idempotent": False}


# ---------------------------------------------------------------------------
# Parent notification
# ---------------------------------------------------------------------------

def _language_for(student: dict[str, Any], language: Optional[str]) -> tuple[str, bool]:
    requested = str(language or student.get("preferred_language") or "en").lower()
    if requested in _NOTIFICATION_COPY:
        return requested, False
    return "en", requested not in {"en", "ar"}


def _gst_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(GST).strftime("%H:%M")
    return "the recorded time"


@school_scoped
def draft_parent_notification(school_id: str, episode_id: int, *,
                              language: Optional[str] = None,
                              priority: Optional[str] = None) -> dict[str, Any]:
    episode = get_episode(school_id, episode_id)
    if episode is None:
        raise ClinicError("NO_EVIDENCE", f"Clinic episode {episode_id} not found",
                          status_code=404)
    summary = student_health_summary(school_id, int(episode["student_id"]))
    student = summary["student"]
    if not student.get("parent_email"):
        raise ClinicError("NO_EVIDENCE",
                          f"Student {student['student_id']} has no parent email",
                          status_code=422)
    lang, fallback = _language_for(student, language)
    copy = _NOTIFICATION_COPY[lang]
    complaint = CLINIC_COMPLAINTS.get(str(episode.get("presenting_complaint")),
                                      "a clinic presentation")
    triage = str(episode.get("triage_level") or "routine")
    actions = [a for a in (episode.get("actions") or [])
               if a.get("action_code") != "medication"]
    action_text = (
        "Actions: " + "; ".join(
            _ACTION_LABELS.get(str(a.get("action_code")), str(a.get("action_code")))
            for a in actions
        ) + "."
    ) if actions else "No clinical action was recorded."
    outcome = _OUTCOME_LABELS.get(str(episode.get("outcome") or ""),
                                  "Still under review")
    attendance = _ATTENDANCE_LABELS.get(str(episode.get("attendance_effect") or "none"),
                                       "No attendance change")
    collect = episode.get("outcome") in {"collected_by_parent", "sent_home_alone",
                                         "sent_home"} or bool(episode.get("safeguarding_flag"))
    collect_line = copy["collect"] if collect else ""
    if lang == "ar":
        triage_label = {"routine": "اعتيادي", "urgent": "عاجل",
                        "emergency": "طارئ"}.get(triage, triage)
    else:
        triage_label = triage
    body = copy["body"].format(
        name=student.get("first_name") or "your child",
        time=_gst_time(episode.get("opened_at")),
        complaint=complaint,
        triage=triage_label,
        actions=action_text,
        outcome=outcome,
        attendance=attendance,
        collect_line=collect_line,
    ).strip()
    subject = copy["subject"].format(name=student.get("first_name") or "your child")
    allowed = {f"{student.get('first_name','')} {student.get('last_name','')}".strip(),
               str(student.get("first_name") or "")}
    allowed.discard("")
    try:
        known = pii_guard.load_known_student_names(school_id)
    except Exception:
        known = set()
    scrubbed = pii_guard.strip_pii_for_broadcast(
        body, allowed_student_names=allowed, school_id=school_id,
        actor="clinic_notification", known_student_names=known,
    )
    requested_priority = str(priority or "").strip().upper()
    urgent_case = triage in {"urgent", "emergency"} or bool(episode.get("safeguarding_flag"))
    if requested_priority == "URGENT_COMPLIANCE" and not urgent_case:
        final_priority = "ROUTINE"
        downgraded = True
    elif requested_priority == "URGENT_COMPLIANCE":
        final_priority = "URGENT_COMPLIANCE"
        downgraded = False
    elif urgent_case:
        final_priority = "URGENT_COMPLIANCE"
        downgraded = False
    else:
        final_priority = "ROUTINE"
        downgraded = bool(requested_priority and requested_priority != "ROUTINE")
    direction = "rtl" if lang == "ar" else "ltr"
    text = scrubbed["sanitized_text"]
    if lang == "ar":
        text = "\u202B" + text + "\u202C"
    return {
        "episode_id": int(episode_id),
        "student_id": int(student["student_id"]),
        "student_name": f"{student.get('first_name','')} {student.get('last_name','')}".strip(),
        "to": student.get("parent_email"),
        "parent_full_name": student.get("parent_full_name"),
        "grade_level": student.get("grade_level"),
        "subject": subject,
        "body": text,
        "html_body": f'<div dir="{direction}" lang="{lang}">'
                     + text.replace("\n", "<br>") + "</div>",
        "language": lang,
        "language_fallback": fallback,
        "direction": direction,
        "priority": final_priority,
        "priority_downgraded": downgraded,
        "template_id": "clinic_episode_v1",
        "facts": {
            "complaint": episode.get("presenting_complaint"),
            "complaint_label": complaint,
            "triage_level": triage,
            "opened_at": _jsonable(episode.get("opened_at")),
            "outcome": episode.get("outcome"),
            "attendance_effect": episode.get("attendance_effect"),
            "action_codes": [a.get("action_code") for a in actions],
        },
        "policy_clause": _clause("CLINIC_PARENT_NOTIFICATION", school_id),
        "redaction_count": scrubbed.get("redaction_count", 0),
    }


@school_scoped
def stage_parent_notification(school_id: str, episode_id: int, *, actor: str,
                              channel: str = "email",
                              language: Optional[str] = None,
                              priority: Optional[str] = None,
                              approval_store: Any) -> dict[str, Any]:
    episode = _require_episode(school_id, episode_id)
    existing = _fetch_one(
        "SELECT action_id, payload, status FROM approval_actions "
        "WHERE school_id=%s AND action='SEND_PARENT_NOTIFICATION' "
        "AND status='PENDING_HUMAN_APPROVAL' "
        "AND payload->>'clinic_episode_id' = %s LIMIT 1",
        (str(school_id)[:64], str(episode_id)),
    )
    if existing:
        return {"approval_id": existing["action_id"], "idempotent": True,
                "draft": existing.get("payload") or {}}
    draft = draft_parent_notification(school_id, episode_id,
                                      language=language, priority=priority)
    payload = {
        "school_id": str(school_id)[:64],
        "channel": str(channel or "email")[:16],
        "priority": draft["priority"],
        "to": draft["to"],
        "student_id": draft["student_id"],
        "student_person_id": (episode.get("source_student_id")
                              or str(draft["student_id"])),
        "student_name": draft["student_name"],
        "grade_level": draft["grade_level"],
        "parent_full_name": draft["parent_full_name"],
        "clinic_episode_id": int(episode_id),
        "subject": draft["subject"],
        "body": draft["body"],
        "basis": {
            "source": "Clinic episode — grounded parent notification",
            "episode_id": int(episode_id),
            "complaint": draft["facts"]["complaint"],
            "triage_level": draft["facts"]["triage_level"],
            "policy_title": (draft.get("policy_clause") or {}).get("policy_title"),
            "clause_number": (draft.get("policy_clause") or {}).get("clause_number"),
            "heading": (draft.get("policy_clause") or {}).get("heading"),
        },
        "template_id": draft["template_id"],
    }
    approval_id = approval_store.stage(
        "SEND_PARENT_NOTIFICATION", "WRITE",
        (f"Clinic parent notification for episode {episode_id} "
         f"({draft['facts']['complaint']}); staged from coded episode facts. "
         "Awaiting human approval."),
        payload, created_by=actor,
    )
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE clinic_episodes SET notification_required=TRUE, "
                "notification_approval_id=%s, status='AWAITING_NOTIFICATION', "
                "updated_at=NOW() WHERE school_id=%s AND episode_id=%s",
                (approval_id, str(school_id)[:64], int(episode_id)),
            )
            cur.execute(
                "SELECT clinic_action_id FROM clinic_actions WHERE school_id=%s "
                "AND episode_id=%s AND action_code='contact_parent' "
                "AND status='PENDING_APPROVAL' ORDER BY clinic_action_id DESC LIMIT 1",
                (str(school_id)[:64], int(episode_id)),
            )
            existing_action = cur.fetchone()
            if existing_action:
                cur.execute(
                    "UPDATE clinic_actions SET approval_id=%s, acted_by=%s, "
                    "detail=%s WHERE clinic_action_id=%s",
                    (approval_id, actor, Json({"channel": payload["channel"]}),
                     int(existing_action["clinic_action_id"])),
                )
            else:
                cur.execute(
                    "INSERT INTO clinic_actions (school_id, episode_id, "
                    "student_id, action_code, status, detail, approval_id, acted_by) "
                    "VALUES (%s,%s,%s,'contact_parent','PENDING_APPROVAL',%s,%s,%s)",
                    (str(school_id)[:64], int(episode_id), int(episode["student_id"]),
                     Json({"channel": payload["channel"]}), approval_id, actor),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.notification.stage", "STAGED", actor, str(school_id)[:64],
           {"episode_id": int(episode_id), "approval_id": approval_id,
            "priority": draft["priority"], "language": draft["language"]})
    return {"approval_id": approval_id, "idempotent": False, "draft": draft,
            "payload": payload}


def record_family_notification(payload: dict[str, Any],
                               result: dict[str, Any]) -> dict[str, Any]:
    priority = "URGENT_COMPLIANCE" if str(payload.get("priority")).upper() == "URGENT_COMPLIANCE" else "ROUTINE_DIGEST"
    event = {
        "school_id": payload.get("school_id") or "default",
        "student_id": payload.get("student_id"),
        "source_app": "clinic",
        "priority": priority,
        "title": payload.get("subject") or "Clinic visit update",
        "body": payload.get("body") or "Clinic visit update",
        "event_key": f"clinic:{payload.get('clinic_episode_id')}:{result.get('action_id') or result.get('outbox_id') or 'approved'}",
    }
    record = family_inbox.ingest_family_event(event, school_id=event["school_id"])
    if record.get("notification_id") is not None:
        family_inbox.mark_dispatched(
            record.get("family_id"), event["school_id"],
            [int(record["notification_id"])],
        )
    return record


def on_approval_resolved(action_id: str, resolution: str,
                         result: Optional[dict[str, Any]]) -> None:
    """Update clinic rows after an approval decision. Never raises."""
    try:
        approval = _fetch_one(
            "SELECT action, payload, school_id FROM approval_actions "
            "WHERE action_id=%s", (str(action_id),),
        )
        if not approval:
            return
        action = approval.get("action")
        payload = approval.get("payload") or {}
        school_id = str(approval.get("school_id") or payload.get("school_id")
                        or "default")[:64]
        if action == "CLINIC_ADMINISTER_MEDICATION":
            medication_id = payload.get("medication_id")
            if medication_id:
                conn = _connect()
                try:
                    with conn.cursor() as cur:
                        if resolution == "APPROVED":
                            cur.execute(
                                "UPDATE clinic_medications SET status='ADMINISTERED', "
                                "administered_by=%s, administered_at=NOW() "
                                "WHERE medication_id=%s AND status='PENDING_APPROVAL'",
                                (payload.get("administered_by") or "approval",
                                 int(medication_id)),
                            )
                            cur.execute(
                                "UPDATE clinic_actions SET status='DONE' "
                                "WHERE approval_id=%s AND action_code='medication'",
                                (str(action_id),),
                            )
                        else:
                            cur.execute(
                                "UPDATE clinic_medications SET status='REJECTED', "
                                "refusal_reason='Human rejected the approval' "
                                "WHERE medication_id=%s AND status='PENDING_APPROVAL'",
                                (int(medication_id),),
                            )
                            cur.execute(
                                "UPDATE clinic_actions SET status='REFUSED' "
                                "WHERE approval_id=%s AND action_code='medication'",
                                (str(action_id),),
                            )
                    conn.commit()
                finally:
                    conn.close()
        episode_id = payload.get("clinic_episode_id") or payload.get("episode_id")
        if episode_id is not None and action in {
            "APPLY_CLINIC_ATTENDANCE_EFFECT", "SEND_PARENT_NOTIFICATION"
        }:
            try:
                recompute_status(school_id, int(episode_id))
            except Exception:
                pass
        if (action == "SEND_PARENT_NOTIFICATION"
                and payload.get("clinic_episode_id")
                and resolution == "APPROVED"
                and not (result or {}).get("failed")):
            try:
                record_family_notification(payload, result or {})
            except Exception:
                pass
    except Exception:
        return


# ---------------------------------------------------------------------------
# Pattern detection
# ---------------------------------------------------------------------------

@school_scoped
def _pattern_item(kind: str, severity: str, title: str, detail: str,
                  school_id: str, *, student_id: Optional[int] = None,
                  episode_ids: Optional[list[int]] = None,
                  counts: Optional[dict[str, Any]] = None,
                  owner: str = "wellbeing_team",
                  risk_type: str = "CLINIC_REPEAT_VISIT") -> dict[str, Any]:
    path = [f"ClinicPattern:{kind}"]
    if student_id is not None:
        path.insert(0, f"Student:{student_id}")
    for episode_id in (episode_ids or [])[:3]:
        path.append(f"ClinicEpisode:{episode_id}")
    clause = _clause(risk_type, school_id)
    if clause:
        path.append(f"Policy:{clause.get('clause_number')}")
    key = student_id if student_id is not None else (episode_ids or [0])[0]
    return {
        "pattern_id": f"{kind}:{key}",
        "kind": kind,
        "severity": severity,
        "title": title,
        "detail": detail,
        "student_id": student_id,
        "episode_ids": [int(i) for i in (episode_ids or [])],
        "counts": counts or {},
        "recommended_owner": owner,
        "policy_risk_type": risk_type,
        "policy_clause": clause or {},
        "notifiable_parent_message": kind in {"repeat_visit",
                                              "incomplete_episode",
                                              "absence_correlation"},
        "evidence": [{
            "kind": "clinic_pattern",
            "id": f"pattern:{kind}:{key}",
            "student_id": student_id,
            "episode_ids": [int(i) for i in (episode_ids or [])],
            "path": path,
        }],
    }


@school_scoped
def scan_patterns(school_id: str, *, days: int = 30,
                  now: Optional[datetime] = None,
                  thresholds_override: Optional[dict[str, Any]] = None,
                  limit: int = 200) -> dict[str, Any]:
    cfg = dict(thresholds())
    if thresholds_override:
        cfg.update(thresholds_override)
    when = now or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    max_items = max(1, min(int(limit), 500))
    patterns: list[dict[str, Any]] = []

    repeat_since = when - timedelta(days=int(cfg["repeat_visit_days"]))
    repeat_rows = _fetch(
        "SELECT student_id, COUNT(*) AS visits, MIN(opened_at) AS first_visit, "
        "MAX(opened_at) AS last_visit, "
        "ARRAY_AGG(episode_id ORDER BY opened_at) AS episode_ids, "
        "ARRAY_AGG(DISTINCT presenting_complaint) AS complaints "
        "FROM clinic_episodes WHERE school_id=%s AND opened_at >= %s "
        "GROUP BY student_id HAVING COUNT(*) >= %s "
        "ORDER BY visits DESC, student_id LIMIT %s",
        (str(school_id)[:64], repeat_since,
         int(cfg["repeat_visit_min"]), max_items),
    )
    sen_ids: set[int] = set()
    if repeat_rows:
        ids = [int(r["student_id"]) for r in repeat_rows]
        sen_ids = {int(r["student_id"]) for r in _fetch(
            "SELECT student_id FROM sen_profiles WHERE school_id=%s "
            "AND student_id = ANY(%s)", (str(school_id)[:64], ids))}
    for row in repeat_rows:
        sid = int(row["student_id"])
        episode_ids = [int(i) for i in (row.get("episode_ids") or [])]
        owner = "inclusion_team" if sid in sen_ids else "wellbeing_team"
        patterns.append(_pattern_item(
            "repeat_visit", "warning", "Repeat clinic visits",
            f"{int(row['visits'])} visits in the last {int(cfg['repeat_visit_days'])} days; human review required.",
            school_id, student_id=sid, episode_ids=episode_ids,
            counts={"visits": int(row["visits"]),
                    "days": int(cfg["repeat_visit_days"]),
                    "complaints": list(row.get("complaints") or [])},
            owner=owner, risk_type="CLINIC_REPEAT_VISIT",
        ))

    outbreak_since = when - timedelta(days=int(cfg["outbreak_days"]))
    outbreak_rows = _fetch(
        "SELECT presenting_complaint, COUNT(*) AS episodes, "
        "COUNT(DISTINCT student_id) AS students, "
        "ARRAY_AGG(DISTINCT student_id) AS student_ids, "
        "ARRAY_AGG(episode_id ORDER BY opened_at) AS episode_ids "
        "FROM clinic_episodes WHERE school_id=%s AND opened_at >= %s "
        "AND presenting_complaint = ANY(%s) "
        "GROUP BY presenting_complaint HAVING COUNT(DISTINCT student_id) >= %s "
        "ORDER BY students DESC, presenting_complaint LIMIT %s",
        (str(school_id)[:64], outbreak_since, list(OUTBREAK_COMPLAINTS),
         int(cfg["outbreak_min_students"]), max_items),
    )
    for row in outbreak_rows:
        episode_ids = [int(i) for i in (row.get("episode_ids") or [])]
        patterns.append(_pattern_item(
            "possible_outbreak", "critical", "Possible outbreak cluster",
            f"{int(row['students'])} students with {CLINIC_COMPLAINTS.get(row['presenting_complaint'], row['presenting_complaint'])} "
            f"in {int(cfg['outbreak_days'])} days; human review required.",
            school_id, student_id=None, episode_ids=episode_ids,
            counts={"students": int(row["students"]),
                    "episodes": int(row["episodes"]),
                    "complaint": row["presenting_complaint"],
                    "days": int(cfg["outbreak_days"])},
            owner="wellbeing_team", risk_type="CLINIC_OUTBREAK_CLUSTER",
        ))

    safeguarding_since = when - timedelta(days=int(cfg["safeguarding_days"]))
    safeguarding_rows = _fetch(
        "SELECT student_id, COUNT(*) AS injuries, "
        "ARRAY_AGG(episode_id ORDER BY opened_at) AS episode_ids "
        "FROM clinic_episodes WHERE school_id=%s AND opened_at >= %s "
        "AND (safeguarding_flag = TRUE OR presenting_complaint = ANY(%s)) "
        "GROUP BY student_id HAVING COUNT(*) >= %s "
        "ORDER BY injuries DESC, student_id LIMIT %s",
        (str(school_id)[:64], safeguarding_since, list(INJURY_COMPLAINTS),
         int(cfg["safeguarding_min"]), max_items),
    )
    for row in safeguarding_rows:
        sid = int(row["student_id"])
        episode_ids = [int(i) for i in (row.get("episode_ids") or [])]
        patterns.append(_pattern_item(
            "safeguarding_review", "critical", "Repeated injury — safeguarding review",
            f"{int(row['injuries'])} injury presentations in {int(cfg['safeguarding_days'])} days; designated person decides.",
            school_id, student_id=sid, episode_ids=episode_ids,
            counts={"injuries": int(row["injuries"]),
                    "days": int(cfg["safeguarding_days"])},
            owner=str(cfg["safeguarding_owner"]),
            risk_type="CLINIC_SAFEGUARDING_REVIEW",
        ))

    incomplete_before = when - timedelta(hours=int(cfg["incomplete_hours"]))
    incomplete_rows = _fetch(
        "SELECT episode_id, student_id, opened_at, status FROM clinic_episodes "
        "WHERE school_id=%s AND status IN ('OPEN','AWAITING_ATTENDANCE',"
        "'AWAITING_NOTIFICATION') AND opened_at < %s "
        "ORDER BY opened_at LIMIT %s",
        (str(school_id)[:64], incomplete_before, max_items),
    )
    for row in incomplete_rows:
        patterns.append(_pattern_item(
            "incomplete_episode", "warning", "Clinic episode still open",
            f"Episode {int(row['episode_id'])} has been {row['status']} for more "
            f"than {int(cfg['incomplete_hours'])} hours.",
            school_id, student_id=int(row["student_id"]),
            episode_ids=[int(row["episode_id"])],
            counts={"hours": int(cfg["incomplete_hours"])},
            owner="school_nurse", risk_type="CLINIC_EPISODE_INCOMPLETE",
        ))

    medication_since = when - timedelta(days=30)
    medication_rows = _fetch(
        "SELECT medication_id, episode_id, student_id, medication_name, "
        "refusal_code FROM clinic_medications WHERE school_id=%s "
        "AND status='REFUSED' AND created_at >= %s "
        "ORDER BY created_at DESC LIMIT %s",
        (str(school_id)[:64], medication_since, max_items),
    )
    for row in medication_rows:
        patterns.append(_pattern_item(
            "medication_safety", "warning", "Medication refusal recorded",
            f"{row['medication_name']} refused: {row['refusal_code']}.",
            school_id, student_id=int(row["student_id"]),
            episode_ids=[int(row["episode_id"])],
            counts={"refusal_code": row["refusal_code"]},
            owner="school_nurse", risk_type="CLINIC_MEDICATION_CONSENT",
        ))

    absence_since = when - timedelta(days=int(cfg["absence_days"]))
    absence_rows = _fetch(
        "SELECT ce.student_id, COUNT(DISTINCT ce.episode_id) AS visits "
        "FROM clinic_episodes ce WHERE ce.school_id=%s AND ce.opened_at >= %s "
        "GROUP BY ce.student_id HAVING COUNT(DISTINCT ce.episode_id) >= %s "
        "ORDER BY visits DESC LIMIT %s",
        (str(school_id)[:64], absence_since,
         int(cfg["absence_min_visits"]), max_items),
    )
    for row in absence_rows:
        sid = int(row["student_id"])
        absences = _fetch_one(
            "SELECT COUNT(*) AS n FROM attendance_logs WHERE school_id=%s "
            "AND student_id=%s AND status='absent' AND attendance_date >= %s",
            (str(school_id)[:64], sid, absence_since.date()),
        ) or {"n": 0}
        if int(absences.get("n") or 0) < int(cfg["absence_min_absences"]):
            continue
        patterns.append(_pattern_item(
            "absence_correlation", "warning",
            "Clinic visits correlate with absence",
            f"{int(row['visits'])} clinic visits and {int(absences['n'])} "
            f"unexcused absences in {int(cfg['absence_days'])} days.",
            school_id, student_id=sid,
            counts={"visits": int(row["visits"]),
                    "absences": int(absences["n"]),
                    "days": int(cfg["absence_days"])},
            owner="wellbeing_team", risk_type="CLINIC_REPEAT_VISIT",
        ))

    overdue_rows = _fetch(
        "SELECT followup_id, student_id, episode_id, reason_code, owner, due_date "
        "FROM clinic_followups WHERE school_id=%s AND status='OPEN' "
        "AND due_date < %s ORDER BY due_date LIMIT %s",
        (str(school_id)[:64], when.date(), max_items),
    )
    for row in overdue_rows:
        patterns.append(_pattern_item(
            "overdue_followup", "warning", "Clinic follow-up overdue",
            f"{row['reason_code']} was due {row['due_date']}.",
            school_id, student_id=(int(row["student_id"])
                                   if row.get("student_id") is not None else None),
            episode_ids=[int(row["episode_id"])] if row.get("episode_id") else [],
            counts={"reason_code": row["reason_code"]},
            owner=row.get("owner") or "wellbeing_team",
            risk_type="CLINIC_EPISODE_INCOMPLETE",
        ))

    severity_rank = {"critical": 0, "warning": 1, "info": 2}
    patterns.sort(key=lambda p: (severity_rank.get(p["severity"], 9),
                                 -int(p["counts"].get("visits")
                                      or p["counts"].get("students")
                                      or p["counts"].get("injuries")
                                      or 1)))
    counts: dict[str, int] = {}
    for item in patterns:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    top = patterns[0] if patterns else None
    top_episode = None
    if top and top.get("episode_ids"):
        top_episode = int(top["episode_ids"][0])
    top_notification = None
    if top and top.get("notifiable_parent_message") and top_episode is not None:
        top_notification = top_episode
    return _jsonable({
        "status": "OK",
        "generated_at": when,
        "window": {"days": int(days)},
        "thresholds": cfg,
        "patterns": patterns[:max_items],
        "counts": counts,
        "top_pattern": top,
        "top_episode_id": top_episode,
        "top_notification_episode_id": top_notification,
        "top_needs_followup": bool(top and top["severity"] in {"warning", "critical"}),
        "top_student_id": top.get("student_id") if top else None,
    })


# ---------------------------------------------------------------------------
# Evidence pack, incident report, MAR
# ---------------------------------------------------------------------------

def _canonical_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@school_scoped
def evidence_pack(school_id: str, *, since: Any = None, until: Any = None,
                  student_id: Optional[int] = None) -> dict[str, Any]:
    end = _as_date(until) or date.today()
    start = _as_date(since) or (end - timedelta(days=30))
    where = ["e.school_id = %s", "e.opened_at >= %s",
             "e.opened_at < (%s::date + INTERVAL '1 day')"]
    params: list[Any] = [str(school_id)[:64], start, end]
    if student_id is not None:
        where.append("e.student_id = %s")
        params.append(int(student_id))
    episodes = _fetch(
        f"SELECT e.*, s.first_name, s.last_name, s.source_student_id, "
        f"s.grade_level, s.vaccination_status, s.vaccination_expiry "
        f"FROM clinic_episodes e JOIN students s ON s.student_id=e.student_id "
        f"AND s.school_id=e.school_id WHERE {' AND '.join(where)} "
        "ORDER BY e.opened_at, e.episode_id", params,
    )
    episode_ids = [int(e["episode_id"]) for e in episodes]
    observations = _fetch(
        "SELECT * FROM clinic_observations WHERE school_id=%s "
        "AND episode_id = ANY(%s) ORDER BY episode_id, observed_at",
        (str(school_id)[:64], episode_ids),
    ) if episode_ids else []
    actions = _fetch(
        "SELECT * FROM clinic_actions WHERE school_id=%s "
        "AND episode_id = ANY(%s) ORDER BY episode_id, acted_at",
        (str(school_id)[:64], episode_ids),
    ) if episode_ids else []
    medications = _fetch(
        "SELECT * FROM clinic_medications WHERE school_id=%s "
        "AND episode_id = ANY(%s) ORDER BY episode_id, created_at",
        (str(school_id)[:64], episode_ids),
    ) if episode_ids else []
    followups = _fetch(
        "SELECT * FROM clinic_followups WHERE school_id=%s "
        "AND (episode_id = ANY(%s) OR (student_id IS NOT NULL AND student_id = %s)) "
        "ORDER BY due_date, followup_id",
        (str(school_id)[:64], episode_ids, student_id or 0),
    ) if episode_ids or student_id is not None else []
    incident_drafts = []
    for episode in episodes:
        if (episode.get("presenting_complaint") in INJURY_COMPLAINTS
                or episode.get("outcome") == "hospital"
                or episode.get("safeguarding_flag")):
            try:
                incident_drafts.append(incident_report(school_id,
                                                       int(episode["episode_id"])))
            except Exception:
                pass
    patterns = scan_patterns(school_id, days=30)
    if student_id is not None:
        patterns = {
            **patterns,
            "patterns": [p for p in patterns.get("patterns", [])
                         if p.get("student_id") == int(student_id)],
        }
    citations = [_citation(rt, school_id) for rt in CLINIC_RISK_TYPES]
    counts = {
        "episodes": len(episodes),
        "closed": sum(1 for e in episodes if e.get("status") == "CLOSED"),
        "incomplete": sum(1 for e in episodes if e.get("status") == "INCOMPLETE"),
        "open": sum(1 for e in episodes if e.get("status") not in {"CLOSED", "INCOMPLETE"}),
        "medication_administrations": sum(
            1 for m in medications if m.get("status") == "ADMINISTERED"),
        "medication_refusals": sum(
            1 for m in medications if m.get("status") == "REFUSED"),
        "safeguarding_flags": sum(1 for e in episodes if e.get("safeguarding_flag")),
        "followups_open": sum(1 for f in followups if f.get("status") == "OPEN"),
        "patterns": len(patterns.get("patterns", [])),
    }
    payload = _jsonable({
        "school_id": str(school_id)[:64],
        "window": {"since": start.isoformat(), "until": end.isoformat()},
        "episodes": episodes,
        "observations": observations,
        "actions": actions,
        "medications": medications,
        "followups": followups,
        "patterns": patterns.get("patterns", []),
        "incident_drafts": incident_drafts,
        "policy_citations": [c for c in citations if c],
        "counts": counts,
    })
    pack_hash = _canonical_hash(payload)
    pack = {**payload, "pack_hash": pack_hash,
            "generated_at": datetime.now(timezone.utc).isoformat()}
    _audit("clinic.evidence_pack", "GENERATED", "clinic", str(school_id)[:64],
           {"pack_hash": pack_hash, "counts": counts,
            "since": start.isoformat(), "until": end.isoformat()})
    return pack


@school_scoped
def incident_report(school_id: str, episode_id: int) -> dict[str, Any]:
    episode = get_episode(school_id, episode_id)
    if episode is None:
        raise ClinicError("NO_EVIDENCE", f"Clinic episode {episode_id} not found",
                          status_code=404)
    facts = {
        "incident_ref": f"CLINIC-INC-{int(episode_id)}",
        "episode_id": int(episode_id),
        "student_id": int(episode["student_id"]),
        "source_student_id": (episode.get("student") or {}).get("source_student_id"),
        "student_name": f"{(episode.get('student') or {}).get('first_name','')} "
                        f"{(episode.get('student') or {}).get('last_name','')}".strip(),
        "grade_level": (episode.get("student") or {}).get("grade_level"),
        "opened_at": episode.get("opened_at"),
        "closed_at": episode.get("closed_at"),
        "complaint": episode.get("presenting_complaint"),
        "complaint_label": CLINIC_COMPLAINTS.get(episode.get("presenting_complaint")),
        "triage_level": episode.get("triage_level"),
        "temperature_c": episode.get("temperature_c"),
        "actions": [a.get("action_code") for a in episode.get("actions") or []],
        "medications": [
            {"name": m.get("medication_name"), "dose": m.get("dose"),
             "route": m.get("route"), "status": m.get("status"),
             "administered_at": m.get("administered_at")}
            for m in episode.get("medications") or []
        ],
        "outcome": episode.get("outcome"),
        "attendance_effect": episode.get("attendance_effect"),
        "safeguarding_flag": episode.get("safeguarding_flag"),
        "disposition_reason": episode.get("disposition_reason"),
        "policy_citations": [_citation("CLINIC_INCIDENT_REPORTING", school_id),
                             _citation("CLINIC_SAFEGUARDING_REVIEW", school_id)],
    }
    digest = _canonical_hash(facts)
    return {**facts, "hash": digest, "draft_only": True,
            "human_review_required": True}


@school_scoped
def medication_administration_record(school_id: str, *, since: Any = None,
                                     until: Any = None,
                                     student_id: Optional[int] = None,
                                     limit: int = 500) -> list[dict[str, Any]]:
    end = _as_date(until) or date.today()
    start = _as_date(since) or (end - timedelta(days=30))
    where = ["school_id=%s", "status='ADMINISTERED'",
             "administered_at >= %s", "administered_at < (%s::date + INTERVAL '1 day')"]
    params: list[Any] = [str(school_id)[:64], start, end]
    if student_id is not None:
        where.append("student_id=%s")
        params.append(int(student_id))
    params.append(max(1, min(int(limit), 1000)))
    rows = _fetch(
        f"SELECT medication_id, episode_id, student_id, medication_name, dose, "
        f"route, status, consent_policy_slug, administered_by, administered_at, "
        f"approval_id FROM clinic_medications WHERE {' AND '.join(where)} "
        "ORDER BY administered_at DESC LIMIT %s", params,
    )
    return [_jsonable(r) for r in rows]


# ---------------------------------------------------------------------------
# Medication consent
# ---------------------------------------------------------------------------

@school_scoped
def issue_medication_consent(school_id: str, student_id: int, *,
                             medication_code: str, ttl_hours: int = 8760,
                             actor: str) -> dict[str, Any]:
    student = get_student(school_id, student_id)
    if student is None:
        raise ClinicError("NO_EVIDENCE", f"Student {student_id} not found",
                          status_code=404)
    code = str(medication_code or "").strip().lower()
    if code != "any" and code not in MEDICATIONS:
        raise ClinicError("MEDICATION_UNKNOWN", f"Unknown medication '{code}'",
                          status_code=422)
    policy_slug = (MEDICATION_CONSENT_ANY if code == "any"
                   else f"{MEDICATION_CONSENT_PREFIX}{code}")
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=max(1, int(ttl_hours)))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO consent_tokens (token_hash, school_id, student_id, "
                "policy_slug, expires_at, consent_given) "
                "VALUES (%s,%s,%s,%s,%s,FALSE)",
                (token_hash, str(school_id)[:64], int(student_id), policy_slug,
                 expires_at),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _audit("clinic.consent.issue", "ISSUED", actor, str(school_id)[:64],
           {"student_id": int(student_id), "policy_slug": policy_slug,
            "token_hash_prefix": token_hash[:12]})
    return {
        "status": "ISSUED",
        "school_id": str(school_id)[:64],
        "student_id": int(student_id),
        "token": token,
        "token_hash_prefix": token_hash[:12],
        "policy_slug": policy_slug,
        "expires_at": expires_at.isoformat(),
        "consent_url": f"/api/v1/consent/{token}/sign",
        "single_use": True,
    }


@school_scoped
def list_medication_consents(school_id: str, student_id: int, *,
                             include_invalid: bool = True) -> list[dict[str, Any]]:
    rows = _fetch(
        "SELECT token_hash, policy_slug, expires_at, consumed_at, consent_given, "
        "created_at FROM consent_tokens WHERE school_id=%s AND student_id=%s "
        "AND policy_slug LIKE %s ORDER BY created_at DESC",
        (str(school_id)[:64], int(student_id), f"{MEDICATION_CONSENT_PREFIX}%"),
    )
    now = datetime.now(timezone.utc)
    result = []
    for row in rows:
        expires = row.get("expires_at")
        valid = bool(row.get("consent_given")) and row.get("consumed_at") is not None \
            and isinstance(expires, datetime) and expires > now
        if not include_invalid and not valid:
            continue
        result.append({
            "token_hash_prefix": str(row.get("token_hash") or "")[:12],
            "policy_slug": row.get("policy_slug"),
            "expires_at": _jsonable(expires),
            "consumed_at": _jsonable(row.get("consumed_at")),
            "consent_given": bool(row.get("consent_given")),
            "valid": valid,
        })
    return result
