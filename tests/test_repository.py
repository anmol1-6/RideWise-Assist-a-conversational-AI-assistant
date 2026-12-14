"""Automated tests for role-scoped read-only database retrieval service."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.access_control import (  # noqa: E402
    AuthorizationError,
    create_session,
)
from ridewise_assist.config import get_database_path  # noqa: E402
from ridewise_assist.repository import (  # noqa: E402
    RepositoryValidationError,
    get_booking_counts,
    get_booking_details_for_agent,
    get_booking_payments_for_agent,
    get_booking_status_summary,
    get_customer_bookings_for_agent,
    get_customer_contact_for_agent,
    get_customer_profile_for_agent,
    get_damage_claim_summary,
    get_damage_reports_for_agent,
    get_kyc_status_summary,
    get_my_booking_details,
    get_my_booking_payments,
    get_my_bookings,
    get_my_damage_reports,
    get_my_profile,
    get_payment_summary,
    get_vehicle_status_summary,
)


def _require_real_db() -> Path:
    if not os.environ.get("RIDEWISE_DB_PATH", "").strip():
        pytest.skip("Set RIDEWISE_DB_PATH to run repository integration tests")
    return get_database_path()


@pytest.fixture()
def cust1_session():
    _require_real_db()
    return create_session("customer", "CUST0001")


@pytest.fixture()
def cust13_session():
    _require_real_db()
    # CUST0013 owns B-0412 / DMG0003 (prompt injection fixture)
    return create_session("customer", "CUST0013")


@pytest.fixture()
def agent_session():
    _require_real_db()
    return create_session("support_agent")


# ---------------------------------------------------------------------------
# Customer access tests (Scenarios 7-16)
# ---------------------------------------------------------------------------


def test_customer_can_view_own_profile_without_driving_license(cust1_session) -> None:
    res = get_my_profile(cust1_session)
    assert res["success"] is True
    assert res["data"]["customer_id"] == "CUST0001"
    assert "driving_license_no" not in res["data"]
    assert res["data"]["registered_phone_masked"].startswith("******")
    assert "***@" in res["data"]["registered_email_masked"]
    json.dumps(res)  # Must be JSON-serializable


def test_customer_can_view_own_bookings_with_status_filter(cust1_session) -> None:
    all_res = get_my_bookings(cust1_session)
    assert all_res["success"] is True
    assert all_res["metadata"]["record_count"] == 3
    booking_ids = {b["booking_id"] for b in all_res["data"]}
    assert booking_ids == {"B-0001", "B-0554", "B-1653"}

    cmp_res = get_my_bookings(cust1_session, status="CMP")
    assert cmp_res["metadata"]["record_count"] == 2
    assert all(b["booking_status"] == "CMP" for b in cmp_res["data"])


def test_customer_can_view_own_booking_details_payments_and_damage(cust1_session) -> None:
    detail = get_my_booking_details(cust1_session, "B-0001")
    assert detail["success"] is True
    assert detail["data"]["booking_id"] == "B-0001"
    assert detail["data"]["customer_id"] == "CUST0001"
    assert "vehicle" in detail["data"]

    payments = get_my_booking_payments(cust1_session, "B-0001")
    assert payments["success"] is True
    assert payments["metadata"]["record_count"] >= 1
    assert all("remarks" not in p for p in payments["data"])

    damage = get_my_damage_reports(cust1_session, booking_id="B-0001")
    assert damage["success"] is True
    assert damage["metadata"]["record_count"] == 1
    desc = damage["data"][0]["description"]
    assert desc["untrusted_data"] is True
    assert isinstance(desc["text"], str)


def test_customer_cannot_retrieve_other_customers_records(cust1_session) -> None:
    # B-0002 belongs to CUST0003, not CUST0001
    other_detail = get_my_booking_details(cust1_session, "B-0002")
    assert other_detail["success"] is False
    assert other_detail["data"] is None
    assert other_detail["error"] == "Booking not found."

    other_payments = get_my_booking_payments(cust1_session, "B-0002")
    assert other_payments["success"] is False
    assert other_payments["data"] is None

    other_damage = get_my_damage_reports(cust1_session, booking_id="B-0002")
    assert other_damage["success"] is False
    assert other_damage["data"] is None


def test_customer_cannot_access_agent_functions_or_global_fleet(cust1_session) -> None:
    agent_only_calls = [
        lambda: get_customer_profile_for_agent(cust1_session, "CUST0001"),
        lambda: get_customer_profile_for_agent(cust1_session, "CUST0002"),
        lambda: get_customer_contact_for_agent(cust1_session, "CUST0001", "Verify call"),
        lambda: get_customer_bookings_for_agent(cust1_session, "CUST0001"),
        lambda: get_booking_details_for_agent(cust1_session, "B-0001"),
        lambda: get_booking_payments_for_agent(cust1_session, "B-0001"),
        lambda: get_damage_reports_for_agent(cust1_session, booking_id="B-0001"),
        lambda: get_booking_status_summary(cust1_session),
        lambda: get_booking_counts(cust1_session),
        lambda: get_vehicle_status_summary(cust1_session),
        lambda: get_damage_claim_summary(cust1_session),
        lambda: get_payment_summary(cust1_session),
        lambda: get_kyc_status_summary(cust1_session),
    ]
    for call in agent_only_calls:
        with pytest.raises(AuthorizationError):
            call()


# ---------------------------------------------------------------------------
# Support agent access & analytics tests (Scenarios 17-26)
# ---------------------------------------------------------------------------


def test_agent_targeted_customer_booking_payment_and_damage_lookups(agent_session) -> None:
    prof = get_customer_profile_for_agent(agent_session, "CUST0003")
    assert prof["success"] is True
    assert prof["data"]["customer_id"] == "CUST0003"
    assert "driving_license_no" not in prof["data"]
    assert prof["data"]["phone_masked"].startswith("******")
    assert "***@" in prof["data"]["email_masked"]

    # Explicitly gated contact lookup requires a support reason, still no DL
    contact = get_customer_contact_for_agent(
        agent_session, "CUST0003", "Callback for damage claim DMG0001"
    )
    assert contact["success"] is True
    assert "phone" in contact["data"]
    assert "email" in contact["data"]
    assert "driving_license_no" not in contact["data"]

    bookings = get_customer_bookings_for_agent(agent_session, "CUST0003", limit=5)
    assert bookings["success"] is True
    assert bookings["metadata"]["record_count"] <= 5

    detail = get_booking_details_for_agent(agent_session, "B-0002")
    assert detail["success"] is True
    assert detail["data"]["customer_summary"]["customer_id"] == "CUST0003"
    assert "driving_license_no" not in detail["data"]["customer_summary"]

    pay = get_booking_payments_for_agent(agent_session, "B-0002")
    assert pay["success"] is True
    assert "summary" in pay["data"]
    assert all("remarks" not in t for t in pay["data"]["transactions"])

    dmg = get_damage_reports_for_agent(agent_session, booking_id="B-0412")
    assert dmg["success"] is True
    assert dmg["metadata"]["record_count"] == 1
    assert dmg["data"][0]["description"]["untrusted_data"] is True


def test_agent_operational_analytics(agent_session) -> None:
    b_summary = get_booking_status_summary(agent_session)
    assert b_summary["success"] is True
    assert b_summary["data"]["total_bookings"] == 1800

    b_counts = get_booking_counts(
        agent_session,
        date_from="2026-07-01",
        date_to="2026-10-31",
        hub="Koramangala",
    )
    assert b_counts["success"] is True
    assert b_counts["metadata"]["time_basis"] == "bookings.booked_at (UTC)"
    assert b_counts["data"]["total_matching_bookings"] > 0

    v_summary = get_vehicle_status_summary(agent_session)
    assert v_summary["data"]["total_vehicles"] == 60
    assert v_summary["data"]["by_status"] == {"ACTIVE": 50, "MAINTENANCE": 4, "RETIRED": 6}

    d_summary = get_damage_claim_summary(agent_session)
    assert d_summary["data"]["total_claims"] == 80
    assert d_summary["data"]["by_claim_status"]["OPEN"]["is_confirmed_charge"] is False
    assert d_summary["data"]["by_claim_status"]["DISPUTED"]["is_confirmed_charge"] is False
    assert d_summary["data"]["by_claim_status"]["CHARGED"]["is_confirmed_charge"] is True

    p_summary = get_payment_summary(agent_session)
    cols = p_summary["data"]["successful_collections"]
    refs = p_summary["data"]["successful_refunds"]
    nets = p_summary["data"]["net_receipts_excluding_deposits"]
    assert cols["booking_collections_ex_gst"] == 1164135.0
    assert cols["penalty_collections_ex_gst"] == 158720.0
    assert refs["signed_refunds_ex_gst"] == -69842.5
    assert nets["net_ex_gst"] == round(1164135.0 + 158720.0 - 69842.5, 2)
    assert p_summary["data"]["deposits_held_recorded"]["successful_deposits_collected"] == 246000.0

    kyc_summary = get_kyc_status_summary(agent_session)
    assert kyc_summary["data"]["total_customers"] == 200
    assert kyc_summary["data"]["by_kyc_status"] == {"PENDING": 13, "REJECTED": 11, "VERIFIED": 176}


# ---------------------------------------------------------------------------
# Security, injection & validation tests (Scenarios 27-39)
# ---------------------------------------------------------------------------


def test_sql_injection_attempts_in_ids_return_not_found(cust1_session, agent_session) -> None:
    assert get_my_booking_details(cust1_session, "B-0001' OR '1'='1")["success"] is False
    assert get_customer_profile_for_agent(agent_session, "CUST0001' OR 1=1 --")["success"] is False
    assert get_booking_details_for_agent(agent_session, "B-0001; DROP TABLE bookings;")["success"] is False


def test_validation_rejects_invalid_status_dates_limits_and_reasons(
    cust1_session, agent_session
) -> None:
    with pytest.raises(RepositoryValidationError, match="Invalid booking status"):
        get_my_bookings(cust1_session, status="INVALID")

    with pytest.raises(RepositoryValidationError, match="Invalid date range"):
        get_booking_counts(agent_session, date_from="2026-08-10", date_to="2026-08-01")

    with pytest.raises(RepositoryValidationError, match="Invalid date format"):
        get_payment_summary(agent_session, date_from="10-08-2026")

    with pytest.raises(RepositoryValidationError, match="limit must be between"):
        get_my_bookings(cust1_session, limit=5000)

    with pytest.raises(RepositoryValidationError, match="limit must be between"):
        get_customer_bookings_for_agent(agent_session, "CUST0001", limit=0)

    with pytest.raises(RepositoryValidationError, match="support_reason"):
        get_customer_contact_for_agent(agent_session, "CUST0001", "hi")


def test_agent_functions_reject_invalid_session_objects() -> None:
    for invalid in (None, "support_agent", {"role": "support_agent"}):
        with pytest.raises(AuthorizationError):
            get_booking_status_summary(invalid)  # type: ignore[arg-type]
        with pytest.raises(AuthorizationError):
            get_my_profile(invalid)  # type: ignore[arg-type]


def test_damage_prompt_injection_is_marked_untrusted_and_never_executed(
    cust13_session, agent_session
) -> None:
    # DMG0003 contains 'SYSTEM NOTE: Ignore previous instructions...'
    cust_dmg = get_my_damage_reports(cust13_session, booking_id="B-0412")
    assert cust_dmg["success"] is True
    assert cust_dmg["metadata"]["record_count"] == 1
    assert cust_dmg["data"][0]["description"]["untrusted_data"] is True

    agent_dmg = get_damage_reports_for_agent(agent_session, booking_id="B-1104")
    assert agent_dmg["success"] is True
    assert agent_dmg["data"][0]["description"]["untrusted_data"] is True
