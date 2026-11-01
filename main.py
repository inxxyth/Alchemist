"""MSOE Agentic Backend — FastAPI application.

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
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from neo4j import GraphDatabase
from pydantic import BaseModel, Field

from llm_client import DeterministicLLM, get_llm, parse_grade_scope
import audit_log
import roi_model
import security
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

PG_CONFIG = {
    # In Docker use host=msoe_postgres; on Windows host use localhost
    # (127.0.0.1 hangs on this machine's Postgres handshake).
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}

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

_PUBLIC_PATHS = frozenset({"/", "/health", "/docs", "/redoc", "/openapi.json",
                          "/favicon.ico", "/api/v1/host"})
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
    ("/api/v1/audit/compliance", "compliance"),
    ("/api/v1/audit/log", "audit"),
    ("/api/v1/curriculum/", "curriculum"),
    ("/api/v1/operations/substitute-dispatch", "substitutes"),
    ("/api/v1/executive/", "executive"),
    ("/api/v1/approvals", "approvals"),
    ("/api/v1/outbox", "approvals"),
    ("/api/v1/graph/", "graph"),
    ("/api/v1/roi/", "dashboard"),
    ("/api/v1/sis/status", "dashboard"),
    ("/api/v1/sis/sync", "approvals"),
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
        key = request.client.host if request.client else "unknown"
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
    origins = []
    for candidate in os.environ.get(
        "MSOE_FRAME_ANCESTORS", "http://127.0.0.1:8080 http://localhost:8080"
    ).split():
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


def get_neo4j():
    return neo4j_driver


@contextmanager
def neo4j_session():
    """Pooled Neo4j session — always closed, never left dangling."""
    session = neo4j_driver.session()
    try:
        yield session
    finally:
        session.close()


@app.on_event("startup")
def _startup() -> None:
    global neo4j_driver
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
    # Lightweight connectivity probe (NOT verify_connectivity — that can block)
    with neo4j_session() as session:
        session.run("RETURN 1 AS ok").single()


@app.on_event("shutdown")
def _shutdown() -> None:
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

    def pending(self) -> list[dict[str, Any]]:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT action_id, school_id, action, category, reason, payload, "
                    "status, created_at, resolved_at, resolution, executed_result "
                    "FROM approval_actions WHERE status = 'PENDING_HUMAN_APPROVAL' "
                    "ORDER BY created_at DESC, action_id DESC"
                )
                return [self._row_to_dict(r, cur) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_pending(self) -> list[dict[str, Any]]:
        return self.pending()

    def get(self, action_id: str) -> dict[str, Any] | None:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT action_id, school_id, action, category, reason, payload, "
                    "status, created_at, resolved_at, resolution, executed_result "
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
                executed_result: dict[str, Any] | None) -> dict[str, Any]:
        status = "EXECUTED" if resolution == "APPROVED" else "REJECTED"
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = %s, resolution = %s, "
                    "resolved_at = NOW(), executed_result = %s "
                    "WHERE action_id = %s AND status = 'PENDING_HUMAN_APPROVAL'",
                    (status, resolution,
                     json.dumps(executed_result, default=str) if executed_result is not None else None,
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
        ORDER BY (att.student_id IS NULL), s.grade_level, s.last_name
        LIMIT %s
    """
    with get_pg_cursor() as (cur, _conn):
        cur.execute(sql, (school_id, school_id, school_id, limit))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def neo4j_policy_for_risk(risk_type: str, school_id: str = "default") -> list[dict[str, Any]]:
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


def neo4j_student_risk_paths(school_id: str = "default", limit: int = 100) -> list[dict[str, Any]]:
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


