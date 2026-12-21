"""PostgreSQL hydration/persistence for the live skills registry.

The workspace routes keep an in-process ``SkillRegistry`` for validation and
lifecycle rules.  When a database is configured this adapter loads the tenant's
saved registry state (including version history, usage, pins and locks) and the
canonical P5.4 repository rows before each operation, and saves mutations so
skills survive restarts.  Failures are wrapped in a safe ``RepositoryError``
without leaking the DSN; routes turn that into a plain 503 refusal.
"""
from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping

import psycopg
from psycopg.types.json import Jsonb

from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from app.repositories import (
    RepositoryDataError,
    RepositoryError,
    SkillsRepository,
)
from domain_engines.skills.engine import (
    SkillGuardrailError,
    SkillRecord,
    SkillRegistry,
    skill_record_from_state,
    skill_record_to_state,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PgSkillStore:
    """Tenant-scoped durable skill registry state over PostgreSQL."""

    def __init__(
        self,
        dsn: str,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise RepositoryError(
                "A PostgreSQL DSN is required for durable skill state.",
                code="TENANT_REQUIRED",
            )
        self._dsn = dsn
        self._clock = clock

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[Any]]:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                yield conn
        except RepositoryError:
            raise
        except psycopg.Error as exc:
            raise RepositoryError(
                "The school skills library could not be reached.",
                code="SKILL_STORE_UNAVAILABLE",
            ) from exc

    @contextmanager
    def transaction(self, actor: ActorContext) -> Iterator[psycopg.Connection[Any]]:
        """Serialize this school's registry operations across server processes."""
        with self._connect() as conn, conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout = '5s'")
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (json.dumps(["skill_registry", actor.group_id, actor.school_id]),),
                )
            yield conn

    def hydrate(
        self, actor: ActorContext, registry: SkillRegistry, *,
        connection: psycopg.Connection[Any] | None = None,
    ) -> dict[str, int]:
        try:
            with (self._connect() if connection is None else nullcontext(connection)) as conn:
                repo = SkillsRepository(
                    conn, group_id=actor.group_id, school_id=actor.school_id
                )
                repo_records = repo.list_skills()
                latest: dict[str, SkillRecord] = {}
                for record in repo_records:
                    skill_id = record.package.skill_id
                    previous = latest.get(skill_id)
                    if previous is None or record.updated_at >= previous.updated_at:
                        latest[skill_id] = record
                with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                    cur.execute(
                        "SELECT skill_id, state FROM ent_skill_registry_state "
                        "WHERE group_id = %s AND school_id = %s ORDER BY skill_id",
                        (actor.group_id, actor.school_id),
                    )
                    durable_rows = cur.fetchall()
                state_records: dict[str, dict[str, Any]] = {
                    skill_id: skill_record_to_state(record)
                    for skill_id, record in latest.items()
                }
                usage: dict[str, list[dict[str, Any]]] = {}
                pins: list[str] = []
                locks: list[str] = []
                for row in durable_rows:
                    skill_id = str(row[0])
                    raw_state = row[1]
                    if not isinstance(raw_state, Mapping):
                        raise SkillGuardrailError("stored skill state is malformed")
                    record_json = raw_state.get("record_json")
                    raw_record = (
                        json.loads(record_json) if record_json is not None
                        else raw_state.get("record")
                    )
                    record_state = skill_record_to_state(skill_record_from_state(raw_record))
                    if record_state["package"]["skill_id"] != skill_id:
                        raise SkillGuardrailError("stored skill state has a mismatched id")
                    state_records[skill_id] = record_state
                    raw_usage = raw_state.get("usage") or []
                    if not isinstance(raw_usage, (list, tuple)):
                        raise SkillGuardrailError("stored skill usage is malformed")
                    usage[skill_id] = [dict(item) for item in raw_usage]
                    if raw_state.get("pinned") is True:
                        pins.append(skill_id)
                    if raw_state.get("locked") is True:
                        locks.append(skill_id)
                return registry.import_state(
                    actor,
                    {
                        "records": [state_records[key] for key in sorted(state_records)],
                        "usage": usage,
                        "pins": pins,
                        "locks": locks,
                    },
                    replace=True,
                )
        except RepositoryError:
            raise
        except (SkillGuardrailError, RepositoryDataError, TenantViolation, PermissionError) as exc:
            raise RepositoryError(
                "Saved skills could not be read.",
                code="SKILL_STATE_INVALID",
            ) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise RepositoryError(
                "Saved skills could not be read.",
                code="SKILL_STATE_INVALID",
            ) from exc

    def save_skills(
        self,
        actor: ActorContext,
        registry: SkillRegistry,
        skill_ids: Iterable[str],
        *,
        now: datetime | None = None,
        connection: psycopg.Connection[Any] | None = None,
    ) -> None:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise RepositoryError(
                "The skill store clock is not configured correctly.",
                code="SKILL_STATE_INVALID",
            )
        wanted = list(dict.fromkeys(str(skill_id) for skill_id in skill_ids))
        if not wanted:
            return
        try:
            state = registry.export_state(actor)
            records: dict[str, SkillRecord] = {}
            for skill_id in wanted:
                records[skill_id] = registry.get(actor, skill_id, now=ts)
            with (self._connect() if connection is None else nullcontext(connection)) as conn:
                with conn.transaction():
                    repo = SkillsRepository(
                        conn, group_id=actor.group_id, school_id=actor.school_id
                    )
                    for skill_id in wanted:
                        record = records[skill_id]
                        repo.save_skill(record, now=ts)
                        entry = {
                            # JSONB reorders keys. Preserve manifest field order
                            # so the canonical repository checksum round-trips.
                            "record_json": json.dumps(skill_record_to_state(record)),
                            "usage": list(state["usage"].get(skill_id, [])),
                            "pinned": skill_id in state["pins"],
                            "locked": skill_id in state["locks"],
                        }
                        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                            cur.execute(
                                "INSERT INTO ent_skill_registry_state "
                                "(group_id, school_id, skill_id, state, updated_at) "
                                "VALUES (%s, %s, %s, %s, %s) "
                                "ON CONFLICT (group_id, school_id, skill_id) DO UPDATE SET "
                                "state = EXCLUDED.state, updated_at = EXCLUDED.updated_at",
                                (
                                    actor.group_id,
                                    actor.school_id,
                                    skill_id,
                                    Jsonb(entry),
                                    ts,
                                ),
                            )
        except RepositoryError:
            raise
        except (SkillGuardrailError, TenantViolation, PermissionError, KeyError) as exc:
            raise RepositoryError(
                "The skill could not be saved.",
                code="SKILL_STATE_SAVE_FAILED",
            ) from exc
        except psycopg.Error as exc:
            raise RepositoryError(
                "The school skills library could not be reached.",
                code="SKILL_STORE_UNAVAILABLE",
            ) from exc
