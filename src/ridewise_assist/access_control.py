"""Session context and backend-enforced role-based access control (RBAC).

IMPORTANT LIMITATION:
Session role selection (``customer`` vs. ``support_agent``) and ``customer_id``
selection are hackathon evaluation mechanisms, NOT real user authentication.
Once a session is created, however, all access restrictions are enforced
deterministically in Python and SQL independent of any LLM or prompt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from ridewise_assist.database import execute_readonly_query, readonly_connection


class SessionValidationError(ValueError):
    """Raised when a session role or customer_id is missing or invalid."""


class AuthorizationError(PermissionError):
    """Raised when a session attempts an operation outside its role permissions."""


class UserRole(str, Enum):
    """Supported RideWise Assist evaluation roles."""

    CUSTOMER = "customer"
    SUPPORT_AGENT = "support_agent"


def _parse_role(role: str | UserRole) -> UserRole:
    """Validate and normalize a role string or UserRole enum."""
    if isinstance(role, UserRole):
        return role
    if not isinstance(role, str) or not role.strip():
        raise SessionValidationError("Role must be 'customer' or 'support_agent'.")
    normalized = role.strip().lower()
    try:
        return UserRole(normalized)
    except ValueError as exc:
        raise SessionValidationError(
            f"Unsupported role {role!r}; expected 'customer' or 'support_agent'."
        ) from exc


@dataclass(frozen=True)
class SessionContext:
    """Immutable session context validated at session creation."""

    role: UserRole
    customer_id: str | None = None
    session_id: str = field(default_factory=lambda: str(uuid4()))
    created_at_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    auth_mode: str = "evaluation_role_selection_not_real_auth"
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        parsed_role = _parse_role(self.role)
        object.__setattr__(self, "role", parsed_role)

        if parsed_role is UserRole.CUSTOMER:
            if not isinstance(self.customer_id, str) or not self.customer_id.strip():
                raise SessionValidationError(
                    "Customer session requires a non-empty customer_id."
                )
            object.__setattr__(self, "customer_id", self.customer_id.strip())
        else:
            if self.customer_id is not None and str(self.customer_id).strip() != "":
                raise SessionValidationError(
                    "Support agent sessions must not specify a customer_id."
                )
            object.__setattr__(self, "customer_id", None)

        if not isinstance(self.metadata, Mapping):
            raise SessionValidationError("Session metadata must be a mapping.")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


def create_session(
    role: str | UserRole,
    customer_id: str | None = None,
    *,
    metadata: Mapping[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> SessionContext:
    """Create and validate an immutable SessionContext against ridewise.db.

    - ``customer`` sessions require a valid ``customer_id`` existing in ``customers``.
    - ``support_agent`` sessions must not specify a ``customer_id``.
    """
    parsed_role = _parse_role(role)

    if parsed_role is UserRole.SUPPORT_AGENT:
        if customer_id is not None and str(customer_id).strip() != "":
            raise SessionValidationError(
                "Invalid role/customer combination: support_agent sessions must not include customer_id."
            )
        return SessionContext(
            role=parsed_role,
            customer_id=None,
            metadata=metadata or {},
        )

    # Customer role: require and validate customer_id against SQLite (parameterized).
    if not isinstance(customer_id, str) or not customer_id.strip():
        raise SessionValidationError(
            "Customer sessions require a valid customer_id."
        )
    candidate_id = customer_id.strip().upper()

    with readonly_connection(db_path) as conn:
        rows = execute_readonly_query(
            conn,
            "SELECT customer_id FROM customers WHERE customer_id = ?;",
            (candidate_id,),
        )
    if not rows:
        raise SessionValidationError(
            f"Customer ID {candidate_id!r} was not found in the database."
        )

    verified_id = str(rows[0]["customer_id"])
    return SessionContext(
        role=parsed_role,
        customer_id=verified_id,
        metadata=metadata or {},
    )


def require_valid_session(session: Any) -> SessionContext:
    """Ensure ``session`` is a valid, properly initialized SessionContext."""
    if not isinstance(session, SessionContext):
        raise AuthorizationError("A valid SessionContext is required.")
    if session.role not in (UserRole.CUSTOMER, UserRole.SUPPORT_AGENT):
        raise AuthorizationError(f"Unsupported session role: {session.role!r}")
    if session.role is UserRole.CUSTOMER and not session.customer_id:
        raise AuthorizationError("Customer session is missing customer_id.")
    if session.role is UserRole.SUPPORT_AGENT and session.customer_id is not None:
        raise AuthorizationError("Support agent session must not carry a customer_id.")
    return session


def require_customer(session: Any) -> SessionContext:
    """Ensure ``session`` is a valid customer session."""
    ctx = require_valid_session(session)
    if ctx.role is not UserRole.CUSTOMER:
        raise AuthorizationError("This operation is restricted to customer sessions.")
    return ctx


def require_support_agent(session: Any) -> SessionContext:
    """Ensure ``session`` is a valid support_agent session."""
    ctx = require_valid_session(session)
    if ctx.role is not UserRole.SUPPORT_AGENT:
        raise AuthorizationError("This operation is restricted to support_agent sessions.")
    return ctx
