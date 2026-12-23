"""Phase 5 Part A: fast reading, memory limits, malformed files and error reporting."""
import datetime as dt
import errno
import logging
import time
from pathlib import Path

import openpyxl
import polars as pl
import pytest
import xlsxwriter

from core import cleaning_engine as ce
from core import column_engine as co
from core import duplicates_engine as de
from core import excel_reader as rd
from core import excel_writer as wr
from core import filter_engine as fe
from core import group_engine as gr
from core import limits
from core import replace_engine as rpe
from core import row_engine as ro
from core import sort_engine as se
from core import table_ops as t
from core.job import JobContext
from tests.test_part_i_views import win  # noqa: F401
from workers.base_worker import BaseWorker, is_library_error


# ------------------------------------------------------------------ fast reader
def mixed_workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Mixed"
    ws.append(["id", "text", "num", "flt", "date", "stamp", "flag", "zip", "mix", "big", "empty"])
    ws.append([1, "a", 10, 1.5, dt.datetime(2026, 1, 2), dt.datetime(2026, 1, 2, 3, 4, 5), True, "00123", 1, 10 ** 17, None])
    ws.append([2, "  b ", 20, 2.25, dt.datetime(2026, 2, 3), dt.datetime(2026, 2, 3, 6), False, "00456", "x", 5, None])
    ws.append([3] + [None] * 10)
    ws.append([None] * 11)
    ws.append([4, "é ü 日本", -7, 1e20, dt.datetime(2027, 1, 1), dt.datetime(2027, 1, 1, 0, 0, 1), True, "7", 2.5, 1e15, None])
    ws2 = wb.create_sheet("Times")
    ws2.append(["t", "d"])
    ws2.append([dt.time(8, 30), dt.date(2026, 5, 5)])
    wb.save(path)
    return path


@pytest.mark.parametrize("sheet", ["Mixed", "Times"])
def test_fast_reader_gives_the_same_table_as_openpyxl(tmp_path, monkeypatch, sheet):
    p = mixed_workbook(tmp_path / "m.xlsx")
    monkeypatch.setattr(rd, "FAST_XLSX", False)
    slow = rd.read_table(p, sheet)
    monkeypatch.setattr(rd, "FAST_XLSX", True)
    called = []
    real = rd._fast_xlsx_rows
    monkeypatch.setattr(rd, "_fast_xlsx_rows", lambda *a: called.append(1) or real(*a))
    fast = rd.read_table(p, sheet)
    assert called, "the fast reader was not used"
    assert fast.equals(slow) and fast.schema == slow.schema


def test_formula_error_cells_are_never_blanked_by_the_fast_reader(tmp_path):
    p = tmp_path / "err.xlsx"
    wb = xlsxwriter.Workbook(p)
    ws = wb.add_worksheet()
    ws.write_formula("A1", "=1/0", None, "#DIV/0!")
    ws.write("B1", "ok")
    ws.write_formula("C1", "=NA()", None, "#N/A")
    wb.close()
    assert rd.read_table(p, has_header=False).row(0) == ("#DIV/0!", "ok", "#N/A")


def test_fast_reader_is_skipped_when_memory_is_tight(tmp_path, monkeypatch):
    p = mixed_workbook(tmp_path / "m.xlsx")
    monkeypatch.setattr(limits, "fast_reader_bytes", lambda path: 10 ** 15)
    monkeypatch.setattr(rd, "_fast_xlsx_rows", lambda *a: pytest.fail("fast reader used despite low memory"))
    assert rd.read_table(p, "Mixed").height == 5
    monkeypatch.setattr(rd, "FAST_XLSX_MAX_BYTES", 10)                 # also: huge sheets stream
    monkeypatch.setattr(limits, "fast_reader_bytes", lambda path: 1)
    assert rd.read_table(p, "Mixed").height == 5


