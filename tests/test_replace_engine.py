import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import replace_engine as re_
from core.job import JobContext, OperationCancelled
from core.replace_engine import ReplaceConfigError, ReplaceError, ReplaceOptions, ReplaceRule as R


def frame():
    return pl.DataFrame({
        "id": [1, 2, 3, 4, 5],
        "name": ["Foo Bar", "foo", "barfoo", None, "Cost $5 (new)"],
        "note": ["N/A", "n/a", "", "NA", "ok"],
        "amount": [10, 20, 30, 40, 50],
        "when": [dt.date(2024, 1, 5)] * 5,
    })


def run_frame(rules, df=None, **kw):
    df = frame() if df is None else df
    o = ReplaceOptions(rules=rules, **kw)
    stats = [re_.RuleStat(i, r.describe()) for i, r in enumerate(rules, 1)]
    res = re_.apply_to_frame("S", df, o, stats, 2)
    return res, stats


def col(res, name):
    return res.frame[name].to_list()


def test_literal_partial_ignores_case():
    res, stats = run_frame([R("foo", "baz")])
    assert col(res, "name") == ["baz Bar", "baz", "barbaz", None, "Cost $5 (new)"]
    assert stats[0].cells == 3 and stats[0].occurrences == 3
    res, _ = run_frame([R("foo", "baz", case_sensitive=True)])
    assert col(res, "name")[:3] == ["Foo Bar", "baz", "barbaz"]


def test_literal_is_really_literal():
    res, _ = run_frame([R("$5 (new)", "$9 [old] \\1 $1")])
    assert col(res, "name")[4] == "Cost $9 [old] \\1 $1"
    res, _ = run_frame([R(".", "X")], df=pl.DataFrame({"a": ["a.b", "abc"]}))
    assert col(res, "a") == ["aXb", "abc"]


def test_whole_cell():
    res, stats = run_frame([R("foo", "FOO", whole_cell=True)])
    assert col(res, "name") == ["Foo Bar", "FOO", "barfoo", None, "Cost $5 (new)"]
    assert stats[0].cells == 1


def test_fill_empty_cells():
    res, stats = run_frame([R("", "unknown", whole_cell=True)], columns=["note", "name"])
    assert col(res, "note")[2] == "unknown" and col(res, "name")[3] == "unknown" and stats[0].cells == 2
    with pytest.raises(ReplaceConfigError, match="text to find"):
        re_.compile_rule(R("", "x"))
    with pytest.raises(ReplaceConfigError):
        re_.compile_rule(R("", "x", pattern=True, whole_cell=True))


def test_regex_with_groups_and_dollar():
    res, _ = run_frame([R(r"^(\w+) (\w+)$", r"$2, \1", pattern=True)], columns=["name"])
    assert col(res, "name")[0] == "Bar, Foo"
    res, _ = run_frame([R(r"(\d)", "$$${1}", pattern=True)], columns=["name"])
    assert col(res, "name")[4] == "Cost $$5 (new)"            # "$$" is a literal dollar, then group 1 = 5
    res, _ = run_frame([R(r"n/?a", "-", pattern=True, whole_cell=True)], columns=["note"])
    assert col(res, "note") == ["-", "-", "", "-", "ok"]


def test_bad_patterns_and_groups():
    for bad in (R("(", "x", pattern=True), R("a", "$3", pattern=True), R("(a)", r"\2", pattern=True)):
        with pytest.raises(ReplaceConfigError):
            re_.compile_rule(bad)


def test_rules_apply_in_order():
    res, stats = run_frame([R("foo", "bar"), R("bar", "baz")], columns=["name"])
    assert col(res, "name") == ["baz baz", "baz", "bazbaz", None, "Cost $5 (new)"]
    assert stats[0].cells == 3 and stats[1].cells == 3 and stats[1].occurrences == 5


