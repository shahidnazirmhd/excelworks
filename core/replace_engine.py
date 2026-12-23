"""Find and Replace (no Qt imports).

One or more rules (find → replace) are applied in order to the chosen columns of the chosen worksheets and the
result is written to a NEW file; the source is never changed.

Rule options
  literal | pattern   literal text, or a regular expression (Rust regex syntax, no look-around). In a pattern
                      replacement use $1 or \\1 for captured groups and $$ for a literal dollar sign.
  partial | whole     replace only the matching part of a cell, or replace the cell when the WHOLE cell matches.
  case                ignore case (default) or match case.
  Empty find + "whole cell" fills empty cells with the replacement.

Which columns: all text columns by default; numbers, dates and yes/no columns are searched only when you tick them
(or enable "search numbers and dates"). Their text form is searched (dates as 2024-03-31, numbers without
thousands separators) and, if every changed value still reads as the original type, the type is kept; otherwise
the column becomes text and the plan says so.

Plan-then-execute: `plan_replace()` computes every change (exact counts per rule, column and worksheet, plus the
first 5,000 changes with row number, before and after) and writes nothing. `execute_replace()` writes the new file
atomically. Row numbers are Excel row numbers (header = row 1).

Honest limits: the output is a new workbook containing only the processed worksheets, without formatting,
formulas (values are kept) or macros; the processed data is held in memory.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core.excel_reader import FileReadError, file_kind, list_sheets, read_table, validate_source
from core.excel_writer import WriteError, write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
MAX_CHANGES = 5000
_RUST_META = set(".+*?()|[]{}^$#&-~\\")


class ReplaceConfigError(ValueError):
    """The options do not work with this data. The message is written for end users."""


class ReplaceError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class ReplaceRule:
    find: str
    replace: str = ""
    pattern: bool = False          # True = regular expression
    whole_cell: bool = False
    case_sensitive: bool = False

    def describe(self) -> str:
        kind = "pattern" if self.pattern else "text"
        where = "whole cell" if self.whole_cell else "partial"
        return f"{kind} '{self.find}' → '{self.replace}' ({where})"


@dataclass
class ReplaceOptions:
    rules: list[ReplaceRule] = field(default_factory=list)
    columns: list[str] | None = None            # None = all text columns
    search_numbers_dates: bool = False          # only with columns=None
    sheets: list[str] | None = None             # None = first worksheet
    has_header: bool = True
    output_format: str = "xlsx"
    output_dir: str = ""
    output_name: str = ""                       # blank: <source>_replaced
    overwrite: str = "rename"
    encoding: str = "utf-8-sig"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ReplaceOptions":
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in data.items() if k in known}
        d["rules"] = [r if isinstance(r, ReplaceRule) else ReplaceRule(**r) for r in d.get("rules", [])]
        return cls(**d)


# --------------------------------------------------------------------------- patterns
def _escape(text: str) -> str:
    return "".join("\\" + ch if ch in _RUST_META else ch for ch in text)


def _replacement(rule: ReplaceRule) -> str:
    if not rule.pattern:
        return rule.replace.replace("$", "$$")
    r = re.sub(r"\\(\d)", r"${\1}", rule.replace)               # \1 -> ${1}
    return re.sub(r"(?<!\$)\$(\d+)", r"${\1}", r)               # $1 -> ${1} ($$ stays a literal dollar)


def _is_fill_empty(rule: ReplaceRule) -> bool:
    return rule.find == "" and rule.whole_cell and not rule.pattern


def compile_rule(rule: ReplaceRule) -> tuple[str, str]:
    """(regex, replacement) for the Rust regex engine. Raises ReplaceConfigError for unusable rules."""
    if rule.find == "" and not _is_fill_empty(rule):
        raise ReplaceConfigError("Enter the text to find. (Leave it empty only with 'whole cell' to fill empty cells.)")
    core = rule.find if rule.pattern else _escape(rule.find)
    pat = f"^(?:{core})$" if rule.whole_cell else core
    if not rule.case_sensitive:
        pat = "(?i)" + pat
    repl = _replacement(rule)
    try:
        pl.select(pl.lit("x").str.replace_all(pat, repl))
    except Exception as exc:  # noqa: BLE001 - polars raises several error types for bad patterns
        raise ReplaceConfigError(f"'{rule.find}' is not a valid regular expression.") from exc
    if rule.pattern:
        try:
            groups = re.compile(rule.find).groups
        except re.error:
            groups = None
        if groups is not None:
            used = [int(n) for n in re.findall(r"\$\{(\d+)\}", repl)]
            if any(n > groups for n in used):
                raise ReplaceConfigError(f"The replacement refers to group {max(used)}, but the pattern '{rule.find}' "
                                         f"has only {groups} group(s).")
    return pat, repl


def validate_options(o: ReplaceOptions) -> None:
    if not o.rules:
        raise ReplaceConfigError("Add at least one find/replace rule.")
    if o.output_format.lower().lstrip(".") not in FORMATS:
        raise ReplaceConfigError("Choose an output format: XLSX, CSV, TSV or TXT.")
    if o.overwrite not in POLICIES:
        raise ReplaceConfigError("The overwrite option must be rename, overwrite or error.")
    if not str(o.output_dir).strip():
        raise ReplaceConfigError("Choose an output folder.")
    for r in o.rules:
        compile_rule(r)


# --------------------------------------------------------------------------- applying rules
@dataclass
class RuleStat:
    number: int
    description: str
    cells: int = 0
    occurrences: int = 0


@dataclass
class _SheetResult:
    frame: pl.DataFrame
    searched: list[str]
    changes: list[pl.DataFrame]
    cells_changed: int
    rows_changed: int
    per_column: dict[str, int]
    converted: list[str]


def _text_of(frame: pl.DataFrame, col: str) -> pl.Series:
    return frame.get_column(col).cast(pl.String)


def _apply_rule(text: pl.Series, rule: ReplaceRule, pat: str, repl: str) -> pl.Series:
    if _is_fill_empty(rule):
        blank = text.is_null() | (text == "")
        return pl.select(pl.when(blank).then(pl.lit(rule.replace)).otherwise(text)).to_series().alias(text.name)
    return text.str.replace_all(pat, repl)


def _parse_back(text: pl.Series, dtype: pl.DataType) -> pl.Series | None:
    """Read edited text as the column's original type; None when that type cannot be restored."""
    try:
        if dtype.is_numeric():
            return text.cast(dtype, strict=False)
        if dtype == pl.Date:
            return text.str.to_date(strict=False)
        if isinstance(dtype, pl.Datetime):
            return text.str.to_datetime(strict=False).cast(dtype)
        if dtype == pl.Boolean:
            return text.str.to_lowercase().replace_strict({"true": True, "false": False}, default=None,
                                                          return_dtype=pl.Boolean)
    except Exception:  # noqa: BLE001 - any failure simply means "keep it as text"
        return None
    return None


