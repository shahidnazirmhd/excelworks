"""Worksheet operations on ONE workbook (no Qt imports).

Two modes
  edit     Build the workbook's new worksheet layout: rename, copy (duplicate), delete, reorder and hide/show
           worksheets. Deleting everything except some sheets = "extract worksheets". The result is a NEW file;
           the source is never touched. Formatting, column widths, formulas, merged cells, data validation and
           conditional formatting are kept because the workbook is edited with openpyxl.
  combine  Stack the data of several worksheets of the workbook into one table (delegates to merge_engine, so the
           same column matching / type rules apply). Output can be XLSX, CSV, TSV or TXT.

Both modes are plan-then-execute: `plan_worksheets()` writes nothing; `execute_worksheets()` writes atomically.

Honest limits of "edit" (openpyxl):
* Charts, shapes, slicers and pivot caches are NOT carried over; images are kept only when Pillow is installed.
  The plan warns when the source contains such parts.
* Formulas keep their text; their calculated values are not stored until the file is opened and saved in Excel
  (ExcelWorks's own reader shows them as empty until then).
* When a sheet is renamed, formulas and defined names that refer to it are updated. References to a deleted
  sheet are replaced by #REF! (as Excel does).
* .xls and CSV files cannot be edited this way (convert to .xlsx first); combine works for them.
* The whole workbook is loaded into memory (large workbooks are slow).
"""
from __future__ import annotations

import os
import re
import uuid
import zipfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from core import merge_engine as me
from core.excel_reader import FileReadError, SheetInfo, file_kind, list_sheets, validate_source
from core.excel_writer import safe_sheet_name
from core.file_manager import resolve_output_path, sanitize_filename
from core.job import JobContext, JobResult

MODES = ("edit", "combine")
POLICIES = ("rename", "overwrite", "error")
FORBIDDEN_SHEET_CHARS = set('[]:*?/\\')
MAX_SHEET_NAME = 31


class WorksheetConfigError(ValueError):
    """The options do not allow this operation. The message is written for end users."""


class WorksheetError(Exception):
    """Execution failed. The message is written for end users."""


@dataclass
class SheetSpec:
    """One worksheet of the OUTPUT workbook."""
    source: str                 # name of the sheet in the source workbook it comes from
    name: str                   # name in the output
    visible: bool = True


@dataclass
class WorksheetOptions:
    mode: str = "edit"
    output_dir: str = ""
    output_name: str = ""                                   # blank: <source>_edited / <source>_combined
    overwrite: str = "rename"
    # edit
    layout: list[SheetSpec] = field(default_factory=list)   # empty = keep the workbook as it is
    # combine
    combine_sheets: list[str] | None = None                 # None = all visible sheets
    match: str = "name"
    column_mode: str = "union"
    add_source_sheet: bool = True
    source_sheet_column: str = "Source Sheet"
    has_header: bool = True
    combine_format: str = "xlsx"
    sheet_title: str = "Combined"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "WorksheetOptions":
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in data.items() if k in known}
        d["layout"] = [s if isinstance(s, SheetSpec) else SheetSpec(**s) for s in d.get("layout", [])]
        return cls(**d)


# --------------------------------------------------------------------------- names and layout
def check_sheet_name(name: str) -> str | None:
    """Return a readable problem with a worksheet name, or None when it is fine."""
    if not name or not name.strip():
        return "A worksheet name cannot be empty."
    if len(name) > MAX_SHEET_NAME:
        return f"'{name}' is longer than {MAX_SHEET_NAME} characters, the most Excel allows."
    bad = sorted(set(name) & FORBIDDEN_SHEET_CHARS)
    if bad:
        return f"'{name}' contains characters Excel does not allow in worksheet names: {' '.join(bad)}"
    if name.startswith("'") or name.endswith("'"):
        return f"'{name}' cannot start or end with an apostrophe."
    if name.strip().lower() == "history":
        return "'History' is reserved by Excel and cannot be used as a worksheet name."
    return None


def unique_name(wanted: str, taken: list[str]) -> str:
    """A valid, case-insensitively unique name derived from `wanted` ('Sales' -> 'Sales (2)')."""
    base = safe_sheet_name(wanted) or "Sheet"
    used = {t.lower() for t in taken}
    cand, k = base, 2
    while cand.lower() in used:
        suffix = f" ({k})"
        cand = base[:MAX_SHEET_NAME - len(suffix)] + suffix
        k += 1
    return cand


