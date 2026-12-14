"""Frontend session and conversation state controller for RideWise Assist.

This module bridges the Streamlit UI with the backend ``access_control`` and
``query_router`` layers without embedding any SQL, LLM calls, or financial math.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ridewise_assist.access_control import (
    AuthorizationError,
    SessionContext,
    SessionValidationError,
    create_session,
    require_valid_session,
)
from ridewise_assist.config import (
    ConfigurationError,
    load_env_file,
    load_neostats_config,
)
from ridewise_assist.database import DatabaseError, validate_database
from ridewise_assist.llm_service import NeoStatsLLMClient, redact_secrets
from ridewise_assist.policy_service import PolicyStoreError, load_policy_knowledge_base
from ridewise_assist.query_router import MAX_HISTORY_MESSAGES, process_user_query

DEFAULT_HISTORY_WINDOW = MAX_HISTORY_MESSAGES

QueryFn = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class BackendStatus:
    """Startup readiness status for RideWise Assist's in-process backend."""

    database_ready: bool
    policy_kb_ready: bool
    llm_ready: bool
    table_count: int = 0
    total_records: int = 0
    policy_doc_count: int = 0
    policy_chunk_count: int = 0
    llm_model: str | None = None
    database_error: str | None = None
    policy_error: str | None = None
    llm_error: str | None = None

    @property
    def all_ready(self) -> bool:
        return self.database_ready and self.policy_kb_ready and self.llm_ready


def bootstrap_backend(
    db_path: str | Path | None = None,
    policies_path: str | Path | None = None,
    *,
    load_env: bool = True,
) -> tuple[BackendStatus, NeoStatsLLMClient | None]:
    """Automatically initialize and warm up DB, Policy KB, and NeoStats LLM client."""
    if load_env:
        load_env_file()

    db_ready = False
    table_count = 0
    total_records = 0
    db_error: str | None = None
    try:
        report = validate_database(db_path)
        db_ready = bool(report.is_valid)
        table_count = len(report.tables)
        total_records = int(report.total_records)
        if not db_ready:
            db_error = "Database integrity or schema validation reported issues."
    except (ConfigurationError, DatabaseError) as exc:
        db_error = redact_secrets(str(exc))

    pol_ready = False
    pol_docs = 0
    pol_chunks = 0
    pol_error: str | None = None
    try:
        kb = load_policy_knowledge_base(policies_path)
        pol_ready = True
        pol_docs = len(kb.documents_by_id)
        pol_chunks = len(kb.chunks)
    except PolicyStoreError as exc:
        pol_error = redact_secrets(str(exc))

    llm_ready = False
    llm_model: str | None = None
    llm_error: str | None = None
    llm_client: NeoStatsLLMClient | None = None
    try:
        cfg = load_neostats_config()
        llm_client = NeoStatsLLMClient(cfg)
        llm_ready = True
        llm_model = cfg.model
    except ConfigurationError as exc:
        llm_error = redact_secrets(str(exc))

    return (
        BackendStatus(
            database_ready=db_ready,
            policy_kb_ready=pol_ready,
            llm_ready=llm_ready,
            table_count=table_count,
            total_records=total_records,
            policy_doc_count=pol_docs,
            policy_chunk_count=pol_chunks,
            llm_model=llm_model,
            database_error=db_error,
            policy_error=pol_error,
            llm_error=llm_error,
        ),
        llm_client,
    )


def init_ui_state(state: MutableMapping[str, Any]) -> None:
    """Initialize required keys in Streamlit session_state or any dict-like state."""
    if "session_context" not in state:
        state["session_context"] = None
    if "messages" not in state:
        state["messages"] = []
    if "setup_error" not in state:
        state["setup_error"] = None
    if "chat_error" not in state:
        state["chat_error"] = None
    if "backend_status" not in state:
        state["backend_status"] = None
    if "backend_llm_client" not in state:
        state["backend_llm_client"] = None


def start_user_session(
    state: MutableMapping[str, Any],
    role: str,
    customer_id: str | None = None,
    *,
    db_path: str | Path | None = None,
) -> tuple[bool, str | None]:
    """Create and validate a trusted backend SessionContext for the selected role."""
    init_ui_state(state)
    state["setup_error"] = None
    state["chat_error"] = None

    try:
        ctx = create_session(role=role, customer_id=customer_id, db_path=db_path)
    except (SessionValidationError, ConfigurationError, DatabaseError) as exc:
        safe_err = redact_secrets(str(exc))
        state["session_context"] = None
        state["setup_error"] = safe_err
        return False, safe_err
    except Exception:
        safe_err = "Unable to start session due to an unexpected configuration or database error."
        state["session_context"] = None
        state["setup_error"] = safe_err
        return False, safe_err

    state["session_context"] = ctx
    state["messages"] = []
    return True, None


