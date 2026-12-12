"""AI Grading Engine (GRADING-1) — assessments, submissions, evidence, publish.

This module is the school-owned grading record. It is deliberately not an
Alef exporter: Alef (or any other vendor) is at most an optional import. The
engine grades per question, keeps evidence for every mark, refuses to guess
when confidence is low, and publishes only through the existing human
approval gate (``PUBLISH_GRADING_RESULT``).

Design invariants (mirrors ``scratch/AI-GRADING-PLAN.md`` §1):

1. No raw AI score is published without an approval row.
2. Every mark has evidence: answer key, criterion, matched span, engine,
   confidence.
3. Unknown / low-confidence / untranscribed scans enter the moderation queue.
4. No student identity is sent to an external model; the model receives the
   question, the rubric/key and a redacted response under a pseudonymous
   ``candidate_ref``.
5. The deterministic path is the shipping path. ``MSOE_LLM_EXTERNAL=off``
   still produces a complete draft with review flags.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import statistics
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, NamedTuple, Optional

import audit_log
import pii_guard
import rubric_engine
import scan_triage

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except Exception:  # pragma: no cover
    psycopg2 = None
    RealDictCursor = None

from db_config import PG_CONFIG, pg_connect, system_connect  # noqa: F401  (PG_CONFIG kept: existing callers read grading_engine.PG_CONFIG)
from tenant_context import school_scoped, tenant_scope

PG_CONNECT_TIMEOUT = 5

GRADING_SOURCE = "alchemist_grading"
PUBLISH_ACTION = "PUBLISH_GRADING_RESULT"

QUESTION_TYPES = (
    "mcq",
    "multi_select",
    "numeric",
    "short_answer",
    "structured",
    "essay",
    "math_working",
    "file_upload",
)
ASSESSMENT_STATUSES = ("DRAFT", "ACTIVE", "ARCHIVED")
SUBMISSION_STATUSES = (
    "RECEIVED",
    "GRADING",
    "DRAFT",
    "NEEDS_REVIEW",
    "READY",
    "PENDING_APPROVAL",
    "PUBLISHED",
    "REFUSED",
)
REVIEW_DECISIONS = ("ACCEPT", "OVERRIDE", "REJECT")

REVIEW_LOW_CONFIDENCE = "LOW_CONFIDENCE"
REVIEW_BOUNDARY = "BOUNDARY_SCORE"
REVIEW_BLANK = "BLANK_RESPONSE"
REVIEW_SCAN_MANUAL = "SCAN_TRIAGE_MANUAL"
REVIEW_NO_TRANSCRIPT = "NO_TRANSCRIPT"
REVIEW_DETERMINISTIC = "DETERMINISTIC_FALLBACK"
REVIEW_ARABIC = "ARABIC_LOW_CONFIDENCE"
REVIEW_PARTIAL = "PARTIAL_CREDIT_MANUAL"
REVIEW_ANOMALY = "ANOMALY_FLAGGED"
REVIEW_TEACHER = "TEACHER_REQUESTED"

REVIEW_REASONS = (
    REVIEW_LOW_CONFIDENCE,
    REVIEW_BOUNDARY,
    REVIEW_BLANK,
    REVIEW_SCAN_MANUAL,
    REVIEW_NO_TRANSCRIPT,
    REVIEW_DETERMINISTIC,
    REVIEW_ARABIC,
    REVIEW_PARTIAL,
    REVIEW_ANOMALY,
    REVIEW_TEACHER,
)

ANOMALY_BLANK = "BLANK_SUBMISSION_SUSPECT"
ANOMALY_CAP = "SYSTEMIC_SCORING_CAP_SUSPECT"
ANOMALY_OUTLIER = "SCORE_OUTLIER"
ANOMALY_ARABIC = "ARABIC_CER_HIGH_RISK"

ENGINE_MCQ = "deterministic_mcq"
ENGINE_MULTI = "deterministic_multi_select"
ENGINE_NUMERIC = "deterministic_numeric"
ENGINE_SHORT = "deterministic_short_answer"
ENGINE_KEYWORD = "deterministic_keyword_match"
ENGINE_RUBRIC = "rubric_engine"
ENGINE_MANUAL = "manual_transcription_required"

GRADING_DDL = r"""
CREATE TABLE IF NOT EXISTS grading_assessments (
    assessment_id      BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    title              VARCHAR(160) NOT NULL,
    subject            VARCHAR(64) NOT NULL,
    grade_level        SMALLINT NOT NULL,
    curriculum_track   VARCHAR(16) NOT NULL,
    language           VARCHAR(8) NOT NULL DEFAULT 'en',
    total_marks        NUMERIC(7,2) NOT NULL DEFAULT 0,
    rubric_code        VARCHAR(64),
    grade_boundaries   JSONB NOT NULL DEFAULT '{}'::jsonb,
    status             VARCHAR(24) NOT NULL DEFAULT 'DRAFT',
    created_by         VARCHAR(128) NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_assessments_track_check CHECK (
        curriculum_track IN ('British','IB','CBSE','MoE')),
    CONSTRAINT grading_assessments_status_check CHECK (
        status IN ('DRAFT','ACTIVE','ARCHIVED'))
);
CREATE INDEX IF NOT EXISTS grading_assessments_school_subject_idx
    ON grading_assessments (school_id, subject, grade_level);

