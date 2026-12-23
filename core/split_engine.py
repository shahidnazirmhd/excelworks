"""Split a worksheet or workbook into several files (no Qt imports).

Modes
  rows    a fixed number of data rows per file          (100,000 rows / 10,000 -> 10 files)
  parts   a fixed number of files with near-equal rows  (100,000 rows / 10 files -> 10,000 each)
  size    approximate target file size                  (estimated from a sample, see below)
  values  one file per distinct value / combination of values of one or more columns
  sheets  one file per worksheet, or N worksheets per file

Workflow: `plan_split()` reads the source and returns a `SplitPlan` (exact file names, row counts and
estimated sizes) WITHOUT touching the disk; `execute_split()` then writes it.

Execution is all-or-nothing:
  1. every part is written into a hidden staging folder inside the output folder,
  2. only when all parts are complete they are moved into place (existing files that are replaced
     are backed up first and restored if anything fails),
  3. cancelling, an error or a full disk therefore never leaves partial output behind.
The source file is never overwritten.

Honest limits
* Output files are NEW workbooks built from the data: cell formatting, formulas (their values are
  kept), macros and other workbook features are not copied. The one exception is "preserve
  formatting" in sheets mode, which copies the original workbook with openpyxl and removes the other
  worksheets (formulas that point at removed sheets will show #REF!; macros are kept for .xlsm;
  row counts are estimates; large workbooks load slowly and use a lot of memory).
* The sheet being split is loaded into memory (compact Polars columns) so the plan can be exact.
* Target-size splitting is an ESTIMATE (XLSX compression depends on the data); the result reports
  parts that ended up clearly above the target.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import shutil
import string
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from app.config import temp_dir
from app.constants import EXCEL_MAX_ROWS
from core.excel_reader import EXCEL_KINDS, TEXT_KINDS, FileReadError, file_kind, list_sheets, read_table, validate_source
from core.excel_writer import WriteResult, write_table, write_workbook
from core.file_manager import ensure_output_dir, resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

MODES = ("rows", "parts", "size", "values", "sheets")
FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
DEFAULT_PATTERNS = {"rows": "{name}_part{n:03d}", "parts": "{name}_part{n:03d}", "size": "{name}_part{n:03d}",
                    "values": "{name}_{value}", "sheets": "{name}_{sheet}"}
MAX_FILES_CEILING = 100_000
MAX_XLSX_DATA_ROWS = EXCEL_MAX_ROWS - 1       # one row is the header


class SplitConfigError(ValueError):
    """The options (or the data) do not allow this split. The message is written for end users."""


class SplitError(Exception):
    """Execution failed. The message is written for end users."""


# --------------------------------------------------------------------------- options
@dataclass
class SplitOptions:
    mode: str = "rows"
    output_dir: str = ""
    sheet: str | None = None                  # sheet to split (rows/parts/size/values); None = first
    rows_per_file: int = 10_000               # rows
    parts: int = 2                            # parts
    target_mb: float = 5.0                    # size
    columns: list[str] = field(default_factory=list)   # values
    sort_values: bool = False                 # values: sort groups instead of first-appearance order
    sheets: list[str] | None = None           # sheets: which sheets (None = all)
    sheets_per_file: int = 1                  # sheets
    preserve_formatting: bool = False         # sheets: copy the original workbook minus other sheets
    output_format: str = "xlsx"
    naming: str = ""                          # file-name pattern; blank = default for the mode
    use_subfolder: bool = True                # put files in <output_dir>/<source name>_split
    overwrite: str = "rename"                 # rename | overwrite | error
    has_header: bool = True
    max_files: int = 500                      # safety limit against runaway splits
    encoding: str = "utf-8-sig"               # CSV/TSV/TXT only

    def pattern(self) -> str:
        return self.naming.strip() or DEFAULT_PATTERNS.get(self.mode, "{name}_{n}")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SplitOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


# --------------------------------------------------------------------------- file-name patterns
class _PatternFormatter(string.Formatter):
    """str.format without attribute/index access, so a pattern can only insert the known tokens."""

    def get_field(self, field_name, args, kwargs):
        if "." in field_name or "[" in field_name:
            raise ValueError(f"'{field_name}' is not allowed; use plain placeholders such as {{name}}")
        return super().get_field(field_name, args, kwargs)


def pattern_tokens(mode: str, n_columns: int = 0) -> list[str]:
    tokens = ["name", "n", "count", "date", "rows"]
    if mode in ("rows", "parts", "size"):
        tokens += ["start", "end"]
    if mode == "values":
        tokens += ["value"] + [f"value{i}" for i in range(1, max(n_columns, 1) + 1)]
    if mode == "sheets":
        tokens += ["sheet"]
    return tokens


def render_pattern(pattern: str, tokens: dict, mode: str, n_columns: int = 0) -> str:
    try:
        return _PatternFormatter().vformat(pattern, (), tokens)
    except KeyError as exc:
        names = ", ".join("{" + t + "}" for t in pattern_tokens(mode, n_columns))
        raise SplitConfigError(f"Unknown placeholder {{{exc.args[0]}}} in the file name pattern. "
                               f"Available for this split: {names}") from None
    except (ValueError, IndexError, TypeError) as exc:
        raise SplitConfigError(f"The file name pattern is not valid: {exc}") from None


def validate_pattern(pattern: str, mode: str, n_columns: int = 0) -> None:
    dummy = {"name": "x", "n": 1, "count": 2, "date": "20240101", "rows": 1, "start": 1, "end": 1,
             "value": "v", "sheet": "s", **{f"value{i}": "v" for i in range(1, max(n_columns, 1) + 1)}}
    render_pattern(pattern, dummy, mode, n_columns)


def validate_options(opts: SplitOptions, kind: str) -> None:
    """Raise SplitConfigError for any option combination that cannot work (before reading any data)."""
    if opts.mode not in MODES:
        raise SplitConfigError(f"Unknown split mode '{opts.mode}'.")
    if opts.output_format.lower().lstrip(".") not in FORMATS:
        raise SplitConfigError("Choose an output format: XLSX, CSV, TSV or TXT.")
    if opts.overwrite not in POLICIES:
        raise SplitConfigError("The overwrite option must be rename, overwrite or error.")
    if not str(opts.output_dir).strip():
        raise SplitConfigError("Choose an output folder.")
    if not 1 <= int(opts.max_files) <= MAX_FILES_CEILING:
        raise SplitConfigError(f"The file limit must be between 1 and {MAX_FILES_CEILING:,}.")
    if opts.mode == "rows" and int(opts.rows_per_file) < 1:
        raise SplitConfigError("Rows per file must be at least 1.")
    if opts.mode == "parts" and int(opts.parts) < 1:
        raise SplitConfigError("The number of files must be at least 1.")
    if opts.mode == "size" and not float(opts.target_mb) > 0:
        raise SplitConfigError("The target size must be greater than zero.")
    if opts.mode == "values" and not [c for c in opts.columns if str(c).strip()]:
        raise SplitConfigError("Choose at least one column whose values decide the files.")
    if opts.mode == "sheets":
        if kind in TEXT_KINDS:
            raise SplitConfigError("CSV, TSV and TXT files contain a single table. Choose another split mode.")
        if int(opts.sheets_per_file) < 1:
            raise SplitConfigError("Worksheets per file must be at least 1.")
        fmt = opts.output_format.lower().lstrip(".")
        if fmt != "xlsx" and int(opts.sheets_per_file) != 1 and not opts.preserve_formatting:
            raise SplitConfigError("Only XLSX files can hold several worksheets. Use 1 worksheet per file "
                                   "or choose XLSX.")
    if opts.preserve_formatting:
        if opts.mode != "sheets":
            raise SplitConfigError("Preserving formatting is only available when splitting by worksheet.")
        if kind not in ("xlsx", "xlsm"):
            raise SplitConfigError("Preserving formatting needs an .xlsx or .xlsm source file.")
    validate_pattern(opts.pattern(), opts.mode, len([c for c in opts.columns if str(c).strip()]))


# --------------------------------------------------------------------------- plan / result types
@dataclass
class PlannedFile:
    index: int                    # 1-based
    name: str                     # file name including extension
    path: Path
    rows: int
    label: str                    # what the file contains, for the preview table
    start: int = 0                # rows/parts/size: offset of the first row in the sheet
    sheets: tuple[str, ...] = ()  # sheets mode
    est_bytes: int | None = None
    exists: bool = False          # a file with this name already exists
    will_overwrite: bool = False
    note: str = ""


@dataclass
class SplitPlan:
    source: Path
    options: SplitOptions
    folder: Path
    files: list[PlannedFile]
    total_rows: int
    sheet: str                    # sheet that is split ("" in sheets mode)
    columns: list[str]
    warnings: list[str] = field(default_factory=list)
    approximate: bool = False     # row counts / sizes are estimates
    conflicts: list[str] = field(default_factory=list)   # existing files, relevant for overwrite="error"
    source_size: int = 0
    source_mtime: float = 0.0
    _frames: dict[str, pl.DataFrame] | None = field(default=None, repr=False)
    _groups: pl.DataFrame | None = field(default=None, repr=False)   # values mode: keys + row indices

    def release(self) -> None:
        """Free the data held for execution (execute_split will then read the source again)."""
        self._frames = None
        self._groups = None

    @property
    def file_count(self) -> int:
        return len(self.files)

    def summary(self) -> str:
        approx = "about " if self.approximate else ""
        return (f"{self.file_count:,} file(s) • {approx}{self.total_rows:,} rows • "
                f"{self.options.output_format.upper()} • folder: {self.folder}")

    def to_rows(self) -> list[dict]:
        """Rows for a preview table."""
        out = []
        for f in self.files:
            if f.will_overwrite:
                status = "Overwrites existing file"
            elif f.note:
                status = f.note
            else:
                status = "New"
            out.append({"#": f.index, "file": f.name, "rows": f"{f.rows:,}" if not self.approximate else f"~{f.rows:,}",
                        "content": f.label, "size": _human(f.est_bytes) if f.est_bytes else "", "status": status})
        return out


@dataclass
class OutputFile:
    path: str
    rows: int
    bytes: int
    label: str


@dataclass
class SplitResult:
    folder: str
    files: list[OutputFile]
    warnings: list[str]


# --------------------------------------------------------------------------- helpers
def _human(n: int | float | None) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _move(src: Path, dst: Path) -> None:
    os.replace(src, dst)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _value_text(v) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        return "blank"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        v = v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    return sanitize_filename(str(v).strip().replace(":", "-"), fallback="blank", max_len=60)


def _label_value(v) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        return "(blank)"
    return str(v)


def _output_folder(opts: SplitOptions, src: Path) -> Path:
    base = Path(str(opts.output_dir).strip()).expanduser()
    if base.exists() and not base.is_dir():
        raise SplitConfigError(f"The output location is a file, not a folder: {base}")
    return base / sanitize_filename(f"{src.stem}_split") if opts.use_subfolder else base


def _resolve_columns(available: list[str], wanted: list[str]) -> list[str]:
    lowered = {c.lower(): c for c in available}
    resolved: list[str] = []
    for w in wanted:
        w = str(w).strip()
        if not w:
            continue
        hit = w if w in available else lowered.get(w.lower())
        if hit is None:
            raise SplitConfigError(f"Column '{w}' was not found. Available columns: {', '.join(available)}")
        if hit not in resolved:
            resolved.append(hit)
    return resolved


def _sheet_names(src: Path) -> list[str]:
    return [s.name for s in list_sheets(src)]


def _pick_sheet(names: list[str], wanted: str | None) -> str:
    if not wanted:
        return names[0]
    lowered = {n.lower(): n for n in names}
    hit = wanted if wanted in names else lowered.get(wanted.lower())
    if hit is None:
        raise SplitConfigError(f"Worksheet '{wanted}' was not found. Available worksheets: {', '.join(names)}")
    return hit


def _size_model(frame: pl.DataFrame, fmt: str, header: bool, encoding: str) -> tuple[int, float]:
    """(fixed overhead bytes, bytes per row) measured by really writing a sample in the output format."""
    step = max(1, frame.height // 2000)
    sample = frame.gather_every(step).head(2000)
    tag = uuid.uuid4().hex[:8]
    p0, p1 = temp_dir() / f"probe0_{tag}.{fmt}", temp_dir() / f"probe1_{tag}.{fmt}"
    try:
        write_table(frame.head(0), p0, fmt=fmt, policy="overwrite", header=header, encoding=encoding)
        write_table(sample, p1, fmt=fmt, policy="overwrite", header=header, encoding=encoding)
        overhead = p0.stat().st_size
        per_row = max((p1.stat().st_size - overhead) / max(sample.height, 1), 0.5)
        return overhead, per_row
    finally:
        for p in (p0, p1):
            p.unlink(missing_ok=True)


def _load_sheet(src: Path, sheet: str, opts: SplitOptions, ctx: JobContext, warnings: list[str]) -> pl.DataFrame:
    ctx.progress(3, f"Reading {src.name}…")
    frame = read_table(src, sheet, has_header=opts.has_header, ctx=ctx, warnings=warnings)
    if frame.height == 0:
        raise SplitConfigError("The worksheet has no data rows to split.")
    return frame


def _group_frame(frame: pl.DataFrame, columns: list[str], sort: bool) -> pl.DataFrame:
    """One row per distinct key: the key columns plus `__ix` (list of source row numbers)."""
    keys = []
    for c in columns:
        col = pl.col(c)
        if frame.schema[c] == pl.String:           # blank text counts as empty, same as null
            col = pl.when(col.str.strip_chars() == "").then(None).otherwise(col)
        keys.append(col.alias(c))
    grouped = (frame.select(keys).with_row_index("__ix").group_by(columns, maintain_order=True)
               .agg(pl.col("__ix")))
    return grouped.sort(columns, nulls_last=True, maintain_order=True) if sort else grouped


# --------------------------------------------------------------------------- planning
def plan_split(source: str | Path, options: SplitOptions, ctx: JobContext | None = None) -> SplitPlan:
    """Read the source and decide exactly which files `execute_split` will create. Writes nothing."""
    ctx = ctx or JobContext()
    src = validate_source(source)
    kind = file_kind(src)
    if kind == "zip":
        raise SplitConfigError("Split works on one workbook or text file at a time. Extract the ZIP first.")
    opts = SplitOptions.from_dict(options.to_dict())
    opts.output_format = opts.output_format.lower().lstrip(".")
    validate_options(opts, kind)
    stat = src.stat()
    folder = _output_folder(opts, src)
    warnings: list[str] = []
    if kind in EXCEL_KINDS and not opts.preserve_formatting:
        warnings.append("Output files are new workbooks: cell formatting, formulas (their values are kept), macros "
                        "and other workbook features are not copied.")

    plan = SplitPlan(src, opts, folder, [], 0, "", [], warnings, source_size=stat.st_size, source_mtime=stat.st_mtime)
    if opts.mode == "sheets":
        _plan_sheets(plan, src, kind, ctx)
    else:
        _plan_table(plan, src, ctx)
    _assign_names(plan, src)
    if plan.file_count > opts.max_files:
        raise SplitConfigError(f"This split would create {plan.file_count:,} files; the limit is {opts.max_files:,}. "
                               "Raise 'Maximum number of files' in the options if you really want this many.")
    return plan


def _row_chunks(plan: SplitPlan, sizes: list[int], total: int, label_prefix: str = "rows") -> None:
    start = 0
    for i, n in enumerate(sizes, start=1):
        plan.files.append(PlannedFile(i, "", Path(), n, f"{label_prefix} {start + 1:,}–{start + n:,}", start=start))
        start += n
    assert start == total


def _plan_table(plan: SplitPlan, src: Path, ctx: JobContext) -> None:
    opts = plan.options
    kind_names = _sheet_names(src)
    sheet = _pick_sheet(kind_names, opts.sheet)
    frame = _load_sheet(src, sheet, opts, ctx, plan.warnings)
    total = frame.height
    plan.sheet, plan.total_rows, plan.columns = sheet, total, list(frame.columns)
    plan._frames = {sheet: frame}
    cap = MAX_XLSX_DATA_ROWS if opts.output_format == "xlsx" else None
    model: tuple[int, float] | None = None
    try:
        model = _size_model(frame, opts.output_format, opts.has_header, opts.encoding)
    except Exception:  # noqa: BLE001 - size estimates are informational; never block a split
        model = None

    if opts.mode in ("rows", "size"):
        if opts.mode == "rows":
            per = int(opts.rows_per_file)
        else:
            plan.approximate = True
            target = float(opts.target_mb) * 1024 * 1024
            overhead, per_row = model or (0, 100.0)
            per = int((target - overhead) / per_row)
            if per < 1:
                per = 1
                plan.warnings.append("The target size is smaller than a single row plus the file overhead; "
                                     "each file will hold one row.")
            plan.warnings.append("Target size is an estimate (measured on a sample of your data); real file sizes "
                                 "can differ by 10–20%.")
        if cap and per > cap:
            plan.warnings.append(f"Rows per file was reduced to {cap:,}, the most an Excel worksheet can hold.")
            per = cap
        per = max(1, min(per, total))
        count = math.ceil(total / per)
        _guard_count(count, opts)
        sizes = [per] * (count - 1) + [total - per * (count - 1)]
        _row_chunks(plan, sizes, total)
    elif opts.mode == "parts":
        parts = min(int(opts.parts), total)
        if parts < int(opts.parts):
            plan.warnings.append(f"Only {total:,} rows are available, so {parts:,} file(s) will be created.")
        if cap and math.ceil(total / parts) > cap:
            parts = math.ceil(total / cap)
            plan.warnings.append(f"More files are needed ({parts:,}) because an Excel worksheet holds at most {cap:,} rows.")
        _guard_count(parts, opts)
        base, rem = divmod(total, parts)
        _row_chunks(plan, [base + (1 if i < rem else 0) for i in range(parts)], total)
    else:  # values
        cols = _resolve_columns(list(frame.columns), list(opts.columns))
        groups = _group_frame(frame, cols, opts.sort_values)
        _guard_count(groups.height, opts)
        plan._groups = groups
        plan.columns = list(frame.columns)
        keys = groups.select(cols).rows()
        counts = groups.get_column("__ix").list.len().to_list()
        for i, (key, n) in enumerate(zip(keys, counts), start=1):
            label = "; ".join(f"{c} = {_label_value(v)}" for c, v in zip(cols, key))
            pf = PlannedFile(i, "", Path(), n, label)
            pf.sheets = tuple(_value_text(v) for v in key)       # reused to carry the name tokens
            plan.files.append(pf)
        if cap and any(f.rows > cap for f in plan.files):
            plan.warnings.append("Some groups have more rows than one Excel worksheet holds; their data continues "
                                 "on extra worksheets inside the same file.")
    if model:
        overhead, per_row = model
        for f in plan.files:
            f.est_bytes = int(overhead + per_row * f.rows)


def _guard_count(count: int, opts: SplitOptions) -> None:
    if count > opts.max_files:
        raise SplitConfigError(f"This split would create {count:,} files; the limit is {opts.max_files:,}. "
                               "Raise 'Maximum number of files' in the options if you really want this many.")


def _plan_sheets(plan: SplitPlan, src: Path, kind: str, ctx: JobContext) -> None:
    opts = plan.options
    infos = list_sheets(src)
    names = [s.name for s in infos]
    chosen = names if not opts.sheets else [_pick_sheet(names, n) for n in opts.sheets]
    chosen = list(dict.fromkeys(chosen))
    rows: dict[str, int] = {}
    frames: dict[str, pl.DataFrame] = {}
    if opts.preserve_formatting:
        plan.approximate = True
        for s in infos:
            if s.name in chosen:
                rows[s.name] = max((s.rows or 1) - 1, 0)
        plan.warnings.append("Formatting is preserved by copying the original workbook and removing the other "
                             "worksheets. Row counts are estimates, formulas that refer to removed worksheets will "
                             "show #REF!, and large workbooks load slowly. Macros are kept for .xlsm files.")
    else:
        for i, name in enumerate(chosen):
            ctx.progress(3 + 20 * i / max(len(chosen), 1), f"Reading worksheet {name}…")
            try:
                frame = read_table(src, name, has_header=opts.has_header, ctx=ctx, warnings=plan.warnings)
            except FileReadError as exc:
                plan.warnings.append(f"Worksheet '{name}' was skipped: {exc}")
                continue
            frames[name] = frame
            rows[name] = frame.height
        chosen = [n for n in chosen if n in rows]
        plan._frames = frames
    if not chosen:
        raise SplitConfigError("None of the selected worksheets contains data that can be split.")
    plan.total_rows = sum(rows.values())
    size = int(opts.sheets_per_file)
    for i in range(0, len(chosen), size):
        group = tuple(chosen[i:i + size])
        label = "Worksheet: " + group[0] if len(group) == 1 else "Worksheets: " + ", ".join(group)
        plan.files.append(PlannedFile(len(plan.files) + 1, "", Path(), sum(rows[g] for g in group), label,
                                      sheets=group))


def _assign_names(plan: SplitPlan, src: Path) -> None:
    """Fill in unique file names/paths and the exists/overwrite flags."""
    opts = plan.options
    ext = src.suffix.lower() if opts.preserve_formatting else "." + opts.output_format
    pattern, count = opts.pattern(), plan.file_count
    cols = [c for c in opts.columns if str(c).strip()]
    today = dt.date.today().strftime("%Y%m%d")
    stem = sanitize_filename(src.stem)
    used: set[str] = set()
    varying = False
    for f in plan.files:
        tokens = {"name": stem, "n": f.index, "count": count, "date": today, "rows": f.rows}
        if opts.mode in ("rows", "parts", "size"):
            tokens.update(start=f.start + 1, end=f.start + f.rows)
        elif opts.mode == "values":
            parts = list(f.sheets)
            tokens["value"] = "_".join(parts) if parts else "blank"
            tokens.update({f"value{i}": p for i, p in enumerate(parts, start=1)})
        else:
            tokens["sheet"] = "_".join(f.sheets)
        base = sanitize_filename(render_pattern(pattern, tokens, opts.mode, len(cols)), fallback="output", max_len=140)
        candidate, k = base, 1
        while True:
            fname = candidate + ext
            path = plan.folder / fname
            taken = fname.lower() in used or _same_file(path, src) or (opts.overwrite == "rename" and path.exists())
            if not taken:
                break
            k += 1
            candidate = f"{base}_{k}"
        if candidate != base:
            f.note = "Renamed: name already in use"
            varying = True
        used.add(fname.lower())
        f.name, f.path = fname, path
        f.exists = path.exists()
        f.will_overwrite = f.exists and opts.overwrite == "overwrite"
        if f.exists and opts.overwrite == "error":
            plan.conflicts.append(fname)
    if varying and count > 1:
        plan.warnings.append("Some file names were already taken (or identical), so numbers were added to keep them unique.")
    if plan.conflicts:
        plan.warnings.append(f"{len(plan.conflicts)} file(s) already exist and the overwrite option is set to "
                             "'error': the split will not start until you change the option or the folder.")
    # a pattern that gives every file the same name only works through the numbering above: say so
    if count > 1 and len({render_pattern(pattern, {"name": stem, "n": 1, "count": count, "date": today, "rows": 0,
                                                    "start": 1, "end": 1, "value": "v", "sheet": "s",
                                                    **{f"value{i}": "v" for i in range(1, 9)}}, opts.mode, len(cols)),
                          render_pattern(pattern, {"name": stem, "n": 2, "count": count, "date": today, "rows": 0,
                                                    "start": 2, "end": 2, "value": "w", "sheet": "t",
                                                    **{f"value{i}": "w" for i in range(1, 9)}}, opts.mode, len(cols))}) == 1:
        plan.warnings.append("The file name pattern has no placeholder that differs between files "
                             "(for example {n}); numbers were appended automatically.")


def plan_job(ctx: JobContext, source: str | Path, options: SplitOptions) -> JobResult:
    """Background-job wrapper: the plan is returned in `result.data`."""
    plan = plan_split(source, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.total_rows, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def _write_part(frames: dict[str, pl.DataFrame], path: Path, opts: SplitOptions, ctx: JobContext) -> WriteResult:
    if opts.output_format == "xlsx":
        return write_workbook(frames, path, policy="overwrite", header=opts.has_header, overflow="sheets", ctx=ctx)
    (frame,) = frames.values()
    return write_table(frame, path, fmt=opts.output_format, policy="overwrite", header=opts.has_header,
                       encoding=opts.encoding, ctx=ctx)


def _write_preserved(src: Path, keep: tuple[str, ...], dest: Path) -> None:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(src, keep_vba=src.suffix.lower() == ".xlsm")
        for name in list(wb.sheetnames):
            if name not in keep:
                del wb[name]
        wb.active = 0
        wb.save(dest)
    except (OSError, KeyError, ValueError) as exc:
        raise SplitError(f"The worksheet(s) {', '.join(keep)} could not be copied with their formatting: {exc}") from exc


def _frames_for_execution(plan: SplitPlan, ctx: JobContext) -> tuple[dict[str, pl.DataFrame], pl.DataFrame | None]:
    """The snapshot cached by planning, or a fresh read (only if the source is unchanged)."""
    if plan._frames is not None or plan.options.preserve_formatting:
        return plan._frames or {}, plan._groups
    st = plan.source.stat()
    if st.st_size != plan.source_size or st.st_mtime != plan.source_mtime:
        raise SplitError("The source file changed after the plan was made. Create the plan again.")
    fresh = plan_split(plan.source, plan.options, ctx)
    if [f.name for f in fresh.files] != [f.name for f in plan.files] or fresh.total_rows != plan.total_rows:
        raise SplitError("The source data no longer matches the plan. Create the plan again.")
    return fresh._frames or {}, fresh._groups


def _check_disk(folder: Path, plan: SplitPlan) -> None:
    needed = sum(f.est_bytes or 0 for f in plan.files) or plan.source_size
    probe = folder if folder.exists() else next((p for p in folder.parents if p.exists()), Path.home())
    free = shutil.disk_usage(probe).free
    if free < needed * 1.1 + 10 * 1024 * 1024:
        raise SplitError(f"Not enough free disk space: about {_human(needed)} are needed, {_human(free)} are free.")


def execute_split(ctx: JobContext, plan: SplitPlan) -> JobResult:
    """Write the planned files. All-or-nothing: see the module docstring."""
    opts, src, folder = plan.options, plan.source, plan.folder
    if plan.conflicts and opts.overwrite == "error":
        raise FileExistsError("These files already exist: " + ", ".join(plan.conflicts[:5])
                              + (" …" if len(plan.conflicts) > 5 else ""))
    if not plan.files:
        raise SplitError("The plan contains no files.")
    frames, groups = _frames_for_execution(plan, ctx)
    _check_disk(folder, plan)

    new_dirs = [d for d in [folder, *folder.parents] if not d.exists()]   # folders this job creates
    ensure_output_dir(folder)
    staging = folder / f".ew_split_{uuid.uuid4().hex[:8]}"
    staging.mkdir()
    warnings = list(plan.warnings)
    staged: list[tuple[PlannedFile, Path, int]] = []
    committed: list[tuple[Path, Path | None]] = []
    outputs: list[OutputFile] = []
    try:
        weight = max(plan.total_rows, 1)
        done = 0
        for f in plan.files:
            ctx.check_cancelled()
            ctx.progress(5 + 85 * done / weight, f"Writing {f.name} ({f.index} of {plan.file_count})")
            dest = staging / f.name
            if opts.preserve_formatting:
                _write_preserved(src, f.sheets, dest)
                rows = f.rows
            else:
                if opts.mode == "sheets":
                    part = {n: frames[n] for n in f.sheets}
                else:
                    (sheet, frame), = frames.items()
                    if opts.mode == "values":
                        idx = groups.get_column("__ix")[f.index - 1]
                        part = {sheet: frame.select(pl.all().gather(idx))}
                    else:
                        part = {sheet: frame.slice(f.start, f.rows)}
                result = _write_part(part, dest, opts, ctx)
                rows = result.rows
                warnings += [f"{f.name}: {w}" for w in result.warnings]
            staged.append((f, dest, rows))
            done += f.rows

        ctx.progress(92, "Moving files into place…")
        for k, (f, tmp, rows) in enumerate(staged):     # commit: no cancel checks, renames are quick
            final = resolve_output_path(folder / f.name, opts.overwrite, protected=[src])
            backup: Path | None = None
            if final.exists():
                backup = staging / f"backup_{k}"
                _move(final, backup)
            try:
                _move(tmp, final)
            except BaseException:
                if backup is not None:
                    _move(backup, final)
                raise
            committed.append((final, backup))
            outputs.append(OutputFile(str(final), rows, final.stat().st_size, f.label))
    except BaseException:
        for final, backup in reversed(committed):        # undo: remove new files, restore replaced ones
            try:
                final.unlink(missing_ok=True)
                if backup is not None and backup.exists():
                    _move(backup, final)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)
        for d in new_dirs:                                # deepest first; only ever removes empty folders
            try:
                d.rmdir()
            except OSError:
                break
        raise
    shutil.rmtree(staging, ignore_errors=True)

    if opts.mode == "size":
        target = float(opts.target_mb) * 1024 * 1024
        over = [o for o in outputs[:-1] if o.bytes > target * 1.15]
        if over:
            biggest = max(o.bytes for o in over)
            warnings.append(f"{len(over)} file(s) are more than 15% above the target size (largest {_human(biggest)}, "
                            f"target {_human(target)}). Use a smaller target for tighter files.")
    ctx.progress(100, "Done")
    names = ", ".join(Path(o.path).name for o in outputs[:3]) + (" …" if len(outputs) > 3 else "")
    return JobResult(records=sum(o.rows for o in outputs) if opts.mode != "sheets" else plan.total_rows,
                     output_files=[o.path for o in outputs],
                     summary=f"Created {len(outputs)} file(s) in {folder} ({names})",
                     data=SplitResult(str(folder), outputs, warnings))


def run_split(ctx: JobContext, source: str | Path, options: SplitOptions) -> JobResult:
    """Plan and execute in one step (used by batch jobs and workflows)."""
    plan = plan_split(source, options, ctx)
    try:
        return execute_split(ctx, plan)
    finally:
        plan.release()
