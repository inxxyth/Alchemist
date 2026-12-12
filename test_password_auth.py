"""Per-person password login — identity by password, role by assignment only.

Pure hash/session tests run everywhere.  The route tests need PostgreSQL
(like test_rbac_matrix.py) and skip loudly when it is unreachable rather
than mocking the security assertion.
"""

from __future__ import annotations

import os
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET",
                      "password-auth-secret-0123456789abcdef")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET",
                      "password-auth-secret-0123456789abcdef")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon

SECRET = "password-auth-test-secret-0123456789"
GOOD_PW = "correct-horse-battery"
NEW_PW = "new-password-for-change"


# ---------------------------------------------------------------------------
# Pure: hashing + session provenance
# ---------------------------------------------------------------------------

def test_hash_verify_roundtrip_and_format():
    stored = auth_gibbon.hash_password(GOOD_PW)
    scheme, iterations, salt_b64, hash_b64 = stored.split("$")
    assert scheme == "pbkdf2_sha256"
    assert int(iterations) == 600_000
    assert salt_b64 and hash_b64
    assert auth_gibbon.verify_password(GOOD_PW, stored) is True


def test_verify_rejects_wrong_password_and_tampered_hash():
    stored = auth_gibbon.hash_password(GOOD_PW)
    assert auth_gibbon.verify_password("wrong-password", stored) is False
    tampered = stored[:-2] + ("AA" if not stored.endswith("AA") else "BB")
    assert auth_gibbon.verify_password(GOOD_PW, tampered) is False


@pytest.mark.parametrize("stored", [
    "",
    "garbage",
    "pbkdf2_sha256$600000$only-three",
    "argon2$600000$AAAA$BBBB",
    "pbkdf2_sha256$notanint$AAAA$BBBB",
    "pbkdf2_sha256$600000$!!!notb64!!!$BBBB",
    "pbkdf2_sha256$600000$AAAA$",
    None,
])
def test_verify_malformed_stored_hash_is_false(stored):
    assert auth_gibbon.verify_password(GOOD_PW, stored) is False


def test_password_role_source_survives_issue_and_verify():
    assert "password" in auth_gibbon.ROLE_SOURCES
    token = auth_gibbon.issue_session({
        "person_id": "P-PW",
        "role": "teacher",
        "role_source": "password",
        "school_id": "school-a",
        "must_change_password": True,
    }, SECRET)
    session = auth_gibbon.verify_session(token, SECRET)
    assert session["role_source"] == "password"
    assert session["role"] == "teacher"
    assert session["must_change_password"] is True


def test_legacy_session_without_must_change_claim_defaults_false():
    token = auth_gibbon.issue_session({
        "person_id": "P-LEGACY",
        "role": "teacher",
        "school_id": "school-a",
    }, SECRET)
    session = auth_gibbon.verify_session(token, SECRET)
    assert session["must_change_password"] is False


# ---------------------------------------------------------------------------
# Live API (PostgreSQL required)
# ---------------------------------------------------------------------------

def _db_available() -> bool:
    try:
        import psycopg2
        from db_config import PG_CONFIG

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=2)
        try:
            return True
        finally:
            conn.close()
    except Exception:
        return False


requires_db = pytest.mark.skipif(
    not _db_available(),
    reason="PostgreSQL is not reachable; password-login route tests need "
           "the database. This is an environment failure, not a mock pass.",
)


def _main_module():
    import main as main_module
    return main_module


@pytest.fixture()
def pwdb():
    main = _main_module()
    import security

    school = f"pytest_pw_{uuid.uuid4().hex[:10]}"
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    main._ensure_rbac_schema()
    main._ensure_password_schema()
    yield main, school
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM password_accounts WHERE school_id = %s", (school,))
        cur.execute(
            "DELETE FROM role_assignments WHERE school_id = %s", (school,))
        cur.execute("DELETE FROM audit_log WHERE school_id = %s", (school,))


def _client(main) -> TestClient:
    import security

    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    return TestClient(main.app, raise_server_exceptions=False)


