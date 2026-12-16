"""Phase 1 P1.1 — tenancy, identity, sessions, launch assertion, SCIM and RLS migration."""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from pathlib import Path

import pytest

from alan_platform.identity import (
    ROLE_BUNDLES,
    HmacLaunchAssertionVerifier,
    IdentityClaims,
    IdentityError,
    IdentityAssertionError,
    ScimDirectory,
    ScimError,
    ScimUser,
    SessionError,
    SessionService,
    register_service_identity,
    assert_service_grant_active,
    recertify_service_grant,
    validate_role_ids,
    validate_tenant_scopes,
)
from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from evals.phase0.helpers import Clock, make_actor
from evals.synthetic import AS_OF
from gate.audit import AuditLog

REPO_ROOT = Path(__file__).resolve().parents[2]
LAUNCH_SECRET = "phase1-synthetic-launch-secret-32b"


class ScriptedVerifier:
    def __init__(self, claims: IdentityClaims) -> None:
        self.claims = claims
        self.calls = 0

    def verify(self, raw_assertion: str) -> IdentityClaims:
        self.calls += 1
        if raw_assertion != "valid":
            raise IdentityAssertionError("The sign-in assertion could not be verified.")
        return self.claims


def _claims(**overrides) -> IdentityClaims:
    base = dict(
        provider="sso-synthetic",
        subject_id="ext-user-001",
        actor_id="syn-actor-alpha-principal",
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        role_ids=("principal",),
        scopes=("school:syn-school-alpha",),
        mfa_verified=True,
    )
    base.update(overrides)
    return IdentityClaims(**base)


def test_role_bundles_cover_blueprint_roles_and_reject_unknown():
    required = {
        "principal",
        "deputy",
        "head_of_year",
        "head_of_academic",
        "teacher",
        "attendance_officer",
        "registrar",
        "admissions",
        "counselor",
        "nurse",
        "senco",
        "finance",
        "hr",
        "it_admin",
        "group_director",
        "auditor",
    }
    assert required.issubset(ROLE_BUNDLES)
    assert len({bundle.role_id for bundle in ROLE_BUNDLES.values()}) == len(ROLE_BUNDLES)
    assert all(bundle.label.strip() for bundle in ROLE_BUNDLES.values())
    assert validate_role_ids(("principal", "teacher")) == ("principal", "teacher")
    with pytest.raises(IdentityError):
        validate_role_ids(("principal", "not_a_role"))
    with pytest.raises(IdentityError):
        validate_role_ids(("principal", "principal"))  # duplicates are ambiguous


def test_scopes_are_tenant_bound_and_fail_closed():
    assert validate_tenant_scopes(
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha", "section:syn-sec-alpha-8b"),
    ) == ("school:syn-school-alpha", "section:syn-sec-alpha-8b")
    with pytest.raises(IdentityError):
        validate_tenant_scopes(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("school:syn-school-beta",),
        )
    with pytest.raises(IdentityError):
        validate_tenant_scopes(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("group:syn-group-002",),
        )
    with pytest.raises(IdentityError):
        validate_tenant_scopes(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("*",),
        )
    with pytest.raises(IdentityError):
        validate_tenant_scopes(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=(),
        )
    with pytest.raises(IdentityError):
        validate_tenant_scopes(
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            scopes=("school:",),
        )


