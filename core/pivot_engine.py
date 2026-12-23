"""Pivot and Unpivot (no Qt imports). Output is a NEW file (see core/table_ops.py); the source is never changed.

PIVOT   (`mode="pivot"`) turns the distinct values of `pivot_column` into columns:
          index columns   rows of the result (one row per distinct combination)
          pivot column    its values become the new column headers (sorted or in order of appearance; numbers as numbers)
          value column    what is calculated in each cell with `func`:
                          sum | count | average | min | max | first      (numbers read from text like "1,250")
          fill_value      what to write where a combination does not exist (empty, or e.g. 0)
          totals          adds a "Total" column and a "Total" row (sum and count only)
        Index and pivot values are matched ignoring case and surrounding spaces; the first spelling is shown. Blank
        values form a "(blank)" column / one blank row. At most 500 columns.

UNPIVOT (`mode="unpivot"`) turns several columns into rows:
          id columns      stay as they are on every new row
          value columns   each becomes one row per record: its header goes into `variable_name`, its cell into
                          `value_name`. The rows stay grouped by record (row 1: Jan, Feb, Mar, then row 2 …)
          drop_empty      leave out rows whose value is empty
        If the unpivoted columns have different types the values become text.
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
MODES = ("pivot", "unpivot")
FUNCS = ("sum", "count", "average", "min", "max", "first")
MAX_COLUMNS = 500
TOTAL = "Total"
BLANK = "(blank)"
_NUM = TypeConvOptions()


class PivotConfigError(t.TableOpConfigError):
    pass


@dataclass
class PivotOptions(t.CommonOptions):
    mode: str = "pivot"
    index: list[str] = field(default_factory=list)
    pivot_column: str = ""
    value_column: str = ""
    func: str = "sum"
    fill_value: str = ""
    totals: bool = False
    id_columns: list[str] = field(default_factory=list)
    value_columns: list[str] = field(default_factory=list)
    variable_name: str = "Attribute"
    value_name: str = "Value"
    drop_empty: bool = True
    sort_columns: bool = True               # new column order: sorted, or first appearance


def validate_options(o: PivotOptions) -> None:
    if o.mode not in MODES:
        raise PivotConfigError("The mode must be pivot or unpivot.")
    if o.mode == "pivot":
        if not o.index:
            raise PivotConfigError("Choose at least one index column (the columns that stay as rows).")
        if not o.pivot_column.strip():
            raise PivotConfigError("Choose the column whose values become new column headers.")
        if o.func not in FUNCS:
            raise PivotConfigError(f"Unknown calculation '{o.func}'. Use one of: {', '.join(FUNCS)}.")
        if o.func != "count" and not o.value_column.strip():
            raise PivotConfigError("Choose the column with the values to calculate.")
        if o.totals and o.func not in ("sum", "count"):
            raise PivotConfigError("Totals are only available for sum and count.")
        used = [c.strip().lower() for c in o.index] + [o.pivot_column.strip().lower()]
        if len(set(used)) != len(used):
            raise PivotConfigError("The index and pivot columns must be different columns.")
    else:
        if not o.value_columns:
            raise PivotConfigError("Choose at least one column to turn into rows.")
        if not o.variable_name.strip() or not o.value_name.strip():
            raise PivotConfigError("Enter names for the two new columns.")
        if o.variable_name.strip().lower() == o.value_name.strip().lower():
            raise PivotConfigError("The two new columns need different names.")
        both = {c.strip().lower() for c in o.id_columns} & {c.strip().lower() for c in o.value_columns}
        if both:
            raise PivotConfigError(f"Column '{sorted(both)[0]}' cannot be both an id column and a column to turn into rows.")


# --------------------------------------------------------------------------- pivot
def _norm(s: pl.Series) -> pl.Series:
    x = as_text(s).str.strip_chars().str.to_lowercase()
    return pl.select(pl.when(x == "").then(None).otherwise(x)).to_series()


def _fill(text: str):
    v = text.strip()
    if not v:
        return None
    try:
        f = float(v.replace(",", ""))
        return int(f) if f == int(f) else f
    except ValueError:
        return v


def _sorted_labels(labels: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """labels = (normalized key, shown text); numbers sort as numbers, blank last."""
    def num(x):
        try:
            return float(x.replace(",", ""))
        except ValueError:
            return None
    real = [l for l in labels if l[0] != "\x00blank"]
    blank = [l for l in labels if l[0] == "\x00blank"]
    if real and all(num(l[1]) is not None for l in real):
        real.sort(key=lambda l: num(l[1]))
    else:
        real.sort(key=lambda l: l[0])
    return real + blank


def pivot_frame(frame: pl.DataFrame, o: PivotOptions):
    index = [t.find_column(frame, c) for c in o.index]
    pcol = t.find_column(frame, o.pivot_column)
    vcol = t.find_column(frame, o.value_column) if o.value_column.strip() else None
    notes: list[str] = []
    unreadable = 0
    if o.func == "count":
        vals = _blank_text(frame[vcol]) if (vcol and frame[vcol].dtype == pl.String) else \
            (frame[vcol] if vcol else pl.Series([1] * frame.height))
    elif o.func in ("sum", "average"):
        raw = frame[vcol]
        if raw.dtype in (pl.Date, pl.Datetime):
            raise PivotConfigError(f"Column '{vcol}' holds dates; sum and average need numbers.")
        if raw.dtype == pl.String:
            vals = _to_float(raw, _NUM)
            unreadable = int((_blank_text(raw).is_not_null() & vals.is_null()).sum())
        else:
            vals = raw.cast(pl.Float64)
    else:
        raw = frame[vcol]
        if raw.dtype == pl.String and o.func != "first":
            txt, num = _blank_text(raw), _to_float(raw, _NUM)
            vals = num if bool((txt.is_null() | num.is_not_null()).all()) else txt
        else:
            vals = _blank_text(raw) if raw.dtype == pl.String else raw
    if unreadable:
        notes.append(f"{unreadable:,} value(s) in '{vcol}' are not numbers and were left out.")
    work = pl.DataFrame({"__v": vals})
    keys = []
    for i, c in enumerate(index):
        work = work.with_columns(frame[c].alias(f"i{i}"), _norm(frame[c]).fill_null("\x00blank").alias(f"ni{i}"))
        keys.append(f"ni{i}")
    work = work.with_columns(frame[pcol].alias("p"), _norm(frame[pcol]).fill_null("\x00blank").alias("np"))
    agg = {"sum": pl.col("__v").sum(), "count": pl.col("__v").count(), "average": pl.col("__v").mean(),
           "min": pl.col("__v").min(), "max": pl.col("__v").max(),
           "first": pl.col("__v").drop_nulls().first()}[o.func]
    if o.func == "sum":
        agg = pl.when(pl.col("__v").count() > 0).then(pl.col("__v").sum())
    cells = work.group_by(keys + ["np"], maintain_order=True).agg(
        [pl.col(f"i{i}").first() for i in range(len(index))] + [pl.col("p").first(), agg.alias("__cell")])
    labels = [(r["np"], str(r["p"]) if r["p"] is not None and str(r["p"]).strip() else BLANK)
              for r in cells.select("np", "p").unique(subset=["np"], maintain_order=True).to_dicts()]
    if o.sort_columns:
        labels = _sorted_labels(labels)
    if len(labels) > MAX_COLUMNS:
        raise PivotConfigError(f"'{pcol}' has {len(labels):,} different values; a pivot would need that many columns "
                               f"(the limit is {MAX_COLUMNS}). Choose a column with fewer values.")
    used = {c.lower() for c in index}
    names: dict[str, str] = {}
    for key, shown in labels:
        name = shown.strip()
        base, n = name, 2
        while name.lower() in used or name.lower() == TOTAL.lower() and o.totals:
            name = f"{base} ({n})"
            n += 1
        used.add(name.lower())
        names[key] = name
    cells = cells.with_columns(pl.col("np").replace_strict(names, default=None).alias("__col"))
    rows = cells.group_by(keys, maintain_order=True).agg([pl.col(f"i{i}").first() for i in range(len(index))])
    wide = cells.pivot(on="__col", index=keys, values="__cell", aggregate_function="first", maintain_order=True)
    res = rows.join(wide, on=keys, how="left", maintain_order="left").drop(keys)
    res = res.rename({f"i{i}": c for i, c in enumerate(index)})
    res = res.select(index + [names[k] for k, _ in labels])
    for c in index:                                         # blank index values are shown as empty cells
        if res[c].dtype == pl.String:
            res = res.with_columns(pl.when(res[c].str.strip_chars() == "").then(None).otherwise(res[c]).alias(c))
    value_cols = [names[k] for k, _ in labels]
    fill = _fill(o.fill_value)
    if fill is not None:
        res = res.with_columns([pl.col(c).fill_null(fill) for c in value_cols]) if not isinstance(fill, str) else \
            res.with_columns([pl.col(c).cast(pl.String).fill_null(fill) for c in value_cols])
    if o.totals:
        num_cols = value_cols
        res = res.with_columns([res[c].cast(pl.Float64, strict=False).alias(c) for c in num_cols])
        res = res.with_columns(pl.sum_horizontal(num_cols).alias(TOTAL))
        if res[index[0]].dtype != pl.String:
            res = res.with_columns(as_text(res[index[0]]).alias(index[0]))
        total_row = {c: None for c in res.columns}
        total_row[index[0]] = TOTAL
        for c in num_cols + [TOTAL]:
            total_row[c] = float(res[c].sum() or 0)
        tr = pl.DataFrame([total_row], schema=dict(res.schema))
        res = pl.concat([res, tr])
        value_cols = value_cols + [TOTAL]
    res = res.with_columns([finalize(res[c].cast(pl.Float64)) if res[c].dtype in (pl.Float64, pl.Float32) else res[c]
                            for c in value_cols])
    stats = [{"item": "Rows in the source", "value": f"{frame.height:,}"},
             {"item": "Rows in the result", "value": f"{res.height:,}"},
             {"item": f"New columns (values of {pcol})", "value": f"{len(labels):,}"},
             {"item": "Calculation", "value": f"{o.func}" + (f" of {vcol}" if vcol else "")}]
    return res, stats, notes


# --------------------------------------------------------------------------- unpivot
def unpivot_frame(frame: pl.DataFrame, o: PivotOptions):
    ids = [t.find_column(frame, c) for c in o.id_columns]
    vals = [t.find_column(frame, c) for c in o.value_columns]
    notes: list[str] = []
    clash = {c.lower() for c in ids}
    for nm in (o.variable_name.strip(), o.value_name.strip()):
        if nm.lower() in clash:
            raise PivotConfigError(f"The new column name '{nm}' is already used by an id column.")
    work = frame.select(ids + vals)
    dtypes = {work[c].dtype for c in vals}
    if len(dtypes) > 1:
        work = work.with_columns([as_text(work[c]).alias(c) for c in vals])
        notes.append("The unpivoted columns have different types, so the values are written as text.")
    work = work.with_row_index("__r")
    long = work.unpivot(on=vals, index=["__r"] + ids, variable_name=o.variable_name.strip(),
                        value_name=o.value_name.strip())
    long = long.sort("__r", maintain_order=True)
    dropped = 0
    if o.drop_empty:
        v = long[o.value_name.strip()]
        empty = v.is_null() | ((v.str.strip_chars() == "").fill_null(False) if v.dtype == pl.String else pl.Series([False] * len(v)))
        dropped = int(empty.sum())
        long = long.filter(~empty)
    res = long.drop("__r").select(ids + [o.variable_name.strip(), o.value_name.strip()])
    stats = [{"item": "Records in the source", "value": f"{frame.height:,}"},
             {"item": "Columns turned into rows", "value": f"{len(vals):,}"},
             {"item": "Empty values left out", "value": f"{dropped:,}"},
             {"item": "Rows in the result", "value": f"{res.height:,}"}]
    return res, stats, notes


def _build_factory(src: Path, o: PivotOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Reshaping…")
        result, stats, notes = pivot_frame(st.frame, o) if o.mode == "pivot" else unpivot_frame(st.frame, o)
        ctx.check_cancelled()
        if result.height == 0:
            raise PivotConfigError("The result would be empty.")
        summary = (f"{st.frame.height:,} row(s) → {result.height:,} row(s) × {result.width} column(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True,
                       stats, warnings + notes, summary)
    return build


def plan_pivot(source: str | Path, options: PivotOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = PivotOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("pivot", "pivot" if o.mode == "pivot" else "unpivot", [src], o, _build_factory(src, o), ctx,
                       "Nothing to write.")


def plan_job(ctx: JobContext, source: str | Path, options: PivotOptions) -> JobResult:
    return t.plan_result(plan_pivot(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_pivot(ctx: JobContext, source: str | Path, options: PivotOptions) -> JobResult:
    plan = plan_pivot(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
