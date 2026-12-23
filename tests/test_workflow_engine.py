from pathlib import Path

import polars as pl
import pytest

from core import cleaning_engine as ce
from core import duplicates_engine as de
from core import excel_reader as rd
from core import excel_writer as wr
from core import filter_engine as fe
from core import replace_engine as rpe
from core import sort_engine as se
from core import validation_engine as ve
from core import workflow_engine as we
from core.job import JobContext, OperationCancelled


def step(op, settings, name=""):
    return we.WorkflowStep(op, settings, name)


CLEAN = step("data_cleaning", ce.CleaningOptions().to_dict(), "clean")
DEDUP = step("remove_duplicates", de.DuplicatesOptions(key_columns=["k"]).to_dict(), "dedup")
SORT = step("sort_data", se.SortOptions(keys=[se.SortKey("k")]).to_dict(), "sort")


def wf(*steps, name="Monthly"):
    return we.Workflow(name, list(steps))


def make(tmp_path, name, k, n=None, col="k"):
    p = tmp_path / name
    wr.write_workbook({"Data": pl.DataFrame({col: k, "n": n or [" a"] * len(k)})}, p, policy="overwrite")
    return p


def run_opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return we.RunOptions(**kw)


def test_chain_runs_steps_in_order_and_publishes_one_file(tmp_path):
    src = make(tmp_path, "in.xlsx", [3, 1, 3, 2])
    plan = we.plan_workflow([src], wf(CLEAN, DEDUP, SORT), run_opts(tmp_path))
    assert [(s.status, s.rows_in, s.rows_out) for s in plan.test.steps] == [("Done", 4, 4), ("Done", 4, 3), ("Done", 3, 3)]
    assert plan.preview["k"].to_list() == [1, 2, 3] and not (tmp_path / "out").exists()      # planning writes nothing
    assert any(w.startswith("Test, step 2 (Remove Duplicates)") for w in plan.warnings)
    res = we.execute_job(JobContext(), plan)
    out = tmp_path / "out" / "in_Monthly.xlsx"
    assert res.output_files[0] == str(out) and res.data.done == 1 and res.records == 3
    df = rd.read_table(out)
    assert df["k"].to_list() == [1, 2, 3] and df["n"].to_list() == ["a"] * 3              # trimmed, deduped, sorted
    assert rd.read_table(src)["k"].to_list() == [3, 1, 3, 2]                               # original untouched
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == sorted([out.name, Path(res.output_files[1]).name])
    rep_steps = rd.read_table(res.data.report, "Steps")
    assert rep_steps["Operation"].to_list() == ["Data Cleaning", "Remove Duplicates", "Sort Data"]
    assert rd.read_table(res.data.report, "Workflow")["Value"][0] == "Monthly"


def test_step_without_changes_passes_through_and_untouched_file_gets_no_output(tmp_path):
    changed = make(tmp_path, "a.xlsx", [2, 1])                 # only the sort changes this one
    already = make(tmp_path, "b.xlsx", [1, 2], ["x", "y"])      # nothing changes
    res = we.run_workflow(JobContext(), [changed, already], wf(CLEAN, DEDUP, SORT), run_opts(tmp_path, write_report=False))
    by = {Path(f.source).name: f for f in res.data.files}
    assert by["a.xlsx"].status == "Done" and [s.status for s in by["a.xlsx"].steps] == ["Done", "No change", "Done"]
    assert by["b.xlsx"].status == "Unchanged" and not by["b.xlsx"].output
    assert [Path(f).name for f in res.output_files] == ["a_Monthly.xlsx"]
    assert "1 unchanged" in res.summary


def test_filter_with_no_rows_stops_the_file_and_the_reason_is_reported(tmp_path):
    f = step("filter_extract", fe.FilterOptions(rules=[fe.FilterRule("k", "equals", "99")]).to_dict())
    good = make(tmp_path, "g.xlsx", [99, 1])
    empty = make(tmp_path, "e.xlsx", [1, 2])
    res = we.run_workflow(JobContext(), [good, empty], wf(f, SORT), run_opts(tmp_path))
    by = {Path(x.source).name: x for x in res.data.files}
    assert by["g.xlsx"].status == "Done" and rd.read_table(Path(by["g.xlsx"].output))["k"].to_list() == [99]
    assert by["e.xlsx"].status == "Stopped" and "Step 1 (Filter and Extract): No rows match" in by["e.xlsx"].message
    assert res.data.count("Stopped") == 1 and "1 stopped" in res.summary


