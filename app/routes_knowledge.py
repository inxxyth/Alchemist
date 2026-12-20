"""Phase 5 P5.6 lane C — policy, memory/graph, proactive and comms routes.

Route factory mounted under ``/api/enterprise/v1/*``.  Every handler derives
identity and tenant only from ``request.state.auth_actor`` (via
``current_actor``), never from request fields.  Services default to safe,
offline in-memory instances and can be injected through ``request.app.state``
for tests or host wiring:

- ``knowledge_policy_client`` / ``policy_client`` (PolicyMCPClient)
- ``knowledge_memory`` / ``memory_service`` (MemoryService)
- ``knowledge_graph`` / ``school_graph`` (SchoolKnowledgeGraph)
- ``knowledge_audit`` / ``audit`` (AuditLog)
- ``knowledge_approvals`` / ``approvals`` (ApprovalService)
- ``knowledge_proactive`` / ``proactive_pipeline`` (ProactivePipeline)
- ``knowledge_comms`` / ``comms`` (mapping/object with audit, approvals,
  dispatcher, disclosure, ledger, messaging, inbound, conversations and
  optional recipients directory)
- ``knowledge_comms_recipients`` (mapping family_id -> tuple[Recipient, ...])

No policy content, student facts or fake signals are bundled here.  Refusals
are plain-language envelopes; direct sends and unapproved deletes never occur.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Optional, Sequence

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.pii import scrub_record, scrub_text
from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from app.auth_middleware import current_actor
from app.config import Settings
from app.durable_memory import PgMemoryGraphStore
from app.errors import ApiError, refusal_payload
from app.repositories import RepositoryError
from app.proactive_runtime import (
    ProactiveRuntime,
    dataset_supports_actor,
    get_runtime_for_app,
)
from domain_engines.comms.parent_messaging import (
    CommsError,
    InboundReplyService,
    ParentMessagingService,
    ReceiptLedger,
)
from domain_engines.comms.voice_ingestion import (
    ParentConversationService,
    _PROMPT_INJECTION_RE,
)
from domain_engines.knowledge.policy_mcp import (
    Citation,
    PolicyAuthError,
    PolicyMCPClient,
    SnapshotStore,
)
from domain_engines.memory.graph import GraphError, SchoolKnowledgeGraph
from domain_engines.memory.service import MEMORY_STORES, MemoryService
from domain_engines.proactive.engine import (
    CaseState,
    CaseTransitionError,
    ProactiveError,
    SchoolCalendarConfig,
)
from domain_engines.proactive.extended_sentinels import ProactivePipeline
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalService, GateError
from gate.audit import AuditLog
from gate.disclosure import DisclosureService, OutboundRequest, Recipient
from gate.outbox import OutboxDispatcher

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CHANNEL_ALIASES = {
    "email": "gmail",
    "gmail": "gmail",
    "outlook": "outlook",
    "whatsapp": "whatsapp_business",
    "whatsapp_business": "whatsapp_business",
}
_STORE_DESCRIPTIONS = {
    "working_episodic": "Short-lived working notes for an active task or session.",
    "staff_profile": "Private staff preferences; visible only to their owner.",
    "organizational": "School operating knowledge with provenance and ACL tags.",
    "procedural_skills": "Approved procedures and skills, never student facts.",
    "policy_evidence_cache": "Cached policy evidence with source and revision.",
}


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) and value else "req_unavailable"


def _refusal_response(
    request: Request, envelope: RefusalEnvelope, *, status_code: int = 422
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=refusal_payload(envelope, _request_id(request)),
    )


def _plain_refusal(
    code: str,
    *,
    missing: Sequence[str] = (),
    next_steps: Sequence[str] = (),
    locale: str = "en",
) -> RefusalEnvelope:
    return refuse(
        code,
        missing=tuple(missing),
        next_steps=tuple(next_steps),
        locale=locale,
    )


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 1}


class _UnconfiguredPolicyTransport:
    """Offline default: no live Policy MCP source is configured."""

    def fetch(self, document_id: str, *, timeout: float) -> None:
        _ = (document_id, timeout)
        raise PolicyAuthError("Policy MCP is not configured in this deployment.")


class _EmptyProactiveDataset:
    """Clean, empty dataset for a tenant: sentinels emit nothing."""

    def __init__(self, group_id: str, school_id: str) -> None:
        self.group_id = group_id
        self.school_id = school_id
        self.attendance_events: tuple[Any, ...] = ()
        self.assessments: tuple[Any, ...] = ()
        self.clinic_visits: tuple[Any, ...] = ()
        self.consents: tuple[Any, ...] = ()
        self.fee_invoices: tuple[Any, ...] = ()
        self.grades: tuple[Any, ...] = ()
        self.sections: tuple[Any, ...] = ()
        self.students: tuple[Any, ...] = ()
        self.staff: tuple[Any, ...] = ()
        self.sync_status: tuple[Any, ...] = ()
        self.markers: dict[str, Any] = {}

    def school_ids(self) -> set[str]:
        return {self.school_id}


def build_knowledge_router(
    settings: Settings,
    *,
    clock: Callable[[], datetime] | None = None,
    gate_state: Any = None,
) -> APIRouter:
    """Build the P5.6 lane C router sharing Gate services when supplied."""
    # Flags/auth are enforced by middleware; this lane has no feature flag.
    resolved_clock: Callable[[], datetime] = clock or (
        lambda: datetime.now(timezone.utc)
    )
    router = APIRouter(tags=["knowledge", "memory", "proactive", "comms"])

    # Shared Gate services when mounted in the app; per-router defaults keep
    # isolated route tests offline and in-memory.
    shared_audit = getattr(gate_state, "audit", None) if gate_state is not None else None
    default_audit = (
        shared_audit if isinstance(shared_audit, AuditLog) else AuditLog(clock=resolved_clock)
    )
    default_secret = secrets.token_urlsafe(32)
    shared_approvals = (
        getattr(gate_state, "approvals", None) if gate_state is not None else None
    )
    default_approvals = (
        shared_approvals
        if isinstance(shared_approvals, ApprovalService)
        else ApprovalService(
            audit=default_audit, signing_secret=default_secret, clock=resolved_clock
        )
    )
    shared_dispatcher = (
        getattr(gate_state, "outbox", None) if gate_state is not None else None
    )
    default_dispatcher = (
        shared_dispatcher
        if isinstance(shared_dispatcher, OutboxDispatcher)
        else OutboxDispatcher(
            approvals=default_approvals,
            audit=default_audit,
            signing_secret=default_secret,
            clock=resolved_clock,
        )
    )
    default_policy_client = PolicyMCPClient(
        _UnconfiguredPolicyTransport(),
        store=SnapshotStore(),
        clock=resolved_clock,
    )
    default_graph = SchoolKnowledgeGraph(audit=default_audit, clock=resolved_clock)
    default_memory = MemoryService(
        audit=default_audit,
        clock=resolved_clock,
        approvals=default_approvals,
        graph=default_graph,
    )
    default_memory_store = (
        PgMemoryGraphStore(
            getattr(settings, "database_url", None), clock=resolved_clock
        )
        if getattr(settings, "database_url", None)
        else None
    )
    hydrated_memory_tenants: set[tuple[int, str, str]] = set()
    hydrated_memory_lock = threading.Lock()
    default_disclosure = DisclosureService(
        audit=default_audit, policies={}, clock=resolved_clock
    )
    default_ledger = ReceiptLedger(audit=default_audit, clock=resolved_clock)
    default_messaging = ParentMessagingService(
        audit=default_audit,
        approvals=default_approvals,
        dispatcher=default_dispatcher,
        disclosure=default_disclosure,
        ledger=default_ledger,
        clock=resolved_clock,
    )
    default_inbound = InboundReplyService(audit=default_audit, clock=resolved_clock)
    default_conversations = ParentConversationService(
        audit=default_audit,
        inbound=default_inbound,
        messaging=default_messaging,
        clock=resolved_clock,
    )
    default_comms = SimpleNamespace(
        audit=default_audit,
        approvals=default_approvals,
        dispatcher=default_dispatcher,
        disclosure=default_disclosure,
        ledger=default_ledger,
        messaging=default_messaging,
        inbound=default_inbound,
        conversations=default_conversations,
        recipients={},
    )
    default_pipelines: dict[tuple[str, str], ProactivePipeline] = {}
    last_runs: dict[tuple[str, str], Any] = {}

    def _now() -> datetime:
        ts = resolved_clock()
        if ts.tzinfo is None:
            raise ApiError(
                "INTERNAL_ERROR",
                "The service clock is not configured correctly. Contact support with the request ID.",
                status_code=500,
            )
        return ts

    def _actor(request: Request) -> ActorContext:
        actor = current_actor(request)
        if actor is None:
            raise ApiError(
                "AUTH_REQUIRED", "Sign in to continue.", status_code=401
            )
        return actor

    def _state_value(request: Request, *names: str) -> Any:
        state = request.app.state
        for name in names:
            candidate = getattr(state, name, None)
            if candidate is not None:
                return candidate
        return None

    def _policy_client(request: Request) -> PolicyMCPClient:
        candidate = _state_value(
            request, "knowledge_policy_client", "policy_client", "policy_mcp_client"
        )
        return candidate if candidate is not None else default_policy_client

    def _audit(request: Request) -> AuditLog:
        candidate = _state_value(request, "knowledge_audit", "audit")
        return candidate if candidate is not None else default_audit

    def _approvals(request: Request) -> ApprovalService:
        candidate = _state_value(request, "knowledge_approvals", "approvals")
        return candidate if candidate is not None else default_approvals

    def _memory(request: Request) -> MemoryService:
        candidate = _state_value(request, "knowledge_memory", "memory_service")
        return candidate if candidate is not None else default_memory

    def _graph(request: Request) -> SchoolKnowledgeGraph:
        candidate = _state_value(request, "knowledge_graph", "school_graph")
        return candidate if candidate is not None else default_graph

    def _memory_store(request: Request) -> PgMemoryGraphStore | None:
        candidate = _state_value(request, "knowledge_memory_store", "memory_store")
        if candidate is not None:
            return candidate
        return default_memory_store

    def _memory_store_error() -> ApiError:
        return ApiError(
            "SERVICE_UNAVAILABLE",
            "The school memory and graph could not be reached. Try again in a moment.",
            status_code=503,
        )

    def _hydrate_once(
        store: PgMemoryGraphStore | None,
        memory: MemoryService,
        graph: SchoolKnowledgeGraph,
        actor: ActorContext,
    ) -> None:
        if store is None:
            return
        key = (id(store), actor.group_id, actor.school_id)
        if key in hydrated_memory_tenants:
            return
        with hydrated_memory_lock:
            if key in hydrated_memory_tenants:
                return
            store.hydrate(actor, memory, graph)
            hydrated_memory_tenants.add(key)

    def _ensure_memory_loaded(request: Request, actor: ActorContext) -> None:
        try:
            _hydrate_once(
                _memory_store(request),
                _memory(request),
                _graph(request),
                actor,
            )
        except RepositoryError as exc:
            raise _memory_store_error() from exc

    def _ensure_default_memory_loaded(actor: ActorContext) -> None:
        _hydrate_once(default_memory_store, default_memory, default_graph, actor)

    def _comms(request: Request) -> SimpleNamespace:
        bundle = _state_value(request, "knowledge_comms", "comms")
        if bundle is None:
            return default_comms
        if isinstance(bundle, Mapping):
            def pick(key: str, fallback: Any) -> Any:
                return bundle.get(key, fallback)
        else:
            def pick(key: str, fallback: Any) -> Any:
                return getattr(bundle, key, fallback)
        return SimpleNamespace(
            audit=pick("audit", default_comms.audit),
            approvals=pick("approvals", default_comms.approvals),
            dispatcher=pick("dispatcher", default_comms.dispatcher),
            disclosure=pick("disclosure", default_comms.disclosure),
            ledger=pick("ledger", default_comms.ledger),
            messaging=pick("messaging", default_comms.messaging),
            inbound=pick("inbound", default_comms.inbound),
            conversations=pick("conversations", default_comms.conversations),
            recipients=pick(
                "recipients",
                _state_value(request, "knowledge_comms_recipients") or {},
            ),
        )

    def _recipients_directory(request: Request, comms: SimpleNamespace) -> Any:
        explicit = _state_value(request, "knowledge_comms_recipients")
        if explicit is not None:
            return explicit
        return comms.recipients

    def _find_verified_recipient(
        directory: Any,
        *,
        actor: ActorContext,
        family_id: str,
        recipient_ids: Optional[Sequence[str]] = None,
    ) -> Optional[Recipient]:
        if callable(directory):
            entries = directory(family_id)
        elif isinstance(directory, Mapping):
            entries = directory.get(family_id, ())
        else:
            entries = ()
        wanted = set(recipient_ids or ())
        for item in entries or ():
            if not isinstance(item, Recipient):
                continue
            if item.group_id != actor.group_id or item.school_id != actor.school_id:
                continue
            if item.family_id != family_id:
                continue
            if wanted and item.recipient_id not in wanted:
                continue
            if not item.verified or item.recipient_type == "staff":
                continue
            return item
        return None

    def _pipeline_for(request: Request, actor: ActorContext) -> ProactivePipeline:
        injected = _state_value(request, "knowledge_proactive", "proactive_pipeline")
        if injected is not None:
            if callable(injected) and not isinstance(injected, ProactivePipeline):
                return injected(actor)
            return injected
        dataset = getattr(request.app.state, "workspace_dataset", None)
        runtime = getattr(request.app.state, "proactive_runtime", None)
        if dataset_supports_actor(dataset, actor):
            if not isinstance(runtime, ProactiveRuntime):
                gate_state = getattr(request.app.state, "gate_state", None)
                runtime = get_runtime_for_app(
                    request.app,
                    audit=getattr(gate_state, "audit", None) or _audit(request),
                    approvals=getattr(gate_state, "approvals", None) or _approvals(request),
                    dispatcher=getattr(gate_state, "outbox", None),
                    clock=resolved_clock,
                )
            return runtime.pipeline_for(dataset, actor)
        key = (actor.group_id, actor.school_id)
        pipeline = default_pipelines.get(key)
        if pipeline is None:
            calendar = SchoolCalendarConfig(
                group_id=actor.group_id,
                school_id=actor.school_id,
                timezone=actor.timezone or "Asia/Dubai",
                academic_year="",
                school_days=(0, 1, 2, 3, 4),
                holidays=frozenset(),
                short_days=frozenset(),
                windows=(),
            )
            pipeline = ProactivePipeline(
                dataset=_EmptyProactiveDataset(actor.group_id, actor.school_id),
                calendar=calendar,
                audit=_audit(request),
                clock=resolved_clock,
                approvals=_approvals(request),
            )
            default_pipelines[key] = pipeline
        return pipeline

    def _proactive_store_error(exc: RepositoryError) -> ApiError:
        return ApiError(
            "SERVICE_UNAVAILABLE",
            "The proactive workspace could not reach its saved state. Try again in a moment.",
            status_code=503,
        )

    def _require_pipeline(request: Request, actor: ActorContext) -> ProactivePipeline:
        try:
            return _pipeline_for(request, actor)
        except RepositoryError as exc:
            raise _proactive_store_error(exc) from exc

    def _payload_dict(payload: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        if payload is None:
            return {}
        if not isinstance(payload, Mapping):
            raise ApiError(
                "INVALID_REQUEST",
                "The request body must be a JSON object.",
                status_code=400,
            )
        return dict(payload)

    def _required_text(
        payload: Mapping[str, Any], field: str, *, label: str
    ) -> str:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ApiError(
                "INVALID_REQUEST",
                f"{label} is required for this request.",
                status_code=400,
                details=[{"field": field, "issue": "missing or invalid"}],
            )
        return value.strip()

    def _optional_text(payload: Mapping[str, Any], field: str) -> Optional[str]:
        value = payload.get(field)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ApiError(
                "INVALID_REQUEST",
                f"{field} must be text.",
                status_code=400,
                details=[{"field": field, "issue": "must be text"}],
            )
        return value.strip() or None

    def _parse_iso_datetime(value: Any, *, field: str) -> Optional[datetime]:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ApiError(
                "INVALID_REQUEST",
                f"{field} must be an ISO-8601 timestamp.",
                status_code=400,
                details=[{"field": field, "issue": "must be an ISO-8601 timestamp"}],
            )
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                f"{field} must be an ISO-8601 timestamp.",
                status_code=400,
                details=[{"field": field, "issue": "must be an ISO-8601 timestamp"}],
            ) from exc
        if parsed.tzinfo is None:
            raise ApiError(
                "INVALID_REQUEST",
                f"{field} must include a timezone.",
                status_code=400,
                details=[{"field": field, "issue": "timezone required"}],
            )
        return parsed

    # ------------------------------------------------------------------ policy
    def _policy_response(
        request: Request, payload: Mapping[str, Any]
    ) -> JSONResponse | dict[str, Any]:
        actor = _actor(request)
        ts = _now()
        client = _policy_client(request)
        document_id = _optional_text(payload, "document_id")
        clause_id = _optional_text(payload, "clause_id")
        query = _optional_text(payload, "query") or _optional_text(payload, "topic")
        if document_id is None and not query:
            raise ApiError(
                "INVALID_REQUEST",
                "Provide a policy question, topic or document reference.",
                status_code=400,
            )

        results: list[dict[str, Any]] = []
        if document_id is not None:
            if clause_id is not None:
                answer = client.answer(document_id, clause_id, now=ts)
                if answer.refusal is not None or answer.lookup.snapshot is None:
                    envelope = answer.refusal or _plain_refusal(
                        "POLICY_NOT_FOUND",
                        missing=(f"policy clause {clause_id} in {document_id}",),
                        next_steps=("Check the clause reference with the policy owner",),
                        locale=actor.locale,
                    )
                    return _refusal_response(request, envelope)
                snapshot = answer.lookup.snapshot
                clauses = [answer.clause] if answer.clause is not None else []
                citations = [answer.citation.to_dict()] if answer.citation else []
                results.append(
                    {
                        "lookup_status": answer.lookup.status,
                        "live": bool(answer.lookup.live),
                        "from_cache": bool(answer.lookup.from_cache),
                        "as_of": answer.as_of,
                        "caveat": answer.caveat,
                        "document": {
                            "document_id": snapshot.document_id,
                            "title": snapshot.title,
                            "source": snapshot.source,
                            "revision": snapshot.revision,
                            "effective_date": snapshot.effective_date,
                            "content_hash": snapshot.content_hash,
                            "snapshot_id": snapshot.snapshot_id,
                        },
                        "clauses": [c.to_dict() for c in clauses if c is not None],
                        "citations": citations,
                    }
                )
            else:
                lookup = client.get(document_id, now=ts)
                if lookup.refusal is not None or lookup.snapshot is None:
                    envelope = lookup.refusal or _plain_refusal(
                        "POLICY_MCP_UNAVAILABLE",
                        missing=(f"a valid policy snapshot for {document_id}",),
                        next_steps=("Retry when the live policy service is reachable",),
                        locale=actor.locale,
                    )
                    return _refusal_response(request, envelope)
                snapshot = lookup.snapshot
                q = _tokens(query or "")
                matched_clauses = [
                    c
                    for c in snapshot.clauses
                    if not q
                    or q & _tokens(f"{c.clause_id} {c.heading} {c.text}")
                ]
                if query and not matched_clauses:
                    return _refusal_response(
                        request,
                        _plain_refusal(
                            "POLICY_NOT_FOUND",
                            missing=(
                                f"a matching clause for the policy question in {document_id}",
                            ),
                            next_steps=(
                                "Rephrase the question or ask the policy owner for the clause reference",
                            ),
                            locale=actor.locale,
                        ),
                    )
                citations = [
                    Citation(
                        source=snapshot.source,
                        revision=snapshot.revision,
                        effective_date=snapshot.effective_date,
                        document_id=snapshot.document_id,
                        clause_id=c.clause_id,
                        content_hash=snapshot.content_hash,
                        snapshot_id=snapshot.snapshot_id,
                    ).to_dict()
                    for c in matched_clauses
                ]
                results.append(
                    {
                        "lookup_status": lookup.status,
                        "live": bool(lookup.live),
                        "from_cache": bool(lookup.from_cache),
                        "as_of": lookup.as_of,
                        "caveat": lookup.caveat,
                        "document": {
                            "document_id": snapshot.document_id,
                            "title": snapshot.title,
                            "source": snapshot.source,
                            "revision": snapshot.revision,
                            "effective_date": snapshot.effective_date,
                            "content_hash": snapshot.content_hash,
                            "snapshot_id": snapshot.snapshot_id,
                        },
                        "clauses": [c.to_dict() for c in matched_clauses],
                        "citations": citations,
                    }
                )
        else:
            q = _tokens(query or "")
            snapshots = client.store.snapshots()
            if not snapshots:
                return _refusal_response(
                    request,
                    _plain_refusal(
                        "POLICY_MCP_UNAVAILABLE",
                        missing=(
                            "a configured live Policy MCP source",
                            "a cached policy snapshot for this question",
                        ),
                        next_steps=(
                            "Retry when the live Policy MCP is reachable",
                            "Ask the policy owner to confirm the current policy revision",
                        ),
                        locale=actor.locale,
                    ),
                )
            matched_docs: list[str] = []
            for snapshot in snapshots:
                hay = _tokens(
                    " ".join(
                        [
                            snapshot.document_id,
                            snapshot.title,
                            snapshot.source,
                            *[
                                f"{c.clause_id} {c.heading} {c.text}"
                                for c in snapshot.clauses
                            ],
                        ]
                    )
                )
                if q and not (q & hay):
                    continue
                if snapshot.document_id not in matched_docs:
                    matched_docs.append(snapshot.document_id)
            for doc_id in matched_docs:
                lookup = client.get(doc_id, now=ts)
                if lookup.refusal is not None or lookup.snapshot is None:
                    continue
                snapshot = lookup.snapshot
                clauses = [
                    c
                    for c in snapshot.clauses
                    if not q or q & _tokens(f"{c.clause_id} {c.heading} {c.text}")
                ]
                if not clauses:
                    clauses = list(snapshot.clauses)
                citations = [
                    Citation(
                        source=snapshot.source,
                        revision=snapshot.revision,
                        effective_date=snapshot.effective_date,
                        document_id=snapshot.document_id,
                        clause_id=c.clause_id,
                        content_hash=snapshot.content_hash,
                        snapshot_id=snapshot.snapshot_id,
                    ).to_dict()
                    for c in clauses
                ]
                results.append(
                    {
                        "lookup_status": lookup.status,
                        "live": bool(lookup.live),
                        "from_cache": bool(lookup.from_cache),
                        "as_of": lookup.as_of,
                        "caveat": lookup.caveat,
                        "document": {
                            "document_id": snapshot.document_id,
                            "title": snapshot.title,
                            "source": snapshot.source,
                            "revision": snapshot.revision,
                            "effective_date": snapshot.effective_date,
                            "content_hash": snapshot.content_hash,
                            "snapshot_id": snapshot.snapshot_id,
                        },
                        "clauses": [c.to_dict() for c in clauses],
                        "citations": citations,
                    }
                )
            if not results:
                return _refusal_response(
                    request,
                    _plain_refusal(
                        "POLICY_NOT_FOUND",
                        missing=("a cached policy matching that question",),
                        next_steps=(
                            "Rephrase the question or ask the policy owner for the policy document reference",
                        ),
                        locale=actor.locale,
                    ),
                )

        citations = [c for item in results for c in item["citations"]]
        caveats = [item["caveat"] for item in results if item.get("caveat")]
        return {
            "status": "ok",
            "as_of": ts.isoformat(),
            "live": bool(results) and all(item["live"] for item in results),
            "from_cache": any(item["from_cache"] for item in results),
            "caveat": " ".join(caveats) if caveats else None,
            "documents": [item["document"] for item in results],
            "clauses": [
                {"document_id": item["document"]["document_id"], **clause}
                for item in results
                for clause in item["clauses"]
            ],
            "citations": citations,
            "request_id": _request_id(request),
        }

    @router.post("/api/enterprise/v1/policy/lookup")
    def policy_lookup(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        body = _payload_dict(payload)
        return _policy_response(request, body)

    # ------------------------------------------------------------ graph/memory
    def _graph_query(
        request: Request,
        *,
        node_type: Optional[str],
        domain: Optional[str],
        as_of: Optional[str],
        include_edges: bool = True,
    ) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff role permitted to read the school graph",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        _ensure_memory_loaded(request, actor)
        ts = _now()
        graph = _graph(request)
        try:
            result = graph.query(
                actor,
                node_type=node_type or None,
                domain=domain or None,
                as_of=as_of or None,
                include_edges=include_edges,
            )
        except GraphError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                "The graph filter could not be understood. Check the node type, domain and as-of date.",
                status_code=400,
            ) from exc
        data = result.to_dict()
        source_links = sorted(
            {
                str(item.get("source_ref"))
                for item in (*data.get("nodes", []), *data.get("edges", []))
                if item.get("source_ref")
            }
        )
        empty = not data.get("nodes") and not data.get("edges")
        response = {
            "status": "ok",
            "as_of": as_of or ts.date().isoformat(),
            "generated_at": ts.isoformat(),
            "nodes": data.get("nodes", []),
            "edges": data.get("edges", []),
            "filtered_count": data.get("filtered_count", 0),
            "source_links": source_links,
            "empty": empty,
            "message": (
                "No graph records your role can access match this view."
                if empty
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.get("/api/enterprise/v1/graph/query")
    def graph_query_get(
        request: Request,
        node_type: Optional[str] = None,
        domain: Optional[str] = None,
        as_of: Optional[str] = None,
        include_edges: bool = True,
    ) -> Any:
        return _graph_query(
            request,
            node_type=node_type,
            domain=domain,
            as_of=as_of,
            include_edges=include_edges,
        )

    @router.post("/api/enterprise/v1/graph/query")
    def graph_query_post(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        body = _payload_dict(payload)
        node_type = _optional_text(body, "node_type")
        domain = _optional_text(body, "domain")
        as_of = _optional_text(body, "as_of")
        include_edges = body.get("include_edges", True)
        if not isinstance(include_edges, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "include_edges must be true or false.",
                status_code=400,
            )
        return _graph_query(
            request,
            node_type=node_type,
            domain=domain,
            as_of=as_of,
            include_edges=include_edges,
        )

    @router.post("/api/enterprise/v1/memory/search")
    def memory_search(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        actor = _actor(request)
        if actor.actor_type not in ("staff", "service"):
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff or service role permitted to search memory",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        body = _payload_dict(payload)
        query = _optional_text(body, "query") or ""
        stores_raw = body.get("stores")
        stores: tuple[str, ...] = ()
        if stores_raw is not None:
            if not isinstance(stores_raw, list) or not all(
                isinstance(item, str) for item in stores_raw
            ):
                raise ApiError(
                    "INVALID_REQUEST",
                    "stores must be a list of memory store names.",
                    status_code=400,
                )
            unknown = [s for s in stores_raw if s not in MEMORY_STORES]
            if unknown:
                raise ApiError(
                    "INVALID_REQUEST",
                    "One or more memory store names are not recognised.",
                    status_code=400,
                    details=[{"field": "stores", "issue": "unknown store name"}],
                )
            stores = tuple(stores_raw)
        ts = _now()
        _ensure_memory_loaded(request, actor)
        result = _memory(request).retrieve(
            actor, query=query, stores=stores, now=ts
        )
        entries = [entry.to_dict() for entry in result.entries[:50]]
        source_links = sorted(
            {
                str(entry.get("provenance", {}).get("source_ref"))
                for entry in entries
                if entry.get("provenance", {}).get("source_ref")
            }
        )
        empty = not entries
        message = (
            "No memories your role can access matched that search. Try another term "
            "or ask an administrator to review your access."
            if empty
            else None
        )
        response: dict[str, Any] = {
            "status": "empty" if empty else "ok",
            "as_of": ts.isoformat(),
            "query": query,
            "entries": entries,
            "is_evidence": False,
            "searched_count": result.searched_count,
            "filtered_count": result.filtered_count,
            "acl_filtered_count": result.acl_filtered_count,
            "source_links": source_links,
            "empty": empty,
            "message": message,
            "request_id": _request_id(request),
        }
        if empty:
            response["refusal"] = _plain_refusal(
                "NO_EVIDENCE",
                missing=("an accessible memory matching the search",),
                next_steps=(
                    "Try a different search term",
                    "Ask an administrator whether your role has access to that memory store",
                ),
                locale=actor.locale,
            ).to_dict()
        safe, _ = scrub_record(response)
        return safe

    @router.get("/api/enterprise/v1/memory/summary")
    def memory_summary(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type not in ("staff", "service"):
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff or service role permitted to view memory metadata",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        ts = _now()
        _ensure_memory_loaded(request, actor)
        result = _memory(request).retrieve(actor, query="", now=ts)
        counts = {store: 0 for store in MEMORY_STORES}
        for entry in result.entries:
            counts[entry.store] = counts.get(entry.store, 0) + 1
        stores = [
            {
                "store": store,
                "description": _STORE_DESCRIPTIONS[store],
                "accessible_entry_count": counts.get(store, 0),
                "staff_profile_self_only": store == "staff_profile",
            }
            for store in MEMORY_STORES
        ]
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "stores": stores,
            "total_accessible_entries": sum(counts.values()),
            "empty": sum(counts.values()) == 0,
            "message": (
                "No memory entries are accessible to your role yet."
                if sum(counts.values()) == 0
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.post("/api/enterprise/v1/memory/forget")
    def memory_forget(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        actor = _actor(request)
        body = _payload_dict(payload)
        ts = _now()
        if actor.actor_type != "staff":
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a named staff member to request memory erasure",),
                    next_steps=("Ask a staff member with authority to submit the request",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        if body.get("direct") is True or body.get("force") is True:
            return _refusal_response(
                request,
                _plain_refusal(
                    "GATE_BLOCKED",
                    missing=("a named-human Gate approval for memory erasure",),
                    next_steps=(
                        "Submit a forget request for approval instead of deleting directly",
                    ),
                    locale=actor.locale,
                ),
            )
        subject_ref = _required_text(body, "subject_ref", label="A subject reference")
        lowered = subject_ref.lower()
        if lowered.startswith(("student:", "student_", "syn-stu")):
            raise ApiError(
                "INVALID_REQUEST",
                "Student facts are not stored in memory, so there is nothing to forget for a student reference. Use the school's records erasure process instead.",
                status_code=400,
                details=[{"field": "subject_ref", "issue": "student facts are not memorised"}],
            )
        if lowered.startswith(("policy:", "evidence:")):
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a retention review for policy or evidence records",),
                    next_steps=(
                        "Ask the data protection officer to review retention for policy evidence",
                    ),
                    locale=actor.locale,
                ),
            )
        reason = _optional_text(body, "reason") or "right_to_erasure"
        expires_at = _parse_iso_datetime(body.get("expires_at"), field="expires_at")
        if expires_at is None:
            expires_at = ts + timedelta(hours=24)
        if expires_at <= ts:
            raise ApiError(
                "INVALID_REQUEST",
                "The approval expiry must be in the future.",
                status_code=400,
            )
        approval_payload = {
            "operation": "memory_forget",
            "subject_ref": subject_ref,
            "reason": reason,
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "requested_by": actor.actor_id,
            "requested_by_roles": list(actor.role_ids),
            "requested_by_scopes": list(actor.scopes),
            "deletes_without_approval": False,
        }
        idempotency_seed = f"{actor.group_id}|{actor.school_id}|{subject_ref}|{reason}"
        idempotency_key = "memory-forget-" + hashlib.sha256(
            idempotency_seed.encode("utf-8")
        ).hexdigest()[:24]
        try:
            approval = _approvals(request).stage(
                actor,
                action_type="data_deletion",
                action_class=ActionClass.HIGH_STAKES,
                autonomy_level=AutonomyLevel.L5,
                payload=approval_payload,
                destination="memory://forget",
                recipients=(),
                idempotency_key=idempotency_key,
                expires_at=expires_at,
                recommendation=(
                    f"Stage memory erasure request for {subject_ref} for two named human approvers"
                ),
                risk_notes=(
                    "Nothing is deleted until the Gate approval is executed by named humans.",
                ),
                policy_checks=(
                    {"check": "no_student_facts", "result": "passed"},
                    {"check": "dual_human_approval", "result": "required"},
                ),
                now=ts,
            )
        except GateError as exc:
            raise ApiError(
                "GATE_BLOCKED",
                "The memory erasure request could not be staged for approval. Review the request and try again.",
                status_code=409,
            ) from exc
        response = {
            "status": "pending_approval",
            "subject_ref": subject_ref,
            "deleted": False,
            "receipt": None,
            "approval_id": approval.id,
            "approval_status": approval.status.value,
            "requires_dual_approval": approval.requires_dual_approval,
            "as_of": ts.isoformat(),
            "message": (
                "The memory erasure request has been staged for two named human approvers. "
                "Nothing is deleted until the Gate approval is executed."
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    # ---------------------------------------------------------------- proactive
    def _visible_signal(actor: ActorContext, signal: Any) -> bool:
        if actor.actor_type != "staff":
            return False
        if signal.group_id != actor.group_id or signal.school_id != actor.school_id:
            return False
        roles = tuple(getattr(signal, "role_ids", ()) or ())
        if roles and "all_staff" not in roles and not any(
            role in actor.role_ids for role in roles
        ):
            return False
        section_id = getattr(signal, "section_id", None)
        if actor.has_scope(f"school:{actor.school_id}"):
            return True
        if section_id is not None and actor.has_scope(f"section:{section_id}"):
            return True
        return actor.has_role("principal", "deputy")

    def _visible_case(actor: ActorContext, case: Any) -> bool:
        if actor.actor_type != "staff":
            return False
        if case.group_id != actor.group_id or case.school_id != actor.school_id:
            return False
        if case.owner_actor_id == actor.actor_id or case.owner_role in actor.role_ids:
            return True
        return actor.has_role("principal", "deputy")

    @router.get("/api/enterprise/v1/proactive/signals")
    def proactive_signals(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff role permitted to view proactive signals",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        ts = _now()
        key = (actor.group_id, actor.school_id)
        run = last_runs.get(key)
        dataset = getattr(request.app.state, "workspace_dataset", None)
        runtime = getattr(request.app.state, "proactive_runtime", None)
        if dataset_supports_actor(dataset, actor) and isinstance(runtime, ProactiveRuntime):
            try:
                run = runtime.latest(dataset, actor) or run
            except RepositoryError as exc:
                raise _proactive_store_error(exc) from exc
        signals = []
        if run is not None:
            for signal in getattr(run, "signals", ()) or ():
                if _visible_signal(actor, signal):
                    signals.append(signal.to_dict())
        signals.sort(key=lambda item: item.get("signal_id", ""))
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "signals": signals,
            "empty": not signals,
            "message": (
                "No proactive signals need your attention right now."
                if not signals
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.post("/api/enterprise/v1/proactive/run")
    def proactive_run(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        actor = _actor(request)
        _ = _payload_dict(payload)
        if actor.actor_type not in ("staff", "service"):
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff or service role permitted to run sentinels",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        ts = _now()
        pipeline = _require_pipeline(request, actor)
        try:
            run = pipeline.run(actor, now=ts)
        except TenantViolation:
            return _refusal_response(
                request,
                _plain_refusal(
                    "TENANT_DENIED",
                    missing=("a proactive pipeline scoped to your authenticated school",),
                    next_steps=("Use the session for the school this pipeline belongs to",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        except ProactiveError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                "The proactive sentinel run could not be completed for this school.",
                status_code=400,
            ) from exc
        key = (actor.group_id, actor.school_id)
        if run.signals or run.cases or key not in last_runs:
            last_runs[key] = run
        dataset = getattr(request.app.state, "workspace_dataset", None)
        runtime = getattr(request.app.state, "proactive_runtime", None)
        if (
            dataset_supports_actor(dataset, actor)
            and isinstance(runtime, ProactiveRuntime)
            and pipeline is runtime.pipeline_for(dataset, actor)
        ):
            try:
                runtime.remember(dataset, actor, run)
            except RepositoryError as exc:
                raise _proactive_store_error(exc) from exc
        visible_signals = [
            signal.to_dict()
            for signal in run.signals
            if _visible_signal(actor, signal)
        ]
        visible_cases = [
            case.to_dict() for case in run.cases if _visible_case(actor, case)
        ]
        response = {
            "status": "ok",
            "generated_at": run.generated_at,
            "as_of": ts.isoformat(),
            "signal_count": len(visible_signals),
            "signals": visible_signals,
            "case_count": len(visible_cases),
            "cases": visible_cases,
            "empty": not visible_signals and not visible_cases,
            "message": (
                "The sentinel run found nothing that needs attention for your role."
                if not visible_signals and not visible_cases
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.post("/api/enterprise/v1/proactive/signals/{signal_id}/feedback")
    def proactive_feedback(
        signal_id: str,
        request: Request,
        payload: Optional[dict[str, Any]] = Body(default=None),
    ) -> Any:
        actor = _actor(request)
        body = _payload_dict(payload)
        action = _required_text(body, "action", label="A feedback action").lower()
        if action not in ("accept", "dismiss", "snooze", "correct"):
            raise ApiError(
                "INVALID_REQUEST",
                "Use one of accept, dismiss, snooze or correct for signal feedback.",
                status_code=400,
            )
        note = _optional_text(body, "note") or ""
        scrubbed_note = scrub_text(note).text if note else ""
        snooze_hours = body.get("snooze_hours", 24)
        if not isinstance(snooze_hours, int) or isinstance(snooze_hours, bool):
            raise ApiError(
                "INVALID_REQUEST",
                "snooze_hours must be a whole number of hours.",
                status_code=400,
            )
        ts = _now()
        pipeline = _require_pipeline(request, actor)
        try:
            record = pipeline.feedback(
                actor,
                signal_id,
                action,
                note=scrubbed_note,
                snooze_hours=snooze_hours,
                now=ts,
            )
            report = pipeline.report(actor)
        except TenantViolation:
            return _refusal_response(
                request,
                _plain_refusal(
                    "TENANT_DENIED",
                    missing=("a signal belonging to your authenticated school",),
                    next_steps=("Open the signal from the school session that owns it",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        except PermissionError:
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a role that this signal is addressed to",),
                    next_steps=("Ask the signal owner to route it to your role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        except ProactiveError as exc:
            if "unknown signal" in str(exc).lower():
                raise ApiError(
                    "NOT_FOUND",
                    "That signal was not found in your school.",
                    status_code=404,
                ) from exc
            raise ApiError(
                "INVALID_REQUEST",
                "That feedback could not be recorded for this signal.",
                status_code=400,
            ) from exc
        response = {
            "status": "recorded",
            "feedback": record.to_dict(),
            "telemetry": report.get("feedback_telemetry", {}),
            "as_of": ts.isoformat(),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.get("/api/enterprise/v1/proactive/cases")
    def proactive_cases(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a staff role permitted to view proactive cases",),
                    next_steps=("Ask a school administrator for the right role",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        ts = _now()
        pipeline = _require_pipeline(request, actor)
        try:
            cases = pipeline.list_cases(actor)
        except TenantViolation:
            cases = ()
        visible = [case.to_dict() for case in cases if _visible_case(actor, case)]
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "cases": visible,
            "empty": not visible,
            "message": (
                "There are no proactive cases assigned to you or your role right now."
                if not visible
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    _DECISION_STATES = {
        "investigate": CaseState.INVESTIGATE,
        "acknowledge": CaseState.INVESTIGATE,
        "recommend": CaseState.RECOMMEND,
        "assign": CaseState.OWNER_TASK,
        "owner_task": CaseState.OWNER_TASK,
        "verify": CaseState.VERIFY,
        "follow_up": CaseState.FOLLOW_UP,
        "close": CaseState.CLOSED,
        "learn": CaseState.LEARNED,
    }

    @router.post("/api/enterprise/v1/proactive/cases/{case_id}/decisions")
    def proactive_case_decision(
        case_id: str,
        request: Request,
        payload: Optional[dict[str, Any]] = Body(default=None),
    ) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _refusal_response(
                request,
                _plain_refusal(
                    "ACL_DENIED",
                    missing=("a named staff member to record a case decision",),
                    next_steps=("Ask a staff member assigned to the case to decide it",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        body = _payload_dict(payload)
        requested = (
            _optional_text(body, "to_state")
            or _optional_text(body, "decision")
            or ""
        ).lower()
        if requested in ("approval", "execute"):
            return _refusal_response(
                request,
                _plain_refusal(
                    "GATE_BLOCKED",
                    missing=("the Gate approval and outbox flow for approval or execution steps",),
                    next_steps=(
                        "Use the approvals flow to stage and decide any external action",
                    ),
                    locale=actor.locale,
                ),
            )
        target = _DECISION_STATES.get(requested)
        if target is None:
            raise ApiError(
                "INVALID_REQUEST",
                "Choose a valid internal case step such as investigate, recommend, assign, verify, follow_up, close or learn.",
                status_code=400,
            )
        ts = _now()
        detail = scrub_text(_optional_text(body, "detail") or target.value).text
        follow_up = _parse_iso_datetime(body.get("follow_up_due_at"), field="follow_up_due_at")
        pipeline = _require_pipeline(request, actor)
        try:
            updated = pipeline.case_service.transition(
                actor,
                case_id,
                target,
                detail=detail,
                now=ts,
                owner_role=_optional_text(body, "owner_role"),
                owner_actor_id=_optional_text(body, "owner_actor_id"),
                approval_id=_optional_text(body, "approval_id"),
                outbox_id=_optional_text(body, "outbox_id"),
                evidence_ids=tuple(
                    str(item)
                    for item in (body.get("evidence_ids") or ())
                    if isinstance(item, str) and item.strip()
                ),
                outcome=_optional_text(body, "outcome") or "",
                verified=bool(body.get("verified") is True),
                follow_up_due_at=follow_up,
                learning_note=_optional_text(body, "learning_note") or "",
            )
        except TenantViolation:
            return _refusal_response(
                request,
                _plain_refusal(
                    "TENANT_DENIED",
                    missing=("a case belonging to your authenticated school",),
                    next_steps=("Open the case from the school session that owns it",),
                    locale=actor.locale,
                ),
                status_code=403,
            )
        except KeyError as exc:
            raise ApiError(
                "NOT_FOUND",
                "That case was not found in your school.",
                status_code=404,
            ) from exc
        except (CaseTransitionError, ProactiveError) as exc:
            message = str(exc).strip()
            if not message or message.upper() == "GATE_BLOCKED":
                message = "That case cannot move to that step yet."
            raise ApiError(
                "CONFLICT",
                "That case cannot move to that step yet. Check the current state and required owner or approval details.",
                status_code=409,
            ) from exc
        dataset = getattr(request.app.state, "workspace_dataset", None)
        runtime = getattr(request.app.state, "proactive_runtime", None)
        if isinstance(runtime, ProactiveRuntime) and dataset_supports_actor(dataset, actor):
            try:
                updated = runtime.save_case(actor, updated)
            except RepositoryError as exc:
                raise ApiError(
                    "SERVICE_UNAVAILABLE",
                    "The case decision could not be saved. Try again in a moment.",
                    status_code=503,
                ) from exc
        response = {
            "status": "recorded",
            "case": updated.to_dict(),
            "as_of": ts.isoformat(),
            "message": "The human decision was recorded on the case.",
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    # -------------------------------------------------------------------- comms
    def _comms_refusal_from_code(
        request: Request,
        actor: ActorContext,
        code: str,
        *,
        missing: Sequence[str],
        next_steps: Sequence[str],
        status_code: int = 422,
    ) -> JSONResponse:
        return _refusal_response(
            request,
            _plain_refusal(
                code,
                missing=missing,
                next_steps=next_steps,
                locale=actor.locale,
            ),
            status_code=status_code,
        )

    def _conversation_id(actor: ActorContext, family_id: str, channel: str) -> str:
        material = f"{actor.group_id}|{actor.school_id}|{family_id}|{channel}"
        return "conv_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]

    def _safe_reply(reply: Any) -> dict[str, Any]:
        data = {
            "reply_id": reply.reply_id,
            "conversation_id": _conversation_id_from_reply(reply),
            "family_id": reply.family_id,
            "channel": reply.channel,
            "received_at": reply.received_at.isoformat(),
            "content": reply.scrubbed_content,
            "target_role": reply.target_role,
            "priority": reply.priority,
            "redaction_count": reply.redaction_count,
            "purged": reply.purged,
        }
        safe, _ = scrub_record(data)
        return safe

    def _conversation_id_from_reply(reply: Any) -> str:
        material = f"{reply.group_id}|{reply.school_id}|{reply.family_id}|{reply.channel}"
        return "conv_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]

    def _stage_message(
        request: Request,
        actor: ActorContext,
        *,
        family_id: str,
        recipient: Optional[Recipient],
        channel: str,
        template_id: str,
        content: str,
        issue_key: str,
        expires_at: datetime,
        action_type: str,
        request_id_value: str,
        evidence_ids: Sequence[str] = (),
    ) -> Any:
        if recipient is None:
            return _comms_refusal_from_code(
                request,
                actor,
                "UNVERIFIED_RECIPIENT",
                missing=("a school-verified external recipient for this family",),
                next_steps=(
                    "Select a guardian recipient that the school has verified",
                    "Ask the registrar to verify the family contact first",
                ),
            )
        comms = _comms(request)
        ts = _now()
        outbound = OutboundRequest(
            group_id=actor.group_id,
            school_id=actor.school_id,
            channel=channel,
            template_id=template_id,
            content=content,
            family_id=family_id,
            recipients=(recipient,),
            issue_key=issue_key,
            authorized_recipient_ids=(recipient.recipient_id,),
            request_id=request_id_value,
        )
        try:
            result = comms.messaging.stage_message(
                actor,
                outbound,
                expires_at=expires_at,
                action_type=action_type,
                evidence_ids=tuple(evidence_ids),
                now=ts,
            )
        except PrivilegeViolation:
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff role permitted to stage parent communications",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        except TenantViolation:
            return _comms_refusal_from_code(
                request,
                actor,
                "TENANT_DENIED",
                missing=("a message scoped to your authenticated school",),
                next_steps=("Resubmit the message from the correct school session",),
                status_code=403,
            )
        except GateError:
            return _comms_refusal_from_code(
                request,
                actor,
                "GATE_BLOCKED",
                missing=("a valid approvable parent message request",),
                next_steps=("Review the message request and try staging it again",),
            )
        except CommsError as exc:
            raise ApiError(
                "INVALID_REQUEST",
                "The message could not be staged. Check the recipient, channel and template details.",
                status_code=400,
            ) from exc
        if not result.allowed or result.approval is None or result.refusal is not None:
            envelope = result.refusal or _plain_refusal(
                "DISCLOSURE_BLOCKED",
                missing=("an allowed disclosure decision for this message",),
                next_steps=("Review the disclosure checks and try again",),
                locale=actor.locale,
            )
            return _refusal_response(request, envelope)
        scrubbed_content = (
            result.disclosure.scrubbed_content
            if result.disclosure is not None
            and result.disclosure.scrubbed_content is not None
            else ""
        )
        response = {
            "status": "pending_approval",
            "allowed": True,
            "approval_id": result.approval.id,
            "approval_status": result.approval.status.value,
            "message_key": result.message_key,
            "receipt_state": (
                result.receipt.state.value if result.receipt is not None else None
            ),
            "channel": channel,
            "template_id": template_id,
            "family_id": family_id,
            "recipient_ids": [recipient.recipient_id],
            "sanitized_content": scrubbed_content,
            "redactions": (
                [
                    {"kind": r.kind, "count": r.count}
                    for r in result.disclosure.redactions
                ]
                if result.disclosure is not None
                else []
            ),
            "sent": False,
            "as_of": ts.isoformat(),
            "message": (
                "The message has been staged for a named human approval. Nothing has been sent."
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.post("/api/enterprise/v1/comms/stage")
    def comms_stage(
        request: Request, payload: Optional[dict[str, Any]] = Body(default=None)
    ) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a named staff member to stage parent communications",),
                next_steps=("Ask a staff member with communication access to stage the message",),
                status_code=403,
            )
        body = _payload_dict(payload)
        ts = _now()
        family_id = _required_text(body, "family_id", label="A family reference")
        template_id = _required_text(body, "template_id", label="An approved template name")
        content = _required_text(body, "content", label="Message content")
        issue_key = _required_text(body, "issue_key", label="An issue reference")
        channel_raw = _required_text(body, "channel", label="A delivery channel").lower()
        channel = _CHANNEL_ALIASES.get(channel_raw)
        if channel is None:
            raise ApiError(
                "INVALID_REQUEST",
                "Use email or WhatsApp for parent messages.",
                status_code=400,
                details=[{"field": "channel", "issue": "must be email or whatsapp"}],
            )
        recipient_ids_raw = body.get("recipient_ids")
        recipient_ids: Sequence[str] = ()
        if recipient_ids_raw is not None:
            if not isinstance(recipient_ids_raw, list) or not all(
                isinstance(item, str) for item in recipient_ids_raw
            ):
                raise ApiError(
                    "INVALID_REQUEST",
                    "recipient_ids must be a list of recipient references.",
                    status_code=400,
                )
            recipient_ids = [item for item in recipient_ids_raw if item.strip()]
        expires_at = _parse_iso_datetime(body.get("expires_at"), field="expires_at")
        if expires_at is None:
            expires_at = ts + timedelta(hours=4)
        if expires_at <= ts:
            raise ApiError(
                "INVALID_REQUEST",
                "The approval expiry must be in the future.",
                status_code=400,
            )
        comms = _comms(request)
        directory = _recipients_directory(request, comms)
        recipient = _find_verified_recipient(
            directory,
            actor=actor,
            family_id=family_id,
            recipient_ids=recipient_ids or None,
        )
        return _stage_message(
            request,
            actor,
            family_id=family_id,
            recipient=recipient,
            channel=channel,
            template_id=template_id,
            content=content,
            issue_key=issue_key,
            expires_at=expires_at,
            action_type="parent_attendance_notice",
            request_id_value=f"stage-{issue_key}-{family_id}",
        )

    @router.get("/api/enterprise/v1/comms/messages")
    def comms_messages(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type not in ("staff", "service"):
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff or service role permitted to view parent messages",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        ts = _now()
        comms = _comms(request)
        messages: list[dict[str, Any]] = []
        try:
            approvals = comms.approvals.list_all(actor)
        except GateError:
            approvals = ()
        for approval in approvals:
            payload = dict(approval.payload or {})
            if "message_key" not in payload:
                continue
            content_preview = scrub_text(str(payload.get("scrubbed_content", ""))).text
            messages.append(
                {
                    "approval_id": approval.id,
                    "approval_status": approval.status.value,
                    "action_type": approval.action_type,
                    "message_key": payload.get("message_key"),
                    "channel": payload.get("channel"),
                    "template_id": payload.get("template_id"),
                    "family_id": payload.get("family_id"),
                    "issue_key": payload.get("issue_key"),
                    "recipient_count": len(approval.recipients),
                    "disclosure_code": payload.get("disclosure_code"),
                    "redaction_count": payload.get("redaction_count", 0),
                    "sanitized_preview": content_preview[:160],
                    "created_at": (
                        approval.created_at.isoformat()
                        if approval.created_at is not None
                        else None
                    ),
                    "expires_at": approval.expires_at.isoformat(),
                    "sent": False,
                }
            )
        messages.sort(key=lambda item: item["approval_id"])
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "messages": messages,
            "empty": not messages,
            "message": (
                "No parent messages have been staged for this school yet."
                if not messages
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.get("/api/enterprise/v1/comms/receipts")
    def comms_receipts(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type not in ("staff", "service"):
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff or service role permitted to view delivery receipts",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        ts = _now()
        comms = _comms(request)
        try:
            receipts = [receipt.to_dict() for receipt in comms.ledger.receipts(actor)]
        except CommsError as exc:
            raise ApiError(
                "SERVICE_UNAVAILABLE",
                "Delivery receipts are temporarily unavailable. Try again shortly.",
                status_code=503,
            ) from exc
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "receipts": receipts,
            "empty": not receipts,
            "message": (
                "No delivery receipts have been recorded for this school yet."
                if not receipts
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    def _conversations_for(actor: ActorContext, inbound: InboundReplyService) -> list[dict[str, Any]]:
        replies = inbound.list_inbound(actor)
        grouped: dict[tuple[str, str], list[Any]] = {}
        for reply in replies:
            grouped.setdefault((reply.family_id, reply.channel), []).append(reply)
        conversations: list[dict[str, Any]] = []
        for (family_id, channel), items in sorted(grouped.items()):
            items_sorted = sorted(items, key=lambda r: (r.received_at, r.reply_id))
            conversation_id = _conversation_id(actor, family_id, channel)
            recipient_ids = sorted({item.recipient_id for item in items_sorted})
            conversations.append(
                {
                    "conversation_id": conversation_id,
                    "family_id": family_id,
                    "channel": channel,
                    "recipient_ids": recipient_ids,
                    "reply_count": len(items_sorted),
                    "replies": [
                        _safe_reply(item) for item in items_sorted
                    ],
                    "target_roles": sorted({item.target_role for item in items_sorted}),
                    "priority": (
                        "urgent"
                        if any(item.priority == "urgent" for item in items_sorted)
                        else "normal"
                    ),
                    "last_received_at": items_sorted[-1].received_at.isoformat(),
                    "purged_count": sum(1 for item in items_sorted if item.purged),
                }
            )
        return conversations

    @router.get("/api/enterprise/v1/comms/inbound/conversations")
    def comms_inbound_conversations(request: Request) -> Any:
        actor = _actor(request)
        if actor.actor_type not in ("staff", "service"):
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff or service role permitted to view inbound conversations",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        ts = _now()
        comms = _comms(request)
        try:
            conversations = _conversations_for(actor, comms.inbound)
        except PrivilegeViolation:
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff or service role permitted to view inbound conversations",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        response = {
            "status": "ok",
            "as_of": ts.isoformat(),
            "conversations": conversations,
            "empty": not conversations,
            "message": (
                "There are no inbound parent conversations for this school yet."
                if not conversations
                else None
            ),
            "request_id": _request_id(request),
        }
        safe, _ = scrub_record(response)
        return safe

    @router.post("/api/enterprise/v1/comms/inbound/{conversation_id}/reply")
    def comms_inbound_reply(
        conversation_id: str,
        request: Request,
        payload: Optional[dict[str, Any]] = Body(default=None),
    ) -> Any:
        actor = _actor(request)
        if actor.actor_type != "staff":
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a named staff member to stage an inbound reply",),
                next_steps=("Ask a staff member with communication access to draft the reply",),
                status_code=403,
            )
        body = _payload_dict(payload)
        ts = _now()
        comms = _comms(request)
        try:
            conversations = _conversations_for(actor, comms.inbound)
        except PrivilegeViolation:
            return _comms_refusal_from_code(
                request,
                actor,
                "ACL_DENIED",
                missing=("a staff or service role permitted to view inbound conversations",),
                next_steps=("Ask a school administrator for the right role",),
                status_code=403,
            )
        conversation = next(
            (item for item in conversations if item["conversation_id"] == conversation_id),
            None,
        )
        if conversation is None:
            raise ApiError(
                "NOT_FOUND",
                "That conversation was not found in your school.",
                status_code=404,
            )
        draft = (
            _optional_text(body, "content")
            or _optional_text(body, "draft_text")
            or _optional_text(body, "body")
        )
        if draft is None:
            raise ApiError(
                "INVALID_REQUEST",
                "Write a reply draft before staging it for approval.",
                status_code=400,
                details=[{"field": "content", "issue": "missing"}],
            )
        template_id = _required_text(body, "template_id", label="An approved template name")
        if _PROMPT_INJECTION_RE.search(draft):
            return _refusal_response(
                request,
                _plain_refusal(
                    "UNTRUSTED_INSTRUCTION",
                    missing=("a reply draft free of embedded instructions",),
                    next_steps=(
                        "Quarantine the draft and ask a named staff member to review it",
                    ),
                    locale=actor.locale,
                ),
            )
        recipient_id = _optional_text(body, "recipient_id") or (
            conversation["recipient_ids"][0] if conversation["recipient_ids"] else None
        )
        family_id = conversation["family_id"]
        channel = conversation["channel"]
        directory = _recipients_directory(request, comms)
        recipient = _find_verified_recipient(
            directory,
            actor=actor,
            family_id=family_id,
            recipient_ids=(recipient_id,) if recipient_id else None,
        )
        expires_at = _parse_iso_datetime(body.get("expires_at"), field="expires_at")
        if expires_at is None:
            expires_at = ts + timedelta(hours=4)
        if expires_at <= ts:
            raise ApiError(
                "INVALID_REQUEST",
                "The approval expiry must be in the future.",
                status_code=400,
            )
        issue_key = _optional_text(body, "issue_key") or f"inbound-{conversation_id}"
        evidence_ids_raw = body.get("evidence_ids")
        evidence_ids: Sequence[str] = ()
        if isinstance(evidence_ids_raw, list):
            evidence_ids = tuple(
                item for item in evidence_ids_raw if isinstance(item, str) and item.strip()
            )
        return _stage_message(
            request,
            actor,
            family_id=family_id,
            recipient=recipient,
            channel=channel,
            template_id=template_id,
            content=draft,
            issue_key=issue_key,
            expires_at=expires_at,
            action_type="parent_reply",
            request_id_value=f"reply-{conversation_id}",
            evidence_ids=evidence_ids,
        )

    router.knowledge_state = SimpleNamespace(  # type: ignore[attr-defined]
        memory=default_memory,
        graph=default_graph,
        store=default_memory_store,
        ensure_loaded=_ensure_default_memory_loaded,
    )
    return router
