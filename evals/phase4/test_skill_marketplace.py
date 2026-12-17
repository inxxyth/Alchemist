"""P4.1 — skill marketplace packs, signing, quarantine, sharing and curation."""

from __future__ import annotations

from dataclasses import replace

import pytest

from domain_engines.skills.engine import SkillRegistry
from domain_engines.skills.marketplace import (
    MarketplaceError,
    MarketplaceService,
    MarketplaceSigner,
)
from domain_engines.skills.p0 import P0_SKILLS
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def _service():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    rewards: list[dict] = []
    service = MarketplaceService(
        audit=audit,
        signer=MarketplaceSigner(key="phase4-synthetic-marketplace-signing-key"),
        clock=clock,
        reward_hook=rewards.append,
    )
    return clock, audit, service, rewards


def test_marketplace_signs_quarantines_certifies_and_installs_draft_only():
    clock, audit, service, rewards = _service()
    alpha = make_actor(school_key="alpha", roles=("principal",), actor_id="syn-alpha-lead")
    beta = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta-lead")
    registry_alpha = SkillRegistry(audit=audit, clock=clock)
    registry_beta = SkillRegistry(audit=audit, clock=clock)
    package = P0_SKILLS[0]
    registry_alpha.register(alpha, replace(package, owner_actor_id=alpha.actor_id), now=clock())

    pack = service.export_pack(
        alpha,
        registry_alpha,
        [package.skill_id],
        pack_id="pack.attendance.core",
        version="1.0.0",
        title="Synthetic attendance pack",
        scope="school",
        provenance={"publisher": "synthetic-partner", "change_note": "initial pack"},
        now=clock(),
    )
    assert pack.digest and pack.signature and pack.key_id
    assert pack.skills[0].skill_id == package.skill_id

    # Packs land quarantined and cannot be installed or certified before scanning.
    imported = service.import_pack(beta, pack, now=clock())
    assert imported.status == "quarantined"
    with pytest.raises(MarketplaceError) as exc:
        service.install_pack(beta, pack.pack_id, pack.version, registry_beta, now=clock())
    assert exc.value.code == "NOT_CERTIFIED"

    scanned = service.scan_import(beta, pack.pack_id, pack.version, now=clock())
    assert scanned.status == "scanned" and scanned.findings == ()
    certified = service.certify_pack(beta, pack.pack_id, pack.version, now=clock())
    assert certified.status == "certified"
    assert certified.certified_by == beta.actor_id
    assert certified.certified_at == clock().isoformat()

    installed = service.install_pack(
        beta, pack.pack_id, pack.version, registry_beta, now=clock()
    )
    assert len(installed) == 1
    record = installed[0]
    assert record.status == "draft"
    assert record.package.activated is False and record.package.scheduled is False
    assert record.package.group_id == beta.group_id
    assert record.package.school_id == beta.school_id
    assert record.package.provenance["marketplace_pack_id"] == pack.pack_id
    assert record.package.provenance["origin_school_id"] == alpha.school_id
    assert record.package.protected_core is True

    # Curator telemetry fires the reward hook and is audited.
    assert rewards and rewards[0]["event"] == "install"
    assert rewards[0]["reward_points"] > 0
    adopted = service.record_telemetry(
        beta, pack.pack_id, pack.version, event="adopted", now=clock()
    )
    assert adopted["reward_points"] > rewards[0]["reward_points"]
    assert rewards[-1]["event"] == "adopted"
    event_types = [e.event_type for e in audit.for_tenant(beta.group_id, beta.school_id)]
    assert "marketplace.imported" in event_types
    assert "marketplace.certified" in event_types
    assert "marketplace.installed" in event_types
    assert "marketplace.telemetry_recorded" in event_types

    # Protected core skills cannot be overwritten by a marketplace install.
    with pytest.raises(MarketplaceError) as exc:
        service.install_pack(beta, pack.pack_id, pack.version, registry_beta, now=clock())
    assert exc.value.code == "PROTECTED_CORE"


