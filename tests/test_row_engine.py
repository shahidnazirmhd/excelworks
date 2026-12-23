import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from core import row_engine as re_
from core.job import JobContext


def make(tmp_path, n=6, name="r.xlsx", extra=None):
    p = tmp_path / name
    df = pl.DataFrame({"id": list(range(1, n + 1)), "v": [f"v{i}" for i in range(1, n + 1)]})
    wr.write_workbook({"Data": df, **(extra or {})}, p, policy="overwrite")
    return p


def run(tmp_path, **kw):
    p = make(tmp_path, n=kw.pop("n", 6))
    return re_.plan_rows(p, re_.RowOptions(output_dir=str(tmp_path / "out"), **kw))


def ids(plan):
    return plan._result["id"].to_list()


def test_parse_ranges():
    assert re_.parse_ranges("2-4, 7, 9-", 2, 10) == [0, 1, 2, 5, 7, 8]
    assert re_.parse_ranges("", 2, 10) == []
    for bad, msg in [("1", "header"), ("11", "does not exist"), ("5-3", "backwards"), ("x", "not a valid")]:
        with pytest.raises(re_.RowConfigError, match=msg):
            re_.parse_ranges(bad, 2, 10)
    assert re_.parse_ranges("1-2", 1, 10) == [0, 1]           # no header: row 1 is data


def test_parse_inserts_moves():
    assert re_.parse_inserts("5\n6:3\n") == [re_.InsertSpec(5, 1), re_.InsertSpec(6, 3)]
    assert re_.parse_moves("3-4 > 2\n7 > end") == [re_.MoveSpec("3-4", 2), re_.MoveSpec("7", None)]
    with pytest.raises(re_.RowConfigError):
        re_.parse_inserts("a")
    with pytest.raises(re_.RowConfigError):
        re_.parse_moves("3 2")


def test_delete(tmp_path):
    plan = run(tmp_path, delete_rows="3-4, 7")            # Excel rows 3,4,7 = ids 2,3,6
    assert ids(plan) == [1, 4, 5] and plan.rows_in == 6 and plan.rows_out == 3
    assert plan.stats[0]["change"] == "Deleted" and plan.stats[0]["rows"] == "3"


def test_delete_blank_rows(tmp_path):
    p = tmp_path / "b.xlsx"
    wr.write_workbook({"D": pl.DataFrame({"a": [1, None, 3, None], "b": ["x", None, None, "  "]})}, p,
                      policy="overwrite")
    plan = re_.plan_rows(p, re_.RowOptions(delete_blank=True, output_dir=str(tmp_path / "o")))
    assert plan._result["a"].to_list() == [1, 3]


def test_move_before_and_to_end(tmp_path):
    plan = run(tmp_path, moves=[re_.MoveSpec("6", 2)])     # last row (id 5? no: Excel row 6 = id 5) to the top
    assert ids(plan) == [5, 1, 2, 3, 4, 6]
    plan = run(tmp_path, moves=[re_.MoveSpec("2-3", None)])
    assert ids(plan) == [3, 4, 5, 6, 1, 2]
    d = plan.detail
    assert d["Change"].to_list()[-2:] == ["Moved", "Moved"] and d["Original Row"].to_list()[-2:] == [2, 3]


def test_insert_blank_rows(tmp_path):
    plan = run(tmp_path, inserts=[re_.InsertSpec(3, 2), re_.InsertSpec(8)])    # 8 = one past the last row (7)
    assert ids(plan) == [1, None, None, 2, 3, 4, 5, 6, None]
    assert plan._result["v"].null_count() == 3
    assert plan.detail["Change"].to_list().count("Inserted blank row") == 3


def test_reverse_and_combination(tmp_path):
    plan = run(tmp_path, reverse=True)
    assert ids(plan) == [6, 5, 4, 3, 2, 1]
    plan = run(tmp_path, delete_rows="2", moves=[re_.MoveSpec("7", 3)], inserts=[re_.InsertSpec(4)], reverse=True)
    # after delete: 2..6; move id6 before id2 -> 6,2,3,4,5; insert blank before id3 -> 6,2,_,3,4,5 ; reversed
    assert ids(plan) == [5, 4, 3, None, 2, 6]


def test_errors(tmp_path):
    with pytest.raises(re_.RowConfigError, match="Every row"):
        run(tmp_path, n=3, delete_rows="2-")
    with pytest.raises(re_.RowConfigError, match="deleted, so it cannot be moved"):
        run(tmp_path, delete_rows="3", moves=[re_.MoveSpec("3", 2)])
    with pytest.raises(re_.RowConfigError, match="deleted, so rows cannot be moved before"):
        run(tmp_path, delete_rows="3", moves=[re_.MoveSpec("2", 3)])
    with pytest.raises(re_.RowConfigError, match="deleted, so rows cannot be inserted"):
        run(tmp_path, delete_rows="3", inserts=[re_.InsertSpec(3)])
    with pytest.raises(re_.RowConfigError, match="themselves"):
        run(tmp_path, moves=[re_.MoveSpec("2-4", 3)])
    with pytest.raises(re_.RowConfigError, match="outside the data"):
        run(tmp_path, inserts=[re_.InsertSpec(50)])
    with pytest.raises(re_.RowConfigError, match="at least 1"):
        run(tmp_path, inserts=[re_.InsertSpec(2, 0)])


def test_nothing_to_do_blocks(tmp_path):
    plan = run(tmp_path)
    assert not plan.changed and not plan.can_run and any("Nothing would change" in w for w in plan.warnings)


def test_execute_and_source_untouched(tmp_path):
    p = make(tmp_path, extra={"Other": pl.DataFrame({"q": [1]})})
    before = p.read_bytes()
    plan = re_.plan_rows(p, re_.RowOptions(delete_rows="2", reverse=True, keep_other_sheets=True,
                                           output_dir=str(tmp_path / "out")))
    assert not (tmp_path / "out").exists()
    res = re_.execute_job(JobContext(), plan)
    assert rd.read_table(res.output_files[0], "Data")["id"].to_list() == [6, 5, 4, 3, 2]
    assert [s.name for s in rd.list_sheets(res.output_files[0])] == ["Data", "Other"] and p.read_bytes() == before
    plan.release()
    res2 = re_.execute_job(JobContext(), plan)
    assert rd.read_table(res2.output_files[0]).height == 5


def test_no_header_numbering(tmp_path):
    p = tmp_path / "n.csv"
    p.write_text("a\nb\nc\n")
    plan = re_.plan_rows(p, re_.RowOptions(has_header=False, delete_rows="1", output_dir=str(tmp_path / "o")))
    assert plan._result["Column_1"].to_list() == ["b", "c"]


def test_roundtrip_dict():
    o = re_.RowOptions(moves=[re_.MoveSpec("2", 3)], inserts=[re_.InsertSpec(4, 2)], output_dir="x")
    o2 = re_.RowOptions.from_dict(o.to_dict())
    assert o2.moves == o.moves and o2.inserts == o.inserts