CREATE TABLE IF NOT EXISTS grading_questions (
    question_id        BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    assessment_id      BIGINT NOT NULL REFERENCES grading_assessments(assessment_id) ON DELETE CASCADE,
    question_no        SMALLINT NOT NULL,
    question_type      VARCHAR(24) NOT NULL,
    prompt             TEXT NOT NULL,
    max_marks          NUMERIC(6,2) NOT NULL,
    answer_key         JSONB NOT NULL DEFAULT '{}'::jsonb,
    rubric             JSONB NOT NULL DEFAULT '{}'::jsonb,
    cognitive_dimension VARCHAR(16),
    language           VARCHAR(8) NOT NULL DEFAULT 'en',
    media_required     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_questions_type_check CHECK (
        question_type IN ('mcq','multi_select','numeric','short_answer',
                          'structured','essay','math_working','file_upload')),
    CONSTRAINT grading_questions_marks_check CHECK (max_marks > 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_questions_assessment_no_uidx
    ON grading_questions (assessment_id, question_no);

CREATE TABLE IF NOT EXISTS grading_submissions (
    submission_id      BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    assessment_id      BIGINT NOT NULL REFERENCES grading_assessments(assessment_id) ON DELETE CASCADE,
    student_id         BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    external_submission_id VARCHAR(128),
    source_system      VARCHAR(32) NOT NULL DEFAULT 'manual',
    status             VARCHAR(24) NOT NULL DEFAULT 'RECEIVED',
    total_score        NUMERIC(7,2),
    max_score          NUMERIC(7,2),
    percentage         NUMERIC(5,2),
    confidence         NUMERIC(4,3),
    final_grade        VARCHAR(8),
    engine             VARCHAR(32),
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    review_reasons     JSONB NOT NULL DEFAULT '[]'::jsonb,
    anomaly_reasons    JSONB NOT NULL DEFAULT '[]'::jsonb,
    grading_run_id     VARCHAR(24),
    evidence_hash      VARCHAR(64),
    graded_at          TIMESTAMPTZ,
    published_at       TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_submissions_source_check CHECK (
        source_system IN ('manual','csv','sis','alef','arabits','other')),
    CONSTRAINT grading_submissions_status_check CHECK (
        status IN ('RECEIVED','GRADING','DRAFT','NEEDS_REVIEW','READY',
                   'PENDING_APPROVAL','PUBLISHED','REFUSED'))
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_submissions_external_uidx
    ON grading_submissions (school_id, assessment_id, external_submission_id)
    WHERE external_submission_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS grading_submissions_queue_idx
    ON grading_submissions (school_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS grading_answers (
    answer_id          BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    question_id        BIGINT NOT NULL REFERENCES grading_questions(question_id) ON DELETE CASCADE,
    response_text      TEXT,
    response_media_ref TEXT,
    ocr_text           TEXT,
    ocr_confidence     NUMERIC(4,3),
    score              NUMERIC(6,2),
    max_score          NUMERIC(6,2) NOT NULL,
    confidence         NUMERIC(4,3),
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    review_reasons     JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence           JSONB NOT NULL DEFAULT '[]'::jsonb,
    engine             VARCHAR(32),
    graded_at          TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_answers_score_check CHECK (
        score IS NULL OR score >= 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_answers_submission_question_uidx
    ON grading_answers (submission_id, question_id);

CREATE TABLE IF NOT EXISTS grading_reviews (
    review_id          BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    answer_id          BIGINT REFERENCES grading_answers(answer_id) ON DELETE SET NULL,
    reviewer           VARCHAR(128) NOT NULL,
    decision           VARCHAR(24) NOT NULL,
    previous_score     NUMERIC(6,2),
    new_score          NUMERIC(6,2),
    reason             TEXT NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_reviews_decision_check CHECK (
        decision IN ('ACCEPT','OVERRIDE','REJECT'))
);
CREATE INDEX IF NOT EXISTS grading_reviews_submission_idx
    ON grading_reviews (school_id, submission_id, created_at DESC);

CREATE TABLE IF NOT EXISTS grading_runs (
    run_id             VARCHAR(24) PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    status             VARCHAR(24) NOT NULL DEFAULT 'RUNNING',
    engine             VARCHAR(32),
    model              VARCHAR(64),
    prompt_digest      VARCHAR(64),
    llm_calls          SMALLINT NOT NULL DEFAULT 0,
    latency_ms         INTEGER,
    evidence_hash      VARCHAR(64),
    error_detail       TEXT,
    started_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at           TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS grading_runs_submission_idx
    ON grading_runs (school_id, submission_id, started_at DESC);

DO $$
BEGIN
    IF to_regclass('public.grade_submissions') IS NOT NULL THEN
        ALTER TABLE grade_submissions
            ADD COLUMN IF NOT EXISTS grading_submission_id BIGINT;
        ALTER TABLE grade_submissions
            DROP CONSTRAINT IF EXISTS grade_submissions_source_check;
        ALTER TABLE grade_submissions
            ADD CONSTRAINT grade_submissions_source_check CHECK (
                source_system IN ('alef','arabits','lunero','manual','sis',
                                  'igcse_ib_rubric','alchemist_grading'));
        CREATE UNIQUE INDEX IF NOT EXISTS grade_submissions_grading_uidx
            ON grade_submissions (school_id, grading_submission_id)
            WHERE grading_submission_id IS NOT NULL;
    END IF;
END $$;

-- Teacher Sector Step 0 (§3.1): principal/front-office class assignments.
-- The enforcement source for class scoping; seeded by hand (SIS enrolment
-- has no class field to seed from).  ``class_ref`` is the front-office-owned
-- vocabulary matched against ``students.grade_level`` in Step 0: a single
-- grade token for a class row ("3", "Grade 3") or comma/range tokens for a
-- department row ("3,4", "3-4").  Non-grade tokens match nothing (fail
-- closed); a real homeroom field supersedes this vocabulary later.
CREATE TABLE IF NOT EXISTS teacher_class_assignments (
    school_id  VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id  VARCHAR(128) NOT NULL,
    class_ref  VARCHAR(128) NOT NULL,
    scope_kind VARCHAR(16)  NOT NULL DEFAULT 'class',
    created_by VARCHAR(128) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, class_ref, scope_kind),
    CONSTRAINT teacher_class_scope_kind_check CHECK (
        scope_kind IN ('class', 'department'))
);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_person
    ON teacher_class_assignments (school_id, person_id);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_class
    ON teacher_class_assignments (school_id, class_ref, scope_kind);

-- Teacher Sector Step 2a (§5.1–§5.3) — Mark Book: per-teacher saved import
-- column mappings and per-teacher quiet-check suppressions.  Additive only;
-- mirrored in schema.sql and the always-run main.py boot DDL.  Mappings are
-- teacher-local (§5.1): keyed by the headers fingerprint of the teacher's
-- file shape, never shared across teachers.
CREATE TABLE IF NOT EXISTS markbook_mappings (
    school_id           VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id           VARCHAR(128) NOT NULL,
    headers_fingerprint VARCHAR(64)  NOT NULL,
    mapping             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    headers             JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, headers_fingerprint)
);
CREATE TABLE IF NOT EXISTS markbook_check_suppressions (
    suppression_id BIGINT       PRIMARY KEY GENERATED BY DEFAULT AS IDENTITY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id      VARCHAR(128) NOT NULL,
    check_code     VARCHAR(64)  NOT NULL,
    student_id     BIGINT,
    assessment_id  BIGINT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_markbook_suppressions_person
    ON markbook_check_suppressions (school_id, person_id, check_code);

-- Teacher Sector Step 2b (§5.5–§5.6) — sampled bulk moderation and the
-- batch publish it gates.  Additive only; mirrored in schema.sql and the
-- always-run main.py boot DDL.  ``moderation_reviews`` holds one row per
-- sampled answer (score is the sample-time snapshot); ``total_submissions``
-- on the batch is the eligible distinct-submission count at creation.
CREATE TABLE IF NOT EXISTS moderation_batches (
    batch_id           VARCHAR(64)  NOT NULL PRIMARY KEY,
    school_id          VARCHAR(64)  NOT NULL DEFAULT 'default',
    grade_level        SMALLINT     NOT NULL,
    assessment_ids     JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_by         VARCHAR(128) NOT NULL,
    status             VARCHAR(24)  NOT NULL DEFAULT 'COLLECTING',
    seed               VARCHAR(128) NOT NULL,
    total_submissions  INTEGER      NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT moderation_batches_status_check CHECK (
        status IN ('COLLECTING', 'READY', 'PUBLISH_REQUESTED'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_batches_school_grade
    ON moderation_batches (school_id, grade_level, created_at DESC);
CREATE TABLE IF NOT EXISTS moderation_reviews (
    batch_id       VARCHAR(64)  NOT NULL,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    answer_id      BIGINT       NOT NULL,
    submission_id  BIGINT       NOT NULL,
    student_id     BIGINT       NOT NULL,
    assessment_id  BIGINT       NOT NULL,
    score          NUMERIC(6,2),
    reason         VARCHAR(16)  NOT NULL,
    reviewer_id    VARCHAR(128),
    decision       VARCHAR(16),
    adjusted_score NUMERIC(6,2),
    review_note    TEXT         NOT NULL DEFAULT '',
    reviewed_at    TIMESTAMPTZ,
    PRIMARY KEY (batch_id, answer_id),
    CONSTRAINT moderation_reviews_reason_check CHECK (
        reason IN ('flagged', 'random', 'extreme')),
    CONSTRAINT moderation_reviews_decision_check CHECK (
        decision IS NULL OR decision IN ('confirm', 'adjust'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_reviews_school_batch
    ON moderation_reviews (school_id, batch_id);
"""

_SCHEMA_READY = False


class GradingError(ValueError):
    """Typed refusal for the API/agent layer."""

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
# Config / connection helpers
# ---------------------------------------------------------------------------

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def thresholds() -> dict[str, Any]:
    """Runtime policy knobs (asserted in tests and shown in analytics)."""
    return {
        "review_confidence": _env_float("MSOE_GRADING_REVIEW_CONFIDENCE", 0.80),
        "boundary_pct": _env_float("MSOE_GRADING_BOUNDARY_PCT", 0.05),
        "max_llm_calls": _env_int("MSOE_GRADING_MAX_LLM_CALLS", 20),
        "max_answers": _env_int("MSOE_GRADING_MAX_ANSWERS", 500),
        "retention_days": _env_int("MSOE_GRADING_RETENTION_DAYS", 0),
    }


def _connect():
    """Query connection (Phase C2): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else the
    ambient middleware/worker scope)."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _connect_owner():
    """Owner connection for DDL only (Phase C2): the runtime role holds
    DML grants only, so schema bootstrap must stay on the migrator."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)


def ensure_schema(force: bool = False) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY and not force:
        return
    conn = _connect_owner()
    try:
        with conn.cursor() as cur:
            cur.execute(GRADING_DDL)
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


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, default=str)


def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _round(value: Optional[float], places: int = 2) -> Optional[float]:
    return None if value is None else round(float(value), places)


def _audit(action: str, outcome: str, actor: str, school_id: str,
           detail: Optional[dict[str, Any]] = None) -> None:
    audit_log.record(
        audit_log.EVENT_GRADING,
        action=action,
        outcome=outcome,
        actor=actor or school_id,
        school_id=school_id,
        detail=detail or {},
    )


# ---------------------------------------------------------------------------
# Teacher Sector Step 0 (§3.1–§3.2) — class scoping
# ---------------------------------------------------------------------------
# A submission's class is its student's grade cohort: ``students`` has no
# homeroom field, so the front-office-owned ``class_ref`` vocabulary is the
# grade token(s) an assignment names.  Assignments are entered by hand by a
# principal/front-office; nothing is derived from the timetable or SIS.
# Scoped roles fail closed: no assignment row (or a department row without
# the dept_head session marker) means an empty allowed set, never a
# whole-school fallback.  ``caller_scope=None`` is the trusted internal path
# (existing engine/agent callers) and stays unscoped.
CLASS_SCOPED_ROLES = frozenset({"teacher", "dept_head", "pe_teacher"})
_UNRESTRICTED_SCOPE_ROLES = frozenset(
    {"principal", "headmaster", "admin", "service"})


class CallerScope(NamedTuple):
    """Authenticated grading caller scope, built by the HTTP layer only."""

    person_id: str
    role: str
    dept_scope: bool = False


def parse_teacher_class_ref(class_ref: Any) -> set[int]:
    """Parse a Step-0 ``class_ref`` into the grade levels it names.

    Accepts "3", "Grade 3", "Year 3", "3,4" and ranges "3-4".  Anything
    else (free text such as "3B") names no grade and matches nothing.
    """
    grades: set[int] = set()
    for token in re.split(r"[,;/]+", str(class_ref or "")):
        text = token.strip().lower()
        for prefix in ("grade", "year", "class"):
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                break
        if not text:
            continue
        range_match = re.fullmatch(r"(\d{1,2})\s*[-–]\s*(\d{1,2})", text)
        if range_match:
            low, high = int(range_match.group(1)), int(range_match.group(2))
            if 1 <= low <= high <= 12:
                grades.update(range(low, high + 1))
            continue
        if re.fullmatch(r"\d{1,2}", text):
            grade = int(text)
            if 1 <= grade <= 12:
                grades.add(grade)
    return grades


def _assignment_rows(school_id: str, person_id: str) -> list[dict[str, Any]]:
    ensure_schema()
    return _fetch(
        "SELECT class_ref, scope_kind FROM teacher_class_assignments "
        "WHERE school_id=%s AND person_id=%s ORDER BY class_ref, scope_kind",
        (school_id, person_id),
    )


def resolve_allowed_grades(school_id: str,
                           caller_scope: Optional[CallerScope]
                           ) -> Optional[set[int]]:
    """Grades this caller may see, or None for a whole-school caller.

    Principal/headmaster/admin (and the service identity, whose existing
    behaviour is unchanged) are unrestricted.  A class-scoped role with no
    usable assignment row gets the empty set — fail closed.
    """
    if caller_scope is None:
        return None
    role = str(caller_scope.role or "").strip().lower()
    if role in _UNRESTRICTED_SCOPE_ROLES or role not in CLASS_SCOPED_ROLES:
        return None
    person_id = str(caller_scope.person_id or "").strip()
    if not person_id:
        return set()
    allowed: set[int] = set()
    for row in _assignment_rows(school_id, person_id):
        kind = str(row.get("scope_kind") or "class").strip().lower()
        if kind == "department" and not caller_scope.dept_scope:
            # §3.1: the dept_scope marker activates a department row; a
            # department row alone (plain teacher session) grants nothing.
            continue
        allowed |= parse_teacher_class_ref(row.get("class_ref"))
    return allowed


def person_has_teacher_assignments(school_id: str, person_id: str) -> bool:
    return bool(_assignment_rows(school_id, person_id))


def school_has_teacher_assignments(school_id: str) -> bool:
    ensure_schema()
    return _fetch_one(
        "SELECT 1 AS present FROM teacher_class_assignments "
        "WHERE school_id=%s LIMIT 1", (school_id,)) is not None


def submission_grade_level(school_id: str,
                           submission_id: int) -> Optional[int]:
    """The class cohort (student grade level) a submission belongs to."""
    row = _fetch_one(
        "SELECT st.grade_level FROM grading_submissions s "
        "JOIN students st ON st.student_id = s.student_id "
        "WHERE s.school_id=%s AND s.submission_id=%s",
        (school_id, submission_id),
    )
    return int(row["grade_level"]) if row and row.get("grade_level") is not None else None


def _class_scope_refusal(school_id: str, caller_scope: CallerScope,
                         submission_id: int, *, status_code: int,
                         verb: str) -> GradingError:
    _audit("CLASS_SCOPE_DENIED", "DENIED", caller_scope.person_id, school_id, {
        "submission_id": int(submission_id),
        "person_id": caller_scope.person_id,
        "role": caller_scope.role,
        "student_grade_level": submission_grade_level(school_id, submission_id),
    })
    if verb == "shown":
        message = ("That submission is outside the classes assigned to you, "
                   "so it cannot be shown. Ask a principal or the front "
                   "office to assign you that class if you need access.")
    else:
        message = ("That submission is outside the classes assigned to you, "
                   "so it cannot be changed. Ask a principal or the front "
                   "office to assign you that class if you need access.")
    return GradingError("CLASS_SCOPE_DENIED", message, status_code=status_code)


def _enforce_submission_class_scope(school_id: str, submission_id: int,
                                    caller_scope: Optional[CallerScope],
                                    *, status_code: int, verb: str) -> None:
    if caller_scope is None:
        return
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is None:
        return
    grade = submission_grade_level(school_id, submission_id)
    if grade is None or grade not in allowed:
        raise _class_scope_refusal(
            school_id, caller_scope, submission_id,
            status_code=status_code, verb=verb)


def _canonical_track(value: Any) -> str:
    """Strict curriculum track — an unknown track is a refusal, not British."""
    text = str(value or "").strip()
    canonical = rubric_engine.canonical_track(text)
    if not text:
        raise GradingError("INVALID_CURRICULUM", "curriculum_track is required",
                           status_code=422)
    known = {
        "british", "igcse", "gcse", "a-level", "alevel",
        "ib", "international baccalaureate", "myp", "dp",
        "cbse", "icse", "moe", "moe curriculum", "uae",
    }
    if text.lower() not in known:
        raise GradingError(
            "INVALID_CURRICULUM",
            f"Unknown curriculum_track '{text}'; expected British/IGCSE, IB, CBSE or MoE.",
            status_code=422,
        )
    return canonical


def candidate_ref(school_id: str, student_id: int) -> str:
    """Pseudonymous reference sent to a model / stored in evidence."""
    digest = hashlib.sha256(
        f"{student_id}:{school_id}".encode("utf-8", "replace")
    ).hexdigest()
    return f"sha256:{digest[:16]}"


def _normalise_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^\w\s.+-]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def _normalise_option(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def _extract_number(value: Any) -> Optional[float]:
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    match = re.search(r"[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?", str(value or ""))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


def _unique_reasons(values: Iterable[Any]) -> list[str]:
    seen = {str(v) for v in values if v}
    return [reason for reason in REVIEW_REASONS if reason in seen]


# ---------------------------------------------------------------------------
# C2 — Assessment authoring
# ---------------------------------------------------------------------------

_MCQ_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _normalise_rubric_source(question: dict[str, Any]) -> Optional[dict[str, Any]]:
    rubric = question.get("rubric")
    answer_key = question.get("answer_key") or {}
    source: Any = None
    if isinstance(rubric, dict) and rubric.get("criteria"):
        source = rubric
    elif isinstance(rubric, list) and rubric:
        source = rubric
    elif isinstance(answer_key, dict):
        for key in ("rubric", "criteria", "mark_scheme", "markScheme"):
            if answer_key.get(key):
                source = answer_key.get(key)
                break
    return source if source else None


def normalise_question(question: dict[str, Any],
                       curriculum_track: str) -> dict[str, Any]:
    """Validate one question and normalise its answer key / rubric."""
    if not isinstance(question, dict):
        raise GradingError("INVALID_QUESTION", "Each question must be an object.",
                           status_code=422)
    try:
        question_no = int(question.get("question_no"))
    except (TypeError, ValueError):
        raise GradingError("INVALID_QUESTION", "question_no must be an integer.",
                           status_code=422)
    if question_no <= 0:
        raise GradingError("INVALID_QUESTION", "question_no must be positive.",
                           status_code=422)
    question_type = str(question.get("question_type") or "").strip().lower()
    if question_type not in QUESTION_TYPES:
        raise GradingError(
            "INVALID_QUESTION",
            f"question_type must be one of {list(QUESTION_TYPES)}.",
            status_code=422,
            detail={"question_no": question_no},
        )
    prompt = str(question.get("prompt") or "").strip()
    if not prompt:
        raise GradingError("INVALID_QUESTION", "prompt is required.",
                           status_code=422, detail={"question_no": question_no})
    max_marks = _num(question.get("max_marks"))
    if max_marks is None or max_marks <= 0:
        raise GradingError("INVALID_QUESTION", "max_marks must be > 0.",
                           status_code=422, detail={"question_no": question_no})
    answer_key = question.get("answer_key")
    answer_key = answer_key if isinstance(answer_key, dict) else {}
    rubric_raw = question.get("rubric")
    language = str(question.get("language") or "en").strip().lower()
    if language not in {"en", "ar", "fr", "hi"}:
        language = "en"

    rubric: dict[str, Any] = {}
    if question_type in {"structured", "essay", "math_working", "file_upload"}:
        source = _normalise_rubric_source(question)
        if source is None:
            if question_type == "file_upload" and answer_key.get("manual_transcription"):
                source = None
            else:
                raise GradingError(
                    "RUBRIC_REQUIRED",
                    f"{question_type} requires a rubric or mark scheme.",
                    status_code=422,
                    detail={"question_no": question_no},
                )
        if source is not None:
            rubric = rubric_engine.normalize_mark_scheme(source, curriculum_track)
            declared = _num(rubric.get("max_marks"))
            if declared is not None and abs(declared - max_marks) > 0.01:
                raise GradingError(
                    "RUBRIC_MARKS_MISMATCH",
                    (f"Rubric criteria sum to {declared:g} but max_marks is "
                     f"{max_marks:g}; declare the same total."),
                    status_code=422,
                    detail={"question_no": question_no},
                )
    elif question_type == "short_answer":
        # A short answer may carry a rubric for the keyword/exact-miss path.
        source = _normalise_rubric_source(question)
        if source is not None:
            rubric = rubric_engine.normalize_mark_scheme(source, curriculum_track)
            declared = _num(rubric.get("max_marks"))
            if declared is not None and abs(declared - max_marks) > 0.01:
                raise GradingError(
                    "RUBRIC_MARKS_MISMATCH",
                    (f"Rubric criteria sum to {declared:g} but max_marks is "
                     f"{max_marks:g}; declare the same total."),
                    status_code=422,
                    detail={"question_no": question_no},
                )
    else:
        rubric = rubric_raw if isinstance(rubric_raw, dict) else {}

    if question_type == "mcq":
        options = answer_key.get("options")
        correct = answer_key.get("correct")
        if not isinstance(options, list) or len(options) < 2:
            raise GradingError("INVALID_ANSWER_KEY",
                               "mcq requires answer_key.options (>= 2).",
                               status_code=422,
                               detail={"question_no": question_no})
        if correct is None or _normalise_option(correct) == "":
            raise GradingError("INVALID_ANSWER_KEY",
                               "mcq requires answer_key.correct.",
                               status_code=422,
                               detail={"question_no": question_no})
        if not _option_exists(correct, options):
            raise GradingError("INVALID_ANSWER_KEY",
                               "mcq answer_key.correct is not one of the options.",
                               status_code=422,
                               detail={"question_no": question_no})
    elif question_type == "multi_select":
        correct = answer_key.get("correct")
        if not isinstance(correct, list) or not correct:
            raise GradingError("INVALID_ANSWER_KEY",
                               "multi_select requires answer_key.correct list.",
                               status_code=422,
                               detail={"question_no": question_no})
        options = answer_key.get("options") or []
        if options:
            for value in correct:
                if not _option_exists(value, options):
                    raise GradingError(
                        "INVALID_ANSWER_KEY",
                        f"multi_select correct value '{value}' is not an option.",
                        status_code=422,
                        detail={"question_no": question_no},
                    )
    elif question_type == "numeric":
        if _num(answer_key.get("value")) is None:
            raise GradingError("INVALID_ANSWER_KEY",
                               "numeric requires answer_key.value.",
                               status_code=422,
                               detail={"question_no": question_no})
        tolerance = _num(answer_key.get("tolerance"), 0.0) or 0.0
        if tolerance < 0:
            raise GradingError("INVALID_ANSWER_KEY",
                               "numeric tolerance cannot be negative.",
                               status_code=422,
                               detail={"question_no": question_no})
    elif question_type == "short_answer":
        accepted = answer_key.get("accepted")
        if not isinstance(accepted, list) or not [a for a in accepted if str(a).strip()]:
            raise GradingError("INVALID_ANSWER_KEY",
                               "short_answer requires a non-empty accepted list.",
                               status_code=422,
                               detail={"question_no": question_no})

    dimension = str(question.get("cognitive_dimension") or "").strip().upper() or None
    if dimension and dimension not in rubric_engine.COGNITIVE_DIMENSIONS:
        dimension = rubric_engine.infer_dimension(prompt, dimension)
    if dimension is None:
        dimension = rubric_engine.infer_dimension(
            f"{prompt} {json.dumps(rubric.get('criteria') or [], default=str)}"
        )

    return {
        "question_no": question_no,
        "question_type": question_type,
        "prompt": prompt,
        "max_marks": round(float(max_marks), 2),
        "answer_key": answer_key,
        "rubric": rubric,
        "cognitive_dimension": dimension,
        "language": language,
        "media_required": bool(question.get("media_required"))
        or question_type == "file_upload",
    }


def _option_exists(correct: Any, options: list[Any]) -> bool:
    target = _normalise_option(correct)
    for index, option in enumerate(options):
        if target in {
            _normalise_option(option),
            _normalise_option(_MCQ_LETTERS[index] if index < 26 else index + 1),
            _normalise_option(index),
            _normalise_option(index + 1),
        }:
            return True
        if isinstance(option, dict):
            for key in ("value", "label", "text", "id"):
                if key in option and _normalise_option(option[key]) == target:
                    return True
    return False


@school_scoped
def create_assessment(school_id: str, *, created_by: str, title: str,
                      subject: str, grade_level: int,
                      curriculum_track: str, language: str = "en",
                      grade_boundaries: Optional[dict[str, Any]] = None,
                      rubric_code: Optional[str] = None,
                      questions: Optional[list[dict[str, Any]]] = None,
                      status: str = "DRAFT") -> dict[str, Any]:
    """Create one assessment and its questions atomically."""
    title = str(title or "").strip()
    subject = str(subject or "").strip()
    if not title or len(title) > 160:
        raise GradingError("INVALID_ASSESSMENT", "title is required (<= 160 chars).",
                           status_code=422)
    if not subject or len(subject) > 64:
        raise GradingError("INVALID_ASSESSMENT", "subject is required (<= 64 chars).",
                           status_code=422)
    try:
        grade_level = int(grade_level)
    except (TypeError, ValueError):
        raise GradingError("INVALID_ASSESSMENT", "grade_level must be 1–12.",
                           status_code=422)
    if not 1 <= grade_level <= 12:
        raise GradingError("INVALID_ASSESSMENT", "grade_level must be 1–12.",
                           status_code=422)
    track = _canonical_track(curriculum_track)
    language = str(language or "en").strip().lower()
    if language not in {"en", "ar", "fr", "hi"}:
        raise GradingError("INVALID_ASSESSMENT",
                           "language must be one of en, ar, fr, hi.",
                           status_code=422)
    status = str(status or "DRAFT").strip().upper()
    if status not in ASSESSMENT_STATUSES:
        raise GradingError("INVALID_ASSESSMENT",
                           f"status must be one of {list(ASSESSMENT_STATUSES)}.",
                           status_code=422)
    boundaries: dict[str, float] = {}
    if grade_boundaries:
        if not isinstance(grade_boundaries, dict):
            raise GradingError("INVALID_ASSESSMENT",
                               "grade_boundaries must be an object.",
                               status_code=422)
        for label, value in grade_boundaries.items():
            numeric = _num(value)
            if numeric is None or not 0 <= numeric <= 100:
                raise GradingError(
                    "INVALID_ASSESSMENT",
                    f"grade boundary '{label}' must be a percentage 0–100.",
                    status_code=422,
                )
            boundaries[str(label).strip()[:8]] = round(numeric, 2)
    if not isinstance(questions, list) or not questions:
        raise GradingError("INVALID_ASSESSMENT",
                           "at least one question is required.",
                           status_code=422)
    normalised: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw in questions:
        question = normalise_question(raw, track)
        if question["question_no"] in seen:
            raise GradingError(
                "DUPLICATE_QUESTION_NO",
                f"question_no {question['question_no']} appears more than once.",
                status_code=422,
            )
        seen.add(question["question_no"])
        question["language"] = str(raw.get("language") or language).lower() \
            if str(raw.get("language") or language).lower() in {"en", "ar", "fr", "hi"} \
            else language
        normalised.append(question)
    normalised.sort(key=lambda q: q["question_no"])
    total_marks = round(sum(q["max_marks"] for q in normalised), 2)

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grading_assessments
                    (school_id, title, subject, grade_level, curriculum_track,
                     language, total_marks, rubric_code, grade_boundaries,
                     status, created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING assessment_id
                """,
                (school_id, title, subject, grade_level, track, language,
                 total_marks, (str(rubric_code)[:64] if rubric_code else None),
                 _json(boundaries), status, str(created_by or "unknown")[:128]),
            )
            assessment_id = int(cur.fetchone()[0])
            for question in normalised:
                cur.execute(
                    """
                    INSERT INTO grading_questions
                        (school_id, assessment_id, question_no, question_type,
                         prompt, max_marks, answer_key, rubric,
                         cognitive_dimension, language, media_required)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (school_id, assessment_id, question["question_no"],
                     question["question_type"], question["prompt"],
                     question["max_marks"], _json(question["answer_key"]),
                     _json(question["rubric"]), question["cognitive_dimension"],
                     question["language"], question["media_required"]),
                )
        conn.commit()
    finally:
        conn.close()

    _audit("ASSESSMENT_CREATED", "CREATED", str(created_by or school_id),
           school_id, {
               "assessment_id": assessment_id,
               "question_count": len(normalised),
               "total_marks": total_marks,
               "curriculum_track": track,
           })
    assessment = get_assessment(school_id, assessment_id)
    assert assessment is not None
    return assessment


@school_scoped
def get_assessment(school_id: str, assessment_id: int, *,
                   caller_scope: Optional[CallerScope] = None
                   ) -> Optional[dict[str, Any]]:
    assessment = _fetch_one(
        "SELECT * FROM grading_assessments WHERE school_id=%s AND assessment_id=%s",
        (school_id, assessment_id),
    )
    if assessment is None:
        return None
    # Step 0 §3.2: a class-scoped caller sees an assessment only for an
    # assigned grade (or one they created themselves).  Returning None
    # keeps the handler's plain 404 — no cross-class existence leak.
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None and int(assessment["grade_level"]) not in allowed \
            and str(assessment.get("created_by") or "") != caller_scope.person_id:
        return None
    questions = _fetch(
        "SELECT * FROM grading_questions WHERE school_id=%s AND assessment_id=%s "
        "ORDER BY question_no",
        (school_id, assessment_id),
    )
    return _jsonable({**assessment,
                      "questions": questions,
                      "question_count": len(questions)})


@school_scoped
def list_assessments(school_id: str, *, subject: Optional[str] = None,
                     status: Optional[str] = None,
                     limit: int = 100,
                     caller_scope: Optional[CallerScope] = None
                     ) -> list[dict[str, Any]]:
    clauses = ["a.school_id = %s"]
    params: list[Any] = [school_id]
    # Step 0 §3.2: filter the catalogue to the caller's assigned grades
    # (assessments the caller created stay visible to them).  Student rows
    # reach callers only through the separately scoped submission lists.
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None:
        assert caller_scope is not None
        clauses.append("(a.grade_level = ANY(%s) OR a.created_by = %s)")
        params.append(sorted(allowed))
        params.append(caller_scope.person_id)
    if subject:
        clauses.append("a.subject ILIKE %s")
        params.append(f"%{subject.strip()}%")
    if status:
        clauses.append("a.status = %s")
        params.append(str(status).strip().upper())
    params.append(max(1, min(int(limit), 500)))
    rows = _fetch(
        """
        SELECT a.*,
               (SELECT COUNT(*) FROM grading_questions q
                 WHERE q.assessment_id=a.assessment_id) AS question_count,
               (SELECT COUNT(*) FROM grading_submissions s
                 WHERE s.assessment_id=a.assessment_id) AS submission_count
          FROM grading_assessments a
         WHERE """ + " AND ".join(clauses) + """
         ORDER BY a.created_at DESC, a.assessment_id DESC
         LIMIT %s
        """,
        params,
    )
    return _jsonable(rows)


# ---------------------------------------------------------------------------
# C3 — Submission ingestion
# ---------------------------------------------------------------------------

_VALID_SOURCES = {"manual", "csv", "sis", "alef", "arabits", "other"}


@school_scoped
def _require_assessment(school_id: str, assessment_id: int) -> dict[str, Any]:
    assessment = get_assessment(school_id, assessment_id)
    if assessment is None:
        raise GradingError("ASSESSMENT_NOT_FOUND",
                           f"Assessment {assessment_id} not found in this school.",
                           status_code=404)
    return assessment


@school_scoped
def _require_student(school_id: str, student_id: int) -> dict[str, Any]:
    row = _fetch_one("SELECT * FROM students WHERE student_id=%s", (student_id,))
    if row is None:
        raise GradingError("STUDENT_NOT_FOUND",
                           f"Student {student_id} not found.", status_code=404)
    if str(row.get("school_id") or "default") != school_id:
        raise GradingError("CROSS_SCHOOL_DENIED",
                           "Student belongs to another school.", status_code=403)
    return _jsonable(row)


def _scan_triage_for(answer: dict[str, Any], language: str,
                     school_id: str = "") -> dict[str, Any]:
    metadata = answer.get("scan_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    metadata.setdefault("arabic_script_flag", language == "ar")
    for key in ("crossed_out_ratio", "margin_overflow", "contrast_score",
                "multi_handwriting_detected", "diacritics_stripped",
                "page_count"):
        if key in answer and key not in metadata:
            metadata[key] = answer[key]
    return scan_triage.evaluate_handwritten_scan(
        metadata, school_id=school_id or None)


@school_scoped
def ingest_submission(school_id: str, assessment_id: int, *, student_id: int,
                      external_submission_id: Optional[str] = None,
                      source_system: str = "manual",
                      answers: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Ingest one student's typed / scan / CSV-row submission.

    Unknown question numbers and duplicate answers are rejected. Missing
    answers become blank rows. A scan without a transcript enters the manual
    transcription queue and is never given an invented mark.
    """
    assessment = _require_assessment(school_id, assessment_id)
    if assessment["status"] not in {"ACTIVE", "DRAFT"}:
        raise GradingError("ASSESSMENT_NOT_ACTIVE",
                           "Submissions are accepted only for ACTIVE or DRAFT assessments.",
                           status_code=409)
    student = _require_student(school_id, student_id)
    source = str(source_system or "manual").strip().lower()
    if source not in _VALID_SOURCES:
        raise GradingError("INVALID_SOURCE",
                           f"source_system must be one of {sorted(_VALID_SOURCES)}.",
                           status_code=422)
    external_id = (str(external_submission_id).strip()[:128]
                   if external_submission_id not in (None, "") else None)
    if external_id:
        existing = _fetch_one(
            "SELECT submission_id FROM grading_submissions "
            "WHERE school_id=%s AND assessment_id=%s AND external_submission_id=%s",
            (school_id, assessment_id, external_id),
        )
        if existing:
            submission = get_submission(school_id, int(existing["submission_id"]))
            assert submission is not None
            return {**submission, "idempotent": True}

    if answers is None:
        answers = []
    if not isinstance(answers, list):
        raise GradingError("INVALID_ANSWERS", "answers must be a list.",
                           status_code=422)
    if len(answers) > thresholds()["max_answers"]:
        raise GradingError("TOO_MANY_ANSWERS",
                           "answers exceeds MSOE_GRADING_MAX_ANSWERS.",
                           status_code=422)

    questions = {q["question_no"]: q for q in assessment["questions"]}
    provided: dict[int, dict[str, Any]] = {}
    for raw in answers:
        if not isinstance(raw, dict):
            raise GradingError("INVALID_ANSWERS",
                               "Each answer must be an object.", status_code=422)
        try:
            question_no = int(raw.get("question_no"))
        except (TypeError, ValueError):
            raise GradingError("INVALID_ANSWERS",
                               "answer.question_no must be an integer.",
                               status_code=422)
        if question_no not in questions:
            raise GradingError(
                "UNKNOWN_QUESTION",
                f"question_no {question_no} is not part of assessment {assessment_id}.",
                status_code=422,
            )
        if question_no in provided:
            raise GradingError("DUPLICATE_ANSWER",
                               f"answer for question_no {question_no} appears twice.",
                               status_code=422)
        provided[question_no] = raw

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grading_submissions
                    (school_id, assessment_id, student_id,
                     external_submission_id, source_system, status, max_score)
                VALUES (%s,%s,%s,%s,%s,'RECEIVED',%s)
                RETURNING submission_id
                """,
                (school_id, assessment_id, student_id, external_id, source,
                 assessment["total_marks"]),
            )
            submission_id = int(cur.fetchone()[0])
            for question_no, question in sorted(questions.items()):
                raw = provided.get(question_no) or {}
                response_text = raw.get("response_text")
                response_text = (str(response_text) if response_text is not None
                                 else None)
                media_ref = raw.get("response_media_ref") or raw.get("media_ref")
                media_ref = str(media_ref) if media_ref not in (None, "") else None
                ocr_text = raw.get("ocr_text")
                ocr_text = str(ocr_text) if ocr_text not in (None, "") else None
                ocr_confidence = _num(raw.get("ocr_confidence"))
                reasons: list[str] = []
                if media_ref:
                    triage = _scan_triage_for(raw, question["language"], school_id)
                    if ocr_confidence is None:
                        ocr_confidence = _num(triage.get("estimated_grade_confidence"))
                    if triage.get("manual_review_required"):
                        reasons.append(REVIEW_SCAN_MANUAL)
                    if not ocr_text:
                        reasons.append(REVIEW_NO_TRANSCRIPT)
                    if question["language"] == "ar" and (ocr_confidence or 0) < 0.80:
                        reasons.append(REVIEW_ARABIC)
                cur.execute(
                    """
                    INSERT INTO grading_answers
                        (school_id, submission_id, question_id, response_text,
                         response_media_ref, ocr_text, ocr_confidence, max_score,
                         requires_human_review, review_reasons)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (school_id, submission_id, question["question_id"],
                     response_text, media_ref, ocr_text, ocr_confidence,
                     question["max_marks"], bool(reasons), _json(reasons)),
                )
        conn.commit()
    finally:
        conn.close()

    _audit("SUBMISSION_INGESTED", "RECEIVED", student.get("source_student_id")
           or f"student:{student_id}", school_id, {
               "assessment_id": assessment_id,
               "submission_id": submission_id,
               "answer_count": len(questions),
               "source_system": source,
               "scan_answers": sum(
                   1 for q in questions.values()
                   if (provided.get(q["question_no"]) or {}).get("response_media_ref")
                   or (provided.get(q["question_no"]) or {}).get("media_ref")),
           })
    try:
        from alan import events as alan_events
        alan_events.emit_event(
            school_id=str(school_id)[:64],
            source="grading",
            event_type="grading.submission.received",
            external_id=f"grading:{int(submission_id)}",
            payload={
                "assessment_id": int(assessment_id),
                "submission_id": int(submission_id),
                "answer_count": len(questions),
                "source_system": str(source)[:32],
            },
        )
    except Exception:
        # Ingestion is committed; proactive capture is best-effort.
        pass
    submission = get_submission(school_id, submission_id)
    assert submission is not None
    return {**submission, "idempotent": False}


@school_scoped
def import_csv(school_id: str, assessment_id: int, csv_text: str, *,
               actor: str) -> dict[str, Any]:
    """Group long-form CSV rows into submissions and ingest each one."""
    assessment = _require_assessment(school_id, assessment_id)
    text = str(csv_text or "").strip()
    if not text:
        raise GradingError("CSV_INVALID", "CSV payload is empty.", status_code=422)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise GradingError("CSV_INVALID", "CSV has no header row.", status_code=422)
    headers = {str(name).strip().lower(): name for name in reader.fieldnames}
    if "question_no" not in headers:
        raise GradingError("CSV_INVALID",
                           "CSV requires a question_no column.", status_code=422)
    if not ({"student_id", "source_student_id"} & set(headers)):
        raise GradingError(
            "CSV_INVALID",
            "CSV requires student_id or source_student_id.", status_code=422,
        )
    if "response_text" not in headers and "media_ref" not in headers:
        raise GradingError("CSV_INVALID",
                           "CSV requires response_text or media_ref.",
                           status_code=422)

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []
    for line_no, raw in enumerate(reader, start=2):
        row = {str(k).strip().lower(): v for k, v in raw.items()}
        student_key = str(row.get("student_id") or row.get("source_student_id")
                          or "").strip()
        if not student_key:
            rejected.append({"line": line_no, "error": "missing student identifier"})
            continue
        external_id = str(row.get("external_submission_id") or "").strip()
        key = (student_key, external_id)
        group = groups.setdefault(key, {
            "student_key": student_key,
            "external_submission_id": external_id or None,
            "answers": [],
            "lines": [],
        })
        try:
            question_no = int(str(row.get("question_no") or "").strip())
        except (TypeError, ValueError):
            rejected.append({"line": line_no, "error": "question_no is not an integer"})
            continue
        answer: dict[str, Any] = {
            "question_no": question_no,
            "response_text": row.get("response_text"),
            "response_media_ref": row.get("media_ref") or None,
            "ocr_text": row.get("ocr_text") or None,
        }
        for key_name in ("ocr_confidence", "crossed_out_ratio", "margin_overflow",
                         "contrast_score"):
            if row.get(key_name) not in (None, ""):
                numeric = _num(row.get(key_name))
                if numeric is not None:
                    answer[key_name] = numeric
        group["answers"].append(answer)
        group["lines"].append(line_no)

    imported: list[dict[str, Any]] = []
    for group in groups.values():
        student_key = group["student_key"]
        student = _fetch_one(
            "SELECT student_id FROM students WHERE school_id=%s AND "
            "(source_student_id=%s OR student_id::text=%s)",
            (school_id, student_key, student_key),
        )
        if student is None:
            rejected.append({
                "line": group["lines"][0],
                "error": f"student '{student_key}' not found in this school",
            })
            continue
        try:
            submission = ingest_submission(
                school_id, assessment_id,
                student_id=int(student["student_id"]),
                external_submission_id=group["external_submission_id"],
                source_system="csv",
                answers=group["answers"],
            )
            imported.append(submission)
        except GradingError as exc:
            rejected.append({"line": group["lines"][0], "error": exc.message,
                             "code": exc.code})
    _audit("SUBMISSIONS_IMPORTED", "IMPORTED", actor, school_id, {
        "assessment_id": assessment_id,
        "submission_count": len(imported),
        "rejected_count": len(rejected),
    })
    return {
        "status": "OK" if not rejected else "PARTIAL",
        "school_id": school_id,
        "assessment_id": assessment_id,
        "imported": len(imported),
        "idempotent": sum(1 for s in imported if s.get("idempotent")),
        "rejected": rejected,
        "submissions": imported,
        "assessment_title": assessment["title"],
    }


@school_scoped
def get_submission(school_id: str, submission_id: int, *,
                   caller_scope: Optional[CallerScope] = None
                   ) -> Optional[dict[str, Any]]:
    submission = _fetch_one(
        "SELECT * FROM grading_submissions WHERE school_id=%s AND submission_id=%s",
        (school_id, submission_id),
    )
    if submission is None:
        return None
    # Step 0 §3.2 detail: out-of-scope reads are a typed 404 (audited, no
    # student detail echoed) — the same shape as a cross-school miss.
    _enforce_submission_class_scope(
        school_id, submission_id, caller_scope, status_code=404, verb="shown")
    answers = _fetch(
        """
        SELECT a.*, q.question_no, q.question_type, q.prompt, q.answer_key,
               q.rubric, q.cognitive_dimension, q.language AS question_language
          FROM grading_answers a
          JOIN grading_questions q ON q.question_id=a.question_id
         WHERE a.school_id=%s AND a.submission_id=%s
         ORDER BY q.question_no
        """,
        (school_id, submission_id),
    )
    reviews = _fetch(
        "SELECT * FROM grading_reviews WHERE school_id=%s AND submission_id=%s "
        "ORDER BY created_at DESC, review_id DESC",
        (school_id, submission_id),
    )
    runs = _fetch(
        "SELECT run_id, status, engine, model, llm_calls, latency_ms, "
        "evidence_hash, error_detail, started_at, ended_at "
        "FROM grading_runs WHERE school_id=%s AND submission_id=%s "
        "ORDER BY started_at DESC, run_id DESC",
        (school_id, submission_id),
    )
    ref = candidate_ref(school_id, int(submission["student_id"]))
    for answer in answers:
        answer["candidate_ref"] = ref
    grade_row = _fetch_one(
        "SELECT submission_id, source_system, raw_score, max_score, "
        "anomaly_status, created_at FROM grade_submissions "
        "WHERE school_id=%s AND grading_submission_id=%s",
        (school_id, submission_id),
    )
    return _jsonable({**submission, "answers": answers, "reviews": reviews,
                      "runs": runs, "candidate_ref": ref,
                      "grade_submission": grade_row})


@school_scoped
def list_submissions(school_id: str, *, assessment_id: Optional[int] = None,
                     status: Optional[str] = None,
                     limit: int = 100,
                     caller_scope: Optional[CallerScope] = None
                     ) -> list[dict[str, Any]]:
    clauses = ["s.school_id = %s"]
    params: list[Any] = [school_id]
    if assessment_id is not None:
        clauses.append("s.assessment_id = %s")
        params.append(int(assessment_id))
    if status:
        clauses.append("s.status = %s")
        params.append(str(status).strip().upper())
    # Step 0 §3.2 list: a class-scoped caller sees only submissions whose
    # student's grade cohort is assigned to them (empty set = no rows).
    join_students = ""
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None:
        join_students = ("JOIN students st ON st.student_id=s.student_id")
        clauses.append("st.grade_level = ANY(%s)")
        params.append(sorted(allowed))
    params.append(max(1, min(int(limit), 500)))
    rows = _fetch(
        """
        SELECT s.*, a.title AS assessment_title, a.subject, a.grade_level
          FROM grading_submissions s
          JOIN grading_assessments a ON a.assessment_id=s.assessment_id
          """ + join_students + """
         WHERE """ + " AND ".join(clauses) + """
         ORDER BY s.created_at DESC, s.submission_id DESC
         LIMIT %s
        """,
        params,
    )
    return _jsonable(rows)


# ---------------------------------------------------------------------------
# C4 — Grading engine
# ---------------------------------------------------------------------------

def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _grade_blank(max_marks: float) -> dict[str, Any]:
    return {
        "score": 0.0,
        "confidence": 1.0,
        "engine": "deterministic_blank",
        "requires_human_review": True,
        "review_reasons": [REVIEW_BLANK],
        "evidence": [{
            "criterion_id": "BLANK",
            "criterion": "Answer present",
            "awarded": 0.0,
            "max_marks": max_marks,
            "matched_evidence": [],
            "rationale": "No response supplied.",
        }],
    }


def _option_index(value: Any, options: list[Any]) -> Optional[int]:
    """Resolve an option letter/text/index to a stable option index."""
    target = _normalise_option(value)
    if not target:
        return None
    for index, option in enumerate(options):
        candidates = {
            _normalise_option(option),
            _normalise_option(_MCQ_LETTERS[index] if index < 26 else index + 1),
            _normalise_option(index),
            _normalise_option(index + 1),
        }
        if isinstance(option, dict):
            candidates |= {
                _normalise_option(option.get(key))
                for key in ("value", "label", "text", "id")
                if option.get(key) is not None
            }
        if target in candidates:
            return index
    return None


def _grade_mcq(question: dict[str, Any], response: str) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    options = key.get("options") or []
    correct = key.get("correct")
    selected_index = _option_index(response, options)
    expected_index = _option_index(correct, options)
    if expected_index is None:
        matched = _normalise_option(response) == _normalise_option(correct)
    else:
        matched = selected_index == expected_index
    max_marks = float(question["max_marks"])
    score = max_marks if matched else 0.0
    return {
        "score": score,
        "confidence": 1.0,
        "engine": ENGINE_MCQ,
        "requires_human_review": False,
        "review_reasons": [],
        "evidence": [{
            "criterion_id": "MCQ",
            "criterion": "Selected option matches the answer key",
            "awarded": round(score, 2),
            "max_marks": round(max_marks, 2),
            "matched_evidence": [str(correct)],
            "rationale": ("Selected option is correct." if matched
                          else "Selected option does not match the answer key."),
        }],
    }


def _grade_multi_select(question: dict[str, Any], response: str) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    correct = [_normalise_option(v) for v in (key.get("correct") or [])]
    tokens = [t for t in re.split(r"[,;|/\s]+", str(response or "")) if t]
    selected = {_normalise_option(t) for t in tokens}
    correct_set = set(correct)
    hits = len(correct_set & selected)
    false_positives = len(selected - correct_set)
    max_marks = float(question["max_marks"])
    exact = selected == correct_set and bool(selected)
    if exact:
        score = max_marks
        confidence = 1.0
        reasons: list[str] = []
        rationale = "Selected set exactly matches the answer key."
    else:
        credit = max(0, hits - false_positives)
        score = round(max_marks * credit / max(1, len(correct_set)), 2)
        confidence = 0.95
        reasons = [REVIEW_PARTIAL] if credit > 0 else []
        rationale = (f"{hits} correct selection(s), {false_positives} "
                     f"incorrect selection(s); partial credit applied.")
    return {
        "score": _clamp(score, 0.0, max_marks),
        "confidence": confidence,
        "engine": ENGINE_MULTI,
        "requires_human_review": bool(reasons),
        "review_reasons": reasons,
        "evidence": [{
            "criterion_id": "MULTI_SELECT",
            "criterion": "Selected options match the answer key",
            "awarded": round(_clamp(score, 0.0, max_marks), 2),
            "max_marks": round(max_marks, 2),
            "matched_evidence": sorted(correct_set & selected),
            "rationale": rationale,
        }],
    }


def _grade_numeric(question: dict[str, Any], response: str) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    expected = _num(key.get("value"))
    tolerance = abs(_num(key.get("tolerance"), 0.0) or 0.0)
    actual = _extract_number(response)
    max_marks = float(question["max_marks"])
    if actual is None:
        return {
            "score": 0.0,
            "confidence": 0.5,
            "engine": ENGINE_NUMERIC,
            "requires_human_review": True,
            "review_reasons": [REVIEW_LOW_CONFIDENCE],
            "evidence": [{
                "criterion_id": "NUMERIC",
                "criterion": "Final value within tolerance",
                "awarded": 0.0,
                "max_marks": round(max_marks, 2),
                "matched_evidence": [],
                "rationale": "Could not parse a numeric value from the response.",
            }],
        }
    matched = expected is not None and abs(float(actual) - float(expected)) <= tolerance + 1e-9
    score = max_marks if matched else 0.0
    return {
        "score": score,
        "confidence": 1.0,
        "engine": ENGINE_NUMERIC,
        "requires_human_review": False,
        "review_reasons": [],
        "evidence": [{
            "criterion_id": "NUMERIC",
            "criterion": "Final value within tolerance",
            "awarded": round(score, 2),
            "max_marks": round(max_marks, 2),
            "matched_evidence": [str(actual)],
            "rationale": (f"Value {actual:g} is within {tolerance:g} of "
                          f"{expected:g}." if matched else
                          f"Value {actual:g} is outside {tolerance:g} of {expected:g}."),
        }],
    }


def _keyword_evaluation(question: dict[str, Any], response: str) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    terms = [str(t).strip().lower() for t in (key.get("accepted") or []) if str(t).strip()]
    if not terms:
        terms = rubric_engine._keywords(
            f"{question.get('prompt') or ''} "
            f"{json.dumps(question.get('rubric') or {}, default=str)}"
        )
    lower = _normalise_text(response)
    hits = [term for term in terms if _normalise_text(term) and _normalise_text(term) in lower]
    required = max(1, min(4, len(terms))) if terms else 1
    coverage = min(1.0, len(hits) / required) if terms else (1.0 if lower else 0.0)
    max_marks = float(question["max_marks"])
    score = round(max_marks * coverage, 2)
    confidence = round(min(0.75, 0.45 + 0.05 * len(hits)), 2) if lower else 0.2
    return {
        "score": _clamp(score, 0.0, max_marks),
        "confidence": confidence,
        "engine": ENGINE_KEYWORD,
        "requires_human_review": True,
        "review_reasons": [REVIEW_LOW_CONFIDENCE],
        "evidence": [{
            "criterion_id": "KEYWORD",
            "criterion": "Accepted alternative / keyword coverage",
            "awarded": round(_clamp(score, 0.0, max_marks), 2),
            "max_marks": round(max_marks, 2),
            "matched_evidence": hits[:8],
            "rationale": (f"Matched {len(hits)}/{len(terms) or 1} accepted term(s); "
                          "keyword fallback requires human review."),
        }],
    }


def _grade_short_answer(question: dict[str, Any], response: str, *,
                        run_state: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    accepted = [a for a in (key.get("accepted") or []) if str(a).strip()]
    normalised = _normalise_text(response)
    for value in accepted:
        if normalised and normalised == _normalise_text(value):
            max_marks = float(question["max_marks"])
            return {
                "score": max_marks,
                "confidence": 1.0,
                "engine": ENGINE_SHORT,
                "requires_human_review": False,
                "review_reasons": [],
                "evidence": [{
                    "criterion_id": "SHORT_ANSWER",
                    "criterion": "Matches an accepted answer",
                    "awarded": round(max_marks, 2),
                    "max_marks": round(max_marks, 2),
                    "matched_evidence": [str(value)],
                    "rationale": "Exact accepted alternative (case/punctuation normalised).",
                }],
            }
    if question.get("rubric"):
        return _rubric_evaluation(question, response, run_state=run_state)
    if accepted:
        result = _keyword_evaluation(question, response)
        result["evidence"][0]["criterion"] = "Accepted-answer keyword coverage"
        result["review_reasons"] = _unique_reasons(
            [*result["review_reasons"], REVIEW_LOW_CONFIDENCE])
        return result
    return _grade_blank(float(question["max_marks"]))


def _evidence_from_rubric(evaluation: dict[str, Any]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for item in evaluation.get("criteria_results") or []:
        evidence.append({
            "criterion_id": item.get("criterion_id"),
            "criterion": item.get("title") or item.get("criterion"),
            "awarded": _num(item.get("earned_marks"), 0.0),
            "max_marks": _num(item.get("max_marks"), 0.0),
            "matched_evidence": item.get("matched_evidence") or [],
            "rationale": item.get("rationale") or "",
            "cognitive_dimension": item.get("cognitive_dimension"),
        })
    return evidence


def _rubric_evaluation(question: dict[str, Any], response: str,
                       *, run_state: Optional[dict[str, Any]] = None,
                       allow_model: bool = True) -> dict[str, Any]:
    rubric = question.get("rubric") or {}
    if not rubric.get("criteria"):
        raise GradingError(
            "RUBRIC_REQUIRED",
            f"Question {question.get('question_no')} has no rubric to grade against.",
            status_code=409,
        )
    language = str(question.get("question_language")
                   or question.get("language") or "en")
    tenant = str(question.get("school_id") or "")[:64]
    redacted_payload = pii_guard.redact_for_model(
        response, str(question.get("school_id") or "default"))
    redacted = redacted_payload["sanitized_text"]
    pii_hits = redacted_payload["redaction_count"]
    permitted = allow_model
    if run_state is not None:
        permitted = bool(allow_model and run_state.get("llm_left", 0) > 0)
        run_state["rubric_calls"] = run_state.get("rubric_calls", 0) + 1
        run_state["llm_left"] = max(0, run_state.get("llm_left", 0) - 1)
    evaluation = rubric_engine.evaluate_against_rubric(
        redacted, rubric, language=language, allow_model=permitted,
        school_id=tenant or None)
    max_marks = float(question["max_marks"])
    score = _num(evaluation.get("total_score"), 0.0) or 0.0
    confidence = round(min(0.95, _num(evaluation.get("confidence"), 0.5) or 0.5), 2)
    engine = str(evaluation.get("engine") or ENGINE_RUBRIC)
    reasons: list[str] = []
    if confidence < thresholds()["review_confidence"]:
        reasons.append(REVIEW_LOW_CONFIDENCE)
    if engine == "deterministic_keyword_match":
        reasons.append(REVIEW_DETERMINISTIC)
    if language == "ar" and confidence < 0.80:
        reasons.append(REVIEW_ARABIC)
    if not str(redacted).strip():
        reasons.append(REVIEW_BLANK)
    return {
        "score": _clamp(round(score, 2), 0.0, max_marks),
        "confidence": confidence,
        "engine": engine,
        # A high-confidence model answer may proceed to the publish gate; a
        # deterministic fallback, low confidence, Arabic OCR risk or blank
        # response must be moderated at the answer level.
        "requires_human_review": bool(reasons),
        "review_reasons": _unique_reasons(reasons),
        "evidence": _evidence_from_rubric(evaluation),
        "pii_redactions": pii_hits,
        "summary": evaluation.get("summary"),
        "curriculum_track": evaluation.get("curriculum_track"),
    }


def _grade_math_working(question: dict[str, Any], response: str,
                        *, run_state: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    key = question.get("answer_key") or {}
    expected = _num(key.get("value"))
    tolerance = abs(_num(key.get("tolerance"), 0.0) or 0.0)
    actual = _extract_number(response)
    max_marks = float(question["max_marks"])
    if expected is not None and actual is not None \
            and abs(actual - expected) <= tolerance + 1e-9:
        return {
            "score": max_marks,
            "confidence": 1.0,
            "engine": ENGINE_NUMERIC,
            "requires_human_review": False,
            "review_reasons": [],
            "evidence": [{
                "criterion_id": "FINAL_VALUE",
                "criterion": "Final numeric value",
                "awarded": round(max_marks, 2),
                "max_marks": round(max_marks, 2),
                "matched_evidence": [str(actual)],
                "rationale": f"Final value {actual:g} matches the answer key.",
            }],
        }
    result = _rubric_evaluation(question, response, run_state=run_state)
    result["review_reasons"] = _unique_reasons(
        [*result["review_reasons"], REVIEW_LOW_CONFIDENCE])
    result["requires_human_review"] = True
    result.setdefault("evidence", []).insert(0, {
        "criterion_id": "FINAL_VALUE",
        "criterion": "Final numeric value",
        "awarded": 0.0,
        "max_marks": round(max_marks, 2),
        "matched_evidence": [str(actual)] if actual is not None else [],
        "rationale": "No exact final value; method rubric applied and review required.",
    })
    return result


def _grade_scan_or_upload(question: dict[str, Any], answer: dict[str, Any],
                          *, run_state: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    max_marks = float(question["max_marks"])
    media_ref = answer.get("response_media_ref")
    ocr_text = answer.get("ocr_text")
    reasons = list(answer.get("review_reasons") or [])
    ocr_confidence = _num(answer.get("ocr_confidence"))
    if media_ref and (
        _blank(ocr_text)
        or REVIEW_SCAN_MANUAL in reasons
        or REVIEW_NO_TRANSCRIPT in reasons
    ):
        return {
            "score": None,
            "confidence": ocr_confidence,
            "engine": ENGINE_MANUAL,
            "requires_human_review": True,
            "review_reasons": _unique_reasons(
                [*reasons, REVIEW_SCAN_MANUAL, REVIEW_NO_TRANSCRIPT]),
            "evidence": [{
                "criterion_id": "TRANSCRIPTION",
                "criterion": "Human transcription present",
                "awarded": None,
                "max_marks": round(max_marks, 2),
                "matched_evidence": [],
                "rationale": ("Scan triage requires a human transcript; no mark "
                              "is invented."),
            }],
        }
    response = ocr_text if ocr_text else answer.get("response_text")
    if _blank(response):
        return _grade_blank(max_marks)
    if not question.get("rubric"):
        return {
            "score": None,
            "confidence": ocr_confidence,
            "engine": ENGINE_MANUAL,
            "requires_human_review": True,
            "review_reasons": _unique_reasons(
                [*reasons, REVIEW_SCAN_MANUAL, REVIEW_TEACHER]),
            "evidence": [{
                "criterion_id": "TRANSCRIPTION",
                "criterion": "Manual transcription policy",
                "awarded": None,
                "max_marks": round(max_marks, 2),
                "matched_evidence": [],
                "rationale": "No rubric is attached; a teacher must score this answer.",
            }],
        }
    result = _rubric_evaluation(question, str(response), run_state=run_state)
    if question["language"] == "ar" and (ocr_confidence is None or ocr_confidence < 0.80):
        result["review_reasons"] = _unique_reasons(
            [*result["review_reasons"], REVIEW_ARABIC])
        result["requires_human_review"] = True
    if media_ref and ocr_confidence is not None:
        result["evidence"].insert(0, {
            "criterion_id": "OCR",
            "criterion": "Scan transcription confidence",
            "awarded": None,
            "max_marks": None,
            "matched_evidence": [],
            "rationale": f"OCR confidence {ocr_confidence:.2f}.",
        })
    return result


def _grade_answer(question: dict[str, Any], answer: dict[str, Any],
                  run_state: dict[str, Any]) -> dict[str, Any]:
    response = answer.get("response_text")
    if _blank(response) and _blank(answer.get("ocr_text")) \
            and not answer.get("response_media_ref"):
        result = _grade_blank(float(question["max_marks"]))
    elif question["question_type"] == "mcq":
        result = _grade_mcq(question, str(response or ""))
    elif question["question_type"] == "multi_select":
        result = _grade_multi_select(question, str(response or ""))
    elif question["question_type"] == "numeric":
        result = _grade_numeric(question, str(response or ""))
    elif question["question_type"] == "short_answer":
        result = _grade_short_answer(question, str(response or ""),
                                     run_state=run_state)
    elif question["question_type"] == "math_working":
        result = _grade_math_working(question, str(response or ""),
                                     run_state=run_state)
    elif question["question_type"] in {"structured", "essay", "file_upload"}:
        result = _grade_scan_or_upload(question, answer, run_state=run_state)
    else:  # pragma: no cover - the type CHECK and normaliser keep lockstep
        raise GradingError("UNSUPPORTED_QUESTION_TYPE",
                           f"Unsupported question type {question['question_type']}.")

    if result.get("engine") == "fast_json_model":
        run_state["model_calls"] += 1
    if result.get("engine") == "deterministic_keyword_match" \
            and REVIEW_DETERMINISTIC not in (result.get("review_reasons") or []):
        result.setdefault("review_reasons", []).append(REVIEW_DETERMINISTIC)
    if result.get("score") is not None:
        result["score"] = round(
            _clamp(float(result["score"]), 0.0, float(question["max_marks"])), 2)
    result.setdefault("review_reasons", [])
    result["review_reasons"] = _unique_reasons(result["review_reasons"])
    result["requires_human_review"] = bool(
        result.get("requires_human_review") or result["review_reasons"])
    result["evidence"] = _jsonable(result.get("evidence") or [])
    return result


@school_scoped
def _fetch_grading_context(school_id: str, submission_id: int) -> tuple[
        dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    submission = _fetch_one(
        "SELECT * FROM grading_submissions WHERE school_id=%s AND submission_id=%s",
        (school_id, submission_id),
    )
    if submission is None:
        raise GradingError("SUBMISSION_NOT_FOUND",
                           f"Submission {submission_id} not found in this school.",
                           status_code=404)
    assessment = get_assessment(school_id, int(submission["assessment_id"]))
    if assessment is None:
        raise GradingError("ASSESSMENT_NOT_FOUND",
                           "The submission's assessment is missing.", status_code=404)
    answers = _fetch(
        """
        SELECT a.*, q.question_no, q.question_type, q.prompt, q.max_marks,
               q.answer_key, q.rubric, q.cognitive_dimension,
               q.language AS question_language
          FROM grading_answers a
          JOIN grading_questions q ON q.question_id=a.question_id
         WHERE a.school_id=%s AND a.submission_id=%s
         ORDER BY q.question_no
        """,
        (school_id, submission_id),
    )
    return submission, assessment, answers


def _grade_boundary(percentage: Optional[float],
                    boundaries: dict[str, Any]) -> Optional[str]:
    if percentage is None or not boundaries:
        return None
    ordered = sorted(
        ((str(label), float(value)) for label, value in boundaries.items()
         if _num(value) is not None),
        key=lambda item: item[1],
        reverse=True,
    )
    for label, threshold in ordered:
        if percentage + 1e-9 >= threshold:
            return label
    return None


def _near_boundary(percentage: Optional[float], boundaries: dict[str, Any]) -> bool:
    if percentage is None or not boundaries:
        return False
    span = thresholds()["boundary_pct"]
    span = span * 100 if span <= 1 else span
    for value in boundaries.values():
        numeric = _num(value)
        if numeric is not None and abs(percentage - numeric) <= span + 1e-9:
            return True
    return False


@school_scoped
def _detect_anomalies(school_id: str, assessment_id: int, submission_id: int,
                      answers: list[dict[str, Any]],
                      percentage: Optional[float]) -> list[str]:
    anomalies: list[str] = []
    scored = [_num(a.get("score")) for a in answers]
    if answers and all((value or 0.0) <= 0.0 for value in scored):
        anomalies.append(ANOMALY_BLANK)
    if any(_num(a.get("ocr_confidence")) is not None
           and (_num(a.get("ocr_confidence")) or 0) < 0.80 for a in answers):
        anomalies.append(ANOMALY_ARABIC)
    if percentage is not None:
        history = _fetch(
            "SELECT percentage FROM grading_submissions "
            "WHERE school_id=%s AND assessment_id=%s AND submission_id<>%s "
            "AND percentage IS NOT NULL AND status IN "
            "('DRAFT','READY','NEEDS_REVIEW','PENDING_APPROVAL','PUBLISHED')",
            (school_id, assessment_id, submission_id),
        )
        values = [float(row["percentage"]) for row in history
                  if row.get("percentage") is not None]
        same = sum(1 for value in values if abs(value - percentage) < 0.005)
        if percentage < 100 and same >= 2:
            anomalies.append(ANOMALY_CAP)
        if len(values) >= 3:
            mean = statistics.fmean(values)
            stdev = statistics.pstdev(values)
            if stdev > 0 and abs(percentage - mean) > 2 * stdev:
                anomalies.append(ANOMALY_OUTLIER)
    return anomalies


def _evidence_hash(answers: list[dict[str, Any]]) -> str:
    canonical = [{
        "question_no": answer.get("question_no"),
        "score": answer.get("score"),
        "max_score": answer.get("max_score"),
        "confidence": answer.get("confidence"),
        "engine": answer.get("engine"),
        "review_reasons": answer.get("review_reasons") or [],
        "evidence": answer.get("evidence") or [],
    } for answer in answers]
    payload = json.dumps(canonical, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _weighted_confidence(answers: list[dict[str, Any]]) -> float:
    total_weight = 0.0
    total = 0.0
    for answer in answers:
        confidence = _num(answer.get("confidence"))
        if confidence is None or answer.get("score") is None:
            continue
        weight = max(0.01, _num(answer.get("max_score"), 0.0) or 0.0)
        total += confidence * weight
        total_weight += weight
    if total_weight <= 0:
        return 0.0
    return round(min(0.95, total / total_weight), 3)


@school_scoped
def grade_submission(school_id: str, submission_id: int, *, actor: str,
                     force: bool = False) -> dict[str, Any]:
    """Grade every answer, persist evidence and return the submission draft."""
    submission, assessment, answers = _fetch_grading_context(school_id, submission_id)
    status = str(submission["status"])
    if status == "PUBLISHED" and not force:
        raise GradingError("ALREADY_PUBLISHED",
                           "Submission is published; pass force=true to regrade.",
                           status_code=409)
    if status == "PENDING_APPROVAL" and not force:
        raise GradingError("PENDING_APPROVAL",
                           "Submission is awaiting approval; resolve it first.",
                           status_code=409)
    if status in {"DRAFT", "NEEDS_REVIEW", "READY"} and submission.get("graded_at") \
            and not force:
        existing = get_submission(school_id, submission_id)
        assert existing is not None
        return {**existing, "idempotent": True}
    if not answers:
        raise GradingError("NO_ANSWERS",
                           "Submission has no answer rows to grade.", status_code=409)

    config = thresholds()
    run_id = "RUN-" + uuid.uuid4().hex[:20]
    started = datetime.now(timezone.utc)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO grading_runs (run_id, school_id, submission_id, "
                "status, engine) VALUES (%s,%s,%s,'RUNNING','grading_engine')",
                (run_id, school_id, submission_id),
            )
            cur.execute(
                "UPDATE grading_submissions SET status='GRADING', updated_at=NOW() "
                "WHERE school_id=%s AND submission_id=%s",
                (school_id, submission_id),
            )
        conn.commit()
    finally:
        conn.close()

    run_state = {"llm_left": config["max_llm_calls"], "model_calls": 0,
                 "rubric_calls": 0}
    graded_answers: list[dict[str, Any]] = []
    try:
        questions = {q["question_no"]: q for q in assessment["questions"]}
        for answer in answers:
            question = questions.get(int(answer["question_no"]))
            if question is None:  # pragma: no cover - FK makes this unreachable
                raise GradingError("UNKNOWN_QUESTION",
                                   f"Answer references missing question "
                                   f"{answer['question_no']}.")
            question["question_language"] = answer.get("question_language")
            question["school_id"] = school_id
            result = _grade_answer(question, answer, run_state)
            graded_answers.append({
                **answer,
                "question_type": question["question_type"],
                "max_score": float(question["max_marks"]),
                **result,
            })

        total_score = round(sum(float(a["score"]) for a in graded_answers
                                if a.get("score") is not None), 2)
        max_score = round(sum(float(q["max_marks"])
                              for q in assessment["questions"]), 2)
        percentage = round(total_score / max_score * 100, 2) if max_score else 0.0
        boundaries = assessment.get("grade_boundaries") or {}
        boundary = _near_boundary(percentage, boundaries)
        reasons: list[str] = []
        for answer in graded_answers:
            reasons.extend(answer.get("review_reasons") or [])
        if boundary:
            reasons.append(REVIEW_BOUNDARY)
        anomalies = _detect_anomalies(
            school_id, int(assessment["assessment_id"]), submission_id,
            graded_answers, percentage,
        )
        if anomalies:
            reasons.append(REVIEW_ANOMALY)
        reasons = _unique_reasons(reasons)
        confidence = _weighted_confidence(graded_answers)
        requires_review = bool(
            any(a.get("requires_human_review") for a in graded_answers)
            or confidence < config["review_confidence"]
            or boundary
            or anomalies
        )
        evidence_hash = _evidence_hash(graded_answers)
        final_grade = _grade_boundary(percentage, boundaries)
        engine = next((a["engine"] for a in graded_answers
                       if a.get("engine") == "fast_json_model"),
                      graded_answers[0].get("engine") if graded_answers else None)
        new_status = "NEEDS_REVIEW" if requires_review else "DRAFT"

        conn = _connect()
        try:
            with conn.cursor() as cur:
                for answer in graded_answers:
                    cur.execute(
                        """
                        UPDATE grading_answers
                           SET score=%s, max_score=%s, confidence=%s,
                               requires_human_review=%s, review_reasons=%s,
                               evidence=%s, engine=%s, graded_at=NOW()
                         WHERE school_id=%s AND answer_id=%s
                        """,
                        (answer.get("score"), answer.get("max_score"),
                         answer.get("confidence"),
                         bool(answer.get("requires_human_review")),
                         _json(answer.get("review_reasons") or []),
                         _json(answer.get("evidence") or []),
                         answer.get("engine"), school_id, answer["answer_id"]),
                    )
                cur.execute(
                    """
                    UPDATE grading_submissions
                       SET status=%s, total_score=%s, max_score=%s, percentage=%s,
                           confidence=%s, final_grade=%s, engine=%s,
                           requires_human_review=%s, review_reasons=%s,
                           anomaly_reasons=%s, grading_run_id=%s,
                           evidence_hash=%s, graded_at=NOW(), updated_at=NOW()
                     WHERE school_id=%s AND submission_id=%s
                    """,
                    (new_status, total_score, max_score, percentage, confidence,
                     final_grade, engine, requires_review, _json(reasons),
                     _json(anomalies), run_id, evidence_hash, school_id,
                     submission_id),
                )
                latency_ms = int((datetime.now(timezone.utc) - started)
                                 .total_seconds() * 1000)
                cur.execute(
                    """
                    UPDATE grading_runs
                       SET status='COMPLETE', engine=%s, llm_calls=%s,
                           latency_ms=%s, evidence_hash=%s, ended_at=NOW()
                     WHERE run_id=%s
                    """,
                    (engine, run_state["model_calls"], latency_ms,
                     evidence_hash, run_id),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE grading_runs SET status='FAILED', error_detail=%s, "
                    "ended_at=NOW() WHERE run_id=%s",
                    (f"{type(exc).__name__}: {exc}"[:2000], run_id),
                )
                cur.execute(
                    "UPDATE grading_submissions SET status='NEEDS_REVIEW', "
                    "updated_at=NOW() WHERE school_id=%s AND submission_id=%s",
                    (school_id, submission_id),
                )
            conn.commit()
        finally:
            conn.close()
        raise

    _audit("GRADED", "DRAFT", actor, school_id, {
        "assessment_id": int(assessment["assessment_id"]),
        "submission_id": submission_id,
        "run_id": run_id,
        "engine": engine,
        "requires_human_review": requires_review,
        "answer_count": len(graded_answers),
        "review_reasons": reasons,
        "anomaly_reasons": anomalies,
    })
    result = get_submission(school_id, submission_id)
    assert result is not None
    return {**result, "idempotent": False, "run_id": run_id}


# ---------------------------------------------------------------------------
# C5 — Moderation and publication gate
# ---------------------------------------------------------------------------

@school_scoped
def _require_submission(school_id: str, submission_id: int) -> dict[str, Any]:
    submission = get_submission(school_id, submission_id)
    if submission is None:
        raise GradingError("SUBMISSION_NOT_FOUND",
                           f"Submission {submission_id} not found in this school.",
                           status_code=404)
    return submission


@school_scoped
def review_answer(school_id: str, submission_id: int, answer_id: int, *,
                  reviewer: str, decision: str, new_score: Optional[float] = None,
                  reason: str,
                  caller_scope: Optional[CallerScope] = None) -> dict[str, Any]:
    """Record a human ACCEPT / OVERRIDE / REJECT for one answer."""
    decision = str(decision or "").strip().upper()
    if decision not in REVIEW_DECISIONS:
        raise GradingError("INVALID_DECISION",
                           f"decision must be one of {list(REVIEW_DECISIONS)}.",
                           status_code=422)
    reason = str(reason or "").strip()
    if decision in {"OVERRIDE", "REJECT"} and not reason:
        raise GradingError("REASON_REQUIRED",
                           f"{decision} requires a non-empty reason.",
                           status_code=422)
    submission = _require_submission(school_id, submission_id)
    # Step 0 §3.2 review: class check before the answer is touched.
    _enforce_submission_class_scope(
        school_id, submission_id, caller_scope, status_code=403, verb="changed")
    if submission["status"] in {"PUBLISHED", "PENDING_APPROVAL"}:
        raise GradingError("SUBMISSION_LOCKED",
                           "Submission is published or awaiting approval.",
                           status_code=409)
    answer = next((a for a in submission["answers"]
                   if int(a["answer_id"]) == int(answer_id)), None)
    if answer is None:
        raise GradingError("ANSWER_NOT_FOUND",
                           f"Answer {answer_id} is not part of submission "
                           f"{submission_id}.", status_code=404)
    previous = _num(answer.get("score"))
    maximum = float(answer["max_score"])
    if decision == "ACCEPT":
        resolved_score = previous
        resolved_confidence = 1.0 if previous is not None else None
        requires_review = previous is None
        reasons: list[str] = [] if previous is not None else [REVIEW_TEACHER]
    elif decision == "OVERRIDE":
        if new_score is None:
            raise GradingError("SCORE_REQUIRED",
                               "OVERRIDE requires new_score.", status_code=422)
        resolved_score = round(_clamp(float(new_score), 0.0, maximum), 2)
        resolved_confidence = 1.0
        requires_review = False
        reasons = []
    else:  # REJECT
        resolved_score = None
        resolved_confidence = None
        requires_review = True
        reasons = [REVIEW_TEACHER]

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grading_reviews
                    (school_id, submission_id, answer_id, reviewer, decision,
                     previous_score, new_score, reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (school_id, submission_id, answer_id, str(reviewer)[:128],
                 decision, previous, resolved_score, reason or
                 f"{decision} recorded by moderator."),
            )
            cur.execute(
                "UPDATE grading_answers SET score=%s, confidence=%s, "
                "requires_human_review=%s, review_reasons=%s, graded_at=NOW() "
                "WHERE school_id=%s AND answer_id=%s",
                (resolved_score, resolved_confidence, requires_review,
                 _json(reasons), school_id, answer_id),
            )
        conn.commit()
    finally:
        conn.close()
    recomputed = recompute_submission(school_id, submission_id)
    _audit("ANSWER_REVIEWED", decision, reviewer, school_id, {
        "assessment_id": int(submission["assessment_id"]),
        "submission_id": submission_id,
        "answer_id": answer_id,
        "decision": decision,
        "previous_score": previous,
        "new_score": resolved_score,
    })
    return recomputed


@school_scoped
def recompute_submission(school_id: str, submission_id: int) -> dict[str, Any]:
    """Recalculate totals/status from the answer rows after moderation."""
    submission = _fetch_one(
        "SELECT * FROM grading_submissions WHERE school_id=%s AND submission_id=%s",
        (school_id, submission_id),
    )
    if submission is None:
        raise GradingError("SUBMISSION_NOT_FOUND",
                           f"Submission {submission_id} not found in this school.",
                           status_code=404)
    if str(submission["status"]) in {"PUBLISHED", "PENDING_APPROVAL"}:
        current = get_submission(school_id, submission_id)
        assert current is not None
        return current
    assessment = get_assessment(school_id, int(submission["assessment_id"]))
    if assessment is None:
        raise GradingError("ASSESSMENT_NOT_FOUND",
                           "The submission's assessment is missing.", status_code=404)
    answers = _fetch(
        "SELECT * FROM grading_answers WHERE school_id=%s AND submission_id=%s "
        "ORDER BY answer_id",
        (school_id, submission_id),
    )
    unresolved = [
        answer for answer in answers
        if answer.get("score") is None or answer.get("requires_human_review")
    ]
    total_score = round(sum(float(a["score"]) for a in answers
                            if a.get("score") is not None), 2)
    max_score = round(sum(float(a["max_score"]) for a in answers), 2)
    percentage = round(total_score / max_score * 100, 2) if max_score else 0.0
    boundaries = assessment.get("grade_boundaries") or {}
    boundary = _near_boundary(percentage, boundaries)
    reasons: list[str] = []
    for answer in answers:
        reasons.extend(answer.get("review_reasons") or [])
    if boundary:
        reasons.append(REVIEW_BOUNDARY)
    if submission.get("anomaly_reasons"):
        reasons.append(REVIEW_ANOMALY)
    reasons = _unique_reasons(reasons)
    configured = thresholds()["review_confidence"]
    confidence = _weighted_confidence(_jsonable(answers))
    requires_review = bool(unresolved or reasons or boundary
                           or confidence < configured)
    status = "NEEDS_REVIEW" if requires_review else "READY"
    evidence_hash = _evidence_hash(_jsonable(answers))
    final_grade = _grade_boundary(percentage, boundaries)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE grading_submissions
                   SET total_score=%s, max_score=%s, percentage=%s,
                       confidence=%s, final_grade=%s, requires_human_review=%s,
                       review_reasons=%s, evidence_hash=%s, status=%s,
                       updated_at=NOW()
                 WHERE school_id=%s AND submission_id=%s
                """,
                (total_score, max_score, percentage, confidence, final_grade,
                 requires_review, _json(reasons), evidence_hash, status,
                 school_id, submission_id),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("SUBMISSION_RECOMPUTED", status, "grading_engine", school_id, {
        "submission_id": submission_id,
        "unresolved_answers": len(unresolved),
        "total_score": total_score,
        "max_score": max_score,
        "review_reasons": reasons,
    })
    current = get_submission(school_id, submission_id)
    assert current is not None
    return current


@school_scoped
def _pending_publish_approval(school_id: str, submission_id: int) -> Optional[str]:
    row = _fetch_one(
        "SELECT action_id FROM approval_actions WHERE school_id=%s "
        "AND action='PUBLISH_GRADING_RESULT' AND status='PENDING_HUMAN_APPROVAL' "
        "AND payload->>'grading_submission_id'=%s "
        "ORDER BY created_at DESC LIMIT 1",
        (school_id, str(submission_id)),
    )
    return str(row["action_id"]) if row else None


@school_scoped
def publish_submission(school_id: str, submission_id: int, *,
                       actor: str, approval_store: Any,
                       caller_scope: Optional[CallerScope] = None,
                       batch_id: Optional[str] = None
                       ) -> dict[str, Any]:
    """Stage ``PUBLISH_GRADING_RESULT`` — never publish directly.

    ``batch_id`` (Step 2b moderation batch publish, §5.6) is stamped into
    the approval payload when supplied so the existing
    ``POST /api/v1/approvals/execute-batch`` selection by
    ``payload.batch_id`` can execute the whole moderated batch; single
    publishes keep the legacy payload shape.
    """
    submission = _require_submission(school_id, submission_id)
    # Step 0 §3.2 publish staging: class check before anything is staged
    # (and before the idempotent branches below can confirm existence).
    _enforce_submission_class_scope(
        school_id, submission_id, caller_scope, status_code=403, verb="changed")
    if submission["status"] == "PUBLISHED":
        existing = _fetch_one(
            "SELECT submission_id FROM grade_submissions "
            "WHERE school_id=%s AND grading_submission_id=%s",
            (school_id, submission_id),
        )
        return {"status": "PUBLISHED", "submission": submission,
                "grade_submission_id": (int(existing["submission_id"])
                                        if existing else None),
                "idempotent": True}
    if submission["status"] == "PENDING_APPROVAL":
        return {"status": "PENDING_APPROVAL", "submission": submission,
                "approval_id": _pending_publish_approval(school_id, submission_id),
                "idempotent": True}
    submission = recompute_submission(school_id, submission_id)
    unresolved = [a for a in submission["answers"]
                  if a.get("score") is None or a.get("requires_human_review")]
    if unresolved:
        raise GradingError(
            "GRADING_NOT_READY",
            (f"{len(unresolved)} answer(s) still need moderation before "
             "publication."),
            status_code=409,
            detail={"unresolved_answer_ids": [a["answer_id"]
                                              for a in unresolved],
                    "review_reasons": submission.get("review_reasons") or []},
        )
    assessment_row = _fetch_one(
        "SELECT title FROM grading_assessments WHERE school_id=%s AND assessment_id=%s",
        (school_id, int(submission["assessment_id"])),
    )
    payload = {
        "school_id": school_id,
        "grading_submission_id": submission_id,
        "assessment_id": int(submission["assessment_id"]),
        "assessment_title": (assessment_row or {}).get("title"),
        "student_id": int(submission["student_id"]),
        "total_score": _num(submission.get("total_score")),
        "max_score": _num(submission.get("max_score")),
        "percentage": _num(submission.get("percentage")),
        "final_grade": submission.get("final_grade"),
        "engine": submission.get("engine"),
        "evidence_hash": submission.get("evidence_hash"),
        "anomaly_reasons": submission.get("anomaly_reasons") or [],
        "review_reasons": submission.get("review_reasons") or [],
    }
    if batch_id:
        payload["batch_id"] = str(batch_id)
    approval_id = approval_store.stage(
        PUBLISH_ACTION, "PUBLISH",
        (f"Publish {submission['percentage']}% ({submission.get('final_grade') or 'ungraded'}) "
         f"for assessment {submission['assessment_id']} after moderation."),
        payload, created_by=actor,
    )
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grading_submissions SET status='PENDING_APPROVAL', "
                "updated_at=NOW() WHERE school_id=%s AND submission_id=%s",
                (school_id, submission_id),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("PUBLISH_STAGED", "PENDING_APPROVAL", actor, school_id, {
        "submission_id": submission_id,
        "approval_id": approval_id,
        "assessment_id": int(submission["assessment_id"]),
        "total_score": payload["total_score"],
        "max_score": payload["max_score"],
        "batch_id": (str(batch_id) if batch_id else None),
    })
    return {"status": "PENDING_APPROVAL", "school_id": school_id,
            "approval_id": approval_id, "payload": payload,
            "submission": get_submission(school_id, submission_id)}


def apply_publish(payload: dict[str, Any], action_id: str) -> dict[str, Any]:
    """Idempotently write the aggregate ``grade_submissions`` row.

    No ``school_id`` parameter by design: the tenant comes from the ambient
    scope (middleware on the approval-execute path, per-record scope on the
    curfew-release path). The payload school is already the SQL filter;
    under strict RLS a missing/wrong ambient tenant hides the rows
    (fail-closed for any unscoped caller).
    """
    school_id = str(payload.get("school_id") or "default")
    submission_id = int(payload.get("grading_submission_id") or 0)
    if not submission_id:
        raise GradingError("INVALID_PUBLISH_PAYLOAD",
                           "PUBLISH_GRADING_RESULT payload has no grading_submission_id.",
                           status_code=422)
    submission, assessment, answers = _fetch_grading_context(school_id, submission_id)
    existing = _fetch_one(
        "SELECT * FROM grade_submissions WHERE school_id=%s "
        "AND grading_submission_id=%s",
        (school_id, submission_id),
    )
    if existing:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE grading_submissions SET status='PUBLISHED', "
                    "published_at=COALESCE(published_at, NOW()), updated_at=NOW() "
                    "WHERE school_id=%s AND submission_id=%s",
                    (school_id, submission_id),
                )
            conn.commit()
        finally:
            conn.close()
        return {**{k: _jsonable(v) for k, v in dict(existing).items()},
                "idempotent": True, "action_id": action_id,
                "grading_submission_id": submission_id}

    attempts = _fetch_one(
        "SELECT COUNT(*) AS n FROM grading_runs WHERE school_id=%s "
        "AND submission_id=%s",
        (school_id, submission_id),
    )
    anomalies = submission.get("anomaly_reasons") or []
    total_score = _num(submission.get("total_score"), 0.0) or 0.0
    max_score = _num(submission.get("max_score"),
                     _num(assessment.get("total_marks"), 0.0)) or 0.0
    course_code = (f"{assessment.get('subject') or 'ASSESSMENT'}-"
                   f"{assessment.get('grade_level')}")[:64]
    assessment_ref = (f"GRADING-{assessment['assessment_id']}"
                      f"-{assessment.get('title') or ''}")[:128]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grade_submissions
                    (school_id, student_id, course_code, assessment_ref,
                     source_system, raw_score, max_score, attempt_count,
                     anomaly_status, anomaly_reasons, grading_submission_id,
                     adjudicated_by, adjudicated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                RETURNING submission_id
                """,
                (school_id, int(submission["student_id"]), course_code,
                 assessment_ref, GRADING_SOURCE, total_score, max_score,
                 max(1, int((attempts or {}).get("n") or 1)),
                 "FLAGGED" if anomalies else "CLEAN", _json(anomalies),
                 submission_id, "grading_engine"),
            )
            grade_submission_id = int(cur.fetchone()[0])
            cur.execute(
                "UPDATE grading_submissions SET status='PUBLISHED', "
                "published_at=COALESCE(published_at, NOW()), updated_at=NOW() "
                "WHERE school_id=%s AND submission_id=%s",
                (school_id, submission_id),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("PUBLISHED", "PUBLISHED", "grading_engine", school_id, {
        "grading_submission_id": submission_id,
        "grade_submission_id": grade_submission_id,
        "action_id": action_id,
        "source_system": GRADING_SOURCE,
    })
    return {
        "submission_id": grade_submission_id,
        "grading_submission_id": submission_id,
        "school_id": school_id,
        "student_id": int(submission["student_id"]),
        "raw_score": total_score,
        "max_score": max_score,
        "source_system": GRADING_SOURCE,
        "anomaly_status": "FLAGGED" if anomalies else "CLEAN",
        "action_id": action_id,
        "idempotent": False,
    }


def on_approval_resolved(action_id: str, resolution: str,
                         result: Optional[dict[str, Any]] = None) -> None:
    """Return a rejected publish to READY; approve is handled by apply_publish.

    The approval is looked up by primary key on the system connection
    (discovery only — the caller may have no tenant in scope); the
    submission update then runs on the runtime connection inside
    ``tenant_scope`` of that approval's own school.
    """
    conn = system_connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT school_id, payload FROM approval_actions "
                "WHERE action_id=%s AND action=%s",
                (action_id, PUBLISH_ACTION),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return
    row = dict(row)
    payload = row.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    school_id = str(row.get("school_id") or payload.get("school_id")
                    or "default")
    submission_id = int(payload.get("grading_submission_id") or 0)
    if not submission_id:
        return
    with tenant_scope(school_id):
        conn = _connect()
        try:
            with conn.cursor() as cur:
                if resolution in {"REJECTED", "EXPIRED"}:
                    cur.execute(
                        "UPDATE grading_submissions SET status='READY', "
                        "updated_at=NOW() WHERE school_id=%s AND submission_id=%s "
                        "AND status='PENDING_APPROVAL'",
                        (school_id, submission_id),
                    )
                else:
                    cur.execute(
                        "UPDATE grading_submissions SET status='PUBLISHED', "
                        "published_at=COALESCE(published_at, NOW()), updated_at=NOW() "
                        "WHERE school_id=%s AND submission_id=%s",
                        (school_id, submission_id),
                    )
            conn.commit()
        finally:
            conn.close()


@school_scoped
def grading_queue(school_id: str, *, status: str = "NEEDS_REVIEW",
                  limit: int = 100,
                  caller_scope: Optional[CallerScope] = None
                  ) -> list[dict[str, Any]]:
    status = str(status or "NEEDS_REVIEW").strip().upper()
    clauses = ["s.school_id=%s", "s.status=%s"]
    params: list[Any] = [school_id, status]
    # Step 0 §3.2: the moderation queue is a submission list — same filter
    # as list_submissions for a class-scoped caller.
    join_students = ""
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None:
        join_students = "JOIN students st ON st.student_id=s.student_id"
        clauses.append("st.grade_level = ANY(%s)")
        params.append(sorted(allowed))
    params.append(max(1, min(int(limit), 500)))
    rows = _fetch(
        """
        SELECT s.submission_id, s.assessment_id, s.student_id, s.status,
               s.total_score, s.max_score, s.percentage, s.confidence,
               s.final_grade, s.requires_human_review, s.review_reasons,
               s.anomaly_reasons, s.created_at, s.graded_at
          FROM grading_submissions s
          """ + join_students + """
         WHERE """ + " AND ".join(clauses) + """
         ORDER BY s.created_at ASC, s.submission_id ASC
         LIMIT %s
        """,
        params,
    )
    return _jsonable(rows)


# ---------------------------------------------------------------------------
# Analytics (aggregate only — no student names)
# ---------------------------------------------------------------------------

_SCORE_BUCKETS = (
    ("0-49", 0, 49.999),
    ("50-59", 50, 59.999),
    ("60-69", 60, 69.999),
    ("70-79", 70, 79.999),
    ("80-89", 80, 89.999),
    ("90-100", 90, 100.0001),
)


@school_scoped
def analytics(school_id: str, *, assessment_id: Optional[int] = None) -> dict[str, Any]:
    params: list[Any] = [school_id]
    where = "school_id=%s"
    if assessment_id is not None:
        where += " AND assessment_id=%s"
        params.append(int(assessment_id))
    status_rows = _fetch(
        f"SELECT status, COUNT(*) AS count FROM grading_submissions "
        f"WHERE {where} GROUP BY status ORDER BY status", params)
    status_counts = {str(r["status"]): int(r["count"]) for r in status_rows}

    submission_rows = _fetch(
        f"SELECT submission_id, percentage, review_reasons, anomaly_reasons "
        f"FROM grading_submissions WHERE {where}", params)
    buckets = {label: 0 for label, _low, _high in _SCORE_BUCKETS}
    review_counts: dict[str, int] = {}
    anomaly_counts: dict[str, int] = {}
    for row in submission_rows:
        pct = _num(row.get("percentage"))
        if pct is not None:
            for label, low, high in _SCORE_BUCKETS:
                if low <= pct <= high:
                    buckets[label] += 1
                    break
        for reason in row.get("review_reasons") or []:
            review_counts[str(reason)] = review_counts.get(str(reason), 0) + 1
        for anomaly in row.get("anomaly_reasons") or []:
            anomaly_counts[str(anomaly)] = anomaly_counts.get(str(anomaly), 0) + 1

    question_rows = _fetch(
        """
        SELECT q.question_no, q.question_type, q.max_marks, q.rubric,
               COUNT(a.answer_id) AS answers,
               COUNT(a.score) AS scored,
               AVG(CASE WHEN a.max_score > 0
                        THEN a.score / a.max_score * 100 END) AS avg_pct,
               SUM(CASE WHEN a.requires_human_review THEN 1 ELSE 0 END) AS review,
               SUM(CASE WHEN a.response_text IS NULL
                         AND a.ocr_text IS NULL
                         AND a.response_media_ref IS NULL
                        THEN 1 ELSE 0 END) AS blanks
          FROM grading_questions q
          LEFT JOIN grading_answers a ON a.question_id=q.question_id
         WHERE q.school_id=%s""" + (
            " AND q.assessment_id=%s" if assessment_id is not None else "") + """
         GROUP BY q.question_id, q.question_no, q.question_type, q.max_marks,
                  q.rubric
         ORDER BY q.question_no
        """,
        ([school_id, int(assessment_id)] if assessment_id is not None
         else [school_id]),
    )
    questions = []
    for row in question_rows:
        answers = int(row.get("answers") or 0)
        questions.append({
            "question_no": int(row["question_no"]),
            "question_type": row["question_type"],
            "max_marks": _num(row.get("max_marks")),
            "answers": answers,
            "scored": int(row.get("scored") or 0),
            "average_pct": _round(_num(row.get("avg_pct")), 2),
            "review_rate": _round((int(row.get("review") or 0) / answers)
                                  if answers else 0.0, 3),
            "blank_rate": _round((int(row.get("blanks") or 0) / answers)
                                 if answers else 0.0, 3),
        })

    # Rubric gaps: a criterion whose evidence is missing on most attempts, or
    # whose average awarded ratio is low, is a mark-scheme/delivery gap.
    evidence_rows = _fetch(
        """
        SELECT a.evidence
          FROM grading_answers a
          JOIN grading_questions q ON q.question_id=a.question_id
         WHERE a.school_id=%s""" + (
            " AND q.assessment_id=%s" if assessment_id is not None else "") + """
        """,
        ([school_id, int(assessment_id)] if assessment_id is not None
         else [school_id]),
    )
    criteria: dict[str, dict[str, Any]] = {}
    for row in evidence_rows:
        for item in row.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            criterion_id = str(item.get("criterion_id") or "")
            if not criterion_id:
                continue
            block = criteria.setdefault(criterion_id, {
                "criterion_id": criterion_id,
                "criterion": item.get("criterion"),
                "attempts": 0,
                "evidence_present": 0,
                "awarded": 0.0,
                "max_marks": 0.0,
            })
            block["attempts"] += 1
            matches = item.get("matched_evidence") or []
            if matches:
                block["evidence_present"] += 1
            block["awarded"] += _num(item.get("awarded"), 0.0) or 0.0
            block["max_marks"] += _num(item.get("max_marks"), 0.0) or 0.0
    rubric_gaps: list[dict[str, Any]] = []
    for block in criteria.values():
        attempts = max(1, int(block["attempts"]))
        coverage = block["evidence_present"] / attempts
        ratio = (block["awarded"] / block["max_marks"]
                 if block["max_marks"] else 0.0)
        if coverage < 0.5 or ratio < 0.40:
            rubric_gaps.append({
                "criterion_id": block["criterion_id"],
                "criterion": block["criterion"],
                "attempts": block["attempts"],
                "evidence_coverage": _round(coverage, 3),
                "awarded_ratio": _round(ratio, 3),
            })
    rubric_gaps.sort(key=lambda item: (item["evidence_coverage"],
                                       item["awarded_ratio"]))

    return {
        "status": "OK",
        "school_id": school_id,
        "assessment_id": assessment_id,
        "thresholds": thresholds(),
        "submission_counts": status_counts,
        "total_submissions": sum(status_counts.values()),
        "score_buckets": buckets,
        "questions": questions,
        "review_reasons": review_counts,
        "anomaly_counts": anomaly_counts,
        "rubric_gaps": rubric_gaps[:20],
        "no_student_identifiers": True,
    }


# ---------------------------------------------------------------------------
# Teacher Sector Step 2a (§5.1–§5.3) — Mark Book import + grid
# ---------------------------------------------------------------------------
# The teacher's spreadsheet stays the teacher's: preview is stateless
# parsing only, confirm transposes the wide sheet (students × mark columns)
# into the existing submission model via ``ingest_submission`` — the same
# call ``import_csv`` groups long-form rows into — one assessment per mark
# column.  Import semantics inherited from ``import_csv``/``ingest``:
# submissions are keyed idempotently by ``external_submission_id`` when one
# is supplied (re-ingesting returns the existing submission unchanged), and
# without one every ingest creates a new submission.  Mark Book therefore
# supplies a deterministic external id per (assessment, student) AND looks
# up the existing draft first, so a re-confirm updates draft answer scores
# instead of duplicating submissions; published / pending-approval
# submissions are never touched.  Student matching reuses the import_csv
# rule (``source_student_id`` or the numeric ``student_id`` in this school),
# falling back to an exact case-insensitive full-name match only when the
# file carries no ID — always inside the caller's Step 0 class scope.
# Grid checks are local statistics only (§5.4): no model call, no student
# name leaves the school in any check computation.

MARKBOOK_MAX_BYTES = 5 * 1024 * 1024
MARKBOOK_CHECK_MISSING = "missing_mark"
MARKBOOK_CHECK_OUTLIER = "outlier"
_MARKBOOK_TRACKS = {"British", "IB", "CBSE", "MoE"}


def _markbook_cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return str(int(value)) if float(value).is_integer() else str(value)
    if isinstance(value, Decimal):
        return _markbook_cell_text(float(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    return str(value).strip()


def _markbook_trimmed(headers: Iterable[Any]) -> list[str]:
    out = [_markbook_cell_text(h) for h in headers]
    while out and out[-1] == "":
        out.pop()
    return out


def _markbook_headers_fingerprint(headers: Iterable[Any]) -> str:
    joined = "\n".join(_markbook_trimmed(headers))
    return hashlib.sha256(joined.encode("utf-8", "replace")).hexdigest()


def _markbook_int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and float(value).is_integer():
        return int(value)
    text = str(value).strip()
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    return None


def _markbook_normalise_mapping(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    name_column = _markbook_int_or_none(raw.get("name_column"))
    id_column = _markbook_int_or_none(raw.get("id_column"))
    marks: list[int] = []
    for value in raw.get("mark_column_ids") or []:
        column = _markbook_int_or_none(value)
        if column is None or column < 0 or column in (name_column, id_column):
            continue
        if column not in marks:
            marks.append(column)
    return {"name_column": name_column, "id_column": id_column,
            "mark_column_ids": marks}


def _markbook_suggest_mapping(headers: list[str]) -> dict[str, Any]:
    tokens = [re.split(r"[^0-9a-z]+", h.lower().strip()) for h in headers]
    tokens = [[t for t in row if t] for row in tokens]

    def first(predicate) -> Optional[int]:  # type: ignore[no-untyped-def]
        for index, row_tokens in enumerate(tokens):
            if headers[index].strip() and predicate(row_tokens):
                return index
        return None

    name_column = None
    for predicate in (
        lambda t: t == ["student", "name"],
        lambda t: t == ["name"],
        lambda t: "student" in t and "name" in t,
        lambda t: t == ["student"],
        lambda t: "name" in t,
        lambda t: "student" in t,
    ):
        name_column = first(predicate)
        if name_column is not None:
            break
    if name_column is None:
        name_column = 0 if headers else 0
    id_column = None
    for predicate in (
        lambda t: "id" in t or "code" in t,
        lambda t: "id" in " ".join(t) or "code" in " ".join(t),
    ):
        for index, row_tokens in enumerate(tokens):
            if index != name_column and headers[index].strip() \
                    and predicate(row_tokens):
                id_column = index
                break
        if id_column is not None:
            break
    mark_column_ids = [
        index for index, header in enumerate(headers)
        if header.strip() and index not in (name_column, id_column)
    ]
    return {"name_column": int(name_column), "id_column": id_column,
            "mark_column_ids": mark_column_ids}


def _markbook_saved_mapping(school_id: str, person_id: str,
                            fingerprint: str) -> Optional[dict[str, Any]]:
    if not person_id or not fingerprint:
        return None
    row = _fetch_one(
        "SELECT mapping FROM markbook_mappings WHERE school_id=%s "
        "AND person_id=%s AND headers_fingerprint=%s",
        (school_id, person_id, fingerprint),
    )
    if not row or not isinstance(row.get("mapping"), dict):
        return None
    return _markbook_normalise_mapping(row["mapping"])


def _markbook_parse_xlsx(raw: bytes) -> list[list[str]]:
    try:
        from openpyxl import load_workbook
    except Exception as exc:  # pragma: no cover - openpyxl is a dependency
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "The spreadsheet reader is not available on the server, so this "
            "file could not be read. Nothing was imported; ask the school "
            "administrator to check the server setup.",
            status_code=422,
        ) from exc
    try:
        workbook = load_workbook(io.BytesIO(raw), data_only=True,
                                 read_only=True)
    except Exception as exc:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "That file could not be read as a spreadsheet. Check that it is "
            "a valid .xlsx file (not renamed or corrupted) and upload it "
            "again; nothing was imported.",
            status_code=422,
        ) from exc
    try:
        if not workbook.worksheets:
            raise GradingError(
                "MARKBOOK_PREVIEW_INVALID",
                "That spreadsheet has no sheet to read marks from. Nothing "
                "was imported; upload a sheet with the header row and "
                "marks again.",
                status_code=422,
            )
        sheet = workbook.worksheets[0]
        return [[_markbook_cell_text(value) for value in row]
                for row in sheet.iter_rows(values_only=True)]
    except GradingError:
        raise
    except Exception as exc:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "That file could not be read as a spreadsheet. Check that it is "
            "a valid .xlsx file and upload it again; nothing was imported.",
            status_code=422,
        ) from exc
    finally:
        try:
            workbook.close()
        except Exception:
            pass


def _markbook_parse_csv(raw: bytes) -> list[list[str]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "That CSV file could not be read as text. Save it as UTF-8 CSV "
            "from your spreadsheet app and upload it again; nothing was "
            "imported.",
            status_code=422,
        ) from exc
    delimiter = ","
    for line in text.splitlines():
        if line.strip():
            counts = {d: line.count(d) for d in (",", ";", "\t", "|")}
            best = max(counts, key=lambda d: counts[d])
            if counts[best] > 0:
                delimiter = best
            break
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [[_markbook_cell_text(value) for value in row] for row in reader]


def _markbook_parse_rows(raw: bytes, filename: str) -> list[list[str]]:
    suffix = str(filename or "").strip().lower()
    if suffix.endswith(".xlsx") or raw[:2] == b"PK":
        return _markbook_parse_xlsx(raw)
    if suffix.endswith(".csv") or suffix.endswith(".txt"):
        return _markbook_parse_csv(raw)
    # Unknown/no extension: sniff zip magic, else treat as CSV text.
    return _markbook_parse_csv(raw)


@school_scoped
def preview_markbook_import(school_id: str, *, filename: str,
                            file_base64: str,
                            caller_scope: Optional[CallerScope] = None
                            ) -> dict[str, Any]:
    """Stateless wide-sheet preview: parse, suggest (or recall) a mapping.

    Stores nothing.  Per-row problems (a data row with marks but no student
    name) are non-fatal ``errors`` entries; an unreadable file, bad base64
    or a file over the 5MB decode cap is a typed 422.
    """
    ensure_schema()
    clean = str(file_base64 or "").strip()
    if clean.startswith("data:") and "," in clean:
        clean = clean.split(",", 1)[1].strip()
    clean = re.sub(r"\s+", "", clean)
    if not clean:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "No file data was received, so there is nothing to preview. "
            "Choose your spreadsheet file and upload it again.",
            status_code=422)
    try:
        raw = base64.b64decode(clean, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "The uploaded file could not be read (it arrived corrupted). "
            "Upload the file again; nothing was imported.",
            status_code=422) from exc
    if len(raw) > MARKBOOK_MAX_BYTES:
        raise GradingError(
            "MARKBOOK_FILE_TOO_LARGE",
            "That file is larger than 5MB, so it was refused. Split the "
            "marks into a smaller file (one class at a time) and upload "
            "that instead; nothing was imported.",
            status_code=422)
    if not raw:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "The uploaded file is empty, so there are no marks to preview. "
            "Upload a spreadsheet with a header row and student marks.",
            status_code=422)
    all_rows = _markbook_parse_rows(raw, str(filename or ""))
    # Header detection (§5.1): first row with a name-like cell, else the
    # first non-empty row.
    header_index: Optional[int] = None
    first_nonempty: Optional[int] = None
    for index, row in enumerate(all_rows):
        if any(cell.strip() for cell in row):
            if first_nonempty is None:
                first_nonempty = index
            tokens = {
                token
                for cell in row
                for token in re.split(r"[^0-9a-z]+", cell.lower()) if token
            }
            if "name" in tokens or "student" in tokens:
                header_index = index
                break
    if header_index is None:
        header_index = first_nonempty
    if header_index is None:
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "That file has no readable rows. Upload a spreadsheet with a "
            "header row (student name, student ID, mark columns) and one "
            "row per student.",
            status_code=422)
    headers = _markbook_trimmed(all_rows[header_index])
    if not any(headers):
        raise GradingError(
            "MARKBOOK_PREVIEW_INVALID",
            "The header row of that file is empty, so the columns cannot "
            "be recognised. Add headers such as Student, ID and the mark "
            "columns, then upload again.",
            status_code=422)
    suggested = _markbook_suggest_mapping(headers)
    mapping_applied = False
    effective = suggested
    person_id = str(caller_scope.person_id or "").strip() \
        if caller_scope else ""
    if person_id:
        saved = _markbook_saved_mapping(
            school_id, person_id, _markbook_headers_fingerprint(headers))
        if saved is not None:
            if saved.get("name_column") is None:
                saved["name_column"] = suggested["name_column"]
            effective = saved
            mapping_applied = True
    suggested_out = {
        "name_column": int(effective["name_column"]),
        "id_column": effective.get("id_column"),
        "mark_column_ids": [int(c) for c in effective["mark_column_ids"]],
    }
    name_column = suggested_out["name_column"]
    id_column = suggested_out["id_column"]
    rows_out: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for row_index, raw_row in enumerate(all_rows[header_index + 1:]):
        if not any(cell.strip() for cell in raw_row):
            continue

        def cell_at(column: Optional[int]) -> str:
            if column is None or column < 0 or column >= len(raw_row):
                return ""
            return raw_row[column]

        student_name = cell_at(name_column).strip()
        student_id_text = cell_at(id_column).strip() \
            if id_column is not None else ""
        if not student_name:
            errors.append({
                "row_index": row_index,
                "message": (
                    "This row has marks but no student name, so it was "
                    "left out of the preview. Add the student's name in "
                    "the spreadsheet and upload again."
                ),
            })
            continue
        rows_out.append({
            "row_index": row_index,
            "student_name": student_name,
            "student_id": student_id_text or None,
            "marks": {
                str(column): cell_at(column)
                for column in suggested_out["mark_column_ids"]
            },
        })
    return {
        "status": "OK",
        "filename": str(filename or ""),
        "headers": headers,
        "suggested_mapping": suggested_out,
        "mapping_applied": mapping_applied,
        "rows": rows_out,
        "errors": errors,
    }


def _markbook_parse_mark(raw: Any) -> tuple[Optional[float], str, str]:
    """Return (score, raw_text, kind); kind is ok/empty/invalid/negative."""
    if raw is None:
        return None, "", "empty"
    if isinstance(raw, bool):
        return None, str(raw), "invalid"
    if isinstance(raw, (int, float, Decimal)):
        number = float(raw)
        text = _markbook_cell_text(raw)
        if math.isnan(number) or math.isinf(number):
            return None, text, "invalid"
        if number < 0:
            return None, text, "negative"
        if number > 9999:
            return None, text, "invalid"
        return round(number, 2), text, "ok"
    text = str(raw).strip()
    if not text:
        return None, "", "empty"
    candidate = text[:-1].strip() if text.endswith("%") else text
    number: Optional[float] = None
    try:
        number = float(candidate)
    except ValueError:
        if candidate.count(",") == 1 and "." not in candidate:
            try:
                number = float(candidate.replace(",", "."))
            except ValueError:
                number = None
        elif "," in candidate and "." in candidate:
            try:
                number = float(candidate.replace(",", ""))
            except ValueError:
                number = None
    if number is None or math.isnan(number) or math.isinf(number):
        return None, text, "invalid"
    if number < 0:
        return None, text, "negative"
    if number > 9999:
        return None, text, "invalid"
    return round(number, 2), text, "ok"


def _markbook_student_display(row: dict[str, Any]) -> str:
    return f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()


def _markbook_set_answer_score(school_id: str, submission_id: int,
                               answer_id: int, score: float) -> None:
    """Set one draft answer's score exactly, then recompute its submission.

    The caller has already refused published / pending-approval
    submissions.  Unlike ``review_answer`` this does not clamp to the
    question maximum: a transcribed mark-book mark is recorded as the
    teacher typed it (the grid's outlier check flags implausible values).
    """
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE grading_answers SET score=%s, confidence=1.0, "
                "requires_human_review=FALSE, review_reasons='[]'::jsonb, "
                "graded_at=NOW() WHERE school_id=%s AND answer_id=%s",
                (round(float(score), 2), school_id, int(answer_id)),
            )
        conn.commit()
    finally:
        conn.close()
    recompute_submission(school_id, int(submission_id))


def _markbook_find_or_create_assessment(
        school_id: str, *, title: str, grade_level: int, actor: str,
        representative: dict[str, Any], group_max: Optional[float]
        ) -> dict[str, Any]:
    existing = _fetch_one(
        "SELECT assessment_id FROM grading_assessments WHERE school_id=%s "
        "AND lower(title)=lower(%s) AND grade_level=%s "
        "ORDER BY assessment_id LIMIT 1",
        (school_id, title, int(grade_level)),
    )
    if existing:
        assessment = get_assessment(school_id, int(existing["assessment_id"]))
        assert assessment is not None
        return assessment
    track = str(representative.get("curriculum_track") or "").strip()
    if track not in _MARKBOOK_TRACKS:
        track = "British"
    if group_max is None or group_max <= 100:
        max_marks = 100.0
    else:
        max_marks = min(9999.0, float(math.ceil(group_max)))
    return create_assessment(
        school_id, created_by=str(actor or "markbook")[:128],
        title=title[:160], subject=(title[:64] or "Mark Book"),
        grade_level=int(grade_level), curriculum_track=track,
        questions=[{
            "question_no": 1, "question_type": "numeric",
            "prompt": title[:500] or "Mark Book mark", "max_marks": max_marks,
            "answer_key": {"value": 0, "tolerance": 0},
        }],
        status="DRAFT",
    )


@school_scoped
def confirm_markbook_import(school_id: str, *, filename: str = "",
                            mapping: Optional[dict[str, Any]] = None,
                            rows: Optional[list[dict[str, Any]]] = None,
                            save_mapping: bool = False,
                            assessment_titles: Optional[dict[str, Any]] = None,
                            headers: Optional[list[Any]] = None,
                            actor: str = "",
                            caller_scope: Optional[CallerScope] = None
                            ) -> dict[str, Any]:
    """Import previewed wide rows into draft submissions (Step 2a confirm).

    Matching, scope, counts and idempotency are documented at the section
    head.  ``created_*`` counts only newly created submission/answer rows;
    a re-confirm that updates a draft answer increments neither.
    """
    ensure_schema()
    mapping_norm = _markbook_normalise_mapping(mapping or {})
    mark_columns = list(mapping_norm["mark_column_ids"])
    headers_norm = [_markbook_cell_text(h) for h in (headers or [])]
    titles_by_column: dict[int, str] = {}
    for key, value in (assessment_titles or {}).items():
        column = _markbook_int_or_none(key)
        text = _markbook_cell_text(value)
        if column is not None and text:
            titles_by_column[column] = text

    def column_title(column: int) -> str:
        if column in titles_by_column:
            return titles_by_column[column][:160]
        if 0 <= column < len(headers_norm) and headers_norm[column].strip():
            return headers_norm[column].strip()[:160]
        return f"Column {column + 1}"

    allowed = resolve_allowed_grades(school_id, caller_scope)

    def in_scope(grade: Any) -> bool:
        if allowed is None:
            return True
        try:
            return int(grade) in allowed
        except (TypeError, ValueError):
            return False

    skipped: list[dict[str, Any]] = []
    unmatched: list[str] = []

    def add_unmatched(name: str) -> None:
        if name and name not in unmatched:
            unmatched.append(name)

    # Phase 1: resolve every row to an in-scope student (or a refusal).
    matched: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            skipped.append({
                "student_name": "",
                "reason": "That row was not imported because it is not a "
                          "student row. Re-upload the file if this looks "
                          "wrong.",
            })
            continue
        name = _markbook_cell_text(raw.get("student_name"))
        raw_id = raw.get("student_id")
        id_text = "" if raw_id is None else _markbook_cell_text(raw_id)
        marks_raw = raw.get("marks") if isinstance(raw.get("marks"), dict) \
            else {}

        def mark_at(column: int, _marks: dict[str, Any] = marks_raw) -> Any:
            if str(column) in _marks:
                return _marks[str(column)]
            return _marks.get(column)

        student: Optional[dict[str, Any]] = None
        found_anywhere = False
        if id_text:
            found = _fetch(
                "SELECT * FROM students WHERE school_id=%s AND "
                "(source_student_id=%s OR student_id::text=%s) "
                "ORDER BY CASE WHEN source_student_id=%s THEN 0 ELSE 1 END, "
                "student_id LIMIT 1",
                (school_id, id_text, id_text, id_text),
            )
            if found:
                found_anywhere = True
                student = found[0]
        elif name:
            name_key = re.sub(r"\s+", " ", name).strip().lower()
            found_rows = _fetch(
                "SELECT * FROM students WHERE school_id=%s AND "
                "lower(btrim(first_name)) || ' ' || "
                "lower(btrim(last_name)) = %s ORDER BY student_id",
                (school_id, name_key),
            )
            if found_rows:
                found_anywhere = True
                in_scope_rows = [r for r in found_rows
                                 if in_scope(r.get("grade_level"))]
                student = in_scope_rows[0] if in_scope_rows else found_rows[0]
        else:
            skipped.append({
                "student_name": "",
                "reason": "That row was not imported because it has no "
                          "student name or ID. Add the student in the "
                          "spreadsheet and upload again.",
            })
            continue
        if student is None:
            add_unmatched(name or id_text)
            continue
        display = name or _markbook_student_display(student)
        if not in_scope(student.get("grade_level")):
            skipped.append({
                "student_name": display,
                "reason": (
                    f"{display} was not imported because that student is "
                    "outside the classes assigned to you. Ask a principal "
                    "or the front office to assign you that class if you "
                    "need to record these marks."
                ),
            })
            continue
        matched.append({
            "student": student, "display": display, "marks": mark_at,
        })

    # Phase 2: pre-parse cells and size any new assessment's maximum.
    groups: dict[tuple[int, str, int], dict[str, Any]] = {}
    for entry in matched:
        student = entry["student"]
        grade = int(student["grade_level"])
        cells: dict[int, tuple[Optional[float], str, str]] = {}
        for column in mark_columns:
            parsed = _markbook_parse_mark(entry["marks"](column))
            cells[column] = parsed
            if parsed[2] == "ok" and parsed[0] is not None:
                key = (column, column_title(column), grade)
                group = groups.setdefault(key, {
                    "max": None, "representative": student})
                group["max"] = parsed[0] if group["max"] is None \
                    else max(group["max"], parsed[0])
        entry["cells"] = cells

    assessments: dict[tuple[int, str, int], Any] = {}
    assessment_errors: dict[tuple[int, str, int], str] = {}
    for key, group in groups.items():
        column, title, grade = key
        try:
            assessments[key] = _markbook_find_or_create_assessment(
                school_id, title=title, grade_level=grade, actor=actor,
                representative=group["representative"],
                group_max=group["max"])
        except GradingError as exc:
            assessment_errors[key] = exc.message

    created_submissions = 0
    created_answers = 0
    for entry in matched:
        student = entry["student"]
        display = entry["display"]
        grade = int(student["grade_level"])
        for column in mark_columns:
            score, raw_text, kind = entry["cells"][column]
            title = column_title(column)
            if kind == "empty":
                continue
            if kind == "invalid":
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} is "
                        f"'{raw_text}', which is not a number, so that "
                        "cell was skipped. Correct it in the spreadsheet "
                        "or in the grid."
                    ),
                })
                continue
            if kind == "negative":
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} is "
                        f"'{raw_text}', which is negative, so that cell "
                        "was skipped."
                    ),
                })
                continue
            assert score is not None
            key = (column, title, grade)
            if key in assessment_errors:
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} was "
                        f"not imported: {assessment_errors[key]}"
                    ),
                })
                continue
            assessment = assessments.get(key)
            if assessment is None:
                continue
            if str(assessment.get("status") or "").upper() == "ARCHIVED":
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} was "
                        "not imported because that assessment is archived."
                    ),
                })
                continue
            questions = assessment.get("questions") or []
            if not questions:
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} was "
                        "not imported because that assessment has no "
                        "question to record it against."
                    ),
                })
                continue
            question_no = int(questions[0]["question_no"])
            existing_sub = _fetch_one(
                "SELECT submission_id, status FROM grading_submissions "
                "WHERE school_id=%s AND assessment_id=%s AND student_id=%s "
                "ORDER BY submission_id DESC LIMIT 1",
                (school_id, int(assessment["assessment_id"]),
                 int(student["student_id"])),
            )
            if existing_sub and str(existing_sub.get("status") or "") \
                    in {"PUBLISHED", "PENDING_APPROVAL"}:
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} was "
                        "not imported because that submission is already "
                        + ("published."
                           if existing_sub.get("status") == "PUBLISHED"
                           else "awaiting approval.")
                    ),
                })
                continue
            try:
                if existing_sub:
                    answers = _fetch(
                        "SELECT a.answer_id FROM grading_answers a "
                        "JOIN grading_questions q "
                        "ON q.question_id=a.question_id "
                        "WHERE a.school_id=%s AND a.submission_id=%s "
                        "ORDER BY q.question_no, a.answer_id",
                        (school_id, int(existing_sub["submission_id"])),
                    )
                    if answers:
                        _markbook_set_answer_score(
                            school_id, int(existing_sub["submission_id"]),
                            int(answers[0]["answer_id"]), score)
                        continue
                    # Draft submission without answer rows (legacy shape):
                    # create its first answer row in place on the same
                    # submission rather than ingesting a duplicate.
                    conn = _connect()
                    try:
                        with conn.cursor() as cur:
                            cur.execute(
                                "INSERT INTO grading_answers "
                                "(school_id, submission_id, question_id, "
                                " response_text, score, max_score, "
                                " confidence, requires_human_review, "
                                " review_reasons, engine, graded_at) "
                                "VALUES (%s,%s,%s,%s,%s,%s,1.0,FALSE,"
                                "'[]'::jsonb,%s,NOW()) RETURNING answer_id",
                                (school_id,
                                 int(existing_sub["submission_id"]),
                                 int(questions[0]["question_id"]),
                                 raw_text, score,
                                 float(questions[0]["max_marks"]),
                                 "markbook_import"),
                            )
                            new_answer_id = int(cur.fetchone()[0])
                        conn.commit()
                    finally:
                        conn.close()
                    created_answers += 1
                    recompute_submission(
                        school_id, int(existing_sub["submission_id"]))
                    continue
                external_id = (
                    f"markbook:{int(assessment['assessment_id'])}:"
                    f"{int(student['student_id'])}")[:128]
                submission = ingest_submission(
                    school_id, int(assessment["assessment_id"]),
                    student_id=int(student["student_id"]),
                    external_submission_id=external_id,
                    source_system="csv",
                    answers=[{"question_no": question_no,
                              "response_text": raw_text}],
                )
                answer_rows = [
                    a for a in (submission.get("answers") or [])
                    if int(a.get("question_no") or -1) == question_no
                ] or list(submission.get("answers") or [])
                if not answer_rows:
                    skipped.append({
                        "student_name": display,
                        "reason": (
                            f"The mark in column '{title}' for {display} "
                            "could not be recorded because the submission "
                            "has no answer row."
                        ),
                    })
                    continue
                was_idempotent = bool(submission.get("idempotent"))
                _markbook_set_answer_score(
                    school_id, int(submission["submission_id"]),
                    int(answer_rows[0]["answer_id"]), score)
                if not was_idempotent:
                    created_submissions += 1
                    created_answers += 1
            except GradingError as exc:
                skipped.append({
                    "student_name": display,
                    "reason": (
                        f"The mark in column '{title}' for {display} was "
                        f"not imported: {exc.message}"
                    ),
                })
                continue

    mapping_saved = False
    headers_stored = _markbook_trimmed(headers_norm)
    if save_mapping and headers_stored:
        person_id = str(caller_scope.person_id or "").strip() \
            if caller_scope else str(actor or "").strip()
        if person_id:
            fingerprint = _markbook_headers_fingerprint(headers_stored)
            conn = _connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO markbook_mappings "
                        "(school_id, person_id, headers_fingerprint, "
                        " mapping, headers) VALUES (%s,%s,%s,%s,%s) "
                        "ON CONFLICT (school_id, person_id, "
                        "headers_fingerprint) DO UPDATE SET "
                        "mapping=EXCLUDED.mapping, "
                        "headers=EXCLUDED.headers, updated_at=NOW()",
                        (school_id, person_id, fingerprint,
                         _json(mapping_norm), _json(headers_stored)),
                    )
                conn.commit()
            finally:
                conn.close()
            mapping_saved = True

    _audit("SUBMISSIONS_IMPORTED", "IMPORTED", actor, school_id, {
        "source": "markbook",
        "filename": str(filename or "")[:128],
        "created_submissions": created_submissions,
        "created_answers": created_answers,
        "skipped_count": len(skipped),
        "unmatched_count": len(unmatched),
        "mapping_saved": mapping_saved,
        "mark_column_ids": mark_columns,
    })
    return {
        "status": "OK",
        "created_submissions": created_submissions,
        "created_answers": created_answers,
        "skipped": skipped,
        "unmatched": unmatched,
        "mapping_saved": mapping_saved,
    }


