"""ALAN-1 Day 16 — Teams via Composio: read, draft, staged send.

Mounted at ``/api/v1/plugin/teams``.  Identity comes from the session: the
Teams account, the channel read and the send all belong to the authenticated
staff member, never to a school-wide tenant.

The only mutating endpoint is ``POST /stage``, which creates exactly one
``PENDING_HUMAN_APPROVAL`` ``SEND_TEAMS_MESSAGE`` row and **zero** outbox rows.
Alan never sends, approves or submits: the only execution path is
``POST /api/v1/approvals/{id}/execute`` → the replay-safe outbox.  There is no
inbound listener, no ``@mention`` subscription and no live meeting join.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

import audit_log

from . import constants
from . import teams as teams_service


class TeamsStageRequest(BaseModel):
    """Stage one Teams message for human approval. Nothing is sent."""

    channel_id: str = Field(..., min_length=1, max_length=200)
    channel_name: Optional[str] = Field(None, max_length=200)
    body: str = Field(..., min_length=1, max_length=teams_service.BODY_MAX)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class TeamsNotesRequest(BaseModel):
    """A transcript the organiser shares. Parsed, never stored, never assigned."""

    transcript: str = Field(
        ..., min_length=1, max_length=teams_service.MAX_TRANSCRIPT_CHARS)
    channel_id: Optional[str] = Field(None, max_length=200)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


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


def _reject_body_school(school_id: str, person_id: str,
                        requested: Optional[str], action: str) -> None:
    """The body never selects the tenant."""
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
        detail=f"Cross-school request refused: session is scoped to '{school_id}'",
    )


def _teams_error(exc: teams_service.TeamsError) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": exc.code, "message": exc.message},
    )


def build_router(
    approval_store_factory: Optional[Callable[[], Any]] = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin/teams", tags=["alan-teams"])

    @router.get("")
    def teams_overview(request: Request) -> dict[str, Any]:
        """Health, staged messages and the calendar brief. Read-only."""
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams")
        return teams_service.overview(school_id, person_id)

    @router.get("/channels")
    def teams_channels(request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/channels")
        try:
            return teams_service.channels(school_id, person_id)
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    @router.get("/channel-context")
    def teams_channel_context(
        request: Request,
        channel_id: str = Query(..., min_length=1, max_length=200),
        limit: int = Query(5, ge=1, le=teams_service.MAX_MESSAGES),
    ) -> dict[str, Any]:
        """The channel half of the brief. Read-only, scrubbed, with an as-of."""
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/channel-context")
        return teams_service.channel_context(
            school_id, person_id, channel_id=channel_id, limit=limit)

    @router.get("/messages")
    def teams_messages(
        request: Request,
        channel_id: str = Query(..., min_length=1, max_length=200),
        limit: int = Query(5, ge=1, le=teams_service.MAX_MESSAGES),
    ) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/messages")
        try:
            return teams_service.messages(
                school_id, person_id, channel_id, limit=limit)
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    @router.get("/preview")
    def teams_preview(
        request: Request,
        channel_id: str = Query(..., min_length=1, max_length=200),
        body: str = Query(..., min_length=1, max_length=teams_service.BODY_MAX),
    ) -> dict[str, Any]:
        """The draft as it would be staged. Writes no approval, no outbox."""
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/preview")
        try:
            return teams_service.draft(
                school_id, person_id, channel_id=channel_id, body=body)
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    @router.get("/staged")
    def teams_staged(request: Request,
                     limit: int = Query(5, ge=1, le=20)) -> dict[str, Any]:
        school_id, _person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/staged")
        return teams_service.staged(school_id, limit=limit)

    @router.get("/meeting-brief")
    def teams_brief(
        request: Request,
        day: Optional[date] = Query(None),
        channel_id: Optional[str] = Query(None, max_length=200),
        limit: int = Query(5, ge=1, le=10),
    ) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/plugin/teams/meeting-brief")
        try:
            return teams_service.meeting_brief(
                school_id, person_id,
                day=day.isoformat() if day else None,
                channel_id=channel_id, limit=limit)
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    @router.post("/notes/preview")
    def teams_notes_preview(body: TeamsNotesRequest,
                            request: Request) -> dict[str, Any]:
        """Parse a shared transcript into proposals. Writes nothing, assigns
        nothing. A follow-up is staged separately, by a human."""
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/teams/notes/preview")
        _reject_body_school(school_id, person_id, body.school_id,
                            "POST /api/v1/plugin/teams/notes/preview")
        try:
            return teams_service.notes_from_transcript(
                school_id, person_id,
                transcript=body.transcript,
                channel_id=body.channel_id,
                actor=person_id,
            )
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    @router.post("/stage")
    def stage_teams_message(body: TeamsStageRequest,
                            request: Request) -> dict[str, Any]:
        """Stage exactly one Teams message. Creates no outbox row."""
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/teams/stage")
        _reject_body_school(school_id, person_id, body.school_id,
                            "POST /api/v1/plugin/teams/stage")
        store = approval_store_factory() if approval_store_factory else None
        if store is None:
            raise HTTPException(status_code=503,
                                detail="approval store is unavailable")
        try:
            return teams_service.stage(
                school_id, person_id,
                approval_store=store,
                channel_id=body.channel_id,
                channel_name=body.channel_name or "",
                body=body.body,
                actor=person_id,
            )
        except teams_service.TeamsError as exc:
            raise _teams_error(exc) from exc

    return router


__all__ = ["build_router", "TeamsNotesRequest", "TeamsStageRequest"]
