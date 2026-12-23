"""Data Type Conversion (no Qt imports): convert chosen columns to text, whole numbers, decimals, dates, date-times or
yes/no, and report every value that could not be converted. Output is a NEW file (see core/table_ops.py).

Targets (`Conversion.to`): text | integer | decimal | date | datetime | boolean

  text      numbers lose a pointless ".0", dates use ISO (or `date_format`, e.g. %d/%m/%Y), yes/no become TRUE/FALSE
  integer   text such as "1,250", "(40)", "25-", "$7" is read as a number and must be whole; decimals that are not
            whole numbers are problems (nothing is rounded silently)
  decimal   as above, with `decimal_separator` / `thousands_separator` ("1.234,56" needs "," and ".")
  date      text in `date_format` if given, otherwise the usual layouts (2024-03-31, 31/03/2024, 31-03-2024,
            31.03.2024, 31 Mar 2024, March 31, 2024 …; a time part is dropped). With `day_first` (default) 03/04/2024
            is 3 April, otherwise 4 March; the plan counts dates that are ambiguous. Numbers are read as Excel serial
            dates (days since 1899-12-30)
  datetime  as date, keeping the time (midnight when there is none)
  boolean   yes/y/true/t/1/on/x → TRUE and no/n/false/f/0/off → FALSE (any case; extra words in
            `true_values`/`false_values`); numbers must be 0 or 1

Empty cells stay empty and are not problems. A problem is a non-empty cell whose value cannot be converted; it becomes
empty in the result (`on_error="blank"`) or blocks the plan (`"stop"`). Problems are listed (Column, Row as in Excel,
Value, Reason) in the preview and, for XLSX output with `problem_sheet`, on an extra worksheet "Conversion problems".
Columns whose type and values would not change are reported as unchanged; if nothing changes, Export is disabled.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult

TableOpConfigError = t.TableOpConfigError
TARGETS = ("text", "integer", "decimal", "date", "datetime", "boolean")
MAX_PROBLEMS_SHOWN = 5000
PROBLEM_SHEET = "Conversion problems"
EXCEL_EPOCH = dt.datetime(1899, 12, 30)

_DATE_FORMATS_DAY_FIRST = ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%m/%d/%Y", "%m-%d-%Y",
                           "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%d/%m/%y"]
_TIME_SUFFIXES = [" %H:%M:%S", " %H:%M", "T%H:%M:%S", "T%H:%M:%S%.f", " %H:%M:%S%.f"]
_TRUE = ["true", "t", "yes", "y", "1", "on", "x"]
_FALSE = ["false", "f", "no", "n", "0", "off"]
_REASON = {"integer": "not a whole number", "decimal": "not a number", "date": "not a recognised date",
           "datetime": "not a recognised date/time", "boolean": "not a yes/no value", "text": "cannot be text"}


class TypeConvConfigError(t.TableOpConfigError):
    pass


@dataclass
class Conversion:
    column: str
    to: str = "text"


@dataclass
class TypeConvOptions(t.CommonOptions):
    conversions: list[Conversion] = field(default_factory=list)
    decimal_separator: str = "."
    thousands_separator: str = ","
    date_format: str = ""
    day_first: bool = True
    true_values: list[str] = field(default_factory=list)
    false_values: list[str] = field(default_factory=list)
    on_error: str = "blank"                 # blank | stop
    problem_sheet: bool = True

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["conversions"] = [c if isinstance(c, Conversion) else Conversion(**c) for c in d.get("conversions", [])]
        return d


def validate_options(o: TypeConvOptions) -> None:
    if not o.conversions:
        raise TypeConvConfigError("Add at least one column to convert.")
    seen = set()
    for c in o.conversions:
        if c.to not in TARGETS:
            raise TypeConvConfigError(f"Unknown type '{c.to}'. Use one of: {', '.join(TARGETS)}.")
        k = c.column.strip().lower()
        if not k:
            raise TypeConvConfigError("Choose a column for every conversion.")
        if k in seen:
            raise TypeConvConfigError(f"Column '{c.column}' is listed twice.")
        seen.add(k)
    if o.on_error not in ("blank", "stop"):
        raise TypeConvConfigError("On problems must be blank or stop.")
    if len(o.decimal_separator) != 1:
        raise TypeConvConfigError("The decimal separator must be one character.")
    if len(o.thousands_separator) > 1:
        raise TypeConvConfigError("The thousands separator must be one character or empty.")
    if o.thousands_separator == o.decimal_separator:
        raise TypeConvConfigError("The decimal and thousands separators must differ.")
    if o.date_format:
        directives = re.findall(r"%(.)", o.date_format)
        if not directives or any(d not in "YymdHMSbBfjAaIpezZ%" for d in directives):
            raise TypeConvConfigError(f"The date format '{o.date_format}' is not valid. Use codes such as %Y %m %d "
                                      "%H %M %S %b %B (for example %d/%m/%Y).")


def _kind(dtype: pl.DataType) -> str:
    if dtype == pl.String:
        return "text"
    if dtype == pl.Boolean:
        return "yes/no"
    if dtype == pl.Date:
        return "date"
    if dtype == pl.Datetime:
        return "datetime"
    if dtype.is_integer():
        return "integer"
    if dtype.is_float():
        return "decimal"
    return str(dtype).lower()


# --------------------------------------------------------------------------- converters
def _blank_text(s: pl.Series) -> pl.Series:
    text = s.cast(pl.String).str.strip_chars()
    return pl.select(pl.when(text == "").then(None).otherwise(text)).to_series()


def _to_float(s: pl.Series, o: TypeConvOptions) -> pl.Series:
    if s.dtype.is_numeric():
        v = s.cast(pl.Float64)
    elif s.dtype == pl.Boolean:
        v = s.cast(pl.Float64)
    else:
        text = _blank_text(s)
        neg = text.str.contains(r"^\(.*\)$").fill_null(False)
        c = text.str.replace_all(r"[()\s$€£¥ ]", "")
        if o.thousands_separator:
            c = c.str.replace_all(o.thousands_separator, "", literal=True)
        if o.decimal_separator != ".":
            c = c.str.replace_all(o.decimal_separator, ".", literal=True)
        trailing = c.str.contains(r"-$").fill_null(False)
        c = pl.select(pl.when(trailing).then(pl.lit("-") + c.str.strip_chars_end("-")).otherwise(c)).to_series()
        # only plain decimal notation (no "inf", "nan", hex) counts as a number
        ok = c.str.contains(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$").fill_null(False)
        c = pl.select(pl.when(ok).then(c).otherwise(None)).to_series()
        v = c.cast(pl.Float64, strict=False)
        v = pl.select(pl.when(neg).then(-v.abs()).otherwise(v)).to_series()
    return pl.select(pl.when(v.is_finite()).then(v).otherwise(None)).to_series()


def _date_formats(o: TypeConvOptions) -> list[str]:
    if o.date_format:
        return [o.date_format]
    fmts = list(_DATE_FORMATS_DAY_FIRST)
    if not o.day_first:
        i, j = fmts.index("%d/%m/%Y"), fmts.index("%m/%d/%Y")
        fmts[i], fmts[j] = fmts[j], fmts[i]
        i, j = fmts.index("%d-%m-%Y"), fmts.index("%m-%d-%Y")
        fmts[i], fmts[j] = fmts[j], fmts[i]
    return fmts


def _parse_datetimes(text: pl.Series, o: TypeConvOptions) -> pl.Series:
    """First format that fits wins; formats with a time part go first so the time is kept."""
    fmts = _date_formats(o)
    with_time = [f + suffix for f in fmts for suffix in _TIME_SUFFIXES] if not o.date_format else [o.date_format]
    results = [text.str.to_datetime(f, strict=False, time_unit="us") for f in with_time]
    results += [text.str.to_datetime(f, strict=False, time_unit="us") if ("%H" in f) else
                text.str.to_date(f, strict=False).cast(pl.Datetime("us")) for f in fmts] if not o.date_format else []
    return pl.select(pl.coalesce(results)).to_series()


def _ambiguous_dates(text: pl.Series) -> int:
    a = text.str.to_date("%d/%m/%Y", strict=False)
    b = text.str.to_date("%m/%d/%Y", strict=False)
    return int((a.is_not_null() & b.is_not_null() & (a != b)).sum())


def _to_datetime(s: pl.Series, o: TypeConvOptions) -> tuple[pl.Series, int]:
    if s.dtype == pl.Datetime:
        return s.cast(pl.Datetime("us")), 0
    if s.dtype == pl.Date:
        return s.cast(pl.Datetime("us")), 0
    if s.dtype.is_numeric():
        v = s.cast(pl.Float64)
        ok = v.is_finite() & (v >= 1) & (v < 2958466)
        micro = pl.select((pl.when(ok).then(v).otherwise(None) * 86_400_000_000).round().cast(pl.Int64)).to_series()
        out = pl.select(pl.lit(EXCEL_EPOCH).cast(pl.Datetime("us")) + pl.duration(microseconds=micro)).to_series()
        return out, 0
    if s.dtype == pl.Boolean:
        return pl.Series([None] * len(s), dtype=pl.Datetime("us")), 0
    text = _blank_text(s)
    amb = _ambiguous_dates(text) if not o.date_format else 0
    return _parse_datetimes(text, o), amb


def _to_bool(s: pl.Series, o: TypeConvOptions) -> pl.Series:
    if s.dtype == pl.Boolean:
        return s
    if s.dtype.is_numeric():
        v = s.cast(pl.Float64)
        return pl.select(pl.when(v == 1).then(True).when(v == 0).then(False).otherwise(None)).to_series()
    text = _blank_text(s).str.to_lowercase()
    yes = sorted({*_TRUE, *[x.strip().lower() for x in o.true_values if x.strip()]})
    no = sorted({*_FALSE, *[x.strip().lower() for x in o.false_values if x.strip()]})
    return pl.select(pl.when(text.is_in(yes)).then(True).when(text.is_in(no)).then(False).otherwise(None)).to_series()


def _to_text(s: pl.Series, o: TypeConvOptions) -> pl.Series:
    if s.dtype == pl.String:
        return s
    if s.dtype == pl.Boolean:
        return pl.select(pl.when(s).then(pl.lit("TRUE")).when(~s).then(pl.lit("FALSE"))).to_series()
    if s.dtype in (pl.Date, pl.Datetime):
        if o.date_format:
            return s.dt.strftime(o.date_format)
        return s.dt.strftime("%Y-%m-%d") if s.dtype == pl.Date else s.dt.strftime("%Y-%m-%d %H:%M:%S")
    if s.dtype.is_float():
        whole = (s == s.floor()) & (s.abs() < 9e15)
        return pl.select(pl.when(whole).then(s.cast(pl.Int64, strict=False).cast(pl.String))
                         .otherwise(s.cast(pl.String))).to_series()
    return s.cast(pl.String)


def convert_series(s: pl.Series, to: str, o: TypeConvOptions) -> tuple[pl.Series, int]:
    """(converted series, ambiguous date count). Failed cells are null; the caller finds them."""
    kind = _kind(s.dtype)
    if to == "text":
        return _to_text(s, o), 0
    if to in ("integer", "decimal"):
        if kind in ("date", "datetime"):
            raise TypeConvConfigError(f"Column '{s.name}' holds dates. Convert it to text or keep it as a date.")
        v = _to_float(s, o)
        if to == "decimal":
            return v, 0
        whole = (v == v.round()) & (v.abs() < 9.2e18)
        return pl.select(pl.when(whole).then(v).otherwise(None).cast(pl.Int64, strict=False)).to_series(), 0
    if to in ("date", "datetime"):
        if kind == "yes/no":
            raise TypeConvConfigError(f"Column '{s.name}' holds yes/no values and cannot become a date.")
        out, amb = _to_datetime(s, o)
        return (out.cast(pl.Date) if to == "date" else out), amb
    if kind in ("date", "datetime"):
        raise TypeConvConfigError(f"Column '{s.name}' holds dates and cannot become yes/no.")
    return _to_bool(s, o), 0


def convert_frame(frame: pl.DataFrame, o: TypeConvOptions, row_offset: int):
    """(result, stats, problems frame, changed, notes)."""
    result = frame
    stats: list[dict] = []
    problems: list[pl.DataFrame] = []
    notes: list[str] = []
    changed = False
    for conv in o.conversions:
        col = t.find_column(frame, conv.column)
        src = frame[col]
        out, amb = convert_series(src, conv.to, o)
        had_value = _blank_text(src).is_not_null() if src.dtype == pl.String else src.is_not_null()
        failed_mask = had_value & out.is_null()
        failed = int(failed_mask.sum())
        converted = int((had_value & out.is_not_null()).sum())
        blank = int((~had_value).sum())
        same = out.dtype == src.dtype and not bool(out.ne_missing(src).any())
        # blank-only text cells turn into empty cells: that is a change only when the text was not already empty
        if conv.to == "text" and src.dtype == pl.String:
            same = True
        changed |= not same
        examples = ", ".join(dict.fromkeys(str(x) for x in src.filter(failed_mask).head(3).to_list()))
        stats.append({"column": col, "from": _kind(src.dtype), "to": {"boolean": "yes/no"}.get(conv.to, conv.to),
                      "converted": f"{converted:,}", "blank": f"{blank:,}", "failed": f"{failed:,}",
                      "examples": examples})
        if failed:
            idx = [i for i, f in enumerate(failed_mask.to_list()) if f]
            problems.append(pl.DataFrame({
                "Column": [col] * len(idx), "Row": [i + row_offset for i in idx],
                "Value": [str(v) for v in src.gather(idx).to_list()], "Reason": [_REASON[conv.to]] * len(idx)},
                schema={"Column": pl.String, "Row": pl.Int64, "Value": pl.String, "Reason": pl.String}))
        if amb:
            notes.append(f"{col}: {amb:,} date(s) such as 03/04/2024 could be day/month or month/day; they were read "
                         f"{'day first' if o.day_first else 'month first'}.")
        result = result.with_columns(out.alias(col))
    prob = pl.concat(problems) if problems else pl.DataFrame(
        schema={"Column": pl.String, "Row": pl.Int64, "Value": pl.String, "Reason": pl.String})
    return result, stats, prob, changed, notes


def _build_factory(src: Path, o: TypeConvOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Converting…")
        offset = 2 if o.has_header else 1
        result, stats, problems, changed, notes = convert_frame(st.frame, o, offset)
        ctx.check_cancelled()
        n_problems = problems.height
        blocked = ""
        if n_problems:
            notes.append(f"{n_problems:,} value(s) could not be converted"
                         + (" and become empty." if o.on_error == "blank" else "."))
            if o.on_error == "stop":
                blocked = (f"{n_problems:,} value(s) could not be converted. Fix the data or choose to turn them "
                           "into empty cells.")
        names, others = list(st.names), dict(st.others)
        if n_problems and o.problem_sheet and o.output_format == "xlsx":
            others[PROBLEM_SHEET] = problems
            if PROBLEM_SHEET not in names:
                names.append(PROBLEM_SHEET)
            notes.append(f"The problems are also written to the worksheet '{PROBLEM_SHEET}'.")
        summary = (f"{len(o.conversions)} column(s) converted • {n_problems:,} problem value(s) • "
                   f"{st.frame.height:,} row(s)")
        return t.Built(result, st.frame, st.sheet, names, others, st.frame.height, st.frame.width, changed, stats,
                       warnings + notes, summary, problems.head(MAX_PROBLEMS_SHOWN) if n_problems else None, blocked)
    return build


def plan_conversion(source: str | Path, options: TypeConvOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = TypeConvOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("typeconv", "converted", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the columns already have these types.")


def plan_job(ctx: JobContext, source: str | Path, options: TypeConvOptions) -> JobResult:
    return t.plan_result(plan_conversion(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_conversion(ctx: JobContext, source: str | Path, options: TypeConvOptions) -> JobResult:
    plan = plan_conversion(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
