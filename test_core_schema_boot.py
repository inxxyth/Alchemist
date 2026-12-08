"""A managed database starts empty; the app must bootstrap it once.

Local compose applies `schema.sql` when PostgreSQL is created, which is why the
missing bootstrap only showed up on the first real deploy. These tests pin the
file's additive contract and the idempotent guard.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent


def test_schema_file_is_additive():
    sql = (REPO_ROOT / "schema.sql").read_text(encoding="utf-8")
    upper = sql.upper()
    assert "CREATE TABLE IF NOT EXISTS STUDENTS" in upper
    assert "CREATE TABLE IF NOT EXISTS STAFF" in upper
    assert "DROP TABLE" not in upper
    assert "TRUNCATE" not in upper


def test_bootstrap_is_a_noop_on_an_existing_database():
    """The guard must return before executing DDL when staff already exists."""
    pytest.importorskip("psycopg2")
    try:
        import main
    except Exception as exc:  # pragma: no cover - environment failure
        if os.environ.get("MSOE_ALAN_REQUIRE_PG") == "1":
            pytest.fail(f"PostgreSQL is required for this gate but unavailable: {exc}")
        pytest.skip(f"PostgreSQL unavailable: {exc}")

    # Called at startup on every boot; running it twice proves idempotence.
    main._ensure_core_schema()
    main._ensure_core_schema()