@school_scoped
def get_markbook_grid(school_id: str, *, grade_level: Any,
                      caller_scope: Optional[CallerScope] = None
                      ) -> dict[str, Any]:
    """Class × assessment grid read-model over grading submissions (§5.2)."""
    ensure_schema()
    if isinstance(grade_level, bool):
        grades: set[int] = set()
        echo: Any = grade_level
    elif isinstance(grade_level, int):
        grades = {grade_level} if 1 <= grade_level <= 12 else set()
        echo = grade_level
    else:
        grades = parse_teacher_class_ref(grade_level)
        echo = next(iter(grades)) if len(grades) == 1 else grade_level
    grade = next(iter(grades)) if len(grades) == 1 else None
    empty = {"status": "OK", "grade_level": echo, "assessments": [],
             "students": [], "checks": []}
    if grade is None:
        return empty
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None and grade not in allowed:
        return empty
    students = _fetch(
        "SELECT student_id, first_name, last_name FROM students "
        "WHERE school_id=%s AND grade_level=%s "
        "ORDER BY last_name, first_name, student_id",
        (school_id, grade),
    )
    assessment_rows = _fetch(
        "SELECT assessment_id, title, total_marks FROM grading_assessments "
        "WHERE school_id=%s AND grade_level=%s AND status<>'ARCHIVED' "
        "ORDER BY title, assessment_id",
        (school_id, grade),
    )
    assessments = [{
        "assessment_id": int(row["assessment_id"]),
        "title": str(row["title"]),
        "max_marks": _num(row.get("total_marks")),
    } for row in assessment_rows]
    chosen: dict[tuple[int, int], dict[str, Any]] = {}
    if students and assessments:
        answer_rows = _fetch(
            "SELECT s.submission_id, s.assessment_id, s.student_id, "
            "s.status, a.answer_id, a.score, q.question_no "
            "FROM grading_submissions s "
            "JOIN grading_answers a ON a.submission_id=s.submission_id "
            "AND a.school_id=s.school_id "
            "JOIN grading_questions q ON q.question_id=a.question_id "
            "WHERE s.school_id=%s AND s.assessment_id=ANY(%s) "
            "AND s.student_id=ANY(%s)",
            (school_id, [a["assessment_id"] for a in assessments],
             [int(s["student_id"]) for s in students]),
        )
        for row in answer_rows:
            key = (int(row["student_id"]), int(row["assessment_id"]))
            current = chosen.get(key)
            if current is None \
                    or int(row["question_no"]) < int(current["question_no"]) \
                    or (int(row["question_no"]) == int(current["question_no"])
                        and int(row["submission_id"])
                        > int(current["submission_id"])):
                chosen[key] = row
    students_out: list[dict[str, Any]] = []
    for student in students:
        cells: dict[str, Any] = {}
        for assessment in assessments:
            row = chosen.get((int(student["student_id"]),
                              int(assessment["assessment_id"])))
            if row is None:
                cells[str(assessment["assessment_id"])] = {
                    "score": None, "status": "MISSING",
                    "submission_id": None, "answer_id": None,
                }
            else:
                cells[str(assessment["assessment_id"])] = {
                    "score": _num(row.get("score")),
                    "status": str(row.get("status") or "MISSING"),
                    "submission_id": int(row["submission_id"]),
                    "answer_id": int(row["answer_id"]),
                }
        students_out.append({
            "student_id": int(student["student_id"]),
            "name": _markbook_student_display(student),
            "cells": cells,
        })
    # Quiet local checks (§5.3): missing marks + >2SD outliers (≥5 scores).
    suppressions: list[dict[str, Any]] = []
    person_id = str(caller_scope.person_id or "").strip() \
        if caller_scope else ""
    if person_id:
        suppressions = _fetch(
            "SELECT check_code, student_id, assessment_id "
            "FROM markbook_check_suppressions WHERE school_id=%s "
            "AND person_id=%s",
            (school_id, person_id),
        )

    def suppressed(code: str, student_id: int,
                   assessment_id: Optional[int]) -> bool:
        for row in suppressions:
            if str(row.get("check_code")) != code:
                continue
            if row.get("student_id") is not None \
                    and int(row["student_id"]) != student_id:
                continue
            if row.get("assessment_id") is not None \
                    and assessment_id is not None \
                    and int(row["assessment_id"]) != assessment_id:
                continue
            if row.get("assessment_id") is not None \
                    and assessment_id is None:
                continue
            return True
        return False

    checks: list[dict[str, Any]] = []
    for student in students_out:
        for assessment in assessments:
            cell = student["cells"][str(assessment["assessment_id"])]
            if cell["score"] is None and not suppressed(
                    MARKBOOK_CHECK_MISSING, student["student_id"],
                    assessment["assessment_id"]):
                checks.append({
                    "code": MARKBOOK_CHECK_MISSING,
                    "message": (
                        f"{student['name']} has no mark for "
                        f"{assessment['title']} yet — that cell is empty."
                    ),
                    "student_id": student["student_id"],
                    "assessment_id": assessment["assessment_id"],
                })
    for assessment in assessments:
        scored = [
            (student["student_id"], student["name"],
             float(student["cells"][str(assessment["assessment_id"])]["score"]))
            for student in students_out
            if student["cells"][str(assessment["assessment_id"])]["score"]
            is not None
        ]
        if len(scored) < 5:
            continue
        scores = [value for _, _, value in scored]
        mean = statistics.fmean(scores)
        spread = statistics.pstdev(scores) if len(scores) > 1 else 0.0
        if spread <= 0:
            continue
        for student_id, name, score in scored:
            if abs(score - mean) > 2 * spread and not suppressed(
                    MARKBOOK_CHECK_OUTLIER, student_id,
                    assessment["assessment_id"]):
                checks.append({
                    "code": MARKBOOK_CHECK_OUTLIER,
                    "message": (
                        f"{name}'s mark of {_markbook_cell_text(score)} for "
                        f"{assessment['title']} is far from the class "
                        "average — check it before publishing."
                    ),
                    "student_id": student_id,
                    "assessment_id": assessment["assessment_id"],
                })
    return {
        "status": "OK",
        "grade_level": grade,
        "assessments": assessments,
        "students": students_out,
        "checks": checks,
    }


