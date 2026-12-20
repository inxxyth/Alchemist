"""Connector status surface: honest, env-derived configured systems.

No network, no secrets printed: the route reports only whether credentials or
endpoints are configured plus live event-worker/outbox handler metadata.
"""
from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.api import create_app
from app.config import load_settings
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF

SYN_SECRET = "phase6-connector-status-synthetic-session-secret-0123456789"
SYN_GOOGLE_TOKEN = "synthetic-google-token-for-status-test"


def _app() -> Any:
    clock = Clock(AS_OF)
    return create_app(
        load_settings(
            {
                "MSOE_APP_ENV": "test",
                "MSOE_AUTH_MODE": "host_launch",
                "MSOE_SESSION_SECRET": SYN_SECRET,
                "MSOE_HOST_EMBED_ORIGINS": "https://sis.example.invalid",
                "MSOE_FEATURE_FLAGS": "enterprise.today.v1,enterprise.ask_work.v1",
            }
        ),
        auth_clock=clock,
    )


def _launch(client: TestClient, *, roles: list[str]) -> None:
    raw = client.app.state.auth.verifier.sign(
        {
            "provider": "host-embed",
            "subject_id": "syn-subject-status",
            "actor_id": "syn-actor-status",
            "group_id": "syn-group-status-001",
            "school_id": "syn-school-status-alpha",
            "role_ids": roles,
            "scopes": ["school:syn-school-status-alpha"],
            "mfa_verified": True,
            "locale": "en",
            "timezone": "Asia/Dubai",
        }
    )
    response = client.post("/api/enterprise/v1/auth/launch", json={"assertion": raw})
    assert response.status_code == 200, response.text


def test_admin_connectors_reports_configured_systems_without_secrets(
    monkeypatch,
) -> None:
    monkeypatch.setenv("MSOE_GMAIL_ACCESS_TOKEN", SYN_GOOGLE_TOKEN)
    monkeypatch.setenv("MSOE_CONNECTOR_GOOGLE_TOKEN", SYN_GOOGLE_TOKEN)
    monkeypatch.setenv("MSOE_POLICY_MCP_URL", "http://127.0.0.1:8091")
    monkeypatch.delenv("MSOE_DATABASE_URL", raising=False)

    client = TestClient(_app())
    _launch(client, roles=["principal", "it_admin"])
    response = client.get("/api/enterprise/v1/admin/connectors")
    assert response.status_code == 200, response.text
    assert SYN_GOOGLE_TOKEN not in response.text
    body = response.json()
    connectors = {item["connector_id"]: item for item in body["connectors"]}
    assert connectors["gmail"]["status"] == "configured"
    assert connectors["google_classroom"]["status"] == "configured"
    assert connectors["school_erp"]["status"] == "configured"
    assert connectors["policy_mcp"]["status"] == "configured"
    assert connectors["database"]["status"] == "not_configured"
    for item in body["connectors"]:
        assert "credential_value" not in item
    assert {
        "parent_circular",
        "attendance_letter",
        "fee_reminder",
        "staff_email",
        "classroom_post",
    }.issubset(set(body["outbox_handlers"]))
    worker = body["event_worker"]
    assert worker["running"] is False
    assert worker["event_count"] == 0
    assert worker["sources"] == []
    durable = body["durable_worker"]
    assert durable["running"] is False
    assert durable["ticks"] == 0
    assert durable["job_types"] == []


def test_admin_connectors_denies_non_admin_roles(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_GMAIL_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MSOE_CONNECTOR_GOOGLE_TOKEN", raising=False)
    monkeypatch.delenv("MSOE_POLICY_MCP_URL", raising=False)
    client = TestClient(_app())
    _launch(client, roles=["teacher"])
    response = client.get("/api/enterprise/v1/admin/connectors")
    assert response.status_code == 403, response.text