def _choose_columns(frame: pl.DataFrame, o: ReplaceOptions) -> list[str]:
    if o.columns:
        lowered = {c.lower(): c for c in frame.columns}
        return [lowered[c.lower()] for c in o.columns if c.lower() in lowered]
    if o.search_numbers_dates:
        return list(frame.columns)
    return [c for c, t in frame.schema.items() if t == pl.String]


def apply_to_frame(sheet: str, frame: pl.DataFrame, o: ReplaceOptions, stats: list[RuleStat],
                   row_offset: int) -> _SheetResult:
    compiled = [compile_rule(r) for r in o.rules]
    searched = _choose_columns(frame, o)
    out = frame
    changes: list[pl.DataFrame] = []
    per_col: dict[str, int] = {}
    converted: list[str] = []
    changed_rows = pl.Series("r", [False] * frame.height)
    total_cells = 0
    for col in searched:
        original = frame.get_column(col)
        orig_text = _text_of(frame, col)
        cur = orig_text
        for n, (rule, (pat, repl)) in enumerate(zip(o.rules, compiled), start=1):
            new = _apply_rule(cur, rule, pat, repl)
            diff = new.ne_missing(cur)
            cells = int(diff.sum())
            if cells:
                stats[n - 1].cells += cells
                stats[n - 1].occurrences += (cells if _is_fill_empty(rule) else
                                             int(cur.str.count_matches(pat).fill_null(0).sum()))
                idx = pl.int_range(0, frame.height, eager=True).filter(diff)
                take = idx.head(max(0, MAX_CHANGES))
                changes.append(pl.DataFrame({
                    "Sheet": [sheet] * take.len(), "Row": (take + row_offset).to_list(), "Column": [col] * take.len(),
                    "Rule": [n] * take.len(), "Before": cur.gather(take).to_list(), "After": new.gather(take).to_list()},
                    schema={"Sheet": pl.String, "Row": pl.Int64, "Column": pl.String, "Rule": pl.Int64,
                            "Before": pl.String, "After": pl.String}))
            cur = new
        final_diff = cur.ne_missing(orig_text)
        n_changed = int(final_diff.sum())
        if not n_changed:
            continue
        per_col[col] = n_changed
        total_cells += n_changed
        changed_rows = changed_rows | final_diff
        if original.dtype == pl.String:
            out = out.with_columns(cur.alias(col))
        else:
            back = _parse_back(cur, original.dtype)
            if back is not None and back.null_count() == cur.null_count():   # every new value still reads as the type
                out = out.with_columns(back.alias(col))
            else:
                out = out.with_columns(cur.alias(col))
                converted.append(col)
    return _SheetResult(out, searched, changes, total_cells, int(changed_rows.sum()), per_col, converted)


