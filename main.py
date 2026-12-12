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

import csv
import hashlib
import hmac
import io
import json
import re
import threading as _threading
import time
import traceback
import urllib.parse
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
import auth_gibbon
import clinic_service
import curfew_guard
import grading_engine
import graph_fallback
import mail_transport
import messaging
import rbac_domains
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
from alan.classroom_api import build_router as build_alan_classroom_router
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
from action_outbox import (
    OUTCOME_UNCERTAIN_ERROR,
    OUTCOME_UNCERTAIN_PREFIX,
    ActionOutbox,
    is_outcome_uncertain,
)
from approval_preflight import build_readiness
from integrations.host import (
    ALL_PERMISSIONS,
    HostAdapterError,
    create_adapter,
    load_host_config,
)
from integrations import oidc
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
import db_config
import tenant_context
from db_config import PG_APP_CONFIG, PG_CONFIG, pg_app_config  # noqa: F401  (PG_APP_CONFIG re-exported for tests/callers)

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
_OIDC_START_PATH = "/api/v1/auth/oidc/start"
_OIDC_CALLBACK_PATH = "/api/v1/auth/oidc/callback"
_AUTH_EXCHANGE_PATHS = frozenset({
    _AUTH_EXCHANGE_PATH,
    "/api/v1/auth/launch",
    "/api/v1/auth/gibbon",
    _OIDC_START_PATH,
    _OIDC_CALLBACK_PATH,
    # Password sign-in: unauthenticated by design (the password is the
    # credential) and rate-limited like the other exchanges.  Its siblings
    # /change and /set are NOT here — they require an authenticated session.
    "/api/v1/auth/password",
})
_SERVICE_SESSION_PATH = "/api/v1/auth/session"
SESSION_COOKIE = "msoe_session"

# Path -> legacy rule key.  The key names the historical permission (so logs
# and operators keep the same vocabulary) but the gate below resolves it to a
# ``domain:action`` scope.  Paths are matched in order: narrower prefixes first.
_PERMISSION_RULES: tuple[tuple[str, str], ...] = (
    # ALAN-1 surfaces. The plugin shell/chat are content reads; template and
    # campaign management are leadership policy actions.
    ("/api/v1/plugin/campaigns", "campaigns.manage"),
    ("/api/v1/plugin/templates", "templates.manage"),
    # Per-person connector routes (health/connect/revoke/connect-url in
    # alan/connector_api.py) are staff content surfaces: their handlers use
    # _require_chat, so the generic prefix below is a content read ("chat"),
    # never an IT-admin surface — system_admin is content-excluded and the
    # service key is blocked on this prefix (see _permission_satisfied).
    # There is no admin-settings route under this prefix. Inbox and calendar
    # are the caller's own per-person mailbox surfaces (handlers use
    # _require_chat and scope to the caller's account), so they keep their
    # own chat rules before it — content-excluded system_admin and the
    # service-key prefix block above still never reach them. Classroom
    # reads are roster content
    # (courses/students/coursework), so they gate on roster:read via the
    # graph rule — also declared before the broader prefix below.
    ("/api/v1/plugin/connectors/classroom", "graph"),
    ("/api/v1/plugin/connectors/inbox", "chat"),
    ("/api/v1/plugin/connectors/calendar", "chat"),
    ("/api/v1/plugin/connectors", "chat"),
    ("/api/v1/plugin", "chat"),
    ("/api/v1/chat", "chat"),
    ("/api/v1/rbac", "rbac:admin"),
    ("/api/v1/audit/compliance", "compliance"),
    ("/api/v1/audit/grade-", "grading"),
    ("/api/v1/audit/scan-triage", "compliance"),
    ("/api/v1/audit/alef-liberator-export", "grading"),
    ("/api/v1/audit/log", "audit"),
    ("/api/v1/inclusion/", "compliance"),
    ("/api/v1/grading", "grading"),
    ("/api/v1/clinic", "clinic"),
    ("/api/v1/families/", "family"),
    ("/api/v1/consent/issue", "compliance"),
    ("/api/v1/comms/whatsapp/archive-group", "family"),
    ("/api/v1/curriculum/", "grading"),
    ("/api/v1/assessments/", "grading"),
    ("/api/v1/operations/substitute-dispatch", "substitutes"),
    ("/api/v1/operations/substitute-progress", "substitutes"),
    ("/api/v1/executive/front-desk", "attendance"),
    ("/api/v1/executive/", "executive"),
    ("/api/v1/attendance", "attendance"),
    ("/api/v1/approvals", "approvals"),
    ("/api/v1/outbox", "outbox"),
    ("/api/v1/sinker/", "connector"),
    ("/api/v1/graph/", "graph"),
    ("/api/v1/roi/", "dashboard"),
    ("/api/v1/sis/status", "connector"),
    ("/api/v1/sis/sync", "connector"),
    ("/api/v1/sis/webhook", "connector"),
    ("/api/v1/agent/run", "agent.run"),
    ("/api/v1/agent/runs", "audit"),
    ("/api/v1/agent/tools", "dashboard"),
    # Agentic command-center reads are content surfaces; the endpoints enforce
    # their own tenant/actor scope.
    ("/api/v1/agent/home", "chat"),
    ("/api/v1/agent/goals", "chat"),
    ("/api/v1/agent/pulse", "chat"),
    ("/api/v1/agent/status", "chat"),
)
# Browser-session routes that need authentication but no extra permission.
_SESSION_EXEMPT_PATHS = frozenset({
    "/api/v1/me", "/api/v1/auth/logout",
    # Password self-service: any authenticated session may change its own
    # password; the set endpoint enforces its own principal/rbac:admin rule
    # in the handler (plain-English refusals), so neither takes the generic
    # leadership-only route gate.  Authentication itself is still required.
    "/api/v1/auth/password/change",
    "/api/v1/auth/password/set",
})
# The host identity card is not school content and carries no secret; it stays
# visible to a least-privilege guest session.
_SESSION_EXEMPT_PREFIXES: tuple[str, ...] = ("/api/v1/plugin/host",)

#: Special route requirements resolved by :func:`_permission_satisfied`.
_ANY_APPROVE = "__any_approve__"
_CONTENT_READ = "__content_read__"
_ANY_PROPOSE_OR_APPROVE = "__any_propose_or_approve__"
_DEFAULT_SCOPE = "policy:approve"

#: The single flat-rule -> scope translation.  ``compliance`` is the only OR
#: rule (family or policy read); everything else names one scope.
_SCOPE_BY_RULE: dict[str, Any] = {
    "campaigns.manage": "policy:approve",
    "templates.manage": "policy:approve",
    "connector": "connector:read",
    "family.approve": "family:approve",
    "rbac:admin": "rbac:admin",
    "compliance": frozenset({"family:read", "policy:read"}),
    "grading": "grading:read",
    # Teacher Sector Step 0 (§3.1): assignment management is a
    # principal/front-office surface (roster:read) that a teacher may also
    # reach to read back their own rows (grading:read).  The handler
    # re-checks the manager role for writes either way.
    "teacher_assignments": frozenset({"roster:read", "grading:read"}),
    # Teacher Sector Step 3 (§6): the daily class update sits under
    # /grading for surface cohesion but reads as family comms. Class
    # teachers hold grading:read (never family:read); front_office/VP
    # hold family:read (never grading:read). The handler re-checks the
    # caller set and class scope either way.
    "daily_class_update": frozenset({"grading:read", "family:read"}),
    "clinic": "clinic:read",
    "family": "family:read",
    "curriculum": "grading:read",
    "substitutes": "cover:read",
    "attendance": "attendance:read",
    "approvals": _ANY_APPROVE,
    "outbox": "outbox:read",
    "audit": "audit:read",
    "graph": "roster:read",
    "executive": "policy:read",
    "dashboard": "policy:read",
    "agent.run": "policy:approve",
    "chat": _CONTENT_READ,
}

#: The per-person connector surface (health/connect/revoke) is staff content,
#: not sync: a service key may call the SIS connector routes but never these
#: routes. Its propose scopes satisfy content reads by rank (decision 5:
#: ``may_read_content("service", ...)`` is True), so the chat rule alone does
#: not exclude it here — :func:`_permission_satisfied` blocks the service
#: role on this prefix explicitly. The block is prefix-scoped, not rule-wide:
#: service keys legitimately reach other chat-rule routes.
_SERVICE_BLOCKED_CONNECTORS_PREFIX = "/api/v1/plugin/connectors"

#: Roles that must never reach a content domain through a route gate even if a
#: narrow propose scope (service sync) would satisfy a read by rank.
#: The canonical set lives in auth_gibbon so the pure tests can pin it.

#: Only used when a session carries no scopes at all (a pre-A1 token).  New
#: tokens derive scopes in verify_session, and API keys always have them.
_LEGACY_FALLBACK_RULE: dict[str, str] = {
    "connector": "chat",
    "family.approve": "approvals",
    "family": "compliance",
    "grading": "curriculum",
    "outbox": "approvals",
    "agent.run": "executive",
    "unknown": "approvals",
    "attendance": "approvals",
    "rbac:admin": "approvals",
}


def _required_permission(path: str) -> Optional[str]:
    # Re-stage and proposer-withdraw are propose/approve actions, not queue
    # reads.  They are declared before the broader /approvals prefix.
    clean_path = path.rstrip("/")
    if clean_path.startswith(_SESSION_EXEMPT_PREFIXES):
        return None
    if clean_path.startswith("/api/v1/approvals/") and (
            clean_path.endswith("/restage") or clean_path.endswith("/withdraw")):
        return _ANY_PROPOSE_OR_APPROVE
    # Teacher class assignments (§3.1) sit under /grading for surface
    # cohesion but are managed by principal/front-office, who do not all
    # hold grading:read — resolve them before the broader prefix loop.
    if clean_path.startswith("/api/v1/grading/teacher-assignments"):
        return "teacher_assignments"
    # Teacher Sector Step 1 (§4): the morning register lives under
    # /grading for surface cohesion but is an attendance write, gated by
    # the attendance rule (attendance:read, satisfied by rank by
    # attendance:propose holders such as teachers).  Declared before the
    # broader /grading prefix; the handler re-checks class scope.
    if clean_path.startswith("/api/v1/grading/register"):
        return "attendance"
    # Teacher Sector Step 3 (§6): daily class update staging is a
    # family-comms propose action on a /grading path; see the
    # "daily_class_update" scope rule above.
    if clean_path.startswith("/api/v1/grading/class-update"):
        return "daily_class_update"
    # Gmail draft creation is an approver-grade family-comms action, not a
    # connector content read: front_office/VP hold family:approve, and a
    # mere content read must never suffice.  Declared before the broader
    # /plugin/connectors prefix (the handler re-checks family:approve as
    # defense in depth; this path never sends).
    if clean_path == "/api/v1/plugin/connectors/gmail/draft":
        return "family.approve"
    # Outlook draft creation is the same approver-grade family-comms action
    # as Gmail (front_office/VP hold family:approve; a content read alone
    # must never suffice).
    # Declared before the broader /plugin/connectors prefix; the handler
    # re-checks family:approve and currently refuses fail-closed (503).
    if clean_path == "/api/v1/plugin/connectors/outlook/draft":
        return "family.approve"
    for prefix, permission in _PERMISSION_RULES:
        if path.startswith(prefix):
            return permission
    # Unmapped browser routes are conservative: leadership only.
    return None if path in _SESSION_EXEMPT_PATHS else "unknown"


def _permission_satisfied(required: str, role: str,
                          permissions: Optional[list[str]],
                          scopes: Optional[list[str]],
                          path: str = "") -> bool:
    """Resolve one flat rule to its scope requirement.

    Scopes are authoritative.  The legacy flat permissions are consulted only
    when the session carried no scopes at all (an old token or an API-key
    session built before A2); they are never an alternate grant.
    """
    if (role == "service" and required == "chat"
            and str(path or "").startswith(_SERVICE_BLOCKED_CONNECTORS_PREFIX)):
        # Per-person connector routes are staff content, not sync (see the
        # constant above). Only the generic connectors prefix reaches this
        # branch: classroom/inbox/calendar/draft resolve to other rules.
        return False
    if scopes is None:
        fallback = _LEGACY_FALLBACK_RULE.get(required, required)
        return fallback in (permissions or [])
    if required == _ANY_PROPOSE_OR_APPROVE:
        if role in auth_gibbon.PROPOSAL_BLOCKED_ROLES:
            return False
        return any(
            str(scope).partition(":")[2] in {"propose", "approve"}
            for scope in scopes
        )
    requirement = _SCOPE_BY_RULE.get(required, _DEFAULT_SCOPE)
    if role in auth_gibbon.CONTENT_EXCLUDED_ROLES:
        # The IT admin never reaches a content domain, even when a narrow
        # scope would satisfy a read by rank.
        candidates = (requirement if isinstance(requirement, frozenset)
                      else {requirement})
        for candidate in candidates:
            domain = str(candidate).partition(":")[0]
            if domain in auth_gibbon.CONTENT_DOMAINS:
                return False
    if requirement == _ANY_APPROVE:
        return auth_gibbon.has_any_approve(scopes)
    if requirement == _CONTENT_READ:
        return auth_gibbon.may_read_content(role, scopes)
    if isinstance(requirement, frozenset):
        return auth_gibbon.scope_satisfies_any(scopes, requirement)
    return auth_gibbon.scope_satisfies(scopes, str(requirement))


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


def _route_gate_response(request: Request, path: str) -> Optional[JSONResponse]:
    """Enforce the scope requirement for one route.

    Shared by browser sessions and API-key sessions; there is no trusted
    bypass.  The response is a typed, plain-English audit row (Rule 10).
    """
    required = _required_permission(path)
    if not required:
        return None
    if _permission_satisfied(
            required, str(getattr(request.state, "role", "") or ""),
            getattr(request.state, "permissions", None),
            getattr(request.state, "scopes", None), path=path):
        return None
    role = str(getattr(request.state, "role", "") or "unknown")
    if required == "rbac:admin":
        detail = (
            "Only a principal or an RBAC administrator can assign roles. "
            "This session's role does not hold rbac:admin; ask a principal "
            "to make the change. Nothing was changed."
        )
    elif required == "unknown":
        detail = (
            f"This route is not available to role '{role}'. Nothing was "
            "changed. Ask a principal or administrator if you need access."
        )
    else:
        requirement = _SCOPE_BY_RULE.get(required, _DEFAULT_SCOPE)
        if isinstance(requirement, frozenset):
            needed = " or ".join(sorted(requirement))
        elif requirement in {_ANY_APPROVE, _CONTENT_READ,
                             _ANY_PROPOSE_OR_APPROVE}:
            if requirement == _ANY_APPROVE:
                needed = "an approval scope"
            elif requirement == _ANY_PROPOSE_OR_APPROVE:
                needed = "a propose or approve scope"
            else:
                needed = "a content-read scope"
        else:
            needed = str(requirement)
        detail = (
            f"Role '{role}' does not have the access this route requires "
            f"({needed}). Nothing was changed. Ask a principal or "
            "administrator if you need this area."
        )
    return _auth_rejection(
        request, 403, detail, "forbidden_permission",
        school_id=str(getattr(request.state, "school_id", "") or "default"),
        actor=str(getattr(request.state, "person_id", "") or "unknown"),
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
    # RBAC Phase C layer 1: every request starts tenant-less; the verified
    # branches below publish their school before call_next and reset after.
    tenant_context.set_tenant("")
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
        request.state.auth_source = "api_key"
        request.state.school_id = school
        request.state.role = "service"
        request.state.permissions = list(ALL_PERMISSIONS)
        request.state.scopes = list(auth_gibbon.scopes_for_role("service"))
        request.state.perm_version = auth_gibbon.DEFAULT_PERM_VERSION
        request.state.session_perm_version = auth_gibbon.DEFAULT_PERM_VERSION
        request.state.role_assigned = False
        request.state.assignment = None
        request.state.person_id = "service"
        _tenant_token = tenant_context.set_tenant(school)
        try:
            return await call_next(request)
        finally:
            tenant_context.reset_tenant(_tenant_token)

    if provided:
        school = _resolve_school_from_key(provided)
        if school is None:
            return _auth_rejection(
                request, 401, "Invalid API key", "invalid_api_key",
                actor=audit_log.key_fingerprint(provided),
            )
        request.state.auth_kind = "api_key"
        request.state.auth_source = "api_key"
        request.state.school_id = school
        request.state.role = "service"
        request.state.permissions = list(ALL_PERMISSIONS)
        # A2: the service key is a real, narrow identity.  Its scopes are
        # authoritative exactly like a browser session's; it is never an
        # alternate ALL_PERMISSIONS grant.
        request.state.scopes = list(auth_gibbon.scopes_for_role("service"))
        request.state.perm_version = auth_gibbon.DEFAULT_PERM_VERSION
        request.state.session_perm_version = auth_gibbon.DEFAULT_PERM_VERSION
        request.state.role_assigned = False
        request.state.assignment = None
        request.state.person_id = "service"
        request.state.session = None
        _tenant_token = tenant_context.set_tenant(school)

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
        denied = _route_gate_response(request, path)
        if denied is not None:
            return denied
        try:
            return await call_next(request)
        finally:
            tenant_context.reset_tenant(_tenant_token)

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
    _tenant_token = tenant_context.set_tenant(session["school_id"])
    request.state.role = session["role"]
    request.state.permissions = list(session.get("permissions", []))
    # RBAC Phase A1: verify_session derives scopes from the resolved role and
    # carries the signed claim; a legacy token without it still resolves here.
    request.state.scopes = list(
        session.get("scopes") or auth_gibbon.scopes_for_role(session["role"])
    )
    try:
        request.state.session_perm_version = max(
            1, int(session.get("perm_version")
                   or auth_gibbon.DEFAULT_PERM_VERSION)
        )
    except (TypeError, ValueError):
        request.state.session_perm_version = auth_gibbon.DEFAULT_PERM_VERSION
    request.state.perm_version = request.state.session_perm_version
    request.state.person_id = session.get("person_id", "unknown")
    request.state.session = session
    request.state.role_assigned = False
    request.state.assignment = None

    # RBAC Phase A2 — assignment overlay happens once per request, before any
    # gate.  A role changed by assign-role therefore takes effect immediately,
    # and the stale-token check below can compare the signed version with the
    # row's current version.  A lookup failure keeps the signed session role
    # (logged once by _load_role_assignment) rather than widening it.
    assignment = _load_role_assignment(
        str(session.get("person_id") or ""),
        str(session.get("school_id") or ""),
    )
    if assignment:
        request.state.assignment = assignment
        request.state.role_assigned = True
        request.state.role = assignment["role"]
        request.state.permissions = list(
            auth_gibbon.permissions_for_role(assignment["role"]))
        request.state.scopes = list(
            auth_gibbon.scopes_for_role(assignment["role"]))
        request.state.perm_version = assignment["perm_version"]

    if request.method not in {"GET", "HEAD", "OPTIONS"} and not bearer:
        provided_csrf = request.headers.get("x-msoe-csrf", "")
        if not security.verify_csrf(host_secret, token, provided_csrf):
            return _auth_rejection(
                request, 403, "Missing or invalid CSRF token", "invalid_csrf",
                school_id=session["school_id"],
                actor=str(session.get("person_id", "unknown")),
            )

    denied = _route_gate_response(request, path)
    if denied is not None:
        return denied

    try:
        return await call_next(request)
    finally:
        tenant_context.reset_tenant(_tenant_token)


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

    RBAC Phase C: query connections run as the runtime role
    (``PG_APP_CONFIG`` via ``db_config.pg_connect``), falling back to the
    migrator config when no ``MSOE_PG_APP_*`` is set.
    """
    conn = db_config.pg_connect()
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
    """Per-call connection + cursor; commit on success, rollback on error.

    The tenant GUC is issued transaction-locally as the first statement of
    every cursor block (RBAC Phase C layer 2), so RLS sees the tenant the
    middleware/worker put in ``tenant_context`` even on a connection whose
    session GUC was set at connect time.
    """
    with get_pg_conn() as conn:
        cur = conn.cursor()
        try:
            db_config.apply_tenant_guc(cur, local=True)
            yield cur, conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


@contextmanager
def get_owner_cursor():
    """Migrator/owner cursor for boot DDL only (schema, policies, grants).

    Owner connections carry no tenant GUC and (as table owner / superuser)
    bypass RLS, which is what lets additive DDL and the action_outbox
    backfill run on existing databases.  Request/worker code must not use
    this — that is the whole point of the role split.
    """
    conn = db_config.pg_connect(owner=True)
    try:
        cur = conn.cursor()
        try:
            yield cur, conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    finally:
        try:
            conn.close()
        except Exception:
            pass


CORE_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _ensure_core_schema() -> None:
    """Apply the canonical schema once to a greenfield database.

    Local compose applies ``schema.sql`` when the database is created. A
    managed host hands the app an empty database instead, so the startup
    migration would fail on ``staff`` before the app ever answered. The file is
    the same additive DDL used locally; the presence check makes it a no-op on
    every later boot. An advisory lock keeps two machines from racing the DDL.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('msoe_core_schema'))")
        cur.execute("SELECT to_regclass('public.staff')")
        if cur.fetchone()[0] is not None:
            return
        cur.execute(CORE_SCHEMA_PATH.read_text(encoding="utf-8"))
        print("[startup] applied schema.sql to a greenfield database", flush=True)


def _ensure_rbac_schema() -> None:
    """Create ``role_assignments`` on an existing or fresh database.

    Idempotent and additive by construction (``CREATE TABLE IF NOT EXISTS``).
    The boot step calls this unconditionally; the assignment endpoint calls it
    again so a test or a long-running process that skipped startup still
    converges.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_RBAC_DDL)


def _ensure_oidc_schema() -> None:
    """Create ``oidc_identities`` on an existing or fresh database.

    Same additive always-run contract as :func:`_ensure_rbac_schema`; the
    identity rows themselves are written by the future provisioner, never by
    the login route (docs/PROD-READINESS-PLAN.md §1, pre-provisioned only).
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_OIDC_DDL)


_PASSWORD_SCHEMA_ENSURED = False


def _ensure_password_schema() -> None:
    """Create ``password_accounts`` on an existing or fresh database.

    Same additive always-run contract as :func:`_ensure_rbac_schema` /
    :func:`_ensure_oidc_schema`.  Called at boot (before the RLS policy
    enumeration, so the new school_id table joins the policy set on the
    same boot) and lazily by the password endpoints for processes that
    skipped startup.
    """
    global _PASSWORD_SCHEMA_ENSURED
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_PASSWORD_DDL)
    _PASSWORD_SCHEMA_ENSURED = True


def _ensure_attendance_register_schema() -> None:
    """Add ``attendance_logs.source`` on an existing or fresh database.

    Teacher Sector Step 1 (§4): additive and always-run like
    :func:`_ensure_teacher_class_schema`, mirrored in ``schema.sql``.
    Existing rows take the ``'sis'`` default; the register, SIS sync and
    clinic writers stamp their provenance explicitly on every write.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_ATTENDANCE_REGISTER_DDL)


def _ensure_teacher_class_schema() -> None:
    """Create ``teacher_class_assignments`` on an existing or fresh database.

    Same additive always-run contract as :func:`_ensure_rbac_schema`; the
    boot step calls it before the RLS enumeration so the school_id table
    joins the policy set on the same boot, and the assignment endpoints
    call it again defensively.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_TEACHER_CLASS_DDL)


def _ensure_markbook_schema() -> None:
    """Create the Step 2a Mark Book tables on an existing/fresh database.

    Same additive always-run contract as :func:`_ensure_teacher_class_schema`;
    the boot step calls it before the RLS enumeration so the school_id
    tables join the policy set on the same boot, and the engine ensures the
    same DDL defensively on first use.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_MARKBOOK_DDL)


def _ensure_moderation_schema() -> None:
    """Create the Step 2b moderation tables on an existing/fresh database.

    Same additive always-run contract as :func:`_ensure_markbook_schema`;
    the boot step calls it before the RLS enumeration so the school_id
    tables join the policy set on the same boot, and the engine ensures the
    same DDL defensively on first use.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_MODERATION_DDL)


def _ensure_schools_schema() -> None:
    """Create the ``schools`` tenant registry on any database.

    Wave O (docs/PROD-READINESS-PLAN.md §4): additive and always-run, like
    RBAC/OIDC above, so an existing database gains the registry without
    re-applying ``schema.sql``.  ``schema.sql`` carries the same DDL for
    fresh installs only — this boot step is the migration path, never
    schema.sql alone.
    """
    with get_owner_cursor() as (cur, _conn):
        cur.execute(_SCHOOLS_DDL)


def _ensure_rls() -> None:
    """Install tenant RLS policies on every boot (RBAC Phase C layer 2).

    Always-run and idempotent like the other ``_ensure_*`` boot steps, via
    the owner connection: ``db_config.apply_rls_policies`` adds
    ``action_outbox.school_id`` + backfill, then enables a policy per table
    carrying ``school_id`` with the predicate baked from ``MSOE_RLS_MODE``
    (``off`` drops the policies instead — the rollback path).  When a
    distinct runtime role is configured (``MSOE_PG_APP_USER``) and exists,
    it is (re-)granted DML on all tables/sequences so an existing volume
    rolls the split forward without re-running the init script; a missing
    role is reported loudly, never silently created here with a guessed
    password.
    """
    with get_owner_cursor() as (cur, _conn):
        result = db_config.apply_rls_policies(cur)
        app_user = str(pg_app_config().get("user") or "")
        owner_user = str(PG_CONFIG.get("user") or "")
        if app_user and app_user != owner_user:
            if not db_config._IDENT_RE.match(app_user):
                print(f"[startup] RLS: refusing unsafe MSOE_PG_APP_USER "
                      f"{app_user!r} for grants", flush=True)
            else:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,))
                if cur.fetchone() is None:
                    print(f"[startup] RLS: runtime role {app_user!r} does not "
                          "exist; create it (scripts/init_app_role.sql) before "
                          "enabling MSOE_PG_APP_*", flush=True)
                else:
                    cur.execute(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                        f"IN SCHEMA public TO \"{app_user}\"")
                    cur.execute(
                        f"GRANT USAGE, SELECT ON ALL SEQUENCES "
                        f"IN SCHEMA public TO \"{app_user}\"")
    print(f"[startup] RLS mode={result['mode']} tables={len(result['tables'])} "
          f"outbox_backfilled={result['backfilled']}", flush=True)


class _OidcIdentityLookupError(oidc.OidcError):
    """The identity-link store could not be read; sign-in fails closed."""

    code = "OIDC_IDENTITY_STORE"


class _OidcIdentityUnknown(oidc.OidcError):
    """No provisioned identity matches this verified issuer + subject."""

    code = "OIDC_IDENTITY_UNKNOWN"


class _OidcRoleUnassigned(oidc.OidcError):
    """The identity exists but no RBAC assignment grants it a role."""

    code = "OIDC_ROLE_UNASSIGNED"


def _load_oidc_identity(issuer: str, subject: str) -> Optional[dict[str, Any]]:
    """Return the pre-provisioned identity for one verified ``(iss, sub)``.

    The lookup key is the token's verified issuer plus subject only.  Email is
    carried for display, never used to choose the school or the row.  A store
    failure raises instead of returning ``None`` so an outage can never look
    like "not provisioned" and never falls through to a session.
    """
    issuer_key = str(issuer or "").strip().rstrip("/")[:512]
    subject_key = str(subject or "").strip()[:255]
    if not issuer_key or not subject_key:
        return None
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT school_id, person_id, email FROM oidc_identities "
                "WHERE issuer = %s AND subject = %s",
                (issuer_key, subject_key),
            )
            row = cur.fetchone()
    except Exception as exc:
        raise _OidcIdentityLookupError(
            "The school's sign-in identity store is unavailable, so sign-in "
            "cannot continue. Nothing was changed; try again shortly or use "
            "host launch."
        ) from exc
    if not row:
        return None
    return {
        "school_id": str(row[0] or ""),
        "person_id": str(row[1] or ""),
        "email": str(row[2]) if row[2] else None,
    }


