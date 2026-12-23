"""Remove Duplicates (no Qt imports).

Rows are duplicates when their KEY columns hold the same values. Keys can be one column, several columns or all
columns. Comparison options: ignore case (default), trim surrounding spaces (default), collapse repeated inner
spaces, and "leave rows whose key is completely blank alone".

Which row survives: first, last, or none ("keep only rows that have no duplicate at all").

Modes
  remove  writes the cleaned rows, and (optionally) the removed rows to a separate file or a second worksheet.
          The removed rows get extra columns: Source Row, Group (first row) and Kept Row, so every removal can be
          traced back to the original file.
  mark    writes ALL rows once, with a "Duplicate Status" column (Unique / Kept (has duplicates) / Duplicate).

Plan-then-execute: `plan_duplicates()` reads the sheet and reports exact counts, the biggest duplicate groups and a
sample of both results without writing anything. `execute_duplicates()` writes everything into a hidden staging
folder first and moves the files into place when all are complete (cancel/error leave nothing behind; replaced
files are restored). The source file is never overwritten.

Notes: row numbers refer to the worksheet as it appears in Excel (header = row 1). Numbers are compared by their
text form, so 1 and 1.0 inside one column are the same value but "01" and "1" in a text column are different.
"""
from __future__ import annotations

import shutil
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core.excel_reader import FileReadError, file_kind, list_sheets, read_table, validate_source
from core.excel_writer import write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

KEEP = ("first", "last", "none")
MODES = ("remove", "mark")
FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
CLEAN_SHEET, DUP_SHEET = "Cleaned", "Duplicates"
SAMPLE_ROWS = 1000
TOP_GROUPS = 200
_SEP, _NULL = "\x1f", "\x00"


class DuplicatesConfigError(ValueError):
    """The options do not work with this data. The message is written for end users."""


class DuplicatesError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class DuplicatesOptions:
    key_columns: list[str] | None = None       # None / empty = all columns
    keep: str = "first"                        # first | last | none
    case_sensitive: bool = False
    trim: bool = True
    collapse_spaces: bool = False
    skip_blank_keys: bool = False
    mode: str = "remove"                       # remove | mark
    write_duplicates: bool = True              # remove mode: also write the removed rows
    layout: str = "files"                      # files | sheets (cleaned + duplicates in one workbook)
    sheet: str | None = None
    has_header: bool = True
    output_format: str = "xlsx"
    output_dir: str = ""
    output_name: str = ""                      # blank: <source>_cleaned (remove) / <source>_marked (mark)
    overwrite: str = "rename"
    encoding: str = "utf-8-sig"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "DuplicatesOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def validate_options(o: DuplicatesOptions) -> None:
    if o.keep not in KEEP:
        raise DuplicatesConfigError("Choose which row to keep: the first, the last, or none of a duplicate group.")
    if o.mode not in MODES:
        raise DuplicatesConfigError("Choose 'remove duplicates' or 'mark duplicates'.")
    if o.layout not in ("files", "sheets"):
        raise DuplicatesConfigError("Unknown output layout.")
    fmt = o.output_format.lower().lstrip(".")
    if fmt not in FORMATS:
        raise DuplicatesConfigError("Choose an output format: XLSX, CSV, TSV or TXT.")
    if o.layout == "sheets" and fmt != "xlsx" and o.mode == "remove" and o.write_duplicates:
        raise DuplicatesConfigError("Putting both results on worksheets of one file needs the XLSX format.")
    if o.overwrite not in POLICIES:
        raise DuplicatesConfigError("The overwrite option must be rename, overwrite or error.")
    if not str(o.output_dir).strip():
        raise DuplicatesConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- analysis
@dataclass
class _Analysis:
    keep_mask: pl.Series          # True = row stays in the cleaned output
    count: pl.Series              # rows sharing this row's key
    first_ix: pl.Series
    last_ix: pl.Series
    groups: int                   # number of keys with more than one row


