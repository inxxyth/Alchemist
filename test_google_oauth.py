"""Hermetic tests for ``integrations/google_oauth.py`` — no network.

Every exchange/refresh test injects a fake transport.  The consent-URL tests
perform no I/O at all.  Secrets are deliberately distinctive so a leak into a
message or ``repr`` fails the assertion.
"""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse

import pytest

from integrations.google_oauth import (
    CLASSROOM_SCOPES,
    GOOGLE_AUTH_URI,
    GOOGLE_TOKEN_URI,
    ConsentRequest,
    GoogleOAuthConfig,
    GoogleOAuthConfigError,
    GoogleOAuthExchangeError,
    GoogleOAuthMalformedError,
    GoogleOAuthRefreshError,
    TokenBundle,
    build_consent_url,
    exchange_code,
    generate_code_verifier,
    generate_pkce_pair,
    pkce_challenge,
    refresh_access_token,
)

CLIENT_ID = "classroom-client.apps.googleusercontent.com"
CLIENT_SECRET = "CLIENT-SECRET-DO-NOT-LEAK-7f3a"
REDIRECT = "https://app.school.example/api/v1/integrations/google/callback"
AUTH_CODE = "AUTH-CODE-DO-NOT-LEAK-91bc"
REFRESH = "1//REFRESH-TOKEN-DO-NOT-LEAK-44de"
ACCESS = "ya29.ACCESS-TOKEN-DO-NOT-LEAK-52fa"


class FakeTransport:
    """Records one request and returns a canned response."""

    def __init__(
        self,
        *,
        status: int = 200,
        payload: dict | None = None,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        raises: Exception | None = None,
    ) -> None:
        self.status = status
        self.body = (
            body if body is not None
            else json.dumps(payload if payload is not None else {}).encode()
        )
        self.headers = headers or {"Content-Type": "application/json"}
        self.raises = raises
        self.calls: list[dict] = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({
            "method": method,
            "url": url,
            "headers": dict(headers),
            "body": body,
            "timeout": timeout,
        })
        if self.raises is not None:
            raise self.raises
        return self.status, dict(self.headers), self.body


def _form(call: dict) -> dict[str, str]:
    return dict(urllib.parse.parse_qsl(call["body"].decode("ascii")))


def _scope() -> str:
    return " ".join(CLASSROOM_SCOPES)


def _token_payload(**overrides) -> dict:
    payload = {
        "access_token": ACCESS,
        "refresh_token": REFRESH,
        "expires_in": 3599,
        "scope": _scope(),
        "token_type": "Bearer",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def config() -> GoogleOAuthConfig:
    return GoogleOAuthConfig.classroom_readonly(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT,
    )


@pytest.fixture
def verifier(config: GoogleOAuthConfig) -> str:
    return build_consent_url(config, "state-for-test").code_verifier


# ---------------------------------------------------------------------------
# Scope posture and configuration
# ---------------------------------------------------------------------------


def test_classroom_readonly_requests_exactly_the_three_read_scopes(config):
    assert config.scopes == CLASSROOM_SCOPES
    assert len(config.scopes) == 3
    assert all(scope.endswith(".readonly") for scope in config.scopes)
    assert "https://www.googleapis.com/auth/classroom.courses" \
        not in config.scopes
    assert "https://www.googleapis.com/auth/classroom.rosters" \
        not in config.scopes
    assert "https://www.googleapis.com/auth/classroom.coursework.students" \
        not in config.scopes
    joined = " ".join(config.scopes).lower()
    assert "gmail" not in joined
    assert "drive" not in joined
    assert config.auth_uri == GOOGLE_AUTH_URI
    assert config.token_uri == GOOGLE_TOKEN_URI


@pytest.mark.parametrize("override", [
    {"client_id": ""},
    {"client_secret": ""},
    {"redirect_uri": "http://evil.example/callback"},
    {"redirect_uri": "/relative/callback"},
    {"scopes": ()},
    {"auth_uri": "not-a-url"},
    {"token_uri": "ftp://example.test/token"},
])
def test_invalid_configuration_is_refused(override):
    values = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT,
        "scopes": CLASSROOM_SCOPES,
    }
    values.update(override)
    with pytest.raises(GoogleOAuthConfigError):
        GoogleOAuthConfig(**values)


def test_config_and_bundle_reprs_never_show_secrets(config):
    assert CLIENT_SECRET not in repr(config)
    bundle = TokenBundle(ACCESS, REFRESH, 3599, _scope(), "Bearer")
    rendered = repr(bundle)
    assert ACCESS not in rendered
    assert REFRESH not in rendered
    request = build_consent_url(config, "state-for-test")
    assert request.code_verifier not in repr(request)


