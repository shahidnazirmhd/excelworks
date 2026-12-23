"""Paged, searchable, sortable, filterable view over a Polars frame (no Qt imports).

The UI never receives the whole dataset: it asks for `page(offset, limit)` and the engine formats
only those rows. Searching, column filtering and sorting produce a *view order* (an array of
source row numbers); paging then gathers just the requested slice of it.

Semantics
* Search: case-insensitive LITERAL text match; a row matches when ANY searched column contains it.
  Numbers and dates are matched against their text form (e.g. "2024-01" finds January 2024 dates).
* Column filter text: plain text = "contains". Operators: =, !=, >, >=, <, <=, `empty`, `nonempty`.
  Several column filters combine with AND, and with the search.
* Sort: case-insensitive for text, empty values last, stable (ties keep source order).
* Invalid-value rules (`InvalidRule`) only decide which cells are highlighted. They never change data.
* The preview holds the data in memory (as a compact Polars frame) up to `DEFAULT_MAX_ROWS` rows;
  beyond that the preview is truncated and `truncated` is True so the UI can say so. Operations
  themselves always process the full file.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence

import polars as pl

from core.excel_reader import estimate_data_rows, read_table
from core.job import JobContext, JobResult

DEFAULT_MAX_ROWS = 1_000_000
MAX_CELL_DISPLAY = 300
_IX = "__ew_row_ix__"

# kind -> (human label, short badge)
_KIND_LABELS = {
    "int": ("integer", "123"), "float": ("decimal", "1.2"), "text": ("text", "Abc"),
    "date": ("date", "Date"), "datetime": ("date & time", "Date+T"), "time": ("time", "Time"),
    "bool": ("true/false", "T/F"), "duration": ("duration", "Dur"), "other": ("other", "..."),
}


# --------------------------------------------------------------------------- column metadata
@dataclass(frozen=True)
class ColumnInfo:
    name: str
    dtype: str
    kind: str

    @property
    def label(self) -> str:
        return _KIND_LABELS[self.kind][0]

    @property
    def badge(self) -> str:
        return _KIND_LABELS[self.kind][1]

    @property
    def numeric(self) -> bool:
        return self.kind in ("int", "float")


def kind_of(dtype: pl.DataType) -> str:
    if dtype == pl.Boolean:
        return "bool"
    if dtype.is_integer():
        return "int"
    if dtype.is_float() or isinstance(dtype, pl.Decimal):
        return "float"
    if dtype == pl.String or isinstance(dtype, (pl.Categorical, pl.Enum)):
        return "text"
    if dtype == pl.Date:
        return "date"
    if isinstance(dtype, pl.Datetime):
        return "datetime"
    if dtype == pl.Time:
        return "time"
    if isinstance(dtype, pl.Duration):
        return "duration"
    return "other"


def format_value(v: Any, kind: str = "other", max_len: int = MAX_CELL_DISPLAY) -> str:
    """Single-line display text for a cell value."""
    if v is None:
        return ""
    if isinstance(v, bool):
        text = "TRUE" if v else "FALSE"
    elif isinstance(v, float):
        text = "NaN" if math.isnan(v) else ("inf" if v > 0 else "-inf") if math.isinf(v) else format(v, ".15g")
    elif isinstance(v, Decimal):
        text = format(v, "f")
    elif isinstance(v, dt.datetime):
        text = v.isoformat(sep=" ")
    elif isinstance(v, (dt.date, dt.time)):
        text = v.isoformat()
    else:
        text = str(v)
    if "\n" in text or "\r" in text:
        text = text.replace("\r\n", "↵").replace("\n", "↵").replace("\r", "↵")
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


# --------------------------------------------------------------------------- invalid-value rules
@dataclass
class InvalidRule:
    """Marks cells of one column as invalid for highlighting. Build with the class methods."""
    column: str
    message: str
    expr: pl.Expr          # True where the cell is INVALID

    @classmethod
    def empty(cls, column: str, message: str = "Value is required") -> "InvalidRule":
        c = pl.col(column)
        return cls(column, message, c.is_null() | c.cast(pl.String).str.strip_chars().eq(""))

    @classmethod
    def pattern(cls, column: str, regex: str, message: str = "Value does not match the required pattern") -> "InvalidRule":
        c = pl.col(column).cast(pl.String)
        return cls(column, message, c.is_not_null() & ~c.str.contains(regex).fill_null(False))

    @classmethod
    def numeric_range(cls, column: str, minimum: float | None = None, maximum: float | None = None,
                      message: str | None = None) -> "InvalidRule":
        c = pl.col(column).cast(pl.Float64, strict=False)
        bad = pl.lit(False)
        if minimum is not None:
            bad = bad | (c < minimum)
        if maximum is not None:
            bad = bad | (c > maximum)
        text = message or f"Value must be between {minimum if minimum is not None else '-inf'} and " \
                          f"{maximum if maximum is not None else 'inf'}"
        return cls(column, text, bad.fill_null(False))

    @classmethod
    def not_numeric(cls, column: str, message: str = "Value is not a number") -> "InvalidRule":
        raw = pl.col(column)
        return cls(column, message, raw.is_not_null() & raw.cast(pl.String).str.strip_chars()
                   .cast(pl.Float64, strict=False).is_null())

    @classmethod
    def custom(cls, column: str, expr: pl.Expr, message: str) -> "InvalidRule":
        return cls(column, message, expr)


# --------------------------------------------------------------------------- pages
@dataclass
class Page:
    offset: int                                   # position within the current view
    row_ids: list[int]                            # 0-based source row number of each row
    values: list[tuple]                           # raw python values
    text: list[list[str]]                         # formatted display text
    invalid: dict[tuple[int, int], str] = field(default_factory=dict)   # (row in page, column) -> message

    def __len__(self) -> int:
        return len(self.row_ids)


# --------------------------------------------------------------------------- filter parsing
def _as_text(col: str) -> pl.Expr:
    return pl.col(col).cast(pl.String)


_OPS = ("!=", ">=", "<=", "=", ">", "<")


def _parse_operand(info: ColumnInfo, raw: str):
    raw = raw.strip()
    if info.numeric:
        try:
            return float(raw.replace(",", ""))
        except ValueError:
            raise ValueError(f"'{raw}' is not a number (column '{info.name}').") from None
    if info.kind in ("date", "datetime"):
        try:
            value = dt.datetime.fromisoformat(raw) if info.kind == "datetime" else dt.date.fromisoformat(raw)
        except ValueError:
            example = "2024-01-31" if info.kind == "date" else "2024-01-31 14:30:00"
            raise ValueError(f"'{raw}' is not a valid date for column '{info.name}'. Use the form {example}.") from None
        return value
    if info.kind == "bool":
        low = raw.lower()
        if low in ("true", "yes", "1", "t", "y"):
            return True
        if low in ("false", "no", "0", "f", "n"):
            return False
        raise ValueError(f"'{raw}' is not true/false (column '{info.name}').")
    return raw.lower()


def column_filter_expr(info: ColumnInfo, text: str) -> pl.Expr | None:
    """Boolean expression for a column filter, or None for blank text. Raises ValueError if invalid."""
    t = text.strip()
    if not t:
        return None
    col = pl.col(info.name)
    if t.lower() in ("empty", "(empty)", "blank"):
        return col.is_null() | _as_text(info.name).str.strip_chars().eq("")
    if t.lower() in ("nonempty", "(nonempty)", "!empty", "not empty"):
        return col.is_not_null() & _as_text(info.name).str.strip_chars().ne("")
    op = next((o for o in _OPS if t.startswith(o)), None)
    if op is None:
        return _as_text(info.name).str.to_lowercase().str.contains(t.lower(), literal=True).fill_null(False)
    operand = _parse_operand(info, t[len(op):])
    left = col if info.kind != "text" and info.kind != "other" else _as_text(info.name).str.to_lowercase()
    compare = {"=": left == operand, "!=": left != operand, ">": left > operand,
               ">=": left >= operand, "<": left < operand, "<=": left <= operand}[op]
    return compare.fill_null(op == "!=")


# --------------------------------------------------------------------------- engine
class PreviewEngine:
    def __init__(self, df: pl.DataFrame, *, truncated: bool = False, source_rows: int | None = None,
                 warnings: Sequence[str] = (), title: str = ""):
        self._df = df
        self.columns: list[ColumnInfo] = [ColumnInfo(c, str(t), kind_of(t)) for c, t in df.schema.items()]
        self._index = {c.name: i for i, c in enumerate(self.columns)}
        self.truncated = truncated
        self.source_rows = source_rows if source_rows is not None else df.height
        self.warnings = list(warnings)
        self.title = title

        self._search_text = ""
        self._search_columns: list[str] | None = None
        self._filters: dict[str, str] = {}
        self._sort: list[tuple[str, bool]] = []
        self._rules: list[InvalidRule] = []
        self._order: pl.Series | None = None       # source row numbers in view order; None = identity
        self._invalid_rows: int | None = None

    # -- construction ------------------------------------------------------------------
    @classmethod
    def from_frame(cls, df: pl.DataFrame, **kw) -> "PreviewEngine":
        return cls(df, **kw)

    @classmethod
    def from_file(cls, path: str | Path, sheet: str | None = None, *, max_rows: int = DEFAULT_MAX_ROWS,
                  ctx: JobContext | None = None) -> "PreviewEngine":
        warnings: list[str] = []
        df = read_table(path, sheet, max_rows=max_rows + 1, ctx=ctx, warnings=warnings)
        truncated = df.height > max_rows
        source_rows = estimate_data_rows(path, sheet) if truncated else df.height
        if truncated:
            df = df.head(max_rows)
        return cls(df, truncated=truncated, source_rows=source_rows, warnings=warnings, title=Path(path).name)

    # -- sizes -------------------------------------------------------------------------
    @property
    def total_rows(self) -> int:
        return self._df.height

    @property
    def row_count(self) -> int:
        return self.total_rows if self._order is None else self._order.len()

    @property
    def column_count(self) -> int:
        return len(self.columns)

    @property
    def is_filtered(self) -> bool:
        return bool(self._search_text or self._filters)

    @property
    def search_text(self) -> str:
        return self._search_text

    @property
    def filters(self) -> dict[str, str]:
        return dict(self._filters)

    @property
    def sort_keys(self) -> list[tuple[str, bool]]:
        return list(self._sort)

    def column_index(self, name: str) -> int:
        try:
            return self._index[name]
        except KeyError:
            raise ValueError(f"Unknown column: {name}") from None

    # -- search / filter / sort ---------------------------------------------------------
    def set_search(self, text: str, columns: Iterable[str] | None = None) -> None:
        self._search_text = text.strip()
        self._search_columns = None if columns is None else [c for c in columns if c in self._index]
        self._recompute()

    def set_column_filter(self, column: str, text: str) -> None:
        """Set (or, with blank text, remove) the filter of a column. Raises ValueError for bad input."""
        info = self.columns[self.column_index(column)]
        text = text.strip()
        if text:
            column_filter_expr(info, text)          # validate before changing any state
            self._filters[column] = text
        else:
            self._filters.pop(column, None)
        self._recompute()

    def clear_filters(self) -> None:
        self._search_text = ""
        self._filters.clear()
        self._recompute()

    def set_sort(self, keys: Sequence[tuple[str, bool]] | None) -> None:
        """keys: [(column, descending), ...]; None or [] clears sorting."""
        keys = list(keys or [])
        for name, _ in keys:
            self.column_index(name)
        self._sort = keys
        self._recompute()

    def _mask(self) -> pl.Expr | None:
        parts: list[pl.Expr] = []
        if self._search_text:
            needle = self._search_text.lower()
            names = self._search_columns if self._search_columns is not None else [c.name for c in self.columns]
            terms = [_as_text(n).str.to_lowercase().str.contains(needle, literal=True).fill_null(False) for n in names]
            parts.append(pl.any_horizontal(terms) if terms else pl.lit(False))
        for name, text in self._filters.items():
            expr = column_filter_expr(self.columns[self._index[name]], text)
            if expr is not None:
                parts.append(expr)
        if not parts:
            return None
        mask = parts[0]
        for p in parts[1:]:
            mask = mask & p
        return mask

    def _recompute(self) -> None:
        mask = self._mask()
        if mask is None and not self._sort:
            self._order = None
            return
        lf = self._df.lazy().with_row_index(_IX)
        if mask is not None:
            lf = lf.filter(mask)
        if self._sort:
            exprs = []
            for name, _ in self._sort:
                c = pl.col(name)
                exprs.append(c.str.to_lowercase() if self.columns[self._index[name]].kind == "text" else c)
            lf = lf.sort(exprs, descending=[d for _, d in self._sort], nulls_last=True, maintain_order=True)
        self._order = lf.select(_IX).collect().get_column(_IX)

    # -- invalid values ----------------------------------------------------------------
    def set_invalid_rules(self, rules: Sequence[InvalidRule]) -> None:
        for r in rules:
            self.column_index(r.column)
        self._rules = list(rules)
        self._invalid_rows = None

    @property
    def invalid_rules(self) -> list[InvalidRule]:
        return list(self._rules)

    def invalid_row_count(self) -> int:
        """Number of source rows with at least one invalid cell (computed once per rule set)."""
        if not self._rules:
            return 0
        if self._invalid_rows is None:
            any_bad = pl.any_horizontal([r.expr.fill_null(False) for r in self._rules])
            self._invalid_rows = int(self._df.select(any_bad.sum()).item())
        return self._invalid_rows

    # -- data access -------------------------------------------------------------------
    def _slice(self, offset: int, limit: int) -> tuple[pl.DataFrame, list[int]]:
        offset = max(0, offset)
        limit = max(0, min(limit, self.row_count - offset))
        if limit == 0:
            return self._df.clear(), []
        if self._order is None:
            return self._df.slice(offset, limit), list(range(offset, offset + limit))
        idx = self._order.slice(offset, limit)
        return self._df.select(pl.all().gather(idx)), idx.to_list()

    def row_ids(self, offset: int, limit: int) -> list[int]:
        offset = max(0, offset)
        limit = max(0, min(limit, self.row_count - offset))
        if self._order is None:
            return list(range(offset, offset + limit))
        return self._order.slice(offset, limit).to_list()

    def page(self, offset: int, limit: int) -> Page:
        sub, ids = self._slice(offset, limit)
        rows = sub.rows()
        kinds = [c.kind for c in self.columns]
        text = [[format_value(v, k) for v, k in zip(row, kinds)] for row in rows]
        invalid: dict[tuple[int, int], str] = {}
        if self._rules and rows:
            flags = sub.select([r.expr.fill_null(False).alias(f"r{i}") for i, r in enumerate(self._rules)])
            for i, rule in enumerate(self._rules):
                col = self._index[rule.column]
                for r, bad in enumerate(flags.get_column(f"r{i}").to_list()):
                    if bad:
                        invalid.setdefault((r, col), rule.message)
        return Page(max(0, offset), ids, rows, text, invalid)

    def rows_for_ids(self, ids: Iterable[int]) -> pl.DataFrame:
        """Full-fidelity rows for source row numbers (kept in ascending source order)."""
        wanted = sorted({i for i in ids if 0 <= i < self.total_rows})
        return self._df.select(pl.all().gather(wanted))

    def view_frame(self) -> pl.DataFrame:
        """The current view (after search/filter/sort) as a frame. Not copied when unfiltered."""
        if self._order is None:
            return self._df
        return self._df.select(pl.all().gather(self._order))

    def suggested_width(self, column: int, sample_rows: int = 100) -> int:
        """Initial column width in pixels, from the header and the first rows."""
        info = self.columns[column]
        longest = max(len(info.name), len(info.label))
        sub = self._df.get_column(info.name).head(sample_rows).to_list()
        for v in sub:
            longest = max(longest, len(format_value(v, info.kind, 60)))
        return int(min(max(longest * 8 + 28, 80), 360))


# --------------------------------------------------------------------------- job entry point
def load_preview(ctx: JobContext, path: str | Path, sheet: str | None = None,
                 max_rows: int = DEFAULT_MAX_ROWS) -> JobResult:
    """Background-job function: read a file/sheet into a PreviewEngine (`result.data`)."""
    ctx.progress(5, f"Reading {Path(path).name}…")
    engine = PreviewEngine.from_file(path, sheet, max_rows=max_rows, ctx=ctx)
    ctx.progress(100, "Preview ready")
    note = f" (first {max_rows:,} of about {engine.source_rows:,} rows)" if engine.truncated else ""
    return JobResult(records=engine.total_rows, summary=f"Preview of {engine.title}{note}", data=engine)
