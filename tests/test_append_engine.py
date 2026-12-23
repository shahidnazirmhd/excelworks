import polars as pl
import pytest

from core import append_engine as ae
from core import excel_reader as rd
from core import excel_writer as wr
from core.job import JobContext


def wb(tmp_path, name, sheets):
    p = tmp_path / name
    wr.write_workbook(sheets, p, policy="overwrite")
    return p


BASE = pl.DataFrame({"id": [1, 2], "Name": ["a", "b"], "amt": [1.5, 2.5]})


def plan(tmp_path, appended, base=None, **kw):
    b = base or wb(tmp_path, "base.xlsx", {"Data": BASE, "Other": pl.DataFrame({"q": [1]})})
    o = ae.AppendOptions(append_files=[str(p) for p in appended], output_dir=str(tmp_path / "out"), **kw)
    return ae.plan_append(b, o)


def test_append_by_name_reordered_columns(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"AMT ": [9.0], "name": ["z"], "id": [3]})})
    p = plan(tmp_path, [f])
    r = p._result
    assert r.columns == ["id", "Name", "amt"] and r["id"].to_list() == [1, 2, 3]
    assert r["Name"].to_list() == ["a", "b", "z"] and r["amt"].to_list() == [1.5, 2.5, 9.0]
    assert p.changed and p.rows_in == 2 and p.rows_out == 3
    assert p.stats[0]["source"].endswith("(base)") and p.stats[1]["appended"] == "1"


def test_missing_and_extra_columns(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"id": [3], "bonus": ["x"]})})
    p = plan(tmp_path, [f])
    assert p._result.columns == ["id", "Name", "amt"] and p._result["Name"].to_list() == ["a", "b", None]
    assert any("bonus" in w and "dropped" in w for w in p.warnings)
    p = plan(tmp_path, [f], extra_columns="add")
    assert p._result.columns == ["id", "Name", "amt", "bonus"] and p._result["bonus"].to_list() == [None, None, "x"]
    with pytest.raises(ae.AppendConfigError, match="bonus"):
        plan(tmp_path, [f], extra_columns="stop")


def test_position_matching(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"x": [7], "y": ["q"], "z": [0.5]})})
    p = plan(tmp_path, [f], match="position")
    assert p._result["Name"].to_list()[-1] == "q" and p._result["id"].to_list()[-1] == 7


def test_mixed_types_become_text(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"id": ["A-1"], "Name": ["n"], "amt": [3.0]})})
    p = plan(tmp_path, [f])
    assert p._result["id"].to_list() == ["1", "2", "A-1"] and any("mixed types" in w for w in p.warnings)
    assert p._result["amt"].dtype == pl.Float64


def test_sheet_modes(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"One": pl.DataFrame({"id": [3], "Name": ["c"], "amt": [1.0]}),
                                "Two": pl.DataFrame({"id": [4], "Name": ["d"], "amt": [1.0]})})
    assert plan(tmp_path, [f])._result.height == 3
    assert plan(tmp_path, [f], append_sheets="all")._result.height == 4
    p = plan(tmp_path, [f], append_sheets="names", append_sheet_names=["two"])
    assert p._result["id"].to_list() == [1, 2, 4]
    with pytest.raises(ae.AppendConfigError, match="Worksheet"):
        plan(tmp_path, [f], append_sheets="names", append_sheet_names=["nope"])


def test_skip_duplicates_and_source_column(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"id": [2, 3, 3], "Name": ["b", "c", "c"], "amt": [2.5, 1.0, 1.0]})})
    p = plan(tmp_path, [f], skip_duplicates=True, source_column="From")
    assert p._result["id"].to_list() == [1, 2, 3, 3]            # base row 2 repeated -> skipped; in-file repeat kept
    assert p._result["From"].to_list() == ["base.xlsx", "base.xlsx", "f.xlsx", "f.xlsx"]
    assert p.stats[1]["skipped"] == "1"
    p = plan(tmp_path, [f])
    assert p._result.height == 5 and "From" not in p._result.columns


