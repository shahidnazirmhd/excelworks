from pathlib import Path

import polars as pl
import pytest

from core import duplicates_engine as de
from core import excel_reader as rd
from core import excel_writer as wr
from core.duplicates_engine import DuplicatesConfigError, DuplicatesError, DuplicatesOptions
from core.job import JobContext, OperationCancelled


def frame():
    return pl.DataFrame({
        "id": [1, 2, 3, 4, 5, 6, 7, 8],
        "email": ["a@x.com", "A@X.COM ", "b@x.com", "a@x.com", None, "", "c@x.com", "b@x.com"],
        "city": ["Dubai", "dubai", "Paris", "Rome", "Oslo", "Oslo", "Rome", "Paris"],
    })


def analyse(opts, df=None, cols=None):
    df = frame() if df is None else df
    cols = cols or (opts.key_columns or df.columns)
    return de.analyse(df, cols, opts), df


def kept_ids(**kw):
    o = DuplicatesOptions(key_columns=kw.pop("keys", ["email"]), **kw)
    a, df = analyse(o)
    return df.filter(a.keep_mask)["id"].to_list()


def test_keep_first_last_none():
    # emails (normalised): a,a,b,a,blank,blank,c,b -> groups: a{1,2,4} b{3,8} blank{5,6} c{7}
    assert kept_ids(keep="first") == [1, 3, 5, 7]
    assert kept_ids(keep="last") == [4, 6, 7, 8]
    assert kept_ids(keep="none") == [7]


def test_case_and_space_options():
    assert kept_ids(case_sensitive=True, trim=True) == [1, 2, 3, 5, 7]      # "a@x.com" vs "A@X.COM"
    assert kept_ids(case_sensitive=True, trim=False) == [1, 2, 3, 5, 7]
    assert kept_ids(case_sensitive=False, trim=False) == [1, 2, 3, 5, 7]     # trailing space differs
    df = pl.DataFrame({"n": ["a  b", "a b", "A B"]})
    o = DuplicatesOptions(key_columns=["n"], collapse_spaces=True)
    assert de.analyse(df, ["n"], o).keep_mask.to_list() == [True, False, False]
    o = DuplicatesOptions(key_columns=["n"])
    assert de.analyse(df, ["n"], o).keep_mask.to_list() == [True, True, False]


def test_blank_keys_and_skip_option():
    assert 5 in kept_ids() and 6 not in kept_ids()                 # blank and "" are one group
    assert kept_ids(skip_blank_keys=True) == [1, 3, 5, 6, 7]       # blanks are left alone
    assert kept_ids(skip_blank_keys=True, keep="none") == [5, 6, 7]


def test_multiple_and_all_columns():
    df = frame()
    assert df.filter(de.analyse(df, ["email", "city"], DuplicatesOptions()).keep_mask)["id"].to_list() == \
        [1, 3, 4, 5, 7]
    twin = pl.DataFrame({"a": [1, 1, 2], "b": ["x", "x", "y"]})
    assert de.analyse(twin, ["a", "b"], DuplicatesOptions()).keep_mask.to_list() == [True, False, True]


def test_numbers_and_nulls_do_not_collide():
    df = pl.DataFrame({"k": [1, 1, None, None, 2], "j": ["a", "a", "x", "x", None]})
    assert de.analyse(df, ["k", "j"], DuplicatesOptions()).keep_mask.to_list() == [True, False, True, False, True]
    df2 = pl.DataFrame({"a": ["x", "x y"], "b": ["y z", "z"]})       # separator keeps "x|y z" != "x y|z"
    assert de.analyse(df2, ["a", "b"], DuplicatesOptions()).keep_mask.to_list() == [True, True]


# --------------------------------------------------------------------------- plan / execute
def src_file(tmp_path, name="d.xlsx"):
    p = tmp_path / name
    if name.endswith("xlsx"):
        wr.write_workbook({"S": frame()}, p, policy="overwrite")
    else:
        wr.write_table(frame(), p, fmt=name.rsplit(".", 1)[1], policy="overwrite")
    return str(p)


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    kw.setdefault("key_columns", ["email"])
    return DuplicatesOptions(**kw)


