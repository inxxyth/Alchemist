"""PostgreSQL hydration/persistence for the live memory and graph routes.

The route layer keeps in-process ``MemoryService`` and
``SchoolKnowledgeGraph`` instances for ACL evaluation and temporal queries.
When a database is configured the seeded and previously saved tenant state is
hydrated from the P5.22 tables on first access, so restarts and seeds surface
through ``/memory/*`` and ``/graph/query`` instead of an empty process-local
store.  Failures are wrapped in a safe ``RepositoryError`` without leaking the
DSN; routes turn that into a plain 503 refusal.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import psycopg

from alan_platform.tenancy import ActorContext, TenantViolation
from app.repositories import RepositoryError
from domain_engines.memory.graph import GraphError, SchoolKnowledgeGraph
from domain_engines.memory.persistence import (
    MemoryPersistenceError,
    PostgresMemoryGraphStore,
)
from domain_engines.memory.service import MemoryPolicyError, MemoryService


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PgMemoryGraphStore:
    """Tenant-scoped durable memory/graph state over PostgreSQL."""

    def __init__(
        self,
        dsn: str,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise RepositoryError(
                "A PostgreSQL DSN is required for durable memory and graph state.",
                code="TENANT_REQUIRED",
            )
        self._dsn = dsn
        self._clock = clock

    @contextmanager
    def _store(self) -> Iterator[PostgresMemoryGraphStore]:
        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as conn:
                yield PostgresMemoryGraphStore(conn, clock=self._clock)
        except RepositoryError:
            raise
        except psycopg.Error as exc:
            raise RepositoryError(
                "The memory and graph store could not be reached.",
                code="MEMORY_STORE_UNAVAILABLE",
            ) from exc

    def hydrate(
        self,
        actor: ActorContext,
        memory: MemoryService,
        graph: SchoolKnowledgeGraph,
    ) -> dict[str, int]:
        try:
            with self._store() as store:
                return store.load(actor, memory, graph)
        except (MemoryPersistenceError, MemoryPolicyError, GraphError) as exc:
            raise RepositoryError(
                "Saved memory or graph records could not be read.",
                code="MEMORY_STATE_INVALID",
            ) from exc
        except PermissionError as exc:
            raise RepositoryError(
                "Your role cannot load memory or graph records.",
                code="ACL_DENIED",
            ) from exc
        except TenantViolation as exc:
            raise RepositoryError(
                "Saved memory or graph records belong to another school.",
                code="TENANT_DENIED",
            ) from exc

    def save(
        self,
        actor: ActorContext,
        memory: MemoryService,
        graph: SchoolKnowledgeGraph,
    ) -> dict[str, int]:
        try:
            with self._store() as store:
                return store.save(actor, memory, graph)
        except (MemoryPersistenceError, MemoryPolicyError, GraphError) as exc:
            raise RepositoryError(
                "Memory or graph records could not be saved.",
                code="MEMORY_STATE_INVALID",
            ) from exc
        except PermissionError as exc:
            raise RepositoryError(
                "Your role cannot save memory or graph records.",
                code="ACL_DENIED",
            ) from exc
        except TenantViolation as exc:
            raise RepositoryError(
                "Memory or graph records cannot be saved for another school.",
                code="TENANT_DENIED",
            ) from exc

    def search_fts(
        self,
        actor: ActorContext,
        query: str,
        *,
        limit: int = 20,
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], ...]:
        try:
            with self._store() as store:
                return store.search_fts(actor, query, limit=limit, now=now)
        except MemoryPersistenceError as exc:
            raise RepositoryError(
                "Memory search could not be completed as requested.",
                code="MEMORY_SEARCH_INVALID",
            ) from exc
        except PermissionError as exc:
            raise RepositoryError(
                "Your role cannot search memory records.",
                code="ACL_DENIED",
            ) from exc
        except TenantViolation as exc:
            raise RepositoryError(
                "Memory search cannot cross school boundaries.",
                code="TENANT_DENIED",
            ) from exc
