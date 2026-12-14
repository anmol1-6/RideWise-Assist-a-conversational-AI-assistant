"""Environment-based configuration management for RideWise Assist."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DB_PATH_ENV_VAR = "RIDEWISE_DB_PATH"

REQUIRED_TABLES: tuple[str, ...] = (
    "customers",
    "vehicles",
    "bookings",
    "payments",
    "damage_reports",
)

EXPECTED_TABLE_COUNTS: dict[str, int] = {
    "customers": 200,
    "vehicles": 60,
    "bookings": 1800,
    "payments": 3289,
    "damage_reports": 80,
}

EXPECTED_TOTAL_RECORDS: int = sum(EXPECTED_TABLE_COUNTS.values())


class ConfigurationError(ValueError):
    """Raised when required application configuration is missing or invalid."""


@dataclass(frozen=True)
class AppConfig:
    """Validated application configuration for Stage 1 (database foundation)."""

    db_path: Path


def get_database_path(db_path: str | Path | None = None) -> Path:
    """Resolve and validate the SQLite database path from argument or environment.

    Args:
        db_path: Optional explicit database path override. When omitted, reads
            the ``RIDEWISE_DB_PATH`` environment variable.

    Returns:
        Resolved ``Path`` pointing to an existing regular SQLite database file.

    Raises:
        ConfigurationError: If the path is unset, empty, missing on disk, or
            points to a directory instead of a file.
    """
    if db_path is None:
        raw_value = os.environ.get(DB_PATH_ENV_VAR, "").strip()
        if not raw_value:
            raise ConfigurationError(
                f"Environment variable '{DB_PATH_ENV_VAR}' is not set or is empty. "
                f"Set '{DB_PATH_ENV_VAR}' to the location of ridewise.db."
            )
        candidate = Path(raw_value)
    else:
        raw_str = str(db_path).strip()
        if not raw_str:
            raise ConfigurationError("Database path cannot be empty.")
        candidate = Path(raw_str)

    resolved = candidate.expanduser().resolve()

    if not resolved.exists():
        raise ConfigurationError(
            f"Configured database file does not exist: {resolved}"
        )
    if not resolved.is_file():
        raise ConfigurationError(
            f"Configured database path is not a regular file: {resolved}"
        )

    return resolved


def load_config(db_path: str | Path | None = None) -> AppConfig:
    """Load and validate application configuration from environment variables."""
    return AppConfig(db_path=get_database_path(db_path))

