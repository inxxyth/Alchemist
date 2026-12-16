"""Phase 1 P1.6 — Alan Bridge enrolment, key rotation and signed receipts."""

from __future__ import annotations

import copy
from datetime import timedelta

import pytest

from connectors.bridge.enrolment import (
    BridgeEnrollmentService,
    BridgeReceiptError,
    SignedReceiptService,
)
from connectors.bridge.replica_adapter import ReplicaBridgeAdapter
from connectors.sdk.adapter import ConnectorWriteBlocked
from connectors.sdk.manifest import validate_manifest_dict
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF
from gate.audit import AuditLog

SECRET = "phase1-synthetic-bridge-receipt-secret-32"


def _manifest():
    return validate_manifest_dict(
        {
            "connector_id": "synthetic-replica",
            "version": "1.0",
            "owner": "syn-school-alpha",
            "tier": 3,
            "auth_methods": ["db_read_only"],
            "scopes": ["read:students", "read:attendance"],
            "data_classes": ["D3"],
            "field_pii_map": {"student_name": "D3"},
            "read_entities": ["students", "attendance"],
            "write_actions": [],
            "webhook_support": True,
            "rate_limits": {"per_minute": 60},
            "pagination": True,
            "backfill": True,
            "test_sandbox": True,
            "health_checks": ["replica_lag"],
            "known_limitations": ["read-only"],
        }
    )


def test_enrolment_token_is_scoped_rotated_revoked_and_expires():
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    service = BridgeEnrollmentService(clock=clock, audit=audit)
    admin = make_actor(roles=("it_admin",))
    issued = service.enroll(
        admin,
        connector_id="synthetic-replica",
        entities=("students", "attendance"),
        ttl=timedelta(days=90),
    )
    enrollment = service.authenticate(issued.token)
    assert enrollment.group_id == admin.group_id
    assert enrollment.school_id == admin.school_id
    assert enrollment.connector_id == "synthetic-replica"
    assert enrollment.entities == ("attendance", "students")
    assert enrollment.token_hash != issued.token
    assert issued.token not in str(audit.events()[0].to_dict())

    rotated = service.rotate_key(admin, issued.enrollment.enrollment_id)
    with pytest.raises(Exception):
        service.authenticate(issued.token)
    assert service.authenticate(rotated.token).enrollment_id == issued.enrollment.enrollment_id

    service.revoke(admin, issued.enrollment.enrollment_id)
    with pytest.raises(Exception):
        service.authenticate(rotated.token)

    # Expired enrolment fails closed.
    short = service.enroll(
        admin,
        connector_id="synthetic-replica",
        entities=("students",),
        ttl=timedelta(minutes=5),
    )
    clock.advance(minutes=6)
    with pytest.raises(Exception):
        service.authenticate(short.token)

    # Tenant isolation and admin-only enrolment.
    beta_admin = make_actor(school_key="beta", roles=("it_admin",))
    assert service.list_enrollments(beta_admin) == ()
    with pytest.raises(Exception):
        service.rotate_key(beta_admin, issued.enrollment.enrollment_id)
    teacher = make_actor(roles=("teacher",))
    with pytest.raises(Exception):
        service.enroll(teacher, connector_id="synthetic-replica", entities=("students",))


def test_signed_receipts_verify_and_reject_tampering_or_wrong_tenant():
    clock = Clock(AS_OF)
    service = BridgeEnrollmentService(clock=clock)
    admin = make_actor(roles=("it_admin",))
    issued = service.enroll(
        admin,
        connector_id="synthetic-replica",
        entities=("students",),
        ttl=timedelta(days=30),
    )
    receipts = SignedReceiptService(secret=SECRET, clock=clock)
    raw = receipts.issue(
        enrollment=issued.enrollment,
        revision=3,
        watermark="rev-0003",
        row_count=12,
        entities=("students",),
    )
    verified = receipts.verify(
        raw,
        expected_group_id=admin.group_id,
        expected_school_id=admin.school_id,
    )
    assert verified.enrollment_id == issued.enrollment.enrollment_id
    assert verified.revision == 3 and verified.watermark == "rev-0003"
    assert verified.row_count == 12
    assert verified.signature

    tampered = copy.deepcopy(raw)
    tampered["row_count"] = 99
    with pytest.raises(BridgeReceiptError):
        receipts.verify(tampered)
    with pytest.raises(BridgeReceiptError):
        receipts.verify(raw, expected_school_id="syn-school-beta")
    with pytest.raises(ValueError):
        SignedReceiptService(secret="too-short", clock=clock)


def test_replica_bridge_is_read_only_and_receipt_matches_revision():
    clock = Clock(AS_OF)
    manifest = _manifest()
    source = {
        "students": [{"id": "s1", "name": "Synthetic Student One", "updated_at": "2026-12-10"}],
        "attendance": [{"id": "a1", "updated_at": "2026-12-10"}],
    }
    adapter = ReplicaBridgeAdapter(manifest, source)
    rows = adapter.read(entity="students")
    assert rows[0]["id"] == "s1"
    assert adapter.revision == 1
    with pytest.raises(ConnectorWriteBlocked):
        adapter.write(action="create_student", payload={"name": "blocked"})
    assert "read_only" in adapter.health()["mode"]

    enrollment = BridgeEnrollmentService(clock=clock).enroll(
        make_actor(roles=("it_admin",)),
        connector_id="synthetic-replica",
        entities=("students", "attendance"),
        ttl=timedelta(days=30),
    ).enrollment
    receipt = SignedReceiptService(secret=SECRET, clock=clock).issue(
        enrollment=enrollment,
        revision=adapter.revision,
        watermark=adapter.watermark,
        row_count=len(rows),
        entities=("students",),
    )
    assert receipt["revision"] == adapter.revision
    assert receipt["watermark"] == adapter.watermark
