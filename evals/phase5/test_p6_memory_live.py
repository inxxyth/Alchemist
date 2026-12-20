"""Live memory/knowledge-graph routes hydrate from PostgreSQL.

Proves the seeded and saved P5.22 tables surface through ``/graph/query``,
``/memory/search`` and ``/memory/summary`` in a fresh router (restart-safe),
stay tenant-scoped, and fail with a plain 503 when persistence is unreachable.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.db import tenant_cursor
from app.errors import ApiError, error_payload
from app.memory_handlers import MemoryForgetHandler
from app.routes_gate import build_gate_router
from app.routes_knowledge import build_knowledge_router

REQUEST_ID = "req_p6_memory_live"
NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class _Holder:
    def __init__(self, actor: ActorContext) -> None:
        self.actor = actor


class _ActorMiddleware:
    def __init__(self, app: Any, *, holder: _Holder) -> None:
        self.app = app
        self.holder = holder

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            state = dict(scope.get("state") or {})
            state["request_id"] = REQUEST_ID
            state["auth_actor"] = self.holder.actor
            scope = dict(scope)
            scope["state"] = state
        await self.app(scope, receive, send)


def _tenant_actor(
    roles: tuple[str, ...] = ("principal", "it_admin"),
) -> tuple[ActorContext, str, str]:
    suffix = uuid.uuid4().hex[:10]
    group_id = f"grp-memlive-{suffix}"
    school_id = f"sch-memlive-{suffix}"
    actor = ActorContext(
        actor_id=f"syn-actor-memlive-{suffix}",
        actor_type="staff",
        role_ids=roles,
        group_id=group_id,
        school_id=school_id,
        scopes=(f"school:{school_id}",),
        session_id=f"syn-session-memlive-{suffix}",
    )
    return actor, group_id, school_id


def _second_approver(actor: ActorContext) -> ActorContext:
    return ActorContext(
        actor_id=f"{actor.actor_id}-second",
        actor_type="staff",
        role_ids=("it_admin",),
        group_id=actor.group_id,
        school_id=actor.school_id,
        scopes=(f"school:{actor.school_id}",),
        session_id=f"{actor.session_id}-second",
    )


def _seed_memory_graph(
    dsn: str,
    actor: ActorContext,
    *,
    node_id: str,
    entry_id: str,
    subject_ref: str | None = None,
) -> None:
    entry = {
        "entry_id": entry_id,
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "store": "organizational",
        "kind": "procedure",
        "subject": "attendance_escalation",
        "content": "Synthetic attendance escalation follows the configured ladder.",
        "structured": {},
        "acl_domains": ["attendance"],
        "acl_roles": ["principal", "it_admin"],
        "sensitivity": "internal",
        "provenance": {
            "source_ref": "synthetic:memory:attendance",
            "source_type": "verified_workflow",
        },
        "confidence": 0.95,
        "source_priority": 1,
        "effective_from": NOW.isoformat(),
        "effective_to": None,
        "expires_at": None,
        "subject_ref": subject_ref,
        "owner_actor_id": None,
        "status": "active",
        "quarantined": False,
        "quarantine_reason": "",
        "conflict_with": [],
        "checksum": "a" * 64,
        "version": 1,
        "created_at": NOW.isoformat(),
        "is_evidence": False,
    }
    node = {
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "node_id": node_id,
        "node_type": "Standard",
        "domain": "core",
        "properties": {"code": "ATT-1", "label": "Attendance follow-up"},
        "source_ref": "synthetic:graph:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": NOW.isoformat(),
    }
    if subject_ref:
        node["properties"]["subject_ref"] = subject_ref
    policy_node = {
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "node_id": f"{node_id}-policy",
        "node_type": "PolicyDocument",
        "domain": "policy",
        "properties": {
            "document_id": "syn-policy-attendance",
            "snapshot_id": "synthetic",
            "title": "Synthetic attendance policy",
            "source": "synthetic",
            "status": "active",
        },
        "source_ref": "synthetic:policy:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": NOW.isoformat(),
    }
    edge = {
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "edge_id": f"{node_id}-edge",
        "source_id": node_id,
        "target_id": f"{node_id}-policy",
        "edge_type": "GOVERNED_BY_POLICY",
        "source_ref": "synthetic:policy:attendance",
        "valid_from": None,
        "valid_to": None,
        "created_at": NOW.isoformat(),
    }
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (actor.group_id, "Synthetic memory live group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (actor.school_id, actor.group_id, "Synthetic memory live school"),
            )
            cur.execute(
                "INSERT INTO ent_memory_entry (group_id, school_id, entry_id, store, "
                "subject, content, payload, checksum, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    actor.group_id,
                    actor.school_id,
                    entry["entry_id"],
                    entry["store"],
                    entry["subject"],
                    entry["content"],
                    Jsonb(entry),
                    entry["checksum"],
                    NOW,
                ),
            )
            for payload in (node, policy_node):
                cur.execute(
                    "INSERT INTO ent_kg_node (group_id, school_id, node_id, node_type, "
                    "domain, source_ref, payload, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (
                        payload["group_id"],
                        payload["school_id"],
                        payload["node_id"],
                        payload["node_type"],
                        payload["domain"],
                        payload["source_ref"],
                        Jsonb(payload),
                        NOW,
                    ),
                )
            cur.execute(
                "INSERT INTO ent_kg_edge (group_id, school_id, edge_id, source_id, "
                "target_id, edge_type, source_ref, payload, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    edge["group_id"],
                    edge["school_id"],
                    edge["edge_id"],
                    edge["source_id"],
                    edge["target_id"],
                    edge["edge_type"],
                    edge["source_ref"],
                    Jsonb(edge),
                    NOW,
                ),
            )


def _settings(dsn: str | None) -> Any:
    env = {"MSOE_APP_ENV": "test", "MSOE_LLM_EXTERNAL": "off"}
    if dsn is not None:
        env["MSOE_DATABASE_URL"] = dsn
    return load_settings(env)


def _client(actor: ActorContext, dsn: str) -> TestClient:
    settings = _settings(dsn)
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(build_knowledge_router(settings))
    app.add_middleware(_ActorMiddleware, holder=_Holder(actor))
    return TestClient(app)


def _gated_client(
    holder: _Holder, dsn: str | None
) -> tuple[TestClient, Any, Any]:
    settings = _settings(dsn)
    gate_router = build_gate_router(settings, clock=lambda: NOW)
    gate_state = gate_router.gate_state
    knowledge_router = build_knowledge_router(
        settings, clock=lambda: NOW, gate_state=gate_state
    )
    knowledge_state = knowledge_router.knowledge_state
    gate_state.outbox.register(
        MemoryForgetHandler(
            name="data_deletion",
            memory=knowledge_state.memory,
            graph=knowledge_state.graph,
            store=knowledge_state.store,
            ensure_loaded=knowledge_state.ensure_loaded,
            clock=lambda: NOW,
        )
    )
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(gate_router)
    app.include_router(knowledge_router)
    app.add_middleware(_ActorMiddleware, holder=holder)
    return TestClient(app), knowledge_state, gate_state


def test_memory_and_graph_routes_hydrate_persisted_tenant_state(pg_db: Any) -> None:
    actor, _group_id, _school_id = _tenant_actor()
    node_id = f"node-{uuid.uuid4().hex[:8]}"
    entry_id = f"entry-{uuid.uuid4().hex[:8]}"
    _seed_memory_graph(pg_db.dsn, actor, node_id=node_id, entry_id=entry_id)

    client = _client(actor, pg_db.dsn)
    graph = client.get("/api/enterprise/v1/graph/query")
    assert graph.status_code == 200, graph.text
    graph_body = graph.json()
    node_ids = sorted(node["node_id"] for node in graph_body["nodes"])
    assert node_ids == sorted([node_id, f"{node_id}-policy"])
    assert [edge["edge_id"] for edge in graph_body["edges"]] == [f"{node_id}-edge"]
    assert graph_body["source_links"] == [
        "synthetic:graph:attendance",
        "synthetic:policy:attendance",
    ]

    search = client.post(
        "/api/enterprise/v1/memory/search", json={"query": "attendance"}
    )
    assert search.status_code == 200, search.text
    entries = search.json()["entries"]
    assert [entry["entry_id"] for entry in entries] == [entry_id]
    assert search.json()["empty"] is False

    summary = client.get("/api/enterprise/v1/memory/summary")
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()
    assert summary_body["total_accessible_entries"] == 1
    assert summary_body["empty"] is False

    # A fresh router simulates a process restart and must hydrate again.
    restarted = _client(actor, pg_db.dsn)
    restarted_search = restarted.post(
        "/api/enterprise/v1/memory/search", json={"query": "ladder"}
    )
    assert restarted_search.status_code == 200, restarted_search.text
    assert [entry["entry_id"] for entry in restarted_search.json()["entries"]] == [
        entry_id
    ]
    restarted_graph = restarted.get("/api/enterprise/v1/graph/query")
    assert restarted_graph.status_code == 200, restarted_graph.text
    assert node_id in {node["node_id"] for node in restarted_graph.json()["nodes"]}

    # Another school must not see this tenant's memory or graph.
    other, _, _ = _tenant_actor()
    other_client = _client(other, pg_db.dsn)
    other_graph = other_client.get("/api/enterprise/v1/graph/query")
    assert other_graph.status_code == 200, other_graph.text
    assert other_graph.json()["nodes"] == []
    other_summary = other_client.get("/api/enterprise/v1/memory/summary")
    assert other_summary.status_code == 200, other_summary.text
    assert other_summary.json()["total_accessible_entries"] == 0


def test_memory_routes_return_plain_503_when_store_unreachable() -> None:
    actor, _, _ = _tenant_actor()
    client = _client(actor, "postgresql://postgres:syn@127.0.0.1:1/alan_test")
    for response in (
        client.get("/api/enterprise/v1/graph/query"),
        client.post("/api/enterprise/v1/memory/search", json={"query": "attendance"}),
        client.get("/api/enterprise/v1/memory/summary"),
    ):
        assert response.status_code == 503, response.text
        body = response.json()
        assert "could not be reached" in body["message"].lower()
        assert "postgresql://" not in response.text


def _dual_approve_and_execute(
    client: TestClient,
    holder: _Holder,
    actor: ActorContext,
    approval_id: str,
) -> dict[str, Any]:
    first = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "synthetic first approval"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "PENDING_HUMAN_APPROVAL"
    holder.actor = _second_approver(actor)
    second = client.post(
        f"/api/enterprise/v1/approvals/{approval_id}/approve",
        json={"reason": "synthetic second approval"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "APPROVED"
    executed = client.post(f"/api/enterprise/v1/approvals/{approval_id}/execute")
    assert executed.status_code == 200, executed.text
    return executed.json()


def test_approved_memory_forget_erases_memory_and_graph_through_outbox() -> None:
    actor, _, _ = _tenant_actor()
    holder = _Holder(actor)
    client, knowledge, _gate_state = _gated_client(holder, None)
    entry = {
        "entry_id": "entry-forget-memory",
        "group_id": actor.group_id,
        "school_id": actor.school_id,
        "store": "organizational",
        "kind": "workflow",
        "subject": "workflow:forget-target",
        "content": "Synthetic forget target note with keyword forgetme.",
        "structured": {},
        "acl_domains": [],
        "acl_roles": ["principal", "it_admin"],
        "sensitivity": "internal",
        "provenance": {
            "source_ref": "synthetic:memory:forget-target",
            "source_type": "verified_workflow",
        },
        "confidence": 0.9,
        "source_priority": 1,
        "effective_from": NOW.isoformat(),
        "effective_to": None,
        "expires_at": None,
        "subject_ref": "staff:syn-forget-001",
        "owner_actor_id": None,
        "status": "active",
        "quarantined": False,
        "quarantine_reason": "",
        "conflict_with": [],
        "checksum": "b" * 64,
        "version": 1,
        "created_at": NOW.isoformat(),
        "is_evidence": False,
    }
    knowledge.memory.import_state(
        actor, {"entries": [entry], "receipts": [], "counter": 0}
    )
    knowledge.graph.add_node(
        actor,
        "node-forget-001",
        "Standard",
        domain="core",
        properties={"subject_ref": "staff:syn-forget-001", "code": "FORGET-1"},
        source_ref="synthetic:graph:forget",
        now=NOW,
    )
    before = client.post(
        "/api/enterprise/v1/memory/search", json={"query": "forgetme"}
    )
    assert [item["entry_id"] for item in before.json()["entries"]] == [
        "entry-forget-memory"
    ]

    staged = client.post(
        "/api/enterprise/v1/memory/forget",
        json={"subject_ref": "staff:syn-forget-001", "reason": "synthetic request"},
    )
    assert staged.status_code == 200, staged.text
    approval_id = staged.json()["approval_id"]
    assert knowledge.memory.receipts(actor) == ()

    executed = _dual_approve_and_execute(client, holder, actor, approval_id)
    result = executed["result"]
    assert result["deleted"] is True
    assert result["subject_ref"] == "staff:syn-forget-001"
    receipt = result["receipt"]
    assert receipt["deleted_counts"]["organizational"] == 1
    assert receipt["graph_nodes_removed"] == 1
    assert executed["outbox"]["status"] == "SUCCEEDED"

    after = client.post(
        "/api/enterprise/v1/memory/search", json={"query": "forgetme"}
    )
    assert after.json()["entries"] == []
    graph = client.get("/api/enterprise/v1/graph/query")
    assert graph.json()["nodes"] == []
    assert knowledge.memory.receipts(actor)[0].receipt_id == receipt["receipt_id"]


def test_approved_memory_forget_persists_deletion_across_restart(pg_db: Any) -> None:
    actor, _group_id, _school_id = _tenant_actor()
    node_id = f"node-{uuid.uuid4().hex[:8]}"
    entry_id = f"entry-{uuid.uuid4().hex[:8]}"
    subject_ref = f"staff:syn-forget-{uuid.uuid4().hex[:8]}"
    _seed_memory_graph(
        pg_db.dsn,
        actor,
        node_id=node_id,
        entry_id=entry_id,
        subject_ref=subject_ref,
    )
    holder = _Holder(actor)
    client, _knowledge, _gate_state = _gated_client(holder, pg_db.dsn)
    before = client.post(
        "/api/enterprise/v1/memory/search", json={"query": "attendance"}
    )
    assert before.status_code == 200, before.text
    assert [item["entry_id"] for item in before.json()["entries"]] == [entry_id]

    staged = client.post(
        "/api/enterprise/v1/memory/forget",
        json={"subject_ref": subject_ref, "reason": "synthetic persistence check"},
    )
    assert staged.status_code == 200, staged.text
    approval_id = staged.json()["approval_id"]
    executed = _dual_approve_and_execute(client, holder, actor, approval_id)
    assert executed["result"]["deleted"] is True
    assert executed["result"]["receipt"]["deleted_counts"]["organizational"] == 1
    assert executed["result"]["receipt"]["graph_nodes_removed"] == 1

    # Fresh app/router after restart must see the erased state, not the seed.
    restarted = _client(actor, pg_db.dsn)
    after_search = restarted.post(
        "/api/enterprise/v1/memory/search", json={"query": "attendance"}
    )
    assert after_search.status_code == 200, after_search.text
    assert after_search.json()["entries"] == []
    after_graph = restarted.get("/api/enterprise/v1/graph/query")
    assert after_graph.status_code == 200, after_graph.text
    assert node_id not in {node["node_id"] for node in after_graph.json()["nodes"]}
    with psycopg.connect(pg_db.dsn, connect_timeout=5) as conn:
        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
            cur.execute(
                "SELECT count(*) FROM ent_memory_entry WHERE entry_id = %s",
                (entry_id,),
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT count(*) FROM ent_memory_receipt WHERE subject_ref = %s",
                (subject_ref,),
            )
            assert cur.fetchone()[0] == 1
