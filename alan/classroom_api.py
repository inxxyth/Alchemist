"""Google Classroom read-only API (PROD-READINESS-PLAN §2, Phase I1).

Mounted at ``/api/v1/plugin/connectors/classroom``.  Every route is a GET,
tenant-scoped to the authenticated session's ``school_id`` and gated on
``roster:read`` (the main route gate maps this prefix to the ``graph`` rule,
which is ``roster:read``; this module re-checks the scope and also refuses
the machine service identity, which holds sync scopes but is not a person).

Token handling: routes build a :class:`GoogleClassroomConnector` with a
``token_provider`` obtained from ``token_provider_factory``.  The production
factory is :func:`alan.connector_accounts.classroom_token_provider`, which
resolves the current access token from the encrypted token vault
(:mod:`alan.token_vault`) for the session's ``(school_id, person_id)``.
Tests inject a fake provider factory and fake transport through the module
seams below; no raw token is ever read from the request or logged here.

``GET /oauth/start`` + ``GET /oauth/callback`` implement the per-person
OAuth connect flow: the callback exchanges the code (through the
``_exchange_code`` seam), asserts the granted scopes stay inside the
read-only set and stores the bundle encrypted in the vault.  There is no
write, send, stage or approve endpoint.  Typed connector and OAuth errors
become plain-English refusals (Rule 10) and are audited.
"""

from __future__ import annotations

import hmac
import re
import secrets
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

import audit_log
import auth_gibbon
from connectors.classroom.connector import (
    ClassroomAuthError,
    ClassroomError,
    ClassroomMalformedResponseError,
    ClassroomNotFoundError,
    ClassroomRateLimitedError,
    ClassroomTenantError,
    GoogleClassroomConnector,
)
from integrations import google_oauth, oidc

from . import connector_accounts, token_vault

#: The scope every Classroom read requires.
PERMISSION_ROSTER_READ = "roster:read"

#: OAuth connect-flow vocabulary.  ``integrations.oidc.sign_state`` only
#: accepts the payload purposes ``oidc_state`` / ``oidc_login``; the
#: Classroom flow therefore separates itself with ``flow=classroom_oauth``
#: and ``provider=google_classroom`` inside those payloads (the same
#: jti/nonce binding ``oidc.start_login`` uses for sign-in), so a Classroom
#: state can never be replayed as a sign-in state or vice versa.
OAUTH_COOKIE_NAME = "msoe_classroom_oauth_state"
OAUTH_PROVIDER = "google_classroom"
OAUTH_FLOW = "classroom_oauth"
OAUTH_CALLBACK_PATH = "/api/v1/plugin/connectors/classroom/oauth/callback"
OAUTH_START_ACTION = "GET /api/v1/plugin/connectors/classroom/oauth/start"
OAUTH_CALLBACK_ACTION = "GET /api/v1/plugin/connectors/classroom/oauth/callback"

#: Injection seams, read at request time so tests can monkeypatch them on
#: the router already mounted by ``main``.  ``_token_provider_factory`` is
#: ``(school_id, person_id) -> provider`` where provider is the connector's
#: ``token_provider`` callable; ``_transport`` is passed to the connector;
#: ``_exchange_code`` is ``(config, code, code_verifier) -> TokenBundle``.
_token_provider_factory: Optional[Callable[..., Callable[..., str]]] = None
_transport: Optional[Callable[..., Any]] = None
_exchange_code: Optional[Callable[..., Any]] = None


def _default_token_provider_factory(school_id: str,
                                    person_id: str) -> Callable[..., str]:
    return connector_accounts.classroom_token_provider(school_id, person_id)


def _identity(request: Request) -> tuple[str, str, str, str, list[str]]:
    school_id = str(getattr(request.state, "school_id", "") or "")
    person_id = str(getattr(request.state, "person_id", "") or "")
    role = str(getattr(request.state, "role", "") or "")
    auth_kind = str(getattr(request.state, "auth_kind", "") or "")
    scopes = list(getattr(request.state, "scopes", []) or [])
    if not school_id or not person_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return school_id, person_id, role, auth_kind, scopes


def _audit_refusal(action: str, school_id: str, person_id: str, code: str,
                   course_id: Optional[str] = None,
                   outcome: str = "refused") -> None:
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome=outcome,
        actor=person_id,
        school_id=school_id,
        detail={
            "code": code,
            "connector": "google_classroom",
            "course_id": str(course_id or ""),
        },
    )