_ROLE_ASSIGNMENT_LOOKUP_WARNED = False


def _load_role_assignment(person_id: str, school_id: str
                          ) -> Optional[dict[str, Any]]:
    """Return the school-scoped assignment for one person, or ``None``.

    A miss (no row, table not created yet, database briefly unreachable) falls
    back to the signed session claims.  It never widens access: the session
    itself was issued from the host role map.  A lookup failure is logged once
    so a transient outage is visible without filling the log per request.
    """
    global _ROLE_ASSIGNMENT_LOOKUP_WARNED
    person = str(person_id or "").strip()[:128]
    school = str(school_id or "").strip()[:64]
    if not person or not school:
        return None
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT role, perm_version, updated_at FROM role_assignments "
                "WHERE school_id = %s AND person_id = %s",
                (school, person),
            )
            row = cur.fetchone()
    except Exception as exc:
        if not _ROLE_ASSIGNMENT_LOOKUP_WARNED:
            _ROLE_ASSIGNMENT_LOOKUP_WARNED = True
            print(f"[rbac] role assignment lookup failed; keeping signed "
                  f"session role ({type(exc).__name__})", flush=True)
        return None
    if not row:
        return None
    role = auth_gibbon.canonical_role(row[0])
    if role is None or role == "service":
        # Fail closed to the session role rather than trust a hand-edited row.
        return None
    try:
        version = max(1, int(row[1] or auth_gibbon.DEFAULT_PERM_VERSION))
    except (TypeError, ValueError):
        version = auth_gibbon.DEFAULT_PERM_VERSION
    updated = row[2]
    return {
        "role": role,
        "perm_version": version,
        "updated_at": (
            updated.isoformat() if hasattr(updated, "isoformat")
            else str(updated or "")
        ),
    }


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
    with get_owner_cursor() as (cur, _conn):
        cur.execute(
            "ALTER TABLE staff ADD COLUMN IF NOT EXISTS "
            "is_agency BOOLEAN NOT NULL DEFAULT false"
        )
        cur.execute(
            "ALTER TABLE staff ADD COLUMN IF NOT EXISTS day_rate NUMERIC(10,2)"
        )
    # RBAC Phase A1 — role assignments.  Always-run and additive so a database
    # created before this change gains the table without re-applying
    # schema.sql.  `/me` degrades to signed session claims if this fails.
    try:
        _ensure_rbac_schema()
    except Exception as exc:
        print(f"[startup] RBAC role_assignments not ensured "
              f"({type(exc).__name__})", flush=True)
    # OIDC SSO identity links.  Additive and always-run so an existing database
    # gains the table; the login route refuses (never JIT-provisions) when it
    # is empty.  A failure here is reported but never stops boot.
    try:
        _ensure_oidc_schema()
    except Exception as exc:
        print(f"[startup] OIDC oidc_identities not ensured "
              f"({type(exc).__name__})", flush=True)
    # Password sign-in accounts.  Additive and always-run, and ensured
    # BEFORE the RLS boot step below so its school_id enumeration includes
    # password_accounts on this same boot.  A failure is reported but never
    # stops boot (the password endpoint then refuses fail-closed).
    try:
        _ensure_password_schema()
    except Exception as exc:
        print(f"[startup] password_accounts not ensured "
              f"({type(exc).__name__})", flush=True)
    # Wave O tenant registry.  Additive and always-run so an existing
    # database gains `schools` without re-applying schema.sql; a failure is
    # reported but never stops boot (sandbox lookups then fail safe False).
    try:
        _ensure_schools_schema()
    except Exception as exc:
        print(f"[startup] schools registry not ensured "
              f"({type(exc).__name__})", flush=True)
    # Teacher Sector Step 0 — class assignments.  Additive and always-run
    # so an existing database gains the table without re-applying
    # schema.sql; ensured before the RLS boot step below for the same
    # reason as password_accounts.
    try:
        _ensure_teacher_class_schema()
    except Exception as exc:
        print(f"[startup] teacher_class_assignments not ensured "
              f"({type(exc).__name__})", flush=True)
    # Teacher Sector Step 2a — Mark Book mappings/suppressions.  Additive
    # and always-run so an existing database gains the tables without
    # re-applying schema.sql; ensured before the RLS boot step below for
    # the same reason as teacher_class_assignments.
    try:
        _ensure_markbook_schema()
    except Exception as exc:
        print(f"[startup] markbook tables not ensured "
              f"({type(exc).__name__})", flush=True)
    # Teacher Sector Step 2b — moderation batches/reviews.  Additive and
    # always-run so an existing database gains the tables without
    # re-applying schema.sql; ensured before the RLS boot step below for
    # the same reason as markbook tables.
    try:
        _ensure_moderation_schema()
    except Exception as exc:
        print(f"[startup] moderation tables not ensured "
              f"({type(exc).__name__})", flush=True)
    # Teacher Sector Step 1 — attendance_logs.source provenance.  Additive
    # and always-run so an existing database gains the column without
    # re-applying schema.sql; the register endpoints ensure it again
    # defensively.
    try:
        _ensure_attendance_register_schema()
    except Exception as exc:
        print(f"[startup] attendance_logs.source not ensured "
              f"({type(exc).__name__})", flush=True)
    # RBAC Phase C — tenant RLS policies (mode from MSOE_RLS_MODE, default
    # permissive; "off" here drops them).  Always-run/idempotent like the
    # steps above; a failure is loud but never stops boot (the app-level
    # school filters remain the floor, RLS is the structural backstop).
    try:
        _ensure_rls()
    except Exception as exc:
        print(f"[startup] RLS policies not ensured "
              f"({type(exc).__name__}: {exc})", flush=True)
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
    # G1 — curfew queue-and-release.  The worker claims only rows a human
    # already approved and whose 07:00 GST release instant has arrived; it is
    # on by default and a failure here never stops the API boot.
    try:
        from alan import curfew_release_worker
        curfew_release_worker.start_scheduler()
    except Exception as exc:
        print(f"[startup] curfew release worker not started "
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
    try:
        from alan import curfew_release_worker
        curfew_release_worker.stop_scheduler()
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
-- RBAC Phase A2 — domain and decider provenance.  Additive on every boot, so
-- rows staged by an older image remain readable and are derived fail-closed.
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS domain VARCHAR(32);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS created_by VARCHAR(128);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS approved_by_user_id VARCHAR(128);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS approved_by_role VARCHAR(32);
-- G1 curfew queue-and-release.  ``PENDING_RELEASE`` is a status *value*, not a
-- new enum: the column is VARCHAR and additive DDL only.  ``release_at`` is the
-- 07:00 GST instant the worker may claim; ``release_claimed_at`` makes the
-- claim atomic across workers and is the sent-guard timestamp.
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS release_at TIMESTAMPTZ;
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS deferred_reason VARCHAR(32);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS release_claimed_at TIMESTAMPTZ;
-- G3 idempotency hardening.  ``EXECUTING`` is likewise a status *value* on the
-- VARCHAR column.  ``execution_claimed_at`` stamps the atomic
-- PENDING_HUMAN_APPROVAL -> EXECUTING claim taken before dispatch, so two
-- concurrent first-time approve clicks cannot both dispatch; a claim older
-- than 15 minutes is stale and reclaimable (crash recovery).
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS execution_claimed_at TIMESTAMPTZ;
-- Teacher Sector Step 0 (§3.4): grading publish proposals expire 7 days
-- after staging; every other action keeps expires_at NULL in the pilot.
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
CREATE SEQUENCE IF NOT EXISTS approval_actions_seq START 1;
CREATE INDEX IF NOT EXISTS idx_approval_actions_status ON approval_actions (status);
CREATE INDEX IF NOT EXISTS idx_approval_actions_school  ON approval_actions (school_id);
CREATE INDEX IF NOT EXISTS idx_approval_actions_domain
    ON approval_actions (domain, status);
CREATE INDEX IF NOT EXISTS idx_approval_actions_release
    ON approval_actions (release_at) WHERE status = 'PENDING_RELEASE';
CREATE INDEX IF NOT EXISTS idx_approval_actions_expires
    ON approval_actions (expires_at) WHERE status = 'PENDING_HUMAN_APPROVAL';
"""

# RBAC Phase A1 — additive role assignments.  Applied by the always-run boot
# step (and defensively by the endpoint), not only by schema.sql, so an
# existing database gains the table without a destructive migration.
_RBAC_DDL = """
CREATE TABLE IF NOT EXISTS role_assignments (
    person_id     VARCHAR(128) NOT NULL,
    school_id     VARCHAR(64)  NOT NULL DEFAULT 'default',
    role          VARCHAR(32)  NOT NULL,
    perm_version  INTEGER      NOT NULL DEFAULT 1,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id)
);
CREATE INDEX IF NOT EXISTS idx_role_assignments_school
    ON role_assignments (school_id, role, updated_at DESC);
"""

# OIDC SSO Phase S2 — pre-provisioned identity links.  PK is the verified
# token identity (issuer + subject); the school and person are server-side
# facts written by a provisioner, never by the login route.  Additive and
# always-run (see _ensure_oidc_schema) so existing databases gain it.
_OIDC_DDL = """
CREATE TABLE IF NOT EXISTS oidc_identities (
    issuer      VARCHAR(512) NOT NULL,
    subject     VARCHAR(255) NOT NULL,
    school_id   VARCHAR(64)  NOT NULL,
    person_id   VARCHAR(128) NOT NULL,
    email       VARCHAR(320),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (issuer, subject)
);
CREATE INDEX IF NOT EXISTS idx_oidc_identities_school
    ON oidc_identities (school_id, person_id);
"""

# Per-person password accounts — password sign-in Phase P1.  The password
# proves identity only; the role still comes exclusively from
# role_assignments at login.  Additive and always-run (see
# _ensure_password_schema) so existing databases gain the table, and the RLS
# boot enumeration picks it up because it carries school_id.  Only the
# PBKDF2 hash is stored — never a password.
_PASSWORD_DDL = """
CREATE TABLE IF NOT EXISTS password_accounts (
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id       VARCHAR(128) NOT NULL,
    password_hash   TEXT         NOT NULL,
    must_change     BOOLEAN      NOT NULL DEFAULT TRUE,
    failed_attempts INTEGER      NOT NULL DEFAULT 0,
    locked_until    TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id)
);
"""

# Teacher Sector Step 1 (§4) — morning-register provenance on the day's
# single attendance_logs row.  Additive and always-run (see
# _ensure_attendance_register_schema), mirrored in schema.sql.
_ATTENDANCE_REGISTER_DDL = """
ALTER TABLE attendance_logs
    ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT 'sis';
"""

# Teacher Sector Step 0 (§3.1) — principal/front-office class assignments.
# Additive and always-run (see _ensure_teacher_class_schema), mirrored in
# schema.sql and grading_engine.GRADING_DDL.  The table is the enforcement
# source for grading class scoping; SIS enrolment cannot seed it today
# (students carries grade_level only, no class field).
_TEACHER_CLASS_DDL = """
CREATE TABLE IF NOT EXISTS teacher_class_assignments (
    school_id  VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id  VARCHAR(128) NOT NULL,
    class_ref  VARCHAR(128) NOT NULL,
    scope_kind VARCHAR(16)  NOT NULL DEFAULT 'class',
    created_by VARCHAR(128) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, class_ref, scope_kind),
    CONSTRAINT teacher_class_scope_kind_check CHECK (
        scope_kind IN ('class', 'department'))
);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_person
    ON teacher_class_assignments (school_id, person_id);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_class
    ON teacher_class_assignments (school_id, class_ref, scope_kind);
