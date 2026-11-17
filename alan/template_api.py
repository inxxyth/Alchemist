"""ALAN-1 Day 11 — school-owned artifact template management API.

Mounted at ``/api/v1/plugin/templates``.  The store and its validators already
live in :mod:`alan.templates`; this module is the thin HTTP boundary:

* list the school's versions (and the active one);
* create a new version from markdown plus an optional sample file (JSON base64,
  because the deployment does not ship a multipart parser);
* activate a version, roll back to the previous one, or return to the shipped
  template;
* audit every create / activate / rollback / reset with the kind, version and
  spec hash — never the markdown body.

A sample is refused **by name**: a macro-enabled extension, a macro package, an
external relationship, an oversized file or an unreadable OOXML package never
becomes a template.  Nothing here sends, approves or executes an external
action; it changes which contract a render will use.
"""

from __future__ import annotations

import base64
import binascii
import tempfile
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import audit_log

from . import constants, templates

TEMPLATE_CREATE = "template.create"
TEMPLATE_ACTIVATE = "template.activate"
TEMPLATE_ROLLBACK = "template.rollback"
TEMPLATE_DEACTIVATE = "template.deactivate"


class TemplateCreateRequest(BaseModel):
    kind: str = Field(..., max_length=8)
    name: str = Field(..., min_length=1, max_length=templates.MAX_NAME_CHARS)
    spec_markdown: str = Field(..., min_length=1,
                               max_length=templates.MAX_SPEC_CHARS)
    sample_base64: Optional[str] = None
    sample_filename: Optional[str] = Field(None, max_length=255)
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


def _require_templates(request: Request,
                       action: str) -> tuple[str, str]:
    school_id, person_id, permissions = _identity(request)
    if constants.PERMISSION_TEMPLATES in permissions:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required_permission": constants.PERMISSION_TEMPLATES},
    )
    raise HTTPException(
        status_code=403,
        detail=f"Permission '{constants.PERMISSION_TEMPLATES}' is required",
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


def _invalid(message: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "TEMPLATE_INVALID", "message": message},
    )


def _audit(action: str, outcome: str, school_id: str, actor: str,
           detail: dict[str, Any]) -> None:
    audit_log.record(
        constants.EVENT_ARTIFACT,
        action=action,
        outcome=outcome,
        actor=actor,
        school_id=school_id,
        detail=detail,
    )


def _failure_detail(kind: Any, exc: Exception) -> dict[str, Any]:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        reason = str(detail.get("message") or detail.get("code") or "")
    else:
        reason = str(exc)
    return {
        "kind": str(kind or "").upper()[:8],
        "error": type(exc).__name__,
        "reason": reason[:300],
    }


