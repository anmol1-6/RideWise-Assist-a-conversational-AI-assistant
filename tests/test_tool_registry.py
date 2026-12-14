"""Automated tests for role-aware tool registration and calculation workflows."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.access_control import create_session  # noqa: E402
from ridewise_assist.config import get_database_path  # noqa: E402
from ridewise_assist.tool_registry import ToolRegistry, ToolValidationError  # noqa: E402


def _require_real_db() -> Path:
    if not os.environ.get("RIDEWISE_DB_PATH", "").strip():
        pytest.skip("Set RIDEWISE_DB_PATH to run tool registry integration tests")
    return get_database_path()


@pytest.fixture()
def cust_registry() -> ToolRegistry:
    _require_real_db()
    return ToolRegistry(create_session("customer", "CUST0001"))


@pytest.fixture()
def agent_registry() -> ToolRegistry:
    _require_real_db()
    return ToolRegistry(create_session("support_agent"))


def test_policy_search_registered_for_both_roles(
    cust_registry: ToolRegistry, agent_registry: ToolRegistry
) -> None:
    assert "search_ridewise_policies" in cust_registry.list_tool_names()
    assert "search_ridewise_policies" in agent_registry.list_tool_names()

    res = cust_registry.execute_tool(
        "search_ridewise_policies", {"query": "GOLD tier grace period 30 minutes", "top_k": 2}
    )
    assert res.success is True
    assert res.payload["result_count"] >= 1
    assert res.sources[0]["document_id"] == "RW-POL-04"


def test_customer_and_agent_tool_registration_separation(
    cust_registry: ToolRegistry, agent_registry: ToolRegistry
) -> None:
    cust_tools = set(cust_registry.list_tool_names())
    agent_tools = set(agent_registry.list_tool_names())

    # Customer tools present, agent analytics absent
    assert "get_my_profile" in cust_tools
    assert "analyze_my_booking_refund" in cust_tools
    assert "get_booking_status_summary" not in cust_tools
    assert "get_payment_summary" not in cust_tools
    assert "get_customer_profile" not in cust_tools

    # Agent tools present, contact export & arbitrary SQL absent
    assert "get_customer_profile" in agent_tools
    assert "get_payment_summary" in agent_tools
    assert "analyze_booking_refund" in agent_tools
    assert "get_customer_contact_for_agent" not in agent_tools
    for name in cust_tools | agent_tools:
        assert "sql" not in name.lower()


def test_unknown_tool_and_invalid_arguments_rejected(
    cust_registry: ToolRegistry, agent_registry: ToolRegistry
) -> None:
    with pytest.raises(ToolValidationError, match="not available"):
        cust_registry.execute_tool("run_arbitrary_sql", {"sql": "SELECT * FROM customers"})

    with pytest.raises(ToolValidationError, match="not available"):
        cust_registry.execute_tool("get_booking_status_summary", {})

    # Customer tools must reject any customer_id argument override
    with pytest.raises(ToolValidationError, match="Unexpected argument"):
        cust_registry.execute_tool("get_my_profile", {"customer_id": "CUST0002"})

    with pytest.raises(ToolValidationError, match="Unexpected argument"):
        cust_registry.execute_tool(
            "get_my_booking_details", {"booking_id": "B-0001", "customer_id": "CUST0002"}
        )

    # Wrong types & missing required args rejected
    with pytest.raises(ToolValidationError, match="Missing required"):
        agent_registry.execute_tool("get_booking_details", {})
    with pytest.raises(ToolValidationError, match="integer"):
        cust_registry.execute_tool("get_my_bookings", {"limit": True})


def test_customer_execution_uses_trusted_session_and_denies_cross_customer(
    cust_registry: ToolRegistry,
) -> None:
    own = cust_registry.execute_tool("get_my_profile", {})
    assert own.success is True
    assert own.payload["data"]["customer_id"] == "CUST0001"

    other = cust_registry.execute_tool("get_my_booking_details", {"booking_id": "B-0002"})
    assert other.success is False
    assert other.error == "Booking not found."


def test_composite_calculation_workflows_real_db(agent_registry: ToolRegistry) -> None:
    # Refund workflow: B-1729 (v2 75% entitlement, 0 recorded REFUND)
    ref = agent_registry.execute_tool("analyze_booking_refund", {"booking_id": "B-1729"})
    assert ref.success is True
    assert ref.calculations[0]["entitlement"]["refund_percentage"] == "75"
    assert ref.calculations[0]["entitlement"]["total_refund_entitlement_incl_gst"] == "354.00"
    assert ref.calculations[0]["actual_recorded_reconciliation"]["unreconciled_balance_incl_gst"] == "354.00"

    # Late-return workflow: B-0788 (GOLD 30m inclusive grace -> 0) vs B-0166 (31m -> 1 hr)
    late_ok = agent_registry.execute_tool("analyze_booking_late_fee", {"booking_id": "B-0788"})
    assert late_ok.success is True
    assert late_ok.calculations[0]["result"]["gross_late_fee"] == "0.00"

    late_fee = agent_registry.execute_tool("analyze_booking_late_fee", {"booking_id": "B-0166"})
    assert late_fee.success is True
    assert late_fee.calculations[0]["result"]["billable_hours"] == 1

    # Damage workflow: DMG0003 is DISPUTED (not confirmed)
    dmg = agent_registry.execute_tool("analyze_booking_damage_charge", {"report_id": "DMG0003"})
    assert dmg.success is True
    assert dmg.calculations[0]["result"]["is_confirmed_charge"] is False
    assert dmg.payload["data"]["claims"][0]["description"]["untrusted_data"] is True

    # Deposit & Rental workflows + JSON serializability (Requirement 19)
    dep = agent_registry.execute_tool("analyze_booking_deposit", {"booking_id": "B-0001"})
    assert dep.success is True
    assert dep.calculations[0]["intermediate_values"]["is_mandatory"] is False

    rental = agent_registry.execute_tool("analyze_booking_rental_charge", {"booking_id": "B-0013"})
    assert rental.success is True
    assert rental.calculations[0]["contractual_calculation"]["base_rental_charge"] == "700.00"

    import json
    for outcome in (ref, late_ok, late_fee, dmg, dep, rental):
        json.dumps(outcome.payload)
        json.dumps(outcome.sources)
        json.dumps(outcome.calculations)


def test_permission_check_enforced_even_if_registry_dict_tampered() -> None:
    _require_real_db()
    from ridewise_assist.access_control import AuthorizationError
    reg = ToolRegistry(create_session("customer", "CUST0001"))
    # Simulate an internal tampering bug trying to expose an agent spec on a customer registry
    agent_spec = reg._build_all_specs()["get_booking_status_summary"]
    reg._tools["get_booking_status_summary"] = agent_spec
    with pytest.raises(AuthorizationError):
        reg.execute_tool("get_booking_status_summary", {})