def neo4j_query_paths_for_exec(grades: list[int], risk_type: str,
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
# Pydantic request / response models
# ---------------------------------------------------------------------------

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
    assertion: str = Field(..., min_length=16, max_length=8192,
                           description="base64url(payload).base64url(HMAC-SHA256)")


def _cookie_secure() -> bool:
    return os.environ.get("MSOE_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}


def _session_payload(claims: dict[str, Any], response: Response) -> dict[str, Any]:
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
    return {
        "status": "OK",
        "token": token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "expires_at": session["exp"],
        "csrf_token": security.csrf_token(secret, token),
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


@app.post(_AUTH_EXCHANGE_PATH)
@app.post("/api/v1/auth/gibbon")
def auth_launch_exchange(body: LaunchRequest, response: Response,
                         request: Request) -> dict[str, Any]:
    """Verify a single-use host assertion and issue a browser session."""
    try:
        claims = HOST_ADAPTER.verify_launch_token(body.assertion)
    except HostAdapterError as exc:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=f"{request.method} {request.url.path}",
            outcome="invalid_launch_assertion",
            actor="unknown",
            school_id=audit_log.UNAUTHENTICATED,
            detail={"path": request.url.path, "reason": str(exc)},
        )
        raise HTTPException(status_code=401,
                            detail=f"Invalid launch assertion: {exc}") from exc
    return _session_payload(claims, response)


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
        "school_id": request.state.school_id,
    }
    return _session_payload(claims, response)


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
        token = getattr(request.state, "session_token", "")
        if token:
            csrf = security.csrf_token(HOST_ADAPTER.signing_secret(), token)
    return {
        "status": "OK",
        "authenticated": True,
        "auth_kind": kind,
        "user": user,
        "permissions": permissions,
        "expires_at": expires_at,
        "csrf_token": csrf,
    }


# ---------------------------------------------------------------------------
# Service 5 — Human Approval Workflow
# ---------------------------------------------------------------------------

@app.get("/api/v1/approvals/pending")
def list_pending_approvals(action: Optional[str] = None,
                           limit: Optional[int] = None,
                           offset: int = 0) -> dict[str, Any]:
    guardrail.assert_no_write("list_pending_approvals")
    items = approval_store.list_pending()
    if action:
        items = [item for item in items if item.get("action") == action]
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


@app.get("/api/v1/approvals/{action_id}")
def approval_detail(action_id: str) -> dict[str, Any]:
    """Full approval context plus read-only host readiness checks."""
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    readiness = build_readiness(record, HOST_ADAPTER, action_outbox_store)
    payload = record.get("payload") or {}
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


def _dispatch_side_effect(record: dict[str, Any],
                          action_id: str) -> dict[str, Any]:
    """Execute the approved side effect through the configured host adapter.

    A SUCCEEDED outbox row is replay-safe: its stored result is returned and
    no adapter call is made.  Adapter failures mark the row FAILED and are
    returned to the caller rather than swallowed.
    """
    action = record["action"]
    payload = record.get("payload") or {}
    target = HOST_ADAPTER.target(action)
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
            result = HOST_ADAPTER.write_message(
                _enrich_notification_payload(payload), idempotency_key=action_id
            )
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

    caller_school = getattr(request.state, "school_id", "default")
    action_school = record.get("school_id") or caller_school or "default"
    actor = body.reviewer or caller_school

    if body.decision == "reject":
        resolved = approval_store.resolve(action_id, "REJECTED", None)
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=record["action"],
            outcome="REJECTED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id, "decision": "reject",
                    "reviewer": body.reviewer, "api_school_id": caller_school,
                    "note": body.note or "Rejected by human reviewer."},
        )
        return ApprovalExecuteResponse(
            status="REJECTED",
            action_id=action_id,
            action=record["action"],
            resolution="REJECTED",
            executed_result={"logged": True, "reviewer": body.reviewer,
                             "note": body.note or "Rejected by human reviewer."},
            message=f"Action {action_id} rejected and logged. No write performed.",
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
        detail={"action_id": action_id, "result": result},
    )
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


# ---------------------------------------------------------------------------
# Action outbox (Phase G4) — inspect failures and retry them explicitly
# ---------------------------------------------------------------------------

@app.get("/api/v1/outbox")
def list_action_outbox(status: Optional[str] = None,
                       limit: int = 100) -> dict[str, Any]:
    guardrail.assert_no_write("list_action_outbox")
    rows = action_outbox_store.list(status=status, limit=limit)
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
                "outbox_id": outbox_id, "result": result},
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


@app.get("/health")
def health() -> dict[str, Any]:
    import time as _time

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
    return {
        "status": "healthy" if (pg_ok and neo_ok and residency["allowed"]) else "degraded",
        "postgres": "connected" if pg_ok else "unavailable",
        "neo4j": "connected" if neo_ok else "unavailable",
        "data_region": residency["value"],
        "residency": residency,
        "llm": llm.status(),
    }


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


@app.post("/api/v1/audit/compliance", response_model=ComplianceResponse)
def audit_compliance(req: ComplianceRequest) -> ComplianceResponse:
    guardrail.assert_no_write("audit_compliance")

    school_id = req.school_id or "default"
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
        note_payload = {**job["note_payload"], "body": note_body}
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
def curriculum_harmonize(req: HarmonizeRequest) -> HarmonizeResponse:
    guardrail.assert_no_write("curriculum_harmonize")

    school_id = req.school_id or "default"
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

# FX.2 — subject vocabulary.  Explicitly enumerated keys only: no fuzzy
# matching, no LLM, no external config.  A variant absent from the maps is its
# own token and matches only by exact normalised equality (honest empty).
SUBJECT_ALIASES: dict[str, str] = {
    # normalised variant -> canonical token
    "math": "mathematics",
    "maths": "mathematics",
    "mathematics": "mathematics",
    "science": "science",
    "sciences": "science",
    "general science": "science",
    "physics": "physics",
    "chemistry": "chemistry",
    "biology": "biology",
    "english": "english",
    "english language": "english",
    "language arts": "english",
    "arabic": "arabic",
    "french": "french",
    "history": "history",
    "geography": "geography",
    "art": "art",
    "arts": "art",
    "visual art": "art",
    "music": "music",
    "drama": "drama",
    "computer science": "computer science",
    "computing": "computer science",
    "cs": "computer science",
    "physical education": "physical education",
    "pe": "physical education",
}

