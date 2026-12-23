"""Initial schema."""
import sqlite3

VERSION = 1
NAME = "initial_schema"

_TEMPLATE_COLUMNS = """
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    description  TEXT NOT NULL DEFAULT '',
    config_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_used_at TEXT
"""

SCHEMA = f"""
CREATE TABLE application_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE recent_files (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    path           TEXT NOT NULL UNIQUE,
    file_type      TEXT NOT NULL DEFAULT '',
    size_bytes     INTEGER NOT NULL DEFAULT 0,
    first_opened_at TEXT NOT NULL,
    last_opened_at TEXT NOT NULL,
    open_count     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX idx_recent_files_last_opened ON recent_files(last_opened_at DESC);

CREATE TABLE favorites (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,            -- 'file' | 'operation' | 'template'
    ref        TEXT NOT NULL,            -- path or identifier
    label      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(kind, ref)
);

CREATE TABLE processing_jobs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    operation         TEXT NOT NULL,
    status            TEXT NOT NULL,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    duration_ms       INTEGER,
    records_processed INTEGER NOT NULL DEFAULT 0,
    input_files       TEXT NOT NULL DEFAULT '[]',
    output_files      TEXT NOT NULL DEFAULT '[]',
    config_json       TEXT NOT NULL DEFAULT '{{}}',
    error             TEXT
);
CREATE INDEX idx_jobs_started   ON processing_jobs(started_at DESC);
CREATE INDEX idx_jobs_operation ON processing_jobs(operation);
CREATE INDEX idx_jobs_status    ON processing_jobs(status);

CREATE TABLE processing_history (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            INTEGER REFERENCES processing_jobs(id) ON DELETE SET NULL,
    operation         TEXT NOT NULL,
    status            TEXT NOT NULL,
    finished_at       TEXT NOT NULL,
    duration_ms       INTEGER NOT NULL DEFAULT 0,
    records_processed INTEGER NOT NULL DEFAULT 0,
    input_count       INTEGER NOT NULL DEFAULT 0,
    output_count      INTEGER NOT NULL DEFAULT 0,
    summary           TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_history_finished ON processing_history(finished_at DESC);

CREATE TABLE mapping_templates        ({_TEMPLATE_COLUMNS});
CREATE TABLE validation_templates     ({_TEMPLATE_COLUMNS});
CREATE TABLE reconciliation_templates ({_TEMPLATE_COLUMNS});
CREATE TABLE workflow_templates       ({_TEMPLATE_COLUMNS});

CREATE TABLE operation_templates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,          -- split, merge, filter, transform, ...
    name         TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    config_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_used_at TEXT,
    UNIQUE(kind, name)
);

CREATE TABLE master_data_registry (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    category     TEXT NOT NULL DEFAULT '',   -- employee, customer, vendor, item, ...
    source_path  TEXT NOT NULL,
    key_columns  TEXT NOT NULL DEFAULT '[]',
    row_count    INTEGER NOT NULL DEFAULT 0,
    imported_at  TEXT NOT NULL
);

CREATE TABLE audit_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp     TEXT NOT NULL,
    operation     TEXT NOT NULL,
    status        TEXT NOT NULL,
    input_files   TEXT NOT NULL DEFAULT '[]',
    output_files  TEXT NOT NULL DEFAULT '[]',
    duration_ms   INTEGER NOT NULL DEFAULT 0,
    records       INTEGER NOT NULL DEFAULT 0,
    error_details TEXT
);
CREATE INDEX idx_audit_timestamp ON audit_logs(timestamp DESC);
CREATE INDEX idx_audit_operation ON audit_logs(operation);
"""


def upgrade(conn: sqlite3.Connection) -> None:
    # executescript() would COMMIT implicitly and break the caller's transaction, so the
    # script is run statement by statement inside the caller's transaction.
    buffer = ""
    for line in SCHEMA.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            conn.execute(buffer)
            buffer = ""
    if buffer.strip():
        conn.execute(buffer)
