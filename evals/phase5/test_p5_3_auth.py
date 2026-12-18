"""Phase 5 P5.3 auth, session, SSO/SCIM and host-embed tests.

Synthetic values only; no network, no real secrets or PII.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from alan_platform.identity import (
    HmacLaunchAssertionVerifier,
    IdentityAssertionError,
    IdentityError,
    ScimUser,
)
from alan_platform.tenancy import ActorContext, PrivilegeViolation
from app.api import create_app
from app.auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    AuthError,
    SyntheticOidcAdapter,
    SyntheticSamlAdapter,
    UnconfiguredSsoAdapter,
)
from app.config import load_settings
from app.db import tenant_cursor
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF

SYN_SECRET = "phase5-synthetic-session-secret-0123456789abcdef"
SYN_ASSERTION = "synthetic-launch-assertion-do-not-log"


def _clock() -> Clock:
    return Clock(AS_OF)


def _settings(**overrides: str) -> dict[str, str]:
    env = {
        "MSOE_APP_ENV": "test",
        "MSOE_AUTH_MODE": "host_launch",
        "MSOE_SESSION_SECRET": SYN_SECRET,
    }
    env.update(overrides)
    return env


def _make_app(clock: Clock, **overrides: str) -> TestClient:
    api = create_app(load_settings(_settings(**overrides)), auth_clock=clock)
    return TestClient(api, raise_server_exceptions=False)


def _launch_payload(
    *,
    group_id: str = "syn-group-auth-001",
    school_id: str = "syn-school-auth-alpha",
    actor_id: str = "syn-actor-auth-admin",
    subject_id: str = "syn-subject-auth-admin",
    role_ids: tuple[str, ...] = ("it_admin",),
    scopes: tuple[str, ...] | None = None,
    mfa_verified: bool = True,
    locale: str = "en",
    timezone: str = "Asia/Dubai",
    provider: str = "host-embed",
) -> dict[str, Any]:
    return {
        "provider": provider,
        "subject_id": subject_id,
        "actor_id": actor_id,
        "group_id": group_id,
        "school_id": school_id,
        "role_ids": list(role_ids),
        "scopes": list(scopes or (f"school:{school_id}",)),
        "mfa_verified": mfa_verified,
        "locale": locale,
        "timezone": timezone,
    }


def _sign(app: TestClient, payload: dict[str, Any]) -> str:
    verifier = app.app.state.auth.verifier
    return verifier.sign(payload)


def _launch(app, payload: dict[str, Any] | None = None):
    raw = _sign(app, payload or _launch_payload())
    return app.post("/api/enterprise/v1/auth/launch", json={"assertion": raw}), raw


def _cookie_token(response) -> str:
    return response.cookies[SESSION_COOKIE]


def _csrf(response) -> str:
    return response.cookies[CSRF_COOKIE]


def _new_ids(prefix: str) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    return f"syn-group-{prefix}-{suffix}", f"syn-school-{prefix}-{suffix}"


def _seed_tenant(pg_db: Any, group_id: str, school_id: str) -> None:
    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
                (group_id, "Synthetic auth group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
                (school_id, group_id, "Synthetic auth school"),
            )


def _audit_events(
    pg_db: Any,
    group_id: str,
    school_id: str,
    event_type: str,
) -> list[dict[str, Any]]:
    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            rows = cur.execute(
                "SELECT event_type, actor_id, subject_id, payload_json "
                "FROM ent_audit_log WHERE group_id = %s AND school_id = %s "
                "AND event_type = %s ORDER BY seq",
                (group_id, school_id, event_type),
            ).fetchall()
    return [
        {
            "event_type": row[0],
            "actor_id": row[1],
            "subject_id": row[2],
            "payload": row[3],
        }
        for row in rows
    ]


def test_host_launch_valid_expired_replayed_and_tampered() -> None:
    clock = _clock()
    app = _make_app(clock)
    valid, raw = _launch(app)
    assert valid.status_code == 200, valid.text
    body = valid.json()
    assert body["status"] == "authenticated"
    assert body["actor_id"] == "syn-actor-auth-admin"
    assert body["group_id"] == "syn-group-auth-001"
    assert body["school_id"] == "syn-school-auth-alpha"
    assert body["theme"] == {"locale": "en", "timezone": "Asia/Dubai"}
    token = _cookie_token(valid)
    assert token and token not in valid.text
    assert SYN_SECRET not in valid.text
    assert raw not in valid.text
    assert SESSION_COOKIE in valid.cookies
    assert CSRF_COOKIE in valid.cookies
    # Session cookie is HttpOnly; CSRF cookie is readable by the SPA.
    set_cookie = valid.headers.get_list("set-cookie")
    session_cookie_header = next(c for c in set_cookie if c.startswith(f"{SESSION_COOKIE}="))
    csrf_cookie_header = next(c for c in set_cookie if c.startswith(f"{CSRF_COOKIE}="))
    assert "httponly" in session_cookie_header.lower()
    assert "httponly" not in csrf_cookie_header.lower()

    replay = app.post("/api/enterprise/v1/auth/launch", json={"assertion": raw})
    assert replay.status_code == 401
    assert replay.json()["status"] == "error"
    assert "already been used" in replay.json()["message"].lower()
    assert SESSION_COOKIE not in replay.cookies

    expired_payload = _launch_payload(actor_id="syn-actor-expired")
    past = AS_OF - timedelta(minutes=10)
    expired_raw = app.app.state.auth.verifier.sign(expired_payload, now=past)
    expired = app.post("/api/enterprise/v1/auth/launch", json={"assertion": expired_raw})
    assert expired.status_code == 401
    assert "expired" in expired.json()["message"].lower()
    assert SESSION_COOKIE not in expired.cookies

    tampered = app.post(
        "/api/enterprise/v1/auth/launch",
        json={"assertion": raw[:-2] + ("aa" if not raw.endswith("aa") else "bb")},
    )
    assert tampered.status_code == 401
    assert SESSION_COOKIE not in tampered.cookies
    assert tampered.json()["request_id"] == tampered.headers["x-request-id"]
    assert SYN_ASSERTION not in tampered.text


def test_host_launch_requires_mfa_and_synthetic_oidc_saml_modes() -> None:
    clock = _clock()
    app = _make_app(clock)
    raw = _sign(app, _launch_payload(mfa_verified=False))
    response = app.post("/api/enterprise/v1/auth/launch", json={"assertion": raw})
    assert response.status_code == 403
    assert response.json()["code"] == "MFA_REQUIRED"
    assert "multi-factor" in response.json()["message"].lower()
    assert SESSION_COOKIE not in response.cookies

    oidc_app = _make_app(clock, MSOE_AUTH_MODE="oidc")
    oidc_assertion = oidc_app.app.state.auth.verifier.sign(
        _launch_payload(provider="oidc-synthetic", actor_id="syn-actor-oidc")
    )
    oidc = oidc_app.post("/api/enterprise/v1/auth/launch", json={"assertion": oidc_assertion})
    assert oidc.status_code == 200
    assert oidc.json()["actor_id"] == "syn-actor-oidc"

    saml_app = _make_app(clock, MSOE_AUTH_MODE="saml")
    saml_assertion = saml_app.app.state.auth.verifier.sign(
        _launch_payload(provider="saml-synthetic", actor_id="syn-actor-saml")
    )
    saml = saml_app.post("/api/enterprise/v1/auth/launch", json={"assertion": saml_assertion})
    assert saml.status_code == 200
    assert saml.json()["actor_id"] == "syn-actor-saml"


def test_session_cookie_expiry_revocation_and_csrf() -> None:
    clock = _clock()
    app = _make_app(clock)
    launch, _ = _launch(app)
    token = _cookie_token(launch)

    whoami = app.get("/api/enterprise/v1/auth/whoami")
    assert whoami.status_code == 200
    assert whoami.json()["actor_id"] == "syn-actor-auth-admin"
    assert whoami.json()["auth_method"] == "cookie"
    assert token not in whoami.text
    assert SYN_SECRET not in whoami.text

    # Cookie-authenticated mutation requires CSRF.
    missing = app.post("/api/enterprise/v1/auth/verify")
    assert missing.status_code == 403
    assert missing.json()["code"] == "CSRF_FAILED"
    assert "security token" in missing.json()["message"].lower()
    assert SYN_SECRET not in missing.text

    verify = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={CSRF_HEADER: _csrf(launch)},
    )
    assert verify.status_code == 200
    assert verify.json()["ok"] is True

    revoke = app.post(
        "/api/enterprise/v1/auth/revoke",
        headers={CSRF_HEADER: _csrf(launch)},
    )
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"
    after_revoke = app.get("/api/enterprise/v1/auth/whoami")
    assert after_revoke.status_code == 401
    # Replaying the revoked session token still fails closed even if presented.
    replay_old = app.get(
        "/api/enterprise/v1/auth/whoami",
        headers={"Cookie": f"{SESSION_COOKIE}={token}"},
    )
    assert replay_old.status_code == 401
    assert "ended" in replay_old.json()["message"].lower()
    assert token not in replay_old.text

    second, _ = _launch(app, _launch_payload(actor_id="syn-actor-expiry"))
    assert second.status_code == 200
    clock.advance(hours=8, seconds=1)
    expired = app.get("/api/enterprise/v1/auth/whoami")
    assert expired.status_code == 401
    assert "expired" in expired.json()["message"].lower()
    assert _cookie_token(second) not in expired.text


def test_bearer_and_api_key_service_auth_bypasses_csrf_but_is_bounded() -> None:
    clock = _clock()
    app = _make_app(clock)
    runtime = app.app.state.auth
    owner = ActorContext(
        actor_id="syn-owner-attendance",
        actor_type="staff",
        role_ids=("attendance_officer", "teacher"),
        group_id="syn-group-services-001",
        school_id="syn-school-services-alpha",
        scopes=("school:syn-school-services-alpha", "section:syn-sec-8b"),
        session_id="syn-session-owner",
    )
    issued = runtime.issue_service_token(
        owner=owner,
        service_id="syn-service-attendance-001",
        role_ids=("teacher",),
        scopes=("section:syn-sec-8b",),
        expires_at=AS_OF + timedelta(hours=2),
    )
    token = issued.token
    assert token not in repr(issued)
    assert SYN_SECRET not in repr(runtime) + str(runtime)
    assert token not in repr(runtime) + str(runtime)

    # Bounded to owner roles/scopes and tenant.
    with pytest.raises(PrivilegeViolation):
        runtime.issue_service_token(
            owner=owner,
            service_id="syn-service-broader",
            role_ids=("principal",),
            scopes=("section:syn-sec-8b",),
            expires_at=AS_OF + timedelta(hours=2),
        )
    with pytest.raises(PrivilegeViolation):
        runtime.issue_service_token(
            owner=owner,
            service_id="syn-service-wider-scope",
            role_ids=("teacher",),
            scopes=("section:syn-sec-9z",),
            expires_at=AS_OF + timedelta(hours=2),
        )
    with pytest.raises(IdentityError):
        runtime.issue_service_token(
            owner=owner,
            service_id="syn-service-expired",
            role_ids=("teacher",),
            scopes=("section:syn-sec-8b",),
            expires_at=AS_OF - timedelta(seconds=1),
        )

    bearer = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert bearer.status_code == 200, bearer.text
    assert bearer.json()["auth_method"] == "service"
    assert token not in bearer.text
    assert SYN_SECRET not in bearer.text

    api_key = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={"X-API-Key": token},
    )
    assert api_key.status_code == 200
    assert api_key.json()["auth_method"] == "service"

    # Expired service token is refused.
    clock.advance(hours=2, seconds=1)
    expired = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert expired.status_code == 401
    assert "not active" in expired.json()["message"].lower()

    # Revoked service token is refused even before expiry.
    live = runtime.issue_service_token(
        owner=owner,
        service_id="syn-service-attendance-002",
        role_ids=("attendance_officer",),
        scopes=("school:syn-school-services-alpha",),
        expires_at=AS_OF + timedelta(days=5),
        now=AS_OF + timedelta(hours=3),
    )
    revoked = runtime.revoke_service_token(live.token, owner=owner, now=AS_OF + timedelta(hours=3))
    assert revoked.revoked is True
    refused = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={"Authorization": f"Bearer {live.token}"},
    )
    assert refused.status_code == 401
    audit_text = str([event.to_dict() for event in runtime.audit.events()])
    assert token not in audit_text
    assert live.token not in audit_text
    assert SYN_SECRET not in audit_text


def test_synthetic_oidc_and_saml_adapter_contract_and_production_fail_closed() -> None:
    clock = _clock()
    secret = "synthetic-provider-secret-0123456789abcdef"
    oidc = SyntheticOidcAdapter(secret=secret, clock=clock)
    saml = SyntheticSamlAdapter(secret=secret, clock=clock)
    assert oidc.protocol == "oidc" and oidc.is_synthetic is True
    assert saml.protocol == "saml" and saml.is_synthetic is True

    for adapter, provider in ((oidc, "oidc-synthetic"), (saml, "saml-synthetic")):
        payload = _launch_payload(provider=provider, role_ids=("teacher",))
        raw = adapter.sign(payload)
        claims = adapter.verify(raw)
        assert claims.provider == provider
        assert claims.actor_id == payload["actor_id"]
        with pytest.raises(IdentityAssertionError):
            adapter.verify(raw)  # replay
        wrong_aud = adapter.sign({**payload, "aud": "another-app"})
        with pytest.raises(IdentityAssertionError):
            adapter.verify(wrong_aud)
        wrong_iss = adapter.sign({**payload, "iss": "another-idp"})
        with pytest.raises(IdentityAssertionError):
            adapter.verify(wrong_iss)
        expired_raw = adapter.sign(payload, now=AS_OF - timedelta(minutes=10))
        with pytest.raises(IdentityAssertionError):
            adapter.verify(expired_raw)
        tampered = adapter.sign(payload)
        with pytest.raises(IdentityAssertionError):
            adapter.verify(tampered[:-2] + ("aa" if not tampered.endswith("aa") else "bb"))
        assert secret not in repr(adapter)

    unconfigured = UnconfiguredSsoAdapter(protocol="oidc")
    with pytest.raises(IdentityError):
        unconfigured.verify("anything")

    prod_api = create_app(
        load_settings(
            {
                "MSOE_APP_ENV": "production",
                "MSOE_AUTH_MODE": "oidc",
                "MSOE_DATABASE_URL": "postgresql://syn_user:syn_pass@127.0.0.1:5432/syn_school",
                "MSOE_SESSION_SECRET": SYN_SECRET,
            }
        ),
        auth_clock=clock,
    )
    prod = TestClient(prod_api, raise_server_exceptions=False)
    assert prod_api.state.auth.available is False
    refused = prod.post(
        "/api/enterprise/v1/auth/launch",
        json={"assertion": "synthetic-unconfigured-assertion"},
    )
    assert refused.status_code == 503
    assert refused.json()["code"] == "AUTH_NOT_CONFIGURED"
    assert "sign-in is not configured" in refused.json()["message"].lower()
    assert SESSION_COOKIE not in refused.cookies
    assert SYN_SECRET not in refused.text
    assert "synthetic-unconfigured-assertion" not in refused.text


def test_protected_routes_require_auth_and_p5_1_public_routes_survive() -> None:
    clock = _clock()
    app = _make_app(clock)
    for path in ("/health", "/ready", "/api/enterprise/v1/meta"):
        response = app.get(path)
        assert response.status_code == 200, path
    assert app.get("/api/enterprise/v1/meta").json()["api_version"] == "v1"
    assert app.get("/health").json()["auth_mode"] == "host_launch"

    unauthenticated = app.get("/api/enterprise/v1/auth/whoami")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["status"] == "error"
    assert unauthenticated.json()["message"] == "Sign in to continue."
    assert unauthenticated.json()["request_id"] == unauthenticated.headers["x-request-id"]
    assert unauthenticated.headers["x-content-type-options"] == "nosniff"

    unknown = app.get("/api/enterprise/v1/not-a-route")
    assert unknown.status_code == 401


def test_client_supplied_tenant_role_headers_and_query_are_rejected() -> None:
    clock = _clock()
    app = _make_app(clock)
    launch, _ = _launch(app)
    assert launch.status_code == 200

    for headers in (
        {"X-School-ID": "syn-school-other"},
        {"X-Group-ID": "syn-group-other"},
        {"X-Roles": "principal"},
    ):
        response = app.get("/api/enterprise/v1/auth/whoami", headers=headers)
        assert response.status_code == 403
        assert response.json()["code"] == "UNTRUSTED_CONTEXT"
        assert "only the server" in response.json()["message"].lower()
        assert "syn-school-other" not in response.text
        assert "principal" not in response.text

    query = app.get("/api/enterprise/v1/auth/whoami?school_id=syn-school-other")
    assert query.status_code == 403
    assert query.json()["code"] == "UNTRUSTED_CONTEXT"
    assert "syn-school-other" not in query.text

    # Extra tenant fields in signed launch/auth bodies are rejected without echo.
    body = app.post(
        "/api/enterprise/v1/auth/verify",
        headers={CSRF_HEADER: _csrf(launch)},
        json={"group_id": "syn-group-other", "role_ids": ["principal"]},
    )
    assert body.status_code == 422
    assert body.json()["code"] == "INVALID_REQUEST"
    assert "syn-group-other" not in body.text
    assert "principal" not in body.text

    # Cross-tenant scope inside a signed assertion fails closed.
    bad_raw = _sign(
        app,
        _launch_payload(
            actor_id="syn-actor-cross-scope",
            scopes=("school:syn-school-auth-beta",),
        ),
    )
    cross = app.post("/api/enterprise/v1/auth/launch", json={"assertion": bad_raw})
    assert cross.status_code == 401
    assert SESSION_COOKIE not in cross.cookies


def test_group_sso_requires_mfa_group_scope_and_assignment() -> None:
    clock = _clock()
    app = _make_app(clock, MSOE_AUTH_MODE="oidc")
    runtime = app.app.state.auth
    group_id = "syn-group-sso-001"
    school_a = "syn-school-sso-alpha"
    school_b = "syn-school-sso-beta"
    director_id = "syn-actor-group-director"
    director = ActorContext(
        actor_id=director_id,
        actor_type="staff",
        role_ids=("group_director",),
        group_id=group_id,
        school_id=school_a,
        scopes=(f"group:{group_id}",),
        session_id="syn-session-director",
    )
    runtime.group_console.register_school(
        director, school_id=school_a, name="Synthetic alpha", now=AS_OF
    )
    runtime.group_console.register_school(
        director, school_id=school_b, name="Synthetic beta", now=AS_OF
    )
    runtime.group_console.delegate_admin(
        director,
        target_actor_id=director_id,
        school_ids=(school_b,),
        permissions=("group_aggregate", "school_config_read"),
        expires_at=AS_OF + timedelta(days=30),
        reason="Synthetic group director assignment",
        now=AS_OF,
    )

    def _group_assertion(*, roles, scopes, mfa=True, actor_id=director_id):
        return runtime.verifier.sign(
            {
                "provider": "oidc-synthetic",
                "subject_id": "syn-subject-director",
                "actor_id": actor_id,
                "group_id": group_id,
                "school_id": school_a,
                "role_ids": list(roles),
                "scopes": list(scopes),
                "mfa_verified": mfa,
            }
        )

    allowed = app.post(
        "/api/enterprise/v1/auth/group-sso",
        json={
            "assertion": _group_assertion(
                roles=("group_director",), scopes=(f"group:{group_id}",)
            ),
            "school_id": school_b,
        },
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["school_id"] == school_b
    assert allowed.json()["group_id"] == group_id
    assert allowed.json()["status"] == "selected"

    no_mfa = app.post(
        "/api/enterprise/v1/auth/group-sso",
        json={
            "assertion": _group_assertion(
                roles=("group_director",), scopes=(f"group:{group_id}",), mfa=False
            ),
            "school_id": school_b,
        },
    )
    assert no_mfa.status_code == 403
    assert no_mfa.json()["code"] == "MFA_REQUIRED"
    assert "multi-factor" in no_mfa.json()["message"].lower()

    not_director = app.post(
        "/api/enterprise/v1/auth/group-sso",
        json={
            "assertion": _group_assertion(
                roles=("teacher",), scopes=(f"group:{group_id}",)
            ),
            "school_id": school_b,
        },
    )
    assert not_director.status_code == 403
    assert not_director.json()["code"] == "FORBIDDEN"

    unassigned = app.post(
        "/api/enterprise/v1/auth/group-sso",
        json={
            "assertion": _group_assertion(
                roles=("group_director",),
                scopes=(f"group:{group_id}",),
                actor_id="syn-actor-unassigned-director",
            ),
            "school_id": school_b,
        },
    )
    assert unassigned.status_code == 403
    assert unassigned.json()["code"] == "FORBIDDEN"
    assert unassigned.json()["message"] == "director is not assigned to this school"


def test_host_iframe_theme_contract_and_security_headers() -> None:
    clock = _clock()
    app = _make_app(
        clock,
        MSOE_HOST_EMBED_ORIGINS="https://sis.example.invalid",
        MSOE_CORS_ORIGINS="https://sis.example.invalid",
    )
    host = app.get("/api/enterprise/v1/host")
    assert host.status_code == 200
    body = host.json()
    assert body["host_embed"]["enabled"] is True
    assert body["host_embed"]["frame_ancestors"] == ["https://sis.example.invalid"]
    assert body["host_embed"]["x_frame_options"] is False
    assert body["session"]["cookie_name"] == SESSION_COOKIE
    assert body["session"]["cookie_http_only"] is True
    assert body["session"]["csrf_header"] == CSRF_HEADER
    assert body["theme"] is None
    assert "frame-ancestors 'self' https://sis.example.invalid" in host.headers[
        "content-security-policy"
    ]
    assert "x-frame-options" not in host.headers

    launch, _ = _launch(
        app,
        _launch_payload(locale="ar", timezone="Asia/Dubai", actor_id="syn-actor-theme"),
    )
    assert launch.status_code == 200
    themed = app.get("/api/enterprise/v1/host")
    assert themed.status_code == 200
    themed_body = themed.json()
    assert themed_body["theme"] == {"locale": "ar", "timezone": "Asia/Dubai"}
    assert SYN_SECRET not in themed.text


def test_auth_failures_are_audited_without_secrets_or_tokens(
    pg_db: Any, caplog: pytest.LogCaptureFixture
) -> None:
    clock = _clock()
    group_id, school_id = _new_ids("audit")
    _seed_tenant(pg_db, group_id, school_id)
    app = _make_app(clock, MSOE_DATABASE_URL=pg_db.dsn)
    caplog.set_level(logging.DEBUG)

    payload = _launch_payload(
        group_id=group_id,
        school_id=school_id,
        actor_id="syn-actor-audit-admin",
        subject_id="syn-subject-audit-admin",
        role_ids=("it_admin",),
    )
    launch, raw_launch = _launch(app, payload)
    assert launch.status_code == 200, launch.text
    token = _cookie_token(launch)
    csrf = _csrf(launch)

    created = _audit_events(pg_db, group_id, school_id, "auth.session.created")
    assert len(created) == 1
    assert created[0]["actor_id"] == "syn-actor-audit-admin"
    assert token not in str(created[0])
    assert SYN_SECRET not in str(created[0])

    csrf_fail = app.post("/api/enterprise/v1/auth/verify")
    assert csrf_fail.status_code == 403
    context_fail = app.get(
        "/api/enterprise/v1/auth/whoami", headers={"X-School-ID": "syn-school-other"}
    )
    assert context_fail.status_code == 403
    # Role denial on SCIM (principal/teacher is not IT Admin).
    teacher_app = _make_app(clock, MSOE_DATABASE_URL=pg_db.dsn)
    teacher_payload = _launch_payload(
        group_id=group_id,
        school_id=school_id,
        actor_id="syn-actor-audit-teacher",
        subject_id="syn-subject-audit-teacher",
        role_ids=("teacher",),
        scopes=(f"school:{school_id}",),
    )
    teacher_launch, _ = _launch(teacher_app, teacher_payload)
    assert teacher_launch.status_code == 200
    teacher_csrf = _csrf(teacher_launch)
    scim_body = {
        "external_id": f"scim-ext-deny-{uuid.uuid4().hex[:6]}",
        "actor_id": f"syn-actor-denied-{uuid.uuid4().hex[:6]}",
        "user_name": "denied.teacher@example.invalid",
        "role_ids": ["teacher"],
        "scopes": [f"school:{school_id}"],
    }
    role_denied = teacher_app.post(
        "/api/enterprise/v1/scim/v2/Users",
        headers={CSRF_HEADER: teacher_csrf},
        json=scim_body,
    )
    assert role_denied.status_code == 403
    assert role_denied.json()["code"] == "FORBIDDEN"

    csrf_events = _audit_events(pg_db, group_id, school_id, "auth.csrf.failed")
    assert len(csrf_events) == 1
    assert csrf_events[0]["actor_id"] == "syn-actor-audit-admin"
    assert csrf_events[0]["payload"]["reason"] == "csrf_missing_or_invalid"
    context_events = _audit_events(pg_db, group_id, school_id, "auth.context_rejected")
    assert len(context_events) == 1
    assert context_events[0]["actor_id"] == "syn-actor-audit-admin"
    role_events = _audit_events(pg_db, group_id, school_id, "auth.role_denied")
    assert len(role_events) == 1
    assert role_events[0]["actor_id"] == "syn-actor-audit-teacher"

    all_audit = str(created + csrf_events + context_events + role_events)
    assert token not in all_audit
    assert raw_launch not in all_audit
    assert SYN_SECRET not in all_audit
    assert csrf not in all_audit
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert token not in log_text
    assert raw_launch not in log_text
    assert SYN_SECRET not in log_text
    assert csrf not in log_text


def test_scim_upsert_deactivate_revoke_persisted(pg_db: Any) -> None:
    clock = _clock()
    group_id, school_id = _new_ids("scim")
    _seed_tenant(pg_db, group_id, school_id)
    app = _make_app(clock, MSOE_DATABASE_URL=pg_db.dsn)

    admin_payload = _launch_payload(
        group_id=group_id,
        school_id=school_id,
        actor_id="syn-actor-scim-admin",
        subject_id="syn-subject-scim-admin",
        role_ids=("it_admin",),
    )
    launch, _ = _launch(app, admin_payload)
    assert launch.status_code == 200
    csrf = _csrf(launch)
    headers = {CSRF_HEADER: csrf}
    suffix = uuid.uuid4().hex[:8]
    target_actor = f"syn-actor-scim-staff-{suffix}"
    external_id = f"scim-ext-{suffix}"
    body = {
        "external_id": external_id,
        "actor_id": target_actor,
        "user_name": f"staff.{suffix}@example.invalid",
        "role_ids": ["attendance_officer"],
        "scopes": [f"school:{school_id}", "section:syn-sec-8b"],
        "active": True,
        "mfa_required": True,
        "provider": "oidc-synthetic",
        "subject_id": f"syn-subject-{suffix}",
    }
    created = app.post("/api/enterprise/v1/scim/v2/Users", headers=headers, json=body)
    assert created.status_code == 200, created.text
    assert created.json()["external_id"] == external_id
    assert created.json()["active"] is True
    assert created.json()["role_ids"] == ["attendance_officer"]
    assert created.json()["group_id"] == group_id
    assert created.json()["school_id"] == school_id
    assert "password" not in created.text.lower()

    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            scim_row = cur.execute(
                "SELECT actor_id, active, provider, subject_id, role_ids, scopes "
                "FROM ent_scim_identity WHERE group_id=%s AND school_id=%s AND external_id=%s",
                (group_id, school_id, external_id),
            ).fetchone()
            assert scim_row is not None
            assert scim_row[0] == target_actor
            assert scim_row[1] is True
            assert scim_row[2] == "oidc-synthetic"
            assert scim_row[4] == ["attendance_officer"]
            assert scim_row[5] == [f"school:{school_id}", "section:syn-sec-8b"]
            identity_row = cur.execute(
                "SELECT user_name, active, external_id FROM ent_identity WHERE actor_id=%s",
                (target_actor,),
            ).fetchone()
            assert identity_row == (body["user_name"], True, external_id)
            assignments = cur.execute(
                "SELECT role_id, scope FROM ent_role_assignment "
                "WHERE group_id=%s AND school_id=%s AND actor_id=%s ORDER BY role_id, scope",
                (group_id, school_id, target_actor),
            ).fetchall()
            assert ("attendance_officer", f"school:{school_id}") in assignments
            # Seed a target session to prove deactivation/revocation persists.
            cur.execute(
                "INSERT INTO ent_session (session_id, group_id, school_id, actor_id, "
                "provider, subject_id, token_hash, mfa_verified, issued_at, expires_at) "
                "VALUES (%s, %s, %s, %s, 'oidc-synthetic', %s, %s, true, %s, %s)",
                (
                    f"ses_{suffix}",
                    group_id,
                    school_id,
                    target_actor,
                    body["subject_id"],
                    hashlib.sha256(f"target-token-{suffix}".encode()).hexdigest(),
                    AS_OF,
                    AS_OF + timedelta(hours=8),
                ),
            )

    # Update scopes via PUT (authority change) and then revoke.
    updated_body = {**body, "scopes": [f"school:{school_id}"]}
    updated = app.put(
        f"/api/enterprise/v1/scim/v2/Users/{external_id}",
        headers=headers,
        json=updated_body,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["scopes"] == [f"school:{school_id}"]

    revoked = app.post(
        f"/api/enterprise/v1/scim/v2/Users/{external_id}/revoke",
        headers=headers,
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["active"] is False

    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            active = cur.execute(
                "SELECT active FROM ent_scim_identity WHERE group_id=%s AND school_id=%s AND external_id=%s",
                (group_id, school_id, external_id),
            ).fetchone()
            assert active == (False,)
            identity_active = cur.execute(
                "SELECT active FROM ent_identity WHERE actor_id=%s", (target_actor,)
            ).fetchone()
            assert identity_active == (False,)
            revoked_at = cur.execute(
                "SELECT revoked_at FROM ent_session WHERE session_id=%s", (f"ses_{suffix}",)
            ).fetchone()
            assert revoked_at is not None and revoked_at[0] is not None

    # A fresh app instance reads the persisted directory state.
    restarted = _make_app(clock, MSOE_DATABASE_URL=pg_db.dsn)
    restarted_launch, _ = _launch(restarted, admin_payload)
    assert restarted_launch.status_code == 200
    listed = restarted.get("/api/enterprise/v1/scim/v2/Users")
    assert listed.status_code == 200, listed.text
    resources = listed.json()["Resources"]
    match = [item for item in resources if item["external_id"] == external_id]
    assert len(match) == 1
    assert match[0]["active"] is False
    assert match[0]["actor_id"] == target_actor
    assert SYN_SECRET not in listed.text

    # Client-supplied tenant in the SCIM body is rejected and never writes.
    bad = restarted.post(
        "/api/enterprise/v1/scim/v2/Users",
        headers={CSRF_HEADER: _csrf(restarted_launch)},
        json={**body, "external_id": f"bad-{suffix}", "group_id": group_id},
    )
    assert bad.status_code == 422
    assert group_id not in bad.text

    # Unpersisted deployment refuses loudly rather than silently accepting writes.
    no_db = _make_app(clock)
    no_db_launch, _ = _launch(no_db, admin_payload)
    assert no_db_launch.status_code == 200
    refused = no_db.post(
        "/api/enterprise/v1/scim/v2/Users",
        headers={CSRF_HEADER: _csrf(no_db_launch)},
        json={**body, "external_id": f"refused-{suffix}"},
    )
    assert refused.status_code == 503
    assert refused.json()["code"] == "SCIM_NOT_CONFIGURED"


def test_service_identity_grant_persists_hash_only(pg_db: Any) -> None:
    clock = _clock()
    group_id, school_id = _new_ids("svc")
    _seed_tenant(pg_db, group_id, school_id)
    app = _make_app(clock, MSOE_DATABASE_URL=pg_db.dsn)
    runtime = app.app.state.auth
    owner = ActorContext(
        actor_id="syn-actor-svc-owner",
        actor_type="staff",
        role_ids=("attendance_officer", "teacher"),
        group_id=group_id,
        school_id=school_id,
        scopes=(f"school:{school_id}", "section:syn-sec-8b"),
        session_id="syn-session-svc-owner",
    )
    issued = runtime.issue_service_token(
        owner=owner,
        service_id=f"syn-service-{uuid.uuid4().hex[:6]}",
        role_ids=("attendance_officer",),
        scopes=(f"school:{school_id}",),
        expires_at=AS_OF + timedelta(days=30),
    )
    token_hash = hashlib.sha256(issued.token.encode("utf-8")).hexdigest()
    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            row = cur.execute(
                "SELECT service_id, owner_actor_id, scopes, role_ids, token_hash, revoked_at "
                "FROM ent_service_identity WHERE service_id=%s",
                (issued.grant.service.actor_id,),
            ).fetchone()
    assert row is not None
    assert row[0] == issued.grant.service.actor_id
    assert row[1] == owner.actor_id
    assert row[2] == [f"school:{school_id}"]
    assert row[3] == ["attendance_officer"]
    assert row[4] == token_hash
    assert row[4] != issued.token
    assert issued.token not in str(row)
    assert row[5] is None

    response = app.get(
        "/api/enterprise/v1/auth/whoami",
        headers={"Authorization": f"Bearer {issued.token}"},
    )
    assert response.status_code == 200
    assert response.json()["actor_type"] == "service"
    assert issued.token not in response.text

    runtime.revoke_service_token(
        issued.token, owner=owner, now=AS_OF + timedelta(hours=1)
    )
    with psycopg.connect(pg_db.dsn) as conn:
        with tenant_cursor(conn, group_id, school_id) as cur:
            revoked = cur.execute(
                "SELECT revoked_at FROM ent_service_identity WHERE service_id=%s",
                (issued.grant.service.actor_id,),
            ).fetchone()
    assert revoked is not None and revoked[0] is not None
    denied = app.get(
        "/api/enterprise/v1/auth/whoami",
        headers={"Authorization": f"Bearer {issued.token}"},
    )
    assert denied.status_code == 401
    events = _audit_events(pg_db, group_id, school_id, "auth.service_denied")
    assert events
    assert issued.token not in str(events)
    assert SYN_SECRET not in str(events)