def test_plan_counts_groups_and_no_writes(tmp_path):
    plan = de.plan_duplicates(src_file(tmp_path), opts(tmp_path))
    assert (plan.total_rows, plan.kept_rows, plan.removed_rows, plan.duplicate_groups) == (8, 4, 4, 3)
    groups = plan.group_rows()
    assert groups[0] == {"key": "a@x.com", "rows": "3"} and len(groups) == 3
    assert [r["rows"] for r in groups] == ["3", "2", "2"]
    assert not (tmp_path / "out").exists() and plan.can_run
    assert "4 duplicate row(s) in 3 group(s)" in plan.summary()
    assert [o.name for o in plan.outputs] == ["d_cleaned.xlsx", "d_cleaned_duplicates.xlsx"]
    assert plan.sample_duplicates.columns[-3:] == ["Source Row", "Group (first row)", "Kept Row"]


def test_execute_cleaned_and_duplicates_files(tmp_path):
    res = de.run_duplicates(JobContext(), src_file(tmp_path), opts(tmp_path))
    cleaned, dups = (rd.read_table(p) for p in sorted(res.output_files))
    assert cleaned["id"].to_list() == [1, 3, 5, 7] and cleaned.columns == frame().columns
    assert dups["id"].to_list() == [2, 4, 6, 8]
    assert dups["Source Row"].to_list() == [3, 5, 7, 9]               # Excel rows (header = 1)
    assert dups["Group (first row)"].to_list() == [2, 2, 6, 4]
    assert dups["Kept Row"].to_list() == [2, 2, 6, 4]
    assert res.data.removed == 4


def test_keep_last_kept_row_and_keep_none(tmp_path):
    plan = de.plan_duplicates(src_file(tmp_path), opts(tmp_path, keep="last"))
    d = plan.sample_duplicates
    assert d["id"].to_list() == [1, 2, 3, 5] and d["Kept Row"].to_list() == [5, 5, 9, 7]
    none = de.plan_duplicates(src_file(tmp_path), opts(tmp_path, keep="none"))
    assert none.kept_rows == 1 and none.sample_duplicates["Kept Row"].null_count() == 7


def test_mark_mode(tmp_path):
    res = de.run_duplicates(JobContext(), src_file(tmp_path), opts(tmp_path, mode="mark"))
    df = rd.read_table(res.output_files[0])
    assert len(res.output_files) == 1 and Path(res.output_files[0]).name == "d_marked.xlsx"
    assert df["Duplicate Status"].to_list() == ["Kept (has duplicates)", "Duplicate", "Kept (has duplicates)",
                                                "Duplicate", "Kept (has duplicates)", "Duplicate", "Unique",
                                                "Duplicate"]
    assert df.height == 8


def test_sheets_layout_and_no_duplicates_file(tmp_path):
    res = de.run_duplicates(JobContext(), src_file(tmp_path), opts(tmp_path, layout="sheets", output_name="both"))
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Cleaned", "Duplicates"]
    only = de.run_duplicates(JobContext(), src_file(tmp_path), opts(tmp_path, write_duplicates=False,
                                                                    output_format="csv", output_name="only"))
    assert len(only.output_files) == 1 and only.output_files[0].endswith("only.csv")


def test_no_duplicates_cannot_run(tmp_path):
    plan = de.plan_duplicates(src_file(tmp_path), opts(tmp_path, key_columns=["id"]))
    assert plan.removed_rows == 0 and not plan.can_run and any("No duplicates" in w for w in plan.warnings)
    with pytest.raises(DuplicatesError, match="no duplicates"):
        de.execute_duplicates(JobContext(), plan)