"""

# Teacher Sector Step 2a (§5.1–§5.3) — Mark Book saved column mappings and
# per-teacher quiet-check suppressions.  Additive and always-run (see
# _ensure_markbook_schema), mirrored in schema.sql and
# grading_engine.GRADING_DDL.  Mappings are teacher-local: keyed by
# (school_id, person_id, headers_fingerprint), never shared across teachers.
_MARKBOOK_DDL = """
CREATE TABLE IF NOT EXISTS markbook_mappings (
    school_id           VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id           VARCHAR(128) NOT NULL,
    headers_fingerprint VARCHAR(64)  NOT NULL,
    mapping             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    headers             JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, headers_fingerprint)
);
CREATE TABLE IF NOT EXISTS markbook_check_suppressions (
    suppression_id BIGINT       PRIMARY KEY GENERATED BY DEFAULT AS IDENTITY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id      VARCHAR(128) NOT NULL,
    check_code     VARCHAR(64)  NOT NULL,
    student_id     BIGINT,
    assessment_id  BIGINT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_markbook_suppressions_person
    ON markbook_check_suppressions (school_id, person_id, check_code);
"""

# Teacher Sector Step 2b (§5.5–§5.6) — sampled bulk moderation batches and
# their per-row review record.  Additive and always-run (see
# _ensure_moderation_schema), mirrored in schema.sql and
# grading_engine.GRADING_DDL.
_MODERATION_DDL = """
CREATE TABLE IF NOT EXISTS moderation_batches (
    batch_id           VARCHAR(64)  NOT NULL PRIMARY KEY,
    school_id          VARCHAR(64)  NOT NULL DEFAULT 'default',
    grade_level        SMALLINT     NOT NULL,
    assessment_ids     JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_by         VARCHAR(128) NOT NULL,
    status             VARCHAR(24)  NOT NULL DEFAULT 'COLLECTING',
    seed               VARCHAR(128) NOT NULL,
    total_submissions  INTEGER      NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT moderation_batches_status_check CHECK (
        status IN ('COLLECTING', 'READY', 'PUBLISH_REQUESTED'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_batches_school_grade
    ON moderation_batches (school_id, grade_level, created_at DESC);
CREATE TABLE IF NOT EXISTS moderation_reviews (
    batch_id       VARCHAR(64)  NOT NULL,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    answer_id      BIGINT       NOT NULL,
    submission_id  BIGINT       NOT NULL,
    student_id     BIGINT       NOT NULL,
    assessment_id  BIGINT       NOT NULL,
    score          NUMERIC(6,2),
    reason         VARCHAR(16)  NOT NULL,
    reviewer_id    VARCHAR(128),
    decision       VARCHAR(16),
    adjusted_score NUMERIC(6,2),
    review_note    TEXT         NOT NULL DEFAULT '',
    reviewed_at    TIMESTAMPTZ,
    PRIMARY KEY (batch_id, answer_id),
    CONSTRAINT moderation_reviews_reason_check CHECK (
        reason IN ('flagged', 'random', 'extreme')),
    CONSTRAINT moderation_reviews_decision_check CHECK (
        decision IS NULL OR decision IN ('confirm', 'adjust'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_reviews_school_batch
    ON moderation_reviews (school_id, batch_id);
"""

# Wave O tenant registry (docs/PROD-READINESS-PLAN.md §4).  One row per
# provisioned school: the sandbox flag gates every outbound dispatch, the
# timezone is the school's curfew clock basis, and policy_pack records the
# pack bound at provisioning (the env map remains the runtime resolution —
# see policy_pack.py).  Applied by the always-run boot step in
# _ensure_schools_schema, not only by schema.sql.
_SCHOOLS_DDL = """
CREATE TABLE IF NOT EXISTS schools (
    school_id    VARCHAR(64)  PRIMARY KEY,
    name         VARCHAR(256) NOT NULL DEFAULT '',
    timezone     VARCHAR(64)  NOT NULL DEFAULT 'Asia/Dubai',
    policy_pack  VARCHAR(128),
    sandbox      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
"""

_RBAC_ASSIGN_ACTION = "POST /api/v1/rbac/assign-role"

#: One column list for every approval read, so a new audit column cannot be
#: present on ``get`` but missing from ``pending``.
_APPROVAL_COLUMNS = (
    "action_id, school_id, action, category, reason, payload, status, "
    "created_at, resolved_at, resolution, executed_result, rejection_reason, "
    "domain, created_by, approved_by_user_id, approved_by_role, "
    "release_at, deferred_reason, release_claimed_at, execution_claimed_at, "
    "expires_at"
)

#: G3 — an EXECUTING claim older than this may be reclaimed by a new approve,
#: bounding rows stranded by a crash between claim and resolve.
_EXECUTION_CLAIM_STALE_AFTER = timedelta(minutes=15)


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
        # Boot DDL stays on the owner connection (Phase C role split).
        conn = db_config.pg_connect(owner=True)
        try:
            with conn.cursor() as cur:
                cur.execute(_APPROVAL_DDL)
            conn.commit()
        finally:
            conn.close()

    def stage(self, action: str, category: str, reason: str,
              payload: dict[str, Any], *,
              domain: Optional[str] = None,
              created_by: Optional[str] = None,
              expires_at: Any = None) -> str:
        """Stage a new action and return its ACT-XXXXX id.

        The domain is stamped from the same pure table execution uses.  An
        ambiguous action keeps ``domain NULL`` and is refused at execution —
        it is never guessed into a wider scope.  ``created_by`` is the person
        who staged it, used by the proposer-withdraw path; a legacy caller that
        supplies neither leaves it NULL and withdrawal stays closed.

        Teacher Sector Step 0 (§3.4): a grading publish proposal expires
        7 days after staging unless the caller stamps an explicit
        ``expires_at``.  Every other action keeps ``expires_at NULL`` in
        the pilot — expiry is not generalised beyond grading publish.
        """
        resolved_domain = rbac_domains.resolve_domain(
            action, payload, stamped=domain)
        staged_by = str(
            created_by
            or payload.get("created_by")
            or payload.get("staged_by")
            or ""
        ).strip()[:128] or None
        if expires_at is None and action == grading_engine.PUBLISH_ACTION:
            expires_at = datetime.now(timezone.utc) + timedelta(days=7)
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT nextval('approval_actions_seq')")
                seq = cur.fetchone()[0]
                action_id = f"ACT-{seq:05d}"
                cur.execute(
                    "INSERT INTO approval_actions "
                    "(action_id, school_id, action, category, reason, payload, "
                    " domain, created_by, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (action_id,
                     str(payload.get("school_id") or "default")[:64],
                     action, category, reason,
                     json.dumps(payload, default=str),
                     resolved_domain, staged_by, expires_at),
                )
            conn.commit()
            return action_id
        finally:
            conn.close()

    def expire_overdue(self, school_id: Optional[str] = None
                       ) -> list[dict[str, Any]]:
        """Lazily expire pending rows past ``expires_at`` (Step 0 §3.4).

        One conditional UPDATE moves every overdue ``PENDING_HUMAN_APPROVAL``
        row (optionally tenant-scoped) to ``EXPIRED``; rows already claimed
        or resolved are untouched, so an expired proposal can never execute
        and ``force`` cannot resurrect it.  Returns the expired rows for
        the caller's audit + submission re-stage handling.
        """
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                if school_id:
                    cur.execute(
                        "UPDATE approval_actions SET status = 'EXPIRED', "
                        "resolution = 'EXPIRED', resolved_at = NOW() "
                        "WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "AND expires_at IS NOT NULL AND expires_at <= NOW() "
                        "AND school_id = %s "
                        "RETURNING " + _APPROVAL_COLUMNS,
                        (str(school_id)[:64],),
                    )
                else:
                    cur.execute(
                        "UPDATE approval_actions SET status = 'EXPIRED', "
                        "resolution = 'EXPIRED', resolved_at = NOW() "
                        "WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "AND expires_at IS NOT NULL AND expires_at <= NOW() "
                        "RETURNING " + _APPROVAL_COLUMNS,
                    )
                rows = [self._row_to_dict(r, cur) for r in cur.fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    def expire_if_overdue(self, action_id: str) -> Optional[dict[str, Any]]:
        """Expire one pending row if overdue; return it, else None."""
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = 'EXPIRED', "
                    "resolution = 'EXPIRED', resolved_at = NOW() "
                    "WHERE action_id = %s "
                    "AND status = 'PENDING_HUMAN_APPROVAL' "
                    "AND expires_at IS NOT NULL AND expires_at <= NOW() "
                    "RETURNING " + _APPROVAL_COLUMNS,
                    (action_id,),
                )
                row = cur.fetchone()
                expired = self._row_to_dict(row, cur) if row else None
            conn.commit()
            return expired
        finally:
            conn.close()

    def register(self, action: str, payload: dict[str, Any], reason: str,
                 category: str = "WRITE", *,
                 domain: Optional[str] = None,
                 created_by: Optional[str] = None) -> dict[str, Any]:
        """Backward-compatible wrapper around :meth:`stage` returning the record."""
        action_id = self.stage(action, category, reason, payload,
                               domain=domain, created_by=created_by)
        record = self.get(action_id)
        assert record is not None
        return record

    def pending(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                if school_id:
                    cur.execute(
                        f"SELECT {_APPROVAL_COLUMNS} "
                        "FROM approval_actions WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "AND school_id = %s "
                        "ORDER BY created_at DESC, action_id DESC",
                        (str(school_id)[:64],),
                    )
                else:
                    cur.execute(
                        f"SELECT {_APPROVAL_COLUMNS} "
                        "FROM approval_actions WHERE status = 'PENDING_HUMAN_APPROVAL' "
                        "ORDER BY created_at DESC, action_id DESC"
                    )
                return [self._row_to_dict(r, cur) for r in cur.fetchall()]
        finally:
            conn.close()

    def list_pending(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        return self.pending(school_id=school_id)

    def get(self, action_id: str) -> dict[str, Any] | None:
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_APPROVAL_COLUMNS} "
                    "FROM approval_actions WHERE action_id = %s",
                    (action_id,),
                )
                row = cur.fetchone()
                return self._row_to_dict(row, cur) if row else None
        finally:
            conn.close()

    def domains_for_ids(self, action_ids: list[str]) -> dict[str, Optional[str]]:
        """Map action ids to their fail-closed domain in one query."""
        ids = [str(a) for a in action_ids if a]
        if not ids:
            return {}
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT action_id, action, payload, domain "
                    "FROM approval_actions WHERE action_id = ANY(%s)",
                    (ids,),
                )
                return {
                    str(row[0]): rbac_domains.domain_for_record({
                        "action": row[1], "payload": row[2], "domain": row[3],
                    })
                    for row in cur.fetchall()
                }
        finally:
            conn.close()

    def execute(self, action_id: str, decision: str, *,
                approved_by_user_id: Optional[str] = None,
                approved_by_role: Optional[str] = None) -> dict[str, Any]:
        """Resolve an action as APPROVED or REJECTED. Returns the updated record."""
        resolution = "APPROVED" if decision == "approve" else "REJECTED"
        return self.resolve(action_id, resolution, None,
                            approved_by_user_id=approved_by_user_id,
                            approved_by_role=approved_by_role)

    def resolve(self, action_id: str, resolution: str,
                executed_result: dict[str, Any] | None,
                *, rejection_reason: str | None = None,
                approved_by_user_id: Optional[str] = None,
                approved_by_role: Optional[str] = None,
                from_status: str = "PENDING_HUMAN_APPROVAL") -> dict[str, Any]:
        """Resolve a pending action.

        ``rejection_reason`` is the human's own note and is written **only**
        for a rejection: an approval never carries one, and the caller has
        already PII-scrubbed it.  The resolution timestamp is set here so a
        rejected action and an executed one agree on when they left the queue.

        ``approved_by_*`` records the authenticated decider for both an
        approval and a rejection.  ``COALESCE`` keeps a legacy caller that has
        no identity from erasing provenance already present.

        ``from_status`` lets the curfew release decide a row that is already
        approved and queued (``PENDING_RELEASE``); every other caller keeps the
        pending-only default.
        """
        status = "EXECUTED" if resolution == "APPROVED" else "REJECTED"
        reason = rejection_reason if status == "REJECTED" else None
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = %s, resolution = %s, "
                    "resolved_at = NOW(), executed_result = %s, "
                    "rejection_reason = %s, "
                    "approved_by_user_id = COALESCE(%s, approved_by_user_id), "
                    "approved_by_role = COALESCE(%s, approved_by_role) "
                    "WHERE action_id = %s AND status = %s",
                    (status, resolution,
                     json.dumps(executed_result, default=str) if executed_result is not None else None,
                     reason,
                     str(approved_by_user_id)[:128] if approved_by_user_id else None,
                     str(approved_by_role)[:32] if approved_by_role else None,
                     action_id, str(from_status or "")),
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

    # ------------------------------------------------------------------
    # G3 — atomic execution claim (concurrent double-click hardening)
    # ------------------------------------------------------------------

    def claim_for_execution(self, action_id: str,
                            actor_id: Optional[str] = None
                            ) -> dict[str, Any] | None:
        """Atomically claim a pending action for execution, before dispatch.

        One conditional UPDATE moves ``PENDING_HUMAN_APPROVAL`` to
        ``EXECUTING`` and stamps ``execution_claimed_at`` — there is no
        read-then-write window for two concurrent approve clicks to both
        dispatch.  The claiming actor is recorded in ``approved_by_user_id``
        (COALESCE keeps legacy NULL-actor callers from erasing provenance),
        which is what an in-progress 409 later names.

        A row already ``EXECUTING`` with a claim older than
        ``_EXECUTION_CLAIM_STALE_AFTER`` (15 minutes — a crashed attempt) is
        reclaimable by a second conditional UPDATE keyed on the exact
        previously observed claim timestamp, so two reclaimers cannot both
        win.  On a reclaim the returned dict carries transient
        ``_claim_reclaimed`` / ``_previous_claimed_at`` / ``_previous_actor``
        keys for the caller's audit row; the caller must pop them.

        Returns the claimed row, or None when another execution owns the
        action (fresh EXECUTING), it was already resolved, or it is gone.
        """
        actor = str(actor_id)[:128] if actor_id else None
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = 'EXECUTING', "
                    "execution_claimed_at = NOW(), "
                    "approved_by_user_id = COALESCE(%s, approved_by_user_id) "
                    "WHERE action_id = %s "
                    "AND status = 'PENDING_HUMAN_APPROVAL' "
                    "RETURNING " + _APPROVAL_COLUMNS,
                    (actor, action_id),
                )
                row = cur.fetchone()
                claimed = self._row_to_dict(row, cur) if row else None
                if claimed is None:
                    cur.execute(
                        "SELECT execution_claimed_at, approved_by_user_id "
                        "FROM approval_actions WHERE action_id = %s "
                        "AND status = 'EXECUTING'",
                        (action_id,),
                    )
                    prior = cur.fetchone()
                    if prior is not None:
                        prev_claimed, prev_actor = prior
                        cur.execute(
                            "UPDATE approval_actions SET status = 'EXECUTING', "
                            "execution_claimed_at = NOW(), "
                            "approved_by_user_id = COALESCE(%s, "
                            "approved_by_user_id) "
                            "WHERE action_id = %s AND status = 'EXECUTING' "
                            "AND execution_claimed_at IS NOT DISTINCT FROM %s "
                            "AND (execution_claimed_at IS NULL "
                            "     OR execution_claimed_at < NOW() - %s) "
                            "RETURNING " + _APPROVAL_COLUMNS,
                            (actor, action_id, prev_claimed,
                             _EXECUTION_CLAIM_STALE_AFTER),
                        )
                        row = cur.fetchone()
                        if row:
                            claimed = self._row_to_dict(row, cur)
                            claimed["_claim_reclaimed"] = True
                            claimed["_previous_claimed_at"] = (
                                prev_claimed.isoformat()
                                if isinstance(prev_claimed, datetime)
                                else prev_claimed)
                            claimed["_previous_actor"] = prev_actor
            conn.commit()
            return claimed
        finally:
            conn.close()

    def revert_claim(self, action_id: str) -> dict[str, Any] | None:
        """Return a claimed row to ``PENDING_HUMAN_APPROVAL`` for a human retry.

        Conditional on ``EXECUTING`` and clears the claim stamp.  The caller
        may only use this when it has proved no outbox row exists for the
        action (dispatch raised before anything reached a provider);
        otherwise the row must resolve EXECUTED with the failed result so a
        retry replays through the outbox SUCCEEDED guard instead of
        re-sending.  Returns the reverted row, or None if not EXECUTING.
        """
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions "
                    "SET status = 'PENDING_HUMAN_APPROVAL', "
                    "execution_claimed_at = NULL "
                    "WHERE action_id = %s AND status = 'EXECUTING' "
                    "RETURNING " + _APPROVAL_COLUMNS,
                    (action_id,),
                )
                row = cur.fetchone()
                reverted = self._row_to_dict(row, cur) if row else None
            conn.commit()
            return reverted
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # G1 — curfew queue and release
    # ------------------------------------------------------------------

    def defer(self, action_id: str, *, release_at: Any,
              deferred_reason: str = curfew_guard.DEFERRED_REASON,
              approved_by_user_id: Optional[str] = None,
              approved_by_role: Optional[str] = None) -> dict[str, Any]:
        """Move an approved routine action into ``PENDING_RELEASE``.

        Only a still-pending row may be deferred, so two humans approving the
        same action cannot both queue it.  Nothing is sent here: the row is a
        queue entry with a release instant and the decider's provenance.
        """
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = 'PENDING_RELEASE', "
                    "release_at = %s, deferred_reason = %s, "
                    "release_claimed_at = NULL, "
                    "approved_by_user_id = COALESCE(%s, approved_by_user_id), "
                    "approved_by_role = COALESCE(%s, approved_by_role) "
                    "WHERE action_id = %s "
                    "AND status = 'PENDING_HUMAN_APPROVAL'",
                    (release_at, str(deferred_reason or "")[:32],
                     str(approved_by_user_id)[:128]
                     if approved_by_user_id else None,
                     str(approved_by_role)[:32] if approved_by_role else None,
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

    def claim_due_for_release(self, limit: int = 20,
                              now: Optional[datetime] = None,
                              stale_after_s: int = 900) -> list[dict[str, Any]]:
        """Atomically claim due ``PENDING_RELEASE`` rows for one worker tick.

        One UPDATE stamps ``release_claimed_at`` for every row it returns.
        ``FOR UPDATE SKIP LOCKED`` plus the stamp means two workers, or two
        overlapping ticks, cannot both claim the same row.  A claim older than
        ``stale_after_s`` is re-claimable so a crashed worker cannot strand a
        row forever; the worker's outbox sent-guard still prevents a second
        provider call for a send whose outcome was never recorded.
        """
        stamp = now or datetime.now(timezone.utc)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stale_before = stamp - timedelta(seconds=max(1, int(stale_after_s)))
        batch = max(1, min(int(limit), 200))
        # Cross-school atomic claim (system/discovery only): due rows must
        # be found across every tenant before any tenant is known. The
        # curfew worker scopes each claimed record to its own school for
        # every subsequent query/dispatch.
        conn = db_config.system_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET release_claimed_at = %s "
                    "WHERE action_id IN ("
                    "  SELECT action_id FROM approval_actions "
                    "   WHERE status = 'PENDING_RELEASE' "
                    "     AND release_at IS NOT NULL AND release_at <= %s "
                    "     AND (release_claimed_at IS NULL "
                    "          OR release_claimed_at < %s) "
                    "   ORDER BY release_at, action_id "
                    "   LIMIT %s FOR UPDATE SKIP LOCKED"
                    ") RETURNING " + _APPROVAL_COLUMNS,
                    (stamp, stamp, stale_before, batch),
                )
                rows = [self._row_to_dict(row, cur) for row in cur.fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    def complete_release(self, action_id: str, executed_result: dict[str, Any],
                         *, status: str = "EXECUTED") -> dict[str, Any]:
        """Resolve a claimed release as EXECUTED (or FAILED for a failed send)."""
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET status = %s, "
                    "resolution = 'APPROVED', resolved_at = NOW(), "
                    "executed_result = %s "
                    "WHERE action_id = %s AND status = 'PENDING_RELEASE'",
                    (str(status or "EXECUTED"), json.dumps(
                        executed_result, default=str), action_id),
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

    def refuse_release(self, action_id: str, reason: str) -> dict[str, Any]:
        """Return a claimed row to the human inbox after a refused release.

        The row keeps its approved-by provenance and becomes
        ``PENDING_HUMAN_APPROVAL`` again with ``deferred_reason`` recording why
        it was not released.  Clearing ``release_at`` and the claim is what
        stops the worker retrying a gate that only a human can clear (revoked
        consent, a disconnected account).
        """
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET "
                    "status = 'PENDING_HUMAN_APPROVAL', release_at = NULL, "
                    "release_claimed_at = NULL, deferred_reason = %s "
                    "WHERE action_id = %s AND status = 'PENDING_RELEASE'",
                    (str(reason or "")[:32], action_id),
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

    def reschedule_release(self, action_id: str, release_at: Any,
                           reason: str = "CURFEW_RESCHEDULED") -> dict[str, Any]:
        """Push a claimed row to a later window without refusing it."""
        conn = db_config.pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approval_actions SET release_at = %s, "
                    "release_claimed_at = NULL, deferred_reason = %s "
                    "WHERE action_id = %s AND status = 'PENDING_RELEASE'",
                    (release_at, str(reason or "")[:32], action_id),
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

    def deferred(self, school_id: Optional[str] = None) -> list[dict[str, Any]]:
        """Rows approved and queued for a later release (read-only listing).

        The ``school_id=None`` listing is cross-school discovery and uses
        the system connection; a school-scoped listing stays on the
        runtime (tenant GUC) connection.
        """
        conn = db_config.pg_connect() if school_id else db_config.system_connect()
        try:
            with conn.cursor() as cur:
                if school_id:
                    cur.execute(
                        f"SELECT {_APPROVAL_COLUMNS} "
                        "FROM approval_actions WHERE status = 'PENDING_RELEASE' "
                        "AND school_id = %s "
                        "ORDER BY release_at, action_id",
                        (str(school_id)[:64],),
                    )
                else:
                    cur.execute(
                        f"SELECT {_APPROVAL_COLUMNS} "
                        "FROM approval_actions WHERE status = 'PENDING_RELEASE' "
                        "ORDER BY release_at, action_id"
                    )
                return [self._row_to_dict(r, cur) for r in cur.fetchall()]
        finally:
            conn.close()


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
                    reason: str = "Automatic write actions are disabled.",
                    *, created_by: Optional[str] = None) -> dict[str, Any]:
        record = approval_store.register(
            action, payload, reason, created_by=created_by)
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
    # G1: an approved routine action held until the curfew window opens.
    deferred: bool = False
    release_at: Optional[str] = None
    release_at_gst: Optional[str] = None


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
    #: P0-1: the consent namespace the WhatsApp send is staged under.  When
    #: omitted, the tenant default is resolved on the server; there is no
    #: unconsented WhatsApp staging path.
    consent_policy_slug: Optional[str] = Field(default=None, max_length=128)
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


# Teacher Sector Step 2a (§5.1–§5.3) — Mark Book import/grid requests.  The
# tenant is never taken from these bodies beyond the cross-school guard the
# other grading requests use; scope always comes from the session.
class MarkbookPreviewRequest(BaseModel):
    school_id: Optional[str] = None
    filename: str = ""
    file_base64: str = ""


class MarkbookMappingRequest(BaseModel):
    name_column: Optional[int] = None
    id_column: Optional[int] = None
    mark_column_ids: list[int] = Field(default_factory=list)


class MarkbookConfirmRowRequest(BaseModel):
    student_name: str = ""
    student_id: Any = None
    marks: dict[str, Any] = Field(default_factory=dict)
    row_index: Optional[int] = None


class MarkbookConfirmRequest(BaseModel):
    school_id: Optional[str] = None
    filename: str = ""
    headers: list[Any] = Field(default_factory=list)
    mapping: MarkbookMappingRequest = Field(
        default_factory=MarkbookMappingRequest)
    rows: list[MarkbookConfirmRowRequest] = Field(default_factory=list)
    save_mapping: bool = False
    assessment_titles: dict[str, Any] = Field(default_factory=dict)


class MarkbookDismissRequest(BaseModel):
    school_id: Optional[str] = None
    code: str = ""
    student_id: Optional[int] = None
    assessment_id: Optional[int] = None


class MarkbookCellRequest(BaseModel):
    school_id: Optional[str] = None
    submission_id: int
    answer_id: int
    score: float


# Teacher Sector Step 2b (§5.5–§5.6) — sampled moderation requests.  The
# tenant is never taken from these bodies beyond the cross-school guard
# the other grading requests use; scope and reviewer identity always come
# from the authenticated session.
class ModerationBatchCreateRequest(BaseModel):
    school_id: Optional[str] = None
    grade_level: Any = None
    grade: Any = None
    assessment_ids: list[Any] = Field(default_factory=list)
    seed: Any = None


class ModerationReviewRequest(BaseModel):
    school_id: Optional[str] = None
    answer_id: int
    decision: str = ""
    new_score: Optional[float] = None
    note: Optional[str] = None
    review_note: Optional[str] = None


class ModerationPublishRequest(BaseModel):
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
    # RBAC Phase A1 — a principal-issued role assignment is authoritative over
    # the host's role string on the next login.  The assignment is school-scoped
    # and audited; a miss falls back to the signed host claims.
    assigned = _load_role_assignment(
        str(claims.get("person_id") or ""),
        str(claims.get("school_id") or ""),
    )
    # Never trust a perm_version supplied by the host assertion; only the
    # school-scoped assignment or the baseline is authoritative.
    claims = dict(claims)
    claims["perm_version"] = (
        assigned["perm_version"] if assigned
        else auth_gibbon.DEFAULT_PERM_VERSION
    )
    if assigned:
        claims["role"] = assigned["role"]
        # Login provenance survives the assignment overlay: an OIDC or
        # password sign-in keeps its source so /me and the audit row say
        # where the identity came from, while the role itself is still the
        # assignment's.  Only this process issues "oidc"/"password"; host
        # assertions are overwritten by verify_assertion before they reach
        # here.
        if str(claims.get("role_source") or "").strip() not in (
                "oidc", "password"):
            claims["role_source"] = "session"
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
            "role_assigned": bool(assigned),
            "perm_version": session.get("perm_version"),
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
        # RBAC Phase A1 — additive session surface.  The SPA's source of truth
        # is GET /api/v1/me; these fields keep the exchange response honest too.
        "scopes": list(session.get("scopes", [])),
        "roles": [session["role"]],
        "perm_version": int(
            session.get("perm_version") or auth_gibbon.DEFAULT_PERM_VERSION
        ),
        "dept_scope": bool(session.get("dept_scope")),
        # Password sign-in: whether this login used an admin/operator-set
        # temporary password the person must change.  False for every other
        # issuance path; /me re-reads the account row for live sessions.
        "must_change_password": bool(session.get("must_change_password", False)),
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


# ---------------------------------------------------------------------------
# Per-person password sign-in (Phase P1)
#
# The password proves identity ONLY.  The session's role comes exclusively
# from role_assignments (loaded at login, then overlaid per request by the
# middleware like every other source): no assignment, no session — the same
# refusal the OIDC callback makes.  Passwords are PBKDF2-HMAC-SHA256 hashes
# (auth_gibbon.hash_password) in password_accounts; a password, hash, or
# token never reaches a response body, log line or audit row.
# ---------------------------------------------------------------------------

_PASSWORD_MIN_LENGTH = 10
_PASSWORD_MAX_FAILED_ATTEMPTS = 5
_PASSWORD_LOCK_MINUTES = 15
_PASSWORD_LOGIN_ACTION = "POST /api/v1/auth/password"
_PASSWORD_CHANGE_ACTION = "POST /api/v1/auth/password/change"
_PASSWORD_SET_ACTION = "POST /api/v1/auth/password/set"
_PASSWORD_SET_ROLES = frozenset({"principal", "headmaster", "admin"})


def _password_refusal(status_code: int, code: str, detail: str,
                      try_next: tuple[str, ...] = ()) -> HTTPException:
    """A typed password refusal that still reads as plain English (Rule 10)."""
    return HTTPException(
        status_code=status_code,
        detail={
            "status": "REFUSED",
            "code": code,
            "detail": detail,
            "try_next": list(try_next),
        },
    )


def _password_generic_login_refusal() -> HTTPException:
    """The ONE 401 body for unknown account, wrong school and wrong password.

    Identical bytes on every credential failure so the response cannot be
    used to enumerate which person_ids or schools have accounts.
    """
    return _password_refusal(
        401, "PASSWORD_LOGIN_FAILED",
        "The person identifier or password was not recognised, so sign-in "
        "did not continue. Nothing was changed. Check both and try again, "
        "or ask your administrator to reset your password.",
        ("Check your person identifier and password and try again",
         "Ask your administrator to reset your password"),
    )


def _password_audit(action: str, outcome: str, *, actor: str, school_id: str,
                    detail: Optional[dict[str, Any]] = None) -> None:
    """Audit one password step.  Person + outcome only — never a password."""
    payload: dict[str, Any] = {"person_id": str(actor or "anonymous")[:128]}
    payload.update(detail or {})
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome=outcome,
        actor=str(actor or "anonymous")[:128],
        school_id=str(school_id or audit_log.UNAUTHENTICATED)[:64],
        detail=payload,
    )


_DUMMY_PASSWORD_HASH: Optional[str] = None


def _dummy_password_hash() -> str:
    """One throwaway hash so unknown accounts pay a verify like known ones."""
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = auth_gibbon.hash_password(
            "timing-equalisation-dummy-password")
    return _DUMMY_PASSWORD_HASH


def _load_password_account(school_id: str, person_id: str
                           ) -> Optional[dict[str, Any]]:
    """Return the password account for one (school, person), or ``None``.

    Raises on a database failure so callers can fail closed with a 503
    instead of mistaking an outage for "no such account".  The tenant GUC
    is stamped from the school being looked up (pre-auth login has no
    session tenant yet), so strict RLS still scopes the read.
    """
    school = str(school_id or "").strip()[:64]
    person = str(person_id or "").strip()[:128]
    if not school or not person:
        return None
    with get_pg_cursor() as (cur, _conn):
        db_config.apply_tenant_guc(cur, school)
        cur.execute(
            "SELECT password_hash, must_change, failed_attempts, locked_until "
            "FROM password_accounts WHERE school_id = %s AND person_id = %s",
            (school, person),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "password_hash": str(row[0] or ""),
        "must_change": bool(row[1]),
        "failed_attempts": int(row[2] or 0),
        "locked_until": row[3],
    }


def _password_unavailable(action: str, *, actor: str, school_id: str,
                          outcome: str = "password_login_unavailable"
                          ) -> HTTPException:
    _password_audit(action, outcome, actor=actor, school_id=school_id)
    return _password_refusal(
        503, "PASSWORD_UNAVAILABLE",
        "Sign-in is unavailable because the school database could not be "
        "reached, so nothing was checked and no session was created. Try "
        "again in a moment; if it keeps failing, ask your IT administrator "
        "to check the database.",
        ("Try again in a moment",
         "Ask the IT administrator to check the database status"),
    )


class PasswordLoginRequest(BaseModel):
    school_id: Optional[str] = Field(
        None, max_length=64,
        description="School selector only; defaults to 'default'")
    person_id: str = Field("", max_length=128,
                           description="Person identifier from the roster")
    password: str = Field("", max_length=1024,
                          description="The person's own password")


class PasswordChangeRequest(BaseModel):
    current_password: str = Field("", max_length=1024)
    new_password: str = Field("", max_length=1024)


class PasswordSetRequest(BaseModel):
    person_id: str = Field("", max_length=128,
                           description="Person whose temporary password is set")
    temporary_password: str = Field("", max_length=1024)


def _register_password_failure(school: str, person: str) -> None:
    """Count one failed attempt; the fifth locks sign-in for 15 minutes."""
    with get_pg_cursor() as (cur, _conn):
        db_config.apply_tenant_guc(cur, school)
        cur.execute(
            "UPDATE password_accounts SET "
            "failed_attempts = CASE WHEN failed_attempts + 1 >= %s "
            "    THEN 0 ELSE failed_attempts + 1 END, "
            "locked_until = CASE WHEN failed_attempts + 1 >= %s "
            "    THEN NOW() + INTERVAL '15 minutes' ELSE locked_until END, "
            "updated_at = NOW() "
            "WHERE school_id = %s AND person_id = %s",
            (_PASSWORD_MAX_FAILED_ATTEMPTS, _PASSWORD_MAX_FAILED_ATTEMPTS,
             school, person),
        )


def _reset_password_counters(school: str, person: str) -> None:
    with get_pg_cursor() as (cur, _conn):
        db_config.apply_tenant_guc(cur, school)
        cur.execute(
            "UPDATE password_accounts SET failed_attempts = 0, "
            "locked_until = NULL, updated_at = NOW() "
            "WHERE school_id = %s AND person_id = %s",
            (school, person),
        )


@app.post("/api/v1/auth/password")
def auth_password_login(body: PasswordLoginRequest, response: Response,
                        request: Request) -> dict[str, Any]:
    """Exchange a per-person password for a session sourced ``password``.

    ``school_id`` in the body is a selector only (default ``"default"``);
    the account row it selects must exist under that school.  Unknown
    account, wrong school and wrong password all return the identical
    generic 401 (with a dummy verify for unknown accounts to blunt
    timing).  Five failures lock the account for 15 minutes (423, even
    with the correct password).  A correct password with no
    role_assignments row is refused 403 and issues no session.
    """
    school = str(body.school_id or "default").strip()[:64] or "default"
    person = str(body.person_id or "").strip()[:128]
    password = str(body.password or "")
    _tenant_token = tenant_context.set_tenant(school)
    try:
        if not _PASSWORD_SCHEMA_ENSURED:
            _ensure_password_schema()
        if not person or not password:
            auth_gibbon.verify_password(password, _dummy_password_hash())
            _password_audit(_PASSWORD_LOGIN_ACTION, "password_login_failed",
                            actor=person or "anonymous", school_id=school)
            raise _password_generic_login_refusal()
        try:
            account = _load_password_account(school, person)
        except Exception as exc:
            raise _password_unavailable(
                _PASSWORD_LOGIN_ACTION, actor=person, school_id=school,
            ) from exc
        if account is None:
            auth_gibbon.verify_password(password, _dummy_password_hash())
            _password_audit(_PASSWORD_LOGIN_ACTION, "password_login_failed",
                            actor=person, school_id=school)
            raise _password_generic_login_refusal()
        locked_until = account["locked_until"]
        if locked_until is not None:
            if getattr(locked_until, "tzinfo", None) is None:
                locked_until = locked_until.replace(tzinfo=timezone.utc)
            if locked_until > datetime.now(timezone.utc):
                _password_audit(_PASSWORD_LOGIN_ACTION, "password_login_locked",
                                actor=person, school_id=school)
                raise _password_refusal(
                    423, "PASSWORD_LOCKED",
                    "This sign-in is temporarily locked after too many "
                    "failed password attempts, so sign-in did not continue "
                    "even though the password may be right. Wait about 15 "
                    "minutes and try again, or ask your administrator to "
                    "reset your password.",
                    ("Wait about 15 minutes and try again",
                     "Ask your administrator to reset your password"),
                )
        if not auth_gibbon.verify_password(password, account["password_hash"]):
            try:
                _register_password_failure(school, person)
            except Exception as exc:
                raise _password_unavailable(
                    _PASSWORD_LOGIN_ACTION, actor=person, school_id=school,
                ) from exc
            _password_audit(_PASSWORD_LOGIN_ACTION, "password_login_failed",
                            actor=person, school_id=school)
            raise _password_generic_login_refusal()
        try:
            _reset_password_counters(school, person)
        except Exception as exc:
            raise _password_unavailable(
                _PASSWORD_LOGIN_ACTION, actor=person, school_id=school,
            ) from exc
        # The password proved identity; the role comes only from the
        # assignment.  Same fail-closed refusal as OIDC: no assignment,
        # no session.
        assignment = _load_role_assignment(person, school)
        if assignment is None:
            _password_audit(_PASSWORD_LOGIN_ACTION, "password_login_unassigned",
                            actor=person, school_id=school)
            raise _password_refusal(
                403, "PASSWORD_ROLE_UNASSIGNED",
                "Sign-in worked, but no role has been assigned to this "
                "person at this school, so no session was created. Ask "
                "your principal or IT administrator to assign a role, "
                "then sign in again.",
                ("Ask a principal or IT administrator to assign a role",
                 "Sign in again once the role is assigned"),
            )
        claims: dict[str, Any] = {
            "person_id": person,
            "role": assignment["role"],
            "role_source": "password",
            "school_id": school,
            "perm_version": assignment["perm_version"],
            "must_change_password": bool(account["must_change"]),
        }
        try:
            return _session_payload(
                claims, response, action=_PASSWORD_LOGIN_ACTION)
        except Exception as exc:
            raise _password_refusal(
                503, "PASSWORD_SESSION_UNAVAILABLE",
                "The password was accepted, but a session could not be "
                "created because sign-in is not fully configured. Nothing "
                "was changed. Ask your IT administrator to finish the "
                "sign-in configuration, then try again.",
                ("Ask the IT administrator to check sign-in configuration",
                 "Try again once configuration is complete"),
            ) from exc
    finally:
        tenant_context.reset_tenant(_tenant_token)


@app.post("/api/v1/auth/password/change")
def auth_password_change(body: PasswordChangeRequest,
                         request: Request) -> dict[str, Any]:
    """Change the caller's own password.  Requires their signed-in session.

    The current password is re-verified against the account row; the new
    password must be at least 10 characters.  A successful change clears
    ``must_change`` (the live ``/me`` row read is what notices, not the
    stale session claim).
    """
    school = str(getattr(request.state, "school_id", "default")
                 or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128]
    if getattr(request.state, "auth_kind", "") != "session" or not actor:
        _password_audit(_PASSWORD_CHANGE_ACTION, "password_change_failed",
                        actor=actor or "anonymous", school_id=school)
        raise _password_refusal(
            403, "PASSWORD_CHANGE_FORBIDDEN",
            "You must be signed in with your own account before changing "
            "your password, and nothing was changed. Sign in, then try "
            "again.",
            ("Sign in with your own account first",),
        )
    if not _PASSWORD_SCHEMA_ENSURED:
        _ensure_password_schema()
    try:
        account = _load_password_account(school, actor)
    except Exception as exc:
        raise _password_unavailable(
            _PASSWORD_CHANGE_ACTION, actor=actor, school_id=school,
            outcome="password_change_unavailable",
        ) from exc
    if account is None:
        _password_audit(_PASSWORD_CHANGE_ACTION, "password_change_failed",
                        actor=actor, school_id=school)
        raise _password_refusal(
            403, "PASSWORD_NOT_SET",
            "No password is set for this account, so there is no current "
            "password to check and nothing was changed. Ask your "
            "administrator to set a temporary password for you, then sign "
            "in and change it.",
            ("Ask your administrator to set a temporary password",
             "Sign in with the temporary password, then change it here"),
        )
    if not auth_gibbon.verify_password(
            str(body.current_password or ""), account["password_hash"]):
        _password_audit(_PASSWORD_CHANGE_ACTION, "password_change_failed",
                        actor=actor, school_id=school)
        raise _password_refusal(
            401, "PASSWORD_CURRENT_INCORRECT",
            "Your current password was not recognised, so your password "
            "was not changed. Type the password you signed in with and "
            "try again, or ask your administrator to reset it.",
            ("Type your current sign-in password and try again",
             "Ask your administrator to reset your password"),
        )
    new_password = str(body.new_password or "")
    if len(new_password) < _PASSWORD_MIN_LENGTH:
        _password_audit(_PASSWORD_CHANGE_ACTION, "password_change_failed",
                        actor=actor, school_id=school)
        raise _password_refusal(
            400, "PASSWORD_TOO_SHORT",
            f"Your new password is shorter than {_PASSWORD_MIN_LENGTH} "
            "characters, so nothing was changed. Choose a longer password "
            "and try again.",
            (f"Use at least {_PASSWORD_MIN_LENGTH} characters",),
        )
    try:
        with get_pg_cursor() as (cur, _conn):
            db_config.apply_tenant_guc(cur, school)
            cur.execute(
                "UPDATE password_accounts SET password_hash = %s, "
                "must_change = FALSE, failed_attempts = 0, "
                "locked_until = NULL, updated_at = NOW() "
                "WHERE school_id = %s AND person_id = %s",
                (auth_gibbon.hash_password(new_password), school, actor),
            )
    except Exception as exc:
        raise _password_unavailable(
            _PASSWORD_CHANGE_ACTION, actor=actor, school_id=school,
            outcome="password_change_unavailable",
        ) from exc
    _password_audit(_PASSWORD_CHANGE_ACTION, "password_changed",
                    actor=actor, school_id=school)
    return {
        "status": "OK",
        "must_change_password": False,
        "detail": "Your password was changed. Use the new password next "
                  "time you sign in.",
    }


@app.post("/api/v1/auth/password/set")
def auth_password_set(body: PasswordSetRequest,
                      request: Request) -> dict[str, Any]:
    """Set a temporary password for someone else at the caller's school.

    The caller must hold the principal/headmaster/admin role or the
    ``rbac:admin`` scope, in a signed-in session; tenant comes from that
    session only.  Setting your own password here is refused — self-service
    is ``/password/change``.  The account is created/updated with
    ``must_change=TRUE`` and any lockout cleared.
    """
    school = str(getattr(request.state, "school_id", "default")
                 or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128]
    caller_role = str(getattr(request.state, "role", "") or "")
    scopes = set(getattr(request.state, "scopes", []) or [])
    target = str(body.person_id or "").strip()[:128]

    def _set_denied(status: int, code: str, detail: str,
                    try_next: tuple[str, ...]) -> HTTPException:
        _password_audit(_PASSWORD_SET_ACTION, "password_set_denied",
                        actor=actor or "anonymous", school_id=school,
                        detail={"target_person_id": target})
        return _password_refusal(status, code, detail, try_next)

    if getattr(request.state, "auth_kind", "") != "session" or not actor:
        raise _set_denied(
            403, "PASSWORD_SET_FORBIDDEN",
            "You must be signed in with your own account before setting "
            "someone's password, and nothing was changed. Sign in, then "
            "try again.",
            ("Sign in with your own account first",),
        )
    if caller_role not in _PASSWORD_SET_ROLES and "rbac:admin" not in scopes:
        raise _set_denied(
            403, "PASSWORD_SET_FORBIDDEN",
            "Only a principal, headmaster, admin or RBAC administrator "
            "can set a person's temporary password, and nothing was "
            "changed. Ask a principal to set it.",
            ("Ask a principal or RBAC administrator to set the password",),
        )
    if not target:
        raise _set_denied(
            400, "PERSON_ID_REQUIRED",
            "A person identifier is required, and nothing was changed. "
            "Pass the person_id shown in the school roster and try again.",
            ("Open the roster to copy the person_id",),
        )
    if target == actor:
        raise _set_denied(
            403, "PASSWORD_SET_SELF_FORBIDDEN",
            "You cannot set your own password here, and nothing was "
            "changed. Use the change-password action in your own signed-in "
            "session instead.",
            ("Use the change-password action for your own password",),
        )
    temporary = str(body.temporary_password or "")
    if len(temporary) < _PASSWORD_MIN_LENGTH:
        raise _set_denied(
            400, "PASSWORD_TOO_SHORT",
            f"The temporary password is shorter than {_PASSWORD_MIN_LENGTH} "
            "characters, so nothing was changed. Choose a longer temporary "
            "password and try again.",
            (f"Use at least {_PASSWORD_MIN_LENGTH} characters",),
        )
    if not _PASSWORD_SCHEMA_ENSURED:
        _ensure_password_schema()
    try:
        with get_pg_cursor() as (cur, _conn):
            db_config.apply_tenant_guc(cur, school)
            cur.execute(
                "INSERT INTO password_accounts "
                "(school_id, person_id, password_hash, must_change, "
                " failed_attempts, locked_until, updated_at) "
                "VALUES (%s, %s, %s, TRUE, 0, NULL, NOW()) "
                "ON CONFLICT (school_id, person_id) DO UPDATE SET "
                "password_hash = EXCLUDED.password_hash, "
                "must_change = TRUE, failed_attempts = 0, "
                "locked_until = NULL, updated_at = NOW()",
                (school, target, auth_gibbon.hash_password(temporary)),
            )
    except Exception as exc:
        raise _password_unavailable(
            _PASSWORD_SET_ACTION, actor=actor, school_id=school,
            outcome="password_set_unavailable",
        ) from exc
    _password_audit(_PASSWORD_SET_ACTION, "password_set",
                    actor=actor, school_id=school,
                    detail={"target_person_id": target,
                            "must_change_password": True})
    return {
        "status": "OK",
        "person_id": target,
        "school_id": school,
        "must_change_password": True,
        "detail": f"A temporary password was set for {target}. They must "
                  "change it at their next sign-in.",
    }


# ---------------------------------------------------------------------------
# OIDC SSO — Google Workspace / Microsoft Entra ID
# (docs/PROD-READINESS-PLAN.md §1, Phase S1 + S2)
#
# Both routes are in ``_AUTH_EXCHANGE_PATHS``: unauthenticated by design,
# rate-limited like the host exchange, and never reachable with an existing
# session as authority.  The authorization code, state and tokens stay out of
# every response body, log line and audit row.
# ---------------------------------------------------------------------------

_OIDC_STATE_COOKIE = "msoe_oidc_state"
_OIDC_DISCOVERY_CACHE = oidc.DiscoveryCache()
_OIDC_JWKS_CACHE = oidc.JwksCache()
#: Per-process single-use guard for the signed state's ``jti``.  A multi-worker
#: deployment should inject a shared store; the IdP's single-use authorization
#: code remains the backstop until then.
_OIDC_REPLAY_GUARD = oidc.MemoryReplayGuard()


def _oidc_audit(request: Request, outcome: str, *, provider: str = "",
                school_id: str = audit_log.UNAUTHENTICATED,
                actor: str = "anonymous",
                detail: Optional[dict[str, Any]] = None) -> None:
    """Audit one OIDC step.  Never carries a code, state or token value."""
    payload: dict[str, Any] = {"provider": str(provider or "")[:32]}
    payload.update(detail or {})
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=f"{request.method} {request.url.path}",
        outcome=outcome,
        actor=str(actor or "anonymous")[:128],
        school_id=str(school_id or audit_log.UNAUTHENTICATED)[:64],
        detail=payload,
    )


def _oidc_status(exc: oidc.OidcError) -> int:
    """Map a typed OIDC refusal to an HTTP status (plain-English body)."""
    code = str(getattr(exc, "code", "OIDC_ERROR"))
    if code.startswith("OIDC_STATE"):
        return 400
    if code.startswith("OIDC_TOKEN"):
        return 401
    if code in {
        "OIDC_UNKNOWN_TENANT", "OIDC_UNKNOWN_ISSUER", "OIDC_EMAIL_UNVERIFIED",
        "OIDC_IDENTITY_UNKNOWN", "OIDC_ROLE_UNASSIGNED", "OIDC_PROVIDER_ERROR",
    }:
        return 403
    if code in {"OIDC_IDENTITY_STORE", "OIDC_DEPENDENCY_MISSING"}:
        return 503
    if code in {"OIDC_PROVIDER", "OIDC_RETURN_TO"}:
        return 400
    if isinstance(exc, oidc.DiscoveryError):
        return 502
    if isinstance(exc, oidc.OidcConfigError):
        return 503
    return 400


def _oidc_refusal(exc: oidc.OidcError, request: Request, *, provider: str,
                  school_id: str = audit_log.UNAUTHENTICATED,
                  actor: str = "anonymous") -> HTTPException:
    """Audit + return a typed refusal that still reads as plain English."""
    code = str(getattr(exc, "code", "OIDC_ERROR"))
    message = str(exc) or (
        "Sign-in could not be completed. Start it again from the school's "
        "sign-in page."
    )
    if code in {"OIDC_IDENTITY_UNKNOWN", "OIDC_ROLE_UNASSIGNED"}:
        try_next = (
            "Ask your principal or IT administrator to provision your account "
            "and assign a role",
            "Sign in again after the role is assigned",
        )
    elif code in {"OIDC_UNKNOWN_TENANT", "OIDC_UNKNOWN_ISSUER",
                  "OIDC_EMAIL_UNVERIFIED"}:
        try_next = (
            "Ask your IT administrator to link your organisation to a school",
            "Sign in with your school account",
        )
    elif code.startswith(("OIDC_STATE", "OIDC_TOKEN")):
        try_next = (
            "Start the sign-in again from the school's sign-in page",
            "Ask your IT administrator if it keeps failing",
        )
    else:
        try_next = (
            "Ask your IT administrator to finish the SSO configuration",
            "Use host launch or an API key in the meantime",
        )
    _oidc_audit(
        request, "oidc_refused", provider=provider, school_id=school_id,
        actor=actor, detail={"code": code, "reason": message[:200]},
    )
    return HTTPException(
        status_code=_oidc_status(exc),
        detail={
            "status": "REFUSED",
            "code": code,
            "detail": message,
            "try_next": list(try_next),
        },
    )


def _oidc_redirect_uri(config: oidc.ProviderConfig, request: Request) -> str:
    """Choose one exact allowlisted redirect URI for this sign-in attempt.

    The allowlist is the authority.  A single entry is used as-is; otherwise
    the request's own origin is preferred, then the first entry that targets
    the callback path.  Nothing is ever constructed outside the allowlist.
    """
    candidates = config.redirect_uris
    if len(candidates) == 1:
        return config.require_redirect_uri(candidates[0])
    origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    proposed = origin + _OIDC_CALLBACK_PATH
    for candidate in candidates:
        if candidate == proposed:
            return config.require_redirect_uri(candidate)
    for candidate in candidates:
        if urllib.parse.urlparse(candidate).path == _OIDC_CALLBACK_PATH:
            return config.require_redirect_uri(candidate)
    raise oidc.OidcConfigError(
        "No configured OIDC redirect URI points at the sign-in callback.",
        code="OIDC_REDIRECT_CONFIG",
    )


def _oidc_return_to(value: Optional[str]) -> str:
    """Re-validate the signed post-login path: relative and same-origin only."""
    target = str(value or "").strip()
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/"
    if "\\" in target or any(ord(char) < 0x20 for char in target):
        return "/"
    parsed = urllib.parse.urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return "/"
    return target


@app.get(_OIDC_START_PATH)
def oidc_start(request: Request, provider: str = "",
               return_to: Optional[str] = None) -> RedirectResponse:
    """Begin Google/Entra sign-in: discovery, PKCE, nonce and signed state.

    The browser leaves with a redirect and an HttpOnly state cookie scoped to
    the callback path.  Misconfiguration is a typed, audited refusal — never a
    500 and never a half-built redirect.
    """
    provider_name = str(provider or "").strip().lower()[:32]
    try:
        config = oidc.provider_from_env(provider_name)
        state_secret = oidc.state_secret_from_env()
        discovery = _OIDC_DISCOVERY_CACHE.get(config)
        redirect_uri = _oidc_redirect_uri(config, request)
        login = oidc.start_login(
            config,
            discovery,
            state_secret=state_secret,
            redirect_uri=redirect_uri,
            return_to=return_to,
        )
    except oidc.OidcError as exc:
        raise _oidc_refusal(exc, request, provider=provider_name) from exc
    response = RedirectResponse(login.authorization_url, status_code=302)
    # Short-lived, path-scoped, HttpOnly and Secure.  SameSite=Lax still lets
    # the IdP's top-level redirect back arrive with the cookie.
    response.set_cookie(
        _OIDC_STATE_COOKIE,
        login.state_cookie,
        max_age=oidc.STATE_TTL_S,
        httponly=True,
        secure=True,
        samesite="lax",
        path=_OIDC_CALLBACK_PATH,
    )
    _oidc_audit(
        request, "oidc_started", provider=config.name,
        detail={
            "redirect_uri": redirect_uri,
            "return_to": bool(str(return_to or "").strip()),
        },
    )
    return response


@app.get(_OIDC_CALLBACK_PATH)
def oidc_callback(request: Request, provider: str = "", code: str = "",
                  state: str = "", error: str = "",
                  error_description: str = "") -> RedirectResponse:
    """Finish sign-in and issue the normal session cookie.

    Order is deliberate: state/cookie first, then code exchange, then ID-token
    verification (signature, issuer, audience, expiry, nonce), then tenant
    resolution from the server-side allowlist, then the pre-provisioned
    identity and its role assignment.  Any failure is audited and issues no
    session.
    """
    provider_name = str(provider or "").strip().lower()[:32]
    school_id = audit_log.UNAUTHENTICATED
    actor = "anonymous"
    try:
        if error:
            safe_error = re.sub(r"[^a-z0-9_]", "", str(error).lower())[:64]
            raise oidc.OidcError(
                "The identity provider did not complete the sign-in"
                + (f" ({safe_error})" if safe_error else "")
                + ". Start the sign-in again.",
                code="OIDC_PROVIDER_ERROR",
            )
        config = oidc.provider_from_env(provider_name)
        state_secret = oidc.state_secret_from_env()
        state_cookie = request.cookies.get(_OIDC_STATE_COOKIE, "")
        if not state_cookie:
            raise oidc.StateError(
                "This browser has no sign-in in progress (the state cookie "
                "is missing). Start the sign-in again.",
                code="OIDC_STATE_MISSING",
            )
        discovery = _OIDC_DISCOVERY_CACHE.get(config)
        callback = oidc.finish_login(
            config,
            state=state,
            state_cookie=state_cookie,
            state_secret=state_secret,
            replay_guard=_OIDC_REPLAY_GUARD,
        )
        tokens = oidc.exchange_code(
            config,
            discovery,
            code=code,
            code_verifier=callback.code_verifier,
            redirect_uri=callback.redirect_uri,
        )
        claims = oidc.verify_id_token(
            str(tokens.get("id_token") or ""),
            config=config,
            discovery=discovery,
            expected_nonce=callback.nonce,
            jwks_cache=_OIDC_JWKS_CACHE,
        )
        # Tenancy: verified issuer + Entra tid / Google hd allowlist only.
        # Email and its domain are never consulted here.
        resolution = oidc.resolve_tenant(claims, oidc.tenant_rules_from_env())
        school_id = resolution.school_id
        identity = _load_oidc_identity(
            resolution.issuer, str(claims.get("sub") or "")
        )
        if identity is None or identity["school_id"] != school_id:
            # Same refusal for "unknown" and "known elsewhere" so the response
            # cannot be used to enumerate other schools' identities.
            raise _OidcIdentityUnknown(
                "This account is not provisioned at this school. Nothing was "
                "changed. Ask your IT administrator to add your identity, "
                "then sign in again."
            )
        actor = identity["person_id"]
        assignment = _load_role_assignment(actor, school_id)
        if assignment is None:
            raise _OidcRoleUnassigned(
                "Sign-in worked, but no role has been assigned to this "
                "account at this school, so no session was created. Ask your "
                "principal or IT administrator to assign a role, then sign in "
                "again."
            )
    except oidc.OidcError as exc:
        raise _oidc_refusal(
            exc, request, provider=provider_name, school_id=school_id,
            actor=actor,
        ) from exc

    session_claims: dict[str, Any] = {
        "person_id": identity["person_id"],
        "role": assignment["role"],
        "role_source": "oidc",
        "school_id": school_id,
        "perm_version": assignment["perm_version"],
    }
    display_name = claims.get("name")
    if isinstance(display_name, str) and display_name.strip():
        session_claims["name"] = display_name.strip()[:120]
    # Display only, and only when it is a server fact or a verified claim.
    email = identity.get("email") or (
        claims.get("email") if claims.get("email_verified") is True else None
    )
    if isinstance(email, str) and email.strip():
        session_claims["email"] = email.strip()[:320]

    response = RedirectResponse(
        _oidc_return_to(callback.return_to), status_code=303
    )
    response.delete_cookie(_OIDC_STATE_COOKIE, path=_OIDC_CALLBACK_PATH)
    try:
        # Same issuance path as host launch: HttpOnly cookie, Bearer token,
        # CSRF derivation, assignment overlay and the session audit row.
        _session_payload(
            session_claims, response,
            action="GET /api/v1/auth/oidc/callback",
        )
    except HostAdapterError as exc:
        raise _oidc_refusal(
            oidc.OidcConfigError(
                "The session signing key is not configured, so no session was "
                "issued. Ask your IT administrator to finish the SSO "
                "configuration.",
                code="OIDC_SESSION_CONFIG",
            ),
            request, provider=provider_name, school_id=school_id, actor=actor,
        ) from exc
    return response


@app.get("/api/v1/me")
def whoami(request: Request) -> dict[str, Any]:
    kind = getattr(request.state, "auth_kind", "")
    csrf = None
    role = str(getattr(request.state, "role", "") or "")
    scopes = list(getattr(request.state, "scopes", []) or [])
    permissions = list(getattr(request.state, "permissions", []) or [])
    perm_version = int(
        getattr(request.state, "perm_version",
                auth_gibbon.DEFAULT_PERM_VERSION)
    )
    this_assignment = getattr(request.state, "assignment", None)
    role_assigned = bool(getattr(request.state, "role_assigned", False))
    if kind == "api_key":
        session = None
        user = {
            "person_id": "service",
            "name": "Service integration",
            "email": None,
            "role": role,
            "school_id": request.state.school_id,
        }
        roles = [role] if role else []
        expires_at = None
        role_source = "session"
        host_role = ""
    else:
        session = getattr(request.state, "session", None) or {}
        user = {
            "person_id": session.get("person_id", ""),
            "name": session.get("name") or session.get("person_id", ""),
            "email": session.get("email"),
            "role": role,
            "school_id": session.get("school_id", ""),
        }
        roles = [role] if role else []
        expires_at = session.get("exp")
        role_source = session.get("role_source", "session")
        host_role = session.get("host_role", "")
        token = getattr(request.state, "session_token", "")
        if token:
            csrf = security.csrf_token(HOST_ADAPTER.signing_secret(), token)
    # Password sign-in: must_change is read live from the account row (the
    # signed claim goes stale the moment the person changes password), and
    # only for password-sourced sessions.  Service keys and legacy
    # host/OIDC sessions are always False.  A lookup failure falls back to
    # the signed claim rather than hiding a required change.
    must_change_password = False
    if kind != "api_key" and str(role_source or "") == "password":
        session_person = str((session or {}).get("person_id") or "")
        session_school = str((session or {}).get("school_id") or "default")
        try:
            account = _load_password_account(session_school, session_person)
            must_change_password = bool(
                account["must_change"]) if account else False
        except Exception:
            must_change_password = bool(
                (session or {}).get("must_change_password", False))
    # Middleware already applied the assignment overlay once this request; /me
    # reads that state rather than issuing a second lookup, so the response and
    # every route gate agree on the effective role and version.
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
        # Legacy flat permissions stay for back-compat during the transition.
        "permissions": permissions,
        # RBAC Phase A1/A2 — frontend source of truth.
        "scopes": scopes,
        "roles": roles,
        "perm_version": perm_version,
        "dept_scope": role in auth_gibbon.DEPT_SCOPED_ROLES,
        "role_assigned": role_assigned,
        "assignment_updated_at": (
            this_assignment["updated_at"] if this_assignment else None
        ),
        "expires_at": expires_at,
        "csrf_token": csrf,
        "must_change_password": must_change_password,
    }


# ---------------------------------------------------------------------------
# RBAC Phase A1/A2 — role assignment and execution freshness
# ---------------------------------------------------------------------------

def _require_fresh_perm_version(request: Request, *, endpoint: str,
                                school_id: Optional[str] = None,
                                actor: Optional[str] = None) -> None:
    """Refuse a sensitive action when the session predates a role change.

    Decision 7: ``perm_version`` is checked on execute/batch/retry/restage/
    assign-role.  The middleware has already overlaid the current assignment,
    so this compares the signed session version with the row's current version.
    Nothing is executed and the refusal is audited in plain English.
    """
    if not bool(getattr(request.state, "role_assigned", False)):
        return
    try:
        session_version = int(
            getattr(request.state, "session_perm_version",
                    auth_gibbon.DEFAULT_PERM_VERSION)
        )
    except (TypeError, ValueError):
        session_version = auth_gibbon.DEFAULT_PERM_VERSION
    try:
        current_version = int(
            getattr(request.state, "perm_version",
                    auth_gibbon.DEFAULT_PERM_VERSION)
        )
    except (TypeError, ValueError):
        current_version = auth_gibbon.DEFAULT_PERM_VERSION
    if session_version >= current_version:
        return
    school = str(
        school_id or getattr(request.state, "school_id", "") or "default"
    )[:64]
    who = str(
        actor or getattr(request.state, "person_id", "") or "unknown"
    )[:128]
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=endpoint,
        outcome="stale_perm_version",
        actor=who,
        school_id=school,
        detail={
            "session_perm_version": session_version,
            "current_perm_version": current_version,
            "role": str(getattr(request.state, "role", "") or ""),
            "path": request.url.path,
        },
    )
    raise HTTPException(
        status_code=403,
        detail={
            "status": "REFUSED",
            "code": "PERM_VERSION_STALE",
            "detail": (
                "Your role or permissions changed after this session was "
                "issued. Nothing was executed. Sign in again (or refresh the "
                "page) to pick up the new role, then retry."
            ),
            "try_next": (
                "Refresh the page or sign in again",
                "Ask a principal to confirm your current role",
            ),
            "session_perm_version": session_version,
            "current_perm_version": current_version,
        },
    )


class RoleAssignmentRequest(BaseModel):
    person_id: str = Field("", max_length=128,
                           description="Person identifier from the host/SIS")
    role: str = Field("", max_length=64,
                      description="Canonical role name (teacher, nurse, ...)")


class TeacherClassAssignmentRequest(BaseModel):
    """Teacher Sector Step 0 (§3.1) assignment body.

    Deliberately carries no ``school_id``: the tenant is always the
    authenticated caller's own school, so a cross-school assignment is
    impossible by construction.
    """

    person_id: str = Field("", max_length=128,
                           description="Teacher person identifier from the roster")
    class_ref: str = Field("", max_length=128,
                           description="Grade token(s) naming the class, e.g. '3' or 'Grade 3'")
    scope_kind: str = Field("class", max_length=32,
                            description="class | department")


class RegisterEntryRequest(BaseModel):
    """One child's morning-register mark (Teacher Sector Step 1 §4)."""

    student_id: int = Field(
        ..., description="Student identifier from the class roster")
    status: str = Field(
        "", max_length=16,
        description="present | absent | late | excused")
    note: Optional[str] = Field(
        None, max_length=255,
        description="Optional register note; empty keeps any existing note")


class RegisterRequest(BaseModel):
    """Morning-register submission body.

    Deliberately carries no ``school_id``: the tenant is always the
    authenticated caller's own school, so a cross-school mark is
    impossible by construction.
    """

    date: Optional[str] = Field(
        None, max_length=32,
        description="Register date YYYY-MM-DD; defaults to today (GST)")
    entries: list[RegisterEntryRequest] = Field(
        default_factory=list,
        description="One entry per child being marked")


class DailyClassUpdateStageRequest(BaseModel):
    """Daily class update staging body (Teacher Sector Step 3, §6).

    Deliberately carries no ``school_id``: the tenant is always the
    authenticated caller's own school. ``consent_policy_slug`` is the
    WhatsApp consent namespace the send is staged under (resolved
    server-side from the tenant default when omitted, like attendance
    staging); it is ignored for email.
    """

    grade_level: str = Field(
        ..., min_length=1, max_length=32,
        description="Grade token naming the class, e.g. '3' or 'Grade 3'")
    bullets: list[str] = Field(
        default_factory=list,
        description="Teacher-selected update bullets (1-10, <=280 chars each)")
    channel: str = Field(
        "email", max_length=32, description="email | whatsapp")
    consent_policy_slug: Optional[str] = Field(default=None, max_length=128)


class SandboxToggleRequest(BaseModel):
    """Wave O sandbox toggle body.  Deliberately carries no school_id: the
    tenant is always the authenticated caller's own school."""

    sandbox: bool = Field(
        ...,
        description="True enables sandbox mode (outbound hard-disabled) for "
                    "the caller's school; False returns it to live dispatch.")


#: Human roles an assignment may grant.  ``service`` is an API-key identity,
#: never a person's role; it stays out of the assignment surface.
_ASSIGNABLE_ROLES: frozenset[str] = frozenset(auth_gibbon.ROLE_SCOPES) - {
    "service",
}
#: Target roles that carry leadership/IT power.  Only a principal/headmaster/
#: admin may grant them; rbac:admin alone (system_admin) may not.
_PRIVILEGED_ASSIGN_ROLES: frozenset[str] = frozenset({
    "principal", "headmaster", "admin", "system_admin",
})
_PRIVILEGED_CALLER_ROLES: frozenset[str] = frozenset({
    "principal", "headmaster", "admin",
})


def _rbac_refusal(status_code: int, code: str, detail: str,
                  try_next: tuple[str, ...]) -> HTTPException:
    """A typed refusal that still reads as plain English (Rule 10)."""
    return HTTPException(
        status_code=status_code,
        detail={
            "status": "REFUSED",
            "code": code,
            "detail": detail,
            "try_next": list(try_next),
        },
    )


@app.post("/api/v1/rbac/assign-role")
def assign_role(body: RoleAssignmentRequest, request: Request) -> dict[str, Any]:
    """Upsert one person's role assignment and bump their permission version.

    Tenant comes from the authenticated caller only; the body has no
    ``school_id``.  The middleware already requires an authenticated session
    and ``rbac:admin``, and this handler repeats the check so a direct call
    still refuses and audits.  It never executes an approval and never sends a
    message; it only changes the role resolved by the next ``/me``.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    scopes = set(getattr(request.state, "scopes", []) or [])
    caller_role = str(getattr(request.state, "role", "") or "")

    _require_fresh_perm_version(
        request, endpoint=_RBAC_ASSIGN_ACTION,
        school_id=school_id, actor=actor,
    )

    if "rbac:admin" not in scopes:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_assignment_denied",
            actor=actor,
            school_id=school_id,
            detail={
                "reason": "missing rbac:admin scope",
                "session_role": caller_role,
            },
        )
        raise _rbac_refusal(
            403, "RBAC_FORBIDDEN",
            "Only a principal or an RBAC administrator can assign roles. "
            "Your session does not hold rbac:admin, and nothing was changed. "
            "Ask a principal to make the change for you.",
            ("Ask a principal to assign the role",
             "Sign in with an account that holds rbac:admin"),
        )

    role = auth_gibbon.canonical_role(body.role)
    if role is None:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_invalid_role",
            actor=actor,
            school_id=school_id,
            detail={"reason": "unknown role",
                    "requested_role": str(body.role or "")[:64]},
        )
        raise _rbac_refusal(
            400, "INVALID_ROLE",
            f"'{str(body.role or '').strip()[:64]}' is not a role this school "
            "can assign, so nothing was changed. Choose one of the listed "
            "roles and try again.",
            (f"Use one of: {', '.join(sorted(_ASSIGNABLE_ROLES))}",
             "Ask a principal which role fits this person's duties"),
        )
    if role == "service":
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_invalid_role",
            actor=actor,
            school_id=school_id,
            detail={"reason": "service is an API-key identity"},
        )
        raise _rbac_refusal(
            400, "ROLE_NOT_ASSIGNABLE",
            "The service role belongs to an API key, not a person. Nothing "
            "was changed. Use the person's real school role instead.",
            ("Assign teacher, nurse, front_office or another staff role",
             "Manage the API key separately through the connector settings"),
        )

    person_id = str(body.person_id or "").strip()[:128]
    if not person_id:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_invalid_person",
            actor=actor,
            school_id=school_id,
            detail={"reason": "person_id is empty"},
        )
        raise _rbac_refusal(
            400, "PERSON_ID_REQUIRED",
            "A person identifier is required, and nothing was changed. Pass "
            "the person_id shown in the school roster and try again.",
            ("Open the roster to copy the person_id",
             "Ask the school administrator for the person identifier"),
        )

    if person_id == actor:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_self_assignment_denied",
            actor=actor,
            school_id=school_id,
            detail={"person_id": person_id, "role": role,
                    "caller_role": caller_role},
        )
        raise _rbac_refusal(
            403, "SELF_ASSIGNMENT_FORBIDDEN",
            "You cannot assign a role to yourself, and nothing was changed. "
            "Ask another principal to make the change.",
            ("Ask a different principal to assign the role",
             "Use the current role until another principal confirms a change"),
        )

    if (role in _PRIVILEGED_ASSIGN_ROLES
            and caller_role not in _PRIVILEGED_CALLER_ROLES):
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_privileged_role_denied",
            actor=actor,
            school_id=school_id,
            detail={"person_id": person_id, "role": role,
                    "caller_role": caller_role},
        )
        raise _rbac_refusal(
            403, "PRIVILEGED_ROLE_FORBIDDEN",
            f"Only a principal, headmaster or admin can grant the {role} "
            "role. Nothing was changed. Ask a principal to make this "
            "assignment.",
            ("Ask a principal to grant the privileged role",
             "Assign teacher, nurse, front_office or another staff role"),
        )

    try:
        # Defensive: a process that skipped startup (tests, a rolling deploy)
        # still converges before the first write.
        _ensure_rbac_schema()
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT role, perm_version FROM role_assignments "
                "WHERE school_id = %s AND person_id = %s",
                (school_id, person_id),
            )
            previous = cur.fetchone()
            cur.execute(
                "INSERT INTO role_assignments "
                "(person_id, school_id, role, perm_version, updated_at) "
                "VALUES (%s, %s, %s, %s, NOW()) "
                "ON CONFLICT (school_id, person_id) DO UPDATE "
                "SET role = EXCLUDED.role, "
                "    perm_version = role_assignments.perm_version + 1, "
                "    updated_at = NOW() "
                "RETURNING role, perm_version, updated_at",
                (person_id, school_id, role,
                 auth_gibbon.DEFAULT_PERM_VERSION + 1),
            )
            fresh = cur.fetchone()
        if not fresh:
            raise RuntimeError("assignment upsert returned no row")
    except Exception as exc:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_RBAC_ASSIGN_ACTION,
            outcome="rbac_assignment_failed",
            actor=actor,
            school_id=school_id,
            detail={"person_id": person_id, "role": role,
                    "error": type(exc).__name__},
        )
        raise _rbac_refusal(
            503, "RBAC_UNAVAILABLE",
            "The role assignment could not be saved because the school "
            "database is unavailable. Nothing was changed. Try again once "
            "the database is back.",
            ("Try again in a moment",
             "Check the school database status with the system administrator"),
        ) from exc

    new_role, new_version, updated_at = fresh[0], int(fresh[1]), fresh[2]
    previous_role = str(previous[0]) if previous else None
    previous_version = int(previous[1]) if previous else None
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=_RBAC_ASSIGN_ACTION,
        outcome="role_assigned",
        actor=actor,
        school_id=school_id,
        detail={
            "person_id": person_id,
            "role": new_role,
            "previous_role": previous_role,
            "perm_version": new_version,
            "previous_perm_version": previous_version,
        },
    )
    return {
        "status": "OK",
        "assignment": {
            "person_id": person_id,
            "school_id": school_id,
            "role": new_role,
            "perm_version": new_version,
            "updated_at": (
                updated_at.isoformat() if hasattr(updated_at, "isoformat")
                else str(updated_at or "")
            ),
        },
        "message": (
            f"{person_id} now has the {new_role} role at this school. Their "
            f"next session refresh uses permission version {new_version}; "
            "nothing was sent or approved by this change."
        ),
    }


# ---------------------------------------------------------------------------
# Service 5 — Human Approval Workflow
# ---------------------------------------------------------------------------

_PRINCIPAL_ROLES = frozenset({"principal", "headmaster", "admin"})


def _effective_role(request: Request) -> str:
    return str(getattr(request.state, "role", "") or "")


def _is_principal_caller(request: Request) -> bool:
    """Principal/headmaster/admin see the whole school queue."""
    return _effective_role(request) in _PRINCIPAL_ROLES


_SANDBOX_TOGGLE_ACTION = "POST /api/v1/schools/sandbox"


@app.post("/api/v1/schools/sandbox")
def set_school_sandbox(body: SandboxToggleRequest,
                       request: Request) -> dict[str, Any]:
    """Enable or disable sandbox mode for the caller's own school.

    Principal-only (principal/headmaster/admin — the same caller set the
    approval queue uses; the route gate additionally requires the
    ``policy:approve`` scope, which only those roles hold).  Tenant comes
    only from the authenticated session: the body has no ``school_id``, so
    one school can never toggle another.  A missing registry row is created
    (``name=''``, ``policy_pack NULL``) so a pre-registry school can still be
    sandboxed.  Every enable/disable — and every refusal — is audited.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"

    _require_fresh_perm_version(
        request, endpoint=_SANDBOX_TOGGLE_ACTION,
        school_id=school_id, actor=actor,
    )

    if not _is_principal_caller(request):
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_SANDBOX_TOGGLE_ACTION,
            outcome="sandbox_toggle_denied",
            actor=actor,
            school_id=school_id,
            detail={
                "reason": "not a principal caller",
                "session_role": str(getattr(request.state, "role", "") or ""),
                "requested_sandbox": bool(body.sandbox),
            },
        )
        raise _rbac_refusal(
            403, "SANDBOX_FORBIDDEN",
            "Only a principal can turn sandbox mode on or off for a school. "
            "Nothing was changed. Ask a principal to make this change.",
            ("Ask a principal to change sandbox mode",
             "Sign in with a principal account and retry"),
        )

    try:
        # Defensive: a process that skipped startup still converges.
        _ensure_schools_schema()
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "INSERT INTO schools "
                "(school_id, name, timezone, policy_pack, sandbox) "
                "VALUES (%s, '', 'Asia/Dubai', NULL, %s) "
                "ON CONFLICT (school_id) DO UPDATE "
                "SET sandbox = EXCLUDED.sandbox, updated_at = NOW() "
                "RETURNING sandbox, timezone",
                (school_id, bool(body.sandbox)),
            )
            fresh = cur.fetchone()
    except Exception as exc:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_SANDBOX_TOGGLE_ACTION,
            outcome="sandbox_toggle_failed",
            actor=actor,
            school_id=school_id,
            detail={"requested_sandbox": bool(body.sandbox),
                    "error": type(exc).__name__},
        )
        raise _rbac_refusal(
            503, "SANDBOX_UNAVAILABLE",
            "Sandbox mode could not be saved because the school database is "
            "unavailable. Nothing was changed. Try again once the database "
            "is back.",
            ("Try again in a moment",
             "Check the school database status with the system administrator"),
        ) from exc
    if not fresh:
        raise _rbac_refusal(
            503, "SANDBOX_UNAVAILABLE",
            "Sandbox mode could not be saved because the school database "
            "returned no row. Nothing was changed. Try again in a moment.",
            ("Try again in a moment",),
        )

    sandbox_now = bool(fresh[0])
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=("sandbox.enabled" if sandbox_now else "sandbox.disabled"),
        outcome=("ENABLED" if sandbox_now else "DISABLED"),
        actor=actor,
        school_id=school_id,
        detail={"sandbox": sandbox_now,
                "session_role": str(getattr(request.state, "role", "") or "")},
    )
    return {
        "status": "OK",
        "school_id": school_id,
        "sandbox": sandbox_now,
        "timezone": str(fresh[1] or "Asia/Dubai"),
        "message": (
            "Sandbox mode is now on for this school. Approved messages, "
            "campaigns and portal syncs will be simulated and audited — "
            "nothing will be sent to families, mailboxes or portals until a "
            "principal turns sandbox mode off."
            if sandbox_now else
            "Sandbox mode is now off for this school. Approved actions will "
            "dispatch through the normal approved-send path again, still "
            "only after a human approval."
        ),
    }


def _approvable_domains(request: Request) -> set[str]:
    scopes = getattr(request.state, "scopes", None) or []
    return {
        domain for domain in auth_gibbon.SCOPE_DOMAINS
        if auth_gibbon.scope_satisfies(scopes, f"{domain}:approve")
    }


def _filter_approval_records(records: list[dict[str, Any]],
                             request: Request) -> list[dict[str, Any]]:
    """Filter rows to domains the caller can approve; principal sees all."""
    if _is_principal_caller(request):
        return records
    allowed = _approvable_domains(request)
    return [
        record for record in records
        if rbac_domains.domain_for_record(record) in allowed
    ]


def _record_domain(record: Optional[dict[str, Any]]) -> Optional[str]:
    return rbac_domains.domain_for_record(record) if record else None


def _grading_caller_scope(request: Request) -> grading_engine.CallerScope:
    """Authenticated grading caller scope from the verified session only."""
    role = _effective_role(request)
    session = getattr(request.state, "session", None) or {}
    dept_marker = bool(
        role in auth_gibbon.DEPT_SCOPED_ROLES
        or (isinstance(session, dict) and session.get("dept_scope")))
    return grading_engine.CallerScope(
        person_id=str(getattr(request.state, "person_id", "") or ""),
        role=role,
        dept_scope=dept_marker,
    )


def _audit_approval_expired(record: dict[str, Any], actor: str,
                            school_id: str) -> None:
    expires_at = record.get("expires_at")
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action="approval.expired",
        outcome="EXPIRED",
        actor=actor or str(record.get("created_by") or school_id),
        school_id=school_id,
        detail={
            "action_id": record.get("action_id"),
            "action": record.get("action"),
            "created_by": record.get("created_by"),
            "expires_at": (expires_at.isoformat()
                           if isinstance(expires_at, datetime)
                           else expires_at),
        },
    )
    grading_engine.on_approval_resolved(
        str(record.get("action_id") or ""), "EXPIRED", None)


def _expire_overdue_approvals(school_id: str, actor: str) -> None:
    """Step 0 §3.4 lazy expiry for a tenant's pending queue."""
    for record in approval_store.expire_overdue(school_id=school_id):
        _audit_approval_expired(record, actor, school_id)


def _expire_record_if_overdue(record: dict[str, Any], actor: str,
                              school_id: str) -> bool:
    """Expire one record if overdue; True when this call expired it."""
    if str(record.get("status") or "") != "PENDING_HUMAN_APPROVAL":
        return False
    expired = approval_store.expire_if_overdue(
        str(record.get("action_id") or ""))
    if expired is None:
        return False
    _audit_approval_expired(expired, actor, school_id)
    return True


def _expiry_fields(record: dict[str, Any]) -> dict[str, Any]:
    """Queue-badge fields for a pending row (Step 0 §3.4 day-3 reminder)."""
    expires_at = record.get("expires_at")
    if not isinstance(expires_at, datetime):
        return {"days_until_expiry": None, "expiring_soon": False}
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    remaining = expires_at - datetime.now(timezone.utc)
    days_left = max(0, -(-int(remaining.total_seconds()) // 86400))
    return {"days_until_expiry": days_left, "expiring_soon": days_left <= 3}


def _publish_queue_item_visible(record: dict[str, Any], request: Request,
                                school_id: str) -> bool:
    """Pending-queue class filter for grading publish rows (Step 0 §3.5).

    A class-scoped caller does not list publish proposals for classes
    outside their assignment.  A school with no assignments at all keeps
    the legacy queue (the execute re-check applies the same rollout
    guard), so pre-Step-0 schools are not silently emptied.
    """
    if str(record.get("action") or "") != grading_engine.PUBLISH_ACTION:
        return True
    scope = _grading_caller_scope(request)
    allowed = grading_engine.resolve_allowed_grades(school_id, scope)
    if allowed is None:
        return True
    if not allowed and not grading_engine.person_has_teacher_assignments(
            school_id, scope.person_id) \
            and not grading_engine.school_has_teacher_assignments(school_id):
        return True
    payload = record.get("payload") or {}
    grade = grading_engine.submission_grade_level(
        school_id, int(payload.get("grading_submission_id") or 0))
    return grade is not None and grade in allowed


@app.get("/api/v1/approvals/pending")
def list_pending_approvals(request: Request,
                           action: Optional[str] = None,
                           school_id: Optional[str] = None,
                           outreach_kind: Optional[str] = None,
                           batch_id: Optional[str] = None,
                           limit: Optional[int] = None,
                           offset: int = 0,
                           include_deferred: bool = False) -> dict[str, Any]:
    guardrail.assert_no_write("list_pending_approvals")
    caller_school = _reject_cross_school(request, school_id,
                                         "GET /api/v1/approvals/pending")
    # Step 0 §3.4: overdue grading publish proposals leave the queue here
    # (audited approval.expired) instead of waiting forever.
    _expire_overdue_approvals(
        caller_school,
        str(getattr(request.state, "person_id", "") or "") or caller_school)
    items = approval_store.list_pending(school_id=caller_school)
    if include_deferred:
        # G1: an approved row waiting for 07:00 GST is visible beside the
        # pending inbox, with its release_at, so it cannot silently disappear.
        items = items + approval_store.deferred(school_id=caller_school)
    # A2: a queue is the domains the caller can approve.  An unresolved legacy
    # domain is hidden from non-principals (fail closed); principal sees all.
    items = _filter_approval_records(items, request)
    # Step 0 §3.5: within the grading domain, a class-scoped caller also
    # does not list publish proposals outside their assigned classes.
    items = [
        item for item in items
        if _publish_queue_item_visible(item, request, caller_school)
    ]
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
    # Step 0 §3.4: expiry badge fields (day-3 reminder) on the page rows.
    page = [{**item, **_expiry_fields(item)} for item in page]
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
    if not _is_principal_caller(request):
        allowed = _approvable_domains(request)
        filtered = []
        for item in items:
            domain = _record_domain(
                {"action": item.get("action"),
                 "payload": item.get("payload") or {},
                 "domain": item.get("domain")})
            if domain in allowed:
                filtered.append(item)
        items = filtered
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
    if not _is_principal_caller(request):
        allowed = _approvable_domains(request)
        findings = []
        for finding in report.get("findings") or []:
            record = approval_store.get(str(finding.get("action_id") or ""))
            if _record_domain(record) in allowed:
                findings.append(finding)
        by_kind: dict[str, int] = {}
        for finding in findings:
            kind = str(finding.get("kind") or "")
            by_kind[kind] = by_kind.get(kind, 0) + 1
        report = {
            **report,
            "mismatch_count": len(findings),
            "by_kind": by_kind,
            "findings": findings,
        }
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
    if not _is_principal_caller(request):
        detail_domain = _record_domain(record)
        scopes = getattr(request.state, "scopes", None) or []
        if (detail_domain is None
                or not auth_gibbon.scope_satisfies(
                    scopes, f"{detail_domain}:read")):
            _audit_scope_denial(
                record, request,
                endpoint=f"GET /api/v1/approvals/{action_id}",
                domain=detail_domain,
                applied_scope=(f"{detail_domain}:read"
                               if detail_domain else None),
                reason="detail_out_of_domain",
                actor=str(getattr(request.state, "person_id", "") or ""),
                school_id=str(record.get("school_id") or "default"),
            )
            raise _rbac_refusal(
                403, "SCOPE_DENIED",
                "This approval belongs to a school domain your role cannot "
                "read, so its details stay hidden. Nothing was changed.",
                ("Ask a domain approver to review this action",
                 "Ask a principal if you need wider access"),
            )
    # Defined before the grading re-check below: it reads both. Referencing
    # them later raised NameError on every PUBLISH_GRADING_RESULT detail.
    payload = record.get("payload") or {}
    action_school = (record.get("school_id") or _caller_school(request)
                     or "default")
    # Step 0 §3.4: an overdue publish proposal is EXPIRED on read (audited)
    # rather than looking live in the detail view.
    if _expire_record_if_overdue(
            record,
            str(getattr(request.state, "person_id", "") or "") or action_school,
            action_school):
        record = approval_store.get(action_id) or record
        payload = record.get("payload") or {}
    # GRADING-1: a hard, non-forgeable re-check at approval time. The
    # submission must still exist, belong to the approval's school and be
    # PENDING_APPROVAL (or already published for replay).
    if record["action"] == grading_engine.PUBLISH_ACTION \
            and str(record.get("status") or "") in {
                "PENDING_HUMAN_APPROVAL", "EXECUTED"}:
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
        **_expiry_fields(record),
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


def _blocked_outbox_result(outbox_row: dict[str, Any],
                           target: Optional[str]) -> Optional[dict[str, Any]]:
    """Failed result when ``start()`` must not lead to a provider call.

    OUTCOME_UNCERTAIN: the row's provider outcome is unknowable (stale
    RUNNING, or an already-uncertain FAILED row) — return the uncertain
    failure without calling any provider.  Fresh RUNNING
    (``already_running``): another attempt is still in flight — refuse as
    in-progress rather than send twice.  ``None`` means the caller owns the
    claim and may dispatch.  A SUCCEEDED row is handled by callers first.
    """
    if is_outcome_uncertain(outbox_row):
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": outbox_row["id"],
            "error": str(outbox_row.get("last_error")
                         or OUTCOME_UNCERTAIN_ERROR),
            "attempts": outbox_row.get("attempts"),
            "uncertain": True,
        }
    if outbox_row.get("already_running"):
        return {
            "executed": False,
            "failed": True,
            "simulated": False,
            "target": target,
            "outbox_id": outbox_row["id"],
            "error": (
                f"OUTBOX_IN_PROGRESS: outbox #{outbox_row['id']} is already "
                "RUNNING; another attempt may still be in flight, so nothing "
                "was sent again"
            ),
            "attempts": outbox_row.get("attempts"),
            "in_progress": True,
        }
    return None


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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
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
    "outbox_id", "failed", "simulated", "sandbox", "idempotent", "message_id",
    "channel", "provider", "table", "truncated", "dispatched_count",
    "outreach_marked", "target",
    # ALAN-1 Day 12 — campaign summary. Counts and keys only, never a recipient.
    "sent", "failed_count", "idempotent_sends", "recipient_count",
    "campaign_key", "deferred", "release_at_utc",
    # OUTCOME_UNCERTAIN guard: the execute/retry FAILED audit carries these.
    "uncertain", "uncertain_count", "in_progress",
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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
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
    sent = failed = idempotent = uncertain_count = 0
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
        if _blocked_outbox_result(outbox_row, target) is not None:
            # Uncertain (or still in flight) for this recipient: never send,
            # but keep delivering the remaining recipients.
            if is_outcome_uncertain(outbox_row):
                uncertain_count += 1
            failed += 1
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
        "uncertain_count": uncertain_count,
        "outbox_ids": outbox_ids,
    }


def _whatsapp_recipient_consented(school_id: str,
                                  recipient: dict[str, Any]) -> bool:
    """Consent re-check for one staged recipient's students.

    Consent rows are keyed by school + policy slug (with an optional
    per-student slug variant); any granted sibling record covers the
    shared guardian contact this recipient addresses.
    """
    student_ids = [sid for sid in (recipient.get("student_ids") or [])
                   if sid is not None]
    if not student_ids:
        return bool(alan_whatsapp.consent_state(
            school_id, None).get("granted"))
    return any(
        bool(alan_whatsapp.consent_state(school_id, sid).get("granted"))
        for sid in student_ids
    )


def _dispatch_daily_class_update(record: dict[str, Any],
                                 action_id: str) -> dict[str, Any]:
    """Send one approved daily class update, one outbox row per guardian.

    Teacher Sector Step 3 (§6), dispatched only after human approval:
    mirrors the campaign per-recipient pattern (own idempotency key per
    recipient, no BCC, counts-only result). Email reuses the single
    approved mail path; WhatsApp reuses the single-recipient Cloud API
    transport in :mod:`messaging` — plain text, because no template is
    staged for a daily update (the template registry has no
    daily-update stage and its variables never carry free text; bullets
    were name-scanned at staging). WhatsApp consent is re-checked per
    recipient here so the curfew-release path, which bypasses
    ``execute_approval``, can never send to an unconsented guardian.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    recipients = list(payload.get("recipients") or [])
    campaign_key = str(payload.get("campaign_key") or action_id)
    channel = "whatsapp" if str(payload.get("channel") or "").strip().lower() \
        == "whatsapp" else "email"
    priority = str(payload.get("priority") or "ROUTINE")
    target = ("whatsappCloud" if channel == "whatsapp"
              else mail_transport.target(HOST_ADAPTER, "SEND_PARENT_NOTIFICATION"))
    curfew = curfew_guard.evaluate_curfew_window(priority=priority)
    if not curfew.get("allowed_now"):
        return {
            "executed": False,
            "failed": True,
            "deferred": True,
            "simulated": False,
            "target": target,
            "sent": 0,
            "failed_count": 0,
            "idempotent_sends": 0,
            "recipient_count": len(recipients),
            "campaign_key": campaign_key,
            "release_at_utc": curfew.get("release_at_utc"),
            "error": "CURFEW_ACTIVE",
        }
    sent = failed = idempotent = uncertain_count = consent_skipped = 0
    outbox_ids: list[int] = []
    for recipient in recipients:
        to = str(recipient.get("to") or "").strip()
        if not to:
            failed += 1
            continue
        identity = (",".join(str(item) for item in
                              (recipient.get("student_ids") or [])) or to)
        recipient_key = hashlib.sha256(
            f"{campaign_key}:{channel}:{identity}".encode("utf-8")
        ).hexdigest()[:16]
        recipient_payload = {
            "school_id": payload["school_id"],
            "channel": channel,
            "to": to,
            "subject": payload.get("subject") or "",
            "body": payload.get("body") or "",
            "language": recipient.get("language") or "en",
            "campaign_key": campaign_key,
            "kind": "daily_class_update",
            "grade_level": payload.get("grade_level"),
            "student_ids": recipient.get("student_ids") or [],
            "priority": priority,
            "basis": {
                "source": "daily class update",
                "campaign_key": campaign_key,
                "routing": recipient.get("routing") or channel,
            },
        }
        if channel == "whatsapp":
            recipient_payload["consent_policy_slug"] = \
                payload.get("consent_policy_slug")
        outbox_row = action_outbox_store.start(
            action_id, target, recipient_payload,
            idempotency_key=f"daily_class_update:{action_id}:{recipient_key}")
        outbox_ids.append(int(outbox_row["id"]))
        if outbox_row["status"] == "SUCCEEDED":
            idempotent += 1
            continue
        if _blocked_outbox_result(outbox_row, target) is not None:
            if is_outcome_uncertain(outbox_row):
                uncertain_count += 1
            failed += 1
            continue
        try:
            if channel == "whatsapp":
                if not _whatsapp_recipient_consented(
                        str(payload["school_id"]), recipient):
                    action_outbox_store.fail(
                        outbox_row["id"],
                        "WHATSAPP_CONSENT_MISSING: no active WhatsApp "
                        "consent for this recipient")
                    consent_skipped += 1
                    failed += 1
                    continue
                result = messaging.deliver_whatsapp(
                    recipient_payload,
                    approval_id=f"{action_id}:{recipient_key}")
            else:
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
        "student_count": payload.get("student_count"),
        "campaign_key": campaign_key,
        "uncertain_count": uncertain_count,
        "consent_skipped_count": consent_skipped,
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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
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


_WHATSAPP_CONSENT_POLICY_ENV = "MSOE_WHATSAPP_CONSENT_POLICY_SLUG"


def _resolve_whatsapp_consent_policy(
    school_id: str, requested: Any = None,
) -> Optional[str]:
    """Resolve the consent namespace a WhatsApp send is staged under.

    The explicit request value wins.  Otherwise the tenant default is the
    deployment-level ``MSOE_WHATSAPP_CONSENT_POLICY_SLUG`` when configured,
    then the WhatsApp module's platform default.  Consent records themselves
    are always keyed by ``school_id``, so a slug can only ever match this
    tenant's own ``consent_tokens`` rows.  ``None`` means no policy can be
    resolved and the caller must refuse.
    """
    explicit = str(requested or "").strip()
    if explicit:
        return explicit[:128]
    configured = str(
        os.environ.get(_WHATSAPP_CONSENT_POLICY_ENV) or "").strip()
    if configured:
        return configured[:128]
    platform_default = str(
        getattr(alan_whatsapp, "CONSENT_POLICY_SLUG", "") or "").strip()
    return platform_default[:128] or None


def _staged_notification_channel(payload: dict[str, Any]) -> Optional[str]:
    """The staged notification channel, or ``None`` when it is ambiguous.

    Blank and ``email`` keep the legacy mail path.  ``whatsapp`` is the only
    WhatsApp spelling honoured here; ``sms``, ``phone`` and anything else are
    refused rather than guessed or silently downgraded.
    """
    raw = str(payload.get("channel") or "").strip().lower()
    if raw in {"", "email"}:
        return "email"
    if raw == "whatsapp":
        return "whatsapp"
    return None


def _refuse_notification_dispatch(
    record: dict[str, Any], action_id: str, *,
    code: str, message: str,
    detail: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Audit and return a typed dispatch refusal; no outbox row is created."""
    payload = record.get("payload") or {}
    school_id = str(
        record.get("school_id") or payload.get("school_id") or "default"
    )[:64]
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=str(record.get("action") or "SEND_PARENT_NOTIFICATION"),
        outcome="REFUSED",
        actor="approval_dispatch",
        school_id=school_id,
        detail={
            "action_id": action_id,
            "refusal_code": code,
            "channel": str(payload.get("channel") or ""),
            "message": message,
            **(detail or {}),
        },
    )
    return {
        "executed": False,
        "failed": True,
        "refused": True,
        "simulated": False,
        "target": None,
        "error": message,
        "refusal_code": code,
    }


def _dispatch_whatsapp_notification(
    record: dict[str, Any], action_id: str,
) -> dict[str, Any]:
    """Send one approved non-attendance WhatsApp notification, replay-safely.

    The transport re-verifies any staged Meta template against the tenant
    registry before the Cloud API payload is built, so a pending, rejected or
    retargeted template is refused here.  The attendance dispatcher owns its
    own ledger; this path does not touch it.
    """
    payload = {**(record.get("payload") or {}),
               "school_id": record.get("school_id")
                             or (record.get("payload") or {}).get("school_id")
                             or "default"}
    target = "whatsappCloud"
    outbox_row = action_outbox_store.start(action_id, target, payload)
    if outbox_row["status"] == "SUCCEEDED":
        stored = outbox_row.get("result") or {}
        return {**stored, "simulated": False, "idempotent": True,
                "outbox_id": outbox_row["id"]}
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked
    try:
        result = messaging.deliver_whatsapp(payload, approval_id=action_id)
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


#: Local-DB dispatch branches a sandbox must NOT block: clinic medication /
#: attendance effects and grade publishing only write this school's own
#: PostgreSQL rows.  Every other branch in _dispatch_side_effect reaches an
#: external provider (WhatsApp, mail/host adapter, Teams, campaign sends,
#: family digest, DOM-sinker portal sync) and is hard-disabled in sandbox.
_LOCAL_DISPATCH_ACTIONS = frozenset({
    grading_engine.PUBLISH_ACTION,
    *_CLINIC_LOCAL_TARGETS,
})

_SCHOOL_LOOKUP_WARNED = False


def _school_is_sandbox(school_id: Any) -> bool:
    """True only when the tenant registry marks this school as sandbox.

    Fail-safe by design: a missing row, a missing table or any database
    error reads as ``False`` (a school that was never provisioned, or a
    registry that is briefly unavailable, keeps today's behaviour).  The
    failure is logged once so an outage stays visible without filling the
    log per dispatch.
    """
    global _SCHOOL_LOOKUP_WARNED
    school = str(school_id or "").strip()[:64]
    if not school:
        return False
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT sandbox FROM schools WHERE school_id = %s",
                (school,),
            )
            row = cur.fetchone()
    except Exception as exc:
        if not _SCHOOL_LOOKUP_WARNED:
            _SCHOOL_LOOKUP_WARNED = True
            print(f"[schools] sandbox lookup failed; treating school as "
                  f"live ({type(exc).__name__})", flush=True)
        return False
    return bool(row and row[0])


def _sandbox_blocked_result(record: dict[str, Any], action_id: str,
                            school_id: str) -> dict[str, Any]:
    """Simulated sandbox outcome for one blocked external dispatch.

    Zero provider calls and no outbox row: the caller resolves the approval
    with this stored result, exactly like the existing simulated-only path.
    The audit row carries identifiers only — never payload, recipients or
    message content.
    """
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action="sandbox.dispatch_blocked",
        outcome="SIMULATED",
        actor="approval_dispatch",
        school_id=school_id,
        detail={
            "action_id": action_id,
            "blocked_action": str(record.get("action") or ""),
            "sandbox": True,
        },
    )
    return {
        "executed": False,
        "failed": False,
        "simulated": True,
        "sandbox": True,
        "target": None,
        "action": str(record.get("action") or ""),
        "message": (
            "This school is in sandbox mode, so the approved action was "
            "simulated instead of sent. Nothing reached a parent, a mailbox "
            "or a portal. A principal can turn sandbox mode off when the "
            "school is ready to go live."
        ),
    }


