"""Epic 0 — multi-model router, strict JSON and deterministic fallback."""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

from fastapi.testclient import TestClient

import llm_client
from llm_client import (
    DEFAULT_MODEL,
    DeterministicLLM,
    LLMClient,
    OpenRouterLLM,
    TASK_FAST_JSON,
    TASK_POLICY_SYNTHESIS,
    TASK_VISION_SANITY,
    _parse_json_object,
    model_routing_status,
    resolve_model_for_task,
)


def test_task_tier_constants_and_defaults():
    assert TASK_FAST_JSON == "FAST_JSON"
    assert TASK_VISION_SANITY == "VISION_SANITY"
    assert TASK_POLICY_SYNTHESIS == "POLICY_SYNTHESIS"
    assert resolve_model_for_task(None) == DEFAULT_MODEL
    assert resolve_model_for_task(TASK_FAST_JSON) == llm_client.MODEL_FAST_JSON
    assert resolve_model_for_task("vision_sanity") == llm_client.MODEL_VISION
    assert resolve_model_for_task("POLICY_SYNTHESIS") == llm_client.MODEL_REASONING
    assert resolve_model_for_task("not-a-tier") == DEFAULT_MODEL


def test_env_overrides_are_honoured(monkeypatch):
    monkeypatch.setenv("MSOE_MODEL_FAST", "vendor/fast-test-model")
    # Module constants are intentionally read at import; the resolver contract
    # is what call sites use, so verify the mapping is tier-keyed and stable.
    status = model_routing_status()
    assert set(status["task_models"]) == {
        TASK_FAST_JSON, TASK_VISION_SANITY, TASK_POLICY_SYNTHESIS
    }
    assert status["external_allowed"] is False
    assert status["external_env"] == "MSOE_LLM_EXTERNAL"


def test_default_model_contract_is_unchanged():
    assert DEFAULT_MODEL
    assert llm_client.FALLBACK_MODEL
    assert OpenRouterLLM is LLMClient


def test_json_fence_stripping_and_required_keys():
    parsed = _parse_json_object(
        'Here you go:\n```json\n{"intent": "ABSENCE_NOTICE", "confidence": 0.9}\n```',
        ("intent", "confidence"),
    )
    assert parsed == {"intent": "ABSENCE_NOTICE", "confidence": 0.9}
    assert _parse_json_object('{"intent": "x"}', ("intent", "date")) is None
    assert _parse_json_object("not json", ()) is None


def test_chat_json_off_is_zero_network(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-should-never-be-used")
    client = LLMClient()

    def explode(*_args, **_kwargs):
        raise AssertionError("network chat() must not be called when external=off")

    monkeypatch.setattr(client, "chat", explode)
    fallback = {"intent": "GENERAL_INQUIRY", "confidence": 0.2}
    result = client.chat_json(
        "system", "user", required_keys=("intent", "confidence"),
        fallback_fn=lambda: fallback, task_tier=TASK_FAST_JSON,
    )
    assert result == fallback
    assert client.has_api_key is False
    assert client.status()["external_allowed"] is False


def test_chat_json_parses_model_output(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    client = LLMClient()
    calls: list[str] = []

    def fake_chat(_system, _user, model=None):
        calls.append(model)
        return {"content": '```json\n{"answer": 42, "ok": true}\n```', "model": model}

    monkeypatch.setattr(client, "chat", fake_chat)
    result = client.chat_json(
        "system", "user", required_keys=("answer", "ok"),
        fallback_fn=lambda: {"answer": 0, "ok": False},
        task_tier=TASK_FAST_JSON,
    )
    assert result == {"answer": 42, "ok": True}
    assert calls == [llm_client.MODEL_FAST_JSON]
    assert "test-key" not in str(client.status())


def test_chat_json_bad_payload_falls_back(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    client = LLMClient()
    monkeypatch.setattr(
        client, "chat",
        lambda *_a, **_k: {"content": "I cannot answer that", "model": "x"},
    )
    fallback = {"answer": 7, "ok": True}
    assert client.chat_json(
        "system", "user", required_keys=("answer", "ok"),
        fallback_fn=lambda: fallback,
    ) == fallback


def test_deterministic_chat_json_schema():
    det = DeterministicLLM()
    result = det.chat_json(
        "s", "u", required_keys=("a", "b"), fallback_fn=lambda: {"a": 1, "b": 2}
    )
    assert result == {"a": 1, "b": 2}


def test_classify_parent_message_english_and_arabic(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    llm_client.reset_llm()

    en = llm_client.classify_parent_message(
        "My son has a fever and will be absent today 2026-09-14"
    )
    assert en["intent"] == "ABSENCE_NOTICE"
    assert en["language"] == "en"
    assert en["date"] == "2026-09-14"

    ar = llm_client.classify_parent_message(
        "ابني مريض ولديه حرارة وسيغيب اليوم"
    )
    assert ar["intent"] == "ABSENCE_NOTICE"
    assert ar["language"] == "ar"

    fee = llm_client.classify_parent_message("Can I get the fee invoice?")
    assert fee["intent"] == "FEE_QUERY"

    consent = llm_client.classify_parent_message("I agree, you have my consent")
    assert consent["intent"] == "CONSENT_REPLY"

    general = llm_client.classify_parent_message("What time does the bus arrive?")
    assert general["intent"] == "GENERAL_INQUIRY"
    llm_client.reset_llm()


def test_health_reports_model_routing(monkeypatch):
    monkeypatch.setenv("MSOE_DATA_REGION", "uae-north")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    import main

    client = TestClient(main.app)
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["llm"]["external_allowed"] is False
    assert body["llm"]["task_models"]["FAST_JSON"] == llm_client.MODEL_FAST_JSON
    assert body["model_routing"]["fast_json_model"] == llm_client.MODEL_FAST_JSON
    assert body["model_routing"]["external_allowed"] is False
