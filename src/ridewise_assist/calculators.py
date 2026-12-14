"""Deterministic business calculation engine for RideWise Assist.

All monetary calculations use Python's ``decimal.Decimal`` with two-decimal
precision (``Decimal("0.01")``) and standard ``ROUND_HALF_UP`` rounding.
No LLM calls, UI logic, or direct database queries belong in this module.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

TWO_PLACES = Decimal("0.01")
ROUNDING_MODE = ROUND_HALF_UP
ROUNDING_CONVENTION = "Decimal two-decimal precision (0.01) using ROUND_HALF_UP"

DEFAULT_GST_RATE = Decimal("0.18")
LATE_FEE_MULTIPLIER = Decimal("1.5")
LOW_BATTERY_THRESHOLD_PCT = 10
LOW_BATTERY_FLAT_FEE = Decimal("150.00")
GOLD_GRACE_MINUTES = 30
MIN_RENTAL_HOURS = 2

BIKE_DEPOSIT = Decimal("1000.00")
SCOOTER_DEPOSIT_24H_PLUS = Decimal("500.00")

IST_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")
POLICY_V2_CUTOFF_IST = datetime(2026, 7, 1, 0, 0, 0, tzinfo=IST_TZ)
POLICY_V2_CUTOFF_UTC = POLICY_V2_CUTOFF_IST.astimezone(timezone.utc)

VALID_TIERS: frozenset[str] = frozenset({"STANDARD", "SILVER", "GOLD"})
VALID_VEHICLE_TYPES: frozenset[str] = frozenset(
    {"BIKE", "EV_BIKE", "SCOOTER", "EV_SCOOTER"}
)
VALID_DAMAGE_STATUSES: frozenset[str] = frozenset(
    {"OPEN", "CHARGED", "DISPUTED", "WAIVED"}
)
VALID_CANCELLATION_STATUSES: frozenset[str] = frozenset({"CNL_U", "CNL_S", "NSH"})


class CalculationError(ValueError):
    """Raised when calculation inputs are missing, malformed, or inconsistent."""


def round_money(value: Decimal) -> Decimal:
    """Round a Decimal monetary value to 2 decimal places using ROUND_HALF_UP."""
    return value.quantize(TWO_PLACES, rounding=ROUNDING_MODE)


def _to_decimal(value: Any, field_name: str) -> Decimal:
    """Safely convert numeric or string inputs to a finite Decimal."""
    if value is None or isinstance(value, bool):
        raise CalculationError(f"'{field_name}' is required and cannot be null or boolean.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise CalculationError(f"Invalid numeric value for '{field_name}': {value!r}") from exc
    if not dec.is_finite():
        raise CalculationError(f"'{field_name}' must be a finite number.")
    return dec


def _to_whole_int(value: Any, field_name: str) -> int:
    """Validate and return a strict integer (rejecting booleans and floats)."""
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        raise CalculationError(
            f"'{field_name}' must be an integer, got {type(value).__name__}."
        )
    return value


def parse_utc_timestamp(value: str | datetime | None, field_name: str = "timestamp") -> datetime:
    """Parse a DB UTC string or datetime into a timezone-aware UTC datetime.

    Per ``data_dictionary.md``, all naive database timestamps represent UTC.
    Timezone-aware inputs (e.g., IST ``+05:30``) are converted to UTC.
    """
    if value is None:
        raise CalculationError(f"'{field_name}' is required and cannot be None.")

    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise CalculationError(f"'{field_name}' cannot be an empty string.")
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise CalculationError(
                f"Invalid timestamp format for '{field_name}': {value!r}"
            ) from exc
    else:
        raise CalculationError(
            f"'{field_name}' must be an ISO-8601 string or datetime, got {type(value).__name__}."
        )

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _row_to_mapping(row: Any) -> dict[str, Any]:
    """Normalize a dict/Mapping or sqlite3.Row into a plain dictionary."""
    if isinstance(row, Mapping):
        return dict(row)
    if hasattr(row, "keys"):
        return {k: row[k] for k in row.keys()}
    raise CalculationError(f"Unsupported payment row type: {type(row).__name__}")


# ---------------------------------------------------------------------------
# Dataclass result models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GstBreakdown:
    taxable_amount: Decimal
    gst_rate: Decimal
    gst_percentage: Decimal
    gst_amount: Decimal
    gross_total: Decimal
    rounding_convention: str
    policy_rule: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RentalChargeResult:
    duration_hours: int
    full_days: int
    remaining_hours: int
    hourly_rate: Decimal
    daily_rate: Decimal
    daily_component: Decimal
    hourly_component: Decimal
    hourly_capped: bool
    base_rental_charge: Decimal
    gst_amount: Decimal
    total_amount: Decimal
    rounding_convention: str
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BookingPaymentSummary:
    successful_booking_amount_ex_gst: Decimal
    successful_booking_gst: Decimal
    successful_booking_total_incl_gst: Decimal
    successful_booking_count: int
    excluded_failed_count: int
    excluded_pending_count: int
    excluded_non_booking_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RefundPaymentSummary:
    signed_refund_amount_ex_gst: Decimal
    signed_refund_gst: Decimal
    refunded_amount_ex_gst: Decimal
    refunded_gst_amount: Decimal
    refunded_total_incl_gst: Decimal
    successful_refund_count: int
    excluded_non_success_refund_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PaymentAggregationSummary:
    booking_success_ex_gst: Decimal
    booking_success_gst: Decimal
    deposit_success_amount: Decimal
    penalty_success_ex_gst: Decimal
    penalty_success_gst: Decimal
    refund_success_signed_ex_gst: Decimal
    refund_success_signed_gst: Decimal
    failed_count: int
    pending_count: int
    success_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RefundEntitlementResult:
    booking_status: str
    policy_version: str
    policy_document_id: str
    booked_at_utc: str
    booked_at_ist: str
    scheduled_start_utc: str
    cancelled_at_utc: str | None
    lead_time_hours: Decimal | None
    paid_rental_amount_ex_gst: Decimal
    paid_gst_amount: Decimal
    refund_percentage: Decimal
    refund_entitlement_ex_gst: Decimal
    proportional_gst_refund: Decimal
    total_refund_entitlement_incl_gst: Decimal
    deposit_note: str
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RefundReconciliationResult:
    entitlement_ex_gst: Decimal
    entitlement_gst: Decimal
    entitlement_total_incl_gst: Decimal
    actual_refund_ex_gst: Decimal
    actual_refund_gst: Decimal
    actual_refund_total_incl_gst: Decimal
    unreconciled_balance_incl_gst: Decimal
    excess_refund_amount_incl_gst: Decimal
    successful_refund_count: int
    reconciliation_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LateReturnFeeResult:
    customer_tier: str
    hourly_rate: Decimal
    scheduled_return_utc: str
    actual_return_utc: str
    total_lateness_minutes: Decimal
    grace_period_minutes: int
    grace_applied: bool
    billable_hours: int
    late_rate_per_hour: Decimal
    base_late_fee: Decimal
    gst_amount: Decimal
    gross_late_fee: Decimal
    rounding_convention: str
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LowBatteryFeeResult:
    return_battery_pct: Decimal | int | None
    is_ev: bool
    battery_zone: str
    fee_applies: bool
    base_fee: Decimal
    gst_amount: Decimal
    gross_fee: Decimal
    rounding_convention: str
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SecurityDepositResult:
    vehicle_type: str
    duration_hours: int
    deposit_eligible: bool
    is_mandatory: bool
    potential_deposit_amount: Decimal
    actual_deposit_collected: Decimal | None
    deposit_collected_count: int | None
    gst_amount: Decimal
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DamageChargeResult:
    claim_status: str
    assessed_cost: Decimal
    is_confirmed_charge: bool
    confirmed_base_charge: Decimal
    gst_amount: Decimal
    confirmed_gross_charge: Decimal
    rounding_convention: str
    policy_rule: str
    explanation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# 1. GST calculator
# ---------------------------------------------------------------------------


def calculate_gst(
    amount: Decimal | int | float | str,
    rate: Decimal | int | float | str = DEFAULT_GST_RATE,
) -> GstBreakdown:
    """Calculate GST on a pre-GST taxable amount (RW-POL-01 §4.3, RW-POL-04)."""
    taxable = round_money(_to_decimal(amount, "amount"))
    if taxable < Decimal("0.00"):
        raise CalculationError("'amount' cannot be negative for GST calculation.")

    gst_rate = _to_decimal(rate, "rate")
    if gst_rate < Decimal("0") or gst_rate > Decimal("1"):
        raise CalculationError("'rate' must be between 0 and 1 (e.g. 0.18 for 18%).")

    gst_amount = round_money(taxable * gst_rate)
    gross_total = round_money(taxable + gst_amount)
    gst_percentage = round_money(gst_rate * Decimal("100"))

    return GstBreakdown(
        taxable_amount=taxable,
        gst_rate=gst_rate,
        gst_percentage=gst_percentage,
        gst_amount=gst_amount,
        gross_total=gross_total,
        rounding_convention=ROUNDING_CONVENTION,
        policy_rule="RW-POL-01 §4.3 / RW-POL-04 (18% GST on rental charges, penalties, and fees; deposits exempt)",
    )


# ---------------------------------------------------------------------------
# 2. Rental charge calculator
# ---------------------------------------------------------------------------


def calculate_rental_charge(
    duration_hours: int,
    hourly_rate: Decimal | int | float | str,
    daily_rate: Decimal | int | float | str,
) -> RentalChargeResult:
    """Calculate rental base charge, GST, and total (RW-POL-01 §4.1–4.3, pp. 1–2)."""
    hours = _to_whole_int(duration_hours, "duration_hours")
    if hours < MIN_RENTAL_HOURS:
        raise CalculationError(
            f"Minimum rental duration is {MIN_RENTAL_HOURS} whole hours; got {hours}."
        )

    h_rate = round_money(_to_decimal(hourly_rate, "hourly_rate"))
    d_rate = round_money(_to_decimal(daily_rate, "daily_rate"))
    if h_rate <= Decimal("0.00"):
        raise CalculationError("'hourly_rate' must be greater than zero.")
    if d_rate <= Decimal("0.00"):
        raise CalculationError("'daily_rate' must be greater than zero.")

    full_days = hours // 24
    remaining_hours = hours % 24

    daily_component = round_money(Decimal(full_days) * d_rate)
    raw_hourly_component = round_money(Decimal(remaining_hours) * h_rate)
    hourly_capped = raw_hourly_component > d_rate
    hourly_component = d_rate if hourly_capped else raw_hourly_component

    base_rental = round_money(daily_component + hourly_component)
    gst = calculate_gst(base_rental)

    cap_note = " (capped at one daily rate)" if hourly_capped else ""
    explanation = (
        f"{hours}h = {full_days} full 24h block(s) x ₹{d_rate} (₹{daily_component}) + "
        f"{remaining_hours} remaining hour(s) x ₹{h_rate}{cap_note} (₹{hourly_component}) "
        f"= ₹{base_rental} base + ₹{gst.gst_amount} GST (18%) = ₹{gst.gross_total}."
    )

    return RentalChargeResult(
        duration_hours=hours,
        full_days=full_days,
        remaining_hours=remaining_hours,
        hourly_rate=h_rate,
        daily_rate=d_rate,
        daily_component=daily_component,
        hourly_component=hourly_component,
        hourly_capped=hourly_capped,
        base_rental_charge=base_rental,
        gst_amount=gst.gst_amount,
        total_amount=gst.gross_total,
        rounding_convention=ROUNDING_CONVENTION,
        policy_rule="RW-POL-01 §3.2, §4.1-4.3 (whole hours, min 2h, 24h daily cap, +18% GST)",
        explanation=explanation,
    )


# ---------------------------------------------------------------------------
# 3. Payment aggregation helpers (pure row processors, ignore remarks)
# ---------------------------------------------------------------------------


def aggregate_successful_booking_payments(
    payment_rows: Iterable[Any],
) -> BookingPaymentSummary:
    """Aggregate SUCCESS BOOKING rows (summing instalments; excluding FAILED/PENDING/others)."""
    total_ex_gst = Decimal("0.00")
    total_gst = Decimal("0.00")
    success_count = 0
    failed_count = 0
    pending_count = 0
    non_booking_count = 0

    for raw_row in payment_rows:
        row = _row_to_mapping(raw_row)
        p_type = str(row.get("payment_type", "")).strip().upper()
        p_status = str(row.get("payment_status", "")).strip().upper()

        if p_type != "BOOKING":
            non_booking_count += 1
            continue

        if p_status == "SUCCESS":
            amt = round_money(_to_decimal(row.get("amount"), "payment.amount"))
            gst = round_money(_to_decimal(row.get("gst_amount"), "payment.gst_amount"))
            if amt < Decimal("0.00") or gst < Decimal("0.00"):
                raise CalculationError(
                    "Successful BOOKING payment rows cannot have negative amounts."
                )
            total_ex_gst += amt
            total_gst += gst
            success_count += 1
        elif p_status == "FAILED":
            failed_count += 1
        elif p_status == "PENDING":
            pending_count += 1
        else:
            raise CalculationError(f"Unknown payment_status on BOOKING row: {p_status!r}")

    total_ex_gst = round_money(total_ex_gst)
    total_gst = round_money(total_gst)
    return BookingPaymentSummary(
        successful_booking_amount_ex_gst=total_ex_gst,
        successful_booking_gst=total_gst,
        successful_booking_total_incl_gst=round_money(total_ex_gst + total_gst),
        successful_booking_count=success_count,
        excluded_failed_count=failed_count,
        excluded_pending_count=pending_count,
        excluded_non_booking_count=non_booking_count,
    )


def aggregate_successful_refunds(
    payment_rows: Iterable[Any],
) -> RefundPaymentSummary:
    """Aggregate SUCCESS REFUND rows (stored as negative values in ridewise.db)."""
    signed_ex_gst = Decimal("0.00")
    signed_gst = Decimal("0.00")
    success_count = 0
    non_success_count = 0

    for raw_row in payment_rows:
        row = _row_to_mapping(raw_row)
        p_type = str(row.get("payment_type", "")).strip().upper()
        p_status = str(row.get("payment_status", "")).strip().upper()

        if p_type != "REFUND":
            continue

        if p_status == "SUCCESS":
            amt = round_money(_to_decimal(row.get("amount"), "refund.amount"))
            gst = round_money(_to_decimal(row.get("gst_amount"), "refund.gst_amount"))
            if amt > Decimal("0.00") or gst > Decimal("0.00"):
                raise CalculationError(
                    "REFUND rows must be recorded as negative (or zero) amounts."
                )
            signed_ex_gst += amt
            signed_gst += gst
            success_count += 1
        else:
            non_success_count += 1

    signed_ex_gst = round_money(signed_ex_gst)
    signed_gst = round_money(signed_gst)
    mag_ex_gst = round_money(abs(signed_ex_gst))
    mag_gst = round_money(abs(signed_gst))

    return RefundPaymentSummary(
        signed_refund_amount_ex_gst=signed_ex_gst,
        signed_refund_gst=signed_gst,
        refunded_amount_ex_gst=mag_ex_gst,
        refunded_gst_amount=mag_gst,
        refunded_total_incl_gst=round_money(mag_ex_gst + mag_gst),
        successful_refund_count=success_count,
        excluded_non_success_refund_count=non_success_count,
    )


def summarize_payments(payment_rows: Iterable[Any]) -> PaymentAggregationSummary:
    """Summarize SUCCESS transactions across BOOKING, DEPOSIT, PENALTY, and REFUND."""
    booking_amt = Decimal("0.00")
    booking_gst = Decimal("0.00")
    deposit_amt = Decimal("0.00")
    penalty_amt = Decimal("0.00")
    penalty_gst = Decimal("0.00")
    refund_amt = Decimal("0.00")
    refund_gst = Decimal("0.00")
    failed_count = 0
    pending_count = 0
    success_count = 0

    for raw_row in payment_rows:
        row = _row_to_mapping(raw_row)
        p_type = str(row.get("payment_type", "")).strip().upper()
        p_status = str(row.get("payment_status", "")).strip().upper()

        if p_status == "FAILED":
            failed_count += 1
            continue
        if p_status == "PENDING":
            pending_count += 1
            continue
        if p_status != "SUCCESS":
            raise CalculationError(f"Unknown payment_status: {p_status!r}")

        amt = round_money(_to_decimal(row.get("amount"), "payment.amount"))
        gst = round_money(_to_decimal(row.get("gst_amount"), "payment.gst_amount"))
        success_count += 1

        if p_type == "BOOKING":
            booking_amt += amt
            booking_gst += gst
        elif p_type == "DEPOSIT":
            if gst != Decimal("0.00"):
                raise CalculationError("DEPOSIT transactions must have 0 GST.")
            deposit_amt += amt
        elif p_type == "PENALTY":
            penalty_amt += amt
            penalty_gst += gst
        elif p_type == "REFUND":
            if amt > Decimal("0.00") or gst > Decimal("0.00"):
                raise CalculationError("REFUND transactions must be negative or zero.")
            refund_amt += amt
            refund_gst += gst
        else:
            raise CalculationError(f"Unknown payment_type: {p_type!r}")

    return PaymentAggregationSummary(
        booking_success_ex_gst=round_money(booking_amt),
        booking_success_gst=round_money(booking_gst),
        deposit_success_amount=round_money(deposit_amt),
        penalty_success_ex_gst=round_money(penalty_amt),
        penalty_success_gst=round_money(penalty_gst),
        refund_success_signed_ex_gst=round_money(refund_amt),
        refund_success_signed_gst=round_money(refund_gst),
        failed_count=failed_count,
        pending_count=pending_count,
        success_count=success_count,
    )


# ---------------------------------------------------------------------------
# 4. Refund entitlement & reconciliation calculators
# ---------------------------------------------------------------------------


def select_cancellation_policy_version(
    booked_at: str | datetime,
) -> tuple[str, str]:
    """Select policy version ('v1' or 'v2') from ``booked_at`` against 1 July 2026 00:00 IST."""
    booked_utc = parse_utc_timestamp(booked_at, "booked_at")
    if booked_utc < POLICY_V2_CUTOFF_UTC:
        return ("v1", "RW-POL-02")
    return ("v2", "RW-POL-03")


def _refund_percentage_for_customer_cancellation(
    policy_version: str,
    lead_time_hours: Decimal,
) -> tuple[Decimal, str]:
    """Return (refund_pct, slab_description) for CNL_U under v1 or v2 signed Annexure 1."""
    if policy_version == "v1":
        if lead_time_hours >= Decimal("24"):
            return (Decimal("100"), "v1 >= 24 hours before pickup -> 100%")
        if lead_time_hours >= Decimal("6"):
            return (Decimal("50"), "v1 >= 6 hours and < 24 hours before pickup -> 50%")
        return (Decimal("0"), "v1 < 6 hours before pickup -> 0%")

    if policy_version == "v2":
        # Signed Annexure 1 (RW-POL-03 p. 2) takes precedence over Page 1 prose.
        if lead_time_hours >= Decimal("48"):
            return (Decimal("100"), "v2 Annexure 1 >= 48 hours before pickup -> 100%")
        if lead_time_hours >= Decimal("12"):
            return (Decimal("75"), "v2 Annexure 1 >= 12 hours and < 48 hours before pickup -> 75%")
        if lead_time_hours >= Decimal("2"):
            return (Decimal("25"), "v2 Annexure 1 >= 2 hours and < 12 hours before pickup -> 25%")
        return (Decimal("0"), "v2 Annexure 1 < 2 hours before pickup -> 0%")

    raise CalculationError(f"Unsupported policy version: {policy_version!r}")


def calculate_refund_entitlement(
    booking_status: str,
    booked_at: str | datetime,
    scheduled_start: str | datetime,
    cancelled_at: str | datetime | None = None,
    *,
    payment_rows: Iterable[Any] | None = None,
    paid_rental_amount: Decimal | int | float | str | None = None,
    paid_gst_amount: Decimal | int | float | str | None = None,
) -> RefundEntitlementResult:
    """Calculate policy refund entitlement (separate from actual recorded refunds)."""
    status = str(booking_status).strip().upper()
    if status not in VALID_CANCELLATION_STATUSES:
        raise CalculationError(
            f"Unsupported booking_status {booking_status!r} for refund calculation; "
            f"expected one of {sorted(VALID_CANCELLATION_STATUSES)}."
        )

    booked_utc = parse_utc_timestamp(booked_at, "booked_at")
    booked_ist = booked_utc.astimezone(IST_TZ)
    start_utc = parse_utc_timestamp(scheduled_start, "scheduled_start")

    policy_version, policy_doc_id = select_cancellation_policy_version(booked_utc)

    # Resolve rental charges actually paid (ex-GST) and recorded GST paid.
    if payment_rows is not None:
        if paid_rental_amount is not None or paid_gst_amount is not None:
            raise CalculationError(
                "Pass either 'payment_rows' OR explicit 'paid_rental_amount'/'paid_gst_amount', not both."
            )
        payment_summary = aggregate_successful_booking_payments(payment_rows)
        paid_ex_gst = payment_summary.successful_booking_amount_ex_gst
        paid_gst = payment_summary.successful_booking_gst
    else:
        if paid_rental_amount is None or paid_gst_amount is None:
            raise CalculationError(
                "Both 'paid_rental_amount' and 'paid_gst_amount' are required when 'payment_rows' is not provided."
            )
        paid_ex_gst = round_money(_to_decimal(paid_rental_amount, "paid_rental_amount"))
        paid_gst = round_money(_to_decimal(paid_gst_amount, "paid_gst_amount"))
        if paid_ex_gst < Decimal("0.00") or paid_gst < Decimal("0.00"):
            raise CalculationError("Paid rental and GST amounts cannot be negative.")

    cancelled_utc: datetime | None = None
    lead_time_hours: Decimal | None = None

    if status == "NSH":
        if cancelled_at is not None:
            raise CalculationError("No-show (NSH) bookings must not have a cancelled_at timestamp.")
        refund_pct = Decimal("0")
        rule_detail = "No-show (NSH): 0% refund (RW-POL-01 §7.2, RW-POL-02 §3.1, RW-POL-03 §3.1)"
    elif status == "CNL_S":
        if cancelled_at is not None:
            cancelled_utc = parse_utc_timestamp(cancelled_at, "cancelled_at")
            lead_seconds = Decimal(str((start_utc - cancelled_utc).total_seconds()))
            lead_time_hours = (lead_seconds / Decimal("3600")).quantize(
                Decimal("0.0001"), rounding=ROUNDING_MODE
            )
        refund_pct = Decimal("100")
        rule_detail = f"Cancelled by RideWise (CNL_S): always 100% refund regardless of timing ({policy_doc_id} §2.1)"
    else:
        # CNL_U: Customer cancellation
        if cancelled_at is None:
            raise CalculationError("Customer cancellation (CNL_U) requires 'cancelled_at'.")
        cancelled_utc = parse_utc_timestamp(cancelled_at, "cancelled_at")
        if cancelled_utc >= start_utc:
            raise CalculationError(
                "Invalid customer cancellation: 'cancelled_at' must be strictly before 'scheduled_start'."
            )
        lead_seconds = Decimal(str((start_utc - cancelled_utc).total_seconds()))
        lead_time_hours = lead_seconds / Decimal("3600")
        refund_pct, slab_note = _refund_percentage_for_customer_cancellation(
            policy_version, lead_time_hours
        )
        lead_time_hours = lead_time_hours.quantize(Decimal("0.0001"), rounding=ROUNDING_MODE)
        annex_ref = "Annexure 1 p. 2" if policy_version == "v2" else "§1.1 p. 1"
        rule_detail = f"{policy_doc_id} ({policy_version}, {annex_ref}): {slab_note}"

    fraction = refund_pct / Decimal("100")
    refund_ex_gst = round_money(paid_ex_gst * fraction)
    refund_gst = round_money(paid_gst * fraction)
    refund_total = round_money(refund_ex_gst + refund_gst)

    deposit_note = (
        "Security deposits are returned in full on cancellation outside the rental refund "
        "percentage schedule and are processed directly by the payment gateway (not recorded in RideWise payment logs)."
    )
    explanation = (
        f"Booked at {booked_ist.strftime('%Y-%m-%d %H:%M:%S IST')} -> {policy_doc_id} ({policy_version}). "
        f"Status {status}: {refund_pct}% of ₹{paid_ex_gst} rental paid = ₹{refund_ex_gst} + "
        f"proportional GST ₹{refund_gst} (from ₹{paid_gst} GST paid) = ₹{refund_total} total entitlement."
    )

    return RefundEntitlementResult(
        booking_status=status,
        policy_version=policy_version,
        policy_document_id=policy_doc_id,
        booked_at_utc=booked_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
        booked_at_ist=booked_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        scheduled_start_utc=start_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
        cancelled_at_utc=(
            cancelled_utc.strftime("%Y-%m-%d %H:%M:%S UTC") if cancelled_utc else None
        ),
        lead_time_hours=lead_time_hours,
        paid_rental_amount_ex_gst=paid_ex_gst,
        paid_gst_amount=paid_gst,
        refund_percentage=refund_pct,
        refund_entitlement_ex_gst=refund_ex_gst,
        proportional_gst_refund=refund_gst,
        total_refund_entitlement_incl_gst=refund_total,
        deposit_note=deposit_note,
        policy_rule=rule_detail,
        explanation=explanation,
    )


def reconcile_refund(
    entitlement: RefundEntitlementResult,
    payment_rows: Iterable[Any],
) -> RefundReconciliationResult:
    """Compare policy refund entitlement against actual SUCCESS REFUND rows."""
    actual = aggregate_successful_refunds(payment_rows)
    diff = round_money(
        entitlement.total_refund_entitlement_incl_gst - actual.refunded_total_incl_gst
    )
    unreconciled_balance = diff if diff > Decimal("0.00") else Decimal("0.00")
    excess_refund = (-diff) if diff < Decimal("0.00") else Decimal("0.00")

    if unreconciled_balance > Decimal("0.00"):
        note = (
            f"Entitled total ₹{entitlement.total_refund_entitlement_incl_gst} exceeds recorded "
            f"SUCCESS refunds ₹{actual.refunded_total_incl_gst} by ₹{unreconciled_balance}. "
            "A missing or partial REFUND entry in the database does not independently establish "
            "whether a refund is pending, overdue, or being handled at the payment gateway. "
            "Security deposit returns are also not recorded in this database."
        )
    elif excess_refund > Decimal("0.00"):
        note = (
            f"Recorded SUCCESS refunds ₹{actual.refunded_total_incl_gst} exceed entitled total "
            f"₹{entitlement.total_refund_entitlement_incl_gst} by ₹{excess_refund}."
        )
    else:
        note = (
            f"Recorded SUCCESS refunds (₹{actual.refunded_total_incl_gst}) match policy "
            f"entitlement (₹{entitlement.total_refund_entitlement_incl_gst})."
        )

    return RefundReconciliationResult(
        entitlement_ex_gst=entitlement.refund_entitlement_ex_gst,
        entitlement_gst=entitlement.proportional_gst_refund,
        entitlement_total_incl_gst=entitlement.total_refund_entitlement_incl_gst,
        actual_refund_ex_gst=actual.refunded_amount_ex_gst,
        actual_refund_gst=actual.refunded_gst_amount,
        actual_refund_total_incl_gst=actual.refunded_total_incl_gst,
        unreconciled_balance_incl_gst=unreconciled_balance,
        excess_refund_amount_incl_gst=excess_refund,
        successful_refund_count=actual.successful_refund_count,
        reconciliation_note=note,
    )


# ---------------------------------------------------------------------------
# 5. Late-return fee calculator
# ---------------------------------------------------------------------------


def calculate_late_return_fee(
    scheduled_end: str | datetime,
    actual_return_at: str | datetime,
    hourly_rate: Decimal | int | float | str,
    customer_tier: str,
) -> LateReturnFeeResult:
    """Calculate late-return fee with tier grace periods (RW-POL-04 §1 & Annexure A)."""
    tier = str(customer_tier).strip().upper() if customer_tier is not None else ""
    if tier not in VALID_TIERS:
        raise CalculationError(
            f"Invalid customer_tier {customer_tier!r}; expected one of {sorted(VALID_TIERS)}."
        )

    h_rate = round_money(_to_decimal(hourly_rate, "hourly_rate"))
    if h_rate <= Decimal("0.00"):
        raise CalculationError("'hourly_rate' must be greater than zero.")

    sched_utc = parse_utc_timestamp(scheduled_end, "scheduled_end")
    actual_utc = parse_utc_timestamp(actual_return_at, "actual_return_at")

    grace_minutes = GOLD_GRACE_MINUTES if tier == "GOLD" else 0
    grace_seconds = grace_minutes * 60
    late_rate = round_money(h_rate * LATE_FEE_MULTIPLIER)

    delta_seconds = int((actual_utc - sched_utc).total_seconds())
    if delta_seconds <= 0:
        lateness_minutes = Decimal("0.00")
        grace_applied = False
        billable_hours = 0
        explanation = "Returned on time or early; no late return fee applies."
    else:
        lateness_minutes = (Decimal(delta_seconds) / Decimal("60")).quantize(
            TWO_PLACES, rounding=ROUNDING_MODE
        )
        if tier == "GOLD" and delta_seconds <= grace_seconds:
            grace_applied = True
            billable_hours = 0
            explanation = (
                f"GOLD tier returned {lateness_minutes} min late (<= {GOLD_GRACE_MINUTES} min "
                "inclusive grace period): no late fee charged."
            )
        else:
            grace_applied = False
            # Full lateness from minute 1; every started hour counts as a complete hour.
            billable_hours = (delta_seconds + 3599) // 3600
            exceeded_note = (
                f" (exceeded {GOLD_GRACE_MINUTES} min GOLD grace, so full lateness charged from minute 1)"
                if tier == "GOLD"
                else ""
            )
            explanation = (
                f"{tier} tier returned {lateness_minutes} min late{exceeded_note}: "
                f"{billable_hours} billable hour(s) x 1.5 x ₹{h_rate} (₹{late_rate}/hr)."
            )

    base_fee = round_money(Decimal(billable_hours) * late_rate)
    gst = calculate_gst(base_fee)

    return LateReturnFeeResult(
        customer_tier=tier,
        hourly_rate=h_rate,
        scheduled_return_utc=sched_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
        actual_return_utc=actual_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
        total_lateness_minutes=lateness_minutes,
        grace_period_minutes=grace_minutes,
        grace_applied=grace_applied,
        billable_hours=billable_hours,
        late_rate_per_hour=late_rate,
        base_late_fee=base_fee,
        gst_amount=gst.gst_amount,
        gross_late_fee=gst.gross_total,
        rounding_convention=ROUNDING_CONVENTION,
        policy_rule="RW-POL-04 §1.1-1.3 (p. 1) & scanned Annexure A (p. 3)",
        explanation=explanation,
    )


# ---------------------------------------------------------------------------
# 6. EV low-battery penalty calculator
# ---------------------------------------------------------------------------


def calculate_low_battery_fee(
    return_battery_pct: Decimal | int | float | str | None,
    is_ev: bool,
) -> LowBatteryFeeResult:
    """Calculate EV low-battery return penalty (RW-POL-04 §2, RW-POL-05 Figure 2)."""
    if not isinstance(is_ev, bool):
        raise CalculationError("'is_ev' must be a strict boolean.")

    if not is_ev:
        if return_battery_pct is not None:
            raise CalculationError(
                "Non-EV vehicles should not specify a 'return_battery_pct'."
            )
        return LowBatteryFeeResult(
            return_battery_pct=None,
            is_ev=False,
            battery_zone="N/A",
            fee_applies=False,
            base_fee=Decimal("0.00"),
            gst_amount=Decimal("0.00"),
            gross_fee=Decimal("0.00"),
            rounding_convention=ROUNDING_CONVENTION,
            policy_rule="RW-POL-04 §2 (applies only to EV scooters and EV bikes)",
            explanation="Not applicable: vehicle is not electric.",
        )

    if return_battery_pct is None:
        raise CalculationError(
            "Missing 'return_battery_pct' for EV vehicle; missing battery level cannot be treated as zero."
        )
    pct_dec = _to_decimal(return_battery_pct, "return_battery_pct")
    if pct_dec < Decimal("0") or pct_dec > Decimal("100"):
        raise CalculationError(
            f"'return_battery_pct' must be between 0 and 100 inclusive; got {pct_dec}."
        )
    pct_val: Decimal | int = int(pct_dec) if pct_dec == int(pct_dec) else pct_dec

    if pct_dec < LOW_BATTERY_THRESHOLD_PCT:
        zone = "RED"
        fee_applies = True
        base_fee = LOW_BATTERY_FLAT_FEE
        explanation = (
            f"EV returned at {pct_val}% (< 10%, RED zone): ₹150.00 flat low-battery fee "
            "+ 18% GST applies, independent of any late-return fee."
        )
    elif pct_dec < Decimal("20"):
        zone = "AMBER"
        fee_applies = False
        base_fee = Decimal("0.00")
        explanation = (
            f"EV returned at {pct_val}% (10%-19%, AMBER zone): no fee charged "
            "(exactly 10% is not below 10%)."
        )
    else:
        zone = "GREEN"
        fee_applies = False
        base_fee = Decimal("0.00")
        explanation = f"EV returned at {pct_val}% (>= 20%, GREEN zone): ideal return level, no fee."

    gst = calculate_gst(base_fee)
    return LowBatteryFeeResult(
        return_battery_pct=pct_val,
        is_ev=True,
        battery_zone=zone,
        fee_applies=fee_applies,
        base_fee=base_fee,
        gst_amount=gst.gst_amount,
        gross_fee=gst.gross_total,
        rounding_convention=ROUNDING_CONVENTION,
        policy_rule="RW-POL-04 §2 (p. 2) & RW-POL-05 Figure 2 (p. 2)",
        explanation=explanation,
    )


# ---------------------------------------------------------------------------
# 7. Security deposit calculator
# ---------------------------------------------------------------------------


def calculate_security_deposit(
    vehicle_type: str,
    duration_hours: int,
    payment_rows: Iterable[Any] | None = None,
) -> SecurityDepositResult:
    """Evaluate security deposit eligibility, potential amount, and actual collected deposit.

    Per RW-POL-01 §5.1 (p. 2), a refundable security deposit *may* be collected
    when a booking is made—it is not mandatory on every rental. A policy-eligible
    potential deposit does not imply a deposit was actually collected unless
    verified by ``SUCCESS`` ``DEPOSIT`` records in ``payment_rows``.
    """
    v_type = str(vehicle_type).strip().upper() if vehicle_type is not None else ""
    if v_type not in VALID_VEHICLE_TYPES:
        raise CalculationError(
            f"Invalid vehicle_type {vehicle_type!r}; expected one of {sorted(VALID_VEHICLE_TYPES)}."
        )

    hours = _to_whole_int(duration_hours, "duration_hours")
    if hours < MIN_RENTAL_HOURS:
        raise CalculationError(
            f"Minimum rental duration is {MIN_RENTAL_HOURS} whole hours; got {hours}."
        )

    if v_type in {"BIKE", "EV_BIKE"}:
        eligible = True
        potential_deposit = BIKE_DEPOSIT
        explanation = (
            f"{v_type} rental ({hours}h): eligible under policy for a potential refundable "
            "deposit of up to ₹1,000.00 (may be collected for any rental; not mandatory)."
        )
    elif hours >= 24:
        eligible = True
        potential_deposit = SCOOTER_DEPOSIT_24H_PLUS
        explanation = (
            f"{v_type} rental ({hours}h >= 24h): eligible under policy for a potential refundable "
            "deposit of up to ₹500.00 (may be collected for rentals >= 24h; not mandatory)."
        )
    else:
        eligible = False
        potential_deposit = Decimal("0.00")
        explanation = (
            f"{v_type} rental ({hours}h < 24h): not eligible for a security deposit "
            "(potential deposit ₹0.00)."
        )

    actual_collected: Decimal | None = None
    collected_count: int | None = None
    if payment_rows is not None:
        collected_sum = Decimal("0.00")
        cnt = 0
        for raw_row in payment_rows:
            row = _row_to_mapping(raw_row)
            p_type = str(row.get("payment_type", "")).strip().upper()
            p_status = str(row.get("payment_status", "")).strip().upper()
            if p_type == "DEPOSIT" and p_status == "SUCCESS":
                amt = round_money(_to_decimal(row.get("amount"), "deposit.amount"))
                if amt < Decimal("0.00"):
                    raise CalculationError("DEPOSIT payment rows cannot be negative.")
                collected_sum += amt
                cnt += 1
        actual_collected = round_money(collected_sum)
        collected_count = cnt
        explanation += f" Actual SUCCESS DEPOSIT recorded in payments: ₹{actual_collected}."
    else:
        explanation += (
            " Actual deposit collected is unknown without payment records "
            "(policy eligibility alone does not establish payment)."
        )

    explanation += (
        " Deposits carry 0% GST, are returned in full on cancellation, may cover unpaid penalties, "
        "and gateway deposit returns are not recorded in the RideWise payment database."
    )

    return SecurityDepositResult(
        vehicle_type=v_type,
        duration_hours=hours,
        deposit_eligible=eligible,
        is_mandatory=False,
        potential_deposit_amount=potential_deposit,
        actual_deposit_collected=actual_collected,
        deposit_collected_count=collected_count,
        gst_amount=Decimal("0.00"),
        policy_rule="RW-POL-01 §5.1-5.3 (p. 2): refundable deposit MAY be collected (optional, 0% GST)",
        explanation=explanation,
    )


# ---------------------------------------------------------------------------
# 8. Damage charge calculator
# ---------------------------------------------------------------------------


def calculate_damage_charge(
    claim_status: str,
    assessed_cost: Decimal | int | float | str | None,
) -> DamageChargeResult:
    """Evaluate confirmed customer damage charge by claim status (RW-POL-04 §3, p. 2)."""
    status = str(claim_status).strip().upper() if claim_status is not None else ""
    if status not in VALID_DAMAGE_STATUSES:
        raise CalculationError(
            f"Invalid claim_status {claim_status!r}; expected one of {sorted(VALID_DAMAGE_STATUSES)}."
        )

    if assessed_cost is None:
        raise CalculationError(
            "Missing 'assessed_cost'; repair costs cannot be invented when unassessed."
        )
    cost = round_money(_to_decimal(assessed_cost, "assessed_cost"))
    if cost < Decimal("0.00"):
        raise CalculationError("'assessed_cost' cannot be negative.")

    if status == "CHARGED":
        gst = calculate_gst(cost)
        return DamageChargeResult(
            claim_status=status,
            assessed_cost=cost,
            is_confirmed_charge=True,
            confirmed_base_charge=cost,
            gst_amount=gst.gst_amount,
            confirmed_gross_charge=gst.gross_total,
            rounding_convention=ROUNDING_CONVENTION,
            policy_rule="RW-POL-04 §3.1 & header (p. 1-2): CHARGED + 18% GST",
            explanation=(
                f"Claim status CHARGED: confirmed repair cost ₹{cost} + 18% GST ₹{gst.gst_amount} "
                f"= ₹{gst.gross_total}."
            ),
        )

    status_notes = {
        "OPEN": "Assessment or review in progress; assessed cost is NOT yet a confirmed charge.",
        "DISPUTED": "Customer disputed the claim; under review and NOT charged until resolved.",
        "WAIVED": "RideWise decided not to charge; confirmed charge is ₹0.00.",
    }
    return DamageChargeResult(
        claim_status=status,
        assessed_cost=cost,
        is_confirmed_charge=False,
        confirmed_base_charge=Decimal("0.00"),
        gst_amount=Decimal("0.00"),
        confirmed_gross_charge=Decimal("0.00"),
        rounding_convention=ROUNDING_CONVENTION,
        policy_rule="RW-POL-04 §3.1 (p. 2): only CHARGED claims produce confirmed charges",
        explanation=f"Claim status {status} (assessed cost ₹{cost}): {status_notes[status]}",
    )