def _dispatch_side_effect(record: dict[str, Any],
                          action_id: str) -> dict[str, Any]:
    """Execute the approved side effect through the configured host adapter.

    A SUCCEEDED outbox row is replay-safe: its stored result is returned and
    no adapter call is made.  Adapter failures mark the row FAILED and are
    returned to the caller rather than swallowed.
    """
    action = record["action"]
    payload = record.get("payload") or {}
    # Wave O sandbox gate: before every external branch (WhatsApp, host/mail,
    # Teams, campaign, family digest, DOM-sinker sync).  Local DB branches
    # (clinic, grading publish) pass through unchanged.  Retry and
    # curfew-release workers dispatch through this function, so they inherit
    # the gate with no extra code.
    if action not in _LOCAL_DISPATCH_ACTIONS:
        sandbox_school = str(
            record.get("school_id") or payload.get("school_id") or "default"
        )[:64]
        if _school_is_sandbox(sandbox_school):
            return _sandbox_blocked_result(record, action_id, sandbox_school)
    if action == "SEND_PARENT_NOTIFICATION":
        # P0-2: the staged channel is authoritative.  It is resolved before
        # any helper so an unknown value can never fall through to email.
        channel = _staged_notification_channel(payload)
        if channel is None:
            return _refuse_notification_dispatch(
                record, action_id,
                code="NOTIFICATION_CHANNEL_REFUSED",
                message=(
                    "The staged parent notification names channel "
                    f"{str(payload.get('channel') or '')!r}, which this "
                    "platform cannot send. Nothing was sent. Re-stage it as "
                    "email or WhatsApp."
                ),
                detail={"allowed_channels": ["email", "whatsapp"]},
            )
        if (str(payload.get("outreach_kind") or "")
                == attendance_comms.OUTREACH_KIND):
            return _dispatch_attendance_notice(record, action_id)
        if channel == "whatsapp":
            return _dispatch_whatsapp_notification(record, action_id)
    if action == grading_engine.PUBLISH_ACTION:
        return _dispatch_grading_local(record, action_id)
    if action == "SEND_FAMILY_DIGEST":
        return _dispatch_family_digest(record, action_id)
    if (action == campaign_service.CAMPAIGN_ACTION
            and str(payload.get("kind") or "") == "daily_class_update"):
        # Step 3 daily class update: same campaign action/domain, its own
        # multi-channel dispatch branch (campaign dispatch is email-only).
        return _dispatch_daily_class_update(record, action_id)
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
    blocked = _blocked_outbox_result(outbox_row, target)
    if blocked is not None:
        return blocked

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


