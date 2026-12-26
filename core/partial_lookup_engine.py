"""Partial Key Lookup and Join (no Qt imports): find each main key INSIDE the text of a lookup column and join
the lookup rows that contain it, e.g. main key 1245 finds "Order Number 1245 by Ahmed".

This is a separate feature from core/lookup_engine.py (exact key = exact cell value); that module is untouched.

Matching rule ("whole key"): the key must appear in the lookup cell and must not touch a letter or digit on either
side. Spaces, punctuation, '#', '-', '_' and '/' count as boundaries.
  1245 matches  "Order Number 1245 by Ahmed", "#1245,", "ORD-1245", "1245"
  1245 never matches "12450", "91245", "A1245", "1245B"
A lookup cell that holds several keys ("Orders 1245 and 1246") is found by each of them.

Options
  main_key       column of the main table that holds the keys (numbers or text)
  search_column  column of the lookup table whose text is searched
  bring          lookup columns to add (empty = every lookup column, including the search column)
  join_type      left   keep every main row; unmatched rows get empty lookup cells
                 inner  keep only main rows that were found
                 anti   keep only main rows that were NOT found
  duplicates     when one key is found in several lookup rows: first | last | all (one result row per match) | error
  ignore_case, trim   on by default; 1245 and 1245.0 are the same key; empty keys never match
  min_key_length keys shorter than this are never searched (guards against keys like "1" matching everywhere)
  suffix         added to a brought column whose name already exists in the main table
  status_column  adds "Lookup status" (Found / Not found)
Main rows keep their order. The preview tab lists the main rows not found and the lookup rows that contain no main key.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import lookup_engine as le
from core import table_ops as t
from core.job import JobContext, JobResult
from core.textops_engine import as_text

JOIN_TYPES = ("left", "inner", "anti")
DUPLICATES = ("first", "last", "all", "error")
STATUS = "Lookup status"
MAX_LISTED = 5000
WORD = r"[\p{L}\p{N}]+"
_WORD_RE = re.compile(r"^[^\W_]+$", re.UNICODE)            # letters and digits only
_ALNUM_RE = re.compile(r"[^\W_]", re.UNICODE)
_TRAILING_ZERO = re.compile(r"^(-?\d+)\.0+$")


class PartialLookupConfigError(t.TableOpConfigError):
    pass


@dataclass
class PartialLookupOptions(t.CommonOptions):
    lookup_file: str = ""
    lookup_sheet: str | None = None
    lookup_has_header: bool = True
    main_key: str = ""
    search_column: str = ""
    bring: list[str] = field(default_factory=list)
    join_type: str = "left"
    duplicates: str = "first"
    ignore_case: bool = True
    trim: bool = True
    min_key_length: int = 1
    suffix: str = " (lookup)"
    status_column: bool = False


def validate_options(o: PartialLookupOptions) -> None:
    if not (o.lookup_file or "").strip():
        raise PartialLookupConfigError("Choose the lookup file.")
    if not o.main_key.strip():
        raise PartialLookupConfigError("Choose the main key column.")
    if not o.search_column.strip():
        raise PartialLookupConfigError("Choose the lookup column to search in.")
    if o.join_type not in JOIN_TYPES:
        raise PartialLookupConfigError(f"The join type must be one of: {', '.join(JOIN_TYPES)}.")
    if o.duplicates not in DUPLICATES:
        raise PartialLookupConfigError(f"Duplicates must be one of: {', '.join(DUPLICATES)}.")
    if int(o.min_key_length) < 1:
        raise PartialLookupConfigError("The minimum key length must be at least 1.")
    if not o.suffix.strip():
        raise PartialLookupConfigError("Enter a suffix for lookup columns whose name already exists.")


# ------------------------------------------------------------------ matching
def normalise(series: pl.Series, o: PartialLookupOptions, *, keys: bool) -> pl.Series:
    """Text form used for matching. Empty cells become null; for keys, 1245.0 becomes 1245."""
    x = as_text(series)
    if o.trim:
        x = x.str.strip_chars()
    if o.ignore_case:
        x = x.str.to_lowercase()
    if keys:
        x = x.str.replace(r"^(-?\d+)\.0+$", "${1}")
    return pl.select(pl.when(x.str.strip_chars() == "").then(None).otherwise(x)).to_series()


def whole_key_positions(text: str, key: str) -> bool:
    """True when `key` occurs in `text` without a letter or digit directly before or after it."""
    start = 0
    n = len(key)
    while True:
        i = text.find(key, start)
        if i < 0:
            return False
        before = text[i - 1] if i else ""
        after = text[i + n] if i + n < len(text) else ""
        if not (before and _ALNUM_RE.match(before)) and not (after and _ALNUM_RE.match(after)):
            return True
        start = i + 1


def find_matches(keys: list[str], texts: pl.Series, ctx: JobContext | None = None) -> pl.DataFrame:
    """Every (key, lookup row) pair where the key occurs as a whole key in the text. Columns __k, __lr."""
    ctx = ctx or JobContext()
    simple = [k for k in keys if _WORD_RE.match(k)]
    complex_keys = [k for k in keys if not _WORD_RE.match(k)]
    parts: list[pl.DataFrame] = []
    if simple:
        words = pl.DataFrame({"__lr": pl.Series(range(texts.len()), dtype=pl.Int64),
                              "__k": texts.str.extract_all(WORD)}).explode("__k").drop_nulls("__k")
        parts.append(words.join(pl.DataFrame({"__k": simple}), on="__k", how="inner").unique())
    if complex_keys:                       # keys containing spaces or punctuation: literal search + boundary check
        valid = texts.is_not_null()
        for n, key in enumerate(complex_keys):
            if n % 50 == 0:
                ctx.check_cancelled()
            hits = texts.str.contains(key, literal=True).fill_null(False) & valid
            idx = [i for i in hits.arg_true().to_list() if whole_key_positions(texts[i], key)]
            if idx:
                parts.append(pl.DataFrame({"__lr": pl.Series(idx, dtype=pl.Int64), "__k": [key] * len(idx)}))
    if not parts:
        return pl.DataFrame(schema={"__lr": pl.Int64, "__k": pl.String})
    return pl.concat([p.select("__lr", "__k") for p in parts]).unique().sort(["__lr", "__k"])


def join_frames(main: pl.DataFrame, lookup: pl.DataFrame, o: PartialLookupOptions, row_offset: int,
                lookup_offset: int | None = None, ctx: JobContext | None = None):
    """(result, stats, detail, notes)."""
    ctx = ctx or JobContext()
    lookup_offset = row_offset if lookup_offset is None else lookup_offset
    mk = t.find_column(main, o.main_key)
    try:
        sc = t.find_column(lookup, o.search_column)
    except t.TableOpConfigError as exc:
        raise PartialLookupConfigError(f"Lookup table: {exc}") from exc
    notes: list[str] = []
    bring = [t.find_column(lookup, c) for c in o.bring] if o.bring else list(lookup.columns)
    if o.join_type in ("left", "inner") and not bring and not o.status_column:
        raise PartialLookupConfigError("There are no lookup columns to bring in. Choose columns or tick the status "
                                       "column.")
    if o.join_type == "anti":
        bring = []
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

    mkey = normalise(main[mk], o, keys=True)
    texts = normalise(lookup[sc], o, keys=False)
    min_len = int(o.min_key_length)
    distinct = mkey.drop_nulls().unique().to_list()
    searched = [k for k in distinct if len(k) >= min_len]
    short = len(distinct) - len(searched)
    if short:
        notes.append(f"{short:,} key(s) shorter than {min_len} character(s) were not searched.")
    ctx.progress(65, f"Searching {len(searched):,} key(s) in {lookup.height:,} lookup row(s)…")
    pairs = find_matches(searched, texts, ctx)

    ldf = pl.DataFrame({"__lr": pl.Series(range(lookup.height), dtype=pl.Int64)})
    if bring:
        ldf = ldf.hstack(lookup.select(bring).rename(out_names))
    per_key = pairs.group_by("__k").len().filter(pl.col("len") > 1)
    if per_key.height:
        if o.duplicates == "error":
            ex = ", ".join(repr(k) for k in per_key.sort("__k").head(3)["__k"].to_list())
            raise PartialLookupConfigError(
                f"{per_key.height:,} key(s) were found in more than one lookup row (for example {ex}). Choose which "
                "row to use, or keep all matches.")
        if o.duplicates in ("first", "last"):
            notes.append(f"{per_key.height:,} key(s) were found in more than one lookup row; the {o.duplicates} "
                         "row of each is used.")
            pairs = pairs.sort("__lr").unique(subset=["__k"], keep=o.duplicates, maintain_order=True)
        else:
            notes.append(f"{per_key.height:,} key(s) were found in more than one lookup row; every match gives a "
                         "result row.")
    matched_lookup_rows = pairs["__lr"].unique()
    matched = pairs.join(ldf, on="__lr", how="left").sort("__lr", maintain_order=True)

    left = main.with_columns(mkey.alias("__k"), pl.Series("__mr", range(main.height), dtype=pl.Int64))
    how = {"left": "left", "inner": "inner", "anti": "anti"}[o.join_type]
    joined = left.join(matched.drop("__lr"), on="__k", how=how, maintain_order="left")
    found_keys = matched.select("__k").unique()
    found = left["__mr"].is_in(left.join(found_keys, on="__k", how="semi")["__mr"].implode())
    if o.status_column and o.join_type != "anti":
        joined = joined.with_columns(pl.when(pl.col("__mr").is_in(left.filter(found)["__mr"].implode()))
                                     .then(pl.lit("Found")).otherwise(pl.lit("Not found")).alias(STATUS))
    result = joined.drop([c for c in ("__k", "__mr") if c in joined.columns])

    found_rows = int(found.sum())
    not_found = main.height - found_rows
    lookup_nonempty = int(texts.is_not_null().sum())
    lookup_unmatched = lookup_nonempty - matched_lookup_rows.len()
    stats = [{"item": "Rows in the main table", "value": f"{main.height:,}", "note": ""},
             {"item": "Main rows found in the lookup text", "value": f"{found_rows:,}", "note": ""},
             {"item": "Main rows not found", "value": f"{not_found:,}",
              "note": "listed on the last tab" if not_found else ""},
             {"item": "Keys found in more than one lookup row", "value": f"{per_key.height:,}",
              "note": {"first": "first row used", "last": "last row used", "all": "all rows kept",
                       "error": ""}[o.duplicates] if per_key.height else ""},
             {"item": "Rows in the lookup table", "value": f"{lookup.height:,}", "note": ""},
             {"item": "Lookup rows that contain no main key", "value": f"{lookup_unmatched:,}",
              "note": "listed on the last tab" if lookup_unmatched else ""},
             {"item": "Rows in the result", "value": f"{result.height:,}", "note": ""}]
    if out_names:
        stats.append({"item": "Columns brought in", "value": f"{len(out_names)}",
                      "note": ", ".join(out_names.values())[:200]})
    if not_found and o.join_type != "anti":
        notes.append(f"{not_found:,} main row(s) were not found in the lookup text.")

    listed: list[pl.DataFrame] = []
    nf = left.filter(~found).head(MAX_LISTED)
    if nf.height:
        listed.append(pl.DataFrame({"List": ["Main row not found"] * nf.height,
                                    "Row": [i + row_offset for i in nf["__mr"].to_list()],
                                    "Value": as_text(nf[mk]).to_list()}))
    if lookup_unmatched:
        unmatched_idx = (texts.is_not_null() & ~pl.Series(range(lookup.height)).is_in(matched_lookup_rows.implode()))
        rows = unmatched_idx.arg_true().head(MAX_LISTED).to_list()
        listed.append(pl.DataFrame({"List": ["Lookup row with no main key"] * len(rows),
                                    "Row": [i + lookup_offset for i in rows],
                                    "Value": [str(lookup[sc][i])[:200] for i in rows]}))
    detail = pl.concat(listed) if listed else None
    return result, stats, detail, notes


# ------------------------------------------------------------------ plan / run (same shape as the other engines)
def _build_factory(src: Path, o: PartialLookupOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        lpath, lsheet, lookup = le.read_lookup(o, ctx, warnings)    # same lookup-file reader as Lookup and Join
        if lpath.resolve() == src.resolve() and lsheet == st.sheet:
            warnings.append("The lookup table is the same worksheet as the main table.")
        ctx.progress(60, "Matching…")
        offset = 2 if o.has_header else 1
        result, stats, detail, notes = join_frames(st.frame, lookup, o, offset,
                                                   2 if o.lookup_has_header else 1, ctx)
        ctx.check_cancelled()
        vals = {r["item"]: r["value"] for r in stats}
        summary = (f"{st.frame.height:,} main row(s) • {vals['Main rows found in the lookup text']} found • "
                   f"{vals['Main rows not found']} not found • {result.height:,} row(s) in the result")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, True, stats,
                       warnings + notes, summary, detail)
    return build


def plan_partial_lookup(source: str | Path, options: PartialLookupOptions,
                        ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = PartialLookupOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    lpath = t.check_source(o.lookup_file)
    return t.make_plan("partial_lookup", "partial_joined", [src, lpath] if lpath != src else [src], o,
                       _build_factory(src, o), ctx, "Nothing to write.")


def plan_job(ctx: JobContext, source: str | Path, options: PartialLookupOptions) -> JobResult:
    return t.plan_result(plan_partial_lookup(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_partial_lookup(ctx: JobContext, source: str | Path, options: PartialLookupOptions) -> JobResult:
    plan = plan_partial_lookup(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
