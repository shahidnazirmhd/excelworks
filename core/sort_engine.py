"""Sort Data (no Qt imports): multi-column, stable sorting of one worksheet, written to a NEW file.

Sort key options (first key is the most important)
  mode    auto     numbers, dates and yes/no sort by value, text sorts alphabetically
          text     alphabetical; case ignored unless `case_sensitive`
          natural  like text but "file2" comes before "file10"
          number   text such as "1,250.50" or "$40" is read as a number first
          date     text such as 2024-03-31 or 31/03/2024 is read as a date first
  order   ascending or descending (`descending`)
  blanks  last (default) or first (`nulls_last`); empty and blank-only text count as blank. Cells that cannot be
          read in `number`/`date` mode count as blank and are reported.
The sort is stable: rows with equal keys keep their original order. "Original Row" can be added so the old order can
be restored. The plan writes nothing and reports how many rows change position; an already sorted sheet blocks Export.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult

MODES = ("auto", "text", "natural", "number", "date")
TableOpConfigError = t.TableOpConfigError


class SortConfigError(t.TableOpConfigError):
    pass


@dataclass
class SortKey:
    column: str
    descending: bool = False
    mode: str = "auto"
    case_sensitive: bool = False
    nulls_last: bool = True

    def describe(self) -> str:
        return f"{self.column} ({'Z→A / high→low' if self.descending else 'A→Z / low→high'})"


@dataclass
class SortOptions(t.CommonOptions):
    keys: list[SortKey] = field(default_factory=list)
    add_original_row: bool = False

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["keys"] = [k if isinstance(k, SortKey) else SortKey(**k) for k in d.get("keys", [])]
        return d


def validate_options(o: SortOptions) -> None:
    if not o.keys:
        raise SortConfigError("Add at least one column to sort by.")
    seen = set()
    for k in o.keys:
        if not str(k.column).strip():
            raise SortConfigError("Choose a column for every sort level.")
        if k.mode not in MODES:
            raise SortConfigError(f"Unknown sort mode '{k.mode}'. Use one of: {', '.join(MODES)}.")
        key = k.column.strip().lower()
        if key in seen:
            raise SortConfigError(f"Column '{k.column}' is used twice. Each column can be a sort level only once.")
        seen.add(key)


_NUM_JUNK = re.compile(r"[,\s$€£¥%]")


def _natural(value: str | None) -> str | None:
    if value is None:
        return None
    return re.sub(r"\d+", lambda m: m.group().zfill(20), value.lower())


def _blank_to_null(s: pl.Series) -> pl.Series:
    return pl.select(pl.when(s.str.strip_chars() == "").then(None).otherwise(s)).to_series()


def _key_series(frame: pl.DataFrame, k: SortKey, col: str) -> tuple[pl.Series, int]:
    """(sortable series, number of cells that were not understood)."""
    s = frame[col]
    is_text = s.dtype == pl.String
    mode = k.mode
    if mode == "auto":
        mode = "text" if is_text else "value"
    if mode in ("text", "natural"):
        text = s.cast(pl.String) if not is_text else s
        text = _blank_to_null(text)
        if mode == "natural":
            return pl.Series([_natural(v) for v in text.to_list()], dtype=pl.String), 0
        return (text if k.case_sensitive else text.str.to_lowercase()), 0
    if mode == "value":
        return s, 0
    if mode == "number":
        if is_text:
            cleaned = _blank_to_null(s).str.replace_all(_NUM_JUNK.pattern, "")
            out = cleaned.cast(pl.Float64, strict=False)
            bad = int((out.is_null() & cleaned.is_not_null()).sum())
            return out, bad
        try:
            return s.cast(pl.Float64), 0
        except pl.exceptions.PolarsError as exc:
            raise SortConfigError(f"Column '{col}' cannot be sorted as numbers.") from exc
    # date
    if is_text:
        text = _blank_to_null(s).str.strip_chars()
        as_dt = pl.select(pl.coalesce(text.str.to_date(strict=False).cast(pl.Datetime("us")),
                                      text.str.to_datetime(strict=False).cast(pl.Datetime("us")))).to_series()
        bad = int((as_dt.is_null() & text.is_not_null()).sum())
        return as_dt, bad
    if s.dtype in (pl.Date, pl.Datetime):
        return s, 0
    raise SortConfigError(f"Column '{col}' does not contain dates.")


def sort_frame(frame: pl.DataFrame, o: SortOptions, row_offset: int) -> tuple[pl.DataFrame, int, list[dict], list[str]]:
    """Returns (sorted frame, rows that changed position, stats rows, notes)."""
    keys: list[pl.Series] = []
    stats: list[dict] = []
    notes: list[str] = []
    for i, k in enumerate(o.keys, start=1):
        col = t.find_column(frame, k.column)
        series, bad = _key_series(frame, k, col)
        keys.append(series.alias(f"__k{i}"))
        note = ""
        if bad:
            note = f"{bad:,} cell(s) could not be read as {k.mode} and sort as blank"
            notes.append(f"{col}: {note}.")
        stats.append({"key": i, "column": col, "how": k.mode, "order": "Descending" if k.descending else "Ascending",
                      "blanks": "first" if not k.nulls_last else "last", "note": note})
    work = frame.with_columns(keys).with_row_index("__i")
    names = [f"__k{i}" for i in range(1, len(keys) + 1)]
    ordered = work.sort(names, descending=[k.descending for k in o.keys], nulls_last=[k.nulls_last for k in o.keys],
                        maintain_order=True)
    original = ordered["__i"]
    moved = int((original != pl.Series(range(frame.height), dtype=original.dtype)).sum())
    result = ordered.drop(["__i", *names])
    if o.add_original_row:
        name = "Original Row"
        while name in result.columns:
            name += "_"
        result = result.with_columns((original.cast(pl.Int64) + row_offset).alias(name))
    return result, moved, stats, notes


def _build_factory(src: Path, o: SortOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        if st.frame.height == 0:
            raise SortConfigError("The worksheet has no data rows to sort.")
        ctx.progress(55, "Sorting…")
        result, moved, stats, notes = sort_frame(st.frame, o, 2 if o.has_header else 1)
        ctx.check_cancelled()
        if moved == 0:
            notes.append("The data is already in this order.")
        changed = moved > 0 or o.add_original_row
        summary = f"{st.frame.height:,} row(s) sorted by {', '.join(k.describe() for k in o.keys)} • " \
                  f"{moved:,} row(s) change position"
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary)
    return build


def plan_sort(source: str | Path, options: SortOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = SortOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("sort", "sorted", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the data is already in this order.")


def plan_job(ctx: JobContext, source: str | Path, options: SortOptions) -> JobResult:
    return t.plan_result(plan_sort(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_sort(ctx: JobContext, source: str | Path, options: SortOptions) -> JobResult:
    plan = plan_sort(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
