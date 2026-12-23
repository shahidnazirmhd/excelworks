import zipfile
from pathlib import Path

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import merge_engine as me
from core.job import JobContext, OperationCancelled
from core.merge_engine import MergeConfigError, MergeError, MergeOptions, SourceSpec


def xl(tmp_path, name, sheets):
    p = tmp_path / name
    wr.write_workbook(sheets, p, policy="overwrite")
    return str(p)


def csv(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return MergeOptions(**kw)


def merged(res):
    return rd.read_table(res.output_files[0])


def test_basic_stack_with_source_column(tmp_path):
    a = xl(tmp_path, "a.xlsx", {"S": pl.DataFrame({"id": [1, 2], "name": ["x", "y"]})})
    b = csv(tmp_path, "b.csv", "id,name\n3,z\n")
    plan = me.plan_merge([a, b], opts(tmp_path))
    assert plan.total_rows == 3 and [c.name for c in plan.columns] == ["id", "name", "Source File"]
    assert not (tmp_path / "out").exists()
    res = me.execute_merge(JobContext(), plan)
    df = merged(res)
    assert df["id"].to_list() == [1, 2, 3]
    assert df["Source File"].to_list() == ["a.xlsx", "a.xlsx", "b.csv"]


def test_columns_match_ignoring_case_and_spaces_union(tmp_path):
    a = csv(tmp_path, "a.csv", "ID,Full  Name\n1,x\n")
    b = csv(tmp_path, "b.csv", "id,full name,extra\n2,y,e\n")
    plan = me.plan_merge([a, b], opts(tmp_path, add_source_file=False))
    assert [c.name for c in plan.columns] == ["ID", "Full Name", "extra"]
    assert plan.columns[2].found == "1 of 2" if hasattr(plan.columns[2], "found") else plan.columns[2].present_in == 1
    df = merged(me.execute_merge(JobContext(), plan))
    assert df["extra"].to_list() == [None, "e"] and df["ID"].to_list() == [1, 2]


def test_common_and_first_modes(tmp_path):
    a = csv(tmp_path, "a.csv", "id,a\n1,x\n")
    b = csv(tmp_path, "b.csv", "id,b\n2,y\n")
    common = me.plan_merge([a, b], opts(tmp_path, column_mode="common", add_source_file=False))
    assert [c.name for c in common.columns] == ["id"] and any("not part of the result" in w for w in common.warnings)
    first = me.plan_merge([a, b], opts(tmp_path, column_mode="first", add_source_file=False))
    assert [c.name for c in first.columns] == ["id", "a"]
    c = csv(tmp_path, "c.csv", "q\n1\n")
    with pytest.raises(MergeConfigError, match="no column in common"):
        me.plan_merge([a, c], opts(tmp_path, column_mode="common"))


def test_position_matching(tmp_path):
    a = csv(tmp_path, "a.csv", "id,name\n1,x\n")
    b = csv(tmp_path, "b.csv", "num,label,more\n2,y,m\n")
    plan = me.plan_merge([a, b], opts(tmp_path, match="position", add_source_file=False))
    assert [c.name for c in plan.columns] == ["id", "name", "more"]
    df = merged(me.execute_merge(JobContext(), plan))
    assert df["id"].to_list() == [1, 2] and df["name"].to_list() == ["x", "y"]


def test_column_map_joins_differently_named_columns(tmp_path):
    a = csv(tmp_path, "a.csv", "Customer,amt\nA,1\n")
    b = csv(tmp_path, "b.csv", "Cust,amt\nB,2\n")
    plan = me.plan_merge([a, b], opts(tmp_path, column_map={"cust": "Customer"}, add_source_file=False))
    assert [c.name for c in plan.columns] == ["Customer", "amt"]
    assert merged(me.execute_merge(JobContext(), plan))["Customer"].to_list() == ["A", "B"]


def test_type_conflicts(tmp_path):
    a = csv(tmp_path, "a.csv", "v,w,d\n1,1,2024-01-05\n")
    b = csv(tmp_path, "b.csv", "v,w,d\nabc,1.5,2024-01-06\n")
    plan = me.plan_merge([a, b], opts(tmp_path, add_source_file=False))
    types = {c.name: c.dtype for c in plan.columns}
    assert types["v"] == "text" and types["w"] == "decimal" and types["d"] == "date"
    assert any("'v' mixes types" in w for w in plan.warnings)
    df = merged(me.execute_merge(JobContext(), plan))
    assert df["v"].to_list() == ["1", "abc"] and df["w"].to_list() == [1.0, 1.5]


def test_leading_zeros_survive(tmp_path):
    a = csv(tmp_path, "a.csv", "zip\n00123\n")
    b = csv(tmp_path, "b.csv", "zip\n45678\n")
    df = merged(me.run_merge(JobContext(), [a, b], opts(tmp_path, add_source_file=False)))
    assert df["zip"].to_list() == ["00123", "45678"]


def test_sheet_modes(tmp_path):
    a = xl(tmp_path, "a.xlsx", {"Jan": pl.DataFrame({"v": [1]}), "Feb": pl.DataFrame({"v": [2]}),
                                 "Notes": pl.DataFrame({"v": [99]})})
    first = me.plan_merge([a], opts(tmp_path))
    assert [s.sheet for s in first.included] == ["Jan"]
    allp = me.plan_merge([a], opts(tmp_path, sheet_mode="all", add_source_sheet=True))
    assert allp.total_rows == 3 and allp.columns[-1].name == "Source Sheet"
    named = me.plan_merge([a], opts(tmp_path, sheet_mode="names", sheet_names=["feb", "JAN"]))
    assert [s.sheet for s in named.included] == ["Jan", "Feb"]
    df = merged(me.execute_merge(JobContext(), allp))
    assert df["Source Sheet"].to_list() == ["Jan", "Feb", "Notes"]
    spec = me.plan_merge([SourceSpec(a, ["Notes", "Missing"])], opts(tmp_path, sheet_mode="all"))
    assert [s.sheet for s in spec.included] == ["Notes"] and any("not found" in s.note for s in spec.skipped)


def test_hidden_sheets(tmp_path):
    import openpyxl
    p = tmp_path / "h.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "Vis"; wb["Vis"]["A1"] = "v"; wb["Vis"]["A2"] = 1
    h = wb.create_sheet("Hid"); h["A1"] = "v"; h["A2"] = 2; h.sheet_state = "hidden"
    wb.save(p)
    assert me.plan_merge([str(p)], opts(tmp_path, sheet_mode="all")).total_rows == 1
    assert me.plan_merge([str(p)], opts(tmp_path, sheet_mode="all", include_hidden=True)).total_rows == 2


def test_bad_files_are_skipped_not_fatal(tmp_path):
    good = csv(tmp_path, "g.csv", "a\n1\n")
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook at all")
    empty = csv(tmp_path, "e.csv", "a\n")
    plan = me.plan_merge([good, str(bad), empty, str(tmp_path / "missing.csv")], opts(tmp_path))
    assert plan.total_rows == 1 and len(plan.skipped) == 3
    assert any("skipped" in w for w in plan.warnings)
    with pytest.raises(MergeError):
        me.plan_merge([good, str(bad)], opts(tmp_path, on_error="stop"))
    with pytest.raises(MergeConfigError, match="no data to merge"):
        me.plan_merge([str(bad)], opts(tmp_path))


def test_zip_input_and_duplicate_listing(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    b = csv(tmp_path, "b.csv", "v\n2\n")
    z = tmp_path / "pack.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(a, "a.csv"); zf.write(b, "b.csv")
    plan = me.plan_merge([str(z), a], opts(tmp_path))
    assert plan.total_rows == 3 and [s.file for s in plan.included] == ["a.csv", "b.csv", "a.csv"]
    twice = me.plan_merge([a, a], opts(tmp_path))
    assert twice.total_rows == 1 and any("twice" in w for w in twice.warnings)
    from app.config import temp_dir
    assert list(temp_dir().iterdir()) == []


def test_source_column_name_collision_and_position(tmp_path):
    a = csv(tmp_path, "a.csv", "Source File,v\nx,1\n")
    plan = me.plan_merge([a], opts(tmp_path, source_columns_first=True))
    assert [c.name for c in plan.columns] == ["Source File (2)", "Source File", "v"]
    assert any("already called" in w for w in plan.warnings)
    df = merged(me.execute_merge(JobContext(), plan))
    assert df.columns[0] == "Source File (2)" and df["Source File (2)"][0] == "a.csv"


@pytest.mark.parametrize("fmt", ["csv", "tsv", "txt", "xlsx"])
def test_output_formats(tmp_path, fmt):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    b = csv(tmp_path, "b.csv", "v\n2\n")
    res = me.run_merge(JobContext(), [a, b], opts(tmp_path, output_format=fmt, output_name="all"))
    assert res.output_files[0].endswith(f"all.{fmt}") and merged(res).height == 2


def test_overwrite_policies_and_source_protection(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    o = opts(tmp_path, output_name="m")
    first = me.run_merge(JobContext(), [a], o)
    second = me.run_merge(JobContext(), [a], o)
    assert Path(second.output_files[0]).name == "m_1.xlsx" and Path(first.output_files[0]).exists()
    ov = me.run_merge(JobContext(), [a], opts(tmp_path, output_name="m", overwrite="overwrite"))
    assert Path(ov.output_files[0]).name == "m.xlsx"
    plan = me.plan_merge([a], opts(tmp_path, output_name="m", overwrite="error"))
    assert plan.conflict
    with pytest.raises(FileExistsError):
        me.execute_merge(JobContext(), plan)
    # output name equal to a source: never overwritten
    src_as_out = me.run_merge(JobContext(), [a], MergeOptions(output_dir=str(tmp_path), output_name="a",
                                                             output_format="csv", overwrite="overwrite"))
    assert Path(src_as_out.output_files[0]).name != "a.csv" and Path(a).read_text() == "v\n1\n"


def test_cancel_leaves_nothing(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    plan = me.plan_merge([a], opts(tmp_path))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        me.execute_merge(ctx, plan)
    assert not list((tmp_path / "out").glob("*")) if (tmp_path / "out").exists() else True
    from app.config import temp_dir
    assert list(temp_dir().iterdir()) == []


def test_released_plan_rereads_and_detects_change(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n2\n")
    plan = me.plan_merge([a], opts(tmp_path))
    plan.release()
    assert me.execute_merge(JobContext(), plan).records == 2
    plan2 = me.plan_merge([a], opts(tmp_path, output_name="n"))
    plan2.release()
    Path(a).write_text("v\n1\n2\n3\n")
    with pytest.raises(MergeError, match="changed"):
        me.execute_merge(JobContext(), plan2)


def test_has_header_false(tmp_path):
    a = csv(tmp_path, "a.csv", "1,x\n2,y\n")
    b = csv(tmp_path, "b.csv", "3,z\n")
    plan = me.plan_merge([a, b], opts(tmp_path, has_header=False, add_source_file=False))
    assert plan.total_rows == 3 and len(plan.columns) == 2


def test_many_files(tmp_path):
    paths = [csv(tmp_path, f"f{i:02d}.csv", "id,v\n" + "\n".join(f"{i},{j}" for j in range(50)) + "\n") for i in range(30)]
    res = me.run_merge(JobContext(), paths, opts(tmp_path))
    df = merged(res)
    assert df.height == 1500 and df["Source File"].n_unique() == 30


def test_option_validation(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    for kw in ({"output_dir": ""}, {"output_format": "pdf"}, {"match": "x"}, {"column_mode": "x"},
               {"sheet_mode": "names"}, {"output_name": "   "}, {"source_file_column": " "}):
        with pytest.raises(MergeConfigError):
            me.plan_merge([a], opts(tmp_path, **kw))
    with pytest.raises(MergeConfigError, match="at least one file"):
        me.plan_merge([], opts(tmp_path))
    assert MergeOptions.from_dict({**MergeOptions().to_dict(), "zzz": 1}) == MergeOptions()


def test_plan_rows_for_display(tmp_path):
    a = csv(tmp_path, "a.csv", "v\n1\n")
    plan = me.plan_merge([a, str(tmp_path / "nope.csv")], opts(tmp_path))
    assert plan.source_rows()[0]["status"] == "Included" and plan.source_rows()[1]["status"] == "Skipped"
    assert plan.column_rows()[0]["found"] == "1 of 1" and "1 sheet(s)" in plan.summary()
