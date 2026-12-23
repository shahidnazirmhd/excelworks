"""Shared plumbing for the single-table operations (Append Data, Sort Data, Column Operations, Row Operations).

Every one of them follows the same life cycle:

  plan    read the chosen worksheet, apply the operation in memory, keep the result and a preview. Nothing is
          written; the plan says what will change (`changed`), what the result looks like and any warnings.
  execute write the result as a NEW file (xlsx, csv, tsv or txt) with the chosen overwrite policy. The source file is
          never modified. If the plan was released to free memory the data is read again after checking that the
          source files did not change.

Honest limits: the output is a new workbook with values only (no formatting, formulas or macros); the processed
worksheet is held in memory.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable

import polars as pl

from core.excel_reader import FileReadError, file_kind, list_sheets, read_table, validate_source
from core.excel_writer import WriteError, write_table, write_workbook
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
PREVIEW_ROWS = 200


class TableOpConfigError(ValueError):
    """The options do not work with this data. The message is written for end users."""


class TableOpError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class CommonOptions:
    sheet: str | None = None                    # None = first worksheet
    has_header: bool = True
    keep_other_sheets: bool = False             # xlsx output: copy the other worksheets (values only)
    output_format: str = "xlsx"
    output_dir: str = ""
    output_name: str = ""                       # blank: <source>_<suffix>
    overwrite: str = "rename"
    encoding: str = "utf-8-sig"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def _convert(cls, d: dict) -> dict:
        return d

    @classmethod
    def from_dict(cls, data: dict):
        known = {f.name for f in fields(cls)}
        return cls(**cls._convert({k: v for k, v in data.items() if k in known}))


def validate_common(o: CommonOptions) -> None:
    o.output_format = (o.output_format or "").lower().lstrip(".")
    if o.output_format not in FORMATS:
        raise TableOpConfigError(f"Unknown output format '{o.output_format}'. Use one of: {', '.join(FORMATS)}.")
    if o.overwrite not in POLICIES:
        raise TableOpConfigError("The overwrite option must be rename, overwrite or error.")
    if not (o.output_dir or "").strip():
        raise TableOpConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- reading
@dataclass
class SourceTable:
    path: Path
    sheet: str
    names: list[str]
    frame: pl.DataFrame
    others: dict[str, pl.DataFrame]


def check_source(source: str | Path) -> Path:
    try:
        src = validate_source(source)
    except FileReadError as exc:
        raise TableOpConfigError(str(exc)) from exc
    if file_kind(src) == "zip":
        raise TableOpConfigError("Extract the ZIP first: this works on one workbook or text file at a time.")
    return src


def sheet_names(src: Path) -> list[str]:
    try:
        return [s.name for s in list_sheets(src)]
    except FileReadError as exc:
        raise TableOpConfigError(str(exc)) from exc


def pick_sheet(names: list[str], wanted: str | None) -> str:
    if not wanted:
        return names[0]
    for n in names:
        if n.lower() == str(wanted).lower():
            return n
    raise TableOpConfigError(f"Worksheet '{wanted}' was not found. Available worksheets: {', '.join(names)}")


def open_source(path: str | Path, o: CommonOptions, ctx: JobContext, warnings: list[str], *, sheet: str | None,
                keep_others: bool, lo: float = 5, hi: float = 40) -> SourceTable:
    src = check_source(path)
    names = sheet_names(src)
    chosen = pick_sheet(names, sheet)
    ctx.check_cancelled()
    ctx.progress(lo, f"Reading {chosen}…")
    try:
        frame = read_table(src, chosen, has_header=o.has_header, ctx=ctx, warnings=warnings)
    except FileReadError as exc:
        raise TableOpConfigError(str(exc)) from exc
    others: dict[str, pl.DataFrame] = {}
    if keep_others and o.output_format == "xlsx" and file_kind(src) not in ("csv", "tsv", "txt"):
        rest = [n for n in names if n != chosen]
        for i, n in enumerate(rest):
            ctx.check_cancelled()
            ctx.progress(lo + (hi - lo) * (i + 1) / (len(rest) + 1), f"Reading {n}…")
            try:
                others[n] = read_table(src, n, has_header=o.has_header, warnings=warnings)
            except FileReadError as exc:
                raise TableOpConfigError(str(exc)) from exc
    return SourceTable(src, chosen, names, frame, others)


def find_column(frame: pl.DataFrame, name: str) -> str:
    """Exact name first, then case-insensitive with trimmed spaces; raises a readable error."""
    if name in frame.columns:
        return name
    key = str(name).strip().lower()
    for c in frame.columns:
        if c.strip().lower() == key:
            return c
    raise TableOpConfigError(f"Column '{name}' was not found. Available columns: {', '.join(frame.columns)}")


# --------------------------------------------------------------------------- plan / result types
@dataclass
class Built:
    """What an engine's `build` returns."""
    frame: pl.DataFrame
    before: pl.DataFrame
    sheet: str
    names: list[str]
    others: dict[str, pl.DataFrame]
    rows_in: int
    cols_in: int
    changed: bool
    stats: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    summary: str = ""
    detail: pl.DataFrame | None = None            # optional engine table (e.g. row map), shown in the preview
    blocked: str = ""                              # non-empty: the plan cannot run, this says why
    extra: dict[str, pl.DataFrame] = field(default_factory=dict)   # report sheets written after the data (XLSX only)


