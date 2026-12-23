"""Append Data (no Qt imports): add the rows of other files to a BASE worksheet and write a NEW file.

  base            the file and worksheet (`sheet`, first by default) that keeps its rows and its place at the top
  append_files    files whose rows are added below, in the order given. `append_sheets` chooses what is read:
                  first (default) = first worksheet of each file, all = every worksheet, names = worksheets named in
                  `append_sheet_names` (a file without such a worksheet is a bad file)
  match           name (default): columns are matched by header, ignoring case and extra spaces
                  position: the Nth column of an appended sheet goes into the Nth base column
  extra_columns   what to do with appended columns that the base does not have: drop (default, reported),
                  add (new columns on the right, blank for the base rows) or stop (error)
  skip_duplicates leave out appended rows that are identical (all columns, as text) to a row that is already in the
                  base or in an earlier appended sheet
  source_column   optional extra column holding the file / worksheet each row came from
  skip_bad_files  skip an unreadable file with a warning instead of stopping
Columns that hold different types in different files are unified (numbers stay numbers, otherwise text, and the
plan says so). The plan writes nothing; the source files are never modified.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult
from core.merge_engine import _norm, _unify

TableOpConfigError = t.TableOpConfigError
SHEET_MODES = ("first", "all", "names")
MATCH_MODES = ("name", "position")
EXTRA_MODES = ("drop", "add", "stop")


class AppendConfigError(t.TableOpConfigError):
    pass


@dataclass
class AppendOptions(t.CommonOptions):
    append_files: list[str] = field(default_factory=list)
    append_sheets: str = "first"
    append_sheet_names: list[str] = field(default_factory=list)
    match: str = "name"
    extra_columns: str = "drop"
    skip_duplicates: bool = False
    source_column: str = ""
    skip_bad_files: bool = False


def validate_options(o: AppendOptions) -> None:
    if not o.append_files:
        raise AppendConfigError("Add at least one file to append.")
    if o.append_sheets not in SHEET_MODES:
        raise AppendConfigError("Worksheets to append must be first, all or names.")
    if o.append_sheets == "names" and not [n for n in o.append_sheet_names if str(n).strip()]:
        raise AppendConfigError("Enter the worksheet name(s) to append.")
    if o.match not in MATCH_MODES:
        raise AppendConfigError("Column matching must be name or position.")
    if o.extra_columns not in EXTRA_MODES:
        raise AppendConfigError("Extra columns must be drop, add or stop.")


@dataclass
class _Block:
    label: str
    frame: pl.DataFrame


def _read_blocks(ctx: JobContext, o: AppendOptions, warnings: list[str], stats: list[dict]) -> list[_Block]:
    blocks: list[_Block] = []
    total = len(o.append_files)
    for i, path in enumerate(o.append_files):
        ctx.check_cancelled()
        lo = 40 + 25 * i / total
        name = Path(path).name
        try:
            src = t.check_source(path)
            names = t.sheet_names(src)
            if o.append_sheets == "first":
                wanted = names[:1]
            elif o.append_sheets == "all":
                wanted = names
            else:
                wanted = [t.pick_sheet(names, n) for n in o.append_sheet_names if str(n).strip()]
            for s in wanted:
                st = t.open_source(src, o, ctx, warnings, sheet=s, keep_others=False, lo=lo, hi=lo)
                blocks.append(_Block(name if len(names) == 1 else f"{name} / {s}", st.frame))
        except t.TableOpConfigError as exc:
            if not o.skip_bad_files:
                raise AppendConfigError(f"{name}: {exc}") from exc
            warnings.append(f"{name} was skipped: {exc}")
            stats.append({"source": name, "rows": "", "appended": "0", "skipped": "", "note": f"Skipped: {exc}"})
    if not blocks:
        raise AppendConfigError("None of the files could be read, so there is nothing to append.")
    return blocks


def _map_block(base_cols: list[str], block: pl.DataFrame, o: AppendOptions) -> tuple[dict[str, str], list[str]]:
    """base column → block column, and the block columns the base does not have."""
    mapping: dict[str, str] = {}
    if o.match == "position":
        for b, c in zip(base_cols, block.columns):
            mapping[b] = c
        return mapping, block.columns[len(base_cols):]
    by_name: dict[str, str] = {}
    for c in block.columns:
        by_name.setdefault(_norm(c), c)
    used = set()
    for b in base_cols:
        hit = by_name.get(_norm(b))
        if hit is not None:
            mapping[b] = hit
            used.add(hit)
    return mapping, [c for c in block.columns if c not in used]


def _keys(frame: pl.DataFrame) -> list[str]:
    if frame.width == 0:
        return [""] * frame.height
    parts = [pl.col(c).cast(pl.String).fill_null("") for c in frame.columns]
    return frame.select(pl.concat_str(parts, separator="\x1f").alias("k"))["k"].to_list()


def combine(base: pl.DataFrame, base_label: str, blocks: list[_Block], o: AppendOptions
            ) -> tuple[pl.DataFrame, list[dict], list[str]]:
    notes: list[str] = []
    stats: list[dict] = []
    out_cols = list(base.columns)
    mappings, extras_per_block = [], []
    extra_names: list[str] = []
    for b in blocks:
        mapping, extras = _map_block(base.columns, b.frame, o)
        mappings.append(mapping)
        extras_per_block.append(extras)
        if extras and o.extra_columns == "stop":
            raise AppendConfigError(f"{b.label} has columns that the base does not have: {', '.join(extras)}. "
                                    "Choose to drop or add them, or fix the file.")
        if o.extra_columns == "add":
            for c in extras:
                if not any(_norm(c) == _norm(x) for x in out_cols + extra_names):
                    extra_names.append(c)
    out_cols += extra_names
    pieces: list[pl.DataFrame] = [base.with_columns([pl.lit(None, dtype=pl.String).alias(c) for c in extra_names])]
    labels = [[base_label] * base.height]
    for b, mapping, extras in zip(blocks, mappings, extras_per_block):
        cols = []
        for c in out_cols:
            src = mapping.get(c)
            if src is None and c in extra_names:
                src = next((x for x in extras if _norm(x) == _norm(c)), None)
            cols.append(pl.col(src).alias(c) if src is not None else pl.lit(None, dtype=pl.String).alias(c))
        pieces.append(b.frame.select(cols))
        labels.append([b.label] * b.frame.height)
        matched = len(mapping)
        note = []
        if matched < len(base.columns):
            miss = [c for c in base.columns if c not in mapping]
            note.append(f"{len(miss)} base column(s) not found, left blank: {', '.join(miss[:5])}"
                        + ("…" if len(miss) > 5 else ""))
        if extras:
            note.append(f"extra column(s) {'added' if o.extra_columns == 'add' else 'dropped'}: "
                        f"{', '.join(extras[:5])}" + ("…" if len(extras) > 5 else ""))
        if note:
            notes.append(f"{b.label}: " + "; ".join(note) + ".")
        stats.append({"source": b.label, "rows": f"{b.frame.height:,}", "appended": "", "skipped": "",
                      "note": "; ".join(note)})
    # unify types column by column
    mixed: list[str] = []
    for c in out_cols:
        dtypes = [p.schema[c] for p in pieces]
        target, to_text = _unify(dtypes)
        if to_text:
            mixed.append(c)
        pieces = [p.with_columns(pl.col(c).cast(target, strict=False)) if p.schema[c] != target else p
                  for p in pieces]
    if mixed:
        notes.append("Columns with mixed types were combined as text: " + ", ".join(mixed) + ".")
    # skip duplicates and build the result
    keep_frames = [pieces[0]]
    keep_labels = list(labels[0])
    seen = set(_keys(pieces[0])) if o.skip_duplicates else set()
    for stat, piece, lab in zip(stats, pieces[1:], labels[1:]):
        mask = [True] * piece.height
        if o.skip_duplicates:
            ks = _keys(piece)
            mask = [k not in seen for k in ks]
            seen.update(k for k, m in zip(ks, mask) if m)
        kept = piece.filter(pl.Series(mask, dtype=pl.Boolean)) if not all(mask) else piece
        keep_frames.append(kept)
        keep_labels += [l for l, m in zip(lab, mask) if m]
        stat["appended"] = f"{kept.height:,}"
        stat["skipped"] = f"{piece.height - kept.height:,}" if o.skip_duplicates else ""
    result = pl.concat(keep_frames, how="vertical")
    if o.source_column.strip():
        name = o.source_column.strip()
        while name in result.columns:
            name += "_"
        result = result.with_columns(pl.Series(name, keep_labels, dtype=pl.String))
    return result, stats, notes


def _build_factory(base_path: Path, o: AppendOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(base_path, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets, lo=5, hi=35)
        bad_stats: list[dict] = []
        blocks = _read_blocks(ctx, o, warnings, bad_stats)
        ctx.progress(70, "Appending rows…")
        result, stats, notes = combine(st.frame, base_path.name, blocks, o)
        ctx.check_cancelled()
        appended = result.height - st.frame.height
        stats = [{"source": f"{base_path.name} (base)", "rows": f"{st.frame.height:,}", "appended": "", "skipped": "",
                  "note": ""}] + stats + bad_stats
        summary = (f"{st.frame.height:,} base row(s) + {appended:,} appended = {result.height:,} row(s) from "
                   f"{len(blocks)} sheet(s)")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width,
                       appended > 0, stats, warnings + notes, summary)
    return build


def plan_append(base: str | Path, options: AppendOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    base_path = t.check_source(base)
    o = AppendOptions.from_dict(options.to_dict())
    validate_options(o)
    t.validate_common(o)
    sources = [base_path] + [Path(p) for p in o.append_files if Path(p).exists()]
    return t.make_plan("append", "appended", sources, o, _build_factory(base_path, o), ctx,
                       "No rows would be appended (the files are empty or every row was skipped as a duplicate).")


def plan_job(ctx: JobContext, base: str | Path, options: AppendOptions) -> JobResult:
    return t.plan_result(plan_append(base, options, ctx), ctx)


execute_job = t.execute_plan


def run_append(ctx: JobContext, base: str | Path, options: AppendOptions) -> JobResult:
    plan = plan_append(base, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
