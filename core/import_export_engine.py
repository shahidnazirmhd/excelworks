"""Data Import and Export: convert spreadsheets and text files between XLSX, CSV, TSV and TXT.

Life cycle (same as every operation): plan -> execute.

  plan     looks at every chosen file (worksheets, estimated rows, target names) and reads only the first rows of the
           first file for the preview. Nothing is written. ZIP archives are unpacked into a private temporary folder.
  execute  streams every worksheet in chunks straight into the new file, so even very large files do not have to fit
           in memory. Files are written atomically (a cancelled or failed conversion never leaves half a file) and the
           originals are never changed.

What can be chosen
  * reading:  text encoding and delimiter (automatic detection by default), first row is a header or not,
              keep everything as text (so "00123", "1E5" or "3/4" are never turned into numbers or dates)
  * worksheets: first one, one by name, or all of them (XLSX output: one workbook; text output: one file per sheet)
  * writing:  format, text encoding (UTF-8 with or without BOM, Windows-1252, UTF-16), delimiter

Honest limits: values are converted, not formatting, formulas (their last saved results are used) or macros; legacy
.xls files can be read but not written.
"""
from __future__ import annotations

import shutil
import tempfile
import weakref
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import polars as pl

from app.config import temp_dir
from core import excel_reader as rd
from core.excel_writer import (TEXT_DELIMITERS, WriteError, XlsxStreamWriter, safe_sheet_name, write_table)
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult, OperationCancelled

FORMATS = ("xlsx", "csv", "tsv", "txt")
POLICIES = ("rename", "overwrite", "error")
SHEET_MODES = ("first", "named", "all")
INPUT_ENCODINGS = ("auto", "utf-8", "utf-8-sig", "cp1252", "latin-1", "utf-16")
OUTPUT_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "utf-16")
DELIMITERS = {"auto": "auto", "comma": ",", "semicolon": ";", "tab": "\t", "pipe": "|"}
PREVIEW_ROWS = 200


class ConvertConfigError(ValueError):
    """The settings cannot be used. The message is written for end users."""


class ConvertError(Exception):
    """Conversion failed. The message is written for end users."""


@dataclass
class ConvertOptions:
    output_format: str = "csv"
    output_dir: str = ""
    overwrite: str = "rename"
    sheet_mode: str = "first"
    sheet: str = ""                    # used when sheet_mode == "named"
    has_header: bool = True
    input_encoding: str = "auto"
    input_delimiter: str = "auto"      # "auto" or one of , ; tab |
    output_encoding: str = "utf-8-sig"
    output_delimiter: str = ""         # blank = the format's usual one (CSV comma, TSV/TXT tab)
    keep_text: bool = False
    on_error: str = "continue"         # continue | stop

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ConvertOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def validate_options(o: ConvertOptions) -> None:
    o.output_format = (o.output_format or "").lower().lstrip(".")
    if o.output_format not in FORMATS:
        raise ConvertConfigError(f"Unknown output format '{o.output_format}'. Use one of: {', '.join(FORMATS)}.")
    if o.overwrite not in POLICIES:
        raise ConvertConfigError("The overwrite option must be rename, overwrite or error.")
    if o.sheet_mode not in SHEET_MODES:
        raise ConvertConfigError("Worksheets must be: first, named or all.")
    if o.sheet_mode == "named" and not o.sheet.strip():
        raise ConvertConfigError("Type the name of the worksheet to convert.")
    if o.input_encoding not in INPUT_ENCODINGS:
        raise ConvertConfigError(f"Unknown input encoding '{o.input_encoding}'.")
    if o.output_encoding not in OUTPUT_ENCODINGS:
        raise ConvertConfigError(f"Unknown output encoding '{o.output_encoding}'.")
    if o.input_delimiter not in ("auto", ",", ";", "\t", "|"):
        raise ConvertConfigError("The input delimiter must be automatic, comma, semicolon, tab or pipe.")
    if o.output_delimiter not in ("", ",", ";", "\t", "|"):
        raise ConvertConfigError("The output delimiter must be comma, semicolon, tab or pipe.")
    if o.output_format == "xlsx" and o.output_delimiter:
        o.output_delimiter = ""
    if o.on_error not in ("continue", "stop"):
        raise ConvertConfigError("On a problem: continue or stop.")
    if not (o.output_dir or "").strip():
        raise ConvertConfigError("Choose an output folder.")


