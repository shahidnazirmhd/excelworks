"""Reading XLSX / XLSM / XLS / CSV / TSV / TXT / ZIP into Polars frames.

Design
* Every format is exposed as a *row iterator*; `iter_chunks()` turns rows into typed Polars
  chunks, so memory stays bounded for streaming consumers (e.g. split by row count).
* XLSX is read with openpyxl in read-only (streaming) mode with cached formula values.
  Formulas are therefore returned as their last-saved results.
* CSV/TSV/TXT use the stdlib `csv` module (encoding and delimiter detected). Text is only converted
  to numbers/dates when it is lossless: values with leading zeros ("00123") stay text.
* Columns that mix Python types (e.g. numbers and text) become text rather than letting a
  dataframe library guess and silently corrupt values.
"""
from __future__ import annotations

import codecs
import csv
import datetime as dt
import logging
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

import polars as pl

from core import limits
from core.file_manager import FileSafetyError, extract_zip
from core.job import JobContext

log = logging.getLogger(__name__)

KIND_BY_EXT = {".xlsx": "xlsx", ".xlsm": "xlsm", ".xls": "xls", ".csv": "csv", ".tsv": "tsv",
               ".txt": "txt", ".zip": "zip"}
EXCEL_KINDS = ("xlsx", "xlsm", "xls")
TEXT_KINDS = ("csv", "tsv", "txt")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class FileReadError(Exception):
    """A file could not be read. The message is written for end users."""


class MemoryLimitError(FileReadError):
    """The file is too large to be held in memory at once on this computer."""


@dataclass
class SheetInfo:
    name: str
    rows: int | None = None       # used rows including the header (an estimate for XLSX/CSV)
    columns: int | None = None
    visible: bool = True


@dataclass
class SourceFile:
    path: Path
    display_name: str   # original name (for ZIP members: the member name)


# --------------------------------------------------------------------------- validation
def file_kind(path: str | Path) -> str:
    kind = KIND_BY_EXT.get(Path(path).suffix.lower())
    if not kind:
        raise FileReadError(f"Unsupported file type: {Path(path).suffix or '(no extension)'}")
    return kind


def validate_source(path: str | Path) -> Path:
    """Check that a file exists, is readable and looks like what its extension claims."""
    p = Path(path)
    kind = file_kind(p)
    if not p.exists():
        raise FileReadError(f"File not found: {p.name}")
    if not p.is_file():
        raise FileReadError(f"Not a file: {p.name}")
    try:
        size = p.stat().st_size
        with p.open("rb") as fh:
            head = fh.read(8)
    except PermissionError as exc:
        raise FileReadError(f"Access denied: {p.name}. Is it locked by another program?") from exc
    except OSError as exc:
        raise FileReadError(f"Cannot read {p.name}: {exc.strerror or exc}") from exc
    if size == 0:
        raise FileReadError(f"{p.name} is empty (0 bytes).")
    if kind in ("xlsx", "xlsm"):
        if head.startswith(_OLE_MAGIC):
            raise FileReadError(f"{p.name} is password-protected or encrypted. Remove the password in Excel first.")
        if not zipfile.is_zipfile(p):
            raise FileReadError(f"{p.name} is not a valid Excel workbook (damaged, or not really an {kind.upper()} file).")
    elif kind == "xls":
        if head.startswith(b"PK"):
            raise FileReadError(f"{p.name} is an XLSX file with an .xls extension. Rename it to .xlsx.")
        if not head.startswith(_OLE_MAGIC):
            raise FileReadError(f"{p.name} is not a valid legacy Excel (.xls) file.")
    elif kind == "zip" and not zipfile.is_zipfile(p):
        raise FileReadError(f"{p.name} is not a valid ZIP archive.")
    return p


# --------------------------------------------------------------------------- text encoding / delimiter
def detect_encoding(path: str | Path) -> str:
    with open(path, "rb") as fh:
        head = fh.read(1024 * 1024)
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)  # tolerate a cut multibyte tail
        return "utf-8"
    except UnicodeDecodeError:
        return "cp1252"


