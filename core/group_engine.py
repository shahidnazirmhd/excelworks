"""Group and Aggregate (no Qt imports): summarise one worksheet by one or more columns (a "pivot-lite" / GROUP BY).
Output is a NEW file (see core/table_ops.py); the source is never changed.

Options: `group_by` (none = one total row), `aggs` (column, function, optional name) and
  sum | average | median | min | max | count | count_unique | first | last | join
  sum/average/median   read numbers (text such as "1,250", "$7", "(40)" is read as a number)
  min/max              compare as numbers when the column is numeric or every value is a number, as dates for date
                       columns, otherwise as text
  count                non-empty cells;  count_unique  different non-empty values (case/space rules below)
  first/last           first/last non-empty value;  join  the different non-empty values joined with ", "
`count_rows` adds a "Rows" column. Groups are found ignoring case and surrounding spaces (`ignore_case`, `trim`, both on by
default); the first spelling met is shown. Blank keys form one group (shown empty). `sort` orders the groups by the group
columns (blanks last), otherwise groups appear in the order of first appearance.
A non-empty cell that cannot be read as a number is left out of sum/average/median and listed in the preview.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.formula_engine import finalize
from core.job import JobContext, JobResult
from core.textops_engine import as_text
from core.typeconv_engine import TypeConvOptions, _blank_text, _to_float

TableOpConfigError = t.TableOpConfigError
FUNCS = ("sum", "average", "median", "min", "max", "count", "count_unique", "first", "last", "join")
NUMERIC_FUNCS = ("sum", "average", "median")
FUNC_LABEL = {"sum": "Sum", "average": "Average", "median": "Median", "min": "Min", "max": "Max", "count": "Count",
              "count_unique": "Unique count", "first": "First", "last": "Last", "join": "Values"}
MAX_LISTED = 5000
_NUM = TypeConvOptions()


class GroupConfigError(t.TableOpConfigError):
    pass


@dataclass
class Agg:
    column: str
    func: str = "sum"
    name: str = ""


@dataclass
class GroupOptions(t.CommonOptions):
    group_by: list[str] = field(default_factory=list)
    aggs: list[Agg] = field(default_factory=list)
    count_rows: bool = True
    ignore_case: bool = True
    trim: bool = True
    sort: bool = True

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["aggs"] = [a if isinstance(a, Agg) else Agg(**a) for a in d.get("aggs", [])]
        return d


def out_name(a: Agg) -> str:
    return a.name.strip() or f"{FUNC_LABEL[a.func]} of {a.column}"


def validate_options(o: GroupOptions) -> None:
    if not o.aggs and not o.count_rows:
        raise GroupConfigError("Add at least one calculation, or tick 'count rows'.")
    names = [g.strip().lower() for g in o.group_by]
    if len(set(names)) != len(names):
        raise GroupConfigError("A group column is listed twice.")
    out = [g.strip().lower() for g in o.group_by] + (["rows"] if o.count_rows else [])
    for a in o.aggs:
        if a.func not in FUNCS:
            raise GroupConfigError(f"Unknown calculation '{a.func}'. Use one of: {', '.join(FUNCS)}.")
        if not a.column.strip():
            raise GroupConfigError("Choose a column for every calculation.")
        out.append(out_name(a).strip().lower())
    dup = {n for n in out if out.count(n) > 1}
    if dup:
        raise GroupConfigError(f"The result would have two columns named '{sorted(dup)[0]}'. Give the calculations "
                               "different names.")


def _key_text(s: pl.Series, o: GroupOptions) -> pl.Series:
    x = as_text(s)
    if o.trim:
        x = x.str.strip_chars()
    if o.ignore_case:
        x = x.str.to_lowercase()
    return pl.select(pl.when(x.str.strip_chars() == "").then(None).otherwise(x)).to_series()


def _numbers(s: pl.Series, unreadable: list[tuple[str, int, str]], col: str) -> pl.Series:
    if s.dtype in (pl.Date, pl.Datetime):
        raise GroupConfigError(f"Column '{col}' holds dates; sum, average and median need numbers.")
    if s.dtype != pl.String:
        return pl.select(pl.when(s.cast(pl.Float64).is_finite()).then(s.cast(pl.Float64))).to_series()
    out = _to_float(s, _NUM)
    had = _blank_text(s).is_not_null()
    for i in [i for i, f in enumerate((had & out.is_null()).to_list()) if f]:
        unreadable.append((col, i, str(s[i])))
    return out


def _min_max_series(s: pl.Series) -> pl.Series:
    if s.dtype == pl.String:
        text = _blank_text(s)
        num = _to_float(s, _NUM)
        if bool((text.is_null() | num.is_not_null()).all()):
            return num
        return text
    return s


def aggregate_frame(frame: pl.DataFrame, o: GroupOptions, row_offset: int):
    """(result, stats, unreadable rows, notes)."""
    groups = [t.find_column(frame, g) for g in o.group_by]
    work = pl.DataFrame({"__row": pl.Series(range(frame.height), dtype=pl.Int64)})
    unreadable: list[tuple[str, int, str]] = []
    specs = []
    stats: list[dict] = []
    exprs: list[pl.Expr] = []
    if groups:
        keys = [_key_text(frame[g], o).fill_null("\x00blank") for g in groups]
        work = work.with_columns(pl.concat_str(keys, separator="\x1f").alias("__key"))
        for i, g in enumerate(groups):
            raw = frame[g]
            if raw.dtype == pl.String and o.trim:
                raw = pl.select(pl.when(raw.str.strip_chars() == "").then(None).otherwise(raw.str.strip_chars())).to_series()
            work = work.with_columns(raw.alias(f"g{i}"))
            order_key = _key_text(raw, o) if raw.dtype == pl.String else raw
            work = work.with_columns(order_key.alias(f"o{i}"))
    else:
        work = work.with_columns(pl.lit(0).alias("__key"))
    if o.count_rows:
        exprs.append(pl.len().cast(pl.Int64).alias("Rows"))
    for i, a in enumerate(o.aggs):
        col = t.find_column(frame, a.column)
        src = frame[col]
        before = len(unreadable)
        name = out_name(a)
        c = f"v{i}"
        if a.func in NUMERIC_FUNCS:
            work = work.with_columns(_numbers(src, unreadable, col).alias(c))
            e = {"sum": pl.col(c).sum(), "average": pl.col(c).mean(), "median": pl.col(c).median()}[a.func]
            if a.func == "sum":                                   # a group with no numbers at all has no sum
                e = pl.when(pl.col(c).count() > 0).then(pl.col(c).sum())
        elif a.func in ("min", "max"):
            work = work.with_columns(_min_max_series(src).alias(c))
            e = pl.col(c).min() if a.func == "min" else pl.col(c).max()
        else:
            txt = _blank_text(src) if src.dtype == pl.String else src
            if a.func == "count":
                work = work.with_columns(txt.alias(c))
                e = pl.col(c).count()
            elif a.func == "count_unique":
                norm = _key_text(src, o)
                work = work.with_columns(norm.alias(c))
                e = pl.col(c).drop_nulls().n_unique()
            elif a.func in ("first", "last"):
                work = work.with_columns(txt.alias(c))
                e = pl.col(c).drop_nulls().first() if a.func == "first" else pl.col(c).drop_nulls().last()
            else:
                txt = as_text(src)
                txt = pl.select(pl.when(txt.str.strip_chars() == "").then(None).otherwise(txt.str.strip_chars())).to_series()
                work = work.with_columns(txt.alias(c))
                e = pl.col(c).drop_nulls().unique(maintain_order=True).str.join(", ")
        exprs.append(e.alias(name))
        specs.append((a, col, name, len(unreadable) - before))
    shown = [pl.col(f"g{i}").first().alias(g) for i, g in enumerate(groups)]
    order = [pl.col(f"o{i}").first().alias(f"__o{i}") for i in range(len(groups))]
    res = work.group_by("__key", maintain_order=True).agg(shown + order + exprs)
    if o.sort and groups:
        res = res.sort([f"__o{i}" for i in range(len(groups))], nulls_last=True, maintain_order=True)
    res = res.drop("__key")
    cols = groups + (["Rows"] if o.count_rows else []) + [n for _a, _c, n, _u in specs]
    res = res.select(cols)
    fixed = []
    for _a, _c, n, _u in specs:
        s = res[n]
        fixed.append(finalize(s) if s.dtype in (pl.Float64, pl.Float32) else s)
    for s in fixed:
        res = res.with_columns(s)
    for a, col, name, bad in specs:
        stats.append({"result": name, "function": FUNC_LABEL[a.func], "column": col,
                      "unreadable": f"{bad:,}" if a.func in NUMERIC_FUNCS else "", "example": ""})
    for st, s in zip(stats, [x for x in cols if x in {n for _a, _c, n, _u in specs}]):
        vals = res[s].drop_nulls().head(2).to_list()
        st["example"] = "; ".join(str(v) for v in vals)
    detail = None
    notes: list[str] = []
    unreadable = list(dict.fromkeys(unreadable))                  # a cell used by several calculations counts once
    if unreadable:
        detail = pl.DataFrame({"Column": [u[0] for u in unreadable[:MAX_LISTED]],
                               "Row": [u[1] + row_offset for u in unreadable[:MAX_LISTED]],
                               "Value": [u[2] for u in unreadable[:MAX_LISTED]],
                               "Note": ["not a number, left out"] * min(len(unreadable), MAX_LISTED)})
        notes.append(f"{len(unreadable):,} value(s) are not numbers and were left out of the calculations.")
    return res, stats, detail, notes


def _build_factory(src: Path, o: GroupOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Grouping…")
        offset = 2 if o.has_header else 1
        result, stats, detail, notes = aggregate_frame(st.frame, o, offset)
        ctx.check_cancelled()
        summary = (f"{result.height:,} group(s) from {st.frame.height:,} row(s) • {result.width} column(s)"
                   if o.group_by else f"1 total row from {st.frame.height:,} row(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True,
                       stats, warnings + notes, summary, detail)
    return build


def plan_group(source: str | Path, options: GroupOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = GroupOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("group", "summary", [src], o, _build_factory(src, o), ctx, "Nothing to write.")


def plan_job(ctx: JobContext, source: str | Path, options: GroupOptions) -> JobResult:
    return t.plan_result(plan_group(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_group(ctx: JobContext, source: str | Path, options: GroupOptions) -> JobResult:
    plan = plan_group(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
