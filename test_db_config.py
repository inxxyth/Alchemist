"""One database config for every module, on every host.

The hosted judge link hands the app a single ``DATABASE_URL``; local compose
hands it discrete ``PG*`` variables.  These tests pin both styles to the same
resolution so a deploy cannot boot its schema against one database and query
another.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import db_config

REPO_ROOT = Path(__file__).resolve().parent

PG_VARS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLMODE")


@pytest.fixture()
def clean_env(monkeypatch):
    """Drop every database variable so a developer shell cannot leak in."""
    for name in PG_VARS + ("DATABASE_URL",):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_database_url_is_parsed(clean_env):
    clean_env.setenv(
        "DATABASE_URL",
        "postgres://judge:s3cret@db.internal:6543/alan?sslmode=disable",
    )
    assert db_config.pg_config() == {
        "host": "db.internal",
        "port": 6543,
        "dbname": "alan",
        "user": "judge",
        "password": "s3cret",
        "sslmode": "disable",
    }


def test_database_url_decodes_escaped_credentials(clean_env):
    clean_env.setenv(
        "DATABASE_URL",
        "postgresql://judge:p%40ss%2Fword@db.internal:5432/alan",
    )
    config = db_config.pg_config()
    assert config["password"] == "p@ss/word"
    assert "sslmode" not in config


def test_pg_vars_are_used_without_a_url(clean_env):
    clean_env.setenv("PGHOST", "msoe_postgres")
    clean_env.setenv("PGPORT", "5433")
    clean_env.setenv("PGDATABASE", "school")
    clean_env.setenv("PGUSER", "alan")
    clean_env.setenv("PGPASSWORD", "pw")
    clean_env.setenv("PGSSLMODE", "require")
    assert db_config.pg_config() == {
        "host": "msoe_postgres",
        "port": 5433,
        "dbname": "school",
        "user": "alan",
        "password": "pw",
        "sslmode": "require",
    }


def test_database_url_wins_over_inherited_pg_vars(clean_env):
    clean_env.setenv("PGHOST", "localhost")
    clean_env.setenv("DATABASE_URL", "postgres://judge:pw@db.internal:5432/alan")
    assert db_config.pg_config()["host"] == "db.internal"


def test_defaults_stay_local(clean_env):
    assert db_config.pg_config() == {
        "host": "localhost",
        "port": 5432,
        "dbname": "msoe_db",
        "user": "msoe_admin",
        "password": "msoe_secure_2026",
    }


def test_no_module_keeps_a_private_copy():
    """A local ``PG_CONFIG`` dict is how the database used to drift."""
    offenders = []
    for path in REPO_ROOT.rglob("*.py"):
        if path.name.startswith("test_") or path.name == "db_config.py":
            continue
        if "site-packages" in path.parts or "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "PG_CONFIG = {" in text:
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == [], f"modules re-defining PG_CONFIG: {offenders}"


def test_modules_resolve_the_same_database_at_import():
    """Import the config owners in a clean process and compare their dicts.

    ``main`` connects at import time, so the modules under test are the ones
    that only read the environment.  ``main`` and the DDL are covered by the
    shared-import check below plus the container smoke test.
    """
    modules = [
        "action_outbox",
        "audit_log",
        "pii_guard",
        "sis_adapter",
        "family_inbox",
        "clinic_service",
        "grading_engine",
        "connectors.state",
        "agent.trace",
        "alan.ddl",
    ]
    code = (
        "import importlib, json\n"
        f"mods = {modules!r}\n"
        "print(json.dumps({name: importlib.import_module(name).PG_CONFIG"
        " for name in mods}, sort_keys=True))\n"
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "DATABASE_URL": "postgres://judge:pw@db.internal:5432/alan?sslmode=require",
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    configs = json.loads(result.stdout.strip().splitlines()[-1])
    assert len({json.dumps(value, sort_keys=True) for value in configs.values()}) == 1
    assert configs["action_outbox"] == {
        "host": "db.internal",
        "port": 5432,
        "dbname": "alan",
        "user": "judge",
        "password": "pw",
        "sslmode": "require",
    }


def test_main_and_ddl_share_the_config():
    """Both entry points must expose the one resolved object, not a copy."""
    source_main = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    source_ddl = (REPO_ROOT / "alan" / "ddl.py").read_text(encoding="utf-8")
    assert "from db_config import PG_CONFIG" in source_main
    assert "from db_config import PG_CONFIG" in source_ddl