def _require_roster_read(request: Request,
                         action: str) -> tuple[str, str]:
    """Session identity plus ``roster:read``; denials are audited."""
    school_id, person_id, role, auth_kind, scopes = _identity(request)
    # A service/API-key identity is a machine sync identity, not a staff
    # session: it must never trigger a per-school Google read even though
    # its sync scopes include roster:read.
    if role == "service" or auth_kind == "api_key" or person_id == "service":
        _audit_refusal(action, school_id, person_id,
                       "CLASSROOM_PERMISSION_REQUIRED",
                       outcome="permission_denied")
        raise HTTPException(status_code=403, detail={
            "code": "CLASSROOM_PERMISSION_REQUIRED",
            "message": (
                "Classroom can only be read by a signed-in staff member "
                "with roster:read. This service identity cannot read "
                "Classroom, and no records were read. Ask a principal or "
                "front-office user to open it."
            ),
            "try_next": ["Sign in as a principal or front-office user"],
        })
    effective = scopes or list(auth_gibbon.scopes_for_role(role))
    if not auth_gibbon.scope_satisfies(effective, PERMISSION_ROSTER_READ):
        _audit_refusal(action, school_id, person_id,
                       "CLASSROOM_PERMISSION_REQUIRED",
                       outcome="permission_denied")
        raise HTTPException(status_code=403, detail={
            "code": "CLASSROOM_PERMISSION_REQUIRED",
            "message": (
                "This read needs the roster:read permission, which this "
                "session does not hold. Nothing was read. Ask a principal "
                "or administrator to check your role."
            ),
            "try_next": ["Ask an administrator to check your role"],
        })
    return school_id, person_id


def _refuse(action: str, school_id: str, person_id: str, code: str,
            status: int, message: str, try_next: list[str],
            course_id: Optional[str] = None) -> None:
    _audit_refusal(action, school_id, person_id, code, course_id=course_id)
    raise HTTPException(status_code=status, detail={
        "code": code,
        "message": message,
        "try_next": try_next,
    })


def _oauth_refuse(action: str, school_id: str, person_id: str, code: str,
                  status: int, message: str, try_next: list[str]) -> None:
    _audit_refusal(action, school_id, person_id, code)
    raise HTTPException(status_code=status, detail={
        "code": code,
        "message": message,
        "try_next": try_next,
    })


def _oauth_config_or_refuse(action: str, school_id: str,
                            person_id: str) -> google_oauth.GoogleOAuthConfig:
    """Vault key + Google client env, or a fail-closed 503."""
    if not token_vault.vault_configured():
        _oauth_refuse(
            action, school_id, person_id, "CLASSROOM_NOT_CONFIGURED", 503,
            token_vault.NOT_CONFIGURED_MESSAGE,
            ["Ask an administrator to configure the Classroom token vault"])
    try:
        return token_vault.oauth_config_from_env()
    except token_vault.VaultNotConfiguredError as exc:
        _oauth_refuse(action, school_id, person_id,
                      "CLASSROOM_NOT_CONFIGURED", 503, str(exc),
                      ["Ask an administrator to check the Classroom "
                       "Google client configuration"])
    raise AssertionError("unreachable")  # pragma: no cover


def _state_secret_or_refuse(action: str, school_id: str,
                            person_id: str) -> str:
    try:
        return oidc.state_secret_from_env()
    except oidc.OidcError:
        _oauth_refuse(
            action, school_id, person_id, "CLASSROOM_NOT_CONFIGURED", 503,
            "Classroom is not configured. The sign-in state secret "
            "(MSOE_OIDC_STATE_SECRET) is missing or too short, so a "
            "connection cannot be started safely. Ask your administrator "
            "to configure it, then retry; nothing was stored.",
            ["Ask an administrator to configure MSOE_OIDC_STATE_SECRET"])
    raise AssertionError("unreachable")  # pragma: no cover


