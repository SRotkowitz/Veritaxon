from pathlib import Path

import pytest
import sqlite3

from app.database import Database


def test_initialize_and_create_list_update(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    created = database.create_case("  Test Case  ", "  Synthetic case  ")

    assert created.name == "Test Case"
    assert created.description == "Synthetic case"
    assert database.get_case(created.id).id == created.id

    cases = database.list_cases()
    assert [case.id for case in cases] == [created.id]

    updated = database.update_case(created.id, "Updated Case", "Updated description")
    assert updated.name == "Updated Case"
    assert updated.description == "Updated description"


def test_create_case_requires_name(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    with pytest.raises(ValueError, match="Case name is required"):
        database.create_case("   ")


def test_missing_case_raises_lookup_error(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    with pytest.raises(LookupError):
        database.get_case(999)


def test_repeated_initialization_preserves_records(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    created = database.create_case("Persistent Case", "Synthetic")

    database.initialize()

    assert database.get_case(created.id).name == "Persistent Case"


def test_update_requires_nonempty_name(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    created = database.create_case("Existing Case", "Synthetic")

    with pytest.raises(ValueError, match="Case name is required"):
        database.update_case(created.id, "   ", "Updated")


def test_update_nonexistent_case(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    with pytest.raises(LookupError):
        database.update_case(999, "Missing", "Updated")


def test_data_persists_after_database_reopen(tmp_path: Path) -> None:
    database_path = tmp_path / "persistence.db"

    first_database = Database(database_path)
    first_database.initialize()
    created = first_database.create_case("Persistent Case", "Synthetic")

    reopened_database = Database(database_path)
    reopened_database.initialize()

    assert reopened_database.get_case(created.id).description == "Synthetic"


def test_custom_parent_directory_is_initialized(tmp_path: Path) -> None:
    custom_parent = tmp_path / "nested" / "case-data"
    database_path = custom_parent / "custom.db"

    database = Database(database_path)
    database.initialize()
    created = database.create_case("Custom Location", "Synthetic")

    assert database_path.is_file()
    assert database.get_case(created.id).name == "Custom Location"


def test_schema_migrates_from_version_one(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE schema_metadata (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL)")
        connection.execute("INSERT INTO schema_metadata (id, schema_version) VALUES (1, 1)")
        connection.execute("CREATE TABLE cases (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")

    database = Database(database_path)
    database.initialize()

    assert database.get_schema_version() == 6
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='workspace_findings'").fetchone()[0] == 1
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(extracted_text)").fetchall()
        }
        assert "requires_ocr" in columns


def test_unsupported_future_schema_version_is_rejected(tmp_path: Path) -> None:
    database_path = tmp_path / "future.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE schema_metadata (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL)")
        connection.execute("INSERT INTO schema_metadata (id, schema_version) VALUES (1, 99)")

    database = Database(database_path)

    with pytest.raises(RuntimeError, match="Unsupported database schema version"):
        database.initialize()
