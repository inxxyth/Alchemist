"""ALAN-1 Day 23 — memory drawer: explicit, scoped, non-authoritative.

Every value is a closed preference; free text is refused so a student name,
contact, clinic detail, grade or secret cannot be stored.  Memory is scoped by
school + person and survives a restart because it is a database row.
"""

from __future__ import annotations

import json
import os
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import main
import security
from alan.ddl import ensure_schema

SECRET_ENV = main.HOST_CONFIG.launch_secret_env
TEST_SECRET = "day23-memory-secret-0123456789abcdef"


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM agent_memory WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    sid = f"pytest_mem_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv(SECRET_ENV, TEST_SECRET)
    ensure_schema()
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    yield sid
    _cleanup(sid)


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def _session(client: TestClient, school: str, person: str) -> dict[str, str]:
    assertion = auth_gibbon.sign_payload({
        "person_id": person,
        "role": "teacher",
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, TEST_SECRET)
    response = client.post("/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_preferences_persist_and_list_as_non_authoritative(
        school, client):
    headers = _session(client, school, "P-memory")
    for key, value in (("language", "ar"), ("tone", "formal"), ("slides", 12)):
        response = client.put("/api/v1/chat/memory", headers=headers,
                              json={"key": key, "value": value})
        assert response.status_code == 200, response.text
        assert response.json()["authoritative"] is False

    listed = client.get("/api/v1/chat/memory", headers=headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["scope"] == "user"
    assert body["count"] == 3
    by_key = {item["key"]: item["value"] for item in body["items"]}
    assert by_key == {"language": "ar", "tone": "formal", "slides": 12}
    assert "student_name" not in body["supported_keys"]


def test_overwrite_updates_one_row_and_delete_and_clear_work(
        school, client):
    headers = _session(client, school, "P-memory-edit")
    assert client.put("/api/v1/chat/memory", headers=headers,
                      json={"key": "language", "value": "ar"}).status_code == 200
    assert client.put("/api/v1/chat/memory", headers=headers,
                      json={"key": "language", "value": "en"}).status_code == 200
    listed = client.get("/api/v1/chat/memory", headers=headers).json()
    assert listed["count"] == 1
    assert listed["items"][0]["value"] == "en"

    deleted = client.delete("/api/v1/chat/memory/language", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == 1
    assert client.get("/api/v1/chat/memory", headers=headers).json()["count"] == 0

    for key, value in (("tone", "concise"), ("slides", 8)):
        client.put("/api/v1/chat/memory", headers=headers,
                   json={"key": key, "value": value})
    cleared = client.delete("/api/v1/chat/memory", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] == 2
    assert client.get("/api/v1/chat/memory", headers=headers).json()["count"] == 0


def test_memory_is_isolated_by_person_and_tenant(school, client):
    owner = _session(client, school, "P-owner")
    other = _session(client, school, "P-other")
    client.put("/api/v1/chat/memory", headers=owner,
               json={"key": "tone", "value": "formal"})
    assert client.get("/api/v1/chat/memory", headers=other).json()["count"] == 0

    foreign = f"pytest_mem_foreign_{uuid.uuid4().hex[:8]}"
    try:
        stranger = _session(client, foreign, "P-owner")
        assert client.get("/api/v1/chat/memory", headers=stranger).json()["count"] == 0
    finally:
        _cleanup(foreign)


def test_invalid_keys_and_values_are_typed_refusals(school, client):
    headers = _session(client, school, "P-memory-invalid")
    unsupported = client.put(
        "/api/v1/chat/memory", headers=headers,
        json={"key": "student_name", "value": "Synthetic Child"})
    assert unsupported.status_code == 422
    assert unsupported.json()["detail"]["code"] == "MEMORY_KEY_UNSUPPORTED"

    invalid_value = client.put(
        "/api/v1/chat/memory", headers=headers,
        json={"key": "language", "value": "parent@example.test"})
    assert invalid_value.status_code == 422
    assert invalid_value.json()["detail"]["code"] == "MEMORY_VALUE_INVALID"

    phone = client.put(
        "/api/v1/chat/memory", headers=headers,
        json={"key": "tone", "value": "0501234567"})
    assert phone.status_code == 422
    assert client.get("/api/v1/chat/memory", headers=headers).json()["count"] == 0


def test_memory_audit_carries_the_key_not_the_value(school, client):
    headers = _session(client, school, "P-memory-audit")
    client.put("/api/v1/chat/memory", headers=headers,
               json={"key": "language", "value": "ar"})
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT detail FROM audit_log WHERE school_id=%s "
            "AND event_type='memory_event' AND outcome='memory_saved'",
            (school,),
        )
        rows = [row[0] or {} for row in cur.fetchall()]
    assert rows
    serialized = json.dumps(rows)
    assert '"key": "language"' in serialized or '"key":"language"' in serialized
    assert '"ar"' not in serialized