@school_scoped
def dismiss_markbook_check(school_id: str, *, code: str,
                           student_id: Optional[int] = None,
                           assessment_id: Optional[int] = None,
                           actor: str = "",
                           caller_scope: Optional[CallerScope] = None
                           ) -> dict[str, Any]:
    """Record a per-teacher suppression for one quiet check (§5.3)."""
    ensure_schema()
    clean_code = str(code or "").strip()
    if not clean_code:
        raise GradingError(
            "MARKBOOK_CHECK_INVALID",
            "No check was named, so nothing was dismissed. Open the check "
            "in the grid and choose \"Don't show this again\".",
            status_code=422)
    person_id = str(caller_scope.person_id or "").strip() if caller_scope \
        else str(actor or "").strip()
    if not person_id:
        person_id = str(actor or "").strip()
    existing = _fetch_one(
        "SELECT suppression_id FROM markbook_check_suppressions "
        "WHERE school_id=%s AND person_id=%s AND check_code=%s "
        "AND student_id IS NOT DISTINCT FROM %s "
        "AND assessment_id IS NOT DISTINCT FROM %s",
        (school_id, person_id, clean_code, student_id, assessment_id),
    )
    if existing is None:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO markbook_check_suppressions "
                    "(school_id, person_id, check_code, student_id, "
                    "assessment_id) VALUES (%s,%s,%s,%s,%s)",
                    (school_id, person_id, clean_code, student_id,
                     assessment_id),
                )
            conn.commit()
        finally:
            conn.close()
    _audit("MARKBOOK_CHECK_DISMISSED", "SUPPRESSED", person_id or actor,
           school_id, {"code": clean_code, "student_id": student_id,
                       "assessment_id": assessment_id})
    return {"status": "OK", "code": clean_code, "student_id": student_id,
            "assessment_id": assessment_id, "person_id": person_id,
            "dismissed": existing is None}


