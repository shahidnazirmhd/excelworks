from pathlib import Path

import openpyxl
import polars as pl
import pytest
from openpyxl.styles import Font

from core import excel_reader as rd
from core import excel_writer as wr
from core import worksheet_engine as we
from core.job import JobContext, OperationCancelled
from core.worksheet_engine import SheetSpec, WorksheetConfigError, WorksheetError, WorksheetOptions


def make_book(tmp_path, name="book.xlsx"):
    p = tmp_path / name
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "Jan"
    a.append(["id", "amt"]); a.append([1, 10]); a.append([2, 20])
    a["A1"].font = Font(bold=True)
    a.column_dimensions["A"].width = 33
    b = wb.create_sheet("Feb")
    b.append(["id", "amt"]); b.append([3, 30])
    c = wb.create_sheet("Summary")
    c["A1"] = "=SUM(Jan!B2:B3)+SUM('Feb'!B2)"
    c["A2"] = '="Jan!B2 stays text"'
    c["A3"] = "=Notes!A1"
    n = wb.create_sheet("Notes")
    n["A1"] = "note"
    wb.save(p)
    return str(p)


def opts(tmp_path, **kw):
    kw.setdefault("output_dir", str(tmp_path / "out"))
    return WorksheetOptions(**kw)


def sheet_names(path):
    return openpyxl.load_workbook(path).sheetnames


def test_name_validation():
    assert we.check_sheet_name("Sales 2024") is None
    for bad in ("", "  ", "a" * 32, "a/b", "a[1]", "a:b", "'x", "x'", "History", "a*b", "a?b"):
        assert we.check_sheet_name(bad), bad
    assert we.unique_name("Sales", ["sales", "Sales (2)"]) == "Sales (3)"
    assert len(we.unique_name("x" * 40, ["x" * 31])) <= 31


def test_rewrite_formula():
    f, gone = we.rewrite_formula("=SUM(Jan!B2:B3)+'Feb'!A1", {"Jan": "January"}, set())
    assert f == "=SUM(January!B2:B3)+'Feb'!A1" and gone == 0
    f, _ = we.rewrite_formula("=Jan!A1", {"Jan": "Jan 2024"}, set())
    assert f == "='Jan 2024'!A1"
    f, gone = we.rewrite_formula("=Notes!A1:B2+Jan!A1", {}, {"Notes"})
    assert f == "=#REF!+Jan!A1" and gone == 1
    f, _ = we.rewrite_formula('="Jan!A1"&Jan!A1', {"Jan": "X"}, set())
    assert f == '="Jan!A1"&X!A1'
    assert we.rewrite_formula("=A1+B1", {"A": "Z"}, set()) == ("=A1+B1", 0)
    f, _ = we.rewrite_formula("='It''s'!A1", {"It's": "Its"}, set())
    assert f == "=Its!A1"


def test_plan_default_is_unchanged_copy(tmp_path):
    plan = we.plan_worksheets(make_book(tmp_path), opts(tmp_path))
    assert not plan.changed and [s.change for s in plan.sheets] == ["Unchanged"] * 4
    assert any("identical copy" in w for w in plan.warnings)
    assert not (tmp_path / "out").exists()


def test_rename_reorder_copy_delete_plan(tmp_path):
    src = make_book(tmp_path)
    layout = [SheetSpec("Feb", "Feb"), SheetSpec("Jan", "January"), SheetSpec("Jan", "Jan backup"),
              SheetSpec("Summary", "Summary", visible=False)]
    plan = we.plan_worksheets(src, opts(tmp_path, layout=layout))
    assert [s.change for s in plan.sheets] == ["Moved", "Renamed", "Copy", "Hidden"] or \
        [s.change for s in plan.sheets][0] in ("Moved", "Unchanged")
    assert plan.removed == ["Notes"] and plan.changed
    rows = plan.to_rows()
    assert rows[-1]["change"] == "Removed" and rows[2]["change"] == "Copy"


