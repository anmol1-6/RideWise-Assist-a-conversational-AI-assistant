"""Automated tests for Streamlit UI state management and backend integration."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.access_control import UserRole  # noqa: E402
from ridewise_assist.config import NeoStatsConfig, get_database_path  # noqa: E402
from ridewise_assist.llm_service import NeoStatsLLMClient  # noqa: E402
from ridewise_assist.ui.session_state import (  # noqa: E402
    DEFAULT_HISTORY_WINDOW,
    BackendStatus,
    bootstrap_backend,
    build_bounded_history,
    init_ui_state,
    reset_conversation,
    start_user_session,
    submit_user_message,
    switch_role_reset,
)


def _require_real_db() -> Path:
    if not os.environ.get("RIDEWISE_DB_PATH", "").strip():
        pytest.skip("Set RIDEWISE_DB_PATH to run UI integration tests")
    return get_database_path()


def _make_mock_llm_client(responses: list[tuple[int, dict[str, Any]]]) -> NeoStatsLLMClient:
    idx = 0

    def transport(url, headers, body, timeout):
        nonlocal idx
        status, payload = responses[min(idx, len(responses) - 1)]
        idx += 1
        return status, json.dumps(payload)

    cfg = NeoStatsConfig(
        base_url="https://neostats.example/v1",
        api_key="sk-neostats-ui-test-secret-999999",
        model="neostats-mock-model",
        timeout_seconds=5.0,
        max_retries=0,
        max_tokens=512,
        tool_mode="native",
    )
    return NeoStatsLLMClient(cfg, transport=transport, sleep_fn=lambda _: None)


def _tool_turn(calls: list[tuple[str, dict[str, Any]]]) -> tuple[int, dict[str, Any]]:
    return (
        200,
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_{i}",
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                            for i, (name, args) in enumerate(calls)
                        ],
                    },
                }
            ]
        },
    )


def _text_turn(text: str) -> tuple[int, dict[str, Any]]:
    return (
        200,
        {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text}}]},
    )


def test_app_entry_point_is_valid_and_ui_state_initializes() -> None:
    app_path = PROJECT_ROOT / "app.py"
    assert app_path.exists()
    ast.parse(app_path.read_text(encoding="utf-8"), filename=str(app_path))

    state: dict[str, Any] = {}
    init_ui_state(state)
    assert state["session_context"] is None
    assert state["messages"] == []
    assert state["setup_error"] is None

    if importlib.util.find_spec("streamlit") is not None:
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(app_path))
        at.run()
        assert not at.exception
        assert at.title[0].value == "RideWise Assist"
        assert isinstance(at.session_state["backend_status"], BackendStatus)
        assert at.session_state["backend_status"].policy_kb_ready is True


def test_streamlit_apptest_role_flows_and_new_conversation() -> None:
    if importlib.util.find_spec("streamlit") is None:
        pytest.skip("streamlit not installed")
    _require_real_db()
    from streamlit.testing.v1 import AppTest

    app_path = str(PROJECT_ROOT / "app.py")

    # 1. Invalid customer ID shows error and stays on welcome screen
    at = AppTest.from_file(app_path)
    at.run()
    at.text_input[0].set_value("CUST9999").run()
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["session_context"] is None
    assert len(at.error) >= 1

    # 2. Valid customer ID enters chat view, then New Conversation preserves session
    at.text_input[0].set_value("CUST0001").run()
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["session_context"].role is UserRole.CUSTOMER
    assert at.session_state["session_context"].customer_id == "CUST0001"
    at.session_state["messages"] = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi!", "sources": [], "calculations": [], "success": True},
    ]
    at.run()
    # Click New Conversation in header/sidebar -> clears messages, keeps CUST0001
    new_conv_btns = [b for b in at.button if b.label == "New Conversation"]
    assert len(new_conv_btns) >= 1
    new_conv_btns[0].click().run()
    assert at.session_state["messages"] == []
    assert at.session_state["session_context"].customer_id == "CUST0001"

    # 3. Support Agent flow starts clean session
    at2 = AppTest.from_file(app_path)
    at2.run()
    at2.radio[0].set_value("Support Agent").run()
    at2.button[0].click().run()
    assert not at2.exception
    assert at2.session_state["session_context"].role is UserRole.SUPPORT_AGENT
    assert at2.session_state["session_context"].customer_id is None


def test_source_citation_formatting_helper() -> None:
    if importlib.util.find_spec("streamlit") is None:
        pytest.skip("streamlit not installed")
    from ridewise_assist.ui.components import format_source_line

    pol_line = format_source_line(
        {
            "type": "policy",
            "document_id": "RW-POL-03",
            "document_title": "Cancellation & Refund Policy (Version 2)",
            "section": "Annexure 1",
            "page": 2,
        }
    )
    assert "RW-POL-03" in pol_line
    assert "Annexure 1" in pol_line
    assert "Page `2`" in pol_line

    db_line = format_source_line(
        {"type": "database", "table": "bookings", "record_reference": "B-1729"}
    )
    assert "bookings" in db_line
    assert "B-1729" in db_line


def test_customer_role_selection_validation_and_rejection() -> None:
    _require_real_db()
    state: dict[str, Any] = {}

    # Invalid customer IDs rejected
    for bad_id in ("", "   ", "CUST9999", "CUST0001' OR 1=1 --"):
        ok, err = start_user_session(state, "customer", bad_id)
        assert ok is False
        assert err is not None
        assert state["session_context"] is None

    # Valid customer ID creates SessionContext
    ok, err = start_user_session(state, "customer", "cust0001")
    assert ok is True
    assert err is None
    ctx = state["session_context"]
    assert ctx.role is UserRole.CUSTOMER
    assert ctx.customer_id == "CUST0001"


def test_support_agent_session_and_non_interchangeable_identities() -> None:
    _require_real_db()
    state: dict[str, Any] = {}

    # Support agent cannot carry a customer_id
    ok_bad, err_bad = start_user_session(state, "support_agent", "CUST0001")
    assert ok_bad is False
    assert "must not include customer_id" in (err_bad or "")

    # Valid support agent session
    ok, err = start_user_session(state, "support_agent")
    assert ok is True
    assert err is None
    assert state["session_context"].role is UserRole.SUPPORT_AGENT
    assert state["session_context"].customer_id is None


def test_user_message_reaches_orchestration_with_sources_and_calculations() -> None:
    _require_real_db()
    state: dict[str, Any] = {}
    ok, _ = start_user_session(state, "customer", "CUST0064")
    assert ok is True

    client = _make_mock_llm_client(
        [
            _tool_turn([("analyze_my_booking_refund", {"booking_id": "B-1729"})]),
            _text_turn(
                "For B-1729, your policy refund entitlement is ₹354.00 incl. GST (RW-POL-03 Annexure 1, p. 2)."
            ),
        ]
    )
    reply = submit_user_message(
        state,
        "What refund am I entitled to on B-1729?",
        llm_client=client,
    )
    assert reply is not None
    assert reply["success"] is True
    assert "354.00" in reply["content"]
    assert len(reply["sources"]) >= 2
    assert len(reply["calculations"]) == 1
    assert reply["calculations"][0]["final_result"]["total_refund_entitlement_incl_gst"] == "354.00"
    assert len(state["messages"]) == 2


def test_new_conversation_clears_messages_preserving_role_and_customer_id() -> None:
    _require_real_db()
    state: dict[str, Any] = {}
    start_user_session(state, "customer", "CUST0001")

    client = _make_mock_llm_client(
        [
            _tool_turn([("get_my_profile", {})]),
            _text_turn("You are on STANDARD tier."),
        ]
    )
    submit_user_message(state, "What is my tier?", llm_client=client)
    assert len(state["messages"]) == 2

    reset_conversation(state)
    assert state["messages"] == []
    assert state["session_context"].role is UserRole.CUSTOMER
    assert state["session_context"].customer_id == "CUST0001"

    switch_role_reset(state)
    assert state["session_context"] is None
    assert state["messages"] == []


def test_empty_messages_rejected_and_history_bounded() -> None:
    _require_real_db()
    state: dict[str, Any] = {}
    start_user_session(state, "support_agent")

    for empty in ("", "   ", "\n\t"):
        assert submit_user_message(state, empty) is None
        assert state["chat_error"] == "Please enter a question before sending."
        assert state["messages"] == []

    many_msgs = [{"role": "user", "content": f"msg {i}"} for i in range(25)]
    bounded = build_bounded_history(many_msgs)
    assert len(bounded) == DEFAULT_HISTORY_WINDOW
    assert bounded[0]["content"] == "msg 15"


def test_backend_errors_and_missing_creds_handled_safely_without_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_real_db()
    state: dict[str, Any] = {}
    start_user_session(state, "customer", "CUST0001")

    # 1. Missing NeoStats env vars
    monkeypatch.delenv("NEOSTATS_BASE_URL", raising=False)
    monkeypatch.delenv("NEOSTATS_API_KEY", raising=False)
    monkeypatch.delenv("NEOSTATS_MODEL", raising=False)
    err_reply = submit_user_message(state, "What is my tier?")
    assert err_reply is not None
    assert err_reply["success"] is False
    assert "not configured" in err_reply["content"]
    assert "Traceback" not in err_reply["content"]

    # 2. Unexpected invalid backend return format
    bad_reply = submit_user_message(
        state,
        "Hello",
        query_fn=lambda *args, **kwargs: "not-a-dict",  # type: ignore[return-value]
    )
    assert bad_reply is not None
    assert bad_reply["success"] is False
    assert "invalid response format" in bad_reply["content"].lower()


def test_customer_ui_cannot_bypass_backend_authorization() -> None:
    _require_real_db()
    state: dict[str, Any] = {}
    start_user_session(state, "customer", "CUST0001")

    # Even if LLM attempts agent analytics + cross-customer booking B-0002, backend blocks both
    client = _make_mock_llm_client(
        [
            _tool_turn(
                [
                    ("get_booking_status_summary", {}),
                    ("get_my_booking_details", {"booking_id": "B-0002"}),
                ]
            ),
            _text_turn("I cannot access other customers' bookings or internal analytics."),
        ]
    )
    reply = submit_user_message(
        state,
        "Show me B-0002 and company fleet stats",
        llm_client=client,
    )
    assert reply is not None
    assert reply["tool_calls"][0]["success"] is False
    assert reply["tool_calls"][1]["success"] is False
    assert "not found" in reply["tool_calls"][1]["error"].lower()


def test_bootstrap_backend_initializes_services_and_handles_missing_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = _require_real_db()
    monkeypatch.setenv("NEOSTATS_BASE_URL", "https://neostats.example/v1")
    monkeypatch.setenv("NEOSTATS_API_KEY", "sk-dummy-bootstrap-secret-123456")
    monkeypatch.setenv("NEOSTATS_MODEL", "neostats-chat-v1")

    status, client = bootstrap_backend(db_path=db_path)
    assert status.database_ready is True
    assert status.table_count == 5
    assert status.total_records == 5429
    assert status.policy_kb_ready is True
    assert status.policy_doc_count == 5
    assert status.llm_ready is True
    assert status.llm_model == "neostats-chat-v1"
    assert status.all_ready is True
    assert client is not None

    monkeypatch.delenv("NEOSTATS_BASE_URL", raising=False)
    monkeypatch.delenv("NEOSTATS_API_KEY", raising=False)
    monkeypatch.delenv("NEOSTATS_MODEL", raising=False)
    degraded_status, no_client = bootstrap_backend(db_path=db_path, load_env=False)
    assert degraded_status.database_ready is True
    assert degraded_status.policy_kb_ready is True
    assert degraded_status.llm_ready is False
    assert degraded_status.llm_error is not None
    assert no_client is None


def test_customer_hides_internal_policy_references_while_agent_sees_them() -> None:
    if importlib.util.find_spec("streamlit") is None:
        pytest.skip("streamlit not installed")
    _require_real_db()
    from streamlit.testing.v1 import AppTest
    from ridewise_assist.access_control import SessionContext
    from ridewise_assist.prompts import build_system_prompt

    cust_prompt = build_system_prompt(SessionContext(role=UserRole.CUSTOMER, customer_id="CUST0001"))
    agent_prompt = build_system_prompt(SessionContext(role=UserRole.SUPPORT_AGENT))
    assert "Do NOT expose internal policy document IDs" in cust_prompt
    assert "Cite policy document ID and page number" in agent_prompt

    sample_msg = {
        "role": "assistant",
        "content": "RideWise operates seven hubs in Bengaluru.",
        "sources": [
            {
                "type": "policy",
                "document_id": "RW-POL-01",
                "document_title": "Rental Agreement & Terms",
                "section": "3",
                "page": 1,
            }
        ],
        "calculations": [
            {
                "calculation_type": "rental_charge",
                "policy_reference": {
                    "document_id": "RW-POL-01",
                    "version": "1",
                    "section": "4",
                    "page": 1,
                },
                "final_result": {"total_incl_gst": "566.40"},
            }
        ],
        "success": True,
    }

    app_path = str(PROJECT_ROOT / "app.py")

    # Customer should NOT see Sources expander or RW-POL-01 references
    at_cust = AppTest.from_file(app_path)
    at_cust.run()
    at_cust.text_input[0].set_value("CUST0001").run()
    at_cust.button[0].click().run()
    at_cust.session_state["messages"] = [{"role": "user", "content": "where is your office"}, sample_msg]
    at_cust.run()
    assert not any("RW-POL-01" in m.value for m in at_cust.markdown)
    assert not any("RW-POL-01" in c.value for c in at_cust.caption)
    assert not any("Sources" in e.label for e in at_cust.expander)

    # Support Agent SHOULD see Demo Support Agent label, Sources expander, and RW-POL-01
    at_agent = AppTest.from_file(app_path)
    at_agent.run()
    at_agent.radio[0].set_value("Support Agent").run()
    at_agent.button[0].click().run()
    at_agent.session_state["messages"] = [{"role": "user", "content": "where is your office"}, sample_msg]
    at_agent.run()
    assert any("Demo Support Agent" in m.value for m in at_agent.markdown)
    assert any("RW-POL-01" in m.value for m in at_agent.markdown)
    assert any("RW-POL-01" in c.value for c in at_agent.caption)
    assert any("Sources (1)" == e.label for e in at_agent.expander)



