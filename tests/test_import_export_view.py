import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from tests.test_part_i_views import wait_for, win  # noqa: F401


def test_registered_with_help(win):
    from app.help_content import HELP
    win.navigate("import_export")
    assert "import_export" in HELP and "import_export" in win._views


def test_flow_convert_two_files(win, qapp, tmp_path):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("code;n\n007;1\n")
    b.write_text("code;n\n008;2\n")
    win.navigate("import_export")
    v = win._views["import_export"]
    v.add_files([str(a), str(b), str(a)])                            # duplicate ignored
    assert len(v.files) == 2 and v.out_dir.text().endswith("converted")
    v.out_dir.setText(str(tmp_path / "out"))
    v.out_format.setCurrentIndex(v.out_format.findData("xlsx"))
    v.in_delim.setCurrentIndex(v.in_delim.findData(";"))
    v.keep_text.setChecked(True)
    v.go_next()
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run and v.plan_table.model().rowCount() == 2
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert v.result.records == 2 and v.result_table.model().rowCount() == 2
    out = rd.read_table(tmp_path / "out" / "a.xlsx", infer_types=False)
    assert out["code"].to_list() == ["007"] and out.columns == ["code", "n"]


def test_bad_settings_stay_on_page(win, qapp, tmp_path):
    a = tmp_path / "a.csv"
    a.write_text("x\n1\n")
    win.navigate("import_export")
    v = win._views["import_export"]
    v.add_files([str(a)])
    v.go_next()
    v.sheet_mode.setCurrentIndex(v.sheet_mode.findData("named"))     # no name typed
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None


def test_add_folder_remove_and_clear(win, qapp, tmp_path):
    (tmp_path / "sub").mkdir()
    for n in ("a.csv", "b.xlsx", "c.pdf", "~$tmp.xlsx", "sub/d.tsv"):
        (tmp_path / n).write_text("x\n1\n") if not n.endswith("xlsx") else wr.write_workbook(
            {"S": pl.DataFrame({"x": [1]})}, tmp_path / n, policy="overwrite")
    win.navigate("import_export")
    v = win._views["import_export"]
    assert v.add_folder(str(tmp_path)) == 2
    v.clear_files()
    v.subfolders.setChecked(True)
    assert v.add_folder(str(tmp_path)) == 3 and v.next_btn.isEnabled()
    v.file_list.setCurrentRow(0)
    v.file_list.item(0).setSelected(True)
    v.remove_selected()
    assert len(v.files) == 2
    v.clear_files()
    assert v.files == [] and not v.next_btn.isEnabled()
    empty = tmp_path / "empty"
    empty.mkdir()
    assert v.add_folder(str(empty)) == 0
