"""Column Operations (no Qt imports): add, remove, rename and reorder the columns of one worksheet.

The result is described declaratively by a LAYOUT: the ordered list of output columns.
  * a column that is not in the layout is removed;
  * a different `name` than its `source` renames it; a different position reorders it;
  * new columns come from these kinds:
      blank       empty column
      fixed       the same text in every row (`value`)
      copy        a copy of another column (`source`)
      row_number  1, 2, 3 … (`value` = first number, default 1)
      join        several columns (`sources`) joined with `separator` (empty cells are skipped)
Source column names are matched ignoring case and surrounding spaces. Output names must be unique (ignoring case)
and not empty. `layout_from_changes()` builds a layout from simple rename/delete/order/add instructions.
The plan writes nothing; if the layout equals the current columns, Export stays disabled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult

KINDS = ("existing", "blank", "fixed", "copy", "row_number", "join")
TableOpConfigError = t.TableOpConfigError


class ColumnConfigError(t.TableOpConfigError):
    pass


@dataclass
class ColumnSpec:
    name: str
    kind: str = "existing"
    source: str = ""                  # existing / copy
    value: str = ""                   # fixed text, or first number for row_number
    sources: list[str] = field(default_factory=list)       # join
    separator: str = " "              # join


@dataclass
class ColumnOptions(t.CommonOptions):
    layout: list[ColumnSpec] = field(default_factory=list)

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["layout"] = [c if isinstance(c, ColumnSpec) else ColumnSpec(**c) for c in d.get("layout", [])]
        return d


def identity_layout(columns: list[str]) -> list[ColumnSpec]:
    return [ColumnSpec(c, "existing", c) for c in columns]


def layout_from_changes(columns: list[str], *, rename: dict[str, str] | None = None, delete: list[str] | None = None,
                        order: list[str] | None = None, add: list[tuple[int | None, ColumnSpec]] | None = None
                        ) -> list[ColumnSpec]:
    """Start from the current columns, then delete, rename, reorder (`order` = new first columns, the rest follow
    in their old order) and add new columns at a position (None = at the end)."""
    low = {c.strip().lower(): c for c in columns}

    def real(name: str) -> str:
        hit = low.get(str(name).strip().lower())
        if hit is None:
            raise ColumnConfigError(f"Column '{name}' was not found. Available columns: {', '.join(columns)}")
        return hit

    gone = {real(c) for c in (delete or [])}
    new_names = {real(k): v for k, v in (rename or {}).items()}
    keep = [c for c in columns if c not in gone]
    if order:
        first = [real(c) for c in order if real(c) not in gone]
        keep = first + [c for c in keep if c not in first]
    layout = [ColumnSpec(new_names.get(c, c), "existing", c) for c in keep]
    for pos, spec in add or []:
        layout.insert(len(layout) if pos is None else max(0, min(pos, len(layout))), spec)
    return layout


def validate_layout(layout: list[ColumnSpec], columns: list[str]) -> list[ColumnSpec]:
    if not layout:
        raise ColumnConfigError("The result must keep or add at least one column.")
    low = {c.strip().lower(): c for c in columns}
    seen: dict[str, int] = {}
    out: list[ColumnSpec] = []
    for i, c in enumerate(layout, start=1):
        spec = ColumnSpec(**c.__dict__) if isinstance(c, ColumnSpec) else c
        spec.name = str(spec.name).strip()
        if spec.kind not in KINDS:
            raise ColumnConfigError(f"Unknown column kind '{spec.kind}'.")
        if not spec.name:
            raise ColumnConfigError(f"Column {i} has no name. Give every column a name.")
        key = spec.name.lower()
        if key in seen:
            raise ColumnConfigError(f"The name '{spec.name}' is used twice (columns {seen[key]} and {i}). "
                                    "Column names must be unique.")
        seen[key] = i

        def real(name: str) -> str:
            hit = low.get(str(name).strip().lower())
            if hit is None:
                raise ColumnConfigError(f"Column '{name}' was not found. Available columns: {', '.join(columns)}")
            return hit

        if spec.kind in ("existing", "copy"):
            spec.source = real(spec.source or spec.name)
        elif spec.kind == "join":
            if not spec.sources:
                raise ColumnConfigError(f"Column '{spec.name}': choose the columns to join.")
            spec.sources = [real(s) for s in spec.sources]
        elif spec.kind == "row_number":
            try:
                int(str(spec.value).strip() or "1")
            except ValueError as exc:
                raise ColumnConfigError(f"Column '{spec.name}': the first number must be a whole number.") from exc
        out.append(spec)
    return out


def _expr(spec: ColumnSpec) -> pl.Expr:
    if spec.kind in ("existing", "copy"):
        return pl.col(spec.source).alias(spec.name)
    if spec.kind == "blank":
        return pl.lit(None, dtype=pl.String).alias(spec.name)
    if spec.kind == "fixed":
        return pl.lit(spec.value, dtype=pl.String).alias(spec.name)
    if spec.kind == "row_number":
        return (pl.int_range(pl.len(), dtype=pl.Int64) + int(str(spec.value).strip() or "1")).alias(spec.name)
    return pl.concat_str([pl.col(c).cast(pl.String) for c in spec.sources], separator=spec.separator,
                         ignore_nulls=True).alias(spec.name)


def _describe(spec: ColumnSpec) -> tuple[str, str]:
    if spec.kind == "existing":
        return ("Kept", "") if spec.name == spec.source else ("Renamed", f"was '{spec.source}'")
    return {"blank": ("Added", "empty column"), "fixed": ("Added", f"fixed text '{spec.value}'"),
            "copy": ("Added", f"copy of '{spec.source}'"),
            "row_number": ("Added", f"row numbers from {str(spec.value).strip() or '1'}"),
            "join": ("Added", f"{' + '.join(spec.sources)} joined with '{spec.separator}'")}[spec.kind]


def apply_layout(frame: pl.DataFrame, layout: list[ColumnSpec]) -> tuple[pl.DataFrame, bool, list[dict]]:
    specs = validate_layout(layout, frame.columns)
    result = frame.select([_expr(s) for s in specs])
    if frame.height == 0:
        result = result.head(0)
    identity = [(s.kind, s.source, s.name) for s in specs] == [("existing", c, c) for c in frame.columns]
    stats = []
    for i, s in enumerate(specs, start=1):
        action, detail = _describe(s)
        stats.append({"#": i, "name": s.name, "action": action, "detail": detail})
    used = {s.source for s in specs if s.kind == "existing"}
    for c in frame.columns:
        if c not in used:
            stats.append({"#": "—", "name": c, "action": "Removed", "detail": ""})
    # moved columns: kept columns whose relative order changed are visible from the # column
    return result, not identity, stats


def _build_factory(src: Path, o: ColumnOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        ctx.progress(55, "Building the new column layout…")
        layout = o.layout or identity_layout(st.frame.columns)
        result, changed, stats, = apply_layout(st.frame, layout)
        added = sum(1 for s in stats if s["action"] == "Added")
        removed = sum(1 for s in stats if s["action"] == "Removed")
        renamed = sum(1 for s in stats if s["action"] == "Renamed")
        notes = []
        if any(s.kind == "fixed" for s in layout):
            notes.append("Fixed-text columns are text, even when the value looks like a number.")
        summary = (f"{st.frame.width} → {result.width} column(s) • {added} added, {removed} removed, "
                   f"{renamed} renamed")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings + notes, summary)
    return build


def plan_columns(source: str | Path, options: ColumnOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = ColumnOptions.from_dict(options.to_dict())
    t.validate_common(o)
    return t.make_plan("columns", "columns", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change: the column layout is the same as the file's.")


def plan_job(ctx: JobContext, source: str | Path, options: ColumnOptions) -> JobResult:
    return t.plan_result(plan_columns(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_columns(ctx: JobContext, source: str | Path, options: ColumnOptions) -> JobResult:
    plan = plan_columns(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
