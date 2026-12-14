"""NeoStats-hosted LLM client using the OpenAI-compatible Chat Completions HTTP contract.

Contract notes (verified from ``sample_open_ai_wrapper.py`` and the hackathon brief):
- Uses ``POST {NEOSTATS_BASE_URL}/chat/completions`` with ``Authorization: Bearer <key>``.
- Request payload uses ``model``, ``messages``, and optional ``tools``/``tool_choice``.
- Because live NeoStats event credentials are not present at build time, native
  tool-calling support is unverified on the live endpoint; this client supports both
  native OpenAI ``tools`` and a structured JSON action-plan fallback.
- Never falls back to any external LLM provider or hardcoded API credentials.
"""

from __future__ import annotations

import http.client
import json
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from ridewise_assist.config import NeoStatsConfig, load_neostats_config

TransportFn = Callable[[str, dict[str, str], bytes, float], tuple[int, str]]


class LLMServiceError(RuntimeError):
    """Safe, credential-redacted error raised on NeoStats LLM communication failures."""

    def __init__(self, message: str, *, error_code: str = "llm_error", status_code: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code


@dataclass(frozen=True)
class ToolCallRequest:
    """Normalized representation of a native tool call returned by the model."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResponse:
    """Normalized structured response from NeoStats chat completions."""

    content: str | None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    finish_reason: str | None = None
    model: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw_assistant_message: dict[str, Any] = field(default_factory=dict)


def redact_secrets(text: str, api_key: str | None = None) -> str:
    """Redact API keys and bearer tokens from error messages and logs."""
    cleaned = str(text)
    if api_key:
        cleaned = cleaned.replace(api_key, "***REDACTED***")
    cleaned = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer ***REDACTED***", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"sk-[A-Za-z0-9._\-]{8,}", "sk-***REDACTED***", cleaned)
    return cleaned


def _default_urllib_transport(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
) -> tuple[int, str]:
    """Execute HTTP POST via Python stdlib urllib without external dependencies."""
    req = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
            return status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return int(exc.code), raw


def _build_endpoint_url(base_url: str) -> str:
    stripped = base_url.rstrip("/")
    if stripped.endswith("/chat/completions"):
        return stripped
    return f"{stripped}/chat/completions"


class NeoStatsLLMClient:
    """Resilient client for the NeoStats-hosted OpenAI-compatible Chat Completions API."""

    def __init__(
        self,
        config: NeoStatsConfig | None = None,
        *,
        transport: TransportFn | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config if config is not None else load_neostats_config()
        self._transport = transport if transport is not None else _default_urllib_transport
        self._sleep = sleep_fn
        self._endpoint_url = _build_endpoint_url(self._config.base_url)
        self._use_completion_tokens = False
        self._omit_temperature = False
        self._reasoning_effort: str | None = None

    @property
    def config(self) -> NeoStatsConfig:
        return self._config

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.1,
    ) -> LLMResponse:
        """Send a chat completion request to NeoStats with bounded retries."""
        if not isinstance(messages, list) or not messages:
            raise LLMServiceError("messages must be a non-empty list.", error_code="invalid_request")

        payload = self._build_payload(messages, tools=tools, temperature=temperature)
        headers = {
            "Authorization": f"Bearer {self._config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        max_attempts = self._config.max_retries + 1
        max_param_adaptations = 4
        param_adaptations = 0
        attempt = 0
        last_error: LLMServiceError | None = None

        while attempt < max_attempts:
            body = json.dumps(payload).encode("utf-8")
            try:
                status_code, raw_body = self._transport(
                    self._endpoint_url,
                    headers,
                    body,
                    self._config.timeout_seconds,
                )
            except (TimeoutError, socket.timeout) as exc:
                last_error = LLMServiceError(
                    "The NeoStats LLM request timed out. Please try again.",
                    error_code="timeout",
                )
                if attempt + 1 < max_attempts:
                    self._sleep(min(2.0 ** attempt, 4.0))
                    attempt += 1
                    continue
                raise last_error from exc
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                safe_msg = redact_secrets(str(exc), self._config.api_key)
                last_error = LLMServiceError(
                    f"Network error contacting NeoStats LLM endpoint: {safe_msg}",
                    error_code="network_error",
                )
                if attempt + 1 < max_attempts:
                    self._sleep(min(2.0 ** attempt, 4.0))
                    attempt += 1
                    continue
                raise last_error from exc

            if status_code == 200:
                parsed = self._parse_success_response(raw_body)
                if (
                    parsed.finish_reason == "length"
                    and not (parsed.content or "").strip()
                    and not parsed.tool_calls
                    and self._reasoning_effort != "none"
                    and param_adaptations < max_param_adaptations
                ):
                    payload["reasoning_effort"] = "none"
                    self._reasoning_effort = "none"
                    param_adaptations += 1
                    continue
                return parsed

            if status_code in (401, 403):
                raise LLMServiceError(
                    "NeoStats LLM authentication failed. Verify NEOSTATS_API_KEY.",
                    error_code="auth_error",
                    status_code=status_code,
                )

            if status_code == 429:
                last_error = LLMServiceError(
                    "The NeoStats LLM is currently rate-limited. Please try again shortly.",
                    error_code="rate_limited",
                    status_code=429,
                )
                if attempt + 1 < max_attempts:
                    self._sleep(min(2.0 ** attempt, 4.0))
                    attempt += 1
                    continue
                raise last_error

            if 500 <= status_code < 600:
                last_error = LLMServiceError(
                    f"NeoStats LLM service returned temporary server error (HTTP {status_code}).",
                    error_code="server_error",
                    status_code=status_code,
                )
                if attempt + 1 < max_attempts:
                    self._sleep(min(2.0 ** attempt, 4.0))
                    attempt += 1
                    continue
                raise last_error

            if status_code == 400 and param_adaptations < max_param_adaptations:
                if self._adapt_payload_for_400(payload, raw_body):
                    param_adaptations += 1
                    continue

            # 4xx client errors (e.g., 400 when tools parameter is unsupported)
            safe_detail = redact_secrets(raw_body[:300], self._config.api_key)
            lower_detail = safe_detail.lower()
            if status_code == 400 and tools and ("tool" in lower_detail or "function" in lower_detail):
                raise LLMServiceError(
                    "Endpoint rejected native tools parameter.",
                    error_code="unsupported_tools",
                    status_code=400,
                )
            raise LLMServiceError(
                f"NeoStats LLM request failed (HTTP {status_code}): {safe_detail}",
                error_code="http_error",
                status_code=status_code,
            )

        assert last_error is not None
        raise last_error

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        temperature: float,
    ) -> dict[str, Any]:
        """Construct the chat completion request payload with learned model quirks."""
        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": messages,
        }
        if not self._omit_temperature:
            payload["temperature"] = temperature
        if self._use_completion_tokens:
            payload["max_completion_tokens"] = self._config.max_tokens
        else:
            payload["max_tokens"] = self._config.max_tokens
        if self._reasoning_effort is not None:
            payload["reasoning_effort"] = self._reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def _adapt_payload_for_400(self, payload: dict[str, Any], raw_body: str) -> bool:
        """Adapt request parameters when the endpoint specifies model schema requirements."""
        lower = raw_body.lower()
        changed = False
        if "max_tokens" in payload and "max_completion_tokens" in lower:
            payload.pop("max_tokens", None)
            payload["max_completion_tokens"] = self._config.max_tokens
            self._use_completion_tokens = True
            changed = True
        if "temperature" in payload and "temperature" in lower and (
            "unsupported_value" in lower or "only the default" in lower
        ):
            payload.pop("temperature", None)
            self._omit_temperature = True
            changed = True
        if payload.get("reasoning_effort") != "none" and "reasoning_effort" in lower and "'none'" in lower:
            payload["reasoning_effort"] = "none"
            self._reasoning_effort = "none"
            changed = True
        return changed

    def _parse_success_response(self, raw_body: str) -> LLMResponse:
        """Parse and strictly validate an OpenAI-compatible JSON completion body."""
        try:
            data = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise LLMServiceError(
                "Received non-JSON response from NeoStats LLM.",
                error_code="invalid_response",
            ) from exc

        if not isinstance(data, dict):
            raise LLMServiceError(
                "NeoStats LLM response root must be a JSON object.",
                error_code="invalid_response",
            )

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMServiceError(
                "NeoStats LLM response contained no choices.",
                error_code="invalid_response",
            )

        first = choices[0]
        if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
            raise LLMServiceError(
                "NeoStats LLM response choice is missing a valid 'message' object.",
                error_code="invalid_response",
            )

        msg = first["message"]
        content = msg.get("content")
        if content is not None and not isinstance(content, str):
            raise LLMServiceError(
                "NeoStats LLM message 'content' must be a string or null.",
                error_code="invalid_response",
            )

        parsed_calls: list[ToolCallRequest] = []
        raw_calls = msg.get("tool_calls")
        if raw_calls is not None:
            if not isinstance(raw_calls, list):
                raise LLMServiceError(
                    "NeoStats LLM 'tool_calls' must be a list.",
                    error_code="invalid_response",
                )
            for idx, tc in enumerate(raw_calls):
                if not isinstance(tc, dict):
                    raise LLMServiceError(
                        "Malformed tool call entry from NeoStats LLM.",
                        error_code="invalid_response",
                    )
                fn = tc.get("function")
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    raise LLMServiceError(
                        "Malformed tool call function specification from NeoStats LLM.",
                        error_code="invalid_response",
                    )
                raw_args = fn.get("arguments", "{}")
                if isinstance(raw_args, dict):
                    args_dict = raw_args
                elif isinstance(raw_args, str):
                    try:
                        args_dict = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError as exc:
                        raise LLMServiceError(
                            f"Malformed JSON arguments for tool '{fn['name']}'.",
                            error_code="invalid_response",
                        ) from exc
                else:
                    raise LLMServiceError(
                        f"Invalid tool arguments type for '{fn['name']}'.",
                        error_code="invalid_response",
                    )
                if not isinstance(args_dict, dict):
                    raise LLMServiceError(
                        f"Tool arguments for '{fn['name']}' must be a JSON object.",
                        error_code="invalid_response",
                    )
                tc_id = str(tc.get("id") or f"call_{idx}")
                parsed_calls.append(
                    ToolCallRequest(id=tc_id, name=fn["name"].strip(), arguments=args_dict)
                )

        if content is None and not parsed_calls:
            raise LLMServiceError(
                "NeoStats LLM returned neither message content nor tool calls.",
                error_code="invalid_response",
            )

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return LLMResponse(
            content=content,
            tool_calls=parsed_calls,
            finish_reason=first.get("finish_reason"),
            model=data.get("model"),
            usage=usage,
            raw_assistant_message=msg,
        )