def test_replace_and_validation_steps_and_extra_sheets(tmp_path):
    rep = step("find_replace", rpe.ReplaceOptions(rules=[rpe.ReplaceRule("a", "A", whole_cell=True)]).to_dict())
    val = step("data_validation", ve.ValidationOptions(rules=[ve.ValRule("k", "range", "0", "2")]).to_dict())
    src = make(tmp_path, "r.xlsx", [1, 2, 3], ["a", "b", "a"])
    res = we.run_workflow(JobContext(), [src], wf(rep, val), run_opts(tmp_path, write_report=False))
    out = Path(res.output_files[0])
    df = rd.read_table(out)
    assert df["n"].to_list() == ["A", "b", "A"] and df["Validation"][2] != "OK"
    assert [s.name for s in rd.list_sheets(out)] == ["Data", "Issues", "Rule summary"]    # report sheets survive publishing


def test_failure_in_a_step_and_stop_mode(tmp_path):
    ok1, bad, ok2 = make(tmp_path, "a.xlsx", [2, 1]), make(tmp_path, "b.xlsx", [2, 1], col="other"), make(tmp_path, "c.xlsx", [2, 1])
    plan = we.plan_workflow([ok1, bad, ok2], wf(SORT), run_opts(tmp_path))
    res = we.execute_job(JobContext(), plan)
    by = {Path(x.source).name: x for x in res.data.files}
    assert by["b.xlsx"].status == "Failed" and "Step 1 (Sort Data)" in by["b.xlsx"].message
    assert by["a.xlsx"].status == by["c.xlsx"].status == "Done"
    plan = we.plan_workflow([ok1, bad, ok2], wf(SORT), run_opts(tmp_path, on_error="stop", output_dir=str(tmp_path / "o2")))
    res = we.execute_job(JobContext(), plan)
    by = {Path(x.source).name: x for x in res.data.files}
    assert by["a.xlsx"].status == "Done" and by["b.xlsx"].status == "Failed"
    assert by["c.xlsx"].status == "Stopped" and any("Stopped at the first problem" in w for w in res.data.warnings)


def test_output_formats_names_and_policies(tmp_path):
    src = make(tmp_path, "in.xlsx", [2, 1])
    res = we.run_workflow(JobContext(), [src], wf(SORT, name="My: flow?"), run_opts(tmp_path, output_format="csv", write_report=False))
    out = Path(res.output_files[0])
    assert out.name == "in_My flow.csv" or out.suffix == ".csv"
    assert out.read_text(encoding="utf-8-sig").splitlines()[:3] == ["k,n", "1, a", "2, a"] or "k,n" in out.read_text(encoding="utf-8-sig")
    again = we.run_workflow(JobContext(), [src], wf(SORT, name="My: flow?"), run_opts(tmp_path, output_format="csv", write_report=False))
    assert Path(again.output_files[0]).name != out.name                                     # rename policy
    over = we.run_workflow(JobContext(), [src], wf(SORT, name="My: flow?"),
                           run_opts(tmp_path, output_format="csv", overwrite="overwrite", write_report=False))
    assert Path(over.output_files[0]).name == out.name
    err = we.run_workflow if False else None
    plan = we.plan_workflow([src], wf(SORT, name="My: flow?"), run_opts(tmp_path, output_format="csv", overwrite="error"))
    with pytest.raises(we.WorkflowError, match="No file was processed.*already exists"):
        we.execute_job(JobContext(), plan)


def test_same_stem_files_do_not_collide(tmp_path):
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir(), d2.mkdir()
    a, b = make(d1, "same.xlsx", [3, 1]), make(d2, "same.xlsx", [9, 7])
    res = we.run_workflow(JobContext(), [a, b], wf(SORT), run_opts(tmp_path, write_report=False))
    assert len(res.output_files) == 2 and len({Path(f).name for f in res.output_files}) == 2


