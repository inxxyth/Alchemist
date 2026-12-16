"""P0.5 — justified refusal envelope, PII scrub, curfew, consent, disclosure."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from agent_core.refusal import (
    is_bare_machine_code,
    refuse,
    supported_codes,
)
from agent_core.workspace import refusal_payload_for_message
from alan_platform.pii import (
    D4_MASK,
    contains_pii,
    mask_d4,
    prepare_external_payload,
    scrub_record,
    scrub_text,
)
from gate.audit import AuditLog
from gate.disclosure import (
    Channel,
    ConsentRecord,
    ConsentStatus,
    DisclosurePolicy,
    DisclosureService,
    OutboundRequest,
    URGENT_COMPLIANCE,
    classify_content,
    curfew_check,
)
from evals.phase0.helpers import (
    Clock,
    GST,
    active_consent,
    disclosure_service,
    make_actor,
    recipient_for,
)
from evals.synthetic import AS_OF, generate


def _request(actor, recipient, family_id, **overrides):
    defaults = {
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "channel": "gmail",
        "template_id": "attendance_notice",
        "content": "Please contact the school about attendance.",
        "family_id": family_id,
        "recipients": (recipient,),
        "issue_key": "attendance-issue",
        "authorized_recipient_ids": (recipient.recipient_id,),
        "request_id": "req-001",
    }
    defaults.update(overrides)
    return OutboundRequest(**defaults)


def test_every_refusal_code_is_plain_english_and_never_bare():
    assert len(supported_codes()) >= 15
    for code in supported_codes():
        envelope = refuse(
            code,
            missing=("a missing item",),
            next_steps=("a useful next step",),
            audit_id="aud_123",
        )
        assert envelope.status == "refused"
        assert envelope.code == code
        assert len(envelope.message) > 25
        assert code not in envelope.message
        assert code not in envelope.message.lower()
        assert is_bare_machine_code(envelope.message) is False
        assert "missing item" in envelope.message
        assert "useful next step" in envelope.message
        assert envelope.missing == ("a missing item",)
        assert envelope.next_steps == ("a useful next step",)
        assert envelope.audit_id == "aud_123"
        data = envelope.to_dict()
        assert set(data) == {
            "status",
            "code",
            "message",
            "missing",
            "next_steps",
            "audit_id",
        }
        ui = refusal_payload_for_message(data)
        assert ui["message"] == envelope.message
        assert ui["data_refusal_code"] == code
        assert is_bare_machine_code(ui["message"]) is False


def test_unknown_locale_falls_back_to_english_and_unknown_code_rejected():
    envelope = refuse("NO_EVIDENCE", missing=("e",), next_steps=("f",), locale="fr")
    assert envelope.message
    assert "NO_EVIDENCE" not in envelope.message
    try:
        refuse("NOT_A_REAL_CODE")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown refusal code must raise")


def test_pii_scrubber_and_d4_masking_are_strict_and_deterministic():
    raw = (
        "Email guardian.alpha.000@example.invalid, phone +971500000042, "
        "Emirates ID 784-1990-1234567-1, long id 1234567890123456, "
        "name Synthetic Student Alpha."
    )
    result = scrub_text(raw, extra_terms=("Synthetic Student Alpha",))
    assert result.redaction_count >= 5
    for raw_value in (
        "guardian.alpha.000@example.invalid",
        "+971500000042",
        "784-1990-1234567-1",
        "1234567890123456",
        "Synthetic Student Alpha",
    ):
        assert raw_value not in result.text
    assert "[EMAIL_REDACTED]" in result.text
    assert "[PHONE_REDACTED]" in result.text
    assert "[EMIRATES_ID_REDACTED]" in result.text
    assert "[REDACTED]" in result.text
    assert {r.kind: r.count for r in result.redactions}["email"] == 1
    assert scrub_text(raw).text == scrub_text(raw).text
    assert contains_pii(raw) is True
    assert contains_pii("plain note") is False

    record = {
        "student_id": "syn-stu-alpha-8a-0001",
        "clinic_note": "sensitive clinic detail",
        "medication": "synthetic medication",
        "nested": {"safeguarding_note": "restricted", "score": 5},
        "contacts": ["guardian.alpha.000@example.invalid"],
    }
    masked, masked_fields = mask_d4(record)
    assert masked["clinic_note"] == D4_MASK
    assert masked["medication"] == D4_MASK
    assert masked["nested"]["safeguarding_note"] == D4_MASK
    assert masked["nested"]["score"] == 5
    assert "sensitive clinic detail" not in str(masked)
    assert "synthetic medication" not in str(masked)
    assert "clinic_note" in masked_fields
    assert "nested.safeguarding_note" in masked_fields

    scrubbed, redactions = scrub_record(record)
    assert scrubbed["clinic_note"] == D4_MASK
    assert scrubbed["contacts"] == ["[EMAIL_REDACTED]"]
    assert "guardian.alpha.000@example.invalid" not in str(scrubbed)
    assert any(r.kind == "email" for r in redactions)

    payload, redactions2, masked3 = prepare_external_payload(record)
    assert isinstance(payload, dict)
    assert "clinic_note" in masked3
    assert payload["clinic_note"] == D4_MASK
    assert "guardian.alpha.000@example.invalid" not in str(payload)
    assert redactions2
    text_payload, text_redactions, text_mask = prepare_external_payload(
        "mail guardian.alpha.000@example.invalid"
    )
    assert "guardian.alpha.000@example.invalid" not in text_payload
    assert text_redactions and text_mask == ()


def test_curfew_boundaries_in_gst():
    for example in generate().markers["curfew_boundary_examples"]:
        ts = datetime.fromisoformat(example["local"])
        assert curfew_check(ts) is example["in_curfew"]
    # The same instant expressed in UTC is classified identically.
    ts_local = datetime(2026, 12, 10, 20, 0, tzinfo=GST)
    assert curfew_check(ts_local) is True
    assert curfew_check(ts_local.astimezone(datetime.now().astimezone().tzinfo)) is True
    try:
        curfew_check(datetime(2026, 12, 10, 20, 0))
    except ValueError:
        pass
    else:
        raise AssertionError("naive timestamp must be rejected")


def test_disclosure_allowed_scrubs_pii_and_blocks_fatigue_duplicates():
    dataset = generate()
    clock = Clock(datetime(2026, 12, 10, 10, 0, tzinfo=GST))
    audit = AuditLog(clock=clock)
    service = disclosure_service(audit, clock=clock)
    actor = make_actor()
    recipient, family_id = recipient_for(dataset)
    service.register_consent(
        actor, active_consent(dataset, actor=actor, recipient=recipient)
    )
    content = (
        "Attendance notice. Contact guardian.alpha.002@example.invalid or +971500000002."
    )
    request = _request(actor, recipient, family_id, content=content)
    decision = service.evaluate(actor, request)
    assert decision.allowed is True
    assert decision.code == "OK"
    assert decision.refusal is None
    assert decision.scrubbed_content
    assert "guardian.alpha.002@example.invalid" not in decision.scrubbed_content
    assert "+971500000002" not in decision.scrubbed_content
    assert decision.redactions
    assert decision.contact_recorded is True
    assert audit.count("disclosure.allowed") == 1
    assert audit.count("pii.redacted") == 1
    for event in audit.events():
        assert "guardian.alpha.002@example.invalid" not in event.payload_json
        assert "+971500000002" not in event.payload_json

    duplicate = service.evaluate(actor, request)
    assert duplicate.allowed is False
    assert duplicate.code == "FAMILY_ANTI_FATIGUE"
    assert duplicate.refusal is not None
    assert "FAMILY_ANTI_FATIGUE" not in duplicate.refusal.message
    assert duplicate.contact_recorded is False

    different_issue = service.evaluate(
        actor, replace(request, issue_key="attendance-follow-up")
    )
    assert different_issue.allowed is True


def test_disclosure_consent_expiry_and_withdrawal():
    dataset = generate()
    clock = Clock(datetime(2026, 12, 10, 10, 0, tzinfo=GST))
    audit = AuditLog(clock=clock)
    service = disclosure_service(audit, clock=clock)
    actor = make_actor()
    recipient, family_id = recipient_for(dataset)
    request = _request(actor, recipient, family_id)

    missing = service.evaluate(actor, request)
    assert missing.allowed is False
    assert missing.code == "CONSENT_REQUIRED"
    assert missing.refusal and "CONSENT_REQUIRED" not in missing.refusal.message
    assert "consent" in missing.refusal.message.lower()

    expired = ConsentRecord(
        consent_id="con-expired",
        group_id=actor.group_id,
        school_id=actor.school_id,
        recipient_id=recipient.recipient_id,
        family_id=family_id,
        channel="gmail",
        granted=True,
        expires_at=AS_OF - timedelta(days=1),
        withdrawn=False,
    )
    service.register_consent(actor, expired)
    assert (
        service.consent_status(
            group_id=actor.group_id,
            school_id=actor.school_id,
            recipient_id=recipient.recipient_id,
            channel="gmail",
            now=clock.now,
        )
        is ConsentStatus.EXPIRED
    )
    expired_decision = service.evaluate(actor, request)
    assert expired_decision.allowed is False
    assert expired_decision.code == "CONSENT_REQUIRED"

    withdrawn = replace(
        active_consent(dataset, actor=actor, recipient=recipient, consent_id="con-wd"),
        withdrawn=True,
    )
    service.register_consent(actor, withdrawn)
    withdrawn_decision = service.evaluate(actor, request)
    assert withdrawn_decision.allowed is False
    assert withdrawn_decision.code == "CONSENT_REQUIRED"


def test_disclosure_channel_template_recipient_never_share_and_no_fallback():
    dataset = generate()
    clock = Clock(datetime(2026, 12, 10, 10, 0, tzinfo=GST))
    audit = AuditLog(clock=clock)
    service = disclosure_service(audit, clock=clock)
    actor = make_actor()
    recipient, family_id = recipient_for(dataset)
    service.register_consent(actor, active_consent(dataset, actor=actor, recipient=recipient))
    consent_wa = active_consent(
        dataset, actor=actor, recipient=recipient, channel="whatsapp_business", consent_id="con-wa"
    )
    service.register_consent(actor, consent_wa)

    unverified_channel = service.evaluate(
        actor, _request(actor, recipient, family_id, channel="sms")
    )
    assert unverified_channel.allowed is False
    assert unverified_channel.code == "CHANNEL_NOT_VERIFIED"
    assert unverified_channel.channel == "sms"

    template = service.evaluate(
        actor, _request(actor, recipient, family_id, template_id="unknown_template")
    )
    assert template.allowed is False
    assert template.code == "TEMPLATE_NOT_APPROVED"

    no_fallback = service.evaluate(
        actor, _request(actor, recipient, family_id, channel="outlook")
    )
    assert no_fallback.allowed is False
    assert no_fallback.code == "TEMPLATE_NOT_APPROVED"
    assert no_fallback.channel == "outlook"

    unverified_recipient = service.evaluate(
        actor,
        _request(
            actor,
            replace(recipient, verified=False),
            family_id,
        ),
    )
    assert unverified_recipient.allowed is False
    assert unverified_recipient.code == "UNVERIFIED_RECIPIENT"

    staff_recipient = service.evaluate(
        actor,
        _request(actor, replace(recipient, recipient_type="staff"), family_id),
    )
    assert staff_recipient.allowed is False
    assert staff_recipient.code == "UNVERIFIED_RECIPIENT"

    never_share = service.evaluate(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            content="Safeguarding detail must not leave the school.",
        ),
    )
    assert never_share.allowed is False
    assert never_share.code == "DISCLOSURE_BLOCKED"
    assert never_share.sensitivity.value == "never_share"

    wrong_list = service.evaluate(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            authorized_recipient_ids=("syn-grd-alpha-999",),
        ),
    )
    assert wrong_list.allowed is False
    assert wrong_list.code == "DISCLOSURE_BLOCKED"

    wrong_family = service.evaluate(
        actor,
        _request(
            actor,
            replace(recipient, family_id="syn-fam-alpha-999"),
            family_id,
        ),
    )
    assert wrong_family.allowed is False
    assert wrong_family.code == "DISCLOSURE_BLOCKED"

    # Recipient-scoped never-share list blocks.
    never_share_policy = disclosure_policy_for(actor, never_share_recipient_ids=frozenset({recipient.recipient_id}))
    service2 = DisclosureService(
        audit=AuditLog(clock=clock),
        policies={actor.school_id: never_share_policy},
        clock=clock,
    )
    service2.register_consent(actor, active_consent(dataset, actor=actor, recipient=recipient))
    blocked = service2.evaluate(actor, _request(actor, recipient, family_id))
    assert blocked.allowed is False
    assert blocked.code == "DISCLOSURE_BLOCKED"

    # Cross-tenant requests and recipients fail closed.
    cross = service.evaluate(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            group_id="other-group",
        ),
    )
    assert cross.allowed is False
    assert cross.code == "TENANT_DENIED"
    beta_recipient = replace(
        recipient,
        group_id="syn-group-001",
        school_id="syn-school-beta",
        family_id="syn-fam-beta-000",
    )
    cross_recipient = service.evaluate(
        actor, _request(actor, beta_recipient, family_id)
    )
    assert cross_recipient.allowed is False
    assert cross_recipient.code == "UNVERIFIED_RECIPIENT"


def disclosure_policy_for(actor, **overrides):
    defaults = {
        "verified_channels": ("gmail", "outlook", "whatsapp_business"),
        "approved_templates": (
            ("gmail", "attendance_notice"),
            ("whatsapp_business", "attendance_notice"),
        ),
        "never_share_terms": ("safeguarding",),
        "needs_consent_terms": ("clinic",),
    }
    defaults.update(overrides)
    return DisclosurePolicy(**defaults)


def test_disclosure_curfew_and_audited_urgent_compliance_bypass():
    dataset = generate()
    clock = Clock(datetime(2026, 12, 10, 19, 59, tzinfo=GST))
    audit = AuditLog(clock=clock)
    service = disclosure_service(audit, clock=clock)
    actor = make_actor()
    recipient, family_id = recipient_for(dataset)
    service.register_consent(actor, active_consent(dataset, actor=actor, recipient=recipient))
    request = _request(actor, recipient, family_id, issue_key="curfew-test")

    allowed = service.evaluate(actor, request)
    assert allowed.allowed is True

    clock.now = datetime(2026, 12, 10, 20, 0, tzinfo=GST)
    blocked = service.evaluate(
        actor, replace(request, issue_key="curfew-blocked", request_id="req-blocked")
    )
    assert blocked.allowed is False
    assert blocked.code == "CURFEW_BLOCKED"
    assert blocked.refusal is not None
    assert "CURFEW_BLOCKED" not in blocked.refusal.message
    assert "curfew" in blocked.refusal.message.lower()

    clock.now = datetime(2026, 12, 11, 6, 59, tzinfo=GST)
    early = service.evaluate(actor, replace(request, issue_key="curfew-early"))
    assert early.allowed is False and early.code == "CURFEW_BLOCKED"

    clock.now = datetime(2026, 12, 11, 7, 0, tzinfo=GST)
    morning = service.evaluate(actor, replace(request, issue_key="curfew-morning"))
    assert morning.allowed is True

    clock.now = datetime(2026, 12, 11, 20, 30, tzinfo=GST)
    bypass = service.evaluate(
        actor,
        replace(
            request,
            issue_key="curfew-bypass",
            request_id="req-bypass",
            bypass=URGENT_COMPLIANCE,
        ),
    )
    assert bypass.allowed is True
    assert bypass.bypass_used is True
    assert audit.count("curfew.bypass") == 1
    bypass_event = audit.find(
        group_id=actor.group_id,
        school_id=actor.school_id,
        event_type="curfew.bypass",
    )[0]
    assert bypass_event.payload["reason"] == URGENT_COMPLIANCE
    assert bypass_event.payload["channel"] == "gmail"

    bad_bypass = service.evaluate(
        actor,
        replace(request, issue_key="curfew-bad", bypass="just_because"),
    )
    assert bad_bypass.allowed is False
    assert bad_bypass.code == "CURFEW_BLOCKED"

    service_actor = make_actor(
        actor_type="service",
        roles=("attendance_officer",),
        actor_id="syn-service-comms",
    )
    service_bypass = service.evaluate(
        service_actor,
        replace(
            request,
            issue_key="curfew-service-bypass",
            bypass=URGENT_COMPLIANCE,
        ),
    )
    assert service_bypass.allowed is False
    assert service_bypass.code == "CURFEW_BLOCKED"
    assert audit.verify_chain()


def test_classify_content_sensitivity():
    policy = disclosure_policy_for(make_actor())
    assert classify_content("regular attendance reminder", policy).value == "shareable"
    assert classify_content("clinic follow-up note", policy).value == "needs_consent"
    assert classify_content("SAFEGUARDING referral", policy).value == "never_share"