def test_missing_sheet_message_is_kept_with_the_fast_reader(tmp_path):
    p = mixed_workbook(tmp_path / "m.xlsx")
    with pytest.raises(rd.FileReadError, match="Worksheet 'Nope' was not found. Available worksheets: Mixed, Times"):
        rd.read_table(p, "Nope")


# ------------------------------------------------------------------ memory limits
def test_memory_limit_gives_a_clear_message_for_whole_file_loads_only(tmp_path, monkeypatch):
    p = tmp_path / "big.csv"
    pl.DataFrame({"k": list(range(200_000)), "n": ["x" * 20] * 200_000}).write_csv(p)
    monkeypatch.setenv(limits.OVERRIDE_ENV, "5")
    with pytest.raises(rd.MemoryLimitError, match=r"too large to open completely.*only 5 MB is free.*Split Excel"):
        rd.read_table(p)
    assert isinstance(rd.MemoryLimitError("x"), rd.FileReadError)           # existing handlers show the message
    assert rd.read_table(p, max_rows=10).height == 10                       # previews are always allowed
    assert sum(c.height for c in rd.iter_chunks(p, chunk_rows=50_000)) == 200_000      # streaming is allowed
    monkeypatch.setenv(limits.OVERRIDE_ENV, "4096")
    assert rd.read_table(p).height == 200_000


def test_memory_limit_surfaces_through_engines_as_config_error(tmp_path, monkeypatch):
    p = tmp_path / "big.csv"
    pl.DataFrame({"k": list(range(100_000)), "n": ["x" * 30] * 100_000}).write_csv(p)
    monkeypatch.setenv(limits.OVERRIDE_ENV, "2")
    opts = ce.CleaningOptions(output_dir=str(tmp_path / "o"))
    with pytest.raises((t.TableOpConfigError, t.TableOpError, rd.FileReadError), match="too large|free"):
        t.execute_plan(JobContext(), ce.plan_cleaning(p, opts, JobContext()))


def test_limits_helpers(monkeypatch):
    monkeypatch.setenv(limits.OVERRIDE_ENV, "100")
    assert limits.available_memory() == 100 * limits.MB
    assert limits.fits(79 * limits.MB) and not limits.fits(81 * limits.MB)
    assert limits.fits(49 * limits.MB, 0.5) and not limits.fits(51 * limits.MB, 0.5)
    assert limits.describe(512 * limits.MB) == "512 MB" and limits.describe(3 * 1024 ** 3) == "3.0 GB"
    monkeypatch.setenv(limits.OVERRIDE_ENV, "junk")
    assert limits.available_memory() is None or limits.available_memory() > 0


# ------------------------------------------------------------------ large files
def test_large_workbook_round_trip_and_speed(tmp_path):
    n = 150_000
    df = pl.DataFrame({"id": list(range(n)), "name": [f"Customer {i % 900}" for i in range(n)],
                       "amount": [i * 0.25 for i in range(n)], "day": [dt.date(2026, 1, 1 + i % 28) for i in range(n)]})
    p = tmp_path / "large.xlsx"
    t0 = time.perf_counter()
    wr.write_table(df, p, policy="overwrite")
    wrote = time.perf_counter() - t0
    t0 = time.perf_counter()
    back = rd.read_table(p)
    read = time.perf_counter() - t0
    assert back.height == n and back["id"].sum() == df["id"].sum() and back["day"].dtype == pl.Date
    assert back["amount"].sum() == df["amount"].sum()
    assert read < 15 and wrote < 30, f"too slow: read {read:.1f}s, write {wrote:.1f}s"


def test_large_csv_runs_through_the_engines(tmp_path):
    n = 300_000
    p = tmp_path / "large.csv"
    pl.DataFrame({"k": [i % 1000 for i in range(n)], "v": [f" v{i} " for i in range(n)]}).write_csv(p)
    out = str(tmp_path / "o")
    res = t.execute_plan(JobContext(), se.plan_sort(p, se.SortOptions(keys=[se.SortKey("k")], output_dir=out,
                                                                      output_format="csv"), JobContext()))
    assert res.data.rows == n
    dd = de.execute_duplicates(JobContext(), de.plan_duplicates(
        p, de.DuplicatesOptions(key_columns=["k"], output_dir=out, output_name="dd", output_format="csv"), JobContext()))
    assert dd.data.kept == 1000 and dd.data.removed == n - 1000


