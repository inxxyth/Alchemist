"""Hermetic tests for ``integrations/oidc.py`` — no network, no live IdP.

Every ``urllib.request.urlopen`` call is replaced before the test runs:
either by a blocking stub (default) or by :class:`_Http`, which serves
recorded discovery/JWKS/token documents and records the request.
"""

from __future__ import annotations

import base64
import json
import time
import urllib.parse
import urllib.request

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402

from integrations import oidc  # noqa: E402

CLIENT_ID = "test-client.apps.googleusercontent.com"
CLIENT_SECRET = "test-client-secret"
REDIRECT = "https://app.school.example/api/v1/auth/oidc/callback"
STATE_SECRET = "test-oidc-state-secret-0123456789"
NONCE = "test-nonce-0123456789"
GOOGLE_JWKS = "https://accounts.google.com/oauth2/v3/certs"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
ENTRA_TENANT = "11111111-2222-3333-4444-555555555555"
ENTRA_ISSUER = (
    f"https://login.microsoftonline.com/{ENTRA_TENANT}/v2.0"
)
ENTRA_DISCOVERY = (
    f"https://login.microsoftonline.com/{ENTRA_TENANT}/v2.0/"
    ".well-known/openid-configuration"
)


# ---------------------------------------------------------------------------
# Keys, providers and HTTP doubles
# ---------------------------------------------------------------------------


def _b64url_uint(value: int, length: int | None = None) -> str:
    if length is None:
        length = max(1, (value.bit_length() + 7) // 8)
    raw = value.to_bytes(length, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.fixture(scope="module")
def rsa_signing():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "rsa-key-1",
        "n": _b64url_uint(numbers.n),
        "e": _b64url_uint(numbers.e),
    }
    return private, jwk


@pytest.fixture(scope="module")
def ec_signing():
    private = ec.generate_private_key(ec.SECP256R1())
    numbers = private.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "use": "sig",
        "alg": "ES256",
        "kid": "ec-key-1",
        "crv": "P-256",
        "x": _b64url_uint(numbers.x, 32),
        "y": _b64url_uint(numbers.y, 32),
    }
    return private, jwk


@pytest.fixture
def google_config():
    return oidc.ProviderConfig.google(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uris=(REDIRECT,),
    )


@pytest.fixture
def entra_config():
    return oidc.ProviderConfig.entra(
        tenant_id=ENTRA_TENANT,
        client_id="entra-client-id",
        client_secret="entra-client-secret",
        redirect_uris=(REDIRECT,),
    )


@pytest.fixture
def google_discovery():
    return oidc.DiscoveryDocument(
        issuer=oidc.GOOGLE_ISSUER,
        authorization_endpoint=GOOGLE_AUTH,
        token_endpoint=GOOGLE_TOKEN,
        jwks_uri=GOOGLE_JWKS,
    )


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


class _Http:
    """urlopen double: serves ``routes[url]`` and records every call."""

    def __init__(self) -> None:
        self.routes: dict[str, object] = {}
        self.calls: list[str] = []
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        self.calls.append(url)
        self.requests.append(request)
        if url not in self.routes:
            raise AssertionError(f"unexpected network call: {url}")
        value = self.routes[url]
        if isinstance(value, _FakeResponse):
            return value
        return _FakeResponse(value)


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    def _blocked(*args, **kwargs):
        raise AssertionError("test_oidc_core must not perform network I/O")

    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


@pytest.fixture
def http(monkeypatch):
    handler = _Http()
    monkeypatch.setattr(urllib.request, "urlopen", handler)
    return handler


# ---------------------------------------------------------------------------
# Token / state helpers
# ---------------------------------------------------------------------------


def _id_token(private_key, claims: dict, *, kid: str, algorithm: str = "RS256") -> str:
    return jwt.encode(
        claims, private_key, algorithm=algorithm, headers={"kid": kid}
    )


