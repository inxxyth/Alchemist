"""Integration wiring checks for P5.7 observability and P5.8 security installers."""
from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.api import create_app
from app.config import load_settings
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF

SYN_SECRET = "phase5-wiring-synthetic-session-secret-0123456789"


def _app() -> Any:
    clock = Clock(AS_OF)
    app = create_app(
        load_settings(
            {
                "MSOE_APP_ENV": "test",
                "MSOE_AUTH_MODE": "host_launch",
                "MSOE_SESSION_SECRET": SYN_SECRET,
                "MSOE_HOST_EMBED_ORIGINS": "https://sis.example.invalid",
            }
        ),
        auth_clock=clock,
    )
    return app


def _launch(client: TestClient) -> None:
    app = client.app
    raw = app.state.auth.verifier.sign(
        {
            "provider": "host-embed",
            "subject_id": "syn-subject-wiring-admin",
            "actor_id": "syn-actor-wiring-admin",
            "group_id": "syn-group-wiring-001",
            "school_id": "syn-school-wiring-alpha",
            "role_ids": ["principal"],
            "scopes": ["school:syn-school-wiring-alpha"],
            "mfa_verified": True,
            "locale": "en",
            "timezone": "Asia/Dubai",
        }
    )
    response = client.post("/api/enterprise/v1/auth/launch", json={"assertion": raw})
    assert response.status_code == 200, response.text


def test_observability_router_and_security_middleware_are_wired() -> None:
    app = _app()
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    csp_values = health.headers.get_list("content-security-policy")
    assert len(csp_values) == 1
    assert "frame-ancestors 'self' https://sis.example.invalid" in csp_values[0]
    assert "x-frame-options" not in health.headers

    anonymous = client.get("/api/enterprise/v1/observability/metrics")
    assert anonymous.status_code == 401
    assert anonymous.json()["code"] == "AUTH_REQUIRED"

    _launch(client)
    metrics = client.get("/api/enterprise/v1/observability/metrics")
    assert metrics.status_code == 200, metrics.text
    body = metrics.json()
    assert body["tenant"] == {
        "group_id": "syn-group-wiring-001",
        "school_id": "syn-school-wiring-alpha",
    }
    assert "metrics" in body and "sla" in body and "support_metrics" in body

    support = client.get("/api/enterprise/v1/observability/support")
    assert support.status_code == 200
    assert "support_metrics" in support.json()

    # Unknown observability path still requires auth; no legacy public bypass.
    unknown = client.get("/api/enterprise/v1/observability/does-not-exist")
    assert unknown.status_code == 404
