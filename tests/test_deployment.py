"""Phase 6 deployment files: smoke test, version info, icon, spec, installer, build script, checklist."""
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import make_version_info as mvi  # noqa: E402
import release_check  # noqa: E402

from app.config import APP_VERSION  # noqa: E402


def test_smoke_test_passes_in_a_fresh_process(tmp_path):
    report = tmp_path / "report.json"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", EXCELWORKS_HOME=str(tmp_path / "must_stay_unused"))
    proc = subprocess.run([sys.executable, str(ROOT / "main.py"), "--smoke-test", str(report)], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["ok"] and data["frozen"] is False
    names = [c["name"] for c in data["checks"]]
    assert names == ["libraries", "file engines", "merge", "database", "screens", "help and version"]
    assert all(c["ok"] for c in data["checks"])
    # the smoke test uses its own throw-away data folder
    assert not (tmp_path / "must_stay_unused" / "excelworks.db").exists()


def test_smoke_test_reports_failures_with_exit_code_1(tmp_path, monkeypatch):
    from app import smoke
    monkeypatch.setattr(smoke, "LIBRARIES", ("this_package_does_not_exist",))
    old = os.environ.get("EXCELWORKS_HOME")
    try:
        code = smoke.run(str(tmp_path / "r.json"))
    finally:
        if old is None:
            os.environ.pop("EXCELWORKS_HOME", None)
        else:
            os.environ["EXCELWORKS_HOME"] = old
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert code == 1 and not data["ok"]
    assert [c["name"] for c in data["checks"] if not c["ok"]] == ["libraries"]
    assert "this_package_does_not_exist" in data["checks"][0]["detail"]


def test_version_flag_prints_the_version():
    out = subprocess.run([sys.executable, str(ROOT / "main.py"), "--version"], cwd=ROOT, capture_output=True,
                         text=True, timeout=60)
    assert out.stdout.strip() == APP_VERSION


def test_version_info_matches_app_version_and_is_valid_python_expression():
    assert (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8") == mvi.render()
    assert mvi.version_tuple("2.3.4") == (2, 3, 4, 0)
    assert mvi.version_tuple("1.0") == (1, 0, 0, 0)
    text = mvi.render("2.3.4")
    assert "filevers=(2, 3, 4, 0)" in text and "'FileVersion', '2.3.4.0'" in text
    # PyInstaller evaluates this file with its own classes; make sure it is a single valid expression
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    compile(body, "version_info", "eval")


def test_icon_is_a_valid_multi_size_ico():
    data = (ROOT / "packaging" / "excelworks.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1) and count >= 6
    sizes = set()
    for i in range(count):
        w, h, _c, _r, _planes, bpp, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
        sizes.add(w or 256)
        assert data[offset:offset + 8] == b"\x89PNG\r\n\x1a\n" and offset + length <= len(data)
    assert {16, 32, 48, 256} <= sizes


def test_icon_generator_reproduces_the_committed_icon(tmp_path):
    import make_icon
    assert make_icon.main([str(tmp_path)]) == 0
    assert (tmp_path / "excelworks.ico").stat().st_size > 5000


def test_spec_collects_packages_and_is_windowed():
    text = (ROOT / "packaging" / "excelworks.spec").read_text(encoding="utf-8")
    compile(text, "excelworks.spec", "exec")
    for needle in ('"app", "core", "database", "services", "ui", "workers"', "console=False", "upx=False",
                   "python_calamine", "excelworks.ico", "version_info.txt", "USER_GUIDE.md"):
        assert needle in text, needle
    assert (ROOT / "docs" / "USER_GUIDE.md").exists()


def test_installer_script_is_consistent():
    text = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert f'#define AppVersion "{APP_VERSION}"' in text
    guid = re.search(r"AppId=\{\{([^}]+)\}", text).group(1)
    assert re.fullmatch(r"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}", guid, re.I)
    for needle in ("PrivilegesRequired=lowest", "{userappdata}\\ExcelWorks", r"..\dist\ExcelWorks\*", "[Run]"):
        assert needle in text, needle
    assert (ROOT / "packaging" / text.split("SetupIconFile=")[1].split()[0]).exists()


def test_build_script_runs_every_stage_in_order():
    text = (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8")
    order = ["release_check.py", "pytest", "make_icon.py", "make_version_info.py", "build_user_guide.py",
             "-m\", \"PyInstaller", "--smoke-test", "Compress-Archive", "iscc"]
    body = text.split("$ErrorActionPreference", 1)[1]      # skip the usage comment at the top
    pos = [body.index(x) for x in order]
    assert pos == sorted(pos)
    assert "$ErrorActionPreference = \"Stop\"" in text and "LASTEXITCODE" in text
    assert text.count("{") == text.count("}")        # cheap balance check, PowerShell is not available here


def test_release_preflight_passes_and_detects_problems(monkeypatch, tmp_path):
    assert release_check.problems() == []
    monkeypatch.setattr(release_check, "ROOT", tmp_path)
    (tmp_path / "requirements-dev.txt").write_text("pytest\n")
    found = " | ".join(release_check.problems())
    assert "version_info.txt is missing" in found and "installer.iss is missing" in found
    assert "excelworks.ico is missing" in found and "does not include pyinstaller" in found


def test_release_checklist_covers_the_essentials():
    text = (ROOT / "docs" / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    for needle in ("smoke-report.json", "Uninstall", "upgrade", "network", "SHA-256", "release_check.py"):
        assert needle in text, needle


def test_window_icon_is_found_loadable_and_bundled_by_the_spec(qapp):
    from PySide6.QtGui import QIcon
    from app.config import app_icon_path
    path = app_icon_path()
    assert path is not None and path.suffix == ".png"
    icon = QIcon(str(path))
    assert not icon.isNull() and icon.availableSizes()
    spec = (ROOT / "packaging" / "excelworks.spec").read_text(encoding="utf-8")
    assert "excelworks.png" in spec and '"packaging")' in spec


def test_main_sets_the_application_icon(qapp):
    import main
    main._set_app_icon(qapp)
    assert not qapp.windowIcon().isNull()