def default_layout(sheets: list[SheetInfo]) -> list[SheetSpec]:
    return [SheetSpec(s.name, s.name, s.visible) for s in sheets]


def validate_layout(layout: list[SheetSpec], source_names: list[str]) -> None:
    if not layout:
        raise WorksheetConfigError("The workbook needs at least one worksheet.")
    known = {n.lower() for n in source_names}
    seen: dict[str, int] = {}
    for spec in layout:
        problem = check_sheet_name(spec.name)
        if problem:
            raise WorksheetConfigError(problem)
        if spec.source.lower() not in known:
            raise WorksheetConfigError(f"The source worksheet '{spec.source}' does not exist in the file.")
        key = spec.name.strip().lower()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            raise WorksheetConfigError(f"Two worksheets would be called '{spec.name}'. Names must be unique "
                                       "(Excel ignores upper/lower case).")
    if not any(s.visible for s in layout):
        raise WorksheetConfigError("At least one worksheet must be visible.")


# --------------------------------------------------------------------------- formulas
_STRING = re.compile(r'"(?:[^"]|"")*"')
_QUOTED = re.compile(r"'((?:[^']|'')+)'!")
_PLAIN = re.compile(r"(?<![\w.'])([A-Za-z_][\w.]*)!")
_SIMPLE = re.compile(r"^[A-Za-z_][\w.]*$")
_REF_TAIL = re.compile(r"[$A-Za-z0-9_:.]+")


def _quote(name: str) -> str:
    return name if _SIMPLE.match(name) and not re.match(r"^[A-Za-z]{1,3}\d+$", name) else "'" + name.replace("'", "''") + "'"


def _sheet_refs(formula: str):
    """Yield (start, end_of_prefix, sheet_name) for every sheet prefix outside string literals."""
    pos, literals = 0, [(m.start(), m.end()) for m in _STRING.finditer(formula)]

    def inside(i: int) -> bool:
        return any(a <= i < b for a, b in literals)

    found = []
    for rx, unq in ((_QUOTED, True), (_PLAIN, False)):
        for m in rx.finditer(formula):
            if not inside(m.start()):
                name = m.group(1).replace("''", "'") if unq else m.group(1)
                found.append((m.start(), m.end(), name))
    found.sort()
    return found


def rewrite_formula(formula: str, renames: dict[str, str], deleted: set[str]) -> tuple[str, int]:
    """Update sheet references: renamed sheets get the new name, deleted sheets become #REF!.
    Returns (new formula, number of references that pointed at a deleted sheet)."""
    if not isinstance(formula, str) or "!" not in formula:
        return formula, 0
    low_ren = {k.lower(): v for k, v in renames.items()}
    low_del = {d.lower() for d in deleted}
    out, last, gone = [], 0, 0
    for start, end, name in _sheet_refs(formula):
        if start < last:
            continue
        if name.lower() in low_del:
            tail = _REF_TAIL.match(formula, end)
            stop = tail.end() if tail else end
            out += [formula[last:start], "#REF!"]
            last, gone = stop, gone + 1
        elif name.lower() in low_ren:
            out += [formula[last:start], _quote(low_ren[name.lower()]) + "!"]
            last = end
    out.append(formula[last:])
    return "".join(out), gone


# --------------------------------------------------------------------------- plan types
@dataclass
class PlannedSheet:
    position: int
    name: str
    source: str
    change: str            # Unchanged | Renamed | Moved | Copy | Hidden | combinations
    rows: int | None
    visible: bool


@dataclass
class WorksheetPlan:
    source: Path
    options: WorksheetOptions
    output_path: Path
    sheets: list[PlannedSheet]
    removed: list[str]
    warnings: list[str] = field(default_factory=list)
    conflict: bool = False
    changed: bool = True
    merge_plan: me.MergePlan | None = None
    source_size: int = 0
    source_mtime: float = 0.0

    def release(self) -> None:
        if self.merge_plan is not None:
            self.merge_plan.release()

    def summary(self) -> str:
        if self.merge_plan is not None:
            return self.merge_plan.summary()
        return (f"{len(self.sheets)} worksheet(s) in the new workbook • {len(self.removed)} removed → "
                f"{self.output_path}")

    def to_rows(self) -> list[dict]:
        rows = [{"#": s.position, "name": s.name, "source": s.source, "change": s.change,
                 "rows": f"{s.rows:,}" if s.rows is not None else "", "visible": "Yes" if s.visible else "Hidden"}
                for s in self.sheets]
        rows += [{"#": "", "name": r, "source": r, "change": "Removed", "rows": "", "visible": ""}
                 for r in self.removed]
        return rows