def test_session_creation_requires_mfa_valid_scopes_and_hashes_tokens():
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    verifier = ScriptedVerifier(_claims())
    service = SessionService(verifier=verifier, clock=clock, audit=audit)

    no_mfa = SessionService(
        verifier=ScriptedVerifier(_claims(mfa_verified=False)), clock=clock
    )
    with pytest.raises(SessionError) as mfa_error:
        no_mfa.establish_session("valid")
    assert "multi-factor" in str(mfa_error.value).lower()

    with pytest.raises(IdentityError):
        _claims(scopes=("school:syn-school-beta",))
    with pytest.raises(IdentityError):
        _claims(role_ids=("unknown_role",))
    with pytest.raises(IdentityAssertionError):
        service.establish_session("bad")

    issued = service.establish_session("valid")
    assert issued.token and isinstance(issued.token, str)
    assert issued.session.token_hash == hashlib.sha256(
        issued.token.encode("utf-8")
    ).hexdigest()
    assert issued.session.token_hash != issued.token
    assert issued.session.mfa_verified is True
    actor = service.authenticate(issued.token)
    assert isinstance(actor, ActorContext)
    assert actor.actor_id == "syn-actor-alpha-principal"
    assert actor.group_id == "syn-group-001"
    assert actor.school_id == "syn-school-alpha"
    assert actor.role_ids == ("principal",)
    assert actor.scopes == ("school:syn-school-alpha",)
    assert actor.session_id == issued.session.session_id

    created = audit.find(
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        event_type="auth.session.created",
    )
    assert len(created) == 1
    assert issued.token not in str(created[0].to_dict())
    assert "mfa_verified" in created[0].payload


def test_session_expiry_revocation_and_actor_wide_revoke():
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    service = SessionService(
        verifier=ScriptedVerifier(_claims()),
        clock=clock,
        audit=audit,
        session_ttl=timedelta(hours=2),
    )
    first = service.establish_session("valid")
    second = service.establish_session("valid")
    assert len(service.active_sessions("syn-actor-alpha-principal")) == 2

    assert service.revoke(first.token) is True
    assert service.revoke(first.token) is False
    with pytest.raises(SessionError) as ended:
        service.authenticate(first.token)
    assert "ended" in str(ended.value).lower()
    with pytest.raises(SessionError):
        service.authenticate("not-a-real-token")

    assert service.revoke_actor(
        "syn-actor-alpha-principal",
        group_id="syn-group-001",
        school_id="syn-school-alpha",
    ) == 1
    with pytest.raises(SessionError):
        service.authenticate(second.token)
    assert service.active_sessions("syn-actor-alpha-principal") == ()

    third = service.establish_session("valid")
    clock.advance(hours=2, seconds=1)
    with pytest.raises(SessionError) as expired:
        service.authenticate(third.token)
    assert "expired" in str(expired.value).lower()
    revoked_events = audit.count("auth.session.revoked")
    assert revoked_events >= 2


def test_launch_assertion_signature_expiry_replay_and_scope_are_enforced():
    clock = Clock(AS_OF)
    verifier = HmacLaunchAssertionVerifier(secret=LAUNCH_SECRET, clock=clock)
    payload = {
        "provider": "host-embed",
        "subject_id": "host-user-001",
        "actor_id": "syn-actor-alpha-principal",
        "group_id": "syn-group-001",
        "school_id": "syn-school-alpha",
        "role_ids": ["principal"],
        "scopes": ["school:syn-school-alpha"],
        "mfa_verified": True,
        "iat": int(AS_OF.timestamp()),
        "exp": int((AS_OF + timedelta(minutes=5)).timestamp()),
        "nonce": "nonce-001",
    }
    raw = verifier.sign(payload)
    claims = verifier.verify(raw)
    assert claims.actor_id == "syn-actor-alpha-principal"
    assert claims.provider == "host-embed"

    # Replay of the same signed assertion is rejected.
    with pytest.raises(IdentityAssertionError) as replay:
        verifier.verify(raw)
    assert "already been used" in str(replay.value).lower()

    # Tampered signature fails.
    tampered = raw[:-2] + ("aa" if not raw.endswith("aa") else "bb")
    with pytest.raises(IdentityAssertionError):
        verifier.verify(tampered)

    # Expired assertion fails.
    expired_payload = {
        **payload,
        "nonce": "nonce-002",
        "iat": int((AS_OF - timedelta(minutes=10)).timestamp()),
        "exp": int((AS_OF - timedelta(minutes=1)).timestamp()),
    }
    with pytest.raises(IdentityAssertionError) as expired:
        verifier.verify(verifier.sign(expired_payload))
    assert "expired" in str(expired.value).lower()

    # Cross-tenant scope inside a signed assertion still fails closed.
    bad_scope = {
        **payload,
        "nonce": "nonce-003",
        "scopes": ["school:syn-school-beta"],
    }
    with pytest.raises(IdentityError):
        verifier.verify(verifier.sign(bad_scope))

    with pytest.raises(ValueError):
        HmacLaunchAssertionVerifier(secret="too-short", clock=clock)


