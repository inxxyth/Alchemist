"""P0.10 — model gateway contract and offline/network-blocked full scenario."""

from __future__ import annotations

import socket
import urllib.request

import pytest

from agent_core.model_gateway import (
    BudgetExceededError,
    BudgetLimits,
    DEFAULT_FREE_FALLBACK,
    DEFAULT_FREE_MODEL,
    LLMConfigError,
    ModelCallError,
    ModelGateway,
    OpenRouterTransport,
    external_enabled,
    validate_model_id,
)
from agent_core.tool_gateway import GuardrailError, ToolGateway, ToolSpec
from agent_core.workspace import WorkspaceService, ThreadStore
from alan_platform.tenancy import PrivilegeViolation
from data.csdm.metrics import MetricScope, default_registry
from domain_engines.investigation.engine import (
    InvestigationEngine,
    stage_artifact_actions,
)
from domain_engines.knowledge.policy_mcp import PolicyMCPClient
from domain_engines.proactive.today import TodayService, attendance_ladder_signals
from domain_engines.skills.studio import SkillStudio, validate_skill_draft
from evals.phase0.helpers import (
    Clock,
    GST,
    RecordingHandler,
    active_consent,
    disclosure_service,
    gate_stack,
    make_actor,
    recipient_for,
)
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.disclosure import OutboundRequest


class FakeTransport:
    def __init__(self, *, fail_models=(), response="ok") -> None:
        self.calls: list[dict] = []
        self.fail_models = set(fail_models)
        self.response = response

    def send(self, *, model, prompt, timeout, headers):
        self.calls.append(
            {
                "model": model,
                "prompt": prompt,
                "timeout": timeout,
                "headers": dict(headers),
            }
        )
        if model in self.fail_models:
            raise TimeoutError("synthetic transport timeout")
        return self.response


def test_validate_model_id_accepts_whole_catalogue_and_rejects_malformed_only():
    for valid in (
        DEFAULT_FREE_MODEL,
        DEFAULT_FREE_FALLBACK,
        "anthropic/claude-sonnet-4",
        "openai/gpt-4o-mini:free",
        "google/gemini-2.0-flash-001",
        "meta-llama/llama-3.1-8b-instruct:free",
        "qwen/qwen-2.5-72b-instruct:free",
        "openrouter/auto",
        "x-ai/grok-2-1212",
    ):
        assert validate_model_id(valid) == valid
    for invalid in (
        "",
        " ",
        "bad model",
        "model\nnewline",
        "/leading",
        "trailing/",
        "org//model",
        "org/model?query=1",
        "a" * 201,
        "org/..bad",
        None,
        123,
    ):
        with pytest.raises(LLMConfigError):
            validate_model_id(invalid)


def test_defaults_and_fallback_must_stay_free_and_config_errors_precede_network():
    transport = FakeTransport()
    with pytest.raises(LLMConfigError):
        ModelGateway(transport=transport, default_model="openai/gpt-4o")
    with pytest.raises(LLMConfigError):
        ModelGateway(
            transport=transport,
            default_model=DEFAULT_FREE_MODEL,
            fallback_model="openai/gpt-4o",
        )
    with pytest.raises(LLMConfigError):
        ModelGateway(transport=transport, default_model="bad model")
    gateway = ModelGateway(transport=transport, env={})
    assert gateway.default_model.endswith(":free")
    assert gateway.fallback_model.endswith(":free")
    actor = make_actor(roles=("principal",))
    with pytest.raises(LLMConfigError):
        gateway.complete("hello", actor=actor, task_id="t-bad", model="bad model")
    assert transport.calls == []
    assert gateway.telemetry() == ()

    # Whole catalogue selectable for an explicit request, within budget bounds.
    ok = gateway.complete(
        "hello",
        actor=actor,
        task_id="t-paid",
        model="anthropic/claude-sonnet-4",
    )
    assert ok.offline is False
    assert transport.calls[0]["model"] == "anthropic/claude-sonnet-4"
    assert ok.requested_model == "anthropic/claude-sonnet-4"
    assert ok.used_model == "anthropic/claude-sonnet-4"
    assert ok.text == "ok"


