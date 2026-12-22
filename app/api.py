"""FastAPI entrypoint for the Enterprise Alan production API (P5.1 skeleton)."""
from __future__ import annotations

import logging
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent_core.refusal import Refusal
from domain_engines.investigation.ask_agent import ask_with_ai
from alan_platform.settings import FEATURE_FLAG_NAMES
from app import __version__
from app.auth import AuthRuntime, build_auth_router, build_host_router
from app.auth_middleware import AuthMiddleware
from app.config import Settings, load_settings
from app.durable_proactive import PgProactiveStore
from app.event_worker import configured_event_worker
from app.microsoft_followup import MicrosoftFollowups, MicrosoftGraph, MicrosoftPilotConfig, MicrosoftReplyHandler
from app.observability_router import build_observability_router
from app.outbox_handlers import ClassroomWorkHandler, GmailReplyDraftHandler, WorkEmailHandler
from app.memory_handlers import MemoryForgetHandler
from app.proactive_runtime import ProactiveRuntime
from app.routes_enterprise import build_enterprise_router
from app.routes_gate import build_gate_router
from app.routes_knowledge import build_knowledge_router
from app.routes_workspace import build_workspace_router
from app.scim import ScimProvisioningService, ScimStore, build_scim_router
from app.security import install_pii_log_guard, install_security_middleware
from app.whatsapp_followup import WhatsAppConfig, WhatsAppReplyHandler, build_whatsapp_webhook
from app.errors import (
    ApiError,
    error_payload,
    http_error_details,
    refusal_payload,
)
from app.middleware import (
    FixedWindowRateLimiter,
    RateLimitHook,
    RequestContextMiddleware,
)
from gate.action_classifier import CLASSROOM_REVISION_WORKSHEET, GMAIL_REPLY_DRAFT, OUTLOOK_REPLY, TEAMS_REPLY

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT = 120
DEFAULT_RATE_WINDOW_SECONDS = 60


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "req_unavailable"))


def _feature_flags(settings: Settings) -> dict[str, bool]:
    return {name: name in settings.feature_flags for name in FEATURE_FLAG_NAMES}


def _health_payload(settings: Settings) -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "alan-enterprise",
        "version": __version__,
        "api_version": "v1",
        "environment": settings.app_env,
        "auth_mode": settings.auth_mode,
        "llm_external": "off" if settings.llm_external_off else "on",
        "backends": {
            "database": "configured" if settings.database_url else "not_configured",
            "policy": (
                "configured"
                if (os.environ.get("MSOE_POLICY_MCP_URL") or "").strip()
                else "not_configured"
            ),
        },
        "feature_flags": _feature_flags(settings),
    }


def _ready_payload(settings: Settings) -> dict[str, Any]:
    return {
        "status": "ready",
        "checks": {
            "config": "ok",
            "database": "configured" if settings.database_url else "not_configured",
        },
    }


