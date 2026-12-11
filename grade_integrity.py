"""Grade-integrity assurance above Alef, Arabits and Lunero.

The audited competitor failures are concrete:

* a 67% score cap when every answer is correct;
* a 0% auto-submit when items are left blank;
* adaptive progression dead-ends and Arabits microphone lockups;
* unvalidated handwritten-Arabic OCR (CER) silently misgrading weak students;
* paper scans that need human triage before any model grades them.

``audit_submission_batch`` detects all five and stamps a human-adjudication SLA.
``compute_vendor_accuracy_benchmark`` is the "validation-as-a-product" harness.
``export_alef_teacher_plan`` is the teacher-side Alef liberator.
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import audit_log

try:
    import psycopg2
except Exception:  # pragma: no cover
    psycopg2 = None

from db_config import pg_connect
from tenant_context import school_scoped

PG_CONNECT_TIMEOUT = 3

ANOMALY_BLANK = "ALEF_BLANK_SUBMISSION_SUSPECT"
ANOMALY_CAP = "SYSTEMIC_SCORING_CAP_SUSPECT"
ANOMALY_PROGRESSION = "ALEF_PROGRESSION_LOCK_SUSPECT"
ANOMALY_ARABIC_CER = "ARABIC_CER_HIGH_RISK"
ANOMALY_SCAN = "SCAN_TRIAGE_MANUAL_REQUIRED"

ANOMALY_TYPES = (
    ANOMALY_BLANK,
    ANOMALY_CAP,
    ANOMALY_PROGRESSION,
    ANOMALY_ARABIC_CER,
    ANOMALY_SCAN,
)

_GRADE_DDL = """
CREATE TABLE IF NOT EXISTS grade_submissions (
    submission_id       BIGSERIAL PRIMARY KEY,
    school_id           VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id          BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    course_code         VARCHAR(64) NOT NULL,
    assessment_ref      VARCHAR(128) NOT NULL,
    source_system       VARCHAR(32) NOT NULL DEFAULT 'manual',
    raw_score           NUMERIC(6,2) NOT NULL,
    max_score           NUMERIC(6,2) NOT NULL DEFAULT 100.00,
    historical_mean     NUMERIC(6,2),
    attempt_count       SMALLINT NOT NULL DEFAULT 1,
    progression_locked  BOOLEAN NOT NULL DEFAULT FALSE,
    mic_permission_fail BOOLEAN NOT NULL DEFAULT FALSE,
    arabic_script_flag  BOOLEAN NOT NULL DEFAULT FALSE,
    ocr_cer_estimate    NUMERIC(5,4),
    scan_legibility     NUMERIC(5,4),
    anomaly_status      VARCHAR(32) NOT NULL DEFAULT 'CLEAN',
    anomaly_reasons     JSONB NOT NULL DEFAULT '[]',
    sla_due_at          TIMESTAMPTZ,
    adjudicated_by      VARCHAR(128),
    adjudicated_at      TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grade_submissions_source_check CHECK (
        source_system IN ('alef','arabits','lunero','manual','sis','igcse_ib_rubric')
    )
);
CREATE INDEX IF NOT EXISTS idx_grade_submissions_school_status ON grade_submissions (school_id, anomaly_status);
"""

_grade_schema_ready = False


def _connect():
    """Query connection (Phase C5): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _connect_owner():
    """Owner connection for DDL only (Phase C5): the runtime role holds
    DML grants only, so schema bootstrap must stay on the migrator."""
    if psycopg2 is None:
        raise RuntimeError("psycopg2 is not available")
    return pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)


def ensure_grade_schema(force: bool = False) -> None:
    global _grade_schema_ready
    if _grade_schema_ready and not force:
        return
    conn = _connect_owner()
    try:
        with conn.cursor() as cur:
            cur.execute(_GRADE_DDL)
        conn.commit()
    finally:
        conn.close()
    _grade_schema_ready = True


def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pct(submission: dict[str, Any]) -> float:
    explicit = _num(submission.get("percentage"))
    if explicit is not None:
        return explicit
    raw = _num(submission.get("raw_score"), 0.0) or 0.0
    maximum = _num(submission.get("max_score"), 100.0) or 100.0
    if maximum <= 0:
        return 0.0
    return raw / maximum * 100.0


def _scan_meta(submission: dict[str, Any]) -> dict[str, Any]:
    nested = submission.get("scan_metadata")
    return nested if isinstance(nested, dict) else submission


