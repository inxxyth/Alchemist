"""RBAC Phase A1/A2 — scope matrix, route gates, execution and assignment.

The scope matrix, rank matcher, role normalisation, host maps and domain
derivation are pure and run everywhere.  The route/execution/`/me`/
`/rbac/assign-role` tests need PostgreSQL (the API imports an ApprovalStore at
module import); they skip with a loud environment reason when the local
database is unreachable instead of mocking the security assertion.
"""

from __future__ import annotations

import json
import os
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
# The live manifest is the synthetic host by default; both secrets are set so
# importing main in a DB-backed test can resolve whichever host is configured.
os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET",
                      "rbac-matrix-secret-0123456789abcdef")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET",
                      "rbac-matrix-secret-0123456789abcdef")

import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import rbac_domains

ACTIONS = {"read", "propose", "approve"}
DOMAINS = {
    "attendance", "cover", "family", "clinic", "grading", "roster",
    "policy", "connector", "system", "audit", "rbac", "outbox",
}
ALL_DOMAIN_SCOPES = {
    f"{domain}:{action}" for domain in DOMAINS for action in ACTIONS
}

# Locked role -> scope table (docs/RBAC-PLAN.md §3 plus the Phase A1 brief).
EXPECTED_SCOPES: dict[str, set[str]] = {
    "principal": ALL_DOMAIN_SCOPES | {"policy:override", "rbac:admin"},
    "headmaster": ALL_DOMAIN_SCOPES | {"policy:override", "rbac:admin"},
    "admin": ALL_DOMAIN_SCOPES | {"policy:override", "rbac:admin"},
    "vice_principal": {
        f"{domain}:{action}"
        for domain in ("attendance", "cover", "family")
        for action in ACTIONS
    } | {"audit:read"},
    "front_office": {
        "roster:read",
        "attendance:read", "attendance:propose", "attendance:approve",
        "family:read", "family:propose", "family:approve",
        "outbox:read",
    },
    "nurse": {
        "clinic:read", "clinic:propose", "clinic:approve", "audit:read",
    },
    "teacher": {
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    },
    "dept_head": {
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    },
    "system_admin": {
        "system:admin", "connector:configure", "rbac:admin", "audit:read",
    },
    "service": {
        "roster:read", "roster:propose", "attendance:propose",
        "grading:propose", "family:propose", "connector:propose",
    },
    # Existing roles outside the locked matrix keep a conservative,
    # read-biased mapping rather than an empty scope set (reported to A2).
    "compliance": {
        "clinic:read", "audit:read", "policy:read", "family:read",
        "roster:read",
    },
    "pe_teacher": {
        "grading:read", "grading:propose", "grading:approve",
        "attendance:propose", "cover:propose",
    },
    "guest": set(),
}


# ---------------------------------------------------------------------------
# Pure matrix
# ---------------------------------------------------------------------------

def test_scope_domains_and_actions_are_the_locked_vocabulary():
    assert set(auth_gibbon.SCOPE_ACTIONS) == ACTIONS
    assert set(auth_gibbon.SCOPE_DOMAINS) == DOMAINS


@pytest.mark.parametrize("role", sorted(EXPECTED_SCOPES))
def test_role_scope_matrix_is_exact(role: str) -> None:
    assert set(auth_gibbon.scopes_for_role(role)) == EXPECTED_SCOPES[role]


def test_every_permission_role_has_a_scope_tuple() -> None:
    for role in auth_gibbon.ROLE_PERMISSIONS:
        assert role in auth_gibbon.ROLE_SCOPES, (
            f"{role} has no scope mapping"
        )
        assert set(auth_gibbon.scopes_for_role(role)) == EXPECTED_SCOPES[role]


@pytest.mark.parametrize("role,forbidden_prefixes", [
    ("vice_principal", ("clinic:", "policy:")),
    ("front_office", ("clinic:", "grading:", "policy:", "rbac:")),
    ("nurse", ("grading:", "policy:", "rbac:", "attendance:")),
    ("teacher", ("clinic:", "policy:", "rbac:", "roster:")),
    ("dept_head", ("clinic:", "policy:", "rbac:", "roster:")),
    ("system_admin", (
        "clinic:", "grading:", "attendance:", "roster:", "family:",
        "policy:",
    )),
])
def test_roles_do_not_reach_outside_their_domain(
    role: str, forbidden_prefixes: tuple[str, ...],
) -> None:
    scopes = set(auth_gibbon.scopes_for_role(role))
    for prefix in forbidden_prefixes:
        assert not any(scope.startswith(prefix) for scope in scopes), (
            f"{role} must not hold {prefix}*"
        )


def test_front_office_keeps_attendance_and_family_but_not_clinic() -> None:
    scopes = set(auth_gibbon.scopes_for_role("front_office"))
    assert "attendance:approve" in scopes
    assert "family:approve" in scopes
    assert "outbox:read" in scopes
    assert not any(scope.startswith(("clinic:", "grading:")) for scope in scopes)
    assert "rbac:admin" not in scopes


def test_nurse_has_clinic_but_no_grades_or_policy() -> None:
    scopes = set(auth_gibbon.scopes_for_role("nurse"))
    assert {"clinic:read", "clinic:propose", "clinic:approve"} <= scopes
    assert not any(
        scope.startswith(("grading:", "policy:", "rbac:")) for scope in scopes
    )


def test_system_admin_has_no_approve_and_no_student_content() -> None:
    scopes = set(auth_gibbon.scopes_for_role("system_admin"))
    assert scopes == {
        "system:admin", "connector:configure", "rbac:admin", "audit:read",
    }
    assert not any(scope.endswith(":approve") for scope in scopes)
    assert not any(
        scope.startswith(("clinic:", "grading:", "attendance:", "roster:",
                          "family:"))
        for scope in scopes
    )


