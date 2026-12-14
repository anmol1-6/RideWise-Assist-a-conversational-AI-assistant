"""Automated tests for business calculation workflows backed by ridewise.db."""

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
from ridewise_assist.business_workflows import (  # noqa: E402
    analyze_booking_battery_fee,
    analyze_booking_damage_charge,
    analyze_booking_deposit,
    analyze_booking_late_fee,
    analyze_booking_refund,
    analyze_booking_rental_charge,
)
from ridewise_assist.config import get_database_path  # noqa: E402


def _require_real_db() -> Path:
    if not os.environ.get("RIDEWISE_DB_PATH", "").strip():
        pytest.skip("Set RIDEWISE_DB_PATH to run business workflow integration tests")
    return get_database_path()


def test_successful_customer_refund_v1_v2_reconciliation_and_failed_exclusion() -> None:
    _require_real_db()
    agent = create_session("support_agent")

    # 20 & 24: Customer refund analysis on B-1709 excludes FAILED PAY03126
    cust47 = create_session("customer", "CUST0047")
    res_1709 = analyze_booking_refund(cust47, "B-1709")
    assert res_1709["success"] is True
    assert res_1709["data"]["inputs"]["paid_rental_amount_ex_gst"] == "300.00"
    assert res_1709["data"]["entitlement"]["policy_version"] == "v2"
    assert res_1709["data"]["entitlement"]["total_refund_entitlement_incl_gst"] == "265.50"
    assert res_1709["data"]["actual_recorded_reconciliation"]["unreconciled_balance_incl_gst"] == "265.50"

    # 21 & 23: v1 policy selection & exact reconciliation on B-1163
    res_v1 = analyze_booking_refund(agent, "B-1163")
    assert res_v1["data"]["entitlement"]["policy_version"] == "v1"
    assert res_v1["data"]["entitlement"]["refund_percentage"] == "50"
    assert res_v1["data"]["actual_recorded_reconciliation"]["unreconciled_balance_incl_gst"] == "0.00"

    # 22 & 23: v2 policy selection (UTC/IST boundary) & exact reconciliation on B-1165
    res_v2 = analyze_booking_refund(agent, "B-1165")
    assert res_v2["data"]["entitlement"]["policy_version"] == "v2"
    assert res_v2["data"]["entitlement"]["refund_percentage"] == "75"
    assert res_v2["data"]["actual_recorded_reconciliation"]["unreconciled_balance_incl_gst"] == "0.00"


def test_late_return_missing_actual_return_and_gold_grace() -> None:
    _require_real_db()
    agent = create_session("support_agent")

    # 25: ONG booking B-1771 has NULL actual_return_at -> missing-input prompt
    missing = analyze_booking_late_fee(agent, "B-1771")
    assert missing["success"] is True
    assert missing["needs_clarification"] is True
    assert missing["data"]["missing_input"] == "actual_return_at"

    # 26: GOLD 30m inclusive grace (B-0788) vs 31m full lateness (B-0166)
    grace_ok = analyze_booking_late_fee(agent, "B-0788")
    assert grace_ok["needs_clarification"] is False
    assert grace_ok["calculations"][0]["final_result"]["gross_late_fee"] == "0.00"

    grace_exceeded = analyze_booking_late_fee(agent, "B-0166")
    assert grace_exceeded["calculations"][0]["intermediate_values"]["billable_hours"] == 1
    assert grace_exceeded["calculations"][0]["final_result"]["gross_late_fee"] == "159.30"


def test_battery_missing_level_and_below_10_pct_calculation() -> None:
    _require_real_db()
    agent = create_session("support_agent")

    # 27: Missing battery level on EV_BIKE B-1771 asks for input
    missing = analyze_booking_battery_fee(agent, "B-1771")
    assert missing["success"] is True
    assert missing["needs_clarification"] is True
    assert missing["data"]["missing_input"] == "return_battery_pct"

    # 28: B-0004 returned at 7% -> ₹150 + 18% GST = ₹177.00
    low = analyze_booking_battery_fee(agent, "B-0004")
    assert low["needs_clarification"] is False
    assert low["calculations"][0]["inputs"]["return_battery_pct"] == 7
    assert low["calculations"][0]["final_result"]["gross_fee"] == "177.00"


def test_damage_open_and_charged_claims() -> None:
    _require_real_db()
    agent = create_session("support_agent")

    # 29: OPEN claim DMG0002 -> not confirmed charge
    open_dmg = analyze_booking_damage_charge(agent, report_id="DMG0002")
    assert open_dmg["success"] is True
    assert open_dmg["calculations"][0]["intermediate_values"]["is_confirmed_charge"] is False
    assert open_dmg["calculations"][0]["final_result"]["confirmed_gross_charge"] == "0.00"

    # 30: CHARGED claim DMG0001 (₹350) -> confirmed ₹413.00 incl. GST
    charged_dmg = analyze_booking_damage_charge(agent, report_id="DMG0001")
    assert charged_dmg["success"] is True
    assert charged_dmg["calculations"][0]["intermediate_values"]["is_confirmed_charge"] is True
    assert charged_dmg["calculations"][0]["final_result"]["confirmed_gross_charge"] == "413.00"


def test_deposit_eligible_uncollected_vs_actually_collected() -> None:
    _require_real_db()
    # 31: B-0001 (CUST0001, BIKE) eligible up to ₹1000, actual collected ₹0.00
    cust1 = create_session("customer", "CUST0001")
    uncollected = analyze_booking_deposit(cust1, "B-0001")
    assert uncollected["success"] is True
    assert uncollected["calculations"][0]["intermediate_values"]["deposit_eligible"] is True
    assert uncollected["calculations"][0]["intermediate_values"]["is_mandatory"] is False
    assert uncollected["calculations"][0]["final_result"]["potential_deposit_amount"] == "1000.00"
    assert uncollected["calculations"][0]["final_result"]["actual_deposit_collected"] == "0.00"

    # 32: B-0015 (CUST0002, BIKE) eligible and ₹1000.00 actually collected
    cust2 = create_session("customer", "CUST0002")
    collected = analyze_booking_deposit(cust2, "B-0015")
    assert collected["success"] is True
    assert collected["calculations"][0]["final_result"]["actual_deposit_collected"] == "1000.00"


def test_rental_charge_uses_vehicle_rates_and_blocks_cross_customer() -> None:
    _require_real_db()
    agent = create_session("support_agent")
    cust1 = create_session("customer", "CUST0001")

    # 33: B-0013 (Ather 450X, 12h, ₹80/hr, ₹700/day -> capped at ₹700 + ₹126 GST = ₹826.00)
    rental = analyze_booking_rental_charge(agent, "B-0013")
    assert rental["success"] is True
    assert rental["calculations"][0]["inputs"]["hourly_rate"] == "80.0"
    assert rental["calculations"][0]["inputs"]["daily_rate"] == "700.0"
    assert rental["calculations"][0]["final_result"]["contractual_total_incl_gst"] == "826.00"

    # 34: CUST0001 cannot analyze CUST0003's booking B-0002 across any workflow
    for fn in (
        analyze_booking_refund,
        analyze_booking_late_fee,
        analyze_booking_battery_fee,
        analyze_booking_deposit,
        analyze_booking_rental_charge,
    ):
        denied = fn(cust1, "B-0002")
        assert denied["success"] is False
        assert denied["error"] == "Booking not found."

    denied_dmg = analyze_booking_damage_charge(cust1, booking_id="B-0002")
    assert denied_dmg["success"] is False
    assert denied_dmg["error"] == "Booking not found."
