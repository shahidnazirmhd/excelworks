"""Lookup and Join (no Qt imports): bring columns from a second worksheet (the lookup table) into the main worksheet
by matching key columns, like VLOOKUP/XLOOKUP, or keep only matching / non-matching rows. Output is a NEW file
(see core/table_ops.py); the main and the lookup file are never changed.

Options
  keys          one or more (main column, lookup column) pairs; all must match
  bring         lookup columns to add (empty = every lookup column that is not a key)
  join_type     left   keep every main row; unmatched rows get empty lookup cells   (VLOOKUP)
                inner  keep only main rows that have a match
                full   left + the lookup rows that matched no main row (added at the end)
                anti   keep only main rows that have NO match (the "not found" list); nothing is added
  duplicates    what to do when a key occurs more than once in the lookup table:
                first | last (use that record) | error (stop, with examples) | all (one result row per match)
  ignore_case, trim   key matching rules (both on by default); 1 and 1.0 match; empty keys never match
  suffix        added to a brought column whose name already exists in the main table (" (lookup)")
  status_column adds "Lookup status" (Found / Not found / Only in lookup table)
Main rows keep their order. The preview lists the main rows that were not found.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.excel_reader import FileReadError, read_table
from core.job import JobContext, JobResult
from core.textops_engine import as_text

TableOpConfigError = t.TableOpConfigError
JOIN_TYPES = ("left", "inner", "full", "anti")
DUPLICATES = ("first", "last", "error", "all")
STATUS = "Lookup status"
MAX_LISTED = 5000
SEP = "\x1f"


class LookupConfigError(t.TableOpConfigError):
    pass


@dataclass
class KeyPair:
    main: str
    lookup: str


@dataclass
class LookupOptions(t.CommonOptions):
    lookup_file: str = ""
    lookup_sheet: str | None = None
    lookup_has_header: bool = True
    keys: list[KeyPair] = field(default_factory=list)
    bring: list[str] = field(default_factory=list)
    join_type: str = "left"
    duplicates: str = "first"
    ignore_case: bool = True
    trim: bool = True
    suffix: str = " (lookup)"
    status_column: bool = False

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["keys"] = [k if isinstance(k, KeyPair) else KeyPair(**k) for k in d.get("keys", [])]
        return d


def validate_options(o: LookupOptions) -> None:
    if not (o.lookup_file or "").strip():
        raise LookupConfigError("Choose the lookup file.")
    if not o.keys:
        raise LookupConfigError("Add at least one pair of key columns to match on.")
    for k in o.keys:
        if not k.main.strip() or not k.lookup.strip():
            raise LookupConfigError("Choose a column on both sides of every key pair.")
    if o.join_type not in JOIN_TYPES:
        raise LookupConfigError(f"The join type must be one of: {', '.join(JOIN_TYPES)}.")
    if o.duplicates not in DUPLICATES:
        raise LookupConfigError(f"Duplicates must be one of: {', '.join(DUPLICATES)}.")
    if not o.suffix.strip():
        raise LookupConfigError("Enter a suffix for lookup columns whose name already exists.")


def key_series(frame: pl.DataFrame, cols: list[str], o: LookupOptions) -> pl.Series:
    parts = []
    for c in cols:
        x = as_text(frame[c])
        if o.trim:
            x = x.str.strip_chars()
        if o.ignore_case:
            x = x.str.to_lowercase()
        parts.append(pl.select(pl.when(x.str.strip_chars() == "").then(None).otherwise(x)).to_series())
    if len(parts) == 1:
        return parts[0]
    return pl.select(pl.concat_str(parts, separator=SEP, ignore_nulls=False)).to_series()


def read_lookup(o: LookupOptions, ctx: JobContext, warnings: list[str]):
    src = t.check_source(o.lookup_file)
    names = t.sheet_names(src)
    sheet = t.pick_sheet(names, o.lookup_sheet)
    ctx.progress(45, f"Reading the lookup table ({sheet})…")
    try:
        return src, sheet, read_table(src, sheet, has_header=o.lookup_has_header, ctx=ctx, warnings=warnings)
    except FileReadError as exc:
        raise LookupConfigError(f"Lookup file: {exc}") from exc


def join_frames(main: pl.DataFrame, lookup: pl.DataFrame, o: LookupOptions, row_offset: int):
    """(result, stats, not-found detail, notes)."""
    mk = [t.find_column(main, k.main) for k in o.keys]
    lk = []
    for k in o.keys:
        try:
            lk.append(t.find_column(lookup, k.lookup))
        except t.TableOpConfigError as exc:
            raise LookupConfigError(f"Lookup table: {exc}") from exc
    notes: list[str] = []
    bring = [t.find_column(lookup, c) for c in o.bring] if o.bring else [c for c in lookup.columns if c not in lk]
    if o.join_type in ("left", "inner", "full") and not bring and not o.status_column:
        raise LookupConfigError("There are no lookup columns to bring in. Choose columns or tick the status column.")
    if o.join_type == "anti":
        bring = []
    # unique output names for brought columns
    taken = {c.lower() for c in main.columns} | ({STATUS.lower()} if o.status_column else set())
    out_names: dict[str, str] = {}
    for c in bring:
        name, n = c, 2
        if name.lower() in taken:
            name = f"{c}{o.suffix}"
        while name.lower() in taken:
            name = f"{c}{o.suffix} {n}"
            n += 1
        taken.add(name.lower())
        out_names[c] = name
    mkey = key_series(main, mk, o)
    lkey = key_series(lookup, lk, o)
    ldf = pl.DataFrame({"__k": lkey, "__lr": pl.Series(range(lookup.height), dtype=pl.Int64)})
    if bring:
        ldf = ldf.hstack(lookup.select(bring).rename(out_names))
    lk_nonnull = ldf.filter(pl.col("__k").is_not_null())
    dup_keys = lk_nonnull.group_by("__k").len().filter(pl.col("len") > 1)
    if dup_keys.height:
        if o.duplicates == "error":
            ex = ", ".join(repr(e.replace(SEP, " | ")) for e in dup_keys.head(3)["__k"].to_list())
            raise LookupConfigError(f"{dup_keys.height:,} key(s) occur more than once in the lookup table "
                                    f"(for example {ex}). Choose which record to use, or keep all matches.")
        if o.duplicates in ("first", "last"):
            notes.append(f"{dup_keys.height:,} key(s) occur more than once in the lookup table; the {o.duplicates} "
                         "record of each is used.")
            lk_nonnull = lk_nonnull.unique(subset=["__k"], keep=o.duplicates, maintain_order=True)
        else:
            notes.append(f"{dup_keys.height:,} key(s) occur more than once in the lookup table; every match gives a row.")
    left = main.with_columns(mkey.alias("__k"), pl.Series("__mr", range(main.height), dtype=pl.Int64))
    how = {"left": "left", "inner": "inner", "full": "left", "anti": "anti"}[o.join_type]
    joined = left.join(lk_nonnull.drop("__lr"), on="__k", how=how, maintain_order="left")
    matched_rows = left.join(lk_nonnull.select("__k").unique(), on="__k", how="semi")["__mr"]
    found = left["__mr"].is_in(matched_rows.implode())
    not_found_rows = left.filter(~found)
    if o.status_column and o.join_type != "anti":
        joined = joined.with_columns(
            pl.when(pl.col("__mr").is_in(matched_rows.implode())).then(pl.lit("Found")).otherwise(pl.lit("Not found")).alias(STATUS))
    added_full = 0
    if o.join_type == "full":
        main_keys = left.select("__k").drop_nulls().unique()
        extra = pl.concat([lk_nonnull.join(main_keys, on="__k", how="anti"), ldf.filter(pl.col("__k").is_null())])
        added_full = extra.height
        if added_full:
            add = pl.DataFrame({c: pl.Series(c, [None] * added_full, dtype=main[c].dtype) for c in main.columns})
            for mcol, lcol in zip(mk, lk):                 # show the key values of the lookup row
                picked = lookup[lcol].gather(extra["__lr"])
                add = add.with_columns(picked.cast(main[mcol].dtype, strict=False).alias(mcol))
            add = add.hstack(extra.drop(["__k", "__lr"]))
            if o.status_column:
                add = add.with_columns(pl.lit("Only in lookup table").alias(STATUS))
            joined = pl.concat([joined.drop(["__k", "__mr"]), add], how="vertical_relaxed")
    result = joined.drop([c for c in ("__k", "__mr") if c in joined.columns])
    matches = int(found.sum())
    stats = [{"item": "Rows in the main table", "value": f"{main.height:,}", "note": ""},
             {"item": "Rows found in the lookup table", "value": f"{matches:,}", "note": ""},
             {"item": "Rows not found", "value": f"{main.height - matches:,}",
              "note": "listed on the last tab" if main.height - matches else ""},
             {"item": "Rows in the lookup table", "value": f"{lookup.height:,}", "note": ""},
             {"item": "Rows in the result", "value": f"{result.height:,}",
              "note": f"{added_full:,} only from the lookup table" if added_full else ""}]
    if out_names:
        stats.append({"item": "Columns brought in", "value": f"{len(out_names)}",
                      "note": ", ".join(out_names.values())[:200]})
    detail = None
    if not_found_rows.height:
        rows = not_found_rows.head(MAX_LISTED)
        d = {"Row": [i + row_offset for i in rows["__mr"].to_list()]}
        for c in mk:
            d[c] = as_text(rows[c]).to_list()
        detail = pl.DataFrame(d)
        if main.height - matches and o.join_type != "anti":
            notes.append(f"{main.height - matches:,} main row(s) were not found in the lookup table.")
    return result, stats, detail, notes


def _build_factory(src: Path, o: LookupOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        lpath, lsheet, lookup = read_lookup(o, ctx, warnings)
        if lpath.resolve() == src.resolve() and lsheet == st.sheet:
            warnings.append("The lookup table is the same worksheet as the main table.")
        ctx.progress(60, "Matching…")
        result, stats, detail, notes = join_frames(st.frame, lookup, o, 2 if o.has_header else 1)
        ctx.check_cancelled()
        summary = (f"{st.frame.height:,} main row(s) • {int(stats[1]['value'].replace(',', '')):,} found • "
                   f"{stats[2]['value']} not found • {result.height:,} row(s) in the result")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True, stats,
                       warnings + notes, summary, detail)
    return build


def plan_lookup(source: str | Path, options: LookupOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = LookupOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    lpath = t.check_source(o.lookup_file)
    plan = t.make_plan("lookup", "joined", [src, lpath] if lpath != src else [src], o, _build_factory(src, o), ctx,
                       "Nothing to write.")
    return plan


def plan_job(ctx: JobContext, source: str | Path, options: LookupOptions) -> JobResult:
    return t.plan_result(plan_lookup(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_lookup(ctx: JobContext, source: str | Path, options: LookupOptions) -> JobResult:
    plan = plan_lookup(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
