"""P3.3 — deployment profiles, BYOK envelope and Bridge hardening."""

from __future__ import annotations

from datetime import timedelta

import pytest

from alan_platform.deployment import (
    DEFAULT_PROFILES,
    ByokKeyManager,
    DeploymentConfig,
    DeploymentError,
    DeploymentProfile,
    SyntheticKms,
    validate_deployment_profile,
)
from connectors.bridge.hardening import (
    BridgeDescriptor,
    BridgeHardeningError,
    BridgeLocalBuffer,
    validate_bridge_hardening,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


def test_same_code_profiles_validate_private_on_prem_controls():
    for name, config in DEFAULT_PROFILES.items():
        report = validate_deployment_profile(config)
        assert report["ready"] is True, (name, report["blockers"])
        assert report["inbound_ports"] == []
        assert config.model_provider_agnostic is True
    assert DEFAULT_PROFILES["private_cloud"].control_plane_in_tenant is True
    assert DEFAULT_PROFILES["on_prem"].control_plane_in_tenant is True

    bad_private = DeploymentConfig(
        profile=DeploymentProfile.PRIVATE_CLOUD,
        control_plane_in_tenant=False,
        data_residency="UAE",
        local_encryption=False,
        bridge_outbound_only=False,
        inbound_ports=(443,),
        byok_enabled=True,
    )
    report = validate_deployment_profile(bad_private)
    assert report["ready"] is False
    joined = " ".join(report["blockers"])
    assert "control plane" in joined and "local encryption" in joined
    assert "inbound ports" in joined

    bad_on_prem = DeploymentConfig(
        profile=DeploymentProfile.ON_PREM,
        control_plane_in_tenant=True,
        data_residency="customer-site",
        local_encryption=True,
        bridge_outbound_only=True,
        byok_enabled=False,
    )
    assert "BYOK" in " ".join(validate_deployment_profile(bad_on_prem)["blockers"])


def test_byok_envelope_is_tenant_scoped_rotatable_and_never_logs_plaintext():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    kms = SyntheticKms(root_secret="synthetic-byok-root-secret-32-bytes-001")
    manager = ByokKeyManager(kms=kms, audit=audit, clock=clock)
    admin = make_actor(roles=("it_admin",))
    other_school = make_actor(school_key="beta", roles=("it_admin",))

    with pytest.raises(DeploymentError):
        manager.wrap(admin, key_ref="missing", plaintext=b"synthetic payload", now=clock())
    manager.register_key(admin, key_ref="school-master-key", now=clock())
    envelope = manager.wrap(
        admin,
        key_ref="school-master-key",
        plaintext=b"synthetic-clinical-note-value",
        nonce=b"0123456789abcdef",
        now=clock(),
    )
    assert "synthetic-clinical-note-value" not in repr(envelope)
    assert "synthetic-clinical-note-value" not in str(envelope.to_dict())
    assert (earlier := manager.unwrap(admin, envelope))
    assert earlier == b"synthetic-clinical-note-value"

    # Cross-tenant unwrap is denied even with a copied envelope.
    with pytest.raises(DeploymentError) as excinfo:
        manager.unwrap(other_school, envelope)
    assert excinfo.value.code == "TENANT_DENIED"
    with pytest.raises(DeploymentError):
        manager.register_key(admin, key_ref="school-master-key", now=clock())

    # Rotation changes the active version while old envelopes remain readable.
    rotated = manager.rotate_key(admin, key_ref="school-master-key", now=clock())
    assert rotated.active_version == 2
    new_envelope = manager.wrap(
        admin,
        key_ref="school-master-key",
        plaintext=b"synthetic-after-rotation",
        nonce=b"fedcba9876543210",
        now=clock(),
    )
    assert new_envelope.key_version == 2
    assert manager.unwrap(admin, envelope) == b"synthetic-clinical-note-value"
    assert manager.unwrap(admin, new_envelope) == b"synthetic-after-rotation"

    # Tampering is caught.
    forged = type(envelope)(
        tenant_key=envelope.tenant_key,
        key_ref=envelope.key_ref,
        key_version=envelope.key_version,
        nonce=envelope.nonce,
        ciphertext=envelope.ciphertext,
        tag="0" * 64,
    )
    with pytest.raises(DeploymentError) as tampered:
        manager.unwrap(admin, forged)
    assert tampered.value.code == "TAMPERED"
    events = [event.event_type for event in audit.for_tenant(admin.group_id, admin.school_id)]
    assert "security.byok_registered" in events and "security.byok_rotated" in events
    assert "synthetic-clinical-note-value" not in str([e.payload for e in audit.for_tenant(admin.group_id, admin.school_id)])


def test_bridge_hardening_outbound_encryption_retention_and_tamper_checks():
    ready = BridgeDescriptor(
        bridge_id="syn-bridge-alpha",
        db_role="select_only",
        local_encryption=True,
        disk_retention_hours=12,
        signed_receipts=True,
        tls_verify=True,
        replica_read_only=True,
    )
    report = validate_bridge_hardening(ready)
    assert report["ready"] is True and report["inbound_ports"] == []

    unsafe = BridgeDescriptor(
        bridge_id="syn-bridge-bad",
        db_role="db_owner",
        local_encryption=False,
        disk_retention_hours=72,
        signed_receipts=False,
        tls_verify=False,
        replica_read_only=False,
        outbound_only=False,
        inbound_ports=(22,),
    )
    bad_report = validate_bridge_hardening(unsafe)
    assert bad_report["ready"] is False
    joined = " ".join(bad_report["blockers"])
    assert "read-only" in joined and "encryption" in joined and "retention" in joined
    assert "inbound ports" in joined and "signed receipts" in joined

    clock = Clock(AS_OF)
    buffer = BridgeLocalBuffer(
        bridge_key="synthetic-bridge-key-32-bytes-000001",
        retention_hours=4,
        clock=clock,
    )
    entry = buffer.append(b"synthetic-bridge-row", now=clock())
    assert "synthetic-bridge-row" not in entry.ciphertext
    assert buffer.entry_count() == 1
    assert buffer.read(entry.entry_id, now=clock()) == b"synthetic-bridge-row"
    # After local TTL the entry is purged, never written long-term.
    later = clock() + timedelta(hours=5)
    assert buffer.purge_expired(now=later) == 1
    assert buffer.entry_count() == 0
    with pytest.raises(BridgeHardeningError) as expired:
        buffer.read(entry.entry_id, now=later)
    assert expired.value.code == "EXPIRED"
    with pytest.raises(BridgeHardeningError):
        BridgeLocalBuffer(bridge_key="short", retention_hours=4)
    with pytest.raises(BridgeHardeningError):
        BridgeLocalBuffer(
            bridge_key="synthetic-bridge-key-32-bytes-000001", retention_hours=48
        )
