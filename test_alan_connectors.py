"""ALAN-1 Day 1 — connector seams: read/draft only, tenant-scoped, no send.

No live credential exists in this environment. These tests pin the fixture
path, the signature check, the tenant boundary and the refusal to send without
an approval — including the refusal to send even with one, because Day 1 wires
no connector transport.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

import pytest

from alan import connectors, constants

FIXTURE_ROOT = Path("fixtures/alan/connectors")


def _signed_whatsapp_body(secret: str) -> tuple[bytes, str]:
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.test.1",
                                    "type": "text",
                                    "text": {"body": "Synthetic inbound question"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload, sort_keys=True).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return body, f"sha256={digest}"


def test_each_connector_reads_its_own_fixture() -> None:
    registry = connectors.connector_registry(FIXTURE_ROOT)
    assert set(registry) == {"gmail", "whatsapp", "calendar"}
    for name, connector in registry.items():
        result = connector.read("default", connectors.ConnectorQuery(limit=10))
        assert result.connector == name
        assert result.school_id == "default"
        assert result.source == "fixture"
        assert result.items, name
        assert all(item.pii_scrubbed for item in result.items)
        assert result.evidence["row_count"] == len(result.items)


def test_read_filters_and_caps() -> None:
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    filtered = gmail.read("default", connectors.ConnectorQuery(query="field-trip", limit=5))
    assert len(filtered.items) == 1
    assert "field-trip" in filtered.items[0].summary

    capped = gmail.read("default", connectors.ConnectorQuery(limit=10_000))
    assert len(capped.items) <= 50


def test_unknown_school_is_blocked_not_empty() -> None:
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    with pytest.raises(connectors.ConnectorNotConfigured) as excinfo:
        gmail.read("other-school", connectors.ConnectorQuery())
    message = str(excinfo.value)
    assert "BLOCKED" in message
    assert "MSOE_GMAIL_SANDBOX_TOKEN" in message


def test_fixture_tenant_mismatch_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "gmail"
    target.mkdir()
    (target / "default.json").write_text(
        json.dumps({"connector": "gmail", "school_id": "other", "items": []}),
        encoding="utf-8",
    )
    gmail = connectors.GmailConnector(tmp_path)
    with pytest.raises(connectors.ConnectorError):
        gmail.read("default", connectors.ConnectorQuery())


def test_school_id_cannot_traverse_a_path() -> None:
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    for hostile in ("../secrets", "..", "a/b", "default.json", "x" * 65, "", "default\n"):
        with pytest.raises(connectors.ConnectorError):
            gmail.read(hostile, connectors.ConnectorQuery())
        with pytest.raises(connectors.ConnectorError):
            gmail.health(hostile)


def test_read_scrubs_pii_even_when_the_fixture_claims_otherwise(tmp_path: Path) -> None:
    target = tmp_path / "gmail"
    target.mkdir()
    (target / "default.json").write_text(
        json.dumps(
            {
                "connector": "gmail",
                "school_id": "default",
                "items": [
                    {
                        "external_id": "msg-x",
                        "summary": "Write to parent@example.test or +971501234567.",
                        "occurred_at": "2026-11-13T09:00:00+04:00",
                        "labels": ["inbox"],
                        "pii_scrubbed": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = connectors.GmailConnector(tmp_path).read("default", connectors.ConnectorQuery())
    summary = result.items[0].summary
    assert "parent@example.test" not in summary
    assert "+971501234567" not in summary
    assert "[REDACTED_EMAIL]" in summary
    assert "[REDACTED_PHONE]" in summary
    assert result.items[0].pii_scrubbed is True
    assert result.evidence["pii_redactions"] >= 2


def test_labels_are_scrubbed_too(tmp_path: Path) -> None:
    target = tmp_path / "gmail"
    target.mkdir()
    (target / "default.json").write_text(
        json.dumps(
            {
                "connector": "gmail",
                "school_id": "default",
                "items": [
                    {
                        "external_id": "msg-clean",
                        "summary": "Synthetic summary.",
                        "occurred_at": "2026-11-13T09:00:00+04:00",
                        "labels": ["inbox", "+971501234567"],
                        "pii_scrubbed": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = connectors.GmailConnector(tmp_path).read("default", connectors.ConnectorQuery())
    labels = result.items[0].labels
    assert "+971501234567" not in labels
    assert any("[REDACTED_PHONE]" in label for label in labels)


def test_health_reports_blocked_without_a_credential() -> None:
    health = connectors.GmailConnector(FIXTURE_ROOT).health("default")
    assert health["status"] == "FIXTURE"
    assert health["live_configured"] is False
    assert health["env"] == "MSOE_GMAIL_SANDBOX_TOKEN"
    assert "gmail.send" not in health["scopes"]
    assert "gmail.readonly" in health["scopes"]


def test_draft_is_a_draft_and_never_a_send() -> None:
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    draft = gmail.draft(
        "default",
        connectors.ConnectorDraft(
            to=("synthetic-recipient",), subject="Synthetic subject", body="Synthetic body"
        ),
    )
    assert draft.status == "DRAFT"
    assert draft.draft_id.startswith("draft-")
    assert "approved action" in draft.note

    with pytest.raises(connectors.ConnectorError):
        gmail.draft("default", connectors.ConnectorDraft(to=(), subject="", body=""))


def test_send_without_approval_is_refused() -> None:
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    with pytest.raises(connectors.ConnectorApprovalRequired):
        gmail.send("default", {"body": "x"}, approval_id="")
    # Even a supplied approval id does not send on Day 1: the outbox owns it.
    with pytest.raises(connectors.ConnectorError) as excinfo:
        gmail.send("default", {"body": "x"}, approval_id="act-1234567890ab")
    assert "outbox" in str(excinfo.value)


def test_whatsapp_signature_verification(monkeypatch) -> None:
    secret = "synthetic-test-secret-value"
    body, signature = _signed_whatsapp_body(secret)
    assert connectors.verify_whatsapp_signature(body, signature, app_secret=secret)
    assert not connectors.verify_whatsapp_signature(body, "sha256=deadbeef", app_secret=secret)
    assert not connectors.verify_whatsapp_signature(body, "", app_secret=secret)
    assert not connectors.verify_whatsapp_signature(body, signature, app_secret="other")


def test_whatsapp_without_secret_is_blocked_not_bypassed() -> None:
    body, signature = _signed_whatsapp_body("any")
    with pytest.raises(connectors.ConnectorNotConfigured):
        connectors.verify_whatsapp_signature(body, signature, app_secret="")


def test_whatsapp_webhook_normalises_a_verified_message(monkeypatch) -> None:
    secret = "synthetic-test-secret-value"
    monkeypatch.setenv("MSOE_WHATSAPP_APP_SECRET", secret)
    body, signature = _signed_whatsapp_body(secret)
    connector = connectors.WhatsAppConnector(FIXTURE_ROOT)
    event = connector.handle_webhook("default", {"body": body, "signature": signature})
    assert event.connector == "whatsapp"
    assert event.direction == "inbound"
    assert event.event_type == "message"
    assert event.external_id == "wamid.test.1"
    assert "Synthetic inbound question" in event.summary
    assert event.payload["pii_scrubbed"] is True
    # The sender number is never part of the normalised event.
    assert "from" not in event.payload


def test_whatsapp_webhook_scrubs_the_inbound_text(monkeypatch) -> None:
    secret = "synthetic-test-secret-value"
    monkeypatch.setenv("MSOE_WHATSAPP_APP_SECRET", secret)
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.test.pii",
                                    "type": "text",
                                    "text": {
                                        "body": "Please call +971501234567 or parent@example.test"
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload, sort_keys=True).encode("utf-8")
    signature = "sha256=" + hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    event = connectors.WhatsAppConnector(FIXTURE_ROOT).handle_webhook(
        "default", {"body": body, "signature": signature}
    )
    assert "+971501234567" not in event.summary
    assert "parent@example.test" not in event.summary
    assert event.payload["pii_redactions"] >= 2
    assert event.payload["pii_scrubbed"] is True


def test_whatsapp_webhook_without_a_signature_is_refused(monkeypatch) -> None:
    monkeypatch.setenv("MSOE_WHATSAPP_APP_SECRET", "synthetic-test-secret-value")
    body, _ = _signed_whatsapp_body("synthetic-test-secret-value")
    connector = connectors.WhatsAppConnector(FIXTURE_ROOT)
    with pytest.raises(connectors.ConnectorError):
        connector.handle_webhook("default", {"body": body})
    with pytest.raises(connectors.ConnectorError):
        connector.handle_webhook("default", {"body": body, "signature": ""})


def test_whatsapp_webhook_rejects_a_pre_parsed_body(monkeypatch) -> None:
    secret = "synthetic-test-secret-value"
    monkeypatch.setenv("MSOE_WHATSAPP_APP_SECRET", secret)
    body, signature = _signed_whatsapp_body(secret)
    connector = connectors.WhatsAppConnector(FIXTURE_ROOT)
    # A parsed mapping cannot be verified over the exact bytes, so it is refused
    # rather than re-serialised into something that might verify by accident.
    with pytest.raises(connectors.ConnectorError):
        connector.handle_webhook(
            "default", {"body": json.loads(body), "signature": signature}
        )


def test_non_ascii_signature_returns_false_not_a_crash() -> None:
    body, _ = _signed_whatsapp_body("synthetic-test-secret-value")
    assert connectors.verify_whatsapp_signature(
        body, "sha256=" + "é" * 64, app_secret="synthetic-test-secret-value"
    ) is False


def test_whatsapp_webhook_rejects_a_bad_signature(monkeypatch) -> None:
    monkeypatch.setenv("MSOE_WHATSAPP_APP_SECRET", "synthetic-test-secret-value")
    body, _ = _signed_whatsapp_body("synthetic-test-secret-value")
    connector = connectors.WhatsAppConnector(FIXTURE_ROOT)
    with pytest.raises(connectors.ConnectorError):
        connector.handle_webhook(
            "default", {"body": body, "signature": "sha256=00" + "0" * 62}
        )


def test_no_token_value_is_ever_returned(monkeypatch) -> None:
    marker = "fake-token-should-never-appear"
    monkeypatch.setenv("MSOE_GMAIL_SANDBOX_TOKEN", marker)
    gmail = connectors.GmailConnector(FIXTURE_ROOT)
    blob = json.dumps(
        [gmail.health("default"), gmail.read("default", connectors.ConnectorQuery()).as_dict()]
    )
    assert marker not in blob
    assert "MSOE_GMAIL_SANDBOX_TOKEN" in blob


def test_fixtures_are_synthetic_and_pii_free() -> None:
    forbidden = re.compile(r"(@[a-z0-9.-]+\.[a-z]{2,})|(\+?\d{9,})|(784-\d{4})", re.I)
    files = sorted(FIXTURE_ROOT.glob("*/*.json"))
    assert files, "connector fixtures are missing"
    for path in files:
        text = path.read_text(encoding="utf-8")
        payload = json.loads(text)
        assert payload["school_id"] == "default"
        assert "Synthetic" in text
        assert not forbidden.search(text), path
        for item in payload["items"]:
            assert item["pii_scrubbed"] is True


def test_connector_ids_are_registered() -> None:
    for name in ("gmail", "whatsapp", "calendar"):
        assert name in constants.CONNECTOR_IDS
        assert constants.CONNECTOR_SECRET_ENVS[name].isupper()