def test_service_key_proposes_but_never_approves() -> None:
    scopes = set(auth_gibbon.scopes_for_role("service"))
    assert "roster:read" in scopes
    assert {"attendance:propose", "grading:propose", "family:propose",
            "roster:propose"} <= scopes
    assert not any(scope.endswith(":approve") for scope in scopes)


def test_vice_principal_has_operational_approvals_only() -> None:
    scopes = set(auth_gibbon.scopes_for_role("vice_principal"))
    assert "attendance:approve" in scopes
    assert "cover:approve" in scopes
    assert "family:approve" in scopes
    assert "audit:read" in scopes
    assert "grading:approve" not in scopes
    assert not any(scope.startswith(("clinic:", "policy:")) for scope in scopes)


def test_rbac_admin_is_limited_to_principal_and_it_admin() -> None:
    holders = {
        role for role in auth_gibbon.ROLE_SCOPES
        if "rbac:admin" in auth_gibbon.scopes_for_role(role)
    }
    assert holders == {"principal", "headmaster", "admin", "system_admin"}
    for role in ("vice_principal", "front_office", "nurse", "teacher",
                 "dept_head", "service", "guest", "compliance", "pe_teacher"):
        assert "rbac:admin" not in auth_gibbon.scopes_for_role(role), role


def test_teacher_can_propose_but_not_approve_attendance_or_cover() -> None:
    scopes = set(auth_gibbon.scopes_for_role("teacher"))
    assert "attendance:propose" in scopes
    assert "cover:propose" in scopes
    assert "attendance:approve" not in scopes
    assert "cover:approve" not in scopes
    assert "grading:approve" in scopes
    # School-wide grading read remains until Phase B narrows it to own
    # classes; the legacy `curriculum` permission is why removing it now would
    # break existing grading routes.
    assert "grading:read" in scopes


# ---------------------------------------------------------------------------
# Role normalisation and host maps
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Wizard", "guest"),
    ("superuser", "guest"),
    ("", "guest"),
    (None, "guest"),
    ("System Administrator", "system_admin"),
    ("IT Administrator", "system_admin"),
    ("system_admin", "system_admin"),
    ("Head of Department", "dept_head"),
    ("dept_head", "dept_head"),
    ("HOD", "dept_head"),
    ("Registrar", "front_office"),
    ("Vice Principal", "vice_principal"),
    ("Assistant Principal", "vice_principal"),
    ("service", "service"),
])
def test_normalize_role_never_promotes_an_unknown(raw, expected: str) -> None:
    assert auth_gibbon.normalize_role(raw) == expected


def test_unknown_role_gets_guest_permissions_and_no_scopes() -> None:
    assert auth_gibbon.permissions_for_role("superuser") == ("chat",)
    assert auth_gibbon.scopes_for_role("superuser") == ()
    assert auth_gibbon.DEFAULT_ROLE == "guest"


def test_canonical_role_rejects_typos_instead_of_silently_guest() -> None:
    assert auth_gibbon.canonical_role("Wizard") is None
    assert auth_gibbon.canonical_role("nurse") == "nurse"
    assert auth_gibbon.canonical_role("Head of Department") == "dept_head"


def test_shipped_host_maps_use_the_new_roles() -> None:
    from integrations.host_roles import (
        GIBBON_ROLE_MAP, ISAMS_ROLE_MAP, POWERSCHOOL_ROLE_MAP,
        merged_role_map,
    )

    for mapping in (GIBBON_ROLE_MAP, ISAMS_ROLE_MAP, POWERSCHOOL_ROLE_MAP):
        assert mapping["System Administrator"] == "system_admin"
        assert mapping["Head of Department"] == "dept_head"
        assert mapping["Registrar"] == "front_office"

    assert GIBBON_ROLE_MAP["IT Administrator"] == "system_admin"
    assert ISAMS_ROLE_MAP["IT Manager"] == "system_admin"
    assert merged_role_map("gibbon")["Registrar"] == "front_office"
    assert auth_gibbon.resolve_host_role(
        "System Administrator", GIBBON_ROLE_MAP
    ) == ("system_admin", "host")
    assert auth_gibbon.resolve_host_role(
        "Head of Department", ISAMS_ROLE_MAP
    ) == ("dept_head", "host")


def test_live_manifest_maps_it_and_department_roles() -> None:
    from pathlib import Path

    from integrations.host import load_host_config

    config = load_host_config(Path(__file__).with_name("client.manifest.yml"))
    assert config.role_map["System Administrator"] == "system_admin"
    assert config.role_map["IT Administrator"] == "system_admin"
    assert config.role_map["Head of Department"] == "dept_head"
    assert config.role_map["Registrar"] == "front_office"

    # The shipped Gibbon profile follows the same matrix: explicit IT names
    # are system_admin, while gibbon_admin remains the school administrator
    # (principal-equivalent), not the IT allowlist.
    fixture = load_host_config(
        Path(__file__).parent / "fixtures" / "host" / "gibbon.manifest.yml")
    assert fixture.role_map["System Administrator"] == "system_admin"
    assert fixture.role_map["gibbon_admin"] == "admin"


# ---------------------------------------------------------------------------
# Session claims (signed token, no database)
# ---------------------------------------------------------------------------

SESSION_SECRET = "rbac-matrix-session-secret-0123456789"


def _issue(role: str, *, role_source: str = "host",
           person: str = "P-1", school: str = "school-a",
           perm_version: int | None = None) -> tuple[dict, dict]:
    claims = {
        "person_id": person,
        "role": role,
        "role_source": role_source,
        "host_role": role,
        "school_id": school,
    }
    if perm_version is not None:
        claims["perm_version"] = perm_version
    token = auth_gibbon.issue_session(claims, SESSION_SECRET)
    payload = json.loads(
        auth_gibbon.b64url_decode(token.split(".", 1)[0]).decode("utf-8")
    )
    return payload, auth_gibbon.verify_session(token, SESSION_SECRET)


