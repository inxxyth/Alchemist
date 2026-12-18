"""P5.22 memory and knowledge-graph PostgreSQL persistence/retrieval tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import psycopg
import pytest

from alan_platform.tenancy import TenantViolation
from app.db import tenant_cursor
from domain_engines.memory.graph import SchoolKnowledgeGraph
from domain_engines.memory.persistence import (
    MemoryPersistenceError,
    PostgresMemoryGraphStore,
)
from domain_engines.memory.service import (
    MemoryCandidate,
    MemoryService,
    StudentFactMemoryError,
)
from evals.phase0.helpers import make_actor
from gate.audit import AuditLog

APP_ROLE = "ent_app_test"
NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class FakeApprovals:
    def __init__(self) -> None:
        self._records: dict[str, SimpleNamespace] = {}

    def stage(self, approval_id: str, *, subject: str, store: str) -> str:
        self._records[approval_id] = SimpleNamespace(
            id=approval_id,
            status=SimpleNamespace(value="APPROVED"),
            action_type="memory_write",
            payload={"subject": subject, "store": store},
        )
        return approval_id

    def get(self, actor, approval_id: str):
        assert actor.actor_type == "staff"
        return self._records[approval_id]


@pytest.fixture
def app_conn(pg_db):
    conn = psycopg.connect(pg_db.dsn)
    conn.execute(f"SET ROLE {APP_ROLE}")
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


def _seed_tenant(conn) -> tuple[str, str]:
    group_id = f"grp-mem-{uuid.uuid4().hex[:10]}"
    school_id = f"sch-mem-{uuid.uuid4().hex[:10]}"
    with tenant_cursor(conn, group_id, school_id) as cur:
        cur.execute(
            "INSERT INTO ent_group (group_id, name) VALUES (%s, %s)",
            (group_id, "Synthetic memory group"),
        )
        cur.execute(
            "INSERT INTO ent_school (school_id, group_id, name) VALUES (%s, %s, %s)",
            (school_id, group_id, "Synthetic memory school"),
        )
    return group_id, school_id


def _stack(actor, approvals: FakeApprovals | None = None):
    audit = AuditLog(clock=lambda: NOW)
    graph = SchoolKnowledgeGraph(audit=audit, clock=lambda: NOW)
    memory = MemoryService(
        audit=audit,
        clock=lambda: NOW,
        approvals=approvals,
        graph=graph,
    )
    return audit, memory, graph


def _remember_org(memory, approvals, actor, *, subject: str, content: str, store="organizational", acl_roles=("principal",), subject_ref=None):
    approval_id = approvals.stage(f"apr-{subject}", subject=subject, store=store)
    return memory.remember(
        actor,
        MemoryCandidate(
            store=store,
            kind="procedure",
            subject=subject,
            content=content,
            acl_roles=acl_roles,
            acl_domains=("attendance",),
            provenance={"source_ref": "policy:attendance", "source_type": "verified_workflow"},
            subject_ref=subject_ref,
        ),
        approval_id=approval_id,
        now=NOW,
    )


def test_postgres_persistence_round_trip_restart_acl_and_erasure(app_conn):
    group_id, school_id = _seed_tenant(app_conn)
    actor = make_actor(
        group_id=group_id,
        school_key=school_id,
        roles=("principal", "attendance_officer"),
        actor_id="syn-actor-mem-owner",
    )
    approvals = FakeApprovals()
    audit, memory, graph = _stack(actor, approvals)

    staff_result = memory.remember(
        actor,
        MemoryCandidate(
            store="staff_profile",
            kind="preference",
            subject="briefing_style",
            content="Prefers concise morning briefings.",
            subject_ref="staff:syn-staff-001",
            provenance={"source_ref": "staff:syn-staff-001", "source_type": "staff_note"},
        ),
        now=NOW,
    )
    assert staff_result.quarantined is False
    org_result = _remember_org(
        memory,
        approvals,
        actor,
        subject="attendance_ladder",
        content="Attendance escalation uses the three-day ladder.",
    )
    proc_result = _remember_org(
        memory,
        approvals,
        actor,
        subject="clinic_handoff",
        content="Clinic handoff follows the nurse review checklist.",
        store="procedural_skills",
    )
    assert proc_result.entry.store == "procedural_skills"

    graph.add_node(
        actor,
        "staff:syn-staff-001",
        "Staff",
        domain="core",
        properties={"staff_ref": "syn-staff-001", "subject_ref": "staff:syn-staff-001", "role": "teacher"},
        source_ref="hr:staff-001",
        now=NOW,
    )
    graph.add_node(
        actor,
        "std-attendance",
        "Standard",
        domain="core",
        properties={"code": "ATT-3", "label": "Attendance follow-up"},
        source_ref="policy:attendance",
        now=NOW,
    )
    graph.add_edge(
        actor,
        "edge-staff-standard",
        "staff:syn-staff-001",
        "std-attendance",
        "ASSIGNED_TO",
        source_ref="policy:attendance",
        now=NOW,
    )

    store = PostgresMemoryGraphStore(app_conn, clock=lambda: NOW)
    saved = store.save(actor, memory, graph)
    assert saved == {"entries": 3, "receipts": 0, "nodes": 2, "edges": 1}
    with tenant_cursor(app_conn, group_id, school_id) as cur:
        assert cur.execute("SELECT count(*) FROM ent_memory_entry").fetchone()[0] == 3
        assert cur.execute("SELECT count(*) FROM ent_kg_node").fetchone()[0] == 2
        assert cur.execute("SELECT count(*) FROM ent_kg_edge").fetchone()[0] == 1

    # "Restart": fresh in-memory services restored from PostgreSQL.
    _audit2, memory2, graph2 = _stack(actor, FakeApprovals())
    loaded = store.load(actor, memory2, graph2)
    assert loaded["entries"] == 3
    assert loaded["nodes"] == 2
    assert loaded["edges"] == 1
    retrieval = memory2.retrieve(actor, query="attendance ladder", now=NOW)
    assert [entry.subject for entry in retrieval.entries] == ["attendance_ladder"]
    assert retrieval.is_evidence is False
    graph_view = graph2.query(actor, as_of=NOW.date().isoformat())
    assert {node.node_id for node in graph_view.nodes} == {"staff:syn-staff-001", "std-attendance"}
    assert {edge.edge_id for edge in graph_view.edges} == {"edge-staff-standard"}

    # FTS candidates enforce ACL before returning.
    hits = store.search_fts(actor, "attendance ladder", now=NOW)
    assert [hit["entry_id"] for hit in hits] == [org_result.entry.entry_id]
    assert hits[0]["is_evidence"] is False
    # Owner sees their private staff profile; a different staff member does not.
    owner_hits = store.search_fts(actor, "morning briefings", now=NOW)
    assert [hit["entry_id"] for hit in owner_hits] == [staff_result.entry.entry_id]
    other_actor = make_actor(
        group_id=group_id,
        school_key=school_id,
        roles=("attendance_officer",),
        actor_id="syn-actor-mem-other",
    )
    assert store.search_fts(other_actor, "morning briefings", now=NOW) == ()
    assert store.search_fts(other_actor, "three-day ladder", now=NOW) == ()

    # Cross-tenant isolation: other tenant sees zero rows through RLS.
    other_group, other_school = _seed_tenant(app_conn)
    other_tenant_actor = make_actor(
        group_id=other_group,
        school_key=other_school,
        roles=("principal",),
        actor_id="syn-actor-mem-foreign",
    )
    _audit3, foreign_memory, foreign_graph = _stack(other_tenant_actor, FakeApprovals())
    foreign_loaded = store.load(other_tenant_actor, foreign_memory, foreign_graph)
    assert foreign_loaded == {"entries": 0, "receipts": 0, "nodes": 0, "edges": 0}
    assert store.search_fts(other_tenant_actor, "attendance ladder", now=NOW) == ()
    with tenant_cursor(app_conn, other_group, other_school) as cur:
        assert cur.execute("SELECT count(*) FROM ent_memory_entry").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "INSERT INTO ent_memory_entry "
                "(group_id, school_id, entry_id, store, subject, content, payload, checksum) "
                "VALUES (%s, %s, 'x', 'staff_profile', 's', 'c', '{}'::jsonb, 'h')",
                (group_id, school_id),
            )
        cur.execute("ROLLBACK")

    # Erasure removes memory and graph node/edge and propagates after save/reload.
    receipt = memory2.erase_subject(actor, "staff:syn-staff-001", now=NOW)
    assert receipt.stores_covered == (
        "working_episodic",
        "staff_profile",
        "organizational",
        "procedural_skills",
        "policy_evidence_cache",
    )
    assert receipt.deleted_counts["staff_profile"] == 1
    assert receipt.graph_nodes_removed == 1
    assert receipt.graph_edges_removed == 1
    # Snapshot before erase cannot be "rolled back" by erasure; receipt is durable.
    saved_after = store.save(actor, memory2, graph2)
    assert saved_after == {"entries": 2, "receipts": 1, "nodes": 1, "edges": 0}
    _audit4, memory3, graph3 = _stack(actor, FakeApprovals())
    reloaded = store.load(actor, memory3, graph3)
    assert reloaded["entries"] == 2
    assert reloaded["receipts"] == 1
    assert reloaded["nodes"] == 1
    assert store.search_fts(actor, "morning briefings", now=NOW) == ()
    assert memory3.receipts(actor)[0].receipt_id == receipt.receipt_id
    assert graph3.query(actor, as_of=NOW.date().isoformat()).edges == ()


def test_memory_service_still_blocks_student_facts_and_persisted_cross_tenant_import(app_conn):
    group_id, school_id = _seed_tenant(app_conn)
    actor = make_actor(
        group_id=group_id,
        school_key=school_id,
        roles=("principal",),
        actor_id="syn-actor-mem-guard",
    )
    _audit, memory, _graph = _stack(actor)
    with pytest.raises(StudentFactMemoryError):
        memory.remember(
            actor,
            MemoryCandidate(
                store="staff_profile",
                kind="student_fact",
                subject="student:syn-stu-001",
                content="Student attendance detail",
            ),
            now=NOW,
        )
    foreign_payload = {
        "entries": [
            {
                "entry_id": "mem_x",
                "group_id": "other-group",
                "school_id": "other-school",
                "store": "staff_profile",
                "kind": "preference",
                "subject": "x",
                "content": "foreign",
                "structured": {},
                "acl_domains": [],
                "acl_roles": [],
                "sensitivity": "low",
                "provenance": {},
                "confidence": 0.8,
                "source_priority": 50,
                "effective_from": NOW.isoformat(),
                "effective_to": None,
                "expires_at": None,
                "subject_ref": None,
                "owner_actor_id": actor.actor_id,
                "status": "active",
                "quarantined": False,
                "quarantine_reason": "",
                "conflict_with": [],
                "checksum": "abc",
                "version": 1,
                "created_at": NOW.isoformat(),
            }
        ],
        "receipts": [],
    }
    with pytest.raises(TenantViolation):
        memory.import_state(actor, foreign_payload)

    store = PostgresMemoryGraphStore(app_conn)
    with pytest.raises(MemoryPersistenceError) as excinfo:
        store.search_fts(actor, "anything", limit=0)
    assert excinfo.value.code == "INVALID_LIMIT"
    with pytest.raises(PermissionError):
        store.save(
            make_actor(
                group_id=group_id,
                school_key=school_id,
                roles=("principal",),
                actor_id="ext",
                actor_type="external_recipient",
            ),
            memory,
            _graph,
        )