def test_cell_longer_than_excel_allows_is_cut_with_a_warning_not_a_crash(tmp_path):
    p = tmp_path / "long.xlsx"
    res = wr.write_table(pl.DataFrame({"k": [1, 2], "n": ["x" * 40_000, "ok\x01ok"]}), p, policy="overwrite")
    back = rd.read_table(p)
    assert len(back["n"][0]) == wr.MAX_CELL_CHARS and back["n"][1] == "okok"
    assert any("32,767" in w or "32767" in w or "truncat" in w.lower() for w in res.warnings)


# ------------------------------------------------------------------ malformed files
def build_bad_files(d: Path) -> dict[str, Path]:
    d.mkdir(exist_ok=True)
    good = d / "good.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"k": [1, 2, 3], "n": [" a", "b ", "c"]})}, good, policy="overwrite")
    raw = good.read_bytes()
    blobs = {
        "zero.xlsx": b"", "junk.xlsx": b"not a workbook" * 40, "text_as_xlsx.xlsx": b"a,b\n1,2\n",
        "truncated.xlsx": raw[: len(raw) // 2], "ole.xlsx": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600,
        "xlsx_as_xls.xls": raw, "junk.xls": b"nope" * 100, "empty.csv": b"", "blank.csv": b"\n\n\n",
        "header_only.csv": b"k,n\n", "binary.csv": bytes(range(256)) * 20, "ragged.csv": b"k,n\n1,a,extra,more\n2\n3,c\n",
        "dup_headers.csv": b"k,k,,n\n1,2,3,4\n", "quotes.csv": b'k,n\n1,"unterminated\n2,x\n',
        "utf16.csv": "k,n\n1,é\n".encode("utf-16"),
    }
    out = {}
    for name, blob in blobs.items():
        (d / name).write_bytes(blob)
        out[name] = d / name
    wb = openpyxl.Workbook()
    wb.active.title = "Empty"
    wb.save(d / "emptysheet.xlsx")
    out["emptysheet.xlsx"] = d / "emptysheet.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["k", "n"])
    wb.active.append([1, "x" * 40_000])
    wb.save(d / "hugecell.xlsx")
    out["hugecell.xlsx"] = d / "hugecell.xlsx"
    out["missing.xlsx"] = d / "missing.xlsx"
    (d / "a_dir.xlsx").mkdir()
    out["a_dir.xlsx"] = d / "a_dir.xlsx"
    return out


def engines(out: str):
    return {
        "cleaning": (lambda f: ce.plan_cleaning(f, ce.CleaningOptions(output_dir=out), JobContext()), t.execute_plan),
        "sort": (lambda f: se.plan_sort(f, se.SortOptions(keys=[se.SortKey("k")], output_dir=out), JobContext()),
                 t.execute_plan),
        "rows": (lambda f: ro.plan_rows(f, ro.RowOptions(output_dir=out), JobContext()), t.execute_plan),
        "columns": (lambda f: co.plan_columns(f, co.ColumnOptions(output_dir=out), JobContext()), t.execute_plan),
        "group": (lambda f: gr.plan_group(f, gr.GroupOptions(output_dir=out), JobContext()), t.execute_plan),
        "filter": (lambda f: fe.plan_filter(f, fe.FilterOptions(rules=[fe.FilterRule("k", "equals", "1")],
                                                                output_dir=out), JobContext()), fe.execute_filter),
        "duplicates": (lambda f: de.plan_duplicates(f, de.DuplicatesOptions(key_columns=["k"], output_dir=out),
                                                    JobContext()), de.execute_duplicates),
        "replace": (lambda f: rpe.plan_replace(f, rpe.ReplaceOptions(rules=[rpe.ReplaceRule("a", "b")],
                                                                     output_dir=out), JobContext()), rpe.execute_replace),
    }


def test_no_malformed_file_crashes_an_engine_with_an_unfriendly_error(tmp_path):
    files = build_bad_files(tmp_path / "bad")
    problems = []
    for engine, (plan, run) in engines(str(tmp_path / "out")).items():
        for name, f in files.items():
            try:
                p = plan(f)
                if getattr(p, "can_run", True):
                    run(JobContext(), p)
            except Exception as exc:                                                 # noqa: BLE001
                module = type(exc).__module__
                if not module.startswith("core.") or not str(exc).strip() or "Traceback" in str(exc):
                    problems.append(f"{engine}/{name}: {module}.{type(exc).__name__}: {str(exc)[:80]}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("name,expect", [
    ("zero.xlsx", "empty"), ("junk.xlsx", "not a valid Excel workbook"), ("truncated.xlsx", "not a valid Excel workbook"),
    ("ole.xlsx", "password"), ("xlsx_as_xls.xls", "Rename it to .xlsx"), ("junk.xls", "not a valid legacy"),
    ("empty.csv", "empty"), ("blank.csv", "sheet is empty"), ("emptysheet.xlsx", "sheet is empty"),
    ("missing.xlsx", "not found"), ("a_dir.xlsx", "Not a file")])