def _key_expr(columns: list[str], o: DuplicatesOptions) -> tuple[pl.Expr, pl.Expr]:
    parts, blanks = [], []
    for c in columns:
        e = pl.col(c).cast(pl.String)
        if o.trim:
            e = e.str.strip_chars()
        if o.collapse_spaces:
            e = e.str.replace_all(r"\s+", " ")
        if not o.case_sensitive:
            e = e.str.to_lowercase()
        e = pl.when(e.str.strip_chars() == "").then(None).otherwise(e)
        parts.append(e.fill_null(_NULL))
        blanks.append(e.is_null())
    key = pl.concat_str(parts, separator=_SEP) if len(parts) > 1 else parts[0]
    return key.alias("__key"), pl.all_horizontal(blanks).alias("__blank")


def analyse(frame: pl.DataFrame, columns: list[str], o: DuplicatesOptions) -> _Analysis:
    key, blank = _key_expr(columns, o)
    base = frame.select(pl.int_range(pl.len(), dtype=pl.Int64).alias("__ix"), key, blank)
    work = base.with_columns(
        pl.int_range(pl.len(), dtype=pl.Int64).over("__key").alias("__occ"),
        pl.len().over("__key").alias("__cnt"),
        pl.col("__ix").min().over("__key").alias("__first"),
        pl.col("__ix").max().over("__key").alias("__last"))
    if o.skip_blank_keys:
        work = work.with_columns(
            pl.when(pl.col("__blank")).then(0).otherwise(pl.col("__occ")).alias("__occ"),
            pl.when(pl.col("__blank")).then(1).otherwise(pl.col("__cnt")).alias("__cnt"),
            pl.when(pl.col("__blank")).then(pl.col("__ix")).otherwise(pl.col("__first")).alias("__first"),
            pl.when(pl.col("__blank")).then(pl.col("__ix")).otherwise(pl.col("__last")).alias("__last"))
    if o.keep == "first":
        keep = pl.col("__occ") == 0
    elif o.keep == "last":
        keep = pl.col("__occ") == pl.col("__cnt") - 1
    else:
        keep = pl.col("__cnt") == 1
    res = work.select(keep.alias("k"), "__cnt", "__first", "__last", ((pl.col("__cnt") > 1) & (pl.col("__occ") == 0))
                      .alias("g"))
    return _Analysis(res["k"], res["__cnt"], res["__first"], res["__last"], int(res["g"].sum()))


def _unique_name(wanted: str, existing: list[str]) -> str:
    used, cand, k = {e.lower() for e in existing}, wanted, 2
    while cand.lower() in used:
        cand, k = f"{wanted} ({k})", k + 1
    return cand


def build_outputs(frame: pl.DataFrame, a: _Analysis, o: DuplicatesOptions) -> dict[str, pl.DataFrame]:
    """{'cleaned': ..., 'duplicates': ...} for remove mode, {'marked': ...} for mark mode."""
    keep = a.keep_mask
    if o.mode == "mark":
        status = pl.when(pl.col("__cnt") == 1).then(pl.lit("Unique")).when(pl.col("__k")).then(
            pl.lit("Kept (has duplicates)")).otherwise(pl.lit("Duplicate"))
        name = _unique_name("Duplicate Status", frame.columns)
        tmp = frame.with_columns(a.count.alias("__cnt"), keep.alias("__k"))
        return {"marked": tmp.with_columns(status.alias(name)).drop("__cnt", "__k")}
    dups = frame.filter(~keep)
    info = pl.DataFrame({"ix": pl.int_range(0, frame.height, eager=True), "first": a.first_ix, "last": a.last_ix})
    info = info.filter(~keep)
    kept_row = (info["first"] if o.keep == "first" else info["last"]) if o.keep != "none" else pl.Series(
        [None] * info.height, dtype=pl.Int64)
    n1, n2, n3 = (_unique_name(n, frame.columns) for n in ("Source Row", "Group (first row)", "Kept Row"))
    ofs = 2 if o.has_header else 1
    dups = dups.with_columns((info["ix"] + ofs).alias(n1), (info["first"] + ofs).alias(n2),
                             (kept_row + ofs).alias(n3))
    return {"cleaned": frame.filter(keep), "duplicates": dups}


