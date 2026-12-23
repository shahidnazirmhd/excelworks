"""File Batch Processing: run ONE saved configuration of a single-table operation over MANY files.

Settings come from the operation screens ("Save these settings" on the Configure page of Data Cleaning, Sort Data, Data
Validation, Standardization, ...). The batch applies exactly the same engine that the screen uses, one file at a time:

  plan     checks every file (readable? worksheet present? how many rows?) and runs the real operation on the FIRST
           usable file without writing anything, so mistakes in the settings (a column that does not exist, ...) show up
           before 100 files are processed. Nothing is written.
  execute  for each file: read -> apply the operation -> write a NEW file (never the original). A file that does not fit
           the settings, is damaged, locked, or would not change is reported and skipped; the rest continue
           (or stop at the first problem if chosen). A "Batch report" workbook lists what happened to every file.

Output names follow the operation (<file>_cleaned.xlsx, <file>_sorted.xlsx ...). Two input files that would produce the
same output name never overwrite each other inside one batch.
"""
from __future__ import annotations

import datetime as dt
import importlib
import logging
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core import excel_reader as rd
from core import table_ops as t
from core.excel_writer import WriteError, write_workbook
from core.job import JobContext, JobResult, OperationCancelled

log = logging.getLogger(__name__)

FORMATS = ("", "xlsx", "csv", "tsv", "txt")          # "" = the format saved in the settings
POLICIES = ("rename", "overwrite", "error")


@dataclass(frozen=True)
class BatchOp:
    id: str
    label: str
    module: str
    options: str
    plan: str


# Every single-table operation whose engine is `plan_x(source, options, ctx) -> TablePlan`. Append Data (needs several
# files), Merge, Split, Compare, Reconcile and the other multi-file tools are not part of a batch.
OPERATIONS: dict[str, BatchOp] = {op.id: op for op in (
    BatchOp("data_cleaning", "Data Cleaning", "core.cleaning_engine", "CleaningOptions", "plan_cleaning"),
    BatchOp("type_conversion", "Data Type Conversion", "core.typeconv_engine", "TypeConvOptions", "plan_conversion"),
    BatchOp("text_transform", "Text Transformation", "core.textops_engine", "TextOpsOptions", "plan_textops"),
    BatchOp("date_transform", "Date Transformation", "core.dateops_engine", "DateOpsOptions", "plan_dateops"),
    BatchOp("formula_ops", "Formula Operations", "core.formula_engine", "FormulaOptions", "plan_formulas"),
    BatchOp("lookup_join", "Lookup and Join", "core.lookup_engine", "LookupOptions", "plan_lookup"),
    BatchOp("group_aggregate", "Group and Aggregate", "core.group_engine", "GroupOptions", "plan_group"),
    BatchOp("pivot_unpivot", "Pivot and Unpivot", "core.pivot_engine", "PivotOptions", "plan_pivot"),
    BatchOp("data_validation", "Data Validation", "core.validation_engine", "ValidationOptions", "plan_validation"),
    BatchOp("master_data", "Master Data Comparison", "core.master_engine", "MasterOptions", "plan_master"),
    BatchOp("data_standardization", "Data Standardization", "core.standard_engine", "StandardOptions",
            "plan_standard"),
    BatchOp("sort_data", "Sort Data", "core.sort_engine", "SortOptions", "plan_sort"),
    BatchOp("column_ops", "Column Operations", "core.column_engine", "ColumnOptions", "plan_columns"),
    BatchOp("row_ops", "Row Operations", "core.row_engine", "RowOptions", "plan_rows"),
)}


class BatchConfigError(ValueError):
    """The batch settings cannot be used. The message is written for end users."""


class BatchError(Exception):
    """The batch failed. The message is written for end users."""


@dataclass
class BatchOptions:
    operation: str = ""
    settings: dict = field(default_factory=dict)        # the saved options of that operation (CommonOptions.to_dict)
    template: str = ""                                  # name of the saved settings, for the history and the report
    sheet: str = ""                                     # blank = the first worksheet of every file
    output_format: str = ""                             # blank = as saved in the settings
    output_dir: str = ""
    overwrite: str = "rename"
    on_error: str = "continue"                          # continue | stop
    write_report: bool = True

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "BatchOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def operation_for(op_id: str) -> BatchOp:
    op = OPERATIONS.get(op_id)
    if op is None:
        raise BatchConfigError("Choose an operation for the batch.")
    return op