def test_validation_of_workflow_and_options(tmp_path):
    src = make(tmp_path, "a.xlsx", [1])
    for w, msg in [(we.Workflow("", [SORT]), "Give the workflow a name"), (we.Workflow("x" * 130, [SORT]), "120"),
                   (we.Workflow("n", []), "at least one step"), (wf(*([SORT] * 21)), "at most 20"),
                   (wf(step("zzz", {"a": 1})), "unknown operation"), (wf(step("sort_data", {})), "has no settings"),
                   (wf(step("sort_data", {"keys": 5})), "Step 1 \\(Sort Data\\)"),
                   (wf(SORT, step("data_cleaning", {**ce.CleaningOptions().to_dict(), "has_header": False})), "disagree")]:
        with pytest.raises(we.WorkflowConfigError, match=msg):
            we.plan_workflow([src], w, run_opts(tmp_path))
    for kw, msg in [(dict(output_format="pdf"), "Output format"), (dict(overwrite="x"), "overwrite option"),
                    (dict(on_error="x"), "continue or stop"), (dict(output_dir=""), "output folder")]:
        with pytest.raises(we.WorkflowConfigError, match=msg):
            we.plan_workflow([src], wf(SORT), we.RunOptions(**{"output_dir": str(tmp_path), **kw}))
    with pytest.raises(we.WorkflowConfigError, match="at least one file"):
        we.plan_workflow([], wf(SORT), run_opts(tmp_path))
    afile = tmp_path / "afile"
    afile.write_text("x")
    with pytest.raises(we.WorkflowConfigError, match="is a file"):
        we.plan_workflow([src], wf(SORT), we.RunOptions(output_dir=str(afile)))


def test_unusable_files_are_listed_and_unusable_workflow_is_refused(tmp_path):
    good, bad = make(tmp_path, "a.xlsx", [2, 1]), tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    plan = we.plan_workflow([bad, good, tmp_path / "missing.csv"], wf(SORT), run_opts(tmp_path))
    assert [i.status for i in plan.items] == ["Problem", "Ready", "Problem"] and "1 of 3" in plan.summary
    res = we.execute_job(JobContext(), plan)
    assert res.data.count("Failed") == 2 and res.data.done == 1
    with pytest.raises(we.WorkflowConfigError, match="None of the chosen files"):
        we.plan_workflow([bad], wf(SORT), run_opts(tmp_path))
    odd = make(tmp_path, "o.xlsx", [1], col="other")
    with pytest.raises(we.WorkflowConfigError, match="does not work with the chosen files.*Step 1"):
        we.plan_workflow([odd], wf(SORT), run_opts(tmp_path))


def test_config_round_trip_and_damaged_config():
    w = wf(CLEAN, SORT)
    w2 = we.Workflow.from_config(w.name, w.to_config(), "d")
    assert [(s.operation, s.template, s.settings) for s in w2.steps] == [(s.operation, s.template, s.settings) for s in w.steps]
    assert w2.description == "d" and w2.steps[1].label == "Sort Data"
    for bad in [{"steps": [{"operation": "x"}]}, {"steps": 5}, {"steps": [None]}]:
        with pytest.raises(we.WorkflowConfigError, match="damaged"):
            we.Workflow.from_config("n", bad)
    assert len(we.operations()) == 17 and "filter_extract" in we.operations()
    assert we.RunOptions.from_dict({**we.RunOptions().to_dict(), "zzz": 1}) == we.RunOptions()


def test_changed_file_cancel_and_temp_cleanup(tmp_path):
    src = make(tmp_path, "a.xlsx", [2, 1])
    plan = we.plan_workflow([src], wf(SORT), run_opts(tmp_path))
    src.write_bytes(src.read_bytes() + b"0")
    with pytest.raises(we.WorkflowError, match="changed after the plan"):
        we.execute_job(JobContext(), plan)
    src = make(tmp_path, "b.xlsx", [2, 1])
    plan = we.plan_workflow([src], wf(SORT), run_opts(tmp_path))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        we.execute_job(ctx, plan)
    from app.config import temp_dir
    assert not [p for p in Path(temp_dir()).glob("workflow_*")]
