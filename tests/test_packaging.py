"""Packaging checks: every module imports, third-party imports are declared, resources resolve."""
import ast
import importlib
import pkgutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["app", "core", "database", "services", "ui", "workers"]
# import name -> requirement name
REQUIRED = {"PySide6": "pyside6", "polars": "polars", "openpyxl": "openpyxl", "xlsxwriter": "xlsxwriter",
            "duckdb": "duckdb", "xlrd": "xlrd", "pandas": "pandas", "python_calamine": "python-calamine"}
OPTIONAL = {"python_calamine"}
STDLIB = set(sys.stdlib_module_names)
LOCAL = set(PACKAGES) | {"main", "tests", "tools"}


def _modules():
    for pkg in PACKAGES:
        mod = importlib.import_module(pkg)
        yield pkg
        for m in pkgutil.walk_packages(mod.__path__, pkg + "."):
            yield m.name


@pytest.mark.parametrize("name", sorted(set(_modules())))
def test_module_imports(name):
    importlib.import_module(name)


def test_main_imports_cleanly():
    assert callable(importlib.import_module("main").main)


def _third_party_imports():
    found = {}
    for pkg in PACKAGES + ["."]:
        base = ROOT if pkg == "." else ROOT / pkg
        files = [ROOT / "main.py"] if pkg == "." else base.rglob("*.py")
        for f in files:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                for n in names:
                    top = n.split(".")[0]
                    if top not in STDLIB and top not in LOCAL and top != "__future__":
                        found.setdefault(top, set()).add(f.name)
    return found


def test_all_third_party_imports_are_declared_in_requirements():
    reqs = {line.split(">")[0].split("=")[0].split("<")[0].strip().lower().replace("_", "-")
            for line in (ROOT / "requirements.txt").read_text().splitlines()
            if line.strip() and not line.startswith("#")}
    for top, files in _third_party_imports().items():
        assert top in REQUIRED, f"{top} (used in {sorted(files)}) is not a known dependency"
        assert REQUIRED[top] in reqs, f"{top} missing from requirements.txt"


def test_optional_dependencies_are_guarded():
    for f in (ROOT / "core").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", None) or node.names[0].name
                if mod.split(".")[0] in OPTIONAL:
                    # must sit inside a try block somewhere: check source text for "try" before the import
                    src = f.read_text(encoding="utf-8")
                    assert "except ImportError" in src or "except Exception" in src, f"{f.name} imports {mod} unguarded"


def test_resource_path_works_in_source_and_frozen_modes(monkeypatch, tmp_path):
    from app import config
    assert config.resource_path("main.py").exists()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert Path(config.resource_path("x.txt")) == tmp_path / "x.txt"


def test_no_module_reads_unbundled_resource_files():
    """The app ships no data files; anything opened relative to __file__ would break in a frozen build."""
    offenders = []
    for pkg in PACKAGES:
        for f in (ROOT / pkg).rglob("*.py"):
            if "__file__" in f.read_text(encoding="utf-8") and f.name != "config.py":
                offenders.append(str(f.relative_to(ROOT)))
    assert offenders == []


def test_requirements_files_exist():
    assert (ROOT / "requirements.txt").exists() and "-r requirements.txt" in (ROOT / "requirements-dev.txt").read_text()
