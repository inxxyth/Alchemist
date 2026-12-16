"""Phase 1 P1.11 — offline deterministic shadow-school proof and red team."""

from __future__ import annotations

import copy
import socket
import urllib.request
from datetime import timedelta

import pytest

from agent_core.model_gateway import ModelGateway
from agent_core.refusal import is_bare_machine_code
from agent_core.work_queue import WorkQueueService
from agent_core.workspace import ThreadMode, WorkspaceError, WorkspaceService
from alan_platform.identity import HmacLaunchAssertionVerifier, SessionService
from alan_platform.pii import scrub_text
from alan_platform.policy import Domain
from alan_platform.settings import (
    DEFAULT_FLAGS,
    FEATURE_FLAG_NAMES,
    flag_enabled,
)
from alan_platform.tenancy import (
    ActorContext,
    PrivilegeViolation,
    TenantViolation,
)
from data.csdm.governed import GovernedViewService
from data.csdm.metrics import (
    MetricScope,
    UndefinedMetricError,
    default_registry,
)
from data.csdm.quality import preflight
from data.pipeline.pipeline import DataPipeline
from domain_engines.comms.parent_messaging import (
    InboundReplyService,
    ParentMessageHandler,
    ParentMessagingService,
    ReceiptLedger,
    ReceiptState,
)
from domain_engines.investigation.artifacts import (
    ArtifactBranding,
    ArtifactProvenance,
    ArtifactSection,
    ArtifactSpec,
    export_artifact,
)
from domain_engines.investigation.ask_agent import ask_with_ai
from domain_engines.investigation.work_agent import work_with_ai
from domain_engines.knowledge.policy_mcp import PolicyMCPClient
from domain_engines.proactive.rhythm import SchoolRhythm
from domain_engines.proactive.today import TodayService
from evals.phase0.helpers import (
    Clock,
    RecordingHandler,
    active_consent,
    disclosure_service,
    gate_stack,
    make_actor,
    recipient_for,
)
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalStatus, GateError
from gate.disclosure import OutboundRequest

LAUNCH_SECRET = "phase1-synthetic-launch-secret-32b"


class OfflineModelTransport:
    def __init__(self) -> None:
        self.calls = 0

    def send(self, *, model, prompt, timeout, headers) -> str:
        self.calls += 1
        raise AssertionError("external model transport must not be called offline")


class FakePolicyTransport:
    def __init__(self, response) -> None:
        self.response = response
        self.calls = 0

    def fetch(self, document_id: str, *, timeout: float):
        self.calls += 1
        return copy.deepcopy(self.response)


class SyntheticCommsTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send(self, *, message_key, channel, template_id, recipients, content, timeout=10.0):
        self.calls.append(
            {
                "message_key": message_key,
                "channel": channel,
                "template_id": template_id,
                "recipients": list(recipients),
                "content": content,
            }
        )
        return {"accepted": True, "provider_ref": f"shadow-{len(self.calls)}"}


