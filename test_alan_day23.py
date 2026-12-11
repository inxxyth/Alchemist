"""ALAN-1 Day 23 — role/privacy matrix and retention scope.

The front-office role is the least-privilege desk: attendance/family work and
chat, never clinic detail, fees, approvals, audit or the executive co-pilot.
Retention now covers voice transcripts (scrubbed personal data) while memory,
clinic records and students stay outside the automatic sweep.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import main
import retention_sweep
import security
from alan.ddl import PG_CONFIG, ensure_schema

SECRET_ENV = main.HOST_CONFIG.launch_secret_env
TEST_SECRET = "day23-role-secret-0123456789abcdef"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=3)


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        for table in ("connector_accounts", "voice_sessions", "agent_memory",
                      "approval_actions", "audit_log", "students"):
            cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
            if cur.fetchone()[0] is not None:
                if table == "approval_actions":
                    cur.execute(
                        "DELETE FROM action_outbox WHERE action_id IN "
                        "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
                        (school_id,))
                cur.execute(f"DELETE FROM {table} WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    sid = f"pytest_day23_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv(SECRET_ENV, TEST_SECRET)
    ensure_schema()
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    yield sid
    _cleanup(sid)


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def _session(client: TestClient, school: str, person: str,
             role: str) -> dict[str, str]:
    assertion = auth_gibbon.sign_payload({
        "person_id": person,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, TEST_SECRET)
    response = client.post("/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_front_office_cannot_see_clinic_fees_or_admin_surfaces(school, client):
    # docs/RBAC-PLAN.md §2 decision 3 + §3: front office keeps routine
    # attendance/family work (attendance:approve) but never clinic, leadership
    # dashboards, audit or connector administration.
    headers = _session(client, school, "FO-1", "front office")
    me = client.get("/api/v1/me", headers=headers)
    assert me.status_code == 200, me.text
    permissions = set(me.json()["permissions"])
    assert "front_office" in permissions
    for forbidden in ("clinic", "compliance", "executive", "approvals",
                      "audit", "timetable.generate"):
        assert forbidden not in permissions
    scopes = set(me.json()["scopes"])
    assert "attendance:approve" in scopes
    assert "family:approve" in scopes
    assert not any(scope.startswith("clinic:") for scope in scopes)

    # Clinic detail and leadership data stay refused by the API, not merely
    # hidden in the SPA.
    assert client.get("/api/v1/clinic/students", headers=headers).status_code == 403
    assert client.post(
        "/api/v1/executive/query", headers=headers,
        json={"query": "Show fee overdue students", "school_id": school},
    ).status_code == 403
    assert client.get("/api/v1/audit/log", headers=headers).status_code == 403

    # The attendance desk and its approval queue are now explicitly allowed:
    # attendance:approve is the front office's routine authority.
    assert client.get("/api/v1/approvals/pending",
                      headers=headers).status_code == 200
    assert client.get(
        "/api/v1/attendance/outreach", headers=headers).status_code == 200

    # Chat remains a content surface; ROI does not. The connectors prefix is
    # per-person staff surfaces (health/connect/revoke, _require_chat), not
    # connector admin: docs/RBAC-PLAN.md decision 4 keeps the IT admin to
    # zero student content, and front_office legitimately connects their own
    # Gmail for family drafts (decision table §3: family:approve routine).
    assert client.get("/api/v1/chat/threads", headers=headers).status_code == 200
    assert client.get("/api/v1/roi/report", headers=headers).status_code == 403
    assert client.get(
        "/api/v1/plugin/connectors", headers=headers).status_code == 200


def test_retention_covers_voice_transcripts_but_not_memory_or_students(school):
    assert retention_sweep.ALLOWED_TABLES["voice_sessions"] == (
        "started_at", "timestamptz")
    assert "agent_memory" not in retention_sweep.ALLOWED_TABLES
    assert "students" not in retention_sweep.ALLOWED_TABLES
    assert not any(name.startswith("clinic_")
                   for name in retention_sweep.ALLOWED_TABLES)

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (
                    school_id, source_student_id, first_name, last_name, gender,
                    date_of_birth, grade_level, curriculum_track, school_name,
                    emirate, nationality, parent_full_name, parent_email,
                    parent_phone, vaccination_status, enrollment_date
                ) VALUES (%s,%s,'Synthetic','Retention','F',DATE '2013-01-01',
                          9,'CBSE','Synthetic Test School','Dubai','UAE',
                          'Synthetic Parent','parent@example.test',
                          '+971 50 000 0000','up_to_date',DATE '2022-09-01')
                RETURNING student_id
                """,
                (school, f"SYN-{uuid.uuid4().hex[:8]}"),
            )
            student_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO voice_sessions "
                "(voice_id, school_id, person_id, mode, provider, status, "
                " started_at, transcript, consent) "
                "VALUES (%s,%s,'P-old','push_to_talk','fixture-stt','ENDED',"
                " NOW() - INTERVAL '90 days', '[]'::jsonb, '{}'::jsonb)",
                (f"vo_{uuid.uuid4().hex[:16]}", school),
            )
            cur.execute(
                "INSERT INTO agent_memory "
                "(school_id, actor, scope, key, value, source, confidence, "
                " created_at, updated_at) "
                "VALUES (%s,'P-old','user','tone','\"formal\"'::jsonb,"
                " 'explicit',1.000,NOW() - INTERVAL '90 days',"
                " NOW() - INTERVAL '90 days')",
                (school,),
            )
        conn.commit()
    finally:
        conn.close()

    here = os.path.dirname(os.path.abspath(__file__))
    completed = subprocess.run(
        [sys.executable, os.path.join(here, "retention_sweep.py"),
         "--apply", "--days", "30", "--school-id", school],
        capture_output=True, text=True, timeout=180,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM voice_sessions WHERE school_id=%s",
                        (school,))
            assert int(cur.fetchone()[0]) == 0
            cur.execute("SELECT count(*) FROM agent_memory WHERE school_id=%s",
                        (school,))
            assert int(cur.fetchone()[0]) == 1
            cur.execute("SELECT count(*) FROM students WHERE school_id=%s",
                        (school,))
            assert int(cur.fetchone()[0]) == 1
    finally:
        conn.close()