def detect_delimiter(path: str | Path, encoding: str, kind: str) -> str:
    if kind == "tsv":
        return "\t"
    default = "," if kind == "csv" else "\t"
    try:
        with open(path, "r", encoding=encoding, errors="replace", newline="") as fh:
            lines = [ln for ln in (fh.readline() for _ in range(40)) if ln.strip()]
    except OSError:
        return default
    if not lines:
        return default
    best, best_score = default, 0
    for cand in (",", ";", "\t", "|"):
        counts = [ln.count(cand) for ln in lines]
        if min(counts) == 0:
            continue
        score = sorted(counts)[len(counts) // 2]
        if score > best_score or (score == best_score and cand == default):
            best, best_score = cand, score
    return best if best_score else default


# --------------------------------------------------------------------------- row iterators
def _csv_rows(path: Path, kind: str, encoding: str | None = None, delimiter: str | None = None) -> Iterator[tuple]:
    encoding = encoding or detect_encoding(path)
    delimiter = delimiter or detect_delimiter(path, encoding, kind)
    csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
    with open(path, "r", encoding=encoding, errors="replace", newline="") as fh:
        for row in csv.reader(fh, delimiter=delimiter):
            yield tuple(None if c == "" else c for c in row)


def _resolve_sheet(names: list[str], wanted: str | None) -> str:
    if not names:
        raise FileReadError("The workbook contains no worksheets.")
    if wanted is None or wanted == "":
        return names[0]
    if wanted in names:
        return wanted
    lowered = {n.lower(): n for n in names}
    if wanted.lower() in lowered:
        return lowered[wanted.lower()]
    raise FileReadError(f"Worksheet '{wanted}' was not found. Available worksheets: {', '.join(names)}")


def _open_xlsx(path: Path):
    import openpyxl
    from openpyxl.utils.exceptions import InvalidFileException
    try:
        return openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    except (InvalidFileException, zipfile.BadZipFile, KeyError) as exc:
        raise FileReadError(f"{path.name} could not be opened; the workbook appears to be damaged.") from exc
    except PermissionError as exc:
        raise FileReadError(f"Access denied: {path.name}. Is it locked by another program?") from exc


# Optional accelerator: python-calamine (Rust, open source, offline) reads workbooks 5-10x faster than openpyxl.
# It loads a sheet fully into memory, so it is only used when the sheet data is of moderate size; larger workbooks
# stream through openpyxl. Any problem falls back to openpyxl, which also produces the friendly error messages.
FAST_XLSX = True
FAST_XLSX_MAX_BYTES = 150 * 1024 * 1024          # uncompressed worksheet XML


def _fast_ok(path: Path) -> bool:
    if not FAST_XLSX:
        return False
    try:
        import python_calamine  # noqa: F401
        with zipfile.ZipFile(path) as z:
            xml = sum(i.file_size for i in z.infolist() if i.filename.startswith("xl/worksheets/"))
            if xml > FAST_XLSX_MAX_BYTES:
                return False
            # calamine silently blanks formula error cells (#DIV/0!, #N/A ...); those must stay visible
            for info in z.infolist():
                if info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"):
                    tail = b""
                    with z.open(info) as fh:
                        while chunk := fh.read(4 * 1024 * 1024):
                            if b' t="e"' in tail + chunk:
                                return False
                            tail = chunk[-8:]
    except Exception:                                   # noqa: BLE001 - not available / unreadable: use openpyxl
        return False
    return limits.fits(limits.fast_reader_bytes(path), 0.5)


def _norm_cell(v: Any) -> Any:
    t = type(v)
    if t is str:
        return v if v != "" else None
    if t is float:
        return int(v) if v.is_integer() and abs(v) < 1e15 else v
    if t is dt.date:
        return dt.datetime.combine(v, dt.time())
    return v


def _fast_xlsx_rows(path: Path, sheet: str | None) -> Iterator[tuple] | None:
    try:
        from python_calamine import CalamineWorkbook
        wb = CalamineWorkbook.from_path(str(path))
        names = list(wb.sheet_names)
        name = _resolve_sheet(names, sheet)
        data = wb.get_sheet_by_name(name).to_python(skip_empty_area=False)
    except FileReadError:
        raise
    except Exception:                                   # noqa: BLE001
        log.debug("fast reader unavailable for %s, using openpyxl", path.name, exc_info=True)
        return None
    return (tuple([_norm_cell(v) for v in row]) for row in data)


def _xlsx_rows(path: Path, sheet: str | None) -> Iterator[tuple]:
    if _fast_ok(path):
        fast = _fast_xlsx_rows(path, sheet)
        if fast is not None:
            yield from fast
            return
    wb = _open_xlsx(path)
    try:
        ws = wb[_resolve_sheet([w.title for w in wb.worksheets], sheet)]
        ws.reset_dimensions()  # some writers store wrong/missing dimensions; scan what is really there
        for row in ws.iter_rows(values_only=True):
            yield row
    finally:
        wb.close()


def _open_xls(path: Path):
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover
        raise FileReadError("Reading .xls files needs the 'xlrd' package (pip install xlrd).") from exc
    try:
        return xlrd.open_workbook(path, on_demand=True)
    except xlrd.XLRDError as exc:
        text = str(exc)
        if "encrypted" in text.lower():
            raise FileReadError(f"{path.name} is password-protected. Remove the password in Excel first.") from exc
        raise FileReadError(f"{path.name} could not be opened as a legacy Excel file: {text}") from exc


def _xls_cell(cell, datemode: int) -> Any:
    import xlrd
    t, v = cell.ctype, cell.value
    if t in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if t == xlrd.XL_CELL_TEXT:
        return v if v != "" else None
    if t == xlrd.XL_CELL_NUMBER:
        return int(v) if float(v).is_integer() and abs(v) < 1e15 else v
    if t == xlrd.XL_CELL_DATE:
        try:
            value = xlrd.xldate.xldate_as_datetime(v, datemode)
        except (xlrd.xldate.XLDateError, OverflowError, ValueError):
            return v
        return value.time() if 0 <= v < 1 else value
    if t == xlrd.XL_CELL_BOOLEAN:
        return bool(v)
    if t == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(v, "#ERROR")
    return v


def _xls_rows(path: Path, sheet: str | None) -> Iterator[tuple]:
    book = _open_xls(path)
    try:
        ws = book.sheet_by_name(_resolve_sheet(book.sheet_names(), sheet))
        for r in range(ws.nrows):
            yield tuple(_xls_cell(c, book.datemode) for c in ws.row(r))
    finally:
        book.release_resources()


def _row_iter(path: Path, kind: str, sheet: str | None, encoding: str | None = None,
              delimiter: str | None = None) -> Iterator[tuple]:
    if kind in ("xlsx", "xlsm"):
        return _xlsx_rows(path, sheet)
    if kind == "xls":
        return _xls_rows(path, sheet)
    if kind in TEXT_KINDS:
        return _csv_rows(path, kind, encoding, delimiter)
    raise FileReadError("A ZIP archive must be extracted first (see open_sources).")


# --------------------------------------------------------------------------- metadata
def list_sheets(path: str | Path) -> list[SheetInfo]:
    p = validate_source(path)
    kind = file_kind(p)
    if kind in ("xlsx", "xlsm"):
        wb = _open_xlsx(p)
        try:
            return [SheetInfo(ws.title, ws.max_row, ws.max_column, ws.sheet_state == "visible")
                    for ws in wb.worksheets]
        finally:
            wb.close()
    if kind == "xls":
        book = _open_xls(p)
        try:
            return [SheetInfo(s.name, s.nrows, s.ncols, s.visibility == 0)
                    for s in (book.sheet_by_index(i) for i in range(book.nsheets))]
        finally:
            book.release_resources()
    if kind in TEXT_KINDS:
        return [SheetInfo(p.stem[:31] or "Data", _count_lines(p), None)]
    raise FileReadError("Extract the ZIP archive first.")


def _count_lines(path: Path) -> int:
    n, last = 0, b"\n"
    with open(path, "rb") as fh:
        while chunk := fh.read(8 * 1024 * 1024):
            n += chunk.count(b"\n")
            last = chunk[-1:]
    return n + (0 if last == b"\n" else 1)


def estimate_data_rows(path: str | Path, sheet: str | None = None) -> int | None:
    """Cheap estimate of data rows (header excluded). Exact for most CSV files; for XLSX it trusts
    the sheet dimensions, which can include formatted-but-empty rows."""
    try:
        sheets = list_sheets(path)
        name = _resolve_sheet([s.name for s in sheets], sheet) if file_kind(path) not in TEXT_KINDS else sheets[0].name
        info = next(s for s in sheets if s.name == name)
        return max(0, info.rows - 1) if info.rows else None
    except FileReadError:
        return None


def open_sources(path: str | Path, workdir: str | Path) -> list[SourceFile]:
    """Return the files to process: the file itself, or the supported members of a ZIP."""
    p = validate_source(path)
    if file_kind(p) != "zip":
        return [SourceFile(p, p.name)]
    try:
        members = extract_zip(p, workdir)
    except FileSafetyError as exc:
        raise FileReadError(str(exc)) from exc
    if not members:
        raise FileReadError(f"{p.name} contains no supported spreadsheet or text files.")
    return [SourceFile(m, m.name) for m in members]


# --------------------------------------------------------------------------- headers
def _header_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    return re.sub(r"\s+", " ", str(v)).strip()


def normalize_headers(raw: Iterable[Any], warnings: list[str] | None = None) -> list[str]:
    """Blank headers become Column_N; duplicates (case-insensitive) get _2, _3 ... suffixes."""
    names: list[str] = []
    seen: set[str] = set()
    changed: list[str] = []
    for i, v in enumerate(raw, start=1):
        base = _header_text(v)
        if not base:
            base = f"Column_{i}"
            changed.append(base)
        name, n = base, 2
        while name.lower() in seen:
            name = f"{base}_{n}"
            n += 1
        if name != base and base not in changed:
            changed.append(f"{base} -> {name}")
        seen.add(name.lower())
        names.append(name)
    if changed and warnings is not None:
        warnings.append("Blank or duplicate column headers were renamed: " + "; ".join(changed[:8])
                        + (" ..." if len(changed) > 8 else ""))
    return names


# --------------------------------------------------------------------------- typing
_INT_RE = r"^-?(0|[1-9][0-9]{0,14})$"
_FLOAT_RE = r"^-?(0|[1-9][0-9]*)?\.[0-9]+$"
_DATE_RE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_DATETIME_RE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}$"


