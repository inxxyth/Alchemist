"""Phase 1 P1.10 — parent communications staging, approvals and receipts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from alan_platform.tenancy import PrivilegeViolation, TenantViolation
from domain_engines.comms.parent_messaging import (
    CommsError,
    InboundReplyService,
    ParentMessageHandler,
    ParentMessagingService,
    ReceiptLedger,
    ReceiptState,
)
from evals.phase0.helpers import (
    Clock,
    active_consent,
    disclosure_service,
    gate_stack,
    make_actor,
    recipient_for,
)
from evals.synthetic import AS_OF, generate
from gate.audit import AuditLog
from gate.disclosure import OutboundRequest
from gate.outbox import DirectHandlerCallRejected, OutboxError, OutboxStatus


class SyntheticTransport:
    def __init__(self, *, fail_times: int = 0) -> None:
        self.calls: list[dict] = []
        self.fail_times = fail_times

    def send(self, *, message_key, channel, template_id, recipients, content, timeout=10.0):
        self.calls.append(
            {
                "message_key": message_key,
                "channel": channel,
                "template_id": template_id,
                "recipients": list(recipients),
                "content": content,
            }
        )
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("synthetic provider timeout")
        return {"accepted": True, "provider_ref": f"prov-{len(self.calls)}"}


def _request(actor, recipient, family_id, *, issue_key="attendance-issue", channel="gmail", template_id="attendance_notice", content=None):
    return OutboundRequest(
        group_id=actor.group_id,
        school_id=actor.school_id,
        channel=channel,
        template_id=template_id,
        content=content or "Please contact the school about your child's attendance.",
        family_id=family_id,
        recipients=(recipient,),
        issue_key=issue_key,
        authorized_recipient_ids=(recipient.recipient_id,),
        request_id=f"req-{issue_key}",
    )


def _stack(*, transport=None):
    dataset = generate()
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    disclosure = disclosure_service(audit, clock=clock)
    ledger = ReceiptLedger(audit=audit, clock=clock)
    transport = transport or SyntheticTransport()
    dispatcher.register(
        ParentMessageHandler(
            name="parent_attendance_notice",
            transport=transport,
            ledger=ledger,
            clock=clock,
        )
    )
    service = ParentMessagingService(
        audit=audit,
        approvals=approvals,
        dispatcher=dispatcher,
        disclosure=disclosure,
        ledger=ledger,
        clock=clock,
    )
    return dataset, clock, audit, approvals, dispatcher, disclosure, ledger, transport, service


def test_blocked_requests_create_zero_approvals_and_zero_receipts():
    dataset, clock, audit, approvals, dispatcher, disclosure, ledger, transport, service = _stack()
    actor = make_actor(roles=("attendance_officer",))
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=0)
    expires_at = AS_OF + timedelta(hours=4)

    # Missing consent blocks staging.
    no_consent = service.stage_message(
        actor,
        _request(actor, recipient, family_id, issue_key="no-consent"),
        expires_at=expires_at,
        now=AS_OF,
    )
    assert no_consent.allowed is False
    assert no_consent.approval is None and no_consent.receipt is None
    assert no_consent.refusal is not None and no_consent.refusal.code == "CONSENT_REQUIRED"
    assert approvals.list_all(actor) == ()
    assert ledger.receipts(actor) == ()

    # Consent recorded, but the template is not approved for outlook.
    disclosure.register_consent(
        actor,
        active_consent(dataset, actor=actor, recipient=recipient, consent_id="con-purpose-1"),
    )
    disclosure.register_consent(
        actor,
        active_consent(
            dataset,
            actor=actor,
            recipient=recipient,
            channel="outlook",
            consent_id="con-purpose-outlook",
        ),
    )
    template_block = service.stage_message(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            issue_key="template-block",
            channel="outlook",
        ),
        expires_at=expires_at,
        now=AS_OF,
    )
    assert template_block.allowed is False
    assert template_block.refusal is not None
    assert template_block.refusal.code == "TEMPLATE_NOT_APPROVED"
    assert approvals.list_all(actor) == ()

    # Curfew blocks staging without creating an approval.
    curfew_time = datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc)  # 20:30 Dubai
    curfew_block = service.stage_message(
        actor,
        _request(actor, recipient, family_id, issue_key="curfew-block"),
        expires_at=curfew_time + timedelta(hours=4),
        now=curfew_time,
    )
    assert curfew_block.allowed is False
    assert curfew_block.refusal is not None
    assert curfew_block.refusal.code == "CURFEW_BLOCKED"
    assert approvals.list_all(actor) == ()
    assert ledger.receipts(actor) == ()
    assert transport.calls == []
    blocked_events = [
        e for e in audit.events() if e.event_type == "comms.stage_blocked"
    ]
    assert len(blocked_events) == 3
    assert all(e.payload["approval_count"] == 0 for e in blocked_events)

    # Parents do not get a staff messaging session.
    parent = make_actor(actor_type="external_recipient", roles=("principal",))
    with pytest.raises(PrivilegeViolation):
        service.stage_message(
            parent,
            _request(actor, recipient, family_id, issue_key="parent-attempt"),
            expires_at=expires_at,
            now=AS_OF,
        )
    assert approvals.list_all(actor) == ()


def test_staged_message_requires_approval_and_receipts_are_monotonic():
    dataset, clock, audit, approvals, dispatcher, disclosure, ledger, transport, service = _stack()
    actor = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("principal",))
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=1)
    disclosure.register_consent(
        actor,
        active_consent(dataset, actor=actor, recipient=recipient, consent_id="con-stage-1"),
    )
    raw_email = "guardian.alpha.000@example.invalid"
    staged = service.stage_message(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            issue_key="stage-ok",
            content=f"Please contact {raw_email} about attendance.",
        ),
        expires_at=AS_OF + timedelta(hours=4),
        evidence_ids=("ev_000009",),
        recommendation="Send the factual attendance notice",
        risk_notes=("Verify the recipient before approval.",),
        now=AS_OF,
    )
    assert staged.allowed is True
    assert staged.approval is not None and staged.receipt is not None
    assert staged.receipt.state is ReceiptState.STAGED
    assert staged.message_key.startswith("msg_")
    payload = staged.approval.payload
    assert payload["group_id"] == actor.group_id
    assert payload["school_id"] == actor.school_id
    assert payload["disclosure_code"] == "OK"
    assert raw_email not in str(payload)
    assert "[EMAIL_REDACTED]" in payload["scrubbed_content"]
    assert payload["recipients"] == [recipient.recipient_id]
    assert transport.calls == []

    # The handler cannot be called directly outside the outbox lease.
    handler = dispatcher._handlers["parent_attendance_notice"]
    with pytest.raises(DirectHandlerCallRejected):
        handler.direct_call(payload)

    approved = approvals.approve(
        approver,
        staged.approval.id,
        expected_content_hash=staged.approval.content_hash,
        reason="Verified recipient and template",
        now=AS_OF,
    )
    result = service.dispatch_approved(
        approver, approved.id, approved.approval_token or "", now=AS_OF
    )
    assert result.record is not None and result.record.status is OutboxStatus.SUCCEEDED
    assert len(transport.calls) == 1
    assert raw_email not in transport.calls[0]["content"]
    assert "[EMAIL_REDACTED]" in transport.calls[0]["content"]
    sent = ledger.get(actor, staged.message_key)
    assert sent.state is ReceiptState.SENT
    assert sent.provider_ref == "prov-1"

    delivered = service.record_delivery_receipt(
        actor,
        staged.message_key,
        ReceiptState.DELIVERED,
        provider_ref="deliv-1",
        now=AS_OF + timedelta(minutes=1),
    )
    assert delivered.state is ReceiptState.DELIVERED
    read = service.record_delivery_receipt(
        actor,
        staged.message_key,
        "READ",
        provider_ref="read-1",
        now=AS_OF + timedelta(minutes=2),
    )
    assert read.state is ReceiptState.READ
    assert [entry.state for entry in read.history] == [
        "STAGED",
        "SENT",
        "DELIVERED",
        "READ",
    ]
    # Duplicate receipt is idempotent; downgrade is rejected.
    duplicate = service.record_delivery_receipt(actor, staged.message_key, "READ", now=AS_OF)
    assert duplicate.state is ReceiptState.READ
    with pytest.raises(CommsError) as exc:
        service.record_delivery_receipt(actor, staged.message_key, "SENT", now=AS_OF)
    assert exc.value.code == "MONOTONIC_RECEIPT"

    # Replay does not resend and does not move the receipt back.
    replay = service.dispatch_approved(
        approver, approved.id, approved.approval_token or "", now=AS_OF
    )
    assert replay.replayed is True
    assert len(transport.calls) == 1
    assert ledger.get(actor, staged.message_key).state is ReceiptState.READ

    # Tenant isolation.
    beta = make_actor(school_key="beta", roles=("principal",))
    assert ledger.receipts(beta) == ()
    with pytest.raises(TenantViolation):
        ledger.get(beta, staged.message_key)


def test_failures_are_retried_then_dead_lettered_and_audited():
    failing_transport = SyntheticTransport(fail_times=5)
    dataset, clock, audit, approvals, dispatcher, disclosure, ledger, transport, service = _stack(
        transport=failing_transport
    )
    actor = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("principal",))
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=2)
    disclosure.register_consent(
        actor,
        active_consent(dataset, actor=actor, recipient=recipient, consent_id="con-fail-1"),
    )
    staged = service.stage_message(
        actor,
        _request(actor, recipient, family_id, issue_key="fail-issue"),
        expires_at=AS_OF + timedelta(hours=4),
        now=AS_OF,
    )
    assert staged.allowed is True and staged.approval is not None
    approved = approvals.approve(approver, staged.approval.id, now=AS_OF)
    token = approved.approval_token or ""

    first = service.dispatch_approved(approver, approved.id, token, now=AS_OF)
    assert first.record is not None and first.record.status is OutboxStatus.FAILED
    # Retryable failure does not advance the receipt state.
    assert ledger.get(actor, staged.message_key).state is ReceiptState.STAGED
    assert [e for e in audit.events() if e.event_type == "comms.delivery_failed"]

    second = service.retry_approved(approver, approved.id, token, now=AS_OF)
    assert second.record is not None and second.record.status is OutboxStatus.FAILED
    third = service.retry_approved(approver, approved.id, token, now=AS_OF)
    assert third.record is not None and third.record.status is OutboxStatus.DEAD_LETTER
    dead = ledger.get(actor, staged.message_key)
    assert dead.state is ReceiptState.DEAD_LETTER
    assert dead.last_error
    assert [entry.state for entry in dead.history] == ["STAGED", "DEAD_LETTER"]
    dead_events = [
        e for e in audit.events() if e.event_type == "comms.dead_lettered"
    ]
    assert len(dead_events) == 1
    assert dead_events[0].payload["approval_id"] == staged.approval.id
    assert dead_events[0].payload["error"]
    assert len(failing_transport.calls) == 3

    with pytest.raises(OutboxError):
        service.retry_approved(approver, approved.id, token, now=AS_OF)
    with pytest.raises(CommsError) as exc:
        service.record_delivery_receipt(actor, staged.message_key, "DELIVERED", now=AS_OF)
    assert exc.value.code == "MONOTONIC_RECEIPT"


def test_inbound_replies_are_scrubbed_triaged_and_retention_purged():
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    inbound = InboundReplyService(audit=audit, clock=clock, default_retention_days=30)
    service = make_actor(actor_type="service", roles=("service",), actor_id="syn-service-inbound")
    raw_email = "parent.alpha.000@example.invalid"
    reply = inbound.ingest_reply(
        service,
        reply_id="rep_0001",
        recipient_id="syn-grd-alpha-002",
        family_id="syn-fam-alpha-001",
        channel="gmail",
        content=f"I am worried about safeguarding and harm. Email me at {raw_email}",
        now=AS_OF,
    )
    assert reply.target_role == "designated_safeguarding_lead"
    assert reply.priority == "urgent"
    assert raw_email not in reply.scrubbed_content
    assert "[EMAIL_REDACTED]" in reply.scrubbed_content
    assert reply.redaction_count >= 1
    assert reply.retention_until == AS_OF + timedelta(days=30)
    assert reply.purged is False
    # Duplicate webhook deliveries are idempotent.
    assert inbound.ingest_reply(
        service,
        reply_id="rep_0001",
        recipient_id="syn-grd-alpha-002",
        family_id="syn-fam-alpha-001",
        channel="gmail",
        content="different retry body",
        now=AS_OF,
    ) == reply
    # Audit never contains raw PII or the reply content.
    audit_dump = str([e.to_dict() for e in audit.events()])
    assert raw_email not in audit_dump
    assert "different retry body" not in audit_dump
    triage_events = [
        e for e in audit.events() if e.event_type == "comms.inbound_triaged"
    ]
    assert len(triage_events) == 1

    general = inbound.ingest_reply(
        service,
        reply_id="rep_0002",
        recipient_id="syn-grd-alpha-003",
        family_id="syn-fam-alpha-002",
        channel="whatsapp_business",
        content="Thank you for the update.",
        now=AS_OF,
    )
    assert general.target_role == "registrar"
    assert general.priority == "normal"

    # Parents cannot read the staff triage queue; other schools see nothing.
    parent = make_actor(actor_type="external_recipient", roles=("principal",))
    with pytest.raises(PrivilegeViolation):
        inbound.list_inbound(parent)
    beta = make_actor(school_key="beta", roles=("principal",))
    assert inbound.list_inbound(beta) == ()
    assert inbound.purge_expired(beta, now=AS_OF + timedelta(days=60)) == ()
    assert len(inbound.list_inbound(service)) == 2

    # Retention purge removes content after the window and is audited.
    assert inbound.purge_expired(service, now=AS_OF + timedelta(days=29)) == ()
    purged_ids = inbound.purge_expired(
        service, now=AS_OF + timedelta(days=31)
    )
    assert set(purged_ids) == {"rep_0001", "rep_0002"}
    stored = inbound.list_inbound(service)
    assert all(r.purged for r in stored)
    assert all("purged per retention" in r.scrubbed_content for r in stored)
    assert raw_email not in str([r.to_dict() for r in stored])
    purge_events = [
        e for e in audit.events() if e.event_type == "comms.inbound_purged"
    ]
    assert len(purge_events) == 2
    assert inbound.purge_expired(service, now=AS_OF + timedelta(days=32)) == ()