def audit_submission_batch(submissions: list[dict[str, Any]], *,
                           sla_hours: int = 24) -> dict[str, Any]:
    """Detect the five audited failure modes and stamp an adjudication SLA."""
    rows = [dict(submission) for submission in (submissions or [])
            if isinstance(submission, dict)]
    now = datetime.now(timezone.utc)
    sla_due = (now + timedelta(hours=max(1, int(sla_hours)))).isoformat()

    # Pass 1: cluster scores to expose systemic caps (e.g. 67.0%).
    clusters: dict[tuple[str, str, str, float], list[int]] = {}
    for index, row in enumerate(rows):
        pct = round(_pct(row), 2)
        if 0.01 < pct < 99.99:
            key = (
                str(row.get("school_id") or "default"),
                str(row.get("course_code") or ""),
                str(row.get("assessment_ref") or ""),
                pct,
            )
            clusters.setdefault(key, []).append(index)
    capped_indices = {
        index
        for indices in clusters.values() if len(indices) >= 3
        for index in indices
    }

    counts: dict[str, int] = {name: 0 for name in ANOMALY_TYPES}
    for index, row in enumerate(rows):
        reasons: list[str] = []
        pct = _pct(row)
        historical = _num(row.get("historical_mean"))
        source = str(row.get("source_system") or "manual").lower()
        attempts = int(_num(row.get("attempt_count"), 1) or 1)

        # 1 — high performer collapsing to 0% blank or the 67% cap.
        if historical is not None and historical >= 75.0 and (
            pct <= 25.0 or 66.5 <= pct <= 67.5
        ):
            reasons.append(ANOMALY_BLANK)

        # 2 — three or more students share the same anomalous non-100 score.
        if index in capped_indices and 66.5 <= pct <= 67.5:
            reasons.append(ANOMALY_CAP)
        elif index in capped_indices:
            reasons.append(ANOMALY_CAP)

        # 3 — adaptive progression / microphone dead-end.
        if (attempts >= 3
                and source in {"alef", "arabits"}
                and (bool(row.get("progression_locked"))
                     or bool(row.get("mic_permission_fail")))):
            reasons.append(ANOMALY_PROGRESSION)

        # 4 — Arabic handwritten OCR risk.
        cer = _num(row.get("ocr_cer_estimate"))
        legibility = _num(row.get("scan_legibility"))
        if bool(row.get("arabic_script_flag")) and (
            (cer is not None and cer > 0.08)
            or (legibility is not None and legibility < 0.80)
        ):
            reasons.append(ANOMALY_ARABIC_CER)

        # 5 — paper scan needs human triage before grading.
        meta = _scan_meta(row)
        crossed = _num(meta.get("crossed_out_ratio"), 0.0) or 0.0
        if bool(meta.get("multi_handwriting_detected")) or crossed > 0.30:
            reasons.append(ANOMALY_SCAN)

        unique = list(dict.fromkeys(reasons))
        row["percentage"] = round(pct, 2)
        row["anomaly_reasons"] = unique
        row["anomaly_status"] = "ANOMALY" if unique else "CLEAN"
        row["sla_due_at"] = sla_due if unique else None
        row["requires_human_adjudication"] = bool(unique)
        for reason in unique:
            counts[reason] += 1

    anomalies = [row for row in rows if row["anomaly_status"] == "ANOMALY"]
    anomalous = len(anomalies)
    result = {
        "status": "OK",
        "audited": len(rows),
        "anomalous": anomalous,
        "flagged": anomalous,
        "clean": len(rows) - anomalous,
        "counts_by_reason": counts,
        "sla_hours": max(1, int(sla_hours)),
        "sla_due_at": sla_due,
        "submissions": rows,
        "anomalies": anomalies,
    }
    if anomalous:
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            "grade_integrity_audit",
            "ANOMALY_DETECTED",
            actor="grade_integrity",
            school_id=str(rows[0].get("school_id") or "default"),
            detail={
                "audited": len(rows),
                "anomalous": anomalous,
                "counts_by_reason": counts,
                "sla_due_at": sla_due,
            },
        )
    return result


def _pearson(xs: list[float], ys: list[float]) -> Optional[float]:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    try:
        return round(float(statistics.correlation(xs, ys)), 4)
    except Exception:
        return None


