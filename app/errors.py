"""Structured API error and justified-refusal envelopes (P5.1)."""
from __future__ import annotations

from typing import Any, Mapping

from agent_core.refusal import RefusalEnvelope


class ApiError(Exception):
    """A safe API error carrying a plain-language message."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        if not message.strip() or message.strip().upper() == code:
            raise ValueError("ApiError message must be plain language, not a bare code.")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.headers = dict(headers or {})


_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    400: ("INVALID_REQUEST", "The request could not be processed as sent."),
    401: ("AUTH_REQUIRED", "Sign in to continue."),
    403: ("FORBIDDEN", "Your role does not allow that action."),
    404: ("NOT_FOUND", "The requested resource was not found."),
    405: ("METHOD_NOT_ALLOWED", "That method is not allowed for this resource."),
    409: ("CONFLICT", "That request conflicts with the current state."),
    413: ("PAYLOAD_TOO_LARGE", "The request is larger than allowed."),
    415: ("UNSUPPORTED_MEDIA_TYPE", "That content type is not supported."),
    422: (
        "INVALID_REQUEST",
        "The request could not be processed because one or more fields are missing or invalid.",
    ),
    429: ("RATE_LIMITED", "Too many requests. Wait a moment and try again."),
    500: (
        "INTERNAL_ERROR",
        "The service could not complete the request. Retry or contact support with the request ID.",
    ),
    503: ("SERVICE_UNAVAILABLE", "The service is temporarily unavailable. Try again shortly."),
}


def http_error_details(status_code: int) -> tuple[str, str]:
    return _HTTP_ERRORS.get(status_code, ("REQUEST_FAILED", "The request could not be processed."))


def error_payload(
    code: str,
    message: str,
    request_id: str,
    *,
    details: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "error",
        "code": code,
        "message": message,
        "request_id": request_id,
    }
    if details is not None:
        payload["details"] = details
    return payload


def refusal_payload(envelope: RefusalEnvelope, request_id: str) -> dict[str, Any]:
    payload = envelope.to_dict()
    payload["request_id"] = request_id
    return payload
