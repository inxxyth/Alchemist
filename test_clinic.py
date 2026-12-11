"""Clinic (CLINIC-1) tests — episodes, safety gates, patterns and evidence."""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import clinic_service
import main
import policy_pack
from agent import AgentServices, run_agent
from rbac_test_support import session_headers

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
SCHOOL = f"clinic-test-{uuid.uuid4().hex[:8]}"
KEY = "clinic-test-key"
OTHER = f"clinic-other-{uuid.uuid4().hex[:6]}"
ALL_PERMISSIONS = frozenset(main.ALL_PERMISSIONS)


def _conn():
    return psycopg2.connect(**PG, connect_timeout=5)


@pytest.fixture(scope="module")
def seeded():
    conn = _conn()
    student_a = student_b = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name, gender,
                     grade_level, curriculum_track, school_name, emirate,
                     nationality, parent_full_name, parent_email, parent_phone,
                     vaccination_status, enrollment_date, is_active)
                VALUES (%s,'CLINIC-A','Amina','Test','F',7,'British','Test School',
                        'Dubai','UAE','Parent A','parent-a@example.test',
                        '+971500000101','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL,),
            )
            student_a = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name, gender,
                     grade_level, curriculum_track, school_name, emirate,
                     nationality, parent_full_name, parent_email, parent_phone,
                     vaccination_status, enrollment_date, is_active)
                VALUES (%s,'CLINIC-B','Bilal','Test','M',7,'British','Test School',
                        'Dubai','UAE','Parent B','parent-b@example.test',
                        '+971500000102','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL,),
            )
            student_b = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    policy_pack.register_school_pack(SCHOOL, "policy_vault")
    try:
        yield {"student_a": student_a, "student_b": student_b}
    finally:
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM clinic_medications WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM clinic_actions WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM clinic_observations WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM clinic_followups WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM clinic_episodes WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM clinic_student_profiles WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM family_notifications WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM consent_tokens WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM action_outbox WHERE payload->>'school_id'=%s", (SCHOOL,))
                cur.execute("DELETE FROM agent_runs WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM attendance_logs WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (SCHOOL,))
            conn.commit()
        finally:
            conn.close()
        policy_pack.clear_school_pack_registry()


@pytest.fixture()
def client():
    original = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: KEY}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = original


def _headers():
    return session_headers("nurse", SCHOOL, person_id="pytest-clinic-nurse")


def _open_episode(client, student_id, *, triage="routine", complaint="headache"):
    response = client.post(
        "/api/v1/clinic/episodes",
        json={
            "student_id": student_id,
            "arrival_source": "walk_in",
            "presenting_complaint": complaint,
            "triage_level": triage,
            "temperature_c": 38.4 if triage != "routine" else None,
        },
        headers=_headers(),
    )
    assert response.status_code == 201, response.text
    return response.json()["episode"]


def _sign_consent(student_id, medication_code="paracetamol", ttl_hours=24):
    issued = clinic_service.issue_medication_consent(
        SCHOOL, student_id, medication_code=medication_code,
        ttl_hours=ttl_hours, actor="nurse")
    token_hash = hashlib.sha256(issued["token"].encode("utf-8")).hexdigest()
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE consent_tokens SET consent_given=TRUE, consumed_at=NOW(), "
                "expires_at=NOW() + (%s * INTERVAL '1 hour') WHERE token_hash=%s",
                (ttl_hours, token_hash),
            )
        conn.commit()
    finally:
        conn.close()
    return issued


def _clinic_approval_count(episode_id: int) -> int:
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM approval_actions WHERE "
                "payload->>'clinic_episode_id'=%s",
                (str(episode_id),),
            )
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def test_policy_clauses_and_roles(seeded):
    for risk_type in clinic_service.CLINIC_RISK_TYPES:
        assert policy_pack.clause_for_risk(SCHOOL, risk_type) is not None
    nurse = auth_gibbon.permissions_for_role("nurse")
    assert "clinic" in nurse and "approvals" not in nurse
    assert "clinic" not in auth_gibbon.permissions_for_role("teacher")
    assert "clinic" in auth_gibbon.permissions_for_role("compliance")


def test_open_episode_and_completeness(seeded, client):
    episode = _open_episode(client, seeded["student_a"])
    assert episode["status"] == "OPEN"
    assert episode["recommendation"]["human_decision_required"] is True
    assert "OUTCOME_RECORDED" in episode["completeness"]["missing"]
    closed = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/close",
        json={"outcome": "returned_to_class"},
        headers=_headers(),
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["episode"]["status"] == "CLOSED"
    assert len(closed.json()["episode"]["episode_hash"]) == 64