def _audit_scope_denial(record: dict[str, Any], request: Request, *,
                        endpoint: str, domain: Optional[str],
                        applied_scope: Optional[str], reason: str,
                        actor: str, school_id: str) -> None:
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action=str(record.get("action") or endpoint),
        outcome="DENIED",
        actor=actor,
        school_id=school_id,
        detail={
            "action_id": record.get("action_id"),
            "endpoint": endpoint,
            "domain": domain,
            "applied_scope": applied_scope,
            "reason": reason,
            "approved_by_user_id": actor,
            "approved_by_role": str(getattr(request.state, "role", "") or ""),
            "session_perm_version": getattr(
                request.state, "session_perm_version", None),
            "current_perm_version": getattr(
                request.state, "perm_version", None),
        },
    )


def _require_approval_scope(record: dict[str, Any], request: Request, *,
                            action: str, endpoint: str,
                            actor: str, school_id: str) -> tuple[str, str]:
    """Resolve the approval's domain and require the caller's scope.

    ``action`` is ``approve`` for execute/retry and ``propose`` for re-stage
    (the rank ladder makes approve satisfy propose).  An unknown domain fails
    closed and is audited; it is never treated as a wildcard.
    """
    domain = rbac_domains.domain_for_record(record)
    if domain is None:
        _audit_scope_denial(
            record, request, endpoint=endpoint, domain=None,
            applied_scope=None, reason="domain_unresolved",
            actor=actor, school_id=school_id,
        )
        raise _rbac_refusal(
            403, "DOMAIN_UNRESOLVED",
            "I could not determine which school domain this approval belongs "
            "to, so I stopped rather than guess. Nothing was executed. "
            "Re-stage the action from its source desk, or ask a principal to "
            "review it.",
            ("Re-stage the action from the desk that created it",
             "Ask a principal to review the legacy action"),
        )
    required = f"{domain}:{action}"
    scopes = getattr(request.state, "scopes", None)
    if not auth_gibbon.scope_satisfies(scopes or [], required):
        _audit_scope_denial(
            record, request, endpoint=endpoint, domain=domain,
            applied_scope=required, reason="missing_scope",
            actor=actor, school_id=school_id,
        )
        verb = "approve" if action == "approve" else "propose or approve"
        raise _rbac_refusal(
            403, "SCOPE_DENIED",
            f"This action belongs to the {domain} domain. Your role cannot "
            f"{verb} it (requires {domain}:{action}), so nothing was executed. "
            "Ask a domain approver or a principal to review it.",
            (f"Ask a {domain} approver to review this action",
             "Ask a principal if you need wider access"),
        )
    return domain, required



