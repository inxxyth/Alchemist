"""P5.23 skills productionization: reflection, eval runner, slash API, signer."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from alan_platform.settings import ENTERPRISE_SKILLS_V1
from alan_platform.tenancy import TenantViolation
from domain_engines.memory.service import VerifiedOutcome
from domain_engines.skills.engine import SkillRegistry
from domain_engines.skills.marketplace import MarketplaceError
from domain_engines.skills.production import (
    MARKETPLACE_KEY_ENV,
    SkillEvalRunner,
    SkillReflectionWorker,
    marketplace_signer_from_env,
    marketplace_signer_status,
)
from evals.phase0.helpers import make_actor
from gate.audit import AuditLog

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


def _actor(roles=("principal",)):
    return make_actor(
        school_key="alpha",
        roles=roles,
        actor_id="syn-actor-alpha-principal",
        scopes=("school:syn-school-alpha", "attendance", "grades", "reports"),
    )


def _outcome(
    text: str, *, case_id: str = "attendance_followup", verified: bool = True,
    evidence=("ev-1",), outcome_id: str = "out-1",
):
    return VerifiedOutcome(
        outcome_id=outcome_id,
        case_id=case_id,
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        verified=verified,
        outcome_text=text,
        evidence_ids=tuple(evidence),
        verified_by="syn-actor-alpha-principal",
        created_at=NOW.isoformat(),
    )


def test_reflection_worker_suggests_draft_only_on_repeated_verified_work():
    audit = AuditLog(clock=lambda: NOW)
    registry = SkillRegistry(audit=audit, clock=lambda: NOW)
    worker = SkillReflectionWorker(registry=registry, audit=audit, threshold=2, clock=lambda: NOW)
    actor = _actor()
    before = {record.package.skill_id for record in registry.list(actor)}

    outcome = _outcome("Draft attendance follow-up letters for review.")
    assert worker.observe(actor, outcome, now=NOW) is None
    assert worker.observe(actor, outcome, now=NOW) is None
    assert worker.observe(actor, _outcome("unverified outcome", verified=False), now=NOW) is None
    record = worker.observe(
        actor, _outcome("Draft attendance follow-up letters for review.", outcome_id="out-2"),
        now=NOW,
    )
    assert record is not None
    assert record.status == "draft"
    assert record.package.status == "draft"
    assert record.package.activated is False
    assert record.package.scheduled is False
    assert record.package.autonomy_ceiling == "L1"
    assert record.package.provenance["origin"] == "verified_outcome_reflection"
    assert record.package.provenance["verified_outcome_count"] == 2
    assert record.package.provenance["source_refs"] == ["ev-1"]
    assert record.eval_report is not None
    assert record.package.skill_id not in before
    # No second suggestion for the same workflow key.
    assert worker.observe(actor, _outcome("Draft attendance follow-up letters for review."), now=NOW) is None
    assert sum(1 for item in registry.list(actor) if item.package.skill_id not in before) == 1

    # Tenant boundary is enforced for outcomes.
    foreign = make_actor(school_key="beta", roles=("principal",), actor_id="syn-actor-beta-principal")
    with pytest.raises(TenantViolation):
        worker.observe(foreign, _outcome("Draft attendance follow-up letters for review."), now=NOW)

    # Unsafe reflection text is refused and never drafted.
    pii_outcome = _outcome(
        "Email parent@example.invalid about attendance", case_id="pii_case", outcome_id="out-pii",
    )
    with pytest.raises(Exception):
        worker.observe(actor, pii_outcome, now=NOW)
    assert all("pii_case" not in item.package.skill_id for item in registry.list(actor))


def test_eval_runner_records_report_without_promoting():
    audit = AuditLog(clock=lambda: NOW)
    registry = SkillRegistry(audit=audit, clock=lambda: NOW)
    actor = _actor()
    worker = SkillReflectionWorker(registry=registry, audit=audit, threshold=2, clock=lambda: NOW)
    worker.observe(actor, _outcome("Review attendance exceptions."))
    record = worker.observe(actor, _outcome("Review attendance exceptions.", outcome_id="out-2"))
    assert record is not None
    runner = SkillEvalRunner(registry=registry, audit=audit, clock=lambda: NOW)
    result = runner.run(actor, record.package.skill_id, now=NOW)
    assert result.valid is True
    assert result.skill_id == record.package.skill_id
    assert result.report["valid"] is True
    assert all(row["passed"] for row in result.report["eval_results"])
    # Eval run never activates or promotes the skill.
    fresh = registry.get(actor, record.package.skill_id)
    assert fresh.status == "draft"
    assert fresh.package.activated is False

    with pytest.raises(PermissionError):
        runner.run(
            make_actor(school_key="alpha", roles=("principal",), actor_id="x", actor_type="external_recipient"),
            record.package.skill_id,
            now=NOW,
        )


def test_marketplace_signer_env_config_is_secretless_and_fails_closed():
    assert marketplace_signer_from_env({}) is None
    status = marketplace_signer_status({MARKETPLACE_KEY_ENV: "super-secret-signing-key-123456"})
    assert status["configured"] is True
    assert "super-secret-signing-key-123456" not in str(status)
    signer = marketplace_signer_from_env(
        {MARKETPLACE_KEY_ENV: "super-secret-signing-key-123456", "MSOE_MARKETPLACE_KEY_ID": "key-prod-1"}
    )
    assert signer is not None
    assert signer.key_id == "key-prod-1"
    assert "super-secret" not in repr(signer)
    signature = signer.sign({"pack_id": "p1"})
    assert signer.verify({"pack_id": "p1"}, signature) is True
    assert signer.verify({"pack_id": "p2"}, signature) is False
    with pytest.raises(MarketplaceError):
        marketplace_signer_from_env({MARKETPLACE_KEY_ENV: "too-short"})


def test_production_thread_messages_handle_skill_slash_commands():
    from evals.phase5.test_p5_6_workspace_routes import _alpha, _app, _client, _create_chat_thread, _settings

    app, _ = _app(_settings(ENTERPRISE_SKILLS_V1), actors={"alpha": _alpha()})
    client = _client(app, "alpha")
    thread = _create_chat_thread(client)
    thread_id = thread["thread_id"]

    listed = client.post(
        f"/api/enterprise/v1/threads/{thread_id}/messages",
        json={"content": "/skills"},
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["slash_command"]["kind"] == "skill_list"
    assert body["status"] == "ok"
    assert isinstance(body["slash_command"]["skills"], list)
    assert body["slash_command"]["message"]

    refused = client.post(
        f"/api/enterprise/v1/threads/{thread_id}/messages",
        json={"content": "/create skill Unsafe draft"},
    )
    assert refused.status_code == 200, refused.text
    refused_body = refused.json()
    assert refused_body["status"] == "refused"
    assert refused_body["slash_command"]["kind"] == "refused"
    assert refused_body["slash_command"]["refusal"]["code"] != ""
    assert "verified conversation" in refused_body["message"].lower()
    assert "SKILL_INVALID" not in refused_body["message"]