def _raise_connector_refusal(exc: ClassroomError, action: str,
                             school_id: str, person_id: str,
                             course_id: Optional[str] = None) -> None:
    """Map one typed connector error to a plain-English refusal."""
    if isinstance(exc, ClassroomTenantError):
        _refuse(action, school_id, person_id, "CLASSROOM_TENANT_REFUSED",
                403, str(exc),
                ["Use a course from this school, copied from the course list"],
                course_id=course_id)
    elif isinstance(exc, ClassroomNotFoundError):
        _refuse(action, school_id, person_id, "CLASSROOM_NOT_FOUND",
                404, str(exc),
                ["Check the course id for this school",
                 "Open the course list to find the right course"],
                course_id=course_id)
    elif isinstance(exc, ClassroomRateLimitedError):
        _refuse(action, school_id, person_id, "CLASSROOM_RATE_LIMITED",
                429, str(exc), ["Wait a few minutes, then retry"],
                course_id=course_id)
    elif isinstance(exc, ClassroomAuthError):
        message = str(exc)
        if "Classroom is not connected for this school" not in message:
            message = f"Classroom is not connected for this school. {message}"
        _refuse(action, school_id, person_id, "CLASSROOM_NOT_CONNECTED",
                503, message,
                ["Connect the school's Google Workspace account, then retry"],
                course_id=course_id)
    elif isinstance(exc, ClassroomMalformedResponseError):
        _refuse(action, school_id, person_id, "CLASSROOM_MALFORMED_RESPONSE",
                502, str(exc), ["Retry shortly"], course_id=course_id)
    else:
        _refuse(action, school_id, person_id, "CLASSROOM_UPSTREAM_ERROR",
                502, str(exc), ["Retry shortly"], course_id=course_id)


