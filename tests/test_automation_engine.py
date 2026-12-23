import datetime as dt
import os
import time
from pathlib import Path

import polars as pl
import pytest

from core import automation_engine as ae
from core import cleaning_engine as ce
from core import excel_reader as rd
from core import excel_writer as wr
from core import sort_engine as se
from core import workflow_engine as we
from core.job import JobContext

D = dt.datetime


def make(folder: Path, name: str, k, col="k", age=3600):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    df = pl.DataFrame({col: k, "n": [" a"] * len(k)})
    if p.suffix in (".csv", ".docx"):
        df.write_csv(p)
    else:
        wr.write_workbook({"Data": df}, p, policy="overwrite")
    t = time.time() - age
    os.utime(p, (t, t))
    return p


SORT = se.SortOptions(keys=[se.SortKey("k")]).to_dict()


def lookup_for(**stores):
    def lookup(kind, name):
        return stores.get(kind, {}).get(name)
    return lookup


def batch_spec(tmp_path, **kw):
    base = dict(kind="batch", operation="sort_data", template="S", folder=str(tmp_path / "in"),
                output_dir=str(tmp_path / "out"), min_age_seconds=0, write_report=False)
    base.update(kw)
    return ae.JobSpec(**base)


# ------------------------------------------------------------------ schedules
def test_schedule_next_run_arithmetic():
    mon = D(2026, 12, 21, 10, 0)                                   # a Monday
    assert ae.Schedule("manual").next_run(mon) is None
    assert ae.Schedule("once", at="2026-12-21 09:00").next_run(mon) is None
    assert ae.Schedule("once", at="2026-12-25 18:30").next_run(mon) == D(2026, 12, 25, 18, 30)
    assert ae.Schedule("interval", every_minutes=90).next_run(D(2026, 12, 21, 10, 0, 40)) == D(2026, 12, 21, 11, 30)
    d = ae.Schedule("daily", time="08:00")
    assert d.next_run(mon) == D(2026, 12, 22, 8, 0) and d.next_run(D(2026, 12, 21, 7, 0)) == D(2026, 12, 21, 8, 0)
    assert d.next_run(D(2026, 12, 21, 8, 0)) == D(2026, 12, 22, 8, 0)                    # strictly after
    w = ae.Schedule("weekly", time="17:45", days=[4])                                     # Fridays
    assert w.next_run(mon) == D(2026, 12, 25, 17, 45)
    assert w.next_run(D(2026, 12, 25, 18, 0)) == D(2027, 1, 1, 17, 45)
    assert ae.Schedule("weekly", time="09:00", days=[0, 2]).next_run(mon) == D(2026, 12, 23, 9, 0)


def test_schedule_validation_description_and_round_trip():
    for s, msg in [(ae.Schedule("zzz"), "how often"), (ae.Schedule("once", at="tomorrow"), "YYYY-MM-DD HH:MM"),
                   (ae.Schedule("interval", every_minutes=0), "Repeat every"),
                   (ae.Schedule("interval", every_minutes=99999), "Repeat every"),
                   (ae.Schedule("daily", time="25:99"), "HH:MM"), (ae.Schedule("weekly", time="08:00", days=[]), "weekday"),
                   (ae.Schedule("weekly", time="08:00", days=[7]), "weekday")]:
        with pytest.raises(ae.AutomationConfigError, match=msg):
            s.validate()
    assert ae.Schedule("interval", every_minutes=60).describe() == "Every hour"
    assert ae.Schedule("interval", every_minutes=15).describe() == "Every 15 minutes"
    assert ae.Schedule("interval", every_minutes=2880).describe() == "Every 2 days"
    assert ae.Schedule("weekly", time="08:00").describe() == "Mon–Fri at 08:00"
    assert ae.Schedule("weekly", time="08:00", days=[5, 6]).describe() == "Sat, Sun at 08:00"
    s = ae.Schedule("daily", time="06:30", catch_up=True)
    assert ae.Schedule.from_dict({**s.to_dict(), "junk": 1}) == s
    assert ae.Schedule.from_dict(None).type == "manual"


# ------------------------------------------------------------------ spec + files
def test_spec_validation(tmp_path):
    ok = batch_spec(tmp_path)
    ae.validate_spec(ok)
    for kw, msg in [(dict(kind="x"), "Choose what the job runs"), (dict(operation="zzz"), "operation of the batch"),
                    (dict(template=""), "saved settings"), (dict(kind="workflow", workflow=""), "saved workflow"),
                    (dict(input_mode="x"), "where the files come from"), (dict(folder=""), "input folder"),
                    (dict(patterns=" ; "), "file pattern"), (dict(patterns="sub/*.xlsx"), "file names only"),
                    (dict(input_mode="files", files=[]), "at least one file"), (dict(output_dir=""), "output folder"),
                    (dict(overwrite="x"), "overwrite option"), (dict(on_error="x"), "continue or stop"),
                    (dict(output_format="pdf"), "Output format"), (dict(min_age_seconds=-1), "between 0"),
                    (dict(output_dir=str(tmp_path / "in")), "different from the input folder")]:
        with pytest.raises(ae.AutomationConfigError, match=msg):
            ae.validate_spec(batch_spec(tmp_path, **kw))
    assert ae.validate_name("  A  ") == "A"
    for bad in ("", "x" * 121):
        with pytest.raises(ae.AutomationConfigError):
            ae.validate_name(bad)
    assert ae.JobSpec.from_dict({**ok.to_dict(), "junk": 1}) == ok
    assert "Sort Data: S" in ok.what and "in" in ok.source_text


