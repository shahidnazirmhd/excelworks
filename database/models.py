"""Lightweight record types returned by the services (no ORM, no extra dependency)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field


def _loads(text: str | None, default):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


@dataclass
class RecentFile:
    path: str
    file_type: str
    size_bytes: int
    last_opened_at: str
    open_count: int

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "RecentFile":
        return cls(r["path"], r["file_type"], r["size_bytes"], r["last_opened_at"], r["open_count"])


@dataclass
class JobRecord:
    id: int
    operation: str
    status: str
    started_at: str
    finished_at: str | None
    duration_ms: int
    records_processed: int
    input_files: list[str] = field(default_factory=list)
    output_files: list[str] = field(default_factory=list)
    error: str | None = None

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "JobRecord":
        return cls(
            r["id"], r["operation"], r["status"], r["started_at"], r["finished_at"],
            r["duration_ms"] or 0, r["records_processed"] or 0,
            _loads(r["input_files"], []), _loads(r["output_files"], []), r["error"],
        )


@dataclass
class TemplateRecord:
    id: int
    kind: str
    name: str
    description: str
    config: dict
    updated_at: str
    last_used_at: str | None

    @classmethod
    def from_row(cls, kind: str, r: sqlite3.Row) -> "TemplateRecord":
        return cls(r["id"], kind, r["name"], r["description"], _loads(r["config_json"], {}),
                   r["updated_at"], r["last_used_at"])


@dataclass
class Favorite:
    kind: str
    ref: str
    label: str
    created_at: str