def test_launch_assertion_session_flow_and_mfa_claim():
    clock = Clock(AS_OF)
    verifier = HmacLaunchAssertionVerifier(secret=LAUNCH_SECRET, clock=clock)
    audit = AuditLog(clock=clock)
    sessions = SessionService(verifier=verifier, clock=clock, audit=audit)
    payload = {
        "provider": "host-embed",
        "subject_id": "host-user-002",
        "actor_id": "syn-actor-alpha-teacher",
        "group_id": "syn-group-001",
        "school_id": "syn-school-alpha",
        "role_ids": ["teacher"],
        "scopes": ["section:syn-sec-alpha-8b"],
        "mfa_verified": True,
        "nonce": "nonce-flow-001",
    }
    issued = sessions.establish_session(verifier.sign(payload))
    actor = sessions.authenticate(issued.token)
    assert actor.role_ids == ("teacher",)
    assert actor.scopes == ("section:syn-sec-alpha-8b",)

    no_mfa_payload = {**payload, "nonce": "nonce-flow-002", "mfa_verified": False}
    with pytest.raises(SessionError):
        sessions.establish_session(verifier.sign(no_mfa_payload))


def test_scim_provisioning_is_tenant_scoped_idempotent_and_revokes_sessions():
    clock = Clock(AS_OF)
    audit = AuditLog(clock=clock)
    verifier = ScriptedVerifier(_claims())
    sessions = SessionService(verifier=verifier, clock=clock, audit=audit)
    directory = ScimDirectory(sessions=sessions, clock=clock, audit=audit)
    admin = make_actor(roles=("it_admin",))
    teacher = make_actor(roles=("teacher",))
    other_admin = make_actor(school_key="beta", roles=("it_admin",))

    user = ScimUser(
        external_id="scim-ext-001",
        actor_id="syn-actor-alpha-staff-001",
        user_name="staff.001@example.invalid",
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        role_ids=("attendance_officer",),
        scopes=("school:syn-school-alpha",),
    )
    created = directory.upsert_user(admin, user)
    assert created.active is True
    assert directory.upsert_user(admin, user) == created
    assert len(directory.list_users(admin, group_id="syn-group-001", school_id="syn-school-alpha")) == 1
    assert audit.count("scim.user.provisioned") == 1

    # Create a session for the provisioned actor, then change its scopes via SCIM.
    provisioned_claims = _claims(
        actor_id="syn-actor-alpha-staff-001",
        role_ids=("attendance_officer",),
        scopes=("school:syn-school-alpha",),
    )
    sessions_no_audit = SessionService(
        verifier=ScriptedVerifier(provisioned_claims), clock=clock
    )
    # Use the directory's session service with a verifier that can issue this actor.
    directory_verifier = ScriptedVerifier(provisioned_claims)
    sessions_for_scim = SessionService(
        verifier=directory_verifier, clock=clock, audit=audit
    )
    scim_directory = ScimDirectory(sessions=sessions_for_scim, clock=clock, audit=audit)
    scim_directory.upsert_user(admin, user)
    issued = sessions_for_scim.establish_session("valid")

    updated = ScimUser(
        external_id=user.external_id,
        actor_id=user.actor_id,
        user_name=user.user_name,
        group_id=user.group_id,
        school_id=user.school_id,
        role_ids=("attendance_officer",),
        scopes=("school:syn-school-alpha", "section:syn-sec-alpha-8b"),
    )
    scim_directory.upsert_user(admin, updated)
    with pytest.raises(SessionError):
        sessions_for_scim.authenticate(issued.token)

    # Deactivation revokes any new session and is idempotent.
    issued_again = sessions_for_scim.establish_session("valid")
    deactivated = scim_directory.deactivate_user(
        admin,
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        external_id=user.external_id,
    )
    assert deactivated.active is False
    with pytest.raises(SessionError):
        sessions_for_scim.authenticate(issued_again.token)
    assert scim_directory.deactivate_user(
        admin,
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        external_id=user.external_id,
    ).active is False
    assert audit.count("scim.user.deactivated") == 1

    # Only IT Admin in the same tenant can provision; no cross-tenant writes.
    with pytest.raises(PrivilegeViolation):
        directory.upsert_user(teacher, user)
    with pytest.raises(TenantViolation):
        directory.upsert_user(other_admin, user)
    with pytest.raises(TenantViolation):
        directory.list_users(other_admin, group_id="syn-group-001", school_id="syn-school-alpha")
    with pytest.raises(ScimError):
        directory.deactivate_user(
            admin,
            group_id="syn-group-001",
            school_id="syn-school-alpha",
            external_id="missing-external-id",
        )


