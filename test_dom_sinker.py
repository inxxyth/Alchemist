"""Epic 2 — regional ERP CSV profiles and visual DOM sinker verification."""

from __future__ import annotations

import json
import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

from connectors.csv_drop.connector import CsvDropConnector
from connectors.csv_drop.field_maps import (
    REGIONAL_ERP_PROFILES,
    detect_regional_profile,
    normalise_regional_rows,
)
from connectors.state import MemoryStateStore
from integrations.dom_sinker import DOMSinker, DOMParityMismatchError, PORTAL_TARGETS
from integrations.dom_sinker.mapper import default_portal_html, resolve_form_fields
import main
import security


def test_all_four_portals_have_selector_profiles():
    assert set(PORTAL_TARGETS) == {
        "adek_esis", "adek_pass", "phoenix_rise", "moe_spea_portal"
    }
    empty_dom = resolve_form_fields("", "adek_esis", {
        "student_id": "S-1", "attendance_date": "2026-09-01",
        "status": "present",
    })
    assert empty_dom["unresolved"] == ["student_id", "attendance_date", "status"]
    for portal in PORTAL_TARGETS:
        assert default_portal_html(portal).strip() != ""
    resolved = resolve_form_fields(
        default_portal_html("adek_esis"),
        "adek_esis",
        {"student_id": "S-1", "attendance_date": "2026-09-01", "status": "present"},
    )
    assert resolved["unresolved"] == []
    assert resolved["fields"]["student_id"]["match_strategy"] == "exact_selector"


def test_exact_selectors_and_heuristic_fallback():
    html = """
    <html><body>
      <label for="studentId">Student EMIS ID</label>
      <input id="studentId" name="studentId" value="">
      <input name="attendanceDate" value="">
      <select name="attendanceStatus"><option>Present</option></select>
      <input name="pupilRef" aria-label="Student pupil reference">
    </body></html>
    """
    resolved = resolve_form_fields(html, "adek_esis", {
        "student_id": "S-1", "attendance_date": "2026-09-01",
        "status": "present",
    })
    assert resolved["unresolved"] == []
    assert resolved["fields"]["student_id"]["match_strategy"] == "exact_selector"
    assert resolved["fields"]["attendance_date"]["match_strategy"] == "exact_selector"

    renamed = resolve_form_fields(
        '<input name="pupilRef"><input name="registerDate">',
        "adek_esis",
        {"student_id": "S-1", "attendance_date": "2026-09-01"},
    )
    assert renamed["fields"]["student_id"]["match_strategy"] == "heuristic_fallback"


def test_unresolved_field_aborts_before_save(tmp_path):
    sinker = DOMSinker(evidence_root=tmp_path)
    with pytest.raises(DOMParityMismatchError) as exc:
        sinker.execute_sink(
            "ACT-TEST-UNRESOLVED", "adek_pass",
            {"student_id": "S-1", "unknown_canonical_field": "x"},
            html_fixture='<input name="studentId" value="S-1">',
        )
    assert exc.value.mismatches[0]["reason"] == "FIELD_NOT_FOUND"
    assert not any(tmp_path.iterdir())


def test_pre_save_readback_writes_evidence(tmp_path):
    html = (
        '<input name="studentId" value="S-1">'
        '<input name="attendanceDate" value="2026-09-01">'
        '<select name="attendanceStatus"></select>'
    )
    result = DOMSinker(evidence_root=tmp_path).execute_sink(
        "ACT-TEST-OK", "adek_esis",
        {"student_id": "S-1", "attendance_date": "2026-09-01",
         "status": "present"},
        html_fixture=html,
    )
    assert result["status"] == "VERIFIED"
    assert len(result["evidence_sha256"]) == 64
    assert result["save_clicked"] is False
    assert result["pre_save_readback_verified"] is True
    evidence_file = tmp_path / "ACT-TEST-OK.json"
    assert evidence_file.is_file()
    evidence = json.loads(evidence_file.read_text())
    assert evidence["evidence_sha256"] == result["evidence_sha256"]
    assert evidence["save_clicked"] is False


