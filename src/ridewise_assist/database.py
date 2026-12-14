"""Read-only SQLite database access and structural validation for RideWise Assist.

Design boundaries for future stages:
- All database access opens SQLite in read-only URI mode with ``PRAGMA query_only = ON``.
- Queries must use parameterized SQL and remain strictly separated from UI and LLM layers.
- Never concatenate user input into SQL statements or expose unrestricted SQL to customers.
- Do not create per-session database copies or treat SQLite's authorizer as row-level security.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ridewise_assist.config import (
    EXPECTED_TABLE_COUNTS,
    EXPECTED_TOTAL_RECORDS,
    REQUIRED_TABLES,
    get_database_path,
)


class DatabaseError(RuntimeError):
    """Raised when a read-only database connection or validation operation fails."""


@dataclass(frozen=True)
class ColumnInfo:
    """Metadata for a single SQLite table column returned by PRAGMA table_info."""

    cid: int
    name: str
    data_type: str
    notnull: bool
    default_value: str | None
    pk: bool


@dataclass(frozen=True)
class DatabaseValidationReport:
    """Comprehensive structural and integrity validation report for ridewise.db."""

    db_path: str
    tables: list[str]
    missing_tables: list[str]
    schemas: dict[str, list[ColumnInfo]]
    table_counts: dict[str, int]
    total_records: int
    expected_counts_match: bool
    count_mismatches: dict[str, tuple[int | None, int]]
    integrity_ok: bool
    integrity_messages: list[str]
    is_valid: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize the validation report to plain Python dicts/lists."""
        return asdict(self)


def build_readonly_sqlite_uri(db_path: Path) -> str:
    """Build a standard RFC-compliant SQLite read-only URI for an existing file."""
    return f"{db_path.resolve().as_uri()}?mode=ro"


def open_readonly_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a read-only SQLite connection with ``PRAGMA query_only = ON``.

    The caller is responsible for closing the returned connection, or should
    prefer ``readonly_connection(...)`` as a context manager.
    """
    resolved_path = get_database_path(db_path)
    uri = build_readonly_sqlite_uri(resolved_path)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")
        # Verify the file is a readable SQLite database right away.
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1;").fetchone()
        return conn
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise DatabaseError(
            f"Failed to open read-only SQLite database at '{resolved_path}': {exc}"
        ) from exc


@contextmanager
def readonly_connection(
    db_path: str | Path | None = None,
) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a read-only SQLite connection and ensuring closure."""
    conn = open_readonly_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()


def execute_readonly_query(
    conn: sqlite3.Connection,
    sql: str,
    params: Sequence[Any] | Mapping[str, Any] = (),
) -> list[sqlite3.Row]:
    """Execute a parameterized read-only SQL query and return all resulting rows.

    Intended solely for trusted backend queries using bound parameters.
    """
    try:
        cursor = conn.execute(sql, params)
        return list(cursor.fetchall())
    except sqlite3.Error as exc:
        raise DatabaseError(f"Database query failed: {exc}") from exc


def list_tables(conn: sqlite3.Connection) -> list[str]:
    """Return sorted user-defined table names present in the SQLite database."""
    rows = execute_readonly_query(
        conn,
        """
        SELECT name
        FROM sqlite_master
        WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
        ORDER BY name;
        """,
    )
    return [str(row["name"]) for row in rows]


def _validate_existing_table(conn: sqlite3.Connection, table_name: str) -> str:
    """Verify ``table_name`` exists in ``sqlite_master`` before using as identifier."""
    available = set(list_tables(conn))
    if table_name not in available:
        raise DatabaseError(f"Unknown table '{table_name}'.")
    return table_name


def get_table_schema(
    conn: sqlite3.Connection,
    table_name: str,
) -> list[ColumnInfo]:
    """Inspect and return column metadata for a validated table."""
    safe_table = _validate_existing_table(conn, table_name)
    rows = execute_readonly_query(conn, f'PRAGMA table_info("{safe_table}");')
    return [
        ColumnInfo(
            cid=int(row["cid"]),
            name=str(row["name"]),
            data_type=str(row["type"]),
            notnull=bool(row["notnull"]),
            default_value=row["dflt_value"],
            pk=bool(row["pk"]),
        )
        for row in rows
    ]


def get_table_count(conn: sqlite3.Connection, table_name: str) -> int:
    """Return the exact row count for a validated table."""
    safe_table = _validate_existing_table(conn, table_name)
    rows = execute_readonly_query(
        conn, f'SELECT COUNT(*) AS row_count FROM "{safe_table}";'
    )
    return int(rows[0]["row_count"])


def get_all_table_counts(
    conn: sqlite3.Connection,
    tables: Iterable[str] | None = None,
) -> dict[str, int]:
    """Return a mapping of table name to row count."""
    target_tables = list(tables) if tables is not None else list_tables(conn)
    return {table: get_table_count(conn, table) for table in target_tables}


def validate_required_tables(
    conn: sqlite3.Connection,
    required_tables: tuple[str, ...] = REQUIRED_TABLES,
) -> tuple[bool, list[str]]:
    """Check whether all required RideWise tables are present."""
    existing = set(list_tables(conn))
    missing = [table for table in required_tables if table not in existing]
    return (len(missing) == 0, missing)


def run_integrity_check(conn: sqlite3.Connection) -> tuple[bool, list[str]]:
    """Run SQLite's read-only ``PRAGMA integrity_check`` and return (ok, messages)."""
    rows = execute_readonly_query(conn, "PRAGMA integrity_check;")
    messages = [str(row[0]) for row in rows]
    return (messages == ["ok"], messages)


def validate_database(
    db_path: str | Path | None = None,
    expected_counts: Mapping[str, int] | None = None,
    expected_total: int | None = None,
) -> DatabaseValidationReport:
    """Open the database read-only and return a complete validation report."""
    resolved_path = get_database_path(db_path)
    target_counts = (
        dict(expected_counts)
        if expected_counts is not None
        else dict(EXPECTED_TABLE_COUNTS)
    )
    target_total = (
        expected_total if expected_total is not None else EXPECTED_TOTAL_RECORDS
    )

    with readonly_connection(resolved_path) as conn:
        tables = list_tables(conn)
        tables_ok, missing_tables = validate_required_tables(conn)
        schemas = {table: get_table_schema(conn, table) for table in tables}
        table_counts = get_all_table_counts(conn, tables)
        total_records = sum(table_counts.values())

        mismatches: dict[str, tuple[int | None, int]] = {}
        for table_name, expected_count in target_counts.items():
            actual_count = table_counts.get(table_name)
            if actual_count != expected_count:
                mismatches[table_name] = (actual_count, expected_count)

        expected_counts_match = (
            len(mismatches) == 0 and total_records == target_total
        )
        integrity_ok, integrity_messages = run_integrity_check(conn)

    is_valid = tables_ok and expected_counts_match and integrity_ok
    return DatabaseValidationReport(
        db_path=str(resolved_path),
        tables=tables,
        missing_tables=missing_tables,
        schemas=schemas,
        table_counts=table_counts,
        total_records=total_records,
        expected_counts_match=expected_counts_match,
        count_mismatches=mismatches,
        integrity_ok=integrity_ok,
        integrity_messages=integrity_messages,
        is_valid=is_valid,
    )


if __name__ == "__main__":
    report = validate_database()
    print(json.dumps(report.to_dict(), indent=2))

