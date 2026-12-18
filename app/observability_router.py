"""Phase 5 P5.7 read-only observability, SIEM export and support routes.

Route factory for the lead to mount in ``app/api.py``. Uses the existing
authenticated actor contract from ``request.state.auth_actor`` (never trusts
client-supplied tenant headers) and structured ``ApiError`` envelopes.
"""
from __future__ import annotations

from typing import Any, Optional

import psycopg
from fastapi import APIRouter, Request, Response

from alan_platform.tenancy import ActorContext, TenantViolation
from app.auth_middleware import current_actor
from app.config import Settings
from app.errors import ApiError
from app.observability import (
    PlatformObservability,
    collect_db_metrics,
    log_context,
)
from app.siem import PostgresSiemExporter, SIEM_SCHEMA_VERSION, SiemError


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) and value else "req_unavailable"


def build_observability_router(
    settings: Settings,
    *,
    platform: PlatformObservability | None = None,
    dsn: Optional[str] = None,
) -> APIRouter:
    """Build the read-only observability router bound to settings."""
    effective_dsn = dsn if dsn is not None else settings.database_url
    default_platform = platform if platform is not None else PlatformObservability()
    router = APIRouter(tags=["observability"])

    def _actor(request: Request) -> ActorContext:
        actor = current_actor(request)
        if actor is None:
            raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
        return actor

    def _platform(request: Request) -> PlatformObservability:
        candidate = getattr(request.app.state, "observability", None)
        if isinstance(candidate, PlatformObservability):
            return candidate
        return default_platform

    def _db_metrics(actor: ActorContext) -> dict[str, Any] | None:
        if not effective_dsn:
            return None
        try:
            with psycopg.connect(effective_dsn, connect_timeout=5) as conn:
                return collect_db_metrics(conn, actor)
        except psycopg.Error:
            raise ApiError(
                "SERVICE_UNAVAILABLE",
                "Observability data is temporarily unavailable. Try again shortly.",
                status_code=503,
            ) from None

    @router.get("/api/enterprise/v1/observability/metrics")
    def observability_metrics(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        with log_context(request_id=_request_id(request)):
            db_metrics = _db_metrics(actor)
            return _platform(request).metrics_response(actor, db_metrics=db_metrics)

    @router.get("/api/enterprise/v1/observability/dashboard")
    def observability_dashboard(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        with log_context(request_id=_request_id(request)):
            db_metrics = _db_metrics(actor)
            try:
                return _platform(request).dashboard(actor, db_metrics=db_metrics)
            except PermissionError:
                raise ApiError(
                    "FORBIDDEN",
                    "Your role does not allow viewing the operations dashboard.",
                    status_code=403,
                ) from None

    @router.get("/api/enterprise/v1/observability/support")
    def observability_support(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        with log_context(request_id=_request_id(request)):
            db_metrics = _db_metrics(actor)
            try:
                return _platform(request).support_dashboard(
                    actor, db_metrics=db_metrics
                )
            except PermissionError:
                raise ApiError(
                    "FORBIDDEN",
                    "Your role does not allow viewing support metrics.",
                    status_code=403,
                ) from None

    @router.get("/api/enterprise/v1/observability/traces/{trace_id}")
    def observability_trace(trace_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        with log_context(request_id=_request_id(request)):
            try:
                trace = _platform(request).traces.get_trace(
                    trace_id, group_id=actor.group_id, school_id=actor.school_id
                )
            except (KeyError, TenantViolation):
                raise ApiError(
                    "NOT_FOUND",
                    "The requested trace was not found in this school.",
                    status_code=404,
                ) from None
            return trace.to_dict()

    def _siem_export(
        request: Request,
        after_cursor: Optional[str] = None,
        cursor: Optional[str] = None,
        after_seq: Optional[int] = None,
        limit: int = 100,
    ) -> Response:
        actor = _actor(request)
        if not effective_dsn:
            raise ApiError(
                "SERVICE_UNAVAILABLE",
                "The audit export service is not configured in this deployment.",
                status_code=503,
            )
        if cursor is not None:
            if after_cursor is not None and cursor != after_cursor:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The audit export cursor parameters do not match.",
                    status_code=400,
                )
            after_cursor = cursor
        with log_context(request_id=_request_id(request)):
            try:
                page = PostgresSiemExporter(effective_dsn).pull(
                    actor,
                    after_cursor=after_cursor,
                    after_seq=after_seq,
                    limit=limit,
                )
            except SiemError as exc:
                if exc.code in {"INVALID_CURSOR", "INVALID_REQUEST"}:
                    raise ApiError(
                        "INVALID_REQUEST",
                        "The audit export cursor or page size is invalid.",
                        status_code=400,
                    ) from None
                if exc.code == "STORE_UNAVAILABLE":
                    raise ApiError(
                        "SERVICE_UNAVAILABLE",
                        "The audit export store is temporarily unavailable. Try again shortly.",
                        status_code=503,
                    ) from None
                raise ApiError(
                    "INTERNAL_ERROR",
                    "The audit export could not be completed. Retry or contact support with the request ID.",
                    status_code=500,
                ) from None
        headers = {
            "X-Siem-Cursor": page.next_cursor,
            "X-Siem-Next-Cursor": page.next_cursor,
            "X-Siem-Count": str(len(page.records)),
            "X-Siem-Schema": SIEM_SCHEMA_VERSION,
        }
        return Response(
            content=page.ndjson,
            media_type="application/x-ndjson",
            headers=headers,
        )

    router.add_api_route(
        "/api/enterprise/v1/observability/siem/export",
        _siem_export,
        methods=["GET"],
        tags=["observability", "siem"],
    )
    router.add_api_route(
        "/api/enterprise/v1/siem/export",
        _siem_export,
        methods=["GET"],
        tags=["siem"],
    )
    return router
