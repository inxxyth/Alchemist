"""Session cookie, CSRF and tenant/role boundary middleware (P5.3).

Deny-by-default for ``/api/enterprise/v1/*`` except operational probes, the
public metadata endpoint, the host contract and the signed sign-in entrypoints.
Cookie-authenticated mutations require CSRF + Origin checks; bearer/API-key
service credentials are CSRF-exempt but bounded to an owner/tenant grant.
Client-supplied tenant or role headers/query parameters are rejected.
"""
from __future__ import annotations

from http.cookies import CookieError, SimpleCookie
from typing import Any
from urllib.parse import parse_qs

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from alan_platform.tenancy import ActorContext, PrivilegeViolation, reject_untrusted_context
from app.auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    AuthError,
    AuthRuntime,
)
from app.errors import error_payload

PUBLIC_API_PATHS = frozenset(
    {
        "/api/enterprise/v1/meta",
        "/api/enterprise/v1/auth/launch",
        "/api/enterprise/v1/auth/group-sso",
        "/api/enterprise/v1/host",
        "/api/enterprise/v1/docs",
        "/api/enterprise/v1/openapi.json",
    }
)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

HEADER_CONTEXT_MAP = {
    "x-group-id": "group_id",
    "x-tenant-id": "group_id",
    "x-school-id": "school_id",
    "x-actor-id": "actor_id",
    "x-actor-type": "actor_type",
    "x-roles": "role_ids",
    "x-role-ids": "role_ids",
    "x-scopes": "scopes",
}

QUERY_CONTEXT_MAP = {
    "group_id": "group_id",
    "tenant_id": "group_id",
    "school_id": "school_id",
    "actor_id": "actor_id",
    "actor_type": "actor_type",
    "role_ids": "role_ids",
    "roles": "role_ids",
    "scopes": "scopes",
}


def current_actor(request: Request) -> ActorContext | None:
    actor = getattr(request.state, "auth_actor", None)
    return actor if isinstance(actor, ActorContext) else None


def current_auth_method(request: Request) -> str | None:
    method = getattr(request.state, "auth_method", None)
    return method if isinstance(method, str) else None


def current_auth_token(request: Request) -> str | None:
    token = getattr(request.state, "auth_token", None)
    return token if isinstance(token, str) else None


def _parse_cookies(header_value: str | None) -> dict[str, str]:
    if not header_value:
        return {}
    jar = SimpleCookie()
    try:
        jar.load(header_value)
    except CookieError:
        return {}
    return {key: morsel.value for key, morsel in jar.items()}


def _has_client_supplied_context(headers: Headers, scope: Scope) -> bool:
    supplied: dict[str, str] = {}
    for header, key in HEADER_CONTEXT_MAP.items():
        value = headers.get(header)
        if value is not None:
            supplied[key] = value
    query_raw = scope.get("query_string", b"")
    if query_raw:
        query = parse_qs(query_raw.decode("latin-1"), keep_blank_values=True)
        for name, key in QUERY_CONTEXT_MAP.items():
            if name in query:
                supplied[key] = ",".join(query[name])
    if not supplied:
        return False
    try:
        reject_untrusted_context(supplied)
    except PrivilegeViolation:
        return True
    return False


async def _send_error(
    send: Send,
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
) -> None:
    response = JSONResponse(
        status_code=status_code,
        content=error_payload(code, message, request_id),
    )
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": list(response.raw_headers),
        }
    )
    await send({"type": "http.response.body", "body": response.body})