# --------------------------------------------------------------------------- plan
@dataclass
class ConvertItem:
    source: Path
    display: str                       # file name shown to the user (ZIP members: the member name)
    kind: str
    status: str = "Ready"              # Ready | Problem
    message: str = ""
    sheets: list[str] = field(default_factory=list)
    outputs: list[Path] = field(default_factory=list)
    rows: int | None = None


@dataclass
class ConvertPlan:
    options: ConvertOptions
    items: list[ConvertItem]
    preview: pl.DataFrame | None
    summary: str
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    fingerprints: dict[str, tuple[int, float]] = field(default_factory=dict)
    workdir: Path | None = None
    sources: list[Path] = field(default_factory=list)
    _cleanup: object = field(default=None, repr=False)

    @property
    def ready(self) -> list[ConvertItem]:
        return [i for i in self.items if i.status == "Ready"]

    @property
    def can_run(self) -> bool:
        return bool(self.ready) and not self.conflict

    @property
    def output_count(self) -> int:
        return sum(len(i.outputs) for i in self.ready)

    def cleanup(self) -> None:
        if self._cleanup is not None:
            self._cleanup()

    release = cleanup


@dataclass
class ConvertedFile:
    source: str
    sheet: str
    output: str
    rows: int
    status: str                         # Converted | Failed
    message: str = ""


@dataclass
class ConvertResult:
    files: list[ConvertedFile]
    warnings: list[str]

    @property
    def converted(self) -> int:
        return sum(1 for f in self.files if f.status == "Converted")

    @property
    def failed(self) -> int:
        return sum(1 for f in self.files if f.status == "Failed")

    @property
    def outputs(self) -> list[str]:
        return [f.output for f in self.files if f.status == "Converted"]


def _fingerprint(paths: list[Path]) -> dict[str, tuple[int, float]]:
    out = {}
    for p in paths:
        st = p.stat()
        out[str(p)] = (st.st_size, st.st_mtime)
    return out


def _text_args(o: ConvertOptions) -> dict:
    return {"encoding": None if o.input_encoding == "auto" else o.input_encoding,
            "delimiter": None if o.input_delimiter == "auto" else o.input_delimiter}


def _wanted_sheets(item: ConvertItem, o: ConvertOptions, infos: list[rd.SheetInfo]) -> list[str]:
    names = [s.name for s in infos]
    if item.kind in rd.TEXT_KINDS:
        return names[:1]
    if o.sheet_mode == "first":
        visible = [s.name for s in infos if s.visible]
        return [(visible or names)[0]]
    if o.sheet_mode == "named":
        for n in names:
            if n.lower() == o.sheet.strip().lower():
                return [n]
        raise ConvertConfigError(f"Worksheet '{o.sheet}' was not found. Available worksheets: {', '.join(names)}")
    return [s.name for s in infos if s.visible] or names


def _target_names(item: ConvertItem, o: ConvertOptions) -> list[str]:
    stem = sanitize_filename(Path(item.display).stem or "file")
    if o.output_format == "xlsx" or len(item.sheets) <= 1:
        return [f"{stem}.{o.output_format}"]
    return [f"{stem}_{sanitize_filename(s, 'sheet')}.{o.output_format}" for s in item.sheets]


def _expand(paths: list[str], workdir: Path, warnings: list[str]) -> list[tuple[Path, str, str | None]]:
    """(path, display name, problem) for every file, ZIP archives replaced by their members."""
    out: list[tuple[Path, str, str | None]] = []
    seen: set[str] = set()
    for raw in paths:
        p = Path(raw)
        key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if rd.file_kind(p) == "zip":
                sub = workdir / f"zip{len(out)}"
                sub.mkdir(parents=True, exist_ok=True)
                members = rd.open_sources(p, sub)
                out.extend((m.path, f"{p.stem}/{m.display_name}", None) for m in members)
            else:
                rd.validate_source(p)
                out.append((p, p.name, None))
        except rd.FileReadError as exc:
            out.append((p, p.name, str(exc)))
    return out