def test_readback_mismatch_aborts_without_clicking_save(tmp_path):
    html = (
        '<input name="studentId" value="S-999">'
        '<input name="attendanceDate" value="2026-09-01">'
    )
    with pytest.raises(DOMParityMismatchError) as exc:
        DOMSinker(evidence_root=tmp_path).execute_sink(
            "ACT-TEST-BAD", "adek_esis",
            {"student_id": "S-1", "attendance_date": "2026-09-01"},
            html_fixture=html,
        )
    assert exc.value.mismatches[0]["reason"] == "READBACK_VALUE_MISMATCH"
    assert exc.value.mismatches[0]["observed"] == "S-999"
    assert not any(tmp_path.iterdir())


def test_regional_profiles_detect_and_translate_headers():
    orison_headers = ["AdmissionNo", "StudName", "ClassSec", "EmiratesIDNo",
                      "MobileNo1", "EmiratesIDNo"]
    assert detect_regional_profile(orison_headers) == "orison"
    rows, profile = normalise_regional_rows("students", [{
        "AdmissionNo": "A-100",
        "StudName": "Maya Khan",
        "ClassSec": "Grade 5A",
        "EmiratesIDNo": "784199012345671",
        "MobileNo1": "+971501234567",
    }], "orison")
    assert profile == "orison"
    assert rows[0]["source_student_id"] == "A-100"
    assert rows[0]["first_name"] == "Maya"
    assert rows[0]["last_name"] == "Khan"
    assert rows[0]["grade_level"] == "5"
    assert rows[0]["parent_phone"] == "+971501234567"

    taaleem_headers = ["PupilID", "EIDNumber", "YearGroup", "Curriculum",
                       "ParentMobile", "FullName"]
    assert detect_regional_profile(taaleem_headers) == "taaleem"
    assert detect_regional_profile(["source_student_id", "first_name"]) is None
    assert set(REGIONAL_ERP_PROFILES) >= {
        "orison", "campuscare", "taaleem", "alef"
    }


def test_csv_drop_pull_uses_orison_profile(tmp_path):
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "students.csv").write_text(
        "AdmissionNo,StudName,ClassSec,EmiratesIDNo,MobileNo1\n"
        "A-100,Maya Khan,Grade 5A,784199012345671,+971501234567\n",
        encoding="utf-8",
    )
    connector = CsvDropConnector(
        school_id="orison_school", directory=str(drop),
        state_store=MemoryStateStore())
    batch = connector.pull()
    assert batch.errors == []
    assert len(batch.students) == 1
    student = batch.students[0]
    assert student["source_student_id"] == "A-100"
    assert student["first_name"] == "Maya"
    assert student["last_name"] == "Khan"
    assert student["grade_level"] == 5
    assert connector.profile == "orison"


def test_csv_drop_webhook_uses_taaleem_profile():
    connector = CsvDropConnector(
        school_id="taaleem_school", state_store=MemoryStateStore())
    batch = connector.webhook({
        "file": "students.csv",
        "rows": [{
            "PupilID": "P-9",
            "FullName": "Yousef Al Noor",
            "YearGroup": "Year 7",
            "EIDNumber": "784199012345671",
            "ParentMobile": "+971509998877",
        }],
    })
    assert batch.errors == []
    assert batch.students[0]["source_student_id"] == "P-9"
    assert batch.students[0]["first_name"] == "Yousef"
    assert batch.students[0]["grade_level"] == 7


def _approve_sinker_action(school, payload):
    """Stage an approval_actions row and mark it APPROVED (M1 gate)."""
    staged = main.approval_store.stage(
        "DOM_SINK", "WRITE", "Pytest staged sinker payload.",
        {"school_id": school, **payload},
    )
    main.approval_store.resolve(staged, "APPROVED", {})
    return staged


