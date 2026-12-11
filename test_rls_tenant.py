"""RBAC Phase C — PostgreSQL RLS tenant isolation (docs/RBAC-PLAN.md §5.2).

The local developer account (``msoe_admin``) is a superuser and therefore
BYPASSES row-level security, so these tests prove nothing unless they connect
as a dedicated non-superuser role.  The module fixture creates (idempotently)
``msoe_rls_test``, grants it DML only, applies the *strict* policies through
the same boot builder production uses (``db_config.apply_rls_policies``), and
restores the env-configured mode on teardown.

If role creation is not permitted or Postgres is down, the fixture skips
loudly with the exact error — it never fake-passes.
"""

from __future__ import annotations

import ast
import os
import re
import threading
from pathlib import Path

import psycopg2
import pytest

import db_config
import tenant_context

TEST_ROLE = "msoe_rls_test"
TEST_PASSWORD = os.environ.get("MSOE_RLS_TEST_PASSWORD", "msoe_rls_test_2026")
SCHOOL_A = "rls-test-a"
SCHOOL_B = "rls-test-b"
ACTOR = "rls-test"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def test_cfg() -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", TEST_PASSWORD):
        pytest.skip("MSOE_RLS_TEST_PASSWORD has characters the role DDL rejects")
    owner_cfg = dict(db_config.PG_CONFIG)
    try:
        conn = psycopg2.connect(**owner_cfg, connect_timeout=5)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"Postgres unavailable for RLS tests: {exc!r}")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            row = cur.fetchone()
            if not row or not row[0]:
                pytest.skip(
                    f"RLS tests need a superuser/owner connection to create "
                    f"role {TEST_ROLE!r}; current user cannot: {row!r}")
            cur.execute(
                "DO $$ BEGIN "
                f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{TEST_ROLE}') THEN "
                f"CREATE ROLE {TEST_ROLE} LOGIN PASSWORD '{TEST_PASSWORD}' "
                "NOSUPERUSER NOBYPASSRLS; END IF; END $$")
            cur.execute(
                f"ALTER ROLE {TEST_ROLE} WITH LOGIN PASSWORD '{TEST_PASSWORD}' "
                "NOSUPERUSER NOBYPASSRLS")
            cur.execute(f"GRANT USAGE ON SCHEMA public TO {TEST_ROLE}")
            cur.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                f"IN SCHEMA public TO {TEST_ROLE}")
            cur.execute(
                f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {TEST_ROLE}")
            cur.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {TEST_ROLE}")
            cur.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                f"GRANT USAGE, SELECT ON SEQUENCES TO {TEST_ROLE}")
            db_config.apply_rls_policies(cur, mode="strict")
        conn.commit()
    except Exception as exc:
        conn.rollback()
        pytest.skip(f"cannot create RLS test role {TEST_ROLE}: {exc!r}")
    finally:
        conn.close()
    cfg = dict(owner_cfg)
    cfg["user"] = TEST_ROLE
    cfg["password"] = TEST_PASSWORD
    yield cfg
    # Teardown: remove seed rows and restore the env-configured mode.
    try:
        conn = psycopg2.connect(**owner_cfg, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                _cleanup(cur)
                db_config.apply_rls_policies(cur, mode=db_config.rls_mode())
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # role/policies are idempotent; a down DB has nothing to restore


def _cleanup(cur) -> None:
    cur.execute("DELETE FROM action_outbox WHERE idempotency_key LIKE 'rls-test%'")
    cur.execute("DELETE FROM consent_tokens WHERE school_id LIKE 'rls-test%'")
    cur.execute("DELETE FROM audit_log WHERE actor = %s", (ACTOR,))
    cur.execute("DELETE FROM approval_actions WHERE action_id = 'ACT-RLS1'")
    cur.execute("DELETE FROM schools WHERE school_id LIKE 'rls-test%'")


@pytest.fixture()
def owner(test_cfg):
    conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            _cleanup(cur)
        conn.commit()
        yield conn
    finally:
        conn.close()


def _as_test_role(test_cfg, tenant: str = ""):
    """Dedicated test-role connection with the tenant GUC set.

    Session-scoped here because one test connection spans several commits;
    production's ``get_pg_cursor`` re-sets the GUC transaction-locally on
    every call instead (which is why a post-commit statement in a fresh
    ``get_pg_cursor`` block is covered by that block's own set_config).
    """
    conn = psycopg2.connect(**test_cfg, connect_timeout=5)
    cur = conn.cursor()
    cur.execute("SELECT set_config('app.current_tenant_id', %s, false)", (tenant,))
    return conn, cur


def _seed_school(owner_conn, school_id: str) -> None:
    with owner_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO schools (school_id, name) VALUES (%s, 'rls test') "
            "ON CONFLICT (school_id) DO NOTHING", (school_id,))
    owner_conn.commit()


# ---------------------------------------------------------------------------
# tenant_context (no DB)
# ---------------------------------------------------------------------------

def test_tenant_context_roundtrip_and_nesting():
    assert tenant_context.current_tenant() == ""
    with tenant_context.tenant_scope(SCHOOL_A):
        assert tenant_context.current_tenant() == SCHOOL_A
        with tenant_context.tenant_scope(SCHOOL_B):
            assert tenant_context.current_tenant() == SCHOOL_B
        assert tenant_context.current_tenant() == SCHOOL_A
    assert tenant_context.current_tenant() == ""
    with tenant_context.tenant_scope(None):
        assert tenant_context.current_tenant() == ""


def test_predicate_text_per_mode():
    guc = "NULLIF(current_setting('app.current_tenant_id', true), '')"
    strict = db_config.tenant_predicate("strict")
    permissive = db_config.tenant_predicate("permissive")
    assert f"school_id = {guc}" in strict
    assert "IS NULL" not in strict
    assert f"{guc} IS NULL OR school_id = {guc}" in permissive
    # Strict audit reads stay tenant-only; the pre-auth exception is writes.
    assert "'unauthenticated'" not in db_config.tenant_predicate("strict", audit=True)
    audit_check = db_config.tenant_predicate("strict", audit=True, check=True)
    assert "'unauthenticated'" in audit_check
    with pytest.raises(ValueError):
        db_config.tenant_predicate("bogus")


def test_middleware_contextvar_reaches_sync_endpoint():
    """The require_api_key pattern: set the ContextVar in BaseHTTPMiddleware,
    read it in a sync (threadpool) endpoint. Proves the propagation mechanics
    main.py relies on."""
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.middleware("http")
    async def _tenant_mw(request: Request, call_next):
        token = tenant_context.set_tenant(request.headers.get("x-test-school", ""))
        try:
            return await call_next(request)
        finally:
            tenant_context.reset_tenant(token)

    @app.get("/probe")
    def probe():
        return {"tenant": tenant_context.current_tenant()}

    client = TestClient(app)
    assert client.get("/probe", headers={"x-test-school": SCHOOL_A}).json() == {
        "tenant": SCHOOL_A}
    assert client.get("/probe").json() == {"tenant": ""}
    assert tenant_context.current_tenant() == ""


