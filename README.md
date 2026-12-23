# ExcelWorks

Offline enterprise Excel utility suite for Windows (PySide6, Polars, OpenPyXL, XlsxWriter, DuckDB, SQLite).
No internet, no paid services. Original files are never edited; every result goes to a new file.

**Status:** Version 1.0.0, all six phases complete (42 screens, automation, performance, accessibility, Windows packaging).

## What it does

| Area | Screens |
|---|---|
| Excel operations | Split, Merge, Combine Sheets, Append, Remove Duplicates, Find and Replace, Filter and Extract, Sort |
| Transform | Column and Row operations, Data Cleaning, Type Conversion, Text and Date transforms, Formulas, Lookup and Join, Pivot/Unpivot, Group and Aggregate |
| Enterprise | Compare, Reconciliation, Column Mapping, Data Validation, Master Data, Standardization, Import and Export |
| Automation | Batch Files, Template Management, Audit Reports, Workflow Builder, Saved Workflows, Batch Jobs, Scheduled Tasks |
| General | Dashboard, Recent Files and Projects, History, Favorites, Settings, Logs, Database tools, Help, About |

Every operation follows Select, Configure, Preview, Execute, Review, Export, with progress, cancel, and clear error messages.

## Run (Windows PowerShell)

```powershell
cd excelworks
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python main.py
```

## Test

```powershell
python -m pytest -q
```

The suite (about 860 tests, about a minute) includes an end-to-end test that opens every screen with generated sample files and a packaging test that imports every module and checks `requirements.txt`.
On a headless machine set `QT_QPA_PLATFORM=offscreen`.

## Sample data (development only)

```powershell
python tools\make_samples.py .\sample_data
```

Creates deterministic sales, customer, branch and messy-header workbooks to try every screen. Production code never uses sample data.

## Build a Windows release

```powershell
pip install -r requirements-dev.txt
.\packaging\build.ps1
```

Runs the preflight, tests, icon, version info and user guide generation, PyInstaller (one-folder, windowed), a smoke test of the built `ExcelWorks.exe`, a portable zip, and the installer if Inno Setup 6 is installed. Results are in `dist\`.
Check a build by hand with `ExcelWorks.exe --smoke-test report.json` (exit code 0 = healthy).
Before handing a build to anyone, follow `docs/RELEASE_CHECKLIST.md`.

## User guide

`docs/USER_GUIDE.md` is generated from the in-app Help (press F1 in the app). Regenerate after editing help text:

```powershell
python tools\build_user_guide.py
```

## Data locations

`%APPDATA%\ExcelWorks\` holds `excelworks.db`, `logs\`, `backups\`, `temp\`.
Set the `EXCELWORKS_HOME` environment variable to relocate it.
Set `EXCELWORKS_MEMORY_LIMIT_MB` to cap memory use (also in Settings).

## Layout

```
app/        constants, config, help content, context        core/      Qt-free engines
database/   SQLite schema and migrations                    services/  settings, history, templates, automation
workers/    background jobs and scheduler                    ui/        main window, views, components, theme
tools/      samples, user guide, icon, version info, release check            tests/     pytest suite
docs/       USER_GUIDE.md, RELEASE_CHECKLIST.md        packaging/  spec, build.ps1, installer.iss, icon
```

See `ARCHITECTURE.md` for the design and `PROJECT_STATUS.md` for the full progress log.
