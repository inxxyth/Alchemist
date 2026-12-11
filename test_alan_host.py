"""ALAN-1 Day 18 — host integration: signed launch, role map, bridge audit.

The gate this file pins:

* the existing single launch endpoint issues a session for a host-shaped
  assertion and refuses unsigned, forged, expired, future, malformed and
  replayed tokens with a typed code and an audit row;
* a body tenant that disagrees with the signed token is refused;
* the manifest role map covers Gibbon, iSAMS and PowerSchool; an unmapped host
  role is ``guest`` with ``role_source="default"`` — never teacher, never admin;
* ``/me`` renders the mapped role and cannot be overridden by a body, query or
  header;
* the public host payload and the host card carry no secret, token or parent
  contact;
* the bridge-refusal endpoint writes one audit row and **zero** approval and
  **zero** outbox rows;
* tenant isolation, ``MSOE_LLM_EXTERNAL=off``, and no write route.

Every person, school and origin here is synthetic.
"""

from __future__ import annotations

import json
import os
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
import security
from alan.ddl import ALAN_DDL, PG_CONFIG
from integrations.host_roles import (
    GIBBON_ROLE_MAP,
    ISAMS_ROLE_MAP,
    POWERSCHOOL_ROLE_MAP,
)

SECRET_ENV = main.HOST_CONFIG.launch_secret_env
TEST_SECRET = "day18-host-secret-0123456789abcdef"
LAUNCH_PATH = "/api/v1/auth/launch"
#: A string from the synthetic fixture that must never appear in a payload.
FIXTURE_PARENT_EMAIL = "parent@example.test"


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
            cur.execute("DELETE FROM approval_actions WHERE school_id = %s",
                        (school_id,))
            cur.execute("DELETE FROM audit_log WHERE school_id = %s", (school_id,))
        conn.commit()
    finally:
        conn.close()


