"""Epic 3 — grade integrity, scan triage and Alef teacher export."""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

from fastapi.testclient import TestClient

import grade_integrity
import main
import scan_triage
import security


def _batch() -> list[dict]:
    rows = []
    for index in range(3):
        rows.append({
            "school_id": "integrity_school",
            "student_id": 100 + index,
            "source_student_id": f"S-{index}",
            "course_code": "MATH-7",
            "assessment_ref": "ALEF-Q1",
            "source_system": "alef",
            "raw_score": 67,
            "max_score": 100,
            "historical_mean": 86,
            "attempt_count": 1,
        })
    rows.extend([
        {   # high performer -> 0% auto-submit
            "school_id": "integrity_school", "student_id": 200,
            "source_student_id": "S-200", "course_code": "SCI-7",
            "assessment_ref": "ALEF-Q2", "source_system": "alef",
            "raw_score": 0, "max_score": 100, "historical_mean": 91,
        },
        {   # progression / microphone dead end
            "school_id": "integrity_school", "student_id": 300,
            "source_student_id": "S-300", "course_code": "ARB-7",
            "assessment_ref": "ARABITS-L3", "source_system": "arabits",
            "raw_score": 40, "max_score": 100, "historical_mean": 55,
            "attempt_count": 4, "progression_locked": True,
            "mic_permission_fail": True,
        },
        {   # handwritten Arabic CER risk
            "school_id": "integrity_school", "student_id": 400,
            "source_student_id": "S-400", "course_code": "ARB-7",
            "assessment_ref": "SCAN-1", "source_system": "lunero",
            "raw_score": 70, "max_score": 100, "historical_mean": 72,
            "arabic_script_flag": True, "ocr_cer_estimate": 0.12,
            "scan_legibility": 0.68,
        },
        {   # paper scan triage required
            "school_id": "integrity_school", "student_id": 500,
            "source_student_id": "S-500", "course_code": "ISL-7",
            "assessment_ref": "SCAN-2", "source_system": "lunero",
            "raw_score": 65, "max_score": 100, "historical_mean": 66,
            "scan_metadata": {"multi_handwriting_detected": True,
                              "crossed_out_ratio": 0.42},
        },
        {   # clean row
            "school_id": "integrity_school", "student_id": 600,
            "source_student_id": "S-600", "course_code": "ENG-7",
            "assessment_ref": "ALEF-Q3", "source_system": "alef",
            "raw_score": 85, "max_score": 100, "historical_mean": 84,
        },
    ])
    return rows


def test_audit_detects_all_five_audited_failure_modes():
    result = grade_integrity.audit_submission_batch(_batch(), sla_hours=24)
    assert result["audited"] == 8
    counts = result["counts_by_reason"]
    assert counts[grade_integrity.ANOMALY_CAP] == 3
    assert counts[grade_integrity.ANOMALY_BLANK] >= 1
    assert counts[grade_integrity.ANOMALY_PROGRESSION] == 1
    assert counts[grade_integrity.ANOMALY_ARABIC_CER] == 1
    assert counts[grade_integrity.ANOMALY_SCAN] == 1

    anomalous = [row for row in result["submissions"]
                 if row["anomaly_status"] == "ANOMALY"]
    assert anomalous
    assert all(row["sla_due_at"] for row in anomalous)
    assert all("T" in row["sla_due_at"] for row in anomalous)
    assert result["clean"] >= 1


def test_benchmark_computes_mae_correlation_and_strata():
    records = [
        {"source_system": "alef", "curriculum_track": "British",
         "grade_level": 7, "handwriting_tier": "clean",
         "predicted_score": 70, "human_score": 72, "ocr_cer_estimate": 0.03},
        {"source_system": "alef", "curriculum_track": "British",
         "grade_level": 7, "handwriting_tier": "clean",
         "predicted_score": 80, "human_score": 76, "ocr_cer_estimate": 0.04,
         "dispute_raised": True, "dispute_overturned": True},
        {"source_system": "lunero", "curriculum_track": "IB",
         "grade_level": 8, "handwriting_tier": "messy",
         "predicted_score": 55, "human_score": 63, "ocr_cer_estimate": 0.12,
         "dispute_raised": True, "dispute_overturned": False},
        {"source_system": "lunero", "curriculum_track": "IB",
         "grade_level": 8, "handwriting_tier": "messy",
         "predicted_score": 90, "human_score": 84, "ocr_cer_estimate": 0.18},
    ]
    benchmark = grade_integrity.compute_vendor_accuracy_benchmark(records)
    assert benchmark["record_count"] == 4
    assert benchmark["overall"]["n"] == 4
    assert benchmark["overall"]["mae"] > 0
    assert benchmark["overall"]["pearson_r"] is not None
    assert benchmark["cer_buckets"]["CER_>15%"]["n"] == 1
    assert benchmark["cer_buckets"]["CER_8-15%"]["n"] == 1
    assert len(benchmark["strata"]) == 2
    assert benchmark["strata"][0]["source_system"] in {"alef", "lunero"}


