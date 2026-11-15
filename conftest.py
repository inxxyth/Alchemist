"""Shared pytest bootstrap for the Alchemist test suites.

The API tests require the canonical PostgreSQL schema. Applying ``schema.sql``
is idempotent by construction (every statement is ``IF NOT EXISTS`` / an
additive ``ALTER``), so doing it once per test session makes a fresh database
usable without a manual migration step. When PostgreSQL is unreachable the
fixture stays silent: the individual test will surface its own connection
error rather than a misleading bootstrap traceback.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent

# ALAN-1 Day 4: the in-process brief scheduler must not run inside a test
# process.  The Day 4 suite drives `alan.worker` directly, so a background
# thread would only add a second, unobserved writer.
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

collect_ignore: list[str] = []
if not os.environ.get("MSOE_API_KEYS"):
    collect_ignore.append("test_fixes.py")


@pytest.fixture(scope="session", autouse=True)
def _canonical_schema_ready():
    try:
        import psycopg2
    except Exception:
        return
    config = {
        "host": os.environ.get("PGHOST", "localhost"),
        "port": int(os.environ.get("PGPORT", "5432")),
        "dbname": os.environ.get("PGDATABASE", "msoe_db"),
        "user": os.environ.get("PGUSER", "msoe_admin"),
        "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
    }
    try:
        conn = psycopg2.connect(**config, connect_timeout=3)
        try:
            with conn.cursor() as cur:
                cur.execute((_REPO_ROOT / "schema.sql").read_text(encoding="utf-8"))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        return