def test_bad_files(tmp_path):
    good = wb(tmp_path, "g.xlsx", {"S": pl.DataFrame({"id": [3], "Name": ["c"], "amt": [1.0]})})
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    with pytest.raises(ae.AppendConfigError, match="bad.xlsx"):
        plan(tmp_path, [good, bad])
    p = plan(tmp_path, [good, bad, tmp_path / "missing.xlsx"], skip_bad_files=True)
    assert p._result.height == 3 and sum("skipped" in w for w in p.warnings) == 2
    with pytest.raises(ae.AppendConfigError, match="None of the files"):
        plan(tmp_path, [bad], skip_bad_files=True)


def test_nothing_appended_blocks(tmp_path):
    f = wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"id": [1], "Name": ["a"], "amt": [1.5]})})
    p = plan(tmp_path, [f], skip_duplicates=True)
    assert not p.changed and not p.can_run


def test_execute_keeps_other_sheets_and_source(tmp_path):
    base = wb(tmp_path, "base.xlsx", {"Data": BASE, "Other": pl.DataFrame({"q": [1]})})
    before = base.read_bytes()
    f = wb(tmp_path, "f.csv", {"S": pl.DataFrame({"id": [3], "Name": ["c"], "amt": [1.0]})}) if False else \
        wb(tmp_path, "f.xlsx", {"S": pl.DataFrame({"id": [3], "Name": ["c"], "amt": [1.0]})})
    p = plan(tmp_path, [f], base=base, keep_other_sheets=True)
    assert not (tmp_path / "out").exists()
    res = ae.execute_job(JobContext(), p)
    out = res.output_files[0]
    assert [s.name for s in rd.list_sheets(out)] == ["Data", "Other"]
    assert rd.read_table(out, "Data")["id"].to_list() == [1, 2, 3] and base.read_bytes() == before
    p2 = plan(tmp_path, [f], base=base)
    p2.release()
    res2 = ae.execute_job(JobContext(), p2)
    assert rd.read_table(res2.output_files[0]).height == 3
    p3 = plan(tmp_path, [f], base=base)
    p3.release()
    wr.write_workbook({"S": pl.DataFrame({"id": [9], "Name": ["z"], "amt": [1.0]})}, f, policy="overwrite")
    with pytest.raises(ae.t.TableOpError, match="changed"):
        ae.execute_job(JobContext(), p3)


def test_csv_files_and_csv_output(tmp_path):
    base = tmp_path / "b.csv"
    base.write_text("id,name\n1,a\n")
    f = tmp_path / "f.csv"
    f.write_text("NAME,id\nb,2\n")
    o = ae.AppendOptions(append_files=[str(f)], output_dir=str(tmp_path / "o"), output_format="csv")
    p = ae.plan_append(base, o)
    res = ae.execute_job(JobContext(), p)
    assert rd.read_table(res.output_files[0])["id"].to_list() == [1, 2]


def test_validation(tmp_path):
    base = wb(tmp_path, "b.xlsx", {"D": BASE})
    for kw, msg in [({}, "at least one file"), ({"append_files": ["x"], "append_sheets": "zz"}, "first, all"),
                    ({"append_files": ["x"], "append_sheets": "names"}, "worksheet name"),
                    ({"append_files": ["x"], "match": "zz"}, "matching"), ({"append_files": ["x"], "extra_columns": "q"}, "Extra")]:
        with pytest.raises(ae.AppendConfigError, match=msg):
            ae.plan_append(base, ae.AppendOptions(output_dir=str(tmp_path / "o"), **kw))
    with pytest.raises(ae.t.TableOpConfigError):
        ae.plan_append(tmp_path / "nofile.xlsx", ae.AppendOptions(append_files=["x"], output_dir="o"))
