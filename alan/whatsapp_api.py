"""ALAN-1 Day 15 — read-only WhatsApp Business API for the plugin.

Mounted at ``/api/v1/plugin/whatsapp``.  Every endpoint here is a **GET**:

* the Overview card summary (inbound counts, pending draft, receipt counts);
* the inbound aggregate with scrubbed previews;
* the template draft preview (`student_id`-scoped, renders the existing
  attendance template ladder with ``dry_run=True``);
* the receipt aggregate over ``attendance_outreach``.

There is deliberately no POST.  Staging a WhatsApp notice stays on the existing
``POST /api/v1/attendance/stage-outreach`` path, and the only execution path is
``POST /api/v1/approvals/{id}/execute``.  Alan cannot send, approve or submit.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Query, Request

import attendance_comms
import audit_log

from . import constants
from . import whatsapp as whatsapp_service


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


def build_router(
    approval_store_factory: Optional[Callable[[], Any]] = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin/whatsapp",
                       tags=["alan-whatsapp"])

    @router.get("")
    def whatsapp_overview(request: Request) -> dict[str, Any]:
        """Inbound summary, pending draft and receipt counts. Read-only."""
        school_id, _person_id = _require_chat(
            request, "GET /api/v1/plugin/whatsapp")
        try:
            return whatsapp_service.overview(school_id)
        except whatsapp_service.WhatsAppError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    @router.get("/inbound")
    def whatsapp_inbound(
        request: Request,
        limit: int = Query(5, ge=1, le=whatsapp_service.MAX_INBOUND_PREVIEWS),
    ) -> dict[str, Any]:
        """Verified inbound messages, aggregated and scrubbed. No phone/EID."""
        school_id, _person_id = _require_chat(
            request, "GET /api/v1/plugin/whatsapp/inbound")
        return whatsapp_service.inbound_summary(school_id, limit=limit)

    @router.get("/receipts")
    def whatsapp_receipts(request: Request) -> dict[str, Any]:
        """SENT / DELIVERED / READ / FAILED counts and the last receipt as-of."""
        school_id, _person_id = _require_chat(
            request, "GET /api/v1/plugin/whatsapp/receipts")
        return whatsapp_service.receipt_summary(school_id)

    @router.get("/preview")
    def whatsapp_preview(
        request: Request,
        student_id: int = Query(..., ge=1),
        min_stage: str = Query(attendance_comms.DEFAULT_MIN_STAGE,
                               max_length=32),
        language: Optional[str] = Query(None, max_length=8),
        priority: str = Query(attendance_comms.DEFAULT_PRIORITY,
                              max_length=32),
        now_utc: Optional[datetime] = Query(None),
    ) -> dict[str, Any]:
        """The template draft for one student. Writes no approval, no outbox."""
        school_id, _person_id = _require_chat(
            request, "GET /api/v1/plugin/whatsapp/preview")
        store = approval_store_factory() if approval_store_factory else None
        try:
            return whatsapp_service.preview(
                school_id,
                student_id=student_id,
                approval_store=store,
                min_stage=min_stage,
                language=language,
                priority=priority,
                now_utc=now_utc,
            )
        except whatsapp_service.WhatsAppError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.message},
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return router


__all__ = ["build_router"]
