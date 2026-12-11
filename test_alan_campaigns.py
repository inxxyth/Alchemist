"""ALAN-1 Day 12 — circular campaign cohort, preview and staged batch.

The gate under test:

* the preview lists recipients, per-language counts and every skipped row with
  its reason;
* one campaign creates exactly one approval, never an outbox row at staging;
* approval execution creates one outbox row per recipient, addressed
  one-to-one, idempotent per recipient and replay-safe;
* no duplicate recipient, no cross-family send, tenant isolation and no full
  address in the preview.

Every student, family, teacher, email and body here is synthetic.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
from alan import campaigns, constants
from alan.ddl import ALAN_DDL, PG_CONFIG

SCHOOL = f"pytest_camp_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_camp_other_{uuid.uuid4().hex[:6]}"

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day12-test-secret-0123456789")

NOW_OPEN = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)  # 13:00 GST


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
    campaigns.ensure_campaign_schema(force=True)


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _student(source_id: str, first: str, family_id: str,
             parent_email: str, language: str, *,
             student_email: str | None = None, active: bool = True,
             grade: int = 9) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name,
                     gender, grade_level, curriculum_track, school_name,
                     emirate, nationality, parent_full_name, parent_email,
                     student_email, parent_phone, vaccination_status,
                     enrollment_date, is_active, family_id, preferred_language)
                VALUES (%s,%s,%s,'Synthetic','F',%s,'British',
                        'Synthetic Campaign School','Dubai','UAE',
                        'Synthetic Guardian',%s,%s,%s,'up_to_date',
                        '2026-08-25',%s,%s,%s)
                RETURNING student_id
                """,
                (SCHOOL, source_id, first, grade, parent_email, student_email,
                 f"+97150{uuid.uuid4().int % 10**7:07d}", active, family_id,
                 language),
            )
            student_id = int(cur.fetchone()[0])
        conn.commit()
        return student_id
    finally:
        conn.close()