@pytest.mark.parametrize("role", sorted(EXPECTED_SCOPES))
def test_session_carries_the_derived_scope_claim(role: str) -> None:
    payload, session = _issue(role)
    assert payload["scopes"] == list(auth_gibbon.scopes_for_role(role))
    assert set(session["scopes"]) == EXPECTED_SCOPES[role]
    assert session["perm_version"] == auth_gibbon.DEFAULT_PERM_VERSION
    # Legacy flat permissions stay present for route compatibility.
    assert session["permissions"] == list(
        auth_gibbon.permissions_for_role(role)
    )


def test_legacy_session_without_scopes_translates_from_its_role() -> None:
    past = int(time.time())
    legacy = auth_gibbon.sign_payload({
        "typ": "session",
        "person_id": "P-LEGACY",
        "role": "front_office",
        "role_source": "host",
        "school_id": "school-a",
        "iat": past,
        "exp": past + 600,
        "nonce": uuid.uuid4().hex,
        # Deliberately no scopes / perm_version claims.
    }, SESSION_SECRET)
    session = auth_gibbon.verify_session(legacy, SESSION_SECRET)
    assert set(session["scopes"]) == EXPECTED_SCOPES["front_office"]
    assert session["perm_version"] == 1
    assert "front_office" in session["permissions"]


def test_dept_head_carries_the_phase_b_marker() -> None:
    payload, session = _issue("dept_head")
    assert payload["dept_scope"] is True
    assert session["dept_scope"] is True
    _, teacher = _issue("teacher")
    assert teacher["dept_scope"] is False


def test_session_can_carry_the_assigned_perm_version() -> None:
    # The session-claims issue site overlays a role assignment's version; a
    # first assignment starts at 2 so a pre-existing session is stale.
    payload, session = _issue("nurse", perm_version=2)
    assert payload["perm_version"] == 2
    assert session["perm_version"] == 2


def test_unknown_session_role_resolves_to_guest() -> None:
    payload, session = _issue("Wizard", role_source="session")
    assert payload["role"] == "guest"
    assert payload["scopes"] == []
    assert session["permissions"] == ["chat"]


# ---------------------------------------------------------------------------
# Phase A2 — shared rank matcher and fail-closed domain derivation (pure)
# ---------------------------------------------------------------------------

def test_scope_rank_ladder_is_within_one_domain_only() -> None:
    assert auth_gibbon.scope_satisfies(["clinic:read"], "clinic:read")
    assert auth_gibbon.scope_satisfies(["clinic:propose"], "clinic:read")
    assert auth_gibbon.scope_satisfies(["clinic:approve"], "clinic:propose")
    assert not auth_gibbon.scope_satisfies(["clinic:read"], "clinic:propose")
    assert not auth_gibbon.scope_satisfies(["clinic:read"], "clinic:approve")
    assert not auth_gibbon.scope_satisfies(["clinic:approve"], "grading:read")
    assert auth_gibbon.scope_satisfies(
        ["connector:configure"], "connector:read")
    assert auth_gibbon.scope_satisfies(["policy:override"], "policy:approve")
    assert not auth_gibbon.scope_satisfies(["system:admin"], "clinic:read")


def test_route_matrix_denials_are_expressible_in_the_shared_matcher() -> None:
    def holds(role: str, required: str) -> bool:
        return auth_gibbon.scope_satisfies(
            auth_gibbon.scopes_for_role(role), required)

    assert not holds("vice_principal", "clinic:read")
    assert not holds("nurse", "grading:read")
    assert not holds("front_office", "clinic:read")
    assert holds("front_office", "attendance:read")
    assert holds("front_office", "attendance:approve")
    assert holds("nurse", "clinic:read")
    assert holds("system_admin", "connector:read")
    assert not auth_gibbon.has_content_read(
        auth_gibbon.scopes_for_role("system_admin"))
    # Decision 5: a service key may read the domains its propose/sync scopes
    # cover, but never clinic/policy/audit/outbox/rbac or any :approve.
    assert auth_gibbon.may_read_content(
        "service", auth_gibbon.scopes_for_role("service"))
    for allowed in ("roster:read", "attendance:read", "grading:read",
                    "family:read", "connector:read"):
        assert holds("service", allowed), allowed
    for denied in ("clinic:read", "policy:read", "system:read", "audit:read",
                   "outbox:read", "rbac:admin", "clinic:approve",
                   "attendance:approve"):
        assert not holds("service", denied), denied
    assert "service" in auth_gibbon.PROPOSAL_BLOCKED_ROLES
    assert "system_admin" in auth_gibbon.PROPOSAL_BLOCKED_ROLES
    assert not auth_gibbon.may_read_content(
        "system_admin", auth_gibbon.scopes_for_role("system_admin"))
    assert auth_gibbon.may_read_content(
        "principal", auth_gibbon.scopes_for_role("principal"))
    assert auth_gibbon.may_read_content(
        "front_office", auth_gibbon.scopes_for_role("front_office"))
    # Recorded-approver provenance used by sinker and automatic retry.
    assert auth_gibbon.role_can_approve("front_office", "attendance")
    assert not auth_gibbon.role_can_approve("teacher", "attendance")
    assert auth_gibbon.role_can_approve("nurse", "clinic")
    assert auth_gibbon.role_can_approve("principal", "grading")


