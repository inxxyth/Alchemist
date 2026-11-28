"""Provider selection for Alan Brain development.

These tests are pure configuration checks: no network, no key printed. The
OpenRouter default must stay intact; OpenCode Go is an explicit dev switch.
"""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

from llm_client import LLMClient, provider_config  # noqa: E402


def test_default_provider_is_openrouter(monkeypatch):
    monkeypatch.delenv("MSOE_LLM_PROVIDER", raising=False)
    config = provider_config()
    assert config["provider"] == "openrouter"
    assert config["api_key_env"] == "OPENROUTER_API_KEY"
    assert "openrouter.ai" in config["base_url"]


def test_opencode_go_provider_config(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "beam-free")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    config = provider_config()
    assert config["provider"] == "opencode-go"
    assert config["api_key_env"] == "OPENCODE_GO_API_KEY"
    assert config["model"] == "beam-free"
    assert config["base_url"] == "https://opencode.ai/inference/go/openai/v1"

    client = LLMClient()
    status = client.status()
    assert status["configured_provider"] == "opencode-go"
    assert status["provider"] == "opencode-go"
    assert status["api_key_configured"] is True
    assert status["api_key_env"] == "OPENCODE_GO_API_KEY"
    assert status["model"] == "beam-free"
    assert "test-key-not-real" not in str(status)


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