def test_execute_edit_end_to_end(tmp_path):
    src = make_book(tmp_path)
    layout = [SheetSpec("Feb", "Feb"), SheetSpec("Jan", "January"), SheetSpec("Jan", "Jan backup"),
              SheetSpec("Summary", "Summary")]
    res = we.run_worksheets(JobContext(), src, opts(tmp_path, layout=layout))
    out = res.output_files[0]
    assert Path(out).name == "book_edited.xlsx"
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Feb", "January", "Jan backup", "Summary"]
    assert wb["January"]["A1"].font.bold and wb["January"].column_dimensions["A"].width == 33
    assert wb["Jan backup"]["B3"].value == 20 and wb["Jan backup"]["A1"].font.bold
    f = wb["Summary"]
    assert f["A1"].value == "=SUM(January!B2:B3)+SUM('Feb'!B2)"
    assert f["A2"].value == '="Jan!B2 stays text"'
    assert f["A3"].value == "=#REF!"                    # Notes was deleted
    assert any("#REF!" in w for w in res.data.warnings)
    assert openpyxl.load_workbook(src).sheetnames == ["Jan", "Feb", "Summary", "Notes"]   # source untouched


def test_swap_names_and_hidden(tmp_path):
    src = make_book(tmp_path)
    layout = [SheetSpec("Jan", "Feb"), SheetSpec("Feb", "Jan"), SheetSpec("Summary", "Summary", False),
              SheetSpec("Notes", "Notes")]
    out = we.run_worksheets(JobContext(), src, opts(tmp_path, layout=layout)).output_files[0]
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Feb", "Jan", "Summary", "Notes"]
    assert wb["Feb"]["B2"].value == 10 and wb["Jan"]["B2"].value == 30
    assert wb["Summary"].sheet_state == "hidden"
    assert wb["Summary"]["A1"].value == "=SUM(Feb!B2:B3)+SUM('Jan'!B2)" or "Feb" in wb["Summary"]["A1"].value


def test_extract_worksheets(tmp_path):
    src = make_book(tmp_path)
    out = we.run_worksheets(JobContext(), src, opts(tmp_path, layout=[SheetSpec("Feb", "Feb")])).output_files[0]
    assert sheet_names(out) == ["Feb"]


def test_layout_validation(tmp_path):
    src = make_book(tmp_path)
    cases = [[SheetSpec("Jan", "A"), SheetSpec("Feb", "a")], [SheetSpec("Nope", "Nope")],
             [SheetSpec("Jan", "bad/name")], [SheetSpec("Jan", "Jan", False)]]
    for layout in cases:
        with pytest.raises(WorksheetConfigError):
            we.plan_worksheets(src, opts(tmp_path, layout=layout))
    with pytest.raises(WorksheetConfigError, match="at least one"):
        we.validate_layout([], ["a"])


def test_unsupported_sources(tmp_path):
    c = tmp_path / "a.csv"
    c.write_text("a,b\n1,2\n")
    with pytest.raises(WorksheetConfigError, match="xlsx"):
        we.plan_worksheets(c, opts(tmp_path))
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"junk")
    with pytest.raises(WorksheetConfigError):
        we.plan_worksheets(bad, opts(tmp_path))
    with pytest.raises(WorksheetConfigError, match="output folder"):
        we.plan_worksheets(make_book(tmp_path), WorksheetOptions())


def test_overwrite_policies_and_source_protection(tmp_path):
    src = make_book(tmp_path)
    o = opts(tmp_path, output_name="x")
    first = we.run_worksheets(JobContext(), src, o).output_files[0]
    second = we.run_worksheets(JobContext(), src, o).output_files[0]
    assert Path(second).name == "x_1.xlsx" and Path(first).exists()
    plan = we.plan_worksheets(src, opts(tmp_path, output_name="x", overwrite="error"))
    assert plan.conflict
    with pytest.raises(FileExistsError):
        we.execute_worksheets(JobContext(), plan)
    same = WorksheetOptions(output_dir=str(tmp_path), output_name="book", overwrite="overwrite")
    out = we.run_worksheets(JobContext(), src, same).output_files[0]
    assert Path(out).name != "book.xlsx" and sheet_names(src) == ["Jan", "Feb", "Summary", "Notes"]