def validate_options(o: BatchOptions) -> BatchOp:
    op = operation_for(o.operation)
    if not isinstance(o.settings, dict) or not o.settings:
        raise BatchConfigError("Choose the saved settings to apply. Save them first with 'Save these settings' on the "
                               f"{op.label} screen.")
    if (o.output_format or "") not in FORMATS:
        raise BatchConfigError("Output format: leave blank or use xlsx, csv, tsv or txt.")
    if o.overwrite not in POLICIES:
        raise BatchConfigError("The overwrite option must be rename, overwrite or error.")
    if o.on_error not in ("continue", "stop"):
        raise BatchConfigError("On a problem: continue or stop.")
    if not (o.output_dir or "").strip():
        raise BatchConfigError("Choose an output folder.")
    return op


def file_options(o: BatchOptions, op: BatchOp | None = None) -> t.CommonOptions:
    """The engine options for one file: the saved settings with the batch's own sheet and output choices."""
    op = op or operation_for(o.operation)
    cls = getattr(importlib.import_module(op.module), op.options)
    try:
        opts = cls.from_dict(dict(o.settings))
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise BatchConfigError(f"The saved settings could not be read for {op.label} ({exc}). Save them again from "
                               "the operation screen.") from exc
    opts.sheet = o.sheet.strip() or None
    opts.output_name = ""                      # every file gets its own name
    opts.output_dir = o.output_dir
    opts.overwrite = o.overwrite
    if o.output_format:
        opts.output_format = o.output_format
    return opts


def _plan_fn(op: BatchOp):
    return getattr(importlib.import_module(op.module), op.plan)


# --------------------------------------------------------------------------- plan
@dataclass
class BatchItem:
    source: Path
    status: str = "Ready"          # Ready | Problem
    message: str = ""
    sheet: str = ""
    rows: int | None = None


@dataclass
class BatchPlan:
    options: BatchOptions
    op: BatchOp
    items: list[BatchItem]
    summary: str
    warnings: list[str] = field(default_factory=list)
    test_file: str = ""
    test_plan: t.TablePlan | None = None
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)

    @property
    def ready(self) -> list[BatchItem]:
        return [i for i in self.items if i.status == "Ready"]

    @property
    def can_run(self) -> bool:
        return bool(self.ready)

    @property
    def preview(self) -> pl.DataFrame | None:
        return self.test_plan.preview if self.test_plan is not None else None

    @property
    def sources(self) -> list[Path]:
        return [i.source for i in self.ready]

    def release(self) -> None:
        if self.test_plan is not None:
            self.test_plan.release()


@dataclass
class BatchFileResult:
    source: str
    status: str                    # Done | Skipped | Failed
    rows_in: int = 0
    rows_out: int = 0
    output: str = ""
    message: str = ""


@dataclass
class BatchResult:
    files: list[BatchFileResult]
    warnings: list[str]
    report: str = ""

    def count(self, status: str) -> int:
        return sum(1 for f in self.files if f.status == status)

    @property
    def done(self) -> int:
        return self.count("Done")

    @property
    def skipped(self) -> int:
        return self.count("Skipped")

    @property
    def failed(self) -> int:
        return self.count("Failed")


_USER_ERRORS = (t.TableOpConfigError, t.TableOpError, rd.FileReadError, WriteError, FileExistsError, OSError, ValueError)


def _message(exc: Exception) -> str:
    if isinstance(exc, _USER_ERRORS):
        return str(exc) or exc.__class__.__name__
    return f"Unexpected problem ({exc.__class__.__name__}). The file was skipped."


def _fingerprint(paths: list[Path]) -> dict[str, tuple[int, float]]:
    out = {}
    for p in paths:
        st = p.stat()
        out[str(p)] = (st.st_size, st.st_mtime)
    return out


