# ExcelWorks release checklist

Work top to bottom on a clean Windows 10/11 machine (or VM) for the final two sections.
Everything is offline: nothing in the build or the app contacts the internet.

## 1. Prepare
- [ ] `APP_VERSION` in `app/config.py` is the number you want to ship (MAJOR.MINOR.PATCH).
- [ ] `PROJECT_STATUS.md` lists no unfinished work you promised for this release.
- [ ] Fresh venv: `py -3.12 -m venv .venv`, `.venv\Scripts\Activate.ps1`, `pip install -r requirements-dev.txt`.
- [ ] `python tools\release_check.py` prints "Release preflight passed."

## 2. Build
- [ ] `.\packaging\build.ps1` finishes with "Done" (it runs tests, icon, version info, user guide, PyInstaller, the smoke test of the built exe, the portable zip, then the installer if Inno Setup 6 is installed).
- [ ] `dist\smoke-report.json` shows `"ok": true` and `"frozen": true`.
- [ ] `dist\ExcelWorks-<version>-portable.zip` and `dist\ExcelWorks-Setup-<version>.exe` exist.
- [ ] Right-click `dist\ExcelWorks\ExcelWorks.exe` > Properties > Details shows the right name, version and company, and the icon appears.

## 3. Test the installer (clean machine, no Python installed)
- [ ] Install for the current user without admin rights; Start menu entry (and desktop icon if ticked) appear.
- [ ] The app starts in under 10 seconds and shows the Dashboard.
- [ ] Settings: switch theme and text size (100% and 130%), restart, they are remembered.
- [ ] Help (F1) opens; the Quick start text matches what the app does.
- [ ] Generate samples on a dev machine (`python tools\make_samples.py`) and copy them over, then try one task from each group: Merge, Split by value, Compare, Data Cleaning, Remove Duplicates, Batch Files, a saved Workflow, a Scheduled Task with "Run now".
- [ ] Open a file that is open in Excel, a password-protected file and a corrupted file: each gives a clear message, no crash.
- [ ] Output never overwrites an existing file without asking; the original file is unchanged afterwards (compare modified time).
- [ ] Check `%APPDATA%\ExcelWorks\logs`: no spreadsheet contents in the log.
- [ ] Disconnect from the network and repeat one task: it still works.

## 4. Uninstall and upgrade
- [ ] Uninstall removes the program folder and shortcuts; the prompt about settings and history works both ways (Yes deletes `%APPDATA%\ExcelWorks`, No keeps it).
- [ ] Install the next version over the old one: settings, history, templates and saved workflows are still there.

## 5. Publish
- [ ] Note the SHA-256 of both files (`Get-FileHash dist\*.zip, dist\*.exe`).
- [ ] Tag the source (`git tag v<version>`) and keep `dist\smoke-report.json` with the release notes.
- [ ] Windows SmartScreen may warn on an unsigned installer. Code signing needs a paid certificate, so it is optional and outside this build.