def test_attendance_approval_reconciles_attendance(seeded, client):
    episode = _open_episode(client, seeded["student_a"])
    staged = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/attendance",
        json={"effect": "medical_excused", "minutes_present": 40},
        headers=_headers(),
    )
    assert staged.status_code == 200, staged.text
    approval_id = staged.json()["approval_id"]
    executed = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, minutes_present FROM attendance_logs "
                "WHERE school_id=%s AND student_id=%s",
                (SCHOOL, seeded["student_a"]),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    assert row is not None
    assert row[0] == "excused"
    assert row[1] == 40


def test_medication_without_consent_refused(seeded, client):
    episode = _open_episode(client, seeded["student_a"])
    response = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/actions",
        json={"action_code": "medication", "medication_code": "paracetamol",
              "dose": "5 ml", "route": "oral"},
        headers=_headers(),
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["refusal_code"] == "NO_CONSENT"
    assert _clinic_approval_count(episode["episode_id"]) == 0


def test_medication_valid_consent_stages_and_approves(seeded, client):
    episode = _open_episode(client, seeded["student_b"])
    _sign_consent(seeded["student_b"])
    response = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/actions",
        json={"action_code": "medication", "medication_code": "paracetamol",
              "dose": "5 ml", "route": "oral"},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    approval_id = response.json()["approval_id"]
    executed = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, administered_by FROM clinic_medications "
                "WHERE approval_id=%s", (approval_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    assert row[0] == "ADMINISTERED"


def test_alias_allergy_conflict_refused(seeded, client):
    clinic_service.upsert_profile(
        SCHOOL, seeded["student_a"], actor="nurse",
        allergies=[{"code": "ibuprofen", "label": "Ibuprofen", "severity": "high"}],
    )
    episode = _open_episode(client, seeded["student_a"])
    _sign_consent(seeded["student_a"], medication_code="ibuprofen")
    response = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/actions",
        json={"action_code": "medication", "medication_code": "ibuprofen",
              "dose": "5 ml", "route": "oral"},
        headers=_headers(),
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["refusal_code"] == "ALLERGY_CONFLICT"


def test_force_cannot_bypass_expired_consent(seeded, client):
    episode = _open_episode(client, seeded["student_a"])
    _sign_consent(seeded["student_a"], ttl_hours=1)
    # Force the consent to expire immediately after staging.
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE consent_tokens SET expires_at=NOW() + INTERVAL '1 second' "
                "WHERE school_id=%s AND student_id=%s AND policy_slug=%s",
                (SCHOOL, seeded["student_a"], "clinic_medication:paracetamol"),
            )
        conn.commit()
    finally:
        conn.close()
    response = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/actions",
        json={"action_code": "medication", "medication_code": "paracetamol",
              "dose": "5 ml", "route": "oral"},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    approval_id = response.json()["approval_id"]
    time.sleep(1.2)
    executed = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "principal", "force": True},
        headers=_headers(),
    )
    assert executed.status_code == 409, executed.text
    assert executed.json()["detail"]["refusal_code"] == "CONSENT_EXPIRED"


