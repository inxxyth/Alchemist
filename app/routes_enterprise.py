"""Phase 5 P5.6 enterprise API routes: admin, group, compliance, coordination,
analytics, ingestion, GCC and local-inference surfaces.

All handlers derive tenant and role scope exclusively from the authenticated
``request.state.auth_actor`` contract.  Mutations that change admin, group or
import state are either Gate-staged for named-human approval or delegated to
the existing audited in-memory service contracts; nothing is sent externally,
applied directly or written to a school record from a read path.  State is
in-memory per router instance for deterministic synthetic tests and offline
deployments.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import math
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from fastapi import APIRouter, Request

from agent_core.inference_router import (
    InferenceSample,
    ResidencyConfig,
    ResidencyRoutingError,
    evaluate_inference_routes,
    residency_profile,
)
from alan_platform.admin_console import AdminConsoleError, AdminConsoleService
from alan_platform.analytics import (
    REVIEW_DECISIONS,
    AnalyticsError,
    CoverSlot,
    EarlyWarningModel,
    EarlyWarningService,
    InspectionSimulationService,
    StaffAvailability,
    fairness_review,
    forecast_series,
    optimise_cover,
)
from alan_platform.compliance import (
    ComplianceError,
    DrDrillService,
    RetentionService,
    SecurityProgramme,
    compliance_pack,
)
from alan_platform.gcc import (
    COUNTRY_PROFILES,
    SUPPORTED_COUNTRIES,
    GccError,
    PartnerDirectory,
    RegionalConfigService,
    RegulatorPolicyRouter,
    dialect_profile,
    residency_options,
    supported_dialects,
)
from alan_platform.group_console import (
    GroupBenchmarkService,
    GroupConsoleError,
    GroupConsoleService,
)
from alan_platform.observability import ObservabilityService
from alan_platform.pii import contains_pii, scrub_text
from alan_platform.roi import ROILedger
from alan_platform.settings import FEATURE_FLAG_NAMES
from alan_platform.tenancy import ActorContext, TenantViolation
from alan_platform.tenant_controls import TenantControlService, TenantControlsError
from app.proactive_runtime import workspace_dataset_for
from app.auth_middleware import current_actor
from app.config import Settings
from app.errors import ApiError
from app.security import MAX_UPLOAD_BYTES, validate_upload
from domain_engines.comms.voice_ingestion import (
    ALLOWED_DOCUMENT_KINDS,
    ALLOWED_MEDIA_TYPES,
    BriefingItem,
    DocumentIngestionService,
    MeetingTranscriptService,
    TranscriptSegment,
    VoiceBriefingService,
    VoiceIngestionError,
)
from domain_engines.coordination.graph import (
    CoordinationError,
    CoordinationService,
    DecisionLog,
    OrgGraphService,
)
from domain_engines.knowledge.policy_mcp import PolicyMCPClient
from gate.approvals import Approval, ApprovalService, GateError
from gate.audit import AuditLog
from gate.outbox import OutboxDispatcher
from gate.standing_rules import StandingRuleService


_CONTEXT_KEYS = frozenset(
    {
        "actor_id",
        "actor_type",
        "group_id",
        "role_ids",
        "roles",
        "scopes",
        "tenant_id",
    }
)
_SCHOOL_CONTEXT_KEYS = frozenset({"school_id", "school_ids"})
_SECRET_KEY_MARKERS = (
    "secret",
    "password",
    "api_key",
    "apikey",
    "credential",
    "authorization",
    "bearer",
    "private_key",
    "access_token",
    "refresh_token",
)
_MAX_BASE64_LENGTH = 8_000_000
_FIELD_LINE_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_ -]{0,40}):\s*(.+?)\s*$")


class _OfflinePolicyTransport:
    """Deterministic offline Policy MCP transport: never makes a network call."""

    def fetch(self, document_id: str, *, timeout: float) -> Optional[Mapping[str, Any]]:
        raise RuntimeError("no policy source is configured for this deployment")


class _DeterministicTextExtractor:
    """Offline extractor that only reports explicit ``field: value`` lines."""

    def extract(self, *, content: bytes, media_type: str, kind: str) -> list[dict[str, Any]]:
        text = content.decode("utf-8", errors="ignore")
        rows: list[dict[str, Any]] = []
        for line in text.splitlines():
            match = _FIELD_LINE_RE.match(line)
            if not match:
                continue
            field = match.group(1).strip().lower().replace(" ", "_")
            value = match.group(2).strip()
            if not field or not value:
                continue
            rows.append({"field": field, "value": value, "confidence": 0.9})
        return rows


def _tenant(actor: ActorContext) -> dict[str, str]:
    return {"group_id": actor.group_id, "school_id": actor.school_id}


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) and value else "req_unavailable"


def _plain_text(value: Any, label: str, *, max_length: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApiError(
            "INVALID_REQUEST",
            f"{label} is required and must be a non-empty text value.",
            status_code=422,
        )
    text = value.strip()
    if len(text) > max_length:
        raise ApiError(
            "INVALID_REQUEST",
            f"{label} is too long. Keep it under {max_length} characters.",
            status_code=422,
        )
    return text


def _safe_identifier(value: Any, label: str) -> str:
    text = _plain_text(value, label, max_length=128)
    if contains_pii(text) or any(ch.isspace() for ch in text):
        raise ApiError(
            "INVALID_REQUEST",
            f"{label} must be a short reference without spaces or personal information.",
            status_code=422,
        )
    return text


def _scrub(value: str) -> str:
    return scrub_text(value).text


def _reject_secret_keys(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered == "token" or any(marker in lowered for marker in _SECRET_KEY_MARKERS):
                raise ApiError(
                    "SECRET_IN_PAYLOAD",
                    "Credentials and secrets are never accepted in requests. "
                    "Use environment variable names configured on the server instead.",
                    status_code=400,
                )
            _reject_secret_keys(item)
    elif isinstance(value, list):
        for item in value:
            _reject_secret_keys(item)


def _reject_context_keys(value: Any, *, allow_school_id: bool) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            lowered = str(key).lower()
            forbidden = _CONTEXT_KEYS if allow_school_id else (_CONTEXT_KEYS | _SCHOOL_CONTEXT_KEYS)
            if lowered in forbidden:
                raise ApiError(
                    "FORBIDDEN",
                    "Your tenant, school and role come from your signed-in session "
                    "and cannot be supplied in the request.",
                    status_code=403,
                )
            _reject_context_keys(item, allow_school_id=allow_school_id)
    elif isinstance(value, list):
        for item in value:
            _reject_context_keys(item, allow_school_id=allow_school_id)


def _guard_query(request: Request, *, allow_school_id: bool = False) -> None:
    forbidden = (
        _CONTEXT_KEYS | {"role"}
        if allow_school_id
        else (_CONTEXT_KEYS | _SCHOOL_CONTEXT_KEYS | {"role"})
    )
    for key in request.query_params.keys():
        if str(key).lower() in forbidden:
            raise ApiError(
                "FORBIDDEN",
                "Your tenant, school and role come from your signed-in session "
                "and cannot be supplied in the request.",
                status_code=403,
            )


async def _json_body(
    request: Request,
    *,
    allow_school_id: bool = False,
    optional: bool = False,
) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        if optional:
            return {}
        raise ApiError(
            "INVALID_REQUEST",
            "Send a JSON object in the request body.",
            status_code=400,
        )
    try:
        data = await request.json()
    except Exception:
        raise ApiError(
            "INVALID_REQUEST",
            "Send a valid JSON request body.",
            status_code=400,
        ) from None
    if not isinstance(data, Mapping):
        raise ApiError(
            "INVALID_REQUEST",
            "The request body must be a JSON object.",
            status_code=400,
        )
    payload = dict(data)
    _reject_secret_keys(payload)
    _reject_context_keys(payload, allow_school_id=allow_school_id)
    return payload


def _error_status(code: str) -> int:
    if code in {
        "AUTHORIZATION_DENIED",
        "ACL_DENIED",
        "TENANT_DENIED",
        "DUAL_CONTROL_REQUIRED",
        "FORBIDDEN",
    }:
        return 403
    if code in {"NOT_FOUND", "UNKNOWN_SCHOOL", "UNKNOWN_REGULATOR"}:
        return 404
    if code in {
        "ALREADY_EXISTS",
        "VERSION_CONFLICT",
        "INVALID_STATE",
        "IDEMPOTENCY_CONFLICT",
        "EXPIRED",
    }:
        return 409
    if code in {
        "INSUFFICIENT_DATA",
        "NO_EVIDENCE",
        "UNTRUSTED_INSTRUCTION",
        "EVIDENCE_REQUIRED",
        "ROLE_MISMATCH",
        "NO_OWNER",
        "INVALID_INPUT",
        "POLICY_NOT_FOUND",
    }:
        return 422
    if code in {"NOT_CONFIGURED", "SERVICE_UNAVAILABLE"}:
        return 503
    return 400


def _service_api_error(
    exc: BaseException,
    *,
    fallback_message: str,
    fallback_code: str = "REQUEST_FAILED",
) -> ApiError:
    if isinstance(exc, TenantViolation):
        return ApiError(
            "FORBIDDEN",
            "That resource is outside your school or group, so nothing was shown or changed.",
            status_code=403,
        )
    raw_code = getattr(exc, "code", None)
    code = str(raw_code) if isinstance(raw_code, str) and raw_code.strip() else fallback_code
    message = str(exc).strip()
    message = _scrub(message) if message else ""
    if (
        not message
        or " " not in message
        or message.upper() == code.upper()
        or message.upper() == fallback_code.upper()
    ):
        message = fallback_message
    return ApiError(code, message, status_code=_error_status(code))


def _raise_service(
    exc: BaseException,
    *,
    fallback_message: str,
    fallback_code: str = "REQUEST_FAILED",
) -> None:
    raise _service_api_error(
        exc, fallback_message=fallback_message, fallback_code=fallback_code
    ) from exc


def build_enterprise_router(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
) -> APIRouter:
    """Build the enterprise P5.6 router bound to settings and an optional clock."""
    now_fn: Callable[[], datetime] = clock or (lambda: datetime.now(timezone.utc))
    signing_secret = settings.session_secret or uuid.uuid4().hex + "-router-signing-material"

    audit = AuditLog(clock=now_fn)
    approvals = ApprovalService(audit=audit, signing_secret=signing_secret, clock=now_fn)
    dispatcher = OutboxDispatcher(
        approvals=approvals,
        audit=audit,
        signing_secret=signing_secret,
        clock=now_fn,
    )
    controls = TenantControlService(audit=audit, clock=now_fn)
    platform_observability = ObservabilityService(audit=audit, clock=now_fn)
    roi = ROILedger(audit=audit, clock=now_fn)
    standing_rules = StandingRuleService(audit=audit, clock=now_fn)
    retention = RetentionService(audit=audit, approvals=approvals, clock=now_fn)
    dr_drills = DrDrillService(audit=audit, clock=now_fn)
    security_programme = SecurityProgramme(audit=audit, clock=now_fn)
    admin_console = AdminConsoleService(
        audit=audit,
        approvals=approvals,
        controls=controls,
        observability=platform_observability,
        roi=roi,
        standing_rules=standing_rules,
        retention=retention,
        outbox=dispatcher,
        clock=now_fn,
    )
    admin_console_without_live_dashboard = AdminConsoleService(
        audit=audit,
        approvals=approvals,
        controls=controls,
        roi=roi,
        standing_rules=standing_rules,
        retention=retention,
        outbox=dispatcher,
        clock=now_fn,
    )
    group_console = GroupConsoleService(audit=audit, clock=now_fn)
    group_benchmarks = GroupBenchmarkService(
        audit=audit, console=group_console, clock=now_fn
    )
    org_graph = OrgGraphService(audit=audit, clock=now_fn)
    coordination = CoordinationService(graph=org_graph, audit=audit, clock=now_fn)
    decision_log = DecisionLog(audit=audit, clock=now_fn)
    _org_seeded: set[tuple[str, str]] = set()

    def _ensure_org_seeded(request: Request, actor: ActorContext) -> None:
        key = (actor.group_id, actor.school_id)
        if key in _org_seeded:
            return
        dataset = workspace_dataset_for(request.app, actor)
        if dataset is None:
            return
        if getattr(dataset, "group_id", None) != actor.group_id:
            return
        try:
            if actor.school_id not in dataset.school_ids():
                return
        except Exception:
            return
        from alan_platform.tenancy import ActorContext as _Actor

        system = _Actor(
            actor_id="system:org-inventory-sync",
            actor_type="staff",
            role_ids=("principal", "it_admin", "hr"),
            group_id=actor.group_id,
            school_id=actor.school_id,
            scopes=(f"school:{actor.school_id}",),
            session_id="system-org-sync",
        )
        staff_rows = [
            row for row in getattr(dataset, "staff", ())
            if getattr(row, "school_id", None) == actor.school_id
        ]
        principal_id = next(
            (
                str(row.staff_id)
                for row in staff_rows
                if "principal" in tuple(getattr(row, "role_ids", ()))
            ),
            None,
        )
        dept_by_role = {
            "principal": "Leadership",
            "deputy": "Leadership",
            "head_of_academic": "Academic",
            "head_of_year": "Student Services",
            "head_of_department": "Academic",
            "teacher": "Academic",
            "attendance_officer": "Student Services",
            "counselor": "Student Services",
            "nurse": "Health",
            "registrar": "Administration",
            "finance": "Finance",
            "hr": "Administration",
            "it_admin": "Administration",
        }
        for row in staff_rows:
            roles = tuple(getattr(row, "role_ids", ()) or ())
            role = str(roles[0]) if roles else "staff"
            department = dept_by_role.get(role, "School Operations")
            reports_to = None
            if principal_id and str(row.staff_id) != principal_id and role != "principal":
                reports_to = principal_id
            try:
                org_graph.add_staff(
                    system,
                    staff_id=str(row.staff_id),
                    display_name=str(row.display_name),
                    role=role,
                    department=department,
                    reports_to=reports_to,
                    now=_now(),
                )
            except CoordinationError:
                continue
        _org_seeded.add(key)
    early_warning = EarlyWarningService(audit=audit, clock=now_fn)
    policy_client = PolicyMCPClient(
        _OfflinePolicyTransport(), ttl_seconds=0, clock=now_fn
    )
    inspection = InspectionSimulationService(
        policy_client=policy_client, audit=audit, clock=now_fn
    )
    voice_briefings = VoiceBriefingService(
        audit=audit, clock=now_fn, env={"MSOE_LLM_EXTERNAL": "off"}
    )
    transcripts = MeetingTranscriptService(audit=audit, clock=now_fn)
    documents = DocumentIngestionService(audit=audit, clock=now_fn)
    text_extractor = _DeterministicTextExtractor()
    regional_config = RegionalConfigService(audit=audit, clock=now_fn)
    regulators = RegulatorPolicyRouter(audit=audit, credentials={}, clock=now_fn)
    partners = PartnerDirectory(audit=audit, clock=now_fn)
    rejected_uploads: dict[tuple[str, str], list[dict[str, Any]]] = {}

    router = APIRouter(tags=["enterprise"])

    def _actor(request: Request) -> ActorContext:
        actor = current_actor(request)
        if actor is None:
            raise ApiError("AUTH_REQUIRED", "Sign in to continue.", status_code=401)
        return actor

    def _now() -> datetime:
        return now_fn()

    def _require_staff(actor: ActorContext) -> None:
        if actor.actor_type != "staff":
            raise ApiError(
                "FORBIDDEN",
                "This action requires a signed-in staff account.",
                status_code=403,
            )

    def _require_roles(actor: ActorContext, roles: Sequence[str], message: str) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*roles):
            raise ApiError("FORBIDDEN", message, status_code=403)

    def _overview(actor: ActorContext) -> dict[str, Any]:
        try:
            return admin_console.overview(actor, now=_now())
        except PermissionError:
            try:
                return admin_console_without_live_dashboard.overview(actor, now=_now())
            except (AdminConsoleError, PermissionError) as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="Your role does not allow viewing the admin console.",
                    fallback_code="FORBIDDEN",
                ) from exc
        except AdminConsoleError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Your role does not allow viewing the admin console.",
                fallback_code="FORBIDDEN",
            ) from exc

    def _stage_admin_change(
        actor: ActorContext,
        *,
        change_type: str,
        payload: Mapping[str, Any],
        idempotency_key: Optional[Any],
        recommendation: str,
    ) -> dict[str, Any]:
        if idempotency_key is None or idempotency_key == "":
            key = f"enterprise-{change_type}-{uuid.uuid4().hex}"
        else:
            key = _plain_text(idempotency_key, "idempotency_key", max_length=120)
        try:
            approval = admin_console.stage_change(
                actor,
                change_type=change_type,
                payload=payload,
                idempotency_key=key,
                recommendation=recommendation,
                now=_now(),
            )
        except AdminConsoleError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The admin change could not be staged for approval.",
                fallback_code="ADMIN_CHANGE_REFUSED",
            ) from exc
        return {
            "status": "staged",
            "approval": approval.to_dict(),
            "dual_control_required": True,
            "requires_second_approver": True,
            "applied": False,
            "message": (
                "The admin change was staged for two distinct approvers. "
                "Nothing has been applied yet."
            ),
        }

    # ------------------------------------------------------------------
    # Admin console reads and Gate-staged admin mutations
    # ------------------------------------------------------------------

    @router.get("/api/enterprise/v1/admin/access-matrix")
    def admin_access_matrix(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "access_matrix": overview["access_matrix"],
        }

    @router.get("/api/enterprise/v1/admin/standing-rules")
    def admin_standing_rules(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "standing_rules": overview["autonomy_rules"],
        }

    @router.get("/api/enterprise/v1/admin/audit")
    def admin_audit(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "audit": overview["audit"],
            "break_glass_log": overview["break_glass_log"],
        }

    @router.get("/api/enterprise/v1/admin/outbox")
    def admin_outbox(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "outbox": overview["outbox"],
        }

    @router.get("/api/enterprise/v1/admin/usage")
    def admin_usage(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "usage_cost": overview["usage_cost"],
            "billing": overview["billing"],
            "tenant_limits": overview["tenant_limits"],
            "feature_flags": overview["feature_flags"],
            "kill_switch": overview["kill_switch"],
        }

    @router.get("/api/enterprise/v1/admin/connectors")
    def admin_connectors(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        worker = getattr(request.app.state, "event_worker", None)
        if worker is not None and callable(getattr(worker, "summary", None)):
            worker_summary = worker.summary(actor)
        else:
            worker_summary = {
                "running": False,
                "last_poll": None,
                "event_count": 0,
                "important_count": 0,
                "sources": [],
            }
        seen_sources = set(worker_summary.get("sources") or ())
        durable_worker = getattr(request.app.state, "durable_worker", None)
        if durable_worker is not None and callable(
            getattr(durable_worker, "summary", None)
        ):
            durable_worker_summary = durable_worker.summary(actor)
        else:
            durable_worker_summary = {
                "running": False,
                "ticks": 0,
                "errors": 0,
                "interval_seconds": None,
                "job_types": [],
                "last_tick": None,
                "last_error": None,
            }
        google_creds = bool(
            (os.environ.get("MSOE_GMAIL_ACCESS_TOKEN") or "").strip()
            or (os.environ.get("MSOE_CONNECTOR_GOOGLE_TOKEN") or "").strip()
        )
        policy_configured = bool((os.environ.get("MSOE_POLICY_MCP_URL") or "").strip())
        gate_state = getattr(request.app.state, "gate_state", None)
        outbox = getattr(gate_state, "outbox", None) if gate_state is not None else None
        handlers = (
            list(outbox.handler_names)
            if outbox is not None and hasattr(outbox, "handler_names")
            else []
        )
        connectors = [
            {
                "connector_id": "gmail",
                "display_name": "Gmail (approved email)",
                "category": "email",
                "status": "configured" if google_creds else "not_configured",
                "credential_state": "present" if google_creds else "missing",
                "verified": "gmail" in seen_sources,
                "execution_path": "Gate approval then outbox delivery",
                "note": (
                    "Google credentials are configured; outbound email only "
                    "executes after a named human approves the staged action."
                    if google_creds
                    else "No Google credentials are configured in this deployment."
                ),
            },
            {
                "connector_id": "google_classroom",
                "display_name": "Google Classroom",
                "category": "learning",
                "status": "configured" if google_creds else "not_configured",
                "credential_state": "present" if google_creds else "missing",
                "verified": "google_classroom" in seen_sources,
                "execution_path": "Gate approval then outbox Classroom draft handler",
                "note": (
                    "Google credentials are configured; draft posts require "
                    "granted write scopes and named human approval."
                    if google_creds
                    else "No Google credentials are configured in this deployment."
                ),
            },
            {
                "connector_id": "school_erp",
                "display_name": "School ERP / SIS",
                "category": "school_data",
                "status": "configured",
                "credential_state": "not_required_read_only",
                "verified": "erp" in seen_sources,
                "execution_path": "Read-only roster and event polling",
                "note": "Read-only school data endpoint used for roster and event polling.",
            },
            {
                "connector_id": "policy_mcp",
                "display_name": "Policy MCP",
                "category": "policy",
                "status": "configured" if policy_configured else "not_configured",
                "credential_state": "present" if policy_configured else "missing",
                "verified": False,
                "execution_path": "Read-only policy document lookup",
                "note": (
                    "Policy MCP endpoint is configured for grounded policy lookup."
                    if policy_configured
                    else "No Policy MCP endpoint is configured in this deployment."
                ),
            },
            {
                "connector_id": "database",
                "display_name": "School database",
                "category": "storage",
                "status": "configured" if settings.database_url else "not_configured",
                "credential_state": "present" if settings.database_url else "missing",
                "verified": False,
                "execution_path": "Durable Gate, audit, outbox and workspace state",
                "note": (
                    "PostgreSQL is configured for durable state."
                    if settings.database_url
                    else "No PostgreSQL database is configured; state is per-process."
                ),
            },
        ]
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "connectors": connectors,
            "outbox_handlers": handlers,
            "event_worker": worker_summary,
            "durable_worker": durable_worker_summary,
            "connector_data_health": overview["connector_data_health"],
        }

    @router.get("/api/enterprise/v1/admin/retention")
    def admin_retention(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        overview = _overview(actor)
        return {
            "generated_at": overview["generated_at"],
            "tenant": _tenant(actor),
            "retention_policies": overview["retention_consent"]["retention_policies"],
        }

    @router.get("/api/enterprise/v1/admin/drills")
    def admin_drills(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        try:
            drills = dr_drills.drills(actor)
        except ComplianceError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Your role does not allow viewing DR drills.",
                fallback_code="FORBIDDEN",
            ) from exc
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "drills": [drill.to_dict() for drill in drills],
            "note": "Restore drills are shown only from recorded runs; no drill result is fabricated.",
        }

    @router.get("/api/enterprise/v1/admin/compliance-pack")
    def admin_compliance_pack(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        try:
            summary = security_programme.summary(actor, now=_now())
            drills = dr_drills.drills(actor)
        except ComplianceError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Your role does not allow viewing the compliance pack.",
                fallback_code="FORBIDDEN",
            ) from exc
        pack = compliance_pack()
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            **pack,
            "security_findings": summary,
            "drills": [drill.to_dict() for drill in drills],
        }

    @router.post("/api/enterprise/v1/admin/retention-policy")
    async def admin_retention_policy(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        data_class = _plain_text(body.get("data_class"), "data_class", max_length=8)
        if data_class not in RetentionService.DATA_CLASSES:
            raise ApiError(
                "INVALID_REQUEST",
                "Data class must be one of D0, D1, D2, D3 or D4.",
                status_code=422,
            )
        retention_days = body.get("retention_days")
        if (
            isinstance(retention_days, bool)
            or not isinstance(retention_days, int)
            or not 30 <= retention_days <= 3650
        ):
            raise ApiError(
                "INVALID_REQUEST",
                "Retention days must be a whole number between 30 and 3650.",
                status_code=422,
            )
        return _stage_admin_change(
            actor,
            change_type="retention_policy",
            payload={"data_class": data_class, "retention_days": retention_days},
            idempotency_key=body.get("idempotency_key"),
            recommendation="Review the retention policy change before applying it.",
        )

    @router.post("/api/enterprise/v1/admin/feature-flag")
    async def admin_feature_flag(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        flag = _plain_text(body.get("flag"), "flag", max_length=120)
        if flag not in FEATURE_FLAG_NAMES:
            raise ApiError(
                "INVALID_REQUEST",
                "That enterprise feature flag is not recognised. "
                "Choose one of the approved feature flags.",
                status_code=422,
            )
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "enabled must be true or false.",
                status_code=422,
            )
        return _stage_admin_change(
            actor,
            change_type="feature_flag",
            payload={"flag": flag, "enabled": enabled},
            idempotency_key=body.get("idempotency_key"),
            recommendation="Review the feature flag change before it takes effect.",
        )

    @router.post("/api/enterprise/v1/admin/kill-switch")
    async def admin_kill_switch(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        engaged = body.get("engaged")
        if not isinstance(engaged, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "engaged must be true or false.",
                status_code=422,
            )
        reason = _scrub(_plain_text(body.get("reason"), "reason", max_length=500))
        return _stage_admin_change(
            actor,
            change_type="kill_switch",
            payload={"engaged": engaged, "reason": reason},
            idempotency_key=body.get("idempotency_key"),
            recommendation="Review the tenant kill-switch change before applying it.",
        )

    # ------------------------------------------------------------------
    # Group console: registry, delegation, aggregate benchmarks
    # ------------------------------------------------------------------

    def _has_active_group_grant(actor: ActorContext, permission: str) -> bool:
        try:
            grants = group_console.list_delegations(actor)
        except GroupConsoleError:
            return False
        now = _now()
        return any(
            grant.actor_id == actor.actor_id
            and permission in grant.permissions
            and grant.active_for(now)
            for grant in grants
        )

    @router.get("/api/enterprise/v1/group/schools")
    def group_schools(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request, allow_school_id=True)
        _require_roles(
            actor,
            ("group_director", "it_admin", "auditor"),
            "Group school registry access requires a group director, IT admin or auditor role.",
        )
        school_ids = group_console.schools(actor)
        return {
            "generated_at": _now().isoformat(),
            "group_id": actor.group_id,
            "schools": [{"school_id": school_id} for school_id in school_ids],
            "aggregate_only": True,
        }

    @router.post("/api/enterprise/v1/group/schools")
    async def group_register_school(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request, allow_school_id=True)
        _require_roles(
            actor,
            ("group_director",),
            "Only a group director can register a school.",
        )
        body = await _json_body(request, allow_school_id=True)
        school_id = _safe_identifier(body.get("school_id"), "school_id")
        name = _scrub(_plain_text(body.get("name"), "name", max_length=200))
        try:
            group_console.register_school(
                actor, school_id=school_id, name=name, now=_now()
            )
        except GroupConsoleError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The school could not be registered in your group.",
                fallback_code="GROUP_ERROR",
            ) from exc
        return {
            "status": "registered",
            "group_id": actor.group_id,
            "school": {"school_id": school_id, "name": name},
        }

    @router.post("/api/enterprise/v1/group/delegations")
    async def group_delegate_admin(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request, allow_school_id=True)
        _require_roles(
            actor,
            ("group_director",),
            "Only a group director can delegate group administration.",
        )
        body = await _json_body(request, allow_school_id=True)
        target_actor_id = _safe_identifier(body.get("target_actor_id"), "target_actor_id")
        raw_schools = body.get("school_ids")
        if not isinstance(raw_schools, list) or not raw_schools:
            raise ApiError(
                "INVALID_REQUEST",
                "school_ids must be a non-empty list of schools in your group.",
                status_code=422,
            )
        school_ids = [_safe_identifier(item, "school_ids item") for item in raw_schools]
        raw_permissions = body.get("permissions")
        if not isinstance(raw_permissions, list) or not raw_permissions:
            raise ApiError(
                "INVALID_REQUEST",
                "permissions must be a non-empty list of delegable permissions.",
                status_code=422,
            )
        permissions = [_plain_text(item, "permission", max_length=64) for item in raw_permissions]
        expires_raw = _plain_text(body.get("expires_at"), "expires_at", max_length=64)
        try:
            expires_at = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(
                "INVALID_REQUEST",
                "expires_at must be an ISO 8601 date and time with a timezone.",
                status_code=422,
            ) from None
        if expires_at.tzinfo is None:
            raise ApiError(
                "INVALID_REQUEST",
                "expires_at must include a timezone.",
                status_code=422,
            )
        reason = _scrub(_plain_text(body.get("reason"), "reason", max_length=500))
        try:
            grant = group_console.delegate_admin(
                actor,
                target_actor_id=target_actor_id,
                school_ids=school_ids,
                permissions=permissions,
                expires_at=expires_at,
                reason=reason,
                now=_now(),
            )
        except (GroupConsoleError, TenantViolation) as exc:
            raise _service_api_error(
                exc,
                fallback_message="The delegation could not be created for your group.",
                fallback_code="GROUP_ERROR",
            ) from exc
        return {
            "status": "delegated",
            "group_id": actor.group_id,
            "grant": grant.to_dict(),
        }

    @router.post("/api/enterprise/v1/group/metrics")
    async def group_record_metric(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request, allow_school_id=True)
        _require_roles(
            actor,
            ("group_director", "it_admin"),
            "Group aggregate metrics can only be recorded by a group director or IT admin.",
        )
        body = await _json_body(request, allow_school_id=True)
        school_id = _safe_identifier(body.get("school_id"), "school_id")
        metric = _safe_identifier(body.get("metric"), "metric")
        if "." in metric:
            raise ApiError(
                "INVALID_REQUEST",
                "Metric names must be simple identifiers without free-text values.",
                status_code=422,
            )
        value = body.get("value")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) < 0
        ):
            raise ApiError(
                "INVALID_REQUEST",
                "Metric value must be a non-negative number.",
                status_code=422,
            )
        try:
            group_benchmarks.record_school_metric(
                actor,
                school_id=school_id,
                metric=metric,
                value=float(value),
                now=_now(),
            )
        except (GroupConsoleError, TenantViolation) as exc:
            raise _service_api_error(
                exc,
                fallback_message="The aggregate metric could not be recorded for that school.",
                fallback_code="GROUP_ERROR",
            ) from exc
        return {
            "status": "recorded",
            "group_id": actor.group_id,
            "school_id": school_id,
            "metric": metric,
            "value": float(value),
            "aggregate_only": True,
        }

    def _multi_query(request: Request, name: str) -> Optional[list[str]]:
        raw = request.query_params.getlist(name)
        if not raw:
            return None
        items: list[str] = []
        for entry in raw:
            for part in entry.split(","):
                stripped = part.strip()
                if stripped:
                    items.append(stripped)
        return items or None

    @router.get("/api/enterprise/v1/group/benchmarks")
    def group_benchmarks_view(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request, allow_school_id=True)
        if actor.actor_type != "staff":
            raise ApiError(
                "FORBIDDEN",
                "Group benchmarks require a signed-in group staff account.",
                status_code=403,
            )
        allowed = actor.has_role("group_director", "it_admin") or _has_active_group_grant(
            actor, "group_aggregate"
        )
        if not allowed:
            raise ApiError(
                "FORBIDDEN",
                "Group benchmarks are available to group directors and explicitly "
                "delegated staff only.",
                status_code=403,
            )
        metrics = _multi_query(request, "metrics")
        school_ids = _multi_query(request, "school_ids")
        single_school = _multi_query(request, "school_id")
        if single_school:
            school_ids = (school_ids or []) + [
                sid for sid in single_school if sid not in (school_ids or [])
            ]
        if metrics:
            for metric in metrics:
                if not metric or contains_pii(metric) or "." in metric:
                    raise ApiError(
                        "INVALID_REQUEST",
                        "Metric names must be simple identifiers without free-text values.",
                        status_code=422,
                    )
        if school_ids:
            for sid in school_ids:
                if not sid or contains_pii(sid):
                    raise ApiError(
                        "INVALID_REQUEST",
                        "School identifiers must be short references without personal information.",
                        status_code=422,
                    )
        try:
            result = group_benchmarks.aggregate(
                actor,
                metrics=metrics,
                school_ids=school_ids,
                now=_now(),
            )
        except (GroupConsoleError, TenantViolation) as exc:
            raise _service_api_error(
                exc,
                fallback_message="No aggregate benchmark view is available for your assigned schools.",
                fallback_code="GROUP_ERROR",
            ) from exc
        result["tenant"] = _tenant(actor)
        return result

    # ------------------------------------------------------------------
    # Coordination graph, advisory workload, internal tasks and decisions
    # ------------------------------------------------------------------

    def _guard_external_fields(body: Mapping[str, Any]) -> None:
        forbidden = {
            "destination",
            "recipients",
            "channel",
            "external",
            "send",
            "email",
            "phone",
            "webhook",
        }
        if any(str(key).lower() in forbidden for key in body):
            raise ApiError(
                "INVALID_REQUEST",
                "Coordination actions are internal only; external sends are not supported here.",
                status_code=422,
            )

    @router.get("/api/enterprise/v1/coordination/graph")
    def coordination_graph(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        _ensure_org_seeded(request, actor)
        try:
            nodes = org_graph.staff(actor)
            committees = org_graph.committees(actor)
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The coordination graph could not be read for your school.",
                fallback_code="COORDINATION_ERROR",
            ) from exc
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "staff": [node.to_dict() for node in nodes],
            "committees": [committee.to_dict() for committee in committees],
            "advisory_only": True,
        }

    @router.post("/api/enterprise/v1/coordination/staff")
    async def coordination_add_staff(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        _guard_external_fields(body)
        staff_id = _safe_identifier(body.get("staff_id"), "staff_id")
        display_name = _scrub(_plain_text(body.get("display_name"), "display_name", max_length=200))
        role = _scrub(_plain_text(body.get("role"), "role", max_length=80))
        department = _scrub(_plain_text(body.get("department"), "department", max_length=120))
        reports_to = body.get("reports_to")
        if reports_to is not None:
            reports_to = _safe_identifier(reports_to, "reports_to")
        work_start = body.get("work_start", "07:00")
        work_end = body.get("work_end", "15:00")
        if not isinstance(work_start, str) or not isinstance(work_end, str):
            raise ApiError(
                "INVALID_REQUEST",
                "Working hours must use HH:MM text values.",
                status_code=422,
            )
        timezone_name = body.get("timezone_name", "Asia/Dubai")
        if not isinstance(timezone_name, str) or not timezone_name.strip():
            raise ApiError(
                "INVALID_REQUEST",
                "timezone_name must be a valid timezone name.",
                status_code=422,
            )
        is_service = body.get("is_service", False)
        if not isinstance(is_service, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "is_service must be true or false.",
                status_code=422,
            )
        try:
            node = org_graph.add_staff(
                actor,
                staff_id=staff_id,
                display_name=display_name,
                role=role,
                department=department,
                reports_to=reports_to,
                work_start=work_start,
                work_end=work_end,
                timezone_name=timezone_name,
                is_service=is_service,
                now=_now(),
            )
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The staff node could not be added to the coordination graph.",
                fallback_code="COORDINATION_ERROR",
            ) from exc
        return {"status": "created", "tenant": _tenant(actor), "staff": node.to_dict()}

    @router.get("/api/enterprise/v1/coordination/workload")
    def coordination_workload(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        _ensure_org_seeded(request, actor)
        try:
            result = coordination.workload_advisory(actor)
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Workload advisory is available to school leadership only.",
                fallback_code="FORBIDDEN",
            ) from exc
        result["tenant"] = _tenant(actor)
        return result

    @router.get("/api/enterprise/v1/coordination/tasks")
    def coordination_tasks(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        _ensure_org_seeded(request, actor)
        try:
            tasks = coordination.tasks(actor)
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Tasks could not be listed for this school.",
                fallback_code="COORDINATION_ERROR",
            ) from exc
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "tasks": [task.to_dict() for task in tasks],
        }

    @router.post("/api/enterprise/v1/coordination/tasks")
    async def coordination_create_task(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        _guard_external_fields(body)
        title = _scrub(_plain_text(body.get("title"), "title", max_length=300))
        required_role = _scrub(_plain_text(body.get("required_role"), "required_role", max_length=80))
        context = _scrub(_plain_text(body.get("context"), "context", max_length=2000))
        raw_refs = body.get("evidence_refs")
        if not isinstance(raw_refs, list) or not raw_refs:
            raise ApiError(
                "INVALID_REQUEST",
                "At least one evidence reference is required for a coordination task.",
                status_code=422,
            )
        evidence_refs = [_safe_identifier(item, "evidence_refs item") for item in raw_refs]
        sla_hours = body.get("sla_hours")
        if (
            isinstance(sla_hours, bool)
            or not isinstance(sla_hours, (int, float))
            or not math.isfinite(float(sla_hours))
            or float(sla_hours) <= 0
        ):
            raise ApiError(
                "INVALID_REQUEST",
                "sla_hours must be a positive number.",
                status_code=422,
            )
        owner_id = body.get("owner_id")
        if owner_id is not None:
            owner_id = _safe_identifier(owner_id, "owner_id")
        department = body.get("department")
        if department is not None:
            department = _scrub(_plain_text(department, "department", max_length=120))
        try:
            task = coordination.create_task(
                actor,
                title=title,
                required_role=required_role,
                context=context,
                evidence_refs=evidence_refs,
                sla_hours=float(sla_hours),
                owner_id=owner_id,
                department=department,
                now=_now(),
            )
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The coordination task could not be created for this school.",
                fallback_code="COORDINATION_ERROR",
            ) from exc
        return {
            "status": "created",
            "tenant": _tenant(actor),
            "internal_only": True,
            "task": task.to_dict(),
        }

    @router.get("/api/enterprise/v1/coordination/decisions")
    def coordination_decisions(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        _ensure_org_seeded(request, actor)
        entries = decision_log.entries(actor)
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "decisions": [entry.to_dict() for entry in entries],
        }

    @router.post("/api/enterprise/v1/coordination/decisions")
    async def coordination_append_decision(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        body = await _json_body(request)
        _guard_external_fields(body)
        subject_ref = _safe_identifier(body.get("subject_ref"), "subject_ref")
        decision = _scrub(_plain_text(body.get("decision"), "decision", max_length=300))
        rationale = _scrub(_plain_text(body.get("rationale"), "rationale", max_length=2000))
        try:
            entry = decision_log.append(
                actor,
                subject_ref=subject_ref,
                decision=decision,
                rationale=rationale,
                now=_now(),
            )
        except CoordinationError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The decision could not be recorded for this school.",
                fallback_code="COORDINATION_ERROR",
            ) from exc
        return {"status": "recorded", "tenant": _tenant(actor), "decision": entry.to_dict()}

    # ------------------------------------------------------------------
    # Analytics and reports (deterministic, advisory, no LLM/network)
    # ------------------------------------------------------------------

    @router.post("/api/enterprise/v1/analytics/forecast")
    async def analytics_forecast(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        metric = _plain_text(body.get("metric"), "metric", max_length=64)
        values = body.get("values")
        if not isinstance(values, list):
            raise ApiError(
                "INVALID_REQUEST",
                "values must be a list of historical numbers.",
                status_code=422,
            )
        horizon = body.get("horizon", 4)
        try:
            result = forecast_series(
                metric, values, horizon=horizon
            )
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="A forecast could not be produced from the supplied history.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        data = result.to_dict()
        data["tenant"] = _tenant(actor)
        return data

    @router.get("/api/enterprise/v1/analytics/early-warning")
    def analytics_early_warning_contract(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "advisory_only": True,
            "human_review_required": True,
            "automated_decision_allowed": False,
            "review_decisions": list(REVIEW_DECISIONS),
            "note": (
                "Early-warning signals are advisory only and never trigger automated "
                "decisions. Submit a score to POST /api/enterprise/v1/analytics/early-warning "
                "and record a named-human review at "
                "POST /api/enterprise/v1/analytics/early-warning/review."
            ),
        }

    @router.post("/api/enterprise/v1/analytics/early-warning")
    async def analytics_early_warning_score(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        model_id = _safe_identifier(body.get("model_id"), "model_id")
        version = _plain_text(body.get("version"), "version", max_length=64)
        weights = body.get("weights")
        if not isinstance(weights, Mapping) or not weights:
            raise ApiError(
                "INVALID_REQUEST",
                "weights must be a non-empty mapping of indicator names to weights.",
                status_code=422,
            )
        indicators = body.get("indicators")
        if not isinstance(indicators, Mapping):
            raise ApiError(
                "INVALID_REQUEST",
                "indicators must be a mapping of indicator names to values between 0 and 1.",
                status_code=422,
            )
        for label in list(weights.keys()) + list(indicators.keys()):
            if contains_pii(str(label)):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Indicator names must not contain personal information.",
                    status_code=422,
                )
        student_ref = _safe_identifier(body.get("student_ref"), "student_ref")
        model_kwargs: dict[str, Any] = {
            "model_id": model_id,
            "version": version,
            "weights": dict(weights),
        }
        if "low_threshold" in body:
            model_kwargs["low_threshold"] = body.get("low_threshold")
        if "high_threshold" in body:
            model_kwargs["high_threshold"] = body.get("high_threshold")
        try:
            model = EarlyWarningModel(**model_kwargs)
            assessment = early_warning.score(
                actor,
                model=model,
                student_ref=student_ref,
                indicators=dict(indicators),
                now=_now(),
            )
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The advisory early-warning score could not be calculated.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        return {
            "tenant": _tenant(actor),
            "assessment": assessment.to_dict(),
            "model_card": model.model_card(),
            "advisory_only": True,
            "automated_decision_allowed": False,
            "human_review_required": True,
        }

    @router.post("/api/enterprise/v1/analytics/early-warning/review")
    async def analytics_early_warning_review(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        assessment_id = _safe_identifier(body.get("assessment_id"), "assessment_id")
        decision = _plain_text(body.get("decision"), "decision", max_length=64)
        note = _scrub(_plain_text(body.get("note"), "note", max_length=1000))
        try:
            review = early_warning.review(
                actor,
                assessment_id=assessment_id,
                decision=decision,
                note=note,
                now=_now(),
            )
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The early-warning review could not be recorded.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        review["tenant"] = _tenant(actor)
        return review

    @router.post("/api/enterprise/v1/analytics/fairness")
    async def analytics_fairness(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        raw_stats = body.get("group_stats")
        if not isinstance(raw_stats, Mapping) or not raw_stats:
            raise ApiError(
                "INVALID_REQUEST",
                "group_stats must be a non-empty mapping of group counts.",
                status_code=422,
            )
        sanitized: dict[str, Any] = {}
        for raw_key, stat in raw_stats.items():
            key = _scrub(str(raw_key))
            if key in sanitized:
                raise ApiError(
                    "INVALID_REQUEST",
                    "Group labels become identical after removing personal data; "
                    "rename the groups.",
                    status_code=422,
                )
            sanitized[key] = stat
        threshold = body.get("threshold", 5)
        disparity_limit = body.get("disparity_ratio_limit", 1.25)
        try:
            result = fairness_review(
                sanitized,
                threshold=threshold,
                disparity_ratio_limit=disparity_limit,
            )
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The fairness review could not be calculated from the supplied counts.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        result["tenant"] = _tenant(actor)
        return result

    @router.post("/api/enterprise/v1/analytics/cover-proposals")
    async def analytics_cover_proposals(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        raw_slots = body.get("slots")
        raw_staff = body.get("staff")
        if not isinstance(raw_slots, list) or not isinstance(raw_staff, list):
            raise ApiError(
                "INVALID_REQUEST",
                "slots and staff must be lists of cover inputs.",
                status_code=422,
            )
        slots: list[CoverSlot] = []
        for row in raw_slots:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each cover slot must be a JSON object.",
                    status_code=422,
                )
            try:
                slots.append(
                    CoverSlot(
                        slot_id=_safe_identifier(row.get("slot_id"), "slot_id"),
                        subject=_scrub(_plain_text(row.get("subject"), "subject", max_length=120)),
                        required_qualification=_scrub(
                            _plain_text(
                                row.get("required_qualification"),
                                "required_qualification",
                                max_length=120,
                            )
                        ),
                        priority=row.get("priority", 1),
                    )
                )
            except ApiError:
                raise
            except Exception as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="A cover slot input is invalid.",
                    fallback_code="ANALYTICS_ERROR",
                ) from exc
        staff_rows: list[StaffAvailability] = []
        for row in raw_staff:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each staff availability row must be a JSON object.",
                    status_code=422,
                )
            quals = row.get("qualifications")
            unavailable = row.get("unavailable_slots", [])
            if not isinstance(quals, list) or not isinstance(unavailable, list):
                raise ApiError(
                    "INVALID_REQUEST",
                    "qualifications and unavailable_slots must be lists.",
                    status_code=422,
                )
            try:
                staff_rows.append(
                    StaffAvailability(
                        staff_id=_safe_identifier(row.get("staff_id"), "staff_id"),
                        qualifications=[str(item) for item in quals],
                        unavailable_slots=[
                            _safe_identifier(item, "unavailable_slots item")
                            for item in unavailable
                        ],
                        max_assignments=row.get("max_assignments", 5),
                    )
                )
            except ApiError:
                raise
            except Exception as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="A staff availability input is invalid.",
                    fallback_code="ANALYTICS_ERROR",
                ) from exc
        try:
            result = optimise_cover(slots, staff_rows)
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Cover proposals could not be calculated from the supplied inputs.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        result["tenant"] = _tenant(actor)
        return result

    @router.post("/api/enterprise/v1/analytics/mock-inspection")
    async def analytics_mock_inspection(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        if actor.actor_type not in ("staff", "service", "auditor"):
            raise ApiError(
                "FORBIDDEN",
                "Mock inspection questions require a staff, service or auditor session.",
                status_code=403,
            )
        body = await _json_body(request)
        question_id = _safe_identifier(body.get("question_id"), "question_id")
        question = _scrub(_plain_text(body.get("question"), "question", max_length=1000))
        document_id = _safe_identifier(body.get("document_id"), "document_id")
        clause_id = _safe_identifier(body.get("clause_id"), "clause_id")
        raw_evidence = body.get("evidence_ids", [])
        if not isinstance(raw_evidence, list):
            raise ApiError(
                "INVALID_REQUEST",
                "evidence_ids must be a list of evidence references.",
                status_code=422,
            )
        evidence_ids = [
            _safe_identifier(item, "evidence_ids item") for item in raw_evidence
        ]
        try:
            answer = inspection.answer(
                actor,
                question_id=question_id,
                question=question,
                document_id=document_id,
                clause_id=clause_id,
                evidence_ids=evidence_ids,
                now=_now(),
            )
        except AnalyticsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The mock inspection answer could not be produced.",
                fallback_code="ANALYTICS_ERROR",
            ) from exc
        data = answer.to_dict()
        data["tenant"] = _tenant(actor)
        data["no_invented_clauses"] = True
        return data

    # ------------------------------------------------------------------
    # Ingestion: voice briefings, transcripts, documents and queue
    # ------------------------------------------------------------------

    @router.post("/api/enterprise/v1/ingestion/voice-briefing")
    async def ingestion_voice_briefing(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        if actor.actor_type not in ("staff", "service"):
            raise ApiError(
                "FORBIDDEN",
                "Voice briefings require a staff or service session.",
                status_code=403,
            )
        body = await _json_body(request)
        briefing_id = _safe_identifier(body.get("briefing_id"), "briefing_id")
        raw_items = body.get("items")
        if not isinstance(raw_items, list):
            raise ApiError(
                "INVALID_REQUEST",
                "items must be a list of briefing items.",
                status_code=422,
            )
        items: list[BriefingItem] = []
        for row in raw_items:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each briefing item must be a JSON object.",
                    status_code=422,
                )
            title = row.get("title")
            summary = row.get("summary")
            if not isinstance(title, str) or not isinstance(summary, str):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each briefing item needs text title and summary fields.",
                    status_code=422,
                )
            raw_evidence = row.get("evidence_ids", [])
            if not isinstance(raw_evidence, list):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each briefing item's evidence_ids must be a list.",
                    status_code=422,
                )
            evidence_ids = tuple(
                _safe_identifier(item, "evidence_ids item") for item in raw_evidence
            )
            items.append(
                BriefingItem(
                    title=title,
                    summary=summary,
                    evidence_ids=evidence_ids,
                )
            )
        locale = body.get("locale")
        if locale is not None:
            locale = _plain_text(locale, "locale", max_length=16)
        try:
            briefing = voice_briefings.build_briefing(
                actor,
                briefing_id=briefing_id,
                items=items,
                locale=locale,
                transport=None,
                now=_now(),
            )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The voice briefing script could not be built.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        data = briefing.to_dict()
        data["tenant"] = _tenant(actor)
        data["status"] = "refused" if briefing.refusal is not None else "ok"
        data["deterministic_offline"] = True
        data["tts_network_called"] = False
        return data

    @router.post("/api/enterprise/v1/ingestion/transcripts")
    async def ingestion_transcripts(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        if actor.actor_type not in ("staff", "service"):
            raise ApiError(
                "FORBIDDEN",
                "Meeting transcripts require a staff or service session.",
                status_code=403,
            )
        body = await _json_body(request)
        transcript_id = _safe_identifier(body.get("transcript_id"), "transcript_id")
        meeting_id = _safe_identifier(body.get("meeting_id"), "meeting_id")
        raw_segments = body.get("segments")
        if not isinstance(raw_segments, list) or not raw_segments:
            raise ApiError(
                "INVALID_REQUEST",
                "segments must be a non-empty list of transcript segments.",
                status_code=422,
            )
        segments: list[TranscriptSegment] = []
        for row in raw_segments:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each transcript segment must be a JSON object.",
                    status_code=422,
                )
            segment_id = _safe_identifier(row.get("segment_id"), "segment_id")
            speaker = row.get("speaker", "unknown")
            text = row.get("text")
            at = row.get("at", "")
            if not isinstance(speaker, str) or not isinstance(text, str) or not isinstance(at, str):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each transcript segment needs text speaker and text fields.",
                    status_code=422,
                )
            segments.append(
                TranscriptSegment(
                    segment_id=segment_id,
                    speaker=_scrub(speaker)[:120],
                    text=text,
                    at=at[:64],
                )
            )
        try:
            result = transcripts.ingest(
                actor,
                transcript_id=transcript_id,
                meeting_id=meeting_id,
                segments=segments,
                now=_now(),
            )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The meeting transcript could not be processed.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        data = result.to_dict()
        data["tenant"] = _tenant(actor)
        data["proposals_only"] = True
        data["direct_writes"] = False
        data["status"] = "quarantined" if result.quarantined else "proposals_only"
        return data

    @router.post(
        "/api/enterprise/v1/ingestion/transcripts/{transcript_id}/proposals/{proposal_id}/stage"
    )
    async def ingestion_stage_transcript_proposal(
        transcript_id: str, proposal_id: str, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request, optional=True)
        transcript_ref = _safe_identifier(transcript_id, "transcript_id")
        proposal_ref = _safe_identifier(proposal_id, "proposal_id")
        now = _now()
        expires_at = now + timedelta(hours=8)
        if body.get("expires_at") is not None:
            raw_expiry = _plain_text(body.get("expires_at"), "expires_at", max_length=64)
            try:
                expires_at = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
            except ValueError:
                raise ApiError(
                    "INVALID_REQUEST",
                    "expires_at must be an ISO 8601 date and time with a timezone.",
                    status_code=422,
                ) from None
            if expires_at.tzinfo is None:
                raise ApiError(
                    "INVALID_REQUEST",
                    "expires_at must include a timezone.",
                    status_code=422,
                )
        try:
            approval = transcripts.stage_proposal(
                actor,
                transcript_id=transcript_ref,
                proposal_id=proposal_ref,
                approvals=approvals,
                expires_at=expires_at,
                now=now,
            )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The transcript proposal could not be staged for approval.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        return {
            "status": "staged",
            "tenant": _tenant(actor),
            "approval": approval.to_dict(),
            "executed": False,
            "message": (
                "The transcript proposal was staged for named-human Gate approval. "
                "Nothing has been created or sent automatically."
            ),
        }

    @router.post("/api/enterprise/v1/ingestion/documents")
    async def ingestion_documents(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        if actor.actor_type not in ("staff", "service"):
            raise ApiError(
                "FORBIDDEN",
                "Document ingestion requires a staff or service session.",
                status_code=403,
            )
        body = await _json_body(request)
        document_id = _safe_identifier(body.get("document_id"), "document_id")
        kind = _plain_text(body.get("kind"), "kind", max_length=64)
        if kind not in ALLOWED_DOCUMENT_KINDS:
            raise ApiError(
                "INVALID_REQUEST",
                "Document kind must be attendance_sheet or clinic_form.",
                status_code=422,
            )
        filename = _plain_text(body.get("filename"), "filename", max_length=255)
        content_b64 = _plain_text(body.get("content_base64"), "content_base64", max_length=_MAX_BASE64_LENGTH)
        declared_type = body.get("media_type")
        if declared_type is not None:
            declared_type = _plain_text(declared_type, "media_type", max_length=100)
        try:
            raw_bytes = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(
                "INVALID_REQUEST",
                "The document content must be valid base64 text.",
                status_code=422,
            ) from None
        validation = validate_upload(
            filename,
            raw_bytes,
            declared_content_type=declared_type,
            max_bytes=MAX_UPLOAD_BYTES,
        )
        now = _now()
        if not validation.accepted:
            digest = hashlib.sha256(raw_bytes).hexdigest()
            rejected_uploads.setdefault(
                (actor.group_id, actor.school_id), []
            ).append(
                {
                    "document_id": document_id,
                    "kind": kind,
                    "sha256": digest,
                    "size_bytes": len(raw_bytes),
                    "status": "quarantined_rejected",
                    "code": validation.code,
                    "message": validation.message,
                    "findings": [finding.to_dict() for finding in validation.findings],
                    "uploaded_by": actor.actor_id,
                    "uploaded_at": now.isoformat(),
                }
            )
            raise ApiError(
                validation.code,
                validation.message,
                status_code=422,
                details=[finding.to_dict() for finding in validation.findings],
            )
        detected_type = validation.detected_type or ""
        if detected_type not in ALLOWED_MEDIA_TYPES:
            raise ApiError(
                "TYPE_NOT_ALLOWED",
                "That document type is accepted for general upload checks but not for "
                "school document ingestion. Upload a PDF, JPEG or PNG.",
                status_code=422,
            )
        try:
            document = documents.ingest(
                actor,
                document_id=document_id,
                kind=kind,
                media_type=detected_type,
                content=raw_bytes,
                now=now,
            )
            if document.status == "quarantined":
                document = documents.extract(
                    actor,
                    document_id,
                    extractor=text_extractor,
                    now=now,
                )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The document could not be quarantined for review.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        data = document.to_dict()
        data["tenant"] = _tenant(actor)
        data["upload_validation"] = validation.to_dict()
        data["proposals_only"] = True
        data["direct_writes"] = False
        data["status"] = document.status
        if document.status == "awaiting_human_verification":
            data["next_step"] = (
                "A different named reviewer must verify the extracted fields before "
                "any import is staged for Gate approval."
            )
        return data

    @router.post("/api/enterprise/v1/ingestion/documents/{document_id}/verify")
    async def ingestion_verify_document(document_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        document_ref = _safe_identifier(document_id, "document_id")
        body = await _json_body(request)
        raw_decisions = body.get("decisions")
        if not isinstance(raw_decisions, list) or not raw_decisions:
            raise ApiError(
                "INVALID_REQUEST",
                "decisions must be a non-empty list of field decisions.",
                status_code=422,
            )
        decisions: list[dict[str, Any]] = []
        for row in raw_decisions:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each verification decision must be a JSON object.",
                    status_code=422,
                )
            decisions.append(
                {
                    "field": row.get("field"),
                    "value": row.get("value"),
                    "accepted": row.get("accepted"),
                }
            )
        stage_import = body.get("stage_import", True)
        if not isinstance(stage_import, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "stage_import must be true or false.",
                status_code=422,
            )
        now = _now()
        try:
            document = documents.verify(
                actor, document_ref, decisions=decisions, now=now
            )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The document could not be verified by this reviewer.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        approval: Optional[Approval] = None
        if stage_import and document.status == "verified_for_gate":
            try:
                approval = documents.stage_import(
                    actor,
                    document_ref,
                    approvals=approvals,
                    expires_at=now + timedelta(hours=8),
                    now=now,
                )
            except VoiceIngestionError as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="The verified document import could not be staged for approval.",
                    fallback_code="VOICE_INGESTION_ERROR",
                ) from exc
        return {
            "status": "verified_for_gate",
            "tenant": _tenant(actor),
            "document": document.to_dict(),
            "dual_control": {
                "uploader_id": document.uploaded_by,
                "verifier_id": document.verifier_id,
                "distinct_reviewers": document.uploaded_by != document.verifier_id,
            },
            "import_approval": approval.to_dict() if approval is not None else None,
            "executed": False,
            "direct_writes": False,
            "message": (
                "The document is verified and the import is staged for Gate approval. "
                "No school record has been written."
                if approval is not None
                else "The document is verified. No import has been executed."
            ),
        }

    @router.post("/api/enterprise/v1/ingestion/documents/{document_id}/stage-import")
    async def ingestion_stage_document_import(
        document_id: str, request: Request
    ) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        document_ref = _safe_identifier(document_id, "document_id")
        body = await _json_body(request, optional=True)
        now = _now()
        expires_at = now + timedelta(hours=8)
        if body.get("expires_at") is not None:
            raw_expiry = _plain_text(body.get("expires_at"), "expires_at", max_length=64)
            try:
                expires_at = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
            except ValueError:
                raise ApiError(
                    "INVALID_REQUEST",
                    "expires_at must be an ISO 8601 date and time with a timezone.",
                    status_code=422,
                ) from None
            if expires_at.tzinfo is None:
                raise ApiError(
                    "INVALID_REQUEST",
                    "expires_at must include a timezone.",
                    status_code=422,
                )
        try:
            approval = documents.stage_import(
                actor,
                document_ref,
                approvals=approvals,
                expires_at=expires_at,
                now=now,
            )
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The document import could not be staged for Gate approval.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        return {
            "status": "staged",
            "tenant": _tenant(actor),
            "approval": approval.to_dict(),
            "executed": False,
            "message": (
                "The document import was staged for Gate approval. "
                "No school record has been written."
            ),
        }

    @router.get("/api/enterprise/v1/ingestion/queue")
    def ingestion_queue(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        if actor.actor_type not in ("staff", "service"):
            raise ApiError(
                "FORBIDDEN",
                "The ingestion queue requires a staff or service session.",
                status_code=403,
            )
        try:
            docs = documents.quarantined(actor)
        except VoiceIngestionError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The ingestion queue could not be read for this school.",
                fallback_code="VOICE_INGESTION_ERROR",
            ) from exc
        document_rows = [document.to_dict() for document in docs]
        rejected = list(rejected_uploads.get((actor.group_id, actor.school_id), []))
        pending = sum(
            1
            for document in docs
            if document.status
            in ("quarantined", "awaiting_human_verification", "quarantined_injection")
        )
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "documents": document_rows,
            "rejected_uploads": rejected,
            "pending_review_count": pending,
            "direct_writes": False,
        }

    # ------------------------------------------------------------------
    # GCC regions, dialects, regulators, partners, residency
    # ------------------------------------------------------------------

    @router.get("/api/enterprise/v1/gcc/regions")
    def gcc_regions(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        regions = []
        for code in SUPPORTED_COUNTRIES:
            profile = COUNTRY_PROFILES[code]
            regions.append(
                {
                    "country_code": code,
                    "timezone": profile["timezone"],
                    "locale": profile["locale"],
                    "dialect": profile["dialect"],
                    "calendar": profile["calendar"],
                    "school_days": list(profile["school_days"]),
                    "weekend_days": list(profile["weekend_days"]),
                    "curfew_start": profile["curfew_start"],
                    "curfew_end": profile["curfew_end"],
                    "currency": profile["currency"],
                    "residency_region": profile["residency_region"],
                    "data_regions": list(profile["data_regions"]),
                    "regulator_ids": list(profile["regulator_ids"]),
                }
            )
        current_config: Optional[dict[str, Any]] = None
        try:
            current_config = regional_config.config(
                actor, school_id=actor.school_id, now=_now()
            ).to_dict()
        except (GccError, TenantViolation):
            current_config = None
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "regions": regions,
            "current_school_config": current_config,
            "note": (
                "Country profiles are configurable defaults, not hardcoded assumptions; "
                "each school selects and may override its profile."
            ),
        }

    @router.get("/api/enterprise/v1/gcc/dialects")
    def gcc_dialects(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        dialects = list(supported_dialects())
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "supported_dialects": dialects,
            "profiles": [dialect_profile(dialect) for dialect in dialects],
            "note": "Dialect fallbacks are configured contracts; native review remains required.",
        }

    @router.get("/api/enterprise/v1/gcc/regulators")
    def gcc_regulators(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        country_code = request.query_params.get("country_code")
        if country_code is not None:
            country_code = country_code.strip().upper()
            if country_code not in COUNTRY_PROFILES:
                raise ApiError(
                    "INVALID_REQUEST",
                    "That country code is not a configured GCC profile.",
                    status_code=422,
                )
        countries = (country_code,) if country_code else SUPPORTED_COUNTRIES
        registered_by_id: dict[str, Any] = {}
        for code in countries:
            for connector in regulators.connectors_for_country(code):
                registered_by_id[connector.regulator_id] = connector
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for code in countries:
            for regulator_id in COUNTRY_PROFILES[code]["regulator_ids"]:
                if regulator_id in seen:
                    continue
                seen.add(regulator_id)
                connector = registered_by_id.get(regulator_id)
                if connector is None:
                    rows.append(
                        {
                            "regulator_id": regulator_id,
                            "country_code": code,
                            "status": "not-provisioned",
                            "provisioned": False,
                            "credential_reference": "env-name-only-when-configured",
                            "document_namespaces": [],
                            "live_network_called": False,
                            "detail": (
                                "No regulator connector is registered in this deployment; "
                                "no live policy fetch is attempted."
                            ),
                        }
                    )
                else:
                    rows.append(
                        {
                            "regulator_id": connector.regulator_id,
                            "country_code": connector.country_code,
                            "display_name": connector.display_name,
                            "status": "configured-not-verified",
                            "provisioned": False,
                            "base_url": connector.base_url,
                            "credential_reference": {
                                "token_env_name": connector.token_env_name
                            },
                            "document_namespaces": list(connector.document_namespaces),
                            "live_network_called": False,
                        }
                    )
        for regulator_id, connector in sorted(registered_by_id.items()):
            if regulator_id in seen:
                continue
            rows.append(
                {
                    "regulator_id": connector.regulator_id,
                    "country_code": connector.country_code,
                    "display_name": connector.display_name,
                    "status": "configured-not-verified",
                    "provisioned": False,
                    "base_url": connector.base_url,
                    "credential_reference": {"token_env_name": connector.token_env_name},
                    "document_namespaces": list(connector.document_namespaces),
                    "live_network_called": False,
                }
            )
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "regulators": rows,
            "status": "not-provisioned" if all(not row["provisioned"] for row in rows) else "configured",
            "live_network": False,
            "credential_handling": (
                "Environment-variable references only; secret values are never read or returned."
            ),
        }

    @router.get("/api/enterprise/v1/gcc/partners")
    def gcc_partners(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        country_code = request.query_params.get("country_code")
        if country_code is not None:
            country_code = country_code.strip().upper()
            if country_code not in COUNTRY_PROFILES:
                raise ApiError(
                    "INVALID_REQUEST",
                    "That country code is not a configured GCC profile.",
                    status_code=422,
                )
        verified_raw = request.query_params.get("verified_only", "false").strip().lower()
        if verified_raw in ("true", "1", "yes"):
            verified_only = True
        elif verified_raw in ("false", "0", "no", ""):
            verified_only = False
        else:
            raise ApiError(
                "INVALID_REQUEST",
                "verified_only must be true or false.",
                status_code=422,
            )
        try:
            records = partners.partners(
                actor, country_code=country_code, verified_only=verified_only
            )
        except GccError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The partner directory could not be read for your group.",
                fallback_code="GCC_ERROR",
            ) from exc
        return {
            "generated_at": _now().isoformat(),
            "group_id": actor.group_id,
            "partners": [dict(record) for record in records],
            "status": "not-provisioned" if not records else "registered",
            "note": (
                "Partner records are tenant-scoped and contain environment-variable "
                "references only, never credential values."
            ),
        }

    @router.get("/api/enterprise/v1/gcc/residency")
    def gcc_residency(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        country_code = request.query_params.get("country_code")
        if country_code is not None:
            code = country_code.strip().upper()
            if code not in COUNTRY_PROFILES:
                raise ApiError(
                    "INVALID_REQUEST",
                    "That country code is not a configured GCC profile.",
                    status_code=422,
                )
            try:
                options = dict(residency_options(code))
            except GccError as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="Residency options are not available for that country.",
                    fallback_code="GCC_ERROR",
                ) from exc
            options["provisioned"] = False
            return {
                "generated_at": _now().isoformat(),
                "tenant": _tenant(actor),
                "residency": options,
                "live_network": False,
                "note": (
                    "Residency options are deployment contracts; real cloud regions "
                    "and local GPU nodes remain external gates."
                ),
            }
        rows = []
        for code in SUPPORTED_COUNTRIES:
            options = dict(residency_options(code))
            options["provisioned"] = False
            rows.append(options)
        return {
            "generated_at": _now().isoformat(),
            "tenant": _tenant(actor),
            "countries": rows,
            "status": "not-provisioned",
            "live_network": False,
            "note": (
                "Residency options are deployment contracts; real cloud regions "
                "and local GPU nodes remain external gates."
            ),
        }

    # ------------------------------------------------------------------
    # Local inference status and synthetic route evaluation
    # ------------------------------------------------------------------

    @router.get("/api/enterprise/v1/local-inference/status")
    def local_inference_status(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        try:
            config = ResidencyConfig()
            profile = dict(residency_profile(config))
        except Exception as exc:
            raise _service_api_error(
                exc,
                fallback_message="Local inference status is not configured in this deployment.",
                fallback_code="NOT_CONFIGURED",
            ) from exc
        profile.update(
            {
                "tenant": _tenant(actor),
                "status": "not-provisioned",
                "implementation_status": "synthetic-not-provisioned",
                "provisioned": False,
                "local_node": "not-provisioned",
                "local_endpoint_configured": False,
                "credentials_configured": False,
                "credential_reference_policy": (
                    "Environment-variable names only; no secret values are read or returned."
                ),
                "offline_mode": "on" if settings.llm_external_off else "configured-by-env-runtime",
                "network_calls_made": False,
            }
        )
        return profile

    @router.post("/api/enterprise/v1/local-inference/evaluate")
    async def local_inference_evaluate(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        _require_staff(actor)
        body = await _json_body(request)
        for key in ("live", "run_live", "endpoint", "base_url", "credentials", "provisioned"):
            if key in body and body.get(key) not in (None, False, ""):
                raise ApiError(
                    "NOT_CONFIGURED",
                    "Local inference is not provisioned in this deployment, so no live "
                    "evaluation can run. Send synthetic samples for an offline route evaluation.",
                    status_code=503,
                )
        raw_samples = body.get("samples")
        if not isinstance(raw_samples, list) or not raw_samples:
            raise ApiError(
                "INVALID_REQUEST",
                "Send at least one synthetic evaluation sample.",
                status_code=422,
            )
        samples: list[InferenceSample] = []
        for row in raw_samples:
            if not isinstance(row, Mapping):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each evaluation sample must be a JSON object.",
                    status_code=422,
                )
            route = _plain_text(row.get("route"), "route", max_length=32)
            task_class = _plain_text(row.get("task_class"), "task_class", max_length=64)
            latency_ms = row.get("latency_ms")
            cost_usd = row.get("cost_usd", 0.0)
            quality_score = row.get("quality_score")
            residency_ok = row.get("residency_ok")
            if (
                isinstance(latency_ms, bool)
                or not isinstance(latency_ms, (int, float))
                or isinstance(cost_usd, bool)
                or not isinstance(cost_usd, (int, float))
                or isinstance(quality_score, bool)
                or not isinstance(quality_score, (int, float))
                or not isinstance(residency_ok, bool)
            ):
                raise ApiError(
                    "INVALID_REQUEST",
                    "Each sample needs numeric latency_ms, cost_usd, quality_score and "
                    "a boolean residency_ok.",
                    status_code=422,
                )
            try:
                samples.append(
                    InferenceSample(
                        route=route,
                        task_class=task_class,
                        latency_ms=float(latency_ms),
                        cost_usd=float(cost_usd),
                        quality_score=float(quality_score),
                        residency_ok=residency_ok,
                    )
                )
            except Exception as exc:
                raise _service_api_error(
                    exc,
                    fallback_message="An evaluation sample is invalid.",
                    fallback_code="INVALID_REQUEST",
                ) from exc
        try:
            result = evaluate_inference_routes(samples)
        except ResidencyRoutingError as exc:
            raise _service_api_error(
                exc,
                fallback_message="The synthetic route evaluation failed validation.",
                fallback_code="INVALID_REQUEST",
            ) from exc
        result.update(
            {
                "tenant": _tenant(actor),
                "provisioned": False,
                "offline": True,
                "live_network_called": False,
                "note": (
                    "Synthetic offline route comparison only; no local GPU or external "
                    "provider was called and no credentials were used."
                ),
            }
        )
        return result

    # ------------------------------------------------------------------
    # Feature flags / controls
    # ------------------------------------------------------------------

    @router.get("/api/enterprise/v1/controls/features")
    def controls_features(request: Request) -> dict[str, Any]:
        actor = _actor(request)
        _guard_query(request)
        now = _now()
        try:
            tenant_flags = controls.flags(actor, now=now)
        except TenantControlsError as exc:
            raise _service_api_error(
                exc,
                fallback_message="Feature flags could not be read for this school.",
                fallback_code="TENANT_CONTROLS_ERROR",
            ) from exc
        settings_flags = {name: name in settings.feature_flags for name in FEATURE_FLAG_NAMES}
        effective = {
            name: bool(settings_flags.get(name, False) or tenant_flags.get(name, False))
            for name in FEATURE_FLAG_NAMES
        }
        return {
            "generated_at": now.isoformat(),
            "tenant": _tenant(actor),
            "flags": effective,
            "defaults": {name: False for name in FEATURE_FLAG_NAMES},
            "settings_flags": dict(settings_flags),
            "tenant_flags": {name: bool(tenant_flags.get(name, False)) for name in FEATURE_FLAG_NAMES},
            "mutation": (
                "Feature flags change only through POST /api/enterprise/v1/admin/feature-flag, "
                "which stages a dual-approved admin change and never applies it directly."
            ),
        }

    return router
