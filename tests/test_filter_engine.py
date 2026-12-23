import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import filter_engine as fe
from core.filter_engine import FilterConfigError, FilterError, FilterOptions, FilterRule as R
from core.job import JobContext, OperationCancelled


def frame():
    return pl.DataFrame({
        "id": [1, 2, 3, 4, 5, 6],
        "name": ["Alice", "bob", "Carol", " ALICE ", None, "Dave"],
        "region": ["N", "S", "N", "E", "S", ""],
        "amount": [10.0, 25.5, 100.0, None, 7.0, 60.0],
        "when": [dt.date(2024, 1, 5), dt.date(2024, 3, 1), dt.date(2024, 3, 31), None, dt.date(2023, 12, 31),
                 dt.date(2024, 6, 1)],
        "code": ["007", "10", "2", "1,500", "abc", None],
        "ok": [True, False, True, None, False, True],
    })


def ids(rules, combine="all", df=None):
    df = frame() if df is None else df
    mask = fe.build_mask(df, rules, combine)
    return df.filter(mask)["id"].to_list()


def test_text_rules_ignore_case_and_spaces():
    assert ids([R("name", "equals", "alice")]) == [1, 4]
    assert ids([R("name", "equals", "alice", case_sensitive=True)]) == []
    assert ids([R("name", "contains", "o")]) == [2, 3]
    assert ids([R("name", "starts_with", "ca")]) == [3]
    assert ids([R("name", "ends_with", "E")]) == [1, 4, 6]
    assert ids([R("name", "in_list", "bob; dave\ncarol")]) == [2, 3, 6]


def test_negative_rules_include_empty_cells():
    assert ids([R("name", "not_equals", "alice")]) == [2, 3, 5, 6]
    assert ids([R("name", "not_contains", "a")]) == [2, 5]
    assert ids([R("region", "equals", "")]) == [6]
    assert ids([R("region", "not_equals", "")]) == [1, 2, 3, 4, 5]


def test_empty_and_not_empty():
    assert ids([R("name", "empty")]) == [5]
    assert ids([R("region", "empty")]) == [6]
    assert ids([R("amount", "not_empty")]) == [1, 2, 3, 5, 6]


def test_numeric_comparisons():
    assert ids([R("amount", "gt", "25.5")]) == [3, 6]
    assert ids([R("amount", "gte", "25.5")]) == [2, 3, 6]
    assert ids([R("amount", "lt", "10")]) == [5]
    assert ids([R("amount", "between", "10", "60")]) == [1, 2, 6]
    assert ids([R("amount", "equals", "7")]) == [5]
    assert ids([R("amount", "in_list", "7;100")]) == [3, 5]
    assert ids([R("amount", "gt", "1,000")]) == []
    assert ids([R("id", "lte", "2")]) == [1, 2]


def test_text_column_with_numbers_is_compared_numerically():
    assert ids([R("code", "gt", "5")]) == [1, 2, 4]          # "007"=7, "10", "1,500"; "abc"/empty never match
    assert ids([R("code", "between", "1", "20")]) == [1, 2, 3]


def test_dates():
    assert ids([R("when", "gte", "2024-03-01")]) == [2, 3, 6]
    assert ids([R("when", "lt", "01/01/2024")]) == [5]
    assert ids([R("when", "between", "2024-01-01", "31/03/2024")]) == [1, 2, 3]
    assert ids([R("when", "equals", "2024-03-31")]) == [3]
    dtf = frame().with_columns(pl.col("when").cast(pl.Datetime("us")))
    assert ids([R("when", "gte", "2024-03-31")], df=dtf) == [3, 6]


def test_booleans_and_regex():
    assert ids([R("ok", "equals", "yes")]) == [1, 3, 6]
    assert ids([R("ok", "not_equals", "true")]) == [2, 4, 5]
    assert ids([R("name", "regex", r"^(alice|bob)$")]) == [1, 2, 4]          # surrounding spaces ignored
    assert ids([R("name", "regex", r"^(alice|bob)$", case_sensitive=True)]) == [2]


def test_combine_all_any():
    rules = [R("region", "equals", "N"), R("amount", "gt", "50")]
    assert ids(rules, "all") == [3]
    assert ids(rules, "any") == [1, 3, 6]