@pytest.mark.parametrize("action,payload,expected", [
    ("CLINIC_ADMINISTER_MEDICATION", {}, "clinic"),
    ("APPLY_CLINIC_ATTENDANCE_EFFECT", {}, "clinic"),
    ("SEND_PARENT_NOTIFICATION", {"clinic_episode_id": 7}, "clinic"),
    ("SEND_PARENT_NOTIFICATION",
     {"outreach_kind": "ATTENDANCE_ESCALATION"}, "attendance"),
    ("SEND_PARENT_NOTIFICATION", {"risk_type": "CHRONIC_ATTENDANCE"}, "family"),
    ("SEND_PARENT_NOTIFICATION", {"family_id": "FAM-1"}, "family"),
    ("SEND_PARENT_NOTIFICATION", {"to": "parent@example.test"}, "family"),
    ("SEND_PARENT_NOTIFICATION", {}, None),
    ("PUBLISH_GRADING_RESULT", {}, "grading"),
    ("REVIEW_GRADE_ANOMALY", {}, "grading"),
    ("SYNC_VERIFIED_GRADES", {}, "grading"),
    ("UPDATE_ATTENDANCE_EXCUSED", {}, "attendance"),
    ("SYNC_ATTENDANCE", {}, "attendance"),
    ("SYNC_SEN_TO_ESIS_PASS", {}, "roster"),
    ("CREATE_LEAVE_REQUEST", {}, "cover"),
    ("ASSIGN_SUBSTITUTE", {}, "cover"),
    ("SEND_FAMILY_DIGEST", {}, "family"),
    ("SEND_CAMPAIGN", {}, "family"),
    ("SEND_TEAMS_MESSAGE", {}, "family"),
    ("SOMETHING_NEW", {"risk_type": "X"}, None),
])
def test_domain_derivation_is_fail_closed(action, payload, expected) -> None:
    assert rbac_domains.resolve_domain(action, payload) == expected


def test_stamped_domain_wins_and_invalid_stamp_is_ignored() -> None:
    assert rbac_domains.resolve_domain(
        "SEND_PARENT_NOTIFICATION", {}, stamped="clinic") == "clinic"
    assert rbac_domains.resolve_domain(
        "SEND_PARENT_NOTIFICATION", {"risk_type": "X"}, stamped="not-a-domain"
    ) == "family"
    assert rbac_domains.domain_for_record({
        "action": "SEND_PARENT_NOTIFICATION",
        "payload": {},
        "domain": "attendance",
    }) == "attendance"
    assert rbac_domains.portal_target_domain("adek_esis") == "attendance"
    assert rbac_domains.portal_target_domain("adek_pass") == "roster"
    assert rbac_domains.portal_target_domain("moe_spea_portal") == "grading"
    assert rbac_domains.portal_target_domain("unknown") is None


# ---------------------------------------------------------------------------
# Live API: /me + /rbac/assign-role (PostgreSQL required)
# ---------------------------------------------------------------------------

def _db_available() -> bool:
    try:
        import psycopg2
        from db_config import PG_CONFIG

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=2)
        try:
            return True
        finally:
            conn.close()
    except Exception:
        return False


DB_AVAILABLE = _db_available()
requires_db = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason=(
        "PostgreSQL is not reachable; the live route/execution/assignment "
        "matrix needs the database. This is an environment failure, not a "
        "mocked pass."
    ),
)


def _main_module():
    import main as main_module
    return main_module


@pytest.fixture()
def rbac():
    main = _main_module()
    import security

    school = f"pytest_rbac_{uuid.uuid4().hex[:10]}"
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    main._ensure_rbac_schema()
    yield main, school
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
            (school,),
        )
        cur.execute(
            "DELETE FROM approval_actions WHERE school_id = %s", (school,)
        )
        cur.execute(
            "DELETE FROM role_assignments WHERE school_id = %s", (school,)
        )
        cur.execute("DELETE FROM agent_memory WHERE school_id = %s", (school,))
        cur.execute("DELETE FROM audit_log WHERE school_id = %s", (school,))


def _client(main) -> TestClient:
    import security

    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    return TestClient(main.app, raise_server_exceptions=False)


def _login(client: TestClient, main, school: str, person: str,
           role: str) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    assertion = auth_gibbon.sign_payload({
        "person_id": person,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post(
        "/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    client.cookies.clear()
    return headers


def _audit_rows(main, school: str, action: str) -> list[tuple[str, dict]]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id = %s AND action = %s ORDER BY id",
            (school, action),
        )
        return [(str(row[0]), dict(row[1] or {})) for row in cur.fetchall()]


@requires_db
def test_me_exposes_scopes_perm_version_and_roles(rbac):
    main, school = rbac
    client = _client(main)
    headers = _login(client, main, school, "P-PRINCIPAL", "principal")
    body = client.get("/api/v1/me", headers=headers).json()
    assert body["roles"] == ["principal"]
    assert isinstance(body["perm_version"], int) and body["perm_version"] >= 1
    assert set(body["scopes"]) == EXPECTED_SCOPES["principal"]
    # Legacy field remains for back-compat.
    assert "permissions" in body and body["permissions"]

    teacher = _login(client, main, school, "P-TEACHER", "teacher")
    teacher_body = client.get("/api/v1/me", headers=teacher).json()
    assert teacher_body["roles"] == ["teacher"]
    assert "grading:read" in teacher_body["scopes"]
    assert not any(
        scope.startswith(("clinic:", "roster:"))
        for scope in teacher_body["scopes"]
    )


@requires_db
def test_me_unknown_host_role_is_guest_not_teacher(rbac):
    main, school = rbac
    client = _client(main)
    headers = _login(client, main, school, "P-UNKNOWN", "Wizard")
    body = client.get("/api/v1/me", headers=headers).json()
    assert body["roles"] == ["guest"]
    assert body["scopes"] == []
    assert body["permissions"] == ["chat"]


@requires_db
def test_assign_role_upserts_bumps_version_and_audits(rbac):
    main, school = rbac
    client = _client(main)
    headers = _login(client, main, school, "P-PRINCIPAL", "principal")
    person = f"P-{uuid.uuid4().hex[:8]}"

    first = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": person, "role": "teacher"},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["assignment"]["role"] == "teacher"
    # A first assignment already bumps past the session baseline (1), so a
    # session issued before the change is detectably stale for Phase A2.
    assert first.json()["assignment"]["perm_version"] == 2

    second = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": person, "role": "nurse"},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["assignment"]["role"] == "nurse"
    assert second.json()["assignment"]["perm_version"] == 3

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT role, perm_version FROM role_assignments "
            "WHERE school_id = %s AND person_id = %s",
            (school, person),
        )
        assert cur.fetchone() == ("nurse", 3)

    rows = _audit_rows(main, school, main._RBAC_ASSIGN_ACTION)
    assert [outcome for outcome, _ in rows] == [
        "role_assigned", "role_assigned",
    ]
    assert rows[-1][1]["role"] == "nurse"
    assert rows[-1][1]["previous_role"] == "teacher"
    assert rows[-1][1]["perm_version"] == 3


@requires_db
def test_me_reflects_the_assignment_without_reissuing_the_token(rbac):
    main, school = rbac
    client = _client(main)
    actor_person = f"P-ACTOR-{uuid.uuid4().hex[:8]}"
    person = f"P-TARGET-{uuid.uuid4().hex[:8]}"
    # Issue the target's session BEFORE the change, so the per-request overlay
    # (not the login-time overlay) is what the first assertion exercises.
    target_headers = _login(client, main, school, person, "principal")
    headers = _login(client, main, school, actor_person, "principal")

    assigned = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": person, "role": "nurse"},
        headers=headers,
    )
    assert assigned.status_code == 200, assigned.text

    body = client.get("/api/v1/me", headers=target_headers).json()
    assert body["roles"] == ["nurse"]
    assert set(body["scopes"]) == EXPECTED_SCOPES["nurse"]
    assert body["perm_version"] == 2
    assert body["role_assigned"] is True
    assert body["user"]["role"] == "nurse"
    # The next login resolves the assignment at the session-claims issue site,
    # so the signed token itself carries the new role and perm_version.
    fresh_headers = _login(client, main, school, person, "principal")
    fresh_token = fresh_headers["Authorization"].split(" ", 1)[1]
    fresh_payload = json.loads(
        auth_gibbon.b64url_decode(
            fresh_token.split(".", 1)[0]).decode("utf-8")
    )
    assert fresh_payload["role"] == "nurse"
    assert fresh_payload["perm_version"] == 2
    assert set(fresh_payload["scopes"]) == EXPECTED_SCOPES["nurse"]


