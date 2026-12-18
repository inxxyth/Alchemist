"""Deterministic ephemeral Postgres 16 fixture for Phase 5 integration tests.

Uses MSOE_TEST_DATABASE_URL when provided (dedicated test database only).
Otherwise starts a local podman container from the locally cached
postgres:16 image with --pull=never; synthetic ephemeral credentials only.
Always removes the container on teardown. No skips: missing tooling fails loudly.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import psycopg
import pytest

from app.db import apply_migrations

POSTGRES_IMAGE = "docker.io/library/postgres:16"
APP_ROLE = "ent_app_test"


@dataclass(frozen=True)
class PgTestDatabase:
    dsn: str = field(repr=False)


def _run(command: list[str], *, timeout: int = 30) -> str:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({command[0]}): {result.stderr.strip()[:400]}"
        )
    return result.stdout.strip()


def _start_local_postgres() -> tuple[str, str, str, str]:
    podman = shutil.which("podman")
    if podman is None:
        raise RuntimeError(
            "P5.2 integration tests need podman with cached postgres:16 or "
            "MSOE_TEST_DATABASE_URL pointing at a dedicated test database."
        )
    name = f"alan-p5-pg-{uuid.uuid4().hex[:12]}"
    password = f"syn_{uuid.uuid4().hex}"
    _run(
        [
            podman,
            "run",
            "--rm",
            "-d",
            "--pull=never",
            "--name",
            name,
            "-e",
            f"POSTGRES_PASSWORD={password}",
            "-e",
            "POSTGRES_DB=alan_test",
            "-p",
            "127.0.0.1::5432",
            POSTGRES_IMAGE,
        ],
        timeout=45,
    )
    port_output = _run([podman, "port", name, "5432/tcp"], timeout=15)
    port = port_output.strip().splitlines()[-1].rsplit(":", 1)[-1]
    if not port.isdigit():
        raise RuntimeError("could not determine ephemeral Postgres host port")
    dsn = f"postgresql://postgres:{password}@127.0.0.1:{port}/alan_test"
    return podman, name, dsn, password


def _wait_ready(dsn: str, timeout_seconds: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return
        except psycopg.OperationalError as exc:
            last_error = exc
            time.sleep(0.2)
    raise RuntimeError("ephemeral Postgres did not become ready in time") from last_error


def _ensure_test_role(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            """
            DO $$
            BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ent_app_test') THEN
                CREATE ROLE ent_app_test NOLOGIN;
              END IF;
            END $$;
            """
        )
        conn.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
        conn.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
        )
        conn.execute(
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}"
        )


@pytest.fixture(scope="session")
def pg_db() -> Iterator[PgTestDatabase]:
    supplied = os.environ.get("MSOE_TEST_DATABASE_URL", "").strip()
    podman: str | None = None
    container: str | None = None
    if supplied:
        dsn = supplied
    else:
        podman, container, dsn, _password = _start_local_postgres()
    try:
        _wait_ready(dsn)
        apply_migrations(dsn)
        _ensure_test_role(dsn)
        yield PgTestDatabase(dsn=dsn)
    finally:
        if container is not None and podman is not None:
            subprocess.run(
                [podman, "rm", "-f", "-t", "0", container],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
