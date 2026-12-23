import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import sort_engine as se
from core.job import JobContext, OperationCancelled


def make(tmp_path, df=None, name="s.xlsx", extra=None):
    p = tmp_path / name
    sheets = {"Data": df if df is not None else pl.DataFrame({
        "id": [1, 2, 3, 4, 5], "name": ["bob", "Alice", "carol", None, "alice"], "score": [5, 9, 7, 1, 9]})}
    sheets.update(extra or {})
    wr.write_workbook(sheets, p, policy="overwrite")
    return p


def opts(tmp_path, *keys, **kw):
    return se.SortOptions(keys=list(keys), output_dir=str(tmp_path / "out"), **kw)


def plan_ids(tmp_path, *keys, df=None, **kw):
    p = make(tmp_path, df)
    plan = se.plan_sort(p, opts(tmp_path, *keys, **kw))
    return plan, plan._result


def test_text_case_insensitive_blank_last_stable(tmp_path):
    plan, r = plan_ids(tmp_path, se.SortKey("name"))
    assert r["id"].to_list() == [2, 5, 1, 3, 4]          # Alice, alice (stable), bob, carol, blank last


def test_descending_and_nulls_first(tmp_path):
    _, r = plan_ids(tmp_path, se.SortKey("name", descending=True, nulls_last=False))
    assert r["id"].to_list() == [4, 3, 1, 2, 5]


def test_case_sensitive(tmp_path):
    _, r = plan_ids(tmp_path, se.SortKey("name", case_sensitive=True))
    assert r["name"].to_list()[:2] == ["Alice", "alice"]


def test_multi_level_numbers(tmp_path):
    _, r = plan_ids(tmp_path, se.SortKey("score", descending=True), se.SortKey("name"))
    assert r["id"].to_list() == [2, 5, 3, 1, 4]


def test_natural_vs_text(tmp_path):
    df = pl.DataFrame({"f": ["file10", "file2", "file1"]})
    _, text = plan_ids(tmp_path, se.SortKey("f"), df=df)
    assert text["f"].to_list() == ["file1", "file10", "file2"]
    _, nat = plan_ids(tmp_path / "n", se.SortKey("f", mode="natural"), df=df) if (tmp_path / "n").mkdir() is None else None
    assert nat["f"].to_list() == ["file1", "file2", "file10"]


def test_number_mode_reads_text_and_reports_unreadable(tmp_path):
    df = pl.DataFrame({"v": ["1,250.50", "$40", "abc", "7", "-"]})
    plan, r = plan_ids(tmp_path, se.SortKey("v", mode="number"), df=df)
    assert r["v"].to_list() == ["7", "$40", "1,250.50", "abc", "-"]
    assert any("could not be read" in w for w in plan.warnings)


def test_date_mode_on_text(tmp_path):
    df = pl.DataFrame({"d": ["2024-03-01", "2023-12-31", "2024-01-15"]})
    _, r = plan_ids(tmp_path, se.SortKey("d", mode="date"), df=df)
    assert r["d"].to_list() == ["2023-12-31", "2024-01-15", "2024-03-01"]


def test_already_sorted_blocks(tmp_path):
    df = pl.DataFrame({"a": [1, 2, 3]})
    plan, _ = plan_ids(tmp_path, se.SortKey("a"), df=df)
    assert not plan.changed and not plan.can_run and any("already" in w for w in plan.warnings)


def test_original_row_column(tmp_path):
    plan, r = plan_ids(tmp_path, se.SortKey("score"), add_original_row=True)
    assert r.columns[-1] == "Original Row"
    assert dict(zip(r["id"].to_list(), r["Original Row"].to_list()))[4] == 5     # id 4 was Excel row 5


def test_plan_writes_nothing_and_execute(tmp_path):
    p = make(tmp_path)
    before = p.read_bytes()
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score")))
    assert plan.changed and not (tmp_path / "out").exists()
    assert plan.rows_in == plan.rows_out == 5 and plan.preview.height == 5 and plan.before.height == 5
    res = se.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0])
    assert out["id"].to_list() == [4, 1, 3, 2, 5] and p.read_bytes() == before


def test_keep_other_sheets(tmp_path):
    p = make(tmp_path, extra={"Other": pl.DataFrame({"x": [1]})})
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score"), keep_other_sheets=True))
    res = se.execute_job(JobContext(), plan)
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Data", "Other"]


def test_csv_output_and_selected_sheet(tmp_path):
    p = make(tmp_path, extra={"B": pl.DataFrame({"k": [3, 1, 2]})})
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("k"), sheet="b", output_format="csv"))
    res = se.execute_job(JobContext(), plan)
    assert res.output_files[0].endswith(".csv") and rd.read_table(res.output_files[0])["k"].to_list() == [1, 2, 3]


def test_validation(tmp_path):
    p = make(tmp_path)
    with pytest.raises(se.SortConfigError):
        se.plan_sort(p, opts(tmp_path))
    with pytest.raises(se.SortConfigError):
        se.plan_sort(p, opts(tmp_path, se.SortKey("score"), se.SortKey("SCORE")))
    with pytest.raises(se.TableOpConfigError, match="not found"):
        se.plan_sort(p, opts(tmp_path, se.SortKey("nope")))
    with pytest.raises(se.TableOpConfigError, match="Worksheet"):
        se.plan_sort(p, opts(tmp_path, se.SortKey("score"), sheet="zzz"))
    with pytest.raises(se.SortConfigError):
        se.plan_sort(p, opts(tmp_path, se.SortKey("score", mode="weird")))
    with pytest.raises(se.TableOpConfigError, match="output folder"):
        se.plan_sort(p, se.SortOptions(keys=[se.SortKey("score")]))


def test_overwrite_policies(tmp_path):
    p = make(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "s_sorted.xlsx").write_bytes(b"x")
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score"), overwrite="error"))
    assert plan.conflict and not plan.can_run
    with pytest.raises(FileExistsError):
        se.execute_job(JobContext(), plan)
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score")))
    assert plan.output_path.name == "s_sorted_1.xlsx" or plan.output_path.name != "s_sorted.xlsx"
    # the source can never be the output
    plan = se.plan_sort(p, se.SortOptions(keys=[se.SortKey("score")], output_dir=str(tmp_path),
                                          output_name="s", overwrite="overwrite"))
    assert plan.output_path != p


def test_cancel_and_released_plan(tmp_path):
    p = make(tmp_path)
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        se.plan_sort(p, opts(tmp_path, se.SortKey("score")), ctx)
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score")))
    plan.release()
    res = se.execute_job(JobContext(), plan)             # re-reads the unchanged source
    assert rd.read_table(res.output_files[0]).height == 5
    plan = se.plan_sort(p, opts(tmp_path, se.SortKey("score")))
    plan.release()
    wr.write_workbook({"Data": pl.DataFrame({"id": [1], "name": ["a"], "score": [1]})}, p, policy="overwrite")
    with pytest.raises(se.t.TableOpError, match="changed"):
        se.execute_job(JobContext(), plan)


def test_large_sort_fast(tmp_path):
    n = 100_000
    df = pl.DataFrame({"a": [(i * 7919) % n for i in range(n)]})
    plan, r = plan_ids(tmp_path, se.SortKey("a"), df=df)
    assert r["a"].to_list()[:3] == [0, 1, 2]
