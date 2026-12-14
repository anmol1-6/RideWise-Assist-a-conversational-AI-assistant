"""Tests for configuration management and read-only SQLite database access."""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

# Ensure src/ is importable when running pytest without editable installation.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ridewise_assist.config import (  # noqa: E402
    EXPECTED_TABLE_COUNTS,
    EXPECTED_TOTAL_RECORDS,
    REQUIRED_TABLES,
    ConfigurationError,
    get_database_path,
    load_config,
)
from ridewise_assist.database import (  # noqa: E402
    DatabaseError,
    execute_readonly_query,
    get_all_table_counts,
    get_table_schema,
    list_tables,
    open_readonly_connection,
    readonly_connection,
    run_integrity_check,
    validate_database,
    validate_required_tables,
)


def _require_real_db_path() -> Path:
    """Return configured real ridewise.db path or skip if RIDEWISE_DB_PATH is unset."""
    raw = os.environ.get("RIDEWISE_DB_PATH", "").strip()
    if not raw:
        pytest.skip("Set RIDEWISE_DB_PATH to run tests against the supplied ridewise.db")
    return get_database_path()


@pytest.fixture()
def isolated_temp_db(tmp_path: Path) -> Path:
    """Create a disposable temporary SQLite database for write-rejection and negative tests."""
    db_file = tmp_path / "temp_test.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT NOT NULL);")
        conn.execute("INSERT INTO items (id, label) VALUES (1, 'initial');")
        conn.commit()
    finally:
        conn.close()
    return db_file


# ---------------------------------------------------------------------------
# Configuration & invalid path tests (Requirement 9)
# ---------------------------------------------------------------------------


def test_missing_env_var_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RIDEWISE_DB_PATH", raising=False)
    with pytest.raises(ConfigurationError, match="RIDEWISE_DB_PATH"):
        load_config()


def test_empty_env_var_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIDEWISE_DB_PATH", "   ")
    with pytest.raises(ConfigurationError, match="RIDEWISE_DB_PATH"):
        load_config()


def test_nonexistent_database_path_raises_clear_error(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.db"
    with pytest.raises(ConfigurationError, match="does not exist"):
        open_readonly_connection(missing)


def test_directory_database_path_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not a regular file"):
        open_readonly_connection(tmp_path)


def test_corrupt_non_sqlite_file_raises_database_error(tmp_path: Path) -> None:
    bad_file = tmp_path / "not_a_db.db"
    bad_file.write_text("this is plain text, not sqlite", encoding="utf-8")
    with pytest.raises(DatabaseError, match="Failed to open read-only SQLite database"):
        open_readonly_connection(bad_file)


# ---------------------------------------------------------------------------
# Read-only mode, write rejection, and closure tests on isolated temp DB
# (Requirements 2, 3, 10 — never runs write attempts against supplied DB)
# ---------------------------------------------------------------------------


def test_temp_db_write_attempts_are_rejected(isolated_temp_db: Path) -> None:
    with readonly_connection(isolated_temp_db) as conn:
        query_only = conn.execute("PRAGMA query_only;").fetchone()[0]
        assert query_only == 1

        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO items (id, label) VALUES (2, 'blocked');")

        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE items SET label = 'mutated' WHERE id = 1;")

        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM items WHERE id = 1;")

        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE rogue (id INTEGER);")

        rows = execute_readonly_query(conn, "SELECT id, label FROM items WHERE id = ?;", (1,))
        assert len(rows) == 1
        assert rows[0]["label"] == "initial"


def test_connection_closes_cleanly_after_context_manager(isolated_temp_db: Path) -> None:
    with readonly_connection(isolated_temp_db) as conn:
        assert conn.execute("SELECT 1;").fetchone()[0] == 1

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1;")


def test_open_readonly_connection_closes_explicitly(isolated_temp_db: Path) -> None:
    conn = open_readonly_connection(isolated_temp_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM items;").fetchone()[0] == 1
    finally:
        conn.close()

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1;")


def test_missing_required_tables_detected_on_temp_db(isolated_temp_db: Path) -> None:
    report = validate_database(isolated_temp_db)
    assert report.is_valid is False
    assert set(report.missing_tables) == set(REQUIRED_TABLES)
    assert report.integrity_ok is True


# ---------------------------------------------------------------------------
# Supplied ridewise.db verification tests (Requirements 1, 2, 4, 5, 6, 7, 8, 10)
# Strictly read-only — no write statements ever issued.
# ---------------------------------------------------------------------------


def test_real_db_connection_and_readonly_pragma() -> None:
    db_path = _require_real_db_path()
    with readonly_connection(db_path) as conn:
        query_only = conn.execute("PRAGMA query_only;").fetchone()[0]
        assert query_only == 1

        # Verify sqlite3.Row dict-style column access works.
        row = execute_readonly_query(
            conn,
            "SELECT customer_id, customer_tier FROM customers WHERE customer_id = ?;",
            ("CUST0001",),
        )
        assert len(row) == 1
        assert row[0]["customer_id"] == "CUST0001"


def test_real_db_all_five_tables_exist_and_schemas_inspectable() -> None:
    db_path = _require_real_db_path()
    with readonly_connection(db_path) as conn:
        tables = list_tables(conn)
        assert set(REQUIRED_TABLES).issubset(set(tables))

        all_ok, missing = validate_required_tables(conn)
        assert all_ok is True
        assert missing == []

        expected_pks = {
            "customers": "customer_id",
            "vehicles": "vehicle_id",
            "bookings": "booking_id",
            "payments": "payment_id",
            "damage_reports": "report_id",
        }
        for table_name, pk_col in expected_pks.items():
            schema = get_table_schema(conn, table_name)
            assert len(schema) == 10
            pk_cols = [col.name for col in schema if col.pk]
            assert pk_cols == [pk_col]


def test_real_db_expected_record_counts_and_integrity() -> None:
    db_path = _require_real_db_path()
    with readonly_connection(db_path) as conn:
        counts = get_all_table_counts(conn, REQUIRED_TABLES)
        assert counts == EXPECTED_TABLE_COUNTS
        assert sum(counts.values()) == EXPECTED_TOTAL_RECORDS == 5429

        integrity_ok, messages = run_integrity_check(conn)
        assert integrity_ok is True
        assert messages == ["ok"]


def test_real_db_full_validation_report() -> None:
    db_path = _require_real_db_path()
    report = validate_database(db_path)
    assert report.is_valid is True
    assert report.missing_tables == []
    assert report.table_counts == EXPECTED_TABLE_COUNTS
    assert report.total_records == 5429
    assert report.expected_counts_match is True
    assert report.count_mismatches == {}
    assert report.integrity_ok is True
    assert report.integrity_messages == ["ok"]

