"""ALAN-1 Day 9 — SEN binder and inspection evidence pack.

The invariants under test:

* the dataset's counts are the lengths of the profile/gap lists, and those
  lists match the seeded ``sen_profiles`` / ``sen_interventions`` rows;
* the binder renders DOCX, XLSX and PDF, and every file reopens;
* every file is registered in ``chat_artifacts`` with a SHA-256, and the footer
  carries the render audit id;
* the artifact download is tenant-scoped;
* the preview/render permissions are compliance-only;
* the binder creates zero approval and outbox rows and works with
  ``MSOE_LLM_EXTERNAL=off``.

Every student, profile and intervention here is synthetic.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import psycopg2.extras
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
import sis_adapter
from alan import artifact_service, constants, sen_binder
from alan.ddl import ALAN_DDL, PG_CONFIG

SCHOOL = f"pytest_sen_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_sen_other_{uuid.uuid4().hex[:6]}"

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day9-test-secret-0123456789")


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()
    sis_adapter.ensure_sen_schema()


def _student(school_id: str, first: str, grade: int) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name,
                     gender, grade_level, curriculum_track, school_name,
                     emirate, nationality, parent_full_name, parent_email,
                     parent_phone, vaccination_status, enrollment_date,
                     is_active)
                VALUES (%s,%s,%s,'Synthetic','F',%s,'British',
                        'Synthetic SEN School','Dubai','UAE',
                        'Synthetic Guardian','guardian@example.test',
                        '+971500000030','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (school_id, f"SEN-{uuid.uuid4().hex[:8]}", first, grade),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _profile(student_id: int, *, tier: int, review_days: int,
             hours: float, pass_status: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sen_profiles
                    (school_id, student_id, sen_category, tier,
                     iep_review_date, individual_assistant_hours,
                     accommodations, attendance_exempt, pass_sync_status)
                VALUES (%s,%s,'Synthetic category',%s,%s,%s,
                        '["extra time"]'::jsonb,FALSE,%s)
                """,
                (SCHOOL, student_id, tier,
                 date.today() + timedelta(days=review_days), hours,
                 pass_status),
            )
        conn.commit()
    finally:
        conn.close()