def _pick(record: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if record.get(key) not in (None, ""):
            return record[key]
    return None


def _metric_block(records: list[dict[str, Any]]) -> dict[str, Any]:
    pairs: list[tuple[float, float, float]] = []
    overturns = 0
    disputes = 0
    for record in records:
        predicted = _num(_pick(record, "predicted_score", "vendor_score",
                               "model_score", "ai_score", "raw_score"))
        human = _num(_pick(record, "human_score", "actual_score",
                           "teacher_score", "moderated_score"))
        if predicted is None or human is None:
            continue
        pairs.append((predicted, human, abs(predicted - human)))
        if bool(record.get("dispute_raised")):
            disputes += 1
            if bool(record.get("dispute_overturned")):
                overturns += 1
    if not pairs:
        return {
            "n": 0,
            "mae": None,
            "pearson_r": None,
            "dispute_overturn_rate": (round(overturns / disputes, 4)
                                      if disputes else None),
            "disputes": disputes,
        }
    actual = [p[1] for p in pairs]
    predicted = [p[0] for p in pairs]
    return {
        "n": len(pairs),
        "mae": round(sum(p[2] for p in pairs) / len(pairs), 4),
        "pearson_r": _pearson(predicted, actual),
        "mean_bias": round(sum(p - a for p, a, _e in pairs) / len(pairs), 4),
        "dispute_overturn_rate": (round(overturns / disputes, 4)
                                  if disputes else None),
        "disputes": disputes,
    }


def _cer_bucket(record: dict[str, Any]) -> str:
    cer = _num(_pick(record, "ocr_cer_estimate", "cer", "cer_estimate"), 0.0) or 0.0
    if cer <= 0.05:
        return "CER_<=5%"
    if cer <= 0.08:
        return "CER_5-8%"
    if cer <= 0.15:
        return "CER_8-15%"
    return "CER_>15%"


def compute_vendor_accuracy_benchmark(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Stratified MAE, Pearson r, CER buckets and dispute overturn rates."""
    rows = [r for r in (records or []) if isinstance(r, dict)]
    dimensions = ("source_system", "curriculum_track", "grade_level", "handwriting_tier")
    aliases = {
        "source_system": ("source_system", "source", "vendor", "system"),
        "curriculum_track": ("curriculum_track", "curriculum"),
        "grade_level": ("grade_level", "grade", "year_group"),
        "handwriting_tier": ("handwriting_tier", "handwriting", "script_tier"),
    }
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        key = tuple(str(_pick(row, *aliases[dim]) or "unspecified")
                    for dim in dimensions)
        groups.setdefault(key, []).append(row)

    strata = [
        {
            "source_system": key[0],
            "curriculum_track": key[1],
            "grade_level": key[2],
            "handwriting_tier": key[3],
            **_metric_block(group),
        }
        for key, group in sorted(groups.items())
    ]
    cer_buckets: dict[str, dict[str, Any]] = {}
    for bucket in ("CER_<=5%", "CER_5-8%", "CER_8-15%", "CER_>15%"):
        subset = [r for r in rows if _cer_bucket(r) == bucket]
        cer_buckets[bucket] = {
            "n": len(subset),
            **_metric_block(subset),
        }
    overall = _metric_block(rows)
    return {
        "status": "OK",
        "framework": "validation-as-a-product",
        "record_count": len(rows),
        "dimensions": list(dimensions),
        "overall": overall,
        "mae": overall.get("mae"),
        "pearson_r": overall.get("pearson_r"),
        "dispute_overturn_rate": overall.get("dispute_overturn_rate"),
        "strata": strata,
        "stratified": strata,
        "cer_buckets": cer_buckets,
    }


def export_alef_teacher_plan(submissions: list[dict[str, Any]]) -> dict[str, Any]:
    """Turn trapped Alef/Arabits attempts into a clean teacher planning pack.

    Separates students blocked by progression locks or microphone failures from
    students with a genuine concept gap (low score without a system fault).
    """
    rows = [dict(r) for r in (submissions or []) if isinstance(r, dict)]
    by_student: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("source_student_id") or row.get("student_id")
                  or row.get("student_name") or "unknown")
        entry = by_student.setdefault(key, {
            "student_key": key,
            "student_name": row.get("student_name") or row.get("student_id") or key,
            "course_code": row.get("course_code"),
            "attempts": [],
            "blocked_attempts": [],
            "concept_gaps": [],
        })
        pct = round(_pct(row), 2)
        attempt = {
            "assessment_ref": row.get("assessment_ref"),
            "percentage": pct,
            "attempt_count": int(_num(row.get("attempt_count"), 1) or 1),
            "source_system": row.get("source_system") or "alef",
        }
        entry["attempts"].append(attempt)
        blocked = (
            bool(row.get("progression_locked"))
            or bool(row.get("mic_permission_fail"))
        )
        if blocked:
            entry["blocked_attempts"].append(attempt)
        elif pct < 50.0:
            entry["concept_gaps"].append(attempt)

    students_out: list[dict[str, Any]] = []
    csv_rows: list[dict[str, Any]] = []
    blocked_count = 0
    gap_count = 0
    for entry in by_student.values():
        blocked_count += len(entry["blocked_attempts"])
        gap_count += len(entry["concept_gaps"])
        if entry["blocked_attempts"]:
            action = "SYSTEM_UNBLOCK_FIRST"
            recommendation = ("Do not reteach yet: unlock progression or repair "
                              "microphone permission before judging mastery.")
        elif entry["concept_gaps"]:
            action = "RETEACH_CONCEPT"
            recommendation = "Plan a targeted reteach for the lowest-scoring concept."
        else:
            action = "NO_ACTION"
            recommendation = "No system block or concept gap detected."
        entry["recommended_action"] = action
        entry["recommendation"] = recommendation
        students_out.append(entry)
        csv_rows.append({
            "student_key": entry["student_key"],
            "student_name": entry["student_name"],
            "course_code": entry.get("course_code"),
            "blocked_attempts": len(entry["blocked_attempts"]),
            "concept_gaps": len(entry["concept_gaps"]),
            "recommended_action": action,
            "recommendation": recommendation,
        })

    return {
        "status": "OK",
        "students": students_out,
        "teacher_plan": students_out,
        "csv_rows": csv_rows,
        "summary_rows": csv_rows,
        "json_rows": json.loads(json.dumps(students_out, default=str)),
        "blocked_attempt_count": blocked_count,
        "concept_gap_count": gap_count,
        "note": ("Teacher planning export only — no score is changed and no "
                 "student is labelled by the system."),
    }


@school_scoped
def insert_grade_submission(submission: dict[str, Any],
                            school_id: str = "default") -> dict[str, Any]:
    """Persist one grade row (used by the rubric engine endpoint)."""
    ensure_grade_schema()
    student_id = submission.get("student_id")
    if student_id in (None, ""):
        raise ValueError("student_id is required to persist a grade submission")
    reasons = submission.get("anomaly_reasons") or []
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO grade_submissions (
                    school_id, student_id, course_code, assessment_ref,
                    source_system, raw_score, max_score, historical_mean,
                    attempt_count, progression_locked, mic_permission_fail,
                    arabic_script_flag, ocr_cer_estimate, scan_legibility,
                    anomaly_status, anomaly_reasons, sla_due_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                RETURNING submission_id, school_id, student_id, course_code,
                          assessment_ref, source_system, raw_score, max_score,
                          anomaly_status, anomaly_reasons, sla_due_at, created_at
                """,
                (
                    str(submission.get("school_id") or school_id)[:64],
                    int(student_id),
                    str(submission.get("course_code") or "RUBRIC")[:64],
                    str(submission.get("assessment_ref") or "rubric-evaluation")[:128],
                    str(submission.get("source_system") or "igcse_ib_rubric")[:32],
                    float(submission.get("raw_score") or 0),
                    float(submission.get("max_score") or 100),
                    _num(submission.get("historical_mean")),
                    int(_num(submission.get("attempt_count"), 1) or 1),
                    bool(submission.get("progression_locked", False)),
                    bool(submission.get("mic_permission_fail", False)),
                    bool(submission.get("arabic_script_flag", False)),
                    _num(submission.get("ocr_cer_estimate")),
                    _num(submission.get("scan_legibility")),
                    str(submission.get("anomaly_status") or "CLEAN")[:32],
                    json.dumps(reasons, default=str),
                    submission.get("sla_due_at"),
                ),
            )
            cols = [d[0] for d in cur.description]
            row = dict(zip(cols, cur.fetchone()))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    for key in ("raw_score", "max_score"):
        if row.get(key) is not None:
            row[key] = float(row[key])
    if row.get("sla_due_at"):
        row["sla_due_at"] = row["sla_due_at"].isoformat()
    if row.get("created_at"):
        row["created_at"] = row["created_at"].isoformat()
    return row
