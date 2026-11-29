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


def test_opencode_go_chat_sends_session_and_user_agent(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "opencode-go")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "beam-free")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    captured: dict[str, object] = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return (
                b'{"model":"beam-free","choices":[{"message":'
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
