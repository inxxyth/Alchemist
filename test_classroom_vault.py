"""Classroom token vault + OAuth connect tests — hermetic except local PG.

The vault key and Google client env are generated per test and monkeypatched;
code exchange / refresh / Classroom transport are fakes behind the module
seams.  Assertions read the vault row back from PostgreSQL and prove the
ciphertext contains neither token.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.parse
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

import audit_log
import main
from alan import classroom_api, token_vault
from integrations import google_oauth, oidc
from rbac_test_support import session_headers

PREFIX = "/api/v1/plugin/connectors/classroom"
REDIRECT_URI = f"https://alchemist.example.com{PREFIX}/oauth/callback"
ACCESS_A = "ya29.vault-access-secret-a"
REFRESH_A = "1//vault-refresh-secret-a"
ALL_SCOPES = " ".join(google_oauth.CLASSROOM_SCOPES)


def _new_key_b64() -> str:
    return base64.b64encode(AESGCM.generate_key(256)).decode("ascii")


def _tenant(tag: str) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:12]
    return f"vault-{tag}-{suffix}", f"person-{tag}-{suffix}"


def _bundle(access: str = ACCESS_A, refresh: str | None = REFRESH_A,
            expires_in: int | None = 3600, scope: str = ALL_SCOPES) -> google_oauth.TokenBundle:
    return google_oauth.TokenBundle(
        access_token=access, refresh_token=refresh, expires_in=expires_in,
        scope=scope, token_type="Bearer")


class VaultEnv:
    def __init__(self, monkeypatch) -> None:
        self.monkeypatch = monkeypatch
        self.audit: list[dict] = []
        self.created: list[tuple[str, str]] = []

    def track(self, school_id: str, person_id: str) -> tuple[str, str]:
        self.created.append((school_id, person_id))
        return school_id, person_id

    def cleanup(self) -> None:
        from alan.chat_service import _execute

        for school_id, person_id in self.created:
            try:
                _execute(
                    "DELETE FROM google_oauth_tokens "
                    "WHERE school_id = %s AND person_id = %s",
                    (school_id, person_id))
            except Exception:
                pass


@pytest.fixture()
def env(monkeypatch):
    e = VaultEnv(monkeypatch)
    monkeypatch.setenv("MSOE_TOKEN_ENCRYPTION_KEY", _new_key_b64())
    monkeypatch.setenv("MSOE_GOOGLE_CLASSROOM_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("MSOE_GOOGLE_CLASSROOM_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("MSOE_GOOGLE_CLASSROOM_REDIRECT_URI", REDIRECT_URI)
    monkeypatch.setenv("MSOE_OIDC_STATE_SECRET", "vault-test-state-secret-0123456789")

    def fake_record(event_type, action=None, outcome=None, actor=None,
                    school_id=None, detail=None, **kw):
        e.audit.append({
            "event_type": event_type, "action": action, "outcome": outcome,
            "actor": actor, "school_id": school_id, "detail": detail or {},
        })
        return True

    monkeypatch.setattr(audit_log, "record", fake_record)
    monkeypatch.setattr(main, "_load_role_assignment", lambda *a, **k: None)
    # A previous test's schema-ready flag must not hide a fresh check.
    monkeypatch.setattr(token_vault, "_schema_ready", False, raising=False)
    yield e
    e.cleanup()


def _row(school_id: str, person_id: str):
    from alan.chat_service import _one

    token_vault.ensure_vault_schema()
    return _one(
        "SELECT * FROM google_oauth_tokens "
        "WHERE school_id = %s AND person_id = %s",
        (school_id, person_id))


def _headers(school_id: str, person_id: str) -> dict[str, str]:
    return session_headers("principal", school_id, person_id=person_id)


def _start(client: TestClient, headers: dict[str, str]):
    return client.get(f"{PREFIX}/oauth/start", headers=headers,
                      follow_redirects=False)


def _cookie_pair(resp) -> str:
    match = re.search(r"(msoe_classroom_oauth_state=[^;]+)",
                      resp.headers.get("set-cookie") or "")
    assert match, resp.headers.get("set-cookie")
    return match.group(1)


def _state_from(resp) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(resp.headers["location"]).query)
    return query["state"][0]


def _connect(env: VaultEnv, bundle: google_oauth.TokenBundle):
    """Drive start -> callback with a fake exchange; return (resp, calls)."""
    school_id, person_id = env.track(*_tenant("connect"))
    headers = _headers(school_id, person_id)
    calls: list[dict] = []

    def fake_exchange(config, code, code_verifier):
        calls.append({"code": code, "verifier": code_verifier,
                      "client_id": config.client_id,
                      "scopes": tuple(config.scopes)})
        return bundle

    env.monkeypatch.setattr(classroom_api, "_exchange_code", fake_exchange)
    client = TestClient(main.app)
    start = _start(client, headers)
    assert start.status_code == 302, start.text
    resp = client.get(
        f"{PREFIX}/oauth/callback",
        params={"code": "fake-auth-code", "state": _state_from(start)},
        headers={**headers, "Cookie": _cookie_pair(start)},
        follow_redirects=False)
    return resp, calls, (school_id, person_id)


class FakeClassroomTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.scripted: dict[str, list[tuple[int, dict, bytes]]] = {}

    def script(self, path: str, *responses: tuple[int, dict, bytes]) -> None:
        self.scripted[path] = list(responses)

    def __call__(self, url: str, headers: dict, timeout: float):
        self.calls.append({"url": url, "headers": dict(headers)})
        rel = url.split("/v1/", 1)[1].split("?", 1)[0]
        queue = self.scripted.get(rel)
        if not queue:
            return 404, {}, b'{"error": {"code": 404}}'
        return queue.pop(0)


# ---------------------------------------------------------------------------
# Crypto helpers
# ---------------------------------------------------------------------------

def test_encrypt_decrypt_roundtrip_is_nondeterministic(env) -> None:
    first = token_vault.encrypt_text("token-payload")
    second = token_vault.encrypt_text("token-payload")
    assert first != "token-payload" and "token-payload" not in first
    assert first != second  # fresh nonce per encryption
    assert token_vault.decrypt_text(first) == "token-payload"
    assert token_vault.vault_configured() is True


def test_tampered_ciphertext_raises(env) -> None:
    sealed = token_vault.encrypt_text("token-payload")
    raw = bytearray(base64.b64decode(sealed))
    raw[-1] ^= 0x01
    with pytest.raises(token_vault.VaultDecryptError):
        token_vault.decrypt_text(base64.b64encode(bytes(raw)).decode("ascii"))


def test_wrong_key_raises(env) -> None:
    sealed = token_vault.encrypt_text("token-payload")
    env.monkeypatch.setenv("MSOE_TOKEN_ENCRYPTION_KEY", _new_key_b64())
    with pytest.raises(token_vault.VaultDecryptError):
        token_vault.decrypt_text(sealed)


def test_no_key_configured_fails_closed_and_stores_nothing(env) -> None:
    school_id, person_id = env.track(*_tenant("nokey"))
    env.monkeypatch.delenv("MSOE_TOKEN_ENCRYPTION_KEY", raising=False)
    assert token_vault.vault_configured() is False
    with pytest.raises(token_vault.VaultNotConfiguredError) as excinfo:
        token_vault.store_bundle(school_id, person_id, _bundle())
    assert "Classroom is not configured" in str(excinfo.value)
    with pytest.raises(token_vault.VaultNotConfiguredError):
        token_vault.access_token_provider(school_id, person_id)
    assert _row(school_id, person_id) is None


def test_invalid_key_length_fails_closed(env) -> None:
    env.monkeypatch.setenv(
        "MSOE_TOKEN_ENCRYPTION_KEY",
        base64.b64encode(b"too-short").decode("ascii"))
    assert token_vault.vault_configured() is False
    with pytest.raises(token_vault.VaultNotConfiguredError):
        token_vault.encrypt_text("x")


def test_no_key_start_fails_closed_typed(env) -> None:
    school_id, person_id = _tenant("startnokey")
    env.monkeypatch.delenv("MSOE_TOKEN_ENCRYPTION_KEY", raising=False)
    resp = _start(TestClient(main.app), _headers(school_id, person_id))
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "CLASSROOM_NOT_CONFIGURED"
    assert "Classroom is not configured" in detail["message"]
    assert "msoe_classroom_oauth_state" not in (resp.headers.get("set-cookie") or "")


# ---------------------------------------------------------------------------
# Store / load / scope posture
# ---------------------------------------------------------------------------

def test_store_then_load_roundtrip_row_has_no_plaintext(env) -> None:
    school_id, person_id = env.track(*_tenant("store"))
    token_vault.store_bundle(school_id, person_id, _bundle())
    row = _row(school_id, person_id)
    assert row is not None
    assert ACCESS_A not in row["ciphertext"]
    assert REFRESH_A not in row["ciphertext"]
    assert list(row["scopes"]) == list(google_oauth.CLASSROOM_SCOPES)
    loaded = token_vault.load_bundle(school_id, person_id)
    assert loaded is not None
    assert loaded.access_token == ACCESS_A
    assert loaded.refresh_token == REFRESH_A
    assert loaded.expires_in is not None and loaded.expires_in > 60


def test_scope_superset_refused_on_store(env) -> None:
    school_id, person_id = env.track(*_tenant("scope"))
    wide = _bundle(scope=ALL_SCOPES + " https://www.googleapis.com/auth/gmail.send")
    with pytest.raises(token_vault.VaultScopeError):
        token_vault.store_bundle(school_id, person_id, wide)
    assert _row(school_id, person_id) is None


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------

def test_expired_access_token_refreshes_once_and_persists_rotation(env) -> None:
    school_id, person_id = env.track(*_tenant("refresh"))
    token_vault.store_bundle(
        school_id, person_id,
        _bundle(access="expired-access", refresh="old-refresh", expires_in=30))
    calls: list[str] = []

    def fake_refresh(config, refresh_token):
        calls.append(refresh_token)
        return _bundle(access="fresh-access", refresh="new-refresh")

    env.monkeypatch.setattr(token_vault, "_refresh_access_token", fake_refresh)
    assert token_vault.access_token_provider(school_id, person_id) == "fresh-access"
    assert calls == ["old-refresh"]
    loaded = token_vault.load_bundle(school_id, person_id)
    assert loaded is not None
    assert loaded.access_token == "fresh-access"
    assert loaded.refresh_token == "new-refresh"
    # Persisted expiry is now in the future: a second ask does not re-refresh.
    assert token_vault.access_token_provider(school_id, person_id) == "fresh-access"
    assert calls == ["old-refresh"]


def test_refresh_without_new_refresh_token_keeps_old_one(env) -> None:
    school_id, person_id = env.track(*_tenant("refreshkeep"))
    token_vault.store_bundle(
        school_id, person_id,
        _bundle(access="expired-access", refresh="old-refresh", expires_in=30))

    def fake_refresh(config, refresh_token):
        return _bundle(access="fresh-access", refresh=None)

    env.monkeypatch.setattr(token_vault, "_refresh_access_token", fake_refresh)
    assert token_vault.access_token_provider(school_id, person_id) == "fresh-access"
    loaded = token_vault.load_bundle(school_id, person_id)
    assert loaded is not None and loaded.refresh_token == "old-refresh"


# ---------------------------------------------------------------------------
# OAuth connect flow over HTTP
# ---------------------------------------------------------------------------

def test_callback_stores_encrypted_bundle_and_audits_without_secrets(env) -> None:
    resp, calls, (school_id, person_id) = _connect(env, _bundle())
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"] == "/"
    assert calls and calls[0]["code"] == "fake-auth-code"
    assert calls[0]["scopes"] == google_oauth.CLASSROOM_SCOPES

    row = _row(school_id, person_id)
    assert row is not None
    assert ACCESS_A not in row["ciphertext"]
    assert REFRESH_A not in row["ciphertext"]
    loaded = token_vault.load_bundle(school_id, person_id)
    assert loaded is not None and loaded.access_token == ACCESS_A

    connected = [r for r in env.audit if r["action"] == "classroom_oauth_connected"]
    assert connected, env.audit
    assert connected[0]["event_type"] == audit_log.EVENT_AUTH
    assert connected[0]["outcome"] == "OK"
    assert connected[0]["school_id"] == school_id
    for audit_row in connected:
        blob = json.dumps(audit_row, default=str)
        assert ACCESS_A not in blob and REFRESH_A not in blob
        assert "@" not in json.dumps(audit_row["detail"])


def test_callback_scope_superset_refused_and_nothing_stored(env) -> None:
    bundle = _bundle(scope=ALL_SCOPES + " https://www.googleapis.com/auth/drive.file")
    resp, _calls, (school_id, person_id) = _connect(env, bundle)
    assert resp.status_code == 502, resp.text
    assert resp.json()["detail"]["code"] == "CLASSROOM_OAUTH_SCOPE_REFUSED"
    assert _row(school_id, person_id) is None


def test_callback_unknown_state_refused_and_nothing_stored(env) -> None:
    school_id, person_id = env.track(*_tenant("badstate"))
    client = TestClient(main.app)
    resp = client.get(
        f"{PREFIX}/oauth/callback",
        params={"code": "fake-auth-code", "state": "oidc1.bogus.bogus"},
        headers={**_headers(school_id, person_id),
                 "Cookie": "msoe_classroom_oauth_state=oidc1.bogus.bogus"},
        follow_redirects=False)
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["code"] == "CLASSROOM_OAUTH_STATE_INVALID"
    assert _row(school_id, person_id) is None
    assert any(r["outcome"] == "refused" for r in env.audit), env.audit


def test_callback_expired_state_refused_and_nothing_stored(env) -> None:
    school_id, person_id = env.track(*_tenant("expiredstate"))
    secret = os.environ["MSOE_OIDC_STATE_SECRET"]
    past = int(time.time()) - 7200
    base = {
        "flow": "classroom_oauth", "provider": "google_classroom",
        "school_id": school_id, "person_id": person_id,
        "nonce": "test-nonce", "jti": "test-jti-0123456789",
        "redirect_uri": REDIRECT_URI,
    }
    state = oidc.sign_state(secret, dict(base, purpose="oidc_state"),
                            now=past, ttl_s=600)
    cookie = oidc.sign_state(
        secret,
        dict(base, purpose="oidc_login",
             code_verifier=google_oauth.generate_code_verifier()),
        now=past, ttl_s=600)
    client = TestClient(main.app)
    resp = client.get(
        f"{PREFIX}/oauth/callback",
        params={"code": "fake-auth-code", "state": state},
        headers={**_headers(school_id, person_id),
                 "Cookie": f"msoe_classroom_oauth_state={cookie}"},
        follow_redirects=False)
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["code"] == "CLASSROOM_OAUTH_STATE_INVALID"
    assert _row(school_id, person_id) is None


# ---------------------------------------------------------------------------
# Courses route through the vault provider
# ---------------------------------------------------------------------------

def test_courses_route_uses_stored_token_keyed_by_session_person(env) -> None:
    school_id, person_a = env.track(*_tenant("courses"))
    person_b = _tenant("courses")[1]
    token_vault.store_bundle(school_id, person_a, _bundle())
    transport = FakeClassroomTransport()
    transport.script(
        "courses",
        (200, {}, json.dumps({"courses": [{
            "id": "course-1", "name": "Synthetic", "section": "A",
            "courseState": "ACTIVE", "ownerId": "teacher-1"}]}).encode()))
    env.monkeypatch.setattr(classroom_api, "_token_provider_factory", None)
    env.monkeypatch.setattr(classroom_api, "_transport", transport)
    client = TestClient(main.app)

    ok = client.get(f"{PREFIX}/courses", headers=_headers(school_id, person_a))
    assert ok.status_code == 200, ok.text
    items = ok.json()["items"]
    assert items and all(row["school_id"] == school_id for row in items)
    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {ACCESS_A}"

    # Another staff member of the same school has no bundle of their own:
    # refused as not connected, and person A's token is never presented.
    denied = client.get(f"{PREFIX}/courses",
                        headers=_headers(school_id, person_b))
    assert denied.status_code == 503, denied.text
    assert denied.json()["detail"]["code"] == "CLASSROOM_NOT_CONNECTED"
    assert all(ACCESS_A not in call["headers"].get("Authorization", "")
               for call in transport.calls[1:])
