# ExcelWorks – Project Status

_Last updated: 2026-12-16_ · Tests: **494 passing** (`python -m pytest -q`)

## Phase 1 – Foundation: COMPLETE
Architecture doc, project structure, main window, sidebar, light/dark themes, dashboard,
history/favorites/recent views, settings, logs, database management, SQLite with migrations,
services, background `JobManager`/worker framework. (See README.md for the checklist.)

## Phase 2 – Core Excel Operations: COMPLETE

### Part A: COMPLETE
| Item | Status | File |
|------|--------|------|
| Qt-free job primitives (`JobContext`, `JobResult`, `OperationCancelled`) | Done | `core/job.py` (`workers/base_worker.py` re-exports them) |
| Safe file handling: name sanitising, overwrite policy, protected inputs, atomic writes, safe ZIP extraction | Done | `core/file_manager.py` |
| Reader: XLSX, XLSM, XLS, CSV, TSV, TXT, ZIP; streaming chunks; header repair; lossless type inference; clear errors for corrupt / encrypted / disguised files | Done | `core/excel_reader.py` |
| Writer: streaming XLSX (constant memory), CSV/TSV/TXT, row-limit continuation, atomic replace, cancel-safe | Done | `core/excel_writer.py` |
| Preview engine: paging, search, column filters, multi-key sort, invalid-value rules, background loader `load_preview` | Done | `core/preview_engine.py` |
| `PreviewTableModel` (virtual scrolling, block cache) + `PreviewTable` widget (debounced search, column menu, header sort/filter menu, selection counts, status line) | Done | `ui/components/preview_table.py` |
| Tests | Done | `tests/test_core_io.py` (48), `tests/test_preview.py` (58), `tests/test_split_engine.py` (29), `tests/test_split_view.py` (5) |
| Split engine: rows, equal parts, size target, unique values (one/many columns), worksheets; plan-then-execute; naming patterns; separate folder; all-or-nothing commit with rollback | Done | `core/split_engine.py` |
| Split Excel view + wizard (Select → Configure → Preview → Execute → Review) wired to `JobManager`, using `PreviewTable`; registered in the navigation | Done | `ui/views/split_view.py`, `ui/views/operation_base.py`, `ui/views/registry.py` |

### Part C: COMPLETE
| Item | Status | File |
|------|--------|------|
| Worksheet engine: edit layout of one workbook (rename, copy, delete/extract, reorder, hide) with formula/defined-name updating, plus combine worksheets into one table (via merge engine); plan-then-execute; atomic write; source never touched | Done | `core/worksheet_engine.py` |
| "Combine Worksheets" view (editable worksheet table with move/duplicate/delete/reset, combine options, plan preview, execute, review), registered as `combine_sheets` | Done | `ui/views/worksheet_view.py`, `ui/views/registry.py` |
| Wizard fix: Next/Preview button could stay disabled after loading a file | Done | `ui/views/operation_base.py` |
| Tests | Done | `tests/test_worksheet_engine.py` (17), `tests/test_worksheet_view.py` (7) |

### Part D: COMPLETE
| Item | Status | File |
|------|--------|------|
| Filter engine: rules (equals, contains, starts/ends with, one of, pattern, greater/less/between, empty) on text/numbers/dates/yes-no, AND/OR, per-rule counts, matching and/or non-matching output as files or two worksheets, column subset, plan-then-execute, all-or-nothing commit with rollback | Done | `core/filter_engine.py` |
| Filter and Extract view (rule rows, column picker, output options, plan preview with counts and samples, execute, review), registered as `filter_extract` | Done | `ui/views/filter_view.py`, `ui/views/registry.py` |
| Tests | Done | `tests/test_filter_engine.py` (33), `tests/test_filter_view.py` (5) |
| Duplicates engine: key = one/many/all columns, keep first/last/none, ignore case / trim / collapse spaces, skip all-blank keys, remove mode (cleaned + removed rows with Source Row / Group / Kept Row columns, as files or two worksheets) or mark mode (Duplicate Status column), plan with group sizes, all-or-nothing commit | Done | `core/duplicates_engine.py` |
| Remove Duplicates view (key column picker, options, plan preview with biggest groups and samples, execute, review), registered as `remove_duplicates` | Done | `ui/views/duplicates_view.py`, `ui/views/registry.py` |
| Tests | Done | `tests/test_duplicates_engine.py` (18), `tests/test_duplicates_view.py` (6) |
| Replace engine: ordered rules (literal or regex, whole-cell or partial, case option), chosen sheets/columns, text-only by default, numbers/dates optional with type restore, every change listed (cap 5,000 shown, all counted), per-rule and per-column counts, plan writes nothing, new file output with overwrite policies | Done | `core/replace_engine.py` |
| Find and Replace view (rule rows, sheet/column pickers, plan preview with counts and before/after table, execute, review), registered as `find_replace` | Done | `ui/views/replace_view.py`, `ui/views/registry.py` |
| Tests | Done | `tests/test_replace_engine.py` (19), `tests/test_replace_view.py` (8) |

### Part E: COMPLETE (single-table operations on shared plumbing)
| Item | Status | File |
|------|--------|------|
| Shared engine plumbing: common options, plan/execute lifecycle, writer, overwrite policies, fingerprint check, keep-other-sheets | Done | `core/table_ops.py` |
| Shared view base (Select → Configure → Preview → Execute → Review, before/after tabs, stats table) | Done | `ui/views/table_op_view.py` |
| Append Data: base + many files, first/all/named sheets, match by name or position, extra columns drop/add/stop, skip duplicates, source column, skip bad files, type unification | Done | `core/append_engine.py`, `ui/views/append_view.py` (`append_data`) |
| Sort Data: multi-level, auto/text/natural/number/date, ascending/descending, blanks first/last, case option, stable, Original Row column | Done | `core/sort_engine.py`, `ui/views/sort_view.py` (`sort_data`) |
| Column Operations: keep/remove, rename, reorder, add blank/fixed/copy/row-number/joined columns | Done | `core/column_engine.py`, `ui/views/column_view.py` (`column_ops`) |
| Row Operations: delete ranges and blank rows, move, insert blank rows, reverse, row map preview | Done | `core/row_engine.py`, `ui/views/row_view.py` (`row_ops`) |
| Tests | Done | `tests/test_append_engine.py` (11), `test_sort_engine.py` (16), `test_column_engine.py` (8), `test_row_engine.py` (12), `test_table_op_views.py` (10) |

