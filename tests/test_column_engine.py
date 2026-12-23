import polars as pl
import pytest

from core import column_engine as ce
from core import excel_reader as rd
from core import excel_writer as wr
from core.job import JobContext


def make(tmp_path, name="c.xlsx"):
    p = tmp_path / name
    df = pl.DataFrame({"id": [1, 2, 3], "first": ["a", "b", None], "last": ["x", None, "z"], "n": [10, 20, 30]})
    wr.write_workbook({"Data": df, "Other": pl.DataFrame({"q": [1]})}, p, policy="overwrite")
    return p


COLS = ["id", "first", "last", "n"]


def plan_for(tmp_path, layout, **kw):
    p = make(tmp_path)
    return ce.plan_columns(p, ce.ColumnOptions(layout=layout, output_dir=str(tmp_path / "out"), **kw))


def test_identity_blocks(tmp_path):
    plan = plan_for(tmp_path, ce.identity_layout(COLS))
    assert not plan.changed and not plan.can_run
    plan = plan_for(tmp_path, [])  # no layout means the identity
    assert not plan.changed


def test_delete_rename_reorder(tmp_path):
    lay = ce.layout_from_changes(COLS, delete=["n"], rename={"first": "First Name"}, order=["last"])
    plan = plan_for(tmp_path, lay)
    assert plan._result.columns == ["last", "id", "First Name"]
    assert plan.changed and plan.cols_in == 4 and plan.cols_out == 3
    actions = {s["name"]: s["action"] for s in plan.stats}
    assert actions == {"last": "Kept", "id": "Kept", "First Name": "Renamed", "n": "Removed"}
    assert plan._result["First Name"].to_list() == ["a", "b", None]


def test_added_columns(tmp_path):
    add = [(1, ce.ColumnSpec("Note", "blank")), (2, ce.ColumnSpec("Status", "fixed", value="open")),
           (None, ce.ColumnSpec("Copy of n", "copy", source="N")),
           (0, ce.ColumnSpec("No", "row_number", value="100")),
           (None, ce.ColumnSpec("Full", "join", sources=["first", "last"], separator="-"))]
    plan = plan_for(tmp_path, ce.layout_from_changes(COLS, add=add))
    r = plan._result
    assert r.columns == ["No", "id", "Note", "Status", "first", "last", "n", "Copy of n", "Full"]
    assert r["No"].to_list() == [100, 101, 102] and r["Status"].to_list() == ["open"] * 3
    assert r["Note"].null_count() == 3 and r["Copy of n"].to_list() == [10, 20, 30]
    assert r["Full"].to_list() == ["a-x", "b", "z"]


def test_validation(tmp_path):
    with pytest.raises(ce.ColumnConfigError, match="used twice"):
        plan_for(tmp_path, [ce.ColumnSpec("A", "existing", "id"), ce.ColumnSpec("a", "existing", "n")])
    with pytest.raises(ce.ColumnConfigError, match="no name"):
        plan_for(tmp_path, [ce.ColumnSpec(" ", "existing", "id")])
    with pytest.raises(ce.ColumnConfigError, match="not found"):
        plan_for(tmp_path, [ce.ColumnSpec("x", "existing", "zzz")])
    with pytest.raises(ce.ColumnConfigError, match="not found"):
        ce.layout_from_changes(COLS, delete=["zzz"])
    with pytest.raises(ce.ColumnConfigError, match="join"):
        plan_for(tmp_path, [ce.ColumnSpec("j", "join")])
    with pytest.raises(ce.ColumnConfigError, match="whole number"):
        plan_for(tmp_path, [ce.ColumnSpec("r", "row_number", value="x")])
    with pytest.raises(ce.ColumnConfigError):
        ce.apply_layout(pl.DataFrame({"a": [1]}), [ce.ColumnSpec("a", "weird")])


def test_execute_source_untouched_keeps_other_sheets(tmp_path):
    p = make(tmp_path)
    before = p.read_bytes()
    lay = ce.layout_from_changes(COLS, delete=["id"])
    plan = ce.plan_columns(p, ce.ColumnOptions(layout=lay, output_dir=str(tmp_path / "out"), keep_other_sheets=True))
    assert not (tmp_path / "out").exists()
    res = ce.execute_job(JobContext(), plan)
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Data", "Other"]
    assert rd.read_table(res.output_files[0], "Data").columns == ["first", "last", "n"]
    assert p.read_bytes() == before


def test_csv_and_released_plan(tmp_path):
    lay = ce.layout_from_changes(COLS, rename={"n": "Amount"})
    p = make(tmp_path)
    plan = ce.plan_columns(p, ce.ColumnOptions(layout=lay, output_dir=str(tmp_path / "o"), output_format="csv"))
    plan.release()
    res = ce.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0]).columns[-1] == "Amount"


def test_conflict_and_dict_roundtrip(tmp_path):
    lay = ce.layout_from_changes(COLS, delete=["n"])
    o = ce.ColumnOptions(layout=lay, output_dir=str(tmp_path / "out"), overwrite="error")
    o2 = ce.ColumnOptions.from_dict(o.to_dict())
    assert o2.layout[0].name == "id" and isinstance(o2.layout[0], ce.ColumnSpec)
    out = tmp_path / "out"
    out.mkdir()
    (out / "c_columns.xlsx").write_bytes(b"x")
    plan = ce.plan_columns(make(tmp_path), o2)
    assert plan.conflict and not plan.can_run


def test_no_header_columns(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("1,a\n2,b\n")
    plan = ce.plan_columns(p, ce.ColumnOptions(layout=[ce.ColumnSpec("Only", "existing", "Column_2")],
                                               has_header=False, output_dir=str(tmp_path / "o")))
    assert plan._result["Only"].to_list() == ["a", "b"]