@school_scoped
def update_markbook_cell(school_id: str, *, submission_id: int,
                         answer_id: int, score: Any, actor: str = "",
                         caller_scope: Optional[CallerScope] = None
                         ) -> dict[str, Any]:
    """Edit one draft answer's score in the grid (Step 0 scope enforced).

    Published (and pending-approval) submissions are refused with the same
    typed lock ``review_answer`` uses; the edit is recorded as an OVERRIDE
    review so it lands in the existing grading audit trail.
    """
    ensure_schema()
    parsed, raw_text, kind = _markbook_parse_mark(score)
    if kind == "empty" or parsed is None:
        raise GradingError(
            "INVALID_SCORE",
            f"'{raw_text}' is not a mark that can be saved. Enter a number "
            "for this cell and try again.",
            status_code=422)
    if kind == "negative":
        raise GradingError(
            "INVALID_SCORE",
            "A mark cannot be negative, so nothing was changed. Enter a "
            "mark of 0 or more and try again.",
            status_code=422)
    submission = _require_submission(school_id, int(submission_id))
    _enforce_submission_class_scope(
        school_id, int(submission_id), caller_scope, status_code=403,
        verb="changed")
    if str(submission.get("status") or "") == "PUBLISHED":
        raise GradingError(
            "SUBMISSION_LOCKED",
            "That mark is already published, so it cannot be edited here. "
            "Ask a principal about correcting a published mark.",
            status_code=409)
    if str(submission.get("status") or "") == "PENDING_APPROVAL":
        raise GradingError(
            "SUBMISSION_LOCKED",
            "That mark is awaiting approval, so it cannot be edited until "
            "the approval is decided.",
            status_code=409)
    answer = next(
        (a for a in submission["answers"]
         if int(a["answer_id"]) == int(answer_id)), None)
    if answer is None:
        raise GradingError(
            "ANSWER_NOT_FOUND",
            f"Answer {answer_id} is not part of submission "
            f"{submission_id}.", status_code=404)
    previous = _num(answer.get("score"))
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO grading_reviews "
                "(school_id, submission_id, answer_id, reviewer, decision, "
                " previous_score, new_score, reason) "
                "VALUES (%s,%s,%s,%s,'OVERRIDE',%s,%s,%s)",
                (school_id, int(submission_id), int(answer_id),
                 str(actor or "markbook")[:128], previous, parsed,
                 "Mark book cell edit."),
            )
            cur.execute(
                "UPDATE grading_answers SET score=%s, confidence=1.0, "
                "requires_human_review=FALSE, review_reasons='[]'::jsonb, "
                "graded_at=NOW() WHERE school_id=%s AND answer_id=%s",
                (parsed, school_id, int(answer_id)),
            )
        conn.commit()
    finally:
        conn.close()
    _audit("ANSWER_REVIEWED", "OVERRIDE", actor, school_id, {
        "source": "markbook_cell",
        "assessment_id": int(submission["assessment_id"]),
        "submission_id": int(submission_id),
        "answer_id": int(answer_id),
        "decision": "OVERRIDE",
        "previous_score": previous,
        "new_score": parsed,
    })
    return recompute_submission(school_id, int(submission_id))