def build_router(
    token_provider_factory: Optional[Callable[..., Callable[..., str]]] = None,
    transport: Optional[Callable[..., Any]] = None,
    exchange_code: Optional[Callable[..., Any]] = None,
) -> APIRouter:
    """Build the Classroom router around the connector injection seams."""
    router = APIRouter(
        prefix="/api/v1/plugin/connectors/classroom",
        tags=["alan-classroom-connectors"],
    )

    def _make_connector(school_id: str, person_id: str) -> GoogleClassroomConnector:
        factory = (token_provider_factory or _token_provider_factory
                   or _default_token_provider_factory)
        provider = factory(school_id, person_id)
        return GoogleClassroomConnector(
            school_id, provider, transport=transport or _transport)

    def _read(request: Request, action: str, kind: str,
              course_id: Optional[str] = None) -> dict[str, Any]:
        school_id, person_id = _require_roster_read(request, action)
        try:
            connector = _make_connector(school_id, person_id)
            if kind == "courses":
                result = connector.list_courses(school_id=school_id)
            elif kind == "students":
                result = connector.list_students(course_id,  # type: ignore[arg-type]
                                                  school_id=school_id)
            elif kind == "teachers":
                result = connector.list_teachers(course_id,  # type: ignore[arg-type]
                                                 school_id=school_id)
            else:
                result = connector.list_coursework(course_id,  # type: ignore[arg-type]
                                                   school_id=school_id)
        except connector_accounts.ClassroomNotConnected as exc:
            message = str(exc)
            if "Classroom is not connected for this school" not in message:
                message = f"Classroom is not connected for this school. {message}"
            _refuse(action, school_id, person_id, "CLASSROOM_NOT_CONNECTED",
                    503, message,
                    ["Connect the school's Google Workspace account, "
                     "then retry"],
                    course_id=course_id)
        except ClassroomError as exc:
            _raise_connector_refusal(exc, action, school_id, person_id,
                                     course_id=course_id)

        rows: list[dict[str, Any]] = []
        for row in result:
            if not isinstance(row, dict) or row.get("school_id") != school_id:
                _refuse(action, school_id, person_id,
                        "CLASSROOM_TENANT_REFUSED", 403,
                        "Google Classroom returned a record for a different "
                        "school, so it was refused and no records were "
                        "shown. Nothing was read.",
                        ["Retry from this school's signed-in session"],
                        course_id=course_id)
            rows.append(dict(row))
        return {
            "status": "OK",
            "school_id": school_id,
            "connector": "google_classroom",
            "kind": kind,
            "course_id": course_id,
            "items": rows,
            "count": len(rows),
            "truncated": bool(getattr(result, "truncated", False)),
            "pages": int(getattr(result, "pages", 0)),
            "read_only": True,
            "alan_can_write": False,
        }

    @router.get("/courses")
    def list_courses(request: Request) -> dict[str, Any]:
        return _read(request, "GET /api/v1/plugin/connectors/classroom/courses",
                     "courses")

    @router.get("/courses/{course_id}/students")
    def list_students(course_id: str, request: Request) -> dict[str, Any]:
        return _read(
            request,
            "GET /api/v1/plugin/connectors/classroom/courses/{course_id}/students",
            "students", course_id=course_id)

    @router.get("/courses/{course_id}/teachers")
    def list_teachers(course_id: str, request: Request) -> dict[str, Any]:
        return _read(
            request,
            "GET /api/v1/plugin/connectors/classroom/courses/{course_id}/teachers",
            "teachers", course_id=course_id)

    @router.get("/courses/{course_id}/coursework")
    def list_coursework(course_id: str, request: Request) -> dict[str, Any]:
        return _read(
            request,
            "GET /api/v1/plugin/connectors/classroom/courses/{course_id}/coursework",
            "coursework", course_id=course_id)

    @router.get("/oauth/start")
    def oauth_start(request: Request) -> RedirectResponse:
        """Begin the per-person Google consent flow (roster:read session)."""
        school_id, person_id = _require_roster_read(
            request, OAUTH_START_ACTION)
        config = _oauth_config_or_refuse(
            OAUTH_START_ACTION, school_id, person_id)
        secret = _state_secret_or_refuse(
            OAUTH_START_ACTION, school_id, person_id)
        # The URL-borne state stays small (google_oauth caps it at 512
        # chars): it carries only the jti/nonce/redirect binding.  The
        # tenant identity and PKCE verifier travel in the signed cookie
        # payload below, exactly as oidc.start_login splits them.  Both
        # payloads are HMAC-signed with the same secret and bound by jti.
        base = {
            "flow": OAUTH_FLOW,
            "provider": OAUTH_PROVIDER,
            "nonce": secrets.token_urlsafe(32),
            "jti": secrets.token_hex(16),
            "redirect_uri": config.redirect_uri,
        }
        state = oidc.sign_state(secret, dict(base, purpose="oidc_state"))
        try:
            consent = google_oauth.build_consent_url(config, state)
        except google_oauth.GoogleOAuthError as exc:
            _oauth_refuse(
                OAUTH_START_ACTION, school_id, person_id,
                "CLASSROOM_NOT_CONFIGURED", 503, str(exc),
                ["Ask an administrator to check the Classroom Google "
                 "client configuration"])
            raise AssertionError("unreachable")  # pragma: no cover
        # The PKCE verifier travels only in this signed HttpOnly cookie,
        # path-scoped to the callback; SameSite=Lax still lets Google's
        # top-level redirect back arrive with it.
        cookie_value = oidc.sign_state(
            secret,
            dict(base, purpose="oidc_login", school_id=school_id,
                 person_id=person_id,
                 code_verifier=consent.code_verifier))
        response = RedirectResponse(consent.url, status_code=302)
        response.set_cookie(
            OAUTH_COOKIE_NAME, cookie_value, max_age=oidc.STATE_TTL_S,
            httponly=True, secure=True, samesite="lax",
            path=OAUTH_CALLBACK_PATH)
        return response

    @router.get("/oauth/callback")
    def oauth_callback(request: Request, code: str = "", state: str = "",
                       error: str = "") -> RedirectResponse:
        """Finish consent: verify state, exchange, vault the bundle."""
        action = OAUTH_CALLBACK_ACTION
        # The main auth middleware has already authenticated this request;
        # its session identity (when present) is bound to the signed state
        # below.  Refusals before the state verifies audit as
        # unauthenticated — an unverified state names no trusted tenant.
        sess_school = str(getattr(request.state, "school_id", "") or "")
        sess_person = str(getattr(request.state, "person_id", "") or "")
        audit_school = sess_school or audit_log.UNAUTHENTICATED
        audit_person = sess_person or "unknown"

        if error:
            safe_error = re.sub(r"[^a-z0-9_]", "", str(error).lower())[:64]
            _oauth_refuse(
                action, audit_school, audit_person,
                "CLASSROOM_OAUTH_GOOGLE_REFUSED", 400,
                "Google did not complete the Classroom connection"
                + (f" ({safe_error})" if safe_error else "")
                + ". Nothing was stored. Start the connection again.",
                ["Start the Classroom connection again"])
        config = _oauth_config_or_refuse(action, audit_school, audit_person)
        secret = _state_secret_or_refuse(action, audit_school, audit_person)
        cookie_value = str(request.cookies.get(OAUTH_COOKIE_NAME) or "")
        if not cookie_value or not state:
            _oauth_refuse(
                action, audit_school, audit_person,
                "CLASSROOM_OAUTH_STATE_INVALID", 400,
                "This browser has no Classroom connection in progress "
                "(the signed state or its cookie is missing). Nothing "
                "was stored. Start the connection again from Classroom.",
                ["Start the Classroom connection again"])
        try:
            cookie_payload = oidc.verify_state(
                secret, cookie_value, purpose="oidc_login",
                expected_provider=OAUTH_PROVIDER)
            state_payload = oidc.verify_state(
                secret, state, purpose="oidc_state",
                expected_provider=OAUTH_PROVIDER,
                expected_redirect_uri=str(
                    cookie_payload.get("redirect_uri") or ""))
            if (state_payload.get("flow") != OAUTH_FLOW
                    or cookie_payload.get("flow") != OAUTH_FLOW):
                raise oidc.StateError(
                    "The Classroom connection state was issued for a "
                    "different step. Start the connection again.",
                    code="OIDC_STATE_PURPOSE")
            for field_name in ("jti", "nonce", "redirect_uri"):
                left = str(cookie_payload.get(field_name) or "")
                right = str(state_payload.get(field_name) or "")
                if not left or not hmac.compare_digest(left, right):
                    raise oidc.StateError(
                        "The Classroom connection state does not match "
                        "this browser session. Start the connection again.",
                        code="OIDC_STATE_MISMATCH")
        except oidc.OidcError as exc:
            _oauth_refuse(
                action, audit_school, audit_person,
                "CLASSROOM_OAUTH_STATE_INVALID", 400, str(exc),
                ["Start the Classroom connection again"])
            raise AssertionError("unreachable")  # pragma: no cover
        # Tenant identity comes from the signed cookie payload (the state
        # is length-capped by Google's consent URL; see oauth_start).
        school_id = str(cookie_payload.get("school_id") or "")
        person_id = str(cookie_payload.get("person_id") or "")
        if not school_id or not person_id:
            _oauth_refuse(
                action, audit_school, audit_person,
                "CLASSROOM_OAUTH_STATE_INVALID", 400,
                "The Classroom connection state is incomplete. Nothing "
                "was stored. Start the connection again.",
                ["Start the Classroom connection again"])
        if sess_person and (sess_school != school_id
                            or sess_person != person_id):
            _oauth_refuse(
                action, sess_school or audit_log.UNAUTHENTICATED, sess_person,
                "CLASSROOM_OAUTH_SESSION_MISMATCH", 403,
                "This Classroom connection was started by a different "
                "staff member, so it was refused and nothing was stored. "
                "Sign in as the person who started it and reconnect.",
                ["Sign in as the staff member who started the connection"])
        verifier = str(cookie_payload.get("code_verifier") or "")
        exchange_fn = (exchange_code or _exchange_code
                       or google_oauth.exchange_code)
        try:
            bundle = exchange_fn(config, code, verifier)
        except google_oauth.GoogleOAuthError as exc:
            _oauth_refuse(
                action, school_id, person_id,
                "CLASSROOM_OAUTH_EXCHANGE_FAILED", 502, str(exc),
                ["Start the Classroom connection again"])
            raise AssertionError("unreachable")  # pragma: no cover
        try:
            token_vault.store_bundle(school_id, person_id, bundle)
        except token_vault.VaultScopeError as exc:
            _oauth_refuse(
                action, school_id, person_id,
                "CLASSROOM_OAUTH_SCOPE_REFUSED", 502, str(exc),
                ["Revoke any extra Google access, then reconnect granting "
                 "only the read-only Classroom scopes"])
            raise AssertionError("unreachable")  # pragma: no cover
        except token_vault.VaultNotConfiguredError as exc:
            _oauth_refuse(
                action, school_id, person_id,
                "CLASSROOM_NOT_CONFIGURED", 503, str(exc),
                ["Ask an administrator to configure the Classroom token "
                 "vault"])
            raise AssertionError("unreachable")  # pragma: no cover
        raw_scope = getattr(bundle, "scope", "")
        if isinstance(raw_scope, str):
            granted = sorted(set(raw_scope.split()))
        elif raw_scope:
            granted = sorted({str(s) for s in raw_scope})
        else:
            granted = []
        audit_log.record(
            audit_log.EVENT_AUTH,
            action="classroom_oauth_connected",
            outcome="OK",
            actor=person_id,
            school_id=school_id,
            detail={
                "connector": "google_classroom",
                "provider": OAUTH_PROVIDER,
                "scopes": granted,
            },
        )
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(OAUTH_COOKIE_NAME, path=OAUTH_CALLBACK_PATH)
        return response

    return router


__all__ = ["build_router", "PERMISSION_ROSTER_READ"]