@dataclass
class WorksheetResult:
    path: str
    sheets: list[str]
    warnings: list[str]


# --------------------------------------------------------------------------- planning
def _inspect_parts(path: Path) -> list[str]:
    """Workbook parts that openpyxl cannot carry over."""
    notes = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return notes
    if any(n.startswith("xl/charts/") for n in names):
        notes.append("charts")
    if any(n.startswith("xl/pivotTables/") or n.startswith("xl/pivotCache/") for n in names):
        notes.append("pivot tables")
    if any(n.startswith("xl/slicers/") for n in names):
        notes.append("slicers")
    if any(n.startswith("xl/drawings/") and "chart" not in n and n.endswith(".xml") for n in names):
        notes.append("shapes/images")
    if any("externalLinks" in n for n in names):
        notes.append("external links")
    return notes


def plan_worksheets(source: str | Path, options: WorksheetOptions, ctx: JobContext | None = None) -> WorksheetPlan:
    ctx = ctx or JobContext()
    try:
        src = validate_source(source)
    except FileReadError as exc:
        raise WorksheetConfigError(str(exc)) from exc
    kind = file_kind(src)
    o = WorksheetOptions.from_dict(options.to_dict())
    if o.mode not in MODES:
        raise WorksheetConfigError("Unknown worksheet operation.")
    if o.overwrite not in POLICIES:
        raise WorksheetConfigError("The overwrite option must be rename, overwrite or error.")
    if not str(o.output_dir).strip():
        raise WorksheetConfigError("Choose an output folder.")
    if kind == "zip":
        raise WorksheetConfigError("Extract the ZIP first: this works on one workbook at a time.")
    st = src.stat()
    out_dir = Path(o.output_dir).expanduser()
    if out_dir.exists() and not out_dir.is_dir():
        raise WorksheetConfigError(f"The output location is a file, not a folder: {out_dir}")
    try:
        infos = list_sheets(src)
    except FileReadError as exc:
        raise WorksheetConfigError(str(exc)) from exc
    if o.mode == "combine":
        return _plan_combine(src, o, infos, out_dir, st, ctx)

    if kind not in ("xlsx", "xlsm"):
        raise WorksheetConfigError("Renaming, copying, deleting and reordering worksheets works on .xlsx/.xlsm "
                                   "files. Save the file as .xlsx first (or use Combine, which also reads .xls/CSV).")
    names = [i.name for i in infos]
    layout = o.layout or default_layout(infos)
    for spec in layout:                                    # match source names case-insensitively
        spec.source = next((n for n in names if n.lower() == spec.source.lower()), spec.source)
    validate_layout(layout, names)
    rows_of = {i.name: (max((i.rows or 1) - 1, 0) if i.rows is not None else None) for i in infos}
    first_use: dict[str, int] = {}
    for idx, spec in enumerate(layout):
        first_use.setdefault(spec.source, idx)
    originals = [n for n in names if n in first_use]                       # original order of the kept sheets
    out_order = [sp.source for i, sp in enumerate(layout) if first_use[sp.source] == i]
    sheets: list[PlannedSheet] = []
    for idx, spec in enumerate(layout):
        orig = next(i for i in infos if i.name == spec.source)
        parts = []
        if first_use[spec.source] != idx:
            parts.append("Copy")
        else:
            if spec.name != spec.source:
                parts.append("Renamed")
            if out_order.index(spec.source) != originals.index(spec.source):
                parts.append("Moved")
        if spec.visible != orig.visible:
            parts.append("Hidden" if not spec.visible else "Shown")
        sheets.append(PlannedSheet(idx + 1, spec.name, spec.source, ", ".join(parts) or "Unchanged",
                                   rows_of.get(spec.source), spec.visible))
    removed = [n for n in names if n not in first_use]
    changed = bool(removed) or any(s.change != "Unchanged" for s in sheets)

    warnings: list[str] = []
    lost = _inspect_parts(src)
    if lost:
        warnings.append("This workbook contains " + ", ".join(lost) + ". They cannot be carried over to the new "
                        "file and will be missing; the original is not changed.")
    if kind == "xlsm":
        warnings.append("Macros are kept in the .xlsm output.")
    if st.st_size > 30 * 1024 * 1024:
        warnings.append("This is a large workbook; editing it loads it fully into memory and can take a while.")
    warnings.append("Formulas are kept, but their calculated values are stored only after you open and save the "
                    "new file in Excel.")
    if removed:
        warnings.append(f"{len(removed)} worksheet(s) will not be in the new file: {', '.join(removed[:6])}"
                        f"{' …' if len(removed) > 6 else ''}. Formulas that refer to them become #REF!.")
    if not changed:
        warnings.append("Nothing was changed: the new file would be an identical copy of the workbook.")

    stem = sanitize_filename(o.output_name.strip() or f"{src.stem}_edited")
    target = out_dir / f"{stem}{src.suffix.lower()}"
    conflict = o.overwrite == "error" and target.exists()
    if conflict:
        warnings.append(f"{target.name} already exists and the overwrite option is 'stop'.")
    final = resolve_output_path(target, "rename" if o.overwrite == "error" else o.overwrite, [src])
    return WorksheetPlan(src, o, final, sheets, removed, warnings, conflict, changed, None, st.st_size, st.st_mtime)


