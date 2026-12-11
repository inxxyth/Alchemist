"""Gmail draft-only dispatch (PROD-READINESS-PLAN §2 I2).

Hermetic: a fake connector stands in for Composio, audit rows are captured in
memory, and session state is injected by a test-local middleware. The pinned
properties: draft creation needs the ``family:approve`` scope, the caller's
school/person come from the session only, subject/body pass the staging PII
scrub, a draft is created and **never sent**, and every refusal is typed
plain English (Rule 10) with an audit row.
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
import pii_guard
from alan import connector_api, connectors, tool_manifest

PATH = "/api/v1/plugin/connectors/gmail/draft"
SCHOOL = "test-school-1"
PERSON = "P-approver-1"


class FakeGmailConnector:
    """Records draft calls; a send call is a test failure, loudly."""

    provider = "composio"

    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.draft_calls: list[dict] = []
        self.send_calls: list[dict] = []

    def draft(self, school_id, draft, *, person_id=None):
        self.draft_calls.append({
            "school_id": school_id,
            "person_id": person_id,
            "to": tuple(draft.to),
            "subject": draft.subject,
            "body": draft.body,
        })
        if self.fail:
            raise connectors.ConnectorError(
                "provider exploded while handling parent.private@example.test"
            )
        return connectors.ConnectorDraftResult(
            connector="gmail", school_id=school_id, draft_id="draft-fake-123",
        )

    def send(self, school_id, payload, *, approval_id=""):
        self.send_calls.append({"school_id": school_id, "payload": dict(payload)})
        raise AssertionError("draft endpoint must never call send()")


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
    # Deterministic roster for the staging scrub: no DB lookup in tests.
    monkeypatch.setattr(
        pii_guard, "load_known_student_names", lambda school_id: {"Private Student"},
    )
    return rows


@pytest.fixture()
def make_client(audit_rows, monkeypatch):
    def _make(fake: FakeGmailConnector) -> TestClient:
        monkeypatch.setattr(connector_api, "_gmail_draft_connector", lambda: fake)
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

    return _make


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


def test_happy_path_creates_scrubbed_draft_and_audits(make_client, audit_rows) -> None:
    fake = FakeGmailConnector()
    client = make_client(fake)

    response = client.post(PATH, json=_payload(), headers=_headers())

    assert response.status_code == 201, response.text
    data = response.json()
    assert data["draft_id"] == "draft-fake-123"
    assert data["provider"] == "composio"
    assert data["draft_status"] == "DRAFT"
    assert fake.send_calls == []
    assert len(fake.draft_calls) == 1
    call = fake.draft_calls[0]
    # Tenant + actor come from the session, never the body.
    assert call["school_id"] == SCHOOL
    assert call["person_id"] == PERSON
    assert call["to"] == ("parent@example.test",)
    # Staging scrub applied to subject/body before the provider call.
    assert "+971501234567" not in call["body"]
    assert "[REDACTED_PHONE]" in call["body"]
    assert "parent.private@example.test" not in call["body"]
    assert "Private Student" not in call["body"]
    assert "Private Student" not in call["subject"]

    creates = [r for r in audit_rows if r["action"] == "connector.gmail.draft"]
    assert len(creates) == 1
    assert creates[0]["outcome"] == "OK"
    assert creates[0]["actor"] == PERSON
    assert creates[0]["school_id"] == SCHOOL
    blob = json.dumps(creates[0])
    # No body content or full recipient address in the audit detail.
    assert "parent.private@example.test" not in blob
    assert "+971501234567" not in blob
    assert "Trip update" not in blob


def test_missing_family_approve_scope_is_403_and_audited(make_client, audit_rows) -> None:
    fake = FakeGmailConnector()
    client = make_client(fake)

    response = client.post(
        PATH, json=_payload(), headers=_headers(scopes="family:read,family:propose"),
    )

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"]
    assert detail["message"]
    assert fake.draft_calls == []
    assert fake.send_calls == []
    denied = [r for r in audit_rows if r["outcome"] == "permission_denied"]
    assert denied and denied[0]["detail"]["required"] == "family:approve"


def test_unauthenticated_is_401(make_client) -> None:
    fake = FakeGmailConnector()
    client = make_client(fake)
    response = client.post(
        PATH, json=_payload(),
        headers={"x-test-scopes": "family:approve", "content-type": "application/json"},
    )
    assert response.status_code == 401, response.text
    assert fake.draft_calls == []


def test_invalid_input_is_typed_4xx(make_client, audit_rows) -> None:
    fake = FakeGmailConnector()
    client = make_client(fake)

    empty_to = client.post(PATH, json=_payload(to=[]), headers=_headers())
    assert empty_to.status_code == 422, empty_to.text

    bad_recipient = client.post(
        PATH, json=_payload(to=["not-an-email"]), headers=_headers(),
    )
    assert bad_recipient.status_code == 422, bad_recipient.text
    detail = bad_recipient.json()["detail"]
    assert detail["code"] == "GMAIL_DRAFT_INVALID"
    assert detail["message"]

    long_subject = client.post(
        PATH, json=_payload(subject="x" * 201), headers=_headers(),
    )
    assert long_subject.status_code == 422, long_subject.text

    assert fake.draft_calls == []
    assert fake.send_calls == []


def test_provider_failure_is_typed_refusal_and_nothing_sent(make_client, audit_rows) -> None:
    fake = FakeGmailConnector(fail=True)
    client = make_client(fake)

    response = client.post(PATH, json=_payload(), headers=_headers())

    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "GMAIL_DRAFT_PROVIDER_FAILED"
    refusal = detail["refusal"]
    assert refusal["title"] and refusal["reason"] and refusal["try_next"]
    # The provider's raw error (may carry PII) is never echoed to the caller.
    assert "parent.private@example.test" not in response.text
    assert fake.send_calls == []
    creates = [r for r in audit_rows if r["action"] == "connector.gmail.draft"]
    assert creates and all(r["outcome"] != "OK" for r in creates)


def test_body_cannot_select_another_school(make_client, audit_rows) -> None:
    fake = FakeGmailConnector()
    client = make_client(fake)

    response = client.post(
        PATH, json=_payload(school_id="other-school"), headers=_headers(),
    )

    assert response.status_code == 403, response.text
    assert fake.draft_calls == []


# ---------------------------------------------------------------------------
# Route gate (main.py _required_permission): the draft path is family:approve,
# NOT the broader connector:read prefix gate.  These run against the real app
# with signed sessions; only the connector and audit/DB edges are faked.
# ---------------------------------------------------------------------------

@pytest.fixture()
def main_client(audit_rows, monkeypatch):
    def _make(fake: FakeGmailConnector):
        monkeypatch.setattr(connector_api, "_gmail_draft_connector", lambda: fake)
        import main as main_module
        import security

        security.rate_limiter.reset()
        auth_gibbon.reset_replay_cache()
        return TestClient(main_module.app, raise_server_exceptions=False), main_module

    return _make


def test_route_gate_rule_mapping() -> None:
    import main as main_module

    assert main_module._required_permission(PATH) == "family.approve"
    # The broader connectors prefix is a per-person content read (chat) for
    # other connector routes; the service key stays blocked on it.
    assert main_module._required_permission(
        "/api/v1/plugin/connectors/gmail/connect") == "chat"
    assert not main_module._permission_satisfied(
        "chat", "service", ["chat"], ["connector:propose"],
        path="/api/v1/plugin/connectors/gmail/connect")
    assert main_module._SCOPE_BY_RULE["family.approve"] == "family:approve"
    assert main_module._LEGACY_FALLBACK_RULE["family.approve"] == "approvals"
    # Legacy fallback: no scopes at all -> flat approvals permission decides.
    assert main_module._permission_satisfied(
        "family.approve", "principal", ["approvals"], None)
    assert not main_module._permission_satisfied(
        "family.approve", "teacher", ["chat"], None)
    # Scopes present are authoritative: a legacy permission cannot substitute.
    assert not main_module._permission_satisfied(
        "family.approve", "teacher", ["approvals"], ["grading:read"])


@pytest.mark.parametrize("role", ["front_office", "principal"])
def test_route_gate_allows_family_approve_roles(main_client, role) -> None:
    from rbac_test_support import session_headers

    fake = FakeGmailConnector()
    client, _main = main_client(fake)
    person = f"P-{role}-gate"
    headers = session_headers(role, SCHOOL, person_id=person)

    response = client.post(PATH, json=_payload(), headers=headers)

    assert response.status_code == 201, response.text
    assert response.json()["draft_id"] == "draft-fake-123"
    assert fake.send_calls == []
    assert len(fake.draft_calls) == 1
    assert fake.draft_calls[0]["school_id"] == SCHOOL
    assert fake.draft_calls[0]["person_id"] == person


@pytest.mark.parametrize("role", ["teacher", "system_admin"])
def test_route_gate_denies_roles_without_family_approve(
        main_client, audit_rows, role) -> None:
    from rbac_test_support import session_headers

    fake = FakeGmailConnector()
    client, _main = main_client(fake)
    headers = session_headers(role, SCHOOL, person_id=f"P-{role}-gate")

    response = client.post(PATH, json=_payload(), headers=headers)

    assert response.status_code == 403, response.text
    # The gate refusal names the required scope via _SCOPE_BY_RULE formatting.
    assert "family:approve" in response.text
    assert fake.draft_calls == []
    assert fake.send_calls == []
    # Stopped at the route gate, not merely by the handler check.
    assert any(r["outcome"] == "forbidden_permission" for r in audit_rows)


def test_route_gate_denies_service_api_key(main_client, audit_rows, monkeypatch) -> None:
    fake = FakeGmailConnector()
    client, main_module = main_client(fake)
    monkeypatch.setattr(main_module, "API_KEYS", {SCHOOL: "draft-gate-test-key"})

    response = client.post(
        PATH, json=_payload(), headers={"X-API-Key": "draft-gate-test-key"})

    assert response.status_code == 403, response.text
    assert "family:approve" in response.text
    assert fake.draft_calls == []
    assert fake.send_calls == []
    assert any(r["outcome"] == "forbidden_permission" for r in audit_rows)


def test_manifest_registers_draft_only_never_send() -> None:
    contract = tool_manifest.tool("connector.gmail.draft")
    assert contract.effect == "propose"
    assert contract.effect != "write"
    assert "draft" in contract.summary.lower()
    marked = f"{contract.summary} {contract.notes}".lower()
    assert "never send" in marked
    assert tool_manifest.validate_manifest() == []
    # No direct-send tool exists; the approved mail_transport path stays the
    # only sender (stage_send is a propose tool that stages an approval).
    assert "connector.gmail.send" not in tool_manifest.TOOL_NAMES
    stage_send = tool_manifest.tool("connector.gmail.stage_send")
    assert stage_send.effect == "propose"
