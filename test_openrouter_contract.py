"""OpenRouter HTTP contract for the deployed demo.

The provider is chosen for the judge link, so the wire format is part of the
product: request headers, the OpenAI-compatible envelope, the provider request
id and the typed failures a judge must never see as a stack trace.

Everything here is mocked except the opt-in live smoke test at the bottom
(`MSOE_OPENROUTER_LIVE=1`), which makes one cheap real call.
"""

from __future__ import annotations

import io
import json
import os
import urllib.error

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest  # noqa: E402

import llm_client  # noqa: E402


class FakeResponse:
    def __init__(self, body: dict | bytes, headers: dict[str, str] | None = None):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def _client(monkeypatch, model: str = "nvidia/nemotron-3.5-lightning:free"):
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENROUTER_MODEL", model)
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", model)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    return llm_client.LLMClient()


def _envelope(content: str = "pong", model: str = "nvidia/nemotron-3.5-lightning:free"):
    return {
        "id": "gen-body-123",
        "model": model,
        "choices": [{
            "message": {"role": "assistant", "content": content},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
    }


def _capture(monkeypatch, response: FakeResponse):
    captured: dict = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = {k.lower(): v for k, v in request.header_items()}
        captured["body"] = json.loads(request.data.decode())
        captured["timeout"] = timeout
        return response

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)
    return captured


def test_request_uses_the_openrouter_endpoint_and_attribution(monkeypatch):
    client = _client(monkeypatch, "anthropic/claude-opus-5.5")
    captured = _capture(monkeypatch, FakeResponse(_envelope()))

    client.chat("system prompt", "user prompt")

    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["method"] == "POST"
    headers = captured["headers"]
    assert headers["authorization"] == "Bearer test-key-not-real"
    assert headers["content-type"] == "application/json"
    assert headers["accept"] == "application/json"
    assert headers["user-agent"] == "alchemist-alan/2.1"
    assert headers["http-referer"] == "https://msoe.local"
    assert headers["x-title"] == "MSOE Agentic Backend"
    # The OpenCode-only routing header must not follow the provider switch.
    assert "x-opencode-session" not in headers


def test_request_body_carries_the_selected_model(monkeypatch):
    client = _client(monkeypatch, "google/gemini-4.5-pro")
    captured = _capture(monkeypatch, FakeResponse(_envelope()))

    client.chat("system", "user", model="google/gemini-4.5-pro")

    body = captured["body"]
    assert body["model"] == "google/gemini-4.5-pro"
    assert body["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "user"},
    ]
    assert body["temperature"] == client.temperature
    assert body["max_tokens"] == client.max_tokens
    assert "stream" not in body


def test_response_envelope_is_returned_in_full(monkeypatch):
    client = _client(monkeypatch)
    _capture(monkeypatch, FakeResponse(_envelope("grounded answer")))

    result = client.chat("system", "user")

    assert result["content"] == "grounded answer"
    assert result["content_empty"] is False
    assert result["finish_reason"] == "stop"
    assert result["model"] == "nvidia/nemotron-3.5-lightning:free"
    assert result["provider"] == "openrouter"
    assert result["usage"]["total_tokens"] == 15


def test_request_id_prefers_the_header_and_is_traced(monkeypatch):
    client = _client(monkeypatch)
    _capture(monkeypatch, FakeResponse(
        _envelope(), headers={"X-Request-Id": "gen-header-456"}))

    result = client.chat("system", "user")

    assert result["request_id"] == "gen-header-456"
    assert client.status()["last_request_id"] == "gen-header-456"
    assert client.status()["last_provider"] == "openrouter"


def test_request_id_falls_back_to_the_body(monkeypatch):
    client = _client(monkeypatch)
    _capture(monkeypatch, FakeResponse(_envelope()))

    result = client.chat("system", "user")

    assert result["request_id"] == "gen-body-123"
    assert client.status()["last_request_id"] == "gen-body-123"


@pytest.mark.parametrize("code", [401, 402, 404, 429, 500])
def test_http_errors_become_typed_transport_errors(monkeypatch, code):
    client = _client(monkeypatch)

    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, code, "provider error", {},
            io.BytesIO(b'{"error":{"message":"nope"}}'),
        )

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(llm_client.LLMTransportError) as excinfo:
        client.chat("system", "user")
    assert str(code) in str(excinfo.value)
    assert "test-key-not-real" not in str(excinfo.value)
    assert client.status()["last_request_id"] is None


def test_timeout_is_a_transport_error_not_a_crash(monkeypatch):
    client = _client(monkeypatch)

    def fake_urlopen(request, timeout=None):
        raise TimeoutError("timed out")

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(llm_client.LLMTransportError) as excinfo:
        client.chat("system", "user", timeout=2)
    assert "transport error" in str(excinfo.value)


def test_a_non_positive_timeout_never_opens_a_socket(monkeypatch):
    client = _client(monkeypatch)
    called = False

    def fake_urlopen(request, timeout=None):
        nonlocal called
        called = True
        return FakeResponse(_envelope())

    monkeypatch.setattr(llm_client.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(llm_client.LLMTransportError):
        client.chat("system", "user", timeout=0)
    assert called is False


def test_a_broken_envelope_is_a_provider_fault(monkeypatch):
    client = _client(monkeypatch)
    _capture(monkeypatch, FakeResponse({"model": "x", "choices": []}))

    with pytest.raises(llm_client.LLMTransportError) as excinfo:
        client.chat("system", "user")
    assert "envelope" in str(excinfo.value)


def test_empty_content_is_reported_not_raised(monkeypatch):
    """The caller decides whether an empty answer is repairable."""
    client = _client(monkeypatch)
    _capture(monkeypatch, FakeResponse(_envelope("")))

    result = client.chat("system", "user")

    assert result["content"] == ""
    assert result["content_empty"] is True


def test_status_never_contains_the_key(monkeypatch):
    client = _client(monkeypatch)
    status = client.status()
    assert "test-key-not-real" not in json.dumps(status)
    assert status["api_key_configured"] is True
    assert status["api_key_env"] == "OPENROUTER_API_KEY"
    assert status["base_url"] == "https://openrouter.ai/api/v1"


@pytest.mark.skipif(
    os.environ.get("MSOE_OPENROUTER_LIVE") != "1",
    reason="set MSOE_OPENROUTER_LIVE=1 to make one real provider call",
)
def test_live_smoke(monkeypatch):
    """One cheap real call against the configured catalogue entry.

    Opt-in on purpose: the default suite is offline. Run it before a release
    that changes the provider, with the key the deploy will use:

        MSOE_OPENROUTER_LIVE=1 python -m pytest test_openrouter_contract.py -q
    """
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        pytest.skip("OPENROUTER_API_KEY is not set")

    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    client = llm_client.LLMClient()

    result = client.chat(
        "You are a health check. Answer in one lowercase word.",
        "Reply with exactly: pong",
        timeout=60,
    )

    assert result["content"].strip(), result
    assert result["request_id"], "the provider must return a traceable request id"
    assert result["model"]
    assert result["provider"] == "openrouter"