def test_resolve_files_filters(tmp_path):
    inn = tmp_path / "in"
    keep = make(inn, "a.xlsx", [1])
    make(inn, "b.csv", [1])
    make(inn, "~$lock.xlsx", [1])
    make(inn, ".hidden.xlsx", [1])
    make(inn, "readme.docx", [1])
    make(inn / "sub", "deep.xlsx", [1])
    make(tmp_path / "out", "result.xlsx", [1])
    spec = batch_spec(tmp_path)
    assert [p.name for p in ae.resolve_files(spec)] == ["a.xlsx", "b.csv"]
    assert [p.name for p in ae.resolve_files(batch_spec(tmp_path, patterns="*.CSV"))] == ["b.csv"]
    assert sorted(p.name for p in ae.resolve_files(batch_spec(tmp_path, recursive=True))) == ["a.xlsx", "b.csv", "deep.xlsx"]
    # output folder inside the input folder is never read back
    nested = batch_spec(tmp_path, output_dir=str(inn / "results"))
    make(inn / "results", "r.xlsx", [1])
    assert "r.xlsx" not in [p.name for p in ae.resolve_files(batch_spec(tmp_path, output_dir=str(inn / "results"), recursive=True))]
    # files still being written are left for the next run
    fresh = make(inn, "new.xlsx", [1], age=0)
    names = [p.name for p in ae.resolve_files(batch_spec(tmp_path, min_age_seconds=60))]
    assert "new.xlsx" not in names and "a.xlsx" in names
    # only new
    st = keep.stat()
    seen = {str(keep): (st.st_size, int(st.st_mtime))}
    assert "a.xlsx" not in [p.name for p in ae.resolve_files(spec, seen)]
    assert "a.xlsx" in [p.name for p in ae.resolve_files(batch_spec(tmp_path, only_new=False), seen)]
    keep.write_bytes(keep.read_bytes() + b"0")                                     # changed after being processed
    assert "a.xlsx" in [p.name for p in ae.resolve_files(spec, seen)]
    with pytest.raises(ae.AutomationError, match="input folder was not found"):
        ae.resolve_files(batch_spec(tmp_path, folder=str(tmp_path / "nope")))
    # fixed list keeps missing files so the engine reports them
    lst = batch_spec(tmp_path, input_mode="files", files=[str(keep), str(tmp_path / "gone.xlsx")])
    assert len(ae.resolve_files(lst)) == 2


# ------------------------------------------------------------------ run
def test_batch_job_runs_and_reports_processed_files(tmp_path):
    a, b = make(tmp_path / "in", "a.xlsx", [2, 1]), make(tmp_path / "in", "b.xlsx", [4, 3])
    spec = batch_spec(tmp_path)
    look = lookup_for(sort_data={"S": SORT})
    chk = ae.run_job(JobContext(), spec, look, dry_run=True)
    assert chk.status == "checked" and chk.total == 2 and not (tmp_path / "out").exists()
    out = ae.run_job(JobContext(), spec, look)
    assert (out.status, out.total, out.done, out.failed) == ("success", 2, 2, 0)
    assert sorted(Path(p).name for p in out.outputs) == ["a_sorted.xlsx", "b_sorted.xlsx"]
    assert rd.read_table(tmp_path / "out" / "a_sorted.xlsx")["k"].to_list() == [1, 2]
    assert {p for p, _, _ in out.processed} == {str(a), str(b)}
    seen = {p: (s, m) for p, s, m in out.processed}
    again = ae.run_job(JobContext(), spec, look, seen)
    assert again.status == "skipped" and again.summary == "No new files to process."


def test_batch_job_partial_and_failed_files_are_retried(tmp_path):
    make(tmp_path / "in", "good.xlsx", [2, 1])
    bad = make(tmp_path / "in", "bad.xlsx", [2, 1], col="other")
    out = ae.run_job(JobContext(), batch_spec(tmp_path), lookup_for(sort_data={"S": SORT}))
    assert (out.status, out.done, out.failed) == ("partial", 1, 1)
    assert str(bad) not in {p for p, _, _ in out.processed}            # a failed file is tried again next time


def test_workflow_job_and_missing_references(tmp_path):
    make(tmp_path / "in", "a.xlsx", [3, 1, 3])
    wf = we.Workflow("W", [we.WorkflowStep("data_cleaning", ce.CleaningOptions().to_dict(), "c"),
                           we.WorkflowStep("sort_data", SORT, "s")])
    spec = ae.JobSpec(kind="workflow", workflow="W", folder=str(tmp_path / "in"), output_dir=str(tmp_path / "out"),
                      min_age_seconds=0, write_report=True)
    out = ae.run_job(JobContext(), spec, lookup_for(workflow={"W": wf.to_config()}))
    assert out.status == "success" and out.done == 1 and out.report.endswith(".xlsx")
    assert rd.read_table(tmp_path / "out" / "a_W.xlsx")["k"].to_list() == [1, 3, 3]
    with pytest.raises(ae.AutomationError, match="no longer exists"):
        ae.run_job(JobContext(), spec, lookup_for())
    with pytest.raises(ae.AutomationError, match="no longer exist"):
        ae.run_job(JobContext(), batch_spec(tmp_path), lookup_for())
    with pytest.raises(ae.AutomationError, match="column|Column|not found"):
        ae.run_job(JobContext(), batch_spec(tmp_path, folder=str(tmp_path / "in")),
                   lookup_for(sort_data={"S": se.SortOptions(keys=[se.SortKey("zzz")]).to_dict()}))


def test_no_files_is_skipped_not_failed(tmp_path):
    (tmp_path / "in").mkdir()
    out = ae.run_job(JobContext(), batch_spec(tmp_path, only_new=False), lookup_for(sort_data={"S": SORT}))
    assert out.status == "skipped" and out.summary == "No matching files found."
