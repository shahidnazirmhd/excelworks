import polars as pl
import pytest

from core import compare_engine as ce
from core import excel_reader as rd
from core import excel_writer as wr
from core.job import JobContext, OperationCancelled

OLD = pl.DataFrame({"id": [1, 2, 3, 4], "name": ["Ann", "Bob", "Cy", "Di"], "amt": [10.0, 20.0, 30.0, 40.0],
                    "city": ["X", "Y", "Z", "W"]})
NEW = pl.DataFrame({"ID": [2, 3, 4, 5], "Name": ["Bob", "Cyrus", " Di ", "Eve"], "amt": [20.0, 30.0, 41.0, 50.0],
                    "country": ["a", "b", "c", "d"]})


def wb(tmp_path, name, df, extra=None):
    p = tmp_path / name
    wr.write_workbook({"S": df, **(extra or {})}, p, policy="overwrite")
    return p


def opts(tmp_path, **kw):
    kw.setdefault("keys", ["id"])
    return ce.CompareOptions(output_dir=str(tmp_path / "out"), **kw)


def plan(tmp_path, old=OLD, new=NEW, **kw):
    return ce.plan_compare(wb(tmp_path, "old.xlsx", old), wb(tmp_path, "new.xlsx", new), opts(tmp_path, **kw))


def test_added_deleted_modified(tmp_path):
    p = plan(tmp_path)
    d = p._data
    assert d.tables["Added"]["ID"].to_list() == [5] and d.tables["Deleted"]["id"].to_list() == [1]
    ch = d.tables["Modified"]
    assert ch.columns == ["ID", "Column", "Old Value", "New Value"]
    assert [(r["ID"], r["Column"], r["Old Value"], r["New Value"]) for r in ch.to_dicts()] == \
        [("3", "Name", "Cy", "Cyrus"), ("4", "amt", "40", "41")]          # " Di " equals "Di" (trimmed)
    mr = d.tables["Modified Rows"]
    assert mr["Changed Cells"].to_list() == [1, 1] and mr["Changed Columns"].to_list() == ["Name", "amt"]
    assert p.counts["unchanged"] == 1 and p.counts["modified"] == 2 and p.counts["compared_columns"] == 2
    assert any("only in the OLD" in w and "city" in w for w in p.warnings)
    assert any("only in the NEW" in w and "country" in w for w in p.warnings)
    assert "Unchanged" not in d.tables and p.can_run and not p.identical


def test_normalisation_options(tmp_path):
    old = pl.DataFrame({"k": ["a", "b"], "v": ["Hello", "x"]})
    new = pl.DataFrame({"k": ["A ", "b"], "v": ["hello ", None]})
    p = plan(tmp_path, old, new, keys=["k"])
    assert p.counts["added"] == 1 and p.counts["deleted"] == 1       # key case differs
    p = plan(tmp_path, old, new, keys=["k"], ignore_case=True)
    assert p.counts["added"] == 0 and p.counts["modified"] == 1      # "x" vs blank
    p = plan(tmp_path, old, new, keys=["k"], ignore_case=True, trim=False)
    assert p.counts["added"] == 1 and p.counts["deleted"] == 1
    old2 = pl.DataFrame({"k": [1, 2], "v": ["", "x"]})
    new2 = pl.DataFrame({"k": [1, 2], "v": [None, "x"]})
    assert plan(tmp_path, old2, new2, keys=["k"]).counts["modified"] == 0


def test_numbers_and_tolerance(tmp_path):
    old = pl.DataFrame({"k": [1, 2, 3], "v": [1.0, 2.0, 3.0], "w": [1, 2, 3]})
    new = pl.DataFrame({"k": [1.0, 2.0, 3.0], "v": [1.004, 2.5, 3.0], "w": ["1", "2", "9"]})
    p = plan(tmp_path, old, new, keys=["k"])
    assert p.counts["modified"] == 3 and p.counts["added"] == 0           # key 1 equals 1.0
    p = plan(tmp_path, old, new, keys=["k"], tolerance=0.01)
    cells = {(r["k"], r["Column"]) for r in p._data.tables["Modified"].to_dicts()}
    assert cells == {("2", "v"), ("3", "w")}                               # 1.004 within tolerance; "1" equals 1


def test_multi_key_and_column_subset(tmp_path):
    old = pl.DataFrame({"a": [1, 1, 2], "b": ["x", "y", "x"], "v": [1, 2, 3], "z": [0, 0, 0]})
    new = pl.DataFrame({"a": [1, 1, 2], "b": ["x", "y", "x"], "v": [1, 9, 3], "z": [5, 5, 5]})
    p = plan(tmp_path, old, new, keys=["a", "b"], columns=["v"])
    assert p.counts["modified"] == 1 and p._data.tables["Modified"]["Column"].to_list() == ["v"]
    assert p._data.tables["Modified"].columns[:2] == ["a", "b"]
    with pytest.raises(ce.CompareConfigError, match="not in both"):
        plan(tmp_path, old, new, keys=["a"], columns=["nope"])


