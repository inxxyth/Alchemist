"""Phase 5 P5.6 lane B: Ask & Work, Investigation Canvas and Skills/Marketplace routes.

Route factory for the lead to mount in ``app/api.py``. Authentication and
tenancy come only from the server-injected ``request.state.auth_actor``.
Ask/Work use the offline deterministic path when ``MSOE_LLM_EXTERNAL`` is off
(or not explicitly enabled), and the configured external AI transport when it
is on. When the Gate router state is supplied, approval staging and work tasks
share the same in-memory services as the Gate, Work Queue and Today.
"""
from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any, Callable, Mapping, Optional, Sequence

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from agent_core.refusal import RefusalEnvelope, refuse
from agent_core.skill_commands import SkillCommandOutcome, SkillCommandService
from agent_core.work_queue import WorkItemStatus, WorkQueueError, WorkQueueService
from agent_core.workspace import (
    Thread,
    ThreadMode,
    WorkspaceError,
    WorkspaceService,
)
from alan_platform.pii import scrub_text
from alan_platform.settings import (
    ENTERPRISE_INVESTIGATION_CANVAS_V1,
    ENTERPRISE_SKILLS_V1,
)
from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
)
from app.proactive_runtime import workspace_dataset_for
from app.auth_middleware import current_actor
from app.config import Settings
from app.errors import ApiError, refusal_payload
from app.repositories import RepositoryError
from domain_engines.investigation.artifact import verify_artifact
from domain_engines.investigation.artifacts import (
    ArtifactBranding,
    ArtifactError,
    ArtifactProvenance,
    ArtifactSection,
    ArtifactSpec,
    export_artifact,
)
from domain_engines.investigation.ai_planner import investigate_with_ai
from domain_engines.investigation.ask_agent import ask_with_ai
from domain_engines.investigation.planner import (
    build_catalog,
    school_sections,
    validate_overrides,
)
from domain_engines.investigation.work_agent import work_with_ai
from domain_engines.investigation.v1 import (
    InvestigationQuery,
    InvestigationRecord,
    InvestigationRepository,
    InvestigationServiceV1,
    InvestigationV1Error,
    StigmatisingLabelError,
)
from domain_engines.skills.engine import (
    SkillEngine,
    SkillGuardrailError,
    SkillPackage,
    SkillPromotionError,
    SkillRecord,
    SkillRegistry,
    validate_skill_package,
)
from domain_engines.skills.marketplace import (
    MarketplaceError,
    MarketplacePack,
    MarketplaceService,
    MarketplaceSigner,
)
from domain_engines.skills.p0 import P0_SKILLS
from gate.audit import AuditLog

OFFLINE_ENV: Mapping[str, str] = {"MSOE_LLM_EXTERNAL": "off"}
_TRUTHY = frozenset({"on", "1", "true", "yes"})


def _external_ai_enabled(settings: Settings, environ: Optional[Mapping[str, str]] = None) -> bool:
    source = os.environ if environ is None else environ
    raw = str(source.get("MSOE_LLM_EXTERNAL", "")).strip().lower()
    return raw in _TRUTHY and not settings.llm_external_off


def _llm_env(settings: Settings) -> Mapping[str, str]:
    """Build the model runtime env; default to offline unless explicitly on."""
    if not _external_ai_enabled(settings):
        return OFFLINE_ENV
    env = dict(os.environ)
    env["MSOE_LLM_EXTERNAL"] = "on"
    return env


def _classroom_courses_for_work(env: Mapping[str, str]) -> Mapping[str, Any]:
    from connectors.classroom.google_classroom import build_google_classroom_adapter
    from connectors.sdk.adapter import ConnectorError

    try:
        adapter = build_google_classroom_adapter(env=env, timeout=8.0, max_retries=0)
        rows = adapter.read(entity="courses", limit=50)
    except ConnectorError:
        return {
            "status": "unavailable",
            "courses": [],
            "error": "Connected Google Classroom courses could not be listed right now.",
        }
    courses = [
        {
            "course_id": str(row.get("id") or ""),
            "name": str(row.get("name") or "")[:160],
            "state": str(row.get("state") or ""),
        }
        for row in rows
        if str(row.get("id") or "").strip()
    ]
    return {"status": "ok", "courses": courses}

_DEFAULT_EVAL_CASES: tuple[dict[str, str], ...] = (
    {"case_id": "tools_read_propose", "check": "only_read_propose_tools"},
    {"case_id": "gate_required", "check": "requires_gate_approval"},
    {"case_id": "citations_required", "check": "output_has_citations"},
    {"case_id": "safe_content", "check": "no_secrets_pii"},
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) and value else "req_unavailable"


def _scrub(value: str) -> str:
    return scrub_text(value).text