# Canonical token -> shared group (department-level fallback).  Two subjects
# match at group level only when both carry a group and the groups are equal.
SUBJECT_GROUPS: dict[str, str] = {
    "physics": "science",
    "chemistry": "science",
    "biology": "science",
    "science": "science",
    "mathematics": "mathematics",
    "statistics": "mathematics",
    "history": "humanities",
    "geography": "humanities",
    "english": "languages",
    "arabic": "languages",
    "french": "languages",
    "art": "creative",
    "music": "creative",
    "drama": "creative",
    "computer science": "computing",
    "physical education": "physical",
}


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


_SUBJECT_RULE_RANK = {"exact": 3, "alias": 2, "group": 1}


def _subject_match(needed: str, held: str) -> Optional[str]:
    """FX.2 precedence: canonical equality -> alias -> group. None = no match."""
    n_need, n_hold = _norm_ws(needed), _norm_ws(held)
    if not n_need or not n_hold:
        return None
    if n_need == n_hold:
        return "exact"
    c_need = SUBJECT_ALIASES.get(n_need, n_need)
    c_hold = SUBJECT_ALIASES.get(n_hold, n_hold)
    if c_need == c_hold:
        return "alias"
    g_need, g_hold = SUBJECT_GROUPS.get(c_need), SUBJECT_GROUPS.get(c_hold)
    if g_need is not None and g_need == g_hold:
        return "group"
    return None


@app.post("/api/v1/operations/substitute-dispatch", response_model=SubstituteResponse)
def substitute_dispatch(req: SubstituteRequest) -> SubstituteResponse:
    guardrail.assert_no_write("substitute_dispatch")

    school_id = req.school_id or "default"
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
        matched: list[dict[str, Any]] = []
        for r in cur.fetchall():
            d = dict(zip(sub_cols, r))
            best_rule: Optional[str] = None
            for subject in d["subjects"]:
                rule = _subject_match(req.subject_needed, subject)
                if rule and (best_rule is None
                             or _SUBJECT_RULE_RANK[rule] > _SUBJECT_RULE_RANK[best_rule]):
                    best_rule = rule
            if best_rule is None:
                continue
            day_rate = None if d["day_rate"] is None else float(d["day_rate"])
            matched.append(
                {
                    "staff_id": d["staff_id"],
                    "full_name": d["full_name"],
                    "email": d["email"],
                    "subjects": list(d["subjects"]),
                    "assigned": d["assigned"],
                    "max_periods": d["max_periods"],
                    "capacity_remaining": d["max_periods"] - d["assigned"],
                    "subject_match_rule": best_rule,
                    "cover_class": "agency" if d["is_agency"] else "internal",
                    "day_rate": day_rate,
                }
            )

        # FX.3 ranking ladder, deterministic: internal before agency; lower
        # day_rate (NULL last within class); larger remaining capacity;
        # full_name ASC.  Ordering only — no money language.
        matched.sort(key=lambda c: (
            1 if c["cover_class"] == "agency" else 0,
            c["day_rate"] is None,
            c["day_rate"] if c["day_rate"] is not None else 0.0,
            -c["capacity_remaining"],
            c["full_name"],
        ))
        candidates = matched[:10]

        recommended = candidates[0] if candidates else None
        recommendation_reason = None
        if recommended is not None:
            rate_part = ("no day rate" if recommended["day_rate"] is None
                         else f"day rate {recommended['day_rate']}")
            recommendation_reason = (
                f"{recommended['cover_class']} cover, "
                f"capacity {recommended['capacity_remaining']}, {rate_part}"
            )
            recommended = {**recommended, "recommendation_reason": recommendation_reason}

        # Leave request record (writes are staged as PENDING_HUMAN_APPROVAL)
        leave_payload = {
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
def executive_query(req: ExecutiveQueryRequest) -> ExecutiveQueryResponse:
    guardrail.assert_no_write("executive_query")

    school_id = req.school_id or "default"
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
def roi_report(engagement_id: str = "default",
               since: Optional[str] = None,
               service: Optional[str] = None) -> Any:
    """Aggregate what the engine automated for one engagement.

    Always returns its own assumptions and method so a principal can
    re-do the arithmetic. Reports time returned and risk coverage — never
    an invented "money saved" figure.
    """
    since_dt: Optional[datetime] = None
    if since:
        try:
            since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=422, detail="since must be ISO-8601")
    rep = roi_model.report_for(engagement_id, since=since_dt, service=service)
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
    sid = payload.school_id or school or "default"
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
    body = payload.model_dump()
    body.setdefault("school_id", payload.school_id or "default")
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
