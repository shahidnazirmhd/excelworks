"""Master Data Comparison (no Qt imports): check that the values of one or more columns exist in a master list kept in
another file (customers, products, cost centres …). Output is a NEW workbook (see core/table_ops.py); neither file is
changed.

Options
  checks        (main column, master column) pairs; each gets its own result column "<main column> check"
  lookup_file / lookup_sheet / lookup_has_header   the master list
  ignore_case, trim   matching rules (on by default); 1 and 1.0 match
  suggest       for values that are not in the master list, name the closest master value (>= 80 % similar)
  output        flag (all rows with the check columns) | valid (only rows where every check passes) |
                invalid (only rows with a value that is not in the master list)
Result column text: "OK", "Not in master list" (or "Not in master list – did you mean 'X'?") or "Empty" (an empty value
is not checked and does not make a row invalid).
XLSX output also gets the worksheets "Not in master" (column, value, rows, suggestion) and, with `list_unused`,
"Master not used" (master values that no row uses).
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.lookup_engine import read_lookup
from core.textops_engine import as_text

TableOpConfigError = t.TableOpConfigError
OUTPUTS = ("flag", "valid", "invalid")
MAX_LISTED = 5000
MAX_DISTINCT_SUGGEST = 2000


class MasterConfigError(t.TableOpConfigError):
    pass


@dataclass
class Check:
    main: str
    master: str


@dataclass
class MasterOptions(t.CommonOptions):
    lookup_file: str = ""
    lookup_sheet: str | None = None
    lookup_has_header: bool = True
    checks: list[Check] = field(default_factory=list)
    ignore_case: bool = True
    trim: bool = True
    suggest: bool = True
    list_unused: bool = False
    output: str = "flag"

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["checks"] = [c if isinstance(c, Check) else Check(**c) for c in d.get("checks", [])]
        return d


def validate_options(o: MasterOptions) -> None:
    if not (o.lookup_file or "").strip():
        raise MasterConfigError("Choose the master list file.")
    if not o.checks:
        raise MasterConfigError("Add at least one pair of columns to check.")
    for c in o.checks:
        if not c.main.strip() or not c.master.strip():
            raise MasterConfigError("Choose a column on both sides of every check.")
    mains = [c.main.strip().lower() for c in o.checks]
    if len(set(mains)) != len(mains):
        raise MasterConfigError("A column is checked twice.")
    if o.output not in OUTPUTS:
        raise MasterConfigError("Output must be flag, valid or invalid.")


def norm(s: pl.Series, o: MasterOptions) -> pl.Series:
    x = as_text(s)
    if o.trim:
        x = x.str.strip_chars()
    if o.ignore_case:
        x = x.str.to_lowercase()
    return pl.select(pl.when(x.str.strip_chars() == "").then(None).otherwise(x)).to_series()


def compare_frames(main: pl.DataFrame, master: pl.DataFrame, o: MasterOptions, row_offset: int):
    """(result, stats, missing detail, not-in-master frame, unused frame, notes, invalid row count)."""
    result = main
    stats, missing_rows, summary_rows, unused_rows, notes = [], [], [], [], []
    invalid = pl.Series([False] * main.height)
    taken = {c.lower() for c in main.columns}
    for chk in o.checks:
        col = t.find_column(main, chk.main)
        try:
            mcol = t.find_column(master, chk.master)
        except t.TableOpConfigError as exc:
            raise MasterConfigError(f"Master list: {exc}") from exc
        key = norm(main[col], o)
        mkeys = norm(master[mcol], o)
        known = set(mkeys.drop_nulls().to_list())
        present = key.is_not_null()
        found = key.is_in(list(known)) if known else pl.Series([False] * len(key))
        miss = present & ~found.fill_null(False)
        shown = as_text(main[col])
        # suggestions for the distinct missing values
        suggest: dict[str, str] = {}
        distinct = (pl.DataFrame({"k": key.filter(miss), "v": shown.filter(miss)})
                    .group_by("k", maintain_order=True).agg(pl.col("v").first(), pl.len().alias("n")))
        if o.suggest and known:
            pool = list(known)
            originals = {}
            for k, v in zip(mkeys.to_list(), as_text(master[mcol]).to_list()):
                if k is not None and k not in originals:
                    originals[k] = v.strip() if v else v
            for k in distinct["k"].head(MAX_DISTINCT_SUGGEST).to_list():
                m = difflib.get_close_matches(k, pool, n=1, cutoff=0.8)
                if m:
                    suggest[k] = originals[m[0]]
            if distinct.height > MAX_DISTINCT_SUGGEST:
                notes.append(f"Suggestions were only made for the first {MAX_DISTINCT_SUGGEST:,} different missing "
                             f"values of '{col}'.")
        name = f"{col} check"
        base, n = name, 2
        while name.lower() in taken:
            name = f"{base} {n}"
            n += 1
        taken.add(name.lower())
        text = pl.Series(["Empty" if not p else "OK" for p in present.to_list()], dtype=pl.String)
        labels = []
        for k, p, m in zip(key.to_list(), present.to_list(), miss.to_list()):
            if not p:
                labels.append("Empty")
            elif m:
                labels.append(f"Not in master list – did you mean '{suggest[k]}'?" if k in suggest else "Not in master list")
            else:
                labels.append("OK")
        result = result.with_columns(pl.Series(name, labels, dtype=pl.String))
        invalid = invalid | miss
        for r in distinct.iter_rows(named=True):
            summary_rows.append({"Column": col, "Value": r["v"], "Rows": r["n"], "Suggestion": suggest.get(r["k"])})
        rows = [i for i, f in enumerate(miss.to_list()) if f]
        for i in rows[:MAX_LISTED]:
            missing_rows.append({"Row": i + row_offset, "Column": col, "Value": shown[i], "Suggestion": suggest.get(key[i])})
        used = set(key.drop_nulls().to_list())
        if o.list_unused:
            seen = set()
            for k, v in zip(mkeys.to_list(), as_text(master[mcol]).to_list()):
                if k is not None and k not in used and k not in seen:
                    seen.add(k)
                    unused_rows.append({"Column": col, "Master column": mcol, "Value": v.strip() if v else v})
        stats.append({"column": col, "master": mcol, "values_checked": f"{int(present.sum()):,}",
                      "distinct_missing": f"{distinct.height:,}", "rows_missing": f"{len(rows):,}",
                      "example": str(distinct["v"][0]) if distinct.height else ""})
    summary = pl.DataFrame(summary_rows, schema={"Column": pl.String, "Value": pl.String, "Rows": pl.Int64,
                                                 "Suggestion": pl.String}) if summary_rows else \
        pl.DataFrame(schema={"Column": pl.String, "Value": pl.String, "Rows": pl.Int64, "Suggestion": pl.String})
    unused = pl.DataFrame(unused_rows, schema={"Column": pl.String, "Master column": pl.String, "Value": pl.String}) \
        if unused_rows else pl.DataFrame(schema={"Column": pl.String, "Master column": pl.String, "Value": pl.String})
    detail = pl.DataFrame(missing_rows, schema={"Row": pl.Int64, "Column": pl.String, "Value": pl.String,
                                                "Suggestion": pl.String}) if missing_rows else None
    added = result.columns[main.width:]
    if o.output == "valid":
        result = result.filter(~invalid).drop(added)
    elif o.output == "invalid":
        result = result.filter(invalid)
    return result, stats, detail, summary, unused, notes, int(invalid.sum())


def _build_factory(src: Path, o: MasterOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        _lp, _ls, master = read_lookup(o, ctx, warnings)
        ctx.progress(60, "Comparing with the master list…")
        result, stats, detail, summary, unused, notes, bad = compare_frames(st.frame, master, o, 2 if o.has_header else 1)
        ctx.check_cancelled()
        extra = {"Not in master": summary}
        if o.list_unused:
            extra["Master not used"] = unused
        blocked = ""
        if o.output == "invalid" and bad == 0:
            blocked = "Every checked value is in the master list, so there is nothing to list."
        elif result.height == 0:
            blocked = "No row passes all checks."
        if bad:
            notes.append(f"{bad:,} row(s) contain a value that is not in the master list.")
        text = (f"{st.frame.height:,} row(s) checked • {st.frame.height - bad:,} OK • {bad:,} with a value not in the "
                f"master list • {master.height:,} master row(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True, stats,
                       warnings + notes, text, detail, blocked, extra)
    return build


def plan_master(source: str | Path, options: MasterOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = MasterOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    lpath = t.check_source(o.lookup_file)
    return t.make_plan("master", "master_check", [src, lpath] if lpath != src else [src], o, _build_factory(src, o), ctx,
                       "Nothing to write.")


def plan_job(ctx: JobContext, source: str | Path, options: MasterOptions) -> JobResult:
    return t.plan_result(plan_master(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_master(ctx: JobContext, source: str | Path, options: MasterOptions) -> JobResult:
    plan = plan_master(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
