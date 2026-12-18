"""P5.26 local inference runtime and GCC productization/persistence tests."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent_core.inference_router import InferenceSample, ResidencyRoutingError
from agent_core.inference_runtime import (
    LOCAL_BASE_ENV,
    LOCAL_MODEL_ENV,
    LOCAL_TOKEN_ENV,
    RouteEvaluationStore,
    build_residency_gateway,
    export_residency_profile,
    runtime_status,
)
from agent_core.model_gateway import LLMConfigError
from alan_platform.gcc import RegionalConfigService
from alan_platform.gcc_runtime import GccPersistenceError, load_gcc_state, save_gcc_state
from alan_platform.group_console import GroupBenchmarkService, GroupConsoleService
from evals.phase0.helpers import make_actor
from gate.audit import AuditLog

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
ACTOR = make_actor(
    school_key="alpha",
    roles=("group_director", "principal"),
    actor_id="syn-actor-alpha-director",
    scopes=("group:syn-group-001", "school:syn-school-alpha"),
)


class FakeLocalTransport:
    def __init__(self, *, fail=False):
        self.calls = []
        self.fail = fail

    def send(self, *, model, prompt, timeout, headers):
        self.calls.append(
            {"model": model, "prompt": prompt, "timeout": timeout, "headers": dict(headers)}
        )
        assert timeout > 0
        if self.fail:
            raise RuntimeError("local node offline")
        return "Synthetic local model response."


def test_inference_runtime_status_is_secretless_and_offline_mode_makes_zero_calls():
    env = {
        "MSOE_LLM_EXTERNAL": "off",
        LOCAL_BASE_ENV: "https://gpu.alan.example.test",
        LOCAL_TOKEN_ENV: "synthetic-local-token",
        LOCAL_MODEL_ENV: "qwen/qwen4-35b",
    }
    status = runtime_status(env)
    assert status["provisioned"] is False
    assert status["offline"] is True
    assert status["local_base_env"] == LOCAL_BASE_ENV
    assert status["local_token_env"] == LOCAL_TOKEN_ENV
    assert status["credential_values_included"] is False
    assert "synthetic-local-token" not in json.dumps(status)
    profile = export_residency_profile(env)
    assert profile["external_requires_zdr"] is True
    assert profile["local_never_bypasses_gate"] is True
    assert "synthetic-local-token" not in json.dumps(profile)

    local = FakeLocalTransport()
    gateway = build_residency_gateway(env, local_transport=local, clock=lambda: NOW)
    response = gateway.complete(
        "Summarise synthetic attendance.",
        actor=ACTOR,
        task_id="task-offline-1",
        task_class="chat",
    )
    assert response.offline is True
    assert response.used_model == "offline-template"
    assert local.calls == []
    assert "synthetic-local-token" not in repr(gateway)


def test_inference_runtime_fail_closed_without_local_node_or_zdr_and_acl_denial():
    env = {
        "MSOE_LLM_EXTERNAL": "on",
        LOCAL_BASE_ENV: "https://gpu.alan.example.test",
        LOCAL_TOKEN_ENV: "synthetic-local-token",
    }
    gateway = build_residency_gateway(env, local_transport=None, clock=lambda: NOW)
    with pytest.raises(ResidencyRoutingError) as local_only:
        gateway.complete(
            "Safeguarding note reference only.",
            actor=ACTOR,
            task_id="task-protected",
            task_class="safeguarding",
        )
    assert local_only.value.code == "LOCAL_ONLY_UNAVAILABLE"

    no_zdr = build_residency_gateway(env, local_transport=FakeLocalTransport(fail=True), clock=lambda: NOW)
    with pytest.raises(ResidencyRoutingError) as no_fallback:
        no_zdr.complete("General question", actor=ACTOR, task_id="task-chat", task_class="chat")
    assert no_fallback.value.code == "EXTERNAL_ZDR_REQUIRED"

    denied = build_residency_gateway(
        env,
        local_transport=FakeLocalTransport(),
        clock=lambda: NOW,
        authorize=lambda actor, task_class: False,
    )
    with pytest.raises(ResidencyRoutingError) as acl:
        denied.complete("General question", actor=ACTOR, task_id="task-denied", task_class="chat")
    assert acl.value.code == "ACL_DENIED"

    with pytest.raises(LLMConfigError):
        build_residency_gateway(
            {**env, LOCAL_BASE_ENV: "http://gpu.insecure.test"},
            clock=lambda: NOW,
        )


def test_inference_runtime_uses_configured_local_transport_and_records_route_choice():
    env = {
        "MSOE_LLM_EXTERNAL": "on",
        LOCAL_BASE_ENV: "https://gpu.alan.example.test",
        LOCAL_TOKEN_ENV: "synthetic-local-token",
        LOCAL_MODEL_ENV: "qwen/qwen4-35b",
    }
    local = FakeLocalTransport()
    audit = AuditLog(clock=lambda: NOW)
    gateway = build_residency_gateway(env, local_transport=local, audit=audit, clock=lambda: NOW)
    response = gateway.complete("Summarise attendance.", actor=ACTOR, task_id="task-online", task_class="chat")
    assert response.offline is False
    assert response.used_model == "qwen/qwen4-35b"
    assert len(local.calls) == 1
    assert "synthetic-local-token" not in json.dumps(local.calls[0]["headers"])
    events = [event.event_type for event in audit.events()]
    assert "inference.route_selected" in events

    invalid = runtime_status({LOCAL_MODEL_ENV: "bad model id"})
    assert invalid["model_valid"] is False


def test_route_evaluation_store_persists_without_secrets(tmp_path):
    path = tmp_path / "route-evals.json"
    store = RouteEvaluationStore(path, clock=lambda: NOW)
    samples = [
        InferenceSample(route="local", task_class="draft", latency_ms=400, cost_usd=0.0, quality_score=0.82, residency_ok=True),
        InferenceSample(route="openrouter", task_class="draft", latency_ms=900, cost_usd=0.002, quality_score=0.85, residency_ok=True),
    ]
    record = store.record(
        samples,
        evaluated_by=ACTOR.actor_id,
        env={"MSOE_RESIDENCY_COUNTRY": "AE", LOCAL_TOKEN_ENV: "synthetic-local-token"},
    )
    assert record["provisioned"] is False
    assert record["offline"] is True
    assert record["result"]["routes"]["local"]["count"] == 1
    assert record["result"]["passed"] is True
    reloaded = RouteEvaluationStore(path)
    assert len(reloaded.records()) == 1
    assert reloaded.records()[0]["evaluated_by"] == ACTOR.actor_id
    assert "synthetic-local-token" not in path.read_text(encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text("not-json", encoding="utf-8")
    with pytest.raises(LLMConfigError):
        RouteEvaluationStore(bad)


def test_gcc_regional_configs_all_countries_persist_and_benchmarks_restore(tmp_path):
    audit = AuditLog(clock=lambda: NOW)
    console = GroupConsoleService(audit=audit, clock=lambda: NOW)
    console.register_school(ACTOR, school_id="syn-school-alpha", name="Synthetic Alpha", now=NOW)
    console.register_school(ACTOR, school_id="syn-school-beta", name="Synthetic Beta", now=NOW)
    regional = RegionalConfigService(audit=audit, clock=lambda: NOW)
    benchmarks = GroupBenchmarkService(audit=audit, console=console, threshold=5, clock=lambda: NOW)

    ae = regional.configure(
        ACTOR,
        school_id="syn-school-alpha",
        country_code="AE",
        now=NOW,
    )
    assert ae.timezone == "Asia/Dubai"
    assert ae.curfew_start == "20:00" and ae.curfew_end == "07:00"
    assert ae.dialect.startswith("ar")
    sa = regional.configure(
        ACTOR,
        school_id="syn-school-beta",
        country_code="SA",
        now=NOW,
    )
    assert sa.timezone == "Asia/Riyadh"
    assert sa.locale == "ar"
    assert sa.weekend_days == (4, 5)
    assert sa.currency == "SAR"
    assert sa.country_code == "SA"
    # Country defaults come from configured profiles, not a single UAE constant.
    for country in ("QA", "KW", "BH", "OM"):
        configured = regional.configure(
            ACTOR,
            school_id=f"syn-school-{country.lower()}",
            country_code=country,
            now=NOW,
        )
        assert configured.country_code == country
        assert configured.timezone != "Asia/Dubai" or country == "AE"

    benchmarks.record_school_metric(
        ACTOR, school_id="syn-school-alpha", metric="attendance_rate", value=94.0, now=NOW
    )
    benchmarks.record_school_metric(
        ACTOR, school_id="syn-school-beta", metric="attendance_rate", value=4.0, now=NOW
    )

    path = tmp_path / "gcc-state.json"
    saved = save_gcc_state(path, regional=regional, benchmarks=benchmarks)
    assert saved["regional_configs"] == 6
    assert saved["benchmark_metrics"] == 2
    assert "synthetic-local-token" not in path.read_text(encoding="utf-8")

    # Restart: new service instances restore configs and benchmarks.
    new_audit = AuditLog(clock=lambda: NOW)
    new_console = GroupConsoleService(audit=new_audit, clock=lambda: NOW)
    new_console.register_school(ACTOR, school_id="syn-school-alpha", name="Synthetic Alpha", now=NOW)
    new_console.register_school(ACTOR, school_id="syn-school-beta", name="Synthetic Beta", now=NOW)
    new_regional = RegionalConfigService(audit=new_audit, clock=lambda: NOW)
    new_benchmarks = GroupBenchmarkService(
        audit=new_audit, console=new_console, threshold=5, clock=lambda: NOW
    )
    loaded = load_gcc_state(path, regional=new_regional, benchmarks=new_benchmarks, console=new_console)
    assert loaded == {"regional_configs": 6, "benchmark_metrics": 2}
    restored_ae = new_regional.config(ACTOR, school_id="syn-school-alpha", now=NOW)
    restored_sa = new_regional.config(ACTOR, school_id="syn-school-beta", now=NOW)
    assert restored_ae.to_dict() == ae.to_dict()
    assert restored_sa.to_dict() == sa.to_dict()
    assert new_regional.rhythm(ACTOR, school_id="syn-school-beta", now=NOW).school_days == (0, 1, 2, 3, 6)

    beta_actor = make_actor(
        school_key="beta",
        roles=("group_director", "principal"),
        actor_id="syn-actor-beta-director",
        scopes=("group:syn-group-001", "school:syn-school-beta"),
    )
    aggregate = new_benchmarks.aggregate(beta_actor, now=NOW)
    cells = aggregate["metrics"]["attendance_rate"]["cells"]
    suppressed = [cell for cell in cells if cell.get("suppressed")]
    assert len(suppressed) == 1
    assert suppressed[0]["value"] is None
    assert suppressed[0]["school_id"] == "syn-school-beta"
    assert aggregate["no_reidentification"] is True
    assert aggregate["aggregate_only"] is True

    corrupt = tmp_path / "gcc-bad.json"
    corrupt.write_text("{bad", encoding="utf-8")
    with pytest.raises(GccPersistenceError):
        load_gcc_state(corrupt, regional=new_regional, benchmarks=new_benchmarks, console=new_console)
    assert (Path(__file__).resolve().parents[2] / "infra" / "local-gpu" / "compose.yaml").is_file()