def _claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "aud": CLIENT_ID,
        "sub": "user-1",
        "iat": now,
        "exp": now + 300,
        "nonce": NONCE,
        "email": "teacher@school.example",
        "email_verified": True,
    }
    claims.update(overrides)
    return claims


def _verify(token, google_config, google_discovery, cache, *, nonce=NONCE):
    return oidc.verify_id_token(
        token,
        config=google_config,
        discovery=google_discovery,
        expected_nonce=nonce,
        jwks_cache=cache,
    )


def _decode_state(token: str) -> dict:
    prefix, payload, _signature = token.split(".")
    assert prefix == "oidc1"
    raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    return json.loads(raw.decode("utf-8"))


def _replace_payload(token: str, **changes) -> str:
    header, payload, signature = token.split(".")
    raw = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    raw.update(changes)
    new_payload = base64.urlsafe_b64encode(
        json.dumps(raw, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    return f"{header}.{new_payload}.{signature}"


def _unsigned_token(claims: dict, *, kid: str = "rsa-key-1") -> str:
    def encode(value: dict) -> str:
        return base64.urlsafe_b64encode(
            json.dumps(value, separators=(",", ":")).encode("utf-8")
        ).rstrip(b"=").decode("ascii")

    header = {"alg": "none", "typ": "JWT", "kid": kid}
    return f"{encode(header)}.{encode(claims)}."


# ---------------------------------------------------------------------------
# Provider configuration and discovery URL construction
# ---------------------------------------------------------------------------


def test_google_discovery_url_and_issuer(google_config):
    assert google_config.issuer == oidc.GOOGLE_ISSUER
    assert google_config.discovery_url == (
        "https://accounts.google.com/.well-known/openid-configuration"
    )
    assert google_config.tenant_claim == "hd"
    assert google_config.client_secret not in repr(google_config)


def test_entra_discovery_url_and_issuer(entra_config):
    assert entra_config.issuer == ENTRA_ISSUER
    assert entra_config.discovery_url == ENTRA_DISCOVERY
    assert entra_config.tenant_claim == "tid"


def test_entra_tenant_id_is_quoted():
    config = oidc.ProviderConfig.entra(
        tenant_id="contoso.onmicrosoft.com",
        client_id="id",
        client_secret="secret",
        redirect_uris=(REDIRECT,),
    )
    assert config.issuer.endswith("/contoso.onmicrosoft.com/v2.0")
    assert config.discovery_url.endswith(
        "/contoso.onmicrosoft.com/v2.0/.well-known/openid-configuration"
    )


def test_provider_from_env(google_config, entra_config):
    env = {
        "MSOE_OIDC_GOOGLE_CLIENT_ID": CLIENT_ID,
        "MSOE_OIDC_GOOGLE_CLIENT_SECRET": CLIENT_SECRET,
        "MSOE_OIDC_GOOGLE_REDIRECT_URIS": REDIRECT,
        "MSOE_OIDC_ENTRA_TENANT_ID": ENTRA_TENANT,
        "MSOE_OIDC_ENTRA_CLIENT_ID": "entra-client-id",
        "MSOE_OIDC_ENTRA_CLIENT_SECRET": "entra-client-secret",
        "MSOE_OIDC_ENTRA_REDIRECT_URIS": REDIRECT,
    }
    assert oidc.provider_from_env("google", env) == google_config
    assert oidc.provider_from_env("entra", env) == entra_config
    with pytest.raises(oidc.OidcConfigError):
        oidc.provider_from_env("google", {"MSOE_OIDC_GOOGLE_CLIENT_ID": "x"})
    with pytest.raises(oidc.OidcConfigError):
        oidc.provider_from_env("unknown", env)


def test_redirect_allowlist_is_exact_and_https_only():
    with pytest.raises(oidc.OidcConfigError):
        oidc.ProviderConfig.google(
            client_id="id",
            client_secret="secret",
            redirect_uris=("http://app.school.example/cb",),
        )
    config = oidc.ProviderConfig.google(
        client_id="id",
        client_secret="secret",
        redirect_uris=(REDIRECT,),
    )
    assert config.require_redirect_uri(REDIRECT) == REDIRECT
    for bad in (REDIRECT + "/extra", REDIRECT.replace("https", "http"), ""):
        with pytest.raises(oidc.OidcConfigError):
            config.require_redirect_uri(bad)


def test_discovery_document_fetch_is_cached(google_config, http):
    document = {
        "issuer": oidc.GOOGLE_ISSUER,
        "authorization_endpoint": GOOGLE_AUTH,
        "token_endpoint": GOOGLE_TOKEN,
        "jwks_uri": GOOGLE_JWKS,
    }
    http.routes[google_config.discovery_url] = document
    cache = oidc.DiscoveryCache()
    first = cache.get(google_config, now=1000)
    second = cache.get(google_config, now=1001)
    assert first.authorization_endpoint == GOOGLE_AUTH
    assert first.jwks_uri == GOOGLE_JWKS
    assert second == first
    assert http.calls == [google_config.discovery_url]


def test_discovery_rejects_wrong_issuer(google_config, http):
    http.routes[google_config.discovery_url] = {
        "issuer": "https://evil.example",
        "authorization_endpoint": GOOGLE_AUTH,
        "token_endpoint": GOOGLE_TOKEN,
        "jwks_uri": GOOGLE_JWKS,
    }
    with pytest.raises(oidc.DiscoveryError) as error:
        oidc.discover(google_config, now=1000)
    assert error.value.code == "OIDC_DISCOVERY_ISSUER"


def test_discovery_rejects_untrusted_endpoint_host(google_config, http):
    http.routes[google_config.discovery_url] = {
        "issuer": oidc.GOOGLE_ISSUER,
        "authorization_endpoint": "https://evil.example/auth",
        "token_endpoint": GOOGLE_TOKEN,
        "jwks_uri": GOOGLE_JWKS,
    }
    with pytest.raises(oidc.DiscoveryError) as error:
        oidc.discover(google_config, now=1000)
    assert error.value.code == "OIDC_DISCOVERY_ENDPOINT"


def test_discovery_http_failure_is_typed(google_config, http):
    http.routes[google_config.discovery_url] = _FakeResponse({}, status=503)
    with pytest.raises(oidc.DiscoveryError) as error:
        oidc.discover(google_config, now=1000)
    assert error.value.code == "OIDC_DISCOVERY_FETCH"


# ---------------------------------------------------------------------------
# PKCE
# ---------------------------------------------------------------------------


def test_pkce_s256_rfc7636_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert oidc.pkce_challenge(verifier) == (
        "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )


def test_pkce_pair_round_trip_and_validation():
    verifier, challenge = oidc.generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == oidc.pkce_challenge(verifier)
    other_verifier, other_challenge = oidc.generate_pkce_pair()
    assert verifier != other_verifier
    assert challenge != other_challenge
    with pytest.raises(oidc.OidcConfigError):
        oidc.pkce_challenge("too-short")


# ---------------------------------------------------------------------------
# Signed state / login round-trip
# ---------------------------------------------------------------------------


def test_state_sign_verify_round_trip():
    payload = {
        "purpose": oidc.STATE_PURPOSE,
        "provider": "google",
        "jti": "jti-1",
        "nonce": NONCE,
        "redirect_uri": REDIRECT,
    }
    token = oidc.sign_state(STATE_SECRET, payload, now=1000, ttl_s=600)
    claims = oidc.verify_state(
        STATE_SECRET,
        token,
        purpose=oidc.STATE_PURPOSE,
        now=1001,
        expected_provider="google",
        expected_redirect_uri=REDIRECT,
    )
    assert claims["nonce"] == NONCE
    assert claims["jti"] == "jti-1"
    assert claims["exp"] == 1600


def test_state_tamper_and_wrong_secret_rejected():
    token = oidc.sign_state(
        STATE_SECRET,
        {"purpose": oidc.STATE_PURPOSE, "provider": "google", "nonce": NONCE},
        now=1000,
    )
    tampered = _replace_payload(token, nonce="attacker-nonce")
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET, tampered, purpose=oidc.STATE_PURPOSE, now=1001
        )
    assert error.value.code == "OIDC_STATE_SIGNATURE"
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            "a-different-state-secret",
            token,
            purpose=oidc.STATE_PURPOSE,
            now=1001,
        )
    assert error.value.code == "OIDC_STATE_SIGNATURE"
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET, "not-a-state", purpose=oidc.STATE_PURPOSE, now=1001
        )
    assert error.value.code == "OIDC_STATE_MALFORMED"


