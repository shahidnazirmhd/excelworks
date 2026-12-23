"""Typed key/value settings stored in SQLite (values are JSON)."""
from __future__ import annotations

import json
from typing import Any

from app.config import default_output_dir
from database.db_manager import DatabaseManager, utc_now

DEFAULTS: dict[str, Any] = {
    "theme": "light",                      # light | dark
    "output_dir": "",                      # empty -> default_output_dir()
    "confirm_overwrite": True,
    "open_output_folder_after_run": False,
    "log_level": "INFO",
    "recent_files_limit": 30,
    "sidebar_collapsed": False,
    "window_geometry": "",                 # base64 string saved by the main window
    "csv_encoding": "utf-8",
    "text_scale": 100,                     # 90 | 100 | 115 | 130 (percent)
    "fast_xlsx_reader": True,              # use the faster .xlsx reader when available
    "memory_limit_mb": 0,                  # 0 = automatic
}


class SettingsService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.query_one("SELECT value FROM application_settings WHERE key=?", (key,))
        if row is not None:
            try:
                return json.loads(row["value"])
            except ValueError:
                pass
        return DEFAULTS.get(key) if default is None else default

    def set(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT INTO application_settings(key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value), utc_now()),
        )

    def all(self) -> dict[str, Any]:
        result = dict(DEFAULTS)
        for row in self.db.query("SELECT key, value FROM application_settings"):
            try:
                result[row["key"]] = json.loads(row["value"])
            except ValueError:
                continue
        return result

    def output_dir(self) -> str:
        configured = self.get("output_dir")
        return configured or str(default_output_dir())