### Part B
| Item | Status | File |
|------|--------|------|
| Merge engine: many files/sheets (ZIP too), column matching by name or position, column mapping, union/common/first columns, source file/sheet columns, type unification, plan-then-execute, skip-or-stop on bad files, overwrite policies | Done | `core/merge_engine.py` |
| Merge Excel view (file list with ordering, options, plan preview with files and resulting columns, execute, review), registered | Done | `ui/views/merge_view.py`, `ui/views/registry.py` |
| Writer fix: abandoned sheets no longer leave XlsxWriter temp files behind on cancel/error | Done | `core/excel_writer.py` |
| Tests | Done | `tests/test_merge_engine.py` (23), `tests/test_merge_view.py` (5) |
| Filter and Extract, duplicate management, Find and Replace | **Pending** | |

## Phase 3 – Enterprise operations (in progress)
### Part A
| Item | Status | File |
|------|--------|------|
| Compare Excel engine: key-based matching (one or many keys), added / deleted / modified records, every changed cell listed (key, column, old, new), normalisation (trim, case, blank=empty, number tolerance, 1 = 1.0), duplicate-key policy, column subset, report workbook (Summary, Added, Deleted, Modified, Modified Rows, optional Unchanged) | Done | `core/compare_engine.py` |
| Compare Excel view (old/new files and worksheets, key and column pickers, preview tabs with counts, report) registered as `compare_excel` | Done | `ui/views/compare_view.py`, `ui/views/registry.py` |
| Tests | Done | `tests/test_compare_engine.py` (12), `tests/test_compare_view.py` (5) |
### Part B
| Item | Status | File |
|------|--------|------|
| Reconciliation engine: sources A and B, key pairs (different names allowed), amount pairs, absolute and percent tolerance, same-key records summed (or stop), text amounts read ("1,250.50", "$40", "(100)", "25-"), matched / differences / only in A / only in B, totals per amount, report workbook (Summary, Matched, Differences, Only in A, Only in B) | Done | `core/reconcile_engine.py` |
| Reconciliation view (A/B files and worksheets, key and amount pair pickers, tolerance, preview tabs with counts and totals, report) registered as `reconciliation` | Done | `ui/views/reconcile_view.py`, `ui/views/registry.py` |
| Tests | Done | `tests/test_reconcile_engine.py` (9), `tests/test_reconcile_view.py` (5) |
| Column Mapping, Data Cleaning, Type Conversion, Text/Date transformation, Lookup and Join, Pivot, Group and Aggregate … | **Pending** | |

### Part F: COMPLETE (Text Transformation)
| Item | Status | File |
|------|--------|------|
| Text engine: ordered steps trim / case / find-replace (literal or regex) / remove characters / pad / extract (first, last, before, after, between, regex, digits, letters, e-mail) / split into columns / merge columns; in place or into new or existing columns; Before/After list of every changed cell | Done | `core/textops_engine.py` |
| Text Transformation view (step rows that adapt to the chosen operation, reorder, typed names for columns created by earlier steps), registered as `text_transform` | Done | `ui/views/textops_view.py`, `ui/views/registry.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_textops_engine.py` (19), `tests/test_textops_view.py` (5) |
### Part G: COMPLETE (Date Transformation)
| Item | Status | File |
|------|--------|------|
| Date engine: ordered steps reformat (strftime layouts) / extract (year, month, month name, day, weekday, weekday name, quarter, year-quarter, year-month, ISO week, day of year, hour, minute) / add or subtract (days, weeks, months, years, hours, minutes) / difference between two date columns or up to today (whole completed units); reads real dates, text in common or a typed layout, Excel serial numbers; problem list for values that are not dates | Done | `core/dateops_engine.py` |
| Date Transformation view (step rows that adapt to the operation, layout presets, reorder), registered as `date_transform` | Done | `ui/views/dateops_view.py`, `ui/views/registry.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_dateops_engine.py` (15), `tests/test_dateops_view.py` (5) |

## Text transformation – behaviour to know
* Steps run in order; an empty result column means "change in place", a new name inserts the column after its source, an existing name replaces that column (reported).
* Numbers/dates are handled as text; a numeric column becomes text only if a value really changes. Empty cells stay empty; extract returns empty when nothing is found (or keeps the value with "keep whole value").
* Split: the last part keeps the remainder when a number of parts is given; automatic mode makes as many columns as the longest value needs (max 100). Merge skips empty values by default.
* Title case keeps apostrophes sensible ("don't" -> "Don't"). Regex uses Rust syntax. If nothing changes, Export is disabled. Output is a new file.

## Date transformation – behaviour to know
* Result column empty = in place (reformat, add) or an automatic name (extract, diff: "Order Date year", "Days from A to B"); a new name is inserted after its source (diff: after the later of the two columns); an existing name is replaced (reported).
* Differences are whole completed units, end minus start (negative if the end is earlier). A month is complete when its day is reached; end of month counts (31 Jan -> 29 Feb = 1 month). Adding months/years stays inside the month (31 Jan + 1 month = 29 Feb).
* Numbers are read as Excel serial dates (a column of years is not a date column). A typed input layout is strict and applies to every step, so a step that reformats a column in place as text should come last.
* A value that is not a date gives an empty result and is listed (counted once per cell), or blocks the plan ("do not create the file"). Weekday 1 = Monday; weeks are ISO weeks; month/day names are English.