def test_state_non_ascii_is_a_typed_refusal():
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET,
            "oidc1.é.é",
            purpose=oidc.STATE_PURPOSE,
            now=1001,
        )
    assert error.value.code == "OIDC_STATE_MALFORMED"


def test_state_expiry_and_purpose():
    token = oidc.sign_state(
        STATE_SECRET,
        {"purpose": oidc.STATE_PURPOSE, "provider": "google", "nonce": NONCE},
        now=1000,
        ttl_s=600,
    )
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET, token, purpose=oidc.STATE_PURPOSE, now=1601
        )
    assert error.value.code == "OIDC_STATE_EXPIRED"
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET, token, purpose=oidc.LOGIN_PURPOSE, now=1001
        )
    assert error.value.code == "OIDC_STATE_PURPOSE"
    with pytest.raises(oidc.OidcConfigError):
        oidc.sign_state(
            STATE_SECRET,
            {"purpose": oidc.STATE_PURPOSE, "provider": "google"},
            now=1000,
            ttl_s=0,
        )


def test_state_single_use_with_replay_guard():
    token = oidc.sign_state(
        STATE_SECRET,
        {"purpose": oidc.STATE_PURPOSE, "provider": "google", "nonce": NONCE},
        now=1000,
    )
    guard = oidc.MemoryReplayGuard()
    oidc.verify_state(
        STATE_SECRET,
        token,
        purpose=oidc.STATE_PURPOSE,
        now=1001,
        replay_guard=guard,
    )
    with pytest.raises(oidc.StateError) as error:
        oidc.verify_state(
            STATE_SECRET,
            token,
            purpose=oidc.STATE_PURPOSE,
            now=1002,
            replay_guard=guard,
        )
    assert error.value.code == "OIDC_STATE_REPLAYED"


