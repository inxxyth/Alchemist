"""PostgreSQL persistence for memory stores and temporal knowledge graph (P5.22).

Thin adapter over MemoryService.export_state/import_state and
SchoolKnowledgeGraph.export_state/import_state.  All SQL runs through
tenant_cursor so transaction-local RLS context is set and explicit tenant
predicates are present.  ACL filtering for full-text candidates mirrors the
MemoryService rules before any scoring/ranking result is returned.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

import psycopg
from psycopg.types.json import Jsonb

from alan_platform.policy import Domain, evaluate_access
from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from domain_engines.memory.graph import SchoolKnowledgeGraph
from domain_engines.memory.service import MemoryEntry, MemoryService, MEMORY_STORES


class MemoryPersistenceError(RuntimeError):
    def __init__(self, message: str, *, code: str = "MEMORY_PERSISTENCE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PostgresMemoryGraphStore:
    def __init__(self, conn: psycopg.Connection[Any], *, clock=_utcnow) -> None:
        self._conn = conn
        self._clock = clock

    def _tenant_guard(self, actor: ActorContext) -> None:
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("memory and graph persistence require staff or service")
        if not actor.group_id.strip() or not actor.school_id.strip():
            raise TenantViolation("tenant context is required")

    def save(self, actor: ActorContext, memory: MemoryService, graph: SchoolKnowledgeGraph) -> dict[str, int]:
        self._tenant_guard(actor)
        mem_state = memory.export_state(actor)
        graph_state = graph.export_state(actor)
        entries = mem_state["entries"]
        receipts = mem_state["receipts"]
        nodes = graph_state["nodes"]
        edges = graph_state["edges"]
        with tenant_cursor(self._conn, actor.group_id, actor.school_id) as cur:
            for table in ("ent_memory_entry", "ent_memory_receipt", "ent_kg_node", "ent_kg_edge"):
                cur.execute(
                    f"DELETE FROM {table} WHERE group_id = %s AND school_id = %s",
                    (actor.group_id, actor.school_id),
                )
            for entry in entries:
                cur.execute(
                    "INSERT INTO ent_memory_entry "
                    "(group_id, school_id, entry_id, store, subject, content, payload, checksum, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())",
                    (
                        actor.group_id,
                        actor.school_id,
                        entry["entry_id"],
                        entry["store"],
                        entry["subject"],
                        entry["content"],
                        Jsonb(entry),
                        entry["checksum"],
                    ),
                )
            for receipt in receipts:
                cur.execute(
                    "INSERT INTO ent_memory_receipt "
                    "(group_id, school_id, receipt_id, subject_ref, reason, payload, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, now())",
                    (
                        actor.group_id,
                        actor.school_id,
                        receipt["receipt_id"],
                        receipt["subject_ref"],
                        receipt["reason"],
                        Jsonb(receipt),
                    ),
                )
            for node in nodes:
                cur.execute(
                    "INSERT INTO ent_kg_node "
                    "(group_id, school_id, node_id, node_type, domain, source_ref, payload, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, now())",
                    (
                        actor.group_id,
                        actor.school_id,
                        node["node_id"],
                        node["node_type"],
                        node["domain"],
                        node["source_ref"],
                        Jsonb(node),
                    ),
                )
            for edge in edges:
                cur.execute(
                    "INSERT INTO ent_kg_edge "
                    "(group_id, school_id, edge_id, source_id, target_id, edge_type, source_ref, payload, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())",
                    (
                        actor.group_id,
                        actor.school_id,
                        edge["edge_id"],
                        edge["source_id"],
                        edge["target_id"],
                        edge["edge_type"],
                        edge["source_ref"],
                        Jsonb(edge),
                    ),
                )
        return {
            "entries": len(entries),
            "receipts": len(receipts),
            "nodes": len(nodes),
            "edges": len(edges),
        }

    def load(
        self,
        actor: ActorContext,
        memory: MemoryService,
        graph: SchoolKnowledgeGraph,
    ) -> dict[str, int]:
        self._tenant_guard(actor)
        with tenant_cursor(self._conn, actor.group_id, actor.school_id) as cur:
            entries = [
                dict(row[0])
                for row in cur.execute(
                    "SELECT payload FROM ent_memory_entry "
                    "WHERE group_id = %s AND school_id = %s ORDER BY entry_id",
                    (actor.group_id, actor.school_id),
                ).fetchall()
            ]
            receipts = [
                dict(row[0])
                for row in cur.execute(
                    "SELECT payload FROM ent_memory_receipt "
                    "WHERE group_id = %s AND school_id = %s ORDER BY receipt_id",
                    (actor.group_id, actor.school_id),
                ).fetchall()
            ]
            nodes = [
                dict(row[0])
                for row in cur.execute(
                    "SELECT payload FROM ent_kg_node "
                    "WHERE group_id = %s AND school_id = %s ORDER BY node_id",
                    (actor.group_id, actor.school_id),
                ).fetchall()
            ]
            edges = [
                dict(row[0])
                for row in cur.execute(
                    "SELECT payload FROM ent_kg_edge "
                    "WHERE group_id = %s AND school_id = %s ORDER BY edge_id",
                    (actor.group_id, actor.school_id),
                ).fetchall()
            ]
        restored_entries = memory.import_state(
            actor, {"entries": entries, "receipts": receipts}
        )
        restored_nodes = graph.import_state(actor, {"nodes": nodes, "edges": edges})
        return {
            "entries": restored_entries,
            "receipts": len(receipts),
            "nodes": restored_nodes,
            "edges": len(edges),
        }

    def search_fts(
        self,
        actor: ActorContext,
        query: str,
        *,
        limit: int = 20,
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """Tenant-scoped FTS candidates filtered by ACL before returning."""
        self._tenant_guard(actor)
        if not isinstance(query, str) or not query.strip():
            return ()
        if limit < 1 or limit > 100:
            raise MemoryPersistenceError("limit must be between 1 and 100", code="INVALID_LIMIT")
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise MemoryPersistenceError("time must be timezone-aware", code="CONFIG_ERROR")
        with tenant_cursor(self._conn, actor.group_id, actor.school_id) as cur:
            rows = cur.execute(
                "SELECT payload, ts_rank(to_tsvector('simple', subject || ' ' || content), "
                "plainto_tsquery('simple', %s)) AS rank "
                "FROM ent_memory_entry "
                "WHERE group_id = %s AND school_id = %s "
                "AND to_tsvector('simple', subject || ' ' || content) @@ plainto_tsquery('simple', %s) "
                "ORDER BY rank DESC, entry_id ASC LIMIT %s",
                (query, actor.group_id, actor.school_id, query, max(limit * 4, limit)),
            ).fetchall()
        results: list[dict[str, Any]] = []
        now_iso = ts.isoformat()
        for payload, rank in rows:
            if len(results) >= limit:
                break
            entry = self._entry_from_payload(payload)
            if entry is None or not self._acl_allowed(actor, entry, ts, now_iso):
                continue
            results.append(
                {
                    "entry_id": entry.entry_id,
                    "store": entry.store,
                    "subject": entry.subject,
                    "content": entry.content,
                    "rank": float(rank),
                    "is_evidence": False,
                }
            )
        return tuple(results)

    @staticmethod
    def _entry_from_payload(payload: Any) -> MemoryEntry | None:
        if not isinstance(payload, Mapping):
            return None
        try:
            entry = MemoryEntry(
                entry_id=str(payload["entry_id"]),
                group_id=str(payload["group_id"]),
                school_id=str(payload["school_id"]),
                store=str(payload["store"]),
                kind=str(payload["kind"]),
                subject=str(payload["subject"]),
                content=str(payload["content"]),
                structured=dict(payload.get("structured", {})),
                acl_domains=tuple(str(item) for item in payload.get("acl_domains", [])),
                acl_roles=tuple(str(item) for item in payload.get("acl_roles", [])),
                sensitivity=str(payload["sensitivity"]),
                provenance=dict(payload.get("provenance", {})),
                confidence=float(payload["confidence"]),
                source_priority=int(payload["source_priority"]),
                effective_from=str(payload["effective_from"]),
                effective_to=payload.get("effective_to"),
                expires_at=payload.get("expires_at"),
                subject_ref=payload.get("subject_ref"),
                owner_actor_id=payload.get("owner_actor_id"),
                status=str(payload["status"]),
                quarantined=bool(payload["quarantined"]),
                quarantine_reason=str(payload.get("quarantine_reason", "")),
                conflict_with=tuple(str(item) for item in payload.get("conflict_with", [])),
                checksum=str(payload["checksum"]),
                version=int(payload["version"]),
                created_at=str(payload["created_at"]),
                is_evidence=False,
            )
        except (KeyError, TypeError, ValueError):
            return None
        if entry.store not in MEMORY_STORES:
            return None
        return entry

    @staticmethod
    def _acl_allowed(
        actor: ActorContext,
        entry: MemoryEntry,
        ts: datetime,
        now_iso: str,
    ) -> bool:
        if entry.status != "active" or entry.quarantined:
            return False
        if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
            return False
        if entry.expires_at and entry.expires_at <= now_iso:
            return False
        if entry.effective_from and entry.effective_from > now_iso:
            return False
        if entry.effective_to and entry.effective_to < now_iso:
            return False
        if entry.store == "staff_profile" and entry.owner_actor_id != actor.actor_id:
            return False
        if entry.acl_roles:
            if "all_staff" not in entry.acl_roles and not any(
                role in actor.role_ids for role in entry.acl_roles
            ):
                return False
        for domain in entry.acl_domains:
            try:
                decision = evaluate_access(
                    actor,
                    Domain(domain),
                    resource_school_id=entry.school_id,
                    resource_group_id=entry.group_id,
                    now=ts,
                )
            except ValueError:
                return False
            if not decision.allowed:
                return False
        return True
