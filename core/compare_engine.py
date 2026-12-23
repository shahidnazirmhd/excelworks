"""Compare Excel (no Qt imports): find added, deleted and modified records between an OLD and a NEW worksheet.

Records are matched by KEY columns (one or several; matched by name ignoring case and extra spaces). Two records
have the same key when their normalised key values are equal (spaces trimmed, case ignored when asked, 1 and 1.0 equal).

  added      key only in the NEW file             deleted    key only in the OLD file
  modified   key in both, at least one compared cell differs (every changed cell is listed: key, column, old, new)
  unchanged  key in both, nothing differs

Options
  columns            columns to compare (default: every column both files have, except the keys)
  trim / ignore_case / blank_equals_empty   cell normalisation before comparing (all on/off as chosen)
  tolerance          numbers that differ by no more than this count as equal (both columns numeric)
  duplicate_keys     error (default) | first | last: what to do when a key occurs more than once in a file
  include_unchanged  also write the unchanged records
Columns that exist in only one file are not compared and are listed in the Summary.

The plan computes everything and writes nothing. The report is a NEW workbook: Summary, Added, Deleted, Modified
(one row per changed cell), Modified Rows (one row per modified record) and optionally Unchanged. The source files
are never modified. Honest limit: both worksheets are held in memory; formatting and formulas are not compared
(cell values are).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.excel_writer import WriteError, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

TableOpConfigError = t.TableOpConfigError
DUP_MODES = ("error", "first", "last")
PREVIEW_ROWS = 200


class CompareConfigError(t.TableOpConfigError):
    pass


class CompareError(t.TableOpError):
    pass


@dataclass
class CompareOptions:
    keys: list[str] = field(default_factory=list)
    columns: list[str] | None = None
    old_sheet: str | None = None
    new_sheet: str | None = None
    has_header: bool = True
    trim: bool = True
    ignore_case: bool = False
    blank_equals_empty: bool = True
    tolerance: float = 0.0
    duplicate_keys: str = "error"
    include_unchanged: bool = False
    output_dir: str = ""
    output_name: str = ""
    overwrite: str = "rename"
    output_format: str = "xlsx"          # kept for the shared reader; the report is always XLSX
    keep_other_sheets: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CompareOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def validate_options(o: CompareOptions) -> None:
    if not [k for k in o.keys if str(k).strip()]:
        raise CompareConfigError("Choose at least one key column to match records by.")
    if o.duplicate_keys not in DUP_MODES:
        raise CompareConfigError("Duplicate keys must be error, first or last.")
    if o.tolerance < 0:
        raise CompareConfigError("The number tolerance cannot be negative.")
    if o.overwrite not in t.POLICIES:
        raise CompareConfigError("The overwrite option must be rename, overwrite or error.")
    if not (o.output_dir or "").strip():
        raise CompareConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- normalisation
def _text_expr(name: str, dtype: pl.DataType, o: CompareOptions) -> pl.Expr:
    e = pl.col(name)
    if dtype.is_float():
        e = pl.when(e == e.floor()).then(e.cast(pl.Int64, strict=False).cast(pl.String)).otherwise(e.cast(pl.String))
    elif dtype != pl.String:
        e = e.cast(pl.String)
    if o.trim:
        e = e.str.strip_chars()
    if o.ignore_case:
        e = e.str.to_lowercase()
    return e


def _cell_text(name: str, dtype: pl.DataType, o: CompareOptions) -> pl.Expr:
    e = _text_expr(name, dtype, o)
    if o.blank_equals_empty:
        e = pl.when(e.str.strip_chars() == "").then(None).otherwise(e)
    return e


def _key_expr(keys: list[str], schema, o: CompareOptions) -> pl.Expr:
    parts = [_text_expr(k, schema[k], o).fill_null("") for k in keys]
    return pl.concat_str(parts, separator="\x1f").alias("__key")


def _str(name: str, dtype: pl.DataType) -> pl.Expr:
    return pl.col(name).cast(pl.String).fill_null("")


def _dedupe(frame: pl.DataFrame, side: str, o: CompareOptions, warnings: list[str], keys: list[str]) -> pl.DataFrame:
    dup = frame.filter(frame["__key"].is_duplicated())
    if dup.height == 0:
        return frame
    groups = dup.group_by("__key", maintain_order=True).agg(pl.len().alias("n"), *[pl.col(k).first() for k in keys])
    if o.duplicate_keys == "error":
        shown = "; ".join(" / ".join(str(r[k]) for k in keys) + f" ({r['n']}×)" for r in groups.head(5).to_dicts())
        raise CompareConfigError(
            f"The {side} file has {groups.height:,} key value(s) that occur more than once, e.g. {shown}. "
            "Choose other key columns, or allow duplicates (keep the first or last).")
    warnings.append(f"The {side} file has {groups.height:,} duplicated key value(s); the {o.duplicate_keys} record of "
                    f"each was used and {dup.height - groups.height:,} other record(s) were ignored.")
    return frame.unique(subset="__key", keep=o.duplicate_keys, maintain_order=True)


# --------------------------------------------------------------------------- comparison
@dataclass
class CompareData:
    tables: dict[str, pl.DataFrame]
    counts: dict[str, int]
    notes: list[str]


def compare_frames(old: pl.DataFrame, new: pl.DataFrame, o: CompareOptions, old_name: str = "old",
                   new_name: str = "new") -> CompareData:
    notes: list[str] = []
    low_old = {c.strip().lower(): c for c in old.columns}
    low_new = {c.strip().lower(): c for c in new.columns}
    keys_old, keys_new = [], []
    for k in o.keys:
        a, b = low_old.get(str(k).strip().lower()), low_new.get(str(k).strip().lower())
        if a is None or b is None:
            side = "old" if a is None else "new"
            raise CompareConfigError(f"Key column '{k}' was not found in the {side} file. "
                                     f"Its columns are: {', '.join((old if a is None else new).columns)}")
        keys_old.append(a)
        keys_new.append(b)
    if len({c.lower() for c in keys_new}) != len(keys_new):
        raise CompareConfigError("A key column is listed twice.")
    # compared columns: pairs (old name, new name, display name)
    key_set = {k.strip().lower() for k in o.keys}
    common = [(low_old[n], low_new[n], low_new[n]) for n in low_new if n in low_old and n not in key_set]
    if o.columns is not None:
        wanted = []
        for c in o.columns:
            n = str(c).strip().lower()
            if n in key_set:
                continue
            if n not in low_old or n not in low_new:
                raise CompareConfigError(f"Column '{c}' is not in both files, so it cannot be compared.")
            wanted.append((low_old[n], low_new[n], low_new[n]))
        common = wanted
    only_old = [c for n, c in low_old.items() if n not in low_new]
    only_new = [c for n, c in low_new.items() if n not in low_old]
    if only_old:
        notes.append("Columns only in the OLD file (not compared): " + ", ".join(only_old))
    if only_new:
        notes.append("Columns only in the NEW file (not compared): " + ", ".join(only_new))

    o_work = old.with_columns(_key_expr(keys_old, old.schema, o))
    n_work = new.with_columns(_key_expr(keys_new, new.schema, o))
    o_work = _dedupe(o_work, "old", o, notes, keys_old)
    n_work = _dedupe(n_work, "new", o, notes, keys_new)

    added = n_work.join(o_work.select("__key"), on="__key", how="anti", maintain_order="left")
    deleted = o_work.join(n_work.select("__key"), on="__key", how="anti", maintain_order="left")

    # joined view of the common records: key display values, old cell i, new cell i
    new_side = n_work.select(
        "__key", *[_str(k, new.schema[k]).alias(f"k{j}") for j, k in enumerate(keys_new)],
        *[pl.col(nc).alias(f"n{i}") for i, (_, nc, _) in enumerate(common)])
    old_side = o_work.select("__key", *[pl.col(oc).alias(f"o{i}") for i, (oc, _, _) in enumerate(common)])
    both = new_side.join(old_side, on="__key", how="inner", maintain_order="left")

    diffs: list[pl.Expr] = []
    for i, (oc, nc, _) in enumerate(common):
        od, nd = old.schema[oc], new.schema[nc]
        if od.is_numeric() and nd.is_numeric():
            a, b = pl.col(f"o{i}").cast(pl.Float64), pl.col(f"n{i}").cast(pl.Float64)
            same = a.eq_missing(b) | ((a - b).abs() <= o.tolerance).fill_null(False)
        else:
            ta = _cell_text(f"o{i}", od, o)
            tb = _cell_text(f"n{i}", nd, o)
            same = ta.eq_missing(tb)
        diffs.append((~same).alias(f"d{i}"))
    both = both.with_columns(diffs) if diffs else both

    key_cols = [f"k{j}" for j in range(len(keys_new))]
    key_names = keys_new
    if diffs:
        flags = [f"d{i}" for i in range(len(common))]
        both = both.with_columns(pl.sum_horizontal([pl.col(f).cast(pl.Int64) for f in flags]).alias("__n"))
    else:
        both = both.with_columns(pl.lit(0, dtype=pl.Int64).alias("__n"))
    modified = both.filter(pl.col("__n") > 0).with_row_index("__pos")
    unchanged_keys = both.filter(pl.col("__n") == 0).select("__key")

    # one row per changed cell
    pieces = []
    for i, (oc, nc, disp) in enumerate(common):
        sub = modified.filter(pl.col(f"d{i}"))
        if sub.height:
            pieces.append(sub.select(
                "__pos", *[pl.col(kc).alias(kn) for kc, kn in zip(key_cols, key_names)], pl.lit(disp).alias("Column"),
                _str(f"o{i}", old.schema[oc]).alias("Old Value"), _str(f"n{i}", new.schema[nc]).alias("New Value")))
    changes_schema = {"__pos": pl.UInt32, **{kn: pl.String for kn in key_names}, "Column": pl.String, "Old Value": pl.String,
                      "New Value": pl.String}
    changes = pl.concat(pieces) if pieces else pl.DataFrame(schema=changes_schema)
    # modified rows: key columns, number of changed cells, names of changed columns
    names_expr = pl.concat_list([pl.when(pl.col(f"d{i}")).then(pl.lit(common[i][2])) for i in range(len(common))]) \
        if common else pl.lit([], dtype=pl.List(pl.String))
    mod_rows = modified.select(
        *[pl.col(kc).alias(kn) for kc, kn in zip(key_cols, key_names)],
        pl.col("__n").alias("Changed Cells"),
        names_expr.list.drop_nulls().list.join(", ").alias("Changed Columns")) if modified.height else \
        pl.DataFrame(schema={**{kn: pl.String for kn in key_names}, "Changed Cells": pl.Int64,
                             "Changed Columns": pl.String})
    changes = changes.sort("__pos", maintain_order=True).drop("__pos")      # one record's changes together
    unchanged = n_work.join(unchanged_keys, on="__key", how="semi", maintain_order="left")

    drop = lambda df: df.drop("__key")   # noqa: E731
    counts = {"old_rows": o_work.height, "new_rows": n_work.height, "added": added.height,
              "deleted": deleted.height, "modified": modified.height, "cells": changes.height,
              "unchanged": unchanged.height, "compared_columns": len(common)}
    tables = {"Added": drop(added), "Deleted": drop(deleted), "Modified": changes, "Modified Rows": mod_rows}
    if o.include_unchanged:
        tables["Unchanged"] = drop(unchanged)
    return CompareData(tables, counts, notes)


def _summary_frame(old_path: Path, new_path: Path, os_: str, ns: str, o: CompareOptions, c: dict[str, int],
                   notes: list[str]) -> pl.DataFrame:
    rows = [("Old file", f"{old_path.name} [{os_}]"), ("New file", f"{new_path.name} [{ns}]"),
            ("Key columns", ", ".join(o.keys)), ("Compared columns", str(c["compared_columns"])),
            ("Old records", f"{c['old_rows']:,}"), ("New records", f"{c['new_rows']:,}"),
            ("Added records", f"{c['added']:,}"), ("Deleted records", f"{c['deleted']:,}"),
            ("Modified records", f"{c['modified']:,}"), ("Modified cells", f"{c['cells']:,}"),
            ("Unchanged records", f"{c['unchanged']:,}"),
            ("Trim spaces", "yes" if o.trim else "no"), ("Ignore case", "yes" if o.ignore_case else "no"),
            ("Blank equals empty", "yes" if o.blank_equals_empty else "no"),
            ("Number tolerance", str(o.tolerance))]
    rows += [("Note", n) for n in notes]
    return pl.DataFrame({"Item": [r[0] for r in rows], "Value": [r[1] for r in rows]})


# --------------------------------------------------------------------------- plan / execute
@dataclass
class ComparePlan:
    old_path: Path
    new_path: Path
    options: CompareOptions
    old_sheet: str
    new_sheet: str
    counts: dict[str, int]
    output_path: Path
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    previews: dict[str, pl.DataFrame] = field(default_factory=dict)
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)
    _data: CompareData | None = field(default=None, repr=False)
    _summary: pl.DataFrame | None = field(default=None, repr=False)

    @property
    def sources(self) -> list[Path]:
        return [self.old_path, self.new_path]

    @property
    def can_run(self) -> bool:
        return not self.conflict

    @property
    def identical(self) -> bool:
        c = self.counts
        return c["added"] == c["deleted"] == c["modified"] == 0

    def summary(self) -> str:
        c = self.counts
        return (f"{c['added']:,} added • {c['deleted']:,} deleted • {c['modified']:,} modified record(s) "
                f"({c['cells']:,} cell(s)) • {c['unchanged']:,} unchanged")

    def stat_rows(self) -> list[dict]:
        c = self.counts
        return [{"category": "Old records", "count": f"{c['old_rows']:,}", "note": self.old_path.name},
                {"category": "New records", "count": f"{c['new_rows']:,}", "note": self.new_path.name},
                {"category": "Added", "count": f"{c['added']:,}", "note": "in the new file only"},
                {"category": "Deleted", "count": f"{c['deleted']:,}", "note": "in the old file only"},
                {"category": "Modified records", "count": f"{c['modified']:,}", "note": f"{c['cells']:,} changed cell(s)"},
                {"category": "Unchanged", "count": f"{c['unchanged']:,}", "note": ""}]

    def release(self) -> None:
        self._data = None
        self._summary = None


@dataclass
class CompareResult:
    path: str
    counts: dict[str, int]
    warnings: list[str]


def _read_both(ctx: JobContext, old_path: Path, new_path: Path, o: CompareOptions, warnings: list[str]):
    a = t.open_source(old_path, o, ctx, warnings, sheet=o.old_sheet, keep_others=False, lo=5, hi=25)
    b = t.open_source(new_path, o, ctx, warnings, sheet=o.new_sheet, keep_others=False, lo=30, hi=50)
    return a, b


def _compute(ctx: JobContext, old_path: Path, new_path: Path, o: CompareOptions):
    warnings: list[str] = []
    a, b = _read_both(ctx, old_path, new_path, o, warnings)
    ctx.progress(60, "Comparing…")
    data = compare_frames(a.frame, b.frame, o, old_path.name, new_path.name)
    ctx.check_cancelled()
    return a, b, data, warnings


def plan_compare(old: str | Path, new: str | Path, options: CompareOptions,
                 ctx: JobContext | None = None) -> ComparePlan:
    ctx = ctx or JobContext()
    old_path, new_path = t.check_source(old), t.check_source(new)
    o = CompareOptions.from_dict(options.to_dict())
    validate_options(o)
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise CompareConfigError(f"The output location is a file, not a folder: {out_dir}")
    a, b, data, warnings = _compute(ctx, old_path, new_path, o)
    base = sanitize_filename(o.output_name.strip() or f"compare_{old_path.stem}_vs_{new_path.stem}")
    target = out_dir / f"{base}.xlsx"
    conflict = o.overwrite == "error" and target.exists()
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite,
                                [old_path, new_path])
    warnings += data.notes
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop'.")
    plan = ComparePlan(old_path, new_path, o, a.sheet, b.sheet, data.counts, final, warnings, conflict,
                       {k: v.head(PREVIEW_ROWS) for k, v in data.tables.items()},
                       t._fingerprint([old_path, new_path]))
    if plan.identical:
        plan.warnings.append("No differences were found: the report will show that the records are identical.")
    plan._summary = _summary_frame(old_path, new_path, a.sheet, b.sheet, o, data.counts, data.notes)
    plan._data = data
    return plan


def plan_job(ctx: JobContext, old: str | Path, new: str | Path, options: CompareOptions) -> JobResult:
    plan = plan_compare(old, new, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.counts["new_rows"], summary=plan.summary(), data=plan)


def execute_compare(ctx: JobContext, plan: ComparePlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise FileExistsError(f"{plan.output_path.name} already exists.")
    data, summary = plan._data, plan._summary
    if data is None:
        for p, (size, mtime) in plan.fingerprints.items():
            st = Path(p).stat()
            if (st.st_size, st.st_mtime) != (size, mtime):
                raise CompareError("A source file changed after the plan was made. Create the plan again.")
        a, b, data, _ = _compute(ctx, plan.old_path, plan.new_path, o)
        if data.counts != plan.counts:
            raise CompareError("The source data no longer matches the plan. Create the plan again.")
        summary = _summary_frame(plan.old_path, plan.new_path, a.sheet, b.sheet, o, data.counts, data.notes)
    ctx.check_cancelled()
    ctx.progress(90, "Writing the report…")
    sheets = {"Summary": summary, **data.tables}
    try:
        res = write_workbook(sheets, plan.output_path, policy="overwrite" if o.overwrite == "overwrite" else "rename",
                             protected=plan.sources, header=True, ctx=ctx)
    except WriteError as exc:
        raise CompareError(str(exc)) from exc
    ctx.progress(100, "Done")
    return JobResult(records=plan.counts["cells"] + plan.counts["added"] + plan.counts["deleted"],
                     output_files=[str(res.path)], summary=f"{plan.summary()} → {Path(res.path).name}",
                     data=CompareResult(str(res.path), dict(plan.counts), list(plan.warnings) + list(res.warnings)))


execute_job = execute_compare


def run_compare(ctx: JobContext, old: str | Path, new: str | Path, options: CompareOptions) -> JobResult:
    plan = plan_compare(old, new, options, ctx)
    try:
        return execute_compare(ctx, plan)
    finally:
        plan.release()
