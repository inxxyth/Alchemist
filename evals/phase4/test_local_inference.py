"""P4.4 — UAE-local inference routing, privacy, fallback and evaluation."""

from __future__ import annotations

import pytest

from agent_core.inference_router import (
    LOCAL_DEFAULT_MODEL,
    InferenceSample,
    LocalInferenceTransport,
    LocalModelGateway,
    ResidencyConfig,
    ResidencyModelGateway,
    ResidencyRoutingError,
    evaluate_inference_routes,
    residency_profile,
)
from agent_core.model_gateway import ModelGateway
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF


class FakeExternalTransport:
    def __init__(self, *, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def send(self, *, model, prompt, timeout, headers):
        self.calls.append({"model": model, "prompt": prompt, "timeout": timeout})
        if self.fail:
            raise RuntimeError("synthetic external failure")
        return f"external response from {model}"


def _local_transport(calls: list[dict], *, fail: bool = False):
    def fake_request(url: str, headers: dict[str, str], timeout: float, body: dict):
        calls.append({"url": url, "headers": dict(headers), "timeout": timeout, "body": dict(body)})
        if fail:
            raise RuntimeError("synthetic local gpu failure")
        return {"choices": [{"message": {"content": "local gpu response"}}]}

    return LocalInferenceTransport(
        base_url="https://gpu-uae.example.invalid/v1",
        token_provider=lambda: "phase4-synthetic-local-token",
        request_json=fake_request,
        max_tokens=256,
    )


def _stack(*, local_fail: bool = False, external_fail: bool = False, env=None, zdr: bool = True, allow_external: bool = True):
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    env_map = env if env is not None else {"MSOE_LLM_EXTERNAL": "on"}
    local_calls: list[dict] = []
    local_transport = _local_transport(local_calls, fail=local_fail)
    local_gateway = LocalModelGateway(
        transport=local_transport,
        default_model=LOCAL_DEFAULT_MODEL,
        env=env_map,
        audit=audit,
        clock=clock,
    )
    external_transport = FakeExternalTransport(fail=external_fail)
    external_gateway = ModelGateway(
        transport=external_transport,
        env=env_map,
        audit=audit,
        clock=clock,
    )
    config = ResidencyConfig(
        country="AE",
        local_region="azure-uae-north",
        local_model=LOCAL_DEFAULT_MODEL,
        local_only_task_classes=("safeguarding", "clinic", "restricted"),
        allow_external_fallback=allow_external,
        external_zdr_enabled=zdr,
    )
    router = ResidencyModelGateway(
        local=local_gateway,
        external=external_gateway,
        config=config,
        audit=audit,
        clock=clock,
    )
    return clock, audit, router, local_calls, external_transport


def test_local_transport_and_gateway_scrub_pii_and_honour_offline_mode():
    clock = Clock(AS_OF)
    audit, _approvals, _dispatcher = gate_stack(clock)
    calls: list[dict] = []
    transport = _local_transport(calls)
    assert "phase4-synthetic-local-token" not in repr(transport)
    gateway = LocalModelGateway(
        transport=transport,
        default_model=LOCAL_DEFAULT_MODEL,
        env={"MSOE_LLM_EXTERNAL": "on"},
        audit=audit,
        clock=clock,
    )
    actor = make_actor(roles=("principal",))
    response = gateway.complete(
        "Summarise guardian.alpha.000@example.invalid attendance.",
        actor=actor,
        task_id="task-local-1",
    )
    assert response.offline is False
    assert response.used_model == LOCAL_DEFAULT_MODEL
    assert response.text == "local gpu response"
    assert response.redaction_count >= 1
    assert len(calls) == 1
    sent = calls[0]["body"]["messages"][0]["content"]
    assert "guardian.alpha.000@example.invalid" not in sent
    assert "[EMAIL_REDACTED]" in sent
    assert calls[0]["url"].startswith("https://gpu-uae.example.invalid/v1")
    assert calls[0]["headers"]["Authorization"] == "Bearer phase4-synthetic-local-token"
    assert calls[0]["body"]["model"] == LOCAL_DEFAULT_MODEL

    offline_calls: list[dict] = []
    offline = LocalModelGateway(
        transport=_local_transport(offline_calls),
        default_model=LOCAL_DEFAULT_MODEL,
        env={"MSOE_LLM_EXTERNAL": "off"},
        audit=audit,
        clock=clock,
    )
    result = offline.complete("Hello", actor=actor, task_id="task-local-offline")
    assert result.offline is True
    assert result.used_model == "offline-template"
    assert offline_calls == []
    assert audit.find(
        group_id=actor.group_id,
        school_id=actor.school_id,
        event_type="model.local_call",
    )


def test_residency_router_routes_fails_closed_and_preserves_scrub_and_offline():
    actor = make_actor(roles=("principal",))
    # Normal chat uses the local UAE node.
    clock, audit, router, local_calls, external_transport = _stack()
    local = router.complete("Routine question", actor=actor, task_id="task-chat-1")
    assert local.used_model == LOCAL_DEFAULT_MODEL
    assert len(local_calls) == 1 and external_transport.calls == []

    # Restricted task class never falls back to an external provider.
    _clock, _audit, restricted_router, _local, restricted_external = _stack(local_fail=True)
    with pytest.raises(ResidencyRoutingError) as exc:
        restricted_router.complete(
            "Safeguarding summary", actor=actor, task_id="task-safe-1", task_class="safeguarding"
        )
    assert exc.value.code == "LOCAL_ONLY_UNAVAILABLE"
    assert restricted_external.calls == []

    # Non-restricted local failure falls back to OpenRouter after PII scrub.
    _clock, _audit, fallback_router, _local, fallback_external = _stack(local_fail=True)
    fallback = fallback_router.complete(
        "Contact guardian.alpha.000@example.invalid about the plan.",
        actor=actor,
        task_id="task-chat-2",
        task_class="chat",
    )
    assert fallback.used_model.endswith(":free")
    assert len(fallback_external.calls) == 1
    prompt = fallback_external.calls[0]["prompt"]
    assert "guardian.alpha.000@example.invalid" not in prompt
    assert "[EMAIL_REDACTED]" in prompt

    # Without ZDR enabled the external route is unavailable and the call fails closed.
    _clock, _audit, no_zdr_router, _local, no_zdr_external = _stack(
        local_fail=True, zdr=False
    )
    with pytest.raises(ResidencyRoutingError) as exc:
        no_zdr_router.complete("Routine", actor=actor, task_id="task-chat-3")
    assert exc.value.code == "EXTERNAL_ZDR_REQUIRED"
    assert no_zdr_external.calls == []

    # Offline mode makes zero local or external calls.
    _clock, _audit, offline_router, offline_local, offline_external = _stack(
        env={"MSOE_LLM_EXTERNAL": "off"}
    )
    offline = offline_router.complete("Offline task", actor=actor, task_id="task-chat-4")
    assert offline.offline is True
    assert offline_local == [] and offline_external.calls == []

    # External fallback can be disabled entirely.
    _clock, _audit, disabled_router, _local, disabled_external = _stack(
        local_fail=True, allow_external=False
    )
    with pytest.raises(ResidencyRoutingError) as exc:
        disabled_router.complete("Routine", actor=actor, task_id="task-chat-5")
    assert exc.value.code == "LOCAL_UNAVAILABLE"
    assert disabled_external.calls == []

    # ACL hook runs before any transport call.
    _clock, _audit, _router, acl_local, acl_external = _stack()
    local_gateway = LocalModelGateway(
        transport=_local_transport(acl_local),
        default_model=LOCAL_DEFAULT_MODEL,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    external_gateway = ModelGateway(
        transport=acl_external,
        env={"MSOE_LLM_EXTERNAL": "on"},
    )
    denied = ResidencyModelGateway(
        local=local_gateway,
        external=external_gateway,
        config=ResidencyConfig(external_zdr_enabled=True),
        authorize=lambda actor_ctx, task_class: False,
    )
    with pytest.raises(ResidencyRoutingError) as exc:
        denied.complete("Routine", actor=actor, task_id="task-acl")
    assert exc.value.code == "ACL_DENIED"
    assert acl_local == [] and acl_external.calls == []


def test_inference_evaluation_and_residency_profile_are_honest():
    report = evaluate_inference_routes(
        [
            InferenceSample(
                route="local",
                task_class="safeguarding",
                latency_ms=1200.0,
                cost_usd=0.0,
                quality_score=0.86,
                residency_ok=True,
            ),
            InferenceSample(
                route="local",
                task_class="chat",
                latency_ms=900.0,
                cost_usd=0.0,
                quality_score=0.82,
                residency_ok=True,
            ),
            InferenceSample(
                route="openrouter",
                task_class="chat",
                latency_ms=800.0,
                cost_usd=0.001,
                quality_score=0.9,
                residency_ok=True,
            ),
        ]
    )
    assert report["status"] == "synthetic-evaluation"
    assert report["routes"]["local"]["count"] == 2
    assert report["routes"]["openrouter"]["count"] == 1
    assert report["passed"] is True
    poor = evaluate_inference_routes(
        [
            InferenceSample(
                route="local",
                task_class="chat",
                latency_ms=30_000.0,
                cost_usd=0.0,
                quality_score=0.4,
                residency_ok=False,
            )
        ]
    )
    assert poor["passed"] is False
    joined = " ".join(poor["blockers"])
    assert "residency" in joined and "quality" in joined

    profile = residency_profile(ResidencyConfig(external_zdr_enabled=True))
    assert profile["country"] == "AE"
    assert profile["local_region"] == "azure-uae-north"
    assert profile["status"] == "synthetic-not-provisioned"
    assert profile["external_requires_pii_scrub"] is True
    assert profile["external_requires_zdr"] is True
    assert profile["local_never_bypasses_gate"] is True
    assert profile["offline_mode"] == "MSOE_LLM_EXTERNAL=off makes zero calls"