def test_default_columns_are_text_only():
    res, _ = run_frame([R("1", "9")])
    assert col(res, "id") == [1, 2, 3, 4, 5] and "id" not in res.per_column
    res, _ = run_frame([R("1", "9")], columns=["id"])
    assert col(res, "id") == [9, 2, 3, 4, 5] and res.frame.schema["id"] == pl.Int64
    res, _ = run_frame([R("1", "9")], search_numbers_dates=True)
    assert col(res, "id")[0] == 9


def test_types_kept_or_converted():
    res, _ = run_frame([R("0", "x")], columns=["amount"])
    assert res.frame.schema["amount"] == pl.String and res.converted == ["amount"]
    res, _ = run_frame([R("2024-01-05", "2025-02-06", whole_cell=True)], columns=["when"])
    assert res.frame.schema["when"] == pl.Date and col(res, "when")[0] == dt.date(2025, 2, 6)
    res, _ = run_frame([R("-01-", "/")], columns=["when"])
    assert res.frame.schema["when"] == pl.String


def test_changes_table_rows_and_columns():
    res, _ = run_frame([R("foo", "baz")], columns=["name"])
    ch = pl.concat(res.changes)
    assert ch["Row"].to_list() == [2, 3, 4] and ch["Before"].to_list() == ["Foo Bar", "foo", "barfoo"]
    assert ch["After"][0] == "baz Bar" and ch["Rule"].unique().to_list() == [1]
    assert (res.cells_changed, res.rows_changed, res.per_column) == (3, 3, {"name": 3})


# --------------------------------------------------------------------------- plan / execute
def src_file(tmp_path, name="d.xlsx", sheets=None):
    p = tmp_path / name
    if name.endswith("xlsx"):
        wr.write_workbook(sheets or {"S": frame()}, p, policy="overwrite")
    else:
        wr.write_table(frame(), p, fmt=name.rsplit(".", 1)[1], policy="overwrite")
    return str(p)


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    kw.setdefault("rules", [R("foo", "baz")])
    return ReplaceOptions(**kw)


def test_plan_counts_and_no_writes(tmp_path):
    plan = re_.plan_replace(src_file(tmp_path), opts(tmp_path))
    assert (plan.cells_changed, plan.rows_changed) == (3, 3) and plan.can_run
    assert plan.cells_checked == 10 and plan.changes.height == 3 and not plan.changes_truncated
    assert plan.rule_rows()[0] == {"#": 1, "rule": "text 'foo' → 'baz' (partial)", "cells": "3", "occurrences": "3"}
    assert plan.column_rows() == [{"sheet": "S", "column": "name", "cells": "3"}]
    assert not (tmp_path / "out").exists() and "3 cell(s) in 3 row(s)" in plan.summary()


def test_execute_creates_new_file_source_untouched(tmp_path):
    s = src_file(tmp_path)
    res = re_.run_replace(JobContext(), s, opts(tmp_path))
    out = rd.read_table(res.output_files[0])
    assert Path(res.output_files[0]).name == "d_replaced.xlsx"
    assert out["name"].to_list()[:3] == ["baz Bar", "baz", "barbaz"] and out["id"].to_list() == [1, 2, 3, 4, 5]
    assert rd.read_table(s)["name"][1] == "foo"
    assert res.data.cells_changed == 3


def test_multiple_sheets_and_columns_subset(tmp_path):
    s = src_file(tmp_path, sheets={"A": frame(), "B": frame().with_columns(pl.col("name").str.to_uppercase()),
                                   "C": frame()})
    plan = re_.plan_replace(s, opts(tmp_path, sheets=["a", "B"], columns=["NAME"]))
    assert plan.sheets == ["A", "B"] and plan.cells_changed == 6
    assert any("2 of 3 worksheet" in w for w in plan.warnings)
    out = re_.execute_replace(JobContext(), plan).output_files[0]
    assert [x.name for x in rd.list_sheets(out)] == ["A", "B"]
    assert plan.changes["Sheet"].unique().sort().to_list() == ["A", "B"]