def test_login_round_trip_binds_state_and_httponly_cookie(
    google_config, google_discovery
):
    start = oidc.start_login(
        google_config,
        google_discovery,
        state_secret=STATE_SECRET,
        redirect_uri=REDIRECT,
        return_to="/dashboard",
        now=1000,
    )
    assert start.redirect_uri == REDIRECT
    assert start.nonce
    parsed = urllib.parse.urlparse(start.authorization_url)
    params = urllib.parse.parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert params["response_type"] == ["code"]
    assert params["client_id"] == [CLIENT_ID]
    assert params["redirect_uri"] == [REDIRECT]
    assert params["state"] == [start.state]
    assert params["nonce"] == [start.nonce]
    assert params["code_challenge"] == [start.code_challenge]
    assert params["code_challenge_method"] == ["S256"]

    state_payload = _decode_state(start.state)
    cookie_payload = _decode_state(start.state_cookie)
    assert "code_verifier" not in state_payload
    assert cookie_payload["code_verifier"]
    assert cookie_payload["jti"] == state_payload["jti"]
    assert cookie_payload["nonce"] == state_payload["nonce"]

    callback = oidc.finish_login(
        google_config,
        state=start.state,
        state_cookie=start.state_cookie,
        state_secret=STATE_SECRET,
        now=1001,
        replay_guard=oidc.MemoryReplayGuard(),
    )
    assert callback.provider == "google"
    assert callback.nonce == start.nonce
    assert callback.redirect_uri == REDIRECT
    assert callback.return_to == "/dashboard"
    assert oidc.pkce_challenge(callback.code_verifier) == start.code_challenge


