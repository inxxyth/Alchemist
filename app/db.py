"""PostgreSQL migration runner and tenant transaction helper (P5.2)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection, Cursor

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "data" / "migrations"


class DatabaseError(RuntimeError):
    """Safe database configuration error without DSNs or credentials."""


def apply_migrations(dsn: str, migrations_dir: Path | None = None) -> list[str]:
    """Apply every SQL migration in sorted order; files are idempotent."""
    if not dsn or not dsn.strip():
        raise DatabaseError("A PostgreSQL URL is required to apply migrations.")
    directory = migrations_dir or MIGRATIONS_DIR
    if not directory.is_dir():
        raise DatabaseError("The migration directory was not found.")
    paths = sorted(directory.glob("*.sql"))
    if not paths:
        raise DatabaseError("No migration files were found.")
    applied: list[str] = []
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        for path in paths:
            sql = path.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()
            applied.append(path.name)
    return applied


@contextmanager
def tenant_cursor(
    conn: Connection[Any],
    group_id: str,
    school_id: str,
) -> Iterator[Cursor[Any]]:
    """Run a transaction with transaction-local tenant RLS context."""
    if not group_id or not school_id:
        raise DatabaseError("Both group_id and school_id are required for tenant context.")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('app.group_id', %s, true), "
                "set_config('app.school_id', %s, true)",
                (group_id, school_id),
            )
            yield cur
