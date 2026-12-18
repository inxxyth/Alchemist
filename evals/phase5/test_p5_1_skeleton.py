"""Phase 5 P5.1 production stack, config and API skeleton tests.

Synthetic values only; no network, no real secrets or PII.
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.requests import Request

from agent_core.refusal import Refusal, refuse
from app.api import create_app
from app.config import ENV_NAMES, ConfigError, load_settings
from app.errors import ApiError
from app.middleware import FixedWindowRateLimiter


SYN_SECRET = "synthetic-session-secret-0123456789abcdef"
SYN_DB_URL = "postgresql://syn_user:syn_pass@127.0.0.1:5432/syn_school"
SYN_TEST_DB_URL = "postgresql://syn_user:syn_pass@127.0.0.1:5432/syn_test"


class ValidationPayload(BaseModel):
    count: int


def _prod_env(**overrides: str) -> dict[str, str]:
    env = {
        "MSOE_APP_ENV": "production",
        "MSOE_AUTH_MODE": "oidc",
        "MSOE_DATABASE_URL": SYN_DB_URL,
        "MSOE_SESSION_SECRET": SYN_SECRET,
    }
    env.update(overrides)
    return env


def test_env_names_match_approved_contract() -> None:
    assert ENV_NAMES == (
        "MSOE_APP_ENV",
        "MSOE_DATABASE_URL",
        "MSOE_TEST_DATABASE_URL",
        "MSOE_SESSION_SECRET",
        "MSOE_AUTH_MODE",
        "MSOE_BIND_HOST",
        "MSOE_BIND_PORT",
        "MSOE_CORS_ORIGINS",
        "MSOE_HOST_EMBED_ORIGINS",
        "MSOE_FEATURE_FLAGS",
    )


def test_defaults_are_safe_and_local() -> None:
    settings = load_settings({})
    assert settings.app_env == "development"
    assert settings.auth_mode == "local_synthetic"
    assert settings.bind_host == "127.0.0.1"
    assert settings.bind_port == 8000
    assert settings.database_url is None
    assert settings.test_database_url is None
    assert settings.session_secret is None
    assert settings.cors_origins == ()
    assert settings.host_embed_origins == ()
    assert settings.feature_flags == frozenset()
    assert settings.llm_external_off is False
    assert settings.is_production is False


def test_secrets_are_redacted_from_repr_and_public_dict() -> None:
    settings = load_settings(_prod_env())
    rendered = f"{settings!r} {settings} {settings.to_public_dict()!r}"
    assert SYN_SECRET not in rendered
    assert SYN_DB_URL not in rendered
    assert "syn_pass" not in rendered
    public = settings.to_public_dict()
    assert public["app_env"] == "production"
    assert public["auth_mode"] == "oidc"
    assert public["database_configured"] is True
    assert "session_secret" not in public
    assert "database_url" not in public


@pytest.mark.parametrize(
    "env,missing_name",
    [
        (
            {"MSOE_APP_ENV": "production", "MSOE_AUTH_MODE": "oidc"},
            "MSOE_DATABASE_URL",
        ),
        (
            {"MSOE_APP_ENV": "production", "MSOE_AUTH_MODE": "oidc", "MSOE_DATABASE_URL": SYN_DB_URL},
            "MSOE_SESSION_SECRET",
        ),
        (
            {"MSOE_APP_ENV": "production", "MSOE_DATABASE_URL": SYN_DB_URL, "MSOE_SESSION_SECRET": SYN_SECRET},
            "MSOE_AUTH_MODE",
        ),
    ],
)
def test_production_requires_database_secret_and_auth_mode(env: dict[str, str], missing_name: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load_settings(env)
    message = str(caught.value)
    assert missing_name in message
    assert SYN_SECRET not in message
    assert SYN_DB_URL not in message


def test_production_rejects_local_synthetic_auth_and_short_secret() -> None:
    with pytest.raises(ConfigError, match="MSOE_AUTH_MODE"):
        load_settings(_prod_env(MSOE_AUTH_MODE="local_synthetic"))
    with pytest.raises(ConfigError, match="MSOE_SESSION_SECRET"):
        load_settings(_prod_env(MSOE_SESSION_SECRET="too-short"))


@pytest.mark.parametrize(
    "name,value",
    [
        ("MSOE_APP_ENV", "prod-env"),
        ("MSOE_BIND_PORT", "abc"),
        ("MSOE_BIND_PORT", "0"),
        ("MSOE_BIND_PORT", "70000"),
        ("MSOE_AUTH_MODE", "magic"),
        ("MSOE_CORS_ORIGINS", "*"),
        ("MSOE_CORS_ORIGINS", "https://sis.example.invalid/path"),
        ("MSOE_HOST_EMBED_ORIGINS", "javascript:alert(1)"),
        ("MSOE_FEATURE_FLAGS", "enterprise.unknown.v9"),
        ("MSOE_DATABASE_URL", "mysql://syn_user:leak-me@127.0.0.1/syn"),
        ("MSOE_TEST_DATABASE_URL", "not-a-url"),
    ],
)
def test_invalid_config_fails_closed_without_leaking_values(name: str, value: str) -> None:
    env = {"MSOE_APP_ENV": "test", name: value}
    with pytest.raises(ConfigError) as caught:
        load_settings(env)
    message = str(caught.value)
    assert name in message
    assert value not in message
    assert "leak-me" not in message


def test_production_requires_https_origins() -> None:
    with pytest.raises(ConfigError, match="MSOE_CORS_ORIGINS"):
        load_settings(_prod_env(MSOE_CORS_ORIGINS="http://sis.example.invalid"))
    with pytest.raises(ConfigError, match="MSOE_HOST_EMBED_ORIGINS"):
        load_settings(_prod_env(MSOE_HOST_EMBED_ORIGINS="http://sis.example.invalid"))


def test_valid_origins_flags_and_offline_switch_parse() -> None:
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_CORS_ORIGINS": "https://sis.example.invalid, https://portal.example.invalid",
            "MSOE_HOST_EMBED_ORIGINS": "https://sis.example.invalid",
            "MSOE_FEATURE_FLAGS": "enterprise.today.v1,enterprise.skills.v1,enterprise.today.v1",
            "MSOE_LLM_EXTERNAL": "off",
            "MSOE_TEST_DATABASE_URL": SYN_TEST_DB_URL,
        }
    )
    assert settings.cors_origins == (
        "https://sis.example.invalid",
        "https://portal.example.invalid",
    )
    assert settings.host_embed_origins == ("https://sis.example.invalid",)
    assert settings.feature_flags == frozenset({"enterprise.today.v1", "enterprise.skills.v1"})
    assert settings.llm_external_off is True
    assert settings.test_database_url == SYN_TEST_DB_URL
    assert SYN_TEST_DB_URL not in repr(settings)


def test_health_ready_and_v1_router_report_safe_status() -> None:
    client = TestClient(create_app(load_settings({"MSOE_APP_ENV": "test"})))
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["service"] == "alan-enterprise"
    assert body["api_version"] == "v1"
    assert body["environment"] == "test"
    assert body["auth_mode"] == "local_synthetic"
    assert body["llm_external"] == "on"
    assert body["backends"]["database"] == "not_configured"
    assert body["feature_flags"] == {
        "enterprise.today.v1": False,
        "enterprise.ask_work.v1": False,
        "enterprise.investigation_canvas.v1": False,
        "enterprise.skills.v1": False,
    }
    assert "MSOE_" not in health.text
    assert "postgresql://" not in health.text

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["checks"]["config"] == "ok"
    assert ready.json()["checks"]["database"] == "not_configured"

    meta = client.get("/api/enterprise/v1/meta")
    assert meta.status_code == 200
    assert meta.json()["api_version"] == "v1"
    assert meta.json()["feature_flags"]["enterprise.today.v1"] is False


def test_health_reports_enabled_flags_offline_mode_and_configured_database() -> None:
    client = TestClient(
        create_app(
            load_settings(
                _prod_env(
                    MSOE_FEATURE_FLAGS="enterprise.today.v1",
                    MSOE_LLM_EXTERNAL="off",
                )
            )
        )
    )
    body = client.get("/health").json()
    assert body["environment"] == "production"
    assert body["auth_mode"] == "oidc"
    assert body["llm_external"] == "off"
    assert body["backends"]["database"] == "configured"
    assert body["feature_flags"]["enterprise.today.v1"] is True
    assert body["feature_flags"]["enterprise.skills.v1"] is False
    meta = client.get("/api/enterprise/v1/meta").json()
    assert meta["feature_flags"] == body["feature_flags"]
    assert SYN_SECRET not in str(body) + str(meta)
    assert SYN_DB_URL not in str(body) + str(meta)


def test_request_id_and_security_headers() -> None:
    client = TestClient(create_app(load_settings({"MSOE_APP_ENV": "test"})))
    response = client.get("/health")
    assert response.headers["x-request-id"].startswith("req_")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "x-frame-options" not in response.headers

    supplied = client.get("/health", headers={"X-Request-ID": "trace.safe-123"})
    assert supplied.headers["x-request-id"] == "trace.safe-123"

    rejected = client.get("/health", headers={"X-Request-ID": "bad value\nheader"})
    assert rejected.headers["x-request-id"] != "bad value\nheader"
    assert rejected.headers["x-request-id"].startswith("req_")


def test_cors_and_host_embed_headers_are_closed_by_default_and_scoped_when_set() -> None:
    closed = TestClient(create_app(load_settings({"MSOE_APP_ENV": "test"})))
    assert "access-control-allow-origin" not in closed.get(
        "/health", headers={"Origin": "https://sis.example.invalid"}
    ).headers

    client = TestClient(
        create_app(
            load_settings(
                {
                    "MSOE_APP_ENV": "test",
                    "MSOE_CORS_ORIGINS": "https://sis.example.invalid",
                    "MSOE_HOST_EMBED_ORIGINS": "https://sis.example.invalid",
                }
            )
        )
    )
    allowed = client.get("/health", headers={"Origin": "https://sis.example.invalid"})
    assert allowed.headers["access-control-allow-origin"] == "https://sis.example.invalid"
    csp = allowed.headers["content-security-policy"]
    assert "frame-ancestors 'self' https://sis.example.invalid" in csp
    assert "x-frame-options" not in allowed.headers

    denied = client.get("/health", headers={"Origin": "https://evil.example.invalid"})
    assert denied.headers.get("access-control-allow-origin") != "https://evil.example.invalid"


def test_error_and_refusal_envelopes_are_plain_language_and_do_not_echo_input() -> None:
    app = create_app(load_settings({"MSOE_APP_ENV": "test"}))

    @app.post("/_test/validate")
    def _validate(payload: ValidationPayload) -> dict[str, int]:
        return {"count": payload.count}

    @app.get("/_test/refuse")
    def _refuse() -> dict[str, str]:
        raise Refusal(
            refuse(
                "NO_EVIDENCE",
                missing=["attendance freshness"],
                next_steps=["Sync the attendance source"],
            )
        )

    @app.get("/_test/api-error")
    def _api_error() -> dict[str, str]:
        raise ApiError("CONFLICT", "That record changed since you opened it.", status_code=409)

    @app.get("/_test/crash")
    def _crash(request: Request) -> dict[str, str]:
        raise RuntimeError(f"do-not-leak {SYN_SECRET}")

    client = TestClient(app, raise_server_exceptions=False)

    not_found = client.get("/no-such-route")
    assert not_found.status_code == 404
    body = not_found.json()
    assert body["status"] == "error"
    assert body["code"] == "NOT_FOUND"
    assert body["message"] == "The requested resource was not found."
    assert body["request_id"] == not_found.headers["x-request-id"]

    invalid = client.post("/_test/validate", json={"count": "secret-input-value"})
    assert invalid.status_code == 422
    invalid_body = invalid.json()
    assert invalid_body["status"] == "error"
    assert invalid_body["code"] == "INVALID_REQUEST"
    assert "secret-input-value" not in invalid.text
    assert invalid_body["details"] == [{"field": "body.count", "issue": "missing or invalid"}]

    conflict = client.get("/_test/api-error")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CONFLICT"
    assert conflict.json()["message"] == "That record changed since you opened it."

    refused = client.get("/_test/refuse")
    assert refused.status_code == 422
    refused_body = refused.json()
    assert refused_body["status"] == "refused"
    assert refused_body["code"] == "NO_EVIDENCE"
    assert refused_body["message"].startswith("I can't answer that yet")
    assert "attendance freshness" in refused_body["missing"]
    assert "Sync the attendance source" in refused_body["next_steps"]
    assert refused_body["request_id"] == refused.headers["x-request-id"]

    crashed = client.get("/_test/crash")
    assert crashed.status_code == 500
    assert crashed.json() == {
        "status": "error",
        "code": "INTERNAL_ERROR",
        "message": "The service could not complete the request. Retry or contact support with the request ID.",
        "request_id": crashed.headers["x-request-id"],
    }
    assert "do-not-leak" not in crashed.text
    assert SYN_SECRET not in crashed.text


def test_rate_limit_hook_limits_api_routes_and_exempts_health() -> None:
    limiter = FixedWindowRateLimiter(limit=2, window_seconds=60, clock=lambda: 0.0)
    client = TestClient(
        create_app(load_settings({"MSOE_APP_ENV": "test"}), rate_limiter=limiter)
    )
    assert client.get("/api/enterprise/v1/meta").status_code == 200
    assert client.get("/api/enterprise/v1/meta").status_code == 200
    limited = client.get("/api/enterprise/v1/meta")
    assert limited.status_code == 429
    body = limited.json()
    assert body["status"] == "error"
    assert body["code"] == "RATE_LIMITED"
    assert body["message"] == "Too many requests. Wait a moment and try again."
    assert limited.headers["retry-after"] == "60"
    assert limited.headers["x-request-id"].startswith("req_")
    assert client.get("/health").status_code == 200


def test_invalid_process_env_fails_before_app_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MSOE_APP_ENV", "production")
    monkeypatch.setenv("MSOE_AUTH_MODE", "oidc")
    monkeypatch.delenv("MSOE_DATABASE_URL", raising=False)
    monkeypatch.delenv("MSOE_SESSION_SECRET", raising=False)
    with pytest.raises(ConfigError, match="MSOE_DATABASE_URL"):
        create_app()