def _staff(source_id: str, name: str, email: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO staff
                    (school_id, source_staff_id, full_name, email, role,
                     is_available, max_periods, assigned)
                VALUES (%s,%s,%s,%s,'teacher',TRUE,6,0)
                RETURNING staff_id
                """,
                (SCHOOL, source_id, name, email),
            )
            staff_id = int(cur.fetchone()[0])
        conn.commit()
        return staff_id
    finally:
        conn.close()


def _slot(teacher_ref: str, period: int) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO timetable_slots
                    (school_id, class_name, subject, teacher_ref, room,
                     day_of_week, period, term)
                VALUES (%s,'9B','Physics',%s,'R1',0,%s,'TERM-1')
                """,
                (SCHOOL, teacher_ref, period),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def seeded():
    _apply_schema()
    # Family A: two siblings, Arabic, one parent address.
    _student("A-1", "Amina", "fam-a", "parent.a@example.test", "ar")
    _student("A-2", "Bilal", "fam-a", "parent.a@example.test", "ar")
    # Family B: one student, English.
    _student("B-1", "Hind", "fam-b", "parent.b@example.test", "en")
    # Family C: no parent email -> one skip.
    _student("C-1", "Omar", "fam-c", "", "en")
    # Student D: school-issued student email wins for a student circular.
    _student("D-1", "Layla", "fam-d", "parent.d@example.test", "en",
             student_email="student.d@example.test")
    # Student E: no student email -> parent fallback.
    _student("E-1", "Yousef", "fam-e", "parent.e@example.test", "en")
    # Inactive student: excluded unless the caller asks for inactive rows.
    _student("F-1", "Sara", "fam-f", "parent.f@example.test", "en",
             active=False)
    _staff("T-1", "Teacher One", "teacher.one@example.test")
    _staff("T-2", "Teacher Two", "teacher.two@example.test")
    _staff("T-3", "Teacher Three", "")
    _slot("T-1", 1)
    _slot("T-2", 2)
    _slot("T-3", 3)
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute(
                    "DELETE FROM action_outbox WHERE action_id IN "
                    "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
                    (school,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM audit_log WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM timetable_slots WHERE school_id=%s",
                            (school,))
                cur.execute("DELETE FROM staff WHERE school_id=%s", (school,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "camp-test-key", OTHER: "other-camp-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


@pytest.fixture()
def store():
    return main.ApprovalStore()


def _session(client: TestClient, person_id: str, role: str,
             school_id: str = SCHOOL) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": school_id,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _family_request(**overrides) -> dict:
    request = {
        "subject": "Synthetic family circular",
        "body": "Synthetic notice for families.",
        "audience": "family",
        "grade_level": 9,
        "priority": "URGENT_COMPLIANCE",
    }
    request.update(overrides)
    return request


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------

def test_family_preview_merges_siblings_and_counts_languages():
    preview = campaigns.preview(SCHOOL, _family_request(), now_utc=NOW_OPEN)
    assert preview["status"] == "OK"
    assert preview["recipient_count"] == 4  # A, B, D, E
    assert preview["language_counts"] == {"ar": 1, "en": 3}
    assert preview["merged_siblings"] == 1
    assert preview["skip_count"] == 1
    assert preview["skips"][0]["reason"] == "NO_PARENT_EMAIL"
    assert preview["skips"][0]["family_id"] == "fam-c"
    assert preview["routing_counts"] == {"parent_email": 4}

    # The preview never prints the full mailbox.
    blob = repr(preview)
    assert "parent.a@example.test" not in blob
    assert "p***@example.test" in blob


def test_student_preview_prefers_student_email_then_parent():
    preview = campaigns.preview(
        SCHOOL, _family_request(audience="student"), now_utc=NOW_OPEN)
    assert preview["recipient_count"] == 5  # A1, A2, B1, D1, E1
    assert preview["routing_counts"] == {
        "student_email": 1,
        "parent_email_fallback": 4,
    }
    assert preview["skip_count"] == 1
    assert preview["skips"][0]["reason"] == "NO_EMAIL"
    assert preview["skips"][0]["student_id"] is not None


def test_teacher_preview_resolves_class_teachers():
    preview = campaigns.preview(
        SCHOOL,
        _family_request(audience="teachers", class_name="9B",
                        grade_level=None),
        now_utc=NOW_OPEN,
    )
    assert preview["recipient_count"] == 2
    assert preview["routing_counts"] == {"staff_email": 2}
    assert preview["skip_count"] == 1
    assert preview["skips"][0]["reason"] == "NO_TEACHER_EMAIL"


def test_teacher_audience_requires_a_class():
    with pytest.raises(campaigns.CampaignError) as refused:
        campaigns.preview(SCHOOL, _family_request(audience="teachers"))
    assert refused.value.code == "CLASS_REQUIRED"


def test_inactive_students_are_excluded_by_default_and_counted_when_asked():
    default = campaigns.preview(SCHOOL, _family_request(), now_utc=NOW_OPEN)
    assert default["recipient_count"] == 4
    with_inactive = campaigns.preview(
        SCHOOL, _family_request(include_inactive=True), now_utc=NOW_OPEN)
    assert with_inactive["recipient_count"] == 5
    assert with_inactive["language_counts"] == {"ar": 1, "en": 4}


def test_preview_scrubs_pii_and_writes_no_approval():
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    preview = campaigns.preview(
        SCHOOL,
        _family_request(body=("Synthetic notice for Amina Synthetic; "
                              "call +971500000099 or parent.a@example.test.")),
        now_utc=NOW_OPEN,
    )
    assert preview["redaction_count"] >= 2
    assert "Amina Synthetic" not in preview["body"]
    assert "parent.a@example.test" not in preview["body"]
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def test_stage_creates_one_approval_and_two_circular_artifacts(
        store, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    result = campaigns.stage_campaign(
        SCHOOL, _family_request(), actor="pytest-principal",
        approval_store=store, now_utc=NOW_OPEN)
    assert result["status"] == "STAGED", result
    assert result["idempotent"] is False
    assert result["approval_id"]
    assert result["preview"]["recipient_count"] == 4
    assert [item["kind"] for item in result["artifacts"]] == ["DOCX", "PDF"]
    for item in result["artifacts"]:
        assert len(item["sha256"]) == 64
        assert item["bytes"] > 0
        assert "Generated by Alan" in item["footer"]
        assert item["download_path"].startswith("/api/v1/chat/artifacts/")

    approval = store.get(result["approval_id"])
    assert approval["action"] == "SEND_CAMPAIGN"
    assert approval["status"] == "PENDING_HUMAN_APPROVAL"
    payload = approval["payload"]
    assert len(payload["recipients"]) == 4
    assert payload["campaign_key"] == result["campaign_key"]
    assert payload["artifact_ids"] == [
        item["artifact_id"] for item in result["artifacts"]]
    assert payload["language_counts"] == {"ar": 1, "en": 3}
    # Staging creates no outbox row.
    assert _count("SELECT COUNT(*) FROM action_outbox WHERE action_id=%s",
                  (result["approval_id"],)) == 0


def test_stage_is_idempotent_for_the_same_plan(store, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    first = campaigns.stage_campaign(
        SCHOOL, _family_request(), actor="pytest", approval_store=store,
        now_utc=NOW_OPEN)
    second = campaigns.stage_campaign(
        SCHOOL, _family_request(), actor="pytest", approval_store=store,
        now_utc=NOW_OPEN)
    assert first["status"] == "STAGED"
    assert second["status"] == "STAGED"
    assert second["idempotent"] is True
    assert second["approval_id"] == first["approval_id"]
    assert _count(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s "
        "AND action='SEND_CAMPAIGN'", (SCHOOL,)) == 1


def test_stage_refuses_an_empty_cohort(store):
    result = campaigns.stage_campaign(
        SCHOOL, _family_request(grade_level=12), actor="pytest",
        approval_store=store, now_utc=NOW_OPEN)
    assert result["status"] == "NO_EVIDENCE"
    assert result["refusal_code"] == "NO_RECIPIENTS"


def test_stage_refuses_the_curfew(store, monkeypatch):
    before = _count(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s "
        "AND action='SEND_CAMPAIGN'", (SCHOOL,))
    monkeypatch.setattr(
        campaigns.curfew_guard, "evaluate_curfew_window",
        lambda *args, **kwargs: {
            "allowed_now": False,
            "release_at_utc": "2026-11-19T03:00:00+00:00",
            "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST",
        })
    result = campaigns.stage_campaign(
        SCHOOL, _family_request(priority="ROUTINE",
                                subject="Synthetic curfew circular"),
        actor="pytest", approval_store=store, now_utc=NOW_OPEN)
    assert result["status"] == "REFUSED"
    assert result["refusal_code"] == "CURFEW_ACTIVE"
    assert _count(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s "
        "AND action='SEND_CAMPAIGN'", (SCHOOL,)) == before


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def test_execute_creates_one_outbox_row_per_recipient_and_is_replay_safe(
        client, store, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    staged = campaigns.stage_campaign(
        SCHOOL, _family_request(), actor="pytest", approval_store=store,
        now_utc=NOW_OPEN)
    approval_id = staged["approval_id"]
    expected = staged["preview"]["recipient_count"]
    principal = _session(client, "P-CAMP", "principal")

    first = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "pytest", "note": ""},
        headers=principal)
    assert first.status_code == 200, first.text
    result = first.json()["executed_result"]
    assert result["sent"] == expected
    assert result["failed_count"] == 0
    assert result["recipient_count"] == expected
    assert len(set(result["outbox_ids"])) == expected
    assert _count(
        "SELECT COUNT(*) FROM action_outbox WHERE action_id=%s "
        "AND status='SUCCEEDED'", (approval_id,)) == expected

    # Replay: the stored result is returned and no new outbox row is created.
    second = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "pytest", "note": ""},
        headers=principal)
    assert second.status_code == 200, second.text
    assert second.json()["executed_result"].get("idempotent") is True
    assert _count("SELECT COUNT(*) FROM action_outbox WHERE action_id=%s",
                  (approval_id,)) == expected


def test_campaign_download_returns_the_registered_bytes(
        client, store, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    staged = campaigns.stage_campaign(
        SCHOOL, _family_request(), actor="pytest", approval_store=store,
        now_utc=NOW_OPEN)
    artifact = staged["artifacts"][0]
    download = client.get(artifact["download_path"],
                          headers=_session(client, "P-CAMP", "principal"))
    assert download.status_code == 200, download.text
    assert len(download.content) == artifact["bytes"]
    import hashlib
    assert hashlib.sha256(download.content).hexdigest() == artifact["sha256"]


# ---------------------------------------------------------------------------
# Tenant, permission and offline
# ---------------------------------------------------------------------------

def test_preview_is_tenant_scoped_and_body_spoof_is_refused(client):
    own = client.post("/api/v1/plugin/campaigns/preview",
                      json=_family_request(),
                      headers=_session(client, "P-CAMP", "principal"))
    assert own.status_code == 200, own.text
    assert own.json()["recipient_count"] == 4

    other = client.post("/api/v1/plugin/campaigns/preview",
                        json=_family_request(),
                        headers=_session(client, "P-OTHER", "principal",
                                         school_id=OTHER))
    assert other.status_code == 200
    assert other.json()["recipient_count"] == 0

    spoof = client.post("/api/v1/plugin/campaigns/preview",
                        json={**_family_request(), "school_id": OTHER},
                        headers=_session(client, "P-CAMP2", "principal"))
    assert spoof.status_code == 403, spoof.text


def test_teacher_is_denied_and_admin_allowed(client):
    teacher = _session(client, "T-12", "teacher")
    assert client.post("/api/v1/plugin/campaigns/preview",
                       json=_family_request(),
                       headers=teacher).status_code == 403
    admin = _session(client, "A-12", "admin")
    assert client.post("/api/v1/plugin/campaigns/preview",
                       json=_family_request(),
                       headers=admin).status_code == 200


def test_offline_preview_is_deterministic():
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = campaigns.preview(SCHOOL, _family_request(), now_utc=NOW_OPEN)
    second = campaigns.preview(SCHOOL, _family_request(), now_utc=NOW_OPEN)
    assert first["plan_version"] == second["plan_version"]
    assert first["recipient_count"] == second["recipient_count"]
    assert first["language_counts"] == second["language_counts"]
