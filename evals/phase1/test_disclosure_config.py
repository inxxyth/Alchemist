"""Phase 1 P1.4 — per-school disclosure config, Arabic-ready refusals and scrub."""

from __future__ import annotations

from datetime import datetime, timezone

from agent_core.model_gateway import ModelGateway
from agent_core.refusal import _TRANSLATIONS, refuse, supported_codes
from evals.phase0.helpers import (
    Clock,
    active_consent,
    disclosure_policy,
    make_actor,
    recipient_for,
)
from evals.synthetic import AS_OF, generate
from gate.audit import AuditLog
from gate.disclosure import (
    DisclosurePolicy,
    DisclosureService,
    OutboundRequest,
    URGENT_COMPLIANCE,
)


class RecordingModelTransport:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def send(self, *, model, prompt, timeout, headers) -> str:
        self.prompts.append(prompt)
        return "deterministic reply"


def _request(actor, recipient, family_id, *, issue_key, bypass=None, channel="gmail"):
    return OutboundRequest(
        group_id=actor.group_id,
        school_id=actor.school_id,
        channel=channel,
        template_id="attendance_notice",
        content="Please contact the school about your child's attendance.",
        family_id=family_id,
        recipients=(recipient,),
        issue_key=issue_key,
        authorized_recipient_ids=(recipient.recipient_id,),
        bypass=bypass,
        request_id=f"req-{issue_key}",
    )


def _policy(**overrides) -> DisclosurePolicy:
    return disclosure_policy(**overrides)


def test_curfew_and_timezone_are_configurable_per_school_and_audited():
    dataset = generate()
    alpha = make_actor(roles=("attendance_officer",))
    beta = make_actor(school_key="beta", roles=("attendance_officer",))
    beta_policy = _policy(
        timezone="Europe/London",
        curfew_start=datetime.strptime("18:00", "%H:%M").time(),
        curfew_end=datetime.strptime("06:00", "%H:%M").time(),
    )
    # 20:30 in Dubai is inside the default curated window; 16:30 in London is not.
    inside_alpha = datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc)
    clock = Clock(inside_alpha)
    audit = AuditLog(clock=clock)
    service = DisclosureService(
        audit=audit,
        policies={
            "syn-school-alpha": _policy(),
            "syn-school-beta": beta_policy,
        },
        clock=clock,
    )
    alpha_recipient, alpha_family = recipient_for(dataset, school_key="alpha", family_index=0)
    beta_recipient, beta_family = recipient_for(dataset, school_key="beta", family_index=0)
    service.register_consent(
        alpha,
        active_consent(dataset, actor=alpha, recipient=alpha_recipient, consent_id="con-alpha-1"),
    )
    service.register_consent(
        beta,
        active_consent(dataset, actor=beta, recipient=beta_recipient, consent_id="con-beta-1"),
    )

    blocked = service.evaluate(
        alpha,
        _request(alpha, alpha_recipient, alpha_family, issue_key="alpha-curfew"),
    )
    assert blocked.allowed is False
    assert blocked.code == "CURFEW_BLOCKED"
    assert blocked.refusal is not None and "CURFEW_BLOCKED" not in blocked.refusal.message

    allowed_beta = service.evaluate(
        beta,
        _request(beta, beta_recipient, beta_family, issue_key="beta-day"),
    )
    assert allowed_beta.allowed is True
    assert allowed_beta.scrubbed_content

    # 05:30 London (curfew 18:00-06:00) is inside; 09:30 Dubai is outside.
    london_curfew = datetime(2026, 12, 10, 5, 30, tzinfo=timezone.utc)
    blocked_london = service.evaluate(
        beta,
        _request(beta, beta_recipient, beta_family, issue_key="beta-night"),
        now=london_curfew,
    )
    assert blocked_london.allowed is False
    assert blocked_london.code == "CURFEW_BLOCKED"

    # Named staff urgent bypass is explicit, succeeds, and is audited.
    bypassed = service.evaluate(
        alpha,
        _request(
            alpha,
            alpha_recipient,
            alpha_family,
            issue_key="alpha-urgent",
            bypass=URGENT_COMPLIANCE,
        ),
    )
    assert bypassed.allowed is True and bypassed.bypass_used is True
    bypass_events = [
        e for e in audit.events() if e.event_type == "curfew.bypass"
    ]
    assert len(bypass_events) == 1
    assert bypass_events[0].payload["reason"] == URGENT_COMPLIANCE

    # Non-staff cannot use the urgent bypass.
    external = make_actor(actor_type="external_recipient", roles=("principal",))
    # external actor fails policy role checks only at approval; disclosure still
    # refuses non-staff bypass on the same tenant and recipient.
    external_block = service.evaluate(
        external,
        _request(
            external,
            alpha_recipient,
            alpha_family,
            issue_key="alpha-external-bypass",
            bypass=URGENT_COMPLIANCE,
        ),
    )
    assert external_block.allowed is False
    assert external_block.code == "CURFEW_BLOCKED"