@requires_db
def test_assign_role_denied_for_teacher_and_vice_principal_and_audited(rbac):
    main, school = rbac
    client = _client(main)
    target = {"person_id": f"P-{uuid.uuid4().hex[:8]}", "role": "teacher"}

    teacher = _login(client, main, school, "P-TEACHER", "teacher")
    denied = client.post(
        "/api/v1/rbac/assign-role", json=target, headers=teacher)
    assert denied.status_code == 403, denied.text
    assert "rbac:admin" in denied.text or "principal" in denied.text.lower()

    vice = _login(client, main, school, "P-VP", "vice_principal")
    denied_vp = client.post(
        "/api/v1/rbac/assign-role", json=target, headers=vice)
    assert denied_vp.status_code == 403, denied_vp.text

    rows = _audit_rows(main, school, main._RBAC_ASSIGN_ACTION)
    assert [outcome for outcome, _ in rows] == [
        "forbidden_permission", "forbidden_permission",
    ]


@requires_db
def test_system_admin_can_assign_ordinary_roles_but_not_privileged_or_self(rbac):
    main, school = rbac
    client = _client(main)
    actor_person = f"P-IT-{uuid.uuid4().hex[:8]}"
    headers = _login(client, main, school, actor_person, "system_admin")

    me = client.get("/api/v1/me", headers=headers).json()
    assert set(me["scopes"]) == EXPECTED_SCOPES["system_admin"]
    assert not any(scope.endswith(":approve") for scope in me["scopes"])

    ordinary = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": f"P-{uuid.uuid4().hex[:8]}", "role": "teacher"},
        headers=headers,
    )
    assert ordinary.status_code == 200, ordinary.text

    privileged = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": f"P-{uuid.uuid4().hex[:8]}", "role": "principal"},
        headers=headers,
    )
    assert privileged.status_code == 403, privileged.text
    assert privileged.json()["detail"]["code"] == "PRIVILEGED_ROLE_FORBIDDEN"

    self_assign = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": actor_person, "role": "teacher"},
        headers=headers,
    )
    assert self_assign.status_code == 403, self_assign.text
    assert self_assign.json()["detail"]["code"] == "SELF_ASSIGNMENT_FORBIDDEN"
    rows = _audit_rows(main, school, main._RBAC_ASSIGN_ACTION)
    outcomes = [outcome for outcome, _ in rows]
    assert "rbac_privileged_role_denied" in outcomes
    assert "rbac_self_assignment_denied" in outcomes


@requires_db
def test_invalid_role_is_refused_and_audited(rbac):
    main, school = rbac
    client = _client(main)
    headers = _login(client, main, school, "P-PRINCIPAL", "principal")
    response = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": "P-1", "role": "Wizard"},
        headers=headers,
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INVALID_ROLE"
    rows = _audit_rows(main, school, main._RBAC_ASSIGN_ACTION)
    assert rows[-1][0] == "rbac_invalid_role"


@requires_db
def test_assignment_is_school_scoped(rbac):
    main, school_a = rbac
    school_b = f"pytest_rbac_{uuid.uuid4().hex[:10]}"
    client = _client(main)
    actor_person = f"P-ACTOR-{uuid.uuid4().hex[:8]}"
    person = f"P-TARGET-{uuid.uuid4().hex[:8]}"

    headers_a = _login(client, main, school_a, actor_person, "principal")
    assigned = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": person, "role": "nurse"},
        headers=headers_a,
    )
    assert assigned.status_code == 200, assigned.text

    headers_b = _login(client, main, school_b, person, "principal")
    body = client.get("/api/v1/me", headers=headers_b).json()
    assert body["roles"] == ["principal"]
    assert set(body["scopes"]) == EXPECTED_SCOPES["principal"]

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM audit_log WHERE school_id = %s", (school_b,))
        cur.execute(
            "DELETE FROM role_assignments WHERE school_id = %s", (school_b,)
        )