def test_friendly_messages_for_unreadable_files(tmp_path, name, expect):
    f = build_bad_files(tmp_path / "bad")[name]
    with pytest.raises(t.TableOpConfigError, match=expect):
        se.plan_sort(f, se.SortOptions(keys=[se.SortKey("k")], output_dir=str(tmp_path / "o")), JobContext())


def test_oddly_shaped_but_readable_files_still_work(tmp_path):
    files = build_bad_files(tmp_path / "bad")
    ragged = rd.read_table(files["ragged.csv"])
    assert ragged.columns == ["k", "n"] and ragged.height == 3
    dup = rd.read_table(files["dup_headers.csv"])
    assert len(set(dup.columns)) == len(dup.columns) == 4
    assert rd.read_table(files["header_only.csv"]).height == 0
    assert rd.read_table(files["utf16.csv"])["n"][0] == "é"


# ------------------------------------------------------------------ error reporting at the worker boundary
def test_library_errors_are_redacted_and_user_errors_pass_through():
    secret = "ACCOUNT-99887766"
    try:
        pl.Series(["a", secret]).cast(pl.Int64)
    except Exception as exc:                                                         # noqa: BLE001
        assert is_library_error(exc)
        msg = BaseWorker.describe_error(exc)
        assert secret not in msg and "unexpected problem" in msg and type(exc).__name__ in msg
        assert secret not in BaseWorker.technical_details(exc)
    assert BaseWorker.describe_error(t.TableOpConfigError("Choose an output folder.")) == "Choose an output folder."
    assert BaseWorker.describe_error(OSError(errno.ENOSPC, "No space left")) .startswith("The disk is full")
    assert BaseWorker.describe_error(PermissionError()).startswith("Access was denied")
    assert not is_library_error(ValueError("x"))


def test_failed_job_does_not_log_cell_values(win, qapp, caplog):
    from tests.test_part_i_views import wait_for
    secret = "ACCOUNT-99887766"

    def boom(ctx):
        pl.Series(["a", secret]).cast(pl.Int64)

    events = []
    win.jobs.job_failed.connect(lambda j, op, m: events.append(m))
    with caplog.at_level(logging.DEBUG):
        win.jobs.submit("data_cleaning", boom)
        assert wait_for(lambda: bool(events), qapp)
    assert secret not in caplog.text and all(secret not in m for m in events)
    assert "unexpected problem" in events[0]