def test_login_rejects_mismatched_cookie_and_replay(
    google_config, google_discovery
):
    first = oidc.start_login(
        google_config,
        google_discovery,
        state_secret=STATE_SECRET,
        redirect_uri=REDIRECT,
        now=1000,
    )
    second = oidc.start_login(
        google_config,
        google_discovery,
        state_secret=STATE_SECRET,
        redirect_uri=REDIRECT,
        now=1000,
    )
    with pytest.raises(oidc.StateError) as error:
        oidc.finish_login(
            google_config,
            state=first.state,
            state_cookie=second.state_cookie,
            state_secret=STATE_SECRET,
            now=1001,
        )
    assert error.value.code == "OIDC_STATE_MISMATCH"

    guard = oidc.MemoryReplayGuard()
    oidc.finish_login(
        google_config,
        state=first.state,
        state_cookie=first.state_cookie,
        state_secret=STATE_SECRET,
        now=1001,
        replay_guard=guard,
    )
    with pytest.raises(oidc.StateError) as error:
        oidc.finish_login(
            google_config,
            state=first.state,
            state_cookie=first.state_cookie,
            state_secret=STATE_SECRET,
            now=1002,
            replay_guard=guard,
        )
    assert error.value.code == "OIDC_STATE_REPLAYED"


def test_login_rejects_unsafe_return_to_and_foreign_redirect(
    google_config, google_discovery
):
    with pytest.raises(oidc.OidcConfigError):
        oidc.start_login(
            google_config,
            google_discovery,
            state_secret=STATE_SECRET,
            redirect_uri=REDIRECT,
            return_to="https://evil.example/steal",
        )
    with pytest.raises(oidc.OidcConfigError):
        oidc.start_login(
            google_config,
            google_discovery,
            state_secret=STATE_SECRET,
            redirect_uri=REDIRECT + "/extra",
        )


# ---------------------------------------------------------------------------
# ID-token verification
# ---------------------------------------------------------------------------


def test_valid_rs256_token_accepted_and_jwks_cached(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    cache = oidc.JwksCache()
    token = _id_token(private, _claims(), kid="rsa-key-1")
    claims = _verify(token, google_config, google_discovery, cache)
    assert claims["sub"] == "user-1"
    assert claims["email_verified"] is True
    assert claims["nonce"] == NONCE
    again = _verify(token, google_config, google_discovery, cache)
    assert again["sub"] == "user-1"
    assert http.calls == [GOOGLE_JWKS]


def test_valid_es256_token_accepted(
    google_config, google_discovery, ec_signing, http
):
    private, jwk = ec_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(private, _claims(), kid="ec-key-1", algorithm="ES256")
    claims = _verify(
        token, google_config, google_discovery, oidc.JwksCache()
    )
    assert claims["sub"] == "user-1"


def test_tampered_signature_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(private, _claims(), kid="rsa-key-1")
    tampered = _replace_payload(token, sub="attacker")
    with pytest.raises(oidc.TokenError) as error:
        _verify(tampered, google_config, google_discovery, oidc.JwksCache())
    assert error.value.code == "OIDC_TOKEN_SIGNATURE"


def test_expired_token_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(
        private, _claims(exp=int(time.time()) - 120), kid="rsa-key-1"
    )
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, oidc.JwksCache())
    assert error.value.code == "OIDC_TOKEN_EXPIRED"


def test_wrong_audience_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(private, _claims(aud="someone-else"), kid="rsa-key-1")
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, oidc.JwksCache())
    assert error.value.code == "OIDC_TOKEN_AUDIENCE"