def _launch_headers(client, main, school, person, role):
    """Host-launch session (the pre-existing path), for admin-side calls."""
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    assertion = auth_gibbon.sign_payload({
        "person_id": person,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post(
        "/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    client.cookies.clear()
    return headers


def _assign(main, school, person, role):
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO role_assignments "
            "(person_id, school_id, role, perm_version, updated_at) "
            "VALUES (%s, %s, %s, 2, NOW()) "
            "ON CONFLICT (school_id, person_id) DO UPDATE "
            "SET role = EXCLUDED.role, perm_version = 2, updated_at = NOW()",
            (person, school, role),
        )


def _set_account(main, school, person, password, must_change=True,
                 failed_attempts=0):
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO password_accounts "
            "(school_id, person_id, password_hash, must_change, "
            " failed_attempts, locked_until) VALUES (%s, %s, %s, %s, %s, NULL) "
            "ON CONFLICT (school_id, person_id) DO UPDATE SET "
            "password_hash = EXCLUDED.password_hash, "
            "must_change = EXCLUDED.must_change, "
            "failed_attempts = EXCLUDED.failed_attempts, "
            "locked_until = NULL, updated_at = NOW()",
            (school, person, auth_gibbon.hash_password(password),
             must_change, failed_attempts),
        )


def _account_row(main, school, person):
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT must_change, failed_attempts, locked_until "
            "FROM password_accounts WHERE school_id = %s AND person_id = %s",
            (school, person),
        )
        return cur.fetchone()


def _login_pw(client, school, person, password):
    return client.post("/api/v1/auth/password", json={
        "school_id": school, "person_id": person, "password": password})


def _audit_rows(main, school, action):
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id = %s AND action = %s ORDER BY id",
            (school, action),
        )
        return [(str(r[0]), dict(r[1] or {})) for r in cur.fetchall()]


