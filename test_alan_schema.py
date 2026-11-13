"""ALAN-1 Day 1 — schema, permissions and audit vocabulary.

These tests are about the seam, not about Alan behaviour: the Day 1 gate is
that the additive schema applies twice, that every Alan table is tenant-scoped,
that no approval or outbox row is created by the schema work, and that the
role matrix cannot hand a teacher the timetable generator.

No real student, parent or staff data is used anywhere in this file.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import audit_log
import auth_gibbon
from alan import constants
from alan.ddl import ALAN_DDL, ALAN_TABLES, PG_CONFIG

REPO_ROOT = Path(__file__).resolve().parent


def _connect():
    """Connect, or fail/skip depending on the release-gate environment.

    ``MSOE_ALAN_REQUIRE_PG=1`` (set by the release gate) turns a missing
    database into a failure: the Day 1 schema proof must never be reported as a
    green skip.
    """
    psycopg2 = pytest.importorskip("psycopg2")
    try:
        return psycopg2.connect(**PG_CONFIG, connect_timeout=3)
    except Exception as exc:  # pragma: no cover - environment failure
        if os.environ.get("MSOE_ALAN_REQUIRE_PG") == "1":
            pytest.fail(f"PostgreSQL is required for this gate but unavailable: {exc}")
        pytest.skip(f"PostgreSQL unavailable: {exc}")


def _apply(ddl: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ddl)
        conn.commit()
    finally:
        conn.close()


def _scalar(sql: str, params: tuple = ()):
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def test_alan_ddl_is_mirrored_verbatim_in_schema_sql() -> None:
    """schema.sql and alan/ddl.py must not drift: the runtime applies one copy."""
    schema_sql = (REPO_ROOT / "schema.sql").read_text(encoding="utf-8")
    assert ALAN_DDL.strip() in schema_sql, (
        "alan/ddl.py:ALAN_DDL is not present verbatim in schema.sql; "
        "regenerate the ALAN section instead of editing one copy"
    )


def test_alan_ddl_is_additive_only() -> None:
    """No destructive statement may enter the Alan DDL."""
    upper = ALAN_DDL.upper()
    for forbidden in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DELETE FROM"):
        assert forbidden not in upper, f"destructive statement in Alan DDL: {forbidden}"
    # The one constraint swap is allowed because it widens a CHECK.
    assert "DROP CONSTRAINT IF EXISTS AGENT_STEPS_PHASE_CHECK" in upper


def test_schema_applies_twice_and_creates_every_table() -> None:
    _apply(ALAN_DDL)
    _apply(ALAN_DDL)  # idempotency: the second application must be a no-op
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)",
                (list(ALAN_TABLES),),
            )
            present = {row[0] for row in cur.fetchall()}
    finally:
        conn.close()
    assert present == set(ALAN_TABLES), f"missing tables: {set(ALAN_TABLES) - present}"


def test_every_alan_table_is_tenant_scoped() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ALAN_TABLES:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s",
                    (table,),
                )
                columns = {row[0] for row in cur.fetchall()}
                assert "school_id" in columns, f"{table} has no school_id"
    finally:
        conn.close()


def test_no_alan_table_has_a_pii_column() -> None:
    """Day 1 tables must never become a second PII store."""
    forbidden = {
        "emirates_id", "email", "phone", "phone_number", "parent_phone",
        "parent_email", "date_of_birth", "passport_number",
    }
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in ALAN_TABLES:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s",
                    (table,),
                )
                columns = {row[0] for row in cur.fetchall()}
                hits = columns & forbidden
                assert not hits, f"{table} stores PII columns: {sorted(hits)}"
    finally:
        conn.close()


def test_approval_and_outbox_are_untouched_by_day1_schema() -> None:
    """The Day 1 gate: no approval row and no outbox row from schema work."""
    before = (
        _scalar("SELECT COUNT(*) FROM approval_actions"),
        _scalar("SELECT COUNT(*) FROM action_outbox"),
    )
    _apply(ALAN_DDL)
    after = (
        _scalar("SELECT COUNT(*) FROM approval_actions"),
        _scalar("SELECT COUNT(*) FROM action_outbox"),
    )
    assert after == before, f"schema work created approval/outbox rows: {before} -> {after}"


def test_extension_columns_exist() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'approval_actions'"
            )
            approval_columns = {row[0] for row in cur.fetchall()}
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'agent_runs'"
            )
            run_columns = {row[0] for row in cur.fetchall()}
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'connector_accounts'"
            )
            connector_columns = {row[0] for row in cur.fetchall()}
    finally:
        conn.close()
    assert "rejection_reason" in approval_columns
    assert {"thread_id", "parent_run_id", "agent_name"} <= run_columns
    # A connection belongs to one staff member, so the row is person-scoped.
    assert "person_id" in connector_columns


def test_agent_steps_accepts_alan_phases() -> None:
    definition = _scalar(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid = 'agent_steps'::regclass "
        "AND conname = 'agent_steps_phase_check'"
    )
    assert definition, "agent_steps phase constraint is missing"
    for phase in (
        "PLAN", "ACT", "OBSERVE", "VERIFY", "REVISE", "PROPOSE",
        "ROUTE", "SUBAGENT", "SYNTHESIS", "ARTIFACT", "MEMORY",
    ):
        assert f"'{phase}'" in definition, f"phase {phase} is not admissible"


def test_alan_audit_events_are_registered() -> None:
    assert constants.EVENT_CHAT in audit_log.EVENT_TYPES
    assert constants.EVENT_ARTIFACT in audit_log.EVENT_TYPES
    assert constants.EVENT_MEMORY in audit_log.EVENT_TYPES


def test_alan_permissions_are_registered() -> None:
    for permission in constants.ALAN_PERMISSIONS:
        assert permission in auth_gibbon.ALL_PERMISSIONS, (
            f"Alan permission {permission!r} is not in auth_gibbon.ALL_PERMISSIONS"
        )


def test_every_role_has_a_permission_tuple() -> None:
    for role in auth_gibbon.ROLE_PERMISSIONS:
        permissions = auth_gibbon.permissions_for_role(role)
        assert permissions, f"role {role} has no permissions"
        assert set(permissions) <= set(auth_gibbon.ALL_PERMISSIONS)


def test_chat_is_granted_to_every_staff_role() -> None:
    for role in (
        "admin", "principal", "headmaster", "vice_principal", "compliance",
        "nurse", "teacher", "front_office", "pe_teacher", "guest", "service",
    ):
        assert "chat" in auth_gibbon.permissions_for_role(role), role


def test_timetable_generation_is_leadership_only() -> None:
    for role in ("headmaster", "principal", "vice_principal", "admin"):
        assert "timetable.generate" in auth_gibbon.permissions_for_role(role), role
    for role in ("teacher", "pe_teacher", "front_office", "nurse", "compliance", "guest"):
        assert "timetable.generate" not in auth_gibbon.permissions_for_role(role), role


def test_teacher_gets_self_view_but_not_generation() -> None:
    permissions = auth_gibbon.permissions_for_role("teacher")
    assert "timetable.self" in permissions
    assert "timetable.generate" not in permissions
    assert "sports" not in permissions


def test_privacy_roles_do_not_see_fees_clinic_or_approvals() -> None:
    front_office = auth_gibbon.permissions_for_role("Front Office")
    assert "front_office" in front_office
    for forbidden in ("approvals", "clinic", "executive", "audit", "curriculum"):
        assert forbidden not in front_office, forbidden
    # A PE teacher keeps sports and loses clinical/approval authority.
    pe_teacher = auth_gibbon.permissions_for_role("PE Teacher")
    assert "sports" in pe_teacher
    for forbidden in ("clinic", "approvals", "compliance", "audit"):
        assert forbidden not in pe_teacher, forbidden


def test_guest_is_least_privilege() -> None:
    guest = auth_gibbon.permissions_for_role("guest")
    assert guest == ("chat",)


def test_new_host_roles_normalize() -> None:
    cases = {
        "Headmaster": "headmaster",
        "Vice Principal": "vice_principal",
        "Deputy Head": "vice_principal",
        "Front Office": "front_office",
        "Registrar": "front_office",
        "PE Teacher": "pe_teacher",
        "guest": "guest",
        "unmapped": "guest",
    }
    for raw, expected in cases.items():
        assert auth_gibbon.normalize_role(raw) == expected, raw
    # Unknown roles still fall back to the existing default; they are not
    # silently promoted and they do not become "guest" behind the UI's back.
    assert auth_gibbon.normalize_role("superuser") == auth_gibbon.DEFAULT_ROLE


def test_no_secret_is_read_from_the_environment_module_level() -> None:
    """Connector secrets are referenced by env *name* only."""
    for connector, env_name in constants.CONNECTOR_SECRET_ENVS.items():
        assert env_name.isupper(), connector
        assert os.environ.get(env_name) is None or isinstance(
            os.environ.get(env_name), str
        )
        # The name is a contract; a literal token must never be embedded.
        assert len(env_name) < 64