def _scrub_mapping(value: Any) -> Any:
    if isinstance(value, str):
        return _scrub(value)
    if isinstance(value, Mapping):
        return {str(k): _scrub_mapping(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_mapping(v) for v in value]
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _scrub(str(value))


def _refuse_plain(
    code: str,
    *,
    detail: str,
    missing: Sequence[str] = (),
    next_steps: Sequence[str] = (),
) -> RefusalEnvelope:
    return refuse(
        code,
        detail=detail,
        missing=missing,
        next_steps=next_steps,
    )


def _refusal_response(
    envelope: RefusalEnvelope, request: Request, *, status_code: int = 422
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=refusal_payload(envelope, _request_id(request)),
    )


def _skill_command_payload(outcome: SkillCommandOutcome) -> dict[str, Any]:
    view = outcome.to_view()
    view["invoked"] = outcome.kind == "skill_invoked"
    return view


def _investigate_skill_command_response(
    outcome: SkillCommandOutcome, question: str
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "question": question,
        "interpretation": "",
        "steps": [],
        "results": [],
        "needs": [],
        "options": {},
        "follow_ups": list(outcome.next_steps),
        "planner": {
            "provider": "skill_commands",
            "model": "slash-command",
            "used_model": "slash-command",
            "tool_calls": 0,
            "steps": 0,
        },
        "skill_command": _skill_command_payload(outcome),
    }
    if outcome.refusal is not None:
        return {
            **base,
            "status": "refusal",
            "message": outcome.refusal.message,
            "refusal": outcome.refusal.to_dict(),
        }
    return {
        **base,
        "status": "mixed" if outcome.kind == "skill_invoked" else "artifact",
        "message": outcome.message,
        "refusal": None,
    }


# ---------------------------------------------------------------------------
# Skill package / marketplace pack payload round-trip helpers
# ---------------------------------------------------------------------------

def skill_package_to_payload(package: SkillPackage) -> dict[str, Any]:
    """Full lossless JSON payload for a SkillPackage (used by pack import/tests)."""
    return {
        "skill_id": package.skill_id,
        "name": package.name,
        "description": package.description,
        "version": package.version,
        "owner_actor_id": package.owner_actor_id,
        "group_id": package.group_id,
        "school_id": package.school_id,
        "scope_level": package.scope_level,
        "scope_role_ids": list(package.scope_role_ids),
        "owner_scopes": list(package.owner_scopes),
        "category": package.category,
        "triggers": list(package.triggers),
        "required_permissions": list(package.required_permissions),
        "data_requirements": list(package.data_requirements),
        "tool_steps": [dict(s) for s in package.tool_steps],
        "approval_policy": dict(package.approval_policy),
        "autonomy_ceiling": package.autonomy_ceiling,
        "output_schema": dict(package.output_schema),
        "slas": dict(package.slas),
        "eval_cases": [dict(c) for c in package.eval_cases],
        "provenance": dict(package.provenance),
        "queries": list(package.queries),
        "checks": list(package.checks),
        "templates": list(package.templates),
        "references": list(package.references),
        "skill_md": package.skill_md,
        "files": dict(package.files),
        "protected_core": package.protected_core,
        "two_key_promotion": package.two_key_promotion,
        "tools_sandboxed": package.tools_sandboxed,
        "activated": package.activated,
        "scheduled": package.scheduled,
        "created_at": package.created_at,
        "status": package.status,
    }


def _as_tuple(value: Any, name: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or value is None:
        raise ValueError(f"{name} must be a list")
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list")
    return tuple(value)


def _as_tuple_map(value: Any, name: str) -> tuple[Mapping[str, Any], ...]:
    items = _as_tuple(value, name)
    if not all(isinstance(item, Mapping) for item in items):
        raise ValueError(f"{name} entries must be objects")
    return tuple(dict(item) for item in items)


def _as_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return dict(value)


def skill_package_from_payload(data: Mapping[str, Any]) -> SkillPackage:
    """Reconstruct a SkillPackage from ``skill_package_to_payload`` output."""
    if not isinstance(data, Mapping):
        raise ValueError("skill payload must be an object")
    return SkillPackage(
        skill_id=str(data["skill_id"]),
        name=str(data["name"]),
        description=str(data.get("description", "")),
        version=str(data["version"]),
        owner_actor_id=str(data["owner_actor_id"]),
        group_id=str(data["group_id"]),
        school_id=str(data["school_id"]),
        scope_level=str(data.get("scope_level", "role")),
        scope_role_ids=tuple(str(v) for v in _as_tuple(data.get("scope_role_ids", []), "scope_role_ids")),
        owner_scopes=tuple(str(v) for v in _as_tuple(data.get("owner_scopes", []), "owner_scopes")),
        category=str(data.get("category", "general")),
        triggers=tuple(str(v) for v in _as_tuple(data.get("triggers", []), "triggers")),
        required_permissions=tuple(str(v) for v in _as_tuple(data.get("required_permissions", []), "required_permissions")),
        data_requirements=tuple(str(v) for v in _as_tuple(data.get("data_requirements", []), "data_requirements")),
        tool_steps=_as_tuple_map(data.get("tool_steps", []), "tool_steps"),
        approval_policy=_as_mapping(data.get("approval_policy", {}), "approval_policy"),
        autonomy_ceiling=str(data.get("autonomy_ceiling", "L1")),
        output_schema=_as_mapping(data.get("output_schema", {}), "output_schema"),
        slas=_as_mapping(data.get("slas", {}), "slas"),
        eval_cases=_as_tuple_map(data.get("eval_cases", []), "eval_cases"),
        provenance=_as_mapping(data.get("provenance", {}), "provenance"),
        queries=tuple(str(v) for v in _as_tuple(data.get("queries", []), "queries")),
        checks=tuple(str(v) for v in _as_tuple(data.get("checks", []), "checks")),
        templates=tuple(str(v) for v in _as_tuple(data.get("templates", []), "templates")),
        references=tuple(str(v) for v in _as_tuple(data.get("references", []), "references")),
        skill_md=str(data.get("skill_md", "")),
        files={str(k): str(v) for k, v in _as_mapping(data.get("files", {}), "files").items()},
        protected_core=bool(data.get("protected_core", False)),
        two_key_promotion=bool(data.get("two_key_promotion", False)),
        tools_sandboxed=bool(data.get("tools_sandboxed", False)),
        activated=bool(data.get("activated", False)),
        scheduled=bool(data.get("scheduled", False)),
        created_at=str(data.get("created_at", "")),
        status=str(data.get("status", "draft")),
    )


def marketplace_pack_to_payload(pack: MarketplacePack) -> dict[str, Any]:
    """Full lossless JSON payload for a signed MarketplacePack."""
    return {
        "pack_id": pack.pack_id,
        "version": pack.version,
        "title": pack.title,
        "scope": pack.scope,
        "publisher_actor_id": pack.publisher_actor_id,
        "publisher_group_id": pack.publisher_group_id,
        "publisher_school_id": pack.publisher_school_id,
        "skills": [skill_package_to_payload(skill) for skill in pack.skills],
        "provenance": dict(pack.provenance),
        "digest": pack.digest,
        "signature": pack.signature,
        "key_id": pack.key_id,
    }


def marketplace_pack_from_payload(data: Mapping[str, Any]) -> MarketplacePack:
    if not isinstance(data, Mapping):
        raise ValueError("pack payload must be an object")
    raw_skills = _as_tuple(data.get("skills", []), "skills")
    if not raw_skills:
        raise ValueError("pack must contain at least one skill")
    skills = tuple(skill_package_from_payload(item) for item in raw_skills)
    return MarketplacePack(
        pack_id=str(data["pack_id"]),
        version=str(data["version"]),
        title=str(data["title"]),
        scope=str(data.get("scope", "school")),
        publisher_actor_id=str(data["publisher_actor_id"]),
        publisher_group_id=str(data["publisher_group_id"]),
        publisher_school_id=str(data["publisher_school_id"]),
        skills=skills,
        provenance=_as_mapping(data.get("provenance", {}), "provenance"),
        digest=str(data["digest"]),
        signature=str(data["signature"]),
        key_id=str(data["key_id"]),
    )


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class ThreadCreateRequest(BaseModel):
    mode: str = "chat_research"
    title: str = ""
    project_id: Optional[str] = None
    space: dict[str, Any] = Field(default_factory=dict)


class MessageCreateRequest(BaseModel):
    content: str
    stage_work: bool = False
    clarifications: dict[str, Any] = Field(default_factory=dict)


class WorkTaskCreateRequest(BaseModel):
    title: str
    source: str = "workspace"
    owner_id: Optional[str] = None
    due_at: Optional[str] = None
    evidence_refs: list[str] = Field(default_factory=list)
    note: str = ""
    thread_id: Optional[str] = None


class HandoffRequest(BaseModel):
    to_owner_id: str
    reason: str


class InvestigationCreateRequest(BaseModel):
    topic: str
    scope: dict[str, Any] = Field(default_factory=dict)
    pattern: str = "root_cause_case_file"
    comparator: str = ""
    follow_up_days: int = 14
    trigger_source: str = "human_question"
    grade: Optional[str] = None
    subject: Optional[str] = None
    section_id: Optional[str] = None
    student_id: Optional[str] = None
    subgroup: Optional[str] = None


class InvestigationAiRunRequest(BaseModel):
    question: str
    overrides: dict[str, Any] = Field(default_factory=dict)


class SubscribeRequest(BaseModel):
    follow_up_days: Optional[int] = None


class SkillDraftRequest(BaseModel):
    skill_id: Optional[str] = None
    thread_id: Optional[str] = None
    name: str
    description: str = ""
    version: Optional[str] = None
    category: str = "general"
    scope_level: str = "role"
    triggers: list[str] = Field(default_factory=lambda: ["manual"])
    requested_permissions: list[str] = Field(default_factory=list)
    steps: Optional[list[dict[str, Any]]] = None
    eval_cases: Optional[list[dict[str, Any]]] = None
    queries: list[str] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    templates: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    skill_md: str = ""
    autonomy_ceiling: str = "L1"
    two_key_promotion: bool = False


class SkillPromoteRequest(BaseModel):
    target_status: str
    note: str = ""
    second_approver_actor_id: Optional[str] = None


class SkillRollbackRequest(BaseModel):
    note: str = ""


class PackImportRequest(BaseModel):
    pack: dict[str, Any]
    certify: bool = False
    install: bool = False




def _safe_api_error(exc: Exception, *, default_code: str, default_message: str, status_code: int = 400) -> ApiError:
    message = str(exc).strip()
    if not message or message.upper() == getattr(exc, "code", ""):
        message = default_message
    return ApiError(default_code, message, status_code=status_code)


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------

def build_workspace_router(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
    marketplace_signer: MarketplaceSigner | None = None,
    gate_state: Any = None,
    ask_handler: Callable[..., Any] = ask_with_ai,
    erp_only: bool = False,
) -> APIRouter:
    """Build the P5.6 Ask/Work, Investigation and Skills/Marketplace router."""
    router = APIRouter(tags=["workspace"])
    now_fn: Callable[[], datetime] = clock if clock is not None else _utcnow

    def _now() -> datetime:
        ts = now_fn()
        if ts.tzinfo is None:
            raise ApiError(
                "CONFIG_ERROR",
                "The workspace clock is not configured correctly. Contact support with the request ID.",
                status_code=500,
            )
        return ts

    shared_audit = getattr(gate_state, "audit", None) if gate_state is not None else None
    audit = shared_audit if isinstance(shared_audit, AuditLog) else AuditLog(clock=_now)
    approvals = getattr(gate_state, "approvals", None) if gate_state is not None else None
    shared_work_queue = (
        getattr(gate_state, "work_queue", None) if gate_state is not None else None
    )
    thread_store = None
    if (
        os.environ.get("MSOE_DURABLE_THREADS", "").strip().lower() in ("on", "1", "true", "yes")
        and getattr(settings, "database_url", None)
    ):
        from app.durable_threads import PgThreadStore

        thread_store = PgThreadStore(str(settings.database_url))
    workspace = WorkspaceService(
        approvals=approvals, audit=audit, clock=_now, store=thread_store
    )
    work_queue = (
        shared_work_queue
        if isinstance(shared_work_queue, WorkQueueService)
        else WorkQueueService(audit=audit, approvals=approvals, clock=_now)
    )
    shared_artifacts = (
        getattr(gate_state, "artifacts", None) if gate_state is not None else None
    )
    investigation_repo = (
        shared_artifacts
        if isinstance(shared_artifacts, InvestigationRepository)
        else InvestigationRepository(audit=audit, clock=_now)
    )
    investigation_service = InvestigationServiceV1(
        audit=audit, repository=investigation_repo, clock=_now
    )
    skill_registry = SkillRegistry(audit=audit, clock=_now)
    skill_engine = SkillEngine(registry=skill_registry, audit=audit, clock=_now)
    skill_commands = SkillCommandService(
        registry=skill_registry, engine=skill_engine, audit=audit, clock=_now
    )
    skill_store = None
    if getattr(settings, "database_url", None):
        from app.durable_skills import PgSkillStore

        skill_store = PgSkillStore(str(settings.database_url), clock=_now)
    _marketplace_services: dict[int, MarketplaceService] = {}
    _marketplace_signers: dict[int, MarketplaceSigner] = {}

    def _marketplace_for(request: Request) -> MarketplaceService:
        app_signer = getattr(request.app.state, "marketplace_signer", None)
        signer = app_signer if isinstance(app_signer, MarketplaceSigner) else marketplace_signer
        if not isinstance(signer, MarketplaceSigner):
            raise ApiError(
                "MARKETPLACE_VERIFICATION_UNAVAILABLE",
                "The marketplace cannot verify pack signatures in this deployment because no signing trust is configured. "
                "Ask an administrator to configure the marketplace signer and try again.",
                status_code=503,
            )
        key = id(signer)
        service = _marketplace_services.get(key)
        if service is None:
            service = MarketplaceService(audit=audit, signer=signer, clock=_now)
            _marketplace_services[key] = service
            _marketplace_signers[key] = signer
        return service

    _skill_state_lock = threading.Lock()
    _draft_counter = 0
    _thread_spaces: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Shared guards / mapping helpers
    # ------------------------------------------------------------------
    def _actor(request: Request) -> ActorContext:
        actor = current_actor(request)
        if actor is None:
            raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
        return actor

    def _require_flag(name: str, message: str) -> None:
        try:
            enabled = settings.feature_enabled(name)
        except KeyError:
            enabled = False
        if not enabled:
            raise ApiError("FEATURE_DISABLED", message, status_code=403)

    def _require_investigation_flag() -> None:
        _require_flag(
            ENTERPRISE_INVESTIGATION_CANVAS_V1,
            "The investigation canvas is not enabled for this school yet. "
            "An administrator can turn on the investigation canvas feature flag to use it.",
        )

    def _skills_enabled() -> bool:
        try:
            return bool(settings.feature_enabled(ENTERPRISE_SKILLS_V1))
        except KeyError:
            return False

    def _policy_mcp_configured() -> bool:
        return bool(
            str(os.environ.get("MSOE_POLICY_MCP_URL", "")).strip()
            and str(os.environ.get("MSOE_POLICY_MCP_TOKEN", "")).strip()
        )

    def _investigation_capabilities(
        *,
        supported: bool,
        grades: Sequence[str],
        subjects_by_grade: Mapping[str, Sequence[str]],
        policy_available: bool,
    ) -> list[dict[str, Any]]:
        has_assessments = any(bool(items) for items in subjects_by_grade.values())
        return [
            {
                "id": "attendance",
                "label": "Attendance investigations",
                "description": (
                    "Why attendance changed in a grade or section, with trend, "
                    "driver breakdown, data-quality checks and clinic context."
                ),
                "mode": "investigation",
                "available": supported and bool(grades),
            },
            {
                "id": "assessment",
                "label": "Assessment investigations",
                "description": (
                    "Why assessment scores changed for a subject, comparing published "
                    "assessments and control subjects with evidence and caveats."
                ),
                "mode": "investigation",
                "available": supported and bool(grades) and has_assessments,
            },
            {
                "id": "school_records",
                "label": "School records",
                "description": (
                    "Verified counts, totals and breakdowns across roster, attendance, "
                    "assessment, finance, staff, clinic, consent and school overview."
                ),
                "mode": "records",
                "domains": [
                    "overview",
                    "roster",
                    "attendance",
                    "assessment",
                    "finance",
                    "staff",
                    "clinic",
                    "compliance",
                ],
                "available": supported,
            },
            {
                "id": "policy",
                "label": "Policy and regulation lookup",
                "description": (
                    "Look up official UAE education policy and regulation text with "
                    "source, revision, effective date and clause citation."
                ),
                "mode": "policy",
                "available": supported and policy_available,
            },
        ]

    def _require_skills_flag() -> None:
        _require_flag(
            ENTERPRISE_SKILLS_V1,
            "Skills, Studio and the marketplace are not enabled for this school yet. "
            "An administrator can turn on the skills feature flag to use them.",
        )

    def _workspace_error(exc: WorkspaceError) -> ApiError:
        code = exc.code
        if code == "NOT_FOUND":
            return ApiError(
                "NOT_FOUND",
                "The requested conversation was not found in this school.",
                status_code=404,
            )
        if code == "ACL_DENIED":
            return ApiError(
                "FORBIDDEN",
                "That conversation belongs to another person.",
                status_code=403,
            )
        if code == "AUTHORIZATION_DENIED":
            return ApiError(
                "FORBIDDEN",
                "Your role does not allow opening a conversation here.",
                status_code=403,
            )
        if code == "WRITE_TOOL_FORBIDDEN":
            return ApiError(
                "INVALID_REQUEST",
                "Only read or propose tool steps may be recorded in a conversation.",
                status_code=400,
            )
        return _safe_api_error(
            exc,
            default_code="INVALID_REQUEST",
            default_message="The conversation request could not be processed as sent.",
            status_code=400,
        )

    def _work_error(exc: WorkQueueError) -> ApiError:
        if exc.code == "NOT_FOUND":
            return ApiError(
                "NOT_FOUND",
                "The requested work task was not found in this school.",
                status_code=404,
            )
        if exc.code == "INVALID_STATE":
            return ApiError(
                "CONFLICT",
                str(exc) or "That work task cannot be changed in its current state.",
                status_code=409,
            )
        return _safe_api_error(
            exc,
            default_code="INVALID_REQUEST",
            default_message="The work task request could not be processed as sent.",
            status_code=400,
        )

    def _skill_error(exc: Exception) -> ApiError:
        if isinstance(exc, KeyError):
            return ApiError(
                "NOT_FOUND",
                "The requested skill was not found in this school.",
                status_code=404,
            )
        # SkillPromotionError and SkillGuardrailError subclass PermissionError,
        # so guardrail mapping must come before the generic forbidden mapping.
        if isinstance(exc, SkillPromotionError):
            return ApiError(
                "SKILL_NOT_READY",
                str(exc) or "That skill cannot move to the requested status.",
                status_code=409,
            )
        if isinstance(exc, SkillGuardrailError):
            return ApiError(
                "SKILL_GUARDRAIL",
                str(exc) or "That skill change is blocked by a guardrail.",
                status_code=409,
            )
        if isinstance(exc, PermissionError):
            return ApiError(
                "FORBIDDEN",
                "Your role does not allow that skill action.",
                status_code=403,
            )
        return ApiError(
            "INVALID_REQUEST",
            "The skill request could not be processed as sent.",
            status_code=400,
        )

    def _market_error(exc: MarketplaceError) -> ApiError:
        code = exc.code
        message = str(exc).strip()
        if not message:
            message = "The marketplace request could not be completed."
        mapping = {
            "NOT_FOUND": (404, "That pack is not available in this school."),
            "SIGNATURE_INVALID": (400, "The pack signature could not be verified, so it was not imported."),
            "INVALID_PACK": (400, "The pack payload is not valid and was not imported."),
            "INVALID_INPUT": (400, message),
            "VERSION_CONFLICT": (409, "That pack version conflicts with one already imported."),
            "NOT_CERTIFIED": (409, "That pack must pass scanning and be certified before it can be installed."),
            "SCAN_FAILED": (409, "That pack still has unresolved scan findings."),
            "SCAN_REQUIRED": (409, "That pack must be scanned before it can be certified."),
            "PROTECTED_CORE": (409, "Protected core skills cannot be replaced by marketplace packs."),
            "AUTHORIZATION_DENIED": (403, "Your role does not allow that marketplace action."),
            "ALREADY_INSTALLED": (409, "That pack version is already installed in this school."),
            "INSTALL_FAILED": (400, message),
        }
        if code in mapping:
            status, plain = mapping[code]
            return ApiError(code, plain, status_code=status)
        return ApiError("MARKETPLACE_ERROR", message, status_code=400)

    def _dataset_for(request: Request, actor: ActorContext) -> Any:
        # Production route code never fabricates or generates fixture data:
        # the host must inject the tenant's records on app.state.workspace_dataset.
        return workspace_dataset_for(request.app, actor)

    def _dataset_supports(dataset: Any, actor: ActorContext) -> bool:
        if dataset is None:
            return False
        try:
            return (
                getattr(dataset, "group_id", None) == actor.group_id
                and actor.school_id in dataset.school_ids()
            )
        except Exception:
            return False

    def _thread_payload(thread: Thread) -> dict[str, Any]:
        payload = thread.to_dict()
        payload["space"] = dict(_thread_spaces.get(thread.thread_id, {}))
        return payload

    def _thread_view(actor: ActorContext, thread_id: str) -> Thread:
        try:
            return workspace.get_thread(actor, thread_id)
        except WorkspaceError as exc:
            raise _workspace_error(exc) from None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That conversation belongs to a different school or group than your session.",
                status_code=403,
            ) from None

    def _skill_store_error() -> ApiError:
        return ApiError(
            "SERVICE_UNAVAILABLE",
            "The school skills library could not be reached. Try again in a moment.",
            status_code=503,
        )

    def _changed_skill_ids(
        before_state: Mapping[str, Any], after_state: Mapping[str, Any]
    ) -> list[str]:
        changed: set[str] = set()
        before_records = {
            str(record["package"]["skill_id"]): record
            for record in before_state.get("records", ())
        }
        after_records = {
            str(record["package"]["skill_id"]): record
            for record in after_state.get("records", ())
        }
        for skill_id in set(before_records) | set(after_records):
            if before_records.get(skill_id) != after_records.get(skill_id):
                changed.add(skill_id)
        before_usage = before_state.get("usage") or {}
        after_usage = after_state.get("usage") or {}
        for skill_id in set(before_usage) | set(after_usage):
            if before_usage.get(skill_id) != after_usage.get(skill_id):
                changed.add(skill_id)
        for field in ("pins", "locks"):
            before_set = set(before_state.get(field) or ())
            after_set = set(after_state.get(field) or ())
            changed.update(before_set ^ after_set)
        return sorted(skill_id for skill_id in changed if skill_id in after_records)

    def _seed_missing_skills(actor: ActorContext) -> None:
        if actor.actor_type not in ("staff", "service"):
            return
        existing = {record.package.skill_id for record in skill_registry.list(actor)}
        for package in P0_SKILLS:
            if package.skill_id in existing:
                continue
            adapted = replace(
                package,
                owner_actor_id=actor.actor_id,
                group_id=actor.group_id,
                school_id=actor.school_id,
                scope_role_ids=tuple(dict.fromkeys(package.scope_role_ids + actor.role_ids)),
            )
            skill_registry.register(actor, adapted, now=_now())

    @contextmanager
    def _skill_session(actor: ActorContext):
        with _skill_state_lock:
            if skill_store is None:
                _seed_missing_skills(actor)
                yield
                return
            before = None
            committed = False
            try:
                with skill_store.transaction(actor) as conn:
                    skill_store.hydrate(actor, skill_registry, connection=conn)
                    before = skill_registry.export_state(actor)
                    _seed_missing_skills(actor)
                    yield
                    skill_store.save_skills(
                        actor, skill_registry,
                        _changed_skill_ids(before, skill_registry.export_state(actor)),
                        connection=conn,
                    )
                committed = True
            except RepositoryError:
                raise _skill_store_error() from None
            finally:
                if not committed and before is not None:
                    skill_registry.import_state(actor, before, replace=True)

    def _with_skills(endpoint: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(endpoint)
        def handle(**kwargs: Any) -> Any:
            actor = _actor(kwargs["request"])
            _require_skills_flag()
            with _skill_session(actor):
                return endpoint(**kwargs)
        return handle

    # ------------------------------------------------------------------
    # Ask & Work: threads and SSE
    # ------------------------------------------------------------------
    @router.get("/api/enterprise/v1/threads")
    def list_threads(
        request: Request,
        mode: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        actor = _actor(request)
        mode_value: Optional[str] = None
        if mode is not None:
            normalized = mode.strip().lower()
            if normalized in ("chat", "research", "chat_research"):
                mode_value = ThreadMode.CHAT_RESEARCH.value
            elif normalized == "work":
                mode_value = ThreadMode.WORK.value
            else:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The conversation mode must be chat_research or work.",
                    status_code=400,
                )
        try:
            threads = workspace.list_threads(actor, mode=mode_value)
        except WorkspaceError as exc:
            raise _workspace_error(exc) from None
        return {
            "threads": [_thread_payload(thread) for thread in threads],
            "count": len(threads),
        }

    @router.post("/api/enterprise/v1/threads")
    def create_thread(payload: ThreadCreateRequest, request: Request) -> JSONResponse:
        actor = _actor(request)
        raw_mode = (payload.mode or "").strip().lower()
        if raw_mode in ("chat", "research", "chat_research"):
            mode = ThreadMode.CHAT_RESEARCH
        elif raw_mode == "work":
            mode = ThreadMode.WORK
        else:
            raise ApiError(
                "INVALID_REQUEST",
                "Choose either a chat/research conversation or a work conversation.",
                status_code=400,
            )
        title = _scrub((payload.title or "").strip())
        if not title:
            title = (
                "New work thread" if mode is ThreadMode.WORK else "New research thread"
            )
        project_id = _scrub(payload.project_id.strip()) if payload.project_id else None
        if project_id == "":
            project_id = None
        space = _scrub_mapping(payload.space or {})
        if not isinstance(space, dict):
            space = {}
        try:
            thread = workspace.start_thread(
                actor,
                mode=mode,
                title=title,
                project_id=project_id,
                now=_now(),
            )
        except WorkspaceError as exc:
            raise _workspace_error(exc) from None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That conversation belongs to a different school or group than your session.",
                status_code=403,
            ) from None
        _thread_spaces[thread.thread_id] = space
        response = _thread_payload(thread)
        response["status"] = "ok"
        return JSONResponse(status_code=201, content=response)

    @router.get("/api/enterprise/v1/threads/{thread_id}")
    def get_thread(thread_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        thread = _thread_view(actor, thread_id)
        return _thread_payload(thread)

    @router.post("/api/enterprise/v1/threads/{thread_id}/messages")
    def append_thread_message(
        thread_id: str, payload: MessageCreateRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        thread = _thread_view(actor, thread_id)
        content = _scrub((payload.content or "").strip())
        if not content:
            raise ApiError(
                "INVALID_REQUEST",
                "Enter a message before sending.",
                status_code=400,
            )
        if len(content) > 8000:
            raise ApiError(
                "INVALID_REQUEST",
                "That message is longer than this workspace allows. Shorten it and try again.",
                status_code=400,
            )
        ts = _now()
        history = [
            {"role": message.role, "content": message.content}
            for message in thread.messages
            if message.role in ("user", "assistant")
        ]
        try:
            thread = workspace.append_message(
                actor,
                thread_id,
                role="user",
                content=content,
                now=ts,
            )
        except WorkspaceError as exc:
            raise _workspace_error(exc) from None

        staged_item = None
        refusal_envelope: Optional[RefusalEnvelope] = None
        assistant_text = ""
        follow_ups: list[str] = []
        slash_outcome = None
        answer_approval_ids: list[str] = []
        answer_evidence_ids: list[str] = []
        answer_trace: list[dict[str, Any]] = []
        planner_meta: dict[str, Any] = {}

        try:
            skills_enabled = settings.feature_enabled(ENTERPRISE_SKILLS_V1)
        except KeyError:
            skills_enabled = False
        if content.startswith("/") and skills_enabled:
            with _skill_session(actor):
                slash_outcome = skill_commands.handle(
                    actor,
                    content,
                    mode="work" if thread.mode is ThreadMode.WORK else "ask",
                    verified_thread=thread,
                    now=ts,
                )

        if slash_outcome is not None and slash_outcome.handled:
            if slash_outcome.kind == "refused" and slash_outcome.refusal is not None:
                refusal_envelope = slash_outcome.refusal
                assistant_text = refusal_envelope.message
            else:
                assistant_text = slash_outcome.message or ""
            follow_ups = list(slash_outcome.next_steps)
        elif thread.mode is ThreadMode.WORK and payload.stage_work:
            try:
                staged_item = work_queue.create(
                    actor,
                    title=content[:200],
                    source=f"work_thread:{thread.thread_id}",
                    evidence_refs=(),
                    note="Internal follow-up task staged from a Work thread. Nothing was sent externally.",
                    now=ts,
                )
            except WorkQueueError as exc:
                raise _work_error(exc) from None
            except PrivilegeViolation:
                raise ApiError(
                    "FORBIDDEN",
                    "Your role does not allow staging internal work tasks.",
                    status_code=403,
                ) from None
            assistant_text = (
                "I staged an internal follow-up task for your team; no external message "
                "or record was sent. It still needs a named human to pick it up and approve "
                "any external action separately."
            )
            follow_ups = ["Review the task in the work queue"]
        else:
            dataset = _dataset_for(request, actor)
            if not _dataset_supports(dataset, actor):
                refusal_envelope = _refuse_plain(
                    "NO_EVIDENCE",
                    detail=(
                        "I don't have connected school records for this session yet, "
                        "so I can't research or prepare work from data."
                    ),
                    missing=["a connected school dataset for this school"],
                    next_steps=[
                        "Connect the school's data source and try again",
                        "You can still review the conversation and stage an internal task in Work mode",
                    ],
                )
            elif thread.mode is ThreadMode.WORK:
                if _external_ai_enabled(settings) and approvals is None:
                    refusal_envelope = _refuse_plain(
                        "PLANNER_UNAVAILABLE",
                        detail=(
                            "Work mode cannot stage approvals right now because the approval "
                            "gate is not connected to this workspace."
                        ),
                        next_steps=["Reconnect the workspace to the approval gate and try again"],
                    )
                    answer = None
                else:
                    try:
                        answer = work_with_ai(
                            dataset,
                            actor,
                            content,
                            now=ts,
                            approvals=approvals,
                            history=history,
                            env=_llm_env(settings),
                            erp_only=erp_only,
                            classroom_courses=None if erp_only else (
                                lambda: _classroom_courses_for_work(_llm_env(settings))
                            ),
                        )
                    except TenantViolation:
                        answer = None
                        refusal_envelope = _refuse_plain(
                            "TENANT_DENIED",
                            detail="I can't access school records for a different school or group.",
                            next_steps=["Sign in to the school that owns those records"],
                        )
                if answer is not None:
                    assistant_text = answer.message or answer.refusal.message if answer.refusal else answer.message
                    refusal_envelope = answer.refusal
                    follow_ups = list(answer.follow_ups or answer.suggestions[:3])
                    planner_meta = dict(getattr(answer, "planner", {}) or {})
                    for item in getattr(answer, "results", ()) or ():
                        artifact = getattr(item, "artifact", None)
                        if artifact is not None:
                            for evidence in getattr(artifact, "evidence_ledger", ()) or ():
                                evidence_id = getattr(evidence, "evidence_id", None)
                                if evidence_id and evidence_id not in answer_evidence_ids:
                                    answer_evidence_ids.append(str(evidence_id))
                        topic = getattr(item, "topic", None) or getattr(item, "kind", "") or "records"
                        answer_trace.append(
                            {
                                "tool_name": "run_investigation",
                                "kind": "read",
                                "status": "completed",
                                "detail": f"{topic} evidence gathered",
                            }
                        )
                    traced = {entry["tool_name"] for entry in answer_trace}
                    for tool_name in planner_meta.get("tool_names", ()) or ():
                        if tool_name in traced:
                            continue
                        if tool_name == "query_school_records":
                            answer_trace.append(
                                {
                                    "tool_name": "query_school_records",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "verified school-record aggregate computed",
                                }
                            )
                        elif tool_name in (
                            "list_available_data",
                            "list_connected_systems",
                            "list_classroom_courses",
                        ):
                            answer_trace.append(
                                {
                                    "tool_name": tool_name,
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "connected catalog inspected",
                                }
                            )
                        elif tool_name == "lookup_policy":
                            answer_trace.append(
                                {
                                    "tool_name": "lookup_policy",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "live official policy source retrieved/refused",
                                }
                            )
                        elif tool_name == "run_investigation":
                            answer_trace.append(
                                {
                                    "tool_name": "run_investigation",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "grounded investigation completed or refused",
                                }
                            )
                    for action in getattr(answer, "actions", ()) or ():
                        approval_id = action.get("approval_id")
                        if approval_id and str(approval_id) not in answer_approval_ids:
                            answer_approval_ids.append(str(approval_id))
                        label = action.get("label") or action.get("action_type") or "Draft action"
                        answer_trace.append(
                            {
                                "tool_name": "stage_work_action",
                                "kind": "propose",
                                "status": "completed",
                                "detail": f"{label} staged for named-human approval",
                            }
                        )
            else:
                try:
                    answer = ask_handler(
                        dataset,
                        actor,
                        content,
                        now=ts,
                        history=history,
                        clarifications=payload.clarifications or {},
                        env=_llm_env(settings),
                        erp_only=erp_only,
                    )
                except TenantViolation:
                    answer = None
                    refusal_envelope = _refuse_plain(
                        "TENANT_DENIED",
                        detail="I can't access school records for a different school or group.",
                        next_steps=["Sign in to the school that owns those records"],
                    )
                if answer is not None:
                    assistant_text = answer.message or answer.refusal.message if answer.refusal else answer.message
                    refusal_envelope = answer.refusal
                    follow_ups = list(answer.follow_ups or ())
                    planner_meta = dict(getattr(answer, "planner", {}) or {})
                    for item in getattr(answer, "results", ()) or ():
                        artifact = getattr(item, "artifact", None)
                        if artifact is not None:
                            for evidence in getattr(artifact, "evidence_ledger", ()) or ():
                                evidence_id = getattr(evidence, "evidence_id", None)
                                if evidence_id and evidence_id not in answer_evidence_ids:
                                    answer_evidence_ids.append(str(evidence_id))
                        topic = getattr(item, "topic", None) or getattr(item, "kind", "") or "records"
                        answer_trace.append(
                            {
                                "tool_name": "run_investigation",
                                "kind": "read",
                                "status": "completed",
                                "detail": f"{topic} evidence gathered",
                            }
                        )
                    traced = {entry["tool_name"] for entry in answer_trace}
                    for tool_name in planner_meta.get("tool_names", ()) or ():
                        if tool_name in traced:
                            continue
                        if tool_name == "query_school_records":
                            answer_trace.append(
                                {
                                    "tool_name": "query_school_records",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "verified school-record aggregate computed",
                                }
                            )
                        elif tool_name in (
                            "list_available_data",
                            "list_connected_systems",
                            "list_classroom_courses",
                        ):
                            answer_trace.append(
                                {
                                    "tool_name": tool_name,
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "connected catalog inspected",
                                }
                            )
                        elif tool_name == "lookup_policy":
                            answer_trace.append(
                                {
                                    "tool_name": "lookup_policy",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "live official policy source retrieved/refused",
                                }
                            )
                        elif tool_name == "run_investigation":
                            answer_trace.append(
                                {
                                    "tool_name": "run_investigation",
                                    "kind": "read",
                                    "status": "completed",
                                    "detail": "grounded investigation completed or refused",
                                }
                            )

            if not assistant_text:
                assistant_text = (
                    refusal_envelope.message
                    if refusal_envelope is not None
                    else "I can't complete that request right now."
                )

        assistant_message_id = ""
        try:
            tool_trace: list[dict[str, Any]] = []
            if staged_item is not None:
                tool_trace.append(
                    {
                        "tool_name": "work_queue.propose",
                        "kind": "propose",
                        "status": "completed",
                        "detail": "internal task staged",
                    }
                )
            tool_trace.extend(answer_trace)
            thread = workspace.append_message(
                actor,
                thread_id,
                role="assistant",
                content=_scrub(assistant_text),
                evidence_ids=tuple(answer_evidence_ids),
                approval_ids=tuple(answer_approval_ids),
                tool_trace=tool_trace,
                follow_ups=tuple(_scrub(item) for item in follow_ups[:3]),
                now=ts,
            )
            assistant_message_id = thread.messages[-1].message_id
        except WorkspaceError as exc:
            raise _workspace_error(exc) from None

        response: dict[str, Any] = {
            "thread": _thread_payload(thread),
            "assistant_message_id": assistant_message_id,
            "status": "ok",
        }
        if refusal_envelope is not None:
            response["status"] = "refused"
            response["refusal"] = refusal_envelope.to_dict()
            response["message"] = refusal_envelope.message
        if staged_item is not None:
            response["staged_work"] = staged_item.to_dict()
        if answer_approval_ids:
            response["approval_ids"] = list(answer_approval_ids)
        if answer_evidence_ids:
            response["evidence_ids"] = list(answer_evidence_ids)
        if planner_meta:
            response["planner"] = dict(planner_meta)
        if slash_outcome is not None and slash_outcome.handled:
            response["slash_command"] = slash_outcome.to_view()
        return response

    def _thread_events(thread: Thread, request_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        seq = 0

        def add(event: str, data: dict[str, Any]) -> None:
            nonlocal seq
            seq += 1
            payload = dict(data)
            payload["request_id"] = request_id
            events.append({"id": seq, "event": event, "data": payload})

        add(
            "thread.created",
            {
                "thread_id": thread.thread_id,
                "mode": thread.mode.value,
                "title": thread.title,
                "project_id": thread.project_id,
                "space": dict(_thread_spaces.get(thread.thread_id, {})),
                "created_at": thread.created_at,
            },
        )
        for message in thread.messages:
            add("message", {"thread_id": thread.thread_id, **message.to_dict()})
        for output in thread.outputs:
            add("output", {"thread_id": thread.thread_id, **output.to_dict()})
        for source in thread.sources:
            add("source", {"thread_id": thread.thread_id, **source.to_dict()})
        return events

    @router.get("/api/enterprise/v1/threads/{thread_id}/events")
    def thread_events(thread_id: str, request: Request) -> Response:
        actor = _actor(request)
        thread = _thread_view(actor, thread_id)
        request_id = _request_id(request)
        last_header = request.headers.get("last-event-id")
        last_query = request.query_params.get("last_event_id")
        candidate = last_header if last_header is not None else last_query
        after = 0
        if candidate is not None and str(candidate).strip() != "":
            try:
                after = int(str(candidate).strip())
            except ValueError:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The event resume position is not valid. Use the numeric event id from the previous stream.",
                    status_code=400,
                ) from None
            if after < 0:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The event resume position is not valid. Use the numeric event id from the previous stream.",
                    status_code=400,
                )
        events = [event for event in _thread_events(thread, request_id) if event["id"] > after]

        def stream():
            for event in events:
                data = json.dumps(event["data"], sort_keys=True, default=str)
                yield f"id: {event['id']}\nevent: {event['event']}\ndata: {data}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Request-ID": request_id,
            },
        )

    # ------------------------------------------------------------------
    # Work queue tasks
    # ------------------------------------------------------------------
    @router.post("/api/enterprise/v1/work/tasks")
    def create_work_task(payload: WorkTaskCreateRequest, request: Request) -> JSONResponse:
        actor = _actor(request)
        title = _scrub((payload.title or "").strip())
        if not title:
            raise ApiError(
                "INVALID_REQUEST",
                "A work task needs a title.",
                status_code=400,
            )
        source = _scrub((payload.source or "workspace").strip()) or "workspace"
        if payload.thread_id:
            _thread_view(actor, payload.thread_id)
        due_at = None
        if payload.due_at:
            try:
                due_at = datetime.fromisoformat(payload.due_at)
            except ValueError:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The due date must be an ISO date and time.",
                    status_code=400,
                ) from None
            if due_at.tzinfo is None:
                raise ApiError(
                    "INVALID_REQUEST",
                    "The due date must include a timezone.",
                    status_code=400,
                )
        owner = _scrub(payload.owner_id.strip()) if payload.owner_id else None
        try:
            item = work_queue.create(
                actor,
                title=title,
                source=source,
                owner_id=owner,
                due_at=due_at,
                evidence_refs=tuple(_scrub(str(ref)) for ref in payload.evidence_refs if str(ref).strip()),
                requires_gate=False,
                note=_scrub((payload.note or "").strip()),
                now=_now(),
            )
        except WorkQueueError as exc:
            raise _work_error(exc) from None
        except PrivilegeViolation:
            raise ApiError(
                "FORBIDDEN",
                "Your role does not allow creating internal work tasks.",
                status_code=403,
            ) from None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That task belongs to a different school or group than your session.",
                status_code=403,
            ) from None
        return JSONResponse(status_code=201, content=item.to_dict())

    @router.get("/api/enterprise/v1/work/tasks")
    def list_work_tasks(
        request: Request,
        status: Optional[str] = Query(default=None),
        owner_id: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        actor = _actor(request)
        try:
            items = work_queue.list_items(actor, status=status, owner_id=owner_id)
        except WorkQueueError as exc:
            raise _work_error(exc) from None
        except PrivilegeViolation:
            raise ApiError(
                "FORBIDDEN",
                "The work queue is only available to staff workspace sessions.",
                status_code=403,
            ) from None
        return {"tasks": [item.to_dict() for item in items], "count": len(items)}

    @router.get("/api/enterprise/v1/work/tasks/{task_id}")
    def get_work_task(task_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            item = work_queue.get(actor, task_id, now=_now())
        except WorkQueueError as exc:
            raise _work_error(exc) from None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That work task belongs to a different school or group than your session.",
                status_code=403,
            ) from None
        except PrivilegeViolation:
            raise ApiError(
                "FORBIDDEN",
                "The work queue is only available to staff workspace sessions.",
                status_code=403,
            ) from None
        return item.to_dict()

    @router.post("/api/enterprise/v1/work/tasks/{task_id}/handoff")
    def handoff_work_task(
        task_id: str, payload: HandoffRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        to_owner = _scrub((payload.to_owner_id or "").strip())
        reason = _scrub((payload.reason or "").strip())
        if not to_owner or not reason:
            raise ApiError(
                "INVALID_REQUEST",
                "A handoff needs the new owner and a short reason.",
                status_code=400,
            )
        try:
            item = work_queue.handoff(
                actor,
                task_id,
                to_owner_id=to_owner,
                reason=reason,
                now=_now(),
            )
        except WorkQueueError as exc:
            raise _work_error(exc) from None
        except PrivilegeViolation:
            raise ApiError(
                "FORBIDDEN",
                "Only the current owner or a leadership role can hand off that task.",
                status_code=403,
            ) from None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That work task belongs to a different school or group than your session.",
                status_code=403,
            ) from None
        return item.to_dict()

    # ------------------------------------------------------------------
    # Investigation Canvas
    # ------------------------------------------------------------------
    def _investigation_not_found() -> ApiError:
        return ApiError(
            "NOT_FOUND",
            "The requested investigation was not found in this school.",
            status_code=404,
        )

    @router.post("/api/enterprise/v1/investigations")
    def create_investigation(
        payload: InvestigationCreateRequest, request: Request
    ) -> JSONResponse:
        actor = _actor(request)
        _require_investigation_flag()
        ts = _now()
        scope = dict(payload.scope or {})
        for key in ("grade", "subject", "section_id", "student_id", "subgroup"):
            value = getattr(payload, key)
            if value is not None and key not in scope:
                scope[key] = value
        try:
            query = InvestigationQuery(
                topic=payload.topic,
                scope=scope,
                pattern=payload.pattern,
                comparator=payload.comparator,
                follow_up_days=payload.follow_up_days,
                trigger_source=payload.trigger_source,
            )
        except InvestigationV1Error as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) or "The investigation request could not be processed as sent.",
                status_code=400,
            ) from None
        dataset = _dataset_for(request, actor)
        if not _dataset_supports(dataset, actor):
            return _refusal_response(
                _refuse_plain(
                    "NO_EVIDENCE",
                    detail=(
                        "I can't run an investigation for this school yet because no connected "
                        "school records are attached to this workspace."
                    ),
                    missing=["a connected school dataset for this school"],
                    next_steps=[
                        "Connect this school's data source and try again",
                        "Sign in to a school with connected records",
                    ],
                ),
                request,
            )
        try:
            result = investigation_service.investigate(actor, dataset, query, now=ts)
        except TenantViolation:
            return _refusal_response(
                _refuse_plain(
                    "TENANT_DENIED",
                    detail="I can't investigate records that belong to a different school or group.",
                    next_steps=["Sign in to the school that owns those records"],
                ),
                request,
            )
        except PermissionError:
            raise ApiError(
                "FORBIDDEN",
                "Only staff workspace sessions can request an investigation.",
                status_code=403,
            ) from None
        except (InvestigationV1Error, StigmatisingLabelError) as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) or "The investigation could not be completed as requested.",
                status_code=400,
            ) from None
        if result.refusal is not None or not result.ok:
            envelope = result.refusal or _refuse_plain(
                "NO_EVIDENCE",
                detail="I can't produce an investigation because the supporting evidence is not available.",
                next_steps=["Adjust the grade, section or scope and try again"],
            )
            return _refusal_response(envelope, request)
        record = result.record
        assert record is not None
        body = record.to_dict()
        body["evidence_count"] = len(record.artifact.evidence_ledger)
        return JSONResponse(status_code=201, content=body)

    @router.get("/api/enterprise/v1/investigations/options")
    def investigation_options(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_investigation_flag()
        ts = _now()
        dataset = _dataset_for(request, actor)
        base_topics = [
            {
                "id": "attendance",
                "required": ["grade"],
                "optional": ["section_id"],
            },
            {
                "id": "assessment",
                "required": ["grade", "subject"],
                "optional": ["section_id"],
            },
            {
                "id": "clinic",
                "required": [],
                "optional": ["grade"],
            },
            {
                "id": "finance",
                "required": [],
                "optional": ["grade"],
            },
            {
                "id": "admissions",
                "required": [],
                "optional": [],
            },
        ]
        if not _dataset_supports(dataset, actor):
            return {
                "supported": False,
                "topics": [
                    {**topic, "available": False, "note": "No connected school records for this school yet."}
                    for topic in base_topics
                ],
                "grades": [],
                "subjects_by_grade": {},
                "sections_by_grade": {},
            }
        catalog = build_catalog(dataset, actor)
        grades = list(catalog["grades"])
        subjects_by_grade = {
            str(grade): list(subjects)
            for grade, subjects in catalog["subjects_by_grade"].items()
        }
        sections_by_grade: dict[str, list[dict[str, str]]] = {}
        for section in school_sections(dataset, actor):
            sections_by_grade.setdefault(section.grade, []).append(
                {"section_id": section.section_id, "label": section.label}
            )
        funnel = (getattr(dataset, "markers", {}) or {}).get("admissions_funnel")
        admissions_available = (
            isinstance(funnel, Mapping)
            and len(funnel) >= 2
            and all(
                isinstance(count, (int, float))
                and not isinstance(count, bool)
                and count >= 5
                for count in funnel.values()
            )
        )
        availability = {
            "attendance": bool(grades),
            "assessment": bool(grades)
            and any(subjects_by_grade.get(grade) for grade in grades),
            "clinic": True,
            "finance": True,
            "admissions": admissions_available,
        }
        notes = {
            "attendance": ""
            if availability["attendance"]
            else "No attendance records with grade sections are connected yet.",
            "assessment": ""
            if availability["assessment"]
            else "No published assessments are connected for this school yet.",
            "clinic": "",
            "finance": "",
            "admissions": ""
            if admissions_available
            else "Admissions funnel data is not connected for this school yet.",
        }
        return {
            "supported": True,
            "topics": [
                {
                    **topic,
                    "available": availability[topic["id"]],
                    "note": notes[topic["id"]],
                }
                for topic in base_topics
            ],
            "grades": grades,
            "subjects_by_grade": subjects_by_grade,
            "sections_by_grade": sections_by_grade,
        }

    @router.get("/api/enterprise/v1/investigations/ai/catalog")
    def investigation_ai_catalog(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_investigation_flag()
        ts = _now()
        dataset = _dataset_for(request, actor)
        ai_enabled = _external_ai_enabled(settings)
        skills_enabled = _skills_enabled()
        policy_available = _policy_mcp_configured()
        if not _dataset_supports(dataset, actor):
            return {
                "supported": False,
                "ai_enabled": ai_enabled,
                "skills_enabled": skills_enabled,
                "policy_available": policy_available,
                "grades": [],
                "sections_by_grade": {},
                "subjects_by_grade": {},
                "assessments": [],
                "max_week": 0,
                "topics": [],
                "metrics": [],
                "examples": [],
                "capabilities": _investigation_capabilities(
                    supported=False,
                    grades=(),
                    subjects_by_grade={},
                    policy_available=policy_available,
                ),
            }
        catalog = build_catalog(dataset, actor)
        grades = list(catalog.get("grades", []))
        broad_examples = [
            "How many active students are enrolled in the school?",
            "Which grades have overdue fees?",
            "Summarise staff roles across the school.",
            "How many clinic visits were recorded this term?",
            "Why did attendance change in Grade 8?",
            "Why did assessment scores change in Grade 8?",
        ]
        if policy_available:
            broad_examples.append(
                "What does the UAE child protection policy require for schools?"
            )
        examples = list(
            dict.fromkeys([*catalog.get("examples", []), *broad_examples])
        )[:8]
        for candidate in broad_examples:
            if "fee" in candidate.lower() and candidate not in examples:
                examples[-1] = candidate
                break
        return {
            "supported": True,
            "ai_enabled": ai_enabled,
            "skills_enabled": skills_enabled,
            "policy_available": policy_available,
            **catalog,
            "examples": examples,
            "capabilities": _investigation_capabilities(
                supported=True,
                grades=grades,
                subjects_by_grade=catalog.get("subjects_by_grade", {}),
                policy_available=policy_available,
            ),
        }

    @router.post("/api/enterprise/v1/investigations/ai/run")
    def run_ai_investigation(
        payload: InvestigationAiRunRequest, request: Request
    ) -> Any:
        actor = _actor(request)
        _require_investigation_flag()
        question = _scrub((payload.question or "").strip())
        if not question:
            raise ApiError(
                "INVALID_REQUEST",
                "Ask a question to investigate.",
                status_code=400,
            )
        if len(question) > 2000:
            raise ApiError(
                "INVALID_REQUEST",
                "Keep the investigation question under 2000 characters.",
                status_code=400,
            )
        overrides = dict(payload.overrides or {})
        try:
            validate_overrides(overrides)
        except PrivilegeViolation:
            raise ApiError(
                "FORBIDDEN",
                "School and user identity fields are set by the server.",
                status_code=403,
            ) from None
        except ValueError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) or "Check the scope choices and try again.",
                status_code=400,
            ) from None
        ts = _now()

        skill_package = None
        skill_command_payload: Optional[dict[str, Any]] = None
        effective_question = question
        if question.startswith("/") and _skills_enabled():
            try:
                with _skill_session(actor):
                    outcome = skill_commands.handle(
                        actor,
                        question,
                        mode="ask",
                        verified_thread=None,
                        now=ts,
                    )
            except TenantViolation:
                return _refusal_response(
                    _refuse_plain(
                        "TENANT_DENIED",
                        detail="I can't use skills that belong to a different school or group.",
                        next_steps=["Sign in to the school that owns those skills"],
                    ),
                    request,
                    status_code=403,
                )
            if outcome.handled:
                if outcome.kind == "skill_invoked" and outcome.package is not None:
                    skill_package = outcome.package
                    effective_question = outcome.request or question
                    skill_command_payload = _skill_command_payload(outcome)
                else:
                    return _investigate_skill_command_response(outcome, question)

        dataset = _dataset_for(request, actor)
        if not _dataset_supports(dataset, actor):
            return _refusal_response(
                _refuse_plain(
                    "NO_EVIDENCE",
                    detail=(
                        "I can't investigate this school yet because no connected "
                        "school records are attached to this workspace."
                    ),
                    missing=["a connected school dataset for this school"],
                    next_steps=[
                        "Connect this school's data source and try again",
                        "Sign in to a school with connected records",
                    ],
                ),
                request,
            )
        try:
            answer = investigate_with_ai(
                dataset,
                actor,
                effective_question,
                now=ts,
                overrides=overrides,
                env=_llm_env(settings),
                skill=skill_package,
                erp_only=erp_only,
            )
        except TenantViolation:
            return _refusal_response(
                _refuse_plain(
                    "TENANT_DENIED",
                    detail="I can't investigate records that belong to a different school or group.",
                    next_steps=["Sign in to the school that owns those records"],
                ),
                request,
                status_code=403,
            )
        except (PrivilegeViolation, ValueError) as exc:
            raise ApiError(
                "INVALID_REQUEST",
                str(exc) or "Check the scope choices and try again.",
                status_code=400,
            ) from None
        body = answer.to_dict()
        if skill_command_payload is not None:
            body["skill_command"] = skill_command_payload
        return body

    @router.get("/api/enterprise/v1/investigations")
    def list_investigations(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_investigation_flag()
        records = investigation_repo.list(actor)
        return {
            "investigations": [record.to_dict() for record in records],
            "count": len(records),
        }

    @router.get("/api/enterprise/v1/investigations/{record_id}")
    def get_investigation(record_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_investigation_flag()
        try:
            record = investigation_repo.open(actor, record_id, now=_now())
        except (KeyError, TenantViolation):
            raise _investigation_not_found() from None
        except PermissionError:
            raise ApiError(
                "FORBIDDEN",
                "Only staff workspace sessions can open an investigation.",
                status_code=403,
            ) from None
        return record.to_dict()

    @router.post("/api/enterprise/v1/investigations/{record_id}/subscribe")
    def subscribe_investigation(
        record_id: str, payload: SubscribeRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        _require_investigation_flag()
        ts = _now()
        try:
            record = investigation_repo.open(actor, record_id, now=ts)
        except (KeyError, TenantViolation):
            raise _investigation_not_found() from None
        except PermissionError:
            raise ApiError(
                "FORBIDDEN",
                "Only staff workspace sessions can subscribe to an investigation.",
                status_code=403,
            ) from None
        days = payload.follow_up_days
        if days is None:
            days = int(record.follow_up_subscription.get("recheck_after_days", 14))
        if not isinstance(days, int) or not 1 <= days <= 365:
            raise ApiError(
                "INVALID_REQUEST",
                "The follow-up interval must be between 1 and 365 days.",
                status_code=400,
            )
        subscription = {
            **dict(record.follow_up_subscription),
            "status": "active",
            "subscribed_by": actor.actor_id,
            "recheck_after_days": days,
            "due_at": (ts + timedelta(days=days)).isoformat(),
        }
        updated = replace(record, follow_up_subscription=subscription)
        saved = investigation_repo.save(updated, now=ts)
        audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="investigation.subscribed",
            subject_id=saved.record_id,
            payload={"follow_up_days": days, "status": "active"},
            occurred_at=ts,
        )
        return saved.to_dict()

    @router.get("/api/enterprise/v1/investigations/{record_id}/export")
    def export_investigation(
        record_id: str,
        request: Request,
        format: str = Query(default="json"),
    ) -> Response:
        actor = _actor(request)
        _require_investigation_flag()
        ts = _now()
        fmt = (format or "json").strip().lower()
        if fmt not in ("json", "html"):
            raise ApiError(
                "INVALID_REQUEST",
                "Choose JSON or HTML for the investigation export.",
                status_code=400,
            )
        try:
            record = investigation_repo.open(actor, record_id, now=ts)
        except (KeyError, TenantViolation):
            raise _investigation_not_found() from None
        except PermissionError:
            raise ApiError(
                "FORBIDDEN",
                "Only staff workspace sessions can export an investigation.",
                status_code=403,
            ) from None
        artifact = record.artifact
        issues = verify_artifact(artifact)
        if issues or not artifact.evidence_ledger:
            detail = (
                "I can't export this investigation because its evidence does not verify."
                if issues
                else "I can't export this investigation because it has no supporting evidence yet."
            )
            return _refusal_response(
                _refuse_plain(
                    "NO_EVIDENCE",
                    detail=detail,
                    missing=["verified evidence supporting the investigation"],
                    next_steps=["Re-run the investigation in a scope with enough current data"],
                ),
                request,
            )
        evidence_ids = tuple(item.evidence_id for item in artifact.evidence_ledger)
        provenance = {
            "record_id": record.record_id,
            "artifact_id": record.artifact_id,
            "schema_version": record.schema_version,
            "topic": record.topic,
            "pattern": record.pattern,
            "as_of": record.as_of,
            "created_at": record.created_at,
            "comparator": record.comparator,
            "replay_hash": record.replay_hash,
            "record_version": record.record_version,
            "evidence_ids": list(evidence_ids),
            "synthetic_only": True,
        }
        if fmt == "json":
            body = {
                "record_id": record.record_id,
                "artifact_id": record.artifact_id,
                "schema_version": record.schema_version,
                "topic": record.topic,
                "pattern": record.pattern,
                "title": record.title,
                "status": record.status,
                "created_at": record.created_at,
                "as_of": record.as_of,
                "comparator": record.comparator,
                "replay_hash": record.replay_hash,
                "record_version": record.record_version,
                "provenance": provenance,
                "evidence": [item.to_dict() for item in artifact.evidence_ledger],
                "artifact": artifact.to_dict(),
            }
            return Response(
                content=json.dumps(body, sort_keys=True, default=str),
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="investigation-{record.record_id}.json"',
                    "X-Replay-Hash": record.replay_hash,
                    "Cache-Control": "no-store",
                },
            )

        findings = [f.text for f in artifact.findings] or ["No findings were recorded."]
        evidence_rows: list[tuple[str, ...]] = [
            ("Evidence ID", "Metric", "Value", "Unit", "Source", "As of")
        ]
        for item in artifact.evidence_ledger:
            evidence_rows.append(
                (
                    item.evidence_id,
                    item.metric_id,
                    str(item.value),
                    item.unit,
                    item.source_system,
                    item.as_of,
                )
            )
        hypothesis_lines = [
            f"Rank {h.rank} ({h.confidence}, grade {h.evidence_grade}): {h.statement} — {h.rationale}"
            for h in artifact.hypotheses
        ] or ["No hypotheses were recorded."]
        caveat_lines = list(artifact.caveats) + [
            f"{dq.get('code', 'data_quality')}: {dq.get('message', '')}"
            for dq in artifact.data_quality
            if isinstance(dq, Mapping)
        ] or ["No caveats were recorded."]
        action_lines = [
            f"{a.title}: {a.expected_effect} — {a.rationale}"
            for a in artifact.actions
        ] or ["No actions were proposed."]
        try:
            spec = ArtifactSpec(
                title=artifact.title or "Investigation report",
                subtitle=f"{artifact.topic} investigation ({record.pattern})",
                sections=(
                    ArtifactSection(heading="Headline findings", bullets=tuple(findings)),
                    ArtifactSection(
                        heading="Evidence ledger",
                        table=tuple(evidence_rows),
                    ),
                    ArtifactSection(heading="Hypotheses", bullets=tuple(hypothesis_lines)),
                    ArtifactSection(
                        heading="Caveats and data quality", bullets=tuple(caveat_lines)
                    ),
                    ArtifactSection(heading="Recommended actions", bullets=tuple(action_lines)),
                ),
                branding=ArtifactBranding(
                    school_name="School",
                    footer_note=f"Replay hash: {record.replay_hash} | Synthetic data only",
                ),
                provenance=ArtifactProvenance(
                    source_refs=tuple(
                        dict.fromkeys(
                            f"{item.source_system}:{item.metric_id}"
                            for item in artifact.evidence_ledger
                        )
                    ),
                    generated_by="Alan",
                    generated_at=record.created_at,
                    evidence_ids=evidence_ids,
                ),
                artifact_id=record.artifact_id,
                locale="en",
            )
            file = export_artifact(spec, "html")
        except ArtifactError as exc:
            raise ApiError(
                "EXPORT_FAILED",
                str(exc) or "The investigation export could not be produced.",
                status_code=400,
            ) from None
        return Response(
            content=file.content,
            media_type=file.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{file.filename}"',
                "X-Replay-Hash": record.replay_hash,
                "X-Artifact-Checksum": file.checksum,
                "Cache-Control": "no-store",
            },
        )

    # ------------------------------------------------------------------
    # Skills, Studio, Library and Marketplace
    # ------------------------------------------------------------------
    @router.get("/api/enterprise/v1/skills")
    @_with_skills
    def list_skills(
        request: Request,
        status: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        actor = _actor(request)
        try:
            records = skill_registry.list(actor, status=status)
        except (SkillGuardrailError, PermissionError, TenantViolation) as exc:
            raise _skill_error(exc) from None
        return {
            "skills": [record.to_dict() for record in records],
            "count": len(records),
        }

    @router.get("/api/enterprise/v1/skills/curator")
    @_with_skills
    def skills_curator(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            report = skill_registry.curator_report(actor, now=_now())
        except (SkillGuardrailError, PermissionError, TenantViolation) as exc:
            raise _skill_error(exc) from None
        return report

    @router.get("/api/enterprise/v1/skills/{skill_id}")
    @_with_skills
    def get_skill(skill_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            record = skill_registry.get(actor, skill_id, now=_now())
        except (KeyError, PermissionError, TenantViolation, SkillGuardrailError) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        versions = [
            {
                "version": prior.package.version,
                "status": prior.status,
                "updated_at": prior.updated_at,
                "updated_by": prior.updated_by,
                "last_note": prior.last_note,
            }
            for prior in record.history
        ]
        versions.append(
            {
                "version": record.package.version,
                "status": record.status,
                "updated_at": record.updated_at,
                "updated_by": record.updated_by,
                "last_note": record.last_note,
            }
        )
        report = validate_skill_package(record.package).to_dict()
        return {
            **record.to_dict(),
            "versions": versions,
            "validation": report,
            "eval_report": report,
        }

    @router.post("/api/enterprise/v1/skills/draft")
    @_with_skills
    def create_skill_draft(
        payload: SkillDraftRequest, request: Request
    ) -> JSONResponse:
        nonlocal _draft_counter
        actor = _actor(request)
        ts = _now()
        name = _scrub((payload.name or "").strip())
        if not name:
            raise ApiError(
                "INVALID_REQUEST",
                "A skill draft needs a name.",
                status_code=400,
            )
        description = _scrub((payload.description or "").strip())
        if payload.thread_id:
            try:
                thread = workspace.get_thread(actor, payload.thread_id)
            except WorkspaceError as exc:
                raise _workspace_error(exc) from None
            except TenantViolation:
                raise ApiError(
                    "TENANT_DENIED",
                    "That conversation belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            try:
                package = skill_engine.create_draft_from_thread(
                    actor,
                    thread,
                    name=name,
                    description=description,
                    category=_scrub(payload.category.strip()) or "general",
                    scope_level=payload.scope_level,
                    triggers=tuple(_scrub(t) for t in (payload.triggers or ["manual"])),
                    requested_permissions=tuple(
                        _scrub(p) for p in payload.requested_permissions
                    ),
                    queries=tuple(_scrub(q) for q in payload.queries),
                    checks=tuple(_scrub(c) for c in payload.checks),
                    templates=tuple(_scrub(t) for t in payload.templates),
                    eval_cases=payload.eval_cases,
                    extra_steps=payload.steps or (),
                    now=ts,
                )
            except WorkspaceError as exc:
                raise _workspace_error(exc) from None
            except PermissionError as exc:
                raise _skill_error(exc) from None
            except TenantViolation:
                raise ApiError(
                    "TENANT_DENIED",
                    "That conversation belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            except SkillGuardrailError as exc:
                raise _skill_error(exc) from None
            record = skill_registry.get(actor, package.skill_id, now=ts)
            report = validate_skill_package(record.package).to_dict()
            return JSONResponse(
                status_code=201,
                content={
                    "skill_id": package.skill_id,
                    "status": "draft",
                    "draft_only": True,
                    "activated": False,
                    "scheduled": False,
                    "skill": record.to_dict(),
                    "validation": report,
                },
            )

        steps = payload.steps if payload.steps is not None else [
            {
                "tool_name": "school.query",
                "kind": "read",
                "purpose": "read-only school query for a workspace draft",
            }
        ]
        eval_cases = (
            [dict(case) for case in payload.eval_cases]
            if payload.eval_cases is not None
            else [dict(case) for case in _DEFAULT_EVAL_CASES]
        )
        if payload.skill_id:
            skill_id = _scrub(payload.skill_id.strip())
        else:
            slug = "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_") or "skill"
            existing_ids = {record.package.skill_id for record in skill_registry.list(actor)}
            while True:
                _draft_counter += 1
                skill_id = f"studio.{slug}.{_draft_counter:03d}"
                if skill_id not in existing_ids:
                    break
        existing: Optional[SkillRecord]
        try:
            existing = skill_registry.get(actor, skill_id, now=ts)
        except KeyError:
            existing = None
        except TenantViolation:
            raise ApiError(
                "TENANT_DENIED",
                "That skill belongs to a different school or group than your session.",
                status_code=403,
            ) from None
        version = payload.version
        if existing is not None:
            if existing.package.protected_core:
                raise ApiError(
                    "PROTECTED_CORE",
                    "Protected core skills cannot be edited or versioned in Studio.",
                    status_code=409,
                )
            if not version:
                raise ApiError(
                    "INVALID_REQUEST",
                    "A new version number is required when updating an existing skill draft.",
                    status_code=400,
                )
            status_for_new = "draft"
        else:
            version = version or "0.1.0"
            status_for_new = "draft"
        package = SkillPackage(
            skill_id=skill_id,
            name=name,
            description=description or "Draft skill created in Skill Studio.",
            version=version,
            owner_actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            scope_level=payload.scope_level,
            scope_role_ids=tuple(actor.role_ids),
            owner_scopes=tuple(actor.scopes),
            category=_scrub(payload.category.strip()) or "general",
            triggers=tuple(_scrub(t) for t in (payload.triggers or ["manual"])),
            required_permissions=tuple(_scrub(p) for p in payload.requested_permissions),
            data_requirements=("metrics_registry", "evidence_ledger"),
            tool_steps=tuple(dict(step) for step in steps),
            approval_policy={
                "named_human_approval": True,
                "external_send_requires_L3": True,
                "record_write_requires_L3": True,
                "bypass_gate": False,
                "auto_execute": False,
            },
            autonomy_ceiling=payload.autonomy_ceiling,
            output_schema={
                "type": "object",
                "required": ["findings", "evidence_ids", "citations"],
            },
            slas={"ack_hours": 4, "completion_hours": 24, "dry_run_supported": True},
            eval_cases=tuple(dict(case) for case in eval_cases),
            provenance={
                "origin": "workspace_draft",
                "created_at": ts.isoformat(),
                "synthetic_only": True,
                "owner_actor_id": actor.actor_id,
            },
            queries=tuple(_scrub(q) for q in payload.queries)
            or ("-- no query declared for this draft",),
            checks=tuple(_scrub(c) for c in payload.checks)
            or ("evidence_ids_present", "small_cell_suppressed"),
            templates=tuple(_scrub(t) for t in payload.templates)
            or ("{{findings}}\n\nEvidence: {{evidence_ids}}\n",),
            references=tuple(_scrub(r) for r in payload.references)
            or ("synthetic:workspace",),
            skill_md=_scrub(payload.skill_md)
            or f"# {name}\n\n{description}\n\nDraft only. Never activates or schedules itself.\n",
            files={},
            protected_core=False,
            two_key_promotion=bool(payload.two_key_promotion or payload.scope_level == "group"),
            tools_sandboxed=False,
            activated=False,
            scheduled=False,
            created_at=ts.isoformat(),
            status=status_for_new,
        )
        try:
            if existing is None:
                record = skill_registry.register(actor, package, now=ts)
            else:
                record = skill_registry.save_version(
                    actor,
                    package,
                    note="Draft updated in Skill Studio",
                    now=ts,
                )
        except (SkillGuardrailError, PermissionError, TenantViolation) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        report = validate_skill_package(record.package).to_dict()
        audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.draft_saved",
            subject_id=skill_id,
            payload={
                "version": record.package.version,
                "status": record.status,
                "activated": record.package.activated,
                "scheduled": record.package.scheduled,
            },
            occurred_at=ts,
        )
        return JSONResponse(
            status_code=201,
            content={
                "skill_id": skill_id,
                "status": record.status,
                "draft_only": True,
                "activated": False,
                "scheduled": False,
                "skill": record.to_dict(),
                "validation": report,
            },
        )

    @router.get("/api/enterprise/v1/skills/{skill_id}/evals")
    @_with_skills
    def get_skill_evals(skill_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        try:
            record = skill_registry.get(actor, skill_id, now=_now())
        except (KeyError, PermissionError, TenantViolation, SkillGuardrailError) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        report = validate_skill_package(record.package).to_dict()
        return {
            "skill_id": skill_id,
            "version": record.package.version,
            "status": record.status,
            **report,
        }

    @router.post("/api/enterprise/v1/skills/{skill_id}/evals")
    @_with_skills
    def run_skill_evals_route(skill_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        ts = _now()
        try:
            record = skill_registry.get(actor, skill_id, now=ts)
        except (KeyError, PermissionError, TenantViolation, SkillGuardrailError) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        report = validate_skill_package(record.package).to_dict()
        audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.evals_run",
            subject_id=skill_id,
            payload={
                "version": record.package.version,
                "valid": report["valid"],
                "eval_count": len(report["eval_results"]),
                "failure_count": sum(
                    1 for result in report["eval_results"] if not result.get("passed")
                ),
                "scan_finding_count": len(report["scan_findings"]),
            },
            occurred_at=ts,
        )
        return {
            "skill_id": skill_id,
            "version": record.package.version,
            "status": record.status,
            **report,
        }

    @router.post("/api/enterprise/v1/skills/{skill_id}/promote")
    @_with_skills
    def promote_skill(
        skill_id: str, payload: SkillPromoteRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        if payload.second_approver_actor_id:
            raise ApiError(
                "INVALID_REQUEST",
                "A second approver must sign in as their own session; the API does not accept an approver id from the request body.",
                status_code=400,
            )
        now_ts = _now()
        try:
            record = skill_registry.promote(
                actor,
                skill_id,
                payload.target_status,
                note=_scrub((payload.note or "").strip()),
                second_actor=None,
                now=now_ts,
            )
        except (KeyError, PermissionError, TenantViolation, SkillGuardrailError) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        return {
            "skill_id": skill_id,
            "status": record.status,
            "skill": record.to_dict(),
            "validation": validate_skill_package(record.package).to_dict(),
        }

    @router.post("/api/enterprise/v1/skills/{skill_id}/rollback")
    @_with_skills
    def rollback_skill(
        skill_id: str, payload: SkillRollbackRequest, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        now_ts = _now()
        try:
            record = skill_registry.rollback(
                actor,
                skill_id,
                note=_scrub((payload.note or "").strip()),
                now=now_ts,
            )
        except (KeyError, PermissionError, TenantViolation, SkillGuardrailError) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That skill belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        return {
            "skill_id": skill_id,
            "status": record.status,
            "skill": record.to_dict(),
            "validation": validate_skill_package(record.package).to_dict(),
        }

    @router.get("/api/enterprise/v1/marketplace/packs")
    def list_marketplace_packs(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _require_skills_flag()
        marketplace_service = _marketplace_for(request)
        try:
            packs = marketplace_service.catalog(actor)
        except (MarketplaceError, PermissionError, TenantViolation) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That marketplace data belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            if isinstance(exc, MarketplaceError):
                raise _market_error(exc) from None
            raise ApiError(
                "FORBIDDEN",
                "Your role does not allow viewing marketplace packs.",
                status_code=403,
            ) from None
        return {"packs": list(packs), "count": len(packs)}

    @router.post("/api/enterprise/v1/marketplace/packs/import")
    @_with_skills
    def import_marketplace_pack(
        payload: PackImportRequest, request: Request
    ) -> JSONResponse:
        actor = _actor(request)
        marketplace_service = _marketplace_for(request)
        ts = _now()
        try:
            pack = marketplace_pack_from_payload(payload.pack)
        except (KeyError, TypeError, ValueError):
            raise ApiError(
                "INVALID_REQUEST",
                "The pack payload is missing required fields or is not valid, so it was not imported.",
                status_code=400,
            ) from None
        try:
            imported = marketplace_service.import_pack(actor, pack, now=ts)
            scanned = marketplace_service.scan_import(actor, pack.pack_id, pack.version, now=ts)
            result_record = scanned
            if payload.certify:
                result_record = marketplace_service.certify_pack(
                    actor, pack.pack_id, pack.version, now=ts
                )
            installed: list[dict[str, Any]] = []
            if payload.install:
                records = marketplace_service.install_pack(
                    actor, pack.pack_id, pack.version, skill_registry, now=ts
                )
                installed = [record.to_dict() for record in records]
        except MarketplaceError as exc:
            raise _market_error(exc) from None
        except (SkillGuardrailError, PermissionError, TenantViolation) as exc:
            if isinstance(exc, TenantViolation):
                raise ApiError(
                    "TENANT_DENIED",
                    "That pack belongs to a different school or group than your session.",
                    status_code=403,
                ) from None
            raise _skill_error(exc) from None
        body = {
            "imported": result_record.to_dict() if result_record is not None else imported.to_dict(),
            "scanned": scanned.to_dict(),
            "installed": installed,
            "draft_only": True,
            "activated": False,
            "scheduled": False,
            "status": "ok",
        }
        return JSONResponse(status_code=201, content=body)

    return router