# --------------------------------------------------------------------------- plan types
@dataclass
class PlannedOutput:
    kind: str            # cleaned | duplicates | marked
    name: str            # file name, or worksheet name for layout="sheets"
    path: Path
    rows: int


@dataclass
class DuplicatesPlan:
    source: Path
    options: DuplicatesOptions
    sheet: str
    total_rows: int
    key_columns: list[str]
    kept_rows: int
    removed_rows: int
    duplicate_groups: int
    outputs: list[PlannedOutput]
    groups_table: pl.DataFrame          # biggest groups: key values + Rows
    sample_cleaned: pl.DataFrame
    sample_duplicates: pl.DataFrame
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    source_size: int = 0
    source_mtime: float = 0.0
    _frame: pl.DataFrame | None = field(default=None, repr=False)
    _analysis: _Analysis | None = field(default=None, repr=False)

    @property
    def can_run(self) -> bool:
        if self.conflict:
            return False
        return self.duplicate_groups > 0 or (self.options.keep == "none" and self.removed_rows > 0)

    def release(self) -> None:
        self._frame = None
        self._analysis = None

    def summary(self) -> str:
        if self.options.mode == "mark":
            return (f"{self.duplicate_groups:,} duplicate group(s) • {self.removed_rows:,} row(s) would be marked "
                    f"'Duplicate' • {self.total_rows:,} rows in total")
        return (f"{self.removed_rows:,} duplicate row(s) in {self.duplicate_groups:,} group(s) • "
                f"{self.kept_rows:,} of {self.total_rows:,} rows remain")

    def to_rows(self) -> list[dict]:
        label = {"cleaned": "Cleaned rows", "duplicates": "Removed duplicates", "marked": "All rows, marked"}
        return [{"output": label[o.kind], "file": o.name, "rows": f"{o.rows:,}"} for o in self.outputs]

    def group_rows(self) -> list[dict]:
        out = []
        for row in self.groups_table.iter_rows(named=True):
            vals = [("" if row[c] is None else str(row[c])) for c in self.key_columns]
            out.append({"key": " | ".join(v if v.strip() else "(blank)" for v in vals), "rows": f"{row['Rows']:,}"})
        return out


@dataclass
class OutputFile:
    path: str
    rows: int
    kind: str


@dataclass
class DuplicatesResult:
    files: list[OutputFile]
    removed: int
    kept: int
    warnings: list[str]


# --------------------------------------------------------------------------- planning
def _load(src: Path, o: DuplicatesOptions, ctx: JobContext, warnings: list[str]) -> tuple[str, pl.DataFrame]:
    try:
        names = [s.name for s in list_sheets(src)]
    except FileReadError as exc:
        raise DuplicatesConfigError(str(exc)) from exc
    sheet = names[0]
    if o.sheet:
        hit = next((n for n in names if n.lower() == o.sheet.lower()), None)
        if hit is None:
            raise DuplicatesConfigError(f"Worksheet '{o.sheet}' was not found. Available worksheets: {', '.join(names)}")
        sheet = hit
    ctx.progress(5, f"Reading {src.name}…")
    try:
        frame = read_table(src, sheet, has_header=o.has_header, ctx=ctx, warnings=warnings)
    except FileReadError as exc:
        raise DuplicatesConfigError(str(exc)) from exc
    if frame.height == 0:
        raise DuplicatesConfigError("The worksheet has no data rows.")
    return sheet, frame


def _resolve_keys(frame: pl.DataFrame, wanted: list[str] | None) -> list[str]:
    if not wanted:
        return list(frame.columns)
    lowered = {c.lower(): c for c in frame.columns}
    out: list[str] = []
    for w in wanted:
        hit = w if w in frame.columns else lowered.get(str(w).lower())
        if hit is None:
            raise DuplicatesConfigError(f"Column '{w}' was not found. Available columns: {', '.join(frame.columns)}")
        if hit not in out:
            out.append(hit)
    return out