# ---------------------------------------------------------------------------
# Teacher Sector Step 2b (§5.5–§5.6) — sampled bulk moderation, batch
# publish-request and markbook export
# ---------------------------------------------------------------------------
# Sampling (per assessment, over eligible scored answers in scope):
#   eligible  = submissions in DRAFT / READY / NEEDS_REVIEW whose answer
#               score is not NULL (missing marks have no score to review);
#   flagged   = every >2SD outlier (population SD, >= 5 scores, the same
#               rule the grid quiet-check uses);
#   extreme   = top 3 + bottom 3 scores;
#   random    = seeded fill (random.Random(seed)) up to
#               max(ceil(20% of eligible), min(5, eligible)) per assessment.
# Reason priority on dedup by answer_id: flagged > extreme > random.
# Publish is blocked until every sampled row carries a per-row reviewer
# decision; there is deliberately no bulk-approve path here (§5.5).

MODERATION_BATCH_STATUSES = ("COLLECTING", "READY", "PUBLISH_REQUESTED")
MODERATION_REVIEWER_ROLES = frozenset(
    {"dept_head", "principal", "headmaster", "admin"})
_MODERATION_PRINCIPAL_ROLES = frozenset({"principal", "headmaster", "admin"})
_MODERATION_ELIGIBLE_STATUSES = ("DRAFT", "READY", "NEEDS_REVIEW")


