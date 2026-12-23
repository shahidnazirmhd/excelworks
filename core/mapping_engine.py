"""Column Mapping (no Qt imports): rename and standardise the columns of many files to ONE target layout.

A MAPPING lists the TARGET columns in the order the output should have them. Each target has
  name       the output column name
  aliases    other names the same column has in the source files (e.g. "Cust", "Customer Name")
  default    text used to fill the column when a file does not have it (blank when empty)
  required   a file without this column is rejected (skipped or stops the run, see `on_error`)
Source columns are matched to targets by name or alias. With `loose_match` (default) case, extra spaces and the
characters _ - . / are ignored, so "Customer_Name", "customer name" and "CUSTOMER-NAME" are the same. A source column
is used by at most one target (targets are served in order, the target name before its aliases). Columns that match
no target are dropped (`unmapped="drop"`) or kept after the targets under their own names (`"keep"`); the plan lists
them with a suggestion when a name looks like a target (e.g. "Custmer" ~ "Customer").

Output
  separate   every input file becomes its own mapped file (`<name>_mapped.<fmt>`; XLSX keeps one sheet per worksheet,
             CSV/TSV/TXT write one file per worksheet)
  combined   all rows of all files in one table (types unified; optional source file / worksheet columns)
`sheets`: first worksheet of each file, or all visible worksheets.

Mappings can be stored: `MappingDefinition.to_dict()/from_dict()` (the app keeps them in the template database) and
`save_mapping_file()/load_mapping_file()` (JSON, to share between computers). `suggest_mapping()` builds a first
mapping from the columns of several files by grouping names that match loosely.

The plan reads every file, maps it and reports what happened per file (matrix of target ↔ source column, blanks,
unmapped columns); it keeps only a preview and writes nothing. Files are read again when executing, after checking
that none changed. Sources are never modified. A failed or cancelled run removes the files it created.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.excel_reader import FileReadError, list_sheets
from core.excel_writer import WriteError, write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult
from core.merge_engine import _unify

TableOpConfigError = t.TableOpConfigError
OUTPUT_MODES = ("separate", "combined")
SHEET_MODES = ("first", "all")
MAX_MATRIX_COLUMNS = 30


class MappingConfigError(t.TableOpConfigError):
    pass


class MappingError(t.TableOpError):
    pass


@dataclass
class TargetColumn:
    name: str
    aliases: list[str] = field(default_factory=list)
    default: str = ""
    required: bool = False


@dataclass
class MappingDefinition:
    targets: list[TargetColumn] = field(default_factory=list)
    loose_match: bool = True
    unmapped: str = "drop"                  # drop | keep

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "MappingDefinition":
        targets = [x if isinstance(x, TargetColumn) else
                   TargetColumn(**{k: v for k, v in x.items() if k in ("name", "aliases", "default", "required")})
                   for x in data.get("targets", [])]
        return cls(targets, bool(data.get("loose_match", True)), data.get("unmapped", "drop"))


@dataclass
class MappingOptions:
    files: list[str] = field(default_factory=list)
    mapping: MappingDefinition = field(default_factory=MappingDefinition)
    sheets: str = "first"
    has_header: bool = True
    output_mode: str = "separate"
    output_format: str = "xlsx"
    output_dir: str = ""
    output_name: str = ""                   # combined mode: file name (blank: "mapped_combined")
    overwrite: str = "rename"
    encoding: str = "utf-8-sig"
    add_source_file: bool = False
    source_file_column: str = "Source File"
    add_source_sheet: bool = False
    source_sheet_column: str = "Source Sheet"
    on_error: str = "skip"                  # skip | stop
    keep_other_sheets: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "MappingOptions":
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in data.items() if k in known}
        m = d.get("mapping")
        if isinstance(m, dict):
            d["mapping"] = MappingDefinition.from_dict(m)
        return cls(**d)


# --------------------------------------------------------------------------- names
_LOOSE = re.compile(r"[\s_\-./]+")


def normalize(name: str, loose: bool = True) -> str:
    s = str(name).strip().casefold()
    return _LOOSE.sub(" ", s).strip() if loose else s


def validate_mapping(m: MappingDefinition) -> None:
    if not m.targets:
        raise MappingConfigError("The mapping needs at least one target column.")
    if m.unmapped not in ("drop", "keep"):
        raise MappingConfigError("Unmapped columns must be dropped or kept.")
    names: set[str] = set()
    for tg in m.targets:
        key = normalize(tg.name, m.loose_match)
        if key and key in names:
            raise MappingConfigError(f"The target name '{tg.name}' appears twice. Target names must be unique.")
        names.add(key)
    owner: dict[str, str] = {}
    for tg in m.targets:
        if not str(tg.name).strip():
            raise MappingConfigError("Every target column needs a name.")
        for label in [tg.name, *tg.aliases]:
            key = normalize(label, m.loose_match)
            if not key:
                raise MappingConfigError(f"Target '{tg.name}' has an empty alias.")
            if key in owner and owner[key] != tg.name:
                raise MappingConfigError(f"'{label}' is used by both '{owner[key]}' and '{tg.name}'. A name can "
                                         "belong to one target only.")
            owner[key] = tg.name


def validate_options(o: MappingOptions) -> None:
    if not o.files:
        raise MappingConfigError("Add at least one file to map.")
    validate_mapping(o.mapping)
    if o.sheets not in SHEET_MODES:
        raise MappingConfigError("Worksheets must be first or all.")
    if o.output_mode not in OUTPUT_MODES:
        raise MappingConfigError("Output must be separate or combined.")
    if o.on_error not in ("skip", "stop"):
        raise MappingConfigError("On error must be skip or stop.")
    c = t.CommonOptions(output_format=o.output_format, output_dir=o.output_dir, overwrite=o.overwrite)
    try:
        t.validate_common(c)
    except t.TableOpConfigError as exc:
        raise MappingConfigError(str(exc)) from exc
    o.output_format = c.output_format


# --------------------------------------------------------------------------- mapping a frame
@dataclass
class MapInfo:
    matches: dict[str, str | None]          # target → source column (None = missing)
    blanks: list[str]
    unmapped: list[str]
    suggestions: dict[str, str]
    shadowed: list[str]                     # source columns that also matched a target already served
    missing_required: list[str]


def map_frame(frame: pl.DataFrame, m: MappingDefinition) -> tuple[pl.DataFrame, MapInfo]:
    norm_cols: dict[str, list[str]] = {}
    for c in frame.columns:
        norm_cols.setdefault(normalize(c, m.loose_match), []).append(c)
    used: set[str] = set()
    matches: dict[str, str | None] = {}
    for tg in m.targets:
        found = None
        for label in [tg.name, *tg.aliases]:
            for c in norm_cols.get(normalize(label, m.loose_match), []):
                if c not in used:
                    found = c
                    break
            if found:
                break
        matches[tg.name] = found
        if found:
            used.add(found)
    target_labels = {normalize(lbl, m.loose_match): tg.name for tg in m.targets for lbl in [tg.name, *tg.aliases]}
    shadowed = [c for c in frame.columns if c not in used and normalize(c, m.loose_match) in target_labels]
    unmapped = [c for c in frame.columns if c not in used]
    suggestions = {}
    for c in unmapped:
        if c in shadowed:
            continue
        close = difflib.get_close_matches(normalize(c, m.loose_match), list(target_labels), n=1, cutoff=0.8)
        if close:
            suggestions[c] = target_labels[close[0]]
    exprs: list[pl.Expr] = []
    blanks, missing_required = [], []
    for tg in m.targets:
        src = matches[tg.name]
        if src is not None:
            exprs.append(pl.col(src).alias(tg.name))
        else:
            blanks.append(tg.name)
            if tg.required:
                missing_required.append(tg.name)
            exprs.append(pl.lit(tg.default if tg.default != "" else None, dtype=pl.String).alias(tg.name))
    taken = {tg.name.casefold() for tg in m.targets}
    if m.unmapped == "keep":
        for c in unmapped:
            name = c
            while name.casefold() in taken:
                name += "_2"
            taken.add(name.casefold())
            exprs.append(pl.col(c).alias(name))
    out = frame.select(exprs)
    if frame.height == 0:
        out = out.head(0)
    return out, MapInfo(matches, blanks, unmapped, suggestions, shadowed, missing_required)


def suggest_mapping(column_lists: list[list[str]], loose: bool = True) -> MappingDefinition:
    """A first mapping: columns from all files grouped by loose name; the first spelling becomes the target."""
    order: list[str] = []
    groups: dict[str, list[str]] = {}
    for cols in column_lists:
        for c in cols:
            k = normalize(c, loose)
            if k not in groups:
                groups[k] = []
                order.append(k)
            if c not in groups[k]:
                groups[k].append(c)
    return MappingDefinition([TargetColumn(groups[k][0], groups[k][1:]) for k in order], loose, "drop")


def save_mapping_file(path: str | Path, m: MappingDefinition) -> Path:
    validate_mapping(m)
    p = Path(path)
    p.write_text(json.dumps({"excelworks_mapping": 1, **m.to_dict()}, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def load_mapping_file(path: str | Path) -> MappingDefinition:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MappingConfigError(f"The mapping file could not be read: {exc}") from exc
    if not isinstance(data, dict) or "targets" not in data:
        raise MappingConfigError("This is not an ExcelWorks mapping file.")
    m = MappingDefinition.from_dict(data)
    validate_mapping(m)
    return m


# --------------------------------------------------------------------------- reading units
@dataclass
class Unit:
    path: Path
    sheet: str
    frame: pl.DataFrame
    info: MapInfo
    mapped: pl.DataFrame


def _iter_units(ctx: JobContext, o: MappingOptions, warnings: list[str], skipped: list[str]):
    """Yield one Unit per (file, worksheet); unreadable files follow `on_error`."""
    total = len(o.files)
    for i, f in enumerate(o.files):
        ctx.check_cancelled()
        name = Path(f).name
        base = 5 + 55 * i / total
        try:
            src = t.check_source(f)
            if o.sheets == "first":
                sheets = [t.sheet_names(src)[0]]
            else:
                infos = list_sheets(src)
                sheets = [s.name for s in infos if s.visible] or [infos[0].name]
            units = []
            for s in sheets:
                st = t.open_source(src, o, ctx, warnings, sheet=s, keep_others=False, lo=base, hi=base)
                mapped, info = map_frame(st.frame, o.mapping)
                if info.missing_required:
                    raise t.TableOpConfigError("required column(s) missing: " + ", ".join(info.missing_required))
                units.append(Unit(src, st.sheet, st.frame, info, mapped))
        except (t.TableOpConfigError, FileReadError) as exc:
            if o.on_error == "stop":
                raise MappingConfigError(f"{name}: {exc}") from exc
            warnings.append(f"{name} was skipped: {exc}")
            skipped.append(name)
            continue
        yield from units


@dataclass
class UnitStat:
    """What the plan keeps of a unit (no data)."""
    path: Path
    sheet: str
    rows: int
    info: MapInfo
    schema: dict


def _unit_label(path: Path, sheet: str, multi_sheet: bool) -> str:
    return f"{path.name} / {sheet}" if multi_sheet else path.name


# --------------------------------------------------------------------------- plan
@dataclass
class MappingPlan:
    options: MappingOptions
    sources: list[Path]
    units: list[dict]                       # per file/sheet: file, sheet, rows, mapped, blank, unmapped, note
    matrix: pl.DataFrame
    preview: pl.DataFrame
    output_paths: list[Path]
    total_rows: int
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    skipped: list[str] = field(default_factory=list)
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)

    @property
    def can_run(self) -> bool:
        return bool(self.units) and not self.conflict

    def summary(self) -> str:
        what = "1 combined file" if self.options.output_mode == "combined" else f"{len(self.output_paths)} file(s)"
        return (f"{len(self.units)} worksheet(s) from {len(self.sources)} file(s) • {self.total_rows:,} row(s) • "
                f"{len(self.options.mapping.targets)} target column(s) → {what}")

    def release(self) -> None:
        pass


@dataclass
class MappingResult:
    paths: list[str]
    rows: int
    skipped: list[str]
    warnings: list[str]


def _output_paths(stats: list[UnitStat], o: MappingOptions) -> list[Path]:
    out_dir = Path(o.output_dir).expanduser()
    ext = o.output_format
    if o.output_mode == "combined":
        names = [sanitize_filename(o.output_name.strip() or "mapped_combined")]
    elif ext == "xlsx":
        files: dict[Path, None] = {}
        for u in stats:
            files.setdefault(u.path, None)
        names = [sanitize_filename(f"{p.stem}_mapped") for p in files]
    else:
        count: dict[Path, int] = {}
        for u in stats:
            count[u.path] = count.get(u.path, 0) + 1
        names = [sanitize_filename(f"{u.path.stem}_{u.sheet}_mapped" if count[u.path] > 1 else f"{u.path.stem}_mapped")
                 for u in stats]
    used: set[str] = set()
    paths = []
    for n in names:
        cand, k = n, 2
        while cand.casefold() in used:
            cand = f"{n}_{k}"
            k += 1
        used.add(cand.casefold())
        paths.append(out_dir / f"{cand}.{ext}")
    return paths


def _describe(stats: list[UnitStat]) -> tuple[list[dict], pl.DataFrame, list[str]]:
    multi = len({u.path for u in stats}) != len(stats)
    rows, notes, labels = [], [], []
    for u in stats:
        lab = base = _unit_label(u.path, u.sheet, multi)
        k = 2
        while lab in labels:
            lab = f"{base} ({k})"
            k += 1
        labels.append(lab)
        i = u.info
        note = []
        if i.suggestions:
            note.append("; ".join(f"'{a}' looks like '{b}'" for a, b in list(i.suggestions.items())[:3]))
        if i.shadowed:
            note.append("also matches a target already filled: " + ", ".join(i.shadowed[:3]))
        rows.append({"file": u.path.name, "sheet": u.sheet, "rows": f"{u.rows:,}",
                     "mapped": f"{len(i.matches) - len(i.blanks)} / {len(i.matches)}",
                     "blank": ", ".join(i.blanks[:6]) + ("…" if len(i.blanks) > 6 else ""),
                     "unmapped": ", ".join(i.unmapped[:6]) + ("…" if len(i.unmapped) > 6 else ""),
                     "note": " | ".join(note)})
        for a, b in i.suggestions.items():
            notes.append(f"{u.path.name}: '{a}' is not mapped but looks like '{b}'. Add it as an alias if it is the "
                         "same column.")
    first = list(stats[0].info.matches)
    shown = list(zip(labels, stats))[:MAX_MATRIX_COLUMNS]
    matrix = pl.DataFrame({"Target": first,
                           **{lab: [u.info.matches[tg] or "— (blank)" for tg in first] for lab, u in shown}})
    if len(stats) > MAX_MATRIX_COLUMNS:
        notes.append(f"The matrix shows the first {MAX_MATRIX_COLUMNS} of {len(stats)} worksheets.")
    return rows, matrix, notes[:20]


def _mixed_columns(stats: list[UnitStat]) -> list[str]:
    names = list(stats[0].schema)
    return [c for c in names if _unify([u.schema[c] for u in stats if c in u.schema])[1]]


def plan_mapping(options: MappingOptions, ctx: JobContext | None = None) -> MappingPlan:
    ctx = ctx or JobContext()
    o = MappingOptions.from_dict(options.to_dict())
    validate_options(o)
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise MappingConfigError(f"The output location is a file, not a folder: {out_dir}")
    if o.output_mode == "combined":
        taken = {tg.name.casefold() for tg in o.mapping.targets}
        for flag, name in ((o.add_source_file, o.source_file_column), (o.add_source_sheet, o.source_sheet_column)):
            if flag and (not name.strip() or name.strip().casefold() in taken):
                raise MappingConfigError(f"The source column name '{name}' is empty or equals a target column.")
    warnings: list[str] = []
    skipped: list[str] = []
    stats: list[UnitStat] = []
    preview = None
    for u in _iter_units(ctx, o, warnings, skipped):
        stats.append(UnitStat(u.path, u.sheet, u.frame.height, u.info, dict(u.mapped.schema)))
        if preview is None:
            preview = u.mapped.head(200)
    if not stats:
        raise MappingConfigError("None of the files could be read, so there is nothing to map.")
    rows, matrix, notes = _describe(stats)
    conflict = False
    final: list[Path] = []
    protected = [Path(f) for f in o.files]
    for p in _output_paths(stats, o):
        if o.overwrite == "error" and p.exists():
            conflict = True
            warnings.append(f"{p.name} already exists and the overwrite option is 'stop'.")
        final.append(resolve_output_path(p, "rename" if o.overwrite == "error" else o.overwrite, protected))
    if o.output_mode == "combined":
        mixed = _mixed_columns(stats)
        if mixed:
            warnings.append("Columns with mixed types were combined as text: " + ", ".join(mixed) + ".")
    if o.output_mode == "separate" and o.output_format != "xlsx" and len(final) > len(o.files):
        warnings.append("Each worksheet is written as its own file.")
    sources: list[Path] = []
    for u in stats:
        if u.path not in sources:
            sources.append(u.path)
    return MappingPlan(o, sources, rows, matrix, preview, final, sum(u.rows for u in stats), warnings + notes,
                       conflict, skipped, t._fingerprint(sources))


def plan_job(ctx: JobContext, options: MappingOptions) -> JobResult:
    plan = plan_mapping(options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.total_rows, summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execute
def _combine(units: list[Unit], o: MappingOptions) -> pl.DataFrame:
    names = list(units[0].mapped.columns)
    for u in units[1:]:
        names += [c for c in u.mapped.columns if c not in names]
    targets: dict[str, pl.DataType] = {}
    for c in names:
        targets[c] = _unify([u.mapped.schema[c] for u in units if c in u.mapped.schema])[0]
    pieces = []
    for u in units:
        df = u.mapped
        df = df.with_columns([pl.lit(None, dtype=targets[c]).alias(c) for c in names if c not in df.columns])
        df = df.select([pl.col(c).cast(targets[c], strict=False) for c in names])
        extra = []
        if o.add_source_file:
            extra.append(pl.lit(u.path.name).alias(o.source_file_column.strip()))
        if o.add_source_sheet:
            extra.append(pl.lit(u.sheet).alias(o.source_sheet_column.strip()))
        pieces.append(df.with_columns(extra) if extra else df)
    return pl.concat(pieces, how="vertical_relaxed")


def execute_mapping(ctx: JobContext, plan: MappingPlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise FileExistsError("An output file already exists and the overwrite option is 'stop'.")
    for p, (size, mtime) in plan.fingerprints.items():
        st = Path(p).stat()
        if (st.st_size, st.st_mtime) != (size, mtime):
            raise MappingError("A source file changed after the plan was made. Create the plan again.")
    policy = "overwrite" if o.overwrite == "overwrite" else "rename"
    protected = [Path(f) for f in o.files]
    warnings: list[str] = []
    skipped: list[str] = []
    written: list[Path] = []
    rows = 0
    try:
        if o.output_mode == "combined":
            units = list(_iter_units(ctx, o, warnings, skipped))
            if not units:
                raise MappingError("None of the files could be read.")
            ctx.progress(75, "Combining…")
            frame = _combine(units, o)
            rows = frame.height
            ctx.check_cancelled()
            res = write_table(frame, plan.output_paths[0], fmt=o.output_format, sheet_name="Mapped", policy=policy,
                              protected=protected, header=o.has_header, encoding=o.encoding, ctx=ctx)
            written.append(Path(res.path))
        else:
            by_file: dict[Path, list[Unit]] = {}
            for u in _iter_units(ctx, o, warnings, skipped):
                if o.output_format == "xlsx":
                    by_file.setdefault(u.path, []).append(u)
                    continue
                idx = len(written)
                res = write_table(u.mapped, plan.output_paths[idx], fmt=o.output_format, sheet_name=u.sheet,
                                  policy=policy, protected=protected, header=o.has_header, encoding=o.encoding)
                written.append(Path(res.path))
                rows += u.mapped.height
                warnings += res.warnings
            if o.output_format == "xlsx":
                for idx, (path, us) in enumerate(by_file.items()):
                    ctx.check_cancelled()
                    ctx.progress(70 + 25 * idx / max(1, len(by_file)), f"Writing {path.name}…")
                    res = write_workbook({u.sheet: u.mapped for u in us}, plan.output_paths[idx], policy=policy,
                                         protected=protected, header=o.has_header)
                    written.append(Path(res.path))
                    rows += sum(u.mapped.height for u in us)
                    warnings += res.warnings
    except BaseException as exc:
        for p in written:                                  # remove what this run created
            try:
                p.unlink()
            except OSError:
                pass
        if isinstance(exc, WriteError):
            raise MappingError(str(exc)) from exc
        raise
    ctx.progress(100, "Done")
    return JobResult(records=rows, output_files=[str(p) for p in written],
                     summary=f"{len(plan.units)} worksheet(s) mapped to {len(plan.options.mapping.targets)} column(s)"
                             f" → {len(written)} file(s)",
                     data=MappingResult([str(p) for p in written], rows, skipped, list(plan.warnings) + warnings))


execute_job = execute_mapping


def run_mapping(ctx: JobContext, options: MappingOptions) -> JobResult:
    plan = plan_mapping(options, ctx)
    return execute_mapping(ctx, plan)