def plan_duplicates(source: str | Path, options: DuplicatesOptions, ctx: JobContext | None = None) -> DuplicatesPlan:
    ctx = ctx or JobContext()
    try:
        src = validate_source(source)
    except FileReadError as exc:
        raise DuplicatesConfigError(str(exc)) from exc
    if file_kind(src) == "zip":
        raise DuplicatesConfigError("Extract the ZIP first: this works on one workbook or text file at a time.")
    o = DuplicatesOptions.from_dict(options.to_dict())
    o.output_format = o.output_format.lower().lstrip(".")
    validate_options(o)
    warnings: list[str] = []
    sheet, frame = _load(src, o, ctx, warnings)
    keys = _resolve_keys(frame, o.key_columns)
    ctx.progress(55, "Looking for duplicates…")
    a = analyse(frame, keys, o)
    ctx.check_cancelled()
    total = frame.height
    kept = int(a.keep_mask.sum())
    removed = total - kept
    parts = build_outputs(frame, a, o)

    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise DuplicatesConfigError(f"The output location is a file, not a folder: {out_dir}")
    base = sanitize_filename(o.output_name.strip() or f"{src.stem}_{'marked' if o.mode == 'mark' else 'cleaned'}")
    want = ["marked"] if o.mode == "mark" else (["cleaned", "duplicates"] if o.write_duplicates else ["cleaned"])
    counts = {"cleaned": kept, "duplicates": removed, "marked": total}
    outputs, conflict = [], False
    if o.layout == "sheets" and len(want) > 1:
        target = out_dir / f"{base}.xlsx"
        conflict = o.overwrite == "error" and target.exists()
        final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
        outputs = [PlannedOutput(k, CLEAN_SHEET if k == "cleaned" else DUP_SHEET, final, counts[k]) for k in want]
    else:
        for k in want:
            stem = base if len(want) == 1 else (base if k == "cleaned" else f"{base}_duplicates")
            target = out_dir / f"{stem}.{o.output_format}"
            conflict = conflict or (o.overwrite == "error" and target.exists())
            final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
            outputs.append(PlannedOutput(k, final.name, final, counts[k]))
    if conflict:
        warnings.append("An output file already exists and the overwrite option is 'stop'.")
    groups = int(a.groups)
    if removed == 0:
        warnings.append("No duplicates were found with these settings. Nothing needs to be written.")
    if o.keep == "none" and removed:
        warnings.append("'Keep none' removes every row that has a duplicate, including the first occurrence.")
    if len(keys) == len(frame.columns) and not o.key_columns:
        warnings.append("All columns are used as the key: only completely identical rows count as duplicates.")
    if o.output_format == "xlsx":
        warnings.append("Output files are new workbooks: formatting, formulas (their values are kept) and macros "
                        "are not copied.")
    grp = _groups_table(frame, a, keys)
    st = src.stat()
    plan = DuplicatesPlan(src, o, sheet, total, keys, kept, removed, groups, outputs, grp,
                          parts.get("cleaned", parts.get("marked")).head(SAMPLE_ROWS),
                          parts.get("duplicates", frame.head(0)).head(SAMPLE_ROWS), warnings, conflict,
                          st.st_size, st.st_mtime)
    plan._frame, plan._analysis = frame, a
    return plan


def _groups_table(frame: pl.DataFrame, a: _Analysis, keys: list[str]) -> pl.DataFrame:
    first = pl.DataFrame({"ix": pl.int_range(0, frame.height, eager=True), "cnt": a.count, "first": a.first_ix})
    firsts = first.filter((pl.col("cnt") > 1) & (pl.col("ix") == pl.col("first")))
    if firsts.height == 0:
        return pl.DataFrame({**{k: [] for k in keys}, "Rows": []}, schema={**{k: pl.String for k in keys},
                                                                             "Rows": pl.Int64})
    top = firsts.sort(["cnt", "ix"], descending=[True, False]).head(TOP_GROUPS)
    sel = frame.select(keys).select(pl.all().gather(top["ix"]))          # same order as `top`
    return sel.with_columns(pl.Series("Rows", top["cnt"].to_list(), dtype=pl.Int64))


