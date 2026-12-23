import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import group_engine as ge
from core.job import JobContext

DF = pl.DataFrame({
    "region": ["N", "n ", " S", None, "N", "S"],
    "amt": ["10", "1,000", "x", "5", None, "2"],
    "n": [10, 2, 10, 2, 1, 1],
    "item": ["a", "b", "a", None, "a", "c"],
    "d": ["2024-01-05", "2024-03-01", None, "2024-02-01", "2024-01-01", "2024-05-05"],
})


def agg(*aggs, df=DF, **kw):
    return ge.aggregate_frame(df, ge.GroupOptions(aggs=list(aggs), **kw), 2)


def test_group_sum_average_count_rows():
    res, stats, detail, notes = agg(ge.Agg("amt", "sum"), ge.Agg("amt", "average", "Avg"), group_by=["region"])
    assert res.columns == ["region", "Rows", "Sum of amt", "Avg"]
    assert res["region"].to_list() == ["N", "S", None]                      # sorted, blank group last
    assert res["Rows"].to_list() == [3, 2, 1] and res["Sum of amt"].to_list() == [1010, 2, 5]
    assert res["Avg"].to_list() == [505, 2, 5]
    assert detail.to_dicts() == [{"Column": "amt", "Row": 4, "Value": "x", "Note": "not a number, left out"}]
    assert any("1 value(s)" in n for n in notes) and stats[0]["unreadable"] == "1"


def test_order_of_appearance_and_no_trim_options():
    res = agg(group_by=["region"], sort=False)[0]
    assert res["region"].to_list() == ["N", "S", None]
    res = agg(group_by=["region"], ignore_case=False, trim=False, sort=False)[0]
    assert res.height == 5 and "n " in res["region"].to_list()       # N, "n ", " S", S and blank are different


def test_numeric_group_sorts_numerically_and_total_row():
    assert agg(group_by=["n"])[0]["n"].to_list() == [1, 2, 10]
    res = agg(ge.Agg("n", "sum"))[0]
    assert res.columns == ["Rows", "Sum of n"] and res.row(0) == (6, 26)


def test_min_max_median_count_unique_first_last_join():
    res = agg(ge.Agg("n", "min"), ge.Agg("n", "max"), ge.Agg("n", "median"), ge.Agg("item", "count"),
              ge.Agg("item", "count_unique"), ge.Agg("item", "first"), ge.Agg("item", "last"),
              ge.Agg("item", "join"), ge.Agg("d", "min"), group_by=["region"], count_rows=False)[0]
    n = res.row(0, named=True)
    assert (n["Min of n"], n["Max of n"], n["Median of n"]) == (1, 10, 2)
    assert (n["Count of item"], n["Unique count of item"], n["First of item"], n["Last of item"]) == (3, 2, "a", "a")
    assert n["Values of item"] == "a, b" and n["Min of d"] == "2024-01-01"
    blank = res.row(2, named=True)
    assert blank["Count of item"] == 0 and blank["First of item"] is None


def test_min_max_text_numbers_vs_text():
    assert agg(ge.Agg("amt", "max"), group_by=[])[0]["Max of amt"][0] == "x"      # "x" makes it a text column
    num = pl.DataFrame({"a": ["10", "9", "1,000"]})
    assert agg(ge.Agg("a", "max"), df=num)[0]["Max of a"][0] == 1000


def test_validation():
    with pytest.raises(ge.GroupConfigError, match="at least one"):
        ge.validate_options(ge.GroupOptions(count_rows=False))
    with pytest.raises(ge.GroupConfigError, match="Unknown calculation"):
        ge.validate_options(ge.GroupOptions(aggs=[ge.Agg("a", "zzz")]))
    with pytest.raises(ge.GroupConfigError, match="Choose a column"):
        ge.validate_options(ge.GroupOptions(aggs=[ge.Agg("", "sum")]))
    with pytest.raises(ge.GroupConfigError, match="two columns named"):
        ge.validate_options(ge.GroupOptions(aggs=[ge.Agg("a", "sum", "X"), ge.Agg("b", "sum", "x")]))
    with pytest.raises(ge.GroupConfigError, match="listed twice"):
        ge.validate_options(ge.GroupOptions(group_by=["a", "A"], aggs=[ge.Agg("a", "sum")]))
    with pytest.raises(ge.GroupConfigError, match="dates"):
        agg(ge.Agg("dt", "sum"), df=pl.DataFrame({"dt": [__import__("datetime").date(2024, 1, 1)]}))
    with pytest.raises(ge.t.TableOpConfigError, match="not found"):
        agg(group_by=["zzz"])
    assert ge.GroupOptions.from_dict(ge.GroupOptions(aggs=[ge.Agg("a", "sum")]).to_dict()).aggs[0].func == "sum"


@pytest.fixture
def xlsx(tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF}, p, policy="overwrite")
    return p


def test_plan_execute_and_release(xlsx, tmp_path):
    o = ge.GroupOptions(group_by=["region"], aggs=[ge.Agg("n", "sum")], output_dir=str(tmp_path / "out"))
    plan = ge.plan_group(xlsx, o)
    assert plan.can_run and plan.rows_out == 3 and plan.rows_in == 6 and not (tmp_path / "out").exists()
    plan.release()
    res = ge.execute_job(JobContext(), plan)
    out = rd.read_table(res.output_files[0], "Data")
    assert out["Sum of n"].to_list() == [13, 11, 2] and out.columns == ["region", "Rows", "Sum of n"]
    assert rd.read_table(xlsx, "Data").height == 6