@pytest.mark.parametrize("rule", [
    R("nope", "equals", "x"), R("amount", "equals", "abc"), R("amount", "gt", ""), R("when", "gt", "yesterday"),
    R("name", "regex", "("), R("ok", "equals", "maybe"), R("amount", "between", "5", ""), R("id", "bogus", "1"),
    R("amount", "between", "60", "10"), R("name", "in_list", " ; "), R("ok", "gt", "1"),
])
def test_bad_rules_give_readable_errors(rule):
    with pytest.raises(FilterConfigError):
        fe.build_mask(frame(), [rule], "all")


def test_no_rules_and_bad_combine():
    with pytest.raises(FilterConfigError, match="at least one rule"):
        fe.build_mask(frame(), [], "all")
    with pytest.raises(FilterConfigError):
        fe.build_mask(frame(), [R("id", "equals", "1")], "xor")


# --------------------------------------------------------------------------- plan / execute
def src_file(tmp_path, name="data.xlsx"):
    p = tmp_path / name
    df = frame()
    if name.endswith("xlsx"):
        wr.write_workbook({"S": df}, p, policy="overwrite")
    else:
        wr.write_table(df, p, fmt=name.rsplit(".", 1)[1], policy="overwrite")
    return str(p)


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    kw.setdefault("rules", [R("region", "equals", "N")])
    return FilterOptions(**kw)


def test_plan_counts_and_no_disk_writes(tmp_path):
    plan = fe.plan_filter(src_file(tmp_path), opts(tmp_path, rules=[R("region", "equals", "N"), R("amount", "gt", "50")],
                                                   combine="any"))
    assert (plan.total_rows, plan.matching, plan.non_matching) == (6, 3, 3)
    assert plan.rule_counts == [("region equals N", 2), ("amount is greater than 50", 2)]
    assert plan.sample_matching.height == 3 and plan.can_run
    assert not (tmp_path / "out").exists()
    assert plan.to_rows()[0]["rows"] == "3" and plan.rule_rows()[0]["alone"] == "2"
    assert "3 of 6 rows match" in plan.summary()


def test_execute_matching_only(tmp_path):
    res = fe.run_filter(JobContext(), src_file(tmp_path), opts(tmp_path))
    out = res.output_files
    assert len(out) == 1 and Path(out[0]).name == "data_filtered.xlsx"
    df = rd.read_table(out[0])
    assert df["id"].to_list() == [1, 3] and df.columns == frame().columns


def test_both_as_files_and_as_sheets(tmp_path):
    res = fe.run_filter(JobContext(), src_file(tmp_path), opts(tmp_path, outputs="both", output_format="csv"))
    names = sorted(Path(p).name for p in res.output_files)
    assert names == ["data_filtered_matching.csv", "data_filtered_non-matching.csv"]
    assert sum(rd.read_table(p).height for p in res.output_files) == 6
    res = fe.run_filter(JobContext(), src_file(tmp_path), opts(tmp_path, outputs="both", layout="sheets",
                                                              output_name="split"))
    path = res.output_files[0]
    assert [s.name for s in rd.list_sheets(path)] == ["Matching", "Non-matching"]
    assert rd.read_table(path, "Non-matching").height == 4


def test_keep_columns_subset(tmp_path):
    plan = fe.plan_filter(src_file(tmp_path), opts(tmp_path, keep_columns=["AMOUNT", "id"]))
    assert plan.columns == ["id", "amount"]
    out = fe.execute_filter(JobContext(), plan).output_files[0]
    assert rd.read_table(out).columns == ["id", "amount"]
    with pytest.raises(FilterConfigError, match="not found"):
        fe.plan_filter(src_file(tmp_path), opts(tmp_path, keep_columns=["zzz"]))


def test_empty_result_handling(tmp_path):
    plan = fe.plan_filter(src_file(tmp_path), opts(tmp_path, rules=[R("region", "equals", "ZZZ")]))
    assert plan.matching == 0 and not plan.can_run and any("No row matches" in w for w in plan.warnings)
    with pytest.raises(FilterError, match="no rows"):
        fe.execute_filter(JobContext(), plan)
    both = fe.plan_filter(src_file(tmp_path), opts(tmp_path, rules=[R("region", "equals", "ZZZ")], outputs="both",
                                                   output_format="csv"))
    res = fe.execute_filter(JobContext(), both)
    assert len(res.output_files) == 1 and any("not written" in w for w in res.data.warnings)


