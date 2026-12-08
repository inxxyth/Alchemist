"""Provider selection and the model catalogue.

These tests are configuration checks: no network, no key printed. OpenRouter is
the product provider and its whole catalogue is selectable, so there is no
allowlist to assert. What is still enforced is that a model id is usable and
that the provider choice never leaks a key into status output.
"""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest  # noqa: E402

from llm_client import (  # noqa: E402
    LLMClient,
    LLMConfigError,
    provider_config,
)


def test_default_provider_is_openrouter(monkeypatch):
    monkeypatch.delenv("MSOE_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.delenv("OPENROUTER_FALLBACK_MODEL", raising=False)
    config = provider_config()
    assert config["provider"] == "openrouter"
    assert config["api_key_env"] == "OPENROUTER_API_KEY"
    assert "openrouter.ai" in config["base_url"]
    # The default must not spend on an unattended deploy.
    assert config["model"].endswith(":free")
    assert config["fallback_model"].endswith(":free")
    assert config["free_tier"] is True


def test_any_catalogue_model_is_accepted(monkeypatch):
    """The allowlist is gone: a judge may select a stronger paid model."""
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    for model in (
        "anthropic/claude-opus-5.5",
        "openai/gpt-6-luna",
        "google/gemini-4.5-pro",
        "~google/gemini-flash-latest",
        "meta-llama/llama-4.5-405b-instruct:free",
    ):
        monkeypatch.setenv("OPENROUTER_MODEL", model)
        monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", model)
        config = provider_config()
        assert config["model"] == model
        assert config["free_tier"] is model.endswith(":free")


def test_malformed_model_ids_are_rejected_before_any_request(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_MODEL", "not a model/id")
    with pytest.raises(LLMConfigError) as excinfo:
        provider_config()
    assert "OPENROUTER_MODEL" in str(excinfo.value)

    monkeypatch.setenv("OPENROUTER_MODEL", "anthropic/claude-opus-5.5")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "still not/a model")
    with pytest.raises(LLMConfigError) as excinfo:
        provider_config()
    assert "OPENROUTER_FALLBACK_MODEL" in str(excinfo.value)


def test_blank_model_variables_fall_back_to_the_default(monkeypatch):
    """A copied env file with empty optional lines must still boot."""
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_MODEL", "")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "")
    monkeypatch.setenv("MSOE_MODEL_FAST", "")
    config = provider_config()
    assert config["model"].endswith(":free")
    assert config["fallback_model"].endswith(":free")
    assert all(config["task_models"].values())


def test_opencode_go_provider_config(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "beam-contributor")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    config = provider_config()
    assert config["provider"] == "opencode-go"
    assert config["api_key_env"] == "OPENCODE_GO_API_KEY"
    assert config["model"] == "beam-contributor"
    assert config["base_url"] == "https://opencode.ai/inference/go/openai/v1"

    client = LLMClient()
    status = client.status()
    assert status["configured_provider"] == "opencode-go"
    assert status["provider"] == "opencode-go"
    assert status["api_key_configured"] is True
    assert status["api_key_env"] == "OPENCODE_GO_API_KEY"
    assert status["model"] == "beam-contributor"
    assert "test-key-not-real" not in str(status)


def test_opencode_go_is_not_cost_restricted(monkeypatch):
    """Cost policy lives on the provider key, not in the model validator."""
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "gpt-6-luna")
    monkeypatch.setenv("OPENCODE_GO_FALLBACK_MODEL", "deepseek-v4.1-flash")
    config = provider_config()
    assert config["model"] == "gpt-6-luna"
    assert config["fallback_model"] == "deepseek-v4.1-flash"


def test_retired_beam_free_alias_still_resolves(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "beam-free")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    config = provider_config()
    assert config["model"] == "iceman-contributor-free"


def test_kill_switch_wins_over_opencode_key(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key-not-real")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    client = LLMClient()
    status = client.status()
    assert status["configured_provider"] == "opencode-go"
    assert status["provider"] == "deterministic"
    assert status["api_key_configured"] is False
    assert status["external_allowed"] is False


def test_opencode_go_chat_sends_session_and_user_agent(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "beam-contributor")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    captured: dict[str, object] = {}

    class FakeResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return (
                b'{"model":"beam-contributor","choices":[{"message":'
                b'{"content":"ALAN_BEAM_OK"}}]}'
            )

    def fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.header_items())
        captured["body"] = request.data
        return FakeResponse()

    import llm_client

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)
    client = llm_client.LLMClient()
    result = client.chat("system", "user")
    headers = {str(k).lower(): v for k, v in captured["headers"].items()}
    assert result["content"] == "ALAN_BEAM_OK"
    assert headers["x-opencode-session"]
    assert headers["user-agent"] == "alchemist-alan/2.1"
    assert "http-referer" not in headers
    assert "x-title" not in headers
