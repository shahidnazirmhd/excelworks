# ExcelWorks – Architecture & Plan

## 1. Technical architecture

Four strictly separated layers. Dependencies only point downward.

```
 ui/         PySide6 widgets, models, theming        (knows nothing about openpyxl/polars)
   |
 workers/    QRunnable wrappers: progress, cancel, error capture
   |
 services/   history, templates, settings, logging   (talk to SQLite)
 core/       Excel/CSV I/O + all data engines        (pure Python, NO Qt imports, unit-testable)
   |
 database/   sqlite3 manager, migrations             (metadata only, never spreadsheet data)
 app/        config, constants (paths, navigation registry, versions)
```

Key rules

* `core/` never imports PySide6. Every engine is a plain function/class that takes a
  `JobContext` (progress callback + cancel flag) so it can be tested with pytest and
  reused by the workflow engine and batch jobs.
* The UI never does heavy work. A view builds a config object, hands a callable to
  `ProcessingWorker`, and reacts to signals (`progress`, `finished`, `failed`, `cancelled`).
* SQLite stores configuration and metadata only (settings, templates, history, audit).
  Spreadsheet data lives in files; large intermediate data lives in Polars lazy frames or DuckDB.
* One SQLite connection per operation (WAL mode). This is thread-safe without a connection pool.
* Navigation is data-driven (`app/constants.py::NAV`). Adding a module = one registry entry
  + one view class.

### Data engine strategy (Phase 2+)

| Need | Tool |
|------|------|
| Read XLSX | `openpyxl` read-only mode (streaming) -> Polars frame in chunks |
| Read CSV/TSV/TXT | `polars.scan_csv` (lazy), `read_csv_batched` for huge files |
| Read XLS | `xlrd` (optional dependency; read-only legacy format) |
| Write XLSX | `xlsxwriter` with `constant_memory` for large exports |
| Edit existing XLSX/XLSM in place | `openpyxl` (not read-only) with `keep_vba=True` |
| Joins / reconciliation / pivots on big data | DuckDB over Polars/Arrow |
| Preview | Paged model: fetch only the visible window (`LIMIT/OFFSET` on lazy frame) |

## 2. Dependencies

| Package | Why |
|---------|-----|
| PySide6 | Native Qt 6 UI, model/view, threading, SVG |
| polars | Fast columnar engine, lazy evaluation, low memory |
| pandas | Only as a bridge (e.g. `read_excel` for XLS, pivot edge cases) |
| openpyxl | Read-only streaming read; edit workbooks, preserve macros (`keep_vba`) |
| xlsxwriter | Fastest XLSX writer; `constant_memory` for million-row exports |
| duckdb | Out-of-core joins/aggregations for reconciliation and large data |
| xlrd | Legacy `.xls` reading (optional) |
| pytest, pytest-qt (optional) | Tests |
| pyinstaller | Windows executable (Phase 6) |

SQLite is in the Python standard library (no dependency). Phase 1 itself only needs PySide6;
the other packages are listed now so the environment is ready.

## 3. Directory structure

```
excelworks/
  main.py
  requirements.txt  requirements-dev.txt  README.md  ARCHITECTURE.md
  app/        config.py constants.py
  database/   db_manager.py models.py migrations/ (m001_initial.py ...)
  services/   logging_service.py settings_service.py history_service.py template_service.py
  workers/    base_worker.py processing_worker.py
  core/       (Phase 2+) excel_reader.py excel_writer.py split_engine.py ...
  ui/
    main_window.py sidebar.py theme.py icons.py
    components/ card.py data_table.py file_drop.py toast.py stepper.py page_header.py
    views/      dashboard.py history_views.py admin_views.py operation_stub.py registry.py
  resources/    icons/ styles/
  tests/
```

## 4. Database schema (SQLite, migration v1)

| Table | Purpose / key columns |
|-------|-----------------------|
| `schema_migrations` | `version`, `name`, `applied_at` |
| `application_settings` | `key` PK, `value` (JSON), `updated_at` |
| `recent_files` | `path` UNIQUE, `file_type`, `size_bytes`, `last_opened_at`, `open_count` |
| `favorites` | `kind`, `ref` (path or operation id), `label`, `created_at`; UNIQUE(kind, ref) |
| `processing_jobs` | `id`, `operation`, `status`, `started_at`, `finished_at`, `duration_ms`, `records_processed`, `input_files` (JSON), `output_files` (JSON), `config_json`, `error` |
| `processing_history` | one summary row per finished job (operation, status, duration, records, counts) – fast dashboard queries |
| `mapping_templates` | `name` UNIQUE, `description`, `config_json`, `created_at`, `updated_at`, `last_used_at` |
| `validation_templates` | same shape |
| `reconciliation_templates` | same shape |
| `workflow_templates` | same shape (+ steps in `config_json`) |
| `operation_templates` | same shape plus `kind` (split, merge, filter, transform...) |
| `master_data_registry` | `name` UNIQUE, `source_path`, `key_columns` (JSON), `row_count`, `imported_at` |
| `audit_logs` | `timestamp`, `operation`, `status`, `input_files`, `output_files`, `duration_ms`, `records`, `error_details` |

