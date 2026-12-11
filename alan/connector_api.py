"""ALAN-1 Day 14 — per-person Gmail and Calendar connectors API.

Mounted at ``/api/v1/plugin/connectors``.  Identity comes from the session:
the account is the authenticated staff member's own, never a school-wide
mailbox.  The service in :mod:`alan.connector_accounts` owns the store and the
read-only inbox/calendar preview; this module is the thin HTTP boundary.

There is no send, approve or submit endpoint here.  ``connect`` and
``revoke`` only record/withdraw the person's account pointer; the Composio
session is server-side and the token is never accepted or returned.

The one mutating exception is ``POST /gmail/draft``: human-initiated Gmail
**draft-only** creation behind the ``family:approve`` scope.  It creates a
draft in the caller's own mailbox and NEVER sends; sending stays exclusively
on the approved ``mail_transport`` path (``docs/PROD-READINESS-PLAN.md`` §2
I2, decision locked: approved-send canonical, drafts an additional surface).

``POST /outlook/draft`` is the fail-closed twin of that route: no
draft-capable Outlook toolkit or connector exists in this codebase yet, so
after the same scope/tenant/input checks it audits and returns a typed 503
(``OUTLOOK_NOT_CONNECTED``).  It creates nothing and sends nothing; a real
Outlook draft call replaces the refusal at that seam when one exists.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

import audit_log
import pii_guard
from agent.refusal_text import explain_refusal

from . import connector_accounts, constants, connectors

#: Approver-grade scope required to create a Gmail draft (Rule: human-initiated).
GMAIL_DRAFT_REQUIRED_SCOPE = "family:approve"
GMAIL_DRAFT_RECIPIENTS_MAX = 20
GMAIL_DRAFT_RECIPIENT_MAX = 254
GMAIL_DRAFT_SUBJECT_MAX = 200
GMAIL_DRAFT_BODY_MAX = 20000

DRAFT_ACTION = "connector.gmail.draft"
OUTLOOK_DRAFT_ACTION = "connector.outlook.draft"


class GmailDraftRequest(BaseModel):
    """Create a Gmail draft. Nothing is ever sent by this endpoint."""

    to: list[str] = Field(..., min_length=1, max_length=GMAIL_DRAFT_RECIPIENTS_MAX)
    subject: str = Field(..., min_length=1, max_length=GMAIL_DRAFT_SUBJECT_MAX)
    body: str = Field(..., min_length=1, max_length=GMAIL_DRAFT_BODY_MAX)
    school_id: Optional[str] = Field(
        None, max_length=64,
        description="Ignored unless it matches the session tenant",
    )


class OutlookDraftRequest(GmailDraftRequest):
    """Outlook draft request shape — same limits as Gmail's, deliberately.

    The fail-closed seam validates with the same semantics before refusing,
    so a future real Outlook connector inherits the checks unchanged.
    """


def _identity(request: Request) -> tuple[str, str, frozenset[str]]:
    school_id = str(getattr(request.state, "school_id", "") or "")
    person_id = str(getattr(request.state, "person_id", "") or "")
    permissions = frozenset(getattr(request.state, "permissions", []) or [])
    if not school_id or not person_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return school_id, person_id, permissions


def _require_chat(request: Request, action: str) -> tuple[str, str]:
    school_id, person_id, permissions = _identity(request)
    if constants.PERMISSION_CHAT in permissions:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required": constants.PERMISSION_CHAT},
    )
    raise HTTPException(status_code=403, detail="chat permission required")


def _refusal(code: str, message: str) -> dict[str, Any]:
    """Rule 10 shape: machine code + plain English + what to try next."""
    explanation = explain_refusal(code)
    return {
        "code": code,
        "message": message,
        "refusal": {
            "code": explanation.code,
            "title": explanation.title,
            "reason": explanation.reason,
            "try_next": list(explanation.try_next),
        },
    }


def _require_family_approve(request: Request,
                            action: str, *,
                            provider: str = "Gmail") -> tuple[str, str]:
    """Draft creation is approver-grade: the ``family:approve`` scope only."""
    school_id, person_id, _permissions = _identity(request)
    scopes = frozenset(getattr(request.state, "scopes", []) or [])
    if GMAIL_DRAFT_REQUIRED_SCOPE in scopes:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required": GMAIL_DRAFT_REQUIRED_SCOPE},
    )
    raise HTTPException(
        status_code=403,
        detail=_refusal(
            "TOOL_NOT_PERMITTED",
            f"Creating a {provider} draft needs the family:approve scope, which "
            "this session does not hold. Nothing was created. Ask a principal "
            "or administrator if you need this area.",
        ),
    )


def _reject_body_school(request: Request, school_id: str, person_id: str,
                        requested: Optional[str], action: str) -> None:
    """The body never selects the tenant (same pattern as campaigns/teams)."""
    if requested is None:
        return
    target = str(requested)[:64]
    if target == school_id:
        return
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="cross_school_denied",
        actor=person_id,
        school_id=school_id,
        detail={"requested_school_id": target},
    )
    raise HTTPException(
        status_code=403,
        detail=_refusal(
            "CROSS_SCHOOL_DENIED",
            "A draft can only be created for the school in this session. "
            "Nothing was created.",
        ),
    )


def _gmail_draft_connector() -> Any:
    """The per-person Gmail connector (Composio when configured, else fixture).

    Kept as a module seam so tests can inject a fake connector hermetically.
    """
    registry = connectors.connector_registry()
    gmail = registry.get("gmail")
    if gmail is None:
        return connectors.ComposioGmailConnector()
    return gmail


def _validate_draft_input(body: GmailDraftRequest, school_id: str,
                          person_id: str, *,
                          action: str = DRAFT_ACTION,
                          invalid_code: str = "GMAIL_DRAFT_INVALID",
                          ) -> tuple[tuple[str, ...], str, str]:
    """Semantic input checks the pydantic shape cannot express.

    Returns ``(recipients, subject, body)`` stripped and header-safe, or
    raises a typed 422 and audits the refusal (outcome only, no content).
    """
    problems: list[str] = []
    recipients: list[str] = []
    for raw in body.to:
        address = str(raw or "").strip()
        if (
            not address
            or len(address) > GMAIL_DRAFT_RECIPIENT_MAX
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in address)
            or not pii_guard.EMAIL_PATTERN.fullmatch(address)
        ):
            problems.append("a recipient address is not a valid email address")
            break
        recipients.append(address)
    subject = str(body.subject or "").strip()
    if not subject or "\r" in subject or "\n" in subject:
        problems.append("the subject must be one non-empty line")
    text = str(body.body or "")
    if not text.strip() or "\x00" in text:
        problems.append("the body must be non-empty text")
    if problems:
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            action=action,
            outcome="invalid_input",
            actor=person_id,
            school_id=school_id,
            detail={"reason": problems[0]},
        )
        raise HTTPException(
            status_code=422,
            detail=_refusal(
                invalid_code,
                "I could not create that draft: " + problems[0] + ". "
                "Nothing was created and nothing was sent.",
            ),
        )
    return tuple(recipients), subject, text


def _scrub_draft_text(school_id: str, person_id: str,
                      subject: str, text: str) -> tuple[str, str, int]:
    """Staging PII scrub (``strip_pii_for_broadcast``) on subject and body.

    Existing staging behavior is scrub-and-proceed, not refuse: redactions
    are replaced with bracketed placeholders and counted (the helper writes
    its own counts-only audit row when anything is redacted).  Recipient
    addresses themselves are never scrubbed — they are the draft's routing.
    """
    known_names = pii_guard.load_known_student_names(school_id)
    subject_scrub = pii_guard.strip_pii_for_broadcast(
        subject, school_id=school_id, actor=person_id,
        known_student_names=known_names,
    )
    body_scrub = pii_guard.strip_pii_for_broadcast(
        text, school_id=school_id, actor=person_id,
        known_student_names=known_names,
    )
    redactions = int(subject_scrub["redaction_count"]) + int(body_scrub["redaction_count"])
    return (
        str(subject_scrub["sanitized_text"]),
        str(body_scrub["sanitized_text"]),
        redactions,
    )


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin/connectors",
                       tags=["alan-connectors"])

    @router.get("")
    def connector_health(request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/connectors")
        try:
            return connector_accounts.health(school_id, person_id, probe=True)
        except connector_accounts.ConnectorAccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/{connector}/connect")
    def connect_connector(connector: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/connectors/{connector}/connect")
        try:
            account = connector_accounts.connect(school_id, person_id, connector)
        except connector_accounts.ConnectorAccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "OK", "school_id": school_id, "account": account}

    @router.post("/{connector}/revoke")
    def revoke_connector(connector: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/connectors/{connector}/revoke")
        try:
            account = connector_accounts.revoke(school_id, person_id, connector)
        except connector_accounts.ConnectorAccountNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except connector_accounts.ConnectorAccountError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "OK", "school_id": school_id, "account": account}

    @router.get("/{connector}/connect-url")
    def connector_link(connector: str, request: Request) -> dict[str, Any]:
        _require_chat(
            request, "GET /api/v1/plugin/connectors/{connector}/connect-url")
        try:
            return connectors.connect_url(connector)
        except connectors.ConnectorError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/inbox")
    def inbox(request: Request,
              limit: int = Query(5, ge=1, le=20)) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/connectors/inbox")
        return connector_accounts.inbox(school_id, person_id, limit=limit)

    @router.get("/calendar")
    def calendar(request: Request,
                 limit: int = Query(5, ge=1, le=20)) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/connectors/calendar")
        return connector_accounts.calendar(school_id, person_id, limit=limit)

    @router.post("/gmail/draft", status_code=201)
    def create_gmail_draft(body: GmailDraftRequest,
                           request: Request) -> dict[str, Any]:
        """Create a Gmail draft in the caller's mailbox. NEVER sends.

        Human-initiated behind ``family:approve``; ``school_id``/``person_id``
        come from the session only.  Subject/body pass the staging PII scrub
        before the connector call.  The human sends from Gmail itself, or an
        approved action sends via ``mail_transport`` — this route cannot send.
        """
        action = "POST /api/v1/plugin/connectors/gmail/draft"
        school_id, person_id = _require_family_approve(request, action)
        _reject_body_school(request, school_id, person_id, body.school_id, action)
        recipients, subject, text = _validate_draft_input(
            body, school_id, person_id)
        subject, text, redactions = _scrub_draft_text(
            school_id, person_id, subject, text)

        connector = _gmail_draft_connector()
        try:
            result = connector.draft(
                school_id,
                connectors.ConnectorDraft(
                    to=recipients, subject=subject, body=text),
                person_id=person_id,
            )
        except Exception as exc:  # provider/config failure: typed, audited, no send
            audit_log.record(
                audit_log.EVENT_SIDE_EFFECT,
                action=DRAFT_ACTION,
                outcome="failed",
                actor=person_id,
                school_id=school_id,
                detail={
                    "connector": "gmail",
                    "recipient_count": len(recipients),
                    "pii_redactions": redactions,
                    "error_type": type(exc).__name__,
                },
            )
            raise HTTPException(
                status_code=502,
                detail=_refusal(
                    "GMAIL_DRAFT_PROVIDER_FAILED",
                    "I could not create that Gmail draft, so nothing was "
                    "created and nothing was sent. Check that Gmail is "
                    "connected for your account, then try again.",
                ),
            ) from exc

        draft_id = str(getattr(result, "draft_id", "") or "")
        if not draft_id:
            audit_log.record(
                audit_log.EVENT_SIDE_EFFECT,
                action=DRAFT_ACTION,
                outcome="failed",
                actor=person_id,
                school_id=school_id,
                detail={
                    "connector": "gmail",
                    "recipient_count": len(recipients),
                    "pii_redactions": redactions,
                    "error_type": "MissingDraftId",
                },
            )
            raise HTTPException(
                status_code=502,
                detail=_refusal(
                    "GMAIL_DRAFT_PROVIDER_FAILED",
                    "The Gmail connector answered without a draft id, so I "
                    "am not claiming a draft exists. Nothing was sent. "
                    "Check Gmail connector status, then try again.",
                ),
            )

        provider = (
            str(getattr(connector, "provider", "") or "")
            or ("composio" if isinstance(connector, connectors.ComposioConnector)
                else "fixture")
        )
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            action=DRAFT_ACTION,
            outcome="OK",
            actor=person_id,
            school_id=school_id,
            detail={
                "connector": "gmail",
                "draft_id": draft_id,
                "provider": provider,
                "recipient_count": len(recipients),
                "pii_redactions": redactions,
            },
        )
        return {
            "status": "OK",
            "draft_id": draft_id,
            "provider": provider,
            "connector": "gmail",
            "school_id": school_id,
            "draft_status": str(getattr(result, "status", "DRAFT") or "DRAFT"),
            "note": "Draft only. It was not sent; a human sends it from "
                    "Gmail, or an approved action sends via mail_transport.",
        }

    @router.post("/outlook/draft")
    def create_outlook_draft(body: OutlookDraftRequest,
                             request: Request) -> dict[str, Any]:
        """Fail-closed Outlook draft seam. NEVER sends, creates nothing.

        No draft-capable Outlook path exists here yet: ``composio_mcp`` is
        Gmail-only, ``alan/connectors`` registers no Outlook/M365 connector,
        and ``mail_transport`` has no Outlook provider.  Inventing a toolkit
        name or Graph payload would fabricate a sending surface, so this
        handler performs the Gmail route's scope, tenant and input checks,
        audits ``not_connected`` (counts only, no body/PII), and refuses
        with a typed 503.  The discarded body never leaves this process, so
        no PII scrub is needed at the seam; a real connector must add the
        ``strip_pii_for_broadcast`` scrub before its first provider call.
        """
        action = "POST /api/v1/plugin/connectors/outlook/draft"
        school_id, person_id = _require_family_approve(
            request, action, provider="Outlook")
        _reject_body_school(request, school_id, person_id, body.school_id, action)
        recipients, _subject, _text = _validate_draft_input(
            body, school_id, person_id,
            action=OUTLOOK_DRAFT_ACTION,
            invalid_code="OUTLOOK_DRAFT_INVALID",
        )
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            action=OUTLOOK_DRAFT_ACTION,
            outcome="not_connected",
            actor=person_id,
            school_id=school_id,
            detail={
                "connector": "outlook",
                "recipient_count": len(recipients),
                "reason": "OUTLOOK_NOT_CONNECTED",
            },
        )
        raise HTTPException(
            status_code=503,
            detail=_refusal(
                "OUTLOOK_NOT_CONNECTED",
                "Outlook is not connected, so I could not create that "
                "draft. Nothing was created and nothing was sent. Connect "
                "Outlook for your account when it is offered, or use a "
                "Gmail draft in the meantime, then try again.",
            ),
        )

    return router


__all__ = [
    "DRAFT_ACTION",
    "GMAIL_DRAFT_BODY_MAX",
    "GMAIL_DRAFT_RECIPIENTS_MAX",
    "GMAIL_DRAFT_RECIPIENT_MAX",
    "GMAIL_DRAFT_REQUIRED_SCOPE",
    "GMAIL_DRAFT_SUBJECT_MAX",
    "GmailDraftRequest",
    "OUTLOOK_DRAFT_ACTION",
    "OutlookDraftRequest",
    "build_router",
]
