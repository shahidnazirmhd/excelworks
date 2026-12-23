"""Merge many files / worksheets into ONE table (no Qt imports).

Workflow: `plan_merge()` reads every selected sheet and returns a `MergePlan` – which sheets were found, how
their columns line up, the resulting columns and the exact row count – WITHOUT writing anything.
`execute_merge()` then writes the output file (atomic: the target only appears when it is complete).

Column matching
  name      same name (ignoring case, extra spaces) = same column; `column_map` renames before matching
            ("Cust" -> "Customer"), so differently named columns can be joined on purpose.
  position  the Nth column of every sheet is the Nth output column (names come from the first sheet).
Columns that are not in every sheet
  union     keep all columns, blanks where a sheet has no such column (default)
  common    keep only the columns present in every sheet
  first     keep exactly the columns of the first sheet
Types: if a column has different types in different sheets (e.g. numbers and text) it is written as text and
the plan says so; whole numbers mixed with decimals become decimals. Leading zeros are never lost because the
reader keeps such columns as text.

Honest limits
* All selected data is held in memory (compact Polars columns) while merging. Very large merges need RAM.
* The output is a new workbook: source formatting, formulas (values are kept), charts and macros are not copied.
* An unreadable file (corrupt, password-protected, locked) is skipped and reported; use on_error="stop" to
  abort instead.
"""
from __future__ import annotations

import shutil
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from app.config import temp_dir
from core.excel_reader import TEXT_KINDS, FileReadError, file_kind, list_sheets, open_sources, read_table, validate_source
from core.excel_writer import WriteError, write_table
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

FORMATS = ("xlsx", "csv", "tsv", "txt")
SHEET_MODES = ("first", "all", "names")
MATCH_MODES = ("name", "position")
COLUMN_MODES = ("union", "common", "first")
POLICIES = ("rename", "overwrite", "error")


class MergeConfigError(ValueError):
    """The options or the sources do not allow this merge. The message is written for end users."""


class MergeError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class SourceSpec:
    path: str
    sheets: list[str] | None = None        # exact sheet names for this file (overrides the global sheet mode)


@dataclass
class MergeOptions:
    output_dir: str = ""
    output_name: str = "merged"
    output_format: str = "xlsx"
    sheet_mode: str = "first"              # first | all | names
    sheet_names: list[str] = field(default_factory=list)      # for sheet_mode="names" (case-insensitive)
    include_hidden: bool = False
    match: str = "name"                    # name | position
    column_mode: str = "union"             # union | common | first
    column_map: dict[str, str] = field(default_factory=dict)  # source column name -> output column name
    has_header: bool = True
    add_source_file: bool = True
    source_file_column: str = "Source File"
    add_source_sheet: bool = False
    source_sheet_column: str = "Source Sheet"
    source_columns_first: bool = False
    on_error: str = "skip"                 # skip | stop
    overwrite: str = "rename"
    sheet_title: str = "Merged"
    encoding: str = "utf-8-sig"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "MergeOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def _norm(name) -> str:
    return " ".join(str(name).split()).casefold()


def validate_options(o: MergeOptions) -> None:
    if o.sheet_mode not in SHEET_MODES:
        raise MergeConfigError("Unknown worksheet selection.")
    if o.match not in MATCH_MODES:
        raise MergeConfigError("Unknown column matching mode.")
    if o.column_mode not in COLUMN_MODES:
        raise MergeConfigError("Unknown option for columns that are not in every sheet.")
    if o.output_format.lower().lstrip(".") not in FORMATS:
        raise MergeConfigError("Choose an output format: XLSX, CSV, TSV or TXT.")
    if o.overwrite not in POLICIES or o.on_error not in ("skip", "stop"):
        raise MergeConfigError("Invalid overwrite or error-handling option.")
    if not str(o.output_dir).strip():
        raise MergeConfigError("Choose an output folder.")
    if not sanitize_filename(o.output_name, fallback="").strip():
        raise MergeConfigError("Enter a name for the merged file.")
    if o.sheet_mode == "names" and not [n for n in o.sheet_names if str(n).strip()]:
        raise MergeConfigError("Enter at least one worksheet name to look for.")
    if o.add_source_file and not o.source_file_column.strip():
        raise MergeConfigError("The source file column needs a name.")
    if o.add_source_sheet and not o.source_sheet_column.strip():
        raise MergeConfigError("The source sheet column needs a name.")