# --------------------------------------------------------------------------- plan types
@dataclass
class ReplacePlan:
    source: Path
    options: ReplaceOptions
    sheets: list[str]
    cells_checked: int
    cells_changed: int
    rows_changed: int
    rule_stats: list[RuleStat]
    column_stats: list[tuple[str, str, int]]            # (sheet, column, cells changed)
    changes: pl.DataFrame
    changes_truncated: bool
    output_path: Path
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    source_size: int = 0
    source_mtime: float = 0.0
    _results: dict[str, pl.DataFrame] | None = field(default=None, repr=False)

    @property
    def can_run(self) -> bool:
        return self.cells_changed > 0 and not self.conflict

    def release(self) -> None:
        self._results = None

    def summary(self) -> str:
        return (f"{self.cells_changed:,} cell(s) in {self.rows_changed:,} row(s) will change • "
                f"{self.cells_checked:,} cells searched → {self.output_path}")

    def rule_rows(self) -> list[dict]:
        return [{"#": s.number, "rule": s.description, "cells": f"{s.cells:,}", "occurrences": f"{s.occurrences:,}"}
                for s in self.rule_stats]

    def column_rows(self) -> list[dict]:
        return [{"sheet": s, "column": c, "cells": f"{n:,}"} for s, c, n in self.column_stats]


@dataclass
class ReplaceResult:
    path: str
    cells_changed: int
    rows_changed: int
    warnings: list[str]


# --------------------------------------------------------------------------- planning
def _load_sheets(src: Path, o: ReplaceOptions, ctx: JobContext, warnings: list[str]) -> dict[str, pl.DataFrame]:
    try:
        names = [s.name for s in list_sheets(src)]
    except FileReadError as exc:
        raise ReplaceConfigError(str(exc)) from exc
    wanted = names[:1] if not o.sheets else []
    lowered = {n.lower(): n for n in names}
    for s in o.sheets or []:
        hit = lowered.get(str(s).lower())
        if hit is None:
            raise ReplaceConfigError(f"Worksheet '{s}' was not found. Available worksheets: {', '.join(names)}")
        if hit not in wanted:
            wanted.append(hit)
    frames: dict[str, pl.DataFrame] = {}
    for i, name in enumerate(wanted):
        ctx.check_cancelled()
        ctx.progress(5 + 40 * i / max(len(wanted), 1), f"Reading {name}…")
        try:
            frames[name] = read_table(src, name, has_header=o.has_header, ctx=ctx, warnings=warnings)
        except FileReadError as exc:
            raise ReplaceConfigError(str(exc)) from exc
    if not any(f.height for f in frames.values()):
        raise ReplaceConfigError("The selected worksheet(s) contain no data rows.")
    return frames


def _process(frames: dict[str, pl.DataFrame], o: ReplaceOptions, ctx: JobContext):
    stats = [RuleStat(i, r.describe()) for i, r in enumerate(o.rules, start=1)]
    results: dict[str, pl.DataFrame] = {}
    col_stats: list[tuple[str, str, int]] = []
    changes: list[pl.DataFrame] = []
    cells_checked = cells_changed = rows_changed = 0
    converted: list[str] = []
    offset = 2 if o.has_header else 1
    for i, (name, frame) in enumerate(frames.items()):
        ctx.check_cancelled()
        ctx.progress(50 + 40 * i / max(len(frames), 1), f"Searching {name}…")
        res = apply_to_frame(name, frame, o, stats, offset)
        results[name] = res.frame
        cells_checked += frame.height * len(res.searched)
        cells_changed += res.cells_changed
        rows_changed += res.rows_changed
        col_stats += [(name, c, n) for c, n in res.per_column.items()]
        changes += res.changes
        converted += [f"{name}: {c}" for c in res.converted]
    empty = pl.DataFrame(schema={"Sheet": pl.String, "Row": pl.Int64, "Column": pl.String, "Rule": pl.Int64,
                                 "Before": pl.String, "After": pl.String})
    all_changes = pl.concat(changes) if changes else empty
    return results, stats, col_stats, all_changes, cells_checked, cells_changed, rows_changed, converted