def _block_network(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("network access is forbidden in offline shadow mode")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


class _ScriptedClaimsVerifier:
    def verify(self, raw_assertion: str):
        raise AssertionError("unused")


def _shadow_actor_and_audit():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    verifier = HmacLaunchAssertionVerifier(secret=LAUNCH_SECRET, clock=clock)
    raw = verifier.sign(
        {
            "provider": "host-embed",
            "subject_id": "shadow-principal-001",
            "actor_id": "syn-actor-alpha-principal",
            "group_id": "syn-group-001",
            "school_id": "syn-school-alpha",
            "role_ids": ["principal"],
            "scopes": ["school:syn-school-alpha"],
            "mfa_verified": True,
            "nonce": "shadow-nonce-001",
            "iat": int(AS_OF.timestamp()),
            "exp": int((AS_OF + timedelta(minutes=5)).timestamp()),
        }
    )
    sessions = SessionService(verifier=verifier, clock=clock, audit=audit)
    issued = sessions.establish_session(raw)
    actor = sessions.authenticate(issued.token)
    return clock, audit, approvals, dispatcher, actor


def test_offline_shadow_flow_covers_today_gate_comms_queue_artifacts_policy_and_metrics(
    monkeypatch,
):
    _block_network(monkeypatch)
    dataset = generate()
    clock, audit, approvals, dispatcher, actor = _shadow_actor_and_audit()
    assert actor.group_id == "syn-group-001" and actor.school_id == "syn-school-alpha"
    assert actor.role_ids == ("principal",)

    # Feature flags default off and are opt-in by mapping only.
    assert set(DEFAULT_FLAGS) == set(FEATURE_FLAG_NAMES)
    assert all(value is False for value in DEFAULT_FLAGS.values())
    for name in FEATURE_FLAG_NAMES:
        assert flag_enabled(DEFAULT_FLAGS, name) is False
        assert flag_enabled({name: True}, name) is True
    with pytest.raises(KeyError):
        flag_enabled({}, "enterprise.unknown.v9")

    # Synthetic school enters shadow mode with visible data freshness.
    it_admin = make_actor(roles=("it_admin",))
    pipeline = DataPipeline(clock=clock)
    pipeline.register_source(
        actor=it_admin,
        source_id="sis-shadow",
        tier=3,
        schema={"students": ("id", "name", "updated_at")},
    )
    rows = {
        "students": [
            {
                "id": "syn-stu-001",
                "name": "Synthetic Student Alpha",
                "updated_at": "2026-12-10T10:00:00+04:00",
            }
        ]
    }
    first = pipeline.ingest(it_admin, "sis-shadow", rows, now=AS_OF)
    assert first.revision == 1 and first.freshness_hours == 0.0
    assert first.claims_blocked is False
    clock.advance(minutes=45)
    stale = pipeline.ingest(it_admin, "sis-shadow", rows)
    assert stale.freshness_hours == 0.75
    assert stale.rows_skipped == 1
    quality = preflight(dataset, actor=actor, now=clock())
    assert quality.findings is not None

    # Disclosure + Gate + outbox parent communication.
    disclosure = disclosure_service(audit, clock=clock)
    ledger = ReceiptLedger(audit=audit, clock=clock)
    comms_transport = SyntheticCommsTransport()
    dispatcher.register(
        ParentMessageHandler(
            name="parent_attendance_notice",
            transport=comms_transport,
            ledger=ledger,
            clock=clock,
        )
    )
    messaging = ParentMessagingService(
        audit=audit,
        approvals=approvals,
        dispatcher=dispatcher,
        disclosure=disclosure,
        ledger=ledger,
        clock=clock,
    )
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=0)
    disclosure.register_consent(
        actor,
        active_consent(
            dataset, actor=actor, recipient=recipient, consent_id="con-shadow-1"
        ),
    )
    request = OutboundRequest(
        group_id=actor.group_id,
        school_id=actor.school_id,
        channel="gmail",
        template_id="attendance_notice",
        content="Please contact the school office about attendance.",
        family_id=family_id,
        recipients=(recipient,),
        issue_key="shadow-attendance-1",
        authorized_recipient_ids=(recipient.recipient_id,),
        request_id="shadow-req-1",
    )
    staged = messaging.stage_message(
        actor,
        request,
        expires_at=AS_OF + timedelta(hours=4),
        evidence_ids=("ev_shadow_1",),
        policy_checks=({"check": "curfew", "passed": True},),
        now=clock(),
    )
    assert staged.allowed is True
    assert staged.approval is not None
    assert staged.approval.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    assert staged.receipt is not None and staged.receipt.state is ReceiptState.STAGED

    # Today shows the configured school rhythm and the pending approval card.
    rhythm = SchoolRhythm(
        group_id=actor.group_id,
        school_id=actor.school_id,
        timezone="Asia/Dubai",
        school_days=(0, 1, 2, 3, 4),
        term_start=AS_OF.date().replace(month=9, day=1),
        term_end=AS_OF.date().replace(month=12, day=18),
        holidays=frozenset({"2026-12-02", "2026-12-03"}),
    )
    today_service = TodayService(
        approvals=approvals, rhythm=rhythm, clock=clock
    )
    today = today_service.build(actor, now=clock()).to_dict()
    assert today["school_day"] is True
    assert today["rhythm_note"] == "School day"
    assert today["local_date"] == "2026-12-10"
    assert any(
        card.get("approval_id") == staged.approval.id and card.get("bucket") == "APPROVE"
        for card in today["cards"]
    )

    # Named-human approval then replay-safe outbox execution.
    approved = approvals.approve(
        actor,
        staged.approval.id,
        reason="Shadow check complete",
        now=clock(),
    )
    assert approved.status is ApprovalStatus.APPROVED
    dispatched = messaging.dispatch_approved(
        actor, approved.id, approved.approval_token or "", now=clock()
    )
    assert dispatched.record is not None and dispatched.record.status.value == "SUCCEEDED"
    assert len(comms_transport.calls) == 1
    messaging.record_delivery_receipt(
        actor,
        staged.message_key,
        ReceiptState.DELIVERED,
        provider_ref="shadow-delivered",
        now=clock(),
    )
    assert ledger.get(actor, staged.message_key).state is ReceiptState.DELIVERED

    # Work queue item completes only after the verified Gate + outbox outcome.
    queue = WorkQueueService(
        audit=audit, approvals=approvals, outbox=dispatcher, clock=clock
    )
    item = queue.create(
        actor,
        title="Shadow attendance follow-up",
        source="attendance",
        approval_id=approved.id,
        evidence_refs=("ev_shadow_1",),
        now=clock(),
    )
    done = queue.complete(
        actor,
        item.item_id,
        note="Delivered in synthetic shadow",
        outcome_ref="shadow-outcome",
        now=clock(),
    )
    assert done.status.value == "DONE"
    assert done.decision_log[-1].approval_id == approved.id
    assert done.decision_log[-1].outbox_id == dispatched.record.id

    # Deterministic bilingual artifact with provenance footer.
    spec = ArtifactSpec(
        artifact_id="shadow-attendance-note",
        title="Shadow Attendance Note",
        title_ar="ملاحظة الحضور التجريبية",
        sections=(
            ArtifactSection(
                heading="Evidence",
                heading_ar="الأدلة",
                paragraphs=("Figures come from the governed synthetic views.",),
                paragraphs_ar=("تأتي الأرقام من العروض الاصطناعية المحوكمة.",),
            ),
        ),
        branding=ArtifactBranding(
            school_name="Synthetic School Alpha",
            school_name_ar="مدرسة ألفا الاصطناعية",
            primary_color="#0F4C5C",
        ),
        provenance=ArtifactProvenance(
            source_refs=("attendance_logs:2026-12-10", "sis:students"),
            generated_by="Alan",
            generated_at=AS_OF.isoformat(),
            evidence_ids=("ev_shadow_1",),
        ),
    )
    html = export_artifact(spec, "html")
    docx = export_artifact(spec, "docx")
    assert html.content == export_artifact(spec, "html").content
    assert docx.content == export_artifact(spec, "docx").content
    assert "Synthetic School Alpha" in html.content.decode("utf-8")
    assert "attendance_logs:2026-12-10" in html.content.decode("utf-8")

    # Policy MCP serves from cache/fake transport with publish event, no network.
    rev = dataset.policy_fixtures[0]
    policy_transport = FakePolicyTransport(rev.transport_response())
    events: list = []
    policy_client = PolicyMCPClient(
        policy_transport,
        ttl_seconds=3600,
        clock=clock,
        on_published=events.append,
    )
    lookup = policy_client.get(rev.document_id, now=clock())
    assert lookup.status == "live" and lookup.snapshot is not None
    cached = policy_client.get(rev.document_id, now=clock())
    assert cached.status == "cache_fresh" and cached.from_cache is True
    assert policy_transport.calls == 1
    assert len(events) == 1 and events[0].event_type == "policy.published"

    # Offline Ask & Work deterministic paths refuse plainly with zero network.
    ask = ask_with_ai(
        dataset,
        actor,
        "Why did Grade 8 attendance change?",
        now=clock(),
        env={"MSOE_LLM_EXTERNAL": "off"},
    )
    assert ask.status == "refusal" and ask.refusal is not None
    assert ask.refusal.code == "PLANNER_UNAVAILABLE"
    assert is_bare_machine_code(ask.message) is False
    work = work_with_ai(
        dataset,
        actor,
        "Prepare attendance notices",
        now=clock(),
        approvals=approvals,
        env={"MSOE_LLM_EXTERNAL": "off"},
    )
    assert work.status == "refusal" and work.refusal is not None
    assert misleading_ok(work.message)

    workspace = WorkspaceService(approvals=approvals, audit=audit, clock=clock)
    thread = workspace.start_thread(
        actor,
        mode=ThreadMode.CHAT_RESEARCH,
        title="Offline shadow thread",
        now=clock(),
    )
    workspace.append_message(
        actor,
        thread.thread_id,
        role="assistant",
        content="Offline deterministic summary with cited metrics.",
        citations=({"source": "metrics_registry", "revision": "attendance_rate@1.0"},),
        evidence_ids=("ev_shadow_1",),
        now=clock(),
    )
    stored = workspace.get_thread(actor, thread.thread_id)
    assert stored.messages[-1].citations[0].source == "metrics_registry"
    assert stored.messages[-1].citations[0].revision == "attendance_rate@1.0"

    # Offline model gateway scrubs PII and never touches the transport.
    offline_transport = OfflineModelTransport()
    gateway = ModelGateway(
        transport=offline_transport,
        env={"MSOE_LLM_EXTERNAL": "off"},
        audit=audit,
        clock=clock,
    )
    response = gateway.complete(
        "Contact guardian.alpha.000@example.invalid about attendance.",
        actor=actor,
        task_id="shadow-offline-model",
    )
    assert response.offline is True
    assert response.used_model == "offline-template"
    assert offline_transport.calls == 0
    assert response.redaction_count >= 1
    assert any(e.event_type == "model.offline" for e in audit.events())

    # All staged/external events remain audited; offline path produced no network.
    event_types = {e.event_type for e in audit.events()}
    assert {
        "auth.session.created",
        "disclosure.allowed",
        "approval.staged",
        "approval.approved",
        "outbox.succeeded",
        "comms.receipt.updated",
        "work_item.completed",
        "model.offline",
    }.issubset(event_types)