def test_alef_liberator_separates_unlock_from_reteach():
    export = grade_integrity.export_alef_teacher_plan([
        {"source_student_id": "A1", "student_name": "Student A",
         "course_code": "MATH", "assessment_ref": "L1", "raw_score": 30,
         "max_score": 100, "progression_locked": True,
         "source_system": "alef"},
        {"source_student_id": "A2", "student_name": "Student B",
         "course_code": "MATH", "assessment_ref": "L1", "raw_score": 42,
         "max_score": 100, "source_system": "alef"},
        {"source_student_id": "A3", "student_name": "Student C",
         "course_code": "MATH", "assessment_ref": "L1", "raw_score": 91,
         "max_score": 100, "source_system": "alef"},
    ])
    actions = {row["student_key"]: row["recommended_action"]
               for row in export["csv_rows"]}
    assert actions == {
        "A1": "SYSTEM_UNBLOCK_FIRST",
        "A2": "RETEACH_CONCEPT",
        "A3": "NO_ACTION",
    }
    assert export["blocked_attempt_count"] == 1
    assert export["concept_gap_count"] == 1
    assert "no score is changed" in export["note"]


def test_scan_triage_clean_vs_messy():
    clean = scan_triage.evaluate_handwritten_scan({
        "crossed_out_ratio": 0.02, "margin_overflow": 0.0,
        "multi_handwriting_detected": False, "diacritics_stripped": False,
        "contrast_score": 0.95, "arabic_script_flag": True,
    })
    assert clean["engine"] == "deterministic_heuristic"
    assert clean["manual_triage_required"] is False
    assert clean["ocr_cer_estimate"] <= 0.08
    assert clean["scan_legibility"] >= 0.80

    messy = scan_triage.evaluate_handwritten_scan({
        "crossed_out_ratio": 0.45, "margin_overflow": 0.3,
        "multi_handwriting_detected": True, "diacritics_stripped": True,
        "contrast_score": 0.35, "arabic_script_flag": True,
    })
    assert messy["manual_triage_required"] is True
    assert messy["ocr_cer_estimate"] > 0.08
    assert "MULTI_HANDWRITING_DETECTED" in messy["triage_reasons"]
    assert "OCR_CER_HIGH_RISK" in messy["triage_reasons"]


def test_grade_integrity_endpoints():
    security.rate_limiter.reset()
    main.API_KEYS = {"integrity_school": "integrity-test-key"}
    client = TestClient(main.app)
    response = client.post(
        "/api/v1/audit/grade-integrity",
        json={"school_id": "integrity_school", "submissions": _batch(),
              "stage_reviews": False},
        headers={"X-API-Key": "integrity-test-key"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts_by_reason"][grade_integrity.ANOMALY_CAP] == 3
    assert body["staged_reviews"] == []

    benchmark = client.get(
        "/api/v1/audit/grade-benchmark",
        headers={"X-API-Key": "integrity-test-key"},
    )
    assert benchmark.status_code == 200, benchmark.text
    assert benchmark.json()["framework"] == "validation-as-a-product"

    export = client.post(
        "/api/v1/audit/alef-liberator-export",
        json={"school_id": "integrity_school", "submissions": [
            {"source_student_id": "A1", "raw_score": 20, "max_score": 100,
             "progression_locked": True, "source_system": "alef"},
        ]},
        headers={"X-API-Key": "integrity-test-key"},
    )
    assert export.status_code == 200, export.text
    assert export.json()["blocked_attempt_count"] == 1
