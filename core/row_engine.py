"""Row Operations (no Qt imports): delete, insert, move and reverse rows of one worksheet.

ALL row numbers are the row numbers you see in Excel for the ORIGINAL file (the header is row 1 when the sheet has
one, so the first data row is row 2). Order of work:
  1. delete rows (`delete_rows`: "2-5, 9, 20-" - an open end means "to the last row") and, optionally, blank rows
  2. move rows (`moves`: rows go BEFORE another original row, or to the end), in the order given
  3. insert blank rows (`inserts`: before an original row; one past the last row appends at the end)
  4. reverse the whole result (`reverse`)
A row that is deleted cannot be used as a move/insert position and the header cannot be touched. Inserted rows are
empty. The plan lists where every row ends up (New Row ← Original Row) and writes nothing; a plan that changes
nothing, or that would delete every row, is rejected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import polars as pl

from core import table_ops as t
from core.job import JobContext, JobResult

TableOpConfigError = t.TableOpConfigError
MAX_MAP_ROWS = 5000


class RowConfigError(t.TableOpConfigError):
    pass


@dataclass
class InsertSpec:
    before_row: int
    count: int = 1


@dataclass
class MoveSpec:
    rows: str
    before_row: int | None = None        # None = move to the end


@dataclass
class RowOptions(t.CommonOptions):
    delete_rows: str = ""
    delete_blank: bool = False
    moves: list[MoveSpec] = field(default_factory=list)
    inserts: list[InsertSpec] = field(default_factory=list)
    reverse: bool = False

    @classmethod
    def _convert(cls, d: dict) -> dict:
        d["moves"] = [m if isinstance(m, MoveSpec) else MoveSpec(**m) for m in d.get("moves", [])]
        d["inserts"] = [i if isinstance(i, InsertSpec) else InsertSpec(**i) for i in d.get("inserts", [])]
        return d


# --------------------------------------------------------------------------- parsing
_RANGE = re.compile(r"^\s*(\d+)\s*(?:(-)\s*(\d*))?\s*$")


def parse_ranges(text: str, first: int, last: int) -> list[int]:
    """'2-5, 9, 20-' → sorted unique 0-based data indices. `first`/`last` are the first and last data row numbers."""
    out: set[int] = set()
    for part in re.split(r"[,;\n]+", text or ""):
        if not part.strip():
            continue
        m = _RANGE.match(part)
        if not m:
            raise RowConfigError(f"'{part.strip()}' is not a valid row or range. Use for example 2-5, 9, 20-")
        a = int(m.group(1))
        b = a if not m.group(2) else (int(m.group(3)) if m.group(3) else last)
        if b < a:
            raise RowConfigError(f"The range '{part.strip()}' runs backwards. Write the smaller number first.")
        for n in (a, b):
            if n < first:
                raise RowConfigError(f"Row {n} is the header row or above the data. The first data row is {first}.")
            if n > last:
                raise RowConfigError(f"Row {n} does not exist: the data ends at row {last}.")
        out.update(range(a - first, b - first + 1))
    return sorted(out)


def parse_inserts(text: str) -> list[InsertSpec]:
    """One per line: '5' (one blank row before row 5) or '5:3' (three blank rows before row 5)."""
    specs = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        m = re.match(r"^\s*(\d+)\s*(?::\s*(\d+))?\s*$", line)
        if not m:
            raise RowConfigError(f"'{line.strip()}' is not valid. Write the row number, or row:count, e.g. 5:3")
        specs.append(InsertSpec(int(m.group(1)), int(m.group(2) or 1)))
    return specs


def parse_moves(text: str) -> list[MoveSpec]:
    """One per line: '5-7 > 2' (rows 5 to 7 go before row 2) or '5-7 > end'."""
    specs = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        m = re.match(r"^\s*([\d\s,;\-]+?)\s*>\s*(\d+|end)\s*$", line, re.I)
        if not m:
            raise RowConfigError(f"'{line.strip()}' is not valid. Write rows > before-row, e.g. 5-7 > 2 or 3 > end")
        specs.append(MoveSpec(m.group(1).strip(), None if m.group(2).lower() == "end" else int(m.group(2))))
    return specs


# --------------------------------------------------------------------------- operation
def _blank_rows(frame: pl.DataFrame) -> list[int]:
    if frame.width == 0:
        return []
    cells = [(pl.col(c).is_null() | (pl.col(c).cast(pl.String).str.strip_chars() == "")) for c in frame.columns]
    mask = frame.select(pl.all_horizontal(cells).alias("b"))["b"]
    return [i for i, v in enumerate(mask.to_list()) if v]


def arrange(frame: pl.DataFrame, o: RowOptions) -> tuple[list[int], dict[str, int], set[int]]:
    """New row order as original indices (-1 = inserted blank row), counts, and the set of moved indices."""
    n = frame.height
    first = 2 if o.has_header else 1
    last = n - 1 + first
    counts = {"deleted": 0, "blank": 0, "moved": 0, "inserted": 0}
    deleted = set(parse_ranges(o.delete_rows, first, last)) if n else set()
    counts["deleted"] = len(deleted)
    if o.delete_blank:
        blanks = set(_blank_rows(frame)) - deleted
        counts["blank"] = len(blanks)
        deleted |= blanks
    if n and len(deleted) >= n:
        raise RowConfigError("Every row would be deleted. Keep at least one row.")
    idx = [i for i in range(n) if i not in deleted]
    moved: set[int] = set()

    def anchor_index(row: int | None, what: str) -> int | None:
        if row is None or row == last + 1:
            return None
        if row < first or row > last + 1:
            raise RowConfigError(f"{what}: row {row} is outside the data (rows {first} to {last}; use {last + 1} "
                                 "or 'end' for the end).")
        return row - first

    for mv in o.moves:
        block = parse_ranges(mv.rows, first, last)
        if not block:
            raise RowConfigError("A move needs the rows to move.")
        gone = [b for b in block if b in deleted]
        if gone:
            raise RowConfigError(f"Row {gone[0] + first} is deleted, so it cannot be moved.")
        anchor = anchor_index(mv.before_row, "Move")
        if anchor is not None:
            if anchor in block:
                raise RowConfigError(f"Rows {mv.rows} cannot be moved before one of themselves (row {anchor + first}).")
            if anchor in deleted:
                raise RowConfigError(f"Row {anchor + first} is deleted, so rows cannot be moved before it.")
        rest = [i for i in idx if i not in set(block)]
        pos = len(rest) if anchor is None else rest.index(anchor)
        idx = rest[:pos] + block + rest[pos:]
        moved.update(block)
        counts["moved"] += len(block)
    for ins in o.inserts:
        if ins.count < 1:
            raise RowConfigError("The number of blank rows to insert must be at least 1.")
        anchor = anchor_index(ins.before_row, "Insert")
        if anchor is not None and anchor in deleted:
            raise RowConfigError(f"Row {anchor + first} is deleted, so rows cannot be inserted before it.")
        pos = len(idx) if anchor is None else idx.index(anchor)
        idx = idx[:pos] + [-1] * ins.count + idx[pos:]
        counts["inserted"] += ins.count
    if o.reverse:
        idx.reverse()
    return idx, counts, moved


def apply_rows(frame: pl.DataFrame, o: RowOptions):
    idx, counts, moved = arrange(frame, o)
    result = frame.select(pl.all().gather(pl.Series([None if i < 0 else i for i in idx], dtype=pl.UInt32)))
    changed = idx != list(range(frame.height))
    return result, idx, counts, moved, changed


def _row_map(idx: list[int], moved: set[int], first: int) -> pl.DataFrame:
    head = idx[:MAX_MAP_ROWS]
    return pl.DataFrame({
        "New Row": list(range(first, first + len(head))),
        "Original Row": [None if i < 0 else i + first for i in head],
        "Change": ["Inserted blank row" if i < 0 else ("Moved" if i in moved else "Kept") for i in head],
    }, schema={"New Row": pl.Int64, "Original Row": pl.Int64, "Change": pl.String})


def _build_factory(src: Path, o: RowOptions):
    def build(ctx: JobContext) -> t.Built:
        warnings: list[str] = []
        st = t.open_source(src, o, ctx, warnings, sheet=o.sheet, keep_others=o.keep_other_sheets)
        if st.frame.height == 0:
            raise RowConfigError("The worksheet has no data rows.")
        ctx.progress(55, "Arranging rows…")
        result, idx, counts, moved, changed = apply_rows(st.frame, o)
        ctx.check_cancelled()
        stats = []
        if counts["deleted"]:
            stats.append({"change": "Deleted", "rows": f"{counts['deleted']:,}", "detail": o.delete_rows.strip()})
        if counts["blank"]:
            stats.append({"change": "Blank rows deleted", "rows": f"{counts['blank']:,}", "detail": "all cells empty"})
        if counts["moved"]:
            stats.append({"change": "Moved", "rows": f"{counts['moved']:,}",
                          "detail": "; ".join(f"{m.rows} → before {m.before_row or 'end'}" for m in o.moves)})
        if counts["inserted"]:
            stats.append({"change": "Blank rows inserted", "rows": f"{counts['inserted']:,}",
                          "detail": "; ".join(f"{i.count} before {i.before_row}" for i in o.inserts)})
        if o.reverse:
            stats.append({"change": "Order reversed", "rows": f"{len(idx):,}", "detail": "whole result"})
        summary = (f"{st.frame.height:,} → {result.height:,} row(s) • {counts['deleted'] + counts['blank']:,} deleted, "
                   f"{counts['moved']:,} moved, {counts['inserted']:,} inserted"
                   + (", reversed" if o.reverse else ""))
        detail = _row_map(idx, moved, 2 if o.has_header else 1)
        if len(idx) > MAX_MAP_ROWS:
            warnings.append(f"The row map shows the first {MAX_MAP_ROWS:,} rows; all rows are processed.")
        return t.Built(result, st.frame, st.sheet, st.names, st.others, st.frame.height, st.frame.width, changed,
                       stats, warnings, summary, detail)
    return build


def plan_rows(source: str | Path, options: RowOptions, ctx: JobContext | None = None) -> t.TablePlan:
    ctx = ctx or JobContext()
    src = t.check_source(source)
    o = RowOptions.from_dict(options.to_dict())
    t.validate_common(o)
    return t.make_plan("rows", "rows", [src], o, _build_factory(src, o), ctx,
                       "Nothing would change with these settings. Add rows to delete, move or insert, or reverse.")


def plan_job(ctx: JobContext, source: str | Path, options: RowOptions) -> JobResult:
    return t.plan_result(plan_rows(source, options, ctx), ctx)


execute_job = t.execute_plan


def run_rows(ctx: JobContext, source: str | Path, options: RowOptions) -> JobResult:
    plan = plan_rows(source, options, ctx)
    try:
        return t.execute_plan(ctx, plan)
    finally:
        plan.release()