@requires_db
def test_role_assignments_ddl_is_idempotent_and_existing_safe(rbac):
    main, _school = rbac
    main._ensure_rbac_schema()
    main._ensure_rbac_schema()
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'role_assignments' ORDER BY ordinal_position"
        )
        columns = [row[0] for row in cur.fetchall()]
    assert columns == [
        "person_id", "school_id", "role", "perm_version", "updated_at",
    ]


# ---------------------------------------------------------------------------
# Phase A2 — route gates, execution scope, freshness and withdraw (live DB)
# ---------------------------------------------------------------------------

def _stage(main, school: str, action: str, payload: dict | None = None,
           *, created_by: str = "tester") -> str:
    body = {**(payload or {}), "school_id": school}
    return main.approval_store.stage(
        action, "WRITE", f"RBAC matrix test {action}", body,
        created_by=created_by,
    )


def _approval_status(main, action_id: str) -> str:
    record = main.approval_store.get(action_id)
    assert record is not None
    return str(record.get("status"))


def _api_key_headers(key: str) -> dict[str, str]:
    return {"X-API-Key": key}


@requires_db
def test_route_gate_matrix_per_role(rbac, monkeypatch):
    main, school = rbac
    client = _client(main)
    people = {
        "principal": "P-PRINCIPAL",
        "vice_principal": "P-VP",
        "front_office": "P-FO",
        "nurse": "P-NURSE",
        "teacher": "P-TEACHER",
        "system_admin": "P-IT",
    }
    headers = {
        role: _login(client, main, school, person, role)
        for role, person in people.items()
    }
    monkeypatch.setattr(main, "API_KEYS", {school: "rbac-service-key"})

    def status(path: str, role: str) -> int:
        return client.get(path, headers=headers[role]).status_code

    # Clinic: nurse + principal only.
    assert status("/api/v1/clinic/students", "principal") == 200
    assert status("/api/v1/clinic/students", "nurse") == 200
    for role in ("vice_principal", "front_office", "system_admin",
                 "teacher"):
        assert status("/api/v1/clinic/students", role) == 403, role
    assert client.get("/api/v1/clinic/students",
                      headers=_api_key_headers("rbac-service-key")).status_code == 403

    # Grading: teacher + principal only.  Service has grading:propose, which
    # satisfies grading:read by rank (decision 5 sync scope).
    assert status("/api/v1/grading/assessments", "principal") == 200
    assert status("/api/v1/grading/assessments", "teacher") == 200
    for role in ("vice_principal", "nurse", "front_office", "system_admin"):
        assert status("/api/v1/grading/assessments", role) == 403, role
    assert client.get("/api/v1/grading/assessments",
                      headers=_api_key_headers("rbac-service-key")).status_code == 200

    # Connectors: per-person staff routes are content reads (chat rule), so
    # every content role passes; system_admin is content-excluded and the
    # service key is blocked on this prefix (never a sync route).
    for role in ("principal", "vice_principal", "front_office", "nurse",
                 "teacher"):
        assert status("/api/v1/plugin/connectors", role) == 200, role
    assert status("/api/v1/plugin/connectors", "system_admin") == 403
    assert client.get("/api/v1/plugin/connectors",
                      headers=_api_key_headers("rbac-service-key")).status_code == 403

    # Attendance: front office, VP, teacher (propose rank), principal; no nurse.
    for role in ("principal", "vice_principal", "front_office", "teacher"):
        assert status("/api/v1/attendance/issues", role) == 200, role
    assert status("/api/v1/attendance/issues", "nurse") == 403
    assert status("/api/v1/attendance/issues", "system_admin") == 403
    assert client.get("/api/v1/attendance/issues",
                      headers=_api_key_headers("rbac-service-key")).status_code == 200

    # Approval queue: any approver; service and IT have no :approve.
    for role in ("principal", "vice_principal", "front_office", "nurse",
                 "teacher"):
        assert status("/api/v1/approvals/pending", role) == 200, role
    assert status("/api/v1/approvals/pending", "system_admin") == 403
    assert client.get("/api/v1/approvals/pending",
                      headers=_api_key_headers("rbac-service-key")).status_code == 403

    # Service read/sync matrix: roster, attendance, grading, family and SIS
    # sync are allowed; clinic, audit, RBAC, outbox and approvals are not.
    service = _api_key_headers("rbac-service-key")
    assert client.get("/api/v1/graph/paths", headers=service).status_code == 200
    assert client.get("/api/v1/families/none/inbox",
                      headers=service).status_code != 403
    assert client.get("/api/v1/sis/status", headers=service).status_code == 200
    assert client.get("/api/v1/clinic/students",
                      headers=service).status_code == 403
    assert client.get("/api/v1/audit/log", headers=service).status_code == 403
    assert client.get("/api/v1/outbox", headers=service).status_code == 403
    assert client.post("/api/v1/rbac/assign-role",
                       json={"person_id": "P-1", "role": "teacher"},
                       headers=service).status_code == 403
    dummy_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {})
    assert client.post(f"/api/v1/approvals/{dummy_id}/execute",
                       json={"decision": "approve"},
                       headers=service).status_code == 403
    assert client.post("/api/v1/outbox/1/retry",
                       headers=service).status_code == 403
    assert client.post(f"/api/v1/approvals/{dummy_id}/restage",
                       json={}, headers=service).status_code == 403
    assert client.post(f"/api/v1/approvals/{dummy_id}/withdraw",
                       headers=service).status_code == 403

    # Audit and outbox are scoped queues, not content bypasses.
    assert status("/api/v1/audit/log", "nurse") == 200
    assert status("/api/v1/audit/log", "front_office") == 403
    assert status("/api/v1/outbox", "front_office") == 200
    assert status("/api/v1/outbox", "teacher") == 403
    assert status("/api/v1/outbox", "vice_principal") == 403