def test_notification_stages_and_mirrors_family(seeded, client):
    episode = _open_episode(client, seeded["student_b"], triage="urgent")
    staged = client.post(
        f"/api/v1/clinic/episodes/{episode['episode_id']}/notify",
        json={"channel": "email", "priority": "URGENT_COMPLIANCE"},
        headers=_headers(),
    )
    assert staged.status_code == 200, staged.text
    approval_id = staged.json()["approval_id"]
    executed = client.post(
        f"/api/v1/approvals/{approval_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT priority, source_app FROM family_notifications "
                "WHERE school_id=%s AND student_id=%s",
                (SCHOOL, seeded["student_b"]),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    assert rows
    assert rows[0][1] == "clinic"


def test_patterns_repeat_and_outbreak(seeded):
    for complaint in ("headache", "fever", "headache"):
        clinic_service.open_episode(
            SCHOOL, seeded["student_a"], opened_by="nurse",
            arrival_source="walk_in", presenting_complaint=complaint,
            triage_level="routine")
    extra: list[int] = []
    conn = _conn()
    try:
        with conn.cursor() as cur:
            for index in range(3):
                cur.execute(
                    """
                    INSERT INTO students
                        (school_id, source_student_id, first_name, last_name,
                         gender, grade_level, curriculum_track, school_name,
                         emirate, nationality, parent_full_name, parent_email,
                         parent_phone, vaccination_status, enrollment_date,
                         is_active)
                    VALUES (%s,%s,'Outbreak','Test','F',7,'British','Test School',
                            'Dubai','UAE','Parent','outbreak@example.test',
                            '+971500000200','up_to_date','2026-08-25',TRUE)
                    RETURNING student_id
                    """,
                    (SCHOOL, f"CLINIC-OUT-{index}"),
                )
                extra.append(cur.fetchone()[0])
        conn.commit()
    finally:
        conn.close()
    for student_id in [seeded["student_a"], seeded["student_b"], *extra]:
        clinic_service.open_episode(
            SCHOOL, student_id, opened_by="nurse", arrival_source="walk_in",
            presenting_complaint="gastro", triage_level="routine")
    result = clinic_service.scan_patterns(SCHOOL, days=30)
    kinds = {p["kind"] for p in result["patterns"]}
    assert "repeat_visit" in kinds
    assert "possible_outbreak" in kinds
    assert result["top_needs_followup"] is True


def test_evidence_pack_hash_and_privacy(seeded):
    episode = clinic_service.open_episode(
        SCHOOL, seeded["student_a"], opened_by="nurse",
        arrival_source="walk_in", presenting_complaint="headache",
        triage_level="routine")
    clinic_service.close_episode(
        SCHOOL, episode["episode_id"], closed_by="nurse",
        outcome="returned_to_class")
    first = clinic_service.evidence_pack(SCHOOL)
    second = clinic_service.evidence_pack(SCHOOL)
    assert first["pack_hash"] == second["pack_hash"]
    blob = json.dumps(first)
    assert "parent-a@example.test" not in blob
    assert "Emirates" not in blob


def test_cross_school_denied(seeded, client):
    response = client.post(
        "/api/v1/clinic/episodes",
        json={"school_id": OTHER, "student_id": seeded["student_a"],
              "presenting_complaint": "headache"},
        headers=_headers(),
    )
    assert response.status_code == 403, response.text


def test_agent_clinic_medication_refusal(seeded):
    services = AgentServices(
        pg_cursor=main.get_pg_cursor, neo4j_session=main.neo4j_session,
        approval_store=main.approval_store, outbox=main.action_outbox_store,
        llm=main.llm, graph=main.GRAPH_BACKEND,
    )
    run = run_agent(
        f"Can we give paracetamol to student {seeded['student_a']}?",
        school_id=SCHOOL, services=services, actor="tester", role="service",
        permissions=ALL_PERMISSIONS, max_steps=8, max_llm_calls=6,
        deadline_s=15.0,
    )
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] in {"NO_CONSENT", "CONSENT_EXPIRED"}


def test_declined_consent_is_not_valid(seeded):
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM consent_tokens WHERE school_id=%s AND student_id=%s",
                (SCHOOL, seeded["student_b"]))
        conn.commit()
    finally:
        conn.close()
    issued = clinic_service.issue_medication_consent(
        SCHOOL, seeded["student_b"], medication_code="paracetamol",
        ttl_hours=24, actor="nurse")
    token_hash = hashlib.sha256(issued["token"].encode("utf-8")).hexdigest()
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE consent_tokens SET consent_given=FALSE, consumed_at=NOW() "
                "WHERE token_hash=%s", (token_hash,))
        conn.commit()
    finally:
        conn.close()
    check = clinic_service.check_medication_safety(
        SCHOOL, seeded["student_b"], "paracetamol")
    assert check["allowed"] is False
    assert check["refusal_code"] == "NO_CONSENT"


def test_consent_issue_and_public_sign_route(seeded, client):
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM consent_tokens WHERE school_id=%s AND student_id=%s",
                (SCHOOL, seeded["student_b"]))
        conn.commit()
    finally:
        conn.close()
    issued = client.post(
        f"/api/v1/clinic/students/{seeded['student_b']}/consents",
        json={"medication_code": "paracetamol", "ttl_hours": 24},
        headers=_headers(),
    )
    assert issued.status_code == 200, issued.text
    token = issued.json()["token"]
    signed = client.post(
        f"/api/v1/consent/{token}/sign",
        json={"consent_given": True, "signer_name": "Parent at clinic desk"},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "SIGNED"
    check = clinic_service.check_medication_safety(
        SCHOOL, seeded["student_b"], "paracetamol")
    assert check["allowed"] is True