def test_service_identity_grant_is_scoped_recertified_and_expires():
    owner = make_actor(roles=("attendance_officer",))
    service = ActorContext(
        actor_id="syn-service-alpha-attendance",
        actor_type="service",
        role_ids=("attendance_officer",),
        group_id=owner.group_id,
        school_id=owner.school_id,
        scopes=("school:syn-school-alpha",),
        session_id="syn-service-session-001",
    )
    grant = register_service_identity(
        service,
        owner,
        expires_at=AS_OF + timedelta(days=30),
        now=AS_OF,
    )
    assert assert_service_grant_active(grant, AS_OF) is service
    with pytest.raises(IdentityError):
        assert_service_grant_active(grant, AS_OF + timedelta(days=30))
    recertified = recertify_service_grant(
        grant,
        owner,
        expires_at=AS_OF + timedelta(days=60),
        now=AS_OF + timedelta(days=1),
    )
    assert recertified.expires_at == AS_OF + timedelta(days=60)

    broader = ActorContext(
        actor_id="syn-service-alpha-broader",
        actor_type="service",
        role_ids=("principal",),
        group_id=owner.group_id,
        school_id=owner.school_id,
        scopes=("school:syn-school-alpha",),
        session_id="syn-service-session-002",
    )
    with pytest.raises(PrivilegeViolation):
        register_service_identity(
            broader, owner, expires_at=AS_OF + timedelta(days=30), now=AS_OF
        )
    with pytest.raises(IdentityError):
        register_service_identity(
            service, owner, expires_at=AS_OF - timedelta(seconds=1), now=AS_OF
        )
    other_owner = make_actor(
        roles=("attendance_officer",),
        actor_id="syn-actor-alpha-other-owner",
        role_slug="attendance_officer",
    )
    with pytest.raises(PrivilegeViolation):
        recertify_service_grant(
            grant,
            other_owner,
            expires_at=AS_OF + timedelta(days=90),
            now=AS_OF,
        )


def test_identity_migration_is_additive_idempotent_and_tenant_scoped():
    migration = REPO_ROOT / "data" / "migrations" / "0001_ent_identity_tenancy.sql"
    assert migration.exists()
    sql = migration.read_text(encoding="utf-8")
    lowered = sql.lower()
    assert "drop " not in lowered
    assert "truncate " not in lowered
    assert "delete from" not in lowered
    tables = re.findall(r"create table if not exists ([a-z0-9_]+)", lowered)
    assert tables
    assert all(name.startswith("ent_") for name in tables)
    assert re.search(r"create table (?!if not exists)", lowered) is None
    assert "enable row level security" in lowered
    assert "current_setting('app.group_id'" in lowered
    assert "current_setting('app.school_id'" in lowered
    assert "if not exists (select 1 from pg_policies" in lowered
    for table in ("ent_group", "ent_school", "ent_identity", "ent_session", "ent_scim_identity", "ent_role_assignment"):
        assert table in tables
    # Every table except the group-level container carries tenant keys.
    for table in tables:
        block = lowered.split(f"create table if not exists {table} (", 1)[1]
        block = block.split(");", 1)[0]
        assert "group_id" in block, f"{table} missing group_id"
        if table != "ent_group":
            assert "school_id" in block or table == "ent_school", f"{table} missing school_id"
    assert "create index if not exists" in lowered
    assert "create policy" in lowered
