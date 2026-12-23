"""Writing Polars frames to XLSX / CSV / TSV / TXT.

* XLSX uses XlsxWriter in constant-memory mode, so a million-row export streams to disk.
* Every file is written to a temporary name and moved into place only on success. Cancelling,
  an error or a full disk never leaves a partial file under the final name.
* Existing files are never overwritten unless the caller says so, and input files (`protected`)
  are never overwritten at all.
* Cell values are written as typed values; text is always written as text (a cell whose text
  starts with "=" is NOT turned into a formula).

Honest limits
* The output is always a NEW workbook. Styles, formulas, charts, macros and other features of a
  source workbook are not carried over by this module.
* Excel stores numbers as 64-bit floats: integers beyond 15 digits are written as text to avoid
  silent rounding. Dates before 1900 cannot be Excel dates and are written as text.
"""
from __future__ import annotations

import codecs
import datetime as dt
import io
import logging
import math
import re
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import polars as pl
import xlsxwriter

from app.config import temp_dir
from app.constants import EXCEL_MAX_ROWS
from core.file_manager import OverwritePolicy, atomic_target, resolve_output_path
from core.job import JobContext

log = logging.getLogger(__name__)

MAX_CELL_CHARS = 32_767
MAX_SAFE_INT = 999_999_999_999_999          # 15 digits: exactly representable in Excel
MAX_SHEET_NAME = 31
TEXT_DELIMITERS = {"csv": ",", "tsv": "\t", "txt": "\t"}
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")
_EXT_TO_FMT = {".xlsx": "xlsx", ".csv": "csv", ".tsv": "tsv", ".txt": "txt"}


class WriteError(Exception):
    """Output could not be written. The message is written for end users."""


class ExcelLimitError(WriteError):
    """The data does not fit the XLSX format limits."""


@dataclass
class WriteResult:
    path: Path
    rows: int
    sheets: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- helpers
def output_format(path: str | Path, fmt: str | None = None) -> str:
    """Resolve the output format from an explicit `fmt` or the file extension."""
    if fmt:
        fmt = fmt.lower().lstrip(".")
    else:
        ext = Path(path).suffix.lower()
        if ext in (".xlsm", ".xls"):
            raise WriteError(f"Output as {ext} is not supported. Use .xlsx (macros are not preserved when "
                             "data is re-written; legacy .xls cannot be written).")
        fmt = _EXT_TO_FMT.get(ext)
    if fmt not in ("xlsx", "csv", "tsv", "txt"):
        raise WriteError("Unsupported output format. Choose XLSX, CSV, TSV or TXT.")
    return fmt


def with_extension(path: str | Path, fmt: str) -> Path:
    p = Path(path)
    return p if p.suffix.lower() == f".{fmt}" else p.with_name(p.name + f".{fmt}")


def safe_sheet_name(name: str, used: Iterable[str] = (), fallback: str = "Sheet") -> str:
    """Valid, unique (case-insensitive) Excel sheet name of at most 31 characters."""
    base = _BAD_SHEET_CHARS.sub("_", str(name)).strip().strip("'") or fallback
    base = base[:MAX_SHEET_NAME]
    taken = {u.lower() for u in used}
    if base.lower() == "history":      # reserved by Excel
        base = "History_"
    candidate, n = base, 2
    while candidate.lower() in taken:
        suffix = f"_{n}"
        candidate = base[:MAX_SHEET_NAME - len(suffix)] + suffix
        n += 1
    return candidate


def _kind(dtype: pl.DataType) -> str:
    if dtype == pl.Boolean:
        return "bool"
    if dtype.is_integer():
        return "int"
    if dtype.is_float() or dtype == pl.Decimal:
        return "float"
    if dtype in (pl.String, pl.Categorical) or isinstance(dtype, (pl.Enum, pl.Categorical)):
        return "str"
    if dtype == pl.Date:
        return "date"
    if isinstance(dtype, pl.Datetime):
        return "datetime"
    if dtype == pl.Time:
        return "time"
    if isinstance(dtype, pl.Duration):
        return "duration"
    if dtype == pl.Null:
        return "null"
    return "other"


