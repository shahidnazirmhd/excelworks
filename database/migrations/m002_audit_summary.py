"""Audit log keeps the job id and the run's summary text (what a check found), so reports survive 'Clear history'."""
import sqlite3

VERSION = 2
NAME = "audit_summary"


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE audit_logs ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE audit_logs ADD COLUMN job_id INTEGER")
