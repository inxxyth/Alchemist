"""Wave O — tenant registry, provisioner script, sandbox enforcement.

Postgres-backed (the session ``conftest`` applies ``schema.sql``).  Every
school here is a throwaway uuid-suffixed tenant and is cleaned up after the
test.  Providers are faked/exploding doubles: a sandbox dispatch must never
reach WhatsApp, mail, Teams, a campaign, a family digest or a DOM sinker.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import grading_engine
import main
import policy_pack
from rbac_test_support import session_headers

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "scripts" / "provision_school.py"


def _new_school() -> str:
    return f"waveo_{uuid.uuid4().hex[:16]}"


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM role_assignments WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM schools WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))


def _count(sql: str, params: tuple) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(sql, params)
        return int(cur.fetchone()[0])


def _run_provisioner(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )


@pytest.fixture()
def school():
    sid = _new_school()
    try:
        yield sid
    finally:
        _cleanup(sid)


def _insert_school(school_id: str, *, sandbox: bool) -> None:
    main._ensure_schools_schema()
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO schools (school_id, name, timezone, policy_pack, "
            "sandbox) VALUES (%s, %s, 'Asia/Dubai', NULL, %s) "
            "ON CONFLICT (school_id) DO UPDATE SET sandbox=EXCLUDED.sandbox",
            (school_id, "Wave O synthetic school", sandbox),
        )


def _explode(*_args, **_kwargs):  # pragma: no cover - must never be called
    raise AssertionError("provider must not be called for a sandbox school")


def _audit_detail(school_id: str, action: str) -> list[dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT detail FROM audit_log WHERE school_id=%s AND action=%s "
            "ORDER BY id DESC",
            (school_id, action),
        )
        rows = cur.fetchall()
    out = []
    for (detail,) in rows:
        out.append(detail if isinstance(detail, dict) else json.loads(detail))
    return out


# ---------------------------------------------------------------------------
# Provisioner
# ---------------------------------------------------------------------------

def test_provision_creates_school_roles_and_is_idempotent(school) -> None:
    suffix = uuid.uuid4().hex[:8]
    principal_person = f"waveo-principal-{suffix}"
    it_person = f"waveo-it-{suffix}"
    args = (
        "--school-id", school,
        "--name", "Wave O Synthetic School",
        "--principal-person", principal_person,
        "--it-person", it_person,
        "--sandbox",
    )
    first = _run_provisioner(*args)
    assert first.returncode == 0, first.stderr + first.stdout
    # The generated key is printed exactly once, with the env lines to add.
    assert f"MSOE_API_KEYS={school}:" in first.stdout
    assert "MSOE_POLICY_PACK_MAP" in first.stdout
    assert school in first.stdout

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT name, timezone, policy_pack, sandbox, created_at, "
            "updated_at FROM schools WHERE school_id=%s",
            (school,),
        )
        row = cur.fetchone()
    assert row is not None
    name, timezone, pack, sandbox, created_at, updated_at = row
    assert name == "Wave O Synthetic School"
    assert timezone == "Asia/Dubai"
    expected_pack = policy_pack.load_pack_config(
        policy_pack.default_pack_dir()).pack_id
    assert pack == expected_pack
    assert sandbox is True
    assert created_at is not None and updated_at is not None

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT person_id, role FROM role_assignments "
            "WHERE school_id=%s ORDER BY role",
            (school,),
        )
        assignments = dict(cur.fetchall())
    assert assignments == {
        principal_person: auth_gibbon.canonical_role("principal"),
        it_person: auth_gibbon.canonical_role("system_admin"),
    }

    second = _run_provisioner(*args)
    assert second.returncode == 0, second.stderr + second.stdout
    assert "existing key not shown" in second.stdout
    assert f"MSOE_API_KEYS={school}:" not in second.stdout
    assert _count("SELECT COUNT(*) FROM schools WHERE school_id=%s",
                  (school,)) == 1
    assert _count("SELECT COUNT(*) FROM role_assignments WHERE school_id=%s",
                  (school,)) == 2
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT updated_at FROM schools WHERE school_id=%s",
                    (school,))
        assert cur.fetchone()[0] is not None


def test_provisioner_rejects_invalid_inputs_plainly(school) -> None:
    # Same person cannot hold both provisioned roles (one role per person).
    same = _run_provisioner(
        "--school-id", school, "--name", "X School",
        "--principal-person", "same-person", "--it-person", "same-person",
    )
    assert same.returncode != 0
    assert "same person" in (same.stderr + same.stdout).lower()

    # Empty person identifiers are refused before any database work.
    empty = _run_provisioner(
        "--school-id", school, "--name", "X School",
        "--principal-person", "", "--it-person", "it-person",
    )
    assert empty.returncode != 0
    assert "principal" in (empty.stderr + empty.stdout).lower()

    # A school_id outside the tenant charset is refused.
    bad_id = _run_provisioner(
        "--school-id", "bad/school id", "--name", "X School",
        "--principal-person", "principal-a", "--it-person", "it-a",
    )
    assert bad_id.returncode != 0


# ---------------------------------------------------------------------------
# Sandbox dispatch gate
# ---------------------------------------------------------------------------

def test_sandbox_dispatch_is_simulated_audited_and_sends_nothing(
        school) -> None:
    _insert_school(school, sandbox=True)
    assert main._school_is_sandbox(school) is True

    for channel in ("whatsapp", "email"):
        action_id = f"ACT-WO-{uuid.uuid4().hex[:6].upper()}"
        record = {
            "action_id": action_id,
            "action": "SEND_PARENT_NOTIFICATION",
            "school_id": school,
            "payload": {
                "school_id": school,
                "channel": channel,
                "to": "971500000000",
                "subject": "synthetic sandbox subject",
                "body": "synthetic sandbox body",
            },
        }
        with patch.object(main.messaging, "deliver_whatsapp", _explode), \
                patch.object(main.mail_transport, "deliver", _explode):
            result = main._dispatch_side_effect(record, action_id)
        assert result["simulated"] is True
        assert result["sandbox"] is True
        assert result["failed"] is False
        assert _count(
            "SELECT COUNT(*) FROM action_outbox WHERE action_id=%s",
            (action_id,)) == 0

    blocked = _audit_detail(school, "sandbox.dispatch_blocked")
    assert len(blocked) >= 2
    for detail in blocked:
        assert detail.get("blocked_action") == "SEND_PARENT_NOTIFICATION"
        # No PII ever reaches the sandbox audit row.
        assert "to" not in detail and "body" not in detail
        assert "971500000000" not in json.dumps(detail)


def test_sandbox_local_grading_branch_is_unchanged(school) -> None:
    _insert_school(school, sandbox=True)
    action_id = f"ACT-WO-{uuid.uuid4().hex[:6].upper()}"
    record = {
        "action_id": action_id,
        "action": grading_engine.PUBLISH_ACTION,
        "school_id": school,
        "payload": {"school_id": school},
    }

    def fake_publish(payload, _action_id):
        return {"status": "PUBLISHED", "school_id": payload["school_id"]}

    with patch.object(main.grading_engine, "apply_publish", fake_publish):
        result = main._dispatch_side_effect(record, action_id)
    assert result.get("sandbox") is not True
    assert result["failed"] is False


def test_unknown_school_is_not_sandbox(school) -> None:
    main._ensure_schools_schema()
    assert main._school_is_sandbox(f"waveo_missing_{uuid.uuid4().hex[:8]}") \
        is False
    assert main._school_is_sandbox(school) is False  # no row yet


# ---------------------------------------------------------------------------
# Sandbox toggle endpoint
# ---------------------------------------------------------------------------

def test_sandbox_toggle_principal_only_and_tenant_scoped(school) -> None:
    other = _new_school()
    try:
        client = TestClient(main.app)
        principal = session_headers("principal", school,
                                    person_id="waveo-toggle-principal")
        teacher = session_headers("teacher", school,
                                  person_id="waveo-toggle-teacher")

        enabled = client.post(
            "/api/v1/schools/sandbox", json={"sandbox": True},
            headers=principal,
        )
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["sandbox"] is True
        assert enabled.json()["school_id"] == school
        assert main._school_is_sandbox(school) is True

        # A body claiming another school cannot move the tenant: the toggle
        # acts on the caller's school only.
        cross = client.post(
            "/api/v1/schools/sandbox",
            json={"sandbox": True, "school_id": other},
            headers=principal,
        )
        assert cross.status_code == 200, cross.text
        assert cross.json()["school_id"] == school
        assert main._school_is_sandbox(other) is False

        disabled = client.post(
            "/api/v1/schools/sandbox", json={"sandbox": False},
            headers=principal,
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["sandbox"] is False
        assert main._school_is_sandbox(school) is False

        denied = client.post(
            "/api/v1/schools/sandbox", json={"sandbox": True},
            headers=teacher,
        )
        assert denied.status_code == 403, denied.text
        assert main._school_is_sandbox(school) is False
    finally:
        _cleanup(other)