# --------------------------------------------------------------------------- plan types
@dataclass
class Block:
    """One sheet that takes part in the merge."""
    file: str            # display name of the file
    sheet: str
    frame: pl.DataFrame | None


@dataclass
class PlannedSource:
    file: str
    sheet: str
    rows: int
    columns: int
    status: str          # "Included" | "Skipped"
    note: str = ""


@dataclass
class PlannedColumn:
    name: str
    present_in: int
    total: int
    dtype: str
    note: str = ""
    sources: list[str] = field(default_factory=list)   # original names that feed this column


@dataclass
class MergePlan:
    specs: list[SourceSpec]
    options: MergeOptions
    sources: list[PlannedSource]
    columns: list[PlannedColumn]
    total_rows: int
    output_path: Path
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False        # overwrite="error" and the output file exists
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)
    _blocks: list[Block] | None = field(default=None, repr=False)

    @property
    def included(self) -> list[PlannedSource]:
        return [s for s in self.sources if s.status == "Included"]

    @property
    def skipped(self) -> list[PlannedSource]:
        return [s for s in self.sources if s.status != "Included"]

    def release(self) -> None:
        self._blocks = None

    def summary(self) -> str:
        return (f"{len(self.included)} sheet(s) • {self.total_rows:,} rows • {len(self.columns)} columns • "
                f"{self.options.output_format.upper()} → {self.output_path}")

    def source_rows(self) -> list[dict]:
        return [{"file": s.file, "sheet": s.sheet, "rows": f"{s.rows:,}" if s.status == "Included" else "",
                 "columns": s.columns if s.status == "Included" else "", "status": s.status, "note": s.note}
                for s in self.sources]

    def column_rows(self) -> list[dict]:
        return [{"#": i, "name": c.name, "found": f"{c.present_in} of {c.total}", "type": c.dtype, "note": c.note}
                for i, c in enumerate(self.columns, start=1)]


@dataclass
class MergeResult:
    path: str
    rows: int
    sheets_merged: int
    warnings: list[str]


# --------------------------------------------------------------------------- reading
def _fingerprint(paths: list[str]) -> dict[str, tuple[int, float]]:
    out = {}
    for p in paths:
        try:
            st = Path(p).stat()
            out[p] = (st.st_size, st.st_mtime)
        except OSError:
            pass
    return out


def _pick_sheets(path: Path, spec: SourceSpec, o: MergeOptions) -> tuple[list[str], list[str]]:
    """(sheets to read, notes about missing ones)."""
    if file_kind(path) in TEXT_KINDS:
        return [list_sheets(path)[0].name], []
    infos = list_sheets(path)
    names = [i.name for i in infos]
    notes: list[str] = []
    if spec.sheets:
        lowered = {n.lower(): n for n in names}
        out = []
        for want in spec.sheets:
            hit = lowered.get(str(want).lower())
            if hit:
                out.append(hit)
            else:
                notes.append(f"worksheet '{want}' not found")
        return out, notes
    if o.sheet_mode == "first":
        visible = [i.name for i in infos if i.visible or o.include_hidden]
        return visible[:1] or names[:1], notes
    chosen = [i.name for i in infos if i.visible or o.include_hidden]
    if o.sheet_mode == "names":
        wanted = {str(n).strip().lower() for n in o.sheet_names if str(n).strip()}
        chosen = [n for n in chosen if n.lower() in wanted]
        if not chosen:
            notes.append("no worksheet with a requested name")
    return chosen, notes


