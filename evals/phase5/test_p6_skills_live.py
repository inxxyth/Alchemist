"""Live skills routes hydrate from and persist to PostgreSQL.

Proves the P5.6 skills/library endpoints keep their registry state (drafts,
version history, usage) across a fresh router/process restart, stay tenant
scoped, and return a plain 503 refusal when persistence is unreachable.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from alan_platform.settings import ENTERPRISE_SKILLS_V1
from alan_platform.tenancy import ActorContext
from app.config import load_settings
from app.db import tenant_cursor
from app.errors import ApiError, error_payload
from app.routes_workspace import build_workspace_router
from app.seed import SEED_GROUP_ID, seed_database

REQUEST_ID = "req_p6_skills_live"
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
    group_id = f"grp-skilllive-{suffix}"
    school_id = f"sch-skilllive-{suffix}"
    actor = ActorContext(
        actor_id=f"syn-actor-skilllive-{suffix}",
        actor_type="staff",
        role_ids=roles,
        group_id=group_id,
        school_id=school_id,
        scopes=(
            f"school:{school_id}",
            "attendance",
            "grades",
            "reports",
            "comms",
        ),
        session_id=f"syn-session-skilllive-{suffix}",
    )
    return actor, group_id, school_id


def _seed_tenant(dsn: str, actor: ActorContext) -> None:
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
            cur.execute(
                "INSERT INTO ent_group (group_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (actor.group_id, "Synthetic skills live group"),
            )
            cur.execute(
                "INSERT INTO ent_school (school_id, group_id, name) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (actor.school_id, actor.group_id, "Synthetic skills live school"),
            )


def _settings(dsn: str | None) -> Any:
    env = {
        "MSOE_APP_ENV": "test",
        "MSOE_LLM_EXTERNAL": "off",
        "MSOE_FEATURE_FLAGS": ENTERPRISE_SKILLS_V1,
    }
    if dsn is not None:
        env["MSOE_DATABASE_URL"] = dsn
    return load_settings(env)


def _client(actor: ActorContext, dsn: str | None) -> TestClient:
    settings = _settings(dsn)
    router = build_workspace_router(settings, clock=lambda: NOW)
    app = FastAPI()

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, REQUEST_ID),
        )

    app.include_router(router)
    app.add_middleware(_ActorMiddleware, holder=_Holder(actor))
    return TestClient(app)


def _skill_ids(client: TestClient) -> list[str]:
    response = client.get("/api/enterprise/v1/skills")
    assert response.status_code == 200, response.text
    return sorted(
        str(item["package"]["skill_id"]) for item in response.json()["skills"]
    )


def test_skills_routes_persist_across_restart_and_stay_tenant_scoped(
    pg_db: Any,
) -> None:
    actor, _group_id, _school_id = _tenant_actor()
    _seed_tenant(pg_db.dsn, actor)
    client = _client(actor, pg_db.dsn)

    seeded_ids = _skill_ids(client)
    assert "attendance.daily_brief" in seeded_ids
    assert len(seeded_ids) >= 10

    draft = client.post(
        "/api/enterprise/v1/skills/draft",
        json={
            "name": "Synthetic durable brief",
            "description": "Synthetic draft that must survive a restart.",
            "category": "attendance",
        },
    )
    assert draft.status_code == 201, draft.text
    draft_body = draft.json()
    skill_id = draft_body["skill_id"]
    assert draft_body["status"] == "draft"
    assert draft_body["activated"] is False

    promote = client.post(
        f"/api/enterprise/v1/skills/{skill_id}/promote",
        json={"target_status": "shadow", "note": "Synthetic review note"},
    )
    assert promote.status_code == 200, promote.text
    assert promote.json()["status"] == "shadow"

    # A fresh router simulates a restart and must hydrate saved state.
    restarted = _client(actor, pg_db.dsn)
    restarted_ids = _skill_ids(restarted)
    assert skill_id in restarted_ids
    fetched = restarted.get(f"/api/enterprise/v1/skills/{skill_id}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["status"] == "shadow"
    assert fetched.json()["package"]["name"] == "Synthetic durable brief"

    with psycopg.connect(pg_db.dsn, connect_timeout=5) as conn:
        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
            cur.execute(
                "SELECT count(*) FROM ent_skill WHERE skill_id = %s AND group_id = %s "
                "AND school_id = %s",
                (skill_id, actor.group_id, actor.school_id),
            )
            assert cur.fetchone()[0] == 1
            cur.execute(
                "SELECT count(*) FROM ent_skill_registry_state WHERE skill_id = %s "
                "AND group_id = %s AND school_id = %s",
                (skill_id, actor.group_id, actor.school_id),
            )
            assert cur.fetchone()[0] == 1

    # Another school must not see this tenant's draft.
    other, _, _ = _tenant_actor()
    _seed_tenant(pg_db.dsn, other)
    other_client = _client(other, pg_db.dsn)
    assert skill_id not in _skill_ids(other_client)
    denied = other_client.get(f"/api/enterprise/v1/skills/{skill_id}")
    assert denied.status_code == 404, denied.text
    with psycopg.connect(pg_db.dsn, connect_timeout=5) as conn:
        conn.execute("SET ROLE ent_app_test")
        conn.commit()
        query = "SELECT skill_id FROM ent_skill_registry_state WHERE skill_id = %s"
        with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
            assert cur.execute(query, (skill_id,)).fetchall() == [(skill_id,)]
        with tenant_cursor(conn, other.group_id, other.school_id) as cur:
            assert cur.execute(query, (skill_id,)).fetchall() == []


def test_skill_version_history_and_rollback_survive_restart(pg_db: Any) -> None:
    actor, _group_id, _school_id = _tenant_actor()
    _seed_tenant(pg_db.dsn, actor)
    client = _client(actor, pg_db.dsn)

    created = client.post(
        "/api/enterprise/v1/skills/draft",
        json={
            "skill_id": f"studio.synthetic-{uuid.uuid4().hex[:8]}",
            "name": "Synthetic versioned skill",
            "description": "First synthetic version.",
        },
    )
    assert created.status_code == 201, created.text
    skill_id = created.json()["skill_id"]
    assert created.json()["skill"]["package"]["version"] == "0.1.0"

    updated = client.post(
        "/api/enterprise/v1/skills/draft",
        json={
            "skill_id": skill_id,
            "name": "Synthetic versioned skill",
            "description": "Second synthetic version.",
            "version": "0.2.0",
        },
    )
    assert updated.status_code == 201, updated.text
    assert updated.json()["skill"]["package"]["version"] == "0.2.0"

    restarted = _client(actor, pg_db.dsn)
    fetched = restarted.get(f"/api/enterprise/v1/skills/{skill_id}")
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["package"]["version"] == "0.2.0"
    assert [item["version"] for item in body["versions"]] == ["0.1.0", "0.2.0"]

    rolled_back = restarted.post(
        f"/api/enterprise/v1/skills/{skill_id}/rollback",
        json={"note": "Synthetic rollback"},
    )
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["skill"]["package"]["version"] == "0.1.0"

    after_restart = _client(actor, pg_db.dsn)
    final = after_restart.get(f"/api/enterprise/v1/skills/{skill_id}")
    assert final.status_code == 200, final.text
    assert final.json()["package"]["version"] == "0.1.0"
    assert final.json()["last_note"] == "Synthetic rollback"


def test_skills_routes_return_plain_503_when_store_unreachable() -> None:
    actor, _, _ = _tenant_actor()
    client = _client(actor, "postgresql://postgres:syn@127.0.0.1:1/alan_test")
    response = client.get("/api/enterprise/v1/skills")
    assert response.status_code == 503, response.text
    body = response.json()
    assert "could not be reached" in body["message"].lower()
    assert "postgresql://" not in response.text


def test_warm_routers_share_current_skill_history(pg_db: Any) -> None:
    actor, _, _ = _tenant_actor()
    _seed_tenant(pg_db.dsn, actor)
    first = _client(actor, pg_db.dsn)
    second = _client(actor, pg_db.dsn)
    _skill_ids(first)
    _skill_ids(second)
    payload = {"name": "Synthetic shared brief", "description": "A synthetic draft."}

    created = first.post("/api/enterprise/v1/skills/draft", json=payload)
    assert created.status_code == 201, created.text
    skill_id = created.json()["skill_id"]
    updated = second.post(
        "/api/enterprise/v1/skills/draft",
        json={**payload, "skill_id": skill_id, "version": "0.2.0"},
    )
    assert updated.status_code == 201, updated.text
    fetched = first.get(f"/api/enterprise/v1/skills/{skill_id}")
    assert [item["version"] for item in fetched.json()["versions"]] == ["0.1.0", "0.2.0"]

    restarted = _client(actor, pg_db.dsn)
    another = restarted.post("/api/enterprise/v1/skills/draft", json=payload)
    assert another.status_code == 201, another.text
    assert another.json()["skill_id"] != skill_id


def test_reseeding_upgrades_only_the_legacy_synthetic_skill(pg_db: Any) -> None:
    seed_database(pg_db.dsn)
    school_id = "syn-school-alpha"
    with psycopg.connect(pg_db.dsn, connect_timeout=5) as conn:
        with tenant_cursor(conn, SEED_GROUP_ID, school_id) as cur:
            cur.execute(
                "UPDATE ent_skill SET package = %s::jsonb "
                "WHERE group_id = %s AND school_id = %s "
                "AND skill_id = 'attendance_outreach' AND version = '1.0.0'",
                ('{"skill_id":"attendance_outreach","version":"1.0.0"}', SEED_GROUP_ID, school_id),
            )
    seed_database(pg_db.dsn)
    template, _, _ = _tenant_actor()
    actor = replace(
        template, group_id=SEED_GROUP_ID, school_id=school_id,
        scopes=(f"school:{school_id}",),
    )
    assert "attendance_outreach" in _skill_ids(_client(actor, pg_db.dsn))
