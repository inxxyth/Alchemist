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

from db_config import pg_connect
from tenant_context import current_tenant

PG_CONNECT_TIMEOUT = 5

#: A RUNNING row older than this may already have reached its provider (the
#: process that claimed it died before recording the outcome).  Meta/Gmail
#: offer no provider idempotency key to reconcile against, so the outcome is
#: unknowable: the row is failed as OUTCOME_UNCERTAIN for human reconciliation
#: and is never auto-sent again.
OUTCOME_UNCERTAIN_PREFIX = "OUTCOME_UNCERTAIN"
OUTCOME_UNCERTAIN_ERROR = (
    f"{OUTCOME_UNCERTAIN_PREFIX}: provider may have been called; "
    "human reconciliation required"
)
OUTCOME_UNCERTAIN_AFTER_S = 900
OUTCOME_UNCERTAIN_AFTER_S_ENV = "MSOE_OUTBOX_OUTCOME_UNCERTAIN_AFTER_S"


def outcome_uncertain_after_s() -> int:
    """Stale-RUNNING threshold in seconds (env-overridable, read per call)."""
    raw = os.environ.get(OUTCOME_UNCERTAIN_AFTER_S_ENV)
    if raw:
        try:
            return max(0, int(float(raw)))
        except ValueError:
            pass
    return max(0, int(OUTCOME_UNCERTAIN_AFTER_S))


def is_outcome_uncertain(row: Optional[dict[str, Any]]) -> bool:
    """True when an outbox row is a terminal OUTCOME_UNCERTAIN failure."""
    if not row:
        return False
    if row.get("uncertain"):
        return True
    return str(row.get("last_error") or "").startswith(OUTCOME_UNCERTAIN_PREFIX)


def _as_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

_OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS action_outbox (
    id              BIGSERIAL    PRIMARY KEY,
    idempotency_key TEXT         NOT NULL UNIQUE,
    action_id       VARCHAR(16)  NOT NULL,
    school_id       VARCHAR(64),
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
ALTER TABLE action_outbox ADD COLUMN IF NOT EXISTS school_id VARCHAR(64);
CREATE INDEX IF NOT EXISTS idx_action_outbox_school ON action_outbox (school_id);
CREATE INDEX IF NOT EXISTS idx_action_outbox_status ON action_outbox (status);
CREATE INDEX IF NOT EXISTS idx_action_outbox_action ON action_outbox (action_id);
CREATE INDEX IF NOT EXISTS idx_action_outbox_due
    ON action_outbox (next_attempt_at) WHERE status = 'FAILED' AND dead_letter = FALSE;
"""

_COLUMNS = ("id, idempotency_key, action_id, school_id, target, payload, status, attempts, "
            "last_error, result, next_attempt_at, dead_letter, created_at, updated_at")


class ActionOutbox:
    def __init__(self, max_attempts: int = 5, base_delay_s: int = 60,
                 max_delay_s: int = 3600,
                 outcome_uncertain_after_s: Optional[int] = None) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_s = max(1, int(base_delay_s))
        self.max_delay_s = max(self.base_delay_s, int(max_delay_s))
        self._outcome_uncertain_after_s = outcome_uncertain_after_s
        self._ensure_schema()

    def _uncertain_after_s(self) -> int:
        if self._outcome_uncertain_after_s is not None:
            return max(0, int(self._outcome_uncertain_after_s))
        return outcome_uncertain_after_s()

    @staticmethod
    def _ensure_schema() -> None:
        # DDL on the owner connection; queries via _connect (app role).
        conn = pg_connect(owner=True)
        try:
            with conn.cursor() as cur:
                cur.execute(_OUTBOX_DDL)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _connect():
        return pg_connect()

    @staticmethod
    def _row(row: tuple, cur: Any) -> dict[str, Any]:
        return dict(zip([d[0] for d in cur.description], row))

    def _running_is_stale(self, current: dict[str, Any]) -> bool:
        """True when a RUNNING row's last transition is past the threshold."""
        stamp = _as_utc(current.get("updated_at")) \
            or _as_utc(current.get("created_at"))
        if stamp is None:
            # No trustworthy claim time: cannot prove the attempt is still
            # in flight, so treat the outcome as uncertain rather than send.
            return True
        age_s = (datetime.now(timezone.utc) - stamp).total_seconds()
        return age_s > self._uncertain_after_s()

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
        """Claim an attempt.  A SUCCEEDED row is returned untouched.

        Crash-window guard: a RUNNING row older than
        ``outcome_uncertain_after_s()`` (default 900s) is failed as
        OUTCOME_UNCERTAIN — its provider call may already have happened and
        no provider idempotency key exists to reconcile — returned with
        ``uncertain=True`` and never claimed again (an already
        OUTCOME_UNCERTAIN FAILED row is likewise returned untouched).
        A fresh RUNNING row keeps the existing re-claim semantics and is
        flagged ``already_running=True`` so dispatchers refuse a second send
        while the first attempt is still in flight.
        """
        key = idempotency_key or action_id
        # Phase C: stamp the tenant from the scoped context first (request /
        # worker), else the payload's school.  NULL only when neither knows.
        payload_school = str(payload.get("school_id") or "")[:64] \
            if isinstance(payload, dict) else ""
        row_school = current_tenant() or payload_school or None
        uncertain = False
        already_running = False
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
                        "(idempotency_key, action_id, school_id, target, payload, status, attempts) "
                        "VALUES (%s, %s, %s, %s, %s, 'RUNNING', 1) RETURNING " + _COLUMNS,
                        (key, action_id, row_school, target,
                         json.dumps(payload, default=str)),
                    )
                    row = cur.fetchone()
                else:
                    current = self._row(row, cur)
                    if current["status"] == "SUCCEEDED":
                        pass
                    elif is_outcome_uncertain(current):
                        # Terminal: never resurrect an uncertain row to
                        # RUNNING, however the retry was requested.
                        uncertain = True
                    elif current["status"] == "RUNNING" and \
                            self._running_is_stale(current):
                        cur.execute(
                            "UPDATE action_outbox SET status='FAILED', "
                            "last_error=%s, dead_letter=TRUE, "
                            "next_attempt_at=NULL, updated_at=NOW() "
                            "WHERE id=%s RETURNING " + _COLUMNS,
                            (OUTCOME_UNCERTAIN_ERROR, current["id"]),
                        )
                        row = cur.fetchone()
                        uncertain = True
                    else:
                        if current["status"] == "RUNNING":
                            already_running = True
                        cur.execute(
                            "UPDATE action_outbox SET status='RUNNING', "
                            "attempts=attempts+1, payload=%s, target=%s, "
                            "school_id=COALESCE(school_id, %s), "
                            "last_error=NULL, dead_letter=FALSE, "
                            "next_attempt_at=NULL, updated_at=NOW() WHERE id=%s "
                            "RETURNING " + _COLUMNS,
                            (json.dumps(payload, default=str), target,
                             row_school, current["id"]),
                        )
                        row = cur.fetchone()
            conn.commit()
            with conn.cursor() as cur:
                # RETURNING already produced a full row; rebuild description.
                cur.execute(f"SELECT {_COLUMNS} FROM action_outbox WHERE id=%s",
                            (row[0],))
                result = self._row(cur.fetchone(), cur)
                if uncertain:
                    result["uncertain"] = True
                if already_running:
                    result["already_running"] = True
                return result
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
        """FAILED rows whose backoff has elapsed and that are not dead letters.

        OUTCOME_UNCERTAIN rows are excluded even when ``dead_letter`` is
        FALSE: their provider outcome is unknowable, so automatic retry
        could double-send.  They wait for human reconciliation.
        """
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_COLUMNS} FROM action_outbox "
                    "WHERE status='FAILED' AND dead_letter=FALSE "
                    "AND next_attempt_at IS NOT NULL "
                    "AND next_attempt_at <= NOW() "
                    "AND NOT COALESCE(starts_with(last_error, %s), FALSE) "
                    "ORDER BY id LIMIT %s",
                    (OUTCOME_UNCERTAIN_PREFIX,
                     max(1, min(int(limit), 200))),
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