## Compare – behaviour to know
* Records match when their key values are equal after normalisation; key and column names are matched ignoring case and spaces. Columns found in only one file are not compared and are listed in the plan and the Summary sheet.
* A key that occurs twice in a file stops the run by default (with examples); you can choose to use the first or last record instead (reported).
* Both worksheets are held in memory. Formatting and formulas are not compared, only cell values. The report is always a new XLSX; the two files are never changed.
* An empty comparison (identical files) still produces a report that says so.

## Reconciliation – behaviour to know
* Two amounts are equal when |A − B| ≤ the larger of the absolute tolerance and the percent tolerance of the bigger amount. Default: 0.01, 0 %.
* Records with the same key are summed per key (split payments) unless you choose to stop; the report shows how many records each side had.
* Amount cells that cannot be read as numbers count as zero and are reported. Key matching ignores spaces/case as chosen and treats 1 and 1.0 alike.
* "Only in A/B" lists the full original records; the Summary sheet gives totals, the net of differing keys and the amounts only in A or only in B.
* Both worksheets are held in memory; the report is a new XLSX and the sources are never changed.

## Mapping – behaviour to know
* Source columns match a target by its name or an alias; with "loose" matching case, extra spaces and _ - . / are ignored. A source column feeds one target only (target name before aliases, targets in order).
* Columns that match nothing are dropped or kept after the targets; names that look like a target ("Custmer") are listed with a suggestion, never mapped automatically.
* A file missing a required target is skipped (or stops the run). Files created by a failed or cancelled run are removed again; with the "replace" option an existing file that was already overwritten cannot be restored.
* Saved mappings live in the template database (kind `mapping`) and can be exported/imported as JSON.

## Cleaning – behaviour to know
* Text steps touch text columns only (numbers/dates/yes-no are left alone) unless you name columns; fill-down works on any chosen column.
* Placeholder tokens (N/A, NULL, -, …) are editable; a row that becomes completely empty is then removed if "remove blank rows" is on.
* If the data is already clean for the settings, Export is disabled. Output is a new file; the source is never changed.

## Type conversion – behaviour to know
* Empty cells stay empty and are never problems. A non-empty cell that cannot be converted becomes empty (and is listed) unless you choose "do not create the file".
* Whole numbers never round silently: 3.5 → whole number is a problem. Text such as "1,250", "$7", "(40)", "25-" is read as a number; "inf"/"nan"/hex are not numbers.
* A date layout you type is strict; without one the common layouts are tried (ISO, d/m/Y, d-m-Y, d.m.Y, "31 Mar 2024", "March 31, 2024", with optional time). Numbers become Excel serial dates.
* Dates cannot be converted to numbers or yes/no (use text), yes/no cannot become dates.

