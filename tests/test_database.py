import sqlite3

import pytest

from database.db_manager import DatabaseError, DatabaseManager
from database.migrations import LATEST_VERSION


def test_initialize_creates_all_tables(tmp_path):
    db = DatabaseManager(tmp_path / "a.db")
    db.initialize()
    assert db.current_version() == LATEST_VERSION
    tables = set(db.table_counts())
    expected = {"application_settings", "recent_files", "processing_history", "processing_jobs",
                "mapping_templates", "validation_templates", "reconciliation_templates",
                "workflow_templates", "master_data_registry", "audit_logs", "favorites",
                "operation_templates", "schema_migrations"}
    assert expected <= tables


def test_initialize_is_idempotent(tmp_path):
    db = DatabaseManager(tmp_path / "a.db")
    db.initialize()
    db.initialize()
    assert db.scalar("SELECT COUNT(*) FROM schema_migrations") == LATEST_VERSION


def test_transaction_rolls_back_on_error(tmp_path):
    db = DatabaseManager(tmp_path / "a.db")
    db.initialize()
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO application_settings VALUES ('k','1','now')")
            raise RuntimeError("boom")
    assert db.scalar("SELECT COUNT(*) FROM application_settings") == 0


def test_backup_and_restore_roundtrip(tmp_path):
    db = DatabaseManager(tmp_path / "live.db")
    db.initialize()
    db.execute("INSERT INTO application_settings VALUES ('theme','\"dark\"','now')")
    backup = db.backup(tmp_path / "backups" / "b.db")
    db.execute("DELETE FROM application_settings")
    assert db.scalar("SELECT COUNT(*) FROM application_settings") == 0
    db.restore(backup)
    assert db.scalar("SELECT value FROM application_settings WHERE key='theme'") == '"dark"'
    assert db.integrity_check()


def test_restore_rejects_foreign_database(tmp_path):
    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(foreign)
    conn.execute("CREATE TABLE x(a)")
    conn.commit()
    conn.close()
    db = DatabaseManager(tmp_path / "live.db")
    db.initialize()
    with pytest.raises(DatabaseError):
        db.restore(foreign)


def test_restore_rejects_garbage_file(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("this is not a database")
    db = DatabaseManager(tmp_path / "live.db")
    db.initialize()
    with pytest.raises(DatabaseError):
        db.restore(bad)


def test_backup_to_live_path_refused(tmp_path):
    db = DatabaseManager(tmp_path / "live.db")
    db.initialize()
    with pytest.raises(DatabaseError):
        db.backup(tmp_path / "live.db")
