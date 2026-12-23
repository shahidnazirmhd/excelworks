import importlib
from pathlib import Path

import polars as pl
import pytest

from core import batch_engine as be
from core import cleaning_engine as ce
from core import excel_reader as rd
from core import excel_writer as wr
from core import sort_engine as se
from core import validation_engine as ve
from core.job import JobContext, OperationCancelled


def make(tmp_path, name, rows, col="k"):
    p = tmp_path / name
    wr.write_workbook({"Data": pl.DataFrame({col: rows, "n": ["a"] * len(rows)})}, p, policy="overwrite")
    return p


def sort_opts(tmp_path, **kw):
    s = se.SortOptions(keys=[se.SortKey("k")]).to_dict()
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return be.BatchOptions("sort_data", s, "by k", **kw)


def test_every_operation_settings_round_trip():
    for op in be.OPERATIONS.values():
        cls = getattr(importlib.import_module(op.module), op.options)
        assert cls.from_dict(cls().to_dict()) == cls()
        assert callable(getattr(importlib.import_module(op.module), op.plan))
    assert len(be.OPERATIONS) == 14 and "append_data" not in be.OPERATIONS


def test_batch_sorts_files_reports_skips_and_failures(tmp_path):
    f0, f1, f2 = make(tmp_path, "f0.xlsx", [3, 1, 2]), make(tmp_path, "f1.xlsx", [5, 4]), make(tmp_path, "f2.xlsx", [1, 2])
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    nocol = tmp_path / "nocol.csv"
    nocol.write_text("z\n1\n")
    plan = be.plan_batch([bad, nocol, f0, f1, f2], sort_opts(tmp_path))
    status = {i.source.name: i.status for i in plan.items}
    assert status == {"bad.xlsx": "Problem", "nocol.csv": "Problem", "f0.xlsx": "Ready", "f1.xlsx": "Ready", "f2.xlsx": "Ready"}
    assert plan.test_file == "f0.xlsx" and plan.preview["k"].to_list() == [1, 2, 3] and plan.can_run
    assert "3 of 5" in plan.summary and not (tmp_path / "out").exists()      # planning writes nothing
    res = be.execute_job(JobContext(), plan)
    data = res.data
    by = {Path(f.source).name: f for f in data.files}
    assert (data.done, data.skipped, data.failed) == (2, 1, 2)
    assert by["f2.xlsx"].status == "Skipped" and "Nothing to change" in by["f2.xlsx"].message
    assert by["f0.xlsx"].rows_in == 3 and by["f0.xlsx"].rows_out == 3
    assert rd.read_table(tmp_path / "out" / "f0_sorted.xlsx")["k"].to_list() == [1, 2, 3]
    assert rd.read_table(tmp_path / "out" / "f1_sorted.xlsx")["k"].to_list() == [4, 5]
    assert rd.read_table(f0)["k"].to_list() == [3, 1, 2]                    # original untouched
    rep = rd.read_table(data.report, "Files")
    assert rep.height == 5 and sorted(rep["Result"].to_list()) == ["Done", "Done", "Failed", "Failed", "Skipped"]
    assert rd.read_table(data.report, "Summary")["Value"][0] == "Sort Data"
    assert res.output_files[-1] == data.report and len(res.output_files) == 3
    assert "2 of 5" in res.summary and "1 skipped" in res.summary and "2 failed" in res.summary


def test_runtime_failure_for_a_file_that_differs_from_the_tested_one(tmp_path):
    good, odd = make(tmp_path, "a.xlsx", [2, 1]), make(tmp_path, "b.xlsx", [2, 1], col="other")
    plan = be.plan_batch([good, odd], sort_opts(tmp_path))
    assert plan.test_file == "a.xlsx" and all(i.status == "Ready" for i in plan.items)
    res = be.execute_job(JobContext(), plan)
    by = {Path(f.source).name: f for f in res.data.files}
    assert by["a.xlsx"].status == "Done" and by["b.xlsx"].status == "Failed" and "'k' was not found" in by["b.xlsx"].message


def test_stop_on_first_problem(tmp_path):
    good, odd, last = make(tmp_path, "a.xlsx", [2, 1]), make(tmp_path, "b.xlsx", [2, 1], col="other"), make(tmp_path, "c.xlsx", [2, 1])
    plan = be.plan_batch([good, odd, last], sort_opts(tmp_path, on_error="stop"))
    res = be.execute_job(JobContext(), plan)
    by = {Path(f.source).name: f for f in res.data.files}
    assert by["a.xlsx"].status == "Done" and by["b.xlsx"].status == "Failed"
    assert by["c.xlsx"].status == "Skipped" and "stopped" in by["c.xlsx"].message
    assert any("Stopped at the first problem" in w for w in res.data.warnings)


def test_same_named_files_in_different_folders_do_not_overwrite(tmp_path):
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(), d2.mkdir()
    a, b = make(d1, "same.xlsx", [3, 1]), make(d2, "same.xlsx", [9, 7])
    res = be.run_batch(JobContext(), [a, b], sort_opts(tmp_path, overwrite="overwrite"))
    names = sorted(Path(f).name for f in res.output_files if "report" not in f)
    assert names == ["same_sorted (2).xlsx", "same_sorted.xlsx"]
    assert rd.read_table(tmp_path / "out" / "same_sorted.xlsx")["k"].to_list() == [1, 3]
    assert rd.read_table(tmp_path / "out" / "same_sorted (2).xlsx")["k"].to_list() == [7, 9]


