# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for ExcelWorks (one-folder, windowed).  Build with:  pyinstaller packaging/excelworks.spec
# (or run packaging\build.ps1, which does everything including the smoke test and installer).
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent          # SPECPATH is the folder holding this spec file
ICON = str(ROOT / "packaging" / "excelworks.ico")
VERSION = str(ROOT / "packaging" / "version_info.txt")


def optional(name):
    """Submodules of a package that may legitimately be absent (declared optional in requirements)."""
    try:
        return collect_submodules(name)
    except Exception:
        return []


# Application packages are imported lazily by the view registry and the workers, so list them explicitly.
hidden = []
for pkg in ("app", "core", "database", "services", "ui", "workers"):
    hidden += collect_submodules(pkg)
for lib in ("polars", "openpyxl", "xlsxwriter", "xlrd", "python_calamine"):
    hidden += optional(lib)

# Things the app never uses; leaving them out keeps the download small.
# pandas, numpy and duckdb are in requirements.txt but no application code imports them, so they stay out of the build
# (if a future feature imports one, remove it from this list and extend app/smoke.py).
excludes = ["pandas", "numpy", "duckdb", "sklearn", "numba", "hypothesis", "tkinter", "matplotlib", "IPython", "jupyter", "notebook", "pytest", "scipy", "PyQt5", "PyQt6",
            "PySide2", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml",
            "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts"]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "docs" / "USER_GUIDE.md"), "docs"),
           (str(ROOT / "packaging" / "excelworks.png"), "packaging"),     # window / taskbar icon at runtime
           (str(ROOT / "packaging" / "excelworks.ico"), "packaging")],
    hiddenimports=sorted(set(hidden)),
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ExcelWorks",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                 # UPX triggers antivirus false positives; size is not worth it
    console=False,             # windowed; smoke test reports through a JSON file, not the console
    icon=ICON,
    version=VERSION,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ExcelWorks")