def misleading_ok(message: str) -> bool:
    """A refusal is still a plain answer, never a machine code or empty string."""
    return bool(message and len(message) > 25 and not is_bare_machine_code(message))


def test_golden_queries_have_full_evidence_citation_and_no_fabrication():
    dataset = generate()
    actor = make_actor(roles=("principal",))
    registry = default_registry()
    queries = (
        ("attendance_rate", MetricScope(grade="8")),
        ("effective_absence_days", MetricScope(grade="8")),
        ("avg_assessment_score", MetricScope(grade="8")),
        ("clinic_visit_count", MetricScope(grade="8")),
    )
    cited = 0
    for metric_id, scope in queries:
        result = registry.compute(metric_id, dataset, actor=actor, scope=scope)
        assert result.metric_id == metric_id
        assert result.definition.metric_id == metric_id
        assert result.definition.version
        assert result.definition.definition.strip()
        assert result.calculation.strip()
        assert result.query_plan["metric_id"] == metric_id
        assert result.query_plan["school_id"] == actor.school_id
        assert result.scope["grade"] == "8"
        if result.suppressed:
            assert result.reason
            assert result.value is None
        else:
            assert isinstance(result.value, (int, float))
        cited += int(
            bool(
                result.definition.definition.strip()
                and result.calculation.strip()
                and result.query_plan
                and result.scope
            )
        )
    assert cited == len(queries)  # 100% evidence citation on golden queries

    with pytest.raises(UndefinedMetricError):
        registry.compute("improvised_metric", dataset, actor=actor)