def _moderation_parse_grade(grade_level: Any) -> Optional[int]:
    if isinstance(grade_level, bool):
        return None
    if isinstance(grade_level, int):
        return grade_level if 1 <= grade_level <= 12 else None
    if isinstance(grade_level, float) and float(grade_level).is_integer():
        grade = int(grade_level)
        return grade if 1 <= grade <= 12 else None
    grades = parse_teacher_class_ref(grade_level)
    return next(iter(grades)) if len(grades) == 1 else None


def _moderation_caller_id(caller_scope: Optional[CallerScope],
                          actor: str = "") -> str:
    if caller_scope is not None:
        person_id = str(caller_scope.person_id or "").strip()
        if person_id:
            return person_id
    return str(actor or "").strip()


def _moderation_scope_refusal(school_id: str,
                              caller_scope: CallerScope, grade: int,
                              *, batch_id: str = "") -> GradingError:
    _audit("CLASS_SCOPE_DENIED", "DENIED", caller_scope.person_id, school_id, {
        "batch_id": batch_id or None,
        "person_id": caller_scope.person_id,
        "role": caller_scope.role,
        "grade_level": grade,
    })
    return GradingError(
        "CLASS_SCOPE_DENIED",
        "That class is outside the classes assigned to you, so this "
        "moderation batch cannot be used from your session. Ask a "
        "principal or the front office to assign you that class if you "
        "need access.",
        status_code=403,
        detail={"batch_id": batch_id or None, "grade_level": grade})


def _moderation_enforce_grade_scope(school_id: str,
                                    caller_scope: Optional[CallerScope],
                                    grade: int, *,
                                    batch_id: str = "") -> None:
    if caller_scope is None:
        return
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None and grade not in allowed:
        raise _moderation_scope_refusal(
            school_id, caller_scope, grade, batch_id=batch_id)


def _moderation_batch_row(school_id: str,
                          batch_id: str) -> Optional[dict[str, Any]]:
    ensure_schema()
    return _fetch_one(
        "SELECT * FROM moderation_batches "
        "WHERE school_id=%s AND batch_id=%s",
        (school_id, str(batch_id or "").strip()))


def _moderation_require_batch(school_id: str,
                              batch_id: str) -> dict[str, Any]:
    row = _moderation_batch_row(school_id, batch_id)
    if row is None:
        raise GradingError(
            "MODERATION_BATCH_NOT_FOUND",
            f"Moderation batch '{batch_id}' does not exist in this school. "
            "Create a batch for the class first, then open it here.",
            status_code=404)
    return row


def _moderation_stored_assessment_ids(row: dict[str, Any]) -> list[int]:
    raw = row.get("assessment_ids") or []
    ids: list[int] = []
    for value in raw if isinstance(raw, list) else []:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return ids


def _moderation_counts(school_id: str,
                       batch_id: str) -> tuple[int, int]:
    row = _fetch_one(
        "SELECT COUNT(*) AS sample_size, "
        "COUNT(reviewer_id) AS reviewed_count FROM moderation_reviews "
        "WHERE school_id=%s AND batch_id=%s",
        (school_id, batch_id))
    if row is None:
        return 0, 0
    return int(row.get("sample_size") or 0), int(row.get("reviewed_count") or 0)


def _moderation_batch_summary(row: dict[str, Any], *,
                              sample_size: Optional[int] = None,
                              reviewed_count: Optional[int] = None
                              ) -> dict[str, Any]:
    if sample_size is None or reviewed_count is None:
        derived_sample, derived_reviewed = _moderation_counts(
            str(row.get("school_id") or "default"), str(row.get("batch_id")))
        sample_size = derived_sample if sample_size is None else sample_size
        reviewed_count = (derived_reviewed if reviewed_count is None
                          else reviewed_count)
    return {
        "batch_id": str(row.get("batch_id")),
        "status": str(row.get("status") or ""),
        "grade_level": (int(row["grade_level"])
                        if row.get("grade_level") is not None else None),
        "assessment_ids": _moderation_stored_assessment_ids(row),
        "created_by": str(row.get("created_by") or ""),
        "seed": str(row.get("seed") or ""),
        "total_submissions": int(row.get("total_submissions") or 0),
        "sample_size": int(sample_size),
        "reviewed_count": int(reviewed_count),
        "created_at": _jsonable(row.get("created_at")),
        "updated_at": _jsonable(row.get("updated_at")),
    }


def _moderation_items(school_id: str,
                      batch: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _fetch(
        "SELECT r.batch_id, r.answer_id, r.submission_id, r.student_id, "
        "r.assessment_id, r.score AS sample_score, r.reason, "
        "r.reviewer_id, r.decision, r.adjusted_score, r.review_note, "
        "r.reviewed_at, a.score AS current_score "
        "FROM moderation_reviews r "
        "LEFT JOIN grading_answers a ON a.school_id=r.school_id "
        "AND a.answer_id=r.answer_id "
        "WHERE r.school_id=%s AND r.batch_id=%s",
        (school_id, str(batch.get("batch_id"))))
    order = {assessment_id: index for index, assessment_id
             in enumerate(_moderation_stored_assessment_ids(batch))}
    rows.sort(key=lambda r: (order.get(int(r["assessment_id"]), len(order)),
                             int(r["answer_id"])))
    items: list[dict[str, Any]] = []
    for row in rows:
        snapshot = _num(row.get("sample_score"))
        current = _num(row.get("current_score"))
        items.append({
            "batch_id": str(row.get("batch_id")),
            "submission_id": int(row["submission_id"]),
            "answer_id": int(row["answer_id"]),
            "student_id": int(row["student_id"]),
            "assessment_id": int(row["assessment_id"]),
            "score": current if current is not None else snapshot,
            "sample_score": snapshot,
            "current_score": current,
            "reason": str(row.get("reason") or ""),
            "reviewer_id": (str(row["reviewer_id"])
                            if row.get("reviewer_id") else None),
            "decision": (str(row["decision"])
                         if row.get("decision") else None),
            "adjusted_score": _num(row.get("adjusted_score")),
            "review_note": str(row.get("review_note") or ""),
            "reviewed_at": _jsonable(row.get("reviewed_at")),
        })
    return items


def _moderation_eligible_rows(school_id: str, grade: int,
                              assessment_ids: list[int]
                              ) -> list[dict[str, Any]]:
    return _fetch(
        "SELECT s.submission_id, s.student_id, s.assessment_id, "
        "s.status, a.answer_id, a.score, a.max_score "
        "FROM grading_submissions s "
        "JOIN grading_answers a ON a.submission_id=s.submission_id "
        "AND a.school_id=s.school_id "
        "JOIN students st ON st.student_id=s.student_id "
        "AND st.school_id=s.school_id "
        "WHERE s.school_id=%s AND st.grade_level=%s "
        "AND s.assessment_id=ANY(%s) AND s.status=ANY(%s) "
        "AND a.score IS NOT NULL "
        "ORDER BY s.assessment_id, a.answer_id",
        (school_id, grade, list(assessment_ids),
         list(_MODERATION_ELIGIBLE_STATUSES)))


def _moderation_compute_sample(rows: list[dict[str, Any]],
                               assessment_ids: list[int],
                               seed: str) -> list[dict[str, Any]]:
    """Pure sampling rule (§5.5); deterministic for a given seed."""
    rng = random.Random(str(seed))
    grouped: dict[int, list[dict[str, Any]]] = {
        int(a): [] for a in assessment_ids}
    for row in rows:
        grouped.setdefault(int(row["assessment_id"]), []).append(row)
    sample: list[dict[str, Any]] = []
    for assessment_id in assessment_ids:
        group = sorted(grouped.get(int(assessment_id), []),
                       key=lambda r: int(r["answer_id"]))
        if not group:
            continue
        scores = [float(r["score"]) for r in group
                  if r.get("score") is not None]
        flagged: set[int] = set()
        if len(scores) >= 5:
            mean = statistics.fmean(scores)
            spread = statistics.pstdev(scores) if len(scores) > 1 else 0.0
            if spread > 0:
                flagged = {
                    int(r["answer_id"]) for r in group
                    if r.get("score") is not None
                    and abs(float(r["score"]) - mean) > 2 * spread
                }
        extreme: set[int] = set()
        for candidate in sorted(
                group, key=lambda r: (-float(r["score"]),
                                      int(r["answer_id"])))[:3]:
            extreme.add(int(candidate["answer_id"]))
        for candidate in sorted(
                group, key=lambda r: (float(r["score"]),
                                      int(r["answer_id"])))[:3]:
            extreme.add(int(candidate["answer_id"]))
        chosen: dict[int, str] = {}
        for row in group:
            answer_id = int(row["answer_id"])
            if answer_id in flagged:
                chosen[answer_id] = "flagged"
        for row in group:
            answer_id = int(row["answer_id"])
            if answer_id in extreme and answer_id not in chosen:
                chosen[answer_id] = "extreme"
        target = min(len(group),
                     max((len(group) + 4) // 5, min(5, len(group))))
        needed = target - len(chosen)
        if needed > 0:
            remainder = [r for r in group
                         if int(r["answer_id"]) not in chosen]
            for row in rng.sample(remainder, needed):
                chosen[int(row["answer_id"])] = "random"
        for row in group:
            answer_id = int(row["answer_id"])
            if answer_id not in chosen:
                continue
            sample.append({
                "submission_id": int(row["submission_id"]),
                "answer_id": answer_id,
                "student_id": int(row["student_id"]),
                "assessment_id": int(row["assessment_id"]),
                "score": _num(row.get("score")),
                "reason": chosen[answer_id],
            })
    return sample


def _moderation_normalise_assessment_ids(raw: Any) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, (int, str)) and not isinstance(raw, bool):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise GradingError(
            "INVALID_ASSESSMENT_IDS",
            "assessment_ids must be a list of assessment ids. Pick the "
            "assessments to moderate and try again.",
            status_code=422)
    ids: list[int] = []
    for value in raw:
        if isinstance(value, bool):
            raise GradingError(
                "INVALID_ASSESSMENT_IDS",
                "assessment_ids must be assessment id numbers. Pick the "
                "assessments to moderate and try again.",
                status_code=422)
        try:
            assessment_id = int(value)
        except (TypeError, ValueError):
            raise GradingError(
                "INVALID_ASSESSMENT_IDS",
                "assessment_ids must be assessment id numbers. Pick the "
                "assessments to moderate and try again.",
                status_code=422) from None
        if assessment_id not in ids:
            ids.append(assessment_id)
    return ids


@school_scoped
def create_moderation_batch(school_id: str, *, grade_level: Any,
                            assessment_ids: Any,
                            caller_scope: Optional[CallerScope] = None,
                            actor: str = "", seed: Any = None
                            ) -> dict[str, Any]:
    """Create a COLLECTING moderation batch with its seeded sample (§5.5)."""
    ensure_schema()
    grade = _moderation_parse_grade(grade_level)
    if grade is None:
        raise GradingError(
            "INVALID_GRADE_LEVEL",
            "A single grade level is needed to create a moderation batch. "
            "Pass the class grade (for example 3 or \"Grade 3\") and try "
            "again.",
            status_code=422)
    ids = _moderation_normalise_assessment_ids(assessment_ids)
    if not ids:
        raise GradingError(
            "INVALID_ASSESSMENT_IDS",
            "Pick at least one assessment to moderate. Create the batch "
            "again with the assessments whose marks are to be checked.",
            status_code=422)
    _moderation_enforce_grade_scope(school_id, caller_scope, grade)
    created_by = _moderation_caller_id(caller_scope, actor) or "grading"
    seed_text = str(seed).strip()[:128] if seed is not None else ""
    if not seed_text:
        seed_text = uuid.uuid4().hex
    rows = _moderation_eligible_rows(school_id, grade, ids)
    if not rows:
        raise GradingError(
            "NO_ELIGIBLE_SUBMISSIONS",
            "There are no draft marks to moderate for that class and "
            "assessment selection yet. Import or grade the marks first, "
            "then create the moderation batch.",
            status_code=409)
    sample = _moderation_compute_sample(rows, ids, seed_text)
    total_submissions = len({int(r["submission_id"]) for r in rows})
    batch_id = ""
    for _attempt in range(5):
        candidate = f"mod-{uuid.uuid4().hex}"
        if _moderation_batch_row(school_id, candidate) is None:
            batch_id = candidate
            break
    if not batch_id:
        raise GradingError(
            "MODERATION_BATCH_ID_COLLISION",
            "A moderation batch id could not be allocated. Try creating "
            "the batch again.",
            status_code=409)
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO moderation_batches "
                "(batch_id, school_id, grade_level, assessment_ids, "
                "created_by, status, seed, total_submissions) "
                "VALUES (%s,%s,%s,%s,%s,'COLLECTING',%s,%s)",
                (batch_id, school_id, grade, _json(ids),
                 created_by[:128], seed_text, total_submissions))
            for item in sample:
                cur.execute(
                    "INSERT INTO moderation_reviews "
                    "(batch_id, school_id, answer_id, submission_id, "
                    "student_id, assessment_id, score, reason) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (batch_id, school_id, item["answer_id"],
                     item["submission_id"], item["student_id"],
                     item["assessment_id"], item["score"], item["reason"]))
        conn.commit()
    finally:
        conn.close()
    _audit("MODERATION_BATCH_CREATED", "COLLECTING", created_by, school_id, {
        "batch_id": batch_id,
        "grade_level": grade,
        "assessment_ids": ids,
        "seed": seed_text,
        "total_submissions": total_submissions,
        "sample_size": len(sample),
    })
    return {
        "batch_id": batch_id,
        "status": "COLLECTING",
        "school_id": school_id,
        "grade_level": grade,
        "assessment_ids": ids,
        "created_by": created_by,
        "seed": seed_text,
        "total_submissions": total_submissions,
        "sample_size": len(sample),
        "reviewed_count": 0,
        "sample": sample,
    }


