"""Controlled business calculation workflows backed by trusted DB retrieval.

This module bridges ``repository.py`` (role-scoped SQLite reads) and
``calculators.py`` (deterministic Decimal arithmetic) without duplicating logic
between customer and support-agent roles.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from ridewise_assist.access_control import (
    SessionContext,
    UserRole,
    require_customer,
    require_support_agent,
    require_valid_session,
)
from ridewise_assist.calculators import (
    aggregate_successful_booking_payments,
    calculate_damage_charge,
    calculate_late_return_fee,
    calculate_low_battery_fee,
    calculate_refund_entitlement,
    calculate_rental_charge,
    calculate_security_deposit,
    parse_utc_timestamp,
    reconcile_refund,
)
from ridewise_assist.repository import (
    get_booking_details_for_agent,
    get_booking_payments_for_agent,
    get_damage_reports_for_agent,
    get_my_booking_details,
    get_my_booking_payments,
    get_my_damage_reports,
)

EV_VEHICLE_TYPES: frozenset[str] = frozenset({"EV_SCOOTER", "EV_BIKE"})


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def _dedup_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for s in sources:
        key = "|".join(f"{k}={s.get(k)}" for k in sorted(s.keys()))
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def _fetch_authorized_booking_and_payments(
    session: SessionContext,
    booking_id: str,
    *,
    include_payments: bool,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None, str | None]:
    """Fetch booking (and optionally payments) using role-authorized repository calls."""
    ctx = require_valid_session(session)
    bid = str(booking_id).strip().upper()

    if ctx.role is UserRole.SUPPORT_AGENT:
        require_support_agent(ctx)
        b_res = get_booking_details_for_agent(ctx, bid, db_path=db_path)
        if not b_res["success"]:
            return None, None, b_res.get("error") or "Booking not found."
        txs: list[dict[str, Any]] = []
        if include_payments:
            p_res = get_booking_payments_for_agent(ctx, bid, db_path=db_path)
            txs = p_res["data"]["transactions"] if p_res["success"] else []
        return b_res["data"], txs, None

    require_customer(ctx)
    b_res = get_my_booking_details(ctx, bid, db_path=db_path)
    if not b_res["success"]:
        return None, None, b_res.get("error") or "Booking not found."
    txs = []
    if include_payments:
        p_res = get_my_booking_payments(ctx, bid, db_path=db_path)
        txs = p_res["data"] if p_res["success"] else []
    return b_res["data"], txs, None


def analyze_booking_refund(
    session: SessionContext,
    booking_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze cancellation refund entitlement and reconcile against recorded REFUND rows."""
    bid = str(booking_id).strip().upper()
    booking, txs, err = _fetch_authorized_booking_and_payments(
        session, bid, include_payments=True, db_path=db_path
    )
    if booking is None or txs is None:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": err,
        }

    status = booking["booking_status"]
    if status not in {"CNL_U", "CNL_S", "NSH"}:
        return {
            "success": True,
            "data": {
                "booking_id": bid,
                "booking_status": status,
                "refund_applicable": False,
                "message": (
                    f"Booking {bid} has status '{status}', not a cancellation "
                    "(CNL_U/CNL_S) or no-show (NSH)."
                ),
            },
            "sources": [{"type": "database", "table": "bookings", "record_reference": bid}],
            "calculations": [],
            "needs_clarification": False,
            "error": None,
        }

    ent = calculate_refund_entitlement(
        booking_status=status,
        booked_at=booking["booked_at_utc"].replace(" UTC", ""),
        scheduled_start=booking["scheduled_start_utc"].replace(" UTC", ""),
        cancelled_at=(
            booking["cancelled_at_utc"].replace(" UTC", "")
            if booking["cancelled_at_utc"]
            else None
        ),
        payment_rows=txs,
    )
    rec = reconcile_refund(ent, txs)

    calc_record = {
        "calculation_type": "refund_entitlement_and_reconciliation",
        "formula": "refund_ex_gst = paid_booking_success * slab_pct; proportional_gst = paid_gst * slab_pct",
        "policy_reference": {
            "document_id": ent.policy_document_id,
            "version": ent.policy_version,
            "section": "Annexure 1" if ent.policy_version == "v2" else "1",
            "page": 2 if ent.policy_version == "v2" else 1,
        },
        "inputs": {
            "booking_id": bid,
            "booking_status": status,
            "booked_at_utc": ent.booked_at_utc,
            "booked_at_ist": ent.booked_at_ist,
            "scheduled_start_utc": ent.scheduled_start_utc,
            "cancelled_at_utc": ent.cancelled_at_utc,
            "paid_rental_amount_ex_gst": str(ent.paid_rental_amount_ex_gst),
            "paid_gst_amount": str(ent.paid_gst_amount),
        },
        "intermediate_values": {
            "lead_time_hours": str(ent.lead_time_hours) if ent.lead_time_hours is not None else None,
            "refund_percentage": str(ent.refund_percentage),
            "refund_entitlement_ex_gst": str(ent.refund_entitlement_ex_gst),
            "proportional_gst_refund": str(ent.proportional_gst_refund),
            "actual_refund_total_incl_gst": str(rec.actual_refund_total_incl_gst),
            "unreconciled_balance_incl_gst": str(rec.unreconciled_balance_incl_gst),
            "excess_refund_amount_incl_gst": str(rec.excess_refund_amount_incl_gst),
        },
        "final_result": {
            "total_refund_entitlement_incl_gst": str(ent.total_refund_entitlement_incl_gst),
            "actual_refund_total_incl_gst": str(rec.actual_refund_total_incl_gst),
            "unreconciled_balance_incl_gst": str(rec.unreconciled_balance_incl_gst),
        },
        "entitlement": _json_safe(ent.to_dict()),
        "actual_recorded_reconciliation": _json_safe(rec.to_dict()),
    }

    return {
        "success": True,
        "data": {"booking_id": bid, **calc_record},
        "sources": [
            {"type": "database", "table": "bookings", "record_reference": bid},
            {"type": "database", "table": "payments", "record_reference": bid},
            {
                "type": "policy",
                "document_id": ent.policy_document_id,
                "document_title": (
                    "Cancellation & Refund Policy (Version 2)"
                    if ent.policy_version == "v2"
                    else "Cancellation & Refund Policy (Version 1)"
                ),
                "section": "Annexure 1" if ent.policy_version == "v2" else "1",
                "page": 2 if ent.policy_version == "v2" else 1,
            },
        ],
        "calculations": [calc_record],
        "needs_clarification": False,
        "error": None,
    }


