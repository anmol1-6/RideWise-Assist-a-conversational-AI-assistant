"""Environment-based configuration management for RideWise Assist."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

DB_PATH_ENV_VAR = "RIDEWISE_DB_PATH"
NEOSTATS_BASE_URL_ENV_VAR = "NEOSTATS_BASE_URL"
NEOSTATS_API_KEY_ENV_VAR = "NEOSTATS_API_KEY"
NEOSTATS_MODEL_ENV_VAR = "NEOSTATS_MODEL"
NEOSTATS_TIMEOUT_ENV_VAR = "NEOSTATS_TIMEOUT_SECONDS"
NEOSTATS_MAX_RETRIES_ENV_VAR = "NEOSTATS_MAX_RETRIES"
NEOSTATS_MAX_TOKENS_ENV_VAR = "NEOSTATS_MAX_TOKENS"
NEOSTATS_TOOL_MODE_ENV_VAR = "NEOSTATS_TOOL_MODE"

VALID_TOOL_MODES: frozenset[str] = frozenset({"auto", "native", "json_plan"})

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


@dataclass(frozen=True)
class NeoStatsConfig:
    """Validated NeoStats-hosted LLM configuration loaded from environment variables."""

    base_url: str
    api_key: str
    model: str
    timeout_seconds: float = 30.0
    max_retries: int = 2
    max_tokens: int = 1024
    tool_mode: str = "auto"

    def __repr__(self) -> str:
        return (
            f"NeoStatsConfig(base_url={self.base_url!r}, api_key='***REDACTED***', "
            f"model={self.model!r}, timeout_seconds={self.timeout_seconds}, "
            f"max_retries={self.max_retries}, max_tokens={self.max_tokens}, "
            f"tool_mode={self.tool_mode!r})"
        )


def load_neostats_config(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> NeoStatsConfig:
    """Load and validate NeoStats LLM settings strictly from environment variables."""
    resolved_url = (
        base_url if base_url is not None else os.environ.get(NEOSTATS_BASE_URL_ENV_VAR, "")
    ).strip()
    if not resolved_url:
        raise ConfigurationError(
            f"Environment variable '{NEOSTATS_BASE_URL_ENV_VAR}' is not set or is empty."
        )
    if not (resolved_url.startswith("http://") or resolved_url.startswith("https://")):
        raise ConfigurationError(
            f"'{NEOSTATS_BASE_URL_ENV_VAR}' must be a valid http(s) URL."
        )
    parsed_url = urlparse(resolved_url)
    host = parsed_url.hostname or ""
    if not host or "..." in host:
        raise ConfigurationError(
            f"'{NEOSTATS_BASE_URL_ENV_VAR}' has an invalid or placeholder hostname ({host!r})."
        )
    try:
        host.encode("idna")
    except UnicodeError as exc:
        raise ConfigurationError(
            f"'{NEOSTATS_BASE_URL_ENV_VAR}' hostname ({host!r}) is not valid."
        ) from exc

    resolved_key = (
        api_key if api_key is not None else os.environ.get(NEOSTATS_API_KEY_ENV_VAR, "")
    ).strip()
    if not resolved_key:
        raise ConfigurationError(
            f"Environment variable '{NEOSTATS_API_KEY_ENV_VAR}' is not set or is empty."
        )

    resolved_model = (
        model if model is not None else os.environ.get(NEOSTATS_MODEL_ENV_VAR, "")
    ).strip()
    if not resolved_model:
        raise ConfigurationError(
            f"Environment variable '{NEOSTATS_MODEL_ENV_VAR}' is not set or is empty."
        )

    raw_timeout = os.environ.get(NEOSTATS_TIMEOUT_ENV_VAR, "30").strip()
    try:
        timeout_seconds = float(raw_timeout)
    except ValueError as exc:
        raise ConfigurationError(
            f"Invalid '{NEOSTATS_TIMEOUT_ENV_VAR}': {raw_timeout!r}"
        ) from exc
    if timeout_seconds <= 0:
        raise ConfigurationError(f"'{NEOSTATS_TIMEOUT_ENV_VAR}' must be positive.")

    raw_retries = os.environ.get(NEOSTATS_MAX_RETRIES_ENV_VAR, "2").strip()
    try:
        max_retries = int(raw_retries)
    except ValueError as exc:
        raise ConfigurationError(
            f"Invalid '{NEOSTATS_MAX_RETRIES_ENV_VAR}': {raw_retries!r}"
        ) from exc
    if max_retries < 0 or max_retries > 5:
        raise ConfigurationError(
            f"'{NEOSTATS_MAX_RETRIES_ENV_VAR}' must be between 0 and 5."
        )

    raw_tokens = os.environ.get(NEOSTATS_MAX_TOKENS_ENV_VAR, "1024").strip()
    try:
        max_tokens = int(raw_tokens)
    except ValueError as exc:
        raise ConfigurationError(
            f"Invalid '{NEOSTATS_MAX_TOKENS_ENV_VAR}': {raw_tokens!r}"
        ) from exc
    if max_tokens < 64 or max_tokens > 8192:
        raise ConfigurationError(
            f"'{NEOSTATS_MAX_TOKENS_ENV_VAR}' must be between 64 and 8192."
        )

    tool_mode = os.environ.get(NEOSTATS_TOOL_MODE_ENV_VAR, "auto").strip().lower()
    if tool_mode not in VALID_TOOL_MODES:
        raise ConfigurationError(
            f"Invalid '{NEOSTATS_TOOL_MODE_ENV_VAR}': {tool_mode!r}; "
            f"expected one of {sorted(VALID_TOOL_MODES)}."
        )

    return NeoStatsConfig(
        base_url=resolved_url.rstrip("/"),
        api_key=resolved_key,
        model=resolved_model,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        max_tokens=max_tokens,
        tool_mode=tool_mode,
    )


def load_env_file(
    env_path: str | Path | None = None,
    *,
    override: bool = False,
) -> int:
    """Load key=value pairs from a local .env file into os.environ.

    When ``override`` is False, existing non-empty environment variables are kept.
    Returns the number of variables written to ``os.environ``.
    """
    target = (
        Path(env_path)
        if env_path is not None
        else Path(__file__).resolve().parents[2] / ".env"
    )
    if not target.exists() or not target.is_file():
        return 0

    loaded = 0
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        existing = os.environ.get(key, "").strip()
        if key and (override or key not in os.environ or not existing):
            os.environ[key] = value
            loaded += 1
    return loaded


def load_config(db_path: str | Path | None = None) -> AppConfig:
    """Load and validate application configuration from environment variables."""
    return AppConfig(db_path=get_database_path(db_path))