def plan_convert(files: list[str | Path], options: ConvertOptions, ctx: JobContext | None = None) -> ConvertPlan:
    ctx = ctx or JobContext()
    validate_options(options)
    if not files:
        raise ConvertConfigError("Choose at least one file.")
    out_dir = Path(options.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise ConvertConfigError(f"The output location is a file, not a folder: {out_dir}")
    workdir = Path(tempfile.mkdtemp(prefix="convert_", dir=str(temp_dir())))
    warnings: list[str] = []
    try:
        entries = _expand([str(f) for f in files], workdir, warnings)
        items: list[ConvertItem] = []
        used: set[str] = set()
        conflicts: list[str] = []
        protected = [p for p, _d, _e in entries]
        total = len(entries)
        for n, (path, display, problem) in enumerate(entries):
            ctx.check_cancelled()
            ctx.progress(5 + 80 * n / max(1, total), f"Checking {display}…")
            item = ConvertItem(path, display, rd.file_kind(path) if not problem else "")
            items.append(item)
            if problem:
                item.status, item.message = "Problem", problem
                continue
            try:
                infos = rd.list_sheets(path)
                item.sheets = _wanted_sheets(item, options, infos)
                item.rows = sum(max(0, (s.rows or 1) - (1 if options.has_header else 0))
                                for s in infos if s.name in item.sheets)
                if item.kind in rd.TEXT_KINDS and not item.rows:
                    item.rows = 0
                for name in _target_names(item, options):
                    target = out_dir / name
                    if options.overwrite == "error" and target.exists():
                        conflicts.append(name)
                    final = resolve_output_path(target, "rename" if options.overwrite == "error" else options.overwrite,
                                                protected)
                    k = 2
                    while str(final).lower() in used:           # two inputs with the same name in one batch
                        final = target.with_name(f"{target.stem} ({k}){target.suffix}")
                        k += 1
                    used.add(str(final).lower())
                    item.outputs.append(final)
            except (rd.FileReadError, ConvertConfigError) as exc:
                if isinstance(exc, ConvertConfigError) and len(entries) == 1:
                    raise
                item.status, item.message = "Problem", str(exc)
        preview = _preview(items, options)
        if options.output_format != "xlsx" and any(len(i.sheets) > 1 for i in items):
            warnings.append("Workbooks with several worksheets create one file per worksheet.")
        if options.output_format != "xlsx":
            warnings.append("Text files hold values only: formatting and formulas are not kept (formulas are written "
                            "as their last saved results).")
        else:
            warnings.append("The output is a new workbook: formatting, formulas (their values are kept) and macros "
                            "are not copied.")
        for i in items:
            if i.kind == "xls" and i.status == "Ready":
                warnings.append(f"{i.display}: legacy .xls is read, and written as a new file in the chosen format.")
        if conflicts:
            warnings.append("These files already exist and the overwrite option is 'stop': " + ", ".join(conflicts[:5])
                            + ("…" if len(conflicts) > 5 else ""))
        ready = [i for i in items if i.status == "Ready"]
        bad = len(items) - len(ready)
        outputs = sum(len(i.outputs) for i in ready)
        summary = (f"{len(ready)} of {len(items)} file(s) will be converted to {options.output_format.upper()} "
                   f"({outputs} output file(s))" + (f" • {bad} with a problem" if bad else ""))
        plan = ConvertPlan(options, items, preview, summary, warnings, bool(conflicts),
                           _fingerprint([i.source for i in ready]), workdir, [i.source for i in ready])
        plan._cleanup = weakref.finalize(plan, shutil.rmtree, str(workdir), True)   # also runs if the plan is dropped
        ctx.progress(100, "Plan ready")
        return plan
    except BaseException:
        shutil.rmtree(workdir, ignore_errors=True)
        raise


def _preview(items: list[ConvertItem], o: ConvertOptions) -> pl.DataFrame | None:
    for item in items:
        if item.status != "Ready" or not item.sheets:
            continue
        try:
            return rd.read_table(item.source, item.sheets[0], has_header=o.has_header, max_rows=PREVIEW_ROWS,
                                 infer_types=not o.keep_text, **_text_args(o))
        except rd.FileReadError as exc:
            item.status, item.message = "Problem", str(exc)
    return None


def plan_job(ctx: JobContext, files: list[str | Path], options: ConvertOptions) -> JobResult:
    plan = plan_convert(files, options, ctx)
    return JobResult(records=len(plan.ready), summary=plan.summary, data=plan)


# --------------------------------------------------------------------------- execute
def _chunks(item: ConvertItem, sheet: str, o: ConvertOptions, ctx: JobContext, warnings: list[str]):
    return rd.iter_chunks(item.source, sheet, has_header=o.has_header, infer_types=not o.keep_text, ctx=ctx,
                          warnings=warnings, **_text_args(o))


def _convert_item(item: ConvertItem, o: ConvertOptions, ctx: JobContext, protected: list[Path],
                  warnings: list[str]) -> list[ConvertedFile]:
    policy = "overwrite" if o.overwrite == "overwrite" else "rename"
    done: list[ConvertedFile] = []
    if o.output_format == "xlsx":
        target = item.outputs[0]
        rows = 0
        w = XlsxStreamWriter(target, policy=policy, protected=protected, header=o.has_header, ctx=ctx)
        with w:
            used: list[str] = []
            for sheet in item.sheets:
                name = safe_sheet_name(sheet, used, "Data")
                used.append(name)
                w.start_sheet(name)
                for frame in _chunks(item, sheet, o, ctx, warnings):
                    w.write_frame(frame)
                    rows += frame.height
        res = w.result
        assert res is not None
        warnings.extend(f"{item.display}: {m}" for m in res.warnings)
        done.append(ConvertedFile(item.display, ", ".join(item.sheets), str(res.path), rows, "Converted"))
        return done
    for sheet, target in zip(item.sheets, item.outputs):
        res = write_table(_chunks(item, sheet, o, ctx, warnings), target, fmt=o.output_format, policy=policy,
                          protected=protected, header=o.has_header, encoding=o.output_encoding,
                          delimiter=o.output_delimiter or TEXT_DELIMITERS[o.output_format], ctx=ctx)
        warnings.extend(f"{item.display}: {m}" for m in res.warnings)
        done.append(ConvertedFile(item.display, sheet, str(res.path), res.rows, "Converted"))
    return done


def execute_convert(ctx: JobContext, plan: ConvertPlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise ConvertError("Some output files already exist and the overwrite option is 'stop'.")
    if not plan.ready:
        raise ConvertError("There is no file to convert.")
    for p, (size, mtime) in plan.fingerprints.items():
        try:
            st = Path(p).stat()
        except OSError as exc:
            raise ConvertError(f"{Path(p).name} is no longer available. Create the plan again.") from exc
        if (st.st_size, st.st_mtime) != (size, mtime):
            raise ConvertError(f"{Path(p).name} changed after the plan was made. Create the plan again.")
    Path(o.output_dir).expanduser().mkdir(parents=True, exist_ok=True)
    protected = list(plan.sources)
    results: list[ConvertedFile] = []
    warnings: list[str] = []
    ready = plan.ready
    try:
        for n, item in enumerate(ready):
            ctx.check_cancelled()
            ctx.progress(5 + 90 * n / len(ready), f"Converting {item.display} ({n + 1} of {len(ready)})…")
            try:
                results.extend(_convert_item(item, o, ctx, protected, warnings))
            except OperationCancelled:
                raise
            except (rd.FileReadError, WriteError, OSError) as exc:
                results.append(ConvertedFile(item.display, ", ".join(item.sheets), "", 0, "Failed", str(exc)))
                if o.on_error == "stop":
                    break
        for item in plan.items:
            if item.status == "Problem":
                results.append(ConvertedFile(item.display, "", "", 0, "Failed", item.message))
    finally:
        plan.cleanup()
    data = ConvertResult(results, warnings)
    if not data.converted:
        first = next((f.message for f in results if f.message), "")
        raise ConvertError("No file could be converted." + (f" {first}" if first else ""))
    ctx.progress(100, "Done")
    total = sum(f.rows for f in results if f.status == "Converted")
    summary = (f"Converted {len(set(f.source for f in results if f.status == 'Converted'))} file(s) to "
               f"{o.output_format.upper()} ({data.converted} output file(s), {total:,} rows)"
               + (f" • {data.failed} failed" if data.failed else ""))
    return JobResult(records=total, output_files=data.outputs, summary=summary, data=data)


execute_job = execute_convert


def run_convert(ctx: JobContext, files: list[str | Path], options: ConvertOptions) -> JobResult:
    plan = plan_convert(files, options, ctx)
    return execute_convert(ctx, plan)