def _count(table: str, school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table} WHERE school_id = %s",
                        (school_id,))
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _outbox_count() -> int:
    """The outbox has no school column; Day 18 must not add a row at all."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM action_outbox")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _audit_rows(action: str, outcome: str, limit: int = 10) -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school_id, actor, detail FROM audit_log "
                "WHERE action = %s AND outcome = %s ORDER BY id DESC LIMIT %s",
                (action, outcome, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [{"school_id": row[0], "actor": row[1], "detail": row[2]} for row in rows]


def _sign(role: str, school: str = "default", *, ts: int | None = None,
          nonce: str | None = None, secret: str = TEST_SECRET) -> str:
    return auth_gibbon.sign_payload({
        "typ": "assertion",
        "person_id": f"P-{uuid.uuid4().hex[:8]}",
        "role": role,
        "school_id": school,
        "ts": int(time.time() if ts is None else ts),
        "nonce": nonce or uuid.uuid4().hex,
    }, secret)


def _launch(client: TestClient, role: str, school: str = "default",
            **kwargs):
    return client.post(LAUNCH_PATH, json={"assertion": _sign(role, school, **kwargs)})


def _bearer(response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, TEST_SECRET)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    yield


@pytest.fixture()
def school():
    school_id = f"day18_{uuid.uuid4().hex[:10]}"
    _apply_schema()
    yield school_id
    _cleanup(school_id)


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Signed launch inside a host-shaped session
# ---------------------------------------------------------------------------

def test_signed_launch_issues_a_session_and_the_plugin_can_read_me(client, school):
    response = _launch(client, "Teacher", school)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role_source"] == "host"
    assert body["host_role"] == "Teacher"
    assert body["user"]["role"] == "teacher"
    assert body["host"]["adapter"] == "synthetic"
    assert "timetable.self" in body["permissions"]
    assert "timetable.generate" not in body["permissions"]
    assert main.SESSION_COOKIE in response.cookies

    me = client.get("/api/v1/me", headers=_bearer(response))
    assert me.status_code == 200
    payload = me.json()
    assert payload["user"]["role"] == "teacher"
    assert payload["user"]["school_id"] == school
    assert payload["role_source"] == "host"
    assert payload["host_role"] == "Teacher"
    assert payload["host"]["adapter"] == "synthetic"
    assert "timetable.generate" not in payload["permissions"]


def test_unsigned_forged_expired_future_and_malformed_are_typed_refusals(client):
    cases = [
        ({"assertion": ""}, 401, "UNSIGNED_ASSERTION"),
        ({"assertion": _sign("Teacher", secret="another-secret-0123456789")},
         401, "BAD_SIGNATURE"),
        ({"assertion": _sign("Teacher", ts=int(time.time()) - 999)},
         401, "EXPIRED_ASSERTION"),
        ({"assertion": _sign("Teacher", ts=int(time.time()) + 999)},
         401, "FUTURE_ASSERTION"),
        ({"assertion": "not-a-token"}, 401, "MALFORMED_ASSERTION"),
    ]
    for body, status, code in cases:
        response = client.post(LAUNCH_PATH, json=body)
        assert response.status_code == status, (code, response.text)
        detail = response.json()["detail"]
        assert detail["status"] == "REFUSED"
        assert detail["code"] == code
        assert main.SESSION_COOKIE not in response.cookies

    rows = _audit_rows(f"POST {LAUNCH_PATH}", "launch_refused", limit=10)
    assert len(rows) >= len(cases)
    for row in rows:
        # The audit row keeps a code and a short reason, never the token or a
        # claim. "assertion" may appear in an English reason sentence; the
        # signed value and the claims must not.
        detail = json.dumps(row["detail"])
        assert TEST_SECRET not in detail
        assert "nonce" not in detail
        assert "person_id" not in detail


def test_replayed_nonce_is_refused_and_audited(client, school):
    nonce = uuid.uuid4().hex
    first = _launch(client, "Teacher", school, nonce=nonce)
    assert first.status_code == 200
    replay = _launch(client, "Teacher", school, nonce=nonce)
    assert replay.status_code == 401
    assert replay.json()["detail"]["code"] == "REPLAYED_ASSERTION"
    assert main.SESSION_COOKIE not in replay.cookies
    rows = _audit_rows(f"POST {LAUNCH_PATH}", "launch_refused")
    assert any(row["detail"].get("code") == "REPLAYED_ASSERTION" for row in rows)


def test_a_body_tenant_must_match_the_signed_assertion(client, school):
    # Each attempt carries its own single-use assertion: a refused exchange
    # consumes the nonce, exactly like a successful one.
    mismatch = client.post(LAUNCH_PATH, json={
        "assertion": _sign("Teacher", school), "school_id": "another-school"})
    assert mismatch.status_code == 403
    assert mismatch.json()["detail"]["code"] == "SCHOOL_MISMATCH"
    assert main.SESSION_COOKIE not in mismatch.cookies

    match = client.post(LAUNCH_PATH, json={
        "assertion": _sign("Teacher", school), "school_id": school})
    assert match.status_code == 200
    assert match.json()["user"]["school_id"] == school


# ---------------------------------------------------------------------------
# Host role map
# ---------------------------------------------------------------------------

def test_role_map_covers_three_host_families_and_unmapped_is_guest():
    assert auth_gibbon.resolve_host_role("Teacher", ISAMS_ROLE_MAP) == (
        "teacher", "host")
    assert auth_gibbon.resolve_host_role("Principal", POWERSCHOOL_ROLE_MAP) == (
        "principal", "host")
    assert auth_gibbon.resolve_host_role("Head Teacher", GIBBON_ROLE_MAP) == (
        "principal", "host")
    # docs/RBAC-PLAN.md §2/§3: a Head of Department is a teacher plus the
    # department scope marker, not a plain teacher.
    assert auth_gibbon.resolve_host_role("Head of Department",
                                         ISAMS_ROLE_MAP) == ("dept_head", "host")
    assert auth_gibbon.resolve_host_role("Assistant Principal",
                                         POWERSCHOOL_ROLE_MAP) == (
        "vice_principal", "host")
    # Deliberately unmapped: a counsellor needs an explicit school decision.
    assert auth_gibbon.resolve_host_role("School Counselor",
                                         POWERSCHOOL_ROLE_MAP) == (
        "guest", "default")
    assert auth_gibbon.resolve_host_role("Wizard", {}) == ("guest", "default")
    # The live manifest is the merge of the shipped baseline and the YAML.
    # docs/RBAC-PLAN.md §2/§3: Head of Department -> dept_head in the live map.
    assert main.HOST_CONFIG.role_map["Head of Department"] == "dept_head"
    assert main.HOST_CONFIG.role_map["Assistant Principal"] == "vice_principal"
    assert main.HOST_CONFIG.role_map["Head Teacher"] == "principal"


def test_unmapped_host_role_is_least_privilege_and_the_card_says_so(client, school):
    response = _launch(client, "Counselor", school)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["role"] == "guest"
    assert body["role_source"] == "default"
    assert body["permissions"] == ["chat"]

    card = client.get("/api/v1/plugin/host", headers=_bearer(response))
    assert card.status_code == 200, card.text
    payload = card.json()
    assert payload["mapped_role"] == "guest"
    assert payload["role_mapped"] is False
    assert payload["host_role"] == "Counselor"
    assert payload["role_source"] == "default"
    assert payload["can_write"] is False
    assert payload["host_status"] == "FIXTURE"
    assert payload["missing_input_code"] == "REAL_HOST_PROFILE"


def test_me_cannot_be_overridden_by_body_query_or_header(client, school):
    response = _launch(client, "Teacher", school)
    headers = {
        **_bearer(response),
        "X-Alan-Role": "admin",
        "X-Role": "admin",
        "X-MSOE-Role": "admin",
        "X-Alan-School": "another-school",
    }
    me = client.get("/api/v1/me?role=admin&school_id=another-school",
                    headers=headers)
    assert me.status_code == 200
    payload = me.json()
    assert payload["user"]["role"] == "teacher"
    assert payload["user"]["school_id"] == school
    assert "campaigns.manage" not in payload["permissions"]
    assert "timetable.generate" not in payload["permissions"]


def test_teacher_cannot_reach_generation_or_campaigns_and_principal_can(client, school):
    teacher = _launch(client, "Teacher", school)
    teacher_headers = _bearer(teacher)
    repair = {"day_of_week": 0, "absent_teacher_refs": ["SYN-T-01"]}
    denied = client.post("/api/v1/chat/timetable/repair", json=repair,
                         headers=teacher_headers)
    assert denied.status_code == 403
    denied = client.post("/api/v1/plugin/campaigns/preview", json={},
                         headers=teacher_headers)
    assert denied.status_code == 403

    principal = _launch(client, "Principal", school)
    principal_headers = _bearer(principal)
    allowed = client.post("/api/v1/chat/timetable/repair", json=repair,
                          headers=principal_headers)
    assert allowed.status_code != 403, allowed.text
    campaign = client.post("/api/v1/plugin/campaigns/preview", json={},
                           headers=principal_headers)
    assert campaign.status_code != 403, campaign.text


# ---------------------------------------------------------------------------
# Payload hygiene
# ---------------------------------------------------------------------------

def test_public_host_payload_and_card_carry_no_secret_token_or_parent_contact(
        client, school):
    response = _launch(client, "Principal", school)
    public = client.get("/api/v1/host")
    assert public.status_code == 200
    text = public.text
    assert TEST_SECRET not in text
    assert SECRET_ENV not in text
    assert "assertion" not in text.lower()
    assert FIXTURE_PARENT_EMAIL not in text
    plugin = public.json()["plugin"]
    assert "/app/plugin" in plugin["embed_url"]
    assert plugin["frame_ancestors"]

    card = client.get("/api/v1/plugin/host", headers=_bearer(response))
    assert card.status_code == 200
    card_text = card.text
    assert TEST_SECRET not in card_text
    assert SECRET_ENV not in card_text
    assert "assertion" not in card_text.lower()
    assert FIXTURE_PARENT_EMAIL not in card_text
    assert "token" not in card_text.lower()


# ---------------------------------------------------------------------------
# Bridge refusals, tenant isolation and the write gate
# ---------------------------------------------------------------------------

def test_bridge_refusals_are_audited_and_write_nothing(client, school):
    outbox_before = _outbox_count()
    session = _launch(client, "Teacher", school)
    headers = _bearer(session)

    ok = client.post("/api/v1/plugin/host/bridge-event", headers=headers, json={
        "kind": "origin_rejected",
        "origin": "https://evil.example",
        "reason": "origin_not_allowed",
    })
    assert ok.status_code == 200, ok.text
    assert ok.json()["audited"] is True

    for bad in (
        {"kind": "other", "origin": "https://evil.example",
         "reason": "origin_not_allowed"},
        {"kind": "origin_rejected", "origin": "https://evil.example/path",
         "reason": "origin_not_allowed"},
        {"kind": "origin_rejected", "origin": "https://evil.example",
         "reason": "two words"},
    ):
        response = client.post("/api/v1/plugin/host/bridge-event",
                               headers=headers, json=bad)
        assert response.status_code == 422, response.text

    rows = _audit_rows("POST /api/v1/plugin/host/bridge-event",
                       "bridge_message_refused")
    assert rows
    row = rows[0]
    assert row["school_id"] == school
    assert row["detail"]["origin"] == "https://evil.example"
    assert row["detail"]["kind"] == "origin_rejected"
    assert TEST_SECRET not in json.dumps(row["detail"])

    assert _count("approval_actions", school) == 0
    assert _outbox_count() == outbox_before


def test_tenant_isolation_and_offline_mode(client, school):
    other = f"day18_{uuid.uuid4().hex[:10]}"
    _apply_schema()
    try:
        first = _launch(client, "Teacher", school)
        second = _launch(client, "Teacher", other)
        card_a = client.get("/api/v1/plugin/host", headers=_bearer(first)).json()
        card_b = client.get("/api/v1/plugin/host", headers=_bearer(second)).json()
        assert card_a["person_id"] != card_b["person_id"]
        assert card_a["person_id"] == first.json()["user"]["person_id"]
        assert card_b["person_id"] == second.json()["user"]["person_id"]

        client.post("/api/v1/plugin/host/bridge-event", headers=_bearer(first),
                    json={"kind": "message_refused",
                          "origin": "https://evil.example",
                          "reason": "invalid_message"})
        rows = _audit_rows("POST /api/v1/plugin/host/bridge-event",
                           "bridge_message_refused")
        assert rows[0]["school_id"] == school
        assert _count("approval_actions", other) == 0
    finally:
        _cleanup(other)

    health = client.get("/health").json()
    assert health["offline"]["active"] is True
    assert os.environ["MSOE_LLM_EXTERNAL"] == "off"


def test_no_day18_route_writes_or_sends(client, school):
    outbox_before = _outbox_count()
    session = _launch(client, "Principal", school)
    headers = _bearer(session)
    # The card and the bridge audit are the only Day 18 routes.
    for path in ("/api/v1/plugin/host",):
        assert client.get(path, headers=headers).status_code == 200
    assert _count("approval_actions", school) == 0
    assert _outbox_count() == outbox_before
