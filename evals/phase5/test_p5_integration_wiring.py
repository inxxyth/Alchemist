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
                "MSOE_FEATURE_FLAGS": (
                    "enterprise.today.v1,enterprise.ask_work.v1,"
                    "enterprise.investigation_canvas.v1,enterprise.skills.v1"
                ),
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
            "role_ids": ["principal", "it_admin"],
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


def test_p5_6_routers_are_mounted_behind_auth_and_csrf() -> None:
    app = _app()
    client = TestClient(app)

    for path in (
        "/api/enterprise/v1/today",
        "/api/enterprise/v1/approvals",
        "/api/enterprise/v1/threads",
        "/api/enterprise/v1/proactive/signals",
        "/api/enterprise/v1/admin/access-matrix",
        "/api/enterprise/v1/gcc/regions",
        "/api/enterprise/v1/skills",
    ):
        response = client.get(path)
        assert response.status_code == 401, path

    _launch(client)
    today = client.get("/api/enterprise/v1/today")
    assert today.status_code == 200, today.text
    approvals = client.get("/api/enterprise/v1/approvals")
    assert approvals.status_code == 200 and approvals.json()["approvals"] == []
    threads = client.get("/api/enterprise/v1/threads")
    assert threads.status_code == 200 and threads.json()["threads"] == []
    signals = client.get("/api/enterprise/v1/proactive/signals")
    assert signals.status_code == 200 and signals.json()["empty"] is True
    matrix = client.get("/api/enterprise/v1/admin/access-matrix")
    assert matrix.status_code == 200 and "access_matrix" in matrix.json()
    regions = client.get("/api/enterprise/v1/gcc/regions")
    assert regions.status_code == 200 and regions.json()["regions"]
    skills = client.get("/api/enterprise/v1/skills")
    assert skills.status_code == 200 and "skills" in skills.json()

    # Cookie mutation requires CSRF; with the cookie token it reaches the router
    # and returns the honest policy-unavailable refusal (no invented clause).
    no_csrf = client.post("/api/enterprise/v1/policy/lookup", json={"query": "attendance"})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["code"] == "CSRF_FAILED"
    csrf = client.cookies.get("alan_csrf")
    assert csrf
    lookup = client.post(
        "/api/enterprise/v1/policy/lookup",
        json={"query": "attendance"},
        headers={"X-CSRF-Token": csrf},
    )
    assert lookup.status_code == 422
    body = lookup.json()
    assert body["status"] == "refused"
    assert body["code"] == "POLICY_MCP_UNAVAILABLE"
    assert "I can't" in body["message"]


def test_health_reports_policy_backend_from_environment(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_POLICY_MCP_URL", raising=False)
    app = _app()
    client = TestClient(app)
    offline = client.get("/health").json()
    assert offline["backends"]["policy"] == "not_configured"

    monkeypatch.setenv("MSOE_POLICY_MCP_URL", "http://127.0.0.1:8091")
    configured = client.get("/health").json()
    assert configured["backends"]["policy"] == "configured"
