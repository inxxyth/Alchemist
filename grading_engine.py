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

import csv
import hashlib
import io
import json
import os
import re
import statistics
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Optional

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
def get_assessment(school_id: str, assessment_id: int) -> Optional[dict[str, Any]]:
    assessment = _fetch_one(
        "SELECT * FROM grading_assessments WHERE school_id=%s AND assessment_id=%s",
        (school_id, assessment_id),
    )
    if assessment is None:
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
                     limit: int = 100) -> list[dict[str, Any]]:
    clauses = ["a.school_id = %s"]
    params: list[Any] = [school_id]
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
def get_submission(school_id: str, submission_id: int) -> Optional[dict[str, Any]]:
    submission = _fetch_one(
        "SELECT * FROM grading_submissions WHERE school_id=%s AND submission_id=%s",
        (school_id, submission_id),
    )
    if submission is None:
        return None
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
                     limit: int = 100) -> list[dict[str, Any]]:
    clauses = ["s.school_id = %s"]
    params: list[Any] = [school_id]
    if assessment_id is not None:
        clauses.append("s.assessment_id = %s")
        params.append(int(assessment_id))
    if status:
        clauses.append("s.status = %s")
        params.append(str(status).strip().upper())
    params.append(max(1, min(int(limit), 500)))
    rows = _fetch(
        """
        SELECT s.*, a.title AS assessment_title, a.subject, a.grade_level
          FROM grading_submissions s
          JOIN grading_assessments a ON a.assessment_id=s.assessment_id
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
                  reason: str) -> dict[str, Any]:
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
                       actor: str, approval_store: Any) -> dict[str, Any]:
    """Stage ``PUBLISH_GRADING_RESULT`` — never publish directly."""
    submission = _require_submission(school_id, submission_id)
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
                if resolution == "REJECTED":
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
                  limit: int = 100) -> list[dict[str, Any]]:
    status = str(status or "NEEDS_REVIEW").strip().upper()
    rows = _fetch(
        """
        SELECT submission_id, assessment_id, student_id, status, total_score,
               max_score, percentage, confidence, final_grade,
               requires_human_review, review_reasons, anomaly_reasons,
               created_at, graded_at
          FROM grading_submissions
         WHERE school_id=%s AND status=%s
         ORDER BY created_at ASC, submission_id ASC
         LIMIT %s
        """,
        (school_id, status, max(1, min(int(limit), 500))),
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
