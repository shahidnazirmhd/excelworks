"""Resource limits: how much memory a task may need, so that a huge file produces a clear message instead of a crash.

Estimates are deliberately simple and measured on real files (see PROJECT_STATUS.md, Phase 5):
* XLSX is read as XML; the final table needs about the size of the uncompressed sheet XML, the fast reader about 3.5x
  that while it works (the streaming reader needs little).
* CSV/TSV/TXT need about 3x the file size.
`EXCELWORKS_MEMORY_LIMIT_MB` overrides the detected available memory (useful on shared machines and in tests).
"""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

MB = 1024 * 1024
SAFE_FRACTION = 0.8                  # never plan to use more than this share of the free memory
FAST_FACTOR = 3.5
TABLE_FACTOR_XLSX = 1.0
TABLE_FACTOR_TEXT = 3.0
OVERRIDE_ENV = "EXCELWORKS_MEMORY_LIMIT_MB"


_user_limit_mb = 0                   # Settings > Performance; 0 = detect automatically


def set_memory_limit_mb(mb: int) -> None:
    """Use at most `mb` megabytes for loading a file (0 = automatic)."""
    global _user_limit_mb
    _user_limit_mb = max(0, int(mb or 0))


def detected_memory() -> int | None:
    """Free memory as reported by the operating system, ignoring every override."""
    saved, env = _user_limit_mb, os.environ.pop(OVERRIDE_ENV, None)
    try:
        set_memory_limit_mb(0)
        return available_memory()
    finally:
        set_memory_limit_mb(saved)
        if env is not None:
            os.environ[OVERRIDE_ENV] = env


def available_memory() -> int | None:
    """Memory a file load may use in bytes (the user's limit, else what is free), or None when unknown."""
    if _user_limit_mb:
        return _user_limit_mb * MB
    env = os.environ.get(OVERRIDE_ENV, "").strip()
    if env:
        try:
            return int(float(env) * MB)
        except ValueError:
            pass
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ave", ctypes.c_ulonglong)]

            st = _Status()
            st.length = ctypes.sizeof(_Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):       # type: ignore[attr-defined]
                return int(st.avail)
            return None
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES"))
    except (OSError, ValueError, AttributeError):
        return None


def sheet_xml_bytes(path: Path) -> int:
    """Uncompressed size of all worksheet XML parts of a workbook (0 when it cannot be read)."""
    try:
        with zipfile.ZipFile(path) as z:
            return sum(i.file_size for i in z.infolist() if i.filename.startswith("xl/worksheets/"))
    except (OSError, zipfile.BadZipFile):
        return 0


def table_bytes(path: Path, kind: str) -> int:
    """Estimated memory for holding the whole table of `path` (what read_table needs at the end)."""
    if kind in ("xlsx", "xlsm"):
        return int(sheet_xml_bytes(path) * TABLE_FACTOR_XLSX)
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    return int(size * (TABLE_FACTOR_XLSX * 4 if kind == "xls" else TABLE_FACTOR_TEXT))


def fast_reader_bytes(path: Path) -> int:
    return int(sheet_xml_bytes(path) * FAST_FACTOR)


def fits(needed: int, fraction: float = SAFE_FRACTION) -> bool:
    free = available_memory()
    return free is None or needed <= free * fraction


def describe(nbytes: int) -> str:
    return f"{nbytes / 1024 ** 3:.1f} GB" if nbytes >= 1024 ** 3 else f"{max(1, round(nbytes / MB))} MB"
