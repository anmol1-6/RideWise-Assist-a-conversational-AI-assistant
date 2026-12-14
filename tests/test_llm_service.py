"""Automated tests for NeoStats LLM configuration and HTTP client (mocked transport)."""

from __future__ import annotations

import http.client
import json
import socket
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.config import (  # noqa: E402
    ConfigurationError,
    NeoStatsConfig,
    load_env_file,
    load_neostats_config,
)
from ridewise_assist.llm_service import (  # noqa: E402
    LLMServiceError,
    NeoStatsLLMClient,
    redact_secrets,
)


def _dummy_config(max_retries: int = 2) -> NeoStatsConfig:
    return NeoStatsConfig(
        base_url="https://neostats.example/v1",
        api_key="sk-neostats-secret-test-value-123456",
        model="neostats-chat-v1",
        timeout_seconds=5.0,
        max_retries=max_retries,
        max_tokens=512,
        tool_mode="auto",
    )


def test_missing_environment_configuration_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NEOSTATS_BASE_URL", raising=False)
    monkeypatch.delenv("NEOSTATS_API_KEY", raising=False)
    monkeypatch.delenv("NEOSTATS_MODEL", raising=False)
    with pytest.raises(ConfigurationError, match="NEOSTATS_BASE_URL"):
        load_neostats_config()

    monkeypatch.setenv("NEOSTATS_BASE_URL", "https://neostats.example/v1")
    with pytest.raises(ConfigurationError, match="NEOSTATS_API_KEY"):
        load_neostats_config()

    monkeypatch.setenv("NEOSTATS_API_KEY", "sk-dummy-key-999999999")
    with pytest.raises(ConfigurationError, match="NEOSTATS_MODEL"):
        load_neostats_config()


def test_valid_configuration_loads_and_masks_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEOSTATS_BASE_URL", "https://neostats.example/v1/")
    monkeypatch.setenv("NEOSTATS_API_KEY", "sk-dummy-key-999999999")
    monkeypatch.setenv("NEOSTATS_MODEL", "neostats-model-alpha")
    cfg = load_neostats_config()
    assert cfg.base_url == "https://neostats.example/v1"
    assert cfg.model == "neostats-model-alpha"
    assert "sk-dummy-key" not in repr(cfg)
    assert "REDACTED" in repr(cfg)


