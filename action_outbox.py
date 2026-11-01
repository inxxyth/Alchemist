"""Durable action outbox for approved side effects (Phase G4).

One row per approval action.  ``idempotency_key`` is unique, so a repeated
execution can return the stored result instead of writing twice.  A failed
write stays ``FAILED`` with its error and attempt count until retried.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import psycopg2

PG_CONFIG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
PG_CONNECT_TIMEOUT = 5

_OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS action_outbox (
    id              BIGSERIAL    PRIMARY KEY,
    idempotency_key TEXT         NOT NULL UNIQUE,
    action_id       VARCHAR(16)  NOT NULL,
    target          VARCHAR(64)  NOT NULL,
    payload         JSONB        NOT NULL DEFAULT '{}',
    status          VARCHAR(16)  NOT NULL DEFAULT 'PENDING',
    attempts        INTEGER      NOT NULL DEFAULT 0,
    last_error      TEXT,
    result          JSONB,
    next_attempt_at TIMESTAMPTZ,
    dead_letter     BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
ALTER TABLE action_outbox ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ;
ALTER TABLE action_outbox ADD COLUMN IF NOT EXISTS dead_letter BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_action_outbox_status ON action_outbox (status);
CREATE INDEX IF NOT EXISTS idx_action_outbox_action ON action_outbox (action_id);
CREATE INDEX IF NOT EXISTS idx_action_outbox_due
    ON action_outbox (next_attempt_at) WHERE status = 'FAILED' AND dead_letter = FALSE;
"""

_COLUMNS = ("id, idempotency_key, action_id, target, payload, status, attempts, "
            "last_error, result, next_attempt_at, dead_letter, created_at, updated_at")


class ActionOutbox:
    def __init__(self, max_attempts: int = 5, base_delay_s: int = 60,
                 max_delay_s: int = 3600) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_s = max(1, int(base_delay_s))
        self.max_delay_s = max(self.base_delay_s, int(max_delay_s))
        self._ensure_schema()

    @staticmethod
    def _ensure_schema() -> None:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(_OUTBOX_DDL)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _connect():
        return psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)

    @staticmethod
    def _row(row: tuple, cur: Any) -> dict[str, Any]:
        return dict(zip([d[0] for d in cur.description], row))

    def get(self, outbox_id: int) -> Optional[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox WHERE id=%s",
                            (outbox_id,))
                row = cur.fetchone()
                return self._row(row, cur) if row else None
        finally:
            conn.close()

    def get_by_key(self, key: str) -> Optional[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox "
                            "WHERE idempotency_key=%s", (key,))
                row = cur.fetchone()
                return self._row(row, cur) if row else None
        finally:
            conn.close()

    def start(self, action_id: str, target: str, payload: dict[str, Any],
              idempotency_key: Optional[str] = None) -> dict[str, Any]:
        """Claim an attempt.  A SUCCEEDED row is returned untouched."""
        key = idempotency_key or action_id
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_COLUMNS} FROM action_outbox "
                    "WHERE idempotency_key=%s FOR UPDATE",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    cur.execute(
                        "INSERT INTO action_outbox "
                        "(idempotency_key, action_id, target, payload, status, attempts) "
                        "VALUES (%s, %s, %s, %s, 'RUNNING', 1) RETURNING " + _COLUMNS,
                        (key, action_id, target, json.dumps(payload, default=str)),
                    )
                    row = cur.fetchone()
                else:
                    current = self._row(row, cur)
                    if current["status"] != "SUCCEEDED":
                        cur.execute(
                            "UPDATE action_outbox SET status='RUNNING', "
                            "attempts=attempts+1, payload=%s, target=%s, "
                            "last_error=NULL, dead_letter=FALSE, "
                            "next_attempt_at=NULL, updated_at=NOW() WHERE id=%s "
                            "RETURNING " + _COLUMNS,
                            (json.dumps(payload, default=str), target,
                             current["id"]),
                        )
                        row = cur.fetchone()
            conn.commit()
            with conn.cursor() as cur:
                # RETURNING already produced a full row; rebuild description.
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox WHERE id=%s",
                            (row[0],))
                return self._row(cur.fetchone(), cur)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def succeed(self, outbox_id: int, result: dict[str, Any]) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE action_outbox SET status='SUCCEEDED', result=%s, "
                    "last_error=NULL, next_attempt_at=NULL, dead_letter=FALSE, "
                    "updated_at=NOW() WHERE id=%s RETURNING "
                    + _COLUMNS,
                    (json.dumps(result, default=str), outbox_id),
                )
                row = cur.fetchone()
            conn.commit()
            if not row:
                raise KeyError(outbox_id)
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox WHERE id=%s",
                            (outbox_id,))
                return self._row(cur.fetchone(), cur)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def fail(self, outbox_id: int, error: str) -> dict[str, Any]:
        """Mark FAILED and schedule the next retry, or dead-letter it.

        Backoff is exponential from ``base_delay_s`` and capped at
        ``max_delay_s``.  A row that has spent ``max_attempts`` is a dead
        letter: it is kept for inspection and excluded from automatic retry.
        """
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT attempts FROM action_outbox WHERE id=%s FOR UPDATE",
                    (outbox_id,),
                )
                found = cur.fetchone()
                if found is None:
                    raise KeyError(outbox_id)
                attempts = int(found[0])
                dead = attempts >= self.max_attempts
                next_attempt = None
                if not dead:
                    delay = min(self.base_delay_s * (2 ** max(0, attempts - 1)),
                                self.max_delay_s)
                    next_attempt = (datetime.now(timezone.utc)
                                    + timedelta(seconds=delay))
                cur.execute(
                    "UPDATE action_outbox SET status='FAILED', last_error=%s, "
                    "dead_letter=%s, next_attempt_at=%s, updated_at=NOW() "
                    "WHERE id=%s RETURNING " + _COLUMNS,
                    (str(error)[:4000], dead, next_attempt, outbox_id),
                )
                row = cur.fetchone()
            conn.commit()
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox WHERE id=%s",
                            (outbox_id,))
                return self._row(cur.fetchone(), cur)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def due_failed(self, limit: int = 20) -> list[dict[str, Any]]:
        """FAILED rows whose backoff has elapsed and that are not dead letters."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_COLUMNS} FROM action_outbox "
                    "WHERE status='FAILED' AND dead_letter=FALSE "
                    "AND next_attempt_at IS NOT NULL "
                    "AND next_attempt_at <= NOW() "
                    "ORDER BY id LIMIT %s",
                    (max(1, min(int(limit), 200)),),
                )
                return [self._row(row, cur) for row in cur.fetchall()]
        finally:
            conn.close()

    def list(self, status: Optional[str] = None,
             limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                if status:
                    cur.execute(
                        f"SELECT {_COLUMNS} FROM action_outbox WHERE status=%s "
                        "ORDER BY id DESC LIMIT %s",
                        (status, max(1, min(int(limit), 500))),
                    )
                else:
                    cur.execute(
                        f"SELECT {_COLUMNS} FROM action_outbox "
                        "ORDER BY id DESC LIMIT %s",
                        (max(1, min(int(limit), 500)),),
                    )
                return [self._row(row, cur) for row in cur.fetchall()]
        finally:
            conn.close()