def _plan_combine(src: Path, o: WorksheetOptions, infos: list[SheetInfo], out_dir: Path, st, ctx) -> WorksheetPlan:
    names = [i.name for i in infos]
    if o.combine_sheets is None:
        chosen = [i.name for i in infos if i.visible]
    else:
        lowered = {n.lower(): n for n in names}
        chosen = []
        for want in o.combine_sheets:
            hit = lowered.get(str(want).lower())
            if hit is None:
                raise WorksheetConfigError(f"Worksheet '{want}' was not found. Available: {', '.join(names)}")
            chosen.append(hit)
    chosen = list(dict.fromkeys(chosen))
    if len(chosen) < 1:
        raise WorksheetConfigError("Choose at least one worksheet to combine.")
    if len(chosen) < 2:
        raise WorksheetConfigError("Choose at least two worksheets to combine.")
    mo = me.MergeOptions(
        output_dir=o.output_dir, output_name=o.output_name.strip() or f"{sanitize_filename(src.stem)}_combined",
        output_format=o.combine_format, sheet_mode="all", include_hidden=True, match=o.match,
        column_mode=o.column_mode, has_header=o.has_header, add_source_file=False,
        add_source_sheet=o.add_source_sheet, source_sheet_column=o.source_sheet_column,
        overwrite=o.overwrite, sheet_title=o.sheet_title or "Combined")
    try:
        mp = me.plan_merge([me.SourceSpec(str(src), chosen)], mo, ctx)
    except me.MergeConfigError as exc:
        raise WorksheetConfigError(str(exc)) from exc
    sheets = [PlannedSheet(i, s.sheet, s.sheet, "Combined" if s.status == "Included" else "Skipped",
                           s.rows if s.status == "Included" else None, True)
              for i, s in enumerate(mp.sources, start=1)]
    return WorksheetPlan(src, o, mp.output_path, sheets, [], list(mp.warnings), mp.conflict, True, mp,
                         st.st_size, st.st_mtime)


def plan_job(ctx: JobContext, source: str | Path, options: WorksheetOptions) -> JobResult:
    plan = plan_worksheets(source, options, ctx)
    ctx.progress(100, "Plan ready")
    return JobResult(records=len(plan.sheets), summary=plan.summary(), data=plan)