def _build_series(name: str, values: list[Any]) -> pl.Series:
    """Typed series from Python values; columns of mixed kinds become text (never silently coerced)."""
    kinds = {type(v) for v in values if v is not None}
    try:
        if not kinds:
            return pl.Series(name, values, dtype=pl.String)
        if kinds <= {int, float}:
            return pl.Series(name, values, dtype=pl.Float64 if float in kinds else pl.Int64, strict=False)
        if kinds == {bool}:
            return pl.Series(name, values, dtype=pl.Boolean)
        if kinds == {str}:
            return pl.Series(name, values, dtype=pl.String)
        if kinds <= {dt.datetime}:
            series = pl.Series(name, values, dtype=pl.Datetime("us"))
            # Excel stores dates as datetimes at midnight; a column of only midnights is a date column.
            if series.drop_nulls().dt.time().eq(dt.time(0, 0)).all():
                return series.cast(pl.Date)
            return series
        if kinds == {dt.date}:
            return pl.Series(name, values, dtype=pl.Date)
        if kinds <= {dt.datetime, dt.date}:
            return pl.Series(name, [None if v is None else (v if isinstance(v, dt.datetime)
                                                            else dt.datetime.combine(v, dt.time())) for v in values],
                             dtype=pl.Datetime("us"))
        if kinds == {dt.time}:
            return pl.Series(name, values, dtype=pl.Time)
        if kinds == {dt.timedelta}:
            return pl.Series(name, values, dtype=pl.Duration("us"))
    except (TypeError, ValueError, OverflowError, pl.exceptions.PolarsError):
        pass
    return pl.Series(name, [None if v is None else _to_text(v) for v in values], dtype=pl.String)