def _decode_sample(body: TemplateCreateRequest) -> tuple[Optional[bytes],
                                                         Optional[str]]:
    """Decode the optional sample without ever writing outside a temp dir."""
    if body.sample_base64 is None:
        if body.sample_filename:
            raise _invalid("sample_filename requires sample_base64")
        return None, None
    if not body.sample_filename:
        raise _invalid("sample_filename is required with sample_base64")
    filename = Path(body.sample_filename).name
    if filename != body.sample_filename:
        raise _invalid("sample_filename must be a basename")
    try:
        raw = base64.b64decode(body.sample_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _invalid("sample_base64 is not valid base64") from exc
    cap = templates.sample_cap()
    if len(raw) > cap:
        raise _invalid(
            f"{filename} is {len(raw)} bytes, over the {cap} byte cap")
    return raw, filename


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/plugin", tags=["alan-templates"])

    @router.get("/templates")
    def list_templates(request: Request,
                       kind: Optional[str] = None) -> dict[str, Any]:
        school_id, _person_id = _require_templates(
            request, "GET /api/v1/plugin/templates")
        try:
            rows = templates.TemplateStore().list(school_id, kind)
        except templates.TemplateError as exc:
            raise _invalid(str(exc)) from exc
        return {
            "status": "OK",
            "school_id": school_id,
            "count": len(rows),
            "templates": rows,
        }

    @router.post("/templates", status_code=201)
    def create_template(body: TemplateCreateRequest,
                        request: Request) -> dict[str, Any]:
        school_id, person_id = _require_templates(
            request, "POST /api/v1/plugin/templates")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/plugin/templates")
        store = templates.TemplateStore()
        try:
            raw, filename = _decode_sample(body)
            if raw is None:
                row = store.create(
                    school_id=school_id, kind=body.kind, name=body.name,
                    spec_markdown=body.spec_markdown, created_by=person_id)
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    sample_path = Path(tmp) / str(filename)
                    sample_path.write_bytes(raw)
                    row = store.create(
                        school_id=school_id, kind=body.kind, name=body.name,
                        spec_markdown=body.spec_markdown,
                        sample_path=sample_path, created_by=person_id)
        except templates.TemplateError as exc:
            _audit(TEMPLATE_CREATE, "FAILED", school_id, person_id,
                   _failure_detail(body.kind, exc))
            raise _invalid(str(exc)) from exc
        except HTTPException as exc:
            _audit(TEMPLATE_CREATE, "FAILED", school_id, person_id,
                   _failure_detail(body.kind, exc))
            raise
        _audit(TEMPLATE_CREATE, "OK", school_id, person_id, {
            "kind": row.get("kind"),
            "version": row.get("version"),
            "spec_hash": row.get("spec_hash"),
            "sample_sha256": row.get("sample_sha256"),
            "sample_stored": bool(row.get("sample_stored")),
        })
        return {"status": "OK", "school_id": school_id, "template": row}

    @router.get("/templates/{kind}/active")
    def active_template(kind: str, request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_templates(
            request, "GET /api/v1/plugin/templates/{kind}/active")
        try:
            row = templates.TemplateStore().active(school_id, kind)
        except templates.TemplateError as exc:
            raise _invalid(str(exc)) from exc
        return {
            "status": "OK",
            "school_id": school_id,
            "kind": str(kind).upper(),
            "active": row,
            "source": "school" if row else "shipped",
        }

    @router.post("/templates/{kind}/{version}/activate")
    def activate_template(kind: str, version: int,
                          request: Request) -> dict[str, Any]:
        school_id, person_id = _require_templates(
            request, "POST /api/v1/plugin/templates/{kind}/{version}/activate")
        try:
            row = templates.TemplateStore().activate(school_id, kind, version)
        except templates.TemplateError as exc:
            _audit(TEMPLATE_ACTIVATE, "FAILED", school_id, person_id,
                   _failure_detail(kind, exc))
            raise _invalid(str(exc)) from exc
        _audit(TEMPLATE_ACTIVATE, "OK", school_id, person_id, {
            "kind": row.get("kind"),
            "version": row.get("version"),
            "spec_hash": row.get("spec_hash"),
        })
        return {"status": "OK", "school_id": school_id, "template": row}

    @router.post("/templates/{kind}/rollback")
    def rollback_template(kind: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_templates(
            request, "POST /api/v1/plugin/templates/{kind}/rollback")
        store = templates.TemplateStore()
        before = None
        try:
            before = store.active(school_id, kind)
            row = store.rollback(school_id, kind)
        except templates.TemplateError as exc:
            _audit(TEMPLATE_ROLLBACK, "FAILED", school_id, person_id,
                   _failure_detail(kind, exc))
            raise _invalid(str(exc)) from exc
        _audit(TEMPLATE_ROLLBACK, "OK", school_id, person_id, {
            "kind": row.get("kind"),
            "from_version": before.get("version") if before else None,
            "to_version": row.get("version"),
            "spec_hash": row.get("spec_hash"),
        })
        return {"status": "OK", "school_id": school_id, "template": row}

    @router.delete("/templates/{kind}/active")
    def deactivate_template(kind: str, request: Request) -> dict[str, Any]:
        school_id, person_id = _require_templates(
            request, "DELETE /api/v1/plugin/templates/{kind}/active")
        try:
            row = templates.TemplateStore().deactivate(school_id, kind)
        except templates.TemplateError as exc:
            _audit(TEMPLATE_DEACTIVATE, "FAILED", school_id, person_id,
                   _failure_detail(kind, exc))
            raise _invalid(str(exc)) from exc
        _audit(TEMPLATE_DEACTIVATE, "OK", school_id, person_id, {
            "kind": row.get("kind"),
            "version": row.get("version"),
        })
        return {
            "status": "OK",
            "school_id": school_id,
            "kind": str(kind).upper(),
            "deactivated": row.get("version"),
            "active": None,
            "source": "shipped",
        }

    return router


__all__ = ["TemplateCreateRequest", "build_router"]
