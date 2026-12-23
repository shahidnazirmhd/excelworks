"""Data Cleaning (no Qt imports): tidy the values, headers, blank rows and blank columns of one worksheet.

Steps run in this order, only the ones that are switched on, on the chosen columns (default: every TEXT column;
numbers, dates and yes/no columns are never touched by the text steps):
  1 clean_headers        trim the column names and collapse repeated spaces (names stay unique)
  2 remove_invisible     delete control and zero-width characters and soft hyphens; no-break spaces become spaces
  3 normalize_punctuation curly quotes become ' and ", en/em dashes become -, the ellipsis becomes ...
  4 trim                 remove spaces at the start and end of a cell
  5 collapse_spaces      several spaces/tabs in a row become one space
  6 case                 keep | upper | lower | title (every word starts with a capital)
  7 blank_to_null        whitespace-only cells become empty; `null_tokens` (e.g. N/A, NULL, -) count as empty too
  8 fill_down            an empty cell takes the value of the cell above (chosen columns, any type)
  9 remove_blank_rows    rows in which every cell is empty;   10 remove_blank_columns   columns that are empty
The plan counts the cells changed by every step, shows a before/after preview and writes nothing. A plan that changes
nothing blocks Export. Sources are never modified; the output is a new file (see core/table_ops.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult

TableOpConfigError = t.TableOpConfigError
CASES = ("keep", "upper", "lower", "title")
DEFAULT_TOKENS = ["N/A", "NA", "NULL", "NONE", "-", "--", "#N/A", "nan"]
_INVISIBLE = "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f­​-‍⁠﻿]"


class CleaningConfigError(t.TableOpConfigError):
    pass


@dataclass
class CleaningOptions(t.CommonOptions):
    columns: list[str] | None = None            # None = all text columns
    clean_headers: bool = False
    remove_invisible: bool = True
    normalize_punctuation: bool = False
    trim: bool = True
    collapse_spaces: bool = True
    case: str = "keep"
    blank_to_null: bool = True
    null_tokens: list[str] = field(default_factory=list)
    fill_down: bool = False
    remove_blank_rows: bool = True
    remove_blank_columns: bool = False


def validate_options(o: CleaningOptions) -> None:
    if o.case not in CASES:
        raise CleaningConfigError(f"Case must be one of: {', '.join(CASES)}.")
    if o.columns is not None and not o.columns:
        raise CleaningConfigError("Choose at least one column, or clean all text columns.")


def _clean_header(name: str) -> str:
    import re
    return re.sub(r"\s+", " ", name.strip())


def clean_headers(frame: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    new, seen, changed = [], {}, 0
    for c in frame.columns:
        base = _clean_header(c) or "Column"
        name, k = base, 2
        while name.casefold() in seen:
            name = f"{base}_{k}"
            k += 1
        seen[name.casefold()] = True
        new.append(name)
        changed += name != c
    return (frame.rename(dict(zip(frame.columns, new))) if changed else frame), changed


def _text_steps(o: CleaningOptions) -> list[tuple[str, callable]]:
    steps = []
    if o.remove_invisible:
        steps.append(("Remove invisible characters",
                      lambda e: e.str.replace_all(" ", " ", literal=True).str.replace_all(_INVISIBLE, "")))
    if o.normalize_punctuation:
        def punct(e):
            for a, b in (("[‘’‚‛]", "'"), ("[“”„‟]", '"'),
                         ("[–—−]", "-"), ("…", "...")):
                e = e.str.replace_all(a, b)
            return e
        steps.append(("Straighten quotes and dashes", punct))
    if o.trim:
        steps.append(("Trim spaces", lambda e: e.str.strip_chars()))
    if o.collapse_spaces:
        steps.append(("Collapse repeated spaces", lambda e: e.str.replace_all(r"[ \t]{2,}", " ")))
    if o.case != "keep":
        steps.append((f"Change case ({o.case})", {"upper": lambda e: e.str.to_uppercase(),
                                                  "lower": lambda e: e.str.to_lowercase(),
                                                  "title": lambda e: e.str.to_titlecase()}[o.case]))
    if o.blank_to_null:
        tokens = {x.strip().casefold() for x in o.null_tokens if x.strip()}

        def blanks(e):
            stripped = e.str.strip_chars()
            hit = stripped == ""
            if tokens:
                hit = hit | stripped.str.to_lowercase().is_in(sorted(tokens))
            return pl.when(hit).then(None).otherwise(e)
        steps.append(("Blank and placeholder cells → empty", blanks))
    return steps


def clean_frame(frame: pl.DataFrame, o: CleaningOptions) -> tuple[pl.DataFrame, list[dict], bool]:
    stats: list[dict] = []
    changed = False
    if o.columns is None:
        text_cols = [c for c in frame.columns if frame.schema[c] == pl.String]
        scope = text_cols
        any_cols = text_cols
    else:
        scope = [t.find_column(frame, c) for c in o.columns]
        text_cols = [c for c in scope if frame.schema[c] == pl.String]
        any_cols = scope
    work = frame
    if o.clean_headers:
        work, n = clean_headers(work)
        rename = dict(zip(frame.columns, work.columns))
        scope = [rename[c] for c in scope]
        text_cols = [rename[c] for c in text_cols]
        any_cols = [rename[c] for c in any_cols]
        stats.append({"step": "Clean column names", "cells": f"{n:,} name(s)", "note": ""})
        changed |= n > 0
    for label, fn in _text_steps(o):
        if not text_cols:
            stats.append({"step": label, "cells": "0", "note": "no text columns in scope"})
            continue
        new = work.with_columns([fn(pl.col(c)).alias(c) for c in text_cols])
        cells = sum(int(new[c].ne_missing(work[c]).sum()) for c in text_cols)
        work = new
        stats.append({"step": label, "cells": f"{cells:,}", "note": ""})
        changed |= cells > 0
    if o.fill_down:
        before_nulls = sum(work[c].null_count() for c in any_cols)
        work = work.with_columns([pl.col(c).fill_null(strategy="forward") for c in any_cols])
        filled = before_nulls - sum(work[c].null_count() for c in any_cols)
        stats.append({"step": "Fill empty cells from above", "cells": f"{filled:,}", "note": ""})
        changed |= filled > 0
    if o.remove_blank_rows:
        blank_cols = work.columns
        mask = work.select(pl.all_horizontal([pl.col(c).is_null() | (pl.col(c).cast(pl.String).str.strip_chars() == "")
                                              for c in blank_cols]).alias("b"))["b"] if work.width else None
        n = int(mask.sum()) if mask is not None else 0
        if n:
            work = work.filter(~mask)
        stats.append({"step": "Remove blank rows", "cells": f"{n:,} row(s)", "note": ""})
        changed |= n > 0
    if o.remove_blank_columns:
        empty = [c for c in work.columns
                 if work.height == 0 or (work[c].is_null() | (work[c].cast(pl.String).str.strip_chars() == "")).all()]
        if empty and len(empty) == work.width:
            raise CleaningConfigError("Every column is empty, so removing blank columns would leave nothing.")
        if empty:
            work = work.drop(empty)
        stats.append({"step": "Remove blank columns", "cells": f"{len(empty):,} column(s)",
                      "note": ", ".join(empty[:5]) + ("…" if len(empty) > 5 else "")})
        changed |= bool(empty)
    for i, s in enumerate(stats, start=1):
        s["#"] = i
    return work, stats, changed


def _build_factory(src: Path, o: CleaningOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Cleaning…")
        result, stats, changed = clean_frame(st.frame, o)
        ctx.check_cancelled()
        notes = []
        if o.columns is None and not [c for c in st.frame.columns if st.frame.schema[c] == pl.String]:
            notes.append("This worksheet has no text columns; only the row and column steps can apply.")
        summary = (f"{st.frame.height:,} → {result.height:,} row(s) • {st.frame.width} → {result.width} column(s) • "
                   f"{sum(1 for s in stats if s['cells'] not in ('0', '0 row(s)', '0 column(s)', '0 name(s)'))} "
                   "step(s) change something")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary)
    return build


def plan_cleaning(source: str | Path, options: CleaningOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = CleaningOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    return t.make_plan("cleaning", "cleaned", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the data is already clean for these settings.")


def plan_job(ctx: JobContext, source: str | Path, options: CleaningOptions) -> JobResult:
    return t.plan_result(plan_cleaning(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_cleaning(ctx: JobContext, source: str | Path, options: CleaningOptions) -> JobResult:
    plan = plan_cleaning(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