# ---------------------------------------------------------------------------
# db_config.pg_connect plumbing (as the test role via MSOE_PG_APP_*)
# ---------------------------------------------------------------------------

def test_pg_connect_sets_tenant_and_does_not_leak(test_cfg, monkeypatch):
    for key, env_name in (("host", "MSOE_PG_APP_HOST"), ("port", "MSOE_PG_APP_PORT"),
                          ("dbname", "MSOE_PG_APP_DATABASE"),
                          ("user", "MSOE_PG_APP_USER"),
                          ("password", "MSOE_PG_APP_PASSWORD")):
        monkeypatch.setenv(env_name, str(test_cfg[key]))
    with tenant_context.tenant_scope(SCHOOL_A):
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_setting('app.current_tenant_id', true)")
                assert cur.fetchone()[0] == SCHOOL_A
                cur.execute("SELECT current_user")
                assert cur.fetchone()[0] == TEST_ROLE
        finally:
            conn.close()
    # A fresh connection with no tenant in scope must not inherit school_a:
    # connections are per-call and never pooled, so the session GUC dies here.
    conn = db_config.pg_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_setting('app.current_tenant_id', true)")
            assert cur.fetchone()[0] in (None, "")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Strict policy behaviour (test role, strict policies applied by fixture)
# ---------------------------------------------------------------------------

def test_strict_tenant_isolation(test_cfg, owner):
    _seed_school(owner, SCHOOL_B)
    conn, cur = _as_test_role(test_cfg, SCHOOL_A)
    try:
        cur.execute("INSERT INTO schools (school_id, name) VALUES (%s, 'a')", (SCHOOL_A,))
        conn.commit()
        cur.execute("SELECT school_id FROM schools WHERE school_id LIKE 'rls-test%' "
                    "ORDER BY school_id")
        assert [r[0] for r in cur.fetchall()] == [SCHOOL_A]  # b invisible
        cur.execute("SELECT COUNT(*) FROM schools WHERE school_id = %s", (SCHOOL_B,))
        assert cur.fetchone()[0] == 0
        with pytest.raises(psycopg2.Error) as excinfo:
            cur.execute("INSERT INTO schools (school_id, name) VALUES (%s, 'b')",
                        (SCHOOL_B,))
            conn.commit()
        assert "row-level security" in str(excinfo.value).lower()
        conn.rollback()
        cur.execute("UPDATE schools SET name = 'hijack' WHERE school_id = %s",
                    (SCHOOL_B,))
        assert cur.rowcount == 0
        conn.commit()
    finally:
        conn.close()


def test_strict_unset_guc_denied_but_audit_unauthenticated_allowed(test_cfg, owner):
    _seed_school(owner, SCHOOL_B)
    conn, cur = _as_test_role(test_cfg, "")
    try:
        cur.execute("SELECT COUNT(*) FROM schools WHERE school_id = %s", (SCHOOL_B,))
        assert cur.fetchone()[0] == 0
        with pytest.raises(psycopg2.Error):
            cur.execute("INSERT INTO schools (school_id) VALUES (%s)", (SCHOOL_A,))
            conn.commit()
        conn.rollback()
        # Rule 9: pre-auth audit rows keep working in strict mode.
        cur.execute(
            "INSERT INTO audit_log (school_id, actor, event_type, action, outcome) "
            "VALUES ('unauthenticated', %s, 'auth_rejection', 'probe', 'denied')",
            (ACTOR,))
        conn.commit()
        with pytest.raises(psycopg2.Error):
            cur.execute(
                "INSERT INTO audit_log (school_id, actor, event_type, action, outcome) "
                "VALUES (%s, %s, 'auth_rejection', 'probe', 'denied')",
                (SCHOOL_A, ACTOR))
            conn.commit()
        conn.rollback()
    finally:
        conn.close()
    # Tenant-matching audit insert works when the GUC is that tenant.
    conn, cur = _as_test_role(test_cfg, SCHOOL_A)
    try:
        cur.execute(
            "INSERT INTO audit_log (school_id, actor, event_type, action, outcome) "
            "VALUES (%s, %s, 'auth_rejection', 'probe', 'ok')", (SCHOOL_A, ACTOR))
        conn.commit()
    finally:
        conn.close()


def test_permissive_unset_guc_allows_then_strict_restored(test_cfg, owner):
    _seed_school(owner, SCHOOL_B)
    try:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="permissive")
            conn.commit()
        finally:
            conn.close()
        conn, cur = _as_test_role(test_cfg, "")
        try:
            cur.execute("SELECT COUNT(*) FROM schools WHERE school_id = %s",
                        (SCHOOL_B,))
            assert cur.fetchone()[0] == 1  # gradual adoption: unset allows
            conn.rollback()
        finally:
            conn.close()
        conn, cur = _as_test_role(test_cfg, SCHOOL_A)
        try:
            cur.execute("SELECT COUNT(*) FROM schools WHERE school_id = %s",
                        (SCHOOL_B,))
            assert cur.fetchone()[0] == 0  # set GUC still enforces
            conn.rollback()
        finally:
            conn.close()
    finally:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="strict")
            conn.commit()
        finally:
            conn.close()


def test_consent_token_capability_guc(test_cfg, owner):
    token_hash = "rlstesttokenhash" + "0" * 40
    with owner.cursor() as cur:
        cur.execute(
            "INSERT INTO consent_tokens (token_hash, school_id, policy_slug, expires_at) "
            "VALUES (%s, %s, 'rls_test', NOW() + INTERVAL '1 hour') "
            "ON CONFLICT (token_hash) DO NOTHING", (token_hash, SCHOOL_B))
    owner.commit()
    # Wrong tenant, no capability GUC: invisible.
    conn, cur = _as_test_role(test_cfg, SCHOOL_A)
    try:
        cur.execute("SELECT token_hash FROM consent_tokens WHERE token_hash = %s",
                    (token_hash,))
        assert cur.fetchall() == []
        conn.rollback()
    finally:
        conn.close()
    # Public sign path: no tenant, but the token-hash GUC authorises this row.
    conn, cur = _as_test_role(test_cfg, "")
    try:
        cur.execute("SELECT set_config('app.consent_token_hash', %s, true)",
                    (token_hash,))
        cur.execute(
            "UPDATE consent_tokens SET consumed_at = NOW() WHERE token_hash = %s "
            "RETURNING school_id", (token_hash,))
        row = cur.fetchone()
        assert row is not None and row[0] == SCHOOL_B
        conn.commit()
    finally:
        conn.close()