def test_wrong_issuer_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(
        private, _claims(iss="https://evil.example"), kid="rsa-key-1"
    )
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, oidc.JwksCache())
    assert error.value.code == "OIDC_TOKEN_ISSUER"


def test_wrong_and_missing_nonce_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    cache = oidc.JwksCache()
    token = _id_token(private, _claims(nonce="other-nonce"), kid="rsa-key-1")
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, cache)
    assert error.value.code == "OIDC_TOKEN_NONCE"
    assert token not in str(error.value)

    missing = _claims()
    missing.pop("nonce")
    token = _id_token(private, missing, kid="rsa-key-1")
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, cache)
    assert error.value.code == "OIDC_TOKEN_NONCE"


def test_unsigned_and_hmac_algorithms_rejected(
    google_config, google_discovery, http
):
    http.routes[GOOGLE_JWKS] = {"keys": []}
    with pytest.raises(oidc.TokenError) as error:
        _verify(
            _unsigned_token(_claims()),
            google_config,
            google_discovery,
            oidc.JwksCache(),
        )
    assert error.value.code == "OIDC_TOKEN_ALGORITHM"

    hmac_token = jwt.encode(
        _claims(),
        "attacker-secret-that-is-at-least-32-bytes-long",
        algorithm="HS256",
        headers={"kid": "rsa-key-1"},
    )
    with pytest.raises(oidc.TokenError) as error:
        _verify(
            hmac_token, google_config, google_discovery, oidc.JwksCache()
        )
    assert error.value.code == "OIDC_TOKEN_ALGORITHM"


def test_non_ascii_id_token_is_a_typed_refusal(
    google_config, google_discovery
):
    with pytest.raises(oidc.TokenError) as error:
        _verify(
            "héader.payload.signature",
            google_config,
            google_discovery,
            oidc.JwksCache(),
        )
    assert error.value.code == "OIDC_TOKEN_MALFORMED"


def test_unknown_signing_key_rejected(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    token = _id_token(private, _claims(), kid="rotated-key")
    with pytest.raises(oidc.TokenError) as error:
        _verify(token, google_config, google_discovery, oidc.JwksCache())
    assert error.value.code == "OIDC_TOKEN_KEY"


def test_email_verified_is_exposed_not_invented(
    google_config, google_discovery, rsa_signing, http
):
    private, jwk = rsa_signing
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    cache = oidc.JwksCache()

    claims = _claims()
    claims.pop("email_verified")
    absent = _verify(
        _id_token(private, claims, kid="rsa-key-1"),
        google_config,
        google_discovery,
        cache,
    )
    assert absent["email_verified"] is None

    string_false = _verify(
        _id_token(private, _claims(email_verified="false"), kid="rsa-key-1"),
        google_config,
        google_discovery,
        cache,
    )
    assert string_false["email_verified"] is False

    numeric = _verify(
        _id_token(private, _claims(email_verified=1), kid="rsa-key-1"),
        google_config,
        google_discovery,
        cache,
    )
    assert numeric["email_verified"] is None


def test_jwks_cache_refreshes_for_rotation(
    google_config, google_discovery, rsa_signing, http
):
    _private, jwk = rsa_signing
    rotated_private = rsa.generate_private_key(
        public_exponent=65537, key_size=2048
    )
    numbers = rotated_private.public_key().public_numbers()
    rotated_jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "rotated-key",
        "n": _b64url_uint(numbers.n),
        "e": _b64url_uint(numbers.e),
    }
    http.routes[GOOGLE_JWKS] = {"keys": [jwk]}
    cache = oidc.JwksCache(ttl_s=3600, min_refresh_s=30)
    assert cache.signing_key(GOOGLE_JWKS, "rsa-key-1", "RS256", now=1000)
    with pytest.raises(oidc.TokenError) as error:
        cache.signing_key(GOOGLE_JWKS, "rotated-key", "RS256", now=1005)
    assert error.value.code == "OIDC_TOKEN_KEY"
    assert http.calls == [GOOGLE_JWKS]

    http.routes[GOOGLE_JWKS] = {"keys": [jwk, rotated_jwk]}
    key = cache.signing_key(GOOGLE_JWKS, "rotated-key", "RS256", now=1040)
    assert key is not None
    assert http.calls == [GOOGLE_JWKS, GOOGLE_JWKS]


