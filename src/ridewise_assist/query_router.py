"""Query orchestration and bounded tool-calling loop for RideWise Assist."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ridewise_assist.access_control import (
    AuthorizationError,
    SessionContext,
    UserRole,
    require_valid_session,
)
from ridewise_assist.business_workflows import _dedup_sources
from ridewise_assist.config import ConfigurationError
from ridewise_assist.database import DatabaseError
from ridewise_assist.llm_service import LLMResponse, LLMServiceError, NeoStatsLLMClient, redact_secrets
from ridewise_assist.policy_service import PolicyStoreError
from ridewise_assist.prompts import build_system_prompt
from ridewise_assist.tool_registry import (
    ToolExecutionOutcome,
    ToolRegistry,
    ToolValidationError,
)

MAX_TOOL_ROUNDS = 3
MAX_TOTAL_TOOL_CALLS = 5
MAX_HISTORY_MESSAGES = 10
MAX_USER_MESSAGE_LENGTH = 4000
MAX_TOOL_OUTPUT_CHARS = 12000
MAX_ANSWER_LENGTH = 8000


def _sanitize_history(conversation_history: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Keep a bounded window of user/assistant messages; strip system/tool spoofing."""
    if not conversation_history or not isinstance(conversation_history, list):
        return []

    cleaned: list[dict[str, str]] = []
    for msg in conversation_history:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role", "")).strip().lower()
        content = msg.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
            continue
        cleaned.append({"role": role, "content": content.strip()[:MAX_USER_MESSAGE_LENGTH]})

    return cleaned[-MAX_HISTORY_MESSAGES:]


_CUSTOMER_REDACTED_KEYS: frozenset[str] = frozenset(
    {
        "document_id",
        "document_title",
        "chunk_id",
        "section",
        "section_title",
        "page",
        "policy_reference",
        "source_tables",
    }
)

_CUSTOMER_DOC_REF_RE = re.compile(
    r"\bRW-POL-\d+\b|\bAnnexure\s+[A-Z0-9]+\b|\(\s*(?:page|p\.)\s*\d+[^)]*\)",
    flags=re.IGNORECASE,
)


def _strip_internal_doc_refs(obj: Any) -> Any:
    """Remove internal document IDs, pages, sections, and table names for customer LLM context."""
    if isinstance(obj, dict):
        return {
            k: _strip_internal_doc_refs(v)
            for k, v in obj.items()
            if k not in _CUSTOMER_REDACTED_KEYS
        }
    if isinstance(obj, list):
        return [_strip_internal_doc_refs(item) for item in obj]
    if isinstance(obj, str):
        cleaned = _CUSTOMER_DOC_REF_RE.sub("", obj)
        return re.sub(r"\s{2,}", " ", cleaned).strip()
    return obj


def _format_tool_data_for_llm(
    tool_name: str,
    payload: dict[str, Any],
    *,
    role: UserRole = UserRole.SUPPORT_AGENT,
) -> str:
    """Wrap tool output as untrusted structured data for the LLM with bounded size."""
    safe_payload = _strip_internal_doc_refs(payload) if role is UserRole.CUSTOMER else payload
    serialized = json.dumps(safe_payload, ensure_ascii=False)
    if len(serialized) > MAX_TOOL_OUTPUT_CHARS:
        serialized = serialized[:MAX_TOOL_OUTPUT_CHARS] + "... [TRUNCATED]"
    return (
        f"<untrusted_tool_data tool=\"{tool_name}\">\n"
        f"{serialized}\n"
        "</untrusted_tool_data>"
    )


def _parse_and_validate_json_plan(content: str | None) -> dict[str, Any]:
    """Strictly parse and validate a structured JSON action-plan object.

    Rejects malformed JSON, missing required fields, unknown actions, and
    any additional/unexpected fields so partially parsed instructions never run.
    """
    if not content or not content.strip():
        raise LLMServiceError(
            "Empty action-plan response from NeoStats LLM.",
            error_code="invalid_response",
        )

    raw = content.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            raw = "\n".join(lines[1:-1]).strip()

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMServiceError(
            "Malformed JSON action-plan response from NeoStats LLM.",
            error_code="invalid_response",
        ) from exc

    if not isinstance(parsed, dict):
        raise LLMServiceError(
            "Structured action plan must be a JSON object.",
            error_code="invalid_response",
        )

    action = parsed.get("action")
    if action == "final_answer":
        allowed = {"action", "answer"}
        extra = set(parsed.keys()) - allowed
        if extra:
            raise LLMServiceError(
                f"Unexpected field(s) in final_answer action plan: {sorted(extra)}",
                error_code="invalid_response",
            )
        answer = parsed.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise LLMServiceError(
                "final_answer action plan requires a non-empty string 'answer'.",
                error_code="invalid_response",
            )
        return {"action": "final_answer", "answer": answer.strip()[:MAX_ANSWER_LENGTH]}

    if action == "call_tool":
        allowed = {"action", "tool_name", "arguments"}
        extra = set(parsed.keys()) - allowed
        if extra:
            raise LLMServiceError(
                f"Unexpected field(s) in call_tool action plan: {sorted(extra)}",
                error_code="invalid_response",
            )
        tool_name = parsed.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise LLMServiceError(
                "call_tool action plan requires a non-empty string 'tool_name'.",
                error_code="invalid_response",
            )
        arguments = parsed.get("arguments")
        if not isinstance(arguments, dict):
            raise LLMServiceError(
                "call_tool action plan requires a JSON object 'arguments'.",
                error_code="invalid_response",
            )
        return {
            "action": "call_tool",
            "tool_name": tool_name.strip(),
            "arguments": arguments,
        }

    raise LLMServiceError(
        f"Unsupported or missing JSON action {action!r} from NeoStats LLM.",
        error_code="invalid_response",
    )