## Help & Guide module: COMPLETE (2026-12-16)
| Item | Status | File |
|------|--------|------|
| Guide content (Qt-free): one page per implemented screen (purpose, steps, example, tips, notes) plus Getting started, Workflow, Safety, Templates; search | Done | `app/help_content.py` |
| Help & Guide screen (searchable topic tree + page; `show_topic(id)`), nav item `help` under Administration | Done | `ui/views/help_view.py`, `app/constants.py`, `ui/views/registry.py` |
| "?" button at the top right of every screen (added automatically to each view's `PageHeader` by `create_view`, incl. "planned" placeholders) -> `host.open_help(id)`; F1 opens the guide for the current screen | Done | `ui/components/card.py`, `ui/views/registry.py`, `ui/main_window.py`, `ui/views/base.py` |
| Tests | Done | `tests/test_help.py` (8) |
* When you add a new screen: add its `HelpTopic` in `app/help_content.py` (a test fails if a registered screen has none). Screens without a page open "Getting started".

### Parts H, I, J: COMPLETE (Formula, Lookup/Group/Pivot, Enterprise tools) – 566 tests passing
| Item | Status | File |
|------|--------|------|
| H. Formula Operations: calculated columns from `[Column]` arithmetic, IF/ROUND/AND/OR etc., rounding, percentages, running totals, conditional values (nav `formula_ops`) | Done | `core/formula_engine.py`, `ui/views/formula_view.py` |
| I. Group and Aggregate (`group_aggregate`) | Done | `core/group_engine.py`, `ui/views/group_view.py` |
| I. Pivot / Unpivot (`pivot_unpivot`) | Done | `core/pivot_engine.py`, `ui/views/pivot_view.py` |
| I. Lookup and Join, second file, left/inner/full/anti (`lookup_join`) | Done | `core/lookup_engine.py`, `ui/views/lookup_view.py` |
| J. Data Validation: 9 rule types, Validation column, Issues + Rule summary sheets (`data_validation`) | Done | `core/validation_engine.py`, `ui/views/validation_view.py` |
| J. Master Data Comparison with "did you mean" suggestions, unused master values (`master_data`) | Done | `core/master_engine.py`, `ui/views/master_view.py` |
| J. Data Standardization: mapping (text or file), cluster, name, code, phone, email, spaces; Changes sheet (`standardization`) | Done | `core/standard_engine.py`, `ui/views/standard_view.py` |
| Shared: `Built.extra` report sheets (XLSX only) in `core/table_ops.py`; `CheckList`, `SideFileBox` components; ENTERPRISE help group, 9 new help topics | Done | `core/table_ops.py`, `ui/components/` , `app/help_content.py` |
| Tests | Done | formula (16+5), group/pivot/lookup (25+7), `tests/test_enterprise_engines.py` (13), `tests/test_part_j_views.py` (6) |

## Formula / Lookup / Group / Pivot – behaviour to know
* Formulas never run code: a small parser supports `[Col]`, numbers, text, + - * / ^, comparisons, AND/OR/NOT, & and a fixed function list. Text numbers are read as numbers; division by zero / non-numbers are listed and left blank (or stop the plan).
* Group keys ignore case and outer spaces; the first spelling is shown. Pivot is limited to 500 columns. Lookup reads a second file (both files are fingerprint-checked) and never changes it.

## Enterprise tools – behaviour to know
* Report sheets (Issues, Rule summary, Not in master, Master not used, Changes) are written only to XLSX output; for CSV a warning says so.
* Validation: "valid rows only"/"invalid rows only" block the plan when that would give an empty file. Issues list up to 100,000 rows in the file (5,000 shown on screen).
* Master comparison: matching ignores case/spaces by default; suggestions need ≥ 80% similarity.
* Standardization: conflicting mapping lines (same variant, two standards) are an error; a mapping file needs two columns (variant, standard). Name casing keeps McX, O'Neil, particles (van, bin, de…).

## Data Import and Export (Phase 2 leftover): COMPLETE (2026-12-18)
| Item | Status | File |
|------|--------|------|
| Convert many files between XLSX / CSV / TSV / TXT (ZIP archives unpacked safely); worksheets first / by name / all; text encoding and delimiter for reading and writing; keep-as-text; header on/off; streamed in chunks; per-file problem list; atomic writes; never overwrites a source | Done | `core/import_export_engine.py` |
| Reader accepts `encoding=` / `delimiter=` overrides for text files (automatic detection stays the default) | Done | `core/excel_reader.py` |
| Screen, registered as `import_export` | Done | `ui/views/import_export_view.py` |
| Shared multi-file wizard (drop zone, Add folder with optional subfolders, per-file tables, review) used by Import/Export and Batch | Done | `ui/views/multi_file_view.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_import_export_engine.py` (15), `tests/test_import_export_view.py` (3) |

## Phase 4 Part A: File Batch Processing – COMPLETE (2026-12-18)
| Item | Status | File |
|------|--------|------|
| Batch engine: one saved configuration of any of 14 single-table operations over many files; plan tests the settings on the first usable file (nothing written); execute writes a new file per input, skips files that would not change, reports failures per file, optional stop at first problem, `Batch report` workbook (Files + Summary sheets), same-named outputs never overwrite each other | Done | `core/batch_engine.py` |
| Screen, registered as `batch_files` (operation, saved settings, worksheet override, output format override, report) | Done | `ui/views/batch_view.py` |
| "Save these settings for batch processing…" on the Configure page of the 14 batchable operation screens (stored with `TemplateService`, kind = operation id) | Done | `ui/views/table_op_view.py` |
| `JobContext.child()` (own progress callback, shared cancellation) | Done | `core/job.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_batch_engine.py` (12), `tests/test_batch_view.py` (5) |

## Phase 4 Part B: Template Management – COMPLETE (2026-12-18)
| Item | Status | File |
|------|--------|------|
| Template file format (JSON, atomic write, size/structure limits, invalid entries skipped with a reason, nothing executed) | Done | `core/template_io.py` |
| Service: `list_all` (all kinds, search), `rename`, `set_description`, `duplicate`, `unique_name`, `import_items` (skip / overwrite / rename) - work for both the operation table and the dedicated mapping / validation / reconciliation / workflow tables | Done | `services/template_service.py` |
| Screen `template_mgmt`: type filter, search, table, settings viewer, Rename, Edit description, Duplicate, Delete (confirmed), Open operation, Export selected / all shown, Import with a Keep both / Replace / Skip choice | Done | `ui/views/template_view.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_template_management.py` (13) |

Notes: names are unique within a type; export contains settings only (no spreadsheet data); settings that point at another file keep that path after an import. Template changes are not written to the audit log yet (Audit Reports will decide what to record).

## Phase 4 Part C: Audit Reports – COMPLETE (2026-12-21)
| Item | Status | File |
|------|--------|------|
| Migration 2: the audit log now keeps `summary` (the one-line result each run recorded) and `job_id`; older rows keep an empty summary | Done | `database/migrations/m002_audit_summary.py`, `services/history_service.py` (`audit_rows`) |
| Report engine (Qt-free, DB-free): 7 reports - processing summary, audit trail, data quality, validation, reconciliation/comparison, duplicates, errors and failures; filters: period (all / today / 7 / 30 days / this month / custom dates), operation, result, text; file names or full paths; export to XLSX (Report + breakdown sheets + Summary sheet with figures, filters, notes) or CSV | Done | `core/audit_report_engine.py` |
| Screen `audit_reports`: report and filter bar, key-figure cards, tabs (report, by operation / by day), Export to Excel / CSV | Done | `ui/views/audit_view.py` |
| Help page | Done | `app/help_content.py` |
| Tests | Done | `tests/test_audit_reports.py` (13) |

Notes: reports show what each run RECORDED (counts, summary, error); they do not re-check files and never contain spreadsheet contents. "Clear history" keeps the audit trail, so reports stay complete. Validation and quality findings are only as detailed as the operation's summary line.

## Batch / Import-Export – behaviour to know
* Batchable operations: Data Cleaning, Type Conversion, Text, Date, Formula, Lookup and Join, Group and Aggregate, Pivot/Unpivot, Data Validation, Master Data, Standardization, Sort, Column and Row Operations. Append, Merge, Split, Compare, Reconcile, Worksheet Operations, Filter, Duplicates and Replace are not batchable yet (they have their own option types).
* The preview only fully tests the FIRST usable file; the others are checked when they run. A file that does not fit (missing column, damaged, locked) is "Failed" with the reason; one that would not change is "Skipped".
* Settings that point at a second file (Lookup, Master, mapping file) use that same file for every file.
* Import/Export: "all worksheets" gives one file per worksheet for text output and one workbook for XLSX output. Values only; formatting and formulas are not kept; `.xls` can be read, not written.

## Fix: cramped fields on small windows (2026-12-18)
Every operation page (`OperationView.add_page`) is now inside a scroll area, so fields keep their full height and the page scrolls when the window is too small, instead of overlapping labels and clipped boxes. Inputs also have a minimum height in the theme (`ui/theme.py`). All 602 tests pass.

## Phase 4 Part D: Workflow Builder and Saved Workflows – COMPLETE (2026-12-21)
* `core/workflow_engine.py` (Qt-free): `Workflow`/`WorkflowStep`/`RunOptions`, `validate_workflow`, `plan_workflow`, `execute_workflow`, `run_chain`.
  Steps = the 14 batch operations plus Filter and Extract, Remove Duplicates and Find and Replace (17); at most 20 steps.
* Each file goes through every step in order via temp-folder intermediates; only the final file is written, as `<source stem>_<workflow name>.<xlsx|csv|tsv|txt>`, plus an optional `Workflow report <time>.xlsx` (Files, Steps, Workflow).
* A step that changes nothing passes the data on ("No change"); a file where nothing changed gets no output ("Unchanged"); a step that leaves no rows stops that file ("Stopped"); errors name the step ("Failed"). On a problem: skip and report, or stop.
* Planning test-runs the chain on the first usable file in a temp folder and writes nothing to the output folder. Source changes after planning are detected; originals are never edited.
* `ui/views/workflow_builder_view.py` (`workflow_builder`): pick saved settings per operation, add/move/remove steps, save, reopen. `ui/views/saved_workflows_view.py` (`saved_workflows`): choose a workflow, add files, preview, run, review; "Edit in Workflow Builder" hand-off via `AppContext.workflow_to_edit`.
* `ui/views/settings_saver.py`: Filter, Duplicates and Replace screens now have "Save these settings for workflows…". Workflows are stored as template kind `workflow` and are managed in Template Management.
* Help: new "Automation" group with `workflow_builder`, `saved_workflows`.
* Tests: `tests/test_workflow_engine.py` (11), `tests/test_workflow_views.py` (6). Fixed a Builder bug where steps could show in reversed order (proxy sort).
* Limits: Merge, Split, Compare, Reconcile, Append, Column Mapping and Worksheet Operations are not workflow steps. All steps must agree on the header setting.

## Phase 4 Part E: Batch Jobs and Scheduled Tasks – COMPLETE (2026-12-21)
* `core/automation_engine.py` (Qt-free): `JobSpec` (a saved batch or workflow + input folder/fixed files + output choices), `Schedule` (manual, once, every N minutes, daily, weekdays; `next_run`, `describe`, validation), `resolve_files` (patterns, subfolders, skips `~$`/hidden files, the output folder and files still being written, optional "only new or changed files"), `run_job` (check-only or real run through `batch_engine` / `workflow_engine`).
* `services/automation_service.py` + migration `m003_automation` (tables `automation_jobs`, `automation_runs`, `automation_seen`): job CRUD (unique names, duplicate), schedules (`set_schedule`, `advance_schedule`, `due_jobs`), run history with filters, processed-file memory. Deleting a job keeps its run history. `AppContext.automation`.
* `workers/automation_runner.py`: one-at-a-time queue on top of `JobManager` (so each run is also in History and the audit log as "Automation Job"), cancel, clear queue, and the scheduler (`tick` every 30 s, started in `main.py`, never in tests). A run that is more than 15 minutes late is recorded as skipped ("missed") unless the schedule has catch-up. A job already queued or running is never queued twice; once-only schedules switch themselves off. Closing the app with queued jobs asks first.
* `ui/views/batch_jobs_view.py` (`batch_jobs`): job table, New/Edit (scrollable dialog)/Duplicate/Delete, Run selected (queue), Check selected (writes nothing), Cancel, Clear waiting jobs, Forget processed files, filterable run history with details.
* `ui/views/scheduled_tasks_view.py` (`scheduled_tasks`): scheduler status/pause, per-job schedule form with live next-run preview, Save/Switch off/Run now, "Run due jobs now", scheduled-run history. Both screens scroll on small windows.
* Help: topics `batch_jobs`, `scheduled_tasks` (Automation group). `tests/test_help.py` no longer needs an unbuilt screen (every navigation id is built), so the placeholder test fakes one.
* Tests: `test_automation_engine.py` (8), `test_automation_service.py` (11), `test_automation_views.py` (8).
* Limits: schedules run only while ExcelWorks is open (no Windows Task Scheduler / headless runner yet). Times are local. Jobs reference saved settings and workflows by name.

## Phase 5 Part A: Performance and Quality – COMPLETE (2026-12-22)
Measured on 200,000 rows x 5 columns (`python tools/benchmark.py`):

| Task | Before | After |
|---|---|---|
| Read .xlsx | 7.3 s | 1.1 s (optional `python-calamine`; openpyxl stays as fallback) |
| Write .xlsx | 3.6 s | 3.1 s (text columns skip per-cell checks) |
| Read / write .csv | 0.4 s / 0.05 s | unchanged |

* **Fast .xlsx reading** (`core/excel_reader.py`): uses python-calamine when installed, the sheet XML is below 150 MB, enough memory is free, and the sheet has no formula error cells (calamine blanks `#DIV/0!` etc., so those workbooks use openpyxl). Values are normalised to exactly what openpyxl returns (blank = null, whole floats = int, dates = datetime) and a test compares both readers.
* **Writing**: XlsxWriter itself is the bottleneck (about 15 µs per cell), so very large results are best written as CSV (documented in the FAQ). Over 1,048,576 rows continue on a new worksheet.
* **Memory limits** (`core/limits.py`): `read_table` of a whole file checks the free memory first and raises `MemoryLimitError` (a `FileReadError`) with a plain message that suggests Split Excel. Previews (`max_rows`) and streaming (`iter_chunks`, used by Split) are never blocked. `EXCELWORKS_MEMORY_LIMIT_MB` overrides the detected value. Windows and Linux are detected; where it cannot be detected nothing is blocked.
* **Error handling review**: a matrix of 17 malformed files (empty, junk, truncated, password-protected, wrong extension, binary CSV, ragged rows, duplicate headers, unterminated quotes, UTF-16, empty sheet, 40,000-character cell, missing file, folder named .xlsx) was run through 8 engines (plan and execute). Every case ends in a friendly engine error or works; none crashed. Fixed at the worker boundary (`workers/base_worker.py`): errors raised inside third-party libraries (Polars, openpyxl, XlsxWriter, DuckDB, xlrd, zipfile, SQLite) can quote cell values, so they are now shown as a generic message with the error type, and logged without their text (type and traceback only). Disk-full gets its own message.
* **Help**: new General topic `faq` ("Large files and troubleshooting").
* **Tests**: `tests/test_performance_quality.py` (26) covering reader equivalence, error cells, memory limits, 150k-row round trip, 300k-row engine runs, cell truncation, the malformed-file matrix and log redaction. `tools/benchmark.py` for future speed checks.
* **Not done / ideas**: a faster XLSX writer (custom streaming XML) would roughly halve large .xlsx output time; engines that need two files (Lookup, Merge, Compare) still load both fully into memory (they are protected by the memory check).

## Phase 5 Part B: UI Polish and Accessibility – COMPLETE (2026-12-22)
* **Small windows**: every screen was measured at the minimum window size (980 x 620) at 100% and 130% text size. Found and fixed: Template Management (needed 1015 px) and Workflow Builder (726 px) via the new wrapping `ui/components/flow_layout.py` (button rows wrap instead of overflowing; also used in Batch Jobs and Scheduled Tasks); the operation stepper now shows only the current step's name when narrow. A test keeps all 42 screens within the window.
* **Plain screens scroll**: `BaseView` now puts its content in a scroll area (`SCROLLS = True`), so Settings, About, Database etc. no longer squeeze fields when the window is small. Operation screens, Batch Jobs, Scheduled Tasks and Help arrange their own scrolling (`SCROLLS = False`).
* **Text size** (Settings > Text size: Small 90 / Normal 100 / Large 115 / Extra large 130 %): scales every font size and the input height in the style sheet. Setting `text_scale`; applied at start and on save.
* **High-DPI**: `main.py` uses the pass-through rounding policy so 125% / 150% Windows scaling renders sharply and at the right size.
* **Keyboard**: after switching screens focus moves into the screen (Tab starts at its first control); visible accent focus borders on buttons, tool buttons, check boxes, lists and tables; Enter opens the selected row of any list (same as double click); form labels are buddies of their fields (`ui/accessibility.py: label_inputs`, run on every screen) and fields/icon buttons carry accessible names for screen readers. A test checks that every input and button on every screen can take focus and has a name.
* **Empty states**: lists show what to do next ("No jobs yet. Press New job…") instead of a blank box (`DataTable.set_empty_text`; texts in `ui/accessibility.py: EMPTY_TEXT`).
* **Settings > Large files and speed**: switch for the faster Excel reader, memory limit per file (Automatic or a number of MB) with the detected free memory shown, and "Restore display and speed defaults". Stored as `fast_xlsx_reader`, `memory_limit_mb`; applied at start (`app/runtime_settings.py`) and on save; `limits.set_memory_limit_mb`, `limits.detected_memory`.
* **Help**: Settings topic rewritten (text size, reader, memory limit, keyboard use); About page lists the keyboard shortcuts.
* **Tests**: `tests/test_ui_polish.py` (14). Test-suite speed: a conftest fixture now destroys main windows after each test; the full suite takes under a minute instead of about four.
* **Not done / ideas**: a full screen-reader pass on a real Windows machine (NVDA / Narrator) cannot be done here; a high-contrast theme; user-defined shortcuts.

## Still not built
* Phase 4 is complete. Optional later: a headless runner / Windows Task Scheduler entry so jobs run with the app closed. Phase 5-6: performance work, Windows packaging.
* Batch support for Filter, Duplicates, Replace and Worksheet Operations (their options are not `CommonOptions` yet).

## Phases 4-6: not started
Enterprise operations, automation, performance/quality, Windows packaging (see ARCHITECTURE.md).

## Fixes after first user testing (2026-12-11)
* Light theme showed black list/table areas when Windows was in dark mode: the app now sets an explicit Qt palette
  for the chosen theme and styles lists, tabs and header filler, so nothing inherits the operating system's colours.
* Split Excel has a "Maximum number of files" option (default 500, up to 100,000) in the Configure step; the refusal
  message names it.

## Split – behaviour to know
* The plan reads the sheet and lists the exact files (names, rows, estimated size) WITHOUT writing anything.
  Executing writes every file into a hidden `.ew_split_*` folder first and moves them into place only when all are
  done; cancel, error or full disk leave nothing behind (replaced files are backed up and restored on failure).
* File name patterns: `{name} {n} {count} {date} {rows}`, plus `{start} {end}` (rows/parts/size), `{value} {value1..}`
  (values), `{sheet}` (sheets). Format specs work (`{n:03d}`). Unsafe characters are replaced, duplicates get `_2`, `_3`.
* Overwrite option: keep existing (default, new names get numbers) / replace / stop. The source file is never overwritten.
* Values mode: blank, whitespace-only and empty cells form one "blank" file; files appear in order of first
  appearance unless "sort" is ticked. A safety limit (default 500 files) prevents runaway splits.
* Target size is an ESTIMATE from a sample (XLSX compresses unevenly); the result warns if files end up >15% over.
* Worksheet mode can keep original formatting (copies the workbook with openpyxl and removes other sheets): slower,
  estimates row counts, formulas pointing at removed sheets show #REF!; not available for .xls or text files.
* Measured: 200,000 rows x 4 columns XLSX split in about 7 s including reading.

## Duplicates – behaviour to know
* Rows are duplicates when ALL key columns are equal (nothing ticked = all columns). Blank and empty text are equal.
* Comparison ignores case and edge spaces by default; options for case-sensitive and collapsing inner spaces.
* Keep none removes every row of a duplicate group, including the first one.
* Removed rows carry Source Row (Excel row number, header = row 1), Group (first row) and Kept Row.
* Numbers are compared by their text form; "01" and "1" in a text column are different values.
* If no duplicates exist, Export stays disabled. 200,000 rows are analysed in about a second.

## Replace – behaviour to know
* Rules run in order on each column; a later rule sees the result of the earlier ones.
* Matching ignores case unless "Aa" is ticked. Literal text is really literal; "Pattern" uses Rust regex (groups as $1 or \1, $$ for a dollar sign).
* Default: all text columns. Numbers and dates are searched only if you tick the option or name the column; if a result no longer fits the type the column becomes text and you are warned.
* Empty "Find" with "Whole cell" fills empty cells. Only the first worksheet is processed unless you tick more.
* If nothing matches, Replace stays disabled. The new workbook keeps values only (no formatting, formulas or macros). CSV/TSV/TXT output needs a single worksheet.
* The original file is never changed.

## Append / Sort / Columns / Rows – behaviour to know
* All four write a NEW file (xlsx, csv, tsv, txt); the source is never changed. Only the chosen worksheet is written unless "copy the other worksheets" is ticked (xlsx output, values only).
* If the plan changes nothing (already sorted, same column layout, no rows to delete/move/insert, no rows appended) Export stays disabled.
* Append: rows keep the base on top; appended columns not in the base are dropped, added or stop the run (your choice); mixed types become text and are reported. Duplicate skipping compares all columns as text against the base and earlier files only.
* Sort: stable; blank and whitespace-only cells count as blank; unreadable numbers/dates sort as blank and are counted. Natural sort uses Python for the key (fine for hundreds of thousands of rows).
* Columns: names are matched ignoring case; new names must be unique; fixed text columns are text.
* Rows: every row number is an ORIGINAL Excel row number (header = row 1). Deleting a row that is used as a move/insert position is an error, and a plan that deletes every row is rejected.

## Filter – behaviour to know
* Text rules ignore case and surrounding spaces unless "Aa" (case sensitive) is ticked.
* Empty cells never match positive rules; they do match "does not equal" / "does not contain".
* Numbers stored as text are compared as numbers when the typed value is a number ("1,500" counts as 1500).
* Dates: type 2024-03-31 or 31/03/2024 (day first). "Is one of" takes values separated by ; or new lines.
* Patterns use Rust regex syntax (no look-around). Invalid patterns/values are reported before anything runs.
* An output with no rows is not written; if nothing would be written, Export stays disabled.
* The sheet is held in memory while planning (200,000 rows filter in about a second).

## Worksheet operations – behaviour to know
* Edit mode builds a NEW workbook with openpyxl (formatting, widths, merged cells, formulas kept). Charts, shapes,
  slicers and pivot tables are not carried over; the plan warns when the source contains them.
* Formulas keep their text, but calculated values are stored only after the file is opened and saved in Excel
  (ExcelWorks's own reader shows them blank until then).
* Renaming updates formulas and defined names that refer to the sheet; references to deleted sheets become #REF!.
* Names are validated like Excel (max 31 characters, none of `[ ] : * ? / \`, unique ignoring case, not "History").
* .xls and CSV sources cannot be edited (convert to .xlsx); Combine works for them. Macros are kept for .xlsm.
* Combine reuses the merge rules (column matching, type unification) and can write XLSX/CSV/TSV/TXT.

## Merge – behaviour to know
* The plan reads every selected sheet (exact row counts, column layout, type conflicts) and writes nothing.
* Name matching ignores case and extra spaces; the first spelling seen is used for the output column. "Column names"
  (`old = new`, one per line) renames before matching so differently named columns can be joined.
* Position matching: the Nth column of each sheet is the Nth output column; names come from the first sheet.
* Mixed types in one column become text (warned); whole numbers mixed with decimals become decimals; date + date-time
  become date-time. Text columns such as ZIP codes keep leading zeros.
* Added columns (source file / sheet) get a numbered name if a data column already uses that name.
* An unreadable, empty or password-protected file is skipped and listed (or stops the merge, if chosen).
* The output never overwrites an input file; "keep existing" adds a number to the name.
* Merging holds all selected data in memory; the output is a new workbook (no source formatting/macros).

## Preview engine – behaviour to know
* Search: case-insensitive, literal (no regex); matches in ANY searched column; numbers/dates match by their text.
  The search scope is the currently visible columns.
* Column filter: plain text = contains; operators `= != > >= < <=`, `empty`, `nonempty`. Several filters = AND.
  Invalid input (e.g. `>abc` on a number column) is rejected with a message and changes nothing.
* Sort: text is case-insensitive, empty values last, stable. Clicking a header sorts that column only.
* Row numbers in the row header are the SOURCE row numbers, so they stay meaningful after sort/filter.
* `selected_row_ids()` returns source row numbers; `engine.rows_for_ids()` / `engine.view_frame()` give
  the rows for the next steps (execute on selection / on the filtered view).
* Changing search/filter/sort clears the selection (different rows are on screen).
* Invalid-value highlighting (`InvalidRule`: empty, pattern, numeric range, not numeric, custom) is visual only.
* Measured on Linux/offscreen with 1,000,000 rows: set data ≈ 0.01 s, search ≈ 0.08 s, sort ≈ 0.15 s;
  only the visible 256-row blocks are formatted.

## Known limits
* The preview keeps data in memory (compact Polars columns) and is capped at 1,000,000 rows; beyond that it is
  truncated and the status line says so. Operations will still process the whole file.
* Loading a big XLSX into the preview is limited by openpyxl read speed (tens of thousands of rows/second);
  it runs in a background job so the UI stays responsive. CSV is much faster.
* Search/filter/sort run on the UI thread (fast enough for 1M rows; revisit if much larger previews are allowed).
* Output is always a new workbook: source styles, charts, macros and formulas are not copied by reader/writer.
  Operations that must keep them (worksheet copy/rename, in-place replace) will use openpyxl later and say so in the UI.
* Formula cells are read as their last cached values; a workbook never calculated by Excel has none.
* XLSX sheets hold at most 1,048,576 rows: the writer continues on extra sheets or refuses, as configured.
* Integers longer than 15 digits and dates before 1900 are written as text (reported as warnings).
* A column mixing numbers and text is read as text; blank trailing rows are dropped.
* Password-protected workbooks are detected and reported, not opened.
* Not yet verified on Windows (tested on Linux offscreen; `.xls` read tested via a LibreOffice-converted file).
* Split loads the chosen worksheet fully into memory (compact columns); a very large sheet needs matching RAM.
* Split outputs are new workbooks (no formatting/macros) unless worksheet mode with "keep formatting" is used.
* Split works on one file at a time; ZIP archives must be extracted first (batch splitting arrives with Phase 4).
* The header "Filter this column…" action uses a small input dialog; everything else is dialog-free.

## Phase 5 Part C: Final Quality Pass – COMPLETE (2026-12-23)
Phase 5 is finished.
* `tools/make_samples.py`: deterministic dev-only sample generator (sales workbook and CSV, messy customers, updated customers, regions, four branch files, a messy-header workbook).
* `tests/test_end_to_end.py`: opens all 42 screens, loads the sample files into the 24 file-taking screens, runs real clean / dedupe / filter / sort / replace / merge / split / compare flows on them, and runs a saved workflow as an automation job over the `branches/` folder (run history and audit entry checked).
* `tests/test_packaging.py`: imports every module in app/core/database/services/ui/workers and `main`, checks third-party imports against `requirements.txt`, checks optional packages (python-calamine) are guarded, checks `resource_path` in source and frozen (`sys._MEIPASS`) modes, and that no module reads unbundled files via `__file__`.
* `tools/build_user_guide.py` generates `docs/USER_GUIDE.md` from the in-app help (`--check` mode); `tests/test_user_guide.py` keeps it current and covering every screen.
* `README.md` rewritten (features, run, test, sample data, data locations, layout).
* No bundled resource files exist (icons are inline SVG), so the PyInstaller build needs no data files beyond Qt plugins that PyInstaller collects itself.

## Phase 6: Windows Deployment – COMPLETE (2026-12-23)
All six phases are done; `APP_VERSION` is now **1.0.0**.
* `app/smoke.py` + `main.py --smoke-test [report.json]`: self test that runs inside the real (frozen or source) program with a throw-away data folder: libraries import, xlsx/csv write and read, a real merge, database open, all 42 screens created, both themes. Exit code 0/1 and a JSON report. `main.py --version` prints the version.
* `packaging/excelworks.spec`: PyInstaller one-folder, windowed, no UPX, icon and version info, all application packages collected explicitly (views load lazily), user guide bundled, unused heavy packages excluded (pandas, numpy, duckdb: in requirements but not imported by any code).
* `packaging/build.ps1`: preflight, tests, icon, version info, user guide, PyInstaller, smoke test of the built exe (fails the build on any problem), portable zip, Inno Setup installer when available.
* `packaging/installer.iss`: Inno Setup 6, per-user install without admin rights, Start menu and optional desktop shortcut, keeps or removes `%APPDATA%\ExcelWorks` on uninstall by asking the user.
* `tools/make_icon.py` (draws `packaging/excelworks.ico`, 16-256 px), `tools/make_version_info.py` (Windows file properties from `APP_VERSION`), `tools/release_check.py` (versions, icon, spec, installer, guide all agree).
* `docs/RELEASE_CHECKLIST.md`: build, clean-machine install tests, uninstall/upgrade, publish.
* `tests/test_deployment.py` (11 tests). Full suite: 859 passed.
* Verified in the Linux sandbox: a real PyInstaller 6.22 build of the spec succeeded (about 406 MB, dominated by PySide6 and the polars runtime) and the built program passed `--smoke-test` with `frozen: true`.

## Not verified / known limits
* `build.ps1`, the Inno Setup compile and the installer have **not been run** (no Windows, PowerShell or Inno Setup here); the Windows exe was not built. Follow `docs/RELEASE_CHECKLIST.md` on a Windows machine; the first Windows build may need small path or hidden-import fixes, which the smoke test will point to.
* The installer and exe are unsigned (SmartScreen may warn); signing needs a paid certificate.
* DuckDB is listed in the stack and requirements but no module uses it yet.

## Next step
None required: the project is feature complete. Suggested: run the Windows build and checklist, fix anything it finds, then plan optional extras (headless scheduled runner via Windows Task Scheduler, code signing, auto-update-free versioned releases).