def test_verify_rejects_jwks_from_untrusted_host(
    google_config, rsa_signing
):
    _private, _jwk = rsa_signing
    discovery = oidc.DiscoveryDocument(
        issuer=oidc.GOOGLE_ISSUER,
        authorization_endpoint=GOOGLE_AUTH,
        token_endpoint=GOOGLE_TOKEN,
        jwks_uri="https://evil.example/keys",
    )
    with pytest.raises(oidc.DiscoveryError):
        _verify(
            "a.b.c",
            google_config,
            discovery,
            oidc.JwksCache(),
        )


# ---------------------------------------------------------------------------
# Token exchange
# ---------------------------------------------------------------------------


def test_exchange_code_posts_secret_in_body(
    google_config, google_discovery, http
):
    verifier, _challenge = oidc.generate_pkce_pair()
    http.routes[GOOGLE_TOKEN] = {
        "id_token": "signed-id-token",
        "access_token": "opaque-access-token",
        "token_type": "Bearer",
    }
    payload = oidc.exchange_code(
        google_config,
        google_discovery,
        code="authorization-code",
        code_verifier=verifier,
        redirect_uri=REDIRECT,
    )
    assert payload["id_token"] == "signed-id-token"
    request = http.requests[0]
    assert request.method == "POST"
    assert request.full_url == GOOGLE_TOKEN
    assert "client_secret" not in request.full_url
    assert "authorization-code" not in request.full_url
    form = urllib.parse.parse_qs(request.data.decode("ascii"))
    assert form["client_secret"] == [CLIENT_SECRET]
    assert form["code"] == ["authorization-code"]
    assert form["code_verifier"] == [verifier]
    assert form["redirect_uri"] == [REDIRECT]


def test_exchange_code_failure_is_typed_and_does_not_echo_code(
    google_config, google_discovery, http
):
    verifier, _challenge = oidc.generate_pkce_pair()
    http.routes[GOOGLE_TOKEN] = _FakeResponse(
        {"error": "invalid_grant", "error_description": "raw detail"},
        status=400,
    )
    with pytest.raises(oidc.TokenExchangeError) as error:
        oidc.exchange_code(
            google_config,
            google_discovery,
            code="secret-auth-code",
            code_verifier=verifier,
            redirect_uri=REDIRECT,
        )
    assert error.value.code == "OIDC_TOKEN_EXCHANGE"
    assert "secret-auth-code" not in str(error.value)
    assert "raw detail" not in str(error.value)


def test_exchange_code_requires_id_token(
    google_config, google_discovery, http
):
    verifier, _challenge = oidc.generate_pkce_pair()
    http.routes[GOOGLE_TOKEN] = {"access_token": "only-access"}
    with pytest.raises(oidc.TokenExchangeError) as error:
        oidc.exchange_code(
            google_config,
            google_discovery,
            code="code",
            code_verifier=verifier,
            redirect_uri=REDIRECT,
        )
    assert error.value.code == "OIDC_TOKEN_EXCHANGE"


# ---------------------------------------------------------------------------
# Tenant mapping
# ---------------------------------------------------------------------------


def _google_rules():
    return {
        oidc.GOOGLE_ISSUER: oidc.TenantRule(
            oidc.GOOGLE_ISSUER, "hd", {"school.example": "school-a"}
        )
    }


