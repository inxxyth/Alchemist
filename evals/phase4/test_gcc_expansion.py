"""P4.5 — GCC regional config, dialects, residency, partners and regulator Policy MCP."""

from __future__ import annotations

from datetime import date

import pytest

from alan_platform.gcc import (
    COUNTRY_PROFILES,
    GccError,
    PartnerDirectory,
    RegionalConfigService,
    RegulatorConnector,
    RegulatorPolicyRouter,
    dialect_profile,
    residency_options,
    resolve_dialect,
)
from alan_platform.tenancy import TenantViolation
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate


class FakePolicyRequest:
    def __init__(self, response):
        self.response = response
        self.calls: list[dict] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float):
        self.calls.append({"url": url, "headers": dict(headers), "timeout": timeout})
        return self.response


def test_regional_config_defaults_dialects_and_tenant_isolation():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    service = RegionalConfigService(audit=audit, clock=clock)
    principal = make_actor(roles=("principal",), actor_id="syn-riyadh-principal")
    director = make_actor(roles=("group_director",), actor_id="syn-gcc-director")
    beta = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta-principal")
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")

    sa = service.configure(
        director,
        school_id=principal.school_id,
        country_code="SA",
        now=clock(),
    )
    assert sa.timezone == "Asia/Riyadh"
    assert sa.locale == "ar" and sa.dialect == "ar-sa"
    assert sa.school_days == (0, 1, 2, 3, 6)
    assert sa.weekend_days == (4, 5)
    assert sa.currency == "SAR"
    assert sa.residency_region == "sa-central"
    assert service.config(principal, school_id=principal.school_id).country_code == "SA"
    rhythm_sa = service.rhythm(principal, school_id=principal.school_id)
    assert rhythm_sa.is_school_day(date(2026, 12, 13)) is True  # Sunday
    assert rhythm_sa.is_school_day(date(2026, 12, 11)) is False  # Friday

    uae = service.configure(
        director,
        school_id="syn-school-uae",
        country_code="AE",
        now=clock(),
    )
    assert uae.timezone == "Asia/Dubai"
    assert uae.school_days == (0, 1, 2, 3, 4)
    assert uae.weekend_days == (5, 6)
    assert uae.currency == "AED"
    rhythm_uae = service.rhythm(director, school_id="syn-school-uae")
    assert rhythm_uae.is_school_day(date(2026, 12, 13)) is False  # Sunday

    overridden = service.configure(
        director,
        school_id="syn-school-override",
        country_code="QA",
        curfew_start="21:30",
        curfew_end="06:00",
        residency_region="qatar-doha",
        now=clock(),
    )
    assert overridden.curfew_start == "21:30" and overridden.curfew_end == "06:00"
    assert overridden.dialect == "ar-qa" and overridden.residency_region == "qatar-doha"
    assert service.config(director, school_id="syn-school-override").country_code == "QA"

    with pytest.raises(TenantViolation):
        service.config(beta, school_id=principal.school_id)
    with pytest.raises(GccError) as exc:
        service.configure(teacher, school_id=teacher.school_id, country_code="AE", now=clock())
    assert exc.value.code == "AUTHORIZATION_DENIED"
    with pytest.raises(GccError) as exc:
        service.configure(director, school_id="syn-school-bad", country_code="XX", now=clock())
    assert exc.value.code == "INVALID_INPUT"

    profile = dialect_profile("ar-ae")
    assert profile["base_locale"] == "ar"
    assert profile["direction"] == "rtl"
    assert profile["fallback"] == "ar"
    assert profile["dialect"] == "ar-ae"
    assert resolve_dialect("ar-kw") == "ar-kw"
    assert resolve_dialect("ar-unknown") == "ar"
    assert resolve_dialect("en") == "en"

    options = residency_options("SA")
    assert options["country_code"] == "SA"
    assert options["data_regions"] == ("sa-central",)
    assert options["status"] == "synthetic-not-provisioned"
    assert options["external_route_requires_zdr"] is True
    with pytest.raises(GccError):
        residency_options("XX")
    assert set(COUNTRY_PROFILES) == {"AE", "SA", "QA", "KW", "BH", "OM"}


