"""Outlook draft fail-closed seam (PROD-READINESS-PLAN §2 I2).

Recon verdict pinned here: there is no draft-capable Outlook path in the
codebase — ``composio_mcp`` is Gmail-only (``DEFAULT_TOOLKIT="gmail"``,
``GMAIL_SEND_EMAIL``), ``alan/connectors`` registers only gmail/whatsapp/
calendar (``m365`` documented unimplemented), and ``mail_transport`` knows
only the host and composio-Gmail providers. So the endpoint must fail
closed: ``family:approve`` in the handler, school/person from the session,
a typed plain-English 503, an audit row with no body/PII, and it must
create nothing and send nothing. When a real Outlook toolkit lands, this
seam is where a scrubbed draft call replaces the refusal.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET",
                      "rbac-test-session-secret-0123456789")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET",
                      "rbac-test-session-secret-0123456789")

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
from alan import connector_api, tool_manifest

PATH = "/api/v1/plugin/connectors/outlook/draft"
SCHOOL = "test-school-1"
PERSON = "P-approver-1"


@pytest.fixture()
def audit_rows(monkeypatch):
    rows: list[dict] = []

    def record(event_type, action, outcome, actor="unknown",
               school_id="default", detail=None):
        rows.append({
            "event_type": event_type, "action": action, "outcome": outcome,
            "actor": actor, "school_id": school_id, "detail": detail or {},
        })
        return True

    monkeypatch.setattr(audit_log, "record", record)
    return rows


@pytest.fixture()
def client(audit_rows):
    app = FastAPI()
    app.include_router(connector_api.build_router())

    @app.middleware("http")
    async def _session(request: Request, call_next):
        request.state.school_id = request.headers.get("x-test-school", "")
        request.state.person_id = request.headers.get("x-test-person", "")
        raw_scopes = request.headers.get("x-test-scopes", "")
        request.state.scopes = [s for s in raw_scopes.split(",") if s]
        request.state.permissions = []
        return await call_next(request)

    return TestClient(app, raise_server_exceptions=False)


def _headers(scopes: str = "family:approve", school: str = SCHOOL,
             person: str = PERSON) -> dict[str, str]:
    return {
        "x-test-school": school,
        "x-test-person": person,
        "x-test-scopes": scopes,
        "content-type": "application/json",
    }


def _payload(**overrides) -> dict:
    body = {
        "to": ["parent@example.test"],
        "subject": "Trip update for Private Student",
        "body": "Hello, call +971501234567 about Private Student "
                "or parent.private@example.test.",
    }
    body.update(overrides)
    return body


def test_not_connected_is_typed_503_and_audited(client, audit_rows) -> None:
    response = client.post(PATH, json=_payload(), headers=_headers())

    assert response.status_code == 503, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "OUTLOOK_NOT_CONNECTED"
    assert "Outlook is not connected" in detail["message"]
    assert "nothing was sent" in detail["message"].lower()
    refusal = detail["refusal"]
    assert refusal["title"] and refusal["reason"] and refusal["try_next"]
    # Nothing created, nothing sent: a fail-closed seam claims no draft id.
    assert "draft_id" not in response.text
    # No body content or recipient address echoed back or audited.
    assert "parent.private@example.test" not in response.text
    assert "+971501234567" not in response.text

    rows = [r for r in audit_rows if r["action"] == "connector.outlook.draft"]
    assert len(rows) == 1
    assert rows[0]["outcome"] == "not_connected"
    assert rows[0]["actor"] == PERSON
    assert rows[0]["school_id"] == SCHOOL
    blob = json.dumps(rows[0])
    assert "parent.private@example.test" not in blob
    assert "+971501234567" not in blob
    assert "Trip update" not in blob


def test_missing_family_approve_scope_is_403_and_audited(client, audit_rows) -> None:
    response = client.post(
        PATH, json=_payload(), headers=_headers(scopes="family:read,family:propose"),
    )

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"]
    assert "Outlook" in detail["message"]
    denied = [r for r in audit_rows if r["outcome"] == "permission_denied"]
    assert denied and denied[0]["detail"]["required"] == "family:approve"
    assert not [r for r in audit_rows if r["action"] == "connector.outlook.draft"]


def test_unauthenticated_is_401(client) -> None:
    response = client.post(
        PATH, json=_payload(),
        headers={"x-test-scopes": "family:approve", "content-type": "application/json"},
    )
    assert response.status_code == 401, response.text


def test_invalid_input_is_typed_422_under_outlook_action(client, audit_rows) -> None:
    bad = client.post(PATH, json=_payload(to=["not-an-email"]), headers=_headers())

    assert bad.status_code == 422, bad.text
    detail = bad.json()["detail"]
    assert detail["code"] == "OUTLOOK_DRAFT_INVALID"
    assert detail["refusal"]["try_next"]
    rows = [r for r in audit_rows if r["action"] == "connector.outlook.draft"]
    assert rows and rows[0]["outcome"] == "invalid_input"


def test_body_cannot_select_another_school(client, audit_rows) -> None:
    response = client.post(
        PATH, json=_payload(school_id="other-school"), headers=_headers(),
    )

    assert response.status_code == 403, response.text
    assert not [r for r in audit_rows
                if r["action"] == "connector.outlook.draft"
                and r["outcome"] == "not_connected"]


def test_manifest_registers_propose_draft_only_never_send() -> None:
    contract = tool_manifest.tool("connector.outlook.draft")
    assert contract.effect == "propose"
    assert contract.effect != "write"
    assert not contract.implemented  # no Outlook toolkit exists yet
    assert "draft" in contract.summary.lower()
    marked = f"{contract.summary} {contract.notes}".lower()
    assert "never send" in marked
    assert "not connected" in marked
    assert tool_manifest.validate_manifest() == []
    assert "connector.outlook.send" not in tool_manifest.TOOL_NAMES


# ---------------------------------------------------------------------------
# Route gate (main.py _required_permission): the Outlook draft path is
# family:approve, NOT the broader connector-admin prefix gate. Signed
# sessions against the real app; only the audit edge is faked.
# ---------------------------------------------------------------------------

@pytest.fixture()
def main_client(audit_rows):
    import main as main_module
    import security

    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    return TestClient(main_module.app, raise_server_exceptions=False), main_module


def test_route_gate_rule_mapping() -> None:
    import main as main_module

    assert main_module._required_permission(PATH) == "family.approve"
    # Broader connectors prefix is a per-person content read (chat).
    assert main_module._required_permission(
        "/api/v1/plugin/connectors/outlook/connect") == "chat"
    assert not main_module._permission_satisfied(
        "chat", "service", ["chat"], ["connector:propose"],
        path="/api/v1/plugin/connectors")
    assert main_module._SCOPE_BY_RULE["family.approve"] == "family:approve"
    assert main_module._LEGACY_FALLBACK_RULE["family.approve"] == "approvals"
    assert main_module._permission_satisfied(
        "family.approve", "principal", ["approvals"], None)
    assert not main_module._permission_satisfied(
        "family.approve", "teacher", ["chat"], None)


@pytest.mark.parametrize("role", ["front_office", "principal"])
def test_route_gate_allows_family_approve_roles(main_client, audit_rows, role) -> None:
    from rbac_test_support import session_headers

    client, _main = main_client
    person = f"P-{role}-outlook-gate"
    response = client.post(
        PATH, json=_payload(),
        headers=session_headers(role, SCHOOL, person_id=person))

    # Reached the handler (typed 503), not stopped at the gate (403).
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "OUTLOOK_NOT_CONNECTED"
    assert not [r for r in audit_rows if r["outcome"] == "forbidden_permission"]
    rows = [r for r in audit_rows if r["action"] == "connector.outlook.draft"]
    assert len(rows) == 1 and rows[0]["outcome"] == "not_connected"
    assert rows[0]["actor"] == person and rows[0]["school_id"] == SCHOOL


def test_route_gate_denies_teacher_naming_family_approve(
        main_client, audit_rows) -> None:
    from rbac_test_support import session_headers

    client, _main = main_client
    response = client.post(
        PATH, json=_payload(),
        headers=session_headers("teacher", SCHOOL, person_id="P-teacher-gate"))

    assert response.status_code == 403, response.text
    assert "family:approve" in response.text
    assert any(r["outcome"] == "forbidden_permission" for r in audit_rows)
    assert not [r for r in audit_rows if r["action"] == "connector.outlook.draft"]


def test_route_gate_denies_service_api_key(main_client, audit_rows, monkeypatch) -> None:
    client, main_module = main_client
    monkeypatch.setattr(main_module, "API_KEYS", {SCHOOL: "outlook-gate-test-key"})

    response = client.post(
        PATH, json=_payload(), headers={"X-API-Key": "outlook-gate-test-key"})

    assert response.status_code == 403, response.text
    assert "family:approve" in response.text
    assert any(r["outcome"] == "forbidden_permission" for r in audit_rows)
    assert not [r for r in audit_rows if r["action"] == "connector.outlook.draft"]
