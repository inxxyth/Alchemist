"""ALAN-1 Day 23 — memory drawer API (list, edit, forget, clear).

Mounted at ``/api/v1/chat/memory``.  Every row belongs to the authenticated
person inside the tenant; the body cannot select a school or an actor.  There
is no agent tool here: the drawer is a human action, and the stored preference
is non-authoritative.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import audit_log

from . import constants
from . import memory as memory_service


class MemorySetRequest(BaseModel):
    key: str = Field(..., max_length=memory_service.MAX_KEY_CHARS)
    value: Any = None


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
    router = APIRouter(prefix="/api/v1/chat/memory", tags=["alan-memory"])

    @router.get("")
    def list_memory(request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "GET /api/v1/chat/memory")
        items = memory_service.list_memories(school_id, person_id)
        return {
            "status": "OK",
            "scope": "user",
            "supported_keys": sorted(memory_service.MEMORY_KEYS),
            "count": len(items),
            "items": items,
            "authoritative": False,
        }

    @router.put("")
    def set_memory(body: MemorySetRequest, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "PUT /api/v1/chat/memory")
        try:
            item = memory_service.upsert_memory(
                school_id, person_id, body.key, body.value)
        except memory_service.MemoryError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc
        return {"status": "OK", "item": item, "authoritative": False}

    @router.delete("")
    def clear_memory(request: Request,
                     key: Optional[str] = None) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "DELETE /api/v1/chat/memory")
        if key:
            deleted = memory_service.delete_memory(school_id, person_id, key)
            return {"status": "OK", "deleted": int(deleted), "key": key,
                    "scope": "user"}
        deleted = memory_service.clear_memories(school_id, person_id)
        return {"status": "OK", "deleted": deleted, "scope": "user"}

    @router.delete("/{key}")
    def delete_memory(key: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_chat(
            request, "DELETE /api/v1/chat/memory/{key}")
        deleted = memory_service.delete_memory(school_id, person_id, key)
        return {"status": "OK", "deleted": int(deleted), "key": key,
                "scope": "user"}

    return router


__all__ = ["build_router"]