def plan_job(ctx: JobContext, source: str | Path, options: DuplicatesOptions) -> JobResult:
    plan = plan_duplicates(source, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.total_rows, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def _move(src: Path, dst: Path) -> None:
    import os
    os.replace(src, dst)


def execute_duplicates(ctx: JobContext, plan: DuplicatesPlan) -> JobResult:
    o, src = plan.options, plan.source
    if plan.conflict:
        raise FileExistsError("An output file already exists.")
    if not plan.can_run:
        raise DuplicatesError("There are no duplicates to remove with these settings.")
    frame, analysis = plan._frame, plan._analysis
    if frame is None:                                          # released: read again if nothing changed
        st = src.stat()
        if st.st_size != plan.source_size or st.st_mtime != plan.source_mtime:
            raise DuplicatesError("The source file changed after the plan was made. Create the plan again.")
        _, frame = _load(src, o, ctx, [])
        analysis = analyse(frame, plan.key_columns, o)
        if frame.height != plan.total_rows or int(analysis.keep_mask.sum()) != plan.kept_rows:
            raise DuplicatesError("The source data no longer matches the plan. Create the plan again.")
    parts = build_outputs(frame, analysis, o)
    folder = plan.outputs[0].path.parent
    new_dirs = [d for d in [folder, *folder.parents] if not d.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / f".ew_dups_{uuid.uuid4().hex[:8]}"
    staging.mkdir()
    warnings = list(plan.warnings)
    staged: list[tuple[Path, Path, int, str]] = []
    committed: list[tuple[Path, Path | None]] = []
    results: list[OutputFile] = []
    try:
        if len(plan.outputs) > 1 and plan.outputs[0].path == plan.outputs[1].path:        # two worksheets
            tmp = staging / plan.outputs[0].path.name
            res = write_workbook({out.name: parts[out.kind] for out in plan.outputs}, tmp, policy="overwrite", ctx=ctx)
            warnings += res.warnings
            staged.append((tmp, plan.outputs[0].path, sum(out.rows for out in plan.outputs), "both"))
        else:
            for i, out in enumerate(plan.outputs):
                ctx.check_cancelled()
                ctx.progress(10 + 80 * i / len(plan.outputs), f"Writing {out.name}…")
                if out.rows == 0:
                    warnings.append(f"{out.name} has no rows and was not written.")
                    continue
                tmp = staging / out.name
                res = write_table(parts[out.kind], tmp, fmt=o.output_format, policy="overwrite",
                                  encoding=o.encoding, ctx=ctx)
                warnings += [f"{out.name}: {w}" for w in res.warnings]
                staged.append((tmp, out.path, out.rows, out.kind))
        ctx.progress(92, "Moving files into place…")
        for k, (tmp, final, rows, kind) in enumerate(staged):
            final = resolve_output_path(final, "overwrite" if o.overwrite == "overwrite" else "rename", [src])
            backup = None
            if final.exists():
                backup = staging / f"backup_{k}"
                _move(final, backup)
            try:
                _move(tmp, final)
            except BaseException:
                if backup is not None:
                    _move(backup, final)
                raise
            committed.append((final, backup))
            results.append(OutputFile(str(final), rows, kind))
    except BaseException:
        for final, backup in reversed(committed):
            try:
                final.unlink(missing_ok=True)
                if backup is not None and backup.exists():
                    _move(backup, final)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)
        for d in new_dirs:
            try:
                d.rmdir()
            except OSError:
                break
        raise
    shutil.rmtree(staging, ignore_errors=True)
    ctx.progress(100, "Done")
    names = ", ".join(Path(r.path).name for r in results)
    return JobResult(records=plan.removed_rows, output_files=[r.path for r in results],
                     summary=f"{plan.removed_rows:,} duplicate row(s) found → {names}",
                     data=DuplicatesResult(results, plan.removed_rows, plan.kept_rows, warnings))


def run_duplicates(ctx: JobContext, source: str | Path, options: DuplicatesOptions) -> JobResult:
    plan = plan_duplicates(source, options, ctx)
    try:
        return execute_duplicates(ctx, plan)
    finally:
        plan.release()