def test_overrides_sheet_format_and_no_report(tmp_path):
    p = tmp_path / "multi.xlsx"
    wr.write_workbook({"First": pl.DataFrame({"k": [1]}), "Second": pl.DataFrame({"k": [3, 2]})}, p, policy="overwrite")
    o = sort_opts(tmp_path, sheet="second", output_format="csv", write_report=False)
    plan = be.plan_batch([p], o)
    assert plan.items[0].sheet == "Second" and plan.items[0].rows == 2
    res = be.execute_job(JobContext(), plan)
    assert [Path(f).name for f in res.output_files] == ["multi_sorted.csv"] and not res.data.report
    assert Path(res.output_files[0]).read_text(encoding="utf-8-sig").split() == ["k", "2", "3"]
    with pytest.raises(be.BatchConfigError, match="None of the chosen files.*not found"):
        be.plan_batch([p], sort_opts(tmp_path, sheet="Missing"))


def test_validation_batch_writes_report_sheets(tmp_path):
    f = make(tmp_path, "v.xlsx", ["1", "", "3"])
    v = ve.ValidationOptions(rules=[ve.ValRule("k", "required")]).to_dict()
    res = be.run_batch(JobContext(), [f], be.BatchOptions("data_validation", v, "req", output_dir=str(tmp_path / "o")))
    out = Path(res.output_files[0])
    assert [s.name for s in rd.list_sheets(out)] == ["Data", "Issues", "Rule summary"]


def test_cleaning_batch_changes_only_files_that_need_it(tmp_path):
    dirty = tmp_path / "dirty.xlsx"
    wr.write_workbook({"Data": pl.DataFrame({"k": ["a", None, "c"]})}, dirty, policy="overwrite")
    clean = make(tmp_path, "clean.xlsx", ["a", "b"])
    c = ce.CleaningOptions().to_dict()
    res = be.run_batch(JobContext(), [dirty, clean], be.BatchOptions("data_cleaning", c, "x", output_dir=str(tmp_path / "o")))
    states = {Path(f.source).name: f.status for f in res.data.files}
    print(states)
    assert states == {"clean.xlsx": "Skipped", "dirty.xlsx": "Done"}


def test_validation_of_options(tmp_path):
    f = make(tmp_path, "a.xlsx", [1])
    good = sort_opts(tmp_path)
    for mutate, msg in [(dict(operation=""), "Choose an operation"), (dict(operation="append_data"), "Choose an operation"),
                        (dict(settings={}), "Choose the saved settings"), (dict(output_format="pdf"), "Output format"),
                        (dict(overwrite="x"), "overwrite option"), (dict(on_error="x"), "continue or stop"),
                        (dict(output_dir=""), "output folder")]:
        o = be.BatchOptions.from_dict({**good.to_dict(), **mutate})
        with pytest.raises(be.BatchConfigError, match=msg):
            be.plan_batch([f], o)
    with pytest.raises(be.BatchConfigError, match="at least one"):
        be.plan_batch([], good)
    broken = be.BatchOptions("sort_data", {"keys": 5}, "x", output_dir=str(tmp_path / "o"))
    with pytest.raises(be.BatchConfigError, match="could not be read|None of the chosen files"):
        be.plan_batch([f], broken)
    afile = tmp_path / "afile"
    afile.write_text("x")
    with pytest.raises(be.BatchConfigError, match="is a file"):
        be.plan_batch([f], be.BatchOptions.from_dict({**good.to_dict(), "output_dir": str(afile)}))
    assert be.BatchOptions.from_dict({**good.to_dict(), "zzz": 1}) == good


def test_all_files_bad_gives_readable_error(tmp_path):
    nocol = tmp_path / "x.csv"
    nocol.write_text("z\n1\n")
    with pytest.raises(be.BatchConfigError, match="None of the chosen files.*Column 'k' was not found"):
        be.plan_batch([nocol], sort_opts(tmp_path))


def test_changed_file_and_cancel(tmp_path):
    f = make(tmp_path, "a.xlsx", [2, 1])
    plan = be.plan_batch([f], sort_opts(tmp_path))
    f.write_bytes(f.read_bytes() + b"0")
    with pytest.raises(be.BatchError, match="changed after the plan"):
        be.execute_job(JobContext(), plan)
    f = make(tmp_path, "b.xlsx", [2, 1])
    plan = be.plan_batch([f], sort_opts(tmp_path))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        be.execute_job(ctx, plan)
    with pytest.raises(OperationCancelled):
        be.plan_batch([f], sort_opts(tmp_path), ctx)


def test_job_context_child_shares_cancellation():
    parent, seen = JobContext(), []
    child = parent.child(lambda p, m: seen.append((p, m)))
    child.progress(50, "x")
    assert seen == [(50, "x")] and not child.cancelled
    parent.cancel()
    assert child.cancelled