def test_pii_is_scrubbed_before_external_call_and_never_logged():
    transport = FakeTransport(response="safe response")
    audit, _, _ = gate_stack(Clock(AS_OF))
    gateway = ModelGateway(transport=transport, env={}, audit=audit)
    actor = make_actor(roles=("principal",))
    prompt = (
        "Contact guardian.alpha.000@example.invalid or +971500000042; "
        "ID 784-1990-1234567-1."
    )
    response = gateway.complete(prompt, actor=actor, task_id="t-pii")
    assert response.offline is False
    assert response.redaction_count >= 3
    sent_prompt = transport.calls[0]["prompt"]
    for raw in (
        "guardian.alpha.000@example.invalid",
        "+971500000042",
        "784-1990-1234567-1",
    ):
        assert raw not in sent_prompt
        assert raw not in str(response)
        assert raw not in str(gateway.telemetry())
    assert "[EMAIL_REDACTED]" in sent_prompt
    assert "[PHONE_REDACTED]" in sent_prompt
    assert "[EMIRATES_ID_REDACTED]" in sent_prompt
    assert audit.count("pii.redacted") == 1
    assert audit.count("model.call") == 1
    for event in audit.events():
        for raw in (
            "guardian.alpha.000@example.invalid",
            "+971500000042",
            "784-1990-1234567-1",
        ):
            assert raw not in event.payload_json
    record = gateway.telemetry()[0]
    assert record.redaction_count == response.redaction_count
    assert record.prompt_sha256 and len(record.prompt_sha256) == 64
    assert transport.calls[0]["timeout"] > 0


def test_offline_mode_makes_zero_external_calls_and_returns_template():
    transport = FakeTransport()
    gateway = ModelGateway(
        transport=transport,
        env={"MSOE_LLM_EXTERNAL": "off"},
        audit=gate_stack(Clock(AS_OF))[0],
    )
    assert external_enabled({"MSOE_LLM_EXTERNAL": "off"}) is False
    assert external_enabled({"MSOE_LLM_EXTERNAL": "on"}) is True
    actor = make_actor(roles=("principal",))
    response = gateway.complete(
        "Summarise attendance for guardian.alpha.000@example.invalid",
        actor=actor,
        task_id="t-offline",
        task_class="brief",
    )
    assert response.offline is True
    assert response.used_model == "offline-template"
    assert "offline deterministic template" in response.text
    assert transport.calls == []
    record = gateway.telemetry()[0]
    assert record.offline is True and record.transport_attempts == 0
    assert gateway.complete(
        "x", actor=actor, task_id="t-offline-2"
    ).offline is True
    assert transport.calls == []

    with pytest.raises(LLMConfigError):
        gateway.complete("x", actor=actor, task_id="t-invalid", model="bad model")
    assert transport.calls == []

    offline_no_transport = ModelGateway(env={"MSOE_LLM_EXTERNAL": "off"})
    assert offline_no_transport.complete(
        "x", actor=actor, task_id="t-no-transport"
    ).offline is True