def _gst_label(value: Any) -> Optional[str]:
    """A human-readable GST instant, e.g. ``07:00 GST on 12 Dec 2026``."""
    if not isinstance(value, datetime):
        return None
    local = value.astimezone(curfew_guard.GST)
    return (f"{local.strftime('%H:%M')} GST on "
            f"{local.day} {local.strftime('%b %Y')}")


def _claim_is_stale(record: dict[str, Any]) -> bool:
    """True when an EXECUTING row's claim is reclaimable (>15 min, or unstamped)."""
    claimed_at = record.get("execution_claimed_at")
    if claimed_at is None:
        return True
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - claimed_at > \
        _EXECUTION_CLAIM_STALE_AFTER


def _execution_conflict(action_id: str,
                        record: Optional[dict[str, Any]], *,
                        decision: str) -> HTTPException:
    """The typed 409 for a row another execution (or decision) now owns."""
    status = str((record or {}).get("status") or "")
    if status == "EXECUTING":
        actor = str((record or {}).get("approved_by_user_id") or "").strip()
        who = actor or "another approver"
        if decision == "reject":
            message = (
                f"Action {action_id} is being executed right now by {who}, "
                "so it cannot be rejected while that execution is in flight. "
                "Nothing was changed by this request. Wait for the execution "
                "to finish, then refresh and review the result."
            )
        else:
            message = (
                f"Action {action_id} is being executed right now by {who}, "
                "so this click did not send anything again. Nothing was "
                "changed by this request. Wait a few seconds and refresh; "
                "approving again will return the stored result."
            )
        return HTTPException(status_code=409, detail={
            "code": "EXECUTION_IN_PROGRESS",
            "message": message,
            "status": status,
            "executing_actor": actor or None,
        })
    if status:
        return HTTPException(
            status_code=409,
            detail=f"Action '{action_id}' already resolved as {status}",
        )
    return HTTPException(
        status_code=409,
        detail=(f"Action '{action_id}' changed state while it was being "
                "reviewed; nothing was sent by this request. Refresh and "
                "review it again."),
    )


def _enforce_grading_publish_execute_guards(record: dict[str, Any],
                                            request: Request, *,
                                            actor: str, role: str,
                                            school_id: str,
                                            action_id: str) -> None:
    """Step 0 §3.3 maker≠checker + §3.2 class re-check for publish execute.

    Maker≠checker compares the authenticated ``person_id`` (``actor``)
    against the recorded ``created_by`` — never the caller-supplied
    ``reviewer`` string — and applies to a teacher or dept_head staging
    their own publish alike; a principal executing someone else's publish
    is unaffected.  The class re-check re-runs the §3.2 scope at execute
    time (list filtering alone is never trusted): a class-scoped executor
    whose assigned grades do not include the submission's student grade
    is refused.  Untouched schools with no assignment rows at all keep
    the legacy execute path (see ``_publish_queue_item_visible``).
    """
    creator = str(record.get("created_by") or "").strip()
    if creator and creator == actor:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=record["action"],
            outcome="MAKER_CHECKER_REFUSED",
            actor=actor,
            school_id=school_id,
            detail={"action_id": action_id, "decision": "approve",
                    "refusal_code": "MAKER_CHECKER_REFUSED",
                    "created_by": creator,
                    "approved_by_role": role},
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": "MAKER_CHECKER_REFUSED",
                "message": (
                    "You staged this grading publish, so you cannot also "
                    "approve it — a second person has to check it first "
                    "(maker ≠ checker). Nothing was published. Ask another "
                    "approver, such as a dept head or a principal, to "
                    "review and publish it."
                ),
                "try_next": [
                    "Ask a dept head or principal to approve the publish",
                    "Withdraw it and re-stage it if the marks changed",
                ],
            },
        )
    scope = _grading_caller_scope(request)
    allowed = grading_engine.resolve_allowed_grades(school_id, scope)
    if allowed is None:
        return
    if not allowed \
            and not grading_engine.person_has_teacher_assignments(
                school_id, scope.person_id) \
            and not grading_engine.school_has_teacher_assignments(school_id):
        return
    payload = record.get("payload") or {}
    submission_id = int(payload.get("grading_submission_id") or 0)
    grade = grading_engine.submission_grade_level(school_id, submission_id)
    if grade is None or grade not in allowed:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=record["action"],
            outcome="CLASS_SCOPE_DENIED",
            actor=actor,
            school_id=school_id,
            detail={"action_id": action_id, "decision": "approve",
                    "refusal_code": "CLASS_SCOPE_DENIED",
                    "grading_submission_id": submission_id,
                    "student_grade_level": grade,
                    "approved_by_role": role},
        )
        raise HTTPException(
            status_code=403,
            detail={
                "code": "CLASS_SCOPE_DENIED",
                "message": (
                    "This grading publish is for a class that is not "
                    "assigned to you, so it cannot be executed from your "
                    "session. Nothing was published. Ask a principal or "
                    "the front office to assign you that class, or ask an "
                    "approver for that class to publish it."
                ),
                "try_next": [
                    "Ask an approver for that class to publish it",
                    "Ask a principal or the front office about your class assignment",
                ],
            },
        )


def _idempotent_executed_response(action_id: str,
                                  record: dict[str, Any]
                                  ) -> ApprovalExecuteResponse:
    """Stored-result replay for an already-EXECUTED row (existing contract)."""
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


@app.post("/api/v1/approvals/{action_id}/execute",
          response_model=ApprovalExecuteResponse)
def execute_approval(action_id: str, body: ApprovalDecision,
                     request: Request) -> ApprovalExecuteResponse:
    """Approve/reject one action after re-checking domain scope and freshness.

    Authorization runs before the EXECUTED replay shortcut: a caller who no
    longer holds ``<domain>:approve`` cannot read a stored result back out of
    an out-of-scope action, and ``force`` never bypasses this gate.
    """
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    caller_school = _reject_cross_school(
        request, record.get("school_id"),
        f"POST /api/v1/approvals/{action_id}/execute",
    )
    action_school = record.get("school_id") or caller_school or "default"
    # M1: the audit actor is the authenticated principal, never the
    # caller-supplied body.reviewer.  body.reviewer is retained in the
    # audit detail only.
    actor = str(getattr(request.state, "person_id", "") or "").strip() or caller_school
    role = str(getattr(request.state, "role", "") or "")
    _require_fresh_perm_version(
        request,
        endpoint=f"POST /api/v1/approvals/{action_id}/execute",
        school_id=action_school, actor=actor,
    )
    domain, applied_scope = _require_approval_scope(
        record, request, action="approve",
        endpoint=f"POST /api/v1/approvals/{action_id}/execute",
        actor=actor, school_id=action_school,
    )

    # Step 0 §3.4: an overdue grading publish proposal expires here
    # (audited approval.expired) and never executes — force included.
    # Re-sending means staging a fresh publish for the submission.
    if _expire_record_if_overdue(record, actor, action_school):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "APPROVAL_EXPIRED",
                "message": (
                    "This proposal has expired, so it cannot be executed. "
                    "Nothing was published. Re-send it for moderation: "
                    "stage a fresh grading publish for the submission and "
                    "a second person can approve that one."
                ),
                "try_next": [
                    "Stage a fresh publish for the submission",
                    "Ask a dept head or principal to check the new proposal",
                ],
                "action_id": action_id,
            },
        )

    # G3: a fresh EXECUTING row is owned by an in-flight approve — typed 409,
    # never a second dispatch and never a reject underneath it.  A stale
    # EXECUTING row (>15 min) falls through: the atomic claim below reclaims
    # it (audited) after the gates re-run, like any fresh approve.
    if record["status"] == "EXECUTING" and not (
            body.decision == "approve" and _claim_is_stale(record)):
        raise _execution_conflict(action_id, record, decision=body.decision)
    if record["status"] not in {
            "PENDING_HUMAN_APPROVAL", "PENDING_RELEASE", "EXECUTING"}:
        if record["status"] == "EXECUTED" and body.decision == "approve":
            return _idempotent_executed_response(action_id, record)
        raise HTTPException(
            status_code=409,
            detail=f"Action '{action_id}' already resolved as {record['status']}",
        )

    if record["status"] == "PENDING_RELEASE":
        if body.decision == "approve":
            # A second click on a queued approval is idempotent: the row is
            # already approved and the worker owns it.  Nothing is sent here.
            release_at = record.get("release_at")
            release_iso = (release_at.isoformat()
                           if isinstance(release_at, datetime) else None)
            return JSONResponse(
                status_code=202,
                content={
                    "status": "PENDING_RELEASE",
                    "action_id": action_id,
                    "action": record["action"],
                    "resolution": "APPROVED",
                    "executed_result": None,
                    "deferred": True,
                    "release_at": release_iso,
                    "release_at_gst": (
                        _gst_label(release_at) if release_at else None),
                    "message": (
                        f"Action {action_id} is already approved and queued for "
                        f"{_gst_label(release_at) or 'the next 07:00 GST window'}; "
                        "nothing has been sent yet."),
                },
            )
        # A reject is the human's safety valve while a row waits in the queue:
        # it resolves REJECTED and the worker will never claim it again.
        queued_status = "PENDING_RELEASE"
    else:
        queued_status = "PENDING_HUMAN_APPROVAL"

    if body.decision == "reject":
        # M1: the human's own words are the record. The note is scrubbed
        # before it touches the column, the memory chip or the audit row, and
        # it is only ever accepted from this authenticated request — never
        # from an unauthenticated caller and never from the client role.
        note = alan_approvals.scrub_note(
            body.note, school_id=action_school, actor=actor)
        try:
            resolved = approval_store.resolve(
                action_id, "REJECTED", None, rejection_reason=note,
                approved_by_user_id=actor, approved_by_role=role,
                from_status=queued_status,
            )
        except KeyError:
            # Lost the race: an approver claimed (EXECUTING) or resolved the
            # row between our read and the conditional resolve.  The DB guard
            # already left that row untouched; answer with the typed 409.
            raise _execution_conflict(
                action_id, approval_store.get(action_id), decision="reject")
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
                    "domain": domain, "applied_scope": applied_scope,
                    "approved_by_user_id": actor,
                    "approved_by_role": role,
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
    # Step 0 §3.3/§3.2: maker≠checker + class re-check at publish execute.
    # This is the approve path only (the reject branch returned above);
    # batch execute reaches the same guards because every item runs this
    # single-action path.
    if record["action"] == grading_engine.PUBLISH_ACTION:
        _enforce_grading_publish_execute_guards(
            record, request, actor=actor, role=role,
            school_id=action_school, action_id=action_id)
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
    # shape as the clinic medication gate above.  P0-2: a WhatsApp channel with
    # no slug is refused too; otherwise the gate would silently not run.
    consent_slug = str(payload.get("consent_policy_slug") or "").strip()
    if record["action"] == "SEND_PARENT_NOTIFICATION":
        staged_channel = _staged_notification_channel(payload)
        if staged_channel is None:
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": "NOTIFICATION_CHANNEL_UNKNOWN",
                        "channel": str(payload.get("channel") or ""),
                        "allowed_channels": ["email", "whatsapp"],
                        "force": bool(body.force)},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "NOTIFICATION_CHANNEL_REFUSED",
                    "refusal_code": "CHANNEL_UNKNOWN",
                    "message": (
                        "The staged parent notification names channel "
                        f"{str(payload.get('channel') or '')!r}, which this "
                        "platform cannot send. Nothing was sent. Re-stage it "
                        "as email or WhatsApp."
                    ),
                    "channel": str(payload.get("channel") or ""),
                    "allowed_channels": ["email", "whatsapp"],
                },
            )
        if (staged_channel == "whatsapp" and not consent_slug
                and str(payload.get("outreach_kind") or "")
                == attendance_comms.OUTREACH_KIND):
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": "WHATSAPP_CONSENT_POLICY_MISSING",
                        "force": bool(body.force)},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "WHATSAPP_CONSENT_REQUIRED",
                    "refusal_code": "CONSENT_POLICY_MISSING",
                    "message": (
                        "This attendance WhatsApp notification was staged "
                        "without a consent policy, so the consent gate cannot "
                        "run. Nothing was sent. Re-stage it with a WhatsApp "
                        "consent policy slug and retry."
                    ),
                    "consent_policy_slug": None,
                },
            )
        if staged_channel == "whatsapp" and consent_slug:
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
                            "No active WhatsApp consent record for this "
                            "student. Nothing was sent; reconnect consent "
                            "before retrying."
                        ),
                        "consent_policy_slug": consent_slug,
                    },
                )
    # Step 3 (§6): a daily class update rides the campaign action, so the
    # SEND_PARENT_NOTIFICATION consent gate above does not see it. Re-run
    # the same gate here: a resolvable slug is required (stage refuses
    # without one; this closes tampered/legacy rows) and every staged
    # recipient's students must still hold active WhatsApp consent.
    # `force` cannot bypass it, exactly like the gate above.
    if (record["action"] == campaign_service.CAMPAIGN_ACTION
            and str(payload.get("kind") or "") == "daily_class_update"
            and _staged_notification_channel(payload) == "whatsapp"):
        def _daily_consent_refusal(code: str, message: str) -> None:
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=record["action"],
                outcome="BLOCKED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "decision": "approve",
                        "reviewer": body.reviewer,
                        "api_school_id": caller_school,
                        "refusal_code": code,
                        "consent_policy_slug": consent_slug or None,
                        "force": bool(body.force)},
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "WHATSAPP_CONSENT_REQUIRED",
                    "refusal_code": code,
                    "message": message,
                    "consent_policy_slug": consent_slug or None,
                },
            )

        if not consent_slug:
            _daily_consent_refusal(
                "CONSENT_POLICY_MISSING",
                "This daily class update was staged for WhatsApp without "
                "a consent policy, so the consent gate cannot run. "
                "Nothing was sent. Re-stage it with a WhatsApp consent "
                "policy slug and retry.",
            )
        unconsented = [
            recipient for recipient in (payload.get("recipients") or [])
            if not _whatsapp_recipient_consented(action_school, recipient)
        ]
        if unconsented:
            _daily_consent_refusal(
                "CONSENT_MISSING",
                "No active WhatsApp consent record for one or more "
                "families in this class update. Nothing was sent; "
                "reconnect consent, or re-stage the update by email.",
            )

    # Day 22 / G1: the curfew is an execution gate for every parent message that
    # declares a priority, not only the WhatsApp path.  A routine message is no
    # longer a 409: the human's approval is durable, the row moves to
    # PENDING_RELEASE and the release worker sends it at 07:00 GST after
    # re-running every gate.  `force` is a retry override, never a curfew
    # override; only URGENT_COMPLIANCE may send inside the window, and that
    # bypass is audited.  Legacy rows with no priority are unchanged.
    deferral: Optional[dict[str, Any]] = None
    if record["action"] in {
        "SEND_PARENT_NOTIFICATION", "SEND_FAMILY_DIGEST", "SEND_CAMPAIGN",
    }:
        priority = str(payload.get("priority") or "").strip().upper()
        if priority:
            window = curfew_guard.evaluate_curfew_window(priority=priority)
            if not window.get("allowed_now"):
                deferral = window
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

    # G1 — approve-and-queue.  Readiness has already run (curfew is advisory
    # there); a row that would be sent now is instead queued for 07:00 GST with
    # the decider's provenance.  No dispatch, no outbox row, no send.
    if deferral is not None:
        release_raw = deferral.get("release_at_utc")
        try:
            release_dt = (datetime.fromisoformat(str(release_raw))
                          if release_raw else
                          curfew_guard.next_release_at(priority=priority))
        except ValueError:
            release_dt = None
        if release_dt is not None and release_dt.tzinfo is None:
            release_dt = release_dt.replace(tzinfo=timezone.utc)
        if release_dt is None:
            # The guard refused but named no instant: fail closed rather than
            # queue a row the worker could never release.
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "CURFEW_ACTIVE",
                    "refusal_code": "CURFEW_ACTIVE",
                    "message": ("Routine parent message is inside the curfew "
                                "and no release time is known. Nothing was sent."),
                },
            )
        try:
            deferred_record = approval_store.defer(
                action_id,
                release_at=release_dt,
                deferred_reason=curfew_guard.DEFERRED_REASON,
                approved_by_user_id=actor,
                approved_by_role=role,
            )
        except KeyError:
            raise HTTPException(
                status_code=409,
                detail=f"Action '{action_id}' changed state while queuing; "
                       "nothing was sent. Refresh and review it again.",
            )
        release_iso = release_dt.astimezone(timezone.utc).isoformat()
        release_gst = deferral.get("release_at_gst") or release_dt.isoformat()
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="approval.deferred",
            outcome="DEFERRED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id,
                    "action": record["action"],
                    "decision": "approve",
                    "reviewer": body.reviewer,
                    "api_school_id": caller_school,
                    "domain": domain,
                    "applied_scope": applied_scope,
                    "priority": priority,
                    "reason": deferral.get("reason"),
                    "release_at": release_iso,
                    "release_at_gst": release_gst,
                    "deferred_reason": deferred_record.get("deferred_reason"),
                    "approved_by_user_id": actor,
                    "approved_by_role": role,
                    "force": bool(body.force),
                    "outbox_id": None},
        )
        try:
            from alan import events as alan_events
            alan_events.emit_event(
                school_id=str(action_school)[:64],
                source="approvals",
                event_type="approval.deferred",
                external_id=f"approval:{action_id}:DEFERRED",
                payload={
                    "action_id": str(action_id)[:64],
                    "action": str(record["action"])[:64],
                    "release_at": release_iso,
                },
            )
        except Exception:
            pass
        return JSONResponse(
            status_code=202,
            content={
                "status": "PENDING_RELEASE",
                "action_id": action_id,
                "action": record["action"],
                "resolution": "APPROVED",
                "executed_result": None,
                "deferred": True,
                "release_at": release_iso,
                "release_at_gst": release_gst,
                "message": (
                    f"Action {action_id} was approved by {body.reviewer} and "
                    f"queued for {_gst_label(release_dt)}. Nothing has been "
                    "sent yet: the release worker re-checks consent and "
                    "readiness before sending at that time."
                ),
            },
        )

    # G3 — claim BEFORE dispatch.  The defer decision above already ran, so a
    # curfew-queued row never takes an EXECUTING claim.  Only the claim winner
    # dispatches; everyone else replays EXECUTED or gets the typed 409.
    claimed = approval_store.claim_for_execution(action_id, actor)
    if claimed is None:
        current = approval_store.get(action_id)
        if current is not None and current["status"] == "EXECUTED":
            return _idempotent_executed_response(action_id, current)
        raise _execution_conflict(action_id, current, decision=body.decision)
    reclaimed = bool(claimed.pop("_claim_reclaimed", False))
    previous_claimed_at = claimed.pop("_previous_claimed_at", None)
    previous_actor = claimed.pop("_previous_actor", None)
    if reclaimed:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="execution.claim_reclaimed",
            outcome="RECLAIMED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id, "action": record["action"],
                    "previous_actor": previous_actor,
                    "previous_claimed_at": previous_claimed_at,
                    "approved_by_user_id": actor,
                    "approved_by_role": role},
        )
    try:
        result = _dispatch_side_effect(claimed, action_id)
    except Exception as exc:
        # Crash rule (G3): revert the claim ONLY when dispatch provably
        # reached no provider — i.e. no outbox row exists for this action.
        # If an outbox row exists (or its existence cannot be proved), the
        # provider may already have been called: never revert.  Resolve
        # EXECUTED with the failed result below (existing FAILED audit path)
        # so any retry replays through the outbox SUCCEEDED guard instead of
        # sending twice.
        prior_outbox = None
        outbox_read_failed = False
        try:
            prior_outbox = action_outbox_store.get_by_key(action_id)
        except Exception:
            outbox_read_failed = True
        if prior_outbox is None and not outbox_read_failed:
            approval_store.revert_claim(action_id)
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action="execution.claim_reverted",
                outcome="REVERTED",
                actor=actor,
                school_id=action_school,
                detail={"action_id": action_id, "action": record["action"],
                        "error": f"{type(exc).__name__}: {exc}",
                        "approved_by_user_id": actor,
                        "approved_by_role": role},
            )
            raise
        result = {"executed": False, "failed": True, "simulated": False,
                  "outbox_id": (prior_outbox or {}).get("id"),
                  "error": f"{type(exc).__name__}: {exc}"}
    if body.force:
        result["forced"] = True
    try:
        resolved = approval_store.resolve(
            action_id, "APPROVED", result,
            approved_by_user_id=actor, approved_by_role=role,
            from_status="EXECUTING")
    except KeyError:
        # The claim moved under us (stale-reclaimed and completed by another
        # execution).  Replay that stored result when there is one.
        current = approval_store.get(action_id)
        if current is not None and current["status"] == "EXECUTED":
            return _idempotent_executed_response(action_id, current)
        raise _execution_conflict(action_id, current, decision=body.decision)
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
                "note": body.note, "domain": domain,
                "applied_scope": applied_scope,
                "approved_by_user_id": actor,
                "approved_by_role": role,
                "force": bool(body.force)},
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

    # A2: re-stage is a propose action in the same domain, not a blanket
    # `approvals` grant.  approve satisfies propose through the rank ladder.
    actor = str(getattr(request.state, "person_id", "") or "").strip() or caller_school
    _require_fresh_perm_version(
        request,
        endpoint=f"POST /api/v1/approvals/{action_id}/restage",
        school_id=action_school, actor=actor,
    )
    domain, applied_scope = _require_approval_scope(
        record, request, action="propose",
        endpoint=f"POST /api/v1/approvals/{action_id}/restage",
        actor=actor, school_id=action_school,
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
            "domain": domain,
            "applied_scope": applied_scope,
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


@app.post("/api/v1/approvals/{action_id}/withdraw")
def withdraw_approval(action_id: str, request: Request) -> dict[str, Any]:
    """Withdraw a still-pending proposal the caller themselves staged.

    Decision 3: a proposer may withdraw their own pending item and never
    approve it.  This path rejects the row (no execution, no send) and is the
    only action a proposer can take on someone else's proposal: nothing.
    Legacy rows with no recorded ``created_by`` cannot be withdrawn here and
    must be rejected by a domain approver.
    """
    record = approval_store.get(action_id)
    if record is None:
        raise HTTPException(status_code=404,
                            detail=f"Action '{action_id}' not found")
    caller_school = _reject_cross_school(
        request, record.get("school_id"),
        f"POST /api/v1/approvals/{action_id}/withdraw",
    )
    action_school = record.get("school_id") or caller_school or "default"
    actor = str(getattr(request.state, "person_id", "") or "").strip() \
        or caller_school
    role = str(getattr(request.state, "role", "") or "")
    if str(record.get("status")) != "PENDING_HUMAN_APPROVAL":
        raise HTTPException(
            status_code=409,
            detail={"code": "WITHDRAW_NOT_PENDING",
                    "message": (f"Action '{action_id}' is "
                                f"{record.get('status')}; only a pending "
                                "proposal can be withdrawn.")},
        )
    proposer = str(record.get("created_by") or "").strip()
    if not proposer or proposer != actor:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="approvals.withdraw",
            outcome="DENIED",
            actor=actor,
            school_id=action_school,
            detail={"action_id": action_id,
                    "reason": "not_the_proposer",
                    "recorded_proposer": proposer or None},
        )
        raise _rbac_refusal(
            403, "WITHDRAW_FORBIDDEN",
            "Only the person who staged this proposal can withdraw it. "
            "Nothing was changed. An approver can reject it instead.",
            ("Ask a domain approver to reject the proposal",
             "Ask the proposer to withdraw it from their own session"),
        )
    note = "Withdrawn by the proposer before approval."
    resolved = approval_store.resolve(
        action_id, "REJECTED", None, rejection_reason=note,
        approved_by_user_id=actor, approved_by_role=role,
    )
    clinic_service.on_approval_resolved(action_id, "REJECTED", None)
    grading_engine.on_approval_resolved(action_id, "REJECTED", None)
    if str((record.get("payload") or {}).get("outreach_kind") or "") \
            == attendance_comms.OUTREACH_KIND:
        try:
            attendance_comms.mark_outreach_rejected(record.get("payload") or {})
        except Exception:
            pass
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action="approvals.withdraw",
        outcome="WITHDRAWN",
        actor=actor,
        school_id=action_school,
        detail={"action_id": action_id, "action": record.get("action"),
                "domain": _record_domain(record),
                "approved_by_user_id": actor,
                "approved_by_role": role,
                "note": note},
    )
    return {
        "status": "WITHDRAWN",
        "action_id": action_id,
        "action": record.get("action"),
        "school_id": action_school,
        "resolution": "REJECTED",
        "withdrawn_by": actor,
        "note": note,
        "message": (f"Action {action_id} was withdrawn and will not execute. "
                    "No approval or send was performed."),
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
    _require_fresh_perm_version(
        request, endpoint="POST /api/v1/approvals/execute-batch",
        school_id=caller_school,
        actor=str(getattr(request.state, "person_id", "") or "")
        or caller_school,
    )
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
    counts = {"executed": 0, "rejected": 0, "failed": 0, "blocked": 0,
              "deferred": 0}
    items: list[dict[str, Any]] = []
    for row in pending:
        action_id = str(row.get("action_id"))
        try:
            response = execute_approval(action_id, decision, request)
            # A deferred item returns a 202 JSONResponse so the single-action
            # route keeps its HTTP status; the batch unwraps either shape.
            if isinstance(response, ApprovalExecuteResponse):
                data = response.model_dump()
            else:
                data = json.loads(response.body)
            executed = data.get("executed_result") or {}
            if data.get("status") == "PENDING_RELEASE":
                counts["deferred"] += 1
            elif body.decision == "approve" and executed.get("failed"):
                counts["failed"] += 1
            else:
                counts["executed" if body.decision == "approve"
                       else "rejected"] += 1
            items.append({
                "action_id": action_id,
                "student_id": (row.get("payload") or {}).get("student_id"),
                "status": data.get("status"),
                "message": data.get("message"),
                "release_at": data.get("release_at"),
                "outbox_id": executed.get("outbox_id"),
                "error": executed.get("error"),
            })
        except HTTPException as exc:
            denied = exc.status_code in {401, 403}
            counts["blocked" if exc.status_code in {403, 409} else "failed"] += 1
            denied_item = {
                "action_id": action_id,
                "status": "DENIED" if exc.status_code == 403 else (
                    "BLOCKED" if exc.status_code == 409 else "FAILED"),
                "detail": exc.detail,
            }
            if not denied:
                denied_item["student_id"] = (
                    row.get("payload") or {}).get("student_id")
            items.append(denied_item)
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
    if not _is_principal_caller(request):
        allowed = _approvable_domains(request)
        domain_map = approval_store.domains_for_ids(
            [str(r.get("action_id") or "") for r in rows])
        rows = [
            r for r in rows
            if domain_map.get(str(r.get("action_id") or "")) in allowed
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
    action_school = record.get("school_id") or "default"
    actor = str(getattr(request.state, "person_id", "") or "").strip() \
        or getattr(request.state, "school_id", "default")
    role = str(getattr(request.state, "role", "") or "")
    _require_fresh_perm_version(
        request, endpoint=f"POST /api/v1/outbox/{outbox_id}/retry",
        school_id=action_school, actor=actor,
    )
    domain, applied_scope = _require_approval_scope(
        record, request, action="approve",
        endpoint=f"POST /api/v1/outbox/{outbox_id}/retry",
        actor=actor, school_id=action_school,
    )
    result = _dispatch_side_effect(record, row["action_id"])
    refreshed = action_outbox_store.get(outbox_id)
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=record["action"],
        outcome=("FAILED" if result.get("failed")
                 else ("SIMULATED" if result.get("simulated") else "EXECUTED")),
        actor=actor,
        school_id=record.get("school_id") or "default",
        detail={"action_id": row["action_id"], "retry": True,
                "outbox_id": outbox_id, "domain": domain,
                "applied_scope": applied_scope,
                "approved_by_user_id": actor,
                "approved_by_role": role,
                "result": _audit_result(result)},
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
                               budget_s: float = LLM_DRAFT_BUDGET_S,
                               *, school_id: str = "") -> list[str]:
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
                school_id=school_id or None,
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
    actor = str(getattr(request.state, "person_id", "") or school_id)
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
    note_bodies = draft_parent_notifications(draft_jobs, school_id=school_id)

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
            created_by=actor,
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

    summary = llm.summarize_violations(violations, school_id=school_id)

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

    enhanced = llm.rewrite_lesson(req.lesson_plan, gaps, req.subject,
                                  req.grade_level, school_id=school_id)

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
                created_by=str(getattr(request.state, "person_id", "")
                               or school_id),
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
            created_by=str(getattr(request.state, "person_id", "") or school_id),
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

    interpretation = llm.classify_executive_query(req.query, school_id=school_id)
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
            school_id=school_id,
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
                             school_id: str,
                             actor: str = "") -> list[dict[str, Any]]:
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
        action_id = approval_store.stage(
            "SYNC_SEN_TO_ESIS_PASS", "WRITE", reason, payload,
            created_by=actor)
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
        school_id=school_id,
    )
    if "SEN_" not in str(narrative.get("summary")) and gaps:
        narrative = fallback

    pass_sync_actions = _stage_pass_sync_actions(
        gaps_result["profiles"], school_id,
        actor=str(getattr(request.state, "person_id", "") or ""),
    ) if body.stage_pass_sync else []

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
    # This route is public: the tenant is the HMAC-signed webhook body, not a
    # request session. The signature check above authenticates that value.
    classification = classify_parent_message(body.text, school_id=school_id)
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
                payload, created_by="whatsapp",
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
        # Capability URL: no tenant in scope on this public path, so present
        # the token hash itself; the consent_tokens RLS policy authorises
        # exactly this row (tenant GUC or consent-token GUC).
        cur.execute("SELECT set_config('app.consent_token_hash', %s, true)",
                    (token_hash,))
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
        requested_channel = attendance_comms._norm_channel(body.channel)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # P0-1: a WhatsApp send must carry the consent namespace it was staged
    # under, otherwise the execute-time consent gate has nothing to check.
    # Non-WhatsApp staging is unchanged and never gains this key.
    consent_policy_slug: Optional[str] = None
    if requested_channel == "whatsapp":
        consent_policy_slug = _resolve_whatsapp_consent_policy(
            sid, body.consent_policy_slug)
        if not consent_policy_slug:
            message = (
                "WhatsApp outreach needs a consent policy slug, but none was "
                "supplied and this tenant has no configured default. Nothing "
                "was staged. Send consent_policy_slug in the request, or ask "
                "an administrator to configure the tenant default "
                f"({_WHATSAPP_CONSENT_POLICY_ENV})."
            )
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action="attendance.outreach.stage",
                outcome="REFUSED",
                actor=actor,
                school_id=sid,
                detail={
                    "channel": "whatsapp",
                    "refusal_code": "WHATSAPP_CONSENT_POLICY_MISSING",
                    "code": "WHATSAPP_CONSENT_POLICY_REQUIRED",
                    "message": message,
                    "approvals_written": 0,
                    "outbox_written": 0,
                },
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "WHATSAPP_CONSENT_POLICY_REQUIRED",
                    "refusal_code": "CONSENT_POLICY_MISSING",
                    "message": message,
                    "channel": "whatsapp",
                    "consent_policy_slug": None,
                    "next_steps": [
                        "Send consent_policy_slug with the staging request",
                        "Ask an administrator to configure the tenant default",
                    ],
                },
            )
    try:
        return attendance_comms.stage_attendance_outreach(
            sid, approval_store=approval_store, actor=actor,
            student_ids=body.student_ids, grade_level=body.grade_level,
            since=body.since, until=body.until, min_stage=body.min_stage,
            channel=requested_channel, language=body.language,
            priority=body.priority,
            include_sen_support=body.include_sen_support,
            include_lateness=body.include_lateness,
            late_threshold=body.late_threshold,
            consolidate_family=body.consolidate_family,
            dry_run=body.dry_run, force=body.force,
            batch_label=body.batch_label,
            public_holidays=body.public_holidays, now_utc=body.now_utc,
            consent_policy_slug=consent_policy_slug,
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


_TEACHER_ASSIGN_ACTION = "POST /api/v1/grading/teacher-assignments"
_TEACHER_ASSIGN_MANAGER_ROLES: frozenset[str] = frozenset({
    "principal", "headmaster", "admin", "front_office",
})


def _teacher_assignment_row(row: tuple) -> dict[str, Any]:
    return {
        "school_id": str(row[0]),
        "person_id": str(row[1]),
        "class_ref": str(row[2]),
        "scope_kind": str(row[3]),
        "created_by": str(row[4] or ""),
        "created_at": (row[5].isoformat() if hasattr(row[5], "isoformat")
                       else str(row[5] or "")),
        "updated_at": (row[6].isoformat() if hasattr(row[6], "isoformat")
                       else str(row[6] or "")),
    }


@app.post("/api/v1/grading/teacher-assignments")
def assign_teacher_class(body: TeacherClassAssignmentRequest,
                         request: Request) -> dict[str, Any]:
    """Upsert one teacher class assignment (Teacher Sector Step 0 §3.1).

    Managed by a principal or the front office.  Tenant comes from the
    authenticated session only — the body has no ``school_id``, so a
    cross-school assignment is impossible by construction.  A teacher
    creating an assignment is refused in plain English and audited.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    caller_role = str(getattr(request.state, "role", "") or "")

    def _deny(status_code: int, code: str, detail: str,
              try_next: tuple[str, ...], outcome: str,
              extra: Optional[dict[str, Any]] = None) -> None:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_TEACHER_ASSIGN_ACTION,
            outcome=outcome,
            actor=actor,
            school_id=school_id,
            detail={"session_role": caller_role, **(extra or {})},
        )
        raise _rbac_refusal(status_code, code, detail, try_next)

    _require_fresh_perm_version(
        request, endpoint=_TEACHER_ASSIGN_ACTION,
        school_id=school_id, actor=actor,
    )
    if caller_role not in _TEACHER_ASSIGN_MANAGER_ROLES:
        _deny(
            403, "TEACHER_ASSIGNMENT_FORBIDDEN",
            "Only a principal or the front office can assign teachers to "
            "classes. Nothing was changed. Ask a principal or the front "
            "office to make this assignment.",
            ("Ask a principal to assign the class",
             "Ask the front office to assign the class"),
            "teacher_class_assignment_denied",
        )
    person_id = str(body.person_id or "").strip()[:128]
    if not person_id:
        _deny(
            400, "PERSON_ID_REQUIRED",
            "A teacher identifier is required, and nothing was changed. "
            "Pass the person_id shown in the school roster and try again.",
            ("Open the roster to copy the person_id",
             "Ask the school administrator for the teacher identifier"),
            "teacher_class_assignment_invalid_person",
        )
    class_ref = str(body.class_ref or "").strip()[:128]
    if not class_ref or not grading_engine.parse_teacher_class_ref(class_ref):
        _deny(
            400, "INVALID_CLASS_REF",
            f"'{class_ref[:64]}' does not name a class this school can "
            "assign. Nothing was changed. Enter the grade for the class "
            "(for example '3' or 'Grade 3'; for a department, the grades "
            "it covers such as '3,4') and try again.",
            ("Use a grade token such as '3' or 'Grade 3'",
             "Ask the front office which class reference to use"),
            "teacher_class_assignment_invalid_ref",
            {"requested_class_ref": class_ref[:64]},
        )
    scope_kind = str(body.scope_kind or "class").strip().lower()
    if scope_kind not in {"class", "department"}:
        _deny(
            400, "INVALID_SCOPE_KIND",
            f"'{scope_kind[:32]}' is not a scope this school can assign. "
            "Nothing was changed. Use 'class' for one homeroom class or "
            "'department' for a dept head's department.",
            ("Use scope_kind 'class' or 'department'",),
            "teacher_class_assignment_invalid_scope",
            {"requested_scope_kind": scope_kind[:32]},
        )
    try:
        _ensure_teacher_class_schema()
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "INSERT INTO teacher_class_assignments "
                "(school_id, person_id, class_ref, scope_kind, created_by, "
                " created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, NOW(), NOW()) "
                "ON CONFLICT (school_id, person_id, class_ref, scope_kind) "
                "DO UPDATE SET created_by = EXCLUDED.created_by, "
                "    updated_at = NOW() "
                "RETURNING school_id, person_id, class_ref, scope_kind, "
                "    created_by, created_at, updated_at",
                (school_id, person_id, class_ref, scope_kind, actor),
            )
            fresh = cur.fetchone()
        if not fresh:
            raise RuntimeError("teacher class assignment upsert returned no row")
    except Exception as exc:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action=_TEACHER_ASSIGN_ACTION,
            outcome="teacher_class_assignment_failed",
            actor=actor,
            school_id=school_id,
            detail={"person_id": person_id, "error": type(exc).__name__},
        )
        raise _rbac_refusal(
            503, "TEACHER_ASSIGNMENT_UNAVAILABLE",
            "The class assignment could not be saved because the school "
            "database is unavailable. Nothing was changed. Try again once "
            "the database is back.",
            ("Try again in a moment",
             "Check the school database status with the system administrator"),
        ) from exc
    assignment = _teacher_assignment_row(fresh)
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=_TEACHER_ASSIGN_ACTION,
        outcome="teacher_class_assigned",
        actor=actor,
        school_id=school_id,
        detail={"person_id": person_id, "class_ref": class_ref,
                "scope_kind": scope_kind},
    )
    return {
        "status": "OK",
        "assignment": assignment,
        "message": (
            f"{person_id} is now assigned to class {class_ref} "
            f"({scope_kind}) at this school."
        ),
    }


@app.get("/api/v1/grading/teacher-assignments")
def list_teacher_classes(request: Request,
                         person_id: Optional[str] = None) -> dict[str, Any]:
    """List class assignments for the caller's school (Step 0 §3.1).

    Tenant from the session only.  Managers (principal/front-office) see
    the school's assignments; a class-scoped teacher sees only their own.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    caller_role = str(getattr(request.state, "role", "") or "")
    _ensure_teacher_class_schema()
    columns = ("school_id, person_id, class_ref, scope_kind, created_by, "
               "created_at, updated_at")
    with get_pg_cursor() as (cur, _conn):
        if caller_role in _TEACHER_ASSIGN_MANAGER_ROLES:
            if person_id:
                cur.execute(
                    f"SELECT {columns} FROM teacher_class_assignments "
                    "WHERE school_id = %s AND person_id = %s "
                    "ORDER BY person_id, class_ref, scope_kind",
                    (school_id, str(person_id)[:128]),
                )
            else:
                cur.execute(
                    f"SELECT {columns} FROM teacher_class_assignments "
                    "WHERE school_id = %s "
                    "ORDER BY person_id, class_ref, scope_kind",
                    (school_id,),
                )
        elif caller_role in grading_engine.CLASS_SCOPED_ROLES:
            cur.execute(
                f"SELECT {columns} FROM teacher_class_assignments "
                "WHERE school_id = %s AND person_id = %s "
                "ORDER BY class_ref, scope_kind",
                (school_id, actor),
            )
        else:
            audit_log.record(
                audit_log.EVENT_AUTH,
                action="GET /api/v1/grading/teacher-assignments",
                outcome="teacher_class_list_denied",
                actor=actor,
                school_id=school_id,
                detail={"session_role": caller_role},
            )
            raise _rbac_refusal(
                403, "TEACHER_ASSIGNMENT_FORBIDDEN",
                "Class assignments are managed by a principal or the front "
                "office. Nothing was shown. Ask a principal or the front "
                "office if you need your class assignment.",
                ("Ask a principal or the front office",),
            )
        rows = [_teacher_assignment_row(row) for row in cur.fetchall()]
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "assignments": rows}