def test_action_outbox_school_backfill(test_cfg, owner):
    with owner.cursor() as cur:
        cur.execute(
            "INSERT INTO approval_actions (action_id, school_id, action, reason, payload) "
            "VALUES ('ACT-RLS1', %s, 'RLS_TEST', 'rls backfill probe', '{}') "
            "ON CONFLICT (action_id) DO NOTHING", (SCHOOL_A,))
        cur.execute(
            "INSERT INTO action_outbox (idempotency_key, action_id, target, payload, "
            "status, school_id) VALUES ('rls-test-outbox', 'ACT-RLS1', 'test', '{}', "
            "'PENDING', NULL) ON CONFLICT (idempotency_key) DO NOTHING")
        updated = db_config.backfill_action_outbox_school(cur)
        cur.execute("SELECT school_id FROM action_outbox "
                    "WHERE idempotency_key = 'rls-test-outbox'")
        school_id = cur.fetchone()[0]
    owner.commit()
    assert updated >= 1
    assert school_id == SCHOOL_A


# ---------------------------------------------------------------------------
# Phase C2 — owned-module conversion scan (no owner query connections)
# ---------------------------------------------------------------------------

#: Modules owned by the C2 conversion. DDL in these modules must run via
#: ``db_config.pg_connect(owner=True)``; every query connection must run via
#: ``db_config.pg_connect()`` so the runtime role + tenant GUC apply.
C2_OWNED_MODULES = (
    "alan/goals.py",
    "alan/approvals.py",
    "alan/proactive.py",
    "grading_engine.py",
    "attendance_comms.py",
    "pii_guard.py",
    "alan/curfew_release_worker.py",
    "alan/durable_worker.py",
    "alan/worker.py",
    "alan/proactive_worker.py",
    "alan/events.py",
)

#: Exact allowlist for direct owner-config query connections. Empty by
#: design after C2: any ``psycopg2.connect(**PG_CONFIG)`` (or the
#: ``db_config.PG_CONFIG`` spelling) in an owned module is a tenant bypass.
#: Entries would map ``"path:lineno"`` to the reason it must stay owner.
C2_QUERY_OWNER_ALLOWLIST: dict[str, str] = {}

#: Exact owner-connection sites allowed after C2: ``(path, function)`` ->
#: reason. Only schema-bootstrap helpers may open the owner connection.
C2_OWNER_SITES = {
    ("grading_engine.py", "_connect_owner"):
        "grading ensure_schema DDL only; runtime role has no DDL rights",
    ("attendance_comms.py", "_connect_owner"):
        "attendance ensure_attendance_schema DDL only; runtime role has no DDL rights",
}

#: Exact runtime ``pg_connect()`` call counts per owned module after C2.
C2_RUNTIME_PG_CONNECT_COUNTS = {
    "alan/goals.py": 1,            # _connect helper
    "alan/approvals.py": 6,        # one per query function (no helper)
    "alan/proactive.py": 1,        # _connect helper
    "grading_engine.py": 1,        # _connect helper (queries)
    "attendance_comms.py": 1,      # _connect helper (queries)
    "pii_guard.py": 1,             # roster lookup
    "alan/curfew_release_worker.py": 0,  # composes store/outbox/dispatch
    "alan/durable_worker.py": 0,         # composes goals service
    "alan/worker.py": 0,                 # composes chat_service
    "alan/proactive_worker.py": 0,       # composes chat_service
    "alan/events.py": 1,                 # _connect helper (C1)
}

_C2_QUERY_PATTERNS = (
    re.compile(r"psycopg2\.connect\s*\(\s*\*\*\s*PG_CONFIG\b"),
    re.compile(r"\.connect\s*\(\s*\*\*\s*db_config\.PG_CONFIG\b"),
    re.compile(r"\.connect\s*\(\s*\*\*\s*PG_APP_CONFIG\b"),
)


