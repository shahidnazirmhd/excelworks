"""Audit Reports: reports built from the audit trail (every operation that was run).

The audit trail records for each run: operation, start/finish time, input and output files, duration, number of
records, success / failure / cancellation, the error and a one-line summary of what the run found or did (for example
"3 problem(s) in 120 row(s)" for Data Validation). It never contains spreadsheet contents.

Reports (all use the same filters: period, operation, status, text):
  summary         totals, success rate, time, per operation and per day
  audit           the complete audit trail
  quality         runs of the data quality operations (cleaning, standardization, validation, duplicates, ...)
  validation      runs of Data Validation and Master Data Comparison with what they found
  reconciliation  runs of Reconciliation and Compare
  duplicates      runs of Remove Duplicates
  errors          failed runs grouped by operation and error message

This module works on plain dictionaries and polars frames, so it is independent of the database and of the UI.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

import polars as pl

from core.excel_writer import WriteError, write_table, write_workbook

QUALITY_OPS = ("data_cleaning", "type_conversion", "text_transform", "date_transform", "data_standardization",
               "data_validation", "master_data", "remove_duplicates", "find_replace")
VALIDATION_OPS = ("data_validation", "master_data")
RECONCILIATION_OPS = ("reconciliation", "compare_excel")
DUPLICATE_OPS = ("remove_duplicates",)

REPORTS: dict[str, str] = {
    "summary": "Processing summary",
    "audit": "Audit trail (all operations)",
    "quality": "Data quality report",
    "validation": "Validation report",
    "reconciliation": "Reconciliation and comparison report",
    "duplicates": "Duplicate report",
    "errors": "Errors and failures",
}
_REPORT_OPS = {"quality": QUALITY_OPS, "validation": VALIDATION_OPS, "reconciliation": RECONCILIATION_OPS,
               "duplicates": DUPLICATE_OPS}
PERIODS = ("all", "today", "7d", "30d", "month", "custom")
STATUSES = ("", "success", "failed", "cancelled")


class AuditReportError(ValueError):
    """The report settings or export cannot be used. The message is written for end users."""


@dataclass
class AuditFilter:
    period: str = "all"                 # all | today | 7d | 30d | month | custom
    date_from: str = ""                 # YYYY-MM-DD, used when period == custom
    date_to: str = ""
    operation: str = ""                 # one operation id, blank = all
    status: str = ""                    # success | failed | cancelled, blank = all
    search: str = ""                    # text in operation, summary, error or file names
    include_paths: bool = False         # full folder paths in the file columns (file names only by default)


@dataclass
class Report:
    kind: str
    title: str
    kpis: list[tuple[str, str]]
    table: pl.DataFrame
    extra: dict[str, pl.DataFrame] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _parse_day(text: str, label: str) -> date | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise AuditReportError(f"{label} must be a date written as YYYY-MM-DD (for example 2026-12-31).") from exc


def date_range(f: AuditFilter, today: date | None = None) -> tuple[date | None, date | None]:
    today = today or date.today()
    if f.period == "all":
        return None, None
    if f.period == "today":
        return today, today
    if f.period == "7d":
        return today - timedelta(days=6), today
    if f.period == "30d":
        return today - timedelta(days=29), today
    if f.period == "month":
        return today.replace(day=1), today
    if f.period == "custom":
        a, b = _parse_day(f.date_from, "From"), _parse_day(f.date_to, "To")
        if a and b and a > b:
            raise AuditReportError("The 'From' date is after the 'To' date.")
        return a, b
    raise AuditReportError(f"Unknown period '{f.period}'.")


def _files(raw) -> list[str]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    except (TypeError, ValueError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def _name(path: str) -> str:
    return Path(path.replace("\\", "/")).name or path


def filter_entries(entries: Iterable[dict], f: AuditFilter, today: date | None = None) -> list[dict]:
    if f.status not in STATUSES:
        raise AuditReportError("Status must be success, failed or cancelled.")
    lo, hi = date_range(f, today)
    needle = f.search.strip().lower()
    out = []
    for e in entries:
        day = str(e.get("timestamp") or "")[:10]
        if lo and day < lo.isoformat():
            continue
        if hi and day > hi.isoformat():
            continue
        if f.operation and e.get("operation") != f.operation:
            continue
        if f.status and e.get("status") != f.status:
            continue
        if needle:
            hay = " ".join([str(e.get("operation") or ""), str(e.get("summary") or ""), str(e.get("error_details") or ""),
                            " ".join(_name(p) for p in _files(e.get("input_files"))),
                            " ".join(_name(p) for p in _files(e.get("output_files")))]).lower()
            if needle not in hay:
                continue
        out.append(e)
    return out


def _fmt_files(raw, full: bool) -> str:
    files = _files(raw)
    return "; ".join(files if full else [_name(p) for p in files])


def _label(labels: Callable[[str], str] | None, op: str) -> str:
    return labels(op) if labels else op.replace("_", " ").title()


def _seconds(ms) -> float:
    return round((ms or 0) / 1000, 2)


def _runs_frame(entries: list[dict], f: AuditFilter, labels) -> pl.DataFrame:
    return pl.DataFrame({
        "When": [str(e.get("timestamp") or "")[:19].replace("T", " ") for e in entries],
        "Operation": [_label(labels, e.get("operation") or "") for e in entries],
        "Result": [str(e.get("status") or "").capitalize() for e in entries],
        "Records": [int(e.get("records") or 0) for e in entries],
        "Seconds": [_seconds(e.get("duration_ms")) for e in entries],
        "Input files": [_fmt_files(e.get("input_files"), f.include_paths) for e in entries],
        "Output files": [_fmt_files(e.get("output_files"), f.include_paths) for e in entries],
        "Summary": [str(e.get("summary") or "") for e in entries],
        "Error": [str(e.get("error_details") or "") for e in entries],
    }, schema={"When": pl.Utf8, "Operation": pl.Utf8, "Result": pl.Utf8, "Records": pl.Int64, "Seconds": pl.Float64,
               "Input files": pl.Utf8, "Output files": pl.Utf8, "Summary": pl.Utf8, "Error": pl.Utf8})


def _by_operation(entries: list[dict], labels) -> pl.DataFrame:
    groups: dict[str, list[dict]] = {}
    for e in entries:
        groups.setdefault(e.get("operation") or "", []).append(e)
    rows = []
    for op, items in groups.items():
        done = [i for i in items if i.get("status") == "success"]
        rows.append({
            "Operation": _label(labels, op), "Runs": len(items), "Succeeded": len(done),
            "Failed": sum(1 for i in items if i.get("status") == "failed"),
            "Cancelled": sum(1 for i in items if i.get("status") == "cancelled"),
            "Records": sum(int(i.get("records") or 0) for i in items),
            "Average seconds": round(sum(_seconds(i.get("duration_ms")) for i in done) / len(done), 2) if done else 0.0,
            "Last run": max(str(i.get("timestamp") or "") for i in items)[:19].replace("T", " ")})
    schema = {"Operation": pl.Utf8, "Runs": pl.Int64, "Succeeded": pl.Int64, "Failed": pl.Int64, "Cancelled": pl.Int64,
              "Records": pl.Int64, "Average seconds": pl.Float64, "Last run": pl.Utf8}
    df = pl.DataFrame(rows, schema=schema)
    return df.sort(["Runs", "Operation"], descending=[True, False])


def _by_day(entries: list[dict]) -> pl.DataFrame:
    days: dict[str, list[dict]] = {}
    for e in entries:
        days.setdefault(str(e.get("timestamp") or "")[:10], []).append(e)
    rows = [{"Date": d, "Runs": len(i), "Failed": sum(1 for x in i if x.get("status") == "failed"),
             "Records": sum(int(x.get("records") or 0) for x in i)} for d, i in sorted(days.items(), reverse=True)]
    return pl.DataFrame(rows, schema={"Date": pl.Utf8, "Runs": pl.Int64, "Failed": pl.Int64, "Records": pl.Int64})


def _kpis(entries: list[dict]) -> list[tuple[str, str]]:
    n = len(entries)
    ok = sum(1 for e in entries if e.get("status") == "success")
    failed = sum(1 for e in entries if e.get("status") == "failed")
    cancelled = sum(1 for e in entries if e.get("status") == "cancelled")
    ms = sum(int(e.get("duration_ms") or 0) for e in entries)
    return [("Runs", f"{n:,}"), ("Succeeded", f"{ok:,}"), ("Failed", f"{failed:,}"), ("Cancelled", f"{cancelled:,}"),
            ("Success rate", f"{100 * ok / n:.1f}%" if n else "–"),
            ("Records processed", f"{sum(int(e.get('records') or 0) for e in entries):,}"),
            ("Files read", f"{sum(len(_files(e.get('input_files'))) for e in entries):,}"),
            ("Files created", f"{sum(len(_files(e.get('output_files'))) for e in entries):,}"),
            ("Total time", f"{ms / 1000:,.1f} s")]


def _errors_table(entries: list[dict], labels) -> pl.DataFrame:
    groups: dict[tuple[str, str], list[dict]] = {}
    for e in entries:
        if e.get("status") != "failed":
            continue
        groups.setdefault((e.get("operation") or "", str(e.get("error_details") or "(no message)")), []).append(e)
    rows = [{"Operation": _label(labels, op), "Times": len(items),
             "Last seen": max(str(i.get("timestamp") or "") for i in items)[:19].replace("T", " "), "Message": msg}
            for (op, msg), items in groups.items()]
    return pl.DataFrame(rows, schema={"Operation": pl.Utf8, "Times": pl.Int64, "Last seen": pl.Utf8,
                                      "Message": pl.Utf8}).sort(["Times", "Last seen"], descending=True)


def build_report(kind: str, entries: Iterable[dict], f: AuditFilter | None = None,
                 labels: Callable[[str], str] | None = None, today: date | None = None) -> Report:
    f = f or AuditFilter()
    if kind not in REPORTS:
        raise AuditReportError(f"Unknown report '{kind}'.")
    rows = filter_entries(entries, f, today)
    ops = _REPORT_OPS.get(kind)
    if ops:
        rows = [e for e in rows if e.get("operation") in ops]
    notes: list[str] = []
    if not rows:
        notes.append("No operations match the chosen report and filters.")
    notes.append("Built from the audit trail. It lists what each run reported; the spreadsheet contents are never stored.")
    lo, hi = date_range(f, today)
    if lo or hi:
        notes.append(f"Period: {lo.isoformat() if lo else 'the beginning'} to {hi.isoformat() if hi else 'now'}.")
    if kind in ("quality", "validation", "duplicates", "reconciliation"):
        notes.append("'Summary' is the one-line result the operation recorded (for example the number of problems found); "
                     "runs recorded before this version have no summary.")
    if kind == "summary":
        return Report(kind, REPORTS[kind], _kpis(rows), _by_operation(rows, labels), {"By day": _by_day(rows)}, notes)
    if kind == "errors":
        failures = _runs_frame([e for e in rows if e.get("status") == "failed"], f, labels)
        return Report(kind, REPORTS[kind], _kpis(rows), _errors_table(rows, labels), {"All failures": failures}, notes)
    extra = {"By operation": _by_operation(rows, labels)} if kind != "audit" else {}
    return Report(kind, REPORTS[kind], _kpis(rows), _runs_frame(rows, f, labels), extra, notes)


# --------------------------------------------------------------------------- export
def export_report(report: Report, path: str | Path, fmt: str | None = None, filters: AuditFilter | None = None) -> Path:
    """Write the report to a NEW file in the chosen place (`fmt` xlsx or csv, by default from the extension).

    XLSX: sheets 'Report', the extra sheets and 'Summary' (key figures, filters, notes). CSV: the main table only.
    """
    target = Path(path)
    fmt = (fmt or target.suffix.lstrip(".") or "xlsx").lower()
    if fmt not in ("xlsx", "csv"):
        raise AuditReportError("Export as xlsx or csv.")
    if target.suffix.lower() != f".{fmt}":
        target = target.with_suffix(f".{fmt}")
    try:
        if fmt == "csv":
            return write_table([report.table], target, fmt="csv", policy="overwrite", encoding="utf-8-sig").path
        info_rows = [(k, v) for k, v in report.kpis]
        if filters is not None:
            lo, hi = date_range(filters)
            info_rows += [("Filter: period", f"{lo or 'beginning'} to {hi or 'now'}"),
                          ("Filter: operation", filters.operation or "All"), ("Filter: result", filters.status or "All"),
                          ("Filter: text", filters.search or "")]
        info_rows += [("Note", n) for n in report.notes]
        info = pl.DataFrame({"Item": [r[0] for r in info_rows], "Value": [r[1] for r in info_rows]})
        sheets = {"Report": report.table, **report.extra, "Summary": info}
        return write_workbook(sheets, target, policy="overwrite").path
    except WriteError as exc:
        raise AuditReportError(str(exc)) from exc