# ---------------------------------------------------------------------------
# Teacher Sector Step 1 (§4) — morning register.
#
# One attendance_logs row per student+date is the system of record; a
# teacher write upserts that row and stamps source='teacher_register'.
# A mark that disagrees with a prior SIS/clinic row is recorded AND
# returned as a discrepancy (flagged to the front office via the audit
# detail), never silently overwritten.  The office lock is the
# school-set time MSOE_REGISTER_LOCK_TIME (HH:MM GST, read per request;
# default 23:59 GST — end of day).  Once locked, the whole submission
# is refused with a typed plain-English refusal meaning the front
# office makes the correction; nothing is partially saved.
# ---------------------------------------------------------------------------

_REGISTER_ACTION_GET = "GET /api/v1/grading/register"
_REGISTER_ACTION_POST = "POST /api/v1/grading/register"
_REGISTER_LOCK_ENV = "MSOE_REGISTER_LOCK_TIME"
_REGISTER_STATUSES = frozenset({"present", "absent", "late", "excused"})
_REGISTER_UNRESTRICTED_ROLES: frozenset[str] = frozenset({
    "principal", "headmaster", "admin", "front_office",
})


class _RegisterLocked(Exception):
    """The office lock passed between the pre-check and the write txn."""


def _register_lock_clock() -> tuple[int, int]:
    """Office-lock time of day (GST) from the school setting, else 23:59."""
    raw = str(os.environ.get(_REGISTER_LOCK_ENV) or "").strip()
    try:
        hour_text, minute_text = raw.split(":")
        hour, minute = int(hour_text), int(minute_text)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (TypeError, ValueError):
        pass
    return 23, 59


def _register_lock_at(day: date) -> datetime:
    hour, minute = _register_lock_clock()
    return datetime(day.year, day.month, day.day, hour, minute,
                    tzinfo=curfew_guard.GST)


def _register_editable(day: date,
                       now_gst: Optional[datetime] = None) -> bool:
    """True while ``day``'s register is still open (today, before lock)."""
    now = now_gst or datetime.now(curfew_guard.GST)
    return day <= now.date() and now < _register_lock_at(day)


def _register_audit(endpoint: str, outcome: str, school_id: str,
                    actor: str, detail: Optional[dict[str, Any]] = None) -> None:
    audit_log.record(
        audit_log.EVENT_SIDE_EFFECT,
        action=endpoint,
        outcome=outcome,
        actor=actor,
        school_id=school_id,
        detail=detail or {},
    )


def _parse_register_date(raw: Any, *, endpoint: str, school_id: str,
                         actor: str) -> date:
    text = str(raw or "").strip()
    if not text:
        return datetime.now(curfew_guard.GST).date()
    parsed: Optional[date] = None
    if len(text) == 10:
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            parsed = None
    if parsed is None:
        _register_audit(endpoint, "register_date_invalid", school_id, actor,
                        {"requested_date": text[:32]})
        raise _rbac_refusal(
            400, "REGISTER_DATE_INVALID",
            f"'{text[:32]}' is not a register date. Nothing was changed. "
            "Use a date like 2026-12-12 (today, GST) and try again.",
            ("Use today's date in YYYY-MM-DD form",),
        )
    return parsed


def _register_scope(request: Request, school_id: str, actor: str,
                    endpoint: str) -> Optional[set[int]]:
    """Grades this caller may register, or None for the whole school.

    Principal/front-office callers register any grade.  Teacher and
    dept_head callers are scoped by their Step 0
    ``teacher_class_assignments`` rows (fail-closed: no usable row
    means the empty set).  Any other role is refused in plain English.
    """
    role = _effective_role(request)
    if role in _REGISTER_UNRESTRICTED_ROLES:
        return None
    if role in grading_engine.CLASS_SCOPED_ROLES:
        _ensure_teacher_class_schema()
        allowed = grading_engine.resolve_allowed_grades(
            school_id, _grading_caller_scope(request))
        return set(allowed or set())
    _register_audit(endpoint, "register_forbidden_role", school_id, actor,
                    {"session_role": role})
    raise _rbac_refusal(
        403, "REGISTER_FORBIDDEN",
        "Only a class teacher, a department head, the front office or a "
        "principal can take the morning register. Nothing was shown or "
        "saved. Ask your class teacher or the front office for today's "
        "register.",
        ("Ask the front office to take the register",
         "Ask a principal if you need register access"),
    )