def create_app(
    settings: Settings | None = None,
    *,
    rate_limiter: RateLimitHook | None = None,
    auth_clock: Callable[[], datetime] | None = None,
    refresh_classroom_token: Callable[[], str] | None = None,
    refresh_event_token: Callable[[str], str] | None = None,
    event_worker_tenant: tuple[str, str] | None = None,
    workspace_ask_handler: Callable[..., Any] = ask_with_ai,
    workspace_erp_only: bool = False,
) -> FastAPI:
    resolved = settings if settings is not None else load_settings()
    install_pii_log_guard()
    if rate_limiter is None:
        rate_limiter = FixedWindowRateLimiter(
            limit=DEFAULT_RATE_LIMIT,
            window_seconds=DEFAULT_RATE_WINDOW_SECONDS,
        )
    auth_runtime = AuthRuntime(settings=resolved, clock=auth_clock)
    scim_store = ScimStore(dsn=resolved.database_url) if resolved.database_url else None
    scim_service = ScimProvisioningService(
        sessions=auth_runtime.sessions,
        audit=auth_runtime.audit,
        store=scim_store,
        clock=auth_runtime.clock,
    )

    @asynccontextmanager
    async def lifespan(instance: FastAPI):
        worker = configured_event_worker(
            instance, fallback_tenant=event_worker_tenant, refresh_google_token=refresh_event_token,
        )
        if worker is not None:
            instance.state.event_worker = worker
            worker.start(float(os.environ.get("MSOE_EVENT_WORKER_INTERVAL", "300")))
        microsoft = getattr(instance.state, "microsoft_followups", None)
        microsoft_thread = None
        if microsoft is not None:
            microsoft.stop.clear()
            microsoft_thread = threading.Thread(target=microsoft.run, name="alan-microsoft-pilot", daemon=True)
            microsoft_thread.start()
        try:
            yield
        finally:
            if microsoft_thread is not None:
                microsoft.stop.set()
                microsoft_thread.join(timeout=2)
            if worker is not None:
                worker.stop()

    app = FastAPI(
        title="Alan Enterprise API",
        version=__version__,
        docs_url=None if resolved.is_production else "/api/enterprise/v1/docs",
        redoc_url=None,
        openapi_url="/api/enterprise/v1/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.auth = auth_runtime
    app.state.scim = scim_service

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                exc.code,
                exc.message,
                _request_id(request),
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(Refusal)
    async def _refusal(request: Request, exc: Refusal) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=refusal_payload(exc.envelope, _request_id(request)),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for error in exc.errors()[:20]:
            location = ".".join(str(part) for part in error.get("loc", ())) or "request"
            details.append({"field": location, "issue": "missing or invalid"})
        return JSONResponse(
            status_code=422,
            content=error_payload(
                "INVALID_REQUEST",
                "The request could not be processed because one or more fields are missing or invalid.",
                _request_id(request),
                details=details,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = http_error_details(exc.status_code)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message, _request_id(request)),
            headers=dict(exc.headers or {}),
        )

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "request_failed request_id=%s error_type=%s",
            _request_id(request),
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content=error_payload(
                "INTERNAL_ERROR",
                "The service could not complete the request. Retry or contact support with the request ID.",
                _request_id(request),
            ),
        )

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, Any]:
        return _health_payload(resolved)

    @app.get("/ready", tags=["ops"])
    def ready() -> dict[str, Any]:
        return _ready_payload(resolved)

    router = APIRouter(prefix="/api/enterprise/v1")

    @router.get("/meta", tags=["meta"])
    def meta() -> dict[str, Any]:
        return {
            "api_version": "v1",
            "service": "alan-enterprise",
            "environment": resolved.app_env,
            "feature_flags": _feature_flags(resolved),
        }

    app.include_router(router)
    app.include_router(build_auth_router(auth_runtime))
    app.include_router(build_host_router(auth_runtime))
    app.include_router(build_scim_router(auth_runtime, scim_service))
    app.include_router(build_observability_router(resolved))
    auth_clock = auth_runtime.clock
    gate_router = build_gate_router(resolved, clock=auth_clock)
    app.include_router(gate_router)
    gate_state = getattr(gate_router, "gate_state", None)
    app.state.gate_state = gate_state
    microsoft_path = os.environ.get("MSOE_MICROSOFT_PILOT_CONFIG")
    if microsoft_path:
        if gate_state is None:
            raise ValueError("Microsoft pilot requires the approval service")
        microsoft_graph = MicrosoftGraph(MicrosoftPilotConfig.load(Path(microsoft_path)))
        app.state.microsoft_followups = MicrosoftFollowups(microsoft_graph, gate_state.approvals, auth_runtime.clock)
        for action in (OUTLOOK_REPLY, TEAMS_REPLY):
            gate_state.outbox.register(MicrosoftReplyHandler(action, microsoft_graph))
    whatsapp = WhatsAppConfig.from_env(os.environ, event_worker_tenant)
    if whatsapp is not None:
        if gate_state is None:
            raise ValueError("WhatsApp webhook requires the approval service")
        app.include_router(build_whatsapp_webhook(gate_state.approvals, whatsapp, auth_runtime.clock))
        gate_state.outbox.register(WhatsAppReplyHandler(whatsapp, os.environ, auth_runtime.clock))
    if gate_state is not None:
        app.state.proactive_runtime = ProactiveRuntime(
            audit=gate_state.audit,
            approvals=gate_state.approvals,
            dispatcher=gate_state.outbox,
            clock=auth_clock,
            store=(
                PgProactiveStore(resolved.database_url, clock=auth_clock)
                if resolved.database_url
                else None
            ),
        )
        for action_type in (
            "parent_circular",
            "attendance_letter",
            "fee_reminder",
            "staff_email",
        ):
            gate_state.outbox.register(
                WorkEmailHandler(name=action_type, env=os.environ)
            )
        gate_state.outbox.register(GmailReplyDraftHandler(
            name=GMAIL_REPLY_DRAFT, env=os.environ,
            refresh_token=(lambda: refresh_event_token("gmail")) if refresh_event_token else None,
        ))
        gate_state.outbox.register(
            ClassroomWorkHandler(name="classroom_post", env=os.environ)
        )
        gate_state.outbox.register(
            ClassroomWorkHandler(
                name=CLASSROOM_REVISION_WORKSHEET, env=os.environ,
                refresh_token=refresh_classroom_token,
            )
        )
        knowledge_router = build_knowledge_router(
            resolved, clock=auth_clock, gate_state=gate_state
        )
        knowledge_state = getattr(knowledge_router, "knowledge_state", None)
        if knowledge_state is not None:
            gate_state.outbox.register(
                MemoryForgetHandler(
                    name="data_deletion",
                    memory=knowledge_state.memory,
                    graph=knowledge_state.graph,
                    store=knowledge_state.store,
                    ensure_loaded=knowledge_state.ensure_loaded,
                    clock=auth_clock,
                )
            )
    else:
        knowledge_router = build_knowledge_router(
            resolved, clock=auth_clock, gate_state=gate_state
        )
    app.include_router(
        build_workspace_router(
            resolved, clock=auth_clock, gate_state=gate_state, ask_handler=workspace_ask_handler,
            erp_only=workspace_erp_only,
        )
    )
    app.include_router(knowledge_router)
    app.include_router(build_enterprise_router(resolved, clock=auth_clock))

    app.add_middleware(AuthMiddleware, runtime=auth_runtime)
    app.add_middleware(
        RequestContextMiddleware,
        settings=resolved,
        rate_limiter=rate_limiter,
    )
    if resolved.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "X-Request-ID",
                "X-CSRF-Token",
                "Authorization",
                "X-API-Key",
            ],
            expose_headers=["X-Request-ID", "Retry-After"],
        )
    install_security_middleware(app, resolved)
    return app


app = create_app()
