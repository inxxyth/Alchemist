"""Epic 2 — regional ERP CSV profiles and visual DOM sinker verification."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
import psycopg2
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
from rbac_test_support import session_headers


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
    """Stage a real attendance action and mark it approved with provenance."""
    staged = main.approval_store.stage(
        "UPDATE_ATTENDANCE_EXCUSED", "WRITE",
        "Pytest staged sinker payload.",
        {"school_id": school, **payload},
    )
    main.approval_store.resolve(
        staged, "APPROVED", {},
        approved_by_user_id="pytest-front-office",
        approved_by_role="front_office",
    )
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
        headers=session_headers("principal", school, person_id="pytest-principal"),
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



# ---------------------------------------------------------------------------
# M7.1 — split-screen read-only preview
# ---------------------------------------------------------------------------

_PORTAL_PAYLOAD = {
    "student_id": "S-1", "source_student_id": "S-1", "grade_level": 7,
    "attendance_date": "2026-09-11", "status": "absent", "minutes_present": 0,
}


def _stage_portal_approval(school, payload):
    """Stage a PENDING_HUMAN_APPROVAL row like the M7.0 portal plan does."""
    return main.approval_store.stage(
        "UPDATE_ATTENDANCE_EXCUSED", "WRITE",
        "Pytest staged portal payload.",
        {"school_id": school, **payload},
    )


def test_preview_form_fields_returns_ordered_rows():
    from integrations.dom_sinker.mapper import preview_form_fields

    preview = preview_form_fields(
        default_portal_html("adek_esis"), "adek_esis", _PORTAL_PAYLOAD)
    assert preview["unresolved"] == []
    assert preview["save_clicked"] is False
    assert preview["field_count"] == len(preview["fields"]) >= 1
    keys = [f["key"] for f in preview["fields"]]
    # Fixture DOM order: studentId, emisId, attendanceDate, status, ...
    assert keys[0] == "student_id"
    assert keys.index("attendance_date") < keys.index("status")
    assert keys.index("status") < keys.index("minutes_present")
    by_key = {f["key"]: f for f in preview["fields"]}
    assert by_key["student_id"]["label"] == "Student EMIS ID"
    assert by_key["attendance_date"]["label"] == "Attendance Date"
    assert by_key["attendance_date"]["expected"] == "2026-09-11"
    assert by_key["minutes_present"]["expected"] == "0"
    assert all(f["would_match"] for f in preview["fields"])
    assert all(f["match_strategy"] for f in preview["fields"])


def test_demo_drift_remove_field_makes_field_unresolved():
    from integrations.dom_sinker.mapper import apply_demo_drift
    from integrations.dom_sinker.mapper import preview_form_fields

    drifted = apply_demo_drift(default_portal_html("adek_esis"), "remove-field")
    preview = preview_form_fields(drifted, "adek_esis", _PORTAL_PAYLOAD)
    assert preview["unresolved"] == ["minutes_present"]
    assert "minutes_present" not in {f["key"] for f in preview["fields"]}


def test_demo_drift_rename_field_makes_field_unresolved():
    from integrations.dom_sinker.mapper import apply_demo_drift
    from integrations.dom_sinker.mapper import preview_form_fields

    drifted = apply_demo_drift(default_portal_html("adek_esis"), "rename-field")
    preview = preview_form_fields(drifted, "adek_esis", _PORTAL_PAYLOAD)
    assert preview["unresolved"] == ["minutes_present"]


def test_demo_drift_stale_value_breaks_the_readback():
    from integrations.dom_sinker.mapper import apply_demo_drift
    from integrations.dom_sinker.mapper import preview_form_fields

    drifted = apply_demo_drift(default_portal_html("adek_esis"), "stale-value")
    preview = preview_form_fields(drifted, "adek_esis", _PORTAL_PAYLOAD)
    assert preview["unresolved"] == []
    date_field = next(
        f for f in preview["fields"] if f["key"] == "attendance_date")
    assert date_field["would_match"] is False
    assert date_field["observed"] == "1999-12-31"
    assert date_field["expected"] == "2026-09-11"


def test_demo_drift_unknown_mode_fails_loudly():
    from integrations.dom_sinker.mapper import apply_demo_drift

    with pytest.raises(ValueError):
        apply_demo_drift(default_portal_html("adek_esis"), "typo-drift")


def test_preview_route_is_read_only(tmp_path, monkeypatch):
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _stage_portal_approval(school, {
        "portal_target": "adek_esis", **_PORTAL_PAYLOAD})
    client = TestClient(main.app)
    response = client.get(
        f"/api/v1/sinker/preview?approval_id={action_id}",
        headers={"X-API-Key": "sinker-test-key"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["approval_id"] == action_id
    assert body["approval_status"] == "PENDING_HUMAN_APPROVAL"
    assert body["portal_target"] == "adek_esis"
    assert body["snapshot"] == "reviewed-fixture"
    assert body["save_clicked"] is False
    assert len(body["fields"]) == body["field_count"] >= 1
    assert body["unresolved"] == []
    assert body["fields"][0]["key"] == "student_id"
    # Read-only: the approval is untouched, no outbox row, no evidence file.
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert main.action_outbox_store.get_by_key(
        f"sinker:{action_id}:adek_esis") is None
    assert not any(tmp_path.iterdir())


def test_preview_route_unknown_approval_is_404():
    security.rate_limiter.reset()
    main.API_KEYS = {"sinker_school": "sinker-test-key"}
    client = TestClient(main.app)
    response = client.get(
        "/api/v1/sinker/preview?approval_id=ACT-NOPE", 
        headers={"X-API-Key": "sinker-test-key"})
    assert response.status_code == 404, response.text


def test_preview_route_rejects_cross_school():
    security.rate_limiter.reset()
    main.API_KEYS = {
        "sinker_school": "sinker-test-key",
        "other_school": "other-test-key",
    }
    action_id = _stage_portal_approval("sinker_school", {
        "portal_target": "adek_esis", **_PORTAL_PAYLOAD})
    client = TestClient(main.app)
    response = client.get(
        f"/api/v1/sinker/preview?approval_id={action_id}",
        headers={"X-API-Key": "other-test-key"})
    assert response.status_code == 403, response.text
    assert "Cross-school request refused" in response.json()["detail"]


def test_preview_route_with_drift_returns_an_in_memory_mutation():
    security.rate_limiter.reset()
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _stage_portal_approval(school, {
        "portal_target": "adek_esis", **_PORTAL_PAYLOAD})
    client = TestClient(main.app)
    response = client.get(
        f"/api/v1/sinker/preview?approval_id={action_id}&drift=remove-field",
        headers={"X-API-Key": "sinker-test-key"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshot"] == "demo-drift:remove-field"
    assert body["unresolved"] == ["minutes_present"]
    # The committed fixture is never mutated by the demo seam.
    assert 'name="minutesPresent"' in default_portal_html("adek_esis")


def test_preview_route_rejects_an_unknown_drift():
    security.rate_limiter.reset()
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _stage_portal_approval(school, {
        "portal_target": "adek_esis", **_PORTAL_PAYLOAD})
    client = TestClient(main.app)
    response = client.get(
        f"/api/v1/sinker/preview?approval_id={action_id}&drift=typo-drift",
        headers={"X-API-Key": "sinker-test-key"})
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# M7.2 — drift injection → 409 DOM_PARITY_MISMATCH → recovery
# ---------------------------------------------------------------------------

_DRIFT_PAYLOAD = {
    "student_id": "S-1", "attendance_date": "2026-09-01",
    "status": "present", "minutes_present": 0,
}


def _sinker_post(client, school, action_id, payload, **extra):
    return client.post(
        "/api/v1/sinker/execute",
        json={
            "school_id": school,
            "action_id": action_id,
            "portal_target": "adek_esis",
            "payload": payload,
            **extra,
        },
        headers={"X-API-Key": "sinker-test-key"},
    )


def _sinker_outbox(action_id):
    return main.action_outbox_store.get_by_key(
        f"sinker:{action_id}:adek_esis")


def _audit_outcomes(action_id):
    conn = psycopg2.connect(**main.PG_CONFIG, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outcome FROM audit_log WHERE event_type='side_effect' "
                "AND detail->>'action_id'=%s ORDER BY id DESC LIMIT 3",
                (action_id,),
            )
            return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def test_drifted_execute_is_409_with_failed_outbox_and_audit(
        tmp_path, monkeypatch):
    """M7.2: a removed field refuses the execute — no success, no evidence."""
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _approve_sinker_action(
        school, {"portal_target": "adek_esis", **_DRIFT_PAYLOAD})
    client = TestClient(main.app)
    response = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD,
                            drift="remove-field")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "DOM_PARITY_MISMATCH"
    assert detail["save_clicked"] is False
    assert detail["drift"] == "remove-field"
    assert any(
        m["field"] == "minutes_present" and m["reason"] == "FIELD_NOT_FOUND"
        for m in detail["mismatches"]
    )
    row = main.action_outbox_store.get(detail["outbox_id"])
    assert row["status"] == "FAILED"
    assert row["attempts"] == 1
    assert row["last_error"].startswith("DOMParityMismatchError")
    assert _sinker_outbox(action_id)["id"] == row["id"]
    assert not (tmp_path / f"{action_id}.json").exists()
    assert "FAILED" in _audit_outcomes(action_id)
    # The committed fixture is never mutated by the demo seam.
    assert 'name="minutesPresent"' in default_portal_html("adek_esis")


def test_drift_stale_value_is_a_readback_mismatch_409(tmp_path, monkeypatch):
    """M7.2: a pre-filled stale value also refuses (READBACK_VALUE_MISMATCH)."""
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _approve_sinker_action(
        school, {"portal_target": "adek_esis", **_DRIFT_PAYLOAD})
    client = TestClient(main.app)
    response = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD,
                            drift="stale-value")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "DOM_PARITY_MISMATCH"
    assert detail["save_clicked"] is False
    assert detail["mismatches"][0]["reason"] == "READBACK_VALUE_MISMATCH"
    assert detail["mismatches"][0]["observed"] == "1999-12-31"
    assert detail["mismatches"][0]["expected"] == "2026-09-01"
    assert not (tmp_path / f"{action_id}.json").exists()


def test_drift_recovery_succeeds_and_is_idempotent(tmp_path, monkeypatch):
    """M7.2: removing the drift lets the same approved action execute once."""
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _approve_sinker_action(
        school, {"portal_target": "adek_esis", **_DRIFT_PAYLOAD})
    client = TestClient(main.app)

    drifted = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD,
                           drift="remove-field")
    assert drifted.status_code == 409, drifted.text

    recovered = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD)
    assert recovered.status_code == 200, recovered.text
    body = recovered.json()
    assert body["status"] == "EXECUTED"
    assert body["save_clicked"] is False
    assert len(body["evidence_sha256"]) == 64
    assert (tmp_path / f"{action_id}.json").is_file()
    row = _sinker_outbox(action_id)
    assert row["status"] == "SUCCEEDED"
    assert row["attempts"] == 2

    replayed = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["idempotent"] is True
    assert replayed.json()["evidence_sha256"] == body["evidence_sha256"]
    assert "FAILED" in _audit_outcomes(action_id)
    assert "EXECUTED" in _audit_outcomes(action_id)


def test_execute_rejects_an_unknown_drift(tmp_path, monkeypatch):
    security.rate_limiter.reset()
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    school = "sinker_school"
    main.API_KEYS = {school: "sinker-test-key"}
    action_id = _approve_sinker_action(
        school, {"portal_target": "adek_esis", **_DRIFT_PAYLOAD})
    client = TestClient(main.app)
    response = _sinker_post(client, school, action_id, _DRIFT_PAYLOAD,
                            drift="typo-drift")
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_DRIFT"
    assert _sinker_outbox(action_id) is None


# ---------------------------------------------------------------------------
# M7.6 — staff-run, human-reviewed portal snapshot refresh
# ---------------------------------------------------------------------------

CAPTURE_SCRIPT = (
    pathlib.Path(__file__).resolve().parent / "scripts" / "capture-portal-snapshot.sh"
)


def _capture(*args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k not in {"CI", "MSOE_STAGE"}}
    env["MSOE_LLM_EXTERNAL"] = "off"
    env.update(env_extra or {})
    return subprocess.run(
        ["bash", str(CAPTURE_SCRIPT), *args],
        capture_output=True, text=True, timeout=120, env=env, cwd=str(CAPTURE_SCRIPT.parent.parent),
    )


def test_capture_script_dry_run_resolves_without_touching_the_fixture():
    before = default_portal_html("adek_esis")
    review_dir = CAPTURE_SCRIPT.parent.parent / "fixtures" / "portals" / "review"
    existed = review_dir.exists()
    result = _capture("--portal", "adek_esis", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "6/6 fields resolve" in result.stdout
    assert "review checklist" in result.stdout.lower()
    assert "PROFILE_VERSION" in result.stdout
    # The dry run writes nothing to the repo and never mutates the fixture.
    assert default_portal_html("adek_esis") == before
    assert review_dir.exists() is existed


def test_capture_script_refuses_ci_and_incomplete_invocations():
    assert _capture("--portal", "adek_esis", "--dry-run",
                    env_extra={"CI": "true"}).returncode == 2
    assert _capture("--portal", "adek_esis", "--dry-run",
                    env_extra={"MSOE_STAGE": "1"}).returncode == 2
    missing_portal = _capture("--dry-run")
    assert missing_portal.returncode == 2
    assert "--portal is required" in missing_portal.stderr
    unknown = _capture("--portal", "not_a_portal", "--dry-run")
    assert unknown.returncode == 2
    assert "unknown portal" in unknown.stderr
    # A real capture without a staff URL is refused before any browser starts.
    no_url = _capture("--portal", "adek_esis")
    assert no_url.returncode == 2
    assert "--url is required" in no_url.stderr