@requires_db
def test_execute_scope_denies_force_and_replay_before_shortcut(rbac):
    main, school = rbac
    client = _client(main)
    principal = _login(client, main, school, "P-PRINCIPAL", "principal")
    vp = _login(client, main, school, "P-VP", "vice_principal")
    nurse = _login(client, main, school, "P-NURSE", "nurse")
    teacher = _login(client, main, school, "P-TEACHER", "teacher")

    clinic_id = _stage(main, school, "APPLY_CLINIC_ATTENDANCE_EFFECT",
                       {"clinic_episode_id": 1, "effect": "PRESENT"})
    denied = client.post(
        f"/api/v1/approvals/{clinic_id}/execute",
        json={"decision": "approve", "reviewer": "vp", "force": True},
        headers=vp,
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "SCOPE_DENIED"
    assert _approval_status(main, clinic_id) == "PENDING_HUMAN_APPROVAL"

    grading_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {})
    nurse_denied = client.post(
        f"/api/v1/approvals/{grading_id}/execute",
        json={"decision": "approve", "reviewer": "nurse"},
        headers=nurse,
    )
    assert nurse_denied.status_code == 403, nurse_denied.text

    allowed = client.post(
        f"/api/v1/approvals/{grading_id}/execute",
        json={"decision": "approve", "reviewer": "teacher"},
        headers=teacher,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "EXECUTED"
    assert _approval_status(main, grading_id) == "EXECUTED"

    # The replay shortcut now sits behind the same scope check.
    replay_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {})
    first = client.post(
        f"/api/v1/approvals/{replay_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=principal,
    )
    assert first.status_code == 200, first.text
    replay = client.post(
        f"/api/v1/approvals/{replay_id}/execute",
        json={"decision": "approve", "reviewer": "nurse"},
        headers=nurse,
    )
    assert replay.status_code == 403, replay.text
    assert replay.json()["detail"]["code"] == "SCOPE_DENIED"

    # An ambiguous legacy/custom action is refused for everyone, including a
    # principal: the domain is never guessed into a wider scope.
    unknown_id = _stage(main, school, "SOMETHING_NEW", {})
    unresolved = client.post(
        f"/api/v1/approvals/{unknown_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=principal,
    )
    assert unresolved.status_code == 403, unresolved.text
    assert unresolved.json()["detail"]["code"] == "DOMAIN_UNRESOLVED"
    assert _approval_status(main, unknown_id) == "PENDING_HUMAN_APPROVAL"

    rows = _audit_rows(main, school, "REVIEW_GRADE_ANOMALY")
    assert any(outcome == "DENIED" and detail.get("domain") == "grading"
               for outcome, detail in rows)
    approved = [d for o, d in rows if o == "APPROVED"]
    assert any(
        detail.get("applied_scope") == "grading:approve"
        and detail.get("approved_by_role") == "teacher"
        for detail in approved
    )


@requires_db
def test_execute_batch_denies_only_out_of_scope_items(rbac):
    main, school = rbac
    client = _client(main)
    teacher = _login(client, main, school, "P-TEACHER", "teacher")
    batch_id = f"batch-{uuid.uuid4().hex[:8]}"
    grading_id = _stage(main, school, "REVIEW_GRADE_ANOMALY",
                        {"batch_id": batch_id})
    clinic_id = _stage(main, school, "APPLY_CLINIC_ATTENDANCE_EFFECT",
                       {"batch_id": batch_id, "clinic_episode_id": 2})

    response = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "teacher"},
        headers=teacher,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    by_id = {item["action_id"]: item for item in body["items"]}
    assert by_id[grading_id]["status"] == "EXECUTED"
    assert by_id[clinic_id]["status"] == "DENIED"
    assert "student_id" not in by_id[clinic_id]
    assert body["counts"]["blocked"] >= 1
    assert _approval_status(main, clinic_id) == "PENDING_HUMAN_APPROVAL"


@requires_db
def test_retry_and_restage_enforce_domain_scope(rbac):
    main, school = rbac
    client = _client(main)
    front_office = _login(client, main, school, "P-FO", "front_office")
    nurse = _login(client, main, school, "P-NURSE", "nurse")

    clinic_id = _stage(main, school, "APPLY_CLINIC_ATTENDANCE_EFFECT",
                       {"clinic_episode_id": 3})
    outbox = main.action_outbox_store.start(
        clinic_id, "rbacTest", {"school_id": school})
    main.action_outbox_store.fail(outbox["id"], "forced failure")
    retry = client.post(f"/api/v1/outbox/{outbox['id']}/retry",
                        headers=front_office)
    assert retry.status_code == 403, retry.text
    assert retry.json()["detail"]["code"] == "SCOPE_DENIED"

    rejected_id = _stage(main, school, "APPLY_CLINIC_ATTENDANCE_EFFECT",
                         {"clinic_episode_id": 4})
    main.approval_store.resolve(
        rejected_id, "REJECTED", None,
        rejection_reason="rejected in matrix test",
        approved_by_user_id="P-NURSE", approved_by_role="nurse",
    )
    denied = client.post(f"/api/v1/approvals/{rejected_id}/restage",
                         json={"reviewer": "fo"}, headers=front_office)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "SCOPE_DENIED"

    allowed = client.post(f"/api/v1/approvals/{rejected_id}/restage",
                          json={"reviewer": "nurse"}, headers=nurse)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] in {"STAGED", "ALREADY_PENDING"}
    assert allowed.json()["created"] is True


@requires_db
def test_pending_list_filters_to_approvable_domains(rbac):
    main, school = rbac
    client = _client(main)
    headers = {
        "principal": _login(client, main, school, "P-PRINCIPAL", "principal"),
        "nurse": _login(client, main, school, "P-NURSE", "nurse"),
        "teacher": _login(client, main, school, "P-TEACHER", "teacher"),
        "front_office": _login(client, main, school, "P-FO", "front_office"),
    }
    clinic_id = _stage(main, school, "APPLY_CLINIC_ATTENDANCE_EFFECT",
                       {"clinic_episode_id": 5})
    grading_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {})
    attendance_id = _stage(main, school, "SEND_PARENT_NOTIFICATION",
                           {"outreach_kind": "ATTENDANCE_ESCALATION"})
    family_id = _stage(main, school, "SEND_FAMILY_DIGEST", {})

    def listed(role: str) -> set[str]:
        body = client.get("/api/v1/approvals/pending",
                          headers=headers[role]).json()
        return {item["action_id"] for item in body["pending_actions"]}

    assert {clinic_id, grading_id, attendance_id, family_id} <= listed("principal")
    assert listed("nurse") == {clinic_id}
    assert listed("teacher") == {grading_id}
    assert listed("front_office") == {attendance_id, family_id}


