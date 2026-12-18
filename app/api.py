"""FastAPI entrypoint for the Enterprise Alan production API (P5.1 skeleton)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent_core.refusal import Refusal
from alan_platform.settings import FEATURE_FLAG_NAMES
from app import __version__
from app.config import Settings, load_settings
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
            "policy": "not_configured",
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
) -> FastAPI:
    resolved = settings if settings is not None else load_settings()
    if rate_limiter is None:
        rate_limiter = FixedWindowRateLimiter(
            limit=DEFAULT_RATE_LIMIT,
            window_seconds=DEFAULT_RATE_WINDOW_SECONDS,
        )

    app = FastAPI(
        title="Alan Enterprise API",
        version=__version__,
        docs_url=None if resolved.is_production else "/api/enterprise/v1/docs",
        redoc_url=None,
        openapi_url="/api/enterprise/v1/openapi.json",
    )
    app.state.settings = resolved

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
    return app


app = create_app()