def test_timeout_is_bounded():
    values = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT,
        "scopes": CLASSROOM_SCOPES,
    }
    assert GoogleOAuthConfig(**values, timeout_s=9999).timeout_s == 30.0
    assert GoogleOAuthConfig(**values, timeout_s=0).timeout_s == 1.0
    assert GoogleOAuthConfig(**values, timeout_s=5).timeout_s == 5.0


# ---------------------------------------------------------------------------
# Consent URL
# ---------------------------------------------------------------------------


def test_consent_url_has_offline_consent_pkce_and_echoed_state(config):
    state = "tenant-42/nonce=abc"
    request = build_consent_url(config, state)

    assert isinstance(request, ConsentRequest)
    assert str(request) == request.url
    assert request.consent_url == request.url
    assert request.state == state
    assert request.code_challenge == pkce_challenge(request.code_verifier)

    parsed = urllib.parse.urlparse(request.url)
    query = urllib.parse.parse_qs(parsed.query)
    assert request.url.startswith(GOOGLE_AUTH_URI + "?")
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["state"] == [state]
    assert query["scope"] == [_scope()]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["include_granted_scopes"] == ["true"]
    assert query["code_challenge_method"] == ["S256"]
    assert 43 <= len(request.code_verifier) <= 128

    digest = hashlib.sha256(request.code_verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert query["code_challenge"] == [expected]
    assert CLIENT_SECRET not in request.url


def test_consent_url_accepts_explicit_parameters(config):
    request = build_consent_url(
        config, "state-2",
        access_type="online",
        prompt="none",
        include_granted_scopes="false",
    )
    query = urllib.parse.parse_qs(urllib.parse.urlparse(request.url).query)
    assert query["access_type"] == ["online"]
    assert query["prompt"] == ["none"]
    assert query["include_granted_scopes"] == ["false"]


def test_empty_state_is_refused(config):
    with pytest.raises(GoogleOAuthConfigError):
        build_consent_url(config, "")


def test_generate_pkce_pair_is_valid():
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == pkce_challenge(verifier)
    assert generate_code_verifier() != verifier


# ---------------------------------------------------------------------------
# Exchange
# ---------------------------------------------------------------------------


def test_exchange_posts_form_and_parses_bundle(config, verifier):
    fake = FakeTransport(payload=_token_payload())
    bundle = exchange_code(config, AUTH_CODE, verifier, transport=fake)

    assert isinstance(bundle, TokenBundle)
    assert bundle.access_token == ACCESS
    assert bundle.refresh_token == REFRESH
    assert bundle.expires_in == 3599
    assert bundle.scope == _scope()
    assert bundle.token_type == "Bearer"

    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == GOOGLE_TOKEN_URI
    assert "?" not in call["url"]
    assert call["headers"]["Accept"] == "application/json"
    assert call["headers"]["Content-Type"] == \
        "application/x-www-form-urlencoded"
    assert call["timeout"] <= 30.0

    form = _form(call)
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == AUTH_CODE
    assert form["redirect_uri"] == REDIRECT
    assert form["client_id"] == CLIENT_ID
    assert form["client_secret"] == CLIENT_SECRET
    assert form["code_verifier"] == verifier

    # The secret travels only in the POST body.
    assert CLIENT_SECRET not in call["url"]
    assert CLIENT_SECRET not in json.dumps(call["headers"])


def test_exchange_without_refresh_token_is_surfaced(config, verifier):
    fake = FakeTransport(payload=_token_payload(refresh_token=None))
    with pytest.raises(GoogleOAuthExchangeError) as info:
        exchange_code(config, AUTH_CODE, verifier, transport=fake)

    assert info.value.code == "GOOGLE_OAUTH_NO_REFRESH_TOKEN"
    message = str(info.value)
    assert "refresh token" in message.lower()
    assert "offline" in message.lower()
    assert ACCESS not in message
    assert AUTH_CODE not in message
    assert CLIENT_SECRET not in message


def test_exchange_400_is_typed_and_leaks_nothing(config, verifier):
    body = json.dumps({
        "error": "invalid_grant",
        "error_description": (
            f"Bad code {AUTH_CODE} for {CLIENT_ID} with {CLIENT_SECRET} "
            f"and {ACCESS}"
        ),
    }).encode()
    fake = FakeTransport(status=400, body=body)

    with pytest.raises(GoogleOAuthExchangeError) as info:
        exchange_code(config, AUTH_CODE, verifier, transport=fake)

    assert isinstance(info.value, GoogleOAuthExchangeError)
    assert not isinstance(info.value, GoogleOAuthRefreshError)
    message = str(info.value)
    assert "HTTP 400" in message
    assert "invalid_grant" in message
    leaked = message + repr(info.value)
    for secret in (AUTH_CODE, CLIENT_SECRET, ACCESS, REFRESH,
                   "error_description", body.decode()):
        assert secret not in leaked
    assert info.value.__cause__ is None


def test_exchange_malformed_body_is_typed_and_hides_body(config, verifier):
    body = b"<html>RAW-RESPONSE-BODY-DO-NOT-LEAK</html>"
    fake = FakeTransport(status=200, body=body)

    with pytest.raises(GoogleOAuthMalformedError) as info:
        exchange_code(config, AUTH_CODE, verifier, transport=fake)

    message = str(info.value) + repr(info.value)
    assert "RAW-RESPONSE-BODY" not in message
    assert "valid JSON" in str(info.value)
    assert info.value.__cause__ is None


def test_exchange_without_access_token_is_malformed(config, verifier):
    fake = FakeTransport(payload={"refresh_token": REFRESH})
    with pytest.raises(GoogleOAuthMalformedError) as info:
        exchange_code(config, AUTH_CODE, verifier, transport=fake)

    message = str(info.value) + repr(info.value)
    assert "access token" in message.lower()
    assert REFRESH not in message


def test_exchange_rejects_empty_code_and_bad_verifier(config):
    fake = FakeTransport(payload=_token_payload())
    with pytest.raises(GoogleOAuthExchangeError):
        exchange_code(config, "", generate_code_verifier(), transport=fake)
    with pytest.raises(GoogleOAuthExchangeError) as info:
        exchange_code(config, AUTH_CODE, "too-short", transport=fake)
    assert info.value.code == "GOOGLE_OAUTH_PKCE"
    assert AUTH_CODE not in str(info.value)
    assert fake.calls == []


def test_transport_failure_is_typed_without_chaining(config, verifier):
    fake = FakeTransport(raises=OSError(f"boom {CLIENT_SECRET} {AUTH_CODE}"))
    with pytest.raises(GoogleOAuthExchangeError) as info:
        exchange_code(config, AUTH_CODE, verifier, transport=fake)

    message = str(info.value) + repr(info.value)
    assert CLIENT_SECRET not in message
    assert AUTH_CODE not in message
    assert info.value.__cause__ is None


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


def test_refresh_posts_form_and_parses_bundle(config):
    fake = FakeTransport(payload={
        "access_token": ACCESS,
        "expires_in": 3599,
        "scope": _scope(),
        "token_type": "Bearer",
    })
    bundle = refresh_access_token(config, REFRESH, transport=fake)

    assert bundle.access_token == ACCESS
    assert bundle.refresh_token is None
    assert bundle.expires_in == 3599
    assert bundle.scope == _scope()
    assert bundle.token_type == "Bearer"

    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == GOOGLE_TOKEN_URI
    form = _form(call)
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == REFRESH
    assert form["client_id"] == CLIENT_ID
    assert form["client_secret"] == CLIENT_SECRET
    assert "code" not in form
    assert "code_verifier" not in form
    assert "redirect_uri" not in form
    assert CLIENT_SECRET not in call["url"]
    assert CLIENT_SECRET not in json.dumps(call["headers"])


def test_refresh_400_is_typed_and_leaks_nothing(config):
    body = json.dumps({
        "error": "invalid_grant",
        "error_description": f"refresh {REFRESH} secret {CLIENT_SECRET}",
    }).encode()
    fake = FakeTransport(status=400, body=body)

    with pytest.raises(GoogleOAuthRefreshError) as info:
        refresh_access_token(config, REFRESH, transport=fake)

    assert not isinstance(info.value, GoogleOAuthExchangeError)
    message = str(info.value)
    assert "HTTP 400" in message
    assert "invalid_grant" in message
    leaked = message + repr(info.value)
    for secret in (REFRESH, CLIENT_SECRET, "error_description"):
        assert secret not in leaked


def test_refresh_requires_a_refresh_token(config):
    fake = FakeTransport(payload={"access_token": ACCESS})
    with pytest.raises(GoogleOAuthRefreshError) as info:
        refresh_access_token(config, "", transport=fake)
    assert info.value.code == "GOOGLE_OAUTH_REFRESH"
    assert fake.calls == []


def test_refresh_malformed_body_is_typed(config):
    fake = FakeTransport(status=200, body=b"not json")
    with pytest.raises(GoogleOAuthMalformedError):
        refresh_access_token(config, REFRESH, transport=fake)