def test_all_columns_default_and_csv_source(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("a,b\n1,x\n1,x\n2,y\n")
    plan = de.plan_duplicates(p, DuplicatesOptions(output_dir=str(tmp_path / "o"), output_format="csv"))
    assert plan.key_columns == ["a", "b"] and plan.removed_rows == 1
    assert any("All columns" in w for w in plan.warnings)
    nh = tmp_path / "n.csv"
    nh.write_text("1,x\n1,x\n")
    plan = de.plan_duplicates(nh, DuplicatesOptions(output_dir=str(tmp_path / "o"), has_header=False,
                                                    output_format="csv"))
    assert plan.removed_rows == 1 and plan.sample_duplicates["Source Row"].to_list() == [2]


def test_info_column_names_do_not_collide(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("Source Row,k\n9,a\n9,a\n")
    plan = de.plan_duplicates(p, DuplicatesOptions(output_dir=str(tmp_path / "o"), output_format="csv",
                                                   key_columns=["k"]))
    assert "Source Row (2)" in plan.sample_duplicates.columns


def test_validation(tmp_path):
    s = src_file(tmp_path)
    for kw in ({"keep": "x"}, {"mode": "x"}, {"layout": "x"}, {"output_format": "pdf"}, {"overwrite": "x"},
               {"output_dir": ""}, {"key_columns": ["nope"]}, {"sheet": "Nope"},
               {"layout": "sheets", "output_format": "csv"}):
        with pytest.raises(DuplicatesConfigError):
            de.plan_duplicates(s, opts(tmp_path, **kw))
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    with pytest.raises(DuplicatesConfigError):
        de.plan_duplicates(bad, opts(tmp_path))
    assert DuplicatesOptions.from_dict({**DuplicatesOptions().to_dict(), "zzz": 1}) == DuplicatesOptions()


def test_overwrite_policies_and_source_protection(tmp_path):
    s = src_file(tmp_path)
    o = opts(tmp_path)
    de.run_duplicates(JobContext(), s, o)
    second = de.run_duplicates(JobContext(), s, o).output_files
    assert sorted(Path(p).name for p in second) == ["d_cleaned_1.xlsx", "d_cleaned_duplicates_1.xlsx"]
    plan = de.plan_duplicates(s, opts(tmp_path, overwrite="error"))
    assert plan.conflict and not plan.can_run
    with pytest.raises(FileExistsError):
        de.execute_duplicates(JobContext(), plan)
    same = DuplicatesOptions(key_columns=["email"], output_dir=str(tmp_path), output_name="d", overwrite="overwrite",
                             write_duplicates=False)
    out = de.run_duplicates(JobContext(), s, same).output_files[0]
    assert Path(out).name != "d.xlsx" and rd.read_table(s).height == 8


def test_cancel_and_rollback(tmp_path, monkeypatch):
    s = src_file(tmp_path)
    plan = de.plan_duplicates(s, opts(tmp_path))
    ctx = JobContext(lambda pct, msg: ctx.cancel() if "duplicates" in msg and "Writing" in msg else None)
    with pytest.raises(OperationCancelled):
        de.execute_duplicates(ctx, plan)
    assert not (tmp_path / "out").exists()
    o = opts(tmp_path, overwrite="overwrite")
    de.run_duplicates(JobContext(), s, o)
    before = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    plan = de.plan_duplicates(s, o)
    real, n = de._move, {"c": 0}

    def flaky(a, b):
        n["c"] += 1
        if n["c"] == 4:
            raise OSError("boom")
        real(a, b)
    monkeypatch.setattr(de, "_move", flaky)
    with pytest.raises(OSError):
        de.execute_duplicates(JobContext(), plan)
    monkeypatch.undo()
    assert {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()} == before


def test_released_plan_and_changed_source(tmp_path):
    s = src_file(tmp_path)
    plan = de.plan_duplicates(s, opts(tmp_path))
    plan.release()
    assert de.execute_duplicates(JobContext(), plan).records == 4
    plan2 = de.plan_duplicates(s, opts(tmp_path, output_name="two"))
    plan2.release()
    wr.write_workbook({"S": frame().head(3)}, s, policy="overwrite")
    with pytest.raises(DuplicatesError, match="changed"):
        de.execute_duplicates(JobContext(), plan2)


def test_performance_200k(tmp_path):
    n = 200_000
    df = pl.DataFrame({"id": range(n), "k": [f"K{i % 1000}" for i in range(n)], "v": [i % 7 for i in range(n)]})
    p = tmp_path / "big.csv"
    wr.write_table(df, p, fmt="csv", policy="overwrite")
    plan = de.plan_duplicates(p, DuplicatesOptions(key_columns=["k"], output_dir=str(tmp_path / "o"),
                                                   output_format="csv"))
    assert plan.kept_rows == 1000 and plan.removed_rows == n - 1000 and plan.duplicate_groups == 1000