def reset_conversation(state: MutableMapping[str, Any]) -> None:
    """Clear conversation messages while preserving the active role and customer_id."""
    init_ui_state(state)
    state["messages"] = []
    state["chat_error"] = None


def switch_role_reset(state: MutableMapping[str, Any]) -> None:
    """Clear both active session and conversation to return to the role setup screen."""
    init_ui_state(state)
    state["session_context"] = None
    state["messages"] = []
    state["setup_error"] = None
    state["chat_error"] = None


def build_bounded_history(
    messages: list[dict[str, Any]],
    *,
    max_messages: int = DEFAULT_HISTORY_WINDOW,
) -> list[dict[str, str]]:
    """Extract a bounded user/assistant history window for the backend orchestrator."""
    history: list[dict[str, str]] = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            history.append({"role": role, "content": content.strip()})
    return history[-max_messages:]


def _friendly_backend_error(raw_error: str | None) -> str:
    if not raw_error:
        return "RideWise Assist encountered an error processing your request."
    cleaned = redact_secrets(str(raw_error))
    if "Traceback" in cleaned:
        return "RideWise Assist encountered an internal processing error. Please try again."
    return cleaned


def submit_user_message(
    state: MutableMapping[str, Any],
    user_text: str,
    *,
    query_fn: QueryFn = process_user_query,
    llm_client: NeoStatsLLMClient | None = None,
    db_path: str | Path | None = None,
    policies_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Validate input and session, invoke backend query_router, and record the turn."""
    init_ui_state(state)
    state["chat_error"] = None

    if not isinstance(user_text, str) or not user_text.strip():
        state["chat_error"] = "Please enter a question before sending."
        return None

    try:
        session: SessionContext = require_valid_session(state.get("session_context"))
    except AuthorizationError:
        state["chat_error"] = "No active valid session. Please select a role to continue."
        return None

    cleaned_text = user_text.strip()
    prior_history = build_bounded_history(state["messages"])

    state["messages"].append({"role": "user", "content": cleaned_text})

    try:
        raw_response = query_fn(
            session,
            prior_history,
            cleaned_text,
            llm_client=llm_client,
            db_path=db_path,
            policies_path=policies_path,
        )
    except AuthorizationError as exc:
        safe_err = _friendly_backend_error(str(exc))
        assistant_msg = {
            "role": "assistant",
            "content": safe_err,
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": False,
            "success": False,
            "error": safe_err,
        }
        state["messages"].append(assistant_msg)
        state["chat_error"] = safe_err
        return assistant_msg
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "RideWise Assist backend call failed (%s): %s",
            type(exc).__name__,
            redact_secrets(str(exc)),
        )
        safe_err = _friendly_backend_error(
            f"Unable to complete your request due to an unexpected backend error ({type(exc).__name__})."
            if isinstance(exc, RuntimeError) is False
            else str(exc)
        )
        assistant_msg = {
            "role": "assistant",
            "content": "I could not process that request right now. Please try again.",
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": False,
            "success": False,
            "error": safe_err,
        }
        state["messages"].append(assistant_msg)
        state["chat_error"] = safe_err
        return assistant_msg

    if not isinstance(raw_response, dict) or not isinstance(raw_response.get("answer"), str):
        safe_err = "Received an invalid response format from the RideWise Assist backend."
        assistant_msg = {
            "role": "assistant",
            "content": safe_err,
            "sources": [],
            "calculations": [],
            "tool_calls": [],
            "needs_clarification": False,
            "success": False,
            "error": safe_err,
        }
        state["messages"].append(assistant_msg)
        state["chat_error"] = safe_err
        return assistant_msg

    success = bool(raw_response.get("success", False))
    err_text = (
        _friendly_backend_error(raw_response.get("error"))
        if raw_response.get("error")
        else None
    )
    answer_text = redact_secrets(raw_response["answer"]).strip()
    if not answer_text:
        answer_text = err_text or "No response content was returned."

    sources = raw_response.get("sources")
    calculations = raw_response.get("calculations")
    tool_calls = raw_response.get("tool_calls")

    assistant_msg = {
        "role": "assistant",
        "content": answer_text,
        "sources": list(sources) if isinstance(sources, list) else [],
        "calculations": list(calculations) if isinstance(calculations, list) else [],
        "tool_calls": list(tool_calls) if isinstance(tool_calls, list) else [],
        "needs_clarification": bool(raw_response.get("needs_clarification", False)),
        "success": success,
        "error": err_text,
    }
    state["messages"].append(assistant_msg)
    if not success and err_text:
        state["chat_error"] = err_text
    return assistant_msg