@requires_db
def test_stale_perm_version_refuses_sensitive_action(rbac):
    main, school = rbac
    client = _client(main)
    target = f"P-TARGET-{uuid.uuid4().hex[:8]}"
    target_headers = _login(client, main, school, target, "principal")
    actor_headers = _login(client, main, school, "P-ACTOR", "principal")
    grading_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {})

    assigned = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": target, "role": "teacher"},
        headers=actor_headers,
    )
    assert assigned.status_code == 200, assigned.text

    stale = client.post(
        f"/api/v1/approvals/{grading_id}/execute",
        json={"decision": "approve", "reviewer": "target"},
        headers=target_headers,
    )
    assert stale.status_code == 403, stale.text
    assert stale.json()["detail"]["code"] == "PERM_VERSION_STALE"
    assert _approval_status(main, grading_id) == "PENDING_HUMAN_APPROVAL"
    rows = _audit_rows(
        main, school, f"POST /api/v1/approvals/{grading_id}/execute")
    assert any(outcome == "stale_perm_version" for outcome, _ in rows)


@requires_db
def test_self_assignment_refused_even_for_principal(rbac):
    main, school = rbac
    client = _client(main)
    person = f"P-PRINCIPAL-{uuid.uuid4().hex[:8]}"
    headers = _login(client, main, school, person, "principal")
    denied = client.post(
        "/api/v1/rbac/assign-role",
        json={"person_id": person, "role": "nurse"},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "SELF_ASSIGNMENT_FORBIDDEN"


@requires_db
def test_proposer_withdraw_requires_own_pending_item(rbac):
    main, school = rbac
    client = _client(main)
    proposer = f"P-PROPOSER-{uuid.uuid4().hex[:8]}"
    owner_headers = _login(client, main, school, proposer, "teacher")
    other_headers = _login(client, main, school, "P-OTHER", "teacher")
    grading_id = _stage(main, school, "REVIEW_GRADE_ANOMALY", {},
                        created_by=proposer)

    denied = client.post(f"/api/v1/approvals/{grading_id}/withdraw",
                         headers=other_headers)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "WITHDRAW_FORBIDDEN"
    assert _approval_status(main, grading_id) == "PENDING_HUMAN_APPROVAL"

    withdrawn = client.post(f"/api/v1/approvals/{grading_id}/withdraw",
                            headers=owner_headers)
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "WITHDRAWN"
    assert _approval_status(main, grading_id) == "REJECTED"


def _approve_with_provenance(main, action_id: str, role: str,
                             user: str = "P-APPROVER") -> None:
    main.approval_store.resolve(
        action_id, "APPROVED", {"simulated": True},
        approved_by_user_id=user, approved_by_role=role,
    )


@requires_db
def test_sinker_requires_recorded_domain_approver(rbac):
    main, school = rbac
    client = _client(main)
    principal = _login(client, main, school, "P-PRINCIPAL", "principal")

    def sinker(action_id: str, target: str = "adek_esis"):
        return client.post(
            "/api/v1/sinker/execute",
            json={"action_id": action_id, "portal_target": target,
                  "payload": {}},
            headers=principal,
        )

    valid_id = _stage(main, school, "UPDATE_ATTENDANCE_EXCUSED",
                      {"attendance_date": "2026-12-01"})
    _approve_with_provenance(main, valid_id, "front_office", "P-FO")
    allowed = sinker(valid_id)
    assert allowed.status_code != 403, allowed.text
    allow_rows = _audit_rows(main, school, "sinker.execute")
    assert any(
        detail.get("domain") == "attendance"
        and detail.get("applied_scope") == "attendance:approve"
        and detail.get("approved_by_role") == "front_office"
        for _outcome, detail in allow_rows
    )

    mismatch = sinker(valid_id, target="moe_spea_portal")
    assert mismatch.status_code == 403, mismatch.text
    assert mismatch.json()["detail"]["code"] == "DOMAIN_MISMATCH"

    legacy_id = _stage(main, school, "UPDATE_ATTENDANCE_EXCUSED", {})
    main.approval_store.resolve(
        legacy_id, "APPROVED", {"simulated": True})
    legacy = sinker(legacy_id)
    assert legacy.status_code == 403, legacy.text
    assert legacy.json()["detail"]["code"] == "SINKER_PROVENANCE_MISSING"

    wrong_id = _stage(main, school, "UPDATE_ATTENDANCE_EXCUSED", {})
    _approve_with_provenance(main, wrong_id, "teacher", "P-TEACHER")
    wrong = sinker(wrong_id)
    assert wrong.status_code == 403, wrong.text
    assert wrong.json()["detail"]["code"] == "SCOPE_DENIED"

    unknown_id = _stage(main, school, "SOMETHING_NEW", {})
    _approve_with_provenance(main, unknown_id, "principal")
    unresolved = sinker(unknown_id)
    assert unresolved.status_code == 403, unresolved.text
    assert unresolved.json()["detail"]["code"] == "DOMAIN_UNRESOLVED"

    denied = [
        detail for outcome, detail in _audit_rows(
            main, school, "sinker.execute")
        if outcome == "DENIED"
    ]
    reasons = {detail.get("reason") for detail in denied}
    assert "sinker_approved_by_role_missing" in reasons
    assert "sinker_approver_out_of_scope" in reasons
    assert "sinker_domain_unresolved" in reasons
    assert "sinker_target_domain_mismatch" in reasons