def _load(specs: list[SourceSpec], o: MergeOptions, ctx: JobContext, warnings: list[str],
          keep_frames: bool = True) -> tuple[list[Block], list[PlannedSource]]:
    blocks: list[Block] = []
    report: list[PlannedSource] = []
    work = temp_dir() / f"merge_{uuid.uuid4().hex[:8]}"
    try:
        for si, spec in enumerate(specs):
            ctx.check_cancelled()
            ctx.progress(2 + 88 * si / max(len(specs), 1), f"Reading {Path(spec.path).name}…")
            try:
                files = open_sources(spec.path, work / str(si))
            except FileReadError as exc:
                _fail(report, o, Path(spec.path).name, str(exc))
                continue
            for sf in files:
                try:
                    sheets, notes = _pick_sheets(sf.path, spec, o)
                except FileReadError as exc:
                    _fail(report, o, sf.display_name, str(exc))
                    continue
                for n in notes:
                    report.append(PlannedSource(sf.display_name, "", 0, 0, "Skipped", n))
                for sheet in sheets:
                    ctx.check_cancelled()
                    local: list[str] = []
                    try:
                        frame = read_table(sf.path, sheet, has_header=o.has_header, ctx=ctx, warnings=local)
                    except FileReadError as exc:
                        _fail(report, o, sf.display_name, str(exc), sheet)
                        continue
                    warnings += [f"{sf.display_name}: {w}" for w in local]
                    if frame.height == 0 or frame.width == 0:
                        report.append(PlannedSource(sf.display_name, sheet, 0, frame.width, "Skipped", "no data rows"))
                        continue
                    blocks.append(Block(sf.display_name, sheet, frame if keep_frames else None))
                    report.append(PlannedSource(sf.display_name, sheet, frame.height, frame.width, "Included"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return blocks, report


def _fail(report: list[PlannedSource], o: MergeOptions, file: str, message: str, sheet: str = "") -> None:
    if o.on_error == "stop":
        raise MergeError(message)
    report.append(PlannedSource(file, sheet, 0, 0, "Skipped", message))


# --------------------------------------------------------------------------- column layout
@dataclass
class _Layout:
    names: list[str]                       # output column names, in order
    maps: list[dict[int, str]]             # per block: output column index -> source column name
    dropped: list[tuple[int, str]]         # (block index, source column) left out by column_mode
    origin: list[list[str]]                # per output column: distinct source names that feed it


def _unique(names: list[str]) -> list[str]:
    out, seen = [], set()
    for n in names:
        base, k, cand = n, 2, n
        while cand.lower() in seen:
            cand, k = f"{base}_{k}", k + 1
        seen.add(cand.lower())
        out.append(cand)
    return out


def _build_layout(blocks: list[Block], o: MergeOptions) -> _Layout:
    cmap = {_norm(k): v for k, v in o.column_map.items() if str(v).strip()}
    keys: list[str] = []
    display: dict[str, str] = {}
    per_block: list[dict[str, str]] = []
    for b in blocks:
        m: dict[str, str] = {}
        for i, col in enumerate(b.frame.columns):
            target = cmap.get(_norm(col), col)
            if o.match == "position":
                key = f"#{i}"
                display.setdefault(key, target)
            else:
                key, n = _norm(target), 2
                while key in m:
                    key, n = f"{_norm(target)}#{n}", n + 1
                display.setdefault(key, target if n == 2 else f"{target}_{n - 1}")
            m[key] = col
            if key not in keys:
                keys.append(key)
        per_block.append(m)
    if o.column_mode == "common":
        keep = [k for k in keys if all(k in m for m in per_block)]
    elif o.column_mode == "first":
        keep = [k for k in keys if k in per_block[0]]
    else:
        keep = keys
    if not keep:
        raise MergeConfigError("The sheets have no column in common. Use 'all columns', switch to matching by "
                               "position, or map column names that mean the same thing.")
    names = _unique([display[k] for k in keep])
    maps = [{i: m[k] for i, k in enumerate(keep) if k in m} for m in per_block]
    origin = [list(dict.fromkeys(m[k] for m in per_block if k in m)) for k in keep]
    keepset = set(keep)
    dropped = [(bi, col) for bi, m in enumerate(per_block) for k, col in m.items() if k not in keepset]
    return _Layout(names, maps, dropped, origin)


def _unify(dtypes: list[pl.DataType]) -> tuple[pl.DataType, bool]:
    ds = [d for d in dtypes if d != pl.Null]
    if not ds:
        return pl.String, False
    if len(set(ds)) == 1:
        return ds[0], False
    if all(d.is_numeric() for d in ds):
        return (pl.Float64 if any(d.is_float() for d in ds) else pl.Int64), False
    if all(d.base_type() in (pl.Date, pl.Datetime) for d in ds):
        if len(set(d.base_type() for d in ds)) == 1:       # e.g. different time units
            return pl.Datetime("us"), False
        return pl.Datetime("us"), False
    return pl.String, True


def _source_names(o: MergeOptions, names: list[str], warnings: list[str]) -> tuple[str | None, str | None]:
    taken = {n.lower() for n in names}
    out = []
    for enabled, wanted in ((o.add_source_file, o.source_file_column), (o.add_source_sheet, o.source_sheet_column)):
        if not enabled:
            out.append(None)
            continue
        name, k = wanted.strip(), 2
        while name.lower() in taken:
            name, k = f"{wanted.strip()} ({k})", k + 1
        if name != wanted.strip():
            warnings.append(f"A data column is already called '{wanted.strip()}'; the added column is named '{name}'.")
        taken.add(name.lower())
        out.append(name)
    return out[0], out[1]


# --------------------------------------------------------------------------- planning
def plan_merge(sources: list[str | SourceSpec], options: MergeOptions, ctx: JobContext | None = None) -> MergePlan:
    """Read the sources and describe the merge. Writes nothing."""
    ctx = ctx or JobContext()
    o = MergeOptions.from_dict(options.to_dict())
    o.output_format = o.output_format.lower().lstrip(".")
    validate_options(o)
    specs: list[SourceSpec] = []
    seen: set[str] = set()
    warnings: list[str] = []
    for s in sources:
        spec = s if isinstance(s, SourceSpec) else SourceSpec(str(s))
        key = str(Path(spec.path).resolve()).lower()
        if key in seen:
            warnings.append(f"{Path(spec.path).name} was listed twice and is merged only once.")
            continue
        seen.add(key)
        specs.append(spec)
    if not specs:
        raise MergeConfigError("Add at least one file to merge.")

    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise MergeConfigError(f"The output location is a file, not a folder: {out_dir}")
    stem = sanitize_filename(o.output_name)
    target = out_dir / f"{stem}.{o.output_format}"
    protected = [s.path for s in specs]
    conflict = o.overwrite == "error" and target.exists()
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop': the merge will not start "
                        "until you change the option or the name.")
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, protected)

    blocks, report = _load(specs, o, ctx, warnings)
    if not blocks:
        reasons = "; ".join(f"{s.file}: {s.note}" for s in report[:3]) or "no sheets were selected"
        raise MergeConfigError(f"There is no data to merge ({reasons}).")
    lay = _build_layout(blocks, o)

    dtypes: list[pl.DataType] = []
    columns: list[PlannedColumn] = []
    total = len(blocks)
    for ci, name in enumerate(lay.names):
        types = [b.frame.schema[lay.maps[bi][ci]] for bi, b in enumerate(blocks) if ci in lay.maps[bi]]
        dtype, mixed = _unify(types)
        dtypes.append(dtype)
        present = len(types)
        notes = []
        if mixed:
            notes.append("mixed types: written as text")
        if present < total:
            notes.append("missing in some sheets: left blank" if o.column_mode == "union" else "")
        if len(lay.origin[ci]) > 1:
            notes.append("from: " + ", ".join(lay.origin[ci]))
        columns.append(PlannedColumn(name, present, total, _type_label(dtype), "; ".join(n for n in notes if n),
                                     lay.origin[ci]))
        if mixed:
            warnings.append(f"Column '{name}' mixes types across sheets and will be written as text.")
    if lay.dropped:
        by_col = sorted({c for _, c in lay.dropped})
        shown = ", ".join(by_col[:8]) + (" …" if len(by_col) > 8 else "")
        warnings.append(f"{len(by_col)} column(s) are not part of the result because of the column setting: {shown}")
    sf, ss = _source_names(o, lay.names, warnings)
    extra = [PlannedColumn(n, total, total, "text", "added by ExcelWorks") for n in (sf, ss) if n]
    columns = extra + columns if o.source_columns_first else columns + extra
    skipped = [s for s in report if s.status != "Included"]
    if skipped:
        warnings.append(f"{len(skipped)} file(s)/sheet(s) were skipped (see the list).")
    if o.output_format == "xlsx":
        warnings.append("The merged file is a new workbook: formatting, formulas (values are kept), charts and "
                        "macros of the sources are not copied.")
    names_lower = [c.name.lower() for c in columns]
    plan = MergePlan(specs, o, report, columns, sum(b.frame.height for b in blocks), final,
                     [w for w in warnings if w], conflict, _fingerprint(protected))
    if len(names_lower) != len(set(names_lower)):
        raise MergeConfigError("Two output columns would have the same name. Change the added column names.")
    plan._blocks = blocks
    return plan