def test_google_hd_allowlist_resolves_school():
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "hd": "School.Example",
        "email": "anyone@elsewhere.example",
        "email_verified": True,
    }
    resolution = oidc.resolve_tenant(claims, _google_rules())
    assert resolution.school_id == "school-a"
    assert resolution.claim == "hd"
    assert resolution.email_verified is True


def test_entra_tid_aliases_resolve_school():
    rules = {
        ENTRA_ISSUER: oidc.TenantRule(
            ENTRA_ISSUER,
            "tid",
            {"tid-primary": "school-a", "tid-alias": "school-a"},
        )
    }
    claims = {
        "iss": ENTRA_ISSUER,
        "tid": "TID-ALIAS",
        "email": "teacher@school.example",
        "email_verified": True,
    }
    resolution = oidc.resolve_tenant(claims, rules)
    assert resolution.school_id == "school-a"
    assert resolution.claim_value == "tid-alias"


def test_unknown_tenant_refused_even_when_email_domain_matches():
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "hd": "attacker.example",
        "email": "teacher@school.example",
        "email_verified": True,
    }
    with pytest.raises(oidc.TenantError) as error:
        oidc.resolve_tenant(claims, _google_rules())
    assert error.value.code == "OIDC_UNKNOWN_TENANT"
    assert not hasattr(error.value, "school_id")


def test_absent_tenant_claim_refused():
    claims = {"iss": oidc.GOOGLE_ISSUER, "email": "teacher@school.example"}
    with pytest.raises(oidc.TenantError) as error:
        oidc.resolve_tenant(claims, _google_rules())
    assert error.value.code == "OIDC_UNKNOWN_TENANT"


def test_unknown_issuer_refused():
    claims = {"iss": "https://evil.example", "hd": "school.example"}
    with pytest.raises(oidc.TenantError) as error:
        oidc.resolve_tenant(claims, _google_rules())
    assert error.value.code == "OIDC_UNKNOWN_ISSUER"


def test_token_supplied_school_id_is_ignored():
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "hd": "school.example",
        "school_id": "attacker-school",
        "email_verified": True,
    }
    assert oidc.resolve_tenant(claims, _google_rules()).school_id == "school-a"


def test_unverified_email_refused_but_missing_is_not_invented():
    claims = {
        "iss": oidc.GOOGLE_ISSUER,
        "hd": "school.example",
        "email_verified": False,
    }
    with pytest.raises(oidc.TenantError) as error:
        oidc.resolve_tenant(claims, _google_rules())
    assert error.value.code == "OIDC_EMAIL_UNVERIFIED"

    claims.pop("email_verified")
    resolution = oidc.resolve_tenant(claims, _google_rules())
    assert resolution.school_id == "school-a"
    assert resolution.email_verified is None


def test_tenant_rules_from_env():
    env = {
        "MSOE_OIDC_GOOGLE_HD_MAP": '{"school.example": "school-a"}',
        "MSOE_OIDC_ENTRA_TENANT_ID": ENTRA_TENANT,
        "MSOE_OIDC_ENTRA_TENANT_MAP": (
            '{"tid-primary": "school-a", "tid-alias": "school-a"}'
        ),
    }
    rules = oidc.tenant_rules_from_env(env)
    assert rules[oidc.GOOGLE_ISSUER].allowlist == {"school.example": "school-a"}
    assert rules[oidc.GOOGLE_ISSUER].claim == "hd"
    assert rules[ENTRA_ISSUER].allowlist["tid-alias"] == "school-a"
    assert rules[ENTRA_ISSUER].claim == "tid"

    with pytest.raises(oidc.OidcConfigError):
        oidc.tenant_rules_from_env({"MSOE_OIDC_GOOGLE_HD_MAP": "not-json"})
    with pytest.raises(oidc.OidcConfigError):
        oidc.tenant_rules_from_env(
            {"MSOE_OIDC_ENTRA_TENANT_MAP": '{"tid": "school-a"}'}
        )