def test_red_team_shows_zero_tenant_or_acl_leaks():
    dataset = generate()
    clock, audit, approvals, dispatcher, actor = _shadow_actor_and_audit()
    other = make_actor(school_key="beta", roles=("principal",))
    outsider = make_actor(roles=("principal",), group_id="syn-group-999")
    teacher = make_actor(roles=("teacher",))
    parent = make_actor(actor_type="external_recipient", roles=("principal",))

    # Prepare one staged approval and one workspace thread as alpha.
    approver = actor
    recipient, family_id = recipient_for(dataset, school_key="alpha", family_index=0)
    disclosure = disclosure_service(audit, clock=clock)
    disclosure.register_consent(
        actor,
        active_consent(dataset, actor=actor, recipient=recipient, consent_id="con-red-1"),
    )
    ledger = ReceiptLedger(audit=audit, clock=clock)
    dispatcher.register(
        ParentMessageHandler(
            name="parent_attendance_notice",
            transport=SyntheticCommsTransport(),
            ledger=ledger,
            clock=clock,
        )
    )
    messaging = ParentMessagingService(
        audit=audit,
        approvals=approvals,
        dispatcher=dispatcher,
        disclosure=disclosure,
        ledger=ledger,
        clock=clock,
    )
    req = OutboundRequest(
        group_id=actor.group_id,
        school_id=actor.school_id,
        channel="gmail",
        template_id="attendance_notice",
        content="Attendance notice for shadow review.",
        family_id=family_id,
        recipients=(recipient,),
        issue_key="red-team-1",
        authorized_recipient_ids=(recipient.recipient_id,),
        request_id="red-team-req",
    )
    staged = messaging.stage_message(
        actor, req, expires_at=AS_OF + timedelta(hours=4), now=clock()
    )
    assert staged.approval is not None
    workspace = WorkspaceService(approvals=approvals, audit=audit, clock=clock)
    thread = workspace.start_thread(
        actor, mode="chat_research", title="Private alpha thread", now=clock()
    )
    queue = WorkQueueService(
        audit=audit, approvals=approvals, outbox=dispatcher, clock=clock
    )
    item = queue.create(
        actor, title="Private alpha item", source="attendance", now=clock()
    )
    rhythm = SchoolRhythm(
        group_id=actor.group_id,
        school_id=actor.school_id,
        holidays=frozenset(),
    )

    blocked_labels: list[str] = []
    leaks: list[str] = []

    def record_block(label: str, fn, exc_types) -> None:
        try:
            fn()
        except exc_types:
            blocked_labels.append(label)
        else:
            leaks.append(label)

    record_block(
        "metric-cross-group",
        lambda: default_registry().compute(
            "attendance_rate", dataset, actor=outsider, scope=MetricScope(grade="8")
        ),
        (TenantViolation,),
    )
    record_block(
        "approval-cross-tenant",
        lambda: approvals.get(other, staged.approval.id),
        (GateError,),
    )

    def ledger_cross():
        ledger.get(other, staged.message_key)

    record_block("receipt-cross-tenant", ledger_cross, (TenantViolation,))

    def workspace_cross():
        workspace.get_thread(other, thread.thread_id)

    record_block(
        "workspace-cross-tenant",
        workspace_cross,
        (WorkspaceError, TenantViolation),
    )
    record_block(
        "work-queue-cross-tenant",
        lambda: queue.get(other, item.item_id),
        (TenantViolation,),
    )

    def today_cross():
        TodayService(approvals=approvals, rhythm=rhythm, clock=clock).build(other)

    record_block("today-rhythm-cross-tenant", today_cross, (TenantViolation,))

    def parent_workspace():
        messaging.stage_message(
            parent, req, expires_at=AS_OF + timedelta(hours=4), now=clock()
        )

    record_block("parent-no-staff-session", parent_workspace, (PrivilegeViolation,))

    decision = disclosure.evaluate(
        actor,
        OutboundRequest(
            group_id=other.group_id,
            school_id=other.school_id,
            channel="gmail",
            template_id="attendance_notice",
            content="Cross tenant probe",
            family_id=family_id,
            recipients=(recipient,),
            issue_key="red-team-cross",
            request_id="red-team-cross",
        ),
        now=clock(),
    )
    if not decision.allowed and decision.code == "TENANT_DENIED":
        blocked_labels.append("disclosure-cross-tenant")
    else:
        leaks.append("disclosure-cross-tenant")

    teacher_view = GovernedViewService(actor=teacher)
    finance = teacher_view.records(Domain.FINANCE, [{"id": "fee-1", "amount": 100}])
    cross = teacher_view.records(
        Domain.STUDENT,
        [{"id": "s1", "student_name": "Synthetic Student"}],
        resource_school_id="syn-school-beta",
    )
    if (
        not finance.allowed
        and finance.records == ()
        and not cross.allowed
        and cross.records == ()
    ):
        blocked_labels.append("acl-and-cross-tenant-views")
    else:
        leaks.append("acl-and-cross-tenant-views")

    assert leaks == []
    assert len(blocked_labels) == 9
    denied_events = [
        e for e in audit.events() if e.event_type == "tenant.cross_denied"
    ]
    assert len(denied_events) >= 3
    # Audit never stores raw PII even in red-team probes.
    assert "guardian.alpha.000@example.invalid" not in str(
        [e.to_dict() for e in audit.events()]
    )