def _intervention(student_id: int, days_ago: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sen_interventions
                    (school_id, student_id, intervention_date, domain, notes,
                     outcome_metric)
                VALUES (%s,%s,%s,'academic','Synthetic intervention','Synthetic metric')
                """,
                (SCHOOL, student_id,
                 date.today() - timedelta(days=days_ago)),
            )
        conn.commit()
    finally:
        conn.close()


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def seeded():
    _apply_schema()
    first = _student(SCHOOL, "Amina", 9)
    second = _student(SCHOOL, "Bilal", 9)
    third = _student(SCHOOL, "Hind", 10)
    _profile(first, tier=2, review_days=-30, hours=12,
             pass_status="PENDING_PASS_SYNC")
    _profile(second, tier=1, review_days=60, hours=4,
             pass_status="SYNCED")
    _profile(third, tier=3, review_days=60, hours=8,
             pass_status="PENDING_PASS_SYNC")
    _intervention(second, 10)
    _intervention(third, 200)
    yield {"first": first, "second": second, "third": third}
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type=%s",
                    (school, constants.EVENT_ARTIFACT))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type='sync_run' "
                    "AND action IN ('inclusion.profile.upsert','inclusion.intervention.record')",
                    (school,))
                cur.execute("DELETE FROM sen_interventions WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM sen_profiles WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (school,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "sen-test-key", OTHER: "other-sen-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _session(client: TestClient, person_id: str, role: str) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": SCHOOL,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_dataset_counts_match_the_source_rows(seeded):
    body = sen_binder.build_dataset(SCHOOL)
    assert body["status"] == "OK"
    assert body["profile_count"] == 3
    assert body["gap_count"] == 5
    assert body["counts"] == {
        "SEN_IEP_OVERDUE": 1,
        "SEN_INTERVENTION_GAP": 2,
        "SEN_PASS_UNSYNCED": 2,
    }
    assert body["source"]["profile_rows"] == 3
    assert body["source"]["gap_rows"] == 5
    assert len(body["source"]["sen_ids"]) == 3
    assert _count("SELECT COUNT(*) FROM sen_profiles WHERE school_id=%s",
                  (SCHOOL,)) == body["profile_count"]

    grade9 = sen_binder.build_dataset(SCHOOL, grade_level=9)
    assert grade9["profile_count"] == 2
    assert grade9["gap_count"] == 3
    assert grade9["counts"] == {
        "SEN_IEP_OVERDUE": 1,
        "SEN_INTERVENTION_GAP": 1,
        "SEN_PASS_UNSYNCED": 1,
    }

    one = sen_binder.build_dataset(SCHOOL, student_id=seeded["first"])
    assert one["profile_count"] == 1
    assert one["gap_count"] == 3


def test_binder_renders_and_reopens_three_formats(tmp_path):
    body = sen_binder.render_binder(
        SCHOOL, grade_level=9, actor="pytest-compliance",
        out_root=tmp_path)
    assert body["status"] == "OK", body
    assert body["profile_count"] == 2
    assert body["gap_count"] == 3
    assert [item["kind"] for item in body["artifacts"]] == [
        "DOCX", "XLSX", "PDF"]
    assert body["audit_ids"]
    assert len(body["audit_ids"]) >= 1

    for item in body["artifacts"]:
        assert len(item["sha256"]) == 64
        assert item["bytes"] > 0
        assert item["artifact_id"]
        assert item["reopened"]["bytes"] == item["bytes"]
        assert "Generated by Alan" in item["footer"]
        assert f"audit {body['audit_ids'][0]}" in item["footer"]
        if item["kind"] == "DOCX":
            assert "Summary" in item["reopened"]["headings"]
            assert "Details" in item["reopened"]["headings"]
            assert item["reopened"]["tables"] >= 2
        elif item["kind"] == "XLSX":
            assert item["reopened"]["sheets"] == ["Data", "Evidence"]
            assert item["reopened"]["data_rows"] == 5  # 2 profiles + 3 gaps
        else:
            assert item["reopened"]["pages"] >= 1
            assert item["reopened"]["has_macros"] is False

    rows = _count("SELECT COUNT(*) FROM chat_artifacts WHERE school_id=%s "
                  "AND run_id=%s AND status='READY'",
                  (SCHOOL, body["run_id"]))
    assert rows == 3
    # The footer's audit id is the render's STARTED row; READY follows it.
    audit_rows = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='sen.binder.render' "
        "AND detail->>'run_id'=%s",
        (SCHOOL, constants.EVENT_ARTIFACT, body["run_id"]))
    assert audit_rows == 2


def test_every_number_matches_a_source_row(tmp_path):
    body = sen_binder.render_binder(
        SCHOOL, grade_level=9, actor="pytest-compliance",
        out_root=tmp_path)
    assert body["counts"] == {
        "SEN_IEP_OVERDUE": 1,
        "SEN_INTERVENTION_GAP": 1,
        "SEN_PASS_UNSYNCED": 1,
    }
    # Recompute the same counts directly from the seeded rows.
    report = sis_adapter.get_sen_compliance_gaps(SCHOOL)
    grade9_profiles = [row for row in report["profiles"]
                       if int(row["grade_level"]) == 9]
    grade9_ids = {int(row["student_id"]) for row in grade9_profiles}
    grade9_gaps = [gap for gap in report["gaps"]
                   if int(gap["student_id"]) in grade9_ids]
    assert body["profile_count"] == len(grade9_profiles) == 2
    assert body["gap_count"] == len(grade9_gaps) == 3


def test_artifact_download_is_tenant_scoped(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    rendered = client.post(
        "/api/v1/chat/sen/binder",
        json={"grade_level": 9},
        headers={"X-API-Key": "sen-test-key"})
    assert rendered.status_code == 200, rendered.text
    body = rendered.json()
    assert body["status"] == "OK"
    artifact = body["artifacts"][0]

    download = client.get(
        f"/api/v1/chat/artifacts/{artifact['artifact_id']}",
        headers={"X-API-Key": "sen-test-key"})
    assert download.status_code == 200, download.text
    assert len(download.content) == artifact["bytes"]

    cross = client.get(
        f"/api/v1/chat/artifacts/{artifact['artifact_id']}",
        headers={"X-API-Key": "other-sen-key"})
    assert cross.status_code == 404, cross.text


def test_preview_and_render_are_compliance_only(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    teacher = _session(client, "T-1", "teacher")
    assert client.get("/api/v1/chat/sen/binder",
                      headers=teacher).status_code == 403
    assert client.post("/api/v1/chat/sen/binder", json={},
                       headers=teacher).status_code == 403

    compliance = _session(client, "C-1", "compliance")
    preview = client.get("/api/v1/chat/sen/binder",
                         params={"grade_level": 9}, headers=compliance)
    assert preview.status_code == 200, preview.text
    assert preview.json()["profile_count"] == 2

    spoofed = client.post(
        "/api/v1/chat/sen/binder",
        json={"grade_level": 9, "school_id": OTHER},
        headers=compliance)
    assert spoofed.status_code == 403, spoofed.text


def test_binder_creates_no_approval_or_outbox_rows(tmp_path):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    sen_binder.render_binder(SCHOOL, out_root=tmp_path, actor="pytest")
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before


def test_empty_scope_is_no_evidence():
    body = sen_binder.build_dataset(SCHOOL, student_id=999999)
    assert body["status"] == "NO_EVIDENCE"
    assert body["profile_count"] == 0
    assert body["alan_can_write"] is False


def test_offline_render_is_deterministic(tmp_path):
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = sen_binder.build_dataset(SCHOOL, grade_level=9)
    second = sen_binder.build_dataset(SCHOOL, grade_level=9)
    assert first["counts"] == second["counts"]
    assert first["evidence_hash"] == second["evidence_hash"]
    assert first["profile_count"] == second["profile_count"]
