"""Application logging.

Technical errors are logged with tracebacks, but spreadsheet *contents* must never be passed
to the logger - log file names, sheet names, counts and exception types only.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config import logs_dir

LOG_FILE_NAME = "excelworks.log"
_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def log_file_path() -> Path:
    return logs_dir() / LOG_FILE_NAME


def setup_logging(level: str = "INFO") -> Path:
    """Configure the root logger (idempotent). Returns the log file path."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    path = log_file_path()
    if not any(getattr(h, "_excelworks", False) for h in root.handlers):
        file_handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(_FORMAT))
        file_handler._excelworks = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
        if sys.stderr is not None:
            console = logging.StreamHandler(sys.stderr)
            console.setFormatter(logging.Formatter(_FORMAT))
            console._excelworks = True  # type: ignore[attr-defined]
            root.addHandler(console)
    return path


def set_level(level: str) -> None:
    logging.getLogger().setLevel(getattr(logging, level.upper(), logging.INFO))


def install_excepthook() -> None:
    """Log uncaught exceptions instead of letting the app die silently."""
    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("uncaught").critical("Uncaught exception", exc_info=(exc_type, exc, tb))
    sys.excepthook = hook


def read_log_tail(max_lines: int = 500) -> str:
    path = log_file_path()
    if not path.exists():
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        return "".join(lines[-max_lines:])
    except OSError as exc:
        return f"Could not read the log file: {exc}"
