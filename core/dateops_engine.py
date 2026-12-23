"""Date Transformation (no Qt imports): ordered steps that reformat dates, extract parts, add or subtract time and
calculate differences. Output is a NEW file (see core/table_ops.py); the source is never changed.

Steps (`DateStep.op`):

  format   write the date as text with `format` (strftime codes, e.g. %d/%m/%Y, %d-%b-%Y, %B %d, %Y)
  extract  `part`: year | month | month_name | day | weekday (1 = Monday … 7) | weekday_name | quarter |
           year_quarter (2024-Q1) | year_month (2024-03) | week (ISO week) | day_of_year | hour | minute
  add      add `amount` (negative subtracts) `unit` = days | weeks | months | years | hours | minutes.
           Month and year steps stay inside the month (31 Jan + 1 month = 28/29 Feb)
  diff     `column2` minus `column` (end minus start) in `unit` = days | weeks | months | years | hours | minutes,
           whole completed units, negative when the end is earlier; or `use_today` to measure up to today.
           A month is complete when its day is reached (31 Jan → 28 Feb is complete: end of month counts)

Every step reads `column` and writes `target`. An empty target means: in place (format, add) or an automatic new
name such as "Order Date year" (extract, diff). A new target is inserted after its source column; an existing name
replaces that column (reported). Steps run in order and see the columns of earlier steps.

Reading dates: real date cells are used as they are. Text uses `input_format` if given, otherwise the usual layouts
(2024-03-31, 31/03/2024, 31-03-2024, 31.03.2024, 31 Mar 2024, March 31, 2024, with optional time); `day_first`
decides 03/04/2024. Numbers are read as Excel serial dates, so a column of plain numbers (e.g. years) is not a good
input. Empty cells stay empty. A non-empty value that is not a date is a problem: it gives an empty result and is listed
(`on_error="blank"`) or the plan is blocked (`"stop"`). If nothing changes, Export is disabled.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.textops_engine import as_text
from core.typeconv_engine import TypeConvOptions, _blank_text, _to_datetime

TableOpConfigError = t.TableOpConfigError
OPS = ("format", "extract", "add", "diff")
PARTS = ("year", "month", "month_name", "day", "weekday", "weekday_name", "quarter", "year_quarter", "year_month",
         "week", "day_of_year", "hour", "minute")
UNITS = ("days", "weeks", "months", "years", "hours", "minutes")
MAX_CHANGES_SHOWN = 5000
_FORMAT_CODES = "YymdHMSbBfjAaIpezZ%uwUWVGgkl"
PART_LABEL = {"year": "year", "month": "month", "month_name": "month name", "day": "day", "weekday": "weekday",
              "weekday_name": "weekday name", "quarter": "quarter", "year_quarter": "year-quarter",
              "year_month": "year-month", "week": "week", "day_of_year": "day of year", "hour": "hour",
              "minute": "minute"}
_MICRO = {"hours": 3_600_000_000, "minutes": 60_000_000}


class DateOpsConfigError(t.TableOpConfigError):
    pass


@dataclass
class DateStep:
    op: str
    column: str = ""
    column2: str = ""
    target: str = ""
    part: str = "year"
    format: str = "%Y-%m-%d"
    amount: int = 0
    unit: str = "days"
    use_today: bool = False

    def label(self) -> str:
        if self.op == "format":
            return "Reformat"
        if self.op == "extract":
            return f"Extract {PART_LABEL.get(self.part, self.part)}"
        if self.op == "add":
            return f"Add {self.amount:+d} {self.unit}"
        return f"Difference in {self.unit}"


@dataclass
class DateOpsOptions(t.CommonOptions):
    steps: list[DateStep] = field(default_factory=list)
    input_format: str = ""
    day_first: bool = True
    on_error: str = "blank"                 # blank | stop
    today: str = ""                         # ISO date used by "up to today"; empty = the real date

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["steps"] = [s if isinstance(s, DateStep) else DateStep(**s) for s in d.get("steps", [])]
        return d


# --------------------------------------------------------------------------- validation
def check_format(fmt: str, what: str) -> None:
    codes = re.findall(r"%(.)", fmt)
    if not fmt or not codes or any(c not in _FORMAT_CODES for c in codes):
        raise DateOpsConfigError(f"{what} '{fmt}' is not valid. Use codes such as %Y %m %d %H %M %S %b %B "
                                 "(for example %d/%m/%Y).")


def validate_step(s: DateStep, n: int) -> None:
    p = f"Step {n} ({s.op}): "
    if s.op not in OPS:
        raise DateOpsConfigError(f"Step {n}: unknown operation '{s.op}'.")
    if not s.column.strip():
        raise DateOpsConfigError(p + "choose a date column.")
    if s.op == "format":
        check_format(s.format, "The date format")
    elif s.op == "extract" and s.part not in PARTS:
        raise DateOpsConfigError(p + f"part must be one of: {', '.join(PARTS)}.")
    elif s.op in ("add", "diff") and s.unit not in UNITS:
        raise DateOpsConfigError(p + f"unit must be one of: {', '.join(UNITS)}.")
    if s.op == "add":
        if s.amount == 0:
            raise DateOpsConfigError(p + "the amount to add must not be 0 (use a negative number to subtract).")
        if abs(s.amount) > 100_000:
            raise DateOpsConfigError(p + "the amount is too large.")
    if s.op == "diff" and not s.use_today and not s.column2.strip():
        raise DateOpsConfigError(p + "choose the second date column, or measure up to today.")


def validate_options(o: DateOpsOptions) -> None:
    if not o.steps:
        raise DateOpsConfigError("Add at least one step.")
    for i, s in enumerate(o.steps, 1):
        validate_step(s, i)
    if o.on_error not in ("blank", "stop"):
        raise DateOpsConfigError("On problems must be blank or stop.")
    if o.input_format:
        check_format(o.input_format, "The date layout")
    if o.today:
        try:
            dt.date.fromisoformat(o.today)
        except ValueError as exc:
            raise DateOpsConfigError("'Today' must be a date like 2024-03-31.") from exc


# --------------------------------------------------------------------------- date maths
def read_dates(series: pl.Series, o: DateOpsOptions) -> tuple[pl.Series, pl.Series, int]:
    """(datetimes, failed mask, ambiguous count). A cell that has a value but is not a date is failed."""
    conv = TypeConvOptions(date_format=o.input_format, day_first=o.day_first)
    out, amb = _to_datetime(series, conv)
    had = _blank_text(series).is_not_null() if series.dtype == pl.String else series.is_not_null()
    return out, (had & out.is_null()), amb


def _date_only(s: pl.Series) -> bool:
    v = s.drop_nulls()
    return v.len() == 0 or bool((v == v.dt.truncate("1d")).all())


def _key(s: pl.Series, dim: pl.Series | None = None) -> pl.Series:
    """Day of month (limited to `dim`) and time of day as one comparable number."""
    day = s.dt.day().cast(pl.Int64)
    if dim is not None:
        day = pl.select(pl.when(day > dim).then(dim).otherwise(day)).to_series()
    tod = (s - s.dt.truncate("1d")).dt.total_microseconds()
    return day * 86_400_000_000 + tod


def whole_months(a: pl.Series, b: pl.Series) -> pl.Series:
    """Completed months from a to b (negative when b is earlier)."""
    lo = pl.select(pl.when(a <= b).then(a).otherwise(b)).to_series()
    hi = pl.select(pl.when(a <= b).then(b).otherwise(a)).to_series()
    m = ((hi.dt.year() - lo.dt.year()).cast(pl.Int64) * 12 + (hi.dt.month() - lo.dt.month()).cast(pl.Int64))
    dim = hi.dt.month_end().dt.day().cast(pl.Int64)
    short = _key(hi) < _key(lo, dim)
    m = pl.select(pl.when(short).then(m - 1).otherwise(m)).to_series()
    return pl.select(pl.when(a <= b).then(m).otherwise(-m)).to_series()


def difference(start: pl.Series, end: pl.Series, unit: str) -> pl.Series:
    if unit == "months":
        return whole_months(start, end)
    if unit == "years":
        m = whole_months(start, end)
        return pl.select((m.abs() // 12) * pl.when(m < 0).then(-1).otherwise(1)).to_series()
    delta = end - start
    if unit == "days":
        return delta.dt.total_days()
    if unit == "weeks":
        return pl.select((delta.dt.total_days() / 7).cast(pl.Int64)).to_series()
    micro = delta.dt.total_microseconds()
    return pl.select((micro / _MICRO[unit]).cast(pl.Int64)).to_series()


def extract_part(d: pl.Series, part: str) -> pl.Series:
    if part == "year":
        return d.dt.year().cast(pl.Int64)
    if part == "month":
        return d.dt.month().cast(pl.Int64)
    if part == "day":
        return d.dt.day().cast(pl.Int64)
    if part == "weekday":
        return d.dt.weekday().cast(pl.Int64)
    if part == "quarter":
        return d.dt.quarter().cast(pl.Int64)
    if part == "week":
        return d.dt.week().cast(pl.Int64)
    if part == "day_of_year":
        return d.dt.ordinal_day().cast(pl.Int64)
    if part == "hour":
        return d.dt.hour().cast(pl.Int64)
    if part == "minute":
        return d.dt.minute().cast(pl.Int64)
    if part == "month_name":
        return d.dt.to_string("%B")
    if part == "weekday_name":
        return d.dt.to_string("%A")
    if part == "year_month":
        return d.dt.to_string("%Y-%m")
    return pl.select(pl.when(d.is_not_null()).then(
        d.dt.year().cast(pl.String) + pl.lit("-Q") + d.dt.quarter().cast(pl.String))).to_series()


def add_time(d: pl.Series, amount: int, unit: str) -> pl.Series:
    code = {"days": "d", "weeks": "w", "months": "mo", "years": "y", "hours": "h", "minutes": "m"}[unit]
    return d.dt.offset_by(f"{amount}{code}")


# --------------------------------------------------------------------------- applying steps
def _auto_name(s: DateStep) -> str:
    if s.op == "extract":
        return f"{s.column} {PART_LABEL[s.part]}"
    if s.op == "diff":
        return f"{s.unit.capitalize()} from {s.column} to {'today' if s.use_today else s.column2}"
    return s.column


def _match(columns: list[str], name: str) -> str | None:
    if name in columns:
        return name
    low = name.strip().lower()
    return next((c for c in columns if c.strip().lower() == low), None)


def apply_step(frame: pl.DataFrame, s: DateStep, n: int, o: DateOpsOptions, row_offset: int, today: dt.date):
    """(new frame, stat, change/problem rows, notes, changed, problem count)."""
    notes: list[str] = []
    problems: list[dict] = []
    src = t.find_column(frame, s.column)
    start, failed, amb = read_dates(frame[src], o)
    anchor = src
    bad_masks = [(src, failed)]
    if amb:
        notes.append(f"Step {n}: {src}: {amb:,} date(s) such as 03/04/2024 could be day/month or month/day; they were "
                     f"read {'day first' if o.day_first else 'month first'}.")
    if s.op == "format":
        out = start.dt.to_string(s.format)
    elif s.op == "extract":
        out = extract_part(start, s.part)
    elif s.op == "add":
        res = add_time(start, s.amount, s.unit)
        out = res.cast(pl.Date) if (s.unit in ("days", "weeks", "months", "years") and _date_only(start)) else res
    else:
        if s.use_today:
            end = pl.Series([dt.datetime.combine(today, dt.time())] * len(start), dtype=pl.Datetime("us"))
        else:
            c2 = t.find_column(frame, s.column2)
            end, failed2, amb2 = read_dates(frame[c2], o)
            bad_masks.append((c2, failed2))
            if amb2:
                notes.append(f"Step {n}: {c2}: {amb2:,} ambiguous date(s) were read "
                             f"{'day first' if o.day_first else 'month first'}.")
            if frame.columns.index(c2) > frame.columns.index(src):
                anchor = c2
        out = difference(start, end, s.unit)
    for col, mask in bad_masks:
        for i in [i for i, f in enumerate(mask.to_list()) if f]:
            problems.append({"Step": f"{n}. {s.label()}", "Column": col, "Row": i + row_offset,
                             "Before": str(frame[col][i]), "After": None, "Note": "not a date"})
    # rows with a failed input must not produce a value
    bad = pl.Series([False] * len(out))
    for _c, m in bad_masks:
        bad = bad | m
    out = pl.select(pl.when(~bad).then(out)).to_series() if out.dtype != pl.String else \
        pl.select(pl.when(~bad).then(out)).to_series()

    name = s.target.strip() or (src if s.op in ("format", "add") else _auto_name(s))
    order = list(frame.columns)
    existing = _match(order, name)
    cur, changes, examples, count, changed = frame, [], [], 0, False
    if existing:
        old = as_text(cur[existing])
        new = as_text(out)
        diff = new.ne_missing(old)
        count = int(diff.sum())
        if count:
            changed = True
            if existing != src:
                notes.append(f"Step {n}: the existing column '{existing}' was replaced.")
            idx = [i for i, f in enumerate(diff.to_list()) if f]
            for i in idx[:MAX_CHANGES_SHOWN]:
                changes.append({"Step": f"{n}. {s.label()}", "Column": existing, "Row": i + row_offset,
                                "Before": old[i], "After": new[i], "Note": ""})
            examples = [f"{old[i]} → {new[i]}" for i in idx[:3]]
            cur = cur.with_columns(out.alias(existing))
        result = f"{existing} (in place)"
    else:
        pos = order.index(anchor) + 1
        cur = cur.with_columns(out.alias(name))
        order.insert(pos, name)
        cur = cur.select(order)
        count = int(out.is_not_null().sum())
        changed = True
        examples = [str(v) for v in as_text(out).drop_nulls().head(3).to_list()]
        result = f"{name} (new)"
    stat = {"step": f"{n}. {s.label()}", "column": src if s.op != "diff" or s.use_today else f"{src}, {s.column2}",
            "result": result, "changed": f"{count:,}", "problems": f"{len(problems):,}",
            "examples": "; ".join(examples)}
    return cur, stat, changes + problems[:MAX_CHANGES_SHOWN], notes, changed, len(problems)


def transform_frame(frame: pl.DataFrame, o: DateOpsOptions, row_offset: int):
    today = dt.date.fromisoformat(o.today) if o.today else dt.date.today()
    cur, stats, rows, notes, changed = frame, [], [], [], False
    for n, s in enumerate(o.steps, 1):
        cur, stat, r, ns, did, _b = apply_step(cur, s, n, o, row_offset, today)
        stats.append(stat)
        rows += r
        notes += ns
        changed |= did
    bad = len({(r["Column"], r["Row"]) for r in rows if r["Note"]})      # each bad cell counted once
    return cur, stats, rows, list(dict.fromkeys(notes)), changed, bad


def _build_factory(src: Path, o: DateOpsOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Transforming dates…")
        offset = 2 if o.has_header else 1
        try:
            result, stats, rows, notes, changed, bad = transform_frame(st.frame, o, offset)
        except DateOpsConfigError:
            raise
        except t.TableOpConfigError:
            raise
        except pl.exceptions.PolarsError as exc:
            raise DateOpsConfigError(f"The dates could not be processed: {exc}") from exc
        ctx.check_cancelled()
        blocked = ""
        if bad:
            notes.append(f"{bad:,} value(s) are not dates and give empty results.")
            if o.on_error == "stop":
                blocked = f"{bad:,} value(s) are not dates. Fix the data or choose to turn them into empty cells."
        detail = None
        if rows:
            detail = pl.DataFrame(rows[:MAX_CHANGES_SHOWN], schema={
                "Step": pl.String, "Column": pl.String, "Row": pl.Int64, "Before": pl.String, "After": pl.String,
                "Note": pl.String})
        total = sum(int(x["changed"].replace(",", "")) for x in stats)
        summary = (f"{len(o.steps)} step(s) • {total:,} cell(s) changed or filled • {bad:,} problem value(s) • "
                   f"{result.width} column(s) • {st.frame.height:,} row(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary, detail, blocked)
    return build


def plan_dateops(source: str | Path, options: DateOpsOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = DateOpsOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("dateops", "dates", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the dates already look like this and no column would be added.")


def plan_job(ctx: JobContext, source: str | Path, options: DateOpsOptions) -> JobResult:
    return t.plan_result(plan_dateops(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_dateops(ctx: JobContext, source: str | Path, options: DateOpsOptions) -> JobResult:
    plan = plan_dateops(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