@app.get("/api/v1/grading/register")
def get_morning_register(request: Request,
                         date: Optional[str] = None) -> dict[str, Any]:
    """Today's (or ``?date=``) class register for the caller (§4).

    Tenant and class scope come from the authenticated session only.
    Each student carries the day's existing attendance status/source
    (both null when unmarked); existing SIS/clinic rows the teacher
    has not yet confirmed surface as discrepancies with
    ``teacher_status`` null.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    _ensure_attendance_register_schema()
    allowed = _register_scope(request, school_id, actor, _REGISTER_ACTION_GET)
    reg_date = _parse_register_date(date, endpoint=_REGISTER_ACTION_GET,
                                    school_id=school_id, actor=actor)
    now_gst = datetime.now(curfew_guard.GST)
    lock_at = _register_lock_at(reg_date).isoformat()
    students: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    marked = 0
    grades_present: set[int] = set()
    if allowed is None or allowed:
        with get_pg_cursor() as (cur, _conn):
            scope_sql = ""
            params: list[Any] = [reg_date, school_id]
            if allowed:
                scope_sql = " AND s.grade_level = ANY(%s)"
                params.append(sorted(allowed))
            cur.execute(
                "SELECT s.student_id, s.first_name, s.last_name, "
                "       s.grade_level, a.status, a.source "
                "FROM students s "
                "LEFT JOIN attendance_logs a "
                "  ON a.student_id = s.student_id "
                " AND a.attendance_date = %s "
                f"WHERE s.school_id = %s AND s.is_active{scope_sql} "
                "ORDER BY s.grade_level, s.last_name, s.first_name, "
                "         s.student_id",
                params,
            )
            rows = cur.fetchall()
        for row in rows:
            status = str(row[4]) if row[4] is not None else None
            source = str(row[5]) if row[5] is not None else None
            grade_level = int(row[3])
            grades_present.add(grade_level)
            students.append({
                "student_id": int(row[0]),
                "name": f"{row[1]} {row[2]}".strip(),
                "grade_level": grade_level,
                "status": status,
                "source": source,
            })
            if status is not None:
                marked += 1
                if source != "teacher_register":
                    discrepancies.append({
                        "student_id": int(row[0]),
                        "teacher_status": None,
                        "system_status": status,
                    })
    class_grades = grades_present if allowed is None else set(allowed or set())
    return {
        "status": "OK",
        "date": reg_date.isoformat(),
        "editable": _register_editable(reg_date, now_gst),
        "lock_at": lock_at,
        "classes": [str(grade) for grade in sorted(class_grades)],
        "students": students,
        "marked_count": marked,
        "total_count": len(students),
        "discrepancies": discrepancies,
    }


@app.post("/api/v1/grading/register")
def post_morning_register(body: RegisterRequest,
                          request: Request) -> dict[str, Any]:
    """Submit the morning register: idempotent upsert, one row/day (§4).

    Out-of-scope or invalid-status entries are skipped with a reason;
    in-scope entries upsert the day's single row stamped
    ``source='teacher_register'``.  A save contradicting a prior
    SIS/clinic status is returned (and audited) as a discrepancy for
    the front office.  Once the register locks, the whole submission
    is refused — nothing is partially saved.
    """
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    _require_fresh_perm_version(
        request, endpoint=_REGISTER_ACTION_POST,
        school_id=school_id, actor=actor,
    )
    _ensure_attendance_register_schema()
    allowed = _register_scope(request, school_id, actor, _REGISTER_ACTION_POST)
    reg_date = _parse_register_date(body.date, endpoint=_REGISTER_ACTION_POST,
                                    school_id=school_id, actor=actor)
    today = datetime.now(curfew_guard.GST).date()
    if reg_date > today:
        _register_audit(_REGISTER_ACTION_POST, "register_date_in_future",
                        school_id, actor, {"date": reg_date.isoformat()})
        raise _rbac_refusal(
            400, "REGISTER_DATE_IN_FUTURE",
            f"The register date {reg_date.isoformat()} is in the future. "
            "Nothing was saved. Take today's register, or pick today or "
            "an earlier date.",
            ("Use today's date", "Ask the front office if the date is wrong"),
        )
    lock_at = _register_lock_at(reg_date)
    if not _register_editable(reg_date):
        _register_audit(_REGISTER_ACTION_POST, "register_locked",
                        school_id, actor,
                        {"date": reg_date.isoformat(),
                         "lock_at": lock_at.isoformat(),
                         "saved_count": 0, "discrepancy_count": 0})
        raise _rbac_refusal(
            409, "REGISTER_LOCKED",
            f"The register for {reg_date.isoformat()} locked at "
            f"{lock_at.isoformat()}. Nothing was saved. Ask the front "
            "office to make the correction — once locked, the register "
            "is the school's legal record for the day.",
            ("Ask the front office to correct the register",),
        )

    # One mark per child per submission: a repeated student_id keeps the
    # last entry, so saved_count counts children, not lines.
    entries_by_student: dict[int, RegisterEntryRequest] = {}
    for entry in body.entries or []:
        entries_by_student[int(entry.student_id)] = entry

    saved = 0
    skipped: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    try:
        with get_pg_cursor() as (cur, _conn):
            if not _register_editable(reg_date):
                raise _RegisterLocked()
            if allowed is None:
                cur.execute(
                    "SELECT student_id FROM students "
                    "WHERE school_id = %s AND is_active", (school_id,))
            elif allowed:
                cur.execute(
                    "SELECT student_id FROM students "
                    "WHERE school_id = %s AND is_active "
                    "AND grade_level = ANY(%s)",
                    (school_id, sorted(allowed)))
            else:
                cur.execute(
                    "SELECT student_id FROM students WHERE FALSE")
            in_scope = {int(row[0]) for row in cur.fetchall()}
            for student_id, entry in entries_by_student.items():
                if student_id not in in_scope:
                    skipped.append({"student_id": student_id,
                                    "reason": "out_of_scope"})
                    continue
                status = str(entry.status or "").strip().lower()
                if status not in _REGISTER_STATUSES:
                    skipped.append({"student_id": student_id,
                                    "reason": "invalid_status"})
                    continue
                note_text = str(entry.note or "").strip()[:255] or None
                cur.execute(
                    "SELECT status, source FROM attendance_logs "
                    "WHERE student_id = %s AND attendance_date = %s "
                    "FOR UPDATE", (student_id, reg_date))
                prior = cur.fetchone()
                cur.execute(
                    "INSERT INTO attendance_logs "
                    "(school_id, student_id, attendance_date, status, "
                    " source, notes) "
                    "VALUES (%s, %s, %s, %s, 'teacher_register', %s) "
                    "ON CONFLICT (student_id, attendance_date) DO UPDATE SET "
                    "status = EXCLUDED.status, "
                    "source = 'teacher_register', "
                    "school_id = EXCLUDED.school_id, "
                    "notes = CASE WHEN EXCLUDED.notes IS NOT NULL "
                    "THEN EXCLUDED.notes ELSE attendance_logs.notes END",
                    (school_id, student_id, reg_date, status, note_text),
                )
                saved += 1
                if prior is not None:
                    prior_status = str(prior[0])
                    prior_source = str(prior[1] or "sis")
                    if (prior_source != "teacher_register"
                            and prior_status != status):
                        discrepancies.append({
                            "student_id": student_id,
                            "teacher_status": status,
                            "system_status": prior_status,
                        })
    except _RegisterLocked:
        _register_audit(_REGISTER_ACTION_POST, "register_locked",
                        school_id, actor,
                        {"date": reg_date.isoformat(),
                         "lock_at": lock_at.isoformat(),
                         "saved_count": 0, "discrepancy_count": 0})
        raise _rbac_refusal(
            409, "REGISTER_LOCKED",
            f"The register for {reg_date.isoformat()} locked at "
            f"{lock_at.isoformat()}. Nothing was saved. Ask the front "
            "office to make the correction — once locked, the register "
            "is the school's legal record for the day.",
            ("Ask the front office to correct the register",),
        ) from None
    except Exception as exc:
        _register_audit(_REGISTER_ACTION_POST, "teacher_register_failed",
                        school_id, actor,
                        {"date": reg_date.isoformat(),
                         "error": type(exc).__name__})
        raise _rbac_refusal(
            503, "REGISTER_UNAVAILABLE",
            "The register could not be saved because the school database "
            "is unavailable. Nothing was changed. Try again once the "
            "database is back.",
            ("Try again in a moment",
             "Check the school database status with the administrator"),
        ) from exc
    _register_audit(
        _REGISTER_ACTION_POST, "teacher_register_saved", school_id, actor,
        {
            "date": reg_date.isoformat(),
            "saved_count": saved,
            "skipped_count": len(skipped),
            "discrepancy_count": len(discrepancies),
            "discrepancy_student_ids": [d["student_id"]
                                        for d in discrepancies],
        },
    )
    return {
        "status": "OK",
        "date": reg_date.isoformat(),
        "saved_count": saved,
        "skipped": skipped,
        "discrepancies": discrepancies,
    }


# ---------------------------------------------------------------------------
# Teacher Sector Step 3 (§6) — daily class update.
#
# One message type: the teacher selects today's bullets, the school
# approves, and the existing approved dispatch sends it on the official
# channel only — never a personal channel, never a direct send. Staging
# creates exactly one family-domain approval (SEND_CAMPAIGN action, so
# the campaign preflight's multi-recipient checks apply) and sends
# nothing. Execution reuses execute_approval's family:approve scope,
# WhatsApp consent and curfew-defer gates, then
# _dispatch_daily_class_update's per-recipient outbox rows.
#
# WhatsApp template choice: no provider_template is staged. The
# template registry (alan/whatsapp_templates.py) has no daily-update
# stage and its allowlisted variables deliberately never carry free
# text, so bullets cannot ride a template variable without weakening
# that invariant. The send therefore uses the existing plain-text
# WhatsApp path (messaging.deliver_whatsapp with no template staged,
# as SEND_FAMILY_DIGEST does). A future daily-update Meta template
# would be a registry addition, not a staging workaround.
#
# Maker≠checker: spec §3.3 scopes it to grading publish, and §10 puts
# generalising it beyond grading publish explicitly out of the pilot,
# so it is not enforced here. ``created_by`` is still stamped at stage;
# the staging teacher is blocked at execute by the family:approve
# scope gate (teachers hold none), which is the §6 "human approves"
# rule. Spec §6 limits are qualitative; the numeric pilot limits
# (1-10 bullets, <=280 chars after trim) are the frozen contract.
# ---------------------------------------------------------------------------

_DAILY_UPDATE_ACTION = "POST /api/v1/grading/class-update/stage"
_DAILY_UPDATE_KIND = "daily_class_update"
_DAILY_UPDATE_MAX_BULLETS = 10
_DAILY_UPDATE_MAX_BULLET_CHARS = 280
_DAILY_UPDATE_UNRESTRICTED_ROLES: frozenset[str] = frozenset({
    "principal", "headmaster", "admin", "front_office", "vice_principal",
})
_DAILY_UPDATE_SCOPED_ROLES: frozenset[str] = frozenset({
    "teacher", "dept_head",
})


@app.post("/api/v1/grading/class-update/stage")
def stage_daily_class_update(body: DailyClassUpdateStageRequest,
                             request: Request) -> dict[str, Any]:
    """Stage one daily class update for human approval. Nothing sends."""
    school_id = str(getattr(request.state, "school_id", "default")
                    or "default")[:64]
    actor = str(getattr(request.state, "person_id", "") or "").strip()[:128] \
        or "unknown"
    role = _effective_role(request)

    def _refuse(status_code: int, code: str, message: str,
                try_next: tuple[str, ...],
                extra: Optional[dict[str, Any]] = None) -> None:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action=_DAILY_UPDATE_ACTION,
            outcome="REFUSED",
            actor=actor,
            school_id=school_id,
            detail={"refusal_code": code, "session_role": role,
                    **(extra or {})},
        )
        raise _rbac_refusal(status_code, code, message, try_next)

    _require_fresh_perm_version(
        request, endpoint=_DAILY_UPDATE_ACTION,
        school_id=school_id, actor=actor,
    )
    if role not in _DAILY_UPDATE_UNRESTRICTED_ROLES \
            and role not in _DAILY_UPDATE_SCOPED_ROLES:
        _refuse(
            403, "DAILY_UPDATE_FORBIDDEN",
            "Only a class teacher, a department head, the front office, "
            "a vice principal or a principal can stage a daily class "
            "update. Nothing was staged or sent. Ask your class teacher "
            "or the front office to send today's update.",
            ("Ask the class teacher to stage the update",
             "Ask the front office for help"),
        )
    grades = grading_engine.parse_teacher_class_ref(body.grade_level)
    if len(grades) != 1:
        _refuse(
            400, "INVALID_GRADE_LEVEL",
            f"'{str(body.grade_level or '')[:32]}' does not name one "
            "class grade. Nothing was staged or sent. Enter the grade "
            "for the class (for example '3' or 'Grade 3') and try again.",
            ("Use a grade token such as '3' or 'Grade 3'",),
            {"requested_grade_level": str(body.grade_level or "")[:32]},
        )
    grade = next(iter(grades))
    channel = str(body.channel or "").strip().lower()
    if channel not in {"email", "whatsapp"}:
        _refuse(
            400, "INVALID_CHANNEL",
            f"'{channel[:32]}' is not a channel a daily class update "
            "can use. Nothing was staged or sent. Stage it as email "
            "or WhatsApp on the school's official channel.",
            ("Stage the update by email", "Stage the update by WhatsApp"),
            {"requested_channel": channel[:32]},
        )
    bullets = [str(item or "").strip() for item in (body.bullets or [])]
    if not bullets or len(bullets) > _DAILY_UPDATE_MAX_BULLETS \
            or any(not item for item in bullets):
        _refuse(
            400, "DAILY_UPDATE_BULLETS_INVALID",
            f"A daily class update needs 1 to {_DAILY_UPDATE_MAX_BULLETS} "
            "bullets, each with text. Nothing was staged or sent. Add "
            "today's bullets (one line each) and try again.",
            ("Select today's bullets from the update screen",),
            {"bullet_count": len(bullets)},
        )
    if any(len(item) > _DAILY_UPDATE_MAX_BULLET_CHARS for item in bullets):
        _refuse(
            400, "DAILY_UPDATE_BULLETS_INVALID",
            f"One bullet is longer than {_DAILY_UPDATE_MAX_BULLET_CHARS} "
            "characters. Nothing was staged or sent. Shorten that "
            "bullet to one line and try again.",
            ("Shorten the long bullet",),
            {"bullet_count": len(bullets)},
        )
    if role in _DAILY_UPDATE_SCOPED_ROLES:
        _ensure_teacher_class_schema()
        allowed = grading_engine.resolve_allowed_grades(
            school_id, _grading_caller_scope(request))
        if grade not in (allowed or set()):
            _refuse(
                403, "CLASS_SCOPE_DENIED",
                f"Grade {grade} is not a class assigned to you, so this "
                "daily class update cannot be staged from your session. "
                "Nothing was staged or sent. Ask a principal or the "
                "front office to assign you that class, or ask the "
                "class teacher to stage the update.",
                ("Ask the class teacher to stage the update",
                 "Ask a principal or the front office about your class assignment"),
                {"requested_grade_level": str(grade)},
            )
    try:
        with get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT student_id, first_name, last_name, parent_email, "
                "parent_phone FROM students "
                "WHERE school_id = %s AND grade_level = %s AND is_active "
                "ORDER BY student_id",
                (school_id, grade),
            )
            students = cur.fetchall()
    except Exception as exc:
        _refuse(
            503, "DAILY_UPDATE_UNAVAILABLE",
            "The class roster could not be read because the school "
            "database is unavailable. Nothing was staged or sent. "
            "Try again once the database is back.",
            ("Try again in a moment",),
            {"error": type(exc).__name__},
        )
    # Privacy/template safety: a class update goes to every family, so
    # no bullet may name a student in this class/grade (first, last or
    # full name). The refusal carries only the bullet position.
    name_candidates: list[str] = []
    for _sid, first, last, _email, _phone in students:
        for candidate in (f"{first or ''} {last or ''}".strip(),
                          str(first or "").strip(),
                          str(last or "").strip()):
            if len(candidate) >= 2 and candidate.lower() not in name_candidates:
                name_candidates.append(candidate.lower())
    for index, bullet in enumerate(bullets):
        named = any(
            re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])",
                      bullet, re.IGNORECASE)
            for name in name_candidates
        )
        if named:
            _refuse(
                400, "DAILY_UPDATE_STUDENT_NAMED",
                "One of the bullets names a student in this class. "
                "Nothing was staged or sent: a class update goes to "
                "every family, so remove individual student names and "
                "stage a general class message instead.",
                ("Remove the student's name from the bullet",
                 "Message that family individually through the office"),
                {"bullet_index": index},
            )
        if pii_guard.redact_free_text(bullet)[1] > 0:
            _refuse(
                400, "DAILY_UPDATE_BULLET_PII",
                "One of the bullets looks like it contains an email "
                "address, phone number or Emirates ID. Nothing was "
                "staged or sent. Remove those contact details and "
                "stage the update again.",
                ("Remove contact details from the bullet",),
                {"bullet_index": index},
            )
    consent_policy_slug: Optional[str] = None
    if channel == "whatsapp":
        consent_policy_slug = _resolve_whatsapp_consent_policy(
            school_id, body.consent_policy_slug)
        if not consent_policy_slug:
            message = (
                "WhatsApp class updates need a consent policy slug, "
                "but none was supplied and this tenant has no "
                "configured default. Nothing was staged or sent. "
                "Send consent_policy_slug in the request, or ask an "
                "administrator to configure the tenant default "
                f"({_WHATSAPP_CONSENT_POLICY_ENV})."
            )
            audit_log.record(
                audit_log.EVENT_APPROVAL,
                action=_DAILY_UPDATE_ACTION,
                outcome="REFUSED",
                actor=actor,
                school_id=school_id,
                detail={
                    "channel": "whatsapp",
                    "refusal_code": "WHATSAPP_CONSENT_POLICY_MISSING",
                    "code": "WHATSAPP_CONSENT_POLICY_REQUIRED",
                    "grade_level": str(grade),
                    "approvals_written": 0,
                    "outbox_written": 0,
                },
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "WHATSAPP_CONSENT_POLICY_REQUIRED",
                    "refusal_code": "CONSENT_POLICY_MISSING",
                    "message": message,
                    "detail": message,
                    "channel": "whatsapp",
                    "consent_policy_slug": None,
                    "next_steps": [
                        "Send consent_policy_slug with the staging request",
                        "Ask an administrator to configure the tenant default",
                    ],
                },
            )
    # Guardian recipients: one per usable contact on the chosen channel;
    # siblings sharing a contact are one recipient covering every child.
    recipients_by_contact: dict[str, dict[str, Any]] = {}
    student_count = 0
    for student_id, _first, _last, parent_email, parent_phone in students:
        if channel == "email":
            contact = str(parent_email or "").strip()
            if "@" not in contact or " " in contact \
                    or "." not in contact.rsplit("@", 1)[-1]:
                continue
            dedup_key = contact.lower()
        else:
            contact = str(parent_phone or "").strip()
            digits = re.sub(r"[^0-9]", "", contact)
            if not 8 <= len(digits) <= 15:
                continue
            dedup_key = digits
        student_count += 1
        recipient = recipients_by_contact.get(dedup_key)
        if recipient is None:
            recipient = {
                "to": contact,
                "language": "en",
                "routing": channel,
                "student_ids": [],
                "family_id": dedup_key,
                "merged_siblings": 0,
            }
            recipients_by_contact[dedup_key] = recipient
        recipient["student_ids"].append(int(student_id))
        recipient["merged_siblings"] = len(recipient["student_ids"]) - 1
    recipients = list(recipients_by_contact.values())
    if not recipients:
        _refuse(
            409, "DAILY_UPDATE_NO_RECIPIENTS",
            f"No family in Grade {grade} has a usable "
            f"{'email address' if channel == 'email' else 'WhatsApp phone number'} "
            "on file, so there is nobody to send this update to. "
            "Nothing was staged or sent. Ask the front office to "
            "complete guardian contacts for this class.",
            ("Ask the front office to complete guardian contacts",),
            {"requested_grade_level": str(grade), "channel": channel},
        )
    subject = f"Daily class update — Grade {grade}"
    body_text = "\n".join([subject, "", *[f"• {item}" for item in bullets]])
    campaign_key = "daily_class_update_" + hashlib.sha256(
        f"{school_id}:{grade}:{actor}:{time.time_ns()}".encode("utf-8")
    ).hexdigest()[:12]
    payload: dict[str, Any] = {
        "school_id": school_id,
        "channel": channel,
        "kind": _DAILY_UPDATE_KIND,
        "grade_level": str(grade),
        "bullets": bullets,
        "subject": subject,
        "body": body_text,
        "recipients": recipients,
        "recipient_count": len(recipients),
        "student_count": student_count,
        "campaign_key": campaign_key,
        "priority": "ROUTINE",
        "basis": {
            "source": "daily class update",
            "grade_level": str(grade),
            "channel": channel,
            "bullet_count": len(bullets),
        },
    }
    if channel == "whatsapp":
        payload["consent_policy_slug"] = consent_policy_slug
    approval_id = approval_store.stage(
        campaign_service.CAMPAIGN_ACTION, "WRITE",
        (f"Daily class update for Grade {grade} on {channel} to "
         f"{len(recipients)} guardian(s) covering {student_count} "
         "student(s); awaiting human approval — nothing sent."),
        payload, domain="family", created_by=actor,
    )
    audit_log.record(
        audit_log.EVENT_APPROVAL,
        action=_DAILY_UPDATE_ACTION,
        outcome="STAGED",
        actor=actor,
        school_id=school_id,
        detail={
            "approval_id": approval_id,
            "domain": "family",
            "channel": channel,
            "grade_level": str(grade),
            "bullet_count": len(bullets),
            "recipient_count": len(recipients),
            "student_count": student_count,
            "campaign_key": campaign_key,
            "approvals_written": 1,
            "outbox_written": 0,
        },
    )
    return {
        "status": "OK",
        "approval_id": approval_id,
        "domain": "family",
        "channel": channel,
        "recipient_count": len(recipients),
        "student_count": student_count,
        "message": "waiting for approval — nothing sent yet",
    }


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
        school_id, subject=subject, status=status, limit=limit,
        caller_scope=_grading_caller_scope(request))
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "assessments": rows}


@app.get("/api/v1/grading/assessments/{assessment_id}")
def grading_assessment_detail(assessment_id: int, request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    assessment = grading_engine.get_assessment(
        school_id, assessment_id, caller_scope=_grading_caller_scope(request))
    if assessment is None:
        raise HTTPException(status_code=404, detail="Assessment not found")
    submissions = grading_engine.list_submissions(
        school_id, assessment_id=assessment_id, limit=500,
        caller_scope=_grading_caller_scope(request))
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
        school_id, assessment_id=assessment_id, status=status, limit=limit,
        caller_scope=_grading_caller_scope(request))
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "submissions": rows}


@app.get("/api/v1/grading/submissions/{submission_id}")
def grading_submission_detail(submission_id: int,
                              request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        submission = grading_engine.get_submission(
            school_id, submission_id,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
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
            new_score=body.new_score, reason=body.reason,
            caller_scope=_grading_caller_scope(request))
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
            approval_store=approval_store,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    return {"school_id": school_id, **result}


@app.get("/api/v1/grading/queue")
def grading_queue(request: Request, status: str = "NEEDS_REVIEW",
                  limit: int = 100) -> dict[str, Any]:
    school_id = _caller_school(request)
    rows = grading_engine.grading_queue(
        school_id, status=status, limit=limit,
        caller_scope=_grading_caller_scope(request))
    return {"status": "OK", "school_id": school_id, "count": len(rows),
            "queue": rows}


@app.get("/api/v1/grading/analytics")
def grading_analytics(request: Request,
                      assessment_id: Optional[int] = None) -> dict[str, Any]:
    school_id = _caller_school(request)
    return grading_engine.analytics(school_id, assessment_id=assessment_id)


# Teacher Sector Step 2a (§5.1–§5.3) — Mark Book import + grid.  Preview is
# stateless parsing; confirm ingests draft submissions through the existing
# grading model inside the caller's Step 0 class scope.  Nothing here
# publishes or sends: publish remains the staged approval path.

@app.post("/api/v1/grading/markbook/import/preview")
def grading_markbook_preview(body: MarkbookPreviewRequest,
                             request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/markbook/import/preview")
    try:
        return grading_engine.preview_markbook_import(
            school_id, filename=body.filename,
            file_base64=body.file_base64,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.post("/api/v1/grading/markbook/import/confirm")
def grading_markbook_confirm(body: MarkbookConfirmRequest,
                             request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/markbook/import/confirm")
    try:
        return grading_engine.confirm_markbook_import(
            school_id, filename=body.filename,
            mapping=body.mapping.model_dump(),
            rows=[row.model_dump() for row in body.rows],
            save_mapping=body.save_mapping,
            assessment_titles=body.assessment_titles,
            headers=body.headers,
            actor=_grading_actor(request),
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.get("/api/v1/grading/markbook/grid")
def grading_markbook_grid(request: Request,
                          grade_level: str) -> dict[str, Any]:
    school_id = _caller_school(request)
    return grading_engine.get_markbook_grid(
        school_id, grade_level=grade_level,
        caller_scope=_grading_caller_scope(request))


@app.post("/api/v1/grading/markbook/checks/dismiss")
def grading_markbook_dismiss(body: MarkbookDismissRequest,
                             request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/markbook/checks/dismiss")
    try:
        return grading_engine.dismiss_markbook_check(
            school_id, code=body.code, student_id=body.student_id,
            assessment_id=body.assessment_id,
            actor=_grading_actor(request),
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.put("/api/v1/grading/markbook/cell")
def grading_markbook_cell(body: MarkbookCellRequest,
                          request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "PUT /api/v1/grading/markbook/cell")
    try:
        submission = grading_engine.update_markbook_cell(
            school_id, submission_id=body.submission_id,
            answer_id=body.answer_id, score=body.score,
            actor=_grading_actor(request),
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    edited = next(
        (a for a in (submission.get("answers") or [])
         if int(a.get("answer_id") or 0) == int(body.answer_id)), None)
    return {"status": "OK", "school_id": school_id,
            "submission_id": int(body.submission_id),
            "answer_id": int(body.answer_id),
            "score": (edited.get("score") if edited else body.score),
            "submission": submission}


# Teacher Sector Step 2b (§5.5–§5.6) — sampled bulk moderation, batch
# publish-request and markbook export.  All routes sit under the grading
# route gate (grading:read); the stricter reviewer/publish roles are
# enforced in the handlers below from the authenticated session scope,
# beyond that gate.  Nothing here publishes directly: publish-request
# only stages approvals for the existing execute/batch paths.

_MARKBOOK_EXPORT_FIELDS = (
    "student_id", "student_name", "assessment_title", "score", "max_marks",
    "status")


def _markbook_export_csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        return str(int(number)) if number.is_integer() else repr(number)
    return value


@app.post("/api/v1/grading/markbook/moderation/batches")
def grading_moderation_batch_create(body: ModerationBatchCreateRequest,
                                    request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/markbook/moderation/batches")
    grade_level = body.grade_level if body.grade_level is not None \
        else body.grade
    try:
        return grading_engine.create_moderation_batch(
            school_id, grade_level=grade_level,
            assessment_ids=body.assessment_ids,
            caller_scope=_grading_caller_scope(request),
            actor=_grading_actor(request), seed=body.seed)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.get("/api/v1/grading/markbook/moderation/batches")
def grading_moderation_batch_list(request: Request,
                                  grade_level: Optional[str] = None
                                  ) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        return grading_engine.list_moderation_batches(
            school_id, grade_level=grade_level,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.get("/api/v1/grading/markbook/moderation/batches/{batch_id}")
def grading_moderation_batch_detail(batch_id: str,
                                    request: Request) -> dict[str, Any]:
    school_id = _caller_school(request)
    try:
        return grading_engine.get_moderation_batch(
            school_id, batch_id,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.post("/api/v1/grading/markbook/moderation/batches/{batch_id}/reviews")
def grading_moderation_batch_review(batch_id: str,
                                    body: ModerationReviewRequest,
                                    request: Request) -> dict[str, Any]:
    # Beyond the grading:read route gate, the engine enforces from the
    # authenticated scope that the reviewer is not the batch maker and
    # holds dept_head/principal/headmaster/admin (§5.5 maker≠checker).
    school_id = _reject_cross_school(
        request, body.school_id,
        "POST /api/v1/grading/markbook/moderation/batches/{id}/reviews")
    try:
        return grading_engine.review_moderation_item(
            school_id, batch_id, answer_id=body.answer_id,
            decision=body.decision, new_score=body.new_score,
            note=body.note if body.note is not None else body.review_note,
            caller_scope=_grading_caller_scope(request),
            actor=_grading_actor(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.post(
    "/api/v1/grading/markbook/moderation/batches/{batch_id}/publish-request")
def grading_moderation_batch_publish_request(
        batch_id: str, request: Request,
        body: Optional[ModerationPublishRequest] = None) -> dict[str, Any]:
    # Creator-or-principal and sample-complete are enforced in the engine
    # from the authenticated scope; staging stamps payload.batch_id so
    # POST /api/v1/approvals/execute-batch selects this batch.
    school_id = _reject_cross_school(
        request, body.school_id if body is not None else None,
        "POST /api/v1/grading/markbook/moderation/batches/{id}/publish-request")
    try:
        return grading_engine.request_moderation_publish(
            school_id, batch_id,
            caller_scope=_grading_caller_scope(request),
            actor=_grading_actor(request), approval_store=approval_store)
    except grading_engine.GradingError as exc:
        _raise_grading(exc)


@app.get("/api/v1/grading/markbook/export")
def grading_markbook_export(request: Request, grade_level: str,
                            format: str = "csv") -> Response:
    """Published-only SIS-ready export (§5.6 exit path).

    XLSX is written directly with openpyxl to BytesIO rather than via
    ``alan.artifact_service.render_xlsx``: that renderer writes a
    templated workbook to disk (Data + Evidence sheets, spec-hash
    footer) for Alan artifacts, while an export download needs exactly
    the grade-shaped header row on the first sheet.
    """
    school_id = _caller_school(request)
    fmt = str(format or "csv").strip().lower()
    if fmt not in {"csv", "xlsx"}:
        raise HTTPException(status_code=422, detail={
            "code": "INVALID_EXPORT_FORMAT",
            "message": ("Export format must be csv or xlsx. Choose one "
                        "of those and download again."),
        })
    try:
        result = grading_engine.export_markbook(
            school_id, grade_level=grade_level,
            caller_scope=_grading_caller_scope(request))
    except grading_engine.GradingError as exc:
        _raise_grading(exc)
    rows = result.get("rows") or []
    grade_token = re.sub(r"[^A-Za-z0-9_-]+", "-",
                         str(result.get("grade_level") or "grade")).strip("-") \
        or "grade"
    filename = f"markbook-{grade_token}.{fmt}"
    disposition = f'attachment; filename="{filename}"'
    if fmt == "csv":
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(_MARKBOOK_EXPORT_FIELDS)
        for row in rows:
            writer.writerow([
                row.get("student_id"), row.get("student_name"),
                row.get("assessment_title"),
                _markbook_export_csv_value(row.get("score")),
                _markbook_export_csv_value(row.get("max_marks")),
                row.get("status"),
            ])
        return Response(content=buffer.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": disposition})
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Markbook"
    sheet.append(list(_MARKBOOK_EXPORT_FIELDS))
    for row in rows:
        sheet.append([
            row.get("student_id"), row.get("student_name"),
            row.get("assessment_title"), row.get("score"),
            row.get("max_marks"), row.get("status"),
        ])
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        content=buffer.getvalue(),
        media_type=("application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"),
        headers={"Content-Disposition": disposition})


# ---------------------------------------------------------------------------
# Play #3 — grade integrity, scan triage and Alef liberator
# ---------------------------------------------------------------------------

@app.post("/api/v1/audit/scan-triage")
def scan_triage_endpoint(body: dict[str, Any], request: Request) -> dict[str, Any]:
    # Authenticated tenant from the verified session/API key, never the body.
    school_id = str(request.state.school_id)
    return {"status": "OK",
            "triage": scan_triage.evaluate_handwritten_scan(
                body, school_id=school_id)}


@app.post("/api/v1/audit/grade-integrity")
def grade_integrity_endpoint(body: GradeIntegrityRequest,
                             request: Request) -> dict[str, Any]:
    school_id = _reject_cross_school(request, body.school_id,
                                     "POST /api/v1/audit/grade-integrity")
    actor = str(getattr(request.state, "person_id", "") or school_id)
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
                payload, created_by=actor,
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
        body.student_response, normalized, language=body.language,
        school_id=school_id)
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
    blocked = _blocked_outbox_result(outbox_row, portal_target)
    if blocked is not None:
        return blocked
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


def _require_sinker_provenance(record: dict[str, Any], request: Request, *,
                               action_id: str, actor: str,
                               school_id: str,
                               portal_target: str = "") -> tuple[str, str]:
    """Prove a human domain approver authorized this sinker dispatch.

    The sinker is a third dispatch path.  It may run only when the approval row
    is APPROVED/EXECUTED, its domain is resolvable, the requested portal target
    belongs to that same domain, and the recorded ``approved_by_role``
    currently holds ``<domain>:approve``.  Legacy rows without provenance fail
    closed; nothing is dispatched.
    """
    domain = rbac_domains.domain_for_record(record)
    approver_role = str(record.get("approved_by_role") or "").strip()
    approver_user = str(record.get("approved_by_user_id") or "").strip()
    target_domain = rbac_domains.portal_target_domain(portal_target)

    def deny(code: str, reason: str, message: str) -> None:
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="sinker.execute",
            outcome="DENIED",
            actor=actor,
            school_id=school_id,
            detail={
                "action_id": action_id,
                "endpoint": "POST /api/v1/sinker/execute",
                "domain": domain,
                "applied_scope": (f"{domain}:approve" if domain else None),
                "reason": reason,
                "recorded_approver_role": approver_role or None,
                "approved_by_user_id": approver_user or None,
                "caller_role": str(getattr(request.state, "role", "") or ""),
            },
        )
        raise _rbac_refusal(
            403, code, message,
            ("Re-approve the action through the approval queue",
             "Ask a domain approver or a principal to review it"),
        )

    if domain is None:
        deny(
            "DOMAIN_UNRESOLVED",
            "sinker_domain_unresolved",
            "I could not determine which school domain this approval belongs "
            "to, so I stopped rather than guess. Nothing was dispatched. "
            "Re-stage it from its source desk or ask a principal to review it.",
        )
    if target_domain is None or target_domain != domain:
        deny(
            "DOMAIN_MISMATCH",
            "sinker_target_domain_mismatch",
            f"The requested portal target '{portal_target}' does not belong to "
            f"the {domain} domain of this approval. Nothing was dispatched. "
            "Retry the portal write from the action that was approved.",
        )
    if not approver_role:
        deny(
            "SINKER_PROVENANCE_MISSING",
            "sinker_approved_by_role_missing",
            "This approval has no recorded approver role, so I cannot prove a "
            "domain approver authorized it. Nothing was dispatched. Re-approve "
            "it through the approval queue first.",
        )
    if not auth_gibbon.role_can_approve(approver_role, domain):
        deny(
            "SCOPE_DENIED",
            "sinker_approver_out_of_scope",
            f"The recorded approver role '{approver_role}' cannot approve the "
            f"{domain} domain. Nothing was dispatched. Ask a {domain} approver "
            "or a principal to review it.",
        )
    return domain, f"{domain}:approve"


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
    actor = str(getattr(request.state, "person_id", "") or "").strip() \
        or school_id
    sinker_domain, sinker_scope = _require_sinker_provenance(
        existing_approval, request, action_id=body.action_id,
        actor=actor, school_id=school_id,
        portal_target=body.portal_target,
    )
    # Wave O sandbox gate: the direct sinker path bypasses
    # _dispatch_side_effect, so it is refused here — plain English, audited,
    # and before any DOM preview/dispatch work or outbox row.
    if _school_is_sandbox(school_id):
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            action="sandbox.dispatch_blocked",
            outcome="SIMULATED",
            actor=actor,
            school_id=school_id,
            detail={
                "action_id": body.action_id,
                "blocked_action": "DOM_SINK",
                "endpoint": "POST /api/v1/sinker/execute",
                "portal_target": body.portal_target,
                "sandbox": True,
            },
        )
        raise _rbac_refusal(
            409, "SANDBOX_DISPATCH_BLOCKED",
            "This school is in sandbox mode, so the portal sync was blocked "
            "before anything was dispatched. Nothing was written to the "
            "portal. A principal can turn sandbox mode off when the school "
            "is ready to go live, then the approved action can be retried.",
            ("Ask a principal to turn sandbox mode off, then retry",
             "Re-stage the portal action if the approval has expired"),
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
        actor=actor,
        school_id=school_id,
        detail={
            "action_id": body.action_id,
            "portal_target": body.portal_target,
            "drift": body.drift,
            "domain": sinker_domain,
            "applied_scope": sinker_scope,
            "approved_by_user_id": existing_approval.get("approved_by_user_id"),
            "approved_by_role": existing_approval.get("approved_by_role"),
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
# Google Classroom read-only (courses/students/teachers/coursework).  The
# default token provider fails closed until a server-side token_ref secret
# resolution exists; no write/send route exists.
app.include_router(build_alan_classroom_router())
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