def analyze_booking_late_fee(
    session: SessionContext,
    booking_id: str,
    *,
    actual_return_at: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze late-return fee from DB return timestamp (or return missing-input prompt)."""
    bid = str(booking_id).strip().upper()
    booking, _, err = _fetch_authorized_booking_and_payments(
        session, bid, include_payments=False, db_path=db_path
    )
    if booking is None:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": err,
        }

    db_actual = booking.get("actual_return_at_utc")
    effective_return = db_actual if db_actual else actual_return_at
    if not effective_return:
        return {
            "success": True,
            "data": {
                "booking_id": bid,
                "booking_status": booking["booking_status"],
                "needs_clarification": True,
                "missing_input": "actual_return_at",
                "message": (
                    f"Cannot determine late-return fee for {bid}: actual_return_at is not "
                    f"recorded in the database (status: {booking['booking_status']}). "
                    "Please provide the actual return timestamp."
                ),
            },
            "sources": [{"type": "database", "table": "bookings", "record_reference": bid}],
            "calculations": [],
            "needs_clarification": True,
            "error": None,
        }

    tier = (
        booking["customer_summary"]["customer_tier"]
        if session.role is UserRole.SUPPORT_AGENT
        else booking["customer_tier"]
    )
    hourly_rate = booking["vehicle"]["hourly_rate"]
    late_res = calculate_late_return_fee(
        scheduled_end=booking["scheduled_end_utc"].replace(" UTC", ""),
        actual_return_at=str(effective_return).replace(" UTC", ""),
        hourly_rate=hourly_rate,
        customer_tier=tier,
    )

    calc_record = {
        "calculation_type": "late_return_fee",
        "formula": "billable_hours * 1.5 * hourly_rate (+ 18% GST); GOLD <= 30m inclusive grace",
        "policy_reference": {
            "document_id": "RW-POL-04",
            "version": "2.1",
            "section": "1 & Annexure A",
            "page": 3,
        },
        "inputs": {
            "booking_id": bid,
            "customer_tier": tier,
            "hourly_rate": str(hourly_rate),
            "scheduled_end_utc": booking["scheduled_end_utc"],
            "actual_return_at_utc": late_res.actual_return_utc,
            "return_time_source": "database" if db_actual else "user_provided",
        },
        "intermediate_values": {
            "total_lateness_minutes": str(late_res.total_lateness_minutes),
            "grace_period_minutes": late_res.grace_period_minutes,
            "grace_applied": late_res.grace_applied,
            "billable_hours": late_res.billable_hours,
            "late_rate_per_hour": str(late_res.late_rate_per_hour),
            "base_late_fee": str(late_res.base_late_fee),
            "gst_amount": str(late_res.gst_amount),
        },
        "final_result": {"gross_late_fee": str(late_res.gross_late_fee)},
        "result": _json_safe(late_res.to_dict()),
    }

    return {
        "success": True,
        "data": {"booking_id": bid, **calc_record},
        "sources": [
            {"type": "database", "table": "bookings", "record_reference": bid},
            {"type": "database", "table": "vehicles", "record_reference": booking["vehicle"]["vehicle_id"]},
            {
                "type": "policy",
                "document_id": "RW-POL-04",
                "document_title": "Late Return & Damage Penalty Schedule",
                "section": "1 & Annexure A",
                "page": 3,
            },
        ],
        "calculations": [calc_record],
        "needs_clarification": False,
        "error": None,
    }


def analyze_booking_battery_fee(
    session: SessionContext,
    booking_id: str,
    *,
    return_battery_pct: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze EV low-battery fee from DB return_battery_pct or ask when missing."""
    bid = str(booking_id).strip().upper()
    booking, _, err = _fetch_authorized_booking_and_payments(
        session, bid, include_payments=False, db_path=db_path
    )
    if booking is None:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": err,
        }

    vehicle_type = booking["vehicle"]["vehicle_type"]
    is_ev = vehicle_type in EV_VEHICLE_TYPES
    if not is_ev:
        res = calculate_low_battery_fee(None, is_ev=False)
        calc_record = {
            "calculation_type": "ev_low_battery_fee",
            "formula": "Applies only to EV_SCOOTER and EV_BIKE",
            "policy_reference": {
                "document_id": "RW-POL-04",
                "version": "2.1",
                "section": "2",
                "page": 2,
            },
            "inputs": {"booking_id": bid, "vehicle_type": vehicle_type, "is_ev": False},
            "intermediate_values": {"battery_zone": "N/A", "fee_applies": False},
            "final_result": {"gross_fee": str(res.gross_fee)},
            "result": _json_safe(res.to_dict()),
        }
        return {
            "success": True,
            "data": {"booking_id": bid, **calc_record},
            "sources": [{"type": "database", "table": "bookings", "record_reference": bid}],
            "calculations": [calc_record],
            "needs_clarification": False,
            "error": None,
        }

    db_pct = booking.get("return_battery_pct")
    pct = db_pct if db_pct is not None else return_battery_pct
    if pct is None:
        return {
            "success": True,
            "data": {
                "booking_id": bid,
                "vehicle_type": vehicle_type,
                "needs_clarification": True,
                "missing_input": "return_battery_pct",
                "message": (
                    f"Booking {bid} uses an electric vehicle ({vehicle_type}), and "
                    "return_battery_pct is not recorded in the database. Please provide "
                    "the return battery percentage (0-100)."
                ),
            },
            "sources": [{"type": "database", "table": "bookings", "record_reference": bid}],
            "calculations": [],
            "needs_clarification": True,
            "error": None,
        }

    res = calculate_low_battery_fee(pct, is_ev=True)
    calc_record = {
        "calculation_type": "ev_low_battery_fee",
        "formula": "₹150.00 flat (+ 18% GST) if battery < 10%; ₹0.00 if >= 10%",
        "policy_reference": {
            "document_id": "RW-POL-04",
            "version": "2.1",
            "section": "2",
            "page": 2,
        },
        "inputs": {
            "booking_id": bid,
            "vehicle_type": vehicle_type,
            "return_battery_pct": pct,
            "battery_source": "database" if db_pct is not None else "user_provided",
        },
        "intermediate_values": {
            "battery_zone": res.battery_zone,
            "fee_applies": res.fee_applies,
            "base_fee": str(res.base_fee),
            "gst_amount": str(res.gst_amount),
        },
        "final_result": {"gross_fee": str(res.gross_fee)},
        "result": _json_safe(res.to_dict()),
    }
    return {
        "success": True,
        "data": {"booking_id": bid, **calc_record},
        "sources": [
            {"type": "database", "table": "bookings", "record_reference": bid},
            {
                "type": "policy",
                "document_id": "RW-POL-04",
                "document_title": "Late Return & Damage Penalty Schedule",
                "section": "2",
                "page": 2,
            },
            {
                "type": "policy",
                "document_id": "RW-POL-05",
                "document_title": "EV User Guide & FAQ",
                "section": "Figure 2",
                "page": 2,
            },
        ],
        "calculations": [calc_record],
        "needs_clarification": False,
        "error": None,
    }


