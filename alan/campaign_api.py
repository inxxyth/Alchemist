"""ALAN-1 Day 12 — circular campaign preview and staging API.

Mounted at ``/api/v1/plugin/campaigns``.  The service in
:mod:`alan.campaigns` owns the cohort resolution, the circular render and the
one-approval staging; this module is the HTTP boundary:

* ``POST /preview`` is a dry run: recipients, language counts, skips, curfew
  and the plan version.  It writes no approval and no outbox row.
* ``POST /stage`` renders the DOCX/PDF circular and stages exactly one
  ``SEND_CAMPAIGN`` approval.  Nothing is sent here; execution is the human
  approval path.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import audit_log

from . import campaigns, constants


class CampaignRequest(BaseModel):
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=8000)
    audience: str = Field("family", max_length=16)
    grade_level: Optional[int] = Field(None, ge=1, le=12)
    class_name: Optional[str] = Field(None, max_length=64)
    term: str = Field("TERM-1", max_length=32)
    language: str = Field("auto", max_length=8)
    priority: str = Field("ROUTINE", max_length=24)
    citations: list[str] = Field(default_factory=list)
    include_inactive: bool = False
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


def _require_campaigns(request: Request,
                       action: str) -> tuple[str, str]:
    school_id, person_id, permissions = _identity(request)
    if constants.PERMISSION_CAMPAIGNS in permissions:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required_permission": constants.PERMISSION_CAMPAIGNS},
    )
    raise HTTPException(
        status_code=403,
        detail=f"Permission '{constants.PERMISSION_CAMPAIGNS}' is required",
    )


def _reject_body_school(request: Request, school_id: str, person_id: str,
                        requested: Optional[str], action: str) -> None:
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


def _invalid(exc: campaigns.CampaignError) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": exc.code, "message": exc.message},
    )


def build_router(approval_store_factory: Callable[[], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin", tags=["alan-campaigns"])

    @router.post("/campaigns/preview")
    def preview_campaign(body: CampaignRequest,
                         request: Request) -> dict[str, Any]:
        school_id, person_id = _require_campaigns(
            request, "POST /api/v1/plugin/campaigns/preview")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/plugin/campaigns/preview")
        try:
            result = campaigns.preview(school_id, body.model_dump())
        except campaigns.CampaignError as exc:
            raise _invalid(exc) from exc
        audit_log.record(
            audit_log.EVENT_APPROVAL,
            action="campaign.preview",
            outcome="OK",
            actor=person_id,
            school_id=school_id,
            detail={
                "audience": result.get("audience"),
                "recipient_count": result.get("recipient_count"),
                "skip_count": result.get("skip_count"),
                "language_counts": result.get("language_counts"),
                "plan_version": result.get("plan_version"),
                "redaction_count": result.get("redaction_count"),
            },
        )
        return result

    @router.post("/campaigns/stage", status_code=201)
    def stage_campaign(body: CampaignRequest,
                       request: Request) -> dict[str, Any]:
        school_id, person_id = _require_campaigns(
            request, "POST /api/v1/plugin/campaigns/stage")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/plugin/campaigns/stage")
        try:
            return campaigns.stage_campaign(
                school_id, body.model_dump(), actor=person_id,
                approval_store=approval_store_factory())
        except campaigns.CampaignError as exc:
            raise _invalid(exc) from exc

    return router


__all__ = ["CampaignRequest", "build_router"]