def test_fallback_timeout_and_all_attempts_failure_preserve_cause():
    fallback_transport = FakeTransport(fail_models={"org/model-a"})
    gateway = ModelGateway(transport=fallback_transport, env={})
    actor = make_actor(roles=("principal",))
    response = gateway.complete(
        "hello",
        actor=actor,
        task_id="t-fallback",
        model="org/model-a",
        timeout=12.5,
    )
    assert response.fallback_used is True
    assert response.requested_model == "org/model-a"
    assert response.used_model == DEFAULT_FREE_FALLBACK
    assert [call["model"] for call in fallback_transport.calls] == [
        "org/model-a",
        DEFAULT_FREE_FALLBACK,
    ]
    assert all(call["timeout"] == 12.5 for call in fallback_transport.calls)
    record = gateway.telemetry()[-1]
    assert record.transport_attempts == 2 and record.error_count == 1

    failing = FakeTransport(
        fail_models={"org/model-a", DEFAULT_FREE_FALLBACK}
    )
    gateway2 = ModelGateway(transport=failing, env={})
    with pytest.raises(ModelCallError) as excinfo:
        gateway2.complete(
            "hello", actor=actor, task_id="t-all-fail", model="org/model-a"
        )
    assert isinstance(excinfo.value.__cause__, TimeoutError)
    assert len(failing.calls) == 2
    last = gateway2.telemetry()[-1]
    assert last.error_count == 2 and last.transport_attempts == 2


def test_budget_caps_kill_runaway_tenant_user_and_task_calls():
    transport = FakeTransport()
    actor = make_actor(roles=("principal",), actor_id="syn-budget-user-1")
    gateway = ModelGateway(
        transport=transport,
        env={},
        limits=BudgetLimits(
            max_calls_per_tenant=100,
            max_calls_per_user=100,
            max_calls_per_task=2,
        ),
    )
    for _ in range(2):
        assert gateway.complete("x", actor=actor, task_id="task-a").text == "ok"
    with pytest.raises(BudgetExceededError) as excinfo:
        gateway.complete("x", actor=actor, task_id="task-a")
    assert excinfo.value.scope.startswith("task:")
    assert len(transport.calls) == 2

    transport2 = FakeTransport()
    actor2 = make_actor(roles=("principal",), actor_id="syn-budget-user-2")
    gateway2 = ModelGateway(
        transport=transport2,
        env={},
        limits=BudgetLimits(
            max_calls_per_tenant=100,
            max_calls_per_user=2,
            max_calls_per_task=10,
        ),
    )
    gateway2.complete("x", actor=actor2, task_id="u-task-1")
    gateway2.complete("x", actor=actor2, task_id="u-task-2")
    with pytest.raises(BudgetExceededError) as excinfo:
        gateway2.complete("x", actor=actor2, task_id="u-task-3")
    assert excinfo.value.scope.startswith("user:")
    assert len(transport2.calls) == 2

    transport3 = FakeTransport()
    gateway3 = ModelGateway(
        transport=transport3,
        env={},
        limits=BudgetLimits(
            max_calls_per_tenant=2,
            max_calls_per_user=10,
            max_calls_per_task=10,
        ),
    )
    for idx in range(2):
        gateway3.complete(
            "x",
            actor=make_actor(roles=("principal",), actor_id=f"syn-budget-tenant-{idx}"),
            task_id=f"tenant-task-{idx}",
        )
    with pytest.raises(BudgetExceededError) as excinfo:
        gateway3.complete(
            "x",
            actor=make_actor(roles=("principal",), actor_id="syn-budget-tenant-3"),
            task_id="tenant-task-3",
        )
    assert excinfo.value.scope.startswith("tenant:")
    assert len(transport3.calls) == 2


def test_openrouter_transport_requires_existing_env_without_printing_secret():
    with pytest.raises(LLMConfigError):
        OpenRouterTransport(env={})
    with pytest.raises(LLMConfigError):
        OpenRouterTransport(
            env={"OPENROUTER_API_KEY": "synthetic-key", "OPENROUTER_BASE_URL": "http://insecure"}
        )
    transport = OpenRouterTransport(
        env={
            "OPENROUTER_API_KEY": "synthetic-key",
            "OPENROUTER_BASE_URL": "https://openrouter.example/api/v1",
        }
    )
    assert "synthetic-key" not in repr(transport)