def analyze_booking_damage_charge(
    session: SessionContext,
    booking_id: str | None = None,
    report_id: str | None = None,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze damage claims for a booking or report_id without confirming OPEN/DISPUTED."""
    ctx = require_valid_session(session)
    if not booking_id and not report_id:
        return {
            "success": True,
            "data": {
                "needs_clarification": True,
                "missing_input": "booking_id_or_report_id",
                "message": "Please specify a booking_id or report_id to analyze damage charges.",
            },
            "sources": [],
            "calculations": [],
            "needs_clarification": True,
            "error": None,
        }

    bid_norm = booking_id.strip().upper() if booking_id else None
    rid_norm = report_id.strip().upper() if report_id else None

    if ctx.role is UserRole.SUPPORT_AGENT:
        require_support_agent(ctx)
        dmg_res = get_damage_reports_for_agent(
            ctx, booking_id=bid_norm, limit=100, db_path=db_path
        )
    else:
        require_customer(ctx)
        dmg_res = get_my_damage_reports(ctx, booking_id=bid_norm, db_path=db_path)

    if not dmg_res["success"]:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": dmg_res.get("error"),
        }

    reports = dmg_res["data"] or []
    if rid_norm:
        reports = [r for r in reports if r["report_id"] == rid_norm]

    if not reports:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": "No matching damage report found.",
        }

    analyzed: list[dict[str, Any]] = []
    calcs: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = [
        {
            "type": "policy",
            "document_id": "RW-POL-04",
            "document_title": "Late Return & Damage Penalty Schedule",
            "section": "3",
            "page": 2,
        }
    ]
    for rep in reports:
        dmg_calc = calculate_damage_charge(rep["claim_status"], rep["assessed_cost"])
        calc_entry = {
            "calculation_type": "damage_charge",
            "formula": "CHARGED -> assessed_cost + 18% GST; OPEN/DISPUTED/WAIVED -> ₹0.00 confirmed",
            "policy_reference": {
                "document_id": "RW-POL-04",
                "version": "2.1",
                "section": "3",
                "page": 2,
            },
            "inputs": {
                "report_id": rep["report_id"],
                "booking_id": rep["booking_id"],
                "claim_status": rep["claim_status"],
                "assessed_cost": str(rep["assessed_cost"]),
            },
            "intermediate_values": {
                "is_confirmed_charge": dmg_calc.is_confirmed_charge,
                "confirmed_base_charge": str(dmg_calc.confirmed_base_charge),
                "gst_amount": str(dmg_calc.gst_amount),
            },
            "final_result": {"confirmed_gross_charge": str(dmg_calc.confirmed_gross_charge)},
            "result": _json_safe(dmg_calc.to_dict()),
        }
        calcs.append(calc_entry)
        analyzed.append(
            {
                "report_id": rep["report_id"],
                "booking_id": rep["booking_id"],
                "damage_category": rep["damage_category"],
                "severity": rep["severity"],
                "description": rep["description"],
                "calculation": calc_entry,
            }
        )
        sources.append(
            {"type": "database", "table": "damage_reports", "record_reference": rep["report_id"]}
        )

    return {
        "success": True,
        "data": {"claims": analyzed},
        "sources": _dedup_sources(sources),
        "calculations": calcs,
        "needs_clarification": False,
        "error": None,
    }


def analyze_booking_deposit(
    session: SessionContext,
    booking_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze deposit eligibility, potential amount, and actual SUCCESS DEPOSIT collected."""
    bid = str(booking_id).strip().upper()
    booking, txs, err = _fetch_authorized_booking_and_payments(
        session, bid, include_payments=True, db_path=db_path
    )
    if booking is None or txs is None:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": err,
        }

    start_dt = parse_utc_timestamp(
        booking["scheduled_start_utc"].replace(" UTC", ""), "scheduled_start"
    )
    end_dt = parse_utc_timestamp(
        booking["scheduled_end_utc"].replace(" UTC", ""), "scheduled_end"
    )
    duration_hours = max(2, int((end_dt - start_dt).total_seconds()) // 3600)
    v_type = booking["vehicle"]["vehicle_type"]

    dep_res = calculate_security_deposit(v_type, duration_hours, payment_rows=txs)
    calc_record = {
        "calculation_type": "security_deposit",
        "formula": "BIKE/EV_BIKE -> eligible up to ₹1000; SCOOTER/EV_SCOOTER >= 24h -> eligible up to ₹500; 0% GST; optional collection",
        "policy_reference": {
            "document_id": "RW-POL-01",
            "version": "3.0",
            "section": "5",
            "page": 2,
        },
        "inputs": {
            "booking_id": bid,
            "vehicle_type": v_type,
            "duration_hours": duration_hours,
        },
        "intermediate_values": {
            "deposit_eligible": dep_res.deposit_eligible,
            "is_mandatory": dep_res.is_mandatory,
            "potential_deposit_amount": str(dep_res.potential_deposit_amount),
            "deposit_collected_count": dep_res.deposit_collected_count,
        },
        "final_result": {
            "potential_deposit_amount": str(dep_res.potential_deposit_amount),
            "actual_deposit_collected": str(dep_res.actual_deposit_collected),
            "gst_amount": str(dep_res.gst_amount),
        },
        "result": _json_safe(dep_res.to_dict()),
    }
    return {
        "success": True,
        "data": {"booking_id": bid, **calc_record},
        "sources": [
            {"type": "database", "table": "bookings", "record_reference": bid},
            {"type": "database", "table": "payments", "record_reference": bid},
            {
                "type": "policy",
                "document_id": "RW-POL-01",
                "document_title": "Rental Agreement & Terms",
                "section": "5",
                "page": 2,
            },
        ],
        "calculations": [calc_record],
        "needs_clarification": False,
        "error": None,
    }


def analyze_booking_rental_charge(
    session: SessionContext,
    booking_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Calculate contractual rental charge from DB rates and compare with SUCCESS BOOKING rows."""
    bid = str(booking_id).strip().upper()
    booking, txs, err = _fetch_authorized_booking_and_payments(
        session, bid, include_payments=True, db_path=db_path
    )
    if booking is None or txs is None:
        return {
            "success": False,
            "data": None,
            "sources": [],
            "calculations": [],
            "needs_clarification": False,
            "error": err,
        }

    start_dt = parse_utc_timestamp(
        booking["scheduled_start_utc"].replace(" UTC", ""), "scheduled_start"
    )
    end_dt = parse_utc_timestamp(
        booking["scheduled_end_utc"].replace(" UTC", ""), "scheduled_end"
    )
    duration_hours = int((end_dt - start_dt).total_seconds()) // 3600

    hourly_rate = booking["vehicle"]["hourly_rate"]
    daily_rate = booking["vehicle"]["daily_rate"]
    rental_res = calculate_rental_charge(duration_hours, hourly_rate, daily_rate)
    paid_summary = aggregate_successful_booking_payments(txs)

    calc_record = {
        "calculation_type": "rental_charge",
        "formula": "floor(H/24)*daily_rate + min((H%24)*hourly_rate, daily_rate) (+ 18% GST)",
        "policy_reference": {
            "document_id": "RW-POL-01",
            "version": "3.0",
            "section": "4",
            "page": 1,
        },
        "inputs": {
            "booking_id": bid,
            "duration_hours": duration_hours,
            "hourly_rate": str(hourly_rate),
            "daily_rate": str(daily_rate),
        },
        "intermediate_values": {
            "full_days": rental_res.full_days,
            "remaining_hours": rental_res.remaining_hours,
            "daily_component": str(rental_res.daily_component),
            "hourly_component": str(rental_res.hourly_component),
            "hourly_capped": rental_res.hourly_capped,
            "base_rental_charge": str(rental_res.base_rental_charge),
            "gst_amount": str(rental_res.gst_amount),
        },
        "final_result": {
            "contractual_total_incl_gst": str(rental_res.total_amount),
            "actual_successful_booking_paid_incl_gst": str(
                paid_summary.successful_booking_total_incl_gst
            ),
        },
        "contractual_calculation": _json_safe(rental_res.to_dict()),
        "actual_booking_payments_recorded": _json_safe(paid_summary.to_dict()),
    }
    return {
        "success": True,
        "data": {"booking_id": bid, **calc_record},
        "sources": [
            {"type": "database", "table": "bookings", "record_reference": bid},
            {"type": "database", "table": "vehicles", "record_reference": booking["vehicle"]["vehicle_id"]},
            {"type": "database", "table": "payments", "record_reference": bid},
            {
                "type": "policy",
                "document_id": "RW-POL-01",
                "document_title": "Rental Agreement & Terms",
                "section": "4",
                "page": 1,
            },
        ],
        "calculations": [calc_record],
        "needs_clarification": False,
        "error": None,
    }
