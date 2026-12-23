"""SQLite connection, migration, backup and restore management.

Design notes
* A new connection is opened per operation. SQLite connections are cheap and this makes the
  manager safe to use from the UI thread and from worker threads without sharing objects.
* WAL mode + a busy timeout let readers and one writer coexist.
* `transaction()` is the only way to write: commit on success, rollback on any exception.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

from database.migrations import LATEST_VERSION, MIGRATIONS

log = logging.getLogger(__name__)


class DatabaseError(Exception):
    """Raised for any database problem with a user-presentable message."""


def utc_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DatabaseManager:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ connections
    def connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            return conn
        except sqlite3.Error as exc:
            raise DatabaseError(f"Cannot open the application database: {exc}") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            self._rollback(conn)
            raise DatabaseError(f"Database operation failed: {exc}") from exc
        except BaseException:
            self._rollback(conn)
            raise
        finally:
            conn.close()

    @staticmethod
    def _rollback(conn: sqlite3.Connection) -> None:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ convenience API
    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run one write statement in a transaction; returns lastrowid."""
        with self.transaction() as conn:
            return conn.execute(sql, params).lastrowid

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        conn = self.connect()
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Query failed: {exc}") from exc
        finally:
            conn.close()

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = self.query_one(sql, params)
        return default if row is None or row[0] is None else row[0]

    # ------------------------------------------------------------------ migrations
    def current_version(self) -> int:
        conn = self.connect()
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not exists:
                return 0
            row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            return int(row[0] or 0)
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create the database on first launch and apply any pending migrations."""
        conn = self.connect()
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            pending = sorted((m for m in MIGRATIONS if m.VERSION not in applied), key=lambda m: m.VERSION)
            if pending and applied:
                # Safety copy before changing an existing database.
                self._safety_copy()
            for migration in pending:
                log.info("Applying migration %s (%s)", migration.VERSION, migration.NAME)
                try:
                    conn.execute("BEGIN")
                    migration.upgrade(conn)
                    conn.execute(
                        "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                        (migration.VERSION, migration.NAME, utc_now()),
                    )
                    conn.execute("COMMIT")
                except Exception as exc:  # noqa: BLE001
                    self._rollback(conn)
                    raise DatabaseError(f"Migration {migration.VERSION} failed: {exc}") from exc
        finally:
            conn.close()

    def _safety_copy(self) -> None:
        try:
            target = self.path.with_suffix(f".pre-migration-{datetime.now():%Y%m%d%H%M%S}.bak")
            self.backup(target)
        except Exception:  # noqa: BLE001
            log.warning("Could not create pre-migration backup", exc_info=True)

    # ------------------------------------------------------------------ maintenance
    def backup(self, destination: Path | str) -> Path:
        """Consistent online backup using the SQLite backup API."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() == self.path.resolve():
            raise DatabaseError("The backup destination must differ from the live database.")
        src = self.connect()
        try:
            dst = sqlite3.connect(destination)
            try:
                src.backup(dst)
            finally:
                dst.close()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Backup failed: {exc}") from exc
        finally:
            src.close()
        return destination

    @staticmethod
    def validate_backup(path: Path | str) -> None:
        path = Path(path)
        if not path.is_file():
            raise DatabaseError("The selected backup file does not exist.")
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise DatabaseError("The backup file failed the integrity check.")
                has = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                ).fetchone()
                if not has:
                    raise DatabaseError("The selected file is not an ExcelWorks database.")
                version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] or 0
                if version > LATEST_VERSION:
                    raise DatabaseError(
                        "This backup was created by a newer version of ExcelWorks and cannot be restored."
                    )
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise DatabaseError(f"The selected file is not a valid database: {exc}") from exc

    def restore(self, backup_file: Path | str) -> None:
        """Replace the live database with a validated backup, then migrate it forward."""
        backup_file = Path(backup_file)
        self.validate_backup(backup_file)
        # Keep what we had, just in case.
        if self.path.exists():
            self.backup(self.path.with_suffix(f".before-restore-{datetime.now():%Y%m%d%H%M%S}.bak"))
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        shutil.copyfile(backup_file, self.path)
        self.initialize()

    def vacuum(self) -> None:
        conn = self.connect()
        try:
            conn.execute("VACUUM")
        except sqlite3.Error as exc:
            raise DatabaseError(f"Vacuum failed: {exc}") from exc
        finally:
            conn.close()

    def integrity_check(self) -> bool:
        row = self.query_one("PRAGMA integrity_check")
        return bool(row and row[0] == "ok")

    def table_counts(self) -> dict[str, int]:
        names = [
            r[0] for r in self.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {n: int(self.scalar(f'SELECT COUNT(*) FROM "{n}"', default=0)) for n in names}

    def file_size(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0