def test_tool_gateway_forbids_write_tools_and_rejects_context_injection():
    with pytest.raises(GuardrailError) as excinfo:
        ToolSpec(
            name="save_record",
            kind="write",
            required_scopes=("write:attendance",),
        )
    assert excinfo.value.code == "WRITE_TOOL_FORBIDDEN"

    gateway = ToolGateway()
    calls: list[dict] = []

    def read_handler(actor, **kwargs):
        calls.append({"actor_id": actor.actor_id, "kwargs": kwargs})
        return {"rows": []}

    gateway.register(
        ToolSpec(
            name="read_attendance_summary",
            kind="read",
            required_scopes=("read:attendance",),
            data_classes=("D3",),
        ),
        read_handler,
    )
    gateway.register(
        ToolSpec(
            name="propose_letter",
            kind="propose",
            required_scopes=("read:attendance",),
        ),
        lambda actor, **kwargs: {"staged": True},
    )
    actor = make_actor(
        roles=("principal",),
        scopes=("school:syn-school-alpha", "read:attendance"),
    )
    result = gateway.invoke(actor, "read_attendance_summary", args={"section": "8B"})
    assert result.kind == "read"
    assert result.group_id == actor.group_id
    assert calls == [{"actor_id": actor.actor_id, "kwargs": {"section": "8B"}}]

    with pytest.raises(PrivilegeViolation):
        gateway.invoke(
            actor,
            "read_attendance_summary",
            supplied_context={"school_id": "syn-school-beta"},
        )
    with pytest.raises(PrivilegeViolation):
        gateway.invoke(
            actor,
            "read_attendance_summary",
            args={"role_ids": ("principal",)},
        )
    assert len(calls) == 1

    unscoped = make_actor(roles=("teacher",), scopes=("section:syn-sec-alpha-8b",))
    with pytest.raises(GuardrailError) as excinfo:
        gateway.invoke(unscoped, "read_attendance_summary")
    assert excinfo.value.code == "ACL_DENIED"
    assert excinfo.value.refusal is not None
    assert excinfo.value.refusal.code == "ACL_DENIED"
    assert "ACL_DENIED" not in excinfo.value.refusal.message
    assert excinfo.value.refusal.missing and excinfo.value.refusal.next_steps
    assert len(calls) == 1

    from gate.action_classifier import RequestOrigin

    with pytest.raises(GuardrailError) as excinfo:
        gateway.invoke(
            actor,
            "propose_letter",
            origin=RequestOrigin.UNTRUSTED_CONTENT,
        )
    assert excinfo.value.code == "UNTRUSTED_INSTRUCTION"
    assert excinfo.value.refusal is not None
    assert "UNTRUSTED_INSTRUCTION" not in excinfo.value.refusal.message
    assert all(spec.kind in ("read", "propose") for spec in gateway.catalogue())