# --------------------------------------------------------------------------- XLSX
class XlsxStreamWriter:
    """Incremental XLSX writer.

        with XlsxStreamWriter(path) as w:
            w.start_sheet("Data")
            for chunk in chunks:
                w.write_frame(chunk)
        w.result  # WriteResult

    If a sheet is full (Excel allows 1,048,576 rows) the writer either raises ExcelLimitError
    (`overflow="error"`) or continues on "<name>_2", "<name>_3" ... repeating the header
    (`overflow="sheets"`).
    """

    def __init__(self, path: str | Path, *, policy: OverwritePolicy = "rename",
                 protected: Sequence[str | Path] = (), header: bool = True, overflow: str = "sheets",
                 max_rows_per_sheet: int = EXCEL_MAX_ROWS, autofit: bool = True,
                 freeze_header: bool = True, autofilter: bool = True, ctx: JobContext | None = None):
        if overflow not in ("sheets", "error"):
            raise ValueError("overflow must be 'sheets' or 'error'")
        self.requested_path = with_extension(path, "xlsx")
        self.policy, self.protected = policy, protected
        self.header, self.overflow = header, overflow
        self.max_rows = max(1, max_rows_per_sheet)
        self.autofit, self.freeze_header, self.autofilter = autofit, freeze_header, autofilter
        self.ctx = ctx
        self.result: WriteResult | None = None

        self._stack: ExitStack | None = None
        self._wb = None
        self._ws = None
        self._columns: list[str] = []
        self._sheet_names: list[str] = []
        self._base_name = "Data"
        self._sheet_rows = 0          # data rows on the current sheet
        self._next_row = 0            # next worksheet row index
        self._total_rows = 0
        self._counters = {"nan": 0, "truncated": 0, "bigint": 0, "baddate": 0}
        self._warnings: list[str] = []
        self._fmt: dict[str, object] = {}

    # -- lifecycle ---------------------------------------------------------------------
    def __enter__(self) -> "XlsxStreamWriter":
        self.final_path = resolve_output_path(self.requested_path, self.policy, self.protected)
        self.final_path.parent.mkdir(parents=True, exist_ok=True)
        self._stack = ExitStack()
        try:
            tmp = self._stack.enter_context(atomic_target(self.final_path))
            self._wb = xlsxwriter.Workbook(str(tmp), {
                "constant_memory": True, "tmpdir": str(temp_dir()), "remove_timezone": True,
                "strings_to_numbers": False, "strings_to_formulas": False, "strings_to_urls": False,
                "nan_inf_to_errors": False,
            })
            self._wb.use_zip64()
            wb = self._wb
            self._fmt = {
                "header": wb.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1, "valign": "vcenter"}),
                "date": wb.add_format({"num_format": "yyyy-mm-dd"}),
                "datetime": wb.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"}),
                "time": wb.add_format({"num_format": "hh:mm:ss"}),
                "duration": wb.add_format({"num_format": "[h]:mm:ss"}),
            }
        except BaseException:
            self._stack.close()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        assert self._stack is not None
        try:
            if exc_type is None:
                self._finish_sheet()
                if self._wb is not None:
                    self._wb.close()
                self._build_result()
            elif self._wb is not None:
                try:
                    self._wb.close()      # releases XlsxWriter's temporary files; output is discarded below
                except Exception:  # noqa: BLE001
                    pass
                self._remove_sheet_temp_files()
        except BaseException as close_exc:
            self._stack.__exit__(type(close_exc), close_exc, close_exc.__traceback__)
            if isinstance(close_exc, (OSError, xlsxwriter.exceptions.XlsxWriterException)):
                raise WriteError(f"The file could not be written: {close_exc}") from close_exc
            raise
        self._stack.__exit__(exc_type, exc, tb)   # replaces the target on success, deletes the temp file otherwise
        return False

    def _remove_sheet_temp_files(self) -> None:
        """XlsxWriter leaves a sheet's constant-memory temp file behind when the sheet is abandoned.
        Delete exactly the files this writer's worksheets created (never other jobs' files)."""
        for ws in self._wb.worksheets() if self._wb is not None else []:
            fh, name = getattr(ws, "row_data_fh", None), getattr(ws, "row_data_filename", None)
            try:
                if fh is not None and not fh.closed:
                    fh.close()
            except OSError:
                pass
            if name:
                try:
                    Path(name).unlink(missing_ok=True)
                except OSError:
                    pass

    def _build_result(self) -> None:
        w = list(self._warnings)
        c = self._counters
        if c["nan"]:
            w.append(f"{c['nan']:,} NaN/infinite number(s) were written as empty cells.")
        if c["truncated"]:
            w.append(f"{c['truncated']:,} text value(s) exceeded Excel's 32,767-character limit and were truncated.")
        if c["bigint"]:
            w.append(f"{c['bigint']:,} integer(s) longer than 15 digits were written as text to keep every digit.")
        if c["baddate"]:
            w.append(f"{c['baddate']:,} date(s) outside Excel's range (1900-9999) were written as text.")
        self.result = WriteResult(self.final_path, self._total_rows, list(self._sheet_names), w)

    # -- sheets ------------------------------------------------------------------------
    def start_sheet(self, name: str = "Data") -> None:
        """Finish the current sheet and begin a new one; columns come from the next frame."""
        self._finish_sheet()
        self._base_name = name
        self._columns = []

    def _open_sheet(self, name: str, sample: pl.DataFrame) -> None:
        sheet_name = safe_sheet_name(name, self._sheet_names)
        self._ws = self._wb.add_worksheet(sheet_name)
        self._sheet_names.append(sheet_name)
        self._sheet_rows = 0
        self._next_row = 0
        if self.autofit:
            for j, col in enumerate(self._columns):
                longest = len(col) + 2 if self.header else 0
                for v in sample.get_column(col).head(200).to_list():
                    if v is not None:
                        longest = max(longest, len(str(v)))
                self._ws.set_column(j, j, min(max(longest + 2, 8), 60))
        if self.header:
            for j, col in enumerate(self._columns):
                self._ws.write_string(0, j, _clean_text(col)[:MAX_CELL_CHARS], self._fmt["header"])
            self._next_row = 1
            if self.freeze_header:
                self._ws.freeze_panes(1, 0)

    def _finish_sheet(self) -> None:
        if self._ws is not None and self.autofilter and self._columns and self.header:
            self._ws.autofilter(0, 0, max(self._next_row - 1, 0), len(self._columns) - 1)
        self._ws = None

    # -- data --------------------------------------------------------------------------
    def write_frame(self, df: pl.DataFrame) -> None:
        if df.width == 0:
            raise WriteError("There are no columns to write.")
        if not self._columns:
            self._columns = list(df.columns)
        elif list(df.columns) != self._columns:
            missing = [c for c in self._columns if c not in df.columns]
            if missing:
                raise WriteError(f"Cannot append data: columns missing from this block: {', '.join(missing[:5])}")
            df = df.select(self._columns)
        offset = 0
        if self._ws is None:
            self._open_sheet(self._base_name if not self._sheet_names else self._continuation_name(), df)
        while offset < df.height or (df.height == 0 and offset == 0):
            room = self.max_rows - self._sheet_rows
            if room <= 0:
                if self.overflow == "error":
                    raise ExcelLimitError(
                        f"The data has more than {self.max_rows:,} rows, which is Excel's limit per worksheet. "
                        "Split the file, export as CSV, or allow continuation on extra worksheets.")
                self._finish_sheet()
                self._open_sheet(self._continuation_name(), df)
                room = self.max_rows
            segment = df.slice(offset, room)
            self._write_rows(segment)
            offset += segment.height
            if df.height == 0:
                break

    def _continuation_name(self) -> str:
        return self._base_name

    def _write_rows(self, df: pl.DataFrame) -> None:
        series = [df.get_column(c) for c in self._columns]
        kinds = [_kind(s.dtype) for s in series]
        columns = [s.to_list() for s in series]
        # text columns without illegal characters or oversized cells (the normal case) skip the per-cell checks
        plain = [k == "str" and not _needs_text_fix(s) for k, s in zip(kinds, series)]
        ws, fmt, row = self._ws, self._fmt, self._next_row
        for i in range(df.height):
            for j in range(len(columns)):
                v = columns[j][i]
                if v is None:
                    continue
                k = kinds[j]
                if k == "str":
                    if plain[j]:
                        ws.write_string(row, j, v)
                    else:
                        self._write_text(ws, row, j, v)
                elif k == "int":
                    if -MAX_SAFE_INT <= v <= MAX_SAFE_INT:
                        ws.write_number(row, j, v)
                    else:
                        self._counters["bigint"] += 1
                        ws.write_string(row, j, str(v))
                elif k == "float":
                    f = float(v)
                    if math.isnan(f) or math.isinf(f):
                        self._counters["nan"] += 1
                    else:
                        ws.write_number(row, j, f)
                elif k == "bool":
                    ws.write_boolean(row, j, bool(v))
                elif k in ("date", "datetime"):
                    if 1900 <= v.year <= 9999:
                        ws.write_datetime(row, j, v, fmt[k])
                    else:
                        self._counters["baddate"] += 1
                        ws.write_string(row, j, v.isoformat(sep=" ") if k == "datetime" else v.isoformat())
                elif k == "time":
                    ws.write_datetime(row, j, v, fmt["time"])
                elif k == "duration":
                    ws.write_datetime(row, j, v, fmt["duration"])
                else:
                    self._write_text(ws, row, j, str(v))
            row += 1
            if self.ctx and (i & 0x1FFF) == 0x1FFF:
                self.ctx.check_cancelled()
        written = df.height
        self._next_row = row
        self._sheet_rows += written
        self._total_rows += written
        if self.ctx:
            self.ctx.check_cancelled()

    def _write_text(self, ws, row: int, col: int, value: str) -> None:
        text = _clean_text(value)
        if len(text) > MAX_CELL_CHARS:
            self._counters["truncated"] += 1
            text = text[:MAX_CELL_CHARS]
        ws.write_string(row, col, text)