def test_regulator_policy_router_uses_injected_credentials_and_fails_closed():
    dataset = generate()
    fixture = dataset.policy_fixtures[0]
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    actor = make_actor(roles=("principal",), actor_id="syn-gcc-admin")
    fake_request = FakePolicyRequest(fixture.transport_response())
    router = RegulatorPolicyRouter(
        audit=audit,
        credentials={
            "SYNTHETIC_SA_POLICY_TOKEN": lambda: "phase4-synthetic-sa-token",
        },
        request_json=fake_request,
        clock=clock,
    )
    connector = RegulatorConnector(
        regulator_id="moe-sa",
        country_code="SA",
        display_name="Synthetic Saudi regulator",
        base_url="https://policy-sa.example.invalid/mcp",
        token_env_name="SYNTHETIC_SA_POLICY_TOKEN",
        document_namespaces=("attendance", "safeguarding"),
    )
    router.register(actor, connector, now=clock())
    assert router.connectors_for_country("SA") == (connector,)

    clause_id = fixture.clauses[0]["clause_id"]
    answer = router.answer(
        "moe-sa", fixture.document_id, clause_id, now=clock()
    )
    assert answer.available is True
    assert answer.citation is not None
    assert answer.citation.source == fixture.source
    assert len(fake_request.calls) == 1
    assert fake_request.calls[0]["url"].startswith(
        "https://policy-sa.example.invalid/mcp/policies/"
    )
    assert fake_request.calls[0]["headers"]["Authorization"] == "Bearer phase4-synthetic-sa-token"
    assert "phase4-synthetic-sa-token" not in repr(router)

    missing = RegulatorConnector(
        regulator_id="moe-qa",
        country_code="QA",
        display_name="Synthetic Qatar regulator",
        base_url="https://policy-qa.example.invalid/mcp",
        token_env_name="MISSING_QA_POLICY_TOKEN",
        document_namespaces=("attendance",),
    )
    router.register(actor, missing, now=clock())
    unavailable = router.answer(
        "moe-qa", fixture.document_id, clause_id, now=clock()
    )
    assert unavailable.available is False
    assert unavailable.refusal is not None
    assert unavailable.refusal.code == "POLICY_MCP_UNAVAILABLE"
    assert "POLICY_MCP_UNAVAILABLE" not in unavailable.refusal.message

    with pytest.raises(GccError) as exc:
        router.register(
            actor,
            RegulatorConnector(
                regulator_id="moe-bad",
                country_code="AE",
                display_name="Insecure",
                base_url="http://policy-bad.example.invalid/mcp",
                token_env_name="BAD_TOKEN",
                document_namespaces=("attendance",),
            ),
            now=clock(),
        )
    assert exc.value.code == "INVALID_INPUT"
    with pytest.raises(GccError) as exc:
        router.register(
            actor,
            RegulatorConnector(
                regulator_id="moe-secret",
                country_code="AE",
                display_name="Secret literal",
                base_url="https://policy-secret.example.invalid/mcp",
                token_env_name="Bearer synthetic-secret-value",
                document_namespaces=("attendance",),
            ),
            now=clock(),
        )
    assert exc.value.code == "INVALID_INPUT"
    with pytest.raises(GccError) as exc:
        router.answer("unknown-regulator", fixture.document_id, clause_id, now=clock())
    assert exc.value.code == "UNKNOWN_REGULATOR"


def test_partner_directory_is_tenant_scoped_and_rejects_secret_literals():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    directory = PartnerDirectory(audit=audit, clock=clock)
    director = make_actor(
        roles=("group_director",), actor_id="syn-group-director"
    )
    teacher = make_actor(roles=("teacher",), actor_id="syn-teacher")
    other = make_actor(
        school_key="alpha",
        roles=("group_director",),
        actor_id="syn-other-director",
        group_id="syn-group-other",
    )
    partner = directory.register(
        director,
        partner_id="partner-syn-sa-001",
        name="Synthetic Riyadh Partner",
        country_code="SA",
        capabilities=("local-support", "arabic-training"),
        contact_env_name="PARTNER_SA_CONTACT",
        dpa_signed=True,
        residency_attested=True,
        now=clock(),
    )
    assert partner["status"] == "verified"
    assert partner["country_code"] == "SA"
    assert directory.partners(director, country_code="SA") == (partner,)
    assert directory.partners(other) == ()

    pending = directory.register(
        director,
        partner_id="partner-syn-qa-001",
        name="Synthetic Doha Partner",
        country_code="QA",
        capabilities=("implementation",),
        contact_env_name="PARTNER_QA_CONTACT",
        dpa_signed=False,
        residency_attested=True,
        now=clock(),
    )
    assert pending["status"] == "pending"
    assert len(directory.partners(director, verified_only=True)) == 1

    with pytest.raises(GccError) as exc:
        directory.register(
            teacher,
            partner_id="partner-syn-bad-role",
            name="Synthetic Unauthorised",
            country_code="AE",
            capabilities=("support",),
            contact_env_name="PARTNER_AE_CONTACT",
            dpa_signed=True,
            residency_attested=True,
            now=clock(),
        )
    assert exc.value.code == "AUTHORIZATION_DENIED"
    with pytest.raises(GccError) as exc:
        directory.register(
            director,
            partner_id="partner-syn-secret",
            name="Synthetic Secret Literal",
            country_code="AE",
            capabilities=("support",),
            contact_env_name="sk-syntheticsecretvalue123",
            dpa_signed=True,
            residency_attested=True,
            now=clock(),
        )
    assert exc.value.code == "INVALID_INPUT"
    assert directory.partners(director)
    assert audit.find(
        group_id=director.group_id,
        school_id=director.school_id,
        event_type="gcc.partner_registered",
    )