def test_full_offline_scenario_with_network_blocked(tmp_path, monkeypatch):
    attempts = {"socket": 0, "urlopen": 0}

    class BlockedSocket:
        def __init__(self, *args, **kwargs):
            attempts["socket"] += 1
            raise AssertionError("network socket blocked in offline test")

    def blocked_urlopen(*args, **kwargs):
        attempts["urlopen"] += 1
        raise AssertionError("urllib network blocked in offline test")

    monkeypatch.setattr(socket, "socket", BlockedSocket)
    monkeypatch.setattr(urllib.request, "urlopen", blocked_urlopen)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")

    dataset = generate()
    actor = make_actor(roles=("principal",))
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)

    # Investigation artifacts (deterministic metrics and evidence ledger).
    engine = InvestigationEngine()
    attendance = engine.investigate(
        actor,
        dataset,
        topic="attendance",
        scope={"grade": "8", "subgroups": ["support_plan"]},
        now=AS_OF,
    )
    assessment = engine.investigate(
        actor,
        dataset,
        topic="assessment",
        scope={"grade": "8", "subject": "Mathematics"},
        now=AS_OF,
    )
    assert attendance.ok and assessment.ok
    assert attendance.artifact is not None and assessment.artifact is not None
    staged = stage_artifact_actions(
        attendance.artifact,
        actor,
        approvals,
        expires_at=AS_OF.replace(hour=18),
        now=AS_OF,
    )
    assert staged and all(a.approval_token is None for a in staged)
    handler = RecordingHandler(staged[0].action_type)
    dispatcher.register(handler)
    approved = approvals.approve(
        actor,
        staged[0].id,
        reason="offline approval",
        now=AS_OF,
    )
    dispatched = dispatcher.dispatch(
        actor, staged[0].id, approved.approval_token or "", now=AS_OF
    )
    assert dispatched.record is not None

    # Policy MCP uses an injected synthetic transport (no network).
    class _PolicyTransport:
        def __init__(self, fixture) -> None:
            self.fixture = fixture
            self.calls = 0

        def fetch(self, document_id, *, timeout):
            self.calls += 1
            if document_id == self.fixture.document_id:
                return self.fixture.transport_response()
            return None

    policy_transport = _PolicyTransport(dataset.policy_fixtures[0])
    client = PolicyMCPClient(policy_transport, clock=clock)
    lookup = client.get(dataset.policy_fixtures[0].document_id)
    assert lookup.available
    answer = client.answer(dataset.policy_fixtures[0].document_id, "C1")
    assert answer.available and answer.citation is not None

    # Today projection, workspace, skill draft and disclosure.
    signals = attendance_ladder_signals(
        dataset, group_id=dataset.group_id, school_id="syn-school-alpha"
    )
    today = TodayService(signals=signals, approvals=approvals, clock=clock).build(actor)
    assert not today.empty
    workspace = WorkspaceService(
        store=ThreadStore(), approvals=approvals, audit=audit, clock=clock
    )
    thread = workspace.start_thread(
        actor, mode="chat_research", title="Offline thread", now=AS_OF
    )
    workspace.append_message(
        actor, thread.thread_id, role="user", content="Draft attendance digest", now=AS_OF
    )
    workspace.append_message(
        actor,
        thread.thread_id,
        role="assistant",
        content="Read-only evidence summary.",
        evidence_ids=(attendance.artifact.evidence_ledger[0].evidence_id,),
        tool_trace=({"tool_name": "read_attendance_summary", "kind": "read"},),
        now=AS_OF,
    )
    thread = workspace.get_thread(actor, thread.thread_id)
    studio = SkillStudio(clock=clock)
    draft = studio.create_draft_from_thread(
        actor, thread, name="Offline attendance digest", now=AS_OF
    )
    assert validate_skill_draft(draft).valid is True
    recipient, family_id = recipient_for(dataset)
    disclosure = disclosure_service(audit, clock=clock)
    disclosure.register_consent(
        actor, active_consent(dataset, actor=actor, recipient=recipient)
    )
    decision = disclosure.evaluate(
        actor,
        OutboundRequest(
            group_id=actor.group_id,
            school_id=actor.school_id,
            channel="gmail",
            template_id="attendance_notice",
            content="Attendance notice for guardian review.",
            family_id=family_id,
            recipients=(recipient,),
            issue_key="offline-issue",
            authorized_recipient_ids=(recipient.recipient_id,),
            request_id="req-offline",
        ),
    )
    assert decision.allowed is True

    # Model gateway in offline mode returns deterministic template, zero calls.
    fake_transport = FakeTransport()
    gateway = ModelGateway(
        transport=fake_transport,
        env={"MSOE_LLM_EXTERNAL": "off"},
        audit=audit,
    )
    response = gateway.complete(
        "Summarise attendance for guardian.alpha.000@example.invalid",
        actor=actor,
        task_id="offline-task",
    )
    assert response.offline is True
    assert fake_transport.calls == []
    assert attempts == {"socket": 0, "urlopen": 0}
    assert audit.verify_chain() is True
