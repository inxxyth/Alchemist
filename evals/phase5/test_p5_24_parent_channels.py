"""P5.24 production parent and staff channel adapters (fake providers only)."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from alan_platform.tenancy import ActorContext
from domain_engines.comms.channel_adapters import (
    ApprovedTemplateRegistry,
    ChannelConfigError,
    ChannelSendError,
    EmailApiTransport,
    INBOUND_WEBHOOK_SECRET_ENV,
    META_WEBHOOK_SECRET_ENV,
    STAFF_CALLBACK_SECRET_ENV,
    GMAIL_TOKEN_ENV,
    ProviderWebhookProcessor,
    StaffApprovalCallbackVerifier,
    WebhookVerificationError,
    WhatsAppCloudTransport,
)
from domain_engines.comms.parent_messaging import ReceiptLedger, ReceiptState
from domain_engines.comms.voice_ingestion import InboundReplyService
from evals.phase0.helpers import make_actor
from gate.audit import AuditLog

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
ACTOR = make_actor(
    school_key="alpha",
    roles=("principal",),
    actor_id="syn-actor-alpha-principal",
    scopes=("school:syn-school-alpha", "comms"),
)
SERVICE = ActorContext(
    actor_id="svc-comms-webhook",
    actor_type="service",
    role_ids=("service",),
    group_id="syn-group-001",
    school_id="syn-school-alpha",
    scopes=("school:syn-school-alpha", "comms"),
    session_id="svc-session-webhook",
)


class FakeProviderTransport:
    def __init__(self, *, status=200, payload=None, headers=None) -> None:
        self.calls: list[dict] = []
        self.status = status
        self.payload = payload or {}
        self.headers = headers or {}

    def request(self, method, url, *, headers, body, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": bytes(body or b""),
                "timeout": timeout,
            }
        )
        assert timeout > 0
        return self.status, dict(self.headers), json.dumps(self.payload).encode("utf-8")


def resolver(address_map):
    def resolve(recipient_id: str) -> str:
        return address_map[recipient_id]

    return resolve


def test_gmail_and_outlook_adapters_send_with_bearer_and_template_checks():
    templates = ApprovedTemplateRegistry()
    templates.approve("email", "attendance_notice_v1", provider_template_name="Attendance notice")
    fake = FakeProviderTransport(payload={"id": "gmail-msg-123"})
    gmail = EmailApiTransport(
        provider="gmail",
        env={GMAIL_TOKEN_ENV: "synthetic-gmail-token"},
        templates=templates,
        address_resolver=resolver({"syn-grd-001": "parent.synthetic@example.invalid"}),
        transport=fake,
    )
    result = gmail.send(
        message_key="msg-1",
        channel="email",
        template_id="attendance_notice_v1",
        recipients=["syn-grd-001"],
        content="Synthetic attendance message.",
    )
    assert result["provider_ref"] == "gmail-msg-123"
    assert result["channel"] == "email"
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["url"] == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
    assert call["headers"]["Authorization"] == "Bearer synthetic-gmail-token"
    assert call["headers"]["Idempotency-Key"] == "msg-1"
    assert "parent.synthetic@example.invalid" not in str(result)
    assert "synthetic-gmail-token" not in repr(gmail)
    assert "parent.synthetic@example.invalid" not in call["url"]

    outlook_fake = FakeProviderTransport(status=202, payload={}, headers={"request-id": "outlook-req-9"})
    outlook = EmailApiTransport(
        provider="outlook",
        env={"MSOE_OUTLOOK_ACCESS_TOKEN": "synthetic-outlook-token"},
        templates=templates,
        address_resolver=resolver({"syn-grd-001": "parent.synthetic@example.invalid"}),
        transport=outlook_fake,
    )
    sent = outlook.send(
        message_key="msg-2",
        channel="email",
        template_id="attendance_notice_v1",
        recipients=["syn-grd-001"],
        content="Synthetic outlook message.",
    )
    assert sent["provider_ref"] == "outlook-req-9"
    assert outlook_fake.calls[0]["url"] == "https://graph.microsoft.com/v1.0/me/sendMail"
    assert json.loads(outlook_fake.calls[0]["body"].decode("utf-8"))["message"]["toRecipients"][0]["emailAddress"]["address"] == "parent.synthetic@example.invalid"


def test_whatsapp_cloud_adapter_and_fail_closed_before_provider_calls():
    templates = ApprovedTemplateRegistry()
    templates.approve("whatsapp", "attendance_notice_v1", language="en", provider_template_name="attendance_notice")
    fake = FakeProviderTransport(payload={"messages": [{"id": "wamid-1"}]})
    wa = WhatsAppCloudTransport(
        env={
            "MSOE_WHATSAPP_ACCESS_TOKEN": "synthetic-wa-token",
            "MSOE_WHATSAPP_PHONE_NUMBER_ID": "phone-number-id-1",
        },
        templates=templates,
        recipient_resolver=resolver({"syn-grd-001": "+971500000001"}),
        transport=fake,
    )
    result = wa.send(
        message_key="msg-wa-1",
        channel="whatsapp_business",
        template_id="attendance_notice_v1",
        recipients=["syn-grd-001"],
        content="Synthetic attendance update.",
    )
    assert result["provider_ref"] == "wamid-1"
    assert result["recipient_count"] == 1
    assert fake.calls[0]["url"] == "https://graph.facebook.com/v20.0/phone-number-id-1/messages"
    assert fake.calls[0]["headers"]["Authorization"] == "Bearer synthetic-wa-token"
    body = json.loads(fake.calls[0]["body"].decode("utf-8"))
    assert body["template"]["name"] == "attendance_notice"
    assert body["to"] == "+971500000001"
    assert "+971500000001" not in str(result)
    assert "synthetic-wa-token" not in str(result)

    # Unapproved template, missing auth and unresolved recipient make zero calls.
    no_call = FakeProviderTransport()
    unapproved = WhatsAppCloudTransport(
        env={
            "MSOE_WHATSAPP_ACCESS_TOKEN": "token",
            "MSOE_WHATSAPP_PHONE_NUMBER_ID": "phone-id",
        },
        templates=ApprovedTemplateRegistry(),
        recipient_resolver=resolver({"syn-grd-001": "+971500000001"}),
        transport=no_call,
    )
    with pytest.raises(ChannelSendError) as unapproved_exc:
        unapproved.send(
            message_key="x",
            channel="whatsapp_business",
            template_id="attendance_notice_v1",
            recipients=["syn-grd-001"],
            content="x",
        )
    assert unapproved_exc.value.code == "CHANNEL_TEMPLATE_NOT_APPROVED"
    missing_auth = WhatsAppCloudTransport(
        env={"MSOE_WHATSAPP_PHONE_NUMBER_ID": "phone-id"},
        templates=templates,
        recipient_resolver=resolver({"syn-grd-001": "+971500000001"}),
        transport=no_call,
    )
    with pytest.raises(ChannelConfigError) as auth_exc:
        missing_auth.send(
            message_key="x",
            channel="whatsapp_business",
            template_id="attendance_notice_v1",
            recipients=["syn-grd-001"],
            content="x",
        )
    assert auth_exc.value.code == "CHANNEL_AUTH_NOT_CONFIGURED"
    unresolved = WhatsAppCloudTransport(
        env={
            "MSOE_WHATSAPP_ACCESS_TOKEN": "token",
            "MSOE_WHATSAPP_PHONE_NUMBER_ID": "phone-id",
        },
        templates=templates,
        recipient_resolver=resolver({}),
        transport=no_call,
    )
    with pytest.raises(ChannelSendError) as resolver_exc:
        unresolved.send(
            message_key="x",
            channel="whatsapp_business",
            template_id="attendance_notice_v1",
            recipients=["missing"],
            content="x",
        )
    assert resolver_exc.value.code == "CHANNEL_RECIPIENT_UNRESOLVED"
    assert no_call.calls == []

    rejected = FakeProviderTransport(status=429, payload={"error": "rate limited"})
    rate_limited = WhatsAppCloudTransport(
        env={
            "MSOE_WHATSAPP_ACCESS_TOKEN": "token",
            "MSOE_WHATSAPP_PHONE_NUMBER_ID": "phone-id",
        },
        templates=templates,
        recipient_resolver=resolver({"syn-grd-001": "+971500000001"}),
        transport=rejected,
    )
    with pytest.raises(ChannelSendError) as rejected_exc:
        rate_limited.send(
            message_key="x",
            channel="whatsapp_business",
            template_id="attendance_notice_v1",
            recipients=["syn-grd-001"],
            content="x",
        )
    assert rejected_exc.value.code == "PROVIDER_REJECTED"
    assert rejected_exc.value.status == 429


def _meta_headers(secret: str, body: bytes) -> dict[str, str]:
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={signature}"}


def test_webhook_processor_verifies_signature_dedupes_and_updates_receipts():
    audit = AuditLog(clock=lambda: NOW)
    ledger = ReceiptLedger(audit=audit, clock=lambda: NOW)
    inbound = InboundReplyService(audit=audit, clock=lambda: NOW)
    ledger.open(
        ACTOR,
        message_key="msg-webhook-1",
        approval_id="appr-1",
        channel="whatsapp_business",
        template_id="attendance_notice_v1",
        family_id="syn-family-1",
        now=NOW,
    )
    ledger.system_transition(
        group_id=ACTOR.group_id,
        school_id=ACTOR.school_id,
        message_key="msg-webhook-1",
        state=ReceiptState.SENT,
        provider_ref="wamid-1",
        now=NOW,
    )
    processor = ProviderWebhookProcessor(ledger=ledger, inbound=inbound, clock=lambda: NOW)
    secret = "synthetic-meta-app-secret"
    env = {META_WEBHOOK_SECRET_ENV: secret}
    payload = {
        "group_id": ACTOR.group_id,
        "school_id": ACTOR.school_id,
        "events": [
            {
                "event_id": "evt-1",
                "message_key": "msg-webhook-1",
                "provider_ref": "wamid-1",
                "state": "DELIVERED",
            }
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    headers = _meta_headers(secret, body)
    result = processor.process_meta_status(
        env=env,
        headers=headers,
        body=body,
        group_id=ACTOR.group_id,
        school_id=ACTOR.school_id,
        now=NOW,
    )
    assert result["applied"][0]["state"] == "DELIVERED"
    assert ledger.get(ACTOR, "msg-webhook-1").state is ReceiptState.DELIVERED

    duplicate = processor.process_meta_status(
        env=env,
        headers=headers,
        body=body,
        group_id=ACTOR.group_id,
        school_id=ACTOR.school_id,
        now=NOW,
    )
    assert duplicate["applied"] == []
    assert duplicate["duplicates"] == 1

    read_payload = dict(payload, events=[dict(payload["events"][0], event_id="evt-2", state="READ")])
    read_body = json.dumps(read_payload).encode("utf-8")
    processed = processor.process_meta_status(
        env=env,
        headers=_meta_headers(secret, read_body),
        body=read_body,
        group_id=ACTOR.group_id,
        school_id=ACTOR.school_id,
        now=NOW + timedelta(seconds=30),
    )
    assert processed["applied"][0]["state"] == "READ"
    assert ledger.get(ACTOR, "msg-webhook-1").state is ReceiptState.READ

    with pytest.raises(WebhookVerificationError) as bad_sig:
        processor.process_meta_status(
            env=env,
            headers={"X-Hub-Signature-256": "sha256=deadbeef"},
            body=body,
            group_id=ACTOR.group_id,
            school_id=ACTOR.school_id,
            now=NOW,
        )
    assert bad_sig.value.code == "WEBHOOK_SIGNATURE_INVALID"
    with pytest.raises(WebhookVerificationError) as tenant:
        processor.process_meta_status(
            env=env,
            headers=headers,
            body=body,
            group_id="other-group",
            school_id=ACTOR.school_id,
            now=NOW,
        )
    assert tenant.value.code == "WEBHOOK_TENANT_MISMATCH"
    with pytest.raises(ChannelConfigError) as no_secret:
        processor.process_meta_status(
            env={},
            headers=headers,
            body=body,
            group_id=ACTOR.group_id,
            school_id=ACTOR.school_id,
            now=NOW,
        )
    assert no_secret.value.code == "WEBHOOK_SECRET_NOT_CONFIGURED"

    # Inbound reply webhook: signature, tenant scope and duplicate ignored.
    inbound_secret = "synthetic-inbound-secret"
    inbound_env = {INBOUND_WEBHOOK_SECRET_ENV: inbound_secret}
    reply_payload = {
        "group_id": ACTOR.group_id,
        "school_id": ACTOR.school_id,
        "event_id": "reply-evt-1",
        "reply_id": "reply-1",
        "recipient_id": "syn-grd-001",
        "family_id": "syn-family-1",
        "channel": "gmail",
        "content": "My child is absent today due to illness.",
    }
    reply_body = json.dumps(reply_payload).encode("utf-8")
    reply_sig = hmac.new(inbound_secret.encode("utf-8"), reply_body, hashlib.sha256).hexdigest()
    reply_headers = {"X-Alan-Signature": f"sha256={reply_sig}"}
    ingested = processor.process_inbound_reply(
        SERVICE,
        env=inbound_env,
        headers=reply_headers,
        body=reply_body,
        now=NOW,
    )
    assert ingested["status"] == "ingested"
    assert ingested["reply"]["priority"] == "normal"
    assert "parent" not in json.dumps(ingested).lower()
    assert "school_id" in ingested["reply"]
    dup = processor.process_inbound_reply(
        SERVICE,
        env=inbound_env,
        headers=reply_headers,
        body=reply_body,
        now=NOW,
    )
    assert dup["status"] == "duplicate_ignored"
    with pytest.raises(WebhookVerificationError):
        processor.process_inbound_reply(
            SERVICE,
            env=inbound_env,
            headers={"X-Alan-Signature": "bad"},
            body=reply_body,
            now=NOW,
        )


def test_staff_approval_callback_signature_timestamp_and_replay():
    secret = "synthetic-staff-callback-secret"
    verifier = StaffApprovalCallbackVerifier(
        env={STAFF_CALLBACK_SECRET_ENV: secret},
        clock=lambda: NOW,
        tolerance_seconds=300,
    )
    body = json.dumps(
        {
            "approval_id": "appr-1",
            "decision": "approve",
            "actor_id": "syn-actor-alpha-principal",
            "note": "Reviewed evidence",
            "channel": "teams",
        }
    ).encode("utf-8")
    timestamp = str(int(NOW.timestamp()))
    nonce = "nonce-1"

    def headers(ts=timestamp):
        sig = hmac.new(
            secret.encode("utf-8"), ts.encode("utf-8") + b"." + body, hashlib.sha256
        ).hexdigest()
        return {
            "X-Alan-Signature": f"sha256={sig}",
            "X-Alan-Timestamp": ts,
            "X-Alan-Nonce": nonce,
        }

    verified = verifier.verify(headers(), body)
    assert verified["approval_id"] == "appr-1"
    assert verified["decision"] == "approve"
    assert verified["actor_id"] == "syn-actor-alpha-principal"
    assert verified["executed"] is False

    with pytest.raises(WebhookVerificationError) as replay:
        verifier.verify(headers(), body)
    assert replay.value.code == "CALLBACK_REPLAY"

    expired = str(int((NOW - timedelta(minutes=10)).timestamp()))
    with pytest.raises(WebhookVerificationError) as expired_exc:
        verifier.verify(headers(ts=expired), body)
    assert expired_exc.value.code == "CALLBACK_EXPIRED"

    bad = headers()
    bad["X-Alan-Signature"] = "sha256=bad"
    with pytest.raises(WebhookVerificationError) as sig_exc:
        verifier.verify(bad, body)
    assert sig_exc.value.code == "CALLBACK_SIGNATURE_INVALID"
    assert "executed" not in str(sig_exc.value)