@dataclass
class TablePlan:
    kind: str
    sources: list[Path]
    options: Any
    sheet: str
    rows_in: int
    rows_out: int
    cols_in: int
    cols_out: int
    before: pl.DataFrame
    preview: pl.DataFrame
    stats: list[dict]
    summary: str
    output_path: Path
    changed: bool
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    detail: pl.DataFrame | None = None
    blocked: str = ""
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    _result: pl.DataFrame | None = field(default=None, repr=False)
    _others: dict[str, pl.DataFrame] = field(default_factory=dict, repr=False)
    _extra: dict[str, pl.DataFrame] = field(default_factory=dict, repr=False)
    _rebuild: Callable[[JobContext], Built] | None = field(default=None, repr=False)

    @property
    def source(self) -> Path:
        return self.sources[0]

    @property
    def can_run(self) -> bool:
        return self.changed and not self.conflict and not self.blocked

    def release(self) -> None:
        self._result = None
        self._others = {}
        self._extra = {}


@dataclass
class TableOpResult:
    path: str
    rows: int
    columns: int
    warnings: list[str]


def _fingerprint(paths: list[Path]) -> dict[str, tuple[int, float]]:
    out = {}
    for p in paths:
        st = p.stat()
        out[str(p)] = (st.st_size, st.st_mtime)
    return out


def make_plan(kind: str, suffix: str, sources: list[Path], o: CommonOptions, build: Callable[[JobContext], Built],
              ctx: JobContext, nothing_message: str) -> TablePlan:
    validate_common(o)
    built = build(ctx)
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise TableOpConfigError(f"The output location is a file, not a folder: {out_dir}")
    if o.output_format != "xlsx" and built.extra:
        built.notes.append("The report sheets (" + ", ".join(built.extra) + ") are only written in XLSX output.")
    if o.output_format != "xlsx" and o.keep_other_sheets:
        built.notes.append("Other worksheets are only kept in XLSX output.")
    base = sanitize_filename(o.output_name.strip() or f"{sources[0].stem}_{suffix}")
    target = out_dir / f"{base}.{o.output_format}"
    conflict = o.overwrite == "error" and target.exists()
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, list(sources))
    warnings = list(built.notes)
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop'.")
    if built.blocked:
        warnings.append(built.blocked)
    elif not built.changed:
        warnings.append(nothing_message)
    if o.output_format == "xlsx":
        extra = " The other worksheets are copied as values." if built.others else \
            " Only this worksheet is written."
        warnings.append("The output is a new workbook: formatting, formulas (their values are kept) and macros are "
                        "not copied." + (extra if len(built.names) > 1 else ""))
    plan = TablePlan(kind, sources, o, built.sheet, built.rows_in, built.frame.height, built.cols_in,
                     built.frame.width, built.before.head(PREVIEW_ROWS), built.frame.head(PREVIEW_ROWS), built.stats,
                     built.summary, final, built.changed, warnings, conflict,
                     built.detail, built.blocked, _fingerprint(sources), built.names)
    plan._result, plan._others, plan._extra, plan._rebuild = built.frame, built.others, built.extra, build
    return plan


def plan_result(plan: TablePlan, ctx: JobContext) -> JobResult:
    ctx.progress(100, "Plan ready")
    return JobResult(records=plan.rows_out, summary=plan.summary, data=plan)


def execute_plan(ctx: JobContext, plan: TablePlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise FileExistsError(f"{plan.output_path.name} already exists.")
    if plan.blocked:
        raise TableOpError(plan.blocked)
    if not plan.can_run:
        raise TableOpError("There is nothing to write with these settings.")
    frame, others, extra = plan._result, plan._others, plan._extra
    if frame is None:                                            # released: read again if nothing changed
        for p, (size, mtime) in plan.fingerprints.items():
            st = Path(p).stat()
            if (st.st_size, st.st_mtime) != (size, mtime):
                raise TableOpError("A source file changed after the plan was made. Create the plan again.")
        built = plan._rebuild(ctx)
        if built.frame.height != plan.rows_out or built.frame.width != plan.cols_out:
            raise TableOpError("The source data no longer matches the plan. Create the plan again.")
        frame, others, extra = built.frame, built.others, built.extra
    ctx.check_cancelled()
    ctx.progress(92, "Writing the new file…")
    policy = "overwrite" if o.overwrite == "overwrite" else "rename"
    protected = list(plan.sources)
    try:
        if o.output_format == "xlsx":
            sheets: dict[str, pl.DataFrame] = {}
            for n in plan.names:
                if n == plan.sheet:
                    sheets[n] = frame
                elif n in others:
                    sheets[n] = others[n]
            sheets.setdefault(plan.sheet, frame)
            for n, df in extra.items():
                name = n if n not in sheets else f"{n} (report)"
                sheets[name[:31]] = df
            res = write_workbook(sheets, plan.output_path, policy=policy, protected=protected, header=o.has_header,
                                 ctx=ctx)
        else:
            res = write_table(frame, plan.output_path, fmt=o.output_format, policy=policy, protected=protected,
                              header=o.has_header, encoding=o.encoding, ctx=ctx)
    except WriteError as exc:
        raise TableOpError(str(exc)) from exc
    ctx.progress(100, "Done")
    return JobResult(records=frame.height, output_files=[str(res.path)],
                     summary=f"{plan.summary.split(' • ')[0]} → {Path(res.path).name}",
                     data=TableOpResult(str(res.path), frame.height, frame.width,
                                        list(plan.warnings) + list(res.warnings)))
