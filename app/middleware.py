"""Request context, security headers and rate-limit hooks (P5.1)."""
from __future__ import annotations

import logging
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.errors import error_payload

logger = logging.getLogger(__name__)

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")


def new_request_id() -> str:
    return f"req_{uuid.uuid4().hex}"


def sanitize_request_id(value: str | None) -> str | None:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or not _REQUEST_ID_RE.fullmatch(candidate):
        return None
    return candidate


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0


class RateLimitHook(Protocol):
    def check(self, key: str) -> RateLimitDecision: ...


class FixedWindowRateLimiter:
    """Small in-process fixed-window limiter; later replaced by tenant budgets."""

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 1 or window_seconds < 1:
            raise ValueError("rate limit and window must be positive")
        self._limit = limit
        self._window_seconds = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[int, int]] = {}

    def check(self, key: str) -> RateLimitDecision:
        now = self._clock()
        window_start = int(math.floor(now / self._window_seconds)) * self._window_seconds
        with self._lock:
            if len(self._buckets) > 4096:
                self._buckets = {
                    bucket_key: state
                    for bucket_key, state in self._buckets.items()
                    if state[0] == window_start
                }
            started, count = self._buckets.get(key, (window_start, 0))
            if started != window_start:
                count = 0
            count += 1
            self._buckets[key] = (window_start, count)
            if count > self._limit:
                retry_after = max(1, int(math.ceil(window_start + self._window_seconds - now)))
                return RateLimitDecision(allowed=False, retry_after_seconds=retry_after)
            return RateLimitDecision(allowed=True)


class RequestContextMiddleware:
    """Pure ASGI middleware: request IDs, headers and rate-limit hook."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings,
        rate_limiter: RateLimitHook | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.csp = _content_security_policy(settings)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = Headers(scope=scope)
        request_id = sanitize_request_id(request_headers.get("x-request-id")) or new_request_id()
        scope = dict(scope)
        state = dict(scope.get("state") or {})
        state["request_id"] = request_id
        scope["state"] = state

        if self.rate_limiter is not None and str(scope.get("path", "")).startswith("/api/"):
            client = scope.get("client") or ("unknown", 0)
            decision = self.rate_limiter.check(f"{client[0]}:{scope.get('path', '')}")
            if not decision.allowed:
                response = JSONResponse(
                    status_code=429,
                    content=error_payload(
                        "RATE_LIMITED",
                        "Too many requests. Wait a moment and try again.",
                        request_id,
                    ),
                    headers={"Retry-After": str(decision.retry_after_seconds)},
                )
                headers = list(response.raw_headers)
                headers.extend(self._security_headers(request_id))
                await send({"type": "http.response.start", "status": 429, "headers": headers})
                await send({"type": "http.response.body", "body": response.body})
                return

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                message = dict(message)
                headers = list(message.get("headers") or [])
                headers.extend(self._security_headers(request_id))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            if response_started:
                raise
            logger.error(
                "request_failed request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            response = JSONResponse(
                status_code=500,
                content=error_payload(
                    "INTERNAL_ERROR",
                    "The service could not complete the request. Retry or contact support with the request ID.",
                    request_id,
                ),
            )
            headers = list(response.raw_headers)
            headers.extend(self._security_headers(request_id))
            await send({"type": "http.response.start", "status": 500, "headers": headers})
            await send({"type": "http.response.body", "body": response.body})

    def _security_headers(self, request_id: str) -> list[tuple[bytes, bytes]]:
        return [
            (b"x-request-id", request_id.encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
            (b"cache-control", b"no-store"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
            (b"content-security-policy", self.csp.encode("ascii")),
        ]


def _content_security_policy(settings: Settings) -> str:
    if settings.host_embed_origins:
        ancestors = "'self' " + " ".join(settings.host_embed_origins)
    else:
        ancestors = "'none'"
    return (
        "default-src 'none'; "
        f"frame-ancestors {ancestors}; "
        "base-uri 'none'; form-action 'none'"
    )
