"""Self test for a packaged build:  ExcelWorks.exe --smoke-test [report.json]

Runs inside the real application (frozen or not) and proves that the bundle contains everything it needs:
all libraries import, files can be written/read/queried, the database opens, every screen can be created,
and a real merge runs. Uses a throw-away data folder, so the user's own data is never touched.
Exit code 0 = all checks passed, 1 = something failed (details in the JSON report).
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

LIBRARIES = ("PySide6", "polars", "openpyxl", "xlsxwriter", "xlrd")
# not imported by application code today (or only an accelerator): reported, never fatal
OPTIONAL_LIBRARIES = ("python_calamine", "duckdb", "pandas")


def _version(mod) -> str:
    return str(getattr(mod, "__version__", getattr(mod, "VERSION", "?")))


def run(report_path: str | None = None) -> int:
    started = time.time()
    checks: list[dict] = []

    def check(name: str, fn):
        t0 = time.time()
        try:
            detail = fn()
            checks.append({"name": name, "ok": True, "detail": detail or "", "seconds": round(time.time() - t0, 2)})
        except Exception as exc:  # noqa: BLE001 - every failure must be reported, not raised
            checks.append({"name": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}",
                           "trace": traceback.format_exc(limit=6), "seconds": round(time.time() - t0, 2)})

    home = Path(tempfile.mkdtemp(prefix="excelworks_smoke_"))
    os.environ["EXCELWORKS_HOME"] = str(home / "data")
    work = home / "files"
    work.mkdir()

    def libs():
        out = {}
        for name in LIBRARIES:
            out[name] = _version(importlib.import_module(name))
        for name in OPTIONAL_LIBRARIES:
            try:
                out[name] = _version(importlib.import_module(name))
            except ImportError:
                out[name] = "not bundled (optional)"
        return out

    def files():
        import polars as pl
        from core import excel_reader as rd
        from core import excel_writer as wr
        a, b = work / "a.xlsx", work / "b.xlsx"
        wr.write_workbook({"Data": pl.DataFrame({"id": [1, 2, 3], "name": ["x", "y", "z"]})}, a, policy="overwrite")
        wr.write_workbook({"Data": pl.DataFrame({"id": [4, 5], "name": ["p", "q"]})}, b, policy="overwrite")
        csv = work / "c.csv"
        wr.write_table(pl.DataFrame({"id": [6], "name": ["w"]}), csv, policy="overwrite")
        assert rd.read_table(a, "Data").height == 3 and rd.read_table(csv).height == 1
        import xlrd  # noqa: F401
        return "xlsx + csv written and read"

    def merge():
        from core import merge_engine as me
        from core.job import JobContext
        res = me.run_merge(JobContext(), [str(work / "a.xlsx"), str(work / "b.xlsx")],
                           me.MergeOptions(output_dir=str(work / "out"), output_name="merged"))
        from core import excel_reader as rd
        n = rd.read_table(res.output_files[0]).height
        assert n == 5, f"merged rows {n}"
        return "merged 3 + 2 rows"

    state: dict = {}

    def database():
        from app.context import AppContext
        state["ctx"] = AppContext.create()
        return f"settings theme={state['ctx'].settings.get('theme')}"

    def screens():
        from PySide6.QtWidgets import QApplication
        from app.constants import all_items
        from ui.main_window import MainWindow
        from ui.theme import apply_theme
        app = QApplication.instance() or QApplication(sys.argv)
        apply_theme(app, "light", 100)
        win = MainWindow(state["ctx"])
        state["win"] = win
        ids = [item.id for _cat, item in all_items()]
        for vid in ids:
            win.navigate(vid)
            app.processEvents()
            assert win._current_id == vid, vid
        for theme in ("dark", "light"):
            apply_theme(app, theme, 100)
            app.processEvents()
        return f"{len(ids)} screens opened, both themes applied"

    def help_and_version():
        from app.config import APP_VERSION
        from app.help_content import HELP
        return f"version {APP_VERSION}, {len(HELP)} help topics, frozen={getattr(sys, 'frozen', False)}"

    check("libraries", libs)
    check("file engines", files)
    check("merge", merge)
    check("database", database)
    if state.get("ctx") is not None:
        check("screens", screens)
    check("help and version", help_and_version)

    win = state.get("win")
    if win is not None:
        try:
            win.close()
            win.deleteLater()
        except Exception:  # noqa: BLE001
            pass
    ok = all(c["ok"] for c in checks)
    report = {"ok": ok, "seconds": round(time.time() - started, 2), "python": sys.version.split()[0],
              "frozen": bool(getattr(sys, "frozen", False)), "checks": checks}
    if report_path:
        Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    shutil.rmtree(home, ignore_errors=True)
    return 0 if ok else 1
