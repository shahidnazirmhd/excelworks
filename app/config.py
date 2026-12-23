"""Application paths and runtime configuration.

All user data lives in the per-user application data directory:
  Windows : %APPDATA%\\ExcelWorks
  Linux   : $XDG_DATA_HOME/ExcelWorks or ~/.local/share/ExcelWorks (development only)
  macOS   : ~/Library/Application Support/ExcelWorks (development only)

Set the environment variable EXCELWORKS_HOME to override (used by the tests).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "ExcelWorks"
APP_VERSION = "1.0.0"
ORGANIZATION = "ExcelWorks"


def app_data_dir() -> Path:
    """Return (and create) the application data directory."""
    override = os.environ.get("EXCELWORKS_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        base = Path(root) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        root = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        base = Path(root) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def _subdir(name: str) -> Path:
    path = app_data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return app_data_dir() / "excelworks.db"


def logs_dir() -> Path:
    return _subdir("logs")


def backups_dir() -> Path:
    return _subdir("backups")


def temp_dir() -> Path:
    return _subdir("temp")


def default_output_dir() -> Path:
    """Default place for generated files (user can change it in Settings)."""
    docs = Path.home() / "Documents"
    base = docs if docs.exists() else Path.home()
    return base / APP_NAME / "Output"


def resource_path(*parts: str) -> Path:
    """Locate bundled resources both in development and inside a PyInstaller build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


def app_icon_path() -> Path | None:
    """The application icon (a PNG, which every Qt build can read), in source runs and PyInstaller builds."""
    for name in ("excelworks.png", "excelworks.ico"):
        path = resource_path("packaging", name)
        if path.exists():
            return path
    return None