def _c2_calls_by_function(path: Path):
    """(function -> called names, owner sites, runtime pg_connect count)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls: dict[str, set[str]] = {}
    owner_sites: set[tuple[str, str]] = set()
    runtime_count = 0

    def visit(node, current_fn: str) -> None:
        nonlocal runtime_count
        for child in ast.iter_child_nodes(node):
            fn = current_fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = child.name
                calls.setdefault(fn, set())
            if isinstance(child, ast.Call):
                func = child.func
                called = None
                if isinstance(func, ast.Attribute):
                    called = func.attr
                elif isinstance(func, ast.Name):
                    called = func.id
                if called:
                    calls.setdefault(fn, set()).add(called)
                if called == "pg_connect":
                    is_owner = any(
                        kw.arg == "owner" and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                        for kw in child.keywords)
                    if is_owner:
                        owner_sites.add((str(path), fn))
                    else:
                        runtime_count += 1
            visit(child, fn)

    visit(tree, "<module>")
    return calls, owner_sites, runtime_count


def test_c2_no_owner_query_connections_in_owned_modules():
    root = Path(__file__).parent
    query_hits: list[str] = []
    owner_sites: set[tuple[str, str]] = set()
    runtime_counts: dict[str, int] = {}
    calls_by_module: dict[str, dict[str, set[str]]] = {}
    for rel in C2_OWNED_MODULES:
        path = root / rel
        source = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(source.splitlines(), start=1):
            if any(pat.search(line) for pat in _C2_QUERY_PATTERNS):
                query_hits.append(f"{rel}:{lineno}")
        calls, sites, runtime_count = _c2_calls_by_function(path)
        # Normalise owner sites to repo-relative paths.
        owner_sites |= {(rel, fn) for _p, fn in sites}
        runtime_counts[rel] = runtime_count
        calls_by_module[rel] = calls
    # No direct owner-config query connection outside the exact allowlist,
    # and no stale allowlist entries.
    assert sorted(query_hits) == sorted(C2_QUERY_OWNER_ALLOWLIST), (
        f"owner query connections {sorted(query_hits)} != exact allowlist "
        f"{sorted(C2_QUERY_OWNER_ALLOWLIST)} "
        f"({C2_QUERY_OWNER_ALLOWLIST})")
    # Owner connections only at the exact documented DDL helpers.
    assert owner_sites == set(C2_OWNER_SITES), (
        f"owner pg_connect sites {sorted(owner_sites)} != "
        f"{sorted(C2_OWNER_SITES)} ({C2_OWNER_SITES})")
    # Schema bootstrap must actually route through the owner helper.
    assert "_connect_owner" in calls_by_module["grading_engine.py"]["ensure_schema"]
    assert "_connect_owner" in calls_by_module["attendance_comms.py"][
        "ensure_attendance_schema"]
    # Runtime connection counts are exact per module (no silent revert to a
    # direct connect, no unreviewed new query site).
    assert runtime_counts == C2_RUNTIME_PG_CONNECT_COUNTS


# ---------------------------------------------------------------------------
# Phase C3 — last owner-connection modules (no owner query connections)
# ---------------------------------------------------------------------------

#: Modules owned by the C3 conversion (follow-up to C2). Same contract as
#: C2: DDL via ``db_config.pg_connect(owner=True)`` only, every query via
#: ``db_config.pg_connect()`` so the runtime role + tenant GUC apply.
C3_OWNED_MODULES = (
    "alan/welfare.py",
    "alan/voice_api.py",
    "alan/timetable.py",
    "alan/teacher_studio.py",
    "alan/sports.py",
    "alan/sen_binder.py",
    "alan/memory.py",
    "alan/artifact_registry.py",
    "alan/family_shield.py",
    "alan/campaigns.py",
    "alan/data_health.py",
)

#: Exact allowlist for direct owner-config query connections in C3 modules.
#: Empty by design: every owned query is school-filtered and runs on the
#: runtime connection; no cross-tenant discovery/claim site exists in these
#: modules (classified during conversion — the only unfiltered queries are
#: ``to_regclass`` catalog probes in welfare/data_health).
C3_QUERY_OWNER_ALLOWLIST: dict[str, str] = {}

#: Exact owner-connection sites allowed after C3: ``(path, function)`` ->
#: reason. Only the campaigns schema bootstrap may open the owner connection.
C3_OWNER_SITES = {
    ("alan/campaigns.py", "_connect_owner"):
        "campaigns ensure_campaign_schema DDL only; runtime role has no DDL rights",
}

#: Exact runtime ``pg_connect()`` call counts per owned module after C3.
C3_RUNTIME_PG_CONNECT_COUNTS = {
    "alan/welfare.py": 1,          # _connect helper
    "alan/voice_api.py": 1,        # _db helper
    "alan/timetable.py": 1,        # _connect helper
    "alan/teacher_studio.py": 1,   # _latest_audit_id inline
    "alan/sports.py": 1,           # _connect helper
    "alan/sen_binder.py": 1,       # _connect helper
    "alan/memory.py": 1,           # _connect helper
    "alan/artifact_registry.py": 1,  # _connect helper
    "alan/family_shield.py": 1,    # _connect helper
    "alan/campaigns.py": 1,        # _connect helper (queries; DDL is owner)
    "alan/data_health.py": 1,      # _connect helper
}


def test_c3_no_owner_query_connections_in_owned_modules():
    root = Path(__file__).parent
    query_hits: list[str] = []
    owner_sites: set[tuple[str, str]] = set()
    runtime_counts: dict[str, int] = {}
    calls_by_module: dict[str, dict[str, set[str]]] = {}
    for rel in C3_OWNED_MODULES:
        path = root / rel
        source = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(source.splitlines(), start=1):
            if any(pat.search(line) for pat in _C2_QUERY_PATTERNS):
                query_hits.append(f"{rel}:{lineno}")
        calls, sites, runtime_count = _c2_calls_by_function(path)
        owner_sites |= {(rel, fn) for _p, fn in sites}
        runtime_counts[rel] = runtime_count
        calls_by_module[rel] = calls
    assert sorted(query_hits) == sorted(C3_QUERY_OWNER_ALLOWLIST), (
        f"owner query connections {sorted(query_hits)} != exact allowlist "
        f"{sorted(C3_QUERY_OWNER_ALLOWLIST)} ({C3_QUERY_OWNER_ALLOWLIST})")
    assert owner_sites == set(C3_OWNER_SITES), (
        f"owner pg_connect sites {sorted(owner_sites)} != "
        f"{sorted(C3_OWNER_SITES)} ({C3_OWNER_SITES})")
    # Schema bootstrap must actually route through the owner helper.
    assert "_connect_owner" in calls_by_module["alan/campaigns.py"][
        "ensure_campaign_schema"]
    assert runtime_counts == C3_RUNTIME_PG_CONNECT_COUNTS


# ---------------------------------------------------------------------------
# Phase C4 — last owner-connection modules (templates / family_inbox / state)
# ---------------------------------------------------------------------------

#: Modules owned by the C4 conversion (follow-up to C2/C3). Same contract:
#: DDL via ``db_config.pg_connect(owner=True)`` only, every query via
#: ``db_config.pg_connect()`` so the runtime role + tenant GUC apply.
#: ``TemplateStore``/``PgStateStore`` keep their injectable config: an
#: explicitly passed config is connected directly but GUC-stamped
#: (``apply_tenant_to_connection``); the default config routes through
#: ``pg_connect()`` (``PG_APP_CONFIG`` semantics, live from env).
C4_OWNED_MODULES = (
    "alan/templates.py",
    "family_inbox.py",
    "connectors/state.py",
)

#: Exact allowlist for direct owner-config query connections in C4 modules.
#: Empty by design: templates/family queries are all school-filtered on the
#: runtime connection, and the one cross-tenant query (connector_state
#: school discovery) goes through the owner *helper*, not a direct connect.
C4_QUERY_OWNER_ALLOWLIST: dict[str, str] = {}

#: Exact owner-connection sites allowed after C4: ``(path, function)`` ->
#: reason. Only schema-bootstrap / cross-tenant discovery helpers may open
#: the owner connection.
C4_OWNER_SITES = {
    ("family_inbox.py", "_connect_owner"):
        "family ensure_family_schema DDL only (incl. the cross-school "
        "family_id backfill); runtime role has no DDL rights",
    ("connectors/state.py", "_connect_owner"):
        "connector_state ensure_table DDL only (list_school_ids discovery "
        "moved to system_connect in the final wave)",
}

#: Exact runtime ``pg_connect()`` call counts per owned module after C4.
C4_RUNTIME_PG_CONNECT_COUNTS = {
    "alan/templates.py": 1,    # TemplateStore._connect helper (default config)
    "family_inbox.py": 1,      # _connect helper (queries)
    "connectors/state.py": 1,  # PgStateStore._connect helper (get/put)
}


def test_c4_no_owner_query_connections_in_owned_modules():
    root = Path(__file__).parent
    query_hits: list[str] = []
    owner_sites: set[tuple[str, str]] = set()
    runtime_counts: dict[str, int] = {}
    calls_by_module: dict[str, dict[str, set[str]]] = {}
    for rel in C4_OWNED_MODULES:
        path = root / rel
        source = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(source.splitlines(), start=1):
            if any(pat.search(line) for pat in _C2_QUERY_PATTERNS):
                query_hits.append(f"{rel}:{lineno}")
        calls, sites, runtime_count = _c2_calls_by_function(path)
        owner_sites |= {(rel, fn) for _p, fn in sites}
        runtime_counts[rel] = runtime_count
        calls_by_module[rel] = calls
    assert sorted(query_hits) == sorted(C4_QUERY_OWNER_ALLOWLIST), (
        f"owner query connections {sorted(query_hits)} != exact allowlist "
        f"{sorted(C4_QUERY_OWNER_ALLOWLIST)} "
        f"({C4_QUERY_OWNER_ALLOWLIST})")
    assert owner_sites == set(C4_OWNER_SITES), (
        f"owner pg_connect sites {sorted(owner_sites)} != "
        f"{sorted(C4_OWNER_SITES)} ({C4_OWNER_SITES})")
    # Schema/discovery must actually route through the owner helper.
    assert "_connect_owner" in calls_by_module["family_inbox.py"][
        "ensure_family_schema"]
    assert "_connect_owner" in calls_by_module["connectors/state.py"][
        "ensure_table"]
    assert "_connect_system" in calls_by_module["connectors/state.py"][
        "list_school_ids"]
    # Templates has no DDL: no owner helper, queries via the runtime helper.
    assert runtime_counts == C4_RUNTIME_PG_CONNECT_COUNTS


# ---------------------------------------------------------------------------
# Phase C5 — final owner-connection remnants (bkg / grade / roi / rubric)
# ---------------------------------------------------------------------------

#: Modules owned by the C5 conversion (follow-up to C2/C3/C4). Same contract:
#: DDL via ``db_config.pg_connect(owner=True)`` only, every query via
#: ``db_config.pg_connect()`` so the runtime role + tenant GUC apply.
#: ``build_knowledge_graph`` is per-school by design: ``main`` wraps the build
#: in ``tenant_scope(school_id)`` and ``fetch_flagged_students`` carries
#: ``@school_scoped``. Its ``PG_CONFIG`` import stays for the diagnostic
#: banner print only — never a connection.
C5_OWNED_MODULES = (
    "build_knowledge_graph.py",
    "grade_integrity.py",
    "roi_model.py",
    "rubric_engine.py",
)

#: Exact allowlist for direct owner-config query connections in C5 modules.
#: Empty by design: every owned query is school-filtered on the runtime
#: connection; no cross-tenant discovery/claim site exists in these modules
#: (classified during conversion — the RISK_QUERIES and the rubric/grade/roi
#: reads are all school_id-filtered, and ``roi_model.fetch_events`` with no
#: ``school_id`` preserves the ambient tenant instead of opening owner).
C5_QUERY_OWNER_ALLOWLIST: dict[str, str] = {}

#: Exact owner-connection sites allowed after C5: ``(path, function)`` ->
#: reason. Only the three schema-bootstrap helpers may open the owner
#: connection; build_knowledge_graph runs no PG DDL at all.
C5_OWNER_SITES = {
    ("grade_integrity.py", "_connect_owner"):
        "grade ensure_grade_schema DDL only; runtime role has no DDL rights",
    ("roi_model.py", "_connect_owner"):
        "roi ensure_roi_schema DDL only; runtime role has no DDL rights",
    ("rubric_engine.py", "_connect_owner"):
        "rubric ensure_rubric_schema DDL only; runtime role has no DDL rights",
}

#: Exact runtime ``pg_connect()`` call counts per owned module after C5.
C5_RUNTIME_PG_CONNECT_COUNTS = {
    "build_knowledge_graph.py": 1,  # fetch_flagged_students inline
    "grade_integrity.py": 1,        # _connect helper (queries)
    "roi_model.py": 1,              # _connect helper (queries)
    "rubric_engine.py": 1,          # _connect helper (queries)
}


def test_c5_no_owner_query_connections_in_owned_modules():
    root = Path(__file__).parent
    query_hits: list[str] = []
    owner_sites: set[tuple[str, str]] = set()
    runtime_counts: dict[str, int] = {}
    calls_by_module: dict[str, dict[str, set[str]]] = {}
    for rel in C5_OWNED_MODULES:
        path = root / rel
        source = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(source.splitlines(), start=1):
            if any(pat.search(line) for pat in _C2_QUERY_PATTERNS):
                query_hits.append(f"{rel}:{lineno}")
        calls, sites, runtime_count = _c2_calls_by_function(path)
        owner_sites |= {(rel, fn) for _p, fn in sites}
        runtime_counts[rel] = runtime_count
        calls_by_module[rel] = calls
    assert sorted(query_hits) == sorted(C5_QUERY_OWNER_ALLOWLIST), (
        f"owner query connections {sorted(query_hits)} != exact allowlist "
        f"{sorted(C5_QUERY_OWNER_ALLOWLIST)} ({C5_QUERY_OWNER_ALLOWLIST})")
    assert owner_sites == set(C5_OWNER_SITES), (
        f"owner pg_connect sites {sorted(owner_sites)} != "
        f"{sorted(C5_OWNER_SITES)} ({C5_OWNER_SITES})")
    # Schema bootstrap must actually route through the owner helper.
    assert "_connect_owner" in calls_by_module["grade_integrity.py"][
        "ensure_grade_schema"]
    assert "_connect_owner" in calls_by_module["roi_model.py"][
        "ensure_roi_schema"]
    assert "_connect_owner" in calls_by_module["rubric_engine.py"][
        "ensure_rubric_schema"]
    # The per-school script main must wrap its work in tenant_scope.
    assert "tenant_scope" in calls_by_module["build_knowledge_graph.py"]["main"]
    assert runtime_counts == C5_RUNTIME_PG_CONNECT_COUNTS


def _cleanup_template_rows(owner_conn) -> None:
    with owner_conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.artifact_templates')")
        if cur.fetchone()[0] is not None:
            cur.execute(
                "DELETE FROM artifact_templates "
                "WHERE school_id IN (%s, %s) AND name LIKE 'rls-tpl-%%'",
                (SCHOOL_A, SCHOOL_B))
    owner_conn.commit()


def test_strict_template_read_as_test_role_cannot_see_other_school(
        test_cfg, owner, monkeypatch):
    """C4 spot check: a converted TemplateStore read runs as the runtime role.

    ``TemplateStore.list`` is ``@school_scoped`` on its explicit
    ``school_id``; the default-config ``_connect`` routes through
    ``pg_connect()``, proved by the ``current_user``/GUC probes, and an
    explicit school_b read inside school_a's scope returns only b's row.
    """
    from alan import ddl as alan_ddl
    from alan.templates import TemplateStore

    alan_ddl.ensure_schema()
    try:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="strict")
                cur.execute(
                    "DELETE FROM artifact_templates "
                    "WHERE school_id IN (%s, %s) AND name LIKE 'rls-tpl-%%'",
                    (SCHOOL_A, SCHOOL_B))
                for school, name in ((SCHOOL_A, "rls-tpl-a"),
                                     (SCHOOL_B, "rls-tpl-b")):
                    cur.execute(
                        "INSERT INTO artifact_templates "
                        "(school_id, kind, name, spec_markdown, version, "
                        " is_active, created_by) "
                        "VALUES (%s, 'DOCX', %s, '# rls probe spec', 1, TRUE, %s)",
                        (school, name, ACTOR))
                cur.execute(
                    "SELECT name FROM artifact_templates "
                    "WHERE school_id IN (%s, %s) AND name LIKE 'rls-tpl-%%' "
                    "ORDER BY name", (SCHOOL_A, SCHOOL_B))
                owner_names = [row[0] for row in cur.fetchall()]
            conn.commit()
        finally:
            conn.close()
        assert owner_names == ["rls-tpl-a", "rls-tpl-b"]  # non-vacuous
        for key, env_name in (("host", "MSOE_PG_APP_HOST"),
                              ("port", "MSOE_PG_APP_PORT"),
                              ("dbname", "MSOE_PG_APP_DATABASE"),
                              ("user", "MSOE_PG_APP_USER"),
                              ("password", "MSOE_PG_APP_PASSWORD")):
            monkeypatch.setenv(env_name, str(test_cfg[key]))
        store = TemplateStore()
        with tenant_context.tenant_scope(SCHOOL_A):
            conn = store._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_user")
                    assert cur.fetchone()[0] == TEST_ROLE
                    cur.execute(
                        "SELECT current_setting('app.current_tenant_id', true)")
                    assert cur.fetchone()[0] == SCHOOL_A
            finally:
                conn.close()
            listed_a = store.list(SCHOOL_A, "DOCX")
            assert [row["name"] for row in listed_a] == ["rls-tpl-a"]
            # Explicit school_id drives the GUC even inside school_a's scope.
            listed_b = store.list(SCHOOL_B, "DOCX")
            assert [row["name"] for row in listed_b] == ["rls-tpl-b"]
            assert store.get(SCHOOL_A, "DOCX", 1)["name"] == "rls-tpl-a"
    finally:
        _cleanup_template_rows(owner)


def _cleanup_memory_rows(owner_conn) -> None:
    with owner_conn.cursor() as cur:
        cur.execute(
            "DELETE FROM agent_memory WHERE actor = %s AND key LIKE 'rls-c3-%%'",
            (ACTOR,))
    owner_conn.commit()


def test_strict_memory_read_as_test_role_cannot_see_other_school(
        test_cfg, owner, monkeypatch):
    """C3 spot check: a converted C3 read runs as the runtime role.

    ``alan.memory.list_memories`` is ``@school_scoped`` on its explicit
    ``school_id``; the module's ``_connect`` probe proves the connection is
    the non-owner test role, and an unfiltered-by-school read through it
    must hide school_b's row under strict RLS.
    """
    from alan import ddl as alan_ddl
    from alan import memory as memory_module

    alan_ddl.ensure_schema()
    try:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="strict")
                cur.execute(
                    "DELETE FROM agent_memory "
                    "WHERE actor = %s AND key LIKE 'rls-c3-%%'", (ACTOR,))
                for school, key in ((SCHOOL_A, "rls-c3-a"), (SCHOOL_B, "rls-c3-b")):
                    cur.execute(
                        "INSERT INTO agent_memory "
                        "(school_id, actor, scope, key, value) "
                        "VALUES (%s, %s, 'user', %s, '{}'::jsonb)",
                        (school, ACTOR, key))
                cur.execute(
                    "SELECT key FROM agent_memory "
                    "WHERE actor = %s AND key LIKE 'rls-c3-%%' ORDER BY key",
                    (ACTOR,))
                owner_keys = [row[0] for row in cur.fetchall()]
            conn.commit()
        finally:
            conn.close()
        assert owner_keys == ["rls-c3-a", "rls-c3-b"]  # non-vacuous
        for key, env_name in (("host", "MSOE_PG_APP_HOST"),
                              ("port", "MSOE_PG_APP_PORT"),
                              ("dbname", "MSOE_PG_APP_DATABASE"),
                              ("user", "MSOE_PG_APP_USER"),
                              ("password", "MSOE_PG_APP_PASSWORD")):
            monkeypatch.setenv(env_name, str(test_cfg[key]))
        with tenant_context.tenant_scope(SCHOOL_A):
            conn = memory_module._connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_user")
                    assert cur.fetchone()[0] == TEST_ROLE
                    cur.execute(
                        "SELECT key FROM agent_memory WHERE actor = %s "
                        "AND key LIKE 'rls-c3-%%' ORDER BY key", (ACTOR,))
                    assert [row[0] for row in cur.fetchall()] == ["rls-c3-a"]
            finally:
                conn.close()
            listed_a = memory_module.list_memories(SCHOOL_A, ACTOR)
            assert [row["key"] for row in listed_a] == ["rls-c3-a"]
            # Explicit school_id drives the GUC even inside school_a's scope.
            listed_b = memory_module.list_memories(SCHOOL_B, ACTOR)
            assert [row["key"] for row in listed_b] == ["rls-c3-b"]
    finally:
        _cleanup_memory_rows(owner)


def _cleanup_grading_rows(owner_conn) -> None:
    with owner_conn.cursor() as cur:
        cur.execute(
            "DELETE FROM grading_assessments WHERE school_id IN (%s, %s)",
            (SCHOOL_A, SCHOOL_B))
    owner_conn.commit()


def test_strict_grading_read_as_test_role_cannot_see_other_school(
        test_cfg, owner, monkeypatch):
    """C2 spot check: a converted grading read runs as the runtime role.

    ``grading_engine._fetch`` carries no school filter of its own, so only
    strict RLS (stamped from the ambient tenant by ``pg_connect``) can hide
    school_b's row. The ``current_user`` probe proves the connection really
    is the non-owner test role, not a superuser bypass.
    """
    import grading_engine

    grading_engine.ensure_schema(force=True)
    try:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="strict")
                cur.execute(
                    "DELETE FROM grading_assessments "
                    "WHERE school_id IN (%s, %s)", (SCHOOL_A, SCHOOL_B))
                for school, title in ((SCHOOL_A, "rls-grading-a"),
                                      (SCHOOL_B, "rls-grading-b")):
                    cur.execute(
                        "INSERT INTO grading_assessments "
                        "(school_id, title, subject, grade_level, "
                        " curriculum_track, created_by) "
                        "VALUES (%s, %s, 'Maths', 5, 'British', 'rls-test')",
                        (school, title))
                cur.execute(
                    "SELECT title FROM grading_assessments "
                    "WHERE school_id IN (%s, %s) ORDER BY title",
                    (SCHOOL_A, SCHOOL_B))
                owner_titles = [row[0] for row in cur.fetchall()]
            conn.commit()
        finally:
            conn.close()
        assert owner_titles == ["rls-grading-a", "rls-grading-b"]  # non-vacuous
        for key, env_name in (("host", "MSOE_PG_APP_HOST"),
                              ("port", "MSOE_PG_APP_PORT"),
                              ("dbname", "MSOE_PG_APP_DATABASE"),
                              ("user", "MSOE_PG_APP_USER"),
                              ("password", "MSOE_PG_APP_PASSWORD")):
            monkeypatch.setenv(env_name, str(test_cfg[key]))
        with tenant_context.tenant_scope(SCHOOL_A):
            who = grading_engine._fetch_one("SELECT current_user AS u")
            assert who["u"] == TEST_ROLE
            rows = grading_engine._fetch(
                "SELECT title FROM grading_assessments "
                "WHERE title LIKE %s ORDER BY title", ("rls-grading-%",))
            assert [row["title"] for row in rows] == ["rls-grading-a"]
            listed = grading_engine.list_assessments(SCHOOL_A)
            assert "rls-grading-b" not in {row["title"] for row in listed}
    finally:
        _cleanup_grading_rows(owner)


def test_curfew_release_scopes_each_record(monkeypatch):
    """C2: dispatch for a claimed record runs under that record's tenant."""
    from alan import curfew_release_worker as crw

    monkeypatch.setattr(crw, "_audit", lambda *args, **kwargs: None)
    records = [
        {"action_id": "ACT-CURFEW-A", "action": "TEST_ACTION",
         "school_id": SCHOOL_A, "payload": {"school_id": SCHOOL_A},
         "release_at": None},
        {"action_id": "ACT-CURFEW-B", "action": "TEST_ACTION",
         "school_id": SCHOOL_B, "payload": {"school_id": SCHOOL_B},
         "release_at": None},
    ]

    class _Store:
        def __init__(self):
            self.done = []

        def claim_due_for_release(self, *, limit, now, stale_after_s):
            return list(records)

        def complete_release(self, action_id, result, status=None):
            self.done.append((action_id, status))

    class _Outbox:
        def get_by_key(self, key):
            return None

    seen: list[str] = []

    def dispatch(record, action_id):
        seen.append(tenant_context.current_tenant())
        return {"outbox_id": 99}

    store = _Store()
    summary = crw.release_due(
        store=store, outbox=_Outbox(), dispatch=dispatch,
        readiness=lambda record: {"ready": True, "blockers": []})
    assert seen == [SCHOOL_A, SCHOOL_B]
    assert summary["released"] == 2
    assert [action_id for action_id, _status in store.done] == [
        "ACT-CURFEW-A", "ACT-CURFEW-B"]
    assert tenant_context.current_tenant() == ""


