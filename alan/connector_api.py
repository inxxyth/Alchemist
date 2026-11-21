"""ALAN-1 Day 14 — per-person Gmail and Calendar connectors API.

Mounted at ``/api/v1/plugin/connectors``.  Identity comes from the session:
the account is the authenticated staff member's own, never a school-wide
mailbox.  The service in :mod:`alan.connector_accounts` owns the store and the
read-only inbox/calendar preview; this module is the thin HTTP boundary.

There is no send, draft, approve or submit endpoint here.  ``connect`` and
``revoke`` only record/withdraw the person's account pointer; the Composio
session is server-side and the token is never accepted or returned.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

import audit_log

from . import connector_accounts, constants, connectors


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

    return router


__all__ = ["build_router"]
