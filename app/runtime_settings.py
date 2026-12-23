"""Applies settings that change engine behaviour (Qt-free)."""
from __future__ import annotations

from core import excel_reader, limits


def apply_runtime_settings(settings) -> None:
    excel_reader.FAST_XLSX = bool(settings.get("fast_xlsx_reader"))
    try:
        limits.set_memory_limit_mb(int(settings.get("memory_limit_mb") or 0))
    except (TypeError, ValueError):
        limits.set_memory_limit_mb(0)