# --------------------------------------------------------------------------- execution
def _apply_layout(src: Path, layout: list[SheetSpec], dest: Path, ctx: JobContext) -> list[str]:
    import openpyxl
    warnings: list[str] = []
    ctx.progress(10, "Opening the workbook…")
    try:
        wb = openpyxl.load_workbook(src, keep_vba=src.suffix.lower() == ".xlsm")
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many types for damaged files
        raise WorksheetError(f"The workbook could not be opened for editing: {exc}") from exc
    originals = {ws.title: ws for ws in wb.worksheets}
    first_use: dict[str, int] = {}
    for i, spec in enumerate(layout):
        first_use.setdefault(spec.source, i)
    renames = {spec.source: spec.name for i, spec in enumerate(layout)
               if first_use[spec.source] == i and spec.name != spec.source}
    deleted = {n for n in originals if n not in first_use}

    ctx.check_cancelled()
    ctx.progress(30, "Copying worksheets…")
    final: list = [None] * len(layout)
    for i, spec in enumerate(layout):
        if first_use[spec.source] == i:
            final[i] = originals[spec.source]
        else:
            final[i] = wb.copy_worksheet(originals[spec.source])      # copies cells, styles, sizes, merges
    for n in deleted:
        wb.remove(originals[n])

    ctx.progress(55, "Updating formulas…")
    ref_gone = 0
    used = {ws for ws in final}
    for ws in used:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, str) and v.startswith("=") and "!" in v:
                    new, gone = rewrite_formula(v, renames, deleted)
                    ref_gone += gone
                    if new != v:
                        cell.value = new
    for name, dn in list(wb.defined_names.items()):
        text = dn.attr_text
        if text and "!" in text:
            new, gone = rewrite_formula("=" + text, renames, deleted)
            ref_gone += gone
            dn.attr_text = new[1:]
    if ref_gone:
        warnings.append(f"{ref_gone} formula reference(s) pointed at deleted worksheets and now show #REF!.")

    ctx.check_cancelled()
    for ws in final:                                                  # two-step rename: names may swap
        t = f"~{uuid.uuid4().hex[:10]}"
        ws.title = t
    for ws, spec in zip(final, layout):
        ws.title = spec.name
        ws.sheet_state = "visible" if spec.visible else "hidden"
    wb._sheets = list(final)
    first_visible = next(i for i, s in enumerate(layout) if s.visible)
    wb.active = first_visible
    for ws in final:
        ws.sheet_view.tabSelected = ws is final[first_visible]
    ctx.progress(75, "Saving…")
    try:
        wb.save(dest)
    except (OSError, ValueError) as exc:
        raise WorksheetError(f"The new workbook could not be saved: {exc}") from exc
    finally:
        wb.close()
    return warnings


def execute_worksheets(ctx: JobContext, plan: WorksheetPlan) -> JobResult:
    o = plan.options
    if plan.conflict:
        raise FileExistsError(f"{plan.output_path.name} already exists.")
    if o.mode == "combine":
        res = me.execute_merge(ctx, plan.merge_plan)
        data = res.data
        return JobResult(records=res.records, output_files=res.output_files,
                         summary=f"Combined {data.sheets_merged} worksheet(s) into {Path(data.path).name} "
                                 f"({res.records:,} rows)",
                         data=WorksheetResult(data.path, [data.path], data.warnings))
    st = plan.source.stat()
    if st.st_size != plan.source_size or st.st_mtime != plan.source_mtime:
        raise WorksheetError("The workbook changed after the plan was made. Create the plan again.")
    layout = o.layout or [SheetSpec(s.source, s.name, s.visible) for s in plan.sheets]
    final = resolve_output_path(plan.output_path, "overwrite" if o.overwrite == "overwrite" else "rename",
                                [plan.source])
    final.parent.mkdir(parents=True, exist_ok=True)
    warnings = list(plan.warnings)
    tmp = final.with_name(f".{final.stem}.{uuid.uuid4().hex[:8]}{final.suffix}")   # keeps the real extension
    try:
        warnings += _apply_layout(plan.source, layout, tmp, ctx)
        ctx.check_cancelled()
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)
    ctx.progress(100, "Done")
    return JobResult(records=len(layout), output_files=[str(final)],
                     summary=f"Created {final.name} with {len(layout)} worksheet(s)",
                     data=WorksheetResult(str(final), [s.name for s in layout], warnings))


def run_worksheets(ctx: JobContext, source: str | Path, options: WorksheetOptions) -> JobResult:
    plan = plan_worksheets(source, options, ctx)
    try:
        return execute_worksheets(ctx, plan)
    finally:
        plan.release()
