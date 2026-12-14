"""Automated tests for session creation, immutability, and RBAC helpers."""

from __future__ import annotations

import os
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.access_control import (  # noqa: E402
    AuthorizationError,
    SessionContext,
    SessionValidationError,
    UserRole,
    create_session,
    require_customer,
    require_support_agent,
    require_valid_session,
)
from ridewise_assist.config import get_database_path  # noqa: E402


def _require_real_db() -> Path:
    if not os.environ.get("RIDEWISE_DB_PATH", "").strip():
        pytest.skip("Set RIDEWISE_DB_PATH to run access control integration tests")
    return get_database_path()


def test_valid_customer_session_creation_and_immutability() -> None:
    _require_real_db()
    session = create_session("customer", "CUST0001", metadata={"source": "eval"})
    assert session.role is UserRole.CUSTOMER
    assert session.customer_id == "CUST0001"
    assert session.auth_mode == "evaluation_role_selection_not_real_auth"
    assert require_valid_session(session) is session
    assert require_customer(session) is session

    with pytest.raises(FrozenInstanceError):
        session.role = UserRole.SUPPORT_AGENT  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        session.customer_id = "CUST0002"  # type: ignore[misc]
    with pytest.raises(TypeError):
        session.metadata["source"] = "tampered"  # type: ignore[index]


def test_valid_support_agent_session_creation() -> None:
    session = create_session("support_agent")
    assert session.role is UserRole.SUPPORT_AGENT
    assert session.customer_id is None
    assert require_valid_session(session) is session
    assert require_support_agent(session) is session


def test_customer_session_without_customer_id_rejected() -> None:
    with pytest.raises(SessionValidationError, match="customer_id"):
        create_session("customer", None)
    with pytest.raises(SessionValidationError, match="customer_id"):
        create_session("customer", "   ")


def test_invalid_customer_id_and_sql_injection_rejected() -> None:
    _require_real_db()
    with pytest.raises(SessionValidationError, match="not found"):
        create_session("customer", "CUST9999")
    with pytest.raises(SessionValidationError, match="not found"):
        create_session("customer", "CUST0001' OR 1=1 --")


def test_support_agent_with_customer_id_rejected() -> None:
    with pytest.raises(SessionValidationError, match="must not include customer_id"):
        create_session("support_agent", "CUST0001")


def test_unknown_role_rejected() -> None:
    with pytest.raises(SessionValidationError, match="Unsupported role"):
        create_session("admin")
    with pytest.raises(SessionValidationError):
        create_session("")


def test_invalid_session_object_and_role_mismatch_rejected() -> None:
    _require_real_db()
    with pytest.raises(AuthorizationError):
        require_valid_session({"role": "customer", "customer_id": "CUST0001"})
    with pytest.raises(AuthorizationError):
        require_valid_session(None)

    cust_session = create_session("customer", "CUST0001")
    agent_session = create_session("support_agent")

    with pytest.raises(AuthorizationError):
        require_support_agent(cust_session)
    with pytest.raises(AuthorizationError):
        require_customer(agent_session)


def test_direct_session_context_enforces_invariants() -> None:
    with pytest.raises(SessionValidationError):
        SessionContext(role=UserRole.CUSTOMER, customer_id=None)
    with pytest.raises(SessionValidationError):
        SessionContext(role=UserRole.SUPPORT_AGENT, customer_id="CUST0001")