def plan_batch(files: list[str | Path], options: BatchOptions, ctx: JobContext | None = None) -> BatchPlan:
    ctx = ctx or JobContext()
    op = validate_options(options)
    if not files:
        raise BatchConfigError("Choose at least one file.")
    probe = file_options(options, op)
    t.validate_common(probe)
    out_dir = Path(options.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise BatchConfigError(f"The output location is a file, not a folder: {out_dir}")
    items: list[BatchItem] = []
    seen: set[str] = set()
    paths = []
    for raw in files:
        p = Path(raw)
        if str(p).lower() not in seen:
            seen.add(str(p).lower())
            paths.append(p)
    for n, p in enumerate(paths):
        ctx.check_cancelled()
        ctx.progress(5 + 40 * n / max(1, len(paths)), f"Checking {p.name}…")
        item = BatchItem(p)
        items.append(item)
        try:
            src = t.check_source(p)
            infos = rd.list_sheets(src)
            names = [s.name for s in infos]
            item.sheet = t.pick_sheet(names, options.sheet.strip() or None)
            info = next(s for s in infos if s.name == item.sheet)
            item.rows = max(0, (info.rows or 1) - (1 if probe.has_header else 0))
        except (t.TableOpConfigError, rd.FileReadError) as exc:
            item.status, item.message = "Problem", str(exc)
    plan_fn = _plan_fn(op)
    test_plan: t.TablePlan | None = None
    test_file = ""
    first_error = ""
    tried = 0
    for item in items:
        if item.status != "Ready" or tried >= 5:
            continue
        tried += 1
        ctx.progress(50, f"Testing the settings on {item.source.name}…")
        try:
            test_plan = plan_fn(item.source, file_options(options, op), ctx.child())
            test_file = item.source.name
            break
        except OperationCancelled:
            raise
        except BatchConfigError:
            raise
        except Exception as exc:                        # noqa: BLE001 - reported per file, never a crash
            item.status, item.message = "Problem", _message(exc)
            first_error = first_error or f"{item.source.name}: {item.message}"
    ready = [i for i in items if i.status == "Ready"]
    if not ready:
        why = first_error or next((f"{i.source.name}: {i.message}" for i in items if i.message), "")
        raise BatchConfigError("None of the chosen files can be used with these settings. " + why)
    warnings: list[str] = []
    if test_plan is not None:
        warnings.append(f"The preview comes from {test_file}. The other files are checked when they run; a file that "
                        "does not fit the settings is skipped and listed in the report.")
        warnings.extend(test_plan.warnings[:5])
        if not test_plan.can_run and not test_plan.conflict:
            warnings.append(f"With these settings {test_file} would not change"
                            + (f" ({test_plan.blocked})" if test_plan.blocked else "")
                            + ". Files that do not change are skipped.")
    bad = len(items) - len(ready)
    summary = (f"{op.label}: {len(ready)} of {len(items)} file(s) will be processed"
               + (f" • {bad} with a problem" if bad else "")
               + (f" • settings: {options.template}" if options.template else ""))
    plan = BatchPlan(options, op, items, summary, warnings, test_file if test_plan is not None else "", test_plan,
                     _fingerprint([i.source for i in ready]))
    ctx.progress(100, "Plan ready")
    return plan


def plan_job(ctx: JobContext, files: list[str | Path], options: BatchOptions) -> JobResult:
    plan = plan_batch(files, options, ctx)
    return JobResult(records=len(plan.ready), summary=plan.summary, data=plan)


# --------------------------------------------------------------------------- execute
def _dedupe(path: Path, used: set[str]) -> Path:
    final, k = path, 2
    while str(final).lower() in used:
        final = path.with_name(f"{path.stem} ({k}){path.suffix}")
        k += 1
    used.add(str(final).lower())
    return final


def _report_frame(files: list[BatchFileResult]) -> pl.DataFrame:
    return pl.DataFrame({
        "File": [Path(f.source).name for f in files], "Folder": [str(Path(f.source).parent) for f in files],
        "Result": [f.status for f in files], "Rows in": [f.rows_in for f in files],
        "Rows out": [f.rows_out for f in files], "New file": [Path(f.output).name if f.output else "" for f in files],
        "Message": [f.message for f in files]},
        schema={"File": pl.Utf8, "Folder": pl.Utf8, "Result": pl.Utf8, "Rows in": pl.Int64, "Rows out": pl.Int64,
                "New file": pl.Utf8, "Message": pl.Utf8})


def execute_batch(ctx: JobContext, plan: BatchPlan) -> JobResult:
    o, op = plan.options, plan.op
    ready = plan.ready
    if not ready:
        raise BatchError("There is no file to process.")
    for p, (size, mtime) in plan.fingerprints.items():
        try:
            st = Path(p).stat()
        except OSError as exc:
            raise BatchError(f"{Path(p).name} is no longer available. Create the plan again.") from exc
        if (st.st_size, st.st_mtime) != (size, mtime):
            raise BatchError(f"{Path(p).name} changed after the plan was made. Create the plan again.")
    plan.release()
    out_dir = Path(o.output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_fn = _plan_fn(op)
    protected = [i.source for i in ready]
    results: list[BatchFileResult] = []
    outputs: list[str] = []
    used: set[str] = set()
    warnings: list[str] = []
    stopped = False
    for n, item in enumerate(ready):
        ctx.check_cancelled()
        base = 5 + 88 * n / len(ready)
        span = 88 / len(ready)
        ctx.progress(base, f"{op.label}: {item.source.name} ({n + 1} of {len(ready)})…")
        child = ctx.child(lambda pct, msg, b=base, s=span, nm=item.source.name:
                          ctx.progress(b + s * pct / 100, f"{nm}: {msg}" if msg else nm))
        res = BatchFileResult(str(item.source), "Done")
        try:
            tp = plan_fn(item.source, file_options(o, op), child)
            res.rows_in = tp.rows_in
            if tp.blocked:
                res.status, res.message = "Skipped", tp.blocked
            elif not tp.changed:
                res.status, res.message = "Skipped", "Nothing to change in this file."
            elif tp.conflict:
                res.status, res.message = "Failed", f"{tp.output_path.name} already exists and the option is 'stop'."
            else:
                tp.output_path = _dedupe(tp.output_path, used)
                done = t.execute_plan(child, tp)
                r = done.data
                res.rows_out, res.output = r.rows, r.path
                outputs.append(r.path)
                warnings.extend(f"{item.source.name}: {w}" for w in r.warnings
                                if not w.startswith("The output is a new workbook"))
                tp.release()
        except OperationCancelled:
            raise
        except BatchConfigError:
            raise
        except Exception as exc:                        # noqa: BLE001 - one bad file never stops the batch
            res.status, res.message = "Failed", _message(exc)
            if not isinstance(exc, _USER_ERRORS):
                log.exception("Batch: unexpected error in %s", op.id)
        results.append(res)
        if res.status == "Failed" and o.on_error == "stop":
            stopped = True
            break
    for item in plan.items:
        if item.status == "Problem":
            results.append(BatchFileResult(str(item.source), "Failed", message=item.message))
    if stopped:
        warnings.append("Stopped at the first problem: the remaining files were not processed.")
        done_paths = {r.source for r in results}
        for item in ready:
            if str(item.source) not in done_paths:
                results.append(BatchFileResult(str(item.source), "Skipped", message="Not processed (stopped earlier)."))
    data = BatchResult(results, warnings)
    if o.write_report:
        try:
            stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M%S")
            info = pl.DataFrame({"Item": ["Operation", "Saved settings", "Files processed", "Skipped", "Failed", "Created"],
                                 "Value": [op.label, o.template or "(unnamed)", str(data.done), str(data.skipped),
                                           str(data.failed), stamp]})
            rep = write_workbook({"Files": _report_frame(results), "Summary": info}, out_dir / f"Batch report {stamp}.xlsx",
                                 policy="rename", protected=protected)
            data.report = str(rep.path)
        except (WriteError, OSError) as exc:
            warnings.append(f"The batch report could not be written: {exc}")
    if not data.done:
        first = next((f.message for f in results if f.message), "")
        raise BatchError(f"No file was processed. {first}".strip())
    ctx.progress(100, "Done")
    summary = (f"{op.label}: {data.done} of {len(results)} file(s) processed"
               + (f" • {data.skipped} skipped" if data.skipped else "")
               + (f" • {data.failed} failed" if data.failed else ""))
    files_out = outputs + ([data.report] if data.report else [])
    return JobResult(records=sum(f.rows_out for f in results), output_files=files_out, summary=summary, data=data)


execute_job = execute_batch


def run_batch(ctx: JobContext, files: list[str | Path], options: BatchOptions) -> JobResult:
    plan = plan_batch(files, options, ctx)
    return execute_batch(ctx, plan)