def _to_text(v: Any) -> str:
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def infer_text_types(s: pl.Series) -> pl.Series:
    """Convert a text column to int/float/date/datetime ONLY if every value converts losslessly."""
    if s.dtype != pl.String:
        return s
    nn = s.drop_nulls()
    if nn.len() == 0 or not (nn.str.strip_chars() == nn).all():
        return s
    try:
        if nn.str.contains(_INT_RE).all():
            return s.cast(pl.Int64)
        if (nn.str.contains(_INT_RE) | nn.str.contains(_FLOAT_RE)).all():
            return s.cast(pl.Float64)
        if nn.str.contains(_DATE_RE).all():
            return s.str.to_date("%Y-%m-%d", strict=True)
        if nn.str.contains(_DATETIME_RE).all():
            return s.str.replace("T", " ").str.to_datetime("%Y-%m-%d %H:%M:%S", strict=True)
    except pl.exceptions.PolarsError:
        pass
    return s


def _frame(names: list[str], rows: list[tuple], text_source: bool, infer: bool) -> pl.DataFrame:
    width = len(names)
    if not rows:
        return pl.DataFrame({n: pl.Series(n, [], dtype=pl.String) for n in names})
    padded = [r[:width] if len(r) >= width else r + (None,) * (width - len(r)) for r in rows]
    columns = list(zip(*padded))
    series = [_build_series(n, list(col)) for n, col in zip(names, columns)]
    if text_source and infer:
        series = [infer_text_types(s) for s in series]
    return pl.DataFrame(series)