def test_durable_heartbeat_thread_sets_tenant(monkeypatch):
    """C2: the heartbeat loop stamps the goal's tenant inside its thread."""
    from alan import durable_worker as dw

    seen: list[tuple[str, str]] = []
    stop = threading.Event()

    def fake_heartbeat(school_id, goal_id, worker_id, lease_seconds):
        seen.append((school_id, tenant_context.current_tenant()))
        stop.set()
        return True

    monkeypatch.setattr(dw.goal_service, "heartbeat_goal", fake_heartbeat)
    worker = dw.DurableWorker(lambda: None, worker_id="w-test",
                              heartbeat_seconds=5)
    worker.heartbeat_seconds = 0.01  # test-only: loop must not sleep 5s
    lease_lost = threading.Event()
    worker._heartbeat_loop(SCHOOL_A, "goal-1", stop, lease_lost)
    assert seen == [(SCHOOL_A, SCHOOL_A)]
    assert not lease_lost.is_set()
    assert tenant_context.current_tenant() == ""


# ---------------------------------------------------------------------------
# Final wave — system (owner) connection for cross-school discovery/claim
# ---------------------------------------------------------------------------

def test_system_connect_is_the_owner_mechanism(monkeypatch):
    seen: list[dict] = []

    def fake_pg_connect(*, owner=False, connect_timeout=None, tenant=None):
        seen.append({"owner": owner, "connect_timeout": connect_timeout})
        return "conn"

    monkeypatch.setattr(db_config, "pg_connect", fake_pg_connect)
    assert db_config.system_connect() == "conn"
    assert seen == [{"owner": True, "connect_timeout": db_config.PG_CONNECT_TIMEOUT}]
    doc = db_config.system_connect.__doc__ or ""
    assert "discovery" in doc.lower() and "never" in doc.lower()