Indexes: `processing_jobs(started_at)`, `processing_jobs(operation)`, `audit_logs(timestamp)`,
`recent_files(last_opened_at)`, template `name`s (unique). Backup uses the SQLite online
backup API; restore validates the file (`PRAGMA integrity_check` + `schema_migrations` present)
before replacing the live database.

## 5. UI layout & navigation

```
+--------------------------------------------------------------+
| Header: [≡] Page title / breadcrumb        [🌓 theme] [🔔]    |
+-----------+--------------------------------------------------+
| Search    |                                                  |
| ▾ Dashboard|            Main workspace (QStackedWidget,       |
| ▾ Excel Ops|            views created lazily on first visit)  |
| ▾ Transform|                                                  |
| ▾ Enterprise|                                                 |
| ▾ Automation|                                                 |
| ▾ Admin   |                                                  |
+-----------+--------------------------------------------------+
| Status bar: message | job progress bar | [Cancel] | db status  |
+--------------------------------------------------------------+
```

Every operation view uses the same 6-step stepper component
(Select -> Configure -> Preview -> Execute -> Review -> Export).
Theme = one palette dict per mode -> generated QSS. Toasts slide in at the bottom-right.

Shortcuts: `Ctrl+K` search, `Ctrl+B` toggle sidebar, `Ctrl+T` theme, `Ctrl+H` history,
`Ctrl+,` settings, `F1` about/help, `Ctrl+Q` quit.

## 6. Phase breakdown

1. **Foundation** – this phase (shell, sidebar, themes, SQLite, services, worker framework, dashboard, admin views).
2. **Core Excel ops** – reader/writer, paged preview model, split, merge, worksheet ops, filter, duplicates, find/replace.
3. **Enterprise ops** – mapping, comparison, reconciliation, validation, cleaning, master data.
4. **Automation** – batch, templates UI, workflow builder/engine, audit reports.
5. **Performance & quality** – large-file benchmarks, memory tuning, test coverage.
6. **Deployment** – PyInstaller, icon, version info, installer (Inno Setup), install guide.

## 7. Limitations & risks (honest list)

* **Formatting preservation.** Polars/xlsxwriter pipelines write *new* workbooks; cell styles, conditional
  formats, charts, pivots and images of the source are not carried over. Operations that must keep
  formatting (e.g. worksheet copy/rename/delete, in-place find/replace) will use openpyxl instead, which is slower
  and memory hungry. Each operation will state which mode it uses.
* **Macros.** openpyxl with `keep_vba=True` preserves VBA in `.xlsm` when you edit it; any pipeline that
  rebuilds the file (merge, split via Polars) cannot keep macros. Output of those is `.xlsx`.
* **XLS.** Read-only via `xlrd`; writing legacy `.xls` is not offered. Output is always XLSX/CSV/TSV/TXT.
* **Row limits.** XLSX max is 1,048,576 rows x 16,384 columns per sheet. Larger results are
  auto-split across sheets/files or exported as CSV.
* **Memory.** openpyxl read-only is streaming but slow (~100-200k cells/s order of magnitude); a million-row
  workbook may take minutes to read and the unavoidable full parse of the XML. CSV is far faster. Large
  XLSX inputs are converted once to a cached Parquet/Arrow temp file for repeat operations.
* **Formulas.** openpyxl returns either formulas or cached values, not both; values come from the last
  Excel save. Files never opened in Excel have no cached values.
* **Date detection.** Excel stores dates as numbers with a format; mis-typed columns are possible and the
  cleaning engine reports them instead of guessing silently.
* **Windows Task Scheduler** integration (optional) will be a thin wrapper around `schtasks` and only
  works on Windows.
* **PyInstaller + PySide6/DuckDB** binaries are large (150-300 MB). Mitigation: exclude unused Qt modules.
* **Qt drag-and-drop for column mapping** needs custom model/mime work; planned as a two-list +
  connector widget in Phase 3.