def test_validation_errors(tmp_path):
    s = src_file(tmp_path)
    for kw in ({"outputs": "x"}, {"layout": "sheets", "output_format": "csv"}, {"output_format": "pdf"},
               {"overwrite": "x"}, {"output_dir": ""}, {"rules": []}, {"sheet": "Nope"}):
        with pytest.raises(FilterConfigError):
            fe.plan_filter(s, opts(tmp_path, **kw))
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    with pytest.raises(FilterConfigError):
        fe.plan_filter(bad, opts(tmp_path))


def test_csv_source_and_no_header(tmp_path):
    p = tmp_path / "n.csv"
    p.write_text("1,a\n2,b\n3,a\n")
    plan = fe.plan_filter(p, opts(tmp_path, has_header=False, rules=[R(rd.read_table(p, has_header=False).columns[1],
                                                                       "equals", "a")], output_format="csv"))
    assert plan.matching == 2


def test_overwrite_policies_and_source_protection(tmp_path):
    s = src_file(tmp_path)
    o = opts(tmp_path)
    first = fe.run_filter(JobContext(), s, o).output_files[0]
    second = fe.run_filter(JobContext(), s, o).output_files[0]
    assert Path(second).name == "data_filtered_1.xlsx" and Path(first).exists()
    over = fe.run_filter(JobContext(), s, opts(tmp_path, overwrite="overwrite")).output_files[0]
    assert Path(over).name == "data_filtered.xlsx"
    plan = fe.plan_filter(s, opts(tmp_path, overwrite="error"))
    assert plan.conflict and not plan.can_run
    with pytest.raises(FileExistsError):
        fe.execute_filter(JobContext(), plan)
    same = FilterOptions(rules=[R("id", "gt", "0")], output_dir=str(tmp_path), output_name="data",
                         overwrite="overwrite")
    out = fe.run_filter(JobContext(), s, same).output_files[0]
    assert Path(out).name != "data.xlsx" and rd.read_table(s).height == 6


def test_cancel_leaves_nothing(tmp_path):
    plan = fe.plan_filter(src_file(tmp_path), opts(tmp_path, outputs="both", output_format="csv"))
    ctx = JobContext(lambda pct, msg: ctx.cancel() if "non-matching" in msg else None)
    with pytest.raises(OperationCancelled):
        fe.execute_filter(ctx, plan)
    assert not (tmp_path / "out").exists()
    from app.config import temp_dir
    assert list(temp_dir().iterdir()) == []


def test_commit_failure_rolls_back(tmp_path, monkeypatch):
    s = src_file(tmp_path)
    o = opts(tmp_path, outputs="both", output_format="csv", overwrite="overwrite")
    fe.run_filter(JobContext(), s, o)
    before = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    plan = fe.plan_filter(s, o)
    real, n = fe._move, {"c": 0}

    def flaky(a, b):
        n["c"] += 1
        if n["c"] == 4:
            raise OSError("boom")
        real(a, b)
    monkeypatch.setattr(fe, "_move", flaky)
    with pytest.raises(OSError):
        fe.execute_filter(JobContext(), plan)
    monkeypatch.undo()
    assert {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()} == before


def test_released_plan_rereads_and_detects_change(tmp_path):
    s = src_file(tmp_path)
    plan = fe.plan_filter(s, opts(tmp_path))
    plan.release()
    assert fe.execute_filter(JobContext(), plan).records == 2
    plan2 = fe.plan_filter(s, opts(tmp_path, output_name="two"))
    plan2.release()
    wr.write_workbook({"S": frame().head(3)}, s, policy="overwrite")
    with pytest.raises(FilterError, match="changed"):
        fe.execute_filter(JobContext(), plan2)


def test_options_roundtrip():
    o = FilterOptions(rules=[R("a", "gt", "1")])
    assert FilterOptions.from_dict({**o.to_dict(), "junk": 1}) == o


def test_larger_data_performance(tmp_path):
    n = 200_000
    df = pl.DataFrame({"id": range(n), "g": [f"G{i % 50}" for i in range(n)], "v": [i * 0.5 for i in range(n)]})
    p = tmp_path / "big.csv"
    wr.write_table(df, p, fmt="csv", policy="overwrite")
    plan = fe.plan_filter(p, FilterOptions(rules=[R("g", "in_list", "G1;G2"), R("v", "gt", "1000")],
                                           output_dir=str(tmp_path / "o"), output_format="csv"))
    assert plan.matching == sum(1 for i in range(n) if i % 50 in (1, 2) and i * 0.5 > 1000)
