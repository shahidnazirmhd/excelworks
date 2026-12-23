"""Automation: saved jobs (a batch or a workflow plus where its files come from), their schedule, the run history, and
the files a job has already processed (so 'only new files' works)."""
import sqlite3

VERSION = 3
NAME = "automation"

SCHEMA = """
CREATE TABLE automation_jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    kind          TEXT NOT NULL,
    spec_json     TEXT NOT NULL,
    schedule_json TEXT NOT NULL DEFAULT '{}',
    enabled       INTEGER NOT NULL DEFAULT 0,
    next_run_at   TEXT,
    last_run_at   TEXT,
    last_status   TEXT NOT NULL DEFAULT '',
    last_summary  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX idx_automation_jobs_next ON automation_jobs(enabled, next_run_at);

CREATE TABLE automation_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       INTEGER,
    job_name     TEXT NOT NULL,
    kind         TEXT NOT NULL,
    trigger      TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL,
    files_total  INTEGER NOT NULL DEFAULT 0,
    files_done   INTEGER NOT NULL DEFAULT 0,
    files_failed INTEGER NOT NULL DEFAULT 0,
    summary      TEXT NOT NULL DEFAULT '',
    report_path  TEXT NOT NULL DEFAULT '',
    error        TEXT
);
CREATE INDEX idx_automation_runs_started ON automation_runs(started_at DESC);
CREATE INDEX idx_automation_runs_job ON automation_runs(job_id);

CREATE TABLE automation_seen (
    job_id  INTEGER NOT NULL,
    path    TEXT NOT NULL,
    size    INTEGER NOT NULL,
    mtime   INTEGER NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (job_id, path)
);
"""


def upgrade(conn: sqlite3.Connection) -> None:
    buffer = ""
    for line in SCHEMA.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            conn.execute(buffer)
            buffer = ""