def test_consent_is_tracked_per_channel_and_pii_scrubbed_before_model_call():
    dataset = generate()
    actor = make_actor(roles=("attendance_officer",))
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    service = DisclosureService(
        audit=audit,
        policies={"syn-school-alpha": _policy()},
        clock=clock,
    )
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=1)
    service.register_consent(
        actor,
        active_consent(
            dataset,
            actor=actor,
            recipient=recipient,
            channel="gmail",
            consent_id="con-gmail",
        ),
    )
    gmail = service.evaluate(actor, _request(actor, recipient, family_id, issue_key="consent-gmail"))
    assert gmail.allowed is True
    whatsapp = service.evaluate(
        actor,
        _request(
            actor,
            recipient,
            family_id,
            issue_key="consent-whatsapp",
            channel="whatsapp_business",
        ),
    )
    assert whatsapp.allowed is False
    assert whatsapp.code == "CONSENT_REQUIRED"

    transport = RecordingModelTransport()
    gateway = ModelGateway(
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "on"},
        audit=audit,
        clock=clock,
    )
    raw_prompt = (
        "Summarise outreach for guardian.alpha.000@example.invalid "
        "phone +971500000042 Emirates ID 784-1990-1234567-1"
    )
    response = gateway.complete(raw_prompt, actor=actor, task_id="p1.4-scrub")
    assert response.redaction_count >= 3
    assert len(transport.prompts) == 1
    sanitized = transport.prompts[0]
    for raw in (
        "guardian.alpha.000@example.invalid",
        "+971500000042",
        "784-1990-1234567-1",
    ):
        assert raw not in sanitized
    scrub_events = [
        e
        for e in audit.events()
        if e.event_type == "pii.redacted"
        and e.payload.get("context") == "external_model"
    ]
    assert len(scrub_events) == 1


def test_refusal_translator_keeps_arabic_ready_keys_and_plain_english():
    assert set(_TRANSLATIONS["en"]) == set(_TRANSLATIONS["ar"]) == set(supported_codes())
    # Phase 2 wires Arabic; English remains the default and unknown locales fall back.
    envelope = refuse(
        "CURFEW_BLOCKED",
        missing=("a send time outside curfew",),
        next_steps=("Schedule after 07:00 local time",),
        locale="ar",
    )
    assert envelope.code == "CURFEW_BLOCKED"
    assert envelope.message
    assert "CURFEW_BLOCKED" not in envelope.message
    assert "المطلوب" in envelope.message
    assert "ما يمكنك تجربته" in envelope.message
    assert any("\u0600" <= ch <= "\u06ff" for ch in envelope.message)
    fallback = refuse(
        "CURFEW_BLOCKED",
        missing=("a send time outside curfew",),
        next_steps=("Schedule after 07:00 local time",),
        locale="fr",
    )
    assert "What's missing" in fallback.message
    assert "What you can try" in fallback.message