class AuthMiddleware:
    """Pure ASGI middleware enforcing session/CSRF/service auth guardrails."""

    def __init__(self, app: ASGIApp, *, runtime: AuthRuntime) -> None:
        self.app = app
        self.runtime = runtime

    def __repr__(self) -> str:
        return f"<AuthMiddleware mode={self.runtime.settings.auth_mode}>"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        if not path.startswith("/api/enterprise/v1"):
            await self.app(scope, receive, send)
            return

        state = dict(scope.get("state") or {})
        request_id = str(state.get("request_id") or "req_unavailable")
        headers = Headers(scope=scope)
        method = str(scope.get("method", "GET")).upper()
        public = path in PUBLIC_API_PATHS

        if public:
            if _has_client_supplied_context(headers, scope):
                self.runtime.audit_failure(
                    event_type="auth.context_rejected",
                    reason="client_supplied_tenant_or_role",
                    request_id=request_id,
                )
                await _send_error(
                    send,
                    status_code=403,
                    code="UNTRUSTED_CONTEXT",
                    message="The request included identity or tenant fields that only the server may set.",
                    request_id=request_id,
                )
                return
            if path == "/api/enterprise/v1/host":
                cookies = _parse_cookies(headers.get("cookie"))
                token = cookies.get(SESSION_COOKIE)
                if token:
                    try:
                        actor = self.runtime.authenticate_session_cookie(token)
                    except AuthError:
                        actor = None
                    if actor is not None:
                        state["auth_actor"] = actor
                        state["auth_method"] = "cookie"
                        state["auth_token"] = token
            new_scope = dict(scope)
            new_scope["state"] = state
            await self.app(new_scope, receive, send)
            return

        # Protected /api/enterprise/v1/* route.
        authorization = headers.get("authorization")
        api_key = headers.get("x-api-key")
        cookies = _parse_cookies(headers.get("cookie"))
        session_token = cookies.get(SESSION_COOKIE)
        actor: ActorContext | None = None
        auth_method: str | None = None
        auth_token: str | None = None
        service_attempt = False

        if authorization is not None:
            service_attempt = True
            scheme, _, credentials = authorization.partition(" ")
            token = credentials.strip()
            if scheme.lower() != "bearer" or not token:
                error = AuthError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
                await self._reject(send, error, request_id, event_type="auth.service_denied")
                return
            try:
                actor = self.runtime.authenticate_service_token(token)
            except AuthError as exc:
                await self._reject(send, exc, request_id, event_type="auth.service_denied")
                return
            auth_method = "service"
        elif api_key is not None:
            service_attempt = True
            token = api_key.strip()
            if not token:
                error = AuthError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
                await self._reject(send, error, request_id, event_type="auth.service_denied")
                return
            try:
                actor = self.runtime.authenticate_service_token(token)
            except AuthError as exc:
                await self._reject(send, exc, request_id, event_type="auth.service_denied")
                return
            auth_method = "service"
        elif session_token:
            try:
                actor = self.runtime.authenticate_session_cookie(session_token)
            except AuthError as exc:
                await self._reject(send, exc, request_id, event_type="auth.session_failed")
                return
            auth_method = "cookie"
            auth_token = session_token
        else:
            error = AuthError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
            await self._reject(send, error, request_id, event_type="auth.required")
            return

        if _has_client_supplied_context(headers, scope):
            self.runtime.audit_failure(
                event_type="auth.context_rejected",
                reason="client_supplied_tenant_or_role",
                request_id=request_id,
                actor=actor,
            )
            await _send_error(
                send,
                status_code=403,
                code="UNTRUSTED_CONTEXT",
                message="The request included identity or tenant fields that only the server may set.",
                request_id=request_id,
            )
            return

        if auth_method == "cookie" and method in UNSAFE_METHODS:
            csrf_header = headers.get("x-csrf-token")
            csrf_cookie = cookies.get(CSRF_COOKIE)
            origin_ok = self.runtime.origin_allowed(headers.get("origin"))
            if (
                auth_token is None
                or not origin_ok
                or not self.runtime.verify_csrf(auth_token, csrf_header, csrf_cookie)
            ):
                self.runtime.audit_failure(
                    event_type="auth.csrf.failed",
                    reason="csrf_missing_or_invalid",
                    request_id=request_id,
                    actor=actor,
                )
                await _send_error(
                    send,
                    status_code=403,
                    code="CSRF_FAILED",
                    message="That action needs a fresh security token from this page. Reload and try again.",
                    request_id=request_id,
                )
                return

        state["auth_actor"] = actor
        state["auth_method"] = auth_method
        if auth_token is not None:
            state["auth_token"] = auth_token
        new_scope = dict(scope)
        new_scope["state"] = state
        # service_attempt retained only for clarity; authorization is already bound.
        _ = service_attempt
        await self.app(new_scope, receive, send)

    async def _reject(
        self,
        send: Send,
        error: AuthError,
        request_id: str,
        *,
        event_type: str,
    ) -> None:
        self.runtime.record_auth_error(error, request_id, event_type=event_type)
        await _send_error(
            send,
            status_code=error.status_code,
            code=error.code,
            message=error.message,
            request_id=request_id,
        )
