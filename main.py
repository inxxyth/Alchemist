"""MSOE Agentic Backend — FastAPI application.

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

Four institutional services with strict human-in-the-loop guardrails:

  1. POST /api/v1/audit/compliance            — Regulatory compliance & safeguarding
  2. POST /api/v1/curriculum/harmonize        — Multi-curriculum & MoE AI harmoniser
  3. POST /api/v1/operations/substitute-dispatch — Operational friction reducer
  4. POST /api/v1/executive/query             — Executive decision co-pilot (Graph-Grounded RAG)

Guardrails
----------
* Every mutating action is halted and returned as ``status: PENDING_HUMAN_APPROVAL``.
* Graph-grounded answers cite ``source_file`` + ``clause_number`` + Neo4j node IDs.
* Missing data produces an explicit refusal — never a hallucinated answer.

Run:
    uvicorn main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading as _threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from neo4j import GraphDatabase
from pydantic import BaseModel, Field

from llm_client import (
    DeterministicLLM,
    TASK_FAST_JSON,
    TASK_POLICY_SYNTHESIS,
    TASK_VISION_SANITY,
    classify_parent_message,
    get_llm,
    model_routing_status,
    parse_grade_scope,
)
import attendance_comms
import audit_log
import clinic_service
import curfew_guard
import grading_engine
import graph_fallback
import mail_transport
import messaging
import roi_model
import security
import substitute_ranking
from agent import AgentServices, catalogue as agent_tool_catalogue, run_agent
from agent import trace as agent_trace
from agent.policy import AgentGuardrailError
from alan import approvals as alan_approvals
from alan import campaigns as campaign_service
from alan.campaign_api import build_router as build_alan_campaign_router
from alan.connector_api import build_router as build_alan_connector_router
from alan.whatsapp_api import build_router as build_alan_whatsapp_router
from alan.teams_api import build_router as build_alan_teams_router
from alan.host_api import build_router as build_alan_host_router
from alan.memory_api import build_router as build_alan_memory_router
from alan.voice_api import build_router as build_alan_voice_router
from alan import teams as alan_teams
from alan import whatsapp as alan_whatsapp
from alan.agent_api import build_router as build_alan_agent_router
from alan.router import build_router as build_alan_chat_router
from alan.template_api import build_router as build_alan_template_router
from action_outbox import ActionOutbox
from approval_preflight import build_readiness
from integrations.host import (
    ALL_PERMISSIONS,
    HostAdapterError,
    create_adapter,
    load_host_config,
)
from residency_check import check_region as residency_check_region

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

import os

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "msoe_graph_2026")

# Wall-clock budget for the batch of LLM draft calls inside one compliance
# audit. Anything the provider has not answered by then degrades to the
# deterministic template (see llm_client design contract: the four services
# must stay online). Keeps a 50-student audit well inside a 60s HTTP timeout.
LLM_DRAFT_BUDGET_S = float(os.environ.get("MSOE_LLM_DRAFT_BUDGET_S", "20"))
LLM_DRAFT_WORKERS = int(os.environ.get("MSOE_LLM_DRAFT_WORKERS", "8"))

# In Docker use host=msoe_postgres; on Windows host use localhost
# (127.0.0.1 hangs on this machine's Postgres handshake). db_config resolves
# that alongside a managed DATABASE_URL so no module can drift.
from db_config import PG_CONFIG

app = FastAPI(
    title="MSOE Agentic Backend",
    version="1.0.0",
    description="Mock School Operating Environment — agentic institutional services",
)

_DEFAULT_GIBBON_ORIGINS = "http://127.0.0.1:8080,http://localhost:8080"
ALLOWED_ORIGINS = tuple(
    origin.strip()
    for origin in os.environ.get("MSOE_ALLOWED_ORIGINS", _DEFAULT_GIBBON_ORIGINS).split(",")
    if origin.strip()
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key",
                   "X-MSOE-Signature", "X-MSOE-CSRF"],
)

# Host configuration is manifest-driven; the adapter is the only path to
# Gibbon-specific signing, roster reads, write tables, and theme values.
HOST_CONFIG = load_host_config(os.environ.get("MSOE_HOST_MANIFEST") or None)
HOST_ADAPTER = create_adapter(HOST_CONFIG)

API_RATE_LIMIT_PER_MINUTE = int(os.environ.get("MSOE_RATE_LIMIT_PER_MINUTE", "240"))
AUTH_RATE_LIMIT_PER_MINUTE = int(os.environ.get("MSOE_AUTH_RATE_LIMIT_PER_MINUTE", "20"))


# ---------------------------------------------------------------------------
# Per-client API auth (F.6) — X-API-Key on every /api/v1/* except /health, /docs
# ---------------------------------------------------------------------------

_PUBLIC_PATHS = frozenset({
    "/", "/health", "/docs", "/redoc", "/openapi.json", "/favicon.ico",
    "/api/v1/host", "/api/v1/comms/whatsapp/webhook",
    "/api/v1/comms/whatsapp/status",
})
_AUTH_EXCHANGE_PATH = HOST_CONFIG.exchange_path
_AUTH_EXCHANGE_PATHS = frozenset({
    _AUTH_EXCHANGE_PATH,
    "/api/v1/auth/launch",
    "/api/v1/auth/gibbon",
})
_SERVICE_SESSION_PATH = "/api/v1/auth/session"
SESSION_COOKIE = "msoe_session"

# Path -> required permission for browser sessions.  Service API keys are
# trusted integrations and bypass the role matrix; browser sessions never do.
_PERMISSION_RULES: tuple[tuple[str, str], ...] = (
    # ALAN-1: the plugin shell and the chat surface need the additive `chat`
    # permission; the front-office desk is a separate least-privilege route and
    # must be matched before the broader `/api/v1/executive/` prefix.
    # Day 11/12: template management and the campaign composer are narrower
    # than the plugin shell, so their rules are matched first.
    ("/api/v1/plugin/campaigns", "campaigns.manage"),
    ("/api/v1/plugin/templates", "templates.manage"),
    ("/api/v1/plugin", "chat"),
    ("/api/v1/chat", "chat"),
    ("/api/v1/audit/compliance", "compliance"),
    ("/api/v1/audit/grade-", "compliance"),
    ("/api/v1/audit/scan-triage", "compliance"),
    ("/api/v1/audit/alef-liberator-export", "curriculum"),
    ("/api/v1/audit/log", "audit"),
    ("/api/v1/inclusion/", "compliance"),
    ("/api/v1/grading", "curriculum"),
    ("/api/v1/clinic", "clinic"),
    ("/api/v1/families/", "compliance"),
    ("/api/v1/consent/issue", "compliance"),
    ("/api/v1/comms/whatsapp/archive-group", "compliance"),
    ("/api/v1/curriculum/", "curriculum"),
    ("/api/v1/assessments/", "curriculum"),
    ("/api/v1/operations/substitute-dispatch", "substitutes"),
    ("/api/v1/executive/front-desk", "front_office"),
    ("/api/v1/executive/", "executive"),
    ("/api/v1/attendance", "approvals"),
    ("/api/v1/approvals", "approvals"),
    ("/api/v1/outbox", "approvals"),
    ("/api/v1/sinker/", "approvals"),
    ("/api/v1/graph/", "graph"),
    ("/api/v1/roi/", "dashboard"),
    ("/api/v1/sis/status", "dashboard"),
    ("/api/v1/sis/sync", "approvals"),
    ("/api/v1/agent/run", "executive"),
    ("/api/v1/agent/runs", "audit"),
    ("/api/v1/agent/tools", "dashboard"),
    # Agentic command-center reads are chat surfaces; the endpoints enforce
    # their own tenant/actor scope. Without these explicit prefixes the default
    # browser middleware would require `approvals` and reject a teacher.
    ("/api/v1/agent/home", "chat"),
    ("/api/v1/agent/goals", "chat"),
    ("/api/v1/agent/pulse", "chat"),
    ("/api/v1/agent/status", "chat"),
)
# Browser-session routes that need authentication but no extra permission.
_SESSION_EXEMPT_PATHS = frozenset({"/api/v1/me", "/api/v1/auth/logout"})


def _required_permission(path: str) -> Optional[str]:
    for prefix, permission in _PERMISSION_RULES:
        if path.startswith(prefix):
            return permission
    # Unmapped browser routes are conservative: principals/admins only.
    return None if path in _SESSION_EXEMPT_PATHS else "approvals"


def _parse_api_keys() -> dict[str, str]:
    """Parse MSOE_API_KEYS env into {school_id: secret}.

    Format: "school_id:secret,school_id2:secret2"
    The env var name is the contract — never hardcode real secrets in source.
    """
    raw = os.environ.get("MSOE_API_KEYS", "")
    keys: dict[str, str] = {}
    if raw:
        for entry in raw.split(","):
            entry = entry.strip()
            if ":" in entry:
                sid, secret = entry.split(":", 1)
                keys[sid.strip()] = secret.strip()
    return keys


API_KEYS: dict[str, str] = _parse_api_keys()


def _resolve_school_from_key(provided_key: str) -> Optional[str]:
    """Return the school_id whose secret matches, or None."""
    for sid, secret in API_KEYS.items():
        if hmac.compare_digest(provided_key, secret):
            return sid
    return None


def _auth_rejection(
    request: Request,
    status_code: int,
    detail: str,
    outcome: str,
    school_id: str = audit_log.UNAUTHENTICATED,
    actor: str = "anonymous",
) -> JSONResponse:
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=f"{request.method} {request.url.path}",
        outcome=outcome,
        actor=actor,
        school_id=school_id,
        detail={"path": request.url.path, "method": request.method},
    )
    return JSONResponse(
        status_code=status_code,
        content={"status": "ERROR", "detail": detail, "path": request.url.path},
    )


def _rate_limit_key(request: Request) -> str:
    """Scope a fixed window to the presented credential, not the client IP.

    A school sits behind one NAT, and a test run makes every browser session
    share an address too. Bucketing only by address lets one session exhaust
    the budget and makes every other session look signed out (the ALAN-1 Day 6
    Playwright flake: a 429 on ``/api/v1/chat/threads`` rendered as an empty
    conversation list). A valid API key or session token is a stronger
    identity; an unauthenticated caller still falls back to the address.
    """
    api_key = request.headers.get("x-api-key", "").strip()
    if api_key:
        return f"key:{audit_log.key_fingerprint(api_key)}"
    auth_header = request.headers.get("authorization", "")
    token = (auth_header[7:].strip()
             if auth_header.lower().startswith("bearer ") else "")
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")
    if token:
        digest = hashlib.sha256(
            token.encode("utf-8", "replace")).hexdigest()[:16]
        return f"session:{digest}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    """Authenticate every /api/v1/* route with an API key or browser session.

    * ``X-API-Key`` — trusted service/integration identity, all permissions.
    * ``Authorization: Bearer <session>`` — browser session from Gibbon SSO.
    * ``msoe_session`` HttpOnly cookie — same-origin reverse-proxy deployment.

    ``/api/v1/auth/gibbon`` is the only unauthenticated API route: it exchanges
    a single-use signed Gibbon assertion for a short-lived session.  ``/health``
    and the SPA shell stay public; the SPA itself then calls ``/me``.
    """
    path = request.url.path
    if request.method != "OPTIONS" and path.startswith("/api/v1/"):
        key = _rate_limit_key(request)
        limit = (AUTH_RATE_LIMIT_PER_MINUTE
                 if path in _AUTH_EXCHANGE_PATHS
                 else API_RATE_LIMIT_PER_MINUTE)
        if not security.rate_limiter.allow(key, limit=limit, window_s=60):
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": "60"},
                content={"status": "ERROR", "detail": "Rate limit exceeded",
                         "path": path},
            )
    if path in _PUBLIC_PATHS or not path.startswith("/api/v1/"):
        return await call_next(request)

    if request.method == "OPTIONS":
        return await call_next(request)

    if path in _AUTH_EXCHANGE_PATHS:
        return await call_next(request)

    # Parent-facing single-use consent link: the token itself is the
    # capability. Issue remains an authenticated school action.
    if path.startswith("/api/v1/consent/") and path.endswith("/sign"):
        return await call_next(request)

    provided = request.headers.get("x-api-key")

    if path == _SERVICE_SESSION_PATH:
        if not provided:
            return _auth_rejection(
                request, 401, "Missing X-API-Key header", "missing_api_key"
            )
        school = _resolve_school_from_key(provided)
        if school is None:
            return _auth_rejection(
                request, 401, "Invalid API key", "invalid_api_key",
                actor=audit_log.key_fingerprint(provided),
            )
        request.state.auth_kind = "api_key"
        request.state.school_id = school
        request.state.role = "service"
        request.state.permissions = list(ALL_PERMISSIONS)
        request.state.person_id = "service"
        return await call_next(request)

    if provided:
        school = _resolve_school_from_key(provided)
        if school is None:
            return _auth_rejection(
                request, 401, "Invalid API key", "invalid_api_key",
                actor=audit_log.key_fingerprint(provided),
            )
        request.state.auth_kind = "api_key"
        request.state.school_id = school
        request.state.role = "service"
        request.state.permissions = list(ALL_PERMISSIONS)
        request.state.person_id = "service"
        request.state.session = None

        # HMAC verification for the webhook endpoint
        if path == "/api/v1/sis/webhook" and request.method == "POST":
            signature = request.headers.get("x-msoe-signature")
            if not signature:
                return _auth_rejection(
                    request, 401, "Missing X-MSOE-Signature header",
                    "missing_webhook_signature", school_id=school,
                    actor=audit_log.key_fingerprint(provided),
                )
            body = await request.body()
            secret = API_KEYS.get(school, "")
            expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                return _auth_rejection(
                    request, 401, "Webhook signature verification failed",
                    "bad_webhook_signature", school_id=school,
                    actor=audit_log.key_fingerprint(provided),
                )
        return await call_next(request)

    auth_header = request.headers.get("authorization", "")
    token = ""
    bearer = False
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        bearer = bool(token)
    if not token:
        token = request.cookies.get(SESSION_COOKIE, "")

    if not token:
        return _auth_rejection(
            request, 401, "Missing X-API-Key or session token", "missing_session"
        )

    try:
        host_secret = HOST_ADAPTER.signing_secret()
    except HostAdapterError as exc:
        return _auth_rejection(
            request, 503, f"Host SSO is not configured: {exc}",
            "host_not_configured",
        )

    try:
        session = HOST_ADAPTER.verify_session(token)
    except HostAdapterError as exc:
        return _auth_rejection(
            request, 401, f"Invalid session: {exc}", "invalid_session"
        )

    if path == "/api/v1/sis/webhook":
        return _auth_rejection(
            request, 403, "The SIS webhook requires an X-API-Key",
            "webhook_requires_service_key",
            school_id=session.get("school_id", "default"),
            actor=str(session.get("person_id", "unknown")),
        )

    request.state.auth_kind = "session"
    request.state.auth_source = "bearer" if bearer else "cookie"
    request.state.session_token = token
    request.state.school_id = session["school_id"]
    request.state.role = session["role"]
    request.state.permissions = list(session.get("permissions", []))
    request.state.person_id = session.get("person_id", "unknown")
    request.state.session = session

    if request.method not in {"GET", "HEAD", "OPTIONS"} and not bearer:
        provided_csrf = request.headers.get("x-msoe-csrf", "")
        if not security.verify_csrf(host_secret, token, provided_csrf):
            return _auth_rejection(
                request, 403, "Missing or invalid CSRF token", "invalid_csrf",
                school_id=session["school_id"],
                actor=str(session.get("person_id", "unknown")),
            )

    required = _required_permission(path)
    if required and required not in request.state.permissions:
        return _auth_rejection(
            request, 403,
            f"Role '{session['role']}' lacks permission '{required}'",
            "forbidden_permission",
            school_id=session["school_id"],
            actor=str(session.get("person_id", "unknown")),
        )

    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Allow framing only by the configured Gibbon origins.

    Gibbon itself sends ``X-Frame-Options: SAMEORIGIN`` on its pages; that does
    not apply here.  This response is the framed app, so it sets the CSP
    allow-list and never sends its own ``X-Frame-Options``.
    """
    response = await call_next(request)
    # Manifest-listed ancestors are the default; MSOE_FRAME_ANCESTORS is the
    # operational override (a proxy domain, a second school domain).  A
    # non-listed ancestor is refused by the browser; docs/host-integration.md
    # names that path so it is a support case, not a blank frame.
    configured = os.environ.get("MSOE_FRAME_ANCESTORS", "").split()
    candidates = configured or list(HOST_CONFIG.frame_ancestors)
    if not candidates:
        candidates = ["http://127.0.0.1:8080", "http://localhost:8080"]
    origins = []
    for candidate in candidates:
        if re.fullmatch(r"https?://[A-Za-z0-9.:-]+", candidate):
            origins.append(candidate)
    if origins:
        response.headers["Content-Security-Policy"] = (
            "frame-ancestors " + " ".join(origins)
        )
    if "x-frame-options" in response.headers:
        del response.headers["x-frame-options"]
    return response

# ---------------------------------------------------------------------------
# Connection management (per-call connections; no pool starvation at mock scale)
# ---------------------------------------------------------------------------

from contextlib import contextmanager

neo4j_driver: Any = None

PG_CONNECT_TIMEOUT = 5  # seconds — fail fast instead of hanging the request
NEO4J_POOL_SIZE = 8
NEO4J_ACQUIRE_TIMEOUT = 15  # seconds


@contextmanager
def get_pg_conn():
    """Open a short-lived PostgreSQL connection; always closed in finally.

    Deliberately NOT pooled: ThreadedConnectionPool.getconn() blocks forever
    when exhausted and was the root cause of the /health hang → WinError 10048
    cascade. At mock scale (≤10 req sequential) a per-call connection is correct.
    """
    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        yield conn
    finally:
        try:
            if not conn.closed and not conn.autocommit:
                conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


@contextmanager
def get_pg_cursor():
    """Pooled connection + cursor; commit on success, rollback on error."""
    with get_pg_conn() as conn:
        cur = conn.cursor()
        try:
            yield cur, conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


CORE_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _ensure_core_schema() -> None:
    """Apply the canonical schema once to a greenfield database.

    Local compose applies ``schema.sql`` when the database is created. A
    managed host hands the app an empty database instead, so the startup
    migration would fail on ``staff`` before the app ever answered. The file is
    the same additive DDL used locally; the presence check makes it a no-op on
    every later boot. An advisory lock keeps two machines from racing the DDL.
    """
    with get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('msoe_core_schema'))")
        cur.execute("SELECT to_regclass('public.staff')")
        if cur.fetchone()[0] is not None:
            return
        cur.execute(CORE_SCHEMA_PATH.read_text(encoding="utf-8"))
        print("[startup] applied schema.sql to a greenfield database", flush=True)


def get_neo4j():
    return neo4j_driver


@contextmanager
def neo4j_session():
    """Pooled Neo4j session — always closed, never left dangling."""
    global neo4j_driver
    # Direct CLI/tests may call the agent loop without FastAPI's startup hook.
    if neo4j_driver is None:
        neo4j_driver = GraphDatabase.driver(
            NEO4J_URI,
            auth=(NEO4J_USER, NEO4J_PASSWORD),
            max_connection_pool_size=NEO4J_POOL_SIZE,
            connection_acquisition_timeout=NEO4J_ACQUIRE_TIMEOUT,
        )
    session = neo4j_driver.session()
    try:
        yield session
    finally:
        session.close()


DB_KEEPALIVE_ENV = "MSOE_DB_KEEPALIVE"
DB_KEEPALIVE_INTERVAL_S = 45.0


def _db_keepalive() -> None:
    """Hold a managed database open across long model calls.

    The demo database is stopped by an idle policy after ~5 minutes without a
    connection, which severs a run that is waiting on a 2-minute model call.
    A tiny SELECT keeps it warm. Opt-in via MSOE_DB_KEEPALIVE so a normal
    deployment keeps whatever database policy it already has.
    """
    while True:
        try:
            with get_pg_cursor() as (cur, _conn):
                cur.execute("SELECT 1")
        except Exception:
            pass
        time.sleep(DB_KEEPALIVE_INTERVAL_S)


@app.on_event("startup")
def _startup() -> None:
    global neo4j_driver
    # A managed PostgreSQL starts empty; compose bootstraps it from schema.sql.
    # Without this the ALTER below hits "relation staff does not exist" and the
    # machine crash-loops before it can serve a request.
    _ensure_core_schema()
    if os.environ.get(DB_KEEPALIVE_ENV, "").strip().lower() in {
            "1", "on", "true", "yes"}:
        _threading.Thread(
            target=_db_keepalive, name="db-keepalive", daemon=True,
        ).start()
    # FX.3 — additive staff columns (source of truth: schema.sql). Same
    # ADD COLUMN IF NOT EXISTS idiom as ApprovalStore._ensure_schema.
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
            "is_agency BOOLEAN NOT NULL DEFAULT false"
        )
        cur.execute(
            "ALTER TABLE staff ADD COLUMN IF NOT EXISTS day_rate NUMERIC(10,2)"
        )
    neo4j_driver = GraphDatabase.driver(
        NEO4J_URI,
        auth=(NEO4J_USER, NEO4J_PASSWORD),
        max_connection_pool_size=NEO4J_POOL_SIZE,
        connection_acquisition_timeout=NEO4J_ACQUIRE_TIMEOUT,
    )
    # Trace tables exist before the first demo request, so the measured
    # request path never pays for DDL.
    agent_trace.ensure_schema()
    # ALAN-1: converge the Alan schema on every boot. It is idempotent and
    # additive, and it is what guarantees the Day 2/3 columns (blocks,
    # rejection_reason, template metadata) exist on a database that was not
    # created by this image's schema.sql.
    from alan.ddl import ensure_schema as ensure_alan_schema
    ensure_alan_schema()
    # ALAN-1 Day 4 — seed the 06:30 GST brief schedule for every tenant this
    # API serves (idempotent: one row per school and workflow) and start the
    # in-process worker.  Seeding or starting must never stop the API boot.
    try:
        from alan import worker as alan_brief_worker
        for configured_school in API_KEYS:
            alan_brief_worker.ensure_schedule(configured_school)
        alan_brief_worker.start_scheduler()
    except Exception as exc:
        print(f"[startup] morning brief worker not started "
              f"({type(exc).__name__})", flush=True)
    # Brain v2.1 Phase 5 — four read-only proactive scans per school-day.
    # Same in-process worker model as the brief; a scheduling failure never
    # stops the API boot.
    try:
        from alan import proactive_worker
        for configured_school in API_KEYS:
            proactive_worker.ensure_schedules(configured_school)
        proactive_worker.start_scheduler()
    except Exception as exc:
        print(f"[startup] proactive worker not started "
              f"({type(exc).__name__})", flush=True)
    # Durable Alan goal worker. It is opt-in so existing tests and the legacy
    # chat path do not start a second consumer during boot. The same worker can
    # be run as `python -m alan.durable_worker`.
    if os.environ.get("MSOE_ALAN_DURABLE_WORKER", "off").lower() in {
        "on", "1", "true", "yes",
    }:
        try:
            from alan.durable_worker import DurableWorker
            _threading.Thread(
                target=DurableWorker(_agent_services).run_forever,
                name="alan-durable-worker",
                daemon=True,
            ).start()
        except Exception as exc:
            print(f"[startup] durable Alan worker not started "
                  f"({type(exc).__name__})", flush=True)
    if os.environ.get("MSOE_ALAN_EVENT_WORKER", "off").lower() in {
        "on", "1", "true", "yes",
    }:
        try:
            from alan.events import EventWorker
            _threading.Thread(
                target=EventWorker().run_forever,
                name="alan-event-worker",
                daemon=True,
            ).start()
        except Exception as exc:
            print(f"[startup] Alan event worker not started "
                  f"({type(exc).__name__})", flush=True)
    # Clinic tables are additive and idempotent; the UI can open an episode
    # on the first request after `make demo-fast`.
    clinic_service.ensure_schema()
    # GRADING-1: six additive tables plus the grade_submissions source
    # extension; idempotent, so the first request never pays for DDL.
    grading_engine.ensure_schema()
    # Lightweight connectivity probe (NOT verify_connectivity — that can block).
    # M4: a missing Neo4j must not stop the API — the Python/SQL graph fallback
    # takes over and /health names it. An explicit MSOE_GRAPH_BACKEND=neo4j
    # still fails loudly.
    try:
        with neo4j_session() as session:
            session.run("RETURN 1 AS ok").single()
    except Exception as exc:
        _mark_graph_backend("python", "unavailable", type(exc).__name__)
        print(f"[startup] Neo4j unavailable ({type(exc).__name__}); "
              "Python/SQL graph fallback active", flush=True)
        if graph_fallback.configured_backend() == "neo4j":
            raise


@app.on_event("shutdown")
def _shutdown() -> None:
    try:
        from alan import worker as alan_brief_worker
        alan_brief_worker.stop_scheduler()
    except Exception:
        pass
    try:
        from alan import proactive_worker
        proactive_worker.stop_scheduler()
    except Exception:
        pass
    if neo4j_driver is not None:
        neo4j_driver.close()


# ---------------------------------------------------------------------------
# LLM — OpenRouter / Nvidia Nemotron with deterministic fallback
# (see llm_client.py; MockLLM alias kept for compatibility)
# ---------------------------------------------------------------------------

MockLLM = DeterministicLLM  # alias — offline engine
llm = get_llm()  # OpenRouter when OPENROUTER_API_KEY is set


# ---------------------------------------------------------------------------
# Guardrail rule engine
# ---------------------------------------------------------------------------

_APPROVAL_DDL = """
CREATE TABLE IF NOT EXISTS approval_actions (
    action_id       VARCHAR(16)  PRIMARY KEY,
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    action          VARCHAR(64)  NOT NULL,
    category        VARCHAR(32)  NOT NULL DEFAULT 'WRITE',
    reason          TEXT         NOT NULL,
    payload         JSONB        NOT NULL DEFAULT '{}',
    status          VARCHAR(32)  NOT NULL DEFAULT 'PENDING_HUMAN_APPROVAL',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    resolved_at     TIMESTAMPTZ,
    resolution      VARCHAR(32),
    executed_result JSONB
);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS rejection_reason TEXT;
CREATE SEQUENCE IF NOT EXISTS approval_actions_seq START 1;
CREATE INDEX IF NOT EXISTS idx_approval_actions_status ON approval_actions (status);
CREATE INDEX IF NOT EXISTS idx_approval_actions_school  ON approval_actions (school_id);
"""


class ApprovalStore:
    """PostgreSQL-backed registry of actions trapped in PENDING_HUMAN_APPROVAL.

    Durable across restarts (ids are allocated from a Postgres sequence).
    Thread-safe: the compliance service stages from a thread pool — every
    public method uses its own short-lived connection so concurrent
    ``stage()`` calls cannot interleave id allocation.
    """

    def __init__(self) -> None:
        self._ensure_schema()

    @staticmethod
    def _ensure_schema() -> None:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(_APPROVAL_DDL)
            conn.commit()
        finally:
            conn.close()

    def stage(self, action: str, category: str, reason: str,
              payload: dict[str, Any]) -> str:
        """Stage a new action and return its ACT-XXXXX id."""
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT nextval('approval_actions_seq')")
                seq = cur.fetchone()[0]
                action_id = f"ACT-{seq:05d}"
                cur.execute(
                    "INSERT INTO approval_actions "
                    "(action_id, school_id, action, category, reason, payload) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (action_id,
                     str(payload.get("school_id") or "default")[:64],
                     action, category, reason,
                     json.dumps(payload, default=str)),
                )
            conn.commit()
            return action_id
        finally:
            conn.close()

    def register(self, action: str, payload: dict[str, Any], reason: str,
                 category: str = "WRITE") -> dict[str, Any]:
        """Backward-compatible wrapper around :meth:`stage` returning the record."""
        action_id = self.stage(action, category, reason, payload)
        record = self.get(action_id)
        assert record is not None
        return record

    def pending(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                if school_id:
                    cur.execute(
                        "SELECT action_id, school_id, action, category, reason, payload, "
                        "status, created_at, resolved_at, resolution, executed_result, "
                        "rejection_reason "
                        "FROM approval_actions WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "AND school_id = %s "
                        "ORDER BY created_at DESC, action_id DESC",
                        (str(school_id)[:64],),
                    )
                else:
                    cur.execute(
                        "SELECT action_id, school_id, action, category, reason, payload, "
                        "status, created_at, resolved_at, resolution, executed_result, "
                        "rejection_reason "
                        "FROM approval_actions WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "ORDER BY created_at DESC, action_id DESC"
                    )
                return [self._row_to_dict(r, cur) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_pending(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        return self.pending(school_id=school_id)

    def get(self, action_id: str) -> dict[str, Any] | None:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT action_id, school_id, action, category, reason, payload, "
                    "status, created_at, resolved_at, resolution, executed_result, "
                    "rejection_reason "
                    "FROM approval_actions WHERE action_id = %s",
                    (action_id,),
                )
                row = cur.fetchone()
                return self._row_to_dict(row, cur) if row else None
        finally:
            conn.close()

    def execute(self, action_id: str, decision: str) -> dict[str, Any]:
        """Resolve an action as APPROVED or REJECTED. Returns the updated record."""
        resolution = "APPROVED" if decision == "approve" else "REJECTED"
        return self.resolve(action_id, resolution, None)

    def resolve(self, action_id: str, resolution: str,
                executed_result: dict[str, Any] | None,
                *, rejection_reason: str | None = None) -> dict[str, Any]:
        """Resolve a pending action.

        ``rejection_reason`` is the human's own note and is written **only**
        for a rejection: an approval never carries one, and the caller has
        already PII-scrubbed it.  The resolution timestamp is set here so a
        rejected action and an executed one agree on when they left the queue.
        """
        status = "EXECUTED" if resolution == "APPROVED" else "REJECTED"
        reason = rejection_reason if status == "REJECTED" else None
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = %s, resolution = %s, "
                    "resolved_at = NOW(), executed_result = %s, "
                    "rejection_reason = %s "
                    "WHERE action_id = %s AND status = 'PENDING_HUMAN_APPROVAL'",
                    (status, resolution,
                     json.dumps(executed_result, default=str) if executed_result is not None else None,
                     reason,
                     action_id),
                )
                if cur.rowcount == 0:
                    raise KeyError(action_id)
            conn.commit()
        finally:
            conn.close()
        record = self.get(action_id)
        if record is None:
            raise KeyError(action_id)
        return record

    @staticmethod
    def _row_to_dict(row: tuple, cur: Any) -> dict[str, Any]:
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


approval_store = ApprovalStore()
action_outbox_store = ActionOutbox()


class GuardrailEngine:
    """Halts every mutating action and returns PENDING_HUMAN_APPROVAL."""

    FORBIDDEN_VERBS = {
        "update", "delete", "drop", "insert", "alter", "truncate",
        "send", "dispatch", "publish", "commit", "execute_write",
    }

    @staticmethod
    def block_write(action: str, payload: dict[str, Any],
                    reason: str = "Automatic write actions are disabled.") -> dict[str, Any]:
        record = approval_store.register(action, payload, reason)
        return {
            "status": "PENDING_HUMAN_APPROVAL",
            "action_id": record["action_id"],
            "action": action,
            "reason": reason,
            "payload": payload,
            "requires_human_approval": True,
            "approval_url": f"/api/v1/approvals/{record['action_id']}/execute",
        }

    @classmethod
    def assert_no_write(cls, label: str) -> None:
        tokens = set(re.findall(r"[a-z_]+", label.lower()))
        if tokens & cls.FORBIDDEN_VERBS:
            raise HTTPException(
                status_code=400,
                detail=f"Guardrail violation: write-action verb detected in '{label}'.",
            )


guardrail = GuardrailEngine()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def pg_risk_students(school_id: str = "default", limit: int = 500) -> list[dict[str, Any]]:
    """Fetch risk-flagged students from PostgreSQL across all three risk axes.

    FX.4 — attendance_rate is float|None: None means *no data* (zero
    attendance rows), never 100.0.  Such students join the review as their own
    risk type (DATA_GAP) so a never-synced child cannot read as perfect
    attendance.  DATA_GAP rows are ordered AFTER real risk cases so they can
    never crowd out vax/attendance/fee findings under the LIMIT.
    """
    sql = """
        WITH att AS (
            SELECT student_id,
                   COUNT(*) AS attendance_records,
                   ROUND(100.0 * SUM(CASE WHEN status IN ('present','late')
                                          THEN 1 ELSE 0 END) / COUNT(*), 2) AS attendance_rate
            FROM attendance_logs
            WHERE school_id = %s
            GROUP BY student_id
        ),
        fee AS (
            SELECT student_id, MAX(days_overdue) AS max_days_overdue
            FROM fee_ledgers
            WHERE status = 'overdue' AND school_id = %s
            GROUP BY student_id
        )
        SELECT s.student_id, s.source_student_id,
               s.emirates_id, s.first_name, s.last_name,
               s.grade_level, s.curriculum_track, s.school_name, s.emirate,
               s.parent_full_name, s.parent_email,
               s.vaccination_status, s.vaccination_expiry,
               att.attendance_rate AS attendance_rate,
               COALESCE(att.attendance_records, 0) AS attendance_records,
               COALESCE(fee.max_days_overdue, 0) AS max_days_overdue,
               (s.vaccination_status IN ('expired','missing')) AS flag_vax,
               (COALESCE(att.attendance_rate, 100.0) < 85) AS flag_att,
               (COALESCE(fee.max_days_overdue, 0) > 60) AS flag_fee,
               (att.student_id IS NULL) AS flag_data_gap
        FROM students s
        LEFT JOIN att ON att.student_id = s.student_id
        LEFT JOIN fee ON fee.student_id = s.student_id
        WHERE s.school_id = %s
          AND (s.vaccination_status IN ('expired','missing')
           OR COALESCE(att.attendance_rate, 100.0) < 85
           OR COALESCE(fee.max_days_overdue, 0) > 60
           OR att.student_id IS NULL)
        ORDER BY (att.student_id IS NULL), s.grade_level, s.last_name, s.student_id
        LIMIT %s
    """
    with get_pg_cursor() as (cur, _conn):
        cur.execute(sql, (school_id, school_id, school_id, limit))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _neo4j_policy_for_risk(risk_type: str, school_id: str = "default") -> list[dict[str, Any]]:
    """Traverse Neo4j RiskFlag → Standard → Policy for a given risk type.

    Only the **current** revision of a policy is consulted
    (``coalesce(p.status, 'active') = 'active'``), so a superseded clause can
    never govern a new decision — while remaining queryable for inspection.
    """
    cypher = """
        MATCH (rf:RiskFlag {type: $risk, school_id: $school_id})-[r:ADDRESSED_BY]->(s:Standard)-[:PART_OF]->(p:Policy)
        WHERE coalesce(p.status, 'active') = 'active'
        OPTIONAL MATCH (p)-[:GOVERNS]->(d:Department)
        RETURN s.code AS standard_code,
               s.clause_number AS clause_number,
               s.heading AS heading,
               s.text_content AS text_content,
               p.title AS policy_title,
               p.reference AS policy_reference,
               p.source_file AS source_file,
               collect(DISTINCT d.name) AS departments
    """
    with neo4j_session() as session:
        return [dict(r) for r in session.run(cypher, risk=risk_type, school_id=school_id)]


def neo4j_all_competencies(school_id: str = "default") -> list[dict[str, Any]]:
    # coalesce(..., 'default') matches the backfill migration in
    # build_knowledge_graph.backfill_school_id: :Competency nodes created
    # before school scoping carry no school_id and belong to 'default'.
    cypher = """
        MATCH (c:Competency)<-[:DEFINES]-(p:Policy)
        WHERE coalesce(c.school_id, 'default') = $school_id
          AND coalesce(p.school_id, 'default') = $school_id
          AND p.title CONTAINS 'AI Curriculum'
          AND coalesce(p.status, 'active') = 'active'
        RETURN c.code AS code, c.name AS name, c.description AS description,
               p.title AS policy_title, p.source_file AS source_file,
               p.reference AS policy_reference,
               elementId(c) AS node_id
        ORDER BY c.code
    """
    with neo4j_session() as session:
        return [dict(r) for r in session.run(cypher, school_id=school_id)]


def _neo4j_student_risk_paths(school_id: str = "default", limit: int = 100) -> list[dict[str, Any]]:
    cypher = """
        MATCH path = (s:Student)-[:HAS_RISK]->(rf:RiskFlag)-[:ADDRESSED_BY]->(std:Standard)-[:PART_OF]->(p:Policy)
        WHERE s.school_id = $school_id
          AND coalesce(p.status, 'active') = 'active'
        RETURN s.student_id AS student_id,
               s.full_name AS student_name,
               s.grade_level AS grade_level,
               s.school_name AS school_name,
               rf.type AS risk_type,
               std.clause_number AS clause_number,
               std.heading AS clause_heading,
               std.code AS standard_code,
               p.title AS policy_title,
               p.source_file AS source_file,
               p.reference AS policy_reference,
               [n IN nodes(path) | labels(n)[0] + ':' + coalesce(n.full_name, n.type, n.heading, n.title, n.name, '')] AS path_labels,
               elementId(s) AS student_node_id,
               elementId(rf) AS risk_node_id,
               elementId(std) AS standard_node_id,
               elementId(p) AS policy_node_id
        ORDER BY s.grade_level, s.full_name
        LIMIT $limit
    """
    with neo4j_session() as session:
        return [dict(r) for r in session.run(cypher, school_id=school_id, limit=limit)]


def _neo4j_query_paths_for_exec(grades: list[int], risk_type: str,
                               school_id: str = "default",
                               limit: int = 25) -> list[dict[str, Any]]:
    if grades:
        grade_filter = "WHERE s.grade_level IN $grades AND s.school_id = $school_id"
    else:
        grade_filter = "WHERE s.school_id = $school_id"
    cypher = f"""
        MATCH path = (s:Student)-[:HAS_RISK]->(rf:RiskFlag {{type: $risk}})
                      -[:ADDRESSED_BY]->(std:Standard)-[:PART_OF]->(p:Policy)
        {grade_filter}
          AND coalesce(p.status, 'active') = 'active'
        RETURN s.student_id AS student_id,
               s.full_name AS student_name,
               s.grade_level AS grade_level,
               s.school_name AS school_name,
               s.emirate AS emirate,
               rf.type AS risk_type,
               std.clause_number AS clause_number,
               std.heading AS clause_heading,
               p.title AS policy_title,
               p.source_file AS source_file,
               p.reference AS policy_reference,
               [n IN nodes(path) | labels(n)[0] + ':' + coalesce(n.full_name, n.type, n.heading, n.title, '')] AS verified_path,
               elementId(std) AS standard_node_id,
               elementId(p) AS policy_node_id
        ORDER BY s.grade_level, s.full_name
        LIMIT $limit
    """
    params: dict[str, Any] = {"risk": risk_type, "limit": limit, "school_id": school_id}
    if grades:
        params["grades"] = grades
    with neo4j_session() as session:
        return [dict(r) for r in session.run(cypher, **params)]


# ---------------------------------------------------------------------------
# Graph backend (M4) — Neo4j first, Python/SQL fallback when it is down
# ---------------------------------------------------------------------------

_GRAPH_BACKEND_STATE: dict[str, str] = {
    "backend": "neo4j",
    "neo4j": "unknown",
    "reason": "",
}
_GRAPH_BACKEND_LOCK = _threading.Lock()


def reset_graph_backend() -> None:
    """Forget the last backend observation (tests / `/health`)."""
    with _GRAPH_BACKEND_LOCK:
        _GRAPH_BACKEND_STATE.update(backend="neo4j", neo4j="unknown", reason="")


def _mark_graph_backend(backend: str, neo4j: str, reason: str = "") -> None:
    with _GRAPH_BACKEND_LOCK:
        _GRAPH_BACKEND_STATE.update(
            backend=backend, neo4j=neo4j, reason=str(reason)[:200])


def graph_backend_status() -> dict[str, str]:
    """Which graph backend last answered, and Neo4j's last observed state."""
    with _GRAPH_BACKEND_LOCK:
        return {**_GRAPH_BACKEND_STATE,
                "mode": graph_fallback.configured_backend()}


def _fallback_students(school_id: str) -> list[dict[str, Any]]:
    # LIMIT 500 mirrors pg_risk_students' default; a demo tenant is far below.
    # On a very large tenant a rare risk could fall outside this window, which
    # yields NO_EVIDENCE (a safe refusal), never a wrong path.
    return pg_risk_students(school_id=school_id, limit=500)


def neo4j_policy_for_risk(risk_type: str, school_id: str = "default") -> list[dict[str, Any]]:
    """RiskFlag → Standard → Policy, from Neo4j or the Python/SQL fallback."""
    mode = graph_fallback.configured_backend()
    if mode != "python":
        try:
            rows = _neo4j_policy_for_risk(risk_type, school_id=school_id)
            for row in rows:
                # collect(DISTINCT …) has no order contract; sort so the two
                # backends answer identically.
                row["departments"] = sorted(row.get("departments") or [])
            _mark_graph_backend("neo4j", "connected")
            return rows
        except Exception as exc:
            _mark_graph_backend("python", "unavailable", type(exc).__name__)
            if mode == "neo4j":
                raise
    else:
        _mark_graph_backend("python", "skipped")
    return graph_fallback.policy_for_risk(
        risk_type, school_id, _fallback_students(school_id))


def neo4j_student_risk_paths(school_id: str = "default", limit: int = 100) -> list[dict[str, Any]]:
    """All four-hop student paths, from Neo4j or the Python/SQL fallback."""
    mode = graph_fallback.configured_backend()
    if mode != "python":
        try:
            rows = _neo4j_student_risk_paths(school_id=school_id, limit=limit)
            _mark_graph_backend("neo4j", "connected")
            return rows
        except Exception as exc:
            _mark_graph_backend("python", "unavailable", type(exc).__name__)
            if mode == "neo4j":
                raise
    else:
        _mark_graph_backend("python", "skipped")
    return graph_fallback.student_risk_paths(
        _fallback_students(school_id), school_id, limit)


def neo4j_query_paths_for_exec(grades: list[int], risk_type: str,
                               school_id: str = "default",
                               limit: int = 25) -> list[dict[str, Any]]:
    """Graded four-hop paths, from Neo4j or the Python/SQL fallback.

    An empty Neo4j result is not an outage: a newly seeded tenant or a school
    whose graph has not been built yet has no nodes.  Falling through to the
    SQL-derived graph keeps the evidence shape identical instead of turning a
    real risk into ``NO_EVIDENCE``.
    """
    mode = graph_fallback.configured_backend()
    if mode != "python":
        try:
            rows = _neo4j_query_paths_for_exec(
                grades, risk_type, school_id=school_id, limit=limit)
            if rows:
                _mark_graph_backend("neo4j", "connected")
                return rows
            _mark_graph_backend("python", "empty",
                                "no Neo4j rows for this tenant")
        except Exception as exc:
            _mark_graph_backend("python", "unavailable", type(exc).__name__)
            if mode == "neo4j":
                raise
    else:
        _mark_graph_backend("python", "skipped")
    return graph_fallback.query_paths_for_exec(
        _fallback_students(school_id), grades, risk_type, school_id, limit)


class _GraphBackendFacade:
    """The agent-facing seam; same selection rules as the functions above."""

    def policy_for_risk(self, risk_type: str,
                        school_id: str = "default") -> list[dict[str, Any]]:
        return neo4j_policy_for_risk(risk_type, school_id=school_id)

    def student_risk_paths(self, school_id: str = "default",
                           limit: int = 100) -> list[dict[str, Any]]:
        return neo4j_student_risk_paths(school_id=school_id, limit=limit)

    def query_paths_for_exec(self, grades: list[int], risk_type: str,
                             school_id: str = "default",
                             limit: int = 25) -> list[dict[str, Any]]:
        return neo4j_query_paths_for_exec(
            grades, risk_type, school_id=school_id, limit=limit)


GRAPH_BACKEND = _GraphBackendFacade()


# ---------------------------------------------------------------------------
# Pydantic request / response models
# ---------------------------------------------------------------------------

class AgentRunRequest(BaseModel):
    goal: str = Field(..., min_length=3, max_length=2000)
    school_id: Optional[str] = Field(None, description="School identifier")


class ComplianceRequest(BaseModel):
    emirate: Optional[str] = Field(None, description="Filter by emirate (Dubai, Abu Dhabi, ...)")
    grade_level: Optional[int] = Field(None, ge=1, le=12)
    max_students: int = Field(50, ge=1, le=500)
    school_id: Optional[str] = Field("default", description="School identifier")
    engagement_id: Optional[str] = Field("default", description="Engagement identifier for ROI")


class ComplianceResponse(BaseModel):
    status: str
    generated_at: str
    summary: str
    total_students: int
    violations: list[dict[str, Any]]
    parent_notifications: list[dict[str, Any]]
    policy_citations: list[dict[str, Any]]
    risk_coverage: dict[str, Any] = {}
    roi: dict[str, Any] = {}


class RoiReportResponse(BaseModel):
    engagement_id: str
    generated_at: str
    currency: str
    totals: dict[str, Any]
    per_unit: list[dict[str, Any]]
    per_service: dict[str, Any]
    assumptions: dict[str, Any]
    method: str
    scope_note: str
    event_count: int
    note: Optional[str] = None


class HarmonizeRequest(BaseModel):
    lesson_plan: str = Field(..., min_length=20)
    subject: str = Field(..., min_length=2)
    grade_level: int = Field(..., ge=1, le=12)
    teacher_name: Optional[str] = None
    school_id: Optional[str] = Field("default", description="School identifier")
    engagement_id: Optional[str] = Field("default", description="Engagement identifier for ROI")


class HarmonizeResponse(BaseModel):
    status: str
    subject: str
    grade_level: int
    alignment_score: float
    aligned_competencies: list[dict[str, Any]]
    gaps: list[dict[str, Any]]
    enhanced_lesson_plan: str
    citations: list[dict[str, Any]]
    node_ids: list[str]
    roi: dict[str, Any] = {}


class SubstituteRequest(BaseModel):
    teacher_name: str
    leave_date: date
    subject_needed: str
    periods: int = Field(1, ge=1, le=8)
    reason: Optional[str] = None
    school_id: Optional[str] = Field("default", description="School identifier")
    engagement_id: Optional[str] = Field("default", description="Engagement identifier for ROI")


class SubstituteResponse(BaseModel):
    status: str
    leave_request: dict[str, Any]
    candidates: list[dict[str, Any]]
    recommended_substitute: Optional[dict[str, Any]]
    schedule_update: dict[str, Any]
    notification_draft: dict[str, Any]
    substitute_assignment: Optional[dict[str, Any]] = None
    roi: dict[str, Any] = {}


class ExecutiveQueryRequest(BaseModel):
    query: str = Field(..., min_length=10)
    role: str = Field("principal", description="Requesting role: principal | coo")
    school_id: Optional[str] = Field("default", description="School identifier")
    engagement_id: Optional[str] = Field("default", description="Engagement identifier for ROI")


class ExecutiveQueryResponse(BaseModel):
    status: str
    query: str
    interpreted_intents: list[str]
    answer: str
    graph_evidence: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    data_sufficiency: str
    refusal_reason: Optional[str] = None
    sql_evidence: list[dict[str, Any]] = []
    evidence_sources: list[str] = []
    roi: dict[str, Any] = {}


class ApprovalDecision(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$",
                          description="approve or reject")
    reviewer: Optional[str] = Field("principal", description="Approving role")
    note: Optional[str] = None
    force: bool = Field(False, description="Execute despite preflight blockers")


class ApprovalRestageRequest(BaseModel):
    """The human's re-stage of a rejected action.

    The note is context for the new pending row, not a decision; an empty note
    falls back to the note persisted at rejection time. No field here can
    select a tenant, a school or an executor.
    """

    reviewer: Optional[str] = Field("principal", description="Reviewing role")
    note: Optional[str] = Field(None, max_length=500)


class ApprovalExecuteResponse(BaseModel):
    status: str
    action_id: str
    action: str
    resolution: str
    executed_result: Optional[dict[str, Any]] = None
    message: str


class SISWebhookPayload(BaseModel):
    """Real-time SIS/LMS webhook (Gibbon / OpenEduCat / Canvas / OneRoster / Graph / iSAMS / PowerSchool / CSV drop)."""
    event: Optional[str] = Field(None, description="e.g. sis.student.updated")
    data: Optional[dict[str, Any]] = Field(None, description="Event object")
    dialect: Optional[str] = Field(
        None,
        description="gibbon | openeducat | canvas | oneroster-csv | oneroster-rest | graph_education | isams | powerschool | csv_drop")
    school_id: Optional[str] = Field("default", description="School identifier")


class SISBatchPayload(BaseModel):
    """Batched SIS sync (nightly export / bulk import)."""
    dialect: Optional[str] = Field(
        None,
        description="gibbon | openeducat | canvas | oneroster-csv | oneroster-rest | graph_education | isams | powerschool | csv_drop")
    students: list[dict[str, Any]] = Field(default_factory=list)
    attendance: list[dict[str, Any]] = Field(default_factory=list)
    fees: list[dict[str, Any]] = Field(default_factory=list)
    staff: list[dict[str, Any]] = Field(default_factory=list)
    # OneRoster 1.2 bulk set (orgs/users/classes/courses/enrollments/demographics)
    oneroster: Optional[dict[str, Any]] = Field(
        None, description="OneRoster bulk set when dialect is oneroster-csv/-rest")
    sync_graph: bool = Field(True, description="Mirror students/risks into Neo4j")
    school_id: Optional[str] = Field("default", description="School identifier")


class SENProfileRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: Optional[int] = None
    source_student_id: Optional[str] = None
    sen_category: str = Field(..., min_length=2)
    tier: int = Field(1, ge=1, le=3)
    iep_review_date: date
    individual_assistant_hours: float = Field(0, ge=0, le=168)
    accommodations: list[str] = Field(default_factory=list)
    attendance_exempt: bool = False
    pass_sync_status: str = "PENDING_PASS_SYNC"


class SENInterventionRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: Optional[int] = None
    source_student_id: Optional[str] = None
    staff_id: Optional[int] = None
    intervention_date: date
    domain: str = "academic"
    notes: str = Field(..., min_length=3)
    outcome_metric: Optional[str] = None


class InclusionReportRequest(BaseModel):
    school_id: Optional[str] = None
    reference_date: Optional[date] = None
    stage_pass_sync: bool = True
    intervention_lookback_days: int = Field(90, ge=7, le=365)


class WhatsAppWebhookPayload(BaseModel):
    """Inbound parent message relayed by the WhatsApp Business webhook."""
    school_id: Optional[str] = "default"
    from_phone: Optional[str] = Field(None, alias="from")
    text: str = Field(..., min_length=1)
    timestamp: Optional[str] = None
    student_id: Optional[int] = None
    message_id: Optional[str] = None
    absence_date: Optional[date] = None
    document_mime: Optional[str] = None

    model_config = {"populate_by_name": True}


class WhatsAppArchiveRequest(BaseModel):
    school_id: Optional[str] = None
    export_text: str = Field(..., min_length=1)
    group_label: Optional[str] = None


class ConsentIssueRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: Optional[int] = None
    policy_slug: str = Field(..., min_length=2)
    ttl_hours: int = Field(168, ge=1, le=24 * 30)


class ConsentSignRequest(BaseModel):
    signer_name: Optional[str] = None
    consent_given: bool = True


class FamilyEventRequest(BaseModel):
    school_id: Optional[str] = None
    family_id: Optional[str] = None
    student_id: Optional[int] = None
    source_app: str = "sis"
    priority: str = "ROUTINE_DIGEST"
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    event_key: Optional[str] = None


class FamilyDigestRequest(BaseModel):
    language: Optional[str] = None
    priority: Optional[str] = None
    include_dispatched: bool = False
    mark_dispatched: bool = True
    now_utc: Optional[datetime] = None


class FamilyDigestStageRequest(BaseModel):
    """Stage one family digest as PENDING_HUMAN_APPROVAL (never sends)."""

    channel: str = "email"
    language: Optional[str] = None
    priority: Optional[str] = None
    include_dispatched: bool = False
    now_utc: Optional[datetime] = None


class AttendanceStageRequest(BaseModel):
    """Stage attendance notices as PENDING_HUMAN_APPROVAL (never sends)."""

    school_id: Optional[str] = None
    student_ids: Optional[list[int]] = None
    grade_level: Optional[int] = None
    since: Optional[date] = None
    until: Optional[date] = None
    min_stage: str = "DAY_1_NOTICE"
    channel: str = "email"
    language: Optional[str] = None
    priority: str = "ATTENDANCE_ALERT"
    include_sen_support: bool = True
    include_lateness: bool = True
    late_threshold: Optional[int] = None
    consolidate_family: bool = False
    dry_run: bool = False
    force: bool = False
    batch_label: Optional[str] = None
    public_holidays: Optional[list[str]] = None
    now_utc: Optional[datetime] = None


class ApprovalBatchDecision(BaseModel):
    """Approve or reject every pending action in one staged attendance batch."""

    batch_id: str = Field(..., min_length=4, max_length=64)
    decision: str = Field(..., pattern="^(approve|reject)$")
    reviewer: Optional[str] = "principal"
    note: Optional[str] = None
    force: bool = False


class AttendanceCalendarRequest(BaseModel):
    """Add or remove reference calendar dates used by the attendance scanner."""

    school_id: Optional[str] = None
    action: str = Field("ADD", pattern="^(ADD|REMOVE)$")
    dates: list[date] = Field(default_factory=list)
    kind: str = "PUBLIC_HOLIDAY"
    label: Optional[str] = None


class WhatsAppStatusPayload(BaseModel):
    """Delivery receipt relayed from the WhatsApp provider webhook."""

    school_id: Optional[str] = "default"
    message_id: str = Field(..., min_length=4)
    status: str = Field(..., pattern="^(sent|delivered|read|failed)$")
    timestamp: Optional[str] = None


class GradeIntegrityRequest(BaseModel):
    school_id: Optional[str] = None
    submissions: list[dict[str, Any]] = Field(default_factory=list)
    sla_hours: int = Field(24, ge=1, le=168)
    stage_reviews: bool = True


class AlefLiberatorRequest(BaseModel):
    school_id: Optional[str] = None
    submissions: list[dict[str, Any]] = Field(default_factory=list)


class RubricStoreRequest(BaseModel):
    school_id: Optional[str] = None
    rubric_code: str = Field(..., min_length=2)
    curriculum_track: str
    subject: str
    grade_level: int = Field(..., ge=1, le=12)
    raw_scheme: dict[str, Any] = Field(default_factory=dict)
    mark_scheme: Optional[dict[str, Any]] = None
    criteria: Optional[list[dict[str, Any]]] = None
    max_marks: Optional[float] = None


class RubricEvaluateRequest(BaseModel):
    school_id: Optional[str] = None
    student_response: str = Field(..., min_length=1)
    normalized_rubric: Optional[dict[str, Any]] = None
    rubric: Optional[dict[str, Any]] = None
    criteria: Optional[list[dict[str, Any]]] = None
    curriculum_track: Optional[str] = None
    rubric_code: Optional[str] = None
    student_id: Optional[int] = None
    course_code: str = "RUBRIC"
    assessment_ref: str = "rubric-evaluation"
    language: str = "en"
    persist: bool = True


class SinkerExecuteRequest(BaseModel):
    school_id: Optional[str] = None
    action_id: str = Field(..., min_length=1)
    portal_target: str
    payload: dict[str, Any] = Field(default_factory=dict)
    html_fixture: Optional[str] = None
    html_snapshot: Optional[str] = None
    # M7.2: demo-only drift name (remove-field | rename-field | stale-value).
    # Applied server-side to an in-memory copy of the reviewed snapshot;
    # the committed fixture is never mutated.
    drift: Optional[str] = None
    # M1: retained for back-compat.  Direct execution always requires an
    # APPROVED/EXECUTED approval_actions row (see sinker_execute).
    require_approval: bool = True


# ---------------------------------------------------------------------------
# Clinic request models (post-qualification CLINIC-1)
# ---------------------------------------------------------------------------

class ClinicEpisodeOpenRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: int
    arrival_source: str = "walk_in"
    presenting_complaint: str
    complaint_detail: Optional[str] = None
    triage_level: str = "routine"
    temperature_c: Optional[float] = None
    observations: dict[str, Any] = Field(default_factory=dict)


class ClinicObservationRequest(BaseModel):
    school_id: Optional[str] = None
    kind: str = "symptom"
    code: str
    value_text: Optional[str] = None
    value_num: Optional[float] = None
    unit: Optional[str] = None


class ClinicActionRequest(BaseModel):
    school_id: Optional[str] = None
    action_code: str
    detail: dict[str, Any] = Field(default_factory=dict)
    medication_code: Optional[str] = None
    medication_name: Optional[str] = None
    dose: Optional[str] = None
    route: str = "oral"


class ClinicAttendanceRequest(BaseModel):
    school_id: Optional[str] = None
    effect: str
    minutes_present: Optional[int] = None
    attendance_date: Optional[str] = None


class ClinicNotifyRequest(BaseModel):
    school_id: Optional[str] = None
    channel: str = "email"
    language: Optional[str] = None
    priority: Optional[str] = None


class ClinicCloseRequest(BaseModel):
    school_id: Optional[str] = None
    outcome: str
    disposition_reason: Optional[str] = None
    follow_up_due: Optional[str] = None
    safeguarding_flag: bool = False


class ClinicIncompleteRequest(BaseModel):
    school_id: Optional[str] = None
    reason: str


class ClinicFollowupRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: Optional[int] = None
    episode_id: Optional[int] = None
    source: str = "manual"
    reason_code: str = "CLINIC_FOLLOW_UP"
    reason: str
    detail: dict[str, Any] = Field(default_factory=dict)
    owner: str = "wellbeing_team"
    due_date: str


class ClinicProfileRequest(BaseModel):
    school_id: Optional[str] = None
    allergies: list[dict[str, Any]] = Field(default_factory=list)
    chronic_conditions: list[dict[str, Any]] = Field(default_factory=list)
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    notes: Optional[str] = None


class ClinicConsentIssueRequest(BaseModel):
    school_id: Optional[str] = None
    medication_code: str
    ttl_hours: int = 8760


# ---------------------------------------------------------------------------
# Grading request models (post-qualification GRADING-1)
# ---------------------------------------------------------------------------

class GradingAssessmentRequest(BaseModel):
    school_id: Optional[str] = None
    title: str
    subject: str
    grade_level: int
    curriculum_track: str
    language: str = "en"
    grade_boundaries: dict[str, float] = Field(default_factory=dict)
    rubric_code: Optional[str] = None
    questions: list[dict[str, Any]] = Field(default_factory=list)
    status: str = "DRAFT"


class GradingSubmissionRequest(BaseModel):
    school_id: Optional[str] = None
    student_id: int
    external_submission_id: Optional[str] = None
    source_system: str = "manual"
    answers: list[dict[str, Any]] = Field(default_factory=list)


class GradingCsvRequest(BaseModel):
    school_id: Optional[str] = None
    csv_text: str


class GradingReviewRequest(BaseModel):
    school_id: Optional[str] = None
    answer_id: int
    decision: str
    new_score: Optional[float] = None
    reason: str = ""


class GradingPublishRequest(BaseModel):
    school_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "ERROR",
            "detail": exc.detail,
            "path": str(request.url.path),
        },
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={
            "status": "ERROR",
            "detail": f"Internal error: {exc.__class__.__name__}",
            "path": str(request.url.path),
        },
    )


# ---------------------------------------------------------------------------
# Gibbon SSO — exchange a signed assertion for a short-lived session (G3)
# ---------------------------------------------------------------------------

class LaunchRequest(BaseModel):
    # Deliberately not ``min_length``: an absent or truncated assertion must
    # reach the verifier so it can be refused with a typed code and an audit
    # row, not a generic 422 that the host cannot display.
    assertion: str = Field("", max_length=8192,
                           description="base64url(payload).base64url(HMAC-SHA256)")
    # Optional host-declared tenant. The session tenant still comes from the
    # signed assertion; a mismatch is an audited refusal, never an override.
    school_id: Optional[str] = Field(None, max_length=64)


def _cookie_secure() -> bool:
    return os.environ.get("MSOE_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}


def _session_payload(claims: dict[str, Any], response: Response, *,
                     action: str = "POST /api/v1/auth/launch"
                     ) -> dict[str, Any]:
    secret = HOST_ADAPTER.signing_secret()
    token = HOST_ADAPTER.issue_session(claims)
    session = HOST_ADAPTER.verify_session(token)
    ttl = max(0, int(session["exp"]) - int(time.time()))
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
        path="/",
    )
    # The role provenance is auditable without a PII field: no email, no name,
    # no token, only the host role string and how it was resolved.
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="session_issued",
        actor=str(session["person_id"]),
        school_id=str(session["school_id"]),
        detail={
            "role": session["role"],
            "role_source": session.get("role_source", "session"),
            "host_role": session.get("host_role", ""),
            "host": HOST_CONFIG.host_id,
        },
    )
    return {
        "status": "OK",
        "token": token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "expires_at": session["exp"],
        "csrf_token": security.csrf_token(secret, token),
        "role_source": session.get("role_source", "session"),
        "host_role": session.get("host_role", ""),
        "host": {"adapter": HOST_CONFIG.adapter,
                 "display_name": HOST_CONFIG.display_name},
        "user": {
            "person_id": session["person_id"],
            "name": session.get("name") or session["person_id"],
            "email": session.get("email"),
            "role": session["role"],
            "school_id": session["school_id"],
        },
        "permissions": session["permissions"],
    }


@app.get("/api/v1/host")
def host_config() -> dict[str, Any]:
    """Public host identity + SPA theme; never contains a secret name/value."""
    return {"status": "OK", **HOST_CONFIG.public_payload()}


def _launch_refusal(request: Request, code: str, detail: str, *,
                    school_id: str = audit_log.UNAUTHENTICATED,
                    actor: str = "unknown") -> HTTPException:
    """Audit a typed launch refusal and return the 401/403 it maps to.

    The code is stable (``UNSIGNED_ASSERTION``, ``BAD_SIGNATURE``, ...) so the
    host page and the plugin can render a sentence instead of a blank frame.
    Neither the assertion nor any claim is written to the audit row.
    """
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=f"{request.method} {request.url.path}",
        outcome="launch_refused",
        actor=actor,
        school_id=school_id,
        detail={"path": request.url.path, "code": code, "reason": detail[:200]},
    )
    status = 403 if code in {"SCHOOL_MISMATCH", "UNKNOWN_SCHOOL"} else 401
    return HTTPException(
        status_code=status,
        detail={"status": "REFUSED", "code": code, "detail": detail},
    )


@app.post(_AUTH_EXCHANGE_PATH)
@app.post("/api/v1/auth/gibbon")
def auth_launch_exchange(body: LaunchRequest, response: Response,
                         request: Request) -> dict[str, Any]:
    """Verify a single-use host assertion and issue a browser session.

    The one launch endpoint for every host.  Refusals are typed and audited:
    unsigned, bad signature, expired, replayed, malformed, a future timestamp,
    a body tenant that disagrees with the signed token, and a tenant the
    manifest does not know.  A refusal never issues a cookie.
    """
    try:
        claims = HOST_ADAPTER.verify_launch_token(body.assertion)
    except HostAdapterError as exc:
        raise _launch_refusal(
            request, getattr(exc, "code", "INVALID_ASSERTION"), str(exc)
        ) from exc
    school_id = str(claims.get("school_id") or "")
    if body.school_id is not None and str(body.school_id) != school_id:
        raise _launch_refusal(
            request, "SCHOOL_MISMATCH",
            "The signed assertion names a different school.",
            school_id=school_id or audit_log.UNAUTHENTICATED,
            actor=str(claims.get("person_id") or "unknown"),
        )
    # The tenant is the signed claim.  A body value is only ever compared, and
    # a difference is refused above; the manifest's school_id_map is connector
    # configuration, not an allow-list of runtime tenants.
    return _session_payload(claims, response, action=f"{request.method} {request.url.path}")


@app.post("/api/v1/auth/session")
def auth_service_session(request: Request, response: Response) -> dict[str, Any]:
    """Exchange a service API key for a short-lived bearer session.

    The middleware has already validated ``X-API-Key`` and set ``person_id``.
    This is for local/dev tools and same-origin deployments; it never accepts
    an existing browser session as authority.
    """
    claims = {
        "person_id": "service",
        "name": "Service integration",
        "role": "service",
        "role_source": "session",
        "school_id": request.state.school_id,
    }
    return _session_payload(claims, response, action="POST /api/v1/auth/session")


@app.post("/api/v1/auth/logout")
def auth_logout(response: Response) -> dict[str, Any]:
    """Clear the browser session cookie.  Stateless bearer tokens expire by TTL."""
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "OK"}


@app.get("/api/v1/me")
def whoami(request: Request) -> dict[str, Any]:
    kind = getattr(request.state, "auth_kind", "")
    csrf = None
    if kind == "api_key":
        session = None
        user = {
            "person_id": "service",
            "name": "Service integration",
            "email": None,
            "role": "service",
            "school_id": request.state.school_id,
        }
        permissions = list(request.state.permissions)
        expires_at = None
        role_source = "session"
        host_role = ""
    else:
        session = getattr(request.state, "session", None) or {}
        user = {
            "person_id": session.get("person_id", ""),
            "name": session.get("name") or session.get("person_id", ""),
            "email": session.get("email"),
            "role": session.get("role", ""),
            "school_id": session.get("school_id", ""),
        }
        permissions = list(getattr(request.state, "permissions", []))
        expires_at = session.get("exp")
        role_source = session.get("role_source", "session")
        host_role = session.get("host_role", "")
        token = getattr(request.state, "session_token", "")
        if token:
            csrf = security.csrf_token(HOST_ADAPTER.signing_secret(), token)
    return {
        "status": "OK",
        "authenticated": True,
        "auth_kind": kind,
        "user": user,
        # The client renders this and never derives a role itself (PLAN §11.11).
        "role_source": role_source,
        "host_role": host_role,
        "host": {"adapter": HOST_CONFIG.adapter,
                 "display_name": HOST_CONFIG.display_name},
        "permissions": permissions,
        "expires_at": expires_at,
        "csrf_token": csrf,
    }


# ---------------------------------------------------------------------------
# Service 5 — Human Approval Workflow
# ---------------------------------------------------------------------------

@app.get("/api/v1/approvals/pending")
def list_pending_approvals(request: Request,
                           action: Optional[str] = None,
                           school_id: Optional[str] = None,
                           outreach_kind: Optional[str] = None,
                           batch_id: Optional[str] = None,
                           limit: Optional[int] = None,
                           offset: int = 0) -> dict[str, Any]:
    guardrail.assert_no_write("list_pending_approvals")
    caller_school = _reject_cross_school(request, school_id,
                                         "GET /api/v1/approvals/pending")
    items = approval_store.list_pending(school_id=caller_school)
    if action:
        items = [item for item in items if item.get("action") == action]
    if outreach_kind:
        wanted = str(outreach_kind).strip().upper()
        items = [
            item for item in items
            if str((item.get("payload") or {}).get("outreach_kind") or "").upper()
            == wanted
        ]
    if batch_id:
        items = [
            item for item in items
            if str((item.get("payload") or {}).get("batch_id") or "")
            == str(batch_id)
        ]
    total = len(items)
    start = max(0, int(offset))
    if limit is None:
        page = items[start:]
    else:
        page = items[start:start + max(1, min(int(limit), 2000))]
    return {
        "status": "OK",
        "count": total,
        "returned": len(page),
        "offset": start,
        "pending_actions": page,
    }


def _approval_basis(record: dict[str, Any]) -> dict[str, Any]:
    """Explain why an action was drafted and what evidence it rests on."""
    payload = record.get("payload") or {}
    staged = payload.get("basis")
    if isinstance(staged, dict) and staged:
        return dict(staged)
    basis: dict[str, Any] = {}
    if payload.get("risk_type"):
        basis = {
            "source": "Compliance audit — student risk detection",
            "risk_type": payload.get("risk_type"),
            "student_id": payload.get("student_id"),
            "student_name": payload.get("student_name"),
            "grade_level": payload.get("grade_level"),
        }
    elif payload.get("teacher_name"):
        basis = {
            "source": "Operations — substitute dispatch",
            "teacher_name": payload.get("teacher_name"),
            "leave_date": payload.get("leave_date"),
            "subject_needed": payload.get("subject_needed"),
            "periods": payload.get("periods"),
        }
    return basis


@app.get("/api/v1/approvals/rejected")
def list_rejected_approvals(request: Request, limit: int = 10) -> dict[str, Any]:
    """Recently rejected actions with the human's reason and memory chip.

    Declared before ``/api/v1/approvals/{action_id}`` so the literal path wins
    over the parameterised one.
    """
    guardrail.assert_no_write("list_rejected_approvals")
    caller_school = _caller_school(request)
    items = alan_approvals.rejected_actions(caller_school, limit)
    return {
        "status": "OK",
        "school_id": caller_school,
        "count": len(items),
        "rejected_actions": items,
    }


@app.get("/api/v1/approvals/reconciliation")
def approval_reconciliation(request: Request) -> dict[str, Any]:
    """Report approval/outbox disagreements. Never repairs one.

    Declared before ``/api/v1/approvals/{action_id}`` so the literal path wins
    over the parameterised one.
    """
    guardrail.assert_no_write("approval_reconciliation")
    caller_school = _caller_school(request)
    report = alan_approvals.reconcile(caller_school)
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action="approvals.reconciliation",
        outcome="OK" if report["mismatch_count"] == 0 else "MISMATCH",
        actor=str(getattr(request.state, "person_id", "") or "").strip()
              or caller_school,
        school_id=caller_school,
        detail={"mismatch_count": report["mismatch_count"],
                "by_kind": report["by_kind"], "repaired": False},
    )
    return report


@app.get("/api/v1/approvals/{action_id}")
def approval_detail(action_id: str, request: Request) -> dict[str, Any]:
    """Full approval context plus read-only host readiness checks."""
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    _reject_cross_school(request, record.get("school_id"),
                         f"GET /api/v1/approvals/{action_id}")
    # Defined before the grading re-check below: it reads both. Referencing
    # them later raised NameError on every PUBLISH_GRADING_RESULT detail.
    payload = record.get("payload") or {}
    action_school = (record.get("school_id") or _caller_school(request)
                     or "default")
    # GRADING-1: a hard, non-forgeable re-check at approval time. The
    # submission must still exist, belong to the approval's school and be
    # PENDING_APPROVAL (or already published for replay).
    if record["action"] == grading_engine.PUBLISH_ACTION:
        publish_submission = grading_engine.get_submission(
            action_school,
            int(payload.get("grading_submission_id") or 0),
        )
        if publish_submission is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "GRADING_PUBLISH_REFUSED",
                        "message": "Grading submission is missing or belongs to another school."},
            )
        if str(publish_submission.get("status")) not in {
                "PENDING_APPROVAL", "PUBLISHED"}:
            raise HTTPException(
                status_code=409,
                detail={"code": "GRADING_PUBLISH_REFUSED",
                        "message": (f"Grading submission status is "
                                    f"{publish_submission.get('status')}; "
                                    "publish can only execute from PENDING_APPROVAL.")},
            )

    readiness = build_readiness(record, HOST_ADAPTER, action_outbox_store)
    recipient = readiness.get("context", {}).get("recipient")
    if not recipient and (payload.get("to") or payload.get("recipient")):
        recipient = {
            "name": payload.get("parent_full_name") or payload.get("recipient_name"),
            "emails": [payload.get("to")] if payload.get("to") else [],
        }
    return {
        **record,
        "basis": _approval_basis(record),
        "readiness": readiness,
        "write_target": readiness.get("write_target"),
        "recipient": recipient,
        # M1: read-only "why it was rejected" — the persisted note plus the
        # workflow memory chip that carries it. Absent unless status=REJECTED.
        "rejection": alan_approvals.rejection_block(record),
    }


def _enrich_notification_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Backfill the Gibbon person id for pending actions staged before G4."""
    enriched = dict(payload)
    if not enriched.get("student_person_id") and enriched.get("student_id"):
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT source_student_id FROM students WHERE student_id=%s",
                (enriched["student_id"],),
            )
            row = cur.fetchone()
        if row and row[0]:
            source = str(row[0]).strip()
            if source.isdigit():
                enriched["student_person_id"] = source
    return enriched


_CLINIC_LOCAL_TARGETS = {
    "CLINIC_ADMINISTER_MEDICATION": "clinicMedication",
    "APPLY_CLINIC_ATTENDANCE_EFFECT": "clinicAttendance",
}


def _dispatch_clinic_local(record: dict[str, Any],
                           action_id: str) -> dict[str, Any]:
    """Apply an approved clinic consequence locally, replay-safely."""
    action = str(record.get("action") or "")
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id") or
                             (record.get("payload") or {}).get("school_id") or "default"}
    target = _CLINIC_LOCAL_TARGETS[action]
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    try:
        if action == "CLINIC_ADMINISTER_MEDICATION":
            result = clinic_service.apply_medication_administration(
                payload, action_id)
        else:
            result = clinic_service.apply_attendance_effect(payload, action_id)
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    return {**result, "failed": False, "simulated": False,
            "outbox_id": succeeded["id"]}


def _dispatch_grading_local(record: dict[str, Any],
                            action_id: str) -> dict[str, Any]:
    """Apply an approved grade publish locally, replay-safely."""
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id") or
                             (record.get("payload") or {}).get("school_id") or "default"}
    target = "gradingPublish"
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    try:
        result = grading_engine.apply_publish(payload, action_id)
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    return {**result, "failed": False, "simulated": False,
            "outbox_id": succeeded["id"]}


_AUDIT_RESULT_KEYS = (
    "outbox_id", "failed", "simulated", "idempotent", "message_id",
    "channel", "provider", "table", "truncated", "dispatched_count",
    "outreach_marked", "target",
    # ALAN-1 Day 12 — campaign summary. Counts and keys only, never a recipient.
    "sent", "failed_count", "idempotent_sends", "recipient_count",
    "campaign_key", "deferred", "release_at_utc",
)


def _audit_result(result: Any) -> dict[str, Any]:
    """Whitelist side-effect result fields before writing to ``audit_log``.

    Provider responses can echo the recipient address and the message body.
    Audit rows carry identifiers and outcomes, never provider payloads or PII.
    """
    if not isinstance(result, dict):
        return {}
    return {key: result.get(key) for key in _AUDIT_RESULT_KEYS if key in result}


def _dispatch_family_digest(record: dict[str, Any],
                            action_id: str) -> dict[str, Any]:
    """Send one approved family digest on its chosen channel, replay-safely.

    Email reuses the host adapter's ``write_message`` (Gibbon messenger draft +
    SMTP, or the synthetic host). WhatsApp goes through the Cloud API transport
    in :mod:`messaging` and refuses unless credentials are configured. Source
    notifications flip to dispatched only after a successful send.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    channel = family_inbox._norm_channel(payload.get("channel"))
    target = ("whatsappCloud" if channel == "whatsapp"
              else mail_transport.target(HOST_ADAPTER))
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    try:
        if channel == "whatsapp":
            result = messaging.deliver_whatsapp(
                payload, approval_id=action_id)
        else:
            result = mail_transport.deliver(
                payload, approval_id=action_id, host_adapter=HOST_ADAPTER,
                enrich=_enrich_notification_payload)
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    try:
        dispatched = family_inbox.mark_digest_dispatched(payload)
        mark_error = None
    except Exception as exc:  # pragma: no cover - defensive
        # The message already left; never turn a bookkeeping failure into a
        # retry that could send it twice.
        dispatched, mark_error = 0, f"{type(exc).__name__}: {exc}"
    outcome = {**result, "failed": False, "simulated": False,
               "outbox_id": succeeded["id"], "dispatched_count": dispatched}
    if mark_error:
        outcome["dispatch_mark_error"] = mark_error
    return outcome


def _dispatch_attendance_notice(record: dict[str, Any],
                                action_id: str) -> dict[str, Any]:
    """Send one approved attendance notice on its chosen channel.

    Email reuses the host adapter. WhatsApp uses the Cloud API transport in
    :mod:`messaging` and refuses unless credentials are configured. The ledger
    flips to SENT only after the transport succeeds.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    channel = attendance_comms._norm_channel(payload.get("channel"))
    target = ("whatsappCloud" if channel == "whatsapp"
              else mail_transport.target(HOST_ADAPTER))
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    try:
        if channel == "whatsapp":
            result = messaging.deliver_whatsapp(
                payload, approval_id=action_id)
        else:
            result = mail_transport.deliver(
                payload, approval_id=action_id, host_adapter=HOST_ADAPTER,
                enrich=_enrich_notification_payload)
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        try:
            attendance_comms.mark_outreach_failed(
                payload, f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    try:
        sent_marked = attendance_comms.mark_outreach_sent(
            payload, action_id, int(succeeded["id"]),
            provider_message_id=str(result.get("message_id") or "") or None)
        mark_error = None
    except Exception as exc:  # pragma: no cover - defensive
        # The message already left. Never turn a bookkeeping failure into a
        # retry that could send it twice.
        sent_marked, mark_error = 0, f"{type(exc).__name__}: {exc}"
    outcome = {**result, "failed": False, "simulated": False,
               "outbox_id": succeeded["id"], "outreach_marked": sent_marked}
    if mark_error:
        outcome["outreach_mark_error"] = mark_error
    return outcome


def _dispatch_campaign(record: dict[str, Any],
                       action_id: str) -> dict[str, Any]:
    """Send one approved circular, one outbox row per recipient.

    Each recipient has its own idempotency key, so a retry re-sends only the
    rows that did not succeed.  No BCC: every payload carries exactly one
    address.  The result carries counts and keys, never a recipient address.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    recipients = list(payload.get("recipients") or [])
    campaign_key = str(payload.get("campaign_key") or action_id)
    priority = str(payload.get("priority") or "ROUTINE")
    curfew = curfew_guard.evaluate_curfew_window(priority=priority)
    if not curfew.get("allowed_now"):
        return {
            "executed": False,
            "failed": True,
            "deferred": True,
            "simulated": False,
            "target": "email",
            "sent": 0,
            "failed_count": 0,
            "idempotent_sends": 0,
            "recipient_count": len(recipients),
            "campaign_key": campaign_key,
            "release_at_utc": curfew.get("release_at_utc"),
            "error": "CURFEW_ACTIVE",
        }
    target = mail_transport.target(HOST_ADAPTER, "SEND_PARENT_NOTIFICATION")
    sent = failed = idempotent = 0
    outbox_ids: list[int] = []
    for recipient in recipients:
        to = str(recipient.get("to") or "").strip()
        if not to:
            failed += 1
            continue
        # The key is the recipient *record* (family / student / teacher), not
        # the address: two families that share a mailbox are still two
        # per-family messages, and the preview count matches the send count.
        identity = (recipient.get("family_id")
                    or ",".join(str(item) for item in
                                (recipient.get("student_ids") or []))
                    or to)
        recipient_key = hashlib.sha256(
            f"{campaign_key}:{recipient.get('routing') or 'email'}:{identity}"
            .encode("utf-8")).hexdigest()[:16]
        outbox_key = f"campaign:{campaign_key}:{recipient_key}"
        recipient_payload = {
            "school_id": payload["school_id"],
            "channel": "email",
            "to": to,
            "subject": payload.get("subject") or "",
            "body": payload.get("body") or "",
            "language": recipient.get("language") or "en",
            "campaign_key": campaign_key,
            "family_id": recipient.get("family_id"),
            "student_ids": recipient.get("student_ids") or [],
            "priority": priority,
            "basis": {
                "source": "campaign circular",
                "campaign_key": campaign_key,
                "routing": recipient.get("routing"),
            },
        }
        outbox_row = action_outbox_store.start(
            action_id, target, recipient_payload,
            idempotency_key=outbox_key)
        outbox_ids.append(int(outbox_row["id"]))
        if outbox_row["status"] == "SUCCEEDED":
            idempotent += 1
            continue
        try:
            result = mail_transport.deliver(
                recipient_payload,
                approval_id=f"{action_id}:{recipient_key}",
                host_adapter=HOST_ADAPTER)
        except Exception as exc:
            action_outbox_store.fail(
                outbox_row["id"], f"{type(exc).__name__}: {exc}")
            failed += 1
            continue
        action_outbox_store.succeed(outbox_row["id"], result)
        sent += 1
    return {
        "executed": True,
        "failed": failed > 0,
        "simulated": False,
        "target": target,
        "sent": sent,
        "failed_count": failed,
        "idempotent_sends": idempotent,
        "recipient_count": len(recipients),
        "campaign_key": campaign_key,
        "outbox_ids": outbox_ids,
    }


def _dispatch_teams_message(record: dict[str, Any],
                           action_id: str) -> dict[str, Any]:
    """Send one approved Teams message, replay-safely.

    The transport is :func:`alan.teams.deliver_message`; it refuses without an
    approval id and refuses when the staging person's account is no longer
    active. One outbox row per approval.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    target = "teamsGraph"
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    try:
        result = alan_teams.deliver_message(payload, approval_id=action_id)
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    return {**result, "failed": False, "simulated": False,
            "outbox_id": succeeded["id"]}


def _dispatch_side_effect(record: dict[str, Any],
                          action_id: str) -> dict[str, Any]:
    """Execute the approved side effect through the configured host adapter.

    A SUCCEEDED outbox row is replay-safe: its stored result is returned and
    no adapter call is made.  Adapter failures mark the row FAILED and are
    returned to the caller rather than swallowed.
    """
    action = record["action"]
    payload = record.get("payload") or {}
    if (action == "SEND_PARENT_NOTIFICATION"
            and str(payload.get("outreach_kind") or "")
            == attendance_comms.OUTREACH_KIND):
        return _dispatch_attendance_notice(record, action_id)
    if action == grading_engine.PUBLISH_ACTION:
        return _dispatch_grading_local(record, action_id)
    if action == "SEND_FAMILY_DIGEST":
        return _dispatch_family_digest(record, action_id)
    if action == campaign_service.CAMPAIGN_ACTION:
        return _dispatch_campaign(record, action_id)
    if action == alan_teams.TEAMS_ACTION:
        return _dispatch_teams_message(record, action_id)
    if action in _CLINIC_LOCAL_TARGETS:
        return _dispatch_clinic_local(record, action_id)
    if action in {"SYNC_SEN_TO_ESIS_PASS", "UPDATE_ATTENDANCE_EXCUSED",
                  "SYNC_VERIFIED_GRADES"}:
        return _dispatch_dom_sinker(record, action_id)
    target = HOST_ADAPTER.target(action)
    if action == "SEND_PARENT_NOTIFICATION" and target is not None:
        # One email path for the whole platform: host adapter or Composio
        # Gmail, selected once by MSOE_EMAIL_TRANSPORT.
        target = mail_transport.target(HOST_ADAPTER)
    if target is None:
        return {"simulated": True,
                "note": f"No external writeback registered for {action}; logged only."}

    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}

    try:
        if action == "CREATE_LEAVE_REQUEST":
            result = HOST_ADAPTER.write_leave(
                payload, idempotency_key=action_id
            )
        elif action == "ASSIGN_SUBSTITUTE":
            result = HOST_ADAPTER.write_coverage(
                payload, idempotency_key=action_id
            )
        elif action == "SEND_PARENT_NOTIFICATION":
            result = mail_transport.deliver(
                payload, approval_id=action_id, host_adapter=HOST_ADAPTER,
                enrich=_enrich_notification_payload)
        elif action == "SEND_FAMILY_DIGEST":
            # Handled by _dispatch_family_digest before host target routing.
            raise RuntimeError("SEND_FAMILY_DIGEST must not reach the host path")
        else:  # pragma: no cover - target map and branches stay in lockstep
            raise RuntimeError(f"unhandled writeback action {action}")
    except Exception as exc:
        outbox_row = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}"
        )
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": outbox_row["id"],
            "error": str(exc),
            "attempts": outbox_row["attempts"],
        }

    outbox_row = action_outbox_store.succeed(outbox_row["id"], result)
    return {**result, "failed": False, "simulated": False,
            "outbox_id": outbox_row["id"]}


@app.post("/api/v1/approvals/{action_id}/execute",
          response_model=ApprovalExecuteResponse)
def execute_approval(action_id: str, body: ApprovalDecision,
                     request: Request) -> ApprovalExecuteResponse:
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    if record["status"] != "PENDING_HUMAN_APPROVAL":
        if record["status"] == "EXECUTED" and body.decision == "approve":
            stored = record.get("executed_result") or {}
            return ApprovalExecuteResponse(
                status="EXECUTED",
                action_id=action_id,
                action=record["action"],
                resolution="APPROVED",
                executed_result={**stored, "idempotent": True},
                message=(f"Action {action_id} was already executed; "
                         "stored outbox result returned."),
            )
        raise HTTPException(
            status_code=409,
            detail=f"Action '{action_id}' already resolved as {record['status']}",
        )

    caller_school = _reject_cross_school(
        request, record.get("school_id"),
        f"POST /api/v1/approvals/{action_id}/execute",
    )
    action_school = record.get("school_id") or caller_school or "default"
    # M1: the audit actor is the authenticated principal, never the
    # caller-supplied body.reviewer.  body.reviewer is retained in the
    # audit detail only.
    actor = str(getattr(request.state, "person_id", "") or "").strip() or caller_school

    if body.decision == "reject":
        # M1: the human's own words are the record. The note is scrubbed
        # before it touches the column, the memory chip or the audit row, and
        # it is only ever accepted from this authenticated request — never
        # from an unauthenticated caller and never from the client role.
        note = alan_approvals.scrub_note(
            body.note, school_id=action_school, actor=actor)
        resolved = approval_store.resolve(
            action_id, "REJECTED", None, rejection_reason=note)
        clinic_service.on_approval_resolved(action_id, "REJECTED", None)
        grading_engine.on_approval_resolved(action_id, "REJECTED", None)
        if str((record.get("payload") or {}).get("outreach_kind") or "") \
                == attendance_comms.OUTREACH_KIND:
            try:
                attendance_comms.mark_outreach_rejected(record.get("payload") or {})
            except Exception:
                pass
        # A workflow-scope memory chip so a later operator sees why it was
        # rejected without reading an audit blob. Data only: no student fact,
        # contact, grade or clinic detail is copied out of the payload.
        alan_approvals.store_rejection_chip(
            school_id=action_school,
            actor=actor,
            action=str(record["action"]),
            action_id=action_id,
            note=note,
            rejected_at=resolved.get("resolved_at").isoformat()
                          if isinstance(resolved.get("resolved_at"), datetime)
                          else None,
        )
        restage_path = f"/api/v1/approvals/{action_id}/restage"
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=record["action"],
            outcome="REJECTED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id, "decision": "reject",
                    "reviewer": body.reviewer, "api_school_id": caller_school,
                    "note": note, "reason_persisted": True,
                    "memory_scope": alan_approvals.MEMORY_SCOPE,
                    "restage_path": restage_path},
        )
        try:
            from alan import events as alan_events
            alan_events.emit_event(
                school_id=str(action_school)[:64],
                source="approvals",
                event_type="approval.decided",
                external_id=f"approval:{action_id}:REJECTED",
                payload={
                    "action_id": str(action_id)[:64],
                    "action": str(record["action"])[:64],
                    "decision": "REJECTED",
                },
            )
        except Exception:
            pass
        return ApprovalExecuteResponse(
            status="REJECTED",
            action_id=action_id,
            action=record["action"],
            resolution="REJECTED",
            executed_result={"logged": True, "reviewer": body.reviewer,
                             "note": note, "restage_path": restage_path},
            message=f"Action {action_id} rejected and logged. No write performed.",
        )

    payload = record.get("payload") or {}
    # Clinic medication safety is a hard gate: force cannot bypass it, and
    # consent is re-checked at approval time (it may have expired since
    # staging). This runs before the generic readiness block.
    if record["action"] == "CLINIC_ADMINISTER_MEDICATION":
        safety = clinic_service.check_medication_safety(
            action_school,
            int(payload.get("student_id") or 0),
            str(payload.get("medication_code") or ""),
        )
        if not safety.get("allowed"):
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": safety.get("refusal_code")},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "CLINIC_MEDICATION_REFUSED",
                    "refusal_code": safety.get("refusal_code"),
                    "message": safety.get("reason"),
                    "evidence": safety.get("evidence", []),
                },
            )

    # ALAN-1 Day 15: a WhatsApp notice staged by Alan carries the consent slug
    # it was staged under.  Consent is re-checked at approval time (it may have
    # been revoked or expired since) and `force` cannot bypass it — the same
    # shape as the clinic medication gate above.
    consent_slug = str(payload.get("consent_policy_slug") or "").strip()
    if (record["action"] == "SEND_PARENT_NOTIFICATION" and consent_slug
            and str(payload.get("channel") or "").lower() == "whatsapp"):
        consent = alan_whatsapp.consent_state(
            action_school, payload.get("student_id"))
        if not consent.get("granted"):
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": "WHATSAPP_CONSENT_MISSING",
                        "consent_policy_slug": consent_slug,
                        "force": bool(body.force)},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "WHATSAPP_CONSENT_REQUIRED",
                    "refusal_code": "CONSENT_MISSING",
                    "message": (
                        "No active WhatsApp consent record for this student. "
                        "Nothing was sent; reconnect consent before retrying."
                    ),
                    "consent_policy_slug": consent_slug,
                },
            )
    # Day 22: the curfew is a hard execution gate for every parent message that
    # declares a priority, not only the WhatsApp path. `force` is a retry
    # override, never a curfew override; only URGENT_COMPLIANCE may pass the
    # 20:00-07:00 GST window, and that bypass is audited. Legacy rows with no
    # priority keep their pre-existing behaviour.
    if record["action"] in {
        "SEND_PARENT_NOTIFICATION", "SEND_FAMILY_DIGEST", "SEND_CAMPAIGN",
    }:
        priority = str(payload.get("priority") or "").strip().upper()
        if priority:
            window = curfew_guard.evaluate_curfew_window(priority=priority)
            if not window.get("allowed_now"):
                audit_log.record(
                    audit_log.EVENT_APPROVAL,
                    action=record["action"],
                    outcome="BLOCKED",
                    actor=actor,
                    school_id=action_school,
                    detail={"action_id": action_id, "decision": "approve",
                            "reviewer": body.reviewer,
                            "api_school_id": caller_school,
                            "refusal_code": "CURFEW_ACTIVE",
                            "release_at_utc": window.get("release_at_utc"),
                            "force": bool(body.force)},
                )
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "CURFEW_ACTIVE",
                        "refusal_code": "CURFEW_ACTIVE",
                        "message": (
                            "Routine parent message held until "
                            f"{(window.get('release_at_gst') or '07:00')[:16]} GST."
                        ),
                        "release_at_utc": window.get("release_at_utc"),
                    },
                )
            if window.get("bypassed_curfew"):
                audit_log.record(
                    audit_log.EVENT_APPROVAL,
                    action=record["action"],
                    outcome="CURFEW_BYPASSED",
                    actor=actor,
                    school_id=action_school,
                    detail={"action_id": action_id,
                            "priority": window.get("priority"),
                            "reason": window.get("reason"),
                            "local_time_gst": window.get("local_time_gst"),
                            "force": bool(body.force)},
                )

    # ALAN-1 Day 16: a Teams message is sent from the staging person's own
    # account.  If that account is missing or revoked the write cannot happen,
    # and `force` is a retry override, not a consent override.
    if record["action"] == alan_teams.TEAMS_ACTION:
        teams_account = alan_teams.account(
            action_school, payload.get("person_id"))
        if not teams_account or teams_account.get("status") != "ACTIVE":
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": "TEAMS_CONSENT_MISSING",
                        "force": bool(body.force)},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "TEAMS_CONSENT_REQUIRED",
                    "refusal_code": "TEAMS_CONSENT_MISSING",
                    "message": (
                        "The staging person's Microsoft Teams account is not "
                        "active. Nothing was sent; reconnect before retrying."
                    ),
                },
            )

    readiness = build_readiness(record, HOST_ADAPTER, action_outbox_store)
    if not readiness["ready"] and not body.force:
        blocker_codes = [c["code"] for c in readiness["blockers"]]
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=record["action"],
            outcome="BLOCKED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id, "decision": "approve",
                    "reviewer": body.reviewer, "api_school_id": caller_school,
                    "blockers": blocker_codes, "readiness": readiness},
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": "APPROVAL_BLOCKED",
                "message": (
                    f"Action {action_id} was not executed: "
                    + "; ".join(c["detail"] for c in readiness["blockers"])
                ),
                "readiness": readiness,
            },
        )

    result = _dispatch_side_effect(record, action_id)
    if body.force:
        result["forced"] = True
    resolved = approval_store.resolve(action_id, "APPROVED", result)
    clinic_service.on_approval_resolved(action_id, "APPROVED", result)
    grading_engine.on_approval_resolved(action_id, "APPROVED", result)
    side_effect_outcome = (
        "FAILED" if result.get("failed")
        else ("SIMULATED" if result.get("simulated") else "EXECUTED")
    )
    # K.5: the approval decision and the side effect it authorised are two
    # distinct facts — both land in the audit log.
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action=record["action"],
        outcome="APPROVED",
        actor=actor,
        school_id=action_school,
        detail={"action_id": action_id, "decision": "approve",
                "reviewer": body.reviewer, "api_school_id": caller_school,
                "note": body.note},
    )
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=record["action"],
        outcome=side_effect_outcome,
        actor=actor,
        school_id=action_school,
        detail={"action_id": action_id, "result": _audit_result(result)},
    )
    try:
        from alan import events as alan_events
        alan_events.emit_event(
            school_id=str(action_school)[:64],
            source="approvals",
            event_type="approval.decided",
            external_id=f"approval:{action_id}:APPROVED",
            payload={
                "action_id": str(action_id)[:64],
                "action": str(record["action"])[:64],
                "decision": "APPROVED",
                "side_effect": side_effect_outcome,
            },
        )
    except Exception:
        pass
    if result.get("failed"):
        message = (f"Action {action_id} approved by {body.reviewer}, but the "
                   f"write failed; see outbox #{result.get('outbox_id')}.")
    else:
        message = f"Action {action_id} approved by {body.reviewer}. Write executed."
    return ApprovalExecuteResponse(
        status="EXECUTED",
        action_id=action_id,
        action=record["action"],
        resolution="APPROVED",
        executed_result=result,
        message=message,
    )


@app.post("/api/v1/approvals/{action_id}/restage")
def restage_approval(action_id: str, body: ApprovalRestageRequest,
                     request: Request) -> dict[str, Any]:
    """Stage a rejected action again, on a human click.

    The only effect is one new ``PENDING_HUMAN_APPROVAL`` row carrying the
    human's reason as context. Nothing executes, sends, submits or approves.
    A second click returns the pending row it already created.
    """
    started = time.monotonic()
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    caller_school = _reject_cross_school(
        request, record.get("school_id"),
        f"POST /api/v1/approvals/{action_id}/restage",
    )
    action_school = record.get("school_id") or caller_school or "default"

    # The middleware already gates /api/v1/approvals on the `approvals`
    # permission for a browser session. This is the explicit refusal the UI
    # contract promises, and it also covers a future route move.
    permissions = list(getattr(request.state, "permissions", []) or [])
    actor = str(getattr(request.state, "person_id", "") or "").strip() or caller_school
    if "approvals" not in permissions:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="approvals.restage",
            outcome="DENIED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id, "reason": "missing approvals permission"},
        )
        raise HTTPException(
            status_code=403,
            detail={"code": "RESTAGE_FORBIDDEN",
                    "message": "Re-staging an approval requires the approvals permission."},
        )

    if str(record.get("status")) != "REJECTED":
        raise HTTPException(
            status_code=409,
            detail={"code": "RESTAGE_NOT_REJECTED",
                    "message": (f"Action '{action_id}' is {record.get('status')}; "
                                "only a rejected action can be re-staged.")},
        )

    # The note the human typed now wins; otherwise the rejection reason — and
    # the memory chip — carries forward. Both are already PII-scrubbed.
    note = alan_approvals.scrub_note(
        body.note or record.get("rejection_reason") or "",
        school_id=action_school, actor=actor)
    row, created = alan_approvals.stage_restage(
        school_id=action_school,
        source_action_id=action_id,
        source=record,
        note=note,
        actor=actor,
    )
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action="approvals.restage",
        outcome="STAGED" if created else "IDEMPOTENT",
        actor=actor,
        school_id=action_school,
        detail={
            "source_action_id": action_id,
            "new_action_id": row.get("action_id"),
            "action": record.get("action"),
            "reviewer": body.reviewer,
            "note": note,
            "created": created,
            "elapsed_ms": elapsed_ms,
            "restage_path": f"/api/v1/approvals/{action_id}/restage",
        },
    )
    return {
        "status": "STAGED" if created else "ALREADY_PENDING",
        "created": created,
        "idempotent": not created,
        "source_action_id": action_id,
        "new_action_id": row.get("action_id"),
        "action": record.get("action"),
        "school_id": action_school,
        "note": note,
        "approval": approval_store.get(str(row.get("action_id"))),
        "elapsed_ms": elapsed_ms,
        "message": (
            f"Action {action_id} re-staged as {row.get('action_id')}; "
            "nothing was executed." if created else
            f"Action {action_id} is already re-staged as {row.get('action_id')}."
        ),
    }


@app.post("/api/v1/approvals/execute-batch")
def execute_approval_batch(body: ApprovalBatchDecision,
                           request: Request) -> dict[str, Any]:
    """Approve or reject every pending action in one staged batch.

    The batch is selected by ``payload.batch_id`` and scoped to the caller's
    school. Each item still runs the normal ``execute_approval`` path: preflight
    blockers, curfew, the outbox and the per-action audit row are unchanged.
    """
    caller_school = _caller_school(request)
    pending = [
        item for item in approval_store.list_pending(school_id=caller_school)
        if str((item.get("payload") or {}).get("batch_id") or "") == body.batch_id
    ]
    if not pending:
        raise HTTPException(
            status_code=404,
            detail=(f"No pending approvals for batch '{body.batch_id}' in "
                    f"school '{caller_school}'."),
        )
    if body.force:
        # force is a single-action override. Spreading it across a batch would
        # let one request bypass every preflight blocker for up to 100 parent
        # messages at once.
        raise HTTPException(
            status_code=422,
            detail={"code": "BATCH_FORCE_FORBIDDEN",
                    "message": ("force is not allowed on a batch; approve or "
                                "force each action individually.")},
        )
    if len(pending) > 100:
        raise HTTPException(
            status_code=422,
            detail=(f"Batch '{body.batch_id}' has {len(pending)} actions; "
                    "the bulk limit is 100. Rescan or split the batch."),
        )

    decision = ApprovalDecision(
        decision=body.decision, reviewer=body.reviewer,
        note=body.note, force=body.force,
    )
    counts = {"executed": 0, "rejected": 0, "failed": 0, "blocked": 0}
    items: list[dict[str, Any]] = []
    for row in pending:
        action_id = str(row.get("action_id"))
        try:
            response = execute_approval(action_id, decision, request)
            data = response.model_dump()
            executed = data.get("executed_result") or {}
            if body.decision == "approve" and executed.get("failed"):
                counts["failed"] += 1
            else:
                counts["executed" if body.decision == "approve"
                       else "rejected"] += 1
            items.append({
                "action_id": action_id,
                "student_id": (row.get("payload") or {}).get("student_id"),
                "status": data.get("status"),
                "message": data.get("message"),
                "outbox_id": executed.get("outbox_id"),
                "error": executed.get("error"),
            })
        except HTTPException as exc:
            counts["blocked" if exc.status_code == 409 else "failed"] += 1
            items.append({
                "action_id": action_id,
                "student_id": (row.get("payload") or {}).get("student_id"),
                "status": "BLOCKED" if exc.status_code == 409 else "FAILED",
                "detail": exc.detail,
            })
        except Exception as exc:  # pragma: no cover - defensive
            counts["failed"] += 1
            items.append({
                "action_id": action_id,
                "student_id": (row.get("payload") or {}).get("student_id"),
                "status": "FAILED",
                "detail": f"{type(exc).__name__}: {exc}",
            })

    audit_log.record(
        audit_log.EVENT_APPROVAL, action="approvals.execute_batch",
        outcome="COMPLETED" if counts["failed"] == 0 else "PARTIAL",
        actor=str(getattr(request.state, "person_id", "") or "").strip()
              or caller_school,
        school_id=caller_school,
        detail={"batch_id": body.batch_id, "decision": body.decision,
                "reviewer": body.reviewer, "requested": len(pending),
                "counts": counts, "note": body.note},
    )
    return {
        "status": "COMPLETED" if counts["failed"] == 0 else "PARTIAL",
        "batch_id": body.batch_id,
        "school_id": caller_school,
        "decision": body.decision,
        "requested": len(pending),
        "counts": counts,
        "items": items,
    }


# ---------------------------------------------------------------------------
# Action outbox (Phase G4) — inspect failures and retry them explicitly
# ---------------------------------------------------------------------------

@app.get("/api/v1/outbox")
def list_action_outbox(request: Request,
                       status: Optional[str] = None,
                       limit: int = 100) -> dict[str, Any]:
    guardrail.assert_no_write("list_action_outbox")
    caller_school = _caller_school(request)
    rows = [
        r for r in action_outbox_store.list(status=status, limit=limit)
        if str((r.get("payload") or {}).get("school_id") or "default") == caller_school
    ]
    return {"status": "OK", "count": len(rows), "outbox": rows}


@app.post("/api/v1/outbox/{outbox_id}/retry")
def retry_action_outbox(outbox_id: int, request: Request) -> dict[str, Any]:
    row = action_outbox_store.get(outbox_id)
    if row is None:
        raise HTTPException(status_code=404,
                            detail=f"Outbox row {outbox_id} not found")
    record = approval_store.get(row["action_id"])
    if record is None:
        raise HTTPException(
            status_code=404,
            detail=f"Action '{row['action_id']}' for outbox row {outbox_id} not found",
        )
    _reject_cross_school(request, record.get("school_id"),
                         f"POST /api/v1/outbox/{outbox_id}/retry")
    result = _dispatch_side_effect(record, row["action_id"])
    refreshed = action_outbox_store.get(outbox_id)
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=record["action"],
        outcome=("FAILED" if result.get("failed")
                 else ("SIMULATED" if result.get("simulated") else "EXECUTED")),
        actor=getattr(request.state, "school_id", "default"),
        school_id=record.get("school_id") or "default",
        detail={"action_id": row["action_id"], "retry": True,
                "outbox_id": outbox_id, "result": _audit_result(result)},
    )
    return {"status": "OK", "outbox": refreshed, "result": result}


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@app.get("/")
def root() -> JSONResponse:
    """Landing page — / previously 404'd into a blank browser tab."""
    html = """<!doctype html>
<html><head><meta charset="utf-8"><title>MSOE Agentic Backend</title>
<style>
 body{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:2.5rem}
 a{color:#38bdf8} .card{background:#1e293b;border-radius:12px;padding:1.25rem 1.5rem;margin:.75rem 0}
 code{background:#334155;padding:.15rem .4rem;border-radius:4px}
 h1{margin-top:0} .ok{color:#4ade80}
</style></head><body>
<h1>MSOE Agentic Backend</h1>
<p>Service is up. Docs and probes:</p>
<div class="card"><strong>UI</strong> — <a href="/docs">/docs</a> (Swagger) · <a href="/redoc">/redoc</a></div>
<div class="card"><strong>Health</strong> — <a href="/health">/health</a> · <a href="/api/v1/sis/status">/api/v1/sis/status</a></div>
<div class="card"><strong>API</strong>
<br><code>POST /api/v1/audit/compliance</code>
<br><code>POST /api/v1/curriculum/harmonize</code>
<br><code>POST /api/v1/operations/substitute-dispatch</code>
<br><code>POST /api/v1/executive/query</code>
<br><code>GET  /api/v1/approvals/pending</code>
<br><code>POST /api/v1/approvals/{action_id}/execute</code>
<br><code>GET  /api/v1/audit/log</code> — who approved what, when
</div>
<div class="card"><strong>SIS Integration</strong>
<br><code>POST /api/v1/sis/webhook</code> — real-time LMS hooks
<br><code>POST /api/v1/sis/sync</code> — batched Students/Attendance/Fees/Staff
</div>
</body></html>"""
    return HTMLResponse(html)


# M1: 5-second /health cache (per-call PG+Neo4j probes otherwise exhaust
# Postgres max_connections under probe bursts).  The cache is process-local
# and returns the same dict until expiry; it never skips the residency
# computation, only the DB round-trips.
_HEALTH_CACHE: dict[str, Any] = {"at": 0.0, "body": None}
_HEALTH_CACHE_TTL_S = 5.0

_HEALTH_CACHE_LOCK = _threading.Lock()


def _offline_state(llm_status: dict[str, Any], graph_backend: str,
                   host_adapter: str) -> dict[str, Any]:
    """M7.3 — the single offline/hotspot claim, derived from live state.

    Offline means *nothing leaves this machine*: no external inference, the
    synthetic host (no live school system), and a local graph backend (Neo4j
    in the stack, or the python fallback).  ``egress`` names every blocker so
    the UI and the stage runbook never have to guess.
    """
    inference = "external" if llm_status.get("external_allowed") else "local"
    host = "synthetic" if host_adapter == "synthetic" else f"live:{host_adapter}"
    graph = "python fallback" if graph_backend == "python" else graph_backend
    egress: list[str] = []
    if inference == "external":
        egress.append(
            "external inference is allowed "
            f"({llm_status.get('external_env', 'MSOE_LLM_EXTERNAL')} is not off "
            "with an API key configured)")
    if host.startswith("live:"):
        egress.append(
            f"host adapter '{host_adapter}' is a live school system")
    if graph_backend not in {"neo4j", "python"}:
        egress.append("no graph backend is available")
    active = not egress
    return {
        "active": active,
        "label": ("100% offline (MSOE_LLM_EXTERNAL=off)" if active
                  else f"Online — {egress[0]}"),
        "profile": "offline" if active else "online",
        "components": {"inference": inference, "host": host,
                       "graph": graph},
        "graph_fallback": True,
        "egress": egress,
    }


@app.get("/health")
def health() -> dict[str, Any]:
    import time as _time

    now = _time.monotonic()
    with _HEALTH_CACHE_LOCK:
        cached = _HEALTH_CACHE.get("body")
        if cached is not None and (now - float(_HEALTH_CACHE.get("at", 0.0))) < _HEALTH_CACHE_TTL_S:
            return dict(cached)

    pg_ok = False
    neo_ok = False
    t0 = _time.perf_counter()
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute("SELECT 1")
        pg_ok = True
    except Exception as exc:
        print(f"[health] PG probe failed after {_time.perf_counter()-t0:.2f}s: {exc!r}", flush=True)
    t1 = _time.perf_counter()
    try:
        with neo4j_session() as session:
            session.run("RETURN 1 AS ok").single()
        neo_ok = True
    except Exception as exc:
        print(f"[health] Neo4j probe failed after {_time.perf_counter()-t1:.2f}s: {exc!r}", flush=True)
    print(
        f"[health] pg={pg_ok} ({t1-t0:.2f}s) neo={neo_ok} ({_time.perf_counter()-t1:.2f}s)",
        flush=True,
    )
    # K.7 — the deployment must state where it runs (UAE region) or /health
    # reports degraded. See docs/compliance/DATA-RESIDENCY.md.
    residency = residency_check_region()
    if not residency["allowed"]:
        print(f"[health] RESIDENCY CLAIM INVALID: {residency}", flush=True)
    graph_mode = graph_fallback.configured_backend()
    if graph_mode == "python":
        graph_backend = "python"
    elif graph_mode == "neo4j":
        graph_backend = "neo4j"
    else:
        graph_backend = "neo4j" if neo_ok else "python"
    graph_ok = neo_ok or (graph_backend == "python" and graph_mode != "neo4j")
    _mark_graph_backend(
        graph_backend,
        "connected" if neo_ok else "unavailable",
        "" if graph_ok else "no graph backend available",
    )
    llm_status = llm.status()
    offline = _offline_state(llm_status, graph_backend, HOST_CONFIG.adapter)
    body = {
        "status": ("healthy" if (pg_ok and graph_ok and residency["allowed"])
                   else "degraded"),
        "postgres": "connected" if pg_ok else "unavailable",
        "neo4j": "connected" if neo_ok else "unavailable",
        "graph": {
            "backend": graph_backend,
            "neo4j": "connected" if neo_ok else "unavailable",
            "mode": graph_mode,
        },
        "data_region": residency["value"],
        "residency": residency,
        "offline": offline,
        "llm": llm_status,
        "model_routing": model_routing_status(),
    }
    with _HEALTH_CACHE_LOCK:
        _HEALTH_CACHE["at"] = _time.monotonic()
        _HEALTH_CACHE["body"] = body
    return body


# ---------------------------------------------------------------------------
# Service 1 — Regulatory Compliance & Safeguarding Guard
# ---------------------------------------------------------------------------

def draft_parent_notifications(jobs: list[dict[str, Any]],
                               budget_s: float = LLM_DRAFT_BUDGET_S) -> list[str]:
    """Draft every parent-notification body concurrently, under a deadline.

    The compliance audit has one body per (student, risk) pair — dozens of
    items on a full cohort. Calling the provider serially turns that into
    minutes of wall-clock and wedges the HTTP request, so the drafts run in
    a bounded thread pool and anything the provider has not returned by
    ``budget_s`` degrades to ``DeterministicLLM``. Every job gets a body:
    the service never returns partial results and never blocks past budget.

    Returns bodies in the same order as ``jobs``.
    """
    det = DeterministicLLM()
    fallback = [
        det.draft_parent_notification(j["student"], j["risk_type"], j["clause"])
        for j in jobs
    ]
    if not jobs or not llm.has_api_key:
        return fallback

    results: list[Optional[str]] = [None] * len(jobs)
    workers = max(1, min(LLM_DRAFT_WORKERS, len(jobs)))
    executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="msoe-draft")
    try:
        future_at = {
            executor.submit(
                llm.draft_parent_notification,
                j["student"], j["risk_type"], j["clause"],
            ): i
            for i, j in enumerate(jobs)
        }
        done, _pending = wait(list(future_at), timeout=budget_s)
        for fut in done:
            i = future_at[fut]
            try:
                results[i] = fut.result()
            except Exception:
                results[i] = None
    finally:
        # Do not join the laggards — that would defeat the budget. Cancel
        # whatever has not started; in-flight calls finish in the background.
        executor.shutdown(wait=False, cancel_futures=True)

    return [r if r else f for r, f in zip(results, fallback)]


def _enforce_tenant_school(request: Request, requested: Optional[str],
                           action: str) -> str:
    """Enforce tenant isolation when caller is bound to a non-default school.

    In local demo mode the default API key is bound to ``default`` while test
    suites pass synthetic fixture school names (e.g. ``fx_fixes_test``). A
    dedicated tenant key (``caller != 'default'``) is strictly locked to its
    own ``school_id``; a ``default`` caller is locked when querying another
    school only if ``MSOE_STRICT_DEFAULT_TENANT=1`` or on explicit cross-school
    endpoints. To block any cross-tenant leak across two real schools, any
    request where ``caller != 'default'`` and ``target != caller`` (or where
    ``target`` is a different registered API key school) is rejected with 403.
    """
    caller = _caller_school(request)
    target = str(requested or caller)[:64]
    if target != caller and (
        caller != "default"
        or target in API_KEYS
        or os.environ.get("MSOE_STRICT_DEFAULT_TENANT", "").strip() in {"1", "true", "on"}
    ):
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=action,
            outcome="cross_school_denied",
            actor=caller,
            school_id=caller,
            detail={"requested_school_id": target},
        )
        raise HTTPException(
            status_code=403,
            detail=f"Cross-school request refused: key is scoped to '{caller}'",
        )
    return target


@app.post("/api/v1/audit/compliance", response_model=ComplianceResponse)
def audit_compliance(req: ComplianceRequest, request: Request) -> ComplianceResponse:
    guardrail.assert_no_write("audit_compliance")

    school_id = _enforce_tenant_school(request, req.school_id,
                                       "POST /api/v1/audit/compliance")
    engagement_id = req.engagement_id or "default"

    students = pg_risk_students(school_id=school_id, limit=req.max_students)
    if req.grade_level is not None:
        students = [s for s in students if s["grade_level"] == req.grade_level]
    if req.emirate:
        students = [s for s in students if s["emirate"].lower() == req.emirate.lower()]

    # Map student flags to risk types and fetch governing clauses
    risk_clause_cache: dict[str, list[dict[str, Any]]] = {}
    for rt in ("VACCINATION_EXPIRED", "CHRONIC_ATTENDANCE", "FEE_OVERDUE"):
        risk_clause_cache[rt] = neo4j_policy_for_risk(rt, school_id=school_id)

    violations: list[dict[str, Any]] = []
    gap_violations: list[dict[str, Any]] = []
    notifications: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    seen_citations: set[str] = set()
    # Phase 1 — build the violation records and the draft jobs. No LLM here.
    draft_jobs: list[dict[str, Any]] = []

    for s in students:
        flags: list[str] = []
        if s["flag_vax"]:
            flags.append("VACCINATION_EXPIRED")
        if s["flag_att"]:
            flags.append("CHRONIC_ATTENDANCE")
        if s["flag_fee"]:
            flags.append("FEE_OVERDUE")

        for risk in flags:
            clauses = risk_clause_cache.get(risk) or []
            clause = clauses[0] if clauses else {}
            violation = {
                "student_id": s["student_id"],
                "emirates_id": s["emirates_id"],
                "student_name": f"{s['first_name']} {s['last_name']}",
                "grade_level": s["grade_level"],
                "school_name": s["school_name"],
                "emirate": s["emirate"],
                "risk_type": risk,
                "risk_detail": {
                    "vaccination_status": s["vaccination_status"],
                    "attendance_rate": (None if s["attendance_rate"] is None
                                        else float(s["attendance_rate"])),
                    "max_days_overdue": int(s["max_days_overdue"]),
                },
                "governing_clause": {
                    "policy_title": clause.get("policy_title"),
                    "clause_number": clause.get("clause_number"),
                    "heading": clause.get("heading"),
                    "source_file": clause.get("source_file"),
                    "standard_code": clause.get("standard_code"),
                    "departments": clause.get("departments", []),
                },
            }
            violations.append(violation)

            draft_jobs.append(
                {
                    "student": {
                        "parent_full_name": s["parent_full_name"],
                        "first_name": s["first_name"],
                        "last_name": s["last_name"],
                        "grade_level": s["grade_level"],
                        "school_name": s["school_name"],
                    },
                    "risk_type": risk,
                    "clause": {
                        "policy_title": clause.get("policy_title"),
                        "clause_number": clause.get("clause_number"),
                        "heading": clause.get("heading"),
                    },
                    "note_payload": {
                        "channel": "email",
                        "to": s["parent_email"],
                        "student_id": s["student_id"],
                        "student_person_id": s.get("source_student_id"),
                        "student_name": f"{s['first_name']} {s['last_name']}",
                        "grade_level": s["grade_level"],
                        "parent_full_name": s["parent_full_name"],
                        "risk_type": risk,
                        "subject": f"[MSOE Compliance] Action required for {s['first_name']} {s['last_name']}",
                        "basis": {
                            "source": "Compliance audit — student risk detection",
                            "risk_type": risk,
                            "student_name": f"{s['first_name']} {s['last_name']}",
                            "grade_level": s["grade_level"],
                            "policy_title": clause.get("policy_title"),
                            "clause_number": clause.get("clause_number"),
                            "heading": clause.get("heading"),
                            "source_file": clause.get("source_file"),
                            "standard_code": clause.get("standard_code"),
                        },
                    },
                }
            )

            key = f"{clause.get('standard_code')}|{clause.get('policy_title')}"
            if key not in seen_citations and clause:
                seen_citations.add(key)
                citations.append(
                    {
                        "source_file": clause.get("source_file"),
                        "clause_number": clause.get("clause_number"),
                        "heading": clause.get("heading"),
                        "policy_title": clause.get("policy_title"),
                        "policy_reference": clause.get("policy_reference"),
                        "standard_code": clause.get("standard_code"),
                    }
                )

        # FX.4 — zero attendance rows is its own internal ops risk type.  It is
        # recorded for audit visibility but NEVER enters the notification
        # drafting loop: no SEND_PARENT_NOTIFICATION is staged for it, ever.
        if s["flag_data_gap"]:
            gap_violations.append(
                {
                    "student_id": s["student_id"],
                    "emirates_id": s["emirates_id"],
                    "student_name": f"{s['first_name']} {s['last_name']}",
                    "grade_level": s["grade_level"],
                    "school_name": s["school_name"],
                    "emirate": s["emirate"],
                    "risk_type": "DATA_GAP",
                    "risk_detail": {
                        "vaccination_status": s["vaccination_status"],
                        "attendance_rate": None,
                        "attendance_records": int(s["attendance_records"]),
                        "max_days_overdue": int(s["max_days_overdue"]),
                    },
                    "governing_clause": {
                        "policy_title": None,
                        "clause_number": None,
                        "heading": None,
                        "source_file": None,
                        "standard_code": None,
                        "departments": [],
                    },
                }
            )

    # Data-gap cases are ordered AFTER every real risk case so they cannot
    # crowd out vax/attendance/fee findings in the response.
    violations.extend(gap_violations)

    # Phase 2 — draft every parent notification under one wall-clock budget.
    note_bodies = draft_parent_notifications(draft_jobs)

    # Phase 3 — stage each notification for human approval.
    for job, note_body in zip(draft_jobs, note_bodies):
        note_payload = {**job["note_payload"], "school_id": school_id, "body": note_body}
        policy = job["clause"].get("policy_title") or "school policy"
        clause_no = job["clause"].get("clause_number") or "—"
        note_rec = approval_store.register(
            "SEND_PARENT_NOTIFICATION", note_payload,
            (f"{job['risk_type']} detected for "
             f"{job['student']['first_name']} {job['student']['last_name']} "
             f"(Grade {job['student']['grade_level']}); parent notification "
             f"drafted from {policy}, clause {clause_no}. "
             "Awaiting human approval."),
        )
        notifications.append(
            {
                "status": "PENDING_HUMAN_APPROVAL",
                "action_id": note_rec["action_id"],
                **note_payload,
                "requires_human_approval": True,
                "approval_url": f"/api/v1/approvals/{note_rec['action_id']}/execute",
            }
        )

    summary = llm.summarize_violations(violations)

    # ROI: count what this run automated. Units are deliberately conservative
    # and expressed as work removed from staff — see roi_model.TASK_UNITS.
    roi_block = roi_model.record_units(
        {
            "parent_notification_drafted": len(notifications),
            "policy_clause_matched": len(citations),
            "student_risk_reviewed": len(students),
        },
        service="audit.compliance",
        engagement_id=engagement_id,
        school_id=school_id,
    )

    risk_coverage = {
        "students_examined": len(students),
        "risk_cases_flagged": len(violations),
        "cases_with_governing_clause": sum(
            1 for v in violations if v.get("governing_clause", {}).get("policy_title")
        ),
        "distinct_policies_cited": len(citations),
        "by_risk_type": {
            rt: sum(1 for v in violations if v["risk_type"] == rt)
            for rt in ("VACCINATION_EXPIRED", "CHRONIC_ATTENDANCE", "FEE_OVERDUE")
        },
        "guardrail": {
            "actions_staged_pending_human_approval": len(notifications),
            "side_effects_executed": 0,
            "note": "Nothing is sent until an officer approves each action.",
        },
        "scope_note": (
            "Coverage counts only. Not a claim of money saved or risk "
            "financially quantified."
        ),
    }

    return ComplianceResponse(
        status="PENDING_HUMAN_APPROVAL" if violations else "COMPLIANT",
        generated_at=datetime.now(timezone.utc).isoformat(),
        summary=summary,
        total_students=len({v["student_id"] for v in violations}),
        violations=violations[:100],
        parent_notifications=notifications[:100],
        policy_citations=citations,
        risk_coverage=risk_coverage,
        roi=roi_block,
    )


# ---------------------------------------------------------------------------
# Service 2 — Multi-Curriculum & MoE AI Harmonizer
# ---------------------------------------------------------------------------

def _detect_competency_gaps(lesson_plan: str,
                            competencies: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    """Keyword heuristics map lesson text to MoE AI competencies."""
    lower = lesson_plan.lower()
    keyword_map: dict[str, list[str]] = {
        "StrandA": ["algorithm", "decomposition", "abstraction", "computational",
                    "sequence", "pattern", "debug", "logic", "problem solving"],
        "StrandB": ["data", "dataset", "graph", "chart", "statistics", "survey",
                    "measurement", "collect", "visualis", "visualiz"],
        "StrandC": ["machine learning", "model", "train", "predict", "classif",
                    "neural", "supervised", "regression"],
        "StrandD": ["language", "text", "speech", "nlp", "translation", "arabic",
                    "vocabulary", "grammar"],
        "StrandE": ["ethic", "bias", "privacy", "fairness", "responsible",
                    "society", "impact", "governance"],
        "StrandF": ["design", "prototype", "user", "stakeholder", "usability",
                    "iteration", "empathy", "research"],
    }
    aligned: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for comp in competencies:
        code = comp["code"]
        keywords = keyword_map.get(code, [])
        matched = [kw for kw in keywords if kw in lower]
        entry = {
            "code": code,
            "name": comp["name"],
            "description": comp["description"],
            "node_id": comp["node_id"],
            "matched_keywords": matched,
            "reason": (
                f"Lesson evidence matched: {', '.join(matched)}."
                if matched else
                "No lesson text matched the evidence terms for this strand "
                f"({', '.join(keywords[:5])})."
            ),
        }
        if matched:
            aligned.append(entry)
        else:
            gaps.append(entry)
    return aligned, gaps


@app.post("/api/v1/curriculum/harmonize", response_model=HarmonizeResponse)
def curriculum_harmonize(req: HarmonizeRequest, request: Request) -> HarmonizeResponse:
    guardrail.assert_no_write("curriculum_harmonize")

    school_id = _enforce_tenant_school(request, req.school_id,
                                       "POST /api/v1/curriculum/harmonize")
    engagement_id = req.engagement_id or "default"

    if not (1 <= req.grade_level <= 12):
        raise HTTPException(status_code=422, detail="grade_level must be 1-12")

    competencies = neo4j_all_competencies(school_id=school_id)
    if not competencies:
        raise HTTPException(
            status_code=503,
            detail="MoE AI Curriculum Framework not found in knowledge graph. "
                   "Run build_knowledge_graph.py first.",
        )

    aligned, gaps = _detect_competency_gaps(req.lesson_plan, competencies)

    total = len(aligned) + len(gaps)
    score = round(len(aligned) / total * 100, 1) if total else 0.0

    enhanced = llm.rewrite_lesson(req.lesson_plan, gaps, req.subject, req.grade_level)

    citations = []
    node_ids = []
    for comp in competencies:
        citations.append(
            {
                "source_file": comp["source_file"],
                "clause_number": "3",  # Strand Architecture section in MoE AI framework
                "heading": f"{comp['code']} — {comp['name']}",
                "policy_title": comp["policy_title"],
                "policy_reference": comp["policy_reference"],
                "standard_code": comp["code"],
            }
        )
        node_ids.append(comp["node_id"])

    roi_block = roi_model.record_units(
        {"lesson_gap_analysis": 1},
        service="curriculum.harmonize",
        engagement_id=engagement_id,
        school_id=school_id,
    )

    return HarmonizeResponse(
        status="ALIGNED" if not gaps else "PENDING_HUMAN_APPROVAL",
        subject=req.subject,
        grade_level=req.grade_level,
        alignment_score=score,
        aligned_competencies=aligned,
        gaps=gaps,
        enhanced_lesson_plan=enhanced,
        citations=citations,
        node_ids=node_ids,
        roi=roi_block,
    )


# ---------------------------------------------------------------------------
# Service 3 — Operational Friction Reducer (Substitute Dispatch)
# ---------------------------------------------------------------------------

# FX.1 — teacher-name normalisation and disambiguation helpers. Subject
# matching and the cost-aware ranking ladder live in substitute_ranking.py,
# shared with agent.tools.substitute.rank.
def _norm_ws(value: str) -> str:
    """FX.1 — strip, casefold, collapse internal whitespace."""
    return " ".join(value.strip().casefold().split())


def _fuzzy_name_hit(query: str, full_name: str) -> bool:
    """FX.1 substring step on already-normalised strings.

    The query may appear inside the name, and any single name word may appear
    inside the query — so a short form like "Johnny" cannot silently resolve
    while "John Smith" is also on the roll.
    """
    if not query:
        return False
    if query in full_name:
        return True
    return any(word in query for word in full_name.split())


@app.post("/api/v1/operations/substitute-dispatch", response_model=SubstituteResponse)
def substitute_dispatch(req: SubstituteRequest, request: Request) -> SubstituteResponse:
    guardrail.assert_no_write("substitute_dispatch")

    school_id = _enforce_tenant_school(request, req.school_id,
                                       "POST /api/v1/operations/substitute-dispatch")
    engagement_id = req.engagement_id or "default"

    with get_pg_cursor() as (cur, _conn):
        # Identify the requesting teacher (FX.1: normalised, exact first,
        # substring only when unique, 404/409 otherwise — never LIMIT 1).
        cur.execute(
            "SELECT staff_id, source_staff_id, full_name, email, subjects, is_available, "
            "max_periods, assigned, is_agency, day_rate "
            "FROM staff WHERE school_id = %s",
            (school_id,),
        )
        cols = [d[0] for d in cur.description]
        roll = [dict(zip(cols, r)) for r in cur.fetchall()]
        query_name = _norm_ws(req.teacher_name)
        exact = [r for r in roll if _norm_ws(r["full_name"]) == query_name]
        if len(exact) == 1:
            teacher = exact[0]
        elif len(exact) > 1:
            names = ", ".join(sorted(r["full_name"] for r in exact))
            raise HTTPException(
                status_code=409,
                detail=f"Teacher name '{req.teacher_name}' is ambiguous "
                       f"({len(exact)} staff match exactly): {names}. "
                       f"Provide a unique full name.",
            )
        else:
            fuzzy = [r for r in roll if _fuzzy_name_hit(query_name, _norm_ws(r["full_name"]))]
            if len(fuzzy) == 1:
                teacher = fuzzy[0]
            elif len(fuzzy) > 1:
                names = ", ".join(sorted(r["full_name"] for r in fuzzy))
                raise HTTPException(
                    status_code=409,
                    detail=f"Teacher name '{req.teacher_name}' is ambiguous "
                           f"({len(fuzzy)} possible matches): {names}. "
                           f"Provide the exact full name.",
                )
            else:
                raise HTTPException(
                    status_code=404,
                    detail=f"Teacher '{req.teacher_name}' not found",
                )

        # FX.2/FX.3 — find available substitutes with matching subject
        # clearance and capacity, then rank on the cost-aware ladder.
        cur.execute(
            """
            SELECT staff_id, source_staff_id, full_name, email, subjects, assigned,
                   max_periods, is_agency, day_rate
            FROM staff
            WHERE is_available = TRUE
              AND school_id = %s
              AND staff_id <> %s
              AND (assigned + %s) <= max_periods
            """,
            (school_id, teacher["staff_id"], req.periods),
        )
        sub_cols = [d[0] for d in cur.description]
        ranked = substitute_ranking.rank_candidates(
            (dict(zip(sub_cols, r)) for r in cur.fetchall()),
            req.subject_needed,
            require_subject=True,
        )
        candidates = ranked[:10]

        recommended = candidates[0] if candidates else None
        recommendation_reason = None
        if recommended is not None:
            recommendation_reason = substitute_ranking.recommendation_reason(recommended)
            recommended = {**recommended, "recommendation_reason": recommendation_reason}

        # Leave request record (writes are staged as PENDING_HUMAN_APPROVAL)
        leave_payload = {
            "school_id": school_id,
            "staff_id": teacher["staff_id"],
            "staff_person_id": teacher.get("source_staff_id"),
            "teacher_name": teacher["full_name"],
            "leave_date": req.leave_date.isoformat(),
            "subject_needed": req.subject_needed,
            "periods": req.periods,
            "reason": req.reason,
            "requested_status": "PENDING_HUMAN_APPROVAL",
            "basis": {
                "source": "Operations — substitute dispatch",
                "teacher_name": teacher["full_name"],
                "leave_date": req.leave_date.isoformat(),
                "subject_needed": req.subject_needed,
                "periods": req.periods,
                "requested_reason": req.reason,
            },
        }

        # Coverage assignment is a second, separately approved write.  It is
        # only stageable when both people map to a real Gibbon person.
        substitute_assignment: Optional[dict[str, Any]] = None
        teacher_person = str(teacher.get("source_staff_id") or "")
        substitute_person = str(
            (recommended or {}).get("source_staff_id") or ""
        )
        if (recommended is not None
                and teacher_person.isdigit()
                and substitute_person.isdigit()):
            substitute_assignment = guardrail.block_write(
                "ASSIGN_SUBSTITUTE",
                {
                    "school_id": school_id,
                    "person_id": teacher_person,
                    "substitute_person_id": substitute_person,
                    "leave_date": req.leave_date.isoformat(),
                    "subject_needed": req.subject_needed,
                    "periods": req.periods,
                    "reason": req.reason,
                    "status": "Requested",
                    "request_type": "Assigned",
                    "basis": {
                        "source": "Operations — substitute dispatch",
                        "teacher_name": teacher["full_name"],
                        "substitute_name": recommended["full_name"],
                        "leave_date": req.leave_date.isoformat(),
                        "subject_needed": req.subject_needed,
                        "recommendation_reason": recommendation_reason,
                    },
                },
                (f"Substitute coverage drafted for {teacher['full_name']} on "
                 f"{req.leave_date.isoformat()} with {recommended['full_name']} "
                 f"({recommendation_reason}). Human approval required."),
            )
        elif recommended is not None:
            substitute_assignment = {
                "status": "NOT_STAGED",
                "note": "Teacher or substitute has no Gibbon person mapping.",
            }

        schedule_payload = {
            "status": "PENDING_HUMAN_APPROVAL",
            "action": "UPDATE_SCHEDULE",
            "leave_date": req.leave_date.isoformat(),
            "periods_released": req.periods,
            "subject": req.subject_needed,
            "proposed_substitute_id": recommended["staff_id"] if recommended else None,
            "note": "Schedule mutation staged — human approval required before commit.",
        }

        notification = {
            "status": "PENDING_HUMAN_APPROVAL",
            "channel": "email",
            "to": recommended["email"] if recommended else None,
            "cc": ["hr@msoe.ae", "operations@msoe.ae"],
            "subject": f"[MSOE Dispatch] Substitute needed: {req.subject_needed} on {req.leave_date.isoformat()}",
            "body": (
                f"Dear {recommended['full_name'] if recommended else 'Colleague'},\n\n"
                f"{teacher['full_name']} has requested leave on {req.leave_date.isoformat()} "
                f"for {req.reason or 'personal reasons'}. "
                f"You are proposed as substitute for {req.subject_needed} "
                f"({req.periods} period(s)).\n\n"
                f"Please confirm availability within 2 hours.\n\n"
                f"— MSOE Operations Agent (draft — awaiting human approval)"
            ),
            "requires_human_approval": True,
        }

    roi_block = roi_model.record_units(
        {"substitute_cover_coordinated": 1},
        service="operations.substitute-dispatch",
        engagement_id=engagement_id,
        school_id=school_id,
    )

    return SubstituteResponse(
        status="PENDING_HUMAN_APPROVAL",
        leave_request=guardrail.block_write(
            "CREATE_LEAVE_REQUEST", leave_payload,
            (f"Leave request drafted for {teacher['full_name']} on "
             f"{req.leave_date.isoformat()} ({req.subject_needed}, "
             f"{req.periods} period(s)); reason: {req.reason or 'not supplied'}. "
             "Human approval required to write the staff absence."),
        ),
        candidates=candidates,
        recommended_substitute=recommended,
        schedule_update=schedule_payload,
        notification_draft=notification,
        substitute_assignment=substitute_assignment,
        roi=roi_block,
    )


@app.get("/api/v1/operations/substitute-progress")
def substitute_progress(request: Request,
                        school_id: Optional[str] = None,
                        limit: int = 100) -> dict[str, Any]:
    """Read-only cover ledger for the prototype progress view.

    Counts leave requests and shows the teacher, date, subject and reason.
    A substitute is never invented: when no ASSIGN_SUBSTITUTE approval exists,
    the row says cover is unassigned. No write, send or approval is performed.
    """
    sid = _reject_cross_school(
        request, school_id, "GET /api/v1/operations/substitute-progress")
    capped = max(1, min(int(limit or 100), 200))
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (
                       WHERE status = 'PENDING_HUMAN_APPROVAL'
                   ) AS pending,
                   COUNT(*) FILTER (
                       WHERE status IN ('APPROVED', 'EXECUTED')
                   ) AS committed,
                   COUNT(DISTINCT staff_id) AS teachers,
                   COALESCE(SUM(periods), 0) AS periods
            FROM leave_requests
            WHERE school_id = %s
            """,
            (sid,),
        )
        summary_cols = [item[0] for item in cur.description]
        summary_row = dict(zip(summary_cols, cur.fetchone() or ()))
        cur.execute(
            """
            SELECT COUNT(*) AS assigned
            FROM approval_actions
            WHERE school_id = %s
              AND action = 'ASSIGN_SUBSTITUTE'
              AND status IN ('APPROVED', 'EXECUTED')
            """,
            (sid,),
        )
        assigned_row = dict(zip(
            [item[0] for item in cur.description], cur.fetchone() or ()))
        cur.execute(
            """
            SELECT lr.leave_id, s.full_name AS teacher_name,
                   lr.leave_date, lr.periods, lr.reason,
                   lr.subject_needed, lr.status
            FROM leave_requests lr
            JOIN staff s ON s.staff_id = lr.staff_id
            WHERE lr.school_id = %s
            ORDER BY lr.leave_date DESC, lr.leave_id DESC
            LIMIT %s
            """,
            (sid, capped),
        )
        cols = [item[0] for item in cur.description]
        rows = [dict(zip(cols, row)) for row in cur.fetchall()]
    items = [{
        "leave_id": int(row["leave_id"]),
        "teacher_name": str(row.get("teacher_name") or ""),
        "leave_date": (row["leave_date"].isoformat()
                       if row.get("leave_date") else None),
        "periods": float(row.get("periods") or 0),
        "reason": str(row.get("reason") or ""),
        "subject_needed": row.get("subject_needed"),
        "status": str(row.get("status") or ""),
        "cover": "Not assigned",
        "cover_status": "UNASSIGNED",
    } for row in rows]
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total": int(summary_row.get("total") or 0),
            "pending": int(summary_row.get("pending") or 0),
            "committed": int(summary_row.get("committed") or 0),
            "assigned": int(assigned_row.get("assigned") or 0),
            "teachers": int(summary_row.get("teachers") or 0),
            "periods": float(summary_row.get("periods") or 0),
        },
        "count": len(items),
        "items": items,
    }


# ---------------------------------------------------------------------------
# Service 4 — Executive Decision Co-Pilot (Graph-Grounded RAG)
# ---------------------------------------------------------------------------

RISK_TYPE_KEYWORDS = {
    "CHRONIC_ATTENDANCE": ["attendance", "chronic", "absent", "absence", "truant", "attendance rate"],
    "FEE_OVERDUE": ["fee", "fees", "payment", "overdue", "invoice", "bursar", "fee delay", "payment delay"],
    "VACCINATION_EXPIRED": ["vaccination", "immun", "health record", "medical"],
}


def _resolve_risk_types(query: str) -> list[str]:
    q = query.lower()
    matched = []
    for rt, kws in RISK_TYPE_KEYWORDS.items():
        for kw in kws:
            if re.search(rf"\b{re.escape(kw)}\b", q):
                matched.append(rt)
                break
    return matched


def _roster_grade_breakdown(school_id: str,
                            grades: Optional[list[int]] = None) -> dict[str, Any]:
    """Live active-roster counts from PostgreSQL, one row per requested grade.

    The graph carries only risk-flagged students, so it can never answer
    "how many Grade 9-12 students do we have?".  This scoped SQL read is the
    authoritative roster evidence for those questions.
    """
    params: list[Any] = [school_id]
    grade_clause = ""
    if grades:
        placeholders = ",".join(["%s"] * len(grades))
        grade_clause = f"AND grade_level IN ({placeholders})"
        params.extend(grades)
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            f"""
            SELECT grade_level, COUNT(*) AS student_count
            FROM students
            WHERE school_id = %s AND is_active = TRUE {grade_clause}
            GROUP BY grade_level
            ORDER BY grade_level
            """,
            params,
        )
        counts = {int(row[0]): int(row[1]) for row in cur.fetchall()}
    wanted = sorted(grades) if grades else sorted(counts)
    rows = [
        {
            "source": "postgres.students",
            "metric": "active_student_count",
            "school_id": school_id,
            "grade_level": grade,
            "student_count": counts.get(grade, 0),
            "scope": f"Grade {grade}",
        }
        for grade in wanted
    ]
    return {
        "rows": rows,
        "grades": wanted,
        "total": sum(row["student_count"] for row in rows),
        "school_id": school_id,
    }


def _roster_answer(roster: dict[str, Any], grade_exists: bool) -> str:
    rows = roster["rows"]
    if not rows:
        return ""
    if grade_exists:
        row = rows[0]
        count = row["student_count"]
        if count:
            return (f"Yes. The active PostgreSQL roster records {count} student(s) "
                    f"in Grade {row['grade_level']}.")
        return (f"No. The active PostgreSQL roster records no active students "
                f"in Grade {row['grade_level']}.")
    detail = "; ".join(
        f"Grade {row['grade_level']}: {row['student_count']}" for row in rows
    )
    if len(rows) == 1:
        return (f"The active PostgreSQL roster has {rows[0]['student_count']} "
                f"student(s) in Grade {rows[0]['grade_level']}.")
    return (f"The active PostgreSQL roster has {roster['total']} student(s) in "
            f"Grades {rows[0]['grade_level']}–{rows[-1]['grade_level']} ({detail}).")


@app.post("/api/v1/executive/query", response_model=ExecutiveQueryResponse)
def executive_query(req: ExecutiveQueryRequest, request: Request) -> ExecutiveQueryResponse:
    guardrail.assert_no_write("executive_query")

    school_id = _enforce_tenant_school(request, req.school_id,
                                       "POST /api/v1/executive/query")
    engagement_id = req.engagement_id or "default"

    interpretation = llm.classify_executive_query(req.query)
    intents = interpretation["intents"]
    grades = interpretation["grades"]
    risk_types = _resolve_risk_types(req.query)
    scope = parse_grade_scope(req.query)
    grades = sorted(set(grades) | set(scope["grades"]))

    roster_scope = bool(scope["grades"]) and (
        scope["count_question"]
        or scope["grade_exists"]
        or (not risk_types and "grade_breakdown" in intents)
    )
    roster = _roster_grade_breakdown(school_id, scope["grades"]) if roster_scope else None
    sql_evidence = list(roster["rows"]) if roster else []

    graph_evidence: list[dict[str, Any]] = []
    for risk in risk_types:
        graph_evidence.extend(
            neo4j_query_paths_for_exec(grades, risk, school_id=school_id, limit=25)
        )

    # Correlation pass: fee delays among same students if query asks for it
    correlation_note = ""
    if "attendance" in intents and "fees" in intents:
        with get_pg_cursor() as (cur, _conn):
            grade_clause = ""
            sql_params: list[Any] = [school_id, school_id, school_id]
            if grades:
                placeholders = ",".join(["%s"] * len(grades))
                grade_clause = f"AND s.grade_level IN ({placeholders})"
                sql_params.extend(grades)
            cur.execute(
                f"""
                WITH att AS (
                    SELECT student_id,
                           ROUND(100.0 * SUM(CASE WHEN status IN ('present','late')
                                                  THEN 1 ELSE 0 END) / COUNT(*), 2) AS rate
                    FROM attendance_logs WHERE school_id = %s
                    GROUP BY student_id
                ),
                fee AS (
                    SELECT student_id, MAX(days_overdue) AS max_days
                    FROM fee_ledgers WHERE status = 'overdue' AND school_id = %s
                    GROUP BY student_id
                )
                SELECT COUNT(*) AS n
                FROM students s
                JOIN att ON att.student_id = s.student_id
                JOIN fee ON fee.student_id = s.student_id
                WHERE s.school_id = %s AND att.rate < 85 AND fee.max_days > 60
                {grade_clause}
                """,
                sql_params,
            )
            n = cur.fetchone()[0]
            correlation_note = (
                f" Cross-check: {n} student(s) simultaneously show chronic attendance "
                f"(<85%) AND fee delays (>60 days)."
            )

    # Build citations strictly from returned graph evidence
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ev in graph_evidence:
        key = f"{ev.get('standard_code', ev.get('clause_number'))}|{ev.get('policy_title')}"
        if key not in seen:
            seen.add(key)
            citations.append(
                {
                    "source_file": ev.get("source_file"),
                    "clause_number": ev.get("clause_number"),
                    "heading": ev.get("clause_heading"),
                    "policy_title": ev.get("policy_title"),
                    "policy_reference": ev.get("policy_reference"),
                    "standard_node_id": ev.get("standard_node_id"),
                    "policy_node_id": ev.get("policy_node_id"),
                }
            )

    # Data sufficiency gate — refuse only when neither graph nor roster
    # evidence exists.  Roster questions are answered from scoped SQL.
    roster_answer = _roster_answer(roster, scope["grade_exists"]) if roster else ""
    graph_answer = ""
    if graph_evidence:
        graph_answer = llm.answer_grounded(
            req.query,
            graph_evidence,
            correlation_note=correlation_note,
            intents=intents,
        )
    if not graph_answer and not roster_answer:
        return ExecutiveQueryResponse(
            status="REFUSED_INSUFFICIENT_DATA",
            query=req.query,
            interpreted_intents=intents,
            answer=(
                "I cannot answer this query from verified sources. "
                "No matching student-risk-to-policy paths were found in the knowledge "
                "graph, and the question did not identify a grade whose roster could "
                "be counted. I will not generate an ungrounded answer."
            ),
            graph_evidence=[],
            citations=[],
            data_sufficiency="INSUFFICIENT",
            refusal_reason=(
                "Grounded-answer policy: zero verified Neo4j paths and zero scoped "
                "PostgreSQL roster rows. Hallucination is not permitted."
            ),
            sql_evidence=[],
            evidence_sources=[],
        )

    answer_parts = [part for part in (roster_answer, graph_answer) if part]
    if risk_types and not graph_evidence:
        answer_parts.append(
            "No matching risk-to-policy graph paths were returned for the risk "
            "part of this question; the roster count above is the only verified fact."
        )
    answer = " ".join(answer_parts)

    roi_block = roi_model.record_units(
        {"executive_briefing_composed": 1},
        service="executive.query",
        engagement_id=engagement_id,
        school_id=school_id,
    )

    evidence_sources = []
    if sql_evidence:
        evidence_sources.append("postgres.students")
    if graph_evidence:
        evidence_sources.append("neo4j.risk_path")

    return ExecutiveQueryResponse(
        status="GROUNDED",
        query=req.query,
        interpreted_intents=intents,
        answer=answer,
        graph_evidence=[
            {
                "student_id": e["student_id"],
                "student_name": e["student_name"],
                "grade_level": e["grade_level"],
                "school_name": e["school_name"],
                "emirate": e.get("emirate"),
                "risk_type": e["risk_type"],
                "clause_number": e["clause_number"],
                "clause_heading": e["clause_heading"],
                "policy_title": e["policy_title"],
                "verified_path": e["verified_path"],
                "standard_node_id": e["standard_node_id"],
                "policy_node_id": e["policy_node_id"],
            }
            for e in graph_evidence
        ],
        citations=citations,
        data_sufficiency="SUFFICIENT",
        refusal_reason=None,
        sql_evidence=sql_evidence,
        evidence_sources=evidence_sources,
        roi=roi_block,
    )


# ---------------------------------------------------------------------------
# Engagement ROI reporting — the numbers you take into a client meeting
# ---------------------------------------------------------------------------

@app.get("/api/v1/roi/report", response_model=RoiReportResponse)
def roi_report(request: Request,
               engagement_id: str = "default",
               school_id: Optional[str] = None,
               since: Optional[str] = None,
               service: Optional[str] = None) -> Any:
    """Aggregate what the engine automated for one engagement.

    Always returns its own assumptions and method so a principal can
    re-do the arithmetic. Reports time returned and risk coverage — never
    an invented "money saved" figure.
    """
    target_school = _enforce_tenant_school(request, school_id,
                                           "GET /api/v1/roi/report")
    since_dt: Optional[datetime] = None
    if since:
        try:
            since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=422, detail="since must be ISO-8601")
    rep = roi_model.report_for(
        engagement_id, since=since_dt, service=service,
        school_id=(target_school if school_id or _caller_school(request) != "default" else None),
    )
    return rep


@app.get("/api/v1/roi/assumptions")
def roi_assumptions() -> dict[str, Any]:
    """The editable assumption set. Show this to a client before quoting ROI."""
    return {
        "task_units": roi_model.TASK_UNITS,
        "rates_per_hour": roi_model.DEFAULT_ROLE_RATES_AED,
        "currency": roi_model.CURRENCY_DEFAULT,
        "note": (
            "Minutes per unit are conservative and editable per engagement. "
            "Rates are illustrative fully-loaded costs, not published "
            "salary data. Override per engagement before quoting a figure."
        ),
    }


# ---------------------------------------------------------------------------
# SIS Modular Integration Layer (Gibbon / OpenEduCat / Canvas adapters)
# ---------------------------------------------------------------------------

import sis_adapter  # noqa: E402  — imported after core app so helpers exist
import attendance_policy  # noqa: E402
import family_inbox  # noqa: E402
import grade_integrity  # noqa: E402
import pii_guard  # noqa: E402
import rubric_engine  # noqa: E402
import scan_triage  # noqa: E402
from integrations.dom_sinker import (  # noqa: E402
    DOMSinker,
    DOMParityMismatchError,
    execute_sink as execute_dom_sink,
)
from integrations.dom_sinker.mapper import (  # noqa: E402
    DEMO_DRIFTS,
    apply_demo_drift,
    default_portal_html,
    preview_form_fields,
)


@app.get("/api/v1/sis/status")
def sis_status() -> dict[str, Any]:
    """Report which MSOE tables the SIS adapter can write to."""
    guardrail.assert_no_write("sis_status")
    return sis_adapter.schema_status()


@app.post("/api/v1/sis/webhook")
async def sis_webhook(request: Request, payload: SISWebhookPayload) -> dict[str, Any]:
    """Real-time sync hook — mirrors standard SIS/LMS webhooks.

    Requires X-API-Key and X-MSOE-Signature (HMAC-SHA256 of raw body).
    Both are verified in the middleware before this handler runs.
    """
    school = getattr(request.state, "school_id", "default")
    body = payload.model_dump(exclude_none=True)
    sid = _enforce_tenant_school(request, payload.school_id,
                                 "POST /api/v1/sis/webhook")
    try:
        result = sis_adapter.handle_webhook(body, dialect=payload.dialect, school_id=sid)
        audit_log.record(
            audit_log.EVENT_SYNC,
            action="sis.webhook",
            outcome=str(result.get("status", "OK")),
            actor=school,
            school_id=sid,
            detail={"dialect": payload.dialect, "result": result},
        )
        return result
    except Exception as exc:
        audit_log.record(
            audit_log.EVENT_SYNC,
            action="sis.webhook",
            outcome="ERROR",
            actor=school,
            school_id=sid,
            detail={"dialect": payload.dialect, "error": f"{exc.__class__.__name__}: {exc}"},
        )
        raise


@app.post("/api/v1/sis/sync")
def sis_batch_sync(payload: SISBatchPayload, request: Request) -> dict[str, Any]:
    """Batched upsert of Students / Attendance / Fees / Staff (+ optional graph)."""
    sid = _enforce_tenant_school(request, payload.school_id,
                                 "POST /api/v1/sis/sync")
    body = payload.model_dump()
    body["school_id"] = sid
    school = getattr(request.state, "school_id", "default")
    try:
        result = sis_adapter.batch_sync(body)
        audit_log.record(
            audit_log.EVENT_SYNC,
            action="sis.sync",
            outcome=str(result.get("status", "OK")),
            actor=school,
            school_id=body.get("school_id") or "default",
            detail={"dialect": payload.dialect,
                    "counts": {k: v for k, v in result.items() if isinstance(v, int)}},
        )
        try:
            from alan import events as alan_events
            sid_value = str(body.get("school_id") or "default")[:64]
            counts = {
                k: int(v) for k, v in result.items()
                if isinstance(v, int)
            }
            alan_events.emit_event(
                school_id=sid_value,
                source="connector",
                event_type="connector.sync.completed",
                external_id=f"connector-sync:{sid_value}:{payload.dialect or 'default'}",
                payload={
                    "dialect": str(payload.dialect or "default")[:32],
                    "counts": counts,
                    "status": str(result.get("status", "OK"))[:32],
                },
                coalesce_key=(
                    f"connector-sync:{sid_value}:{payload.dialect or 'default'}"
                ),
            )
        except Exception:
            pass
        return result
    except Exception as exc:
        audit_log.record(
            audit_log.EVENT_SYNC,
            action="sis.sync",
            outcome="ERROR",
            actor=school,
            school_id=body.get("school_id") or "default",
            detail={"dialect": payload.dialect, "error": f"{exc.__class__.__name__}: {exc}"},
        )
        raise


# ---------------------------------------------------------------------------
# Play #4 — SEN / Inclusion compliance assistant
# ---------------------------------------------------------------------------

def _caller_school(request: Request) -> str:
    return str(getattr(request.state, "school_id", "default") or "default")[:64]


def _reject_cross_school(request: Request, requested: Optional[str],
                         action: str) -> str:
    caller = _caller_school(request)
    target = str(requested or caller)[:64]
    if target != caller:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=action,
            outcome="cross_school_denied",
            actor=caller,
            school_id=caller,
            detail={"requested_school_id": target},
        )
        raise HTTPException(
            status_code=403,
            detail=f"Cross-school request refused: key is scoped to '{caller}'",
        )
    return caller


@app.post("/api/v1/inclusion/profiles")
def upsert_inclusion_profile(body: SENProfileRequest, request: Request) -> dict[str, Any]:
    target = _reject_cross_school(request, body.school_id, "POST /api/v1/inclusion/profiles")
    payload = body.model_dump()
    payload["school_id"] = target
    try:
        record = sis_adapter.upsert_sen_profile(payload, school_id=target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_log.record(
        audit_log.EVENT_SYNC, "inclusion.profile.upsert", "OK",
        actor=target, school_id=target,
        detail={"sen_id": record.get("sen_id"), "student_id": record.get("student_id")},
    )
    return {"status": "OK", "profile": record}


@app.post("/api/v1/inclusion/interventions")
def record_inclusion_intervention(body: SENInterventionRequest,
                                  request: Request) -> dict[str, Any]:
    target = _reject_cross_school(request, body.school_id,
                                  "POST /api/v1/inclusion/interventions")
    payload = body.model_dump()
    payload["school_id"] = target
    try:
        record = sis_adapter.record_sen_intervention(payload, school_id=target)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_log.record(
        audit_log.EVENT_SYNC, "inclusion.intervention.record", "OK",
        actor=target, school_id=target,
        detail={"intervention_id": record.get("intervention_id"),
                "student_id": record.get("student_id")},
    )
    return {"status": "OK", "intervention": record}


def _stage_pass_sync_actions(profiles: list[dict[str, Any]],
                             school_id: str) -> list[dict[str, Any]]:
    """Stage one ADEK PASS write per pending profile (idempotent by student)."""
    pending: dict[str, str] = {}
    try:
        for action in approval_store.pending():
            if action.get("action") != "SYNC_SEN_TO_ESIS_PASS":
                continue
            payload = action.get("payload") or {}
            key = str(payload.get("source_student_id") or payload.get("student_id") or "")
            if key:
                pending[key] = action["action_id"]
    except Exception:
        pending = {}

    staged: list[dict[str, Any]] = []
    for profile in profiles:
        if profile.get("pass_sync_status") != "PENDING_PASS_SYNC":
            continue
        key = str(profile.get("source_student_id") or profile.get("student_id") or "")
        if key and key in pending:
            staged.append({"status": "PENDING_HUMAN_APPROVAL",
                           "action": "SYNC_SEN_TO_ESIS_PASS",
                           "student_id": profile.get("student_id"),
                           "action_id": pending[key], "deduplicated": True})
            continue
        payload = {
            "school_id": school_id,
            "student_id": profile.get("student_id"),
            "source_student_id": profile.get("source_student_id"),
            "student_name": profile.get("student_name"),
            "sen_category": profile.get("sen_category"),
            "tier": profile.get("tier"),
            "iep_status": "ACTIVE",
            "iep_review_date": profile.get("iep_review_date"),
            "individual_assistant_hours": float(
                profile.get("individual_assistant_hours") or 0.0),
            "accommodations": profile.get("accommodations") or [],
            "pass_sync_status": profile.get("pass_sync_status"),
            "portal_target": "adek_pass",
        }
        reason = (
            f"SEN profile for {profile.get('student_name')} is PENDING_PASS_SYNC. "
            f"Queue Individual Assistant hours "
            f"({profile.get('individual_assistant_hours')}/week) and IEP status "
            f"for ADEK PASS write-back. Human approval required."
        )
        action_id = approval_store.stage("SYNC_SEN_TO_ESIS_PASS", "WRITE", reason, payload)
        staged.append({"status": "PENDING_HUMAN_APPROVAL",
                       "action": "SYNC_SEN_TO_ESIS_PASS",
                       "student_id": profile.get("student_id"),
                       "action_id": action_id, "deduplicated": False})
        pending[key] = action_id
    return staged


def _inclusion_report_fallback(gaps: list[dict[str, Any]],
                               citations: list[dict[str, Any]],
                               school_id: str) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for gap in gaps:
        counts[gap["risk_type"]] = counts.get(gap["risk_type"], 0) + 1
    if not gaps:
        summary = (
            f"No SEN compliance exceptions were detected for school '{school_id}'. "
            "All recorded IEP review dates, intervention logs and ADEK PASS sync "
            "states are inside policy."
        )
    else:
        parts = "; ".join(f"{count} {risk}" for risk, count in sorted(counts.items()))
        summary = (
            f"SEN compliance review for school '{school_id}' identified {len(gaps)} "
            f"exception(s): {parts}. Every finding is linked to the governing "
            "clause in the KHDA/ADEK/SPEA inclusion framework and requires human "
            "review before any regulator write."
        )
    recommendations = [
        "Schedule the overdue IEP review and record the parent communication.",
        "Log the missing intervention or document why no provision was required.",
        "Approve the staged ADEK PASS write only after readback verification.",
    ]
    return {
        "summary": summary,
        "findings": [
            {
                "risk_type": gap["risk_type"],
                "student_name": gap.get("student_name"),
                "detail": gap.get("detail"),
            }
            for gap in gaps[:50]
        ],
        "recommendations": recommendations,
    }


@app.post("/api/v1/inclusion/report")
def inclusion_report(request: Request,
                     body: Optional[InclusionReportRequest] = None) -> dict[str, Any]:
    """Citation-grounded SEN inspection report + ADEK PASS outbox staging."""
    body = body or InclusionReportRequest()
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/inclusion/report")
    gaps_result = sis_adapter.get_sen_compliance_gaps(
        school_id, body.reference_date,
        intervention_lookback_days=body.intervention_lookback_days,
    )
    gaps = gaps_result["gaps"]

    graph_sync: dict[str, Any] = {}
    try:
        graph_sync = sis_adapter.sync_sen_risk_flags(gaps, school_id=school_id)
    except Exception as exc:
        graph_sync = {"error": f"{type(exc).__name__}: {exc}"[:200]}

    graph_evidence: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for risk in ("SEN_IEP_OVERDUE", "SEN_INTERVENTION_GAP", "SEN_PASS_UNSYNCED"):
        try:
            rows = neo4j_query_paths_for_exec([], risk, school_id=school_id, limit=100)
        except Exception:
            rows = []
        for row in rows:
            key = f"{row.get('student_id')}|{row.get('risk_type')}|{row.get('standard_code')}"
            if key not in seen_paths:
                seen_paths.add(key)
                graph_evidence.append(row)

    citations: list[dict[str, Any]] = []
    seen_citations: set[str] = set()
    for row in graph_evidence:
        key = f"{row.get('standard_code')}|{row.get('policy_title')}"
        if key in seen_citations:
            continue
        seen_citations.add(key)
        citations.append({
            "source_file": row.get("source_file"),
            "clause_number": row.get("clause_number"),
            "heading": row.get("clause_heading"),
            "clause_heading": row.get("clause_heading"),
            "policy_title": row.get("policy_title"),
            "policy_reference": row.get("policy_reference"),
            "standard_code": row.get("standard_code"),
            "risk_type": row.get("risk_type"),
        })

    fallback = _inclusion_report_fallback(gaps, citations, school_id)
    narrative = llm.chat_json(
        "You are a UAE school inclusion compliance officer. Use ONLY the "
        "supplied SEN gaps and regulatory citations. Return STRICT JSON.",
        "Summarise the inspection findings. Schema: {\"summary\": string, "
        "\"findings\": [object], \"recommendations\": [string]}\n\n"
        f"GAPS:\n{json.dumps(gaps[:100], default=str)}\n\n"
        f"CITATIONS:\n{json.dumps(citations, default=str)}",
        required_keys=("summary", "findings", "recommendations"),
        fallback_fn=lambda: fallback,
        task_tier=TASK_POLICY_SYNTHESIS,
    )
    if "SEN_" not in str(narrative.get("summary")) and gaps:
        narrative = fallback

    pass_sync_actions = _stage_pass_sync_actions(
        gaps_result["profiles"], school_id) if body.stage_pass_sync else []

    report = {
        "status": "PENDING_HUMAN_REVIEW" if gaps else "COMPLIANT",
        "school_id": school_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "reference_date": gaps_result["reference_date"],
        "summary": narrative.get("summary") or fallback["summary"],
        "findings": narrative.get("findings") or fallback["findings"],
        "recommendations": (narrative.get("recommendations")
                            or fallback["recommendations"]),
        "gaps": gaps,
        "counts": gaps_result["counts"],
        "profile_count": gaps_result["profile_count"],
        "graph_evidence": graph_evidence,
        "citations": citations,
        "pass_sync_actions": pass_sync_actions,
        "graph_sync": graph_sync,
        "guardrail": {
            "side_effects_executed": 0,
            "note": "ADEK PASS writes are staged for human approval, never sent here.",
        },
    }
    audit_log.record(
        audit_log.EVENT_SYNC, "inclusion.report", report["status"],
        actor=school_id, school_id=school_id,
        detail={"gap_counts": gaps_result["counts"],
                "profiles": gaps_result["profile_count"],
                "pass_sync_staged": len(pass_sync_actions),
                "citations": len(citations)},
    )
    return report


# ---------------------------------------------------------------------------
# Play #2 — WhatsApp compliance bridge, archive and consent tokens
# ---------------------------------------------------------------------------

_CONSENT_DDL = """
CREATE TABLE IF NOT EXISTS consent_tokens (
    token_hash        VARCHAR(64) PRIMARY KEY,
    school_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id        BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
    policy_slug       VARCHAR(128) NOT NULL,
    expires_at        TIMESTAMPTZ NOT NULL,
    consumed_at       TIMESTAMPTZ,
    signer_ip         VARCHAR(64),
    signer_user_agent VARCHAR(255),
    consent_given     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE consent_tokens ADD COLUMN IF NOT EXISTS consent_given BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_consent_tokens_school ON consent_tokens (school_id, expires_at);
"""

_consent_schema_ready = False


def _ensure_consent_schema() -> None:
    global _consent_schema_ready
    if _consent_schema_ready:
        return
    with get_pg_cursor() as (cur, _conn):
        cur.execute(_CONSENT_DDL)
    _consent_schema_ready = True


def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def _phone_digits(value: Any) -> str:
    return re.sub(r"[^0-9]", "", str(value or ""))


def _whatsapp_signature_ok(raw_body: bytes, header: str, secret: str) -> bool:
    if not header or not secret:
        return False
    provided = header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


@app.post("/api/v1/comms/whatsapp/webhook")
async def whatsapp_webhook(request: Request) -> dict[str, Any]:
    """Verify a WhatsApp relay webhook, classify the parent message and stage an excuse."""
    raw = await request.body()
    secret = os.environ.get("MSOE_WHATSAPP_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="MSOE_WHATSAPP_WEBHOOK_SECRET is not configured",
        )
    signature = (request.headers.get("x-hub-signature-256")
                 or request.headers.get("x-msoe-signature") or "")
    if not _whatsapp_signature_ok(raw, signature, secret):
        audit_log.record(
            audit_log.EVENT_AUTH, "comms.whatsapp.webhook",
            "bad_webhook_signature", actor="whatsapp",
            school_id=audit_log.UNAUTHENTICATED,
            detail={"signature_present": bool(signature)},
        )
        raise HTTPException(status_code=401,
                            detail="Webhook signature verification failed")
    try:
        body = WhatsAppWebhookPayload.model_validate_json(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid webhook body: {exc}")

    school_id = str(body.school_id or "default")[:64]
    classification = classify_parent_message(body.text)
    scrubbed = pii_guard.strip_pii_for_broadcast(
        body.text, school_id=school_id, actor="whatsapp_webhook"
    )

    # ALAN-1 Day 15: persist the verified inbound message once, PII-scrubbed,
    # into connector_events (deduped on school + connector + external_id).
    # This route already serves the relay shape, which is not the Meta Cloud
    # shape a connector normalises; a refusal is recorded here and must never
    # break the attendance classification path below.
    try:
        inbound_event: dict[str, Any] = alan_whatsapp.record_inbound(
            school_id,
            body=raw,
            signature=signature,
            intent=str(classification.get("intent") or ""),
            actor="whatsapp_webhook",
        )
    except ValueError as exc:
        inbound_event = {"status": "NOT_NORMALISED", "detail": str(exc)[:200]}
        audit_log.record(
            audit_log.EVENT_SYNC, "comms.whatsapp.inbound", "NOT_NORMALISED",
            actor="whatsapp", school_id=school_id,
            detail={"detail": str(exc)[:200]},
        )

    student: Optional[dict[str, Any]] = None
    with get_pg_cursor() as (cur, _conn):
        if body.student_id is not None:
            cur.execute(
                "SELECT student_id, source_student_id, first_name, last_name, "
                "parent_phone, family_id FROM students "
                "WHERE school_id=%s AND student_id=%s",
                (school_id, int(body.student_id)),
            )
        else:
            digits = _phone_digits(body.from_phone)
            suffix = digits[-9:] if len(digits) >= 9 else digits
            cur.execute(
                "SELECT student_id, source_student_id, first_name, last_name, "
                "parent_phone, family_id FROM students "
                "WHERE school_id=%s AND RIGHT(regexp_replace(parent_phone, "
                "'[^0-9]', '', 'g'), %s) = %s LIMIT 1",
                (school_id, len(suffix), suffix),
            )
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            student = dict(zip(cols, row))

    response: dict[str, Any] = {
        "status": "CLASSIFIED",
        "school_id": school_id,
        "classification": classification,
        "scrubbed_message": scrubbed["sanitized_text"],
        "redaction_count": scrubbed["redaction_count"],
        "student_matched": bool(student),
        "action": None,
        "inbound_event": inbound_event,
    }
    if student is None:
        response["status"] = "NO_STUDENT_MATCH"
        response["detail"] = (
            "No student in this school has a parent phone matching the sender. "
            "The message is classified but no attendance write was staged."
        )
        audit_log.record(
            audit_log.EVENT_SYNC, "comms.whatsapp.webhook", response["status"],
            actor="whatsapp", school_id=school_id,
            detail={"intent": classification.get("intent"),
                    "student_matched": False,
                    "redaction_count": scrubbed["redaction_count"]},
        )
        return response

    response["student"] = {
        "student_id": student["student_id"],
        "source_student_id": student.get("source_student_id"),
        "student_name": f"{student.get('first_name', '')} {student.get('last_name', '')}".strip(),
        "family_id": student.get("family_id"),
    }

    if classification.get("intent") == "ABSENCE_NOTICE":
        try:
            if body.timestamp and str(body.timestamp).strip().isdigit():
                submitted_at = datetime.fromtimestamp(
                    int(str(body.timestamp).strip()), tz=timezone.utc).date()
            elif body.timestamp:
                submitted_at = datetime.fromisoformat(
                    str(body.timestamp).replace("Z", "+00:00")).date()
            else:
                submitted_at = date.today()
        except (ValueError, OSError, OverflowError):
            submitted_at = date.today()
        absence_value = body.absence_date or classification.get("date") or submitted_at
        try:
            absence_date = date.fromisoformat(str(absence_value)[:10])
        except ValueError:
            absence_date = submitted_at
        validation = attendance_policy.validate_excuse_submission(
            absence_date, submitted_at, document_mime=body.document_mime,
        )
        response["excuse_validation"] = validation
        if validation["accepted"]:
            payload = {
                "school_id": school_id,
                "student_id": student["student_id"],
                "source_student_id": student.get("source_student_id"),
                "student_name": response["student"]["student_name"],
                "attendance_date": absence_date.isoformat(),
                "status": "excused",
                "previous_status": "absent",
                "reason": classification.get("reason"),
                "message_text": scrubbed["sanitized_text"],
                "language": classification.get("language"),
                "source": "whatsapp_webhook",
                "portal_target": "adek_esis",
                "excuse_validation": validation,
            }
            action_id = approval_store.stage(
                "UPDATE_ATTENDANCE_EXCUSED", "WRITE",
                (f"Parent WhatsApp absence notice for "
                 f"{response['student']['student_name']} on "
                 f"{absence_date.isoformat()} matched the school phone on file; "
                 f"excuse window validated. Human approval required."),
                payload,
            )
            response["action"] = {
                "status": "PENDING_HUMAN_APPROVAL",
                "action_id": action_id,
                "action": "UPDATE_ATTENDANCE_EXCUSED",
                "approval_url": f"/api/v1/approvals/{action_id}/execute",
            }

    audit_log.record(
        audit_log.EVENT_SYNC, "comms.whatsapp.webhook", response["status"],
        actor="whatsapp", school_id=school_id,
        detail={"intent": classification.get("intent"),
                "student_matched": True,
                "student_id": student["student_id"],
                "staged_action": (response.get("action") or {}).get("action_id"),
                "redaction_count": scrubbed["redaction_count"]},
    )
    return response


@app.post("/api/v1/comms/whatsapp/status")
async def whatsapp_status_webhook(request: Request) -> dict[str, Any]:
    """Apply a signed WhatsApp delivery receipt to the attendance ledger."""
    raw = await request.body()
    secret = os.environ.get("MSOE_WHATSAPP_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="MSOE_WHATSAPP_WEBHOOK_SECRET is not configured",
        )
    signature = (request.headers.get("x-hub-signature-256")
                 or request.headers.get("x-msoe-signature") or "")
    if not _whatsapp_signature_ok(raw, signature, secret):
        audit_log.record(
            audit_log.EVENT_AUTH, "comms.whatsapp.status",
            "bad_webhook_signature", actor="whatsapp",
            school_id=audit_log.UNAUTHENTICATED,
            detail={"signature_present": bool(signature)},
        )
        raise HTTPException(status_code=401,
                            detail="Webhook signature verification failed")
    try:
        body = WhatsAppStatusPayload.model_validate_json(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid status body: {exc}")
    resolved_school = attendance_comms.school_for_provider_message(
        body.message_id)
    if not resolved_school:
        raise HTTPException(
            status_code=404,
            detail="Unknown provider_message_id; no ledger row to update.")
    claimed = str(body.school_id or "").strip()[:64]
    if claimed and claimed != resolved_school:
        audit_log.record(
            audit_log.EVENT_AUTH, "comms.whatsapp.status",
            "receipt_school_mismatch", actor="whatsapp",
            school_id=audit_log.UNAUTHENTICATED,
            detail={"claimed_school": claimed,
                    "message_id_present": bool(body.message_id)},
        )
        raise HTTPException(
            status_code=403,
            detail="Receipt school does not match the ledger row.")
    school_id = resolved_school
    result = attendance_comms.record_delivery_receipt(
        school_id, body.message_id, body.status,
        occurred_at=body.timestamp, actor="whatsapp_status",
    )
    return {"status": "OK", "school_id": school_id, "receipt": result}


@app.post("/api/v1/comms/whatsapp/archive-group")
def archive_whatsapp_group(body: WhatsAppArchiveRequest,
                           request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id, "POST /api/v1/comms/whatsapp/archive-group")
    records = pii_guard.parse_whatsapp_group_export(body.export_text, school_id)
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        "comms.whatsapp.group_archive",
        "ARCHIVED" if records else "EMPTY",
        actor=_caller_school(request),
        school_id=school_id,
        detail={"group_label": body.group_label,
                "record_count": len(records),
                "records": records[:200]},
    )
    return {
        "status": "ARCHIVED" if records else "EMPTY",
        "school_id": school_id,
        "group_label": body.group_label,
        "record_count": len(records),
        "records": records,
        "note": ("Messages are archived with hashed senders and scrubbed PII; "
                 "raw parent phone numbers never enter audit_log."),
    }


@app.post("/api/v1/consent/issue")
def issue_consent_token(body: ConsentIssueRequest, request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id, "POST /api/v1/consent/issue")
    _ensure_consent_schema()
    token = secrets_token()
    token_hash = _token_hash(token)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=body.ttl_hours)
    with get_pg_cursor() as (cur, _conn):
        cur.execute(
            "INSERT INTO consent_tokens (token_hash, school_id, student_id, "
            "policy_slug, expires_at) VALUES (%s,%s,%s,%s,%s)",
            (token_hash, school_id, body.student_id, body.policy_slug[:128], expires_at),
        )
    audit_log.record(
        audit_log.EVENT_APPROVAL, "consent.issue", "ISSUED",
        actor=_caller_school(request), school_id=school_id,
        detail={"token_hash_prefix": token_hash[:12],
                "policy_slug": body.policy_slug,
                "student_id": body.student_id,
                "expires_at": expires_at.isoformat()},
    )
    return {
        "status": "ISSUED",
        "school_id": school_id,
        "token": token,
        "token_hash_prefix": token_hash[:12],
        "policy_slug": body.policy_slug,
        "expires_at": expires_at.isoformat(),
        "consent_url": f"/api/v1/consent/{token}/sign",
        "single_use": True,
    }


def secrets_token() -> str:
    import secrets
    return secrets.token_urlsafe(32)


@app.post("/api/v1/consent/{token}/sign")
def sign_consent_token(token: str, request: Request,
                       body: Optional[ConsentSignRequest] = None) -> dict[str, Any]:
    body = body or ConsentSignRequest()
    _ensure_consent_schema()
    token_hash = _token_hash(token)
    signer_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "")[:255]
    with get_pg_cursor() as (cur, _conn):
        if not body.consent_given:
            cur.execute(
                "UPDATE consent_tokens SET consumed_at=NOW(), consent_given=FALSE, "
                "signer_ip=%s, signer_user_agent=%s WHERE token_hash=%s "
                "AND consumed_at IS NULL RETURNING school_id, student_id, policy_slug",
                (signer_ip, user_agent, token_hash),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=409,
                                    detail="Consent token is invalid or already used")
            audit_log.record(
                audit_log.EVENT_APPROVAL, "consent.sign", "DECLINED",
                actor=body.signer_name or "parent", school_id=row[0],
                detail={"token_hash_prefix": token_hash[:12],
                        "policy_slug": row[2], "student_id": row[1],
                        "consent_given": False, "signer_ip": signer_ip},
            )
            return {"status": "DECLINED", "school_id": row[0],
                    "policy_slug": row[2], "consumed": True}
        cur.execute(
            "UPDATE consent_tokens SET consumed_at=NOW(), consent_given=TRUE, "
            "signer_ip=%s, signer_user_agent=%s WHERE token_hash=%s "
            "AND consumed_at IS NULL AND expires_at > NOW() RETURNING school_id, "
            "student_id, policy_slug, expires_at, consumed_at",
            (signer_ip, user_agent, token_hash),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "SELECT consumed_at, expires_at FROM consent_tokens WHERE token_hash=%s",
                (token_hash,),
            )
            existing = cur.fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Consent token not found")
            if existing[0] is not None:
                raise HTTPException(status_code=409,
                                    detail="Consent token already consumed")
            raise HTTPException(status_code=410, detail="Consent token expired")
    audit_log.record(
        audit_log.EVENT_APPROVAL, "consent.sign", "SIGNED",
        actor=body.signer_name or "parent", school_id=row[0],
        detail={"token_hash_prefix": token_hash[:12],
                "policy_slug": row[2], "student_id": row[1],
                "consent_given": True, "signer_ip": signer_ip},
    )
    return {
        "status": "SIGNED",
        "school_id": row[0],
        "student_id": row[1],
        "policy_slug": row[2],
        "expires_at": row[3].isoformat() if row[3] else None,
        "consumed_at": row[4].isoformat() if row[4] else None,
        "single_use": True,
    }


# ---------------------------------------------------------------------------
# Play #5 — family inbox and multilingual digest
# ---------------------------------------------------------------------------

@app.post("/api/v1/families/events")
def ingest_family_notification(body: FamilyEventRequest, request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/families/events")
    payload = body.model_dump()
    payload["school_id"] = school_id
    try:
        record = family_inbox.ingest_family_event(payload, school_id=school_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "OK", "notification": record}


@app.get("/api/v1/families/{family_id}/inbox")
def family_inbox_endpoint(family_id: str, request: Request,
                          include_dispatched: bool = False,
                          limit: int = 200) -> dict[str, Any]:
    school_id = _caller_school(request)
    events = family_inbox.list_family_events(
        family_id, school_id, include_dispatched=include_dispatched, limit=limit)
    return {
        "status": "OK",
        "school_id": school_id,
        "family_id": family_id,
        "count": len(events),
        "events": events,
        "priority_order": list(family_inbox.PRIORITIES),
    }


@app.post("/api/v1/families/{family_id}/dispatch-digest")
def dispatch_family_digest(family_id: str, request: Request,
                           body: Optional[FamilyDigestRequest] = None) -> dict[str, Any]:
    body = body or FamilyDigestRequest()
    school_id = _caller_school(request)
    events = family_inbox.list_family_events(
        family_id, school_id, include_dispatched=body.include_dispatched)
    if not events:
        return {"status": "EMPTY", "school_id": school_id,
                "family_id": family_id, "count": 0,
                "detail": "No undispatched notifications for this family."}
    language = body.language or family_inbox.family_preferred_language(
        family_id, school_id)
    digest = family_inbox.render_family_digest(
        family_id, events, language=language, school_id=school_id,
        now_utc=body.now_utc, priority=body.priority,
    )
    dispatched = 0
    ids = family_inbox.notification_ids(events)
    if body.mark_dispatched and digest["allowed_now"]:
        dispatched = family_inbox.mark_dispatched(family_id, school_id, ids)
    elif body.mark_dispatched and not digest["allowed_now"]:
        family_inbox.schedule_release(
            family_id, school_id, ids, digest.get("release_at_utc"))
    digest.update({
        "status": "DISPATCHED" if dispatched else "QUEUED",
        "dispatched_count": dispatched,
        "queued_until": digest.get("release_at_utc"),
    })
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT, "family.dispatch_digest", digest["status"],
        actor=school_id, school_id=school_id,
        detail={"family_id": family_id, "language": digest["language"],
                "event_count": digest["event_count"],
                "dispatched_count": dispatched,
                "curfew_reason": digest["curfew_reason"],
                "redaction_count": digest["redaction_count"]},
    )
    return digest


@app.post("/api/v1/families/{family_id}/stage-digest", status_code=202)
def stage_family_digest_endpoint(family_id: str, request: Request,
                                 body: Optional[FamilyDigestStageRequest] = None
                                 ) -> dict[str, Any]:
    """Stage one digest for human approval. Nothing leaves the building."""
    body = body or FamilyDigestStageRequest()
    school_id = _caller_school(request)
    actor = str(getattr(request.state, "person_id", "") or "").strip() or school_id
    result = family_inbox.stage_family_digest(
        family_id, school_id, approval_store=approval_store,
        channel=body.channel, language=body.language,
        priority=body.priority, include_dispatched=body.include_dispatched,
        now_utc=body.now_utc, actor=actor,
    )
    if result["status"] == "EMPTY":
        raise HTTPException(
            status_code=409,
            detail={"code": "NO_EVENTS_PENDING",
                    "message": result["detail"],
                    "family_id": family_id},
        )
    if result["status"] == "REFUSED":
        raise HTTPException(
            status_code=409,
            detail={"code": "DIGEST_REFUSED",
                    "refusal_code": result.get("refusal_code"),
                    "message": result["detail"],
                    "family_id": family_id},
        )
    return result


@app.get("/api/v1/comms/email/status")
def email_transport_status(request: Request) -> dict[str, Any]:
    """Read-only: which provider sends approved email, and is it configured.

    Never returns a key, header, or MCP URL. Every value here is safe to show
    to a school IT department.
    """
    school_id = _caller_school(request)
    return {"status": "OK", "school_id": school_id, **mail_transport.status()}


# ---------------------------------------------------------------------------
# Attendance outreach — scan, stage for approval, reconcile the ledger
# ---------------------------------------------------------------------------

@app.get("/api/v1/attendance/issues")
def attendance_issues(request: Request,
                      school_id: Optional[str] = None,
                      since: Optional[date] = None,
                      until: Optional[date] = None,
                      grade_level: Optional[int] = None,
                      min_stage: str = "DAY_1_NOTICE",
                      channel: str = "email",
                      language: Optional[str] = None,
                      include_sen_support: bool = True,
                      include_lateness: bool = True,
                      late_threshold: Optional[int] = None,
                      limit: int = 500) -> dict[str, Any]:
    """Read-only scan of unexcused absences and lateness patterns."""
    sid = _reject_cross_school(request, school_id,
                               "GET /api/v1/attendance/issues")
    try:
        return attendance_comms.scan_attendance_issues(
            sid, since=since, until=until, grade_level=grade_level,
            min_stage=min_stage, channel=channel, language=language,
            include_sen_support=include_sen_support,
            include_lateness=include_lateness, late_threshold=late_threshold,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/attendance/stage-outreach", status_code=202)
def stage_attendance_outreach_endpoint(
    body: AttendanceStageRequest, request: Request,
) -> dict[str, Any]:
    """Stage attendance notices for human approval. Nothing leaves the building."""
    sid = _reject_cross_school(request, body.school_id,
                               "POST /api/v1/attendance/stage-outreach")
    actor = str(getattr(request.state, "person_id", "") or "").strip() or sid
    try:
        return attendance_comms.stage_attendance_outreach(
            sid, approval_store=approval_store, actor=actor,
            student_ids=body.student_ids, grade_level=body.grade_level,
            since=body.since, until=body.until, min_stage=body.min_stage,
            channel=body.channel, language=body.language,
            priority=body.priority,
            include_sen_support=body.include_sen_support,
            include_lateness=body.include_lateness,
            late_threshold=body.late_threshold,
            consolidate_family=body.consolidate_family,
            dry_run=body.dry_run, force=body.force,
            batch_label=body.batch_label,
            public_holidays=body.public_holidays, now_utc=body.now_utc,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/v1/attendance/outreach")
def attendance_outreach_list(request: Request,
                             school_id: Optional[str] = None,
                             status: Optional[str] = None,
                             student_id: Optional[int] = None,
                             batch_id: Optional[str] = None,
                             limit: int = 200) -> dict[str, Any]:
    """Read the attendance outreach ledger and its approval status."""
    sid = _reject_cross_school(request, school_id,
                               "GET /api/v1/attendance/outreach")
    return attendance_comms.list_outreach(
        sid, status=status, student_id=student_id, batch_id=batch_id,
        limit=limit,
    )


@app.get("/api/v1/attendance/calendar")
def attendance_calendar_list(request: Request,
                             school_id: Optional[str] = None,
                             since: Optional[date] = None,
                             until: Optional[date] = None,
                             kind: Optional[str] = None,
                             limit: int = 500) -> dict[str, Any]:
    """List the calendar dates the attendance scanner treats as holidays."""
    sid = _reject_cross_school(request, school_id,
                               "GET /api/v1/attendance/calendar")
    return attendance_comms.list_calendar(
        sid, since=since, until=until, kind=kind, limit=limit)


@app.post("/api/v1/attendance/calendar")
def attendance_calendar_update(body: AttendanceCalendarRequest,
                               request: Request) -> dict[str, Any]:
    """Add or remove reference calendar dates. Audited; not an outbound message."""
    sid = _reject_cross_school(request, body.school_id,
                               "POST /api/v1/attendance/calendar")
    actor = str(getattr(request.state, "person_id", "") or "").strip() or sid
    try:
        if body.action == "ADD":
            return attendance_comms.upsert_calendar_entries(
                sid, dates=body.dates, kind=body.kind, label=body.label,
                actor=actor)
        if len(body.dates) != 1:
            raise ValueError("REMOVE accepts exactly one date")
        return attendance_comms.remove_calendar_entry(
            sid, day=body.dates[0], kind=body.kind, actor=actor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Clinic (CLINIC-1) — episodes, safety gates, patterns and evidence
# ---------------------------------------------------------------------------

def _clinic_actor(request: Request) -> str:
    return str(getattr(request.state, "person_id", "") or "clinic")


def _raise_clinic(exc: clinic_service.ClinicError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.as_detail())


@app.get("/api/v1/clinic/catalog")
def clinic_catalog(request: Request) -> dict[str, Any]:
    return {"status": "OK", "school_id": _caller_school(request),
            "catalog": clinic_service.catalog()}


@app.get("/api/v1/clinic/students")
def clinic_students(request: Request, query: Optional[str] = None,
                    grade_level: Optional[int] = None,
                    limit: int = 50) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = clinic_service.search_students(
        school_id, query=query, grade_level=grade_level, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "students": rows}


@app.get("/api/v1/clinic/students/{student_id}")
def clinic_student_detail(student_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        summary = clinic_service.student_health_summary(school_id, student_id)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "OK", "school_id": school_id, **summary}


@app.put("/api/v1/clinic/students/{student_id}/profile")
def clinic_profile_upsert(student_id: int, body: ClinicProfileRequest,
                          request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "PUT /api/v1/clinic/students/{id}/profile")
    try:
        profile = clinic_service.upsert_profile(
            school_id, student_id, actor=_clinic_actor(request),
            allergies=body.allergies,
            chronic_conditions=body.chronic_conditions,
            emergency_contact_name=body.emergency_contact_name,
            emergency_contact_phone=body.emergency_contact_phone,
            notes=body.notes,
        )
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "OK", "school_id": school_id, "profile": profile}


@app.post("/api/v1/clinic/students/{student_id}/consents")
def clinic_consent_issue(student_id: int, body: ClinicConsentIssueRequest,
                         request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/students/{id}/consents")
    _ensure_consent_schema()
    try:
        issued = clinic_service.issue_medication_consent(
            school_id, student_id, medication_code=body.medication_code,
            ttl_hours=body.ttl_hours, actor=_clinic_actor(request))
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "ISSUED", "school_id": school_id, **issued}


@app.get("/api/v1/clinic/students/{student_id}/consents")
def clinic_consent_list(student_id: int, request: Request,
                        include_invalid: bool = True) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = clinic_service.list_medication_consents(
        school_id, student_id, include_invalid=include_invalid)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "consents": rows}


@app.post("/api/v1/clinic/episodes", status_code=201)
def clinic_episode_open(body: ClinicEpisodeOpenRequest,
                        request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes")
    try:
        episode = clinic_service.open_episode(
            school_id, body.student_id,
            opened_by=_clinic_actor(request),
            arrival_source=body.arrival_source,
            presenting_complaint=body.presenting_complaint,
            triage_level=body.triage_level,
            temperature_c=body.temperature_c,
            complaint_detail=body.complaint_detail,
            observations=body.observations,
        )
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "OPENED", "school_id": school_id, "episode": episode}


@app.get("/api/v1/clinic/episodes")
def clinic_episode_list(request: Request,
                        student_id: Optional[int] = None,
                        status: Optional[str] = None,
                        since: Optional[str] = None,
                        until: Optional[str] = None,
                        complaint: Optional[str] = None,
                        limit: int = 100, offset: int = 0) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = clinic_service.list_episodes(
        school_id, student_id=student_id, status=status, since=since,
        until=until, complaint=complaint, limit=limit, offset=offset,
        include_student_name=True)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "episodes": rows}


@app.get("/api/v1/clinic/episodes/{episode_id}")
def clinic_episode_detail(episode_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    episode = clinic_service.get_episode(school_id, episode_id)
    if episode is None:
        raise HTTPException(status_code=404,
                            detail=f"Clinic episode {episode_id} not found")
    return {"status": "OK", "school_id": school_id, "episode": episode}


@app.post("/api/v1/clinic/episodes/{episode_id}/observations")
def clinic_observation_add(episode_id: int, body: ClinicObservationRequest,
                           request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/observations")
    try:
        row = clinic_service.add_observation(
            school_id, episode_id, recorded_by=_clinic_actor(request),
            kind=body.kind, code=body.code, value_text=body.value_text,
            value_num=body.value_num, unit=body.unit)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "RECORDED", "school_id": school_id, "observation": row}


@app.post("/api/v1/clinic/episodes/{episode_id}/actions")
def clinic_action_add(episode_id: int, body: ClinicActionRequest,
                      request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/actions")
    try:
        if body.action_code == "medication":
            if not body.medication_code or not body.dose:
                raise clinic_service.ClinicError(
                    "ARGS_INVALID", "medication_code and dose are required",
                    status_code=422)
            result = clinic_service.stage_medication(
                school_id, episode_id, actor=_clinic_actor(request),
                medication_code=body.medication_code,
                medication_name=body.medication_name, dose=body.dose,
                route=body.route, approval_store=approval_store)
            if not result.get("allowed"):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "CLINIC_MEDICATION_REFUSED",
                        "refusal_code": result.get("refusal_code"),
                        "message": result.get("reason"),
                        "evidence": result.get("evidence", []),
                        "medication": result.get("medication"),
                    },
                )
            return {"status": "PENDING_HUMAN_APPROVAL",
                    "school_id": school_id, **result}
        row = clinic_service.add_action(
            school_id, episode_id, acted_by=_clinic_actor(request),
            action_code=body.action_code, detail=body.detail)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "RECORDED", "school_id": school_id, "action": row}


@app.post("/api/v1/clinic/episodes/{episode_id}/attendance")
def clinic_attendance_stage(episode_id: int, body: ClinicAttendanceRequest,
                            request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/attendance")
    try:
        result = clinic_service.stage_attendance_effect(
            school_id, episode_id, actor=_clinic_actor(request),
            effect=body.effect, minutes_present=body.minutes_present,
            attendance_date=body.attendance_date, approval_store=approval_store)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "PENDING_HUMAN_APPROVAL", "school_id": school_id,
            **result}


@app.post("/api/v1/clinic/episodes/{episode_id}/notify")
def clinic_notification_stage(episode_id: int, body: ClinicNotifyRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/notify")
    try:
        result = clinic_service.stage_parent_notification(
            school_id, episode_id, actor=_clinic_actor(request),
            channel=body.channel, language=body.language,
            priority=body.priority, approval_store=approval_store)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "PENDING_HUMAN_APPROVAL", "school_id": school_id,
            **result}


@app.post("/api/v1/clinic/episodes/{episode_id}/close")
def clinic_episode_close(episode_id: int, body: ClinicCloseRequest,
                         request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/close")
    try:
        episode = clinic_service.close_episode(
            school_id, episode_id, closed_by=_clinic_actor(request),
            outcome=body.outcome, disposition_reason=body.disposition_reason,
            follow_up_due=body.follow_up_due,
            safeguarding_flag=body.safeguarding_flag)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "CLOSED", "school_id": school_id, "episode": episode}


@app.post("/api/v1/clinic/episodes/{episode_id}/mark-incomplete")
def clinic_episode_incomplete(episode_id: int, body: ClinicIncompleteRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/episodes/{id}/mark-incomplete")
    try:
        episode = clinic_service.mark_incomplete(
            school_id, episode_id, actor=_clinic_actor(request),
            reason=body.reason)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "INCOMPLETE", "school_id": school_id, "episode": episode}


@app.post("/api/v1/clinic/episodes/{episode_id}/reopen")
def clinic_episode_reopen(episode_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        episode = clinic_service.reopen_episode(
            school_id, episode_id, actor=_clinic_actor(request))
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "REOPENED", "school_id": school_id, "episode": episode}


@app.get("/api/v1/clinic/patterns")
def clinic_patterns(request: Request, days: int = 30,
                    limit: int = 200) -> dict[str, Any]:
    school_id = _caller_school(request)
    return clinic_service.scan_patterns(school_id, days=days, limit=limit)


@app.get("/api/v1/clinic/followups")
def clinic_followups(request: Request, status: str = "OPEN",
                     limit: int = 100) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = clinic_service.list_followups(school_id, status=status, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "followups": rows}


@app.post("/api/v1/clinic/followups", status_code=201)
def clinic_followup_create(body: ClinicFollowupRequest,
                           request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/clinic/followups")
    try:
        row = clinic_service.create_followup(
            school_id, student_id=body.student_id, episode_id=body.episode_id,
            source=body.source, reason_code=body.reason_code, reason=body.reason,
            detail=body.detail, owner=body.owner, due_date=body.due_date,
            created_by=_clinic_actor(request))
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "CREATED", "school_id": school_id, "followup": row}


@app.post("/api/v1/clinic/followups/{followup_id}/complete")
def clinic_followup_complete(followup_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        row = clinic_service.complete_followup(
            school_id, followup_id, actor=_clinic_actor(request))
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "DONE", "school_id": school_id, "followup": row}


@app.get("/api/v1/clinic/evidence-pack")
def clinic_evidence_pack(request: Request, since: Optional[str] = None,
                         until: Optional[str] = None,
                         student_id: Optional[int] = None) -> dict[str, Any]:
    school_id = _caller_school(request)
    return clinic_service.evidence_pack(
        school_id, since=since, until=until, student_id=student_id)


@app.get("/api/v1/clinic/incidents/{episode_id}")
def clinic_incident_report(episode_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        report = clinic_service.incident_report(school_id, episode_id)
    except clinic_service.ClinicError as exc:
        _raise_clinic(exc)
    return {"status": "DRAFT_ONLY", "school_id": school_id, **report}


@app.get("/api/v1/clinic/mar")
def clinic_mar(request: Request, since: Optional[str] = None,
               until: Optional[str] = None,
               student_id: Optional[int] = None,
               limit: int = 500) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = clinic_service.medication_administration_record(
        school_id, since=since, until=until, student_id=student_id, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "records": rows}



# ---------------------------------------------------------------------------
# Grading (GRADING-1) — assessment → submission → evidence → moderation → publish
# ---------------------------------------------------------------------------

def _grading_actor(request: Request) -> str:
    return str(getattr(request.state, "person_id", "") or "grading")


def _raise_grading(exc: grading_engine.GradingError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.as_detail())


@app.post("/api/v1/grading/assessments", status_code=201)
def grading_assessment_create(body: GradingAssessmentRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/grading/assessments")
    try:
        assessment = grading_engine.create_assessment(
            school_id,
            created_by=_grading_actor(request),
            title=body.title,
            subject=body.subject,
            grade_level=body.grade_level,
            curriculum_track=body.curriculum_track,
            language=body.language,
            grade_boundaries=body.grade_boundaries,
            rubric_code=body.rubric_code,
            questions=body.questions,
            status=body.status,
        )
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"status": "CREATED", "school_id": school_id,
            "assessment": assessment}


@app.get("/api/v1/grading/assessments")
def grading_assessment_list(request: Request, subject: Optional[str] = None,
                            status: Optional[str] = None,
                            limit: int = 100) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = grading_engine.list_assessments(
        school_id, subject=subject, status=status, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "assessments": rows}


@app.get("/api/v1/grading/assessments/{assessment_id}")
def grading_assessment_detail(assessment_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    assessment = grading_engine.get_assessment(school_id, assessment_id)
    if assessment is None:
        raise HTTPException(status_code=404, detail="Assessment not found")
    submissions = grading_engine.list_submissions(
        school_id, assessment_id=assessment_id, limit=500)
    return {"status": "OK", "school_id": school_id,
            "assessment": assessment,
            "submission_count": len(submissions),
            "submissions": submissions}


@app.post("/api/v1/grading/assessments/{assessment_id}/submissions",
          status_code=201)
def grading_submission_ingest(assessment_id: int,
                              body: GradingSubmissionRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/assessments/{id}/submissions")
    try:
        submission = grading_engine.ingest_submission(
            school_id, assessment_id, student_id=body.student_id,
            external_submission_id=body.external_submission_id,
            source_system=body.source_system, answers=body.answers)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"status": "IDEMPOTENT" if submission.get("idempotent") else "RECEIVED",
            "school_id": school_id, "submission": submission}


@app.post("/api/v1/grading/assessments/{assessment_id}/import/csv")
def grading_submission_import(assessment_id: int, body: GradingCsvRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/assessments/{id}/import/csv")
    try:
        result = grading_engine.import_csv(
            school_id, assessment_id, body.csv_text,
            actor=_grading_actor(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"school_id": school_id, **result}


@app.get("/api/v1/grading/assessments/{assessment_id}/submissions")
def grading_submission_list(assessment_id: int, request: Request,
                            status: Optional[str] = None,
                            limit: int = 100) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = grading_engine.list_submissions(
        school_id, assessment_id=assessment_id, status=status, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "submissions": rows}


@app.get("/api/v1/grading/submissions/{submission_id}")
def grading_submission_detail(submission_id: int,
                              request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    submission = grading_engine.get_submission(school_id, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    return {"status": "OK", "school_id": school_id, "submission": submission}


@app.post("/api/v1/grading/submissions/{submission_id}/grade")
def grading_submission_grade(submission_id: int, request: Request,
                             force: bool = False) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        submission = grading_engine.grade_submission(
            school_id, submission_id, actor=_grading_actor(request),
            force=force)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"status": "IDEMPOTENT" if submission.get("idempotent") else "GRADED",
            "school_id": school_id, "submission": submission}


@app.post("/api/v1/grading/submissions/{submission_id}/review")
def grading_submission_review(submission_id: int,
                              body: GradingReviewRequest,
                              request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/submissions/{id}/review")
    try:
        submission = grading_engine.review_answer(
            school_id, submission_id, body.answer_id,
            reviewer=_grading_actor(request), decision=body.decision,
            new_score=body.new_score, reason=body.reason)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"status": "REVIEWED", "school_id": school_id,
            "submission": submission}


@app.post("/api/v1/grading/submissions/{submission_id}/publish")
def grading_submission_publish(submission_id: int,
                               body: GradingPublishRequest,
                               request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/submissions/{id}/publish")
    try:
        result = grading_engine.publish_submission(
            school_id, submission_id, actor=_grading_actor(request),
            approval_store=approval_store)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"school_id": school_id, **result}


@app.get("/api/v1/grading/queue")
def grading_queue(request: Request, status: str = "NEEDS_REVIEW",
                  limit: int = 100) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = grading_engine.grading_queue(school_id, status=status, limit=limit)
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "queue": rows}


@app.get("/api/v1/grading/analytics")
def grading_analytics(request: Request,
                      assessment_id: Optional[int] = None) -> dict[str, Any]:
    school_id = _caller_school(request)
    return grading_engine.analytics(school_id, assessment_id=assessment_id)


# ---------------------------------------------------------------------------
# Play #3 — grade integrity, scan triage and Alef liberator
# ---------------------------------------------------------------------------

@app.post("/api/v1/audit/scan-triage")
def scan_triage_endpoint(body: dict[str, Any], request: Request) -> dict[str, Any]:
    _caller_school(request)
    return {"status": "OK", "triage": scan_triage.evaluate_handwritten_scan(body)}


@app.post("/api/v1/audit/grade-integrity")
def grade_integrity_endpoint(body: GradeIntegrityRequest,
                             request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/audit/grade-integrity")
    submissions = []
    for row in body.submissions:
        record = dict(row)
        record.setdefault("school_id", school_id)
        submissions.append(record)
    result = grade_integrity.audit_submission_batch(
        submissions, sla_hours=body.sla_hours)
    staged: list[dict[str, Any]] = []
    if body.stage_reviews:
        for row in result["submissions"][:100]:
            if row["anomaly_status"] != "ANOMALY":
                continue
            reasons = row.get("anomaly_reasons") or []
            payload = {
                "school_id": school_id,
                "student_id": row.get("student_id"),
                "source_student_id": row.get("source_student_id"),
                "course_code": row.get("course_code"),
                "assessment_ref": row.get("assessment_ref"),
                "source_system": row.get("source_system"),
                "raw_score": row.get("raw_score"),
                "max_score": row.get("max_score"),
                "anomaly_reasons": reasons,
                "sla_due_at": row.get("sla_due_at"),
                "portal_target": "adek_esis",
            }
            action_id = approval_store.stage(
                "REVIEW_GRADE_ANOMALY", "WRITE",
                (f"Grade anomaly {', '.join(reasons)} for student "
                 f"{row.get('student_id')} in {row.get('course_code')} / "
                 f"{row.get('assessment_ref')}. Human adjudication required "
                 f"by {row.get('sla_due_at')}."),
                payload,
            )
            staged.append({
                "status": "PENDING_HUMAN_APPROVAL",
                "action": "REVIEW_GRADE_ANOMALY",
                "action_id": action_id,
                "student_id": row.get("student_id"),
                "assessment_ref": row.get("assessment_ref"),
                "anomaly_reasons": reasons,
                "sla_due_at": row.get("sla_due_at"),
            })
    result["staged_reviews"] = staged
    result["school_id"] = school_id
    return result


@app.get("/api/v1/audit/grade-benchmark")
def grade_benchmark(request: Request, source_system: Optional[str] = None,
                    limit: int = 500) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        grade_integrity.ensure_grade_schema()
        with get_pg_cursor() as (cur, _conn):
            clause = "AND source_system=%s" if source_system else ""
            params: list[Any] = [school_id]
            if source_system:
                params.append(source_system)
            params.append(max(1, min(int(limit), 2000)))
            cur.execute(
                f"SELECT submission_id, student_id, course_code, assessment_ref, "
                f"source_system, raw_score, max_score, historical_mean, "
                f"arabic_script_flag, ocr_cer_estimate, scan_legibility, "
                f"anomaly_status, adjudicated_by, adjudicated_at, created_at "
                f"FROM grade_submissions WHERE school_id=%s {clause} "
                f"ORDER BY created_at DESC LIMIT %s",
                params,
            )
            cols = [d[0] for d in cur.description]
            rows = []
            for raw in cur.fetchall():
                row = dict(zip(cols, raw))
                for key in ("raw_score", "max_score", "historical_mean",
                            "ocr_cer_estimate", "scan_legibility"):
                    if row.get(key) is not None:
                        row[key] = float(row[key])
                for key in ("adjudicated_at", "created_at"):
                    if row.get(key):
                        row[key] = row[key].isoformat()
                rows.append(row)
    except Exception as exc:
        raise HTTPException(status_code=503,
                            detail=f"Grade store unavailable: {type(exc).__name__}: {exc}")
    benchmark = grade_integrity.compute_vendor_accuracy_benchmark(rows)
    benchmark["school_id"] = school_id
    benchmark["note"] = (
        "Human adjudication scores are required before MAE / Pearson r are "
        "meaningful. Rows without a human score are excluded by the metric block."
    )
    return benchmark


@app.post("/api/v1/audit/alef-liberator-export")
def alef_liberator_export(body: AlefLiberatorRequest,
                          request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/audit/alef-liberator-export")
    rows = []
    for row in body.submissions:
        record = dict(row)
        record.setdefault("school_id", school_id)
        rows.append(record)
    export = grade_integrity.export_alef_teacher_plan(rows)
    export["school_id"] = school_id
    return export


# ---------------------------------------------------------------------------
# Play #6 — curriculum rubric engine
# ---------------------------------------------------------------------------

@app.post("/api/v1/assessments/rubrics")
def store_assessment_rubric(body: RubricStoreRequest,
                            request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/assessments/rubrics")
    raw_scheme = dict(body.raw_scheme or body.mark_scheme or {})
    if body.criteria and not raw_scheme.get("criteria"):
        raw_scheme["criteria"] = body.criteria
    if body.max_marks is not None:
        raw_scheme.setdefault("max_marks", body.max_marks)
    try:
        stored = rubric_engine.store_rubric(
            school_id, body.rubric_code, body.curriculum_track, body.subject,
            body.grade_level, raw_scheme, max_marks=body.max_marks,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit_log.record(
        audit_log.EVENT_SYNC, "assessments.rubric.store", "OK",
        actor=school_id, school_id=school_id,
        detail={"rubric_code": body.rubric_code,
                "curriculum_track": stored["curriculum_track"],
                "max_marks": stored["max_marks"]},
    )
    return {"status": "OK", "rubric": stored}


@app.post("/api/v1/assessments/evaluate-rubric")
def evaluate_assessment_rubric(body: RubricEvaluateRequest,
                               request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/assessments/evaluate-rubric")
    normalized = body.normalized_rubric or body.rubric
    if normalized is None and body.criteria:
        normalized = {
            "criteria": body.criteria,
            "curriculum_track": body.curriculum_track or "British",
        }
    if normalized is None and body.rubric_code:
        stored = rubric_engine.load_rubric(school_id, body.rubric_code)
        if stored is None:
            raise HTTPException(status_code=404,
                                detail=f"Rubric '{body.rubric_code}' not found")
        normalized = stored["normalized_rubric"]
    if not isinstance(normalized, dict) or not normalized.get("criteria"):
        raise HTTPException(
            status_code=422,
            detail="normalized_rubric with criteria or a known rubric_code is required",
        )
    evaluation = rubric_engine.evaluate_against_rubric(
        body.student_response, normalized, language=body.language)
    persisted = None
    if body.persist and body.student_id is not None:
        try:
            persisted = grade_integrity.insert_grade_submission({
                "school_id": school_id,
                "student_id": body.student_id,
                "course_code": body.course_code,
                "assessment_ref": body.assessment_ref,
                "source_system": "igcse_ib_rubric",
                "raw_score": evaluation["total_score"],
                "max_score": evaluation["max_score"],
                "anomaly_status": "CLEAN",
                "anomaly_reasons": [],
            }, school_id=school_id)
        except Exception as exc:
            persisted = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    evaluation["school_id"] = school_id
    evaluation["persisted_grade"] = persisted
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT, "assessments.evaluate_rubric", "EVALUATED",
        actor=school_id, school_id=school_id,
        detail={"student_id": body.student_id,
                "rubric_code": body.rubric_code,
                "percentage": evaluation.get("percentage"),
                "engine": evaluation.get("engine"),
                "persisted": bool(persisted and not persisted.get("error"))},
    )
    return evaluation


# ---------------------------------------------------------------------------
# Play #1 — DOM sinker execution endpoint
# ---------------------------------------------------------------------------

_SINKER_ACTION_TARGETS = {
    "SYNC_SEN_TO_ESIS_PASS": "adek_pass",
    "UPDATE_ATTENDANCE_EXCUSED": "adek_esis",
    "SYNC_VERIFIED_GRADES": "moe_spea_portal",
}


def _dispatch_dom_sinker(record: dict[str, Any], action_id: str,
                         *, html_fixture: Optional[str] = None,
                         outbox_key: Optional[str] = None) -> dict[str, Any]:
    action = record.get("action") or "SYNC_ATTENDANCE"
    payload = record.get("payload") or {}
    portal_target = (payload.get("portal_target")
                     or _SINKER_ACTION_TARGETS.get(action) or "adek_esis")
    outbox_row = action_outbox_store.start(
        str(action_id)[:16], portal_target, payload,
        idempotency_key=outbox_key or action_id)
    if outbox_row.get("status") == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "idempotent": True, "outbox_id": outbox_row["id"]}
    try:
        result = execute_dom_sink(
            action_id, portal_target, payload, html_fixture=html_fixture)
    except DOMParityMismatchError as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"DOMParityMismatchError: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": portal_target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "mismatches": exc.mismatches,
            "attempts": failed["attempts"],
        }
    except Exception as exc:
        failed = action_outbox_store.fail(
            outbox_row["id"], f"{type(exc).__name__}: {exc}")
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": portal_target,
            "outbox_id": failed["id"],
            "error": str(exc),
            "attempts": failed["attempts"],
        }
    succeeded = action_outbox_store.succeed(outbox_row["id"], result)
    return {**result, "failed": False, "simulated": False,
            "outbox_id": succeeded["id"]}


@app.get("/api/v1/sinker/preview")
def sinker_preview(request: Request, approval_id: str,
                   drift: Optional[str] = None) -> dict[str, Any]:
    """Read-only split-screen preview of a staged portal approval (M7.1).

    Resolves the staged payload against the reviewed HTML snapshot (or an
    in-memory drifted copy when ``drift`` names an M7.2 demo mutation).
    Read-only: no approval state change, no outbox row, no evidence write,
    and the committed fixture is never mutated.
    """
    record = approval_store.get(approval_id)
    if record is None:
        raise HTTPException(status_code=404,
                            detail=f"Action '{approval_id}' not found")
    _reject_cross_school(request, record.get("school_id"),
                         "GET /api/v1/sinker/preview")
    if drift and drift not in DEMO_DRIFTS:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_DRIFT",
                "message": (f"Unknown demo drift '{drift}' "
                            f"(known: {list(DEMO_DRIFTS)})."),
            },
        )
    payload = dict(record.get("payload") or {})
    portal_target = (payload.get("portal_target")
                     or _SINKER_ACTION_TARGETS.get(record.get("action") or "")
                     or "adek_esis")
    html = default_portal_html(portal_target)
    if not html.strip():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "NO_PORTAL_SNAPSHOT",
                "message": f"No reviewed HTML snapshot for '{portal_target}'.",
            },
        )
    snapshot = "reviewed-fixture"
    if drift:
        html = apply_demo_drift(html, drift)
        snapshot = f"demo-drift:{drift}"
    preview = preview_form_fields(html, portal_target, payload)
    return {
        "status": "OK",
        "approval_id": approval_id,
        "action": record.get("action"),
        "approval_status": record.get("status"),
        "portal_target": portal_target,
        "snapshot": snapshot,
        "profile_version": preview["profile_version"],
        "fields": preview["fields"],
        "unresolved": preview["unresolved"],
        "field_count": preview["field_count"],
        "save_clicked": False,
        "school_id": record.get("school_id"),
    }


@app.post("/api/v1/sinker/execute")
def sinker_execute(body: SinkerExecuteRequest, request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/sinker/execute")
    existing_approval = approval_store.get(body.action_id)
    if existing_approval is not None:
        _reject_cross_school(request, existing_approval.get("school_id"),
                             "POST /api/v1/sinker/execute")
        if existing_approval.get("status") not in {"APPROVED", "EXECUTED"}:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "APPROVAL_REQUIRED",
                    "message": (f"Action '{body.action_id}' is "
                                f"{existing_approval.get('status')} — human "
                                "approval is required before sinker execution."),
                },
            )
    # M1: direct /sinker/execute is gated behind an
    # APPROVED/EXECUTED approval_actions row.  A missing record is a
    # hard 409 — there is no unaudited write path.
    else:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "APPROVAL_REQUIRED",
                "message": (f"Action '{body.action_id}' has no approved "
                            "approval_actions record."),
            },
        )
    payload = dict(body.payload)
    payload.setdefault("school_id", school_id)
    payload["portal_target"] = body.portal_target
    if body.drift and body.drift not in DEMO_DRIFTS:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_DRIFT",
                "message": (f"Unknown demo drift '{body.drift}' "
                            f"(known: {list(DEMO_DRIFTS)})."),
            },
        )
    record = {"action": "DOM_SINK", "payload": payload}
    html_fixture = body.html_fixture or body.html_snapshot
    if body.drift:
        html_fixture = apply_demo_drift(
            html_fixture or default_portal_html(body.portal_target),
            body.drift,
        )
    result = _dispatch_dom_sinker(
        record, body.action_id,
        html_fixture=html_fixture,
        outbox_key=f"sinker:{body.action_id}:{body.portal_target}",
    )
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        "sinker.execute",
        "FAILED" if result.get("failed") else "EXECUTED",
        actor=school_id,
        school_id=school_id,
        detail={
            "action_id": body.action_id,
            "portal_target": body.portal_target,
            "drift": body.drift,
            "evidence_sha256": result.get("evidence_sha256"),
            "outbox_id": result.get("outbox_id"),
            "mismatches": result.get("mismatches", []),
            "error": result.get("error"),
        },
    )
    if result.get("failed"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "DOM_PARITY_MISMATCH",
                "message": result.get("error"),
                "mismatches": result.get("mismatches", []),
                "outbox_id": result.get("outbox_id"),
                "drift": body.drift,
                "save_clicked": False,
            },
        )
    return {**result, "status": "EXECUTED", "school_id": school_id,
            "sink_status": result.get("status")}


@app.get("/api/v1/audit/log")
def get_audit_log(request: Request,
                  school_id: Optional[str] = None,
                  since: Optional[str] = None,
                  limit: int = 200) -> dict[str, Any]:
    """Inspector's answer to 'who approved this parent letter?'.

    Returns every approval decision, side effect, sync run and auth
    rejection for one school, newest first. A caller sees its own school
    (from its API key) by default; another school's log is refused, and
    the refusal itself is recorded as an auth rejection. The
    ``unauthenticated`` bucket (bad/missing API keys) contains no client
    data and is readable by any authenticated caller.
    """
    guardrail.assert_no_write("get_audit_log")
    caller = getattr(request.state, "school_id", "default")
    target = school_id or caller
    if target != caller and target != audit_log.UNAUTHENTICATED:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action="GET /api/v1/audit/log",
            outcome="cross_school_denied",
            actor=caller,
            school_id=caller,
            detail={"requested_school_id": target},
        )
        raise HTTPException(
            status_code=403,
            detail=f"Cross-school audit query refused: key is scoped to '{caller}'",
        )
    try:
        entries = audit_log.query(target, since=since, limit=limit)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid 'since' — use an ISO date or datetime (e.g. 2026-10-01)",
        )
    return {
        "status": "OK",
        "school_id": target,
        "since": since,
        "count": len(entries),
        "entries": entries,
    }


# ---------------------------------------------------------------------------
# Graph paths (G2.9) — read-only, school-scoped
# ---------------------------------------------------------------------------

@app.get("/api/v1/graph/paths")
def graph_paths(request: Request, school_id: Optional[str] = None,
                limit: int = 150) -> dict[str, Any]:
    """Return Student → RiskFlag → Standard paths for the SPA graph viewer."""
    guardrail.assert_no_write("graph_paths")
    caller = getattr(request.state, "school_id", "default")
    target = school_id or caller
    if target != caller:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action="GET /api/v1/graph/paths",
            outcome="cross_school_denied",
            actor=caller,
            school_id=caller,
            detail={"requested_school_id": target},
        )
        raise HTTPException(
            status_code=403,
            detail=f"Cross-school graph query refused: key is scoped to '{caller}'",
        )
    capped = max(1, min(int(limit), 500))
    query = """
        MATCH (s:Student {school_id: $school_id})
        OPTIONAL MATCH (s)-[:HAS_RISK]->(rf:RiskFlag)
        OPTIONAL MATCH (rf)-[:ADDRESSED_BY]->(st:Standard)
        RETURN s, rf, st
        LIMIT $limit
    """
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    try:
        with neo4j_session() as session:
            for record in session.run(query, school_id=target, limit=capped):
                student = record["s"]
                grade = student.get("grade_level")
                student_id = f"student:{student.get('student_id')}"
                nodes.setdefault(student_id, {
                    "id": student_id,
                    "type": "Student",
                    "label": student.get("full_name") or "Student",
                    "detail": f"Grade {grade}" if grade is not None else "",
                })
                risk = record["rf"]
                if risk is None:
                    continue
                risk_type = risk.get("type") or "Risk"
                risk_id = f"risk:{risk_type}"
                nodes.setdefault(risk_id, {
                    "id": risk_id,
                    "type": "RiskFlag",
                    "label": risk_type,
                    "detail": "risk flag",
                })
                edges[(student_id, risk_id, "HAS_RISK")] = {
                    "source": student_id, "target": risk_id, "type": "HAS_RISK"}
                standard = record["st"]
                if standard is None:
                    continue
                standard_key = (standard.get("standard_code")
                                or standard.get("element_id")
                                or standard.get("heading")
                                or "standard")
                standard_id = f"standard:{standard_key}"
                nodes.setdefault(standard_id, {
                    "id": standard_id,
                    "type": "Standard",
                    "label": (standard.get("heading")
                              or standard.get("standard_code")
                              or "Policy standard"),
                    "detail": standard.get("policy_title") or "",
                })
                edges[(risk_id, standard_id, "ADDRESSED_BY")] = {
                    "source": risk_id, "target": standard_id,
                    "type": "ADDRESSED_BY"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Graph unavailable: {exc}")
    return {
        "status": "OK",
        "school_id": target,
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
    }


# ---------------------------------------------------------------------------
# AgentRun (M3) — plan, act, observe, verify, revise, propose
# ---------------------------------------------------------------------------

def _agent_services() -> AgentServices:
    return AgentServices(
        pg_cursor=get_pg_cursor,
        neo4j_session=neo4j_session,
        approval_store=approval_store,
        outbox=action_outbox_store,
        llm=llm,
        graph=GRAPH_BACKEND,
    )


# ALAN-1 Day 2 — the chat spine lives in alan/router.py, mounted here with one
# line so main.py does not grow a second endpoint surface.
app.include_router(build_alan_chat_router(_agent_services))
# Agentic Alan — durable goals, safe run events and the command-center home.
app.include_router(build_alan_agent_router(_agent_services))
# ALAN-1 Day 23 — the memory drawer: explicit, non-authoritative preferences.
# Scoped by the authenticated person; the body cannot select a tenant or actor.
app.include_router(build_alan_memory_router())
# ALAN-1 Day 11 — school-owned template management, under /api/v1/plugin.
app.include_router(build_alan_template_router())
# ALAN-1 Day 12 — circular campaigns: dry-run preview and one-approval staging.
app.include_router(build_alan_campaign_router(lambda: approval_store))
# ALAN-1 Day 14 — per-person Gmail and Calendar connect/revoke, health and
# read-only inbox/calendar previews.
app.include_router(build_alan_connector_router())
# ALAN-1 Day 15 — WhatsApp Business read-only surfaces: inbound summary,
# template draft preview, receipt counts. No send, no stage, no approve.
app.include_router(build_alan_whatsapp_router(lambda: approval_store))
# ALAN-1 Day 16 — Teams via Composio: channel read, staged messages and the
# calendar brief. Staging creates one approval; only the approval API sends.
app.include_router(build_alan_teams_router(lambda: approval_store))
# ALAN-1 Day 18 — host integration card and the bridge-refusal audit. Read-only
# for the card; the only write is an audit row. No launch endpoint lives here.
app.include_router(build_alan_host_router(HOST_CONFIG))
# ALAN-1 Day 19 — push-to-talk voice: status, session, fixture transcript turn
# and end. No approval, outbox, send or recording route.
app.include_router(build_alan_voice_router())


@app.post("/api/v1/agent/run")
def agent_run(body: AgentRunRequest, request: Request) -> dict[str, Any]:
    """Run one audited agent loop. Synchronous, bounded, zero writes."""
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/agent/run")
    idempotency_key = (request.headers.get("idempotency-key") or "").strip() or None
    if idempotency_key and len(idempotency_key) > 128:
        raise HTTPException(status_code=422,
                            detail="Idempotency-Key must be <= 128 characters")
    try:
        return run_agent(
            body.goal,
            school_id=school_id,
            services=_agent_services(),
            actor=str(getattr(request.state, "person_id", "service") or "service"),
            role=str(getattr(request.state, "role", "service") or "service"),
            permissions=frozenset(getattr(request.state, "permissions", []) or []),
            idempotency_key=idempotency_key,
        )
    except AgentGuardrailError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "AGENT_GUARDRAIL_VIOLATION",
                    "message": str(exc)},
        ) from exc


@app.get("/api/v1/agent/runs")
def agent_runs(request: Request, status: Optional[str] = None,
               limit: int = 50) -> dict[str, Any]:
    caller = _caller_school(request)
    capped = max(1, min(int(limit), 200))
    runs = agent_trace.list_runs(caller, status=status, limit=capped)
    return {"status": "OK", "school_id": caller, "count": len(runs),
            "runs": runs}


@app.get("/api/v1/agent/runs/{run_id}")
def agent_run_detail(run_id: str, request: Request) -> dict[str, Any]:
    run = agent_trace.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404,
                            detail=f"Agent run '{run_id}' not found")
    _reject_cross_school(request, run.get("school_id"),
                         "GET /api/v1/agent/runs/{run_id}")
    return run


@app.get("/api/v1/agent/tools")
def agent_tools() -> dict[str, Any]:
    return {"status": "OK", "tools": agent_tool_catalogue()}


# ---------------------------------------------------------------------------
# SPA static hosting (G2) — built by `npm --prefix web run build`
# ---------------------------------------------------------------------------

_WEB_DIST = Path(__file__).resolve().parent / "web" / "dist"
_WEB_ASSETS = _WEB_DIST / "assets"
if _WEB_ASSETS.is_dir():
    app.mount("/app/assets", StaticFiles(directory=_WEB_ASSETS), name="web-assets")


@app.get("/app", include_in_schema=False)
def spa_root() -> RedirectResponse:
    # Relative Location keeps the prefix intact behind the Gibbon reverse
    # proxy (`/alchemist/app` -> `/alchemist/app/`) and on direct `/app`.
    return RedirectResponse(url="./app/", status_code=307)


@app.get("/app/{path:path}", include_in_schema=False)
def spa(path: str = "") -> Any:
    index = _WEB_DIST / "index.html"
    if not index.is_file():
        raise HTTPException(
            status_code=404,
            detail="SPA not built. Run: npm --prefix web install && npm --prefix web run build",
        )
    return FileResponse(index)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