def test_marketplace_rejects_tampered_and_unsafe_packs():
    clock, audit, service, _rewards = _service()
    alpha = make_actor(school_key="alpha", roles=("principal",), actor_id="syn-alpha-lead")
    beta = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta-lead")
    registry_alpha = SkillRegistry(audit=audit, clock=clock)
    registry_beta = SkillRegistry(audit=audit, clock=clock)
    package = P0_SKILLS[1]
    registry_alpha.register(alpha, replace(package, owner_actor_id=alpha.actor_id), now=clock())
    pack = service.export_pack(
        alpha,
        registry_alpha,
        [package.skill_id],
        pack_id="pack.grades.demo",
        version="0.1.0",
        title="Synthetic grades pack",
        scope="school",
        now=clock(),
    )
    with pytest.raises(MarketplaceError) as exc:
        service.import_pack(beta, replace(pack, title="Tampered title"), now=clock())
    assert exc.value.code == "SIGNATURE_INVALID"

    # A scanned pack containing PII/secrets stays quarantined and uncertifiable.
    unsafe = replace(
        P0_SKILLS[2],
        skill_id="grades.unsafe_pack",
        protected_core=False,
        files={"notes.txt": "contact parent@example.invalid"},
    )
    registry_alpha.register(alpha, replace(unsafe, owner_actor_id=alpha.actor_id), now=clock())
    unsafe_pack = service.export_pack(
        alpha,
        registry_alpha,
        [unsafe.skill_id],
        pack_id="pack.grades.unsafe",
        version="0.1.0",
        title="Synthetic unsafe pack",
        scope="school",
        now=clock(),
    )
    imported = service.import_pack(beta, unsafe_pack, now=clock())
    assert imported.status == "quarantined"
    scanned = service.scan_import(beta, unsafe_pack.pack_id, unsafe_pack.version, now=clock())
    assert scanned.status == "quarantined"
    assert scanned.findings
    with pytest.raises(MarketplaceError) as exc:
        service.certify_pack(beta, unsafe_pack.pack_id, unsafe_pack.version, now=clock())
    assert exc.value.code == "SCAN_FAILED"
    with pytest.raises(MarketplaceError) as exc:
        service.install_pack(
            beta, unsafe_pack.pack_id, unsafe_pack.version, registry_beta, now=clock()
        )
    assert exc.value.code == "NOT_CERTIFIED"


def test_group_sharing_is_group_scoped_and_explicit():
    clock, audit, service, _rewards = _service()
    alpha = make_actor(school_key="alpha", roles=("principal",), actor_id="syn-alpha-lead")
    director = make_actor(
        school_key="alpha", roles=("group_director",), actor_id="syn-group-director"
    )
    beta = make_actor(school_key="beta", roles=("principal",), actor_id="syn-beta-lead")
    other_group = make_actor(
        school_key="alpha",
        roles=("group_director",),
        actor_id="syn-other-director",
        group_id="syn-group-other",
    )
    registry_alpha = SkillRegistry(audit=audit, clock=clock)
    package = P0_SKILLS[3]
    registry_alpha.register(alpha, replace(package, owner_actor_id=alpha.actor_id), now=clock())
    pack = service.export_pack(
        alpha,
        registry_alpha,
        [package.skill_id],
        pack_id="pack.reports.group",
        version="1.0.0",
        title="Synthetic reports pack",
        scope="group",
        now=clock(),
    )

    with pytest.raises(MarketplaceError) as exc:
        service.share_with_group(
            beta, pack, target_school_ids=("syn-school-alpha",), now=clock()
        )
    assert exc.value.code == "AUTHORIZATION_DENIED"

    shared = service.share_with_group(
        director, pack, target_school_ids=("syn-school-beta",), now=clock()
    )
    assert shared["target_school_ids"] == ("syn-school-beta",)

    beta_catalog = service.group_catalog(beta)
    assert [item["pack_id"] for item in beta_catalog] == ["pack.reports.group"]
    assert service.group_catalog(other_group) == ()
    with pytest.raises(MarketplaceError) as exc:
        service.import_shared_pack(other_group, pack.pack_id, pack.version, now=clock())
    assert exc.value.code == "NOT_SHARED"

    imported = service.import_shared_pack(beta, pack.pack_id, pack.version, now=clock())
    assert imported.status == "quarantined"
    assert imported.imported_by == beta.actor_id
    event_types = [e.event_type for e in audit.for_tenant(director.group_id, director.school_id)]
    assert "marketplace.shared_to_group" in event_types
