"""OIDC SSO route wiring — hermetic Google sign-in through the real app.

No live identity provider is touched: ``urllib.request.urlopen`` is replaced by
a stub that serves the discovery document, the JWKS and the token endpoint.
The route stack itself (state cookie, PKCE, code exchange, ID-token
verification, tenant allowlist, identity link, role assignment, session
issuance) is exercised unchanged.

Pure ``auth_gibbon`` provenance tests run everywhere.  The route tests need
PostgreSQL because importing ``main`` builds the approval store; when the
database is unreachable they skip loudly instead of mocking the security
assertion (same contract as ``test_rbac_matrix.py``).
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.parse
import urllib.request
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_API_KEYS", "default:demo-api-key-2026")
# Either configured host adapter must be able to sign a test session.
os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET",
                      "oidc-test-host-secret-0123456789")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET",
                      "oidc-test-host-secret-0123456789")

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import auth_gibbon  # noqa: E402
from integrations import oidc  # noqa: E402

try:  # Importing main needs PostgreSQL (ApprovalStore DDL at import time).
    import main as main_module  # noqa: E402
except Exception as exc:  # pragma: no cover - environment failure path
    main_module = None
    _MAIN_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
else:
    _MAIN_IMPORT_ERROR = ""

_HAS_MAIN = main_module is not None
requires_api = pytest.mark.skipif(
    not _HAS_MAIN,
    reason=(
        "PostgreSQL is not reachable, so `import main` (ApprovalStore) failed "
        f"({_MAIN_IMPORT_ERROR}). OIDC route tests need the live database; "
        "this is an environment failure, not a mocked pass."
    ),
)

CLIENT_ID = "oidc-test-client.apps.googleusercontent.com"
CLIENT_SECRET = "oidc-test-client-secret"
STATE_SECRET = "oidc-route-state-secret-0123456789"
BASE_URL = "https://testserver"
REDIRECT_URI = BASE_URL + "/api/v1/auth/oidc/callback"
GOOGLE_DISCOVERY_URL = (
    "https://accounts.google.com/.well-known/openid-configuration"
)
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS = "https://accounts.google.com/oauth2/v3/certs"
HD = "school.example"
SUBJECT = "oidc-subject-1"
START_ACTION = "GET /api/v1/auth/oidc/start"
CALLBACK_ACTION = "GET /api/v1/auth/oidc/callback"


# ---------------------------------------------------------------------------
# Pure auth_gibbon provenance (no database, no network)
# ---------------------------------------------------------------------------


def _session_payload(token: str) -> dict:
    encoded = token.split(".", 1)[0]
    raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    return json.loads(raw.decode("utf-8"))


def test_role_source_oidc_round_trips_with_role_scopes() -> None:
    token = auth_gibbon.issue_session({
        "person_id": "P-OIDC-1",
        "role": "principal",
        "role_source": "oidc",
        "school_id": "school-oidc",
    }, STATE_SECRET)
    payload = _session_payload(token)
    assert payload["role_source"] == "oidc"
    assert payload["role"] == "principal"
    session = auth_gibbon.verify_session(token, STATE_SECRET)
    assert session["role_source"] == "oidc"
    assert session["role"] == "principal"
    assert set(session["scopes"]) == set(
        auth_gibbon.scopes_for_role("principal"))
    assert set(session["permissions"]) == set(
        auth_gibbon.permissions_for_role("principal"))


def test_unknown_role_source_still_degrades_to_guest() -> None:
    token = auth_gibbon.issue_session({
        "person_id": "P-OIDC-2",
        "role": "principal",
        "role_source": "wizard",
        "school_id": "school-oidc",
    }, STATE_SECRET)
    payload = _session_payload(token)
    assert payload["role_source"] == "default"
    assert payload["role"] == "guest"
    session = auth_gibbon.verify_session(token, STATE_SECRET)
    assert session["role_source"] == "default"
    assert session["role"] == "guest"
    assert session["scopes"] == []


def test_host_and_session_sources_are_unchanged() -> None:
    for source in ("host", "session"):
        token = auth_gibbon.issue_session({
            "person_id": "P-OIDC-3",
            "role": "teacher",
            "role_source": source,
            "school_id": "school-oidc",
        }, STATE_SECRET)
        session = auth_gibbon.verify_session(token, STATE_SECRET)
        assert session["role_source"] == source
        assert session["role"] == "teacher"
        assert set(session["scopes"]) == set(
            auth_gibbon.scopes_for_role("teacher"))


# ---------------------------------------------------------------------------
# Fake IdP HTTP double
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, payload, status: int = 200) -> None:
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            return self._raw
        return self._raw[:size]

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


class FakeIdp:
    """Serves discovery/JWKS and mints a signed ID token for the callback."""

    def __init__(self, jwk: dict, private_key) -> None:
        self.jwk = jwk
        self.private_key = private_key
        self.claims: dict = {}
        self.token_calls: list[dict] = []
        self.calls: list[str] = []

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        self.calls.append(url)
        if url == GOOGLE_DISCOVERY_URL:
            return _FakeResponse({
                "issuer": oidc.GOOGLE_ISSUER,
                "authorization_endpoint": GOOGLE_AUTH,
                "token_endpoint": GOOGLE_TOKEN,
                "jwks_uri": GOOGLE_JWKS,
            })
        if url == GOOGLE_JWKS:
            return _FakeResponse({"keys": [self.jwk]})
        if url == GOOGLE_TOKEN:
            form = urllib.parse.parse_qs(
                (request.data or b"").decode("ascii"))
            self.token_calls.append({key: values[0]
                                     for key, values in form.items()})
            token = jwt.encode(
                self.claims, self.private_key,
                algorithm="RS256", headers={"kid": self.jwk["kid"]},
            )
            return _FakeResponse({
                "token_type": "Bearer",
                "access_token": "never-echoed-access-token",
                "id_token": token,
            })
        raise AssertionError(f"unexpected network call: {url}")


def _b64url_uint(value: int) -> str:
    raw = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.fixture(scope="module")
def signing_keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "oidc-test-key-1",
        "n": _b64url_uint(numbers.n),
        "e": _b64url_uint(numbers.e),
    }
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, jwk, other


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    def _blocked(*args, **kwargs):
        raise AssertionError("test_oidc_sso must not perform network I/O")

    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


def _claims(**overrides) -> dict:
    now = int(time.time())
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "aud": CLIENT_ID,
        "sub": SUBJECT,
        "iat": now,
        "exp": now + 300,
        "hd": HD,
        "email": "nurse@school.example",
        "email_verified": True,
    }
    claims.update(overrides)
    return claims


# ---------------------------------------------------------------------------
# Database + app fixtures
# ---------------------------------------------------------------------------

_CALLBACK = "/api/v1/auth/oidc/callback"
_START = "/api/v1/auth/oidc/start"


@pytest.fixture()
def idp(monkeypatch, signing_keys):
    private, jwk, _other = signing_keys
    fake = FakeIdp(jwk, private)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert main_module is not None
    main_module._OIDC_DISCOVERY_CACHE.clear()
    main_module._OIDC_JWKS_CACHE.clear()
    main_module._OIDC_REPLAY_GUARD.reset()
    return fake


@pytest.fixture()
def sso(monkeypatch, idp):
    """One isolated school + identity store, env-configured from scratch."""
    main = main_module
    assert main is not None
    school = f"pytest_oidc_{uuid.uuid4().hex[:10]}"
    person = f"P-OIDC-{uuid.uuid4().hex[:10]}"
    main._ensure_oidc_schema()
    monkeypatch.setenv("MSOE_OIDC_STATE_SECRET", STATE_SECRET)
    monkeypatch.setenv("MSOE_OIDC_GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("MSOE_OIDC_GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("MSOE_OIDC_GOOGLE_REDIRECT_URIS", REDIRECT_URI)
    monkeypatch.setenv(
        "MSOE_OIDC_GOOGLE_HD_MAP", json.dumps({HD: school}))
    # Keep the other provider unconfigured so a stray provider parameter
    # cannot accidentally succeed.
    for name in (
        "MSOE_OIDC_ENTRA_TENANT_ID", "MSOE_OIDC_ENTRA_CLIENT_ID",
        "MSOE_OIDC_ENTRA_CLIENT_SECRET", "MSOE_OIDC_ENTRA_REDIRECT_URIS",
        "MSOE_OIDC_ENTRA_TENANT_MAP",
    ):
        monkeypatch.delenv(name, raising=False)
    import security  # local import: the app owns the limiter

    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log")
        audit_base = int(cur.fetchone()[0])
    yield {
        "main": main,
        "school": school,
        "person": person,
        "idp": idp,
        "audit_base": audit_base,
        "client": TestClient(
            main.app, base_url=BASE_URL, raise_server_exceptions=False),
    }
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM oidc_identities WHERE school_id = %s",
                    (school,))
        cur.execute("DELETE FROM role_assignments WHERE school_id = %s",
                    (school,))
        cur.execute(
            "DELETE FROM audit_log WHERE id > %s AND "
            "(school_id = %s OR school_id = %s)",
            (audit_base, school, "unauthenticated"),
        )


def _provision(sso, *, role: str | None = "nurse", subject: str = SUBJECT,
               perm_version: int = 7) -> None:
    main = sso["main"]
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO oidc_identities "
            "(issuer, subject, school_id, person_id, email) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (issuer, subject) DO UPDATE SET "
            "school_id = EXCLUDED.school_id, "
            "person_id = EXCLUDED.person_id, email = EXCLUDED.email, "
            "updated_at = NOW()",
            (oidc.GOOGLE_ISSUER, subject, sso["school"], sso["person"],
             "nurse@school.example"),
        )
        if role is not None:
            cur.execute(
                "INSERT INTO role_assignments "
                "(person_id, school_id, role, perm_version) "
                "VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (school_id, person_id) DO UPDATE SET "
                "role = EXCLUDED.role, "
                "perm_version = EXCLUDED.perm_version, updated_at = NOW()",
                (sso["person"], sso["school"], role, perm_version),
            )


def _begin_login(sso, *, return_to: str | None = None):
    client = sso["client"]
    params = {"provider": "google"}
    if return_to is not None:
        params["return_to"] = return_to
    response = client.get(_START, params=params, follow_redirects=False)
    return response


def _state_details(response) -> tuple[str, str, dict]:
    query = urllib.parse.parse_qs(
        urllib.parse.urlsplit(response.headers["location"]).query)
    state = query["state"][0]
    nonce = oidc.verify_state(
        STATE_SECRET, state, purpose=oidc.STATE_PURPOSE)["nonce"]
    cookie = response.cookies.get("msoe_oidc_state")
    assert cookie, "start must set the signed state cookie"
    cookie_payload = oidc.verify_state(
        STATE_SECRET, cookie, purpose=oidc.LOGIN_PURPOSE)
    return state, nonce, cookie_payload


def _callback(sso, *, state: str, code: str = "auth-code-1",
              client=None, cookies=None, **params_extra):
    client = client or sso["client"]
    params = {"provider": "google", "code": code, "state": state}
    params.update(params_extra)
    return client.get(
        _CALLBACK, params=params, cookies=cookies,
        follow_redirects=False,
    )


def _audit(sso, action: str, *, since: int | None = None) -> list[tuple]:
    main = sso["main"]
    base = sso["audit_base"] if since is None else since
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE action = %s AND id > %s ORDER BY id",
            (action, base),
        )
        return [(str(row[0]), dict(row[1] or {})) for row in cur.fetchall()]


def _set_cookie_headers(response) -> str:
    return " ".join(
        value for key, value in response.headers.items()
        if key.lower() == "set-cookie"
    )


# ---------------------------------------------------------------------------
# Start route
# ---------------------------------------------------------------------------


@requires_api
def test_start_sets_signed_state_cookie_and_pkce_redirect(sso) -> None:
    response = _begin_login(sso, return_to="/app/clinic?tab=1")
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    parsed = urllib.parse.urlsplit(location)
    assert f"{parsed.scheme}://{parsed.netloc}" == "https://accounts.google.com"
    query = urllib.parse.parse_qs(parsed.query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"][0]
    assert query["nonce"][0]
    # PKCE: the authorization request carries the S256 challenge of the
    # verifier that only travels in the signed HttpOnly cookie.
    cookie = response.cookies.get("msoe_oidc_state")
    cookie_payload = oidc.verify_state(
        STATE_SECRET, cookie, purpose=oidc.LOGIN_PURPOSE)
    assert oidc.pkce_challenge(cookie_payload["code_verifier"]) == (
        query["code_challenge"][0])
    assert oidc.verify_state(
        STATE_SECRET, query["state"][0], purpose=oidc.STATE_PURPOSE,
    )["nonce"] == query["nonce"][0]
    header = _set_cookie_headers(response).lower()
    assert "msoe_oidc_state=" in header
    assert "httponly" in header
    assert "secure" in header
    assert "samesite=lax" in header
    assert "path=/api/v1/auth/oidc/callback" in header
    assert "max-age=600" in header
    starts = [row for row in _audit(sso, START_ACTION)
              if row[0] == "oidc_started"]
    assert starts and starts[0][1]["provider"] == "google"
    assert starts[0][1]["return_to"] is True


@requires_api
def test_start_rejects_open_return_to_and_audits(sso) -> None:
    for bad in ("//evil.example/path", "https://evil.example", "/\\evil"):
        response = _begin_login(sso, return_to=bad)
        assert response.status_code == 400, (bad, response.text)
        assert "msoe_oidc_state" not in response.headers.get(
            "set-cookie", "")
    refusals = [row for row in _audit(sso, START_ACTION)
                if row[0] == "oidc_refused"]
    assert refusals
    assert refusals[-1][1]["code"] == "OIDC_RETURN_TO"


@requires_api
def test_start_misconfiguration_is_plain_english(sso, monkeypatch) -> None:
    monkeypatch.delenv("MSOE_OIDC_GOOGLE_CLIENT_ID", raising=False)
    response = _begin_login(sso)
    assert response.status_code == 503, response.text
    body = response.json()["detail"]
    assert body["status"] == "REFUSED"
    assert body["code"] == "OIDC_CONFIG"
    assert "not configured" in body["detail"]
    assert body["try_next"]
    refusals = [row for row in _audit(sso, START_ACTION)
                if row[0] == "oidc_refused"]
    assert refusals and refusals[-1][1]["code"] == "OIDC_CONFIG"


# ---------------------------------------------------------------------------
# Callback route — success
# ---------------------------------------------------------------------------


@requires_api
def test_valid_identity_issues_oidc_session_and_me_shows_scopes(sso) -> None:
    _provision(sso, role="nurse", perm_version=7)
    start = _begin_login(sso, return_to="/app/clinic?tab=1")
    state, nonce, cookie_payload = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce)
    response = _callback(sso, state=state)
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/app/clinic?tab=1"
    session_cookie = response.cookies.get("msoe_session")
    assert session_cookie, "callback must issue the host session cookie"
    # The authorization code / tokens never appear in the redirect or body.
    assert "access_token" not in response.text
    assert "id_token" not in response.text
    assert "auth-code-1" not in response.headers["location"]
    # The one-time state cookie is cleared.
    assert response.cookies.get("msoe_oidc_state") in (None, "")
    # PKCE verifier from the cookie was presented at the token endpoint.
    assert sso["idp"].token_calls
    exchange = sso["idp"].token_calls[0]
    assert exchange["code"] == "auth-code-1"
    assert exchange["code_verifier"] == cookie_payload["code_verifier"]
    assert exchange["redirect_uri"] == REDIRECT_URI
    assert exchange["grant_type"] == "authorization_code"

    me = sso["client"].get("/api/v1/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"]["person_id"] == sso["person"]
    assert body["user"]["school_id"] == sso["school"]
    assert body["user"]["role"] == "nurse"
    assert body["role_source"] == "oidc"
    assert body["roles"] == ["nurse"]
    assert set(body["scopes"]) == set(auth_gibbon.scopes_for_role("nurse"))
    assert body["perm_version"] == 7
    assert body["csrf_token"]
    session = [row for row in _audit(sso, CALLBACK_ACTION)
               if row[0] == "session_issued"]
    assert session and session[0][1]["role_source"] == "oidc"
    assert session[0][1]["role"] == "nurse"


@requires_api
def test_callback_defaults_to_root_and_never_echoes_tokens(sso) -> None:
    _provision(sso, role="teacher")
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce)
    response = _callback(sso, state=state)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    # No token in any cookie except the signed host session, and no token in
    # the Location header.
    assert "id_token" not in str(response.headers).lower()
    assert "access_token" not in str(response.headers).lower()


# ---------------------------------------------------------------------------
# Callback route — refusals (4xx + EVENT_AUTH, no session)
# ---------------------------------------------------------------------------


def _assert_no_session(response, sso) -> None:
    assert "msoe_session" not in response.headers.get("set-cookie", "")
    assert sso["client"].cookies.get("msoe_session") is None
    assert 400 <= response.status_code < 500, response.text


@requires_api
def test_unknown_tenant_is_refused_and_audited(sso) -> None:
    _provision(sso)
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce, hd="not-mapped.example")
    response = _callback(sso, state=state)
    assert response.status_code == 403, response.text
    body = response.json()["detail"]
    assert body["code"] == "OIDC_UNKNOWN_TENANT"
    assert body["try_next"]
    _assert_no_session(response, sso)
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert refusals and refusals[-1][1]["code"] == "OIDC_UNKNOWN_TENANT"
    assert sso["idp"].token_calls, "tenant refusal happens after token verify"


@requires_api
def test_unknown_identity_is_refused_and_audited(sso) -> None:
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce, sub="never-provisioned")
    response = _callback(sso, state=state)
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "OIDC_IDENTITY_UNKNOWN"
    _assert_no_session(response, sso)
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert refusals and refusals[-1][1]["code"] == "OIDC_IDENTITY_UNKNOWN"


@requires_api
def test_identity_at_another_school_is_refused(sso) -> None:
    _provision(sso)
    with sso["main"].get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE oidc_identities SET school_id = %s "
            "WHERE issuer = %s AND subject = %s",
            ("another_school", oidc.GOOGLE_ISSUER, SUBJECT),
        )
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce)
    response = _callback(sso, state=state)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "OIDC_IDENTITY_UNKNOWN"
    _assert_no_session(response, sso)


@requires_api
def test_identity_without_role_assignment_is_refused(sso) -> None:
    _provision(sso, role=None)
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce)
    response = _callback(sso, state=state)
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "OIDC_ROLE_UNASSIGNED"
    assert "no role" in response.json()["detail"]["detail"].lower()
    _assert_no_session(response, sso)
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert refusals and refusals[-1][1]["code"] == "OIDC_ROLE_UNASSIGNED"


@requires_api
def test_replayed_state_is_refused(sso) -> None:
    _provision(sso)
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    state_cookie = start.cookies.get("msoe_oidc_state")
    sso["idp"].claims = _claims(nonce=nonce)
    first = _callback(sso, state=state)
    assert first.status_code == 303, first.text
    # A fresh client replays the same state + code + cookie.  The jti was
    # consumed by the first finish_login call.
    replay_client = TestClient(
        sso["main"].app, base_url=BASE_URL, raise_server_exceptions=False)
    second = _callback(
        sso, state=state, client=replay_client,
        cookies={"msoe_oidc_state": state_cookie},
    )
    assert second.status_code == 400, second.text
    assert second.json()["detail"]["code"] == "OIDC_STATE_REPLAYED"
    assert replay_client.cookies.get("msoe_session") is None
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert any(row[1]["code"] == "OIDC_STATE_REPLAYED" for row in refusals)


@requires_api
def test_tampered_state_is_refused(sso) -> None:
    start = _begin_login(sso)
    state, _nonce, _cookie = _state_details(start)
    tampered = state[:-1] + ("A" if state[-1] != "A" else "B")
    response = _callback(sso, state=tampered)
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "OIDC_STATE_SIGNATURE"
    _assert_no_session(response, sso)
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert any(row[1]["code"] == "OIDC_STATE_SIGNATURE" for row in refusals)


@requires_api
def test_missing_state_cookie_is_refused(sso) -> None:
    start = _begin_login(sso)
    state, _nonce, _cookie = _state_details(start)
    fresh = TestClient(
        sso["main"].app, base_url=BASE_URL, raise_server_exceptions=False)
    response = _callback(sso, state=state, client=fresh)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "OIDC_STATE_MISSING"
    assert fresh.cookies.get("msoe_session") is None


@requires_api
def test_bad_token_signature_is_refused(sso, signing_keys) -> None:
    _provision(sso)
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce)
    # Token signed by a key the published JWKS does not contain.
    sso["idp"].private_key = signing_keys[2]
    response = _callback(sso, state=state)
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "OIDC_TOKEN_SIGNATURE"
    _assert_no_session(response, sso)
    refusals = [row for row in _audit(sso, CALLBACK_ACTION)
                if row[0] == "oidc_refused"]
    assert any(row[1]["code"] == "OIDC_TOKEN_SIGNATURE" for row in refusals)


@requires_api
def test_wrong_nonce_is_refused(sso) -> None:
    _provision(sso)
    start = _begin_login(sso)
    state, _nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce="a-different-nonce")
    response = _callback(sso, state=state)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "OIDC_TOKEN_NONCE"
    _assert_no_session(response, sso)


@requires_api
def test_unverified_email_is_refused(sso) -> None:
    _provision(sso)
    start = _begin_login(sso)
    state, nonce, _cookie = _state_details(start)
    sso["idp"].claims = _claims(nonce=nonce, email_verified=False)
    response = _callback(sso, state=state)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "OIDC_EMAIL_UNVERIFIED"
    _assert_no_session(response, sso)


@requires_api
def test_provider_error_is_refused_without_token_exchange(sso) -> None:
    response = _callback(
        sso, state="irrelevant", error="access_denied",
        error_description="user cancelled",
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "OIDC_PROVIDER_ERROR"
    assert not sso["idp"].token_calls
    assert sso["client"].cookies.get("msoe_session") is None