def test_duplicate_keys(tmp_path):
    old = pl.DataFrame({"k": [1, 1, 2], "v": ["a", "b", "c"]})
    new = pl.DataFrame({"k": [1, 2], "v": ["b", "c"]})
    with pytest.raises(ce.CompareConfigError, match="more than once"):
        plan(tmp_path, old, new, keys=["k"])
    p = plan(tmp_path, old, new, keys=["k"], duplicate_keys="last")
    assert p.counts["modified"] == 0 and any("duplicated" in w for w in p.warnings)
    p = plan(tmp_path, old, new, keys=["k"], duplicate_keys="first")
    assert p.counts["modified"] == 1


def test_identical_and_include_unchanged(tmp_path):
    p = plan(tmp_path, OLD, OLD, include_unchanged=True)
    assert p.identical and p.can_run and any("No differences" in w for w in p.warnings)
    assert p._data.tables["Unchanged"].height == 4


def test_validation(tmp_path):
    for kw, msg in [({"keys": []}, "key column"), ({"duplicate_keys": "x"}, "Duplicate"),
                    ({"tolerance": -1}, "negative"), ({"keys": ["nope"]}, "not found")]:
        with pytest.raises(ce.CompareConfigError, match=msg):
            plan(tmp_path, **kw)
    with pytest.raises(ce.CompareConfigError, match="output folder"):
        ce.plan_compare(wb(tmp_path, "o.xlsx", OLD), wb(tmp_path, "n.xlsx", OLD), ce.CompareOptions(keys=["id"]))


def test_execute_report_and_source_untouched(tmp_path):
    old, new = wb(tmp_path, "old.xlsx", OLD), wb(tmp_path, "new.xlsx", NEW)
    before = (old.read_bytes(), new.read_bytes())
    p = ce.plan_compare(old, new, opts(tmp_path))
    assert not (tmp_path / "out").exists()
    res = ce.execute_compare(JobContext(), p)
    out = res.output_files[0]
    assert [s.name for s in rd.list_sheets(out)] == ["Summary", "Added", "Deleted", "Modified", "Modified Rows"]
    assert rd.read_table(out, "Modified").height == 2 and rd.read_table(out, "Added")["ID"].to_list() == [5]
    summary = dict(zip(*rd.read_table(out, "Summary").to_dict(as_series=False).values()))
    assert summary["Added records"] == "1" and (old.read_bytes(), new.read_bytes()) == before


def test_released_plan_and_changed_source(tmp_path):
    old, new = wb(tmp_path, "old.xlsx", OLD), wb(tmp_path, "new.xlsx", NEW)
    p = ce.plan_compare(old, new, opts(tmp_path))
    p.release()
    assert rd.read_table(ce.execute_compare(JobContext(), p).output_files[0], "Added").height == 1
    p = ce.plan_compare(old, new, opts(tmp_path))
    p.release()
    wr.write_workbook({"S": OLD}, new, policy="overwrite")
    with pytest.raises(ce.CompareError, match="changed"):
        ce.execute_compare(JobContext(), p)


def test_overwrite_policies_and_cancel(tmp_path):
    old, new = wb(tmp_path, "old.xlsx", OLD), wb(tmp_path, "new.xlsx", NEW)
    out = tmp_path / "out"
    out.mkdir()
    (out / "compare_old_vs_new.xlsx").write_bytes(b"x")
    p = ce.plan_compare(old, new, opts(tmp_path, overwrite="error"))
    assert p.conflict and not p.can_run
    with pytest.raises(FileExistsError):
        ce.execute_compare(JobContext(), p)
    p = ce.plan_compare(old, new, opts(tmp_path))
    assert p.output_path.name != "compare_old_vs_new.xlsx"
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        ce.plan_compare(old, new, opts(tmp_path), ctx)


def test_sheets_selected_and_roundtrip(tmp_path):
    old = wb(tmp_path, "old.xlsx", pl.DataFrame({"id": [9]}), extra={"Real": OLD})
    new = wb(tmp_path, "new.xlsx", pl.DataFrame({"id": [9]}), extra={"Real": NEW})
    p = ce.plan_compare(old, new, opts(tmp_path, old_sheet="real", new_sheet="REAL"))
    assert p.counts["added"] == 1 and p.old_sheet == "Real"
    o = opts(tmp_path, columns=["amt"], tolerance=0.5)
    assert ce.CompareOptions.from_dict(o.to_dict()) == o


def test_large_compare(tmp_path):
    n = 100_000
    old = pl.DataFrame({"k": list(range(n)), "v": [i % 7 for i in range(n)]})
    new = pl.DataFrame({"k": list(range(5, n + 5)), "v": [(i + 1 if i % 1000 == 0 else i) % 7 for i in range(5, n + 5)]})
    d = ce.compare_frames(old, new, ce.CompareOptions(keys=["k"], output_dir="x"))
    assert d.counts["added"] == 5 and d.counts["deleted"] == 5