def test_sinker_endpoint_writes_evidence_and_outbox(tmp_path, monkeypatch):
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    main.API_KEYS = {"sinker_school": "sinker-test-key"}
    client = TestClient(main.app)
    html = (
        '<input name="studentId" value="S-1">'
        '<input name="attendanceDate" value="2026-09-01">'
        '<select name="attendanceStatus"></select>'
    )
    action_id = _approve_sinker_action("sinker_school", {
        "portal_target": "adek_esis",
        "student_id": "S-1", "attendance_date": "2026-09-01", "status": "present"})
    response = client.post(
        "/api/v1/sinker/execute",
        json={
            "school_id": "sinker_school",
            "action_id": action_id,
            "portal_target": "adek_esis",
            "payload": {"student_id": "S-1",
                        "attendance_date": "2026-09-01",
                        "status": "present"},
            "html_fixture": html,
        },
        headers={"X-API-Key": "sinker-test-key"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "EXECUTED"
    assert len(body["evidence_sha256"]) == 64
    assert body["save_clicked"] is False
    assert (tmp_path / f"{action_id}.json").is_file()


def test_sinker_endpoint_mismatch_is_409_and_failed_outbox(tmp_path, monkeypatch):
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    main.API_KEYS = {"sinker_school": "sinker-test-key"}
    client = TestClient(main.app)
    html = '<input name="studentId" value="S-999">'
    action_id = _approve_sinker_action("sinker_school", {
        "portal_target": "adek_esis", "student_id": "S-1"})
    response = client.post(
        "/api/v1/sinker/execute",
        json={
            "school_id": "sinker_school",
            "action_id": action_id,
            "portal_target": "adek_esis",
            "payload": {"student_id": "S-1"},
            "html_fixture": html,
        },
        headers={"X-API-Key": "sinker-test-key"},
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "DOM_PARITY_MISMATCH"
    assert detail["save_clicked"] is False
    assert detail["mismatches"][0]["expected"] == "S-1"
    assert not (tmp_path / f"{action_id}.json").exists()


def test_sinker_endpoint_without_approval_is_409(tmp_path, monkeypatch):
    """M1: direct /sinker/execute with no approval_actions row is refused."""
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    main.API_KEYS = {"sinker_school": "sinker-test-key"}
    client = TestClient(main.app)
    action_id = f"ACT-SINKNOAPP-{uuid.uuid4().hex[:6]}"
    response = client.post(
        "/api/v1/sinker/execute",
        json={
            "school_id": "sinker_school",
            "action_id": action_id,
            "portal_target": "adek_esis",
            "payload": {"student_id": "S-1"},
            "html_fixture": '<input name="studentId" value="S-1">',
        },
        headers={"X-API-Key": "sinker-test-key"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "APPROVAL_REQUIRED"
    assert not (tmp_path / f"{action_id}.json").exists()


def test_approved_action_executes_through_dom_sinker(tmp_path, monkeypatch):
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = main.approval_store.stage(
        "UPDATE_ATTENDANCE_EXCUSED",
        "WRITE",
        "Pytest approved attendance correction.",
        {
            "school_id": school,
            "student_id": 999999,
            "source_student_id": "S-1",
            "attendance_date": "2026-09-01",
            "status": "excused",
            "portal_target": "adek_esis",
        },
    )
    client = TestClient(main.app)
    response = client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "approve", "reviewer": "pytest-principal"},
        headers={"X-API-Key": "sinker-test-key"},
    )
    assert response.status_code == 200, response.text
    result = response.json()["executed_result"]
    assert result["status"] == "VERIFIED"
    assert len(result["evidence_sha256"]) == 64
    assert result["save_clicked"] is False
    assert (tmp_path / f"{action_id}.json").is_file()


def test_vlm_vision_fallback_resolves_shifted_dom_selector(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")

    class FakeVLM:
        def chat_json(self, system, user, *, required_keys, fallback_fn, task_tier):
            assert task_tier == "VISION_SANITY"
            return {"selector": "input[name='x99_obscure_field']"}

    monkeypatch.setattr("integrations.dom_sinker.mapper.get_llm", lambda: FakeVLM())
    html = '<input name="x99_obscure_field" value="S-1">'
    resolved = resolve_form_fields(html, "adek_esis", {"student_id": "S-1"})
    assert resolved["unresolved"] == []
    assert resolved["fields"]["student_id"]["selector"] == "input[name='x99_obscure_field']"
    assert resolved["fields"]["student_id"]["match_strategy"] == "vlm_vision_fallback"