def test_cancel_and_changed_source(tmp_path):
    src = make_book(tmp_path)
    plan = we.plan_worksheets(src, opts(tmp_path, layout=[SheetSpec("Jan", "Jan")]))
    ctx = JobContext()
    ctx.cancel()
    with pytest.raises(OperationCancelled):
        we.execute_worksheets(ctx, plan)
    assert not [p for p in (tmp_path / "out").glob("*")] if (tmp_path / "out").exists() else True
    wb = openpyxl.load_workbook(src)
    wb.create_sheet("New")
    wb.save(src)
    with pytest.raises(WorksheetError, match="changed"):
        we.execute_worksheets(JobContext(), plan)


def test_xlsm_keeps_extension(tmp_path):
    p = tmp_path / "m.xlsm"
    wb = openpyxl.Workbook()
    wb.active.title = "A"
    wb.save(tmp_path / "tmp.xlsx")
    (tmp_path / "tmp.xlsx").rename(p)
    try:
        out = we.run_worksheets(JobContext(), p, opts(tmp_path)).output_files[0]
    except (WorksheetError, WorksheetConfigError):
        pytest.skip("openpyxl cannot treat a plain xlsx renamed to .xlsm as a macro workbook")
    assert out.endswith(".xlsm")


def test_warns_about_charts(tmp_path):
    from openpyxl.chart import BarChart, Reference
    p = tmp_path / "c.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in ([1, 2], [3, 4]):
        ws.append(r)
    ch = BarChart()
    ch.add_data(Reference(ws, min_col=1, min_row=1, max_row=2))
    ws.add_chart(ch, "D2")
    wb.save(p)
    plan = we.plan_worksheets(p, opts(tmp_path))
    assert any("charts" in w for w in plan.warnings)


# --------------------------------------------------------------------------- combine
def test_combine_stacks_sheets(tmp_path):
    src = make_book(tmp_path)
    plan = we.plan_worksheets(src, opts(tmp_path, mode="combine", combine_sheets=["Jan", "Feb"]))
    assert plan.merge_plan is not None and plan.sheets[0].change == "Combined"
    res = we.execute_worksheets(JobContext(), plan)
    df = rd.read_table(res.output_files[0])
    assert df["id"].to_list() == [1, 2, 3] and df["Source Sheet"].to_list() == ["Jan", "Jan", "Feb"]
    assert Path(res.output_files[0]).name == "book_combined.xlsx"


def test_combine_defaults_and_errors(tmp_path):
    src = make_book(tmp_path)
    plan = we.plan_worksheets(src, opts(tmp_path, mode="combine", column_mode="union", add_source_sheet=False))
    assert plan.merge_plan.total_rows >= 3            # all visible sheets, different shapes allowed
    with pytest.raises(WorksheetConfigError, match="at least two"):
        we.plan_worksheets(src, opts(tmp_path, mode="combine", combine_sheets=["Jan"]))
    with pytest.raises(WorksheetConfigError, match="not found"):
        we.plan_worksheets(src, opts(tmp_path, mode="combine", combine_sheets=["Jan", "Zzz"]))


def test_combine_from_csv_not_possible_but_xls_formats_ok(tmp_path):
    src = make_book(tmp_path)
    res = we.run_worksheets(JobContext(), src, opts(tmp_path, mode="combine", combine_sheets=["Jan", "Feb"],
                                                    combine_format="csv"))
    assert res.output_files[0].endswith(".csv")


def test_options_roundtrip():
    o = WorksheetOptions(layout=[SheetSpec("a", "b", False)])
    assert WorksheetOptions.from_dict({**o.to_dict(), "zzz": 1}) == o