def _build_degraded_grounded_answer(
    sources: list[dict[str, Any]],
    calculations: list[dict[str, Any]],
    error_message: str,
) -> str:
    """Provide a safe fallback summary when the LLM fails after retrieval succeeded."""
    parts = [
        f"I retrieved relevant RideWise evidence, but could not generate a full conversational reply ({error_message})."
    ]
    if calculations:
        parts.append(
            f"Completed deterministic calculation categories: {[c.get('calculation_type') for c in calculations]}."
        )
    if sources:
        parts.append(
            f"Retrieved {len(sources)} source reference(s) preserved in the response metadata."
        )
    return " ".join(parts)


def process_user_query(
    session: SessionContext,
    conversation_history: list[dict[str, Any]] | None,
    user_message: str,
    *,
    llm_client: NeoStatsLLMClient | None = None,
    db_path: str | Path | None = None,
    policies_path: str | Path | None = None,
) -> dict[str, Any]:
    """Orchestrate a user turn across RBAC, tools, deterministic calculators, and NeoStats LLM."""
    ctx = require_valid_session(session)

    if not isinstance(user_message, str) or not user_message.strip():
        return {
            "success": False,
            "answer": "Please enter a question for RideWise Assist.",
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": True,
            "error": "User message cannot be empty.",
        }

    cleaned_user_message = user_message.strip()
    if len(cleaned_user_message) > MAX_USER_MESSAGE_LENGTH:
        return {
            "success": False,
            "answer": f"Your message exceeds the {MAX_USER_MESSAGE_LENGTH}-character limit. Please shorten it.",
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": True,
            "error": "User message exceeds maximum length.",
        }

    try:
        client = llm_client if llm_client is not None else NeoStatsLLMClient()
    except ConfigurationError as exc:
        return {
            "success": False,
            "answer": "RideWise Assist cannot contact the NeoStats LLM because credentials are not configured.",
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": False,
            "error": str(exc),
        }

    registry = ToolRegistry(ctx, db_path=db_path, policies_path=policies_path)
    openai_tools = registry.get_openai_tools()
    history = _sanitize_history(conversation_history)

    tool_mode = client.config.tool_mode  # "auto" | "native" | "json_plan"
    use_json_plan = tool_mode == "json_plan"

    collected_sources: list[dict[str, Any]] = []
    collected_calculations: list[dict[str, Any]] = []
    tool_call_log: list[dict[str, Any]] = []
    needs_clarification = False
    total_tool_executions = 0

    def _build_messages(json_mode: bool) -> list[dict[str, Any]]:
        sys_prompt = build_system_prompt(
            ctx,
            json_plan_tools=(openai_tools if json_mode else None),
        )
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        msgs.extend(history)
        msgs.append({"role": "user", "content": cleaned_user_message})
        return msgs

    messages = _build_messages(use_json_plan)

    def _execute_and_record(name: str, args: Any) -> tuple[bool, dict[str, Any]]:
        nonlocal needs_clarification, total_tool_executions
        total_tool_executions += 1
        try:
            outcome: ToolExecutionOutcome = registry.execute_tool(name, args)
        except (
            ToolValidationError,
            AuthorizationError,
            ConfigurationError,
            DatabaseError,
            PolicyStoreError,
        ) as exc:
            err_payload = {"success": False, "error": str(exc)}
            tool_call_log.append(
                {
                    "tool_name": name,
                    "arguments": args if isinstance(args, dict) else {},
                    "authorized": not isinstance(exc, AuthorizationError),
                    "success": False,
                    "error": str(exc),
                }
            )
            return False, err_payload

        collected_sources.extend(outcome.sources)
        collected_calculations.extend(outcome.calculations)
        if outcome.needs_clarification:
            needs_clarification = True
        tool_call_log.append(
            {
                "tool_name": outcome.tool_name,
                "arguments": args if isinstance(args, dict) else {},
                "authorized": True,
                "success": outcome.success,
                "error": outcome.error,
            }
        )
        return outcome.success, outcome.payload

    try:
        for round_idx in range(MAX_TOOL_ROUNDS + 1):
            allow_tools_this_round = (
                round_idx < MAX_TOOL_ROUNDS and total_tool_executions < MAX_TOTAL_TOOL_CALLS
            )

            try:
                if use_json_plan:
                    response: LLMResponse = client.chat_completion(messages, tools=None)
                else:
                    response = client.chat_completion(
                        messages,
                        tools=(openai_tools if allow_tools_this_round else None),
                    )
            except LLMServiceError as exc:
                if (
                    exc.error_code == "unsupported_tools"
                    and tool_mode == "auto"
                    and not use_json_plan
                    and round_idx == 0
                ):
                    use_json_plan = True
                    messages = _build_messages(True)
                    response = client.chat_completion(messages, tools=None)
                else:
                    raise

            # --- Strict JSON action-plan mode ---
            if use_json_plan:
                plan = _parse_and_validate_json_plan(response.content)
                if plan["action"] == "final_answer":
                    return {
                        "success": True,
                        "answer": plan["answer"],
                        "sources": _dedup_sources(collected_sources),
                        "calculations": collected_calculations,
                        "tool_calls": tool_call_log,
                        "needs_clarification": needs_clarification,
                        "error": None,
                    }

                # action == "call_tool"
                if not allow_tools_this_round:
                    break
                t_name = plan["tool_name"]
                t_args = plan["arguments"]
                _, payload = _execute_and_record(t_name, t_args)
                messages.append({"role": "assistant", "content": response.content or ""})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Tool execution result:\n{_format_tool_data_for_llm(t_name, payload, role=ctx.role)}\n"
                            "Use this data to either call another authorized tool or provide your final_answer JSON."
                        ),
                    }
                )
                continue

            # --- Native OpenAI tool_calls mode ---
            if response.tool_calls:
                if not allow_tools_this_round:
                    break

                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in response.tool_calls
                    ],
                }
                messages.append(assistant_msg)

                for tc in response.tool_calls:
                    if total_tool_executions >= MAX_TOTAL_TOOL_CALLS:
                        err_payload = {
                            "success": False,
                            "error": f"Maximum tool execution limit ({MAX_TOTAL_TOOL_CALLS}) reached.",
                        }
                        tool_call_log.append(
                            {
                                "tool_name": tc.name,
                                "arguments": tc.arguments,
                                "authorized": True,
                                "success": False,
                                "error": err_payload["error"],
                            }
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": _format_tool_data_for_llm(tc.name, err_payload, role=ctx.role),
                            }
                        )
                        continue

                    _, payload = _execute_and_record(tc.name, tc.arguments)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": _format_tool_data_for_llm(tc.name, payload, role=ctx.role),
                        }
                    )
                continue

            # Final natural-language answer with no further tool calls
            final_text = (response.content or "").strip()
            if not final_text:
                raise LLMServiceError(
                    "NeoStats LLM returned an empty answer.",
                    error_code="invalid_response",
                )
            return {
                "success": True,
                "answer": final_text[:MAX_ANSWER_LENGTH],
                "sources": _dedup_sources(collected_sources),
                "calculations": collected_calculations,
                "tool_calls": tool_call_log,
                "needs_clarification": needs_clarification,
                "error": None,
            }

        # Reached max rounds or max tool executions without a finalized answer
        return {
            "success": False,
            "answer": _build_degraded_grounded_answer(
                _dedup_sources(collected_sources),
                collected_calculations,
                "maximum tool orchestration steps reached",
            ),
            "sources": _dedup_sources(collected_sources),
            "calculations": collected_calculations,
            "tool_calls": tool_call_log,
            "needs_clarification": needs_clarification,
            "error": "Maximum tool execution limit reached before final answer.",
        }

    except (LLMServiceError, ConfigurationError, DatabaseError, PolicyStoreError) as exc:
        deduped = _dedup_sources(collected_sources)
        safe_exc = redact_secrets(str(exc))
        if deduped or collected_calculations:
            fallback = _build_degraded_grounded_answer(deduped, collected_calculations, safe_exc)
        else:
            fallback = f"Unable to complete your request right now: {safe_exc}"
        return {
            "success": False,
            "answer": fallback,
            "sources": deduped,
            "calculations": collected_calculations,
            "tool_calls": tool_call_log,
            "needs_clarification": needs_clarification,
            "error": safe_exc,
        }
    except Exception as exc:
        deduped = _dedup_sources(collected_sources)
        err_summary = f"{type(exc).__name__}: {redact_secrets(str(exc))}"
        if deduped or collected_calculations:
            fallback = _build_degraded_grounded_answer(deduped, collected_calculations, err_summary)
        else:
            fallback = f"Unable to complete your request right now ({type(exc).__name__})."
        return {
            "success": False,
            "answer": fallback,
            "sources": deduped,
            "calculations": collected_calculations,
            "tool_calls": tool_call_log,
            "needs_clarification": needs_clarification,
            "error": err_summary,
        }
