"""ALAN-1 Day 14 — per-person Gmail and Calendar connectors.

The tests pin the gate: each staff member connects their own account, one
person cannot see or revoke another's, the health names the exact missing
input, the inbox is a read-only PII-scrubbed preview, and no token is ever
accepted or returned.  Every fixture is synthetic.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
from alan import connector_accounts, connectors
from alan.ddl import ALAN_DDL, PG_CONFIG

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env, "day14-test-secret")

API_KEY = "day14-connectors-key"


def _new_school(prefix: str = "day14") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=3)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM connector_accounts WHERE school_id = %s",
                        (school_id,))
            cur.execute("DELETE FROM audit_log WHERE school_id = %s",
                        (school_id,))
            cur.execute(
                "DELETE FROM action_outbox WHERE action_id IN "
                "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
                (school_id,),
            )
            cur.execute("DELETE FROM approval_actions WHERE school_id = %s",
                        (school_id,))
        conn.commit()
    finally:
        conn.close()


def _write_fixture(root: Path, school_id: str) -> None:
    gmail = {
        "connector": "gmail",
        "school_id": school_id,
        "as_of": "2026-11-19",
        "items": [
            {
                "external_id": "msg-syn-1",
                "summary": "Synthetic parent query from parent@example.test "
                           "about the Grade 9 trip.",
                "occurred_at": "2026-11-19T08:00:00+04:00",
                "labels": ["inbox", "parent@example.test"],
            },
            {
                "external_id": "msg-syn-2",
                "summary": "Synthetic staff note about a room change.",
                "occurred_at": "2026-11-19T09:00:00+04:00",
                "labels": ["inbox", "staff"],
            },
        ],
    }
    calendar = {
        "connector": "calendar",
        "school_id": school_id,
        "as_of": "2026-11-19",
        "items": [
            {
                "external_id": "evt-syn-1",
                "summary": "Synthetic leadership briefing",
                "occurred_at": "2026-11-20T07:30:00+04:00",
                "labels": ["calendar"],
            }
        ],
    }
    for name, payload in (("gmail", gmail), ("calendar", calendar)):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{school_id}.json").write_text(
            json.dumps(payload), encoding="utf-8")


@pytest.fixture()
def school(tmp_path, monkeypatch):
    sid = _new_school()
    _apply_schema()
    _write_fixture(tmp_path, sid)
    monkeypatch.setattr(connectors, "FIXTURE_DIR", tmp_path)
    monkeypatch.delenv("COMPOSIO_API_KEY", raising=False)
    monkeypatch.delenv("MSOE_COMPOSIO_MCP_URL", raising=False)
    previous = dict(main.API_KEYS)
    main.API_KEYS = {sid: API_KEY}
    try:
        yield sid
    finally:
        main.API_KEYS = previous
        _cleanup(sid)


def _client() -> TestClient:
    return TestClient(main.app)


def _session(client: TestClient, person_id: str, role: str = "teacher",
             school: str = "") -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _audit_rows(school_id: str) -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT action, outcome, detail FROM audit_log "
                "WHERE school_id = %s AND event_type = %s",
                (school_id, audit_log.EVENT_AUTH),
            )
            return [
                {"action": row[0], "outcome": row[1], "detail": row[2]}
                for row in cur.fetchall()
            ]
    finally:
        conn.close()


def _count_outbox(school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
                "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
                (school_id,),
            )
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def test_health_is_per_person_and_names_the_missing_input(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    response = client.get("/api/v1/plugin/connectors", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "OK"
    assert body["alan_can_write"] is False
    by_name = {row["connector"]: row for row in body["connectors"]}
    # Day 14 shipped Gmail + Calendar; Day 16 adds Teams as a third per-person
    # connector. The set is exact: nothing else may appear, and Teams appears
    # separately from Microsoft 365 mail.
    assert set(by_name) == {"gmail", "calendar", "teams"}
    for row in by_name.values():
        assert row["status"] == "BLOCKED"
        assert row["reason"] == "NOT_CONNECTED"
        assert row["detail"]
        assert row["account"] is None
    assert "COMPOSIO_API_KEY" not in json.dumps(body)


def test_connect_records_only_a_reference_and_never_a_token(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    response = client.post(
        "/api/v1/plugin/connectors/gmail/connect",
        json={"token": "super-secret-value", "email": "real@example.test"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["account"]["status"] == "ACTIVE"
    assert body["account"]["token_ref"] == "composio:session"
    assert body["account"]["account_ref"].startswith("composio:")
    assert "super-secret-value" not in json.dumps(body)
    assert "real@example.test" not in json.dumps(body)

    health = client.get("/api/v1/plugin/connectors", headers=headers).json()
    gmail = next(row for row in health["connectors"] if row["connector"] == "gmail")
    assert gmail["status"] == "FIXTURE"
    assert gmail["source"] == "fixture"
    assert gmail["account"]["token_ref"] == "composio:session"
    assert "super-secret-value" not in json.dumps(health)


def test_inbox_is_the_callers_own_and_pii_scrubbed(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    other = _session(client, "T-B", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=headers).status_code == 200

    inbox = client.get("/api/v1/plugin/connectors/inbox", headers=headers)
    assert inbox.status_code == 200, inbox.text
    body = inbox.json()
    assert body["status"] == "OK"
    assert body["source"] == "fixture"
    assert body["row_count"] == 2
    assert len(body["items"]) == 2
    assert body["alan_can_write"] is False
    assert "parent@example.test" not in json.dumps(body)
    assert "real@example.test" not in json.dumps(body)

    blocked = client.get("/api/v1/plugin/connectors/inbox", headers=other)
    assert blocked.status_code == 200
    blocked_body = blocked.json()
    assert blocked_body["status"] == "BLOCKED"
    assert blocked_body["reason"] == "NOT_CONNECTED"
    assert blocked_body["row_count"] == 0
    assert blocked_body["items"] == []


def test_another_person_cannot_revoke_or_see_the_account(school) -> None:
    client = _client()
    owner = _session(client, "T-A", school=school)
    other = _session(client, "T-B", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=owner).status_code == 200

    denied = client.post("/api/v1/plugin/connectors/gmail/revoke",
                         headers=other)
    assert denied.status_code == 404, denied.text

    owner_health = client.get("/api/v1/plugin/connectors", headers=owner).json()
    assert next(row for row in owner_health["connectors"]
                if row["connector"] == "gmail")["account"]["status"] == "ACTIVE"
    other_health = client.get("/api/v1/plugin/connectors", headers=other).json()
    assert next(row for row in other_health["connectors"]
                if row["connector"] == "gmail")["account"] is None


def test_revoke_is_scoped_and_blocks_the_inbox(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=headers).status_code == 200
    revoked = client.post("/api/v1/plugin/connectors/gmail/revoke",
                          headers=headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["account"]["status"] == "REVOKED"

    health = client.get("/api/v1/plugin/connectors", headers=headers).json()
    gmail = next(row for row in health["connectors"] if row["connector"] == "gmail")
    assert gmail["status"] == "BLOCKED"
    assert gmail["reason"] == "REVOKED"

    inbox = client.get("/api/v1/plugin/connectors/inbox", headers=headers).json()
    assert inbox["status"] == "BLOCKED"
    assert inbox["reason"] == "REVOKED"
    assert inbox["items"] == []


def test_calendar_is_read_only_and_per_person(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    other = _session(client, "T-B", school=school)
    assert client.post("/api/v1/plugin/connectors/calendar/connect",
                       headers=headers).status_code == 200

    events = client.get("/api/v1/plugin/connectors/calendar", headers=headers)
    assert events.status_code == 200, events.text
    assert events.json()["status"] == "OK"
    assert events.json()["row_count"] == 1
    assert events.json()["items"][0]["external_id"] == "evt-syn-1"

    blocked = client.get("/api/v1/plugin/connectors/calendar", headers=other)
    assert blocked.json()["status"] == "BLOCKED"
    assert blocked.json()["reason"] == "NOT_CONNECTED"


def test_overview_connector_health_is_person_scoped(school) -> None:
    client = _client()
    owner = _session(client, "T-A", school=school)
    other = _session(client, "T-B", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=owner).status_code == 200

    owner_overview = client.get("/api/v1/chat/overview", headers=owner).json()
    owner_gmail = next(row for row in owner_overview["connectors"]
                       if row["connector"] == "gmail")
    assert owner_gmail["status"] == "FIXTURE"

    other_overview = client.get("/api/v1/chat/overview", headers=other).json()
    other_gmail = next(row for row in other_overview["connectors"]
                       if row["connector"] == "gmail")
    assert other_gmail["status"] == "BLOCKED"
    assert other_gmail["reason"] == "NOT_CONNECTED"
    assert other_gmail["account"] is None


def test_cross_tenant_accounts_are_invisible(school) -> None:
    client = _client()
    owner = _session(client, "T-A", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=owner).status_code == 200

    other_school = _new_school("day14_other")
    try:
        stranger = _session(client, "T-A", school=other_school)
        health = client.get("/api/v1/plugin/connectors", headers=stranger).json()
        assert next(row for row in health["connectors"]
                    if row["connector"] == "gmail")["account"] is None
        denied = client.post("/api/v1/plugin/connectors/gmail/revoke",
                             headers=stranger)
        assert denied.status_code == 404, denied.text
    finally:
        _cleanup(other_school)


def test_unsupported_connector_is_refused(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    response = client.post("/api/v1/plugin/connectors/whatsapp/connect",
                           headers=headers)
    assert response.status_code == 422, response.text


def test_connect_and_revoke_are_audited_without_secrets(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    assert client.post("/api/v1/plugin/connectors/gmail/connect",
                       headers=headers).status_code == 200
    assert client.post("/api/v1/plugin/connectors/gmail/revoke",
                       headers=headers).status_code == 200

    rows = _audit_rows(school)
    actions = [row["action"] for row in rows]
    assert "connector.connect" in actions
    assert "connector.revoke" in actions
    blob = json.dumps(rows)
    assert "super-secret" not in blob
    assert "COMPOSIO_API_KEY" not in blob
    assert "real@example.test" not in blob
    assert _count_outbox(school) == 0


def test_connect_url_is_manual_by_default(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    response = client.get("/api/v1/plugin/connectors/gmail/connect-url",
                          headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] in {"MANUAL", "LINK"}
    if body["status"] == "MANUAL":
        assert body["url"] is None
        assert body["steps"]