def _type_label(d: pl.DataType) -> str:
    if d == pl.String:
        return "text"
    if d.is_integer():
        return "whole number"
    if d.is_float():
        return "decimal"
    if d == pl.Boolean:
        return "yes/no"
    if d == pl.Date:
        return "date"
    if isinstance(d, pl.Datetime):
        return "date + time"
    return str(d)


def plan_job(ctx: JobContext, sources: list[str | SourceSpec], options: MergeOptions) -> JobResult:
    plan = plan_merge(sources, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.total_rows, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def _aligned_frames(blocks: list[Block], lay: _Layout, dtypes: list[pl.DataType], o: MergeOptions,
                    sf: str | None, ss: str | None, ctx: JobContext):
    for bi, b in enumerate(blocks):
        ctx.check_cancelled()
        exprs = []
        for ci, name in enumerate(lay.names):
            src = lay.maps[bi].get(ci)
            if src is None:
                exprs.append(pl.lit(None, dtype=dtypes[ci]).alias(name))
            else:
                e = pl.col(src)
                if b.frame.schema[src] != dtypes[ci]:
                    e = e.cast(dtypes[ci], strict=False) if dtypes[ci] != pl.String else e.cast(pl.String)
                exprs.append(e.alias(name))
        extra = []
        if sf:
            extra.append(pl.lit(b.file, dtype=pl.String).alias(sf))
        if ss:
            extra.append(pl.lit(b.sheet, dtype=pl.String).alias(ss))
        yield b.frame.select(extra + exprs if o.source_columns_first else exprs + extra)


def execute_merge(ctx: JobContext, plan: MergePlan) -> JobResult:
    o = plan.options
    if o.overwrite == "error" and (Path(o.output_dir).expanduser() / f"{sanitize_filename(o.output_name)}.{o.output_format}").exists():
        raise FileExistsError(f"{sanitize_filename(o.output_name)}.{o.output_format} already exists.")
    warnings = list(plan.warnings)
    blocks = plan._blocks
    if blocks is None:                                  # released: read again, but only if nothing changed
        if _fingerprint([s.path for s in plan.specs]) != plan.fingerprints:
            raise MergeError("A source file changed after the plan was made. Create the plan again.")
        blocks, report = _load(plan.specs, o, ctx, [])
        if sum(b.frame.height for b in blocks) != plan.total_rows:
            raise MergeError("The source data no longer matches the plan. Create the plan again.")
    lay = _build_layout(blocks, o)
    dtypes = [_unify([b.frame.schema[lay.maps[bi][ci]] for bi, b in enumerate(blocks) if ci in lay.maps[bi]])[0]
              for ci in range(len(lay.names))]
    sf, ss = _source_names(o, lay.names, [])
    ctx.progress(92, "Writing the merged file…")
    frames = _aligned_frames(blocks, lay, dtypes, o, sf, ss, ctx)
    try:
        res = write_table(frames, plan.output_path, fmt=o.output_format, sheet_name=o.sheet_title or "Merged",
                          policy="overwrite" if o.overwrite == "overwrite" else "rename",
                          protected=[s.path for s in plan.specs], header=True, encoding=o.encoding, ctx=ctx)
    except WriteError as exc:
        raise MergeError(str(exc)) from exc
    warnings += res.warnings
    ctx.progress(100, "Done")
    return JobResult(records=res.rows, output_files=[str(res.path)],
                     summary=f"Merged {len(blocks)} sheet(s) into {Path(res.path).name} ({res.rows:,} rows)",
                     data=MergeResult(str(res.path), res.rows, len(blocks), warnings))


def run_merge(ctx: JobContext, sources: list[str | SourceSpec], options: MergeOptions) -> JobResult:
    plan = plan_merge(sources, options, ctx)
    try:
        return execute_merge(ctx, plan)
    finally:
        plan.release()