def plan_replace(source: str | Path, options: ReplaceOptions, ctx: JobContext | None = None) -> ReplacePlan:
    ctx = ctx or JobContext()
    try:
        src = validate_source(source)
    except FileReadError as exc:
        raise ReplaceConfigError(str(exc)) from exc
    if file_kind(src) == "zip":
        raise ReplaceConfigError("Extract the ZIP first: this works on one workbook or text file at a time.")
    o = ReplaceOptions.from_dict(options.to_dict())
    o.output_format = o.output_format.lower().lstrip(".")
    validate_options(o)
    warnings: list[str] = []
    frames = _load_sheets(src, o, ctx, warnings)
    if o.output_format != "xlsx" and len(frames) > 1:
        raise ReplaceConfigError("CSV, TSV and TXT files hold one table: choose one worksheet or the XLSX format.")
    if o.columns:
        low = {c.lower() for f in frames.values() for c in f.columns}
        missing = [c for c in o.columns if c.lower() not in low]
        if missing:
            avail = ", ".join(next(iter(frames.values())).columns)
            raise ReplaceConfigError(f"Column '{missing[0]}' was not found. Available columns: {avail}")
    (results, stats, col_stats, changes, checked, changed, rows_changed, converted) = _process(frames, o, ctx)
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise ReplaceConfigError(f"The output location is a file, not a folder: {out_dir}")
    base = sanitize_filename(o.output_name.strip() or f"{src.stem}_replaced")
    target = out_dir / f"{base}.{o.output_format}"
    conflict = o.overwrite == "error" and target.exists()
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop'.")
    if changed == 0:
        warnings.append("Nothing was found to replace with these rules and columns.")
    for s in stats:
        if s.cells == 0:
            warnings.append(f"Rule {s.number} ({s.description}) did not match anything.")
    if converted:
        warnings.append("These columns held numbers/dates but now contain text that is no longer a valid number/date, "
                        "so they are written as text: " + ", ".join(converted))
    all_sheets = [s.name for s in list_sheets(src)]
    if len(frames) < len(all_sheets) and file_kind(src) not in ("csv", "tsv", "txt"):
        warnings.append(f"Only {len(frames)} of {len(all_sheets)} worksheet(s) are processed and written to the new file.")
    if o.output_format == "xlsx":
        warnings.append("The output is a new workbook: formatting, formulas (their values are kept) and macros are "
                        "not copied.")
    truncated = sum(s.cells for s in stats) > changes.height or changes.height > MAX_CHANGES
    changes = changes.head(MAX_CHANGES)
    st = src.stat()
    plan = ReplacePlan(src, o, list(frames), checked, changed, rows_changed, stats, col_stats, changes, truncated,
                       final, warnings, conflict, st.st_size, st.st_mtime)
    plan._results = results
    return plan


def plan_job(ctx: JobContext, source: str | Path, options: ReplaceOptions) -> JobResult:
    plan = plan_replace(source, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.cells_changed, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def execute_replace(ctx: JobContext, plan: ReplacePlan) -> JobResult:
    o, src = plan.options, plan.source
    if plan.conflict:
        raise FileExistsError(f"{plan.output_path.name} already exists.")
    if not plan.can_run:
        raise ReplaceError("There is nothing to replace with these settings.")
    results = plan._results
    if results is None:                                         # released: read again if nothing changed
        st = src.stat()
        if st.st_size != plan.source_size or st.st_mtime != plan.source_mtime:
            raise ReplaceError("The source file changed after the plan was made. Create the plan again.")
        frames = _load_sheets(src, o, ctx, [])
        results, _, _, _, _, changed, _, _ = _process(frames, o, ctx)
        if changed != plan.cells_changed:
            raise ReplaceError("The source data no longer matches the plan. Create the plan again.")
    ctx.progress(92, "Writing the new file…")
    policy = "overwrite" if o.overwrite == "overwrite" else "rename"
    try:
        if o.output_format == "xlsx":
            res = write_workbook(results, plan.output_path, policy=policy, protected=[src], ctx=ctx)
        else:
            (frame,) = results.values()
            res = write_table(frame, plan.output_path, fmt=o.output_format, policy=policy, protected=[src],
                              encoding=o.encoding, ctx=ctx)
    except WriteError as exc:
        raise ReplaceError(str(exc)) from exc
    ctx.progress(100, "Done")
    return JobResult(records=plan.cells_changed, output_files=[str(res.path)],
                     summary=f"{plan.cells_changed:,} cell(s) replaced → {Path(res.path).name}",
                     data=ReplaceResult(str(res.path), plan.cells_changed, plan.rows_changed,
                                        list(plan.warnings) + list(res.warnings)))


def run_replace(ctx: JobContext, source: str | Path, options: ReplaceOptions) -> JobResult:
    plan = plan_replace(source, options, ctx)
    try:
        return execute_replace(ctx, plan)
    finally:
        plan.release()