# --------------------------------------------------------------------------- public reading API
def _is_blank(row: tuple) -> bool:
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in row)


def _used_width(row: tuple) -> int:
    for i in range(len(row) - 1, -1, -1):
        v = row[i]
        if not (v is None or (isinstance(v, str) and not v.strip())):
            return i + 1
    return 0


def iter_chunks(path: str | Path, sheet: str | None = None, *, chunk_rows: int = 50_000,
                has_header: bool = True, infer_types: bool = True, ctx: JobContext | None = None,
                warnings: list[str] | None = None, encoding: str | None = None,
                delimiter: str | None = None) -> Iterator[pl.DataFrame]:
    """Stream a sheet/file as Polars frames of at most `chunk_rows` rows.

    `encoding` / `delimiter` override the automatic detection for CSV/TSV/TXT files (ignored for workbooks).

    Always yields at least one frame (possibly empty) so the column names are known. Leading blank
    rows and trailing blank rows are dropped; blank rows in the middle are kept.
    """
    p = validate_source(path)
    kind = file_kind(p)
    text_source = kind in TEXT_KINDS
    rows = _row_iter(p, kind, sheet, encoding, delimiter)
    try:
        it = iter(rows)
        first: tuple | None = None
        for row in it:
            if not _is_blank(row):
                first = row
                break
        if first is None:
            raise FileReadError("The sheet is empty.")
        width = _used_width(first)
        if has_header:
            names = normalize_headers(first[:width], warnings)
            buffer: list[tuple] = []
        else:
            names = [f"Column_{i}" for i in range(1, width + 1)]
            buffer = [first[:width]]

        blank_run = 0
        yielded = False
        overflow_warned = False
        blank_row = (None,) * width
        for row in it:
            if _is_blank(row):
                blank_run += 1
                continue
            for _ in range(blank_run):
                buffer.append(blank_row)
            blank_run = 0
            if len(row) > width and not overflow_warned and any(not (v is None) for v in row[width:]):
                overflow_warned = True
                if warnings is not None:
                    warnings.append("Some rows contain data to the right of the last column header; "
                                    "those cells were ignored.")
            buffer.append(row[:width])
            if len(buffer) >= chunk_rows:
                yield _frame(names, buffer, text_source, infer_types)
                yielded = True
                buffer = []
                if ctx:
                    ctx.check_cancelled()
        if buffer or not yielded:
            yield _frame(names, buffer, text_source, infer_types)
    finally:
        close = getattr(rows, "close", None)
        if close:
            close()


def read_table(path: str | Path, sheet: str | None = None, *, has_header: bool = True,
               max_rows: int | None = None, infer_types: bool = True, ctx: JobContext | None = None,
               warnings: list[str] | None = None, encoding: str | None = None,
               delimiter: str | None = None) -> pl.DataFrame:
    """Read a whole sheet (or its first `max_rows` rows) into one frame."""
    if not max_rows:
        check_memory(path)
    frames: list[pl.DataFrame] = []
    total = 0
    chunk = min(50_000, max_rows) if max_rows else 50_000
    gen = iter_chunks(path, sheet, chunk_rows=max(1, chunk), has_header=has_header,
                      infer_types=infer_types, ctx=ctx, warnings=warnings, encoding=encoding, delimiter=delimiter)
    try:
        for frame in gen:
            frames.append(frame)
            total += frame.height
            if max_rows and total >= max_rows:
                break
    finally:
        gen.close()
    df = frames[0] if len(frames) == 1 else pl.concat(frames, how="vertical_relaxed")
    return df.head(max_rows) if max_rows else df


def check_memory(path: str | Path) -> None:
    """Refuse to load a table that would not fit in the memory that is free right now (clear message, no crash)."""
    p = Path(path)
    kind = file_kind(p)
    if kind not in EXCEL_KINDS + TEXT_KINDS:
        return
    need = limits.table_bytes(p, kind)
    if need and not limits.fits(need):
        free = limits.available_memory() or 0
        raise MemoryLimitError(
            f"{p.name} is too large to open completely on this computer: it needs about {limits.describe(need)} of "
            f"memory and only {limits.describe(free)} is free. Close other programs, or use Split Excel / Split by "
            "Column to cut the file into smaller parts first.")


def peek_columns(path: str | Path, sheet: str | None = None) -> list[str]:
    """Column names of a sheet, reading only its first rows."""
    return read_table(path, sheet, max_rows=5).columns