@requires_db
def test_login_success_role_from_assignment_and_must_change(pwdb):
    main, school = pwdb
    _assign(main, school, "P-TEACHER", "teacher")
    _set_account(main, school, "P-TEACHER", GOOD_PW, failed_attempts=2)
    client = _client(main)

    response = _login_pw(client, school, "P-TEACHER", GOOD_PW)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role_source"] == "password"
    assert body["user"]["role"] == "teacher"
    assert body["roles"] == ["teacher"]
    assert "grading:read" in body["scopes"]
    assert body["must_change_password"] is True

    session = auth_gibbon.verify_session(
        body["token"], main.HOST_ADAPTER.signing_secret())
    assert session["role_source"] == "password"
    assert session["must_change_password"] is True

    me = client.get("/api/v1/me", headers={
        "Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200, me.text
    me_body = me.json()
    assert me_body["role_source"] == "password"
    assert me_body["roles"] == ["teacher"]
    assert me_body["must_change_password"] is True

    row = _account_row(main, school, "P-TEACHER")
    assert row[1] == 0 and row[2] is None  # counters/lock reset on success


@requires_db
def test_wrong_password_and_unknown_person_are_identical_401(pwdb):
    main, school = pwdb
    _assign(main, school, "P-TEACHER", "teacher")
    _set_account(main, school, "P-TEACHER", GOOD_PW)
    client = _client(main)

    wrong = _login_pw(client, school, "P-TEACHER", "not-the-password")
    assert wrong.status_code == 401, wrong.text
    unknown = _login_pw(client, school, "P-NOBODY", "not-the-password")
    assert unknown.status_code == 401, unknown.text
    assert wrong.json() == unknown.json()

    row = _account_row(main, school, "P-TEACHER")
    assert row[1] == 1  # failed_attempts incremented
    outcomes = [o for o, _ in _audit_rows(
        main, school, "POST /api/v1/auth/password")]
    assert outcomes.count("password_login_failed") >= 2


@requires_db
def test_five_failures_lock_then_expired_lock_clears_on_success(pwdb):
    main, school = pwdb
    _assign(main, school, "P-TEACHER", "teacher")
    _set_account(main, school, "P-TEACHER", GOOD_PW)
    client = _client(main)

    for _ in range(5):
        assert _login_pw(client, school, "P-TEACHER", "bad-guess-x").status_code == 401
    row = _account_row(main, school, "P-TEACHER")
    assert row[2] is not None  # locked_until set
    assert row[1] == 0  # counter reset when the lock engaged

    locked = _login_pw(client, school, "P-TEACHER", GOOD_PW)
    assert locked.status_code == 423, locked.text
    assert locked.json()["detail"]["code"] == "PASSWORD_LOCKED"

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE password_accounts SET locked_until = NOW() - INTERVAL '1 minute' "
            "WHERE school_id = %s AND person_id = 'P-TEACHER'", (school,))
    assert _login_pw(client, school, "P-TEACHER", GOOD_PW).status_code == 200
    row = _account_row(main, school, "P-TEACHER")
    assert row[2] is None and row[1] == 0


@requires_db
def test_correct_password_wrong_school_is_generic_401(pwdb):
    main, school = pwdb
    other = f"pytest_pw_{uuid.uuid4().hex[:10]}"
    _assign(main, school, "P-TEACHER", "teacher")
    _set_account(main, school, "P-TEACHER", GOOD_PW)
    client = _client(main)

    wrong_school = _login_pw(client, other, "P-TEACHER", GOOD_PW)
    assert wrong_school.status_code == 401, wrong_school.text
    wrong_pw = _login_pw(client, school, "P-TEACHER", "not-the-password")
    assert wrong_pw.json() == wrong_school.json()


@requires_db
def test_password_without_role_assignment_is_403_no_session(pwdb):
    main, school = pwdb
    _set_account(main, school, "P-UNASSIGNED", GOOD_PW)
    client = _client(main)

    response = _login_pw(client, school, "P-UNASSIGNED", GOOD_PW)
    assert response.status_code == 403, response.text
    assert "token" not in response.json()
    outcomes = [o for o, _ in _audit_rows(
        main, school, "POST /api/v1/auth/password")]
    assert "password_login_unassigned" in outcomes
    assert client.get("/api/v1/me").status_code == 401


@requires_db
def test_set_password_endpoint_authorization_and_audit(pwdb):
    main, school = pwdb
    client = _client(main)
    principal = _launch_headers(client, main, school, "P-PRINCIPAL", "principal")
    temp_pw = "temporary-school-pass"

    response = client.post("/api/v1/auth/password/set", headers=principal, json={
        "person_id": "P-TARGET", "temporary_password": temp_pw})
    assert response.status_code == 200, response.text
    assert response.json()["must_change_password"] is True
    row = _account_row(main, school, "P-TARGET")
    assert row[0] is True

    audit = _audit_rows(main, school, "POST /api/v1/auth/password/set")
    assert "password_set" in [o for o, _ in audit]
    assert temp_pw not in str(audit)

    teacher = _launch_headers(client, main, school, "P-TEACHER2", "teacher")
    denied = client.post("/api/v1/auth/password/set", headers=teacher, json={
        "person_id": "P-OTHER", "temporary_password": temp_pw})
    assert denied.status_code == 403, denied.text

    self_set = client.post("/api/v1/auth/password/set", headers=principal, json={
        "person_id": "P-PRINCIPAL", "temporary_password": temp_pw})
    assert self_set.status_code == 403, self_set.text
    assert _account_row(main, school, "P-PRINCIPAL") is None

    short = client.post("/api/v1/auth/password/set", headers=principal, json={
        "person_id": "P-SHORT", "temporary_password": "short"})
    assert short.status_code == 400, short.text


@requires_db
def test_change_password_flow(pwdb):
    main, school = pwdb
    _assign(main, school, "P-TEACHER", "teacher")
    _set_account(main, school, "P-TEACHER", GOOD_PW, must_change=True)
    client = _client(main)
    login = _login_pw(client, school, "P-TEACHER", GOOD_PW)
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    client.cookies.clear()

    wrong_current = client.post("/api/v1/auth/password/change", headers=headers, json={
        "current_password": "not-current-pw", "new_password": NEW_PW})
    assert wrong_current.status_code == 401, wrong_current.text

    short_new = client.post("/api/v1/auth/password/change", headers=headers, json={
        "current_password": GOOD_PW, "new_password": "short"})
    assert short_new.status_code == 400, short_new.text

    changed = client.post("/api/v1/auth/password/change", headers=headers, json={
        "current_password": GOOD_PW, "new_password": NEW_PW})
    assert changed.status_code == 200, changed.text
    assert changed.json()["must_change_password"] is False

    me = client.get("/api/v1/me", headers=headers).json()
    assert me["must_change_password"] is False

    assert _login_pw(client, school, "P-TEACHER", GOOD_PW).status_code == 401
    relogin = _login_pw(client, school, "P-TEACHER", NEW_PW)
    assert relogin.status_code == 200, relogin.text
    assert relogin.json()["must_change_password"] is False


@requires_db
def test_me_must_change_false_for_legacy_host_session(pwdb):
    main, school = pwdb
    _set_account(main, school, "P-HOST", GOOD_PW, must_change=True)
    client = _client(main)
    headers = _launch_headers(client, main, school, "P-HOST", "teacher")
    me = client.get("/api/v1/me", headers=headers).json()
    assert me["must_change_password"] is False