def test_text_and_csv_outputs(tmp_path):
    s = src_file(tmp_path, "d.csv")
    res = re_.run_replace(JobContext(), s, opts(tmp_path, output_format="csv"))
    assert res.output_files[0].endswith("d_replaced.csv")
    two = src_file(tmp_path, "t.xlsx", sheets={"A": frame(), "B": frame()})
    with pytest.raises(ReplaceConfigError, match="one table"):
        re_.plan_replace(two, opts(tmp_path, sheets=["A", "B"], output_format="csv"))


def test_nothing_to_replace_blocks(tmp_path):
    plan = re_.plan_replace(src_file(tmp_path), opts(tmp_path, rules=[R("zzz", "y")]))
    assert plan.cells_changed == 0 and not plan.can_run and any("did not match" in w for w in plan.warnings)
    with pytest.raises(ReplaceError, match="nothing to replace"):
        re_.execute_replace(JobContext(), plan)


def test_validation(tmp_path):
    s = src_file(tmp_path)
    for kw in ({"rules": []}, {"output_format": "pdf"}, {"overwrite": "x"}, {"output_dir": ""},
               {"columns": ["nope"]}, {"sheets": ["Nope"]}, {"rules": [R("(", "x", pattern=True)]}):
        with pytest.raises(ReplaceConfigError):
            re_.plan_replace(s, opts(tmp_path, **kw))
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    with pytest.raises(ReplaceConfigError):
        re_.plan_replace(bad, opts(tmp_path))
    assert ReplaceOptions.from_dict({**ReplaceOptions(rules=[R("a")]).to_dict(), "zzz": 1}).rules[0].find == "a"


def test_overwrite_policies_and_source_protection(tmp_path):
    s = src_file(tmp_path)
    first = re_.run_replace(JobContext(), s, opts(tmp_path)).output_files[0]
    second = re_.run_replace(JobContext(), s, opts(tmp_path)).output_files[0]
    assert Path(second).name == "d_replaced_1.xlsx" and Path(first).exists()
    over = re_.run_replace(JobContext(), s, opts(tmp_path, overwrite="overwrite")).output_files[0]
    assert Path(over).name == "d_replaced.xlsx"
    plan = re_.plan_replace(s, opts(tmp_path, overwrite="error"))
    assert plan.conflict and not plan.can_run
    with pytest.raises(FileExistsError):
        re_.execute_replace(JobContext(), plan)
    same = ReplaceOptions(rules=[R("foo", "baz")], output_dir=str(tmp_path), output_name="d", overwrite="overwrite")
    out = re_.run_replace(JobContext(), s, same).output_files[0]
    assert Path(out).name != "d.xlsx" and rd.read_table(s)["name"][1] == "foo"


def test_cancel_and_released_plan(tmp_path):
    s = src_file(tmp_path)
    plan = re_.plan_replace(s, opts(tmp_path))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        re_.execute_replace(ctx, plan)
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())
    plan.release()
    assert re_.execute_replace(JobContext(), plan).records == 3
    plan2 = re_.plan_replace(s, opts(tmp_path, output_name="two"))
    plan2.release()
    wr.write_workbook({"S": frame().head(2)}, s, policy="overwrite")
    with pytest.raises(ReplaceError, match="changed"):
        re_.execute_replace(JobContext(), plan2)


def test_many_changes_are_capped_but_counted(tmp_path):
    n = 12_000
    p = tmp_path / "big.csv"
    wr.write_table(pl.DataFrame({"t": ["abc"] * n}), p, fmt="csv", policy="overwrite")
    plan = re_.plan_replace(p, ReplaceOptions(rules=[R("a", "A")], output_dir=str(tmp_path / "o"),
                                              output_format="csv"))
    assert plan.cells_changed == n and plan.changes.height == re_.MAX_CHANGES and plan.changes_truncated
