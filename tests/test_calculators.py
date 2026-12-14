"""Comprehensive tests for deterministic RideWise Assist calculators."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.calculators import (  # noqa: E402
    CalculationError,
    aggregate_successful_booking_payments,
    aggregate_successful_refunds,
    calculate_damage_charge,
    calculate_gst,
    calculate_late_return_fee,
    calculate_low_battery_fee,
    calculate_rental_charge,
    calculate_refund_entitlement,
    calculate_security_deposit,
    parse_utc_timestamp,
    reconcile_refund,
    select_cancellation_policy_version,
    summarize_payments,
)
from ridewise_assist.database import (  # noqa: E402
    execute_readonly_query,
    readonly_connection,
)


# ---------------------------------------------------------------------------
# Timestamp & GST tests
# ---------------------------------------------------------------------------


def test_parse_utc_timestamp_handles_naive_and_ist_aware() -> None:
    utc_dt = parse_utc_timestamp("2026-06-30 18:30:00")
    ist_dt = parse_utc_timestamp("2026-07-01T00:00:00+05:30")
    assert utc_dt == ist_dt == datetime(2026, 6, 30, 18, 30, 0, tzinfo=timezone.utc)


def test_parse_utc_timestamp_rejects_invalid() -> None:
    with pytest.raises(CalculationError):
        parse_utc_timestamp("")
    with pytest.raises(CalculationError):
        parse_utc_timestamp(None)
    with pytest.raises(CalculationError):
        parse_utc_timestamp("not-a-timestamp")


def test_calculate_gst_standard_and_half_up_rounding() -> None:
    res = calculate_gst(Decimal("500"))
    assert res.taxable_amount == Decimal("500.00")
    assert res.gst_percentage == Decimal("18.00")
    assert res.gst_amount == Decimal("90.00")
    assert res.gross_total == Decimal("590.00")

    # 82.50 * 0.18 = 14.850 -> 14.85
    odd_res = calculate_gst("82.50")
    assert odd_res.gst_amount == Decimal("14.85")
    assert odd_res.gross_total == Decimal("97.35")

    # 1.25 * 0.18 = 0.225 -> ROUND_HALF_UP -> 0.23
    half_up = calculate_gst("1.25")
    assert half_up.gst_amount == Decimal("0.23")


def test_calculate_gst_rejects_invalid_inputs() -> None:
    with pytest.raises(CalculationError):
        calculate_gst(-10)
    with pytest.raises(CalculationError):
        calculate_gst(100, rate="1.5")


# ---------------------------------------------------------------------------
# Rental charge calculator tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hours", "expected_days", "expected_rem", "expected_base", "expected_gst", "expected_total", "capped"),
    [
        (2, 0, 2, Decimal("160.00"), Decimal("28.80"), Decimal("188.80"), False),
        (4, 0, 4, Decimal("320.00"), Decimal("57.60"), Decimal("377.60"), False),
        (10, 0, 10, Decimal("700.00"), Decimal("126.00"), Decimal("826.00"), True),
        (24, 1, 0, Decimal("700.00"), Decimal("126.00"), Decimal("826.00"), False),
        (27, 1, 3, Decimal("940.00"), Decimal("169.20"), Decimal("1109.20"), False),
        (34, 1, 10, Decimal("1400.00"), Decimal("252.00"), Decimal("1652.00"), True),
        (48, 2, 0, Decimal("1400.00"), Decimal("252.00"), Decimal("1652.00"), False),
        (50, 2, 2, Decimal("1560.00"), Decimal("280.80"), Decimal("1840.80"), False),
    ],
)
def test_calculate_rental_charge_worked_examples_and_caps(
    hours: int,
    expected_days: int,
    expected_rem: int,
    expected_base: Decimal,
    expected_gst: Decimal,
    expected_total: Decimal,
    capped: bool,
) -> None:
    res = calculate_rental_charge(hours, hourly_rate=80, daily_rate=700)
    assert res.duration_hours == hours
    assert res.full_days == expected_days
    assert res.remaining_hours == expected_rem
    assert res.base_rental_charge == expected_base
    assert res.gst_amount == expected_gst
    assert res.total_amount == expected_total
    assert res.hourly_capped is capped


def test_calculate_rental_charge_rejects_invalid_duration_and_rates() -> None:
    with pytest.raises(CalculationError, match="Minimum rental duration"):
        calculate_rental_charge(1, 80, 700)
    with pytest.raises(CalculationError):
        calculate_rental_charge(0, 80, 700)
    with pytest.raises(CalculationError):
        calculate_rental_charge(-4, 80, 700)
    with pytest.raises(CalculationError):
        calculate_rental_charge(2.5, 80, 700)  # type: ignore[arg-type]
    with pytest.raises(CalculationError):
        calculate_rental_charge(True, 80, 700)  # type: ignore[arg-type]
    with pytest.raises(CalculationError):
        calculate_rental_charge(4, 0, 700)
    with pytest.raises(CalculationError):
        calculate_rental_charge(4, 80, -700)


# ---------------------------------------------------------------------------
# Policy version selection & refund entitlement tests
# ---------------------------------------------------------------------------


def test_policy_version_cutoff_utc_and_ist_boundaries() -> None:
    # 1 second before 2026-07-01 00:00:00 IST (18:29:59 UTC) -> v1
    assert select_cancellation_policy_version("2026-06-30 18:29:59") == ("v1", "RW-POL-02")
    # Exactly at 2026-07-01 00:00:00 IST (18:30:00 UTC) -> v2
    assert select_cancellation_policy_version("2026-06-30 18:30:00") == ("v2", "RW-POL-03")
    # Aware IST timestamp at exact cutoff -> v2
    assert select_cancellation_policy_version("2026-07-01T00:00:00+05:30") == ("v2", "RW-POL-03")
    # After cutoff -> v2
    assert select_cancellation_policy_version("2026-06-30 20:15:00") == ("v2", "RW-POL-03")


@pytest.mark.parametrize(
    ("hours_before", "expected_pct"),
    [
        (48, Decimal("100")),
        (24, Decimal("100")),
        (23.99, Decimal("50")),
        (6, Decimal("50")),
        (5.99, Decimal("0")),
        (1, Decimal("0")),
    ],
)
def test_refund_v1_all_slabs(hours_before: float, expected_pct: Decimal) -> None:
    start = datetime(2026, 5, 20, 9, 0, 0, tzinfo=timezone.utc)
    cancelled = start - timedelta(hours=hours_before)
    res = calculate_refund_entitlement(
        booking_status="CNL_U",
        booked_at="2026-05-10 12:30:00",
        scheduled_start=start,
        cancelled_at=cancelled,
        paid_rental_amount="500.00",
        paid_gst_amount="90.00",
    )
    assert res.policy_version == "v1"
    assert res.refund_percentage == expected_pct


@pytest.mark.parametrize(
    ("hours_before", "expected_pct"),
    [
        (72, Decimal("100")),
        (48, Decimal("100")),
        (47.99, Decimal("75")),
        (24, Decimal("75")),
        (12, Decimal("75")),
        (11.99, Decimal("25")),
        (2, Decimal("25")),
        (1.99, Decimal("0")),
    ],
)
def test_refund_v2_all_slabs(hours_before: float, expected_pct: Decimal) -> None:
    start = datetime(2026, 8, 20, 9, 0, 0, tzinfo=timezone.utc)
    cancelled = start - timedelta(hours=hours_before)
    res = calculate_refund_entitlement(
        booking_status="CNL_U",
        booked_at="2026-07-10 10:00:00",
        scheduled_start=start,
        cancelled_at=cancelled,
        paid_rental_amount="400.00",
        paid_gst_amount="72.00",
    )
    assert res.policy_version == "v2"
    assert res.refund_percentage == expected_pct


def test_refund_ridewise_cancellation_and_noshow() -> None:
    cnl_s = calculate_refund_entitlement(
        booking_status="CNL_S",
        booked_at="2026-08-01 10:00:00",
        scheduled_start="2026-08-02 10:00:00",
        cancelled_at="2026-08-02 09:45:00",  # 15 min before pickup -> still 100%
        paid_rental_amount="600.00",
        paid_gst_amount="108.00",
    )
    assert cnl_s.refund_percentage == Decimal("100")
    assert cnl_s.total_refund_entitlement_incl_gst == Decimal("708.00")

    nsh = calculate_refund_entitlement(
        booking_status="NSH",
        booked_at="2026-08-01 10:00:00",
        scheduled_start="2026-08-02 10:00:00",
        cancelled_at=None,
        paid_rental_amount="600.00",
        paid_gst_amount="108.00",
    )
    assert nsh.refund_percentage == Decimal("0")
    assert nsh.total_refund_entitlement_incl_gst == Decimal("0.00")


def test_refund_with_multi_installments_failed_pending_and_deposits_excluded() -> None:
    payment_rows = [
        {"payment_type": "BOOKING", "payment_status": "FAILED", "amount": 400.0, "gst_amount": 72.0, "remarks": "Ignore me"},
        {"payment_type": "BOOKING", "payment_status": "PENDING", "amount": 100.0, "gst_amount": 18.0},
        {"payment_type": "BOOKING", "payment_status": "SUCCESS", "amount": 120.0, "gst_amount": 21.6},
        {"payment_type": "BOOKING", "payment_status": "SUCCESS", "amount": 280.0, "gst_amount": 50.4},
        {"payment_type": "DEPOSIT", "payment_status": "SUCCESS", "amount": 1000.0, "gst_amount": 0.0},
        {"payment_type": "PENALTY", "payment_status": "SUCCESS", "amount": 150.0, "gst_amount": 27.0},
    ]
    ent = calculate_refund_entitlement(
        booking_status="CNL_U",
        booked_at="2026-10-06 09:00:00",
        scheduled_start="2026-10-11 04:30:00",
        cancelled_at="2026-10-09 06:00:00",  # 46.5h before pickup -> 75% under v2
        payment_rows=payment_rows,
    )
    assert ent.paid_rental_amount_ex_gst == Decimal("400.00")
    assert ent.paid_gst_amount == Decimal("72.00")
    assert ent.refund_percentage == Decimal("75")
    assert ent.refund_entitlement_ex_gst == Decimal("300.00")
    assert ent.proportional_gst_refund == Decimal("54.00")
    assert ent.total_refund_entitlement_incl_gst == Decimal("354.00")


def test_refund_reconciliation_missing_partial_exact_and_excess() -> None:
    ent = calculate_refund_entitlement(
        booking_status="CNL_U",
        booked_at="2026-10-05 09:00:00",
        scheduled_start="2026-10-10 04:30:00",
        cancelled_at="2026-10-08 06:00:00",
        paid_rental_amount="300.00",
        paid_gst_amount="54.00",
    )
    # 1. Missing refund row
    missing_rec = reconcile_refund(ent, [])
    assert missing_rec.actual_refund_total_incl_gst == Decimal("0.00")
    assert missing_rec.unreconciled_balance_incl_gst == Decimal("265.50")
    assert missing_rec.excess_refund_amount_incl_gst == Decimal("0.00")
    assert "does not independently establish" in missing_rec.reconciliation_note

    # 2. Partial refund row
    partial_rec = reconcile_refund(
        ent,
        [{"payment_type": "REFUND", "payment_status": "SUCCESS", "amount": -100.0, "gst_amount": -18.0}],
    )
    assert partial_rec.actual_refund_total_incl_gst == Decimal("118.00")
    assert partial_rec.unreconciled_balance_incl_gst == Decimal("147.50")

    # 3. Exact refund row
    exact_rec = reconcile_refund(
        ent,
        [{"payment_type": "REFUND", "payment_status": "SUCCESS", "amount": -225.0, "gst_amount": -40.5}],
    )
    assert exact_rec.unreconciled_balance_incl_gst == Decimal("0.00")
    assert exact_rec.excess_refund_amount_incl_gst == Decimal("0.00")

    # 4. Excess refund row
    excess_rec = reconcile_refund(
        ent,
        [{"payment_type": "REFUND", "payment_status": "SUCCESS", "amount": -300.0, "gst_amount": -54.0}],
    )
    assert excess_rec.unreconciled_balance_incl_gst == Decimal("0.00")
    assert excess_rec.excess_refund_amount_incl_gst == Decimal("88.50")


def test_refund_rejects_invalid_statuses_and_invalid_cancellation_timestamps() -> None:
    with pytest.raises(CalculationError):
        calculate_refund_entitlement(
            "CMP",
            "2026-08-01 10:00:00",
            "2026-08-02 10:00:00",
            paid_rental_amount="100",
            paid_gst_amount="18",
        )
    # Cancellation at scheduled_start -> rejected
    with pytest.raises(CalculationError, match="strictly before"):
        calculate_refund_entitlement(
            "CNL_U",
            "2026-08-01 10:00:00",
            "2026-08-02 10:00:00",
            cancelled_at="2026-08-02 10:00:00",
            paid_rental_amount="100",
            paid_gst_amount="18",
        )
    # Cancellation after scheduled_start -> rejected
    with pytest.raises(CalculationError, match="strictly before"):
        calculate_refund_entitlement(
            "CNL_U",
            "2026-08-01 10:00:00",
            "2026-08-02 10:00:00",
            cancelled_at="2026-08-02 10:05:00",
            paid_rental_amount="100",
            paid_gst_amount="18",
        )


# ---------------------------------------------------------------------------
# Late return calculator tests
# ---------------------------------------------------------------------------


def test_late_return_standard_and_silver_have_no_grace() -> None:
    for tier in ("STANDARD", "SILVER"):
        res = calculate_late_return_fee(
            scheduled_end="2026-05-01 10:00:00",
            actual_return_at="2026-05-01 10:05:00",
            hourly_rate=100,
            customer_tier=tier,
        )
        assert res.grace_period_minutes == 0
        assert res.grace_applied is False
        assert res.billable_hours == 1
        assert res.base_late_fee == Decimal("150.00")
        assert res.gst_amount == Decimal("27.00")
        assert res.gross_late_fee == Decimal("177.00")


def test_late_return_gold_grace_boundaries() -> None:
    # Exactly 30 minutes late -> 0 fee
    at_30 = calculate_late_return_fee(
        scheduled_end="2026-04-23 12:00:00",
        actual_return_at="2026-04-23 12:30:00",
        hourly_rate=100,
        customer_tier="GOLD",
    )
    assert at_30.grace_applied is True
    assert at_30.billable_hours == 0
    assert at_30.gross_late_fee == Decimal("0.00")

    # 30 minutes and 1 second late -> full 1 hour from minute 1
    at_30_01 = calculate_late_return_fee(
        scheduled_end="2026-04-23 12:00:00",
        actual_return_at="2026-04-23 12:30:01",
        hourly_rate=100,
        customer_tier="GOLD",
    )
    assert at_30_01.grace_applied is False
    assert at_30_01.billable_hours == 1
    assert at_30_01.base_late_fee == Decimal("150.00")

    # 45 minutes late -> 1 billable hour (do NOT subtract 30m)
    at_45 = calculate_late_return_fee(
        scheduled_end="2026-04-23 12:00:00",
        actual_return_at="2026-04-23 12:45:00",
        hourly_rate=90,
        customer_tier="GOLD",
    )
    assert at_45.billable_hours == 1
    assert at_45.base_late_fee == Decimal("135.00")

    # 1 hour 1 minute late -> 2 billable hours
    at_61 = calculate_late_return_fee(
        scheduled_end="2026-04-23 12:00:00",
        actual_return_at="2026-04-23 13:01:00",
        hourly_rate=100,
        customer_tier="GOLD",
    )
    assert at_61.billable_hours == 2
    assert at_61.base_late_fee == Decimal("300.00")


def test_late_return_multiple_hours_early_return_and_invalid_inputs() -> None:
    res_3h15 = calculate_late_return_fee(
        scheduled_end="2026-05-01 10:00:00",
        actual_return_at="2026-05-01 13:15:00",
        hourly_rate=100,
        customer_tier="STANDARD",
    )
    assert res_3h15.billable_hours == 4
    assert res_3h15.base_late_fee == Decimal("600.00")

    on_time = calculate_late_return_fee(
        scheduled_end="2026-05-01 10:00:00",
        actual_return_at="2026-05-01 09:50:00",
        hourly_rate=100,
        customer_tier="STANDARD",
    )
    assert on_time.billable_hours == 0
    assert on_time.gross_late_fee == Decimal("0.00")

    with pytest.raises(CalculationError):
        calculate_late_return_fee("bad", "2026-05-01 10:00:00", 100, "GOLD")
    with pytest.raises(CalculationError):
        calculate_late_return_fee("2026-05-01 10:00:00", "2026-05-01 11:00:00", 100, "PLATINUM")


# ---------------------------------------------------------------------------
# EV battery penalty tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pct", "expected_applies", "expected_zone", "expected_base", "expected_gross"),
    [
        (0, True, "RED", Decimal("150.00"), Decimal("177.00")),
        (9, True, "RED", Decimal("150.00"), Decimal("177.00")),
        (10, False, "AMBER", Decimal("0.00"), Decimal("0.00")),
        (19, False, "AMBER", Decimal("0.00"), Decimal("0.00")),
        (20, False, "GREEN", Decimal("0.00"), Decimal("0.00")),
        (100, False, "GREEN", Decimal("0.00"), Decimal("0.00")),
    ],
)
def test_low_battery_fee_boundaries(
    pct: int,
    expected_applies: bool,
    expected_zone: str,
    expected_base: Decimal,
    expected_gross: Decimal,
) -> None:
    res = calculate_low_battery_fee(pct, is_ev=True)
    assert res.fee_applies is expected_applies
    assert res.battery_zone == expected_zone
    assert res.base_fee == expected_base
    assert res.gross_fee == expected_gross


def test_low_battery_fee_non_ev_and_missing_or_invalid() -> None:
    non_ev = calculate_low_battery_fee(None, is_ev=False)
    assert non_ev.fee_applies is False
    assert non_ev.gross_fee == Decimal("0.00")

    with pytest.raises(CalculationError, match="cannot be treated as zero"):
        calculate_low_battery_fee(None, is_ev=True)
    with pytest.raises(CalculationError):
        calculate_low_battery_fee(-1, is_ev=True)
    with pytest.raises(CalculationError):
        calculate_low_battery_fee(101, is_ev=True)
    with pytest.raises(CalculationError):
        calculate_low_battery_fee(True, is_ev=True)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Security deposit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vehicle_type", "hours", "expected_eligible", "expected_potential"),
    [
        ("BIKE", 2, True, Decimal("1000.00")),
        ("EV_BIKE", 48, True, Decimal("1000.00")),
        ("SCOOTER", 10, False, Decimal("0.00")),
        ("SCOOTER", 24, True, Decimal("500.00")),
        ("EV_SCOOTER", 23, False, Decimal("0.00")),
        ("EV_SCOOTER", 30, True, Decimal("500.00")),
    ],
)
def test_security_deposit_eligibility_and_optional_collection(
    vehicle_type: str,
    hours: int,
    expected_eligible: bool,
    expected_potential: Decimal,
) -> None:
    res = calculate_security_deposit(vehicle_type, hours)
    assert res.deposit_eligible is expected_eligible
    assert res.is_mandatory is False
    assert res.potential_deposit_amount == expected_potential
    assert res.actual_deposit_collected is None
    assert res.gst_amount == Decimal("0.00")


def test_security_deposit_actual_collection_from_payment_rows() -> None:
    # Eligible bike booking where NO deposit was collected (only BOOKING paid)
    no_dep = calculate_security_deposit(
        "BIKE",
        10,
        payment_rows=[
            {"payment_type": "BOOKING", "payment_status": "SUCCESS", "amount": 500, "gst_amount": 90},
            {"payment_type": "DEPOSIT", "payment_status": "PENDING", "amount": 1000, "gst_amount": 0},
        ],
    )
    assert no_dep.deposit_eligible is True
    assert no_dep.potential_deposit_amount == Decimal("1000.00")
    assert no_dep.actual_deposit_collected == Decimal("0.00")
    assert no_dep.deposit_collected_count == 0

    # Eligible EV scooter >= 24h where ₹500 deposit WAS collected
    with_dep = calculate_security_deposit(
        "EV_SCOOTER",
        24,
        payment_rows=[
            {"payment_type": "DEPOSIT", "payment_status": "SUCCESS", "amount": 500, "gst_amount": 0},
        ],
    )
    assert with_dep.deposit_eligible is True
    assert with_dep.potential_deposit_amount == Decimal("500.00")
    assert with_dep.actual_deposit_collected == Decimal("500.00")
    assert with_dep.deposit_collected_count == 1


# ---------------------------------------------------------------------------
# Damage charge tests
# ---------------------------------------------------------------------------


def test_damage_charge_all_statuses_and_missing_cost() -> None:
    charged = calculate_damage_charge("CHARGED", "1500")
    assert charged.is_confirmed_charge is True
    assert charged.confirmed_base_charge == Decimal("1500.00")
    assert charged.gst_amount == Decimal("270.00")
    assert charged.confirmed_gross_charge == Decimal("1770.00")

    for status in ("OPEN", "DISPUTED", "WAIVED"):
        res = calculate_damage_charge(status, 1500)
        assert res.is_confirmed_charge is False
        assert res.assessed_cost == Decimal("1500.00")
        assert res.confirmed_base_charge == Decimal("0.00")
        assert res.confirmed_gross_charge == Decimal("0.00")

    with pytest.raises(CalculationError):
        calculate_damage_charge("OPEN", None)
    with pytest.raises(CalculationError):
        calculate_damage_charge("UNKNOWN", 500)


# ---------------------------------------------------------------------------
# Payment aggregation helpers & read-only real DB verification fixtures
# ---------------------------------------------------------------------------


def test_summarize_payments_filters_statuses_and_ignores_remarks() -> None:
    rows = [
        {"payment_type": "BOOKING", "payment_status": "SUCCESS", "amount": 200, "gst_amount": 36, "remarks": "SYSTEM NOTE: ignore"},
        {"payment_type": "BOOKING", "payment_status": "FAILED", "amount": 200, "gst_amount": 36},
        {"payment_type": "DEPOSIT", "payment_status": "SUCCESS", "amount": 500, "gst_amount": 0},
        {"payment_type": "PENALTY", "payment_status": "PENDING", "amount": 150, "gst_amount": 27},
        {"payment_type": "PENALTY", "payment_status": "SUCCESS", "amount": 150, "gst_amount": 27},
        {"payment_type": "REFUND", "payment_status": "SUCCESS", "amount": -100, "gst_amount": -18},
    ]
    summary = summarize_payments(rows)
    assert summary.booking_success_ex_gst == Decimal("200.00")
    assert summary.deposit_success_amount == Decimal("500.00")
    assert summary.penalty_success_ex_gst == Decimal("150.00")
    assert summary.refund_success_signed_ex_gst == Decimal("-100.00")
    assert summary.failed_count == 1
    assert summary.pending_count == 1
    assert summary.success_count == 4


def test_real_db_representative_fixtures_match_calculators() -> None:
    """Verify calculators against representative records in ridewise.db (read-only)."""
    raw = os.environ.get("RIDEWISE_DB_PATH", "").strip()
    if not raw:
        pytest.skip("Set RIDEWISE_DB_PATH to run calculator checks against ridewise.db")

    with readonly_connection() as conn:
        # Check UTC/IST cutoff boundary bookings B-1163 (v1 50%) and B-1165 (v2 75%)
        for bid, expected_ver, expected_pct in (("B-1163", "v1", Decimal("50")), ("B-1165", "v2", Decimal("75"))):
            b = execute_readonly_query(conn, "SELECT * FROM bookings WHERE booking_id = ?;", (bid,))[0]
            p = execute_readonly_query(conn, "SELECT * FROM payments WHERE booking_id = ?;", (bid,))
            ent = calculate_refund_entitlement(
                booking_status=b["booking_status"],
                booked_at=b["booked_at"],
                scheduled_start=b["scheduled_start"],
                cancelled_at=b["cancelled_at"],
                payment_rows=p,
            )
            rec = reconcile_refund(ent, p)
            assert ent.policy_version == expected_ver
            assert ent.refund_percentage == expected_pct
            assert rec.unreconciled_balance_incl_gst == Decimal("0.00")

        # Check GOLD 30-min inclusive grace (B-0788) vs 31-min charge (B-0166)
        for bid, expected_hours in (("B-0788", 0), ("B-0166", 1)):
            row = execute_readonly_query(
                conn,
                """
                SELECT b.scheduled_end, b.actual_return_at, v.hourly_rate, c.customer_tier
                FROM bookings b
                JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                JOIN customers c ON b.customer_id = c.customer_id
                WHERE b.booking_id = ?;
                """,
                (bid,),
            )[0]
            late_res = calculate_late_return_fee(
                scheduled_end=row["scheduled_end"],
                actual_return_at=row["actual_return_at"],
                hourly_rate=row["hourly_rate"],
                customer_tier=row["customer_tier"],
            )
            assert late_res.billable_hours == expected_hours

