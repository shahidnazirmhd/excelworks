"""Filter and Extract (no Qt imports): keep the rows that match rules on one or more columns.

Rules are combined with AND ("all") or OR ("any"). Matching rows and/or the remaining rows can be written to
separate files or to two worksheets of one workbook, optionally with only some of the columns.

Plan-then-execute: `plan_filter()` reads the sheet and reports exact counts (total, matching, non-matching, how
many rows each rule matches on its own) plus a sample of the result; it writes nothing. `execute_filter()` writes
all files into a hidden staging folder first and moves them into place when all are complete, so a cancel or an
error never leaves partial output behind (replaced files are restored).

Rule semantics
* Text comparisons ignore case and surrounding spaces unless "case sensitive" is ticked.
* Empty cells never match a positive rule (equals, contains, greater than, ...); they DO match the negative
  rules (not equal, does not contain), exactly like "everything that is not X".
* Numbers/dates are compared as numbers/dates. Numbers stored as text are compared as numbers when the value
  you type is a number. Dates are typed as 2024-03-31 or 31/03/2024 (day first).
* "is one of" takes a list separated by semicolons or new lines.
* Regular expressions use Rust regex syntax (no look-around).
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core.excel_reader import FileReadError, file_kind, list_sheets, read_table, validate_source
from core.excel_writer import write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

OPERATORS: dict[str, str] = {
    "equals": "equals", "not_equals": "does not equal", "contains": "contains", "not_contains": "does not contain",
    "starts_with": "starts with", "ends_with": "ends with", "in_list": "is one of", "regex": "matches pattern",
    "gt": "is greater than", "gte": "is at least", "lt": "is less than", "lte": "is at most",
    "between": "is between", "empty": "is empty", "not_empty": "is not empty",
}
NO_VALUE = {"empty", "not_empty"}
FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
MATCH_SHEET, REST_SHEET = "Matching", "Non-matching"
SAMPLE_ROWS = 1000


class FilterConfigError(ValueError):
    """The rules/options do not work with this data. The message is written for end users."""


class FilterError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class FilterRule:
    column: str
    op: str = "equals"
    value: str = ""
    value2: str = ""                 # upper bound of "between"
    case_sensitive: bool = False

    def describe(self) -> str:
        label = OPERATORS.get(self.op, self.op)
        if self.op in NO_VALUE:
            return f"{self.column} {label}"
        if self.op == "between":
            return f"{self.column} {label} {self.value} and {self.value2}"
        return f"{self.column} {label} {self.value}"


@dataclass
class FilterOptions:
    rules: list[FilterRule] = field(default_factory=list)
    combine: str = "all"                         # all (AND) | any (OR)
    sheet: str | None = None
    has_header: bool = True
    keep_columns: list[str] | None = None        # None = all columns
    outputs: str = "matching"                    # matching | non_matching | both
    layout: str = "files"                        # files | sheets (one workbook, two sheets; needs "both"/xlsx)
    output_format: str = "xlsx"
    output_dir: str = ""
    output_name: str = ""                        # blank: <source>_filtered
    overwrite: str = "rename"
    encoding: str = "utf-8-sig"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "FilterOptions":
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in data.items() if k in known}
        d["rules"] = [r if isinstance(r, FilterRule) else FilterRule(**r) for r in d.get("rules", [])]
        return cls(**d)


# --------------------------------------------------------------------------- operands
_THOUSANDS = re.compile(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$")


def _number(text: str) -> float | None:
    t = text.strip().replace(" ", "").replace(" ", "")
    if _THOUSANDS.match(t):
        t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def _date(text: str) -> dt.date | dt.datetime | None:
    t = text.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return dt.datetime.strptime(t, fmt)
        except ValueError:
            pass
    return None


def _boolean(text: str) -> bool | None:
    t = text.strip().lower()
    if t in ("true", "yes", "y", "1"):
        return True
    if t in ("false", "no", "n", "0"):
        return False
    return None


def _split_list(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"[;\n]", text) if p.strip()]


def _is_numeric(dtype) -> bool:
    return dtype.is_numeric()


def rule_expr(rule: FilterRule, schema: dict[str, pl.DataType]) -> pl.Expr:
    """Boolean polars expression for one rule. Raises FilterConfigError for unusable rules."""
    if rule.column not in schema:
        raise FilterConfigError(f"Column '{rule.column}' was not found. Available columns: {', '.join(schema)}")
    if rule.op not in OPERATORS:
        raise FilterConfigError(f"Unknown condition '{rule.op}'.")
    name, dtype = rule.column, schema[rule.column]
    col = pl.col(name)
    text = col.cast(pl.String).str.strip_chars()
    is_empty = col.is_null() | text.eq("")
    cs = rule.case_sensitive

    def norm(e: pl.Expr) -> pl.Expr:
        return e if cs else e.str.to_lowercase()

    def fix(s: str) -> str:
        return s.strip() if cs else s.strip().lower()

    op = rule.op
    if op == "empty":
        return is_empty
    if op == "not_empty":
        return ~is_empty
    if op not in NO_VALUE and not str(rule.value).strip() and op != "equals" and op != "not_equals":
        raise FilterConfigError(f"Enter a value for: {rule.describe()}")
    if op == "between" and not str(rule.value2).strip():
        raise FilterConfigError(f"Enter both values for: {rule.describe()}")

    if op in ("contains", "not_contains", "starts_with", "ends_with"):
        v = fix(rule.value)
        t = norm(text)
        pos = {"contains": t.str.contains(v, literal=True), "not_contains": t.str.contains(v, literal=True),
               "starts_with": t.str.starts_with(v), "ends_with": t.str.ends_with(v)}[op].fill_null(False)
        return ~pos if op == "not_contains" else pos
    if op == "regex":
        pattern = rule.value if cs else "(?i)" + rule.value
        try:
            pl.select(pl.lit("x").str.contains(pattern))
        except Exception as exc:  # noqa: BLE001 - polars raises several error types for bad patterns
            raise FilterConfigError(f"The pattern '{rule.value}' is not a valid regular expression.") from exc
        return text.str.contains(pattern).fill_null(False)

    if op in ("equals", "not_equals", "in_list"):
        values = _split_list(rule.value) if op == "in_list" else [rule.value]
        if op == "in_list" and not values:
            raise FilterConfigError(f"Enter at least one value for: {rule.describe()}")
        if _is_numeric(dtype):
            nums = []
            for v in values:
                n = _number(v)
                if n is None:
                    raise FilterConfigError(f"'{v}' is not a number, but column '{name}' contains numbers.")
                nums.append(n)
            pos = col.cast(pl.Float64).is_in(nums)
        elif dtype == pl.Date or isinstance(dtype, pl.Datetime):
            days = []
            for v in values:
                d = _date(v)
                if d is None:
                    raise FilterConfigError(f"'{v}' is not a date (use 2024-03-31 or 31/03/2024) for column '{name}'.")
                days.append(d if isinstance(d, dt.date) and not isinstance(d, dt.datetime) else d.date())
            as_date = col if dtype == pl.Date else col.dt.date()
            pos = as_date.is_in(days)
        elif dtype == pl.Boolean:
            bools = []
            for v in values:
                b = _boolean(v)
                if b is None:
                    raise FilterConfigError(f"'{v}' is not yes/no or true/false (column '{name}').")
                bools.append(b)
            pos = col.is_in(bools)
        else:
            if op != "in_list" and not rule.value.strip():
                return is_empty if op == "equals" else ~is_empty        # equals "" means empty
            wanted = [fix(v) for v in values]
            pos = norm(text).is_in(wanted)
        pos = pos.fill_null(False)
        return ~pos if op == "not_equals" else pos

    # ordering comparisons: gt gte lt lte between
    bounds = [rule.value] + ([rule.value2] if op == "between" else [])
    if _is_numeric(dtype) or (dtype == pl.String and all(_number(b) is not None for b in bounds)):
        nums = []
        for b in bounds:
            n = _number(b)
            if n is None:
                raise FilterConfigError(f"'{b}' is not a number, but column '{name}' contains numbers.")
            nums.append(n)
        left = (text.str.replace_all(",", "").cast(pl.Float64, strict=False) if dtype == pl.String
                else col.cast(pl.Float64))
        ops = nums
    elif dtype == pl.Date or isinstance(dtype, pl.Datetime):
        ds = []
        for b in bounds:
            d = _date(b)
            if d is None:
                raise FilterConfigError(f"'{b}' is not a date (use 2024-03-31 or 31/03/2024) for column '{name}'.")
            ds.append(d)
        if dtype == pl.Date or all(not isinstance(d, dt.datetime) for d in ds):
            left = col if dtype == pl.Date else col.dt.date()
            ds = [d.date() if isinstance(d, dt.datetime) else d for d in ds]
        else:
            left = col.cast(pl.Datetime("us"))
        ops = ds
    elif dtype == pl.Boolean:
        raise FilterConfigError(f"Column '{name}' is yes/no: use 'equals'.")
    else:                                                    # text compared alphabetically
        left, ops = norm(text), [fix(b) for b in bounds]
    cmp = {"gt": left > ops[0], "gte": left >= ops[0], "lt": left < ops[0], "lte": left <= ops[0],
           "between": (left >= ops[0]) & (left <= (ops[1] if len(ops) > 1 else ops[0]))}[op]
    if op == "between" and len(ops) > 1 and ops[0] > ops[1]:
        raise FilterConfigError(f"The lower value is larger than the upper value: {rule.describe()}")
    return cmp.fill_null(False)


def build_mask(frame: pl.DataFrame, rules: list[FilterRule], combine: str) -> pl.Series:
    if not rules:
        raise FilterConfigError("Add at least one rule.")
    if combine not in ("all", "any"):
        raise FilterConfigError("Combine the rules with 'all' (AND) or 'any' (OR).")
    schema = dict(frame.schema)
    exprs = [rule_expr(r, schema) for r in rules]
    expr = exprs[0]
    for e in exprs[1:]:
        expr = (expr & e) if combine == "all" else (expr | e)
    return frame.select(expr.fill_null(False).alias("m")).get_column("m")


def validate_options(o: FilterOptions) -> None:
    if o.outputs not in ("matching", "non_matching", "both"):
        raise FilterConfigError("Choose what to write: matching rows, the other rows, or both.")
    if o.layout not in ("files", "sheets"):
        raise FilterConfigError("Unknown output layout.")
    if o.output_format.lower().lstrip(".") not in FORMATS:
        raise FilterConfigError("Choose an output format: XLSX, CSV, TSV or TXT.")
    if o.layout == "sheets" and o.output_format.lower().lstrip(".") != "xlsx":
        raise FilterConfigError("Putting the results on worksheets of one file needs the XLSX format.")
    if o.overwrite not in POLICIES:
        raise FilterConfigError("The overwrite option must be rename, overwrite or error.")
    if not str(o.output_dir).strip():
        raise FilterConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- plan types
@dataclass
class PlannedOutput:
    kind: str            # matching | non_matching
    name: str            # file name, or worksheet name for layout="sheets"
    path: Path
    rows: int


@dataclass
class FilterPlan:
    source: Path
    options: FilterOptions
    sheet: str
    total_rows: int
    matching: int
    non_matching: int
    rule_counts: list[tuple[str, int]]
    outputs: list[PlannedOutput]
    columns: list[str]
    sample_matching: pl.DataFrame
    sample_rest: pl.DataFrame
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    source_size: int = 0
    source_mtime: float = 0.0
    _frame: pl.DataFrame | None = field(default=None, repr=False)
    _mask: pl.Series | None = field(default=None, repr=False)

    @property
    def can_run(self) -> bool:
        return not self.conflict and any(o.rows > 0 for o in self.outputs)

    def release(self) -> None:
        self._frame = None
        self._mask = None

    def summary(self) -> str:
        pct = f" ({self.matching / self.total_rows:.1%})" if self.total_rows else ""
        return (f"{self.matching:,} of {self.total_rows:,} rows match{pct} • {self.non_matching:,} do not • "
                f"{len(self.outputs)} output(s) in {self.outputs[0].path.parent if self.outputs else ''}")

    def to_rows(self) -> list[dict]:
        label = {"matching": "Matching rows", "non_matching": "Non-matching rows"}
        return [{"output": label[o.kind], "file": o.name, "rows": f"{o.rows:,}",
                 "note": "Empty: not written" if o.rows == 0 and self.options.layout == "files" else ""}
                for o in self.outputs]

    def rule_rows(self) -> list[dict]:
        return [{"rule": d, "alone": f"{n:,}", "share": f"{n / self.total_rows:.1%}" if self.total_rows else ""}
                for d, n in self.rule_counts]


@dataclass
class OutputFile:
    path: str
    rows: int
    kind: str


@dataclass
class FilterResult:
    files: list[OutputFile]
    matching: int
    non_matching: int
    warnings: list[str]


# --------------------------------------------------------------------------- planning
def _load(src: Path, o: FilterOptions, ctx: JobContext, warnings: list[str]) -> tuple[str, pl.DataFrame]:
    try:
        names = [s.name for s in list_sheets(src)]
    except FileReadError as exc:
        raise FilterConfigError(str(exc)) from exc
    sheet = names[0]
    if o.sheet:
        hit = next((n for n in names if n.lower() == o.sheet.lower()), None)
        if hit is None:
            raise FilterConfigError(f"Worksheet '{o.sheet}' was not found. Available worksheets: {', '.join(names)}")
        sheet = hit
    ctx.progress(5, f"Reading {src.name}…")
    try:
        frame = read_table(src, sheet, has_header=o.has_header, ctx=ctx, warnings=warnings)
    except FileReadError as exc:
        raise FilterConfigError(str(exc)) from exc
    if frame.height == 0:
        raise FilterConfigError("The worksheet has no data rows to filter.")
    return sheet, frame


def _select(frame: pl.DataFrame, keep: list[str] | None) -> pl.DataFrame:
    return frame if not keep else frame.select(keep)


def _resolve_keep(frame: pl.DataFrame, keep: list[str] | None) -> list[str] | None:
    if not keep:
        return None
    lowered = {c.lower(): c for c in frame.columns}
    out = []
    for k in keep:
        hit = k if k in frame.columns else lowered.get(str(k).lower())
        if hit is None:
            raise FilterConfigError(f"Column '{k}' was not found. Available columns: {', '.join(frame.columns)}")
        if hit not in out:
            out.append(hit)
    return [c for c in frame.columns if c in out]               # keep the original column order


def plan_filter(source: str | Path, options: FilterOptions, ctx: JobContext | None = None) -> FilterPlan:
    ctx = ctx or JobContext()
    try:
        src = validate_source(source)
    except FileReadError as exc:
        raise FilterConfigError(str(exc)) from exc
    if file_kind(src) == "zip":
        raise FilterConfigError("Extract the ZIP first: Filter works on one workbook or text file at a time.")
    o = FilterOptions.from_dict(options.to_dict())
    o.output_format = o.output_format.lower().lstrip(".")
    validate_options(o)
    warnings: list[str] = []
    sheet, frame = _load(src, o, ctx, warnings)
    ctx.progress(60, "Applying the rules…")
    o.keep_columns = _resolve_keep(frame, o.keep_columns)
    for r in o.rules:                                           # match column names ignoring case
        r.column = next((c for c in frame.columns if c.lower() == r.column.lower()), r.column)
    mask = build_mask(frame, o.rules, o.combine)
    total, matching = frame.height, int(mask.sum())
    rule_counts = []
    for r in o.rules:
        rule_counts.append((r.describe(), int(build_mask(frame, [r], "all").sum())))
    ctx.check_cancelled()

    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise FilterConfigError(f"The output location is a file, not a folder: {out_dir}")
    base = sanitize_filename(o.output_name.strip() or f"{src.stem}_filtered")
    want = {"matching": ["matching"], "non_matching": ["non_matching"], "both": ["matching", "non_matching"]}[o.outputs]
    counts = {"matching": matching, "non_matching": total - matching}
    outputs: list[PlannedOutput] = []
    conflict = False
    if o.layout == "sheets":
        target = out_dir / f"{base}.xlsx"
        conflict = o.overwrite == "error" and target.exists()
        final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
        for k in want:
            outputs.append(PlannedOutput(k, MATCH_SHEET if k == "matching" else REST_SHEET, final, counts[k]))
    else:
        for k in want:
            stem = base if len(want) == 1 else f"{base}_{'matching' if k == 'matching' else 'non-matching'}"
            target = out_dir / f"{stem}.{o.output_format}"
            conflict = conflict or (o.overwrite == "error" and target.exists())
            final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
            outputs.append(PlannedOutput(k, final.name, final, counts[k]))
    if conflict:
        warnings.append("An output file already exists and the overwrite option is 'stop'.")
    if matching == 0:
        warnings.append("No row matches the rules." + (" Nothing would be written." if o.outputs == "matching" else ""))
    if matching == total:
        warnings.append("Every row matches the rules.")
    if o.output_format == "xlsx":
        warnings.append("Output files are new workbooks: formatting, formulas (their values are kept) and macros "
                        "are not copied.")
    cols = list(o.keep_columns or frame.columns)
    sample_m = _select(frame.filter(mask).head(SAMPLE_ROWS), o.keep_columns)
    sample_r = _select(frame.filter(~mask).head(SAMPLE_ROWS), o.keep_columns)
    st = src.stat()
    plan = FilterPlan(src, o, sheet, total, matching, total - matching, rule_counts, outputs, cols, sample_m, sample_r,
                      warnings, conflict, st.st_size, st.st_mtime)
    plan._frame, plan._mask = frame, mask
    return plan


def plan_job(ctx: JobContext, source: str | Path, options: FilterOptions) -> JobResult:
    plan = plan_filter(source, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.total_rows, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def _move(src: Path, dst: Path) -> None:
    import os
    os.replace(src, dst)


def execute_filter(ctx: JobContext, plan: FilterPlan) -> JobResult:
    o, src = plan.options, plan.source
    if plan.conflict:
        raise FileExistsError("An output file already exists.")
    if not plan.can_run:
        raise FilterError("There are no rows to write.")
    frame, mask = plan._frame, plan._mask
    if frame is None:                                          # released: read again if nothing changed
        st = src.stat()
        if st.st_size != plan.source_size or st.st_mtime != plan.source_mtime:
            raise FilterError("The source file changed after the plan was made. Create the plan again.")
        _, frame = _load(src, o, ctx, [])
        mask = build_mask(frame, o.rules, o.combine)
        if int(mask.sum()) != plan.matching or frame.height != plan.total_rows:
            raise FilterError("The source data no longer matches the plan. Create the plan again.")
    parts = {"matching": _select(frame.filter(mask), o.keep_columns),
             "non_matching": _select(frame.filter(~mask), o.keep_columns)}
    folder = plan.outputs[0].path.parent
    new_dirs = [d for d in [folder, *folder.parents] if not d.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / f".ew_filter_{uuid.uuid4().hex[:8]}"
    staging.mkdir()
    warnings = list(plan.warnings)
    staged: list[tuple[Path, Path, int, str]] = []            # (staged, final, rows, kind)
    committed: list[tuple[Path, Path | None]] = []
    try:
        if o.layout == "sheets":
            sheets = {out.name: parts[out.kind] for out in plan.outputs}
            tmp = staging / plan.outputs[0].path.name
            res = write_workbook(sheets, tmp, policy="overwrite", ctx=ctx)
            warnings += res.warnings
            staged.append((tmp, plan.outputs[0].path, sum(p.height for p in sheets.values()), "both"))
        else:
            for i, out in enumerate(plan.outputs):
                ctx.check_cancelled()
                ctx.progress(10 + 80 * i / len(plan.outputs), f"Writing {out.name}…")
                if out.rows == 0:
                    warnings.append(f"{out.name} has no rows and was not written.")
                    continue
                tmp = staging / out.name
                res = write_table(parts[out.kind], tmp, fmt=o.output_format, policy="overwrite",
                                  encoding=o.encoding, ctx=ctx)
                warnings += [f"{out.name}: {w}" for w in res.warnings]
                staged.append((tmp, out.path, out.rows, out.kind))
        ctx.progress(92, "Moving files into place…")
        results: list[OutputFile] = []
        for k, (tmp, final, rows, kind) in enumerate(staged):
            final = resolve_output_path(final, "overwrite" if o.overwrite == "overwrite" else "rename", [src])
            backup = None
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
            results.append(OutputFile(str(final), rows, kind))
    except BaseException:
        for final, backup in reversed(committed):
            try:
                final.unlink(missing_ok=True)
                if backup is not None and backup.exists():
                    _move(backup, final)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)
        for d in new_dirs:
            try:
                d.rmdir()
            except OSError:
                break
        raise
    shutil.rmtree(staging, ignore_errors=True)
    ctx.progress(100, "Done")
    names = ", ".join(Path(r.path).name for r in results)
    return JobResult(records=plan.matching, output_files=[r.path for r in results],
                     summary=f"{plan.matching:,} of {plan.total_rows:,} rows matched → {names}",
                     data=FilterResult(results, plan.matching, plan.non_matching, warnings))


def run_filter(ctx: JobContext, source: str | Path, options: FilterOptions) -> JobResult:
    plan = plan_filter(source, options, ctx)
    try:
        return execute_filter(ctx, plan)
    finally:
        plan.release()