def _system_sites_by_function(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    sites: set[str] = set()

    def visit(node, current_fn: str) -> None:
        for child in ast.iter_child_nodes(node):
            fn = current_fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = child.name
            if isinstance(child, ast.Call):
                func = child.func
                called = func.attr if isinstance(func, ast.Attribute) else (
                    func.id if isinstance(func, ast.Name) else None)
                if called == "system_connect":
                    sites.add(fn)
            visit(child, fn)

    visit(tree, "<module>")
    return sites


#: Exact allowlist of ``system_connect`` call sites after the final wave.
#: Every entry is cross-school discovery/claim ONLY: it returns ids/rows
#: across schools so the caller can claim them, then runs the tenant work
#: under ``tenant_scope(that row's school)``. Tenant query functions must
#: never appear here.
FINAL_SYSTEM_SITES: dict[tuple[str, str], str] = {
    ("main.py", "claim_due_for_release"):
        "cross-school atomic claim of due PENDING_RELEASE rows; the curfew "
        "worker then scopes each record to its own school",
    ("main.py", "deferred"):
        "school_id=None branch only: cross-school deferred listing; the "
        "school-scoped branch stays on the runtime connection",
    ("alan/worker.py", "due_schools"):
        "discovers due school ids only; tick() scopes each school's work",
    ("alan/proactive_worker.py", "due_workflows"):
        "discovers due (school, workflow) pairs only; tick() scopes each",
    ("alan/events.py", "claim_next_event"):
        "school_id=None branch only: atomic cross-school event claim; "
        "EventWorker then scopes processing to the claimed event's school",
    ("alan/events.py", "recover_expired_events"):
        "school_id=None branch only: cross-school expired-lease recovery",
    ("alan/goals.py", "claim_next_goal"):
        "school_id=None branch only: atomic cross-school goal claim; "
        "DurableWorker then scopes execution to the claimed goal's school",
    ("alan/goals.py", "recover_expired_goals"):
        "school_id=None branch only: cross-school expired-lease recovery",
    ("attendance_comms.py", "school_for_provider_message"):
        "resolves the owning school by provider message id (the tenant is "
        "the result); the receipt then applies @school_scoped",
    ("alan/approvals.py", "reconcile"):
        "orphan-outbox scan only: existence of an approval must be judged "
        "globally (payload-attributed rows) or cross-tenant action ids "
        "false-positive; all other reconcile queries stay runtime+tenant",
    ("grading_engine.py", "on_approval_resolved"):
        "action lookup by primary key only; the submission update then "
        "runs inside tenant_scope(that approval's school)",
    ("connectors/state.py", "_connect_system"):
        "list_school_ids cross-tenant discovery only (delegated helper); "
        "per-school get/put stay on the runtime connection",
}

FINAL_SCAN_MODULES = (
    "main.py",
    "alan/worker.py",
    "alan/proactive_worker.py",
    "alan/events.py",
    "alan/durable_worker.py",
    "alan/goals.py",
    "alan/curfew_release_worker.py",
    "attendance_comms.py",
    "alan/approvals.py",
    "grading_engine.py",
    "connectors/state.py",
)

#: Tenant query entry points that must never use the system connection.
FINAL_TENANT_ONLY_FUNCTIONS = {
    ("alan/events.py", "emit_event"),
    ("alan/events.py", "get_event"),
    ("alan/events.py", "mark_event"),
    ("alan/goals.py", "get_goal"),
    ("alan/goals.py", "heartbeat_goal"),
    ("alan/goals.py", "release_goal"),
    ("alan/durable_worker.py", "run_once"),
    ("alan/durable_worker.py", "recover"),
    ("alan/curfew_release_worker.py", "release_due"),
    ("attendance_comms.py", "record_delivery_receipt"),
    ("grading_engine.py", "_fetch"),
    ("grading_engine.py", "grading_queue"),
    ("connectors/state.py", "get"),
    ("connectors/state.py", "put"),
    ("alan/approvals.py", "rejected_actions"),
    ("alan/approvals.py", "stage_restage"),
    ("main.py", "get"),
    ("main.py", "complete_release"),
}


def test_final_wave_system_sites_exact_allowlist():
    root = Path(__file__).parent
    sites: set[tuple[str, str]] = set()
    for rel in FINAL_SCAN_MODULES:
        for fn in _system_sites_by_function(root / rel):
            sites.add((rel, fn))
    assert sites == set(FINAL_SYSTEM_SITES), (
        f"system_connect sites {sorted(sites)} != exact allowlist "
        f"{sorted(FINAL_SYSTEM_SITES)} ({FINAL_SYSTEM_SITES})")
    # Tenant query sites must not use the system connection.
    assert not (sites & FINAL_TENANT_ONLY_FUNCTIONS), (
        f"tenant functions using system_connect: "
        f"{sorted(sites & FINAL_TENANT_ONLY_FUNCTIONS)}")
    # The DDL owner mechanism is untouched: pg_connect(owner=True) in the
    # final-wave modules stays only at the documented boot/helper sites.
    owner_hits: set[tuple[str, str]] = set()
    for rel in FINAL_SCAN_MODULES:
        _calls, found, _count = _c2_calls_by_function(root / rel)
        owner_hits |= {(rel, fn) for _p, fn in found}
    assert owner_hits == {
        ("main.py", "get_owner_cursor"),
        ("main.py", "_ensure_schema"),
        ("attendance_comms.py", "_connect_owner"),
        ("grading_engine.py", "_connect_owner"),
        ("connectors/state.py", "_connect_owner"),
    }, f"owner pg_connect sites {sorted(owner_hits)}"


def _cleanup_final_wave_rows(owner_conn) -> None:
    with owner_conn.cursor() as cur:
        cur.execute("DELETE FROM agent_schedules WHERE school_id IN (%s, %s) "
                    "AND workflow = 'morning_brief'", (SCHOOL_A, SCHOOL_B))
        cur.execute("DELETE FROM agent_run_events WHERE school_id IN (%s, %s)",
                    (SCHOOL_A, SCHOOL_B))
        cur.execute("DELETE FROM agent_goals WHERE school_id IN (%s, %s)",
                    (SCHOOL_A, SCHOOL_B))
        cur.execute("DELETE FROM agent_events WHERE school_id IN (%s, %s)",
                    (SCHOOL_A, SCHOOL_B))
        cur.execute("DELETE FROM attendance_outreach "
                    "WHERE provider_message_id = 'rls-provider-msg-1'")
    owner_conn.commit()


def test_final_wave_discovery_returns_rows_with_tenant_unset(test_cfg, owner):
    """Strict-path behaviour: with no tenant in scope the system discovery/
    claim functions still return cross-school rows (owner connection), the
    ambient tenant stays unset, and per-row execution scopes explicitly."""
    from alan import ddl as alan_ddl
    from alan import events as alan_events
    from alan import goals as alan_goals
    from alan import worker as alan_worker
    import attendance_comms

    alan_ddl.ensure_schema()
    attendance_comms.ensure_attendance_schema()
    _cleanup_final_wave_rows(owner)
    try:
        with owner.cursor() as cur:
            for school in (SCHOOL_A, SCHOOL_B):
                cur.execute(
                    "INSERT INTO agent_schedules "
                    "(school_id, name, workflow, cron, next_run_at, created_by) "
                    "VALUES (%s, 'rls final', 'morning_brief', '30 6 * * *', "
                    "NOW() - INTERVAL '1 minute', 'rls-test')", (school,))
                # Far-past timestamps: this suite shares the dev DB, so the
                # seeded rows must win the oldest-first claim order.
                cur.execute(
                    "INSERT INTO agent_events "
                    "(school_id, source, external_id, event_type, payload, "
                    " dedup_key, status, occurred_at, available_at) VALUES "
                    "(%s, 'rls-test', %s, 'FINAL_PROBE', '{}', %s, 'PENDING', "
                    "'2000-01-01T00:00:00Z', NOW() - INTERVAL '1 day')",
                    (school, f"ext-{school}", f"rls-final-{school}"))
                cur.execute(
                    "INSERT INTO agent_goals "
                    "(goal_id, school_id, actor, goal_text, status, updated_at) "
                    "VALUES (%s, %s, 'rls-test', 'rls final probe', 'ACTIVE', "
                    "'2000-01-01T00:00:00Z')",
                    (f"goal-{school}", school))
            cur.execute(
                "INSERT INTO attendance_outreach "
                "(batch_id, school_id, student_id, outreach_key, channel, "
                " escalation_stage, effective_days, provider_message_id) VALUES "
                "('rls-batch', %s, 1, 'rls-final-outreach', 'WHATSAPP', 1, 1, "
                "'rls-provider-msg-1')", (SCHOOL_B,))
        owner.commit()

        assert tenant_context.current_tenant() == ""
        due = alan_worker.due_schools()
        assert {SCHOOL_A, SCHOOL_B} <= set(due)
        assert tenant_context.current_tenant() == ""

        event = alan_events.claim_next_event(
            "rls-final-worker", school_id=None, respect_quiet_hours=False)
        assert event is not None and event["school_id"] in (SCHOOL_A, SCHOOL_B)
        with tenant_context.tenant_scope(str(event["school_id"])):
            assert tenant_context.current_tenant() == event["school_id"]
            assert alan_events.mark_event(
                int(event["event_id"]), "PROCESSED",
                claimed_by="rls-final-worker")
        assert tenant_context.current_tenant() == ""

        goal = alan_goals.claim_next_goal("rls-final-worker", school_id=None)
        assert goal is not None and goal["school_id"] in (SCHOOL_A, SCHOOL_B)
        assert tenant_context.current_tenant() == ""

        assert attendance_comms.school_for_provider_message(
            "rls-provider-msg-1") == SCHOOL_B
        assert tenant_context.current_tenant() == ""
    finally:
        _cleanup_final_wave_rows(owner)


def test_mode_off_drops_policies(test_cfg, owner):
    try:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="off")
                cur.execute("SELECT COUNT(*) FROM pg_policies "
                            "WHERE policyname LIKE 'msoe_tenant%'")
                assert cur.fetchone()[0] == 0
            conn.commit()
        finally:
            conn.close()
        conn, cur = _as_test_role(test_cfg, "")
        try:
            _seed_school(owner, SCHOOL_B)
            cur.execute("SELECT COUNT(*) FROM schools WHERE school_id = %s",
                        (SCHOOL_B,))
            assert cur.fetchone()[0] == 1  # rollback path: RLS off
            conn.rollback()
        finally:
            conn.close()
    finally:
        conn = psycopg2.connect(**db_config.PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                db_config.apply_rls_policies(cur, mode="strict")
            conn.commit()
        finally:
            conn.close()
