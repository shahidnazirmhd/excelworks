import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import pivot_engine as pe
from core.job import JobContext

DF = pl.DataFrame({"region": ["N", "n", "S", "S", None, "N"], "month": ["Jan", "Jan", "Feb", "Jan", "Feb", "Mar"],
                   "amt": ["10", "5", "7", "x", "3", "1,000"]})


def pivot(**kw):
    base = dict(index=["region"], pivot_column="month", value_column="amt", func="sum")
    base.update(kw)
    return pe.pivot_frame(DF, pe.PivotOptions(**base))


def test_pivot_sum_sorted_and_unreadable_note():
    res, stats, notes = pivot()
    assert res.columns == ["region", "Feb", "Jan", "Mar"]
    assert res["region"].to_list() == ["N", "S", None]
    assert res["Jan"].to_list() == [15, None, None] and res["Feb"].to_list() == [None, 7, 3] and res["Mar"][0] == 1000
    assert notes == ["1 value(s) in 'amt' are not numbers and were left out."]
    assert {"item": "New columns (values of month)", "value": "3"} in stats


def test_pivot_order_fill_totals():
    res = pivot(sort_columns=False, fill_value="0", totals=True)[0]
    assert res.columns == ["region", "Jan", "Feb", "Mar", "Total"]
    assert res.row(0) == ("N", 15, 0, 1000, 1015) and res["region"][-1] == "Total" and res["Total"][-1] == 1025


def test_pivot_count_average_min_max_first():
    assert pivot(func="count", value_column="")[0]["Jan"].to_list() == [2, 1, None]
    assert pivot(func="average", index=["month"], pivot_column="region", value_column="amt")[0].columns[0] == "month"
    nums = pl.DataFrame({"k": ["a", "a", "b"], "c": ["x", "x", "y"], "v": [1, 5, 3]})
    o = lambda f: pe.pivot_frame(nums, pe.PivotOptions(index=["k"], pivot_column="c", value_column="v", func=f))[0]
    assert o("max")["x"].to_list() == [5, None] and o("min")["x"][0] == 1 and o("average")["x"][0] == 3
    assert o("first")["y"].to_list() == [None, 3]


def test_numeric_pivot_values_sort_as_numbers_and_blank_header():
    d = pl.DataFrame({"i": [1, 1, 2], "q": ["10", "2", None], "v": [1, 2, 3]})
    res = pe.pivot_frame(d, pe.PivotOptions(index=["i"], pivot_column="q", value_column="v"))[0]
    assert res.columns == ["i", "2", "10", "(blank)"]


def test_pivot_errors():
    for kw, msg in [(dict(index=[]), "index column"), (dict(pivot_column=""), "headers"),
                    (dict(func="zzz"), "Unknown calculation"), (dict(value_column=""), "values to calculate"),
                    (dict(func="average", totals=True), "sum and count"), (dict(pivot_column="region"), "different")]:
        base = dict(index=["region"], pivot_column="month", value_column="amt", func="sum")
        base.update(kw)
        with pytest.raises(pe.PivotConfigError, match=msg):
            pe.validate_options(pe.PivotOptions(**base))
    many = pl.DataFrame({"i": [1] * 600, "c": [str(n) for n in range(600)], "v": [1] * 600})
    with pytest.raises(pe.PivotConfigError, match="500"):
        pe.pivot_frame(many, pe.PivotOptions(index=["i"], pivot_column="c", value_column="v"))
    with pytest.raises(pe.PivotConfigError, match="dates"):
        pe.pivot_frame(pl.DataFrame({"i": [1], "c": ["a"], "v": [__import__("datetime").date(2024, 1, 1)]}),
                       pe.PivotOptions(index=["i"], pivot_column="c", value_column="v"))


def test_total_name_clash_and_header_equals_index_name():
    d = pl.DataFrame({"i": ["a"], "c": ["i"], "v": [1]})
    res = pe.pivot_frame(d, pe.PivotOptions(index=["i"], pivot_column="c", value_column="v"))[0]
    assert res.columns == ["i", "i (2)"]
    d = pl.DataFrame({"i": ["a"], "c": ["Total"], "v": [1]})
    res = pe.pivot_frame(d, pe.PivotOptions(index=["i"], pivot_column="c", value_column="v", totals=True))[0]
    assert res.columns == ["i", "Total (2)", "Total"]


W = pl.DataFrame({"id": [1, 2], "jan": [5, None], "feb": [6, 7], "note": ["a", "b"]})


def unpivot(**kw):
    base = dict(mode="unpivot", id_columns=["id"], value_columns=["jan", "feb"])
    base.update(kw)
    return pe.unpivot_frame(W, pe.PivotOptions(**base))


def test_unpivot_order_and_drop_empty():
    res, stats, _n = unpivot()
    assert res.columns == ["id", "Attribute", "Value"]
    assert res.rows() == [(1, "jan", 5), (1, "feb", 6), (2, "feb", 7)]
    assert {"item": "Empty values left out", "value": "1"} in stats
    assert unpivot(drop_empty=False)[0].height == 4


def test_unpivot_mixed_types_become_text_and_names():
    res, _s, notes = unpivot(value_columns=["jan", "note"], variable_name="Field", value_name="Val", drop_empty=False)
    assert res["Val"].dtype == pl.String and res["Field"].to_list() == ["jan", "note", "jan", "note"]
    assert notes and "text" in notes[0]


def test_unpivot_errors():
    for kw, msg in [(dict(value_columns=[]), "at least one column"), (dict(variable_name=""), "names"),
                    (dict(variable_name="x", value_name="X"), "different names"),
                    (dict(value_columns=["id"]), "both an id")]:
        with pytest.raises(pe.PivotConfigError, match=msg):
            pe.validate_options(pe.PivotOptions(**{**dict(mode="unpivot", id_columns=["id"], value_columns=["jan"]), **kw}))
    with pytest.raises(pe.PivotConfigError, match="already used"):
        unpivot(variable_name="id")
    with pytest.raises(pe.PivotConfigError, match="pivot or unpivot"):
        pe.validate_options(pe.PivotOptions(mode="x"))


def test_plan_execute_both_modes(tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF}, p, policy="overwrite")
    o = pe.PivotOptions(index=["region"], pivot_column="month", value_column="amt", totals=True,
                        output_dir=str(tmp_path / "out"))
    plan = pe.plan_pivot(p, o)
    assert plan.can_run and plan.cols_out == 5 and not (tmp_path / "out").exists()
    res = pe.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data")["Total"].to_list()[-1] == 1025
    q = tmp_path / "w.xlsx"
    wr.write_workbook({"Data": W}, q, policy="overwrite")
    o = pe.PivotOptions(mode="unpivot", id_columns=["id"], value_columns=["jan", "feb"], output_dir=str(tmp_path / "out"))
    plan = pe.plan_pivot(q, o)
    plan.release()
    res = pe.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data").height == 3
    assert res.output_files[0].endswith("w_unpivot.xlsx")