@school_scoped
def list_moderation_batches(school_id: str, *,
                            grade_level: Any = None,
                            caller_scope: Optional[CallerScope] = None
                            ) -> dict[str, Any]:
    """Batches in the caller's Step 0 scope, newest first (§5.5/§5.6)."""
    ensure_schema()
    grade_filter: Optional[int] = None
    if grade_level is not None and str(grade_level).strip() != "":
        grade_filter = _moderation_parse_grade(grade_level)
        if grade_filter is None:
            return {"batches": []}
    allowed = resolve_allowed_grades(school_id, caller_scope)
    if allowed is not None:
        if grade_filter is not None and grade_filter not in allowed:
            return {"batches": []}
        if not allowed:
            return {"batches": []}
    where = "WHERE school_id=%s"
    params: list[Any] = [school_id]
    if grade_filter is not None:
        where += " AND grade_level=%s"
        params.append(grade_filter)
    if allowed is not None:
        where += " AND grade_level=ANY(%s)"
        params.append(sorted(allowed))
    rows = _fetch(
        "SELECT b.*, "
        "(SELECT COUNT(*) FROM moderation_reviews r "
        " WHERE r.school_id=b.school_id AND r.batch_id=b.batch_id) "
        "AS sample_size, "
        "(SELECT COUNT(*) FROM moderation_reviews r "
        " WHERE r.school_id=b.school_id AND r.batch_id=b.batch_id "
        " AND r.reviewer_id IS NOT NULL) AS reviewed_count "
        f"FROM moderation_batches b {where} "
        "ORDER BY b.created_at DESC, b.batch_id DESC",
        params)
    return {"batches": [
        _moderation_batch_summary(
            row, sample_size=int(row.get("sample_size") or 0),
            reviewed_count=int(row.get("reviewed_count") or 0))
        for row in rows]}


@school_scoped
def get_moderation_batch(school_id: str, batch_id: str, *,
                         caller_scope: Optional[CallerScope] = None
                         ) -> dict[str, Any]:
    """One batch with its per-row moderation record and progress."""
    batch = _moderation_require_batch(school_id, batch_id)
    grade = int(batch["grade_level"])
    _moderation_enforce_grade_scope(
        school_id, caller_scope, grade, batch_id=str(batch["batch_id"]))
    items = _moderation_items(school_id, batch)
    reviewed = sum(1 for item in items if item.get("reviewer_id"))
    summary = _moderation_batch_summary(
        batch, sample_size=len(items), reviewed_count=reviewed)
    return {
        **summary,
        "school_id": school_id,
        "items": items,
        "sample": items,
        "progress": {
            "sample_size": len(items),
            "reviewed_count": reviewed,
            "remaining_count": max(0, len(items) - reviewed),
            "complete": bool(items) and reviewed >= len(items),
            "total_submissions": summary["total_submissions"],
        },
    }


@school_scoped
def review_moderation_item(school_id: str, batch_id: str, *,
                           answer_id: int, decision: str,
                           new_score: Optional[float] = None,
                           note: Optional[str] = None,
                           caller_scope: Optional[CallerScope] = None,
                           actor: str = "") -> dict[str, Any]:
    """Record one reviewer's confirm/adjust decision for a sampled row.

    The maker (batch creator) can never review their own sample; beyond
    the route gate only dept_head / principal / headmaster / admin may
    review.  ``adjust`` updates the draft answer through the markbook
    cell-edit path (published submissions are refused there.)  When the
    last sampled row is decided the batch flips COLLECTING -> READY.
    """
    ensure_schema()
    batch = _moderation_require_batch(school_id, batch_id)
    batch_id = str(batch["batch_id"])
    reviewer_id = _moderation_caller_id(caller_scope, actor)
    creator = str(batch.get("created_by") or "")
    if reviewer_id and creator and reviewer_id == creator:
        _audit("MODERATION_REVIEW_REFUSED", "DENIED", reviewer_id, school_id, {
            "batch_id": batch_id,
            "answer_id": int(answer_id),
            "refusal_code": "MODERATION_MAKER_REFUSED",
            "created_by": creator,
        })
        raise GradingError(
            "MODERATION_MAKER_REFUSED",
            "You created this moderation batch, so you cannot also review "
            "its sample — a second person has to check it (maker ≠ "
            "checker). Nothing was changed. Ask a dept head or a "
            "principal to review the sampled rows.",
            status_code=403,
            detail={"batch_id": batch_id, "answer_id": int(answer_id)})
    role = (str(caller_scope.role or "").strip().lower()
            if caller_scope is not None else "")
    if caller_scope is not None and role not in MODERATION_REVIEWER_ROLES:
        _audit("MODERATION_REVIEW_REFUSED", "DENIED", reviewer_id, school_id, {
            "batch_id": batch_id,
            "answer_id": int(answer_id),
            "refusal_code": "MODERATION_REVIEWER_ROLE_REFUSED",
            "reviewer_role": role,
        })
        raise GradingError(
            "MODERATION_REVIEWER_ROLE_REFUSED",
            "Only a dept head, principal, headmaster or admin can review "
            "a moderation sample. Nothing was changed. Ask a dept head "
            "or a principal to check the sampled rows.",
            status_code=403,
            detail={"batch_id": batch_id, "answer_id": int(answer_id)})
    _moderation_enforce_grade_scope(
        school_id, caller_scope, int(batch["grade_level"]),
        batch_id=batch_id)
    clean_decision = str(decision or "").strip().lower()
    if clean_decision not in {"confirm", "adjust"}:
        raise GradingError(
            "INVALID_MODERATION_DECISION",
            "decision must be \"confirm\" or \"adjust\". Confirm accepts "
            "the sampled mark as checked; adjust changes it to new_score.",
            status_code=422)
    if clean_decision == "adjust" and new_score is None:
        raise GradingError(
            "SCORE_REQUIRED",
            "Adjusting a sampled mark needs the corrected mark in "
            "new_score. Enter the new mark and try again.",
            status_code=422)
    item_row = _fetch_one(
        "SELECT * FROM moderation_reviews "
        "WHERE school_id=%s AND batch_id=%s AND answer_id=%s",
        (school_id, batch_id, int(answer_id)))
    if item_row is None:
        raise GradingError(
            "MODERATION_ANSWER_NOT_FOUND",
            f"Answer {answer_id} is not part of moderation batch "
            f"'{batch_id}'. Open the batch and review one of its sampled "
            "rows.",
            status_code=404)
    if str(batch.get("status") or "") == "PUBLISH_REQUESTED":
        raise GradingError(
            "MODERATION_PUBLISH_REQUESTED",
            "This batch has already been sent for publish approval, so "
            "its sample can no longer be changed. Withdraw the publish "
            "proposals or create a new moderation batch if the marks "
            "change.",
            status_code=409)
    if item_row.get("reviewer_id"):
        raise GradingError(
            "MODERATION_ALREADY_REVIEWED",
            "This sampled row already has a reviewer's decision. One "
            "decision per sampled row is recorded so the moderation "
            "record shows who checked what.",
            status_code=409)
    adjusted_score: Optional[float] = None
    if clean_decision == "adjust":
        assert new_score is not None
        updated = update_markbook_cell(
            school_id, submission_id=int(item_row["submission_id"]),
            answer_id=int(answer_id), score=new_score,
            actor=reviewer_id, caller_scope=caller_scope)
        edited = next(
            (a for a in (updated.get("answers") or [])
             if int(a.get("answer_id") or 0) == int(answer_id)), None)
        adjusted_score = _num(edited.get("score")) \
            if edited is not None else float(new_score)
    clean_note = str(note or "")[:1000]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE moderation_reviews SET reviewer_id=%s, decision=%s, "
                "adjusted_score=%s, review_note=%s, reviewed_at=NOW() "
                "WHERE school_id=%s AND batch_id=%s AND answer_id=%s "
                "AND reviewer_id IS NULL",
                (reviewer_id[:128], clean_decision, adjusted_score,
                 clean_note, school_id, batch_id, int(answer_id)))
            if cur.rowcount != 1:
                raise GradingError(
                    "MODERATION_ALREADY_REVIEWED",
                    "This sampled row already has a reviewer's decision. "
                    "One decision per sampled row is recorded so the "
                    "moderation record shows who checked what.",
                    status_code=409)
        conn.commit()
    finally:
        conn.close()
    _audit("MODERATION_REVIEW_RECORDED", clean_decision.upper(), reviewer_id,
           school_id, {
               "batch_id": batch_id,
               "submission_id": int(item_row["submission_id"]),
               "answer_id": int(answer_id),
               "student_id": int(item_row["student_id"]),
               "assessment_id": int(item_row["assessment_id"]),
               "decision": clean_decision,
               "adjusted_score": adjusted_score,
               "sample_score": _num(item_row.get("score")),
           })
    sample_size, reviewed_count = _moderation_counts(school_id, batch_id)
    batch_status = str(batch.get("status") or "")
    if (sample_size and reviewed_count >= sample_size
            and batch_status == "COLLECTING"):
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE moderation_batches SET status='READY', "
                    "updated_at=NOW() WHERE school_id=%s AND batch_id=%s "
                    "AND status='COLLECTING'",
                    (school_id, batch_id))
            conn.commit()
        finally:
            conn.close()
        batch_status = "READY"
        _audit("MODERATION_BATCH_READY", "READY", reviewer_id, school_id, {
            "batch_id": batch_id,
            "sample_size": sample_size,
            "reviewed_count": reviewed_count,
        })
    refreshed = _moderation_require_batch(school_id, batch_id)
    item = next((entry for entry in _moderation_items(school_id, refreshed)
                 if entry["answer_id"] == int(answer_id)), None)
    if item is None:  # pragma: no cover - row was just updated above
        raise GradingError(
            "MODERATION_ANSWER_NOT_FOUND",
            "The reviewed row could not be reloaded. Refresh the batch "
            "and check its moderation record.",
            status_code=404)
    return {
        **item,
        "item": item,
        "reviewed_count": reviewed_count,
        "sample_size": sample_size,
        "batch_status": batch_status,
        "status": batch_status,
    }


@school_scoped
def request_moderation_publish(school_id: str, batch_id: str, *,
                               caller_scope: Optional[CallerScope] = None,
                               actor: str = "",
                               approval_store: Any = None
                               ) -> dict[str, Any]:
    """Stage a publish approval for every eligible submission (§5.6).

    Requires a READY (sample-complete) batch and a caller who is the
    batch creator or a principal/headmaster/admin.  Each submission is
    staged through :func:`publish_submission` with
    ``actor=batch.created_by`` and the moderation ``batch_id`` stamped
    into the payload, so the existing execute-batch selection by
    ``payload.batch_id`` runs the batch — and Step 0 maker≠checker then
    blocks the creating teacher from executing their own batch.
    """
    ensure_schema()
    if approval_store is None:
        raise GradingError(
            "MODERATION_APPROVAL_STORE_MISSING",
            "Publish approvals cannot be staged right now. Try again "
            "once the approval service is back.",
            status_code=500)
    batch = _moderation_require_batch(school_id, batch_id)
    batch_id = str(batch["batch_id"])
    _moderation_enforce_grade_scope(
        school_id, caller_scope, int(batch["grade_level"]),
        batch_id=batch_id)
    caller_id = _moderation_caller_id(caller_scope, actor)
    role = (str(caller_scope.role or "").strip().lower()
            if caller_scope is not None else "")
    is_creator = bool(caller_id and caller_id == str(batch.get("created_by")))
    is_principal = role in _MODERATION_PRINCIPAL_ROLES
    if caller_scope is not None and not (is_creator or is_principal):
        _audit("MODERATION_PUBLISH_REFUSED", "DENIED", caller_id, school_id, {
            "batch_id": batch_id,
            "refusal_code": "MODERATION_PUBLISH_FORBIDDEN",
            "created_by": str(batch.get("created_by") or ""),
            "caller_role": role,
        })
        raise GradingError(
            "MODERATION_PUBLISH_FORBIDDEN",
            "Only the teacher who created this moderation batch, or a "
            "principal, can send it for publish approval. Nothing was "
            "staged. Ask the batch creator or a principal to request "
            "the publish.",
            status_code=403,
            detail={"batch_id": batch_id})
    sample_size, reviewed_count = _moderation_counts(school_id, batch_id)
    complete = (bool(sample_size) and reviewed_count >= sample_size
                and str(batch.get("status") or "") == "READY")
    if not complete:
        raise GradingError(
            "MODERATION_SAMPLE_INCOMPLETE",
            f"The moderation sample is not complete ({reviewed_count} of "
            f"{sample_size} sampled rows reviewed), so the batch cannot "
            "be published yet. A dept head or principal needs to review "
            "every sampled row first.",
            status_code=409,
            detail={"batch_id": batch_id,
                    "sample_size": sample_size,
                    "reviewed_count": reviewed_count,
                    "status": str(batch.get("status") or "")})
    rows = _fetch(
        "SELECT DISTINCT s.submission_id "
        "FROM grading_submissions s "
        "JOIN students st ON st.student_id=s.student_id "
        "AND st.school_id=s.school_id "
        "WHERE s.school_id=%s AND st.grade_level=%s "
        "AND s.assessment_id=ANY(%s) AND s.status=ANY(%s) "
        "ORDER BY s.submission_id",
        (school_id, int(batch["grade_level"]),
         _moderation_stored_assessment_ids(batch),
         list(_MODERATION_ELIGIBLE_STATUSES)))
    approval_ids: list[str] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        submission_id = int(row["submission_id"])
        try:
            result = publish_submission(
                school_id, submission_id,
                actor=str(batch.get("created_by") or caller_id),
                approval_store=approval_store,
                caller_scope=caller_scope, batch_id=batch_id)
        except GradingError as exc:
            skipped.append({"submission_id": submission_id,
                            "code": exc.code, "message": exc.message})
            continue
        payload = result.get("payload") or {}
        if (result.get("status") == "PENDING_APPROVAL"
                and result.get("approval_id")
                and str(payload.get("batch_id") or "") == batch_id):
            approval_ids.append(str(result["approval_id"]))
        elif result.get("status") == "PENDING_APPROVAL":
            skipped.append({"submission_id": submission_id,
                            "code": "ALREADY_PENDING_APPROVAL"})
        elif result.get("status") == "PUBLISHED":
            skipped.append({"submission_id": submission_id,
                            "code": "ALREADY_PUBLISHED"})
    if not approval_ids:
        _audit("MODERATION_PUBLISH_REFUSED", "DENIED", caller_id, school_id, {
            "batch_id": batch_id,
            "refusal_code": "MODERATION_PUBLISH_NOT_READY",
            "skipped": skipped,
        })
        raise GradingError(
            "MODERATION_PUBLISH_NOT_READY",
            "None of the batch's submissions could be sent for publish "
            "approval because their marks still need moderation. Resolve "
            "the flagged answers, then request the publish again.",
            status_code=409,
            detail={"batch_id": batch_id, "skipped": skipped})
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE moderation_batches SET status='PUBLISH_REQUESTED', "
                "updated_at=NOW() WHERE school_id=%s AND batch_id=%s "
                "AND status='READY'",
                (school_id, batch_id))
        conn.commit()
    finally:
        conn.close()
    _audit("MODERATION_PUBLISH_REQUESTED", "PUBLISH_REQUESTED", caller_id,
           school_id, {
               "batch_id": batch_id,
               "approval_ids": approval_ids,
               "count": len(approval_ids),
               "skipped_count": len(skipped),
               "created_by": str(batch.get("created_by") or ""),
           })
    return {
        "batch_id": batch_id,
        "status": "PUBLISH_REQUESTED",
        "approval_ids": approval_ids,
        "count": len(approval_ids),
        "skipped": skipped,
    }


@school_scoped
def export_markbook(school_id: str, *, grade_level: Any,
                    caller_scope: Optional[CallerScope] = None
                    ) -> dict[str, Any]:
    """Published-only markbook rows for one grade, in caller scope (§5.6)."""
    ensure_schema()
    grade = _moderation_parse_grade(grade_level)
    echo: Any = grade if grade is not None else grade_level
    rows: list[dict[str, Any]] = []
    if grade is not None:
        allowed = resolve_allowed_grades(school_id, caller_scope)
        if allowed is None or grade in allowed:
            fetched = _fetch(
                "SELECT s.submission_id, s.student_id, "
                "st.first_name, st.last_name, ga.title AS assessment_title, "
                "COALESCE(s.total_score, ans.score_sum) AS score, "
                "COALESCE(s.max_score, ans.max_sum) AS max_marks, s.status "
                "FROM grading_submissions s "
                "JOIN students st ON st.student_id=s.student_id "
                "AND st.school_id=s.school_id "
                "JOIN grading_assessments ga "
                "ON ga.assessment_id=s.assessment_id "
                "AND ga.school_id=s.school_id "
                "LEFT JOIN ("
                "  SELECT school_id, submission_id, SUM(score) AS score_sum, "
                "  SUM(max_score) AS max_sum FROM grading_answers "
                "  GROUP BY school_id, submission_id"
                ") ans ON ans.school_id=s.school_id "
                "AND ans.submission_id=s.submission_id "
                "WHERE s.school_id=%s AND st.grade_level=%s "
                "AND s.status='PUBLISHED' "
                "ORDER BY ga.title, st.last_name, st.first_name, "
                "st.student_id, s.submission_id",
                (school_id, grade))
            rows = [{
                "student_id": int(row["student_id"]),
                "student_name": _markbook_student_display(row),
                "assessment_title": str(row.get("assessment_title") or ""),
                "score": _num(row.get("score")),
                "max_marks": _num(row.get("max_marks")),
                "status": str(row.get("status") or "PUBLISHED"),
            } for row in fetched]
    caller_id = _moderation_caller_id(caller_scope)
    _audit("MARKBOOK_EXPORTED", "EXPORTED", caller_id, school_id, {
        "grade_level": echo,
        "row_count": len(rows),
    })
    return {"status": "OK", "grade_level": echo, "rows": rows,
            "count": len(rows)}