def _needs_text_fix(s: pl.Series) -> bool:
    """True when a text column has characters Excel rejects or cells longer than Excel allows."""
    if s.null_count() == s.len():
        return False
    try:
        if s.str.len_chars().max() > MAX_CELL_CHARS:
            return True
        return bool(s.str.contains(_ILLEGAL_XML.pattern).any())
    except pl.exceptions.PolarsError:
        return True


def _clean_text(value: str) -> str:
    return _ILLEGAL_XML.sub("", value) if _ILLEGAL_XML.search(value) else value


# --------------------------------------------------------------------------- text formats
def _write_text_file(frames: Iterable[pl.DataFrame], final_path: Path, delimiter: str, header: bool,
                     encoding: str, ctx: JobContext | None) -> WriteResult:
    warnings: list[str] = []
    rows = 0
    try:
        codecs.lookup(encoding)
    except LookupError as exc:
        raise WriteError(f"Unknown text encoding: {encoding}") from exc
    encoder = codecs.getincrementalencoder(encoding)(errors="strict")
    replaced = False
    wrote_header = False
    try:
        with atomic_target(final_path) as tmp, open(tmp, "wb") as out:
            for frame in frames:
                if frame.width == 0:
                    raise WriteError("There are no columns to write.")
                buf = io.BytesIO()
                frame.write_csv(buf, separator=delimiter, include_header=header and not wrote_header,
                                line_terminator="\r\n", quote_style="necessary",
                                datetime_format="%Y-%m-%d %H:%M:%S%.f")
                wrote_header = True
                text = buf.getvalue().decode("utf-8")
                try:
                    out.write(encoder.encode(text))
                except UnicodeEncodeError:
                    replaced = True
                    encoder = codecs.getincrementalencoder(encoding)(errors="replace")
                    out.write(encoder.encode(text))
                rows += frame.height
                if ctx:
                    ctx.check_cancelled()
            if not wrote_header:
                raise WriteError("There is no data to write.")
            out.write(encoder.encode("", final=True))
    except OSError as exc:
        raise WriteError(f"The file could not be written: {exc.strerror or exc}") from exc
    if replaced:
        warnings.append(f"Some characters cannot be represented in {encoding} and were replaced with '?'. "
                        "Use UTF-8 to keep every character.")
    return WriteResult(final_path, rows, [], warnings)


