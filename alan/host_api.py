"""ALAN-1 Day 18 — the host integration card and bridge audit.

Mounted at ``/api/v1/plugin/host``.  The card is **read-only**: it states the
adapter, the host name, how the role was resolved and — for the synthetic demo
host — the exact input that is still missing.  It never contains a secret, a
secret value, a token or a parent contact.

The second endpoint audits a refused bridge message.  It records an audit row
and **zero** approval and outbox rows.  The browser cannot be trusted to decide
what happened, so the payload is constrained to a code, a bare origin and a
short reason; nothing from it is echoed into another request.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import audit_log
import auth_gibbon

from . import constants

_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.:-]{1,190}$")
_REASON_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
_KINDS = frozenset({"origin_rejected", "message_refused"})

#: What a synthetic host is still missing.  This is the host *profile*, not a
#: secret: the value stays in the host environment and never reaches the API.
_SYNTHETIC_MISSING_INPUT = (
    "A real host profile (iSAMS, PowerSchool or Gibbon) with "
    "MSOE_HOST_MANIFEST set and its launch secret in the host environment."
)


class BridgeEventRequest(BaseModel):
    """A refused bridge message. Codes only — never a token or a claim."""

    kind: str = Field(..., max_length=32)
    origin: str = Field(..., max_length=200)
    reason: str = Field(..., max_length=120)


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
    raise HTTPException(status_code=403,
                        detail=f"Permission '{constants.PERMISSION_CHAT}' is required")


def build_router(host_config: Any) -> APIRouter:
    """Build the router around the live :class:`HostConfig` (no global import)."""
    router = APIRouter(prefix="/api/v1/plugin/host", tags=["alan-host"])

    @router.get("")
    def host_card(request: Request) -> dict[str, Any]:
        """Adapter, host name, role provenance and the missing input."""
        _school_id, person_id = _require_chat(request, "GET /api/v1/plugin/host")
        session = getattr(request.state, "session", None) or {}
        role = str(getattr(request.state, "role", "") or session.get("role") or "")
        role_source = str(session.get("role_source") or "session")
        host_role = str(session.get("host_role") or "")
        synthetic = host_config.adapter == "synthetic"
        return {
            "status": "OK",
            "adapter": host_config.adapter,
            "host_id": host_config.host_id,
            "display_name": host_config.display_name,
            "host_status": "FIXTURE" if synthetic else "CONFIGURED",
            "missing_input": _SYNTHETIC_MISSING_INPUT if synthetic else None,
            # A code so the SPA can localize the sentence without translating
            # the server text. The text stays exact for the ledger/runbook.
            "missing_input_code": "REAL_HOST_PROFILE" if synthetic else None,
            "role_source": role_source,
            "host_role": host_role,
            "mapped_role": role,
            # An unmapped host role is guest; the UI says so and asks an
            # administrator instead of hiding the panel (PLAN §3.4).
            "role_mapped": not (role_source == "default" and role == "guest"),
            "embed_url": host_config.plugin_embed_url,
            "frame_ancestors": list(host_config.frame_ancestors),
            "bridge_origins": list(host_config.bridge_origins),
            "fallback": host_config.plugin_fallback,
            # The card is a statement, not a control.
            "can_write": False,
            "approval_required": True,
            "person_id": person_id,
            "available_roles": sorted(auth_gibbon.ROLE_PERMISSIONS),
        }

    @router.post("/bridge-event")
    def bridge_event(body: BridgeEventRequest, request: Request) -> dict[str, Any]:
        """Audit a refused postMessage. No approval, no outbox, no echo."""
        school_id, person_id = _require_chat(
            request, "POST /api/v1/plugin/host/bridge-event")
        kind = str(body.kind or "").strip()
        origin = str(body.origin or "").strip()
        reason = str(body.reason or "").strip()
        if kind not in _KINDS:
            raise HTTPException(status_code=422, detail="Unknown bridge event kind")
        if not _ORIGIN_RE.fullmatch(origin):
            raise HTTPException(status_code=422, detail="Origin must be a bare http(s) origin")
        if not _REASON_RE.fullmatch(reason):
            raise HTTPException(status_code=422, detail="Reason must be a short code")
        audit_log.record(
            audit_log.EVENT_AUTH,
            action="POST /api/v1/plugin/host/bridge-event",
            outcome="bridge_message_refused",
            actor=person_id,
            school_id=school_id,
            detail={"kind": kind, "origin": origin, "reason": reason},
        )
        return {"status": "OK", "audited": True, "kind": kind}

    return router
