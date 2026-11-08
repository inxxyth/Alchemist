"""Epic 4 — SEN canonical store, inclusion report and ADEK PASS staging."""

from __future__ import annotations

import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import main
import sis_adapter


def _new_school() -> str:
    return f"pytest_sen_{uuid.uuid4().hex[:10]}"


def _seed_student(school_id: str, phone: str = "+971501112233") -> tuple[int, str]:
    source_id = f"SRC-{uuid.uuid4().hex[:8]}"
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students (
                school_id, source_student_id, first_name, last_name, gender,
                date_of_birth, grade_level, curriculum_track, school_name,
                emirate, nationality, parent_full_name, parent_email,
                parent_phone, vaccination_status, enrollment_date
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING student_id
            """,
            (school_id, source_id, "Layla", "Al Noor", "F", date(2012, 4, 6),
             7, "British", "Pytest Inclusion School", "Sharjah", "UAE",
             "Parent Al Noor", "parent@example.test", phone, "up_to_date",
             date(2021, 9, 1)),
        )
        pk = int(cur.fetchone()[0])
    return pk, source_id


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school():
    sid = _new_school()
    yield sid
    _cleanup(sid)


def test_sen_profile_and_intervention_round_trip(school):
    student_id, source_id = _seed_student(school)
    profile = sis_adapter.upsert_sen_profile({
        "school_id": school,
        "source_student_id": source_id,
        "sen_category": "Specific Learning Difficulty",
        "tier": 2,
        "iep_review_date": "2020-09-01",
        "individual_assistant_hours": 12.5,
        "accommodations": ["extra time", "reader"],
        "attendance_exempt": True,
        "pass_sync_status": "PENDING_PASS_SYNC",
    }, school_id=school)
    assert profile["student_id"] == student_id
    assert profile["tier"] == 2
    assert float(profile["individual_assistant_hours"]) == 12.5
    assert profile["attendance_exempt"] is True

    gaps = sis_adapter.get_sen_compliance_gaps(
        school, reference_date=date(2026, 1, 1), intervention_lookback_days=90)
    assert gaps["profile_count"] == 1
    assert set(gaps["counts"]) == {
        "SEN_IEP_OVERDUE", "SEN_INTERVENTION_GAP", "SEN_PASS_UNSYNCED"
    }
    assert gaps["profiles"][0]["student_name"] == "Layla Al Noor"

    sis_adapter.record_sen_intervention({
        "school_id": school,
        "student_id": student_id,
        "intervention_date": "2025-12-20",
        "domain": "literacy",
        "notes": "Structured literacy session; 45 minutes.",
        "outcome_metric": "decoding accuracy 72%",
    }, school_id=school)
    gaps = sis_adapter.get_sen_compliance_gaps(
        school, reference_date=date(2026, 1, 1), intervention_lookback_days=90)
    assert "SEN_INTERVENTION_GAP" not in gaps["counts"]

    sis_adapter.upsert_sen_profile({
        "school_id": school,
        "student_id": student_id,
        "sen_category": "Specific Learning Difficulty",
        "tier": 2,
        "iep_review_date": "2026-06-01",
        "individual_assistant_hours": 12.5,
        "accommodations": ["extra time"],
        "attendance_exempt": True,
        "pass_sync_status": "SYNCED",
    }, school_id=school)
    gaps = sis_adapter.get_sen_compliance_gaps(
        school, reference_date=date(2026, 1, 1), intervention_lookback_days=90)
    assert gaps["counts"] == {}


def test_sen_profile_rejects_unknown_student(school):
    with pytest.raises(ValueError, match="student not found"):
        sis_adapter.upsert_sen_profile({
            "school_id": school,
            "source_student_id": "does-not-exist",
            "sen_category": "SEN",
            "iep_review_date": "2026-01-01",
        }, school_id=school)


def test_inclusion_report_endpoint_stages_pass_sync(school, monkeypatch):
    student_id, source_id = _seed_student(school, phone="+971509998877")
    sis_adapter.upsert_sen_profile({
        "school_id": school,
        "student_id": student_id,
        "sen_category": "Speech and Language",
        "tier": 3,
        "iep_review_date": "2021-01-01",
        "individual_assistant_hours": 20,
        "accommodations": ["speech therapy"],
        "attendance_exempt": True,
        "pass_sync_status": "PENDING_PASS_SYNC",
    }, school_id=school)

    def fake_paths(grades, risk_type, school_id="default", limit=25):
        return [{
            "student_id": source_id,
            "student_name": "Layla Al Noor",
            "grade_level": 7,
            "school_name": "Pytest Inclusion School",
            "risk_type": risk_type,
            "clause_number": "4",
            "clause_heading": "IEP Review Cadence",
            "standard_code": "MSOE-IN-2026-01§4",
            "policy_title": "KHDA / ADEK / SPEA Inclusion Framework",
            "source_file": "khda_adek_spea_inclusion_framework.md",
            "policy_reference": "MSOE-IN-2026-01",
            "verified_path": ["Student:Layla Al Noor", f"RiskFlag:{risk_type}"],
            "standard_node_id": "std-1",
            "policy_node_id": "pol-1",
        }]

    monkeypatch.setattr(main, "neo4j_query_paths_for_exec", fake_paths)
    monkeypatch.setattr(main.sis_adapter, "sync_sen_risk_flags",
                        lambda *a, **k: {"students_upserted": 1, "risk_edges": 1})

    main.API_KEYS = {school: "inclusion-test-key"}
    client = TestClient(main.app)
    response = client.post(
        "/api/v1/inclusion/report",
        json={"school_id": school, "reference_date": "2030-01-01",
              "stage_pass_sync": True},
        headers={"X-API-Key": "inclusion-test-key"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PENDING_HUMAN_REVIEW"
    assert body["counts"]["SEN_IEP_OVERDUE"] == 1
    assert body["counts"]["SEN_PASS_UNSYNCED"] == 1
    assert "SEN_" in body["summary"]
    assert body["citations"][0]["clause_heading"] == "IEP Review Cadence"
    assert body["pass_sync_actions"]
    assert body["pass_sync_actions"][0]["action_id"].startswith("ACT-")

    pending = [a for a in main.approval_store.pending()
               if a["action"] == "SYNC_SEN_TO_ESIS_PASS"
               and a["school_id"] == school]
    assert len(pending) == 1
    assert pending[0]["payload"]["portal_target"] == "adek_pass"
    assert pending[0]["payload"]["individual_assistant_hours"] == 20


def test_inclusion_report_refuses_cross_school(school):
    main.API_KEYS = {school: "inclusion-test-key"}
    client = TestClient(main.app)
    response = client.post(
        "/api/v1/inclusion/report",
        json={"school_id": "another_school"},
        headers={"X-API-Key": "inclusion-test-key"},
    )
    assert response.status_code == 403
    assert "Cross-school" in response.json()["detail"]


def test_gibbon_and_isams_connectors_ingest_sen_profiles(school):
    from connectors.gibbon.connector import map_gibbon_sen_rows
    from connectors.isams.connector import map_isams_objects

    gibbon_mapped = map_gibbon_sen_rows([{
        "gibbonPersonID": "0000000101",
        "sen_category": "Dyslexia & Literacy",
        "tier": 2,
        "strategies": "Extra 25% time",
        "targets": "Phonemic decoding",
        "notes": "Weekly pull-out",
        "individual_assistant_hours": 10.0,
    }], school_id=school)
    assert len(gibbon_mapped) == 1
    assert gibbon_mapped[0]["source_student_id"] == "101"
    assert gibbon_mapped[0]["tier"] == 2
    assert "Extra 25% time" in gibbon_mapped[0]["accommodations"]

    batch = map_isams_objects(
        students=[{
            "StudentId": "ISAMS-SEN-1",
            "FirstName": "Zayed",
            "Surname": "Al Mansoori",
            "Gender": "M",
            "DOB": "2013-05-10",
            "NCYear": "8",
            "SENCategory": "Autism Spectrum",
            "SENTier": 3,
            "IEPReviewDate": "2025-11-15",
            "IndividualAssistantHours": 15.0,
            "Accommodations": "Quiet room, visual timetable",
        }],
        staff=[], contacts=[], attendance=[], behaviour=[], academic=[], finance=[],
        school_id=school,
    )
    assert len(batch.meta.get("sen_profiles") or []) == 1
    summary = sis_adapter.ingest_batch(batch, sync_graph=False)
    assert summary["syncs"]["sen_profiles"]["upserted"] == 1
    gaps = sis_adapter.get_sen_compliance_gaps(school, reference_date=date(2026, 2, 1))
    assert gaps["profile_count"] == 1
    assert gaps["profiles"][0]["sen_category"] == "Autism Spectrum"