# --------------------------------------------------------------------------- public API
def write_table(data: pl.DataFrame | Iterable[pl.DataFrame], path: str | Path, *, fmt: str | None = None,
                sheet_name: str = "Data", policy: OverwritePolicy = "rename",
                protected: Sequence[str | Path] = (), header: bool = True, overflow: str = "sheets",
                delimiter: str | None = None, encoding: str = "utf-8-sig",
                max_rows_per_sheet: int = EXCEL_MAX_ROWS, ctx: JobContext | None = None) -> WriteResult:
    """Write one frame (or an iterable of same-schema frames) to a single file.

    Returns a WriteResult whose `path` may differ from `path` when the policy is "rename".
    """
    fmt = output_format(path, fmt)
    frames: Iterable[pl.DataFrame] = [data] if isinstance(data, pl.DataFrame) else data
    if fmt == "xlsx":
        with XlsxStreamWriter(path, policy=policy, protected=protected, header=header, overflow=overflow,
                              max_rows_per_sheet=max_rows_per_sheet, ctx=ctx) as w:
            w.start_sheet(sheet_name)
            wrote = False
            for frame in frames:
                w.write_frame(frame)
                wrote = True
            if not wrote:
                raise WriteError("There is no data to write.")
        assert w.result is not None
        return w.result
    final = resolve_output_path(with_extension(path, fmt), policy, protected)
    final.parent.mkdir(parents=True, exist_ok=True)
    return _write_text_file(frames, final, delimiter or TEXT_DELIMITERS[fmt], header, encoding, ctx)


def write_workbook(sheets: dict[str, pl.DataFrame], path: str | Path, *, policy: OverwritePolicy = "rename",
                   protected: Sequence[str | Path] = (), header: bool = True, overflow: str = "sheets",
                   max_rows_per_sheet: int = EXCEL_MAX_ROWS, ctx: JobContext | None = None) -> WriteResult:
    """Write several frames as the worksheets of one XLSX workbook (names are made valid and unique)."""
    if not sheets:
        raise WriteError("There are no worksheets to write.")
    with XlsxStreamWriter(path, policy=policy, protected=protected, header=header, overflow=overflow,
                          max_rows_per_sheet=max_rows_per_sheet, ctx=ctx) as w:
        for name, frame in sheets.items():
            w.start_sheet(name)
            w.write_frame(frame)
    assert w.result is not None
    return w.result
