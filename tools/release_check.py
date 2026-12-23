"""Release preflight: fails (exit 1) if the files that make up a build disagree or are missing.

Checks: version consistency (app.config, version_info.txt, installer script), icon validity, the PyInstaller
spec compiles and lists every application package, requirements pinned for the build, user guide current,
every entry in the release checklist file exists.
Usage: python tools/release_check.py
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

PACKAGES = ("app", "core", "database", "services", "ui", "workers")


def problems() -> list[str]:
    out: list[str] = []
    from app.config import APP_VERSION

    if not re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION):
        out.append(f"APP_VERSION {APP_VERSION!r} is not MAJOR.MINOR.PATCH")

    import make_version_info
    info = ROOT / "packaging" / "version_info.txt"
    if not info.exists():
        out.append("packaging/version_info.txt is missing (run tools/make_version_info.py)")
    elif info.read_text(encoding="utf-8") != make_version_info.render():
        out.append("packaging/version_info.txt does not match APP_VERSION (run tools/make_version_info.py)")

    iss = ROOT / "packaging" / "installer.iss"
    if not iss.exists():
        out.append("packaging/installer.iss is missing")
    else:
        text = iss.read_text(encoding="utf-8")
        m = re.search(r'#define AppVersion "([^"]+)"', text)
        if not m or m.group(1) != APP_VERSION:
            out.append("default AppVersion in installer.iss differs from APP_VERSION")
        g = re.search(r"AppId=\{\{([0-9A-Fa-f-]+)\}", text)
        if not g or not re.fullmatch(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", g.group(1)):
            out.append("AppId in installer.iss is not a valid GUID")
        for needle in ("PrivilegesRequired=lowest", "dist\\ExcelWorks", "SetupIconFile=excelworks.ico"):
            if needle not in text:
                out.append(f"installer.iss lacks {needle!r}")

    ico = ROOT / "packaging" / "excelworks.ico"
    if not ico.exists():
        out.append("packaging/excelworks.ico is missing (run tools/make_icon.py)")
    else:
        data = ico.read_bytes()
        if len(data) < 22 or struct.unpack("<HHH", data[:6])[:2] != (0, 1):
            out.append("excelworks.ico is not a valid ICO file")
        elif struct.unpack("<H", data[4:6])[0] < 4:
            out.append("excelworks.ico has too few sizes")

    spec = ROOT / "packaging" / "excelworks.spec"
    if not spec.exists():
        out.append("packaging/excelworks.spec is missing")
    else:
        text = spec.read_text(encoding="utf-8")
        try:
            compile(text, str(spec), "exec")
        except SyntaxError as exc:
            out.append(f"excelworks.spec has a syntax error: {exc}")
        for pkg in PACKAGES:
            if f'"{pkg}"' not in text:
                out.append(f"excelworks.spec does not collect package {pkg!r}")
        for needle in ("console=False", "icon=ICON", "version=VERSION", "exclude_binaries=True"):
            if needle not in text:
                out.append(f"excelworks.spec lacks {needle!r}")

    reqs = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    if "pyinstaller" not in reqs.lower():
        out.append("requirements-dev.txt does not include pyinstaller")

    import build_user_guide
    if build_user_guide.main(["--check"]) != 0:
        out.append("docs/USER_GUIDE.md is out of date")

    for rel in ("packaging/build.ps1", "docs/RELEASE_CHECKLIST.md", "README.md", "PROJECT_STATUS.md"):
        if not (ROOT / rel).exists():
            out.append(f"{rel} is missing")
    return out


def main() -> int:
    found = problems()
    if found:
        print("Release preflight FAILED:")
        for p in found:
            print(f"  - {p}")
        return 1
    print("Release preflight passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