def test_successful_response_and_tool_call_parsing() -> None:
    captured: dict[str, object] = {}

    def fake_transport(url, headers, body, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["body"] = json.loads(body.decode("utf-8"))
        return (
            200,
            json.dumps(
                {
                    "model": "neostats-chat-v1",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_my_profile",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"total_tokens": 42},
                }
            ),
        )

    client = NeoStatsLLMClient(_dummy_config(), transport=fake_transport)
    resp = client.chat_completion(
        [{"role": "user", "content": "What is my tier?"}],
        tools=[{"type": "function", "function": {"name": "get_my_profile", "parameters": {}}}],
    )
    assert captured["url"] == "https://neostats.example/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-neostats-secret-test-value-123456"
    assert resp.tool_calls[0].name == "get_my_profile"
    assert resp.tool_calls[0].arguments == {}


def test_timeout_retries_and_raises_safe_error() -> None:
    calls = 0

    def timeout_transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        raise socket.timeout("timed out")

    client = NeoStatsLLMClient(_dummy_config(max_retries=2), transport=timeout_transport, sleep_fn=lambda _: None)
    with pytest.raises(LLMServiceError) as exc_info:
        client.chat_completion([{"role": "user", "content": "Hello"}])
    assert exc_info.value.error_code == "timeout"
    assert calls == 3


def test_http_429_rate_limit_retries_then_succeeds_or_fails_cleanly() -> None:
    attempts = 0

    def flaky_429_transport(url, headers, body, timeout):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return (429, '{"error": "rate limit exceeded"}')
        return (
            200,
            json.dumps({"choices": [{"message": {"role": "assistant", "content": "Recovered"}}]}),
        )

    client = NeoStatsLLMClient(_dummy_config(max_retries=2), transport=flaky_429_transport, sleep_fn=lambda _: None)
    resp = client.chat_completion([{"role": "user", "content": "Hi"}])
    assert resp.content == "Recovered"
    assert attempts == 3

    always_429 = NeoStatsLLMClient(
        _dummy_config(max_retries=1),
        transport=lambda u, h, b, t: (429, "slow down"),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(LLMServiceError) as exc_info:
        always_429.chat_completion([{"role": "user", "content": "Hi"}])
    assert exc_info.value.error_code == "rate_limited"


def test_http_5xx_retries_and_fails_cleanly() -> None:
    attempts = 0

    def server_err(url, headers, body, timeout):
        nonlocal attempts
        attempts += 1
        return (503, "service unavailable")

    client = NeoStatsLLMClient(_dummy_config(max_retries=1), transport=server_err, sleep_fn=lambda _: None)
    with pytest.raises(LLMServiceError) as exc_info:
        client.chat_completion([{"role": "user", "content": "Hi"}])
    assert exc_info.value.error_code == "server_error"
    assert attempts == 2


def test_invalid_api_responses_rejected() -> None:
    for bad_body in ("not-json", "[]", "{}", json.dumps({"choices": []}), json.dumps({"choices": [{"message": {"content": None}}]})):
        client = NeoStatsLLMClient(_dummy_config(max_retries=0), transport=lambda u, h, b, t, body=bad_body: (200, body))
        with pytest.raises(LLMServiceError) as exc_info:
            client.chat_completion([{"role": "user", "content": "Hi"}])
        assert exc_info.value.error_code == "invalid_response"


def test_credential_redaction_and_no_external_provider_fallback() -> None:
    secret = "sk-neostats-secret-test-value-123456"
    redacted = redact_secrets(f"Failed with Bearer {secret} and key {secret}", secret)
    assert secret not in redacted
    assert "***REDACTED***" in redacted

    # Ensure auth failure does not fall back to another URL or provider
    called_urls: list[str] = []

    def auth_fail(url, headers, body, timeout):
        called_urls.append(url)
        return (401, f"invalid key {secret}")

    client = NeoStatsLLMClient(_dummy_config(max_retries=2), transport=auth_fail)
    with pytest.raises(LLMServiceError) as exc_info:
        client.chat_completion([{"role": "user", "content": "Hi"}])
    assert exc_info.value.error_code == "auth_error"
    assert called_urls == ["https://neostats.example/v1/chat/completions"]
    assert secret not in str(exc_info.value)


def test_load_env_file_populates_missing_vars_without_overwriting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Comment line\n"
        "NEOSTATS_BASE_URL='https://neostats.example/v1'\n"
        'export NEOSTATS_API_KEY="sk-test-env-file-key"\n'
        "NEOSTATS_MODEL=gpt-test\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("NEOSTATS_BASE_URL", raising=False)
    monkeypatch.delenv("NEOSTATS_API_KEY", raising=False)
    monkeypatch.setenv("NEOSTATS_MODEL", "already-set-model")

    loaded = load_env_file(env_file)
    assert loaded == 2
    cfg = load_neostats_config()
    assert cfg.base_url == "https://neostats.example/v1"
    assert cfg.api_key == "sk-test-env-file-key"
    assert cfg.model == "already-set-model"


def test_adapts_reasoning_model_400_parameters() -> None:
    seen_payloads: list[dict[str, object]] = []

    def adapting_transport(url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8"))
        seen_payloads.append(payload)
        if "max_tokens" in payload:
            return (400, '{"error":{"message":"Use max_completion_tokens instead"}}')
        if "temperature" in payload:
            return (400, '{"error":{"message":"Unsupported value: temperature only the default (1)"}}')
        if "tools" in payload and payload.get("reasoning_effort") != "none":
            return (400, '{"error":{"message":"Function tools with reasoning_effort not supported; set reasoning_effort to \'none\'"}}')
        return (200, json.dumps({"choices": [{"message": {"role": "assistant", "content": "OK"}}]}))

    client = NeoStatsLLMClient(_dummy_config(max_retries=0), transport=adapting_transport)
    resp = client.chat_completion(
        [{"role": "user", "content": "Hi"}],
        tools=[{"type": "function", "function": {"name": "get_my_profile", "parameters": {}}}],
    )
    assert resp.content == "OK"
    assert len(seen_payloads) == 4
    assert "max_completion_tokens" in seen_payloads[-1]
    assert "max_tokens" not in seen_payloads[-1]
    assert "temperature" not in seen_payloads[-1]
    assert seen_payloads[-1]["reasoning_effort"] == "none"

    # Subsequent calls remember adapted schema without triggering extra 400 round-trips
    resp2 = client.chat_completion([{"role": "user", "content": "Again"}])
    assert resp2.content == "OK"
    assert len(seen_payloads) == 5


def test_http_exception_retries_and_raises_llm_service_error() -> None:
    calls = 0

    def disconnected_transport(url, headers, body, timeout):
        nonlocal calls
        calls += 1
        raise http.client.RemoteDisconnected("Remote end closed connection without response")

    client = NeoStatsLLMClient(
        _dummy_config(max_retries=1),
        transport=disconnected_transport,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(LLMServiceError) as exc_info:
        client.chat_completion([{"role": "user", "content": "what is the support hours"}])
    assert exc_info.value.error_code == "network_error"
    assert calls == 2


def test_placeholder_url_rejected_and_env_override_replaces_stale_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEOSTATS_BASE_URL", "https://...")
    monkeypatch.setenv("NEOSTATS_API_KEY", "sk-dummy-key-123456")
    monkeypatch.setenv("NEOSTATS_MODEL", "gpt-test")
    with pytest.raises(ConfigurationError, match="placeholder hostname"):
        load_neostats_config()

    env_file = tmp_path / ".env"
    env_file.write_text("NEOSTATS_BASE_URL=https://neostats.example/v1\n", encoding="utf-8")
    loaded = load_env_file(env_file, override=True)
    assert loaded == 1
    cfg = load_neostats_config()
    assert cfg.base_url == "https://neostats.example/v1"





