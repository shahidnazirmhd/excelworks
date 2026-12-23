import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from core.mapping_engine import TargetColumn
from ui.main_window import MainWindow
from ui.views.mapping_view import MappingView


def wait_for(cond, qapp, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def win(qapp, ctx):
    w = MainWindow(ctx)
    w.navigate("column_mapping")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


F1 = pl.DataFrame({"Customer": ["a", "b"], "Amt": [1, 2]})
F2 = pl.DataFrame({"customer_": ["c"], "Amount": [3]})


def files(tmp_path):
    p1, p2 = tmp_path / "f1.xlsx", tmp_path / "f2.xlsx"
    wr.write_workbook({"S": F1}, p1, policy="overwrite")
    wr.write_workbook({"S": F2}, p2, policy="overwrite")
    return [str(p1), str(p2)]


def to_configure(win, qapp, tmp_path):
    v = win._views["column_mapping"]
    v.add_files(files(tmp_path))
    v.out_dir.setText(str(tmp_path / "out"))
    v.go_next()
    assert wait_for(lambda: v.page == 1 and not v.busy, qapp)
    return v


def test_registered(win):
    assert isinstance(win._views["column_mapping"], MappingView)


def test_suggest_edit_and_full_flow(win, qapp, tmp_path):
    v = to_configure(win, qapp, tmp_path)
    assert [t.name for t in v._targets()] == ["Customer", "Amt", "Amount"]
    assert v._targets()[0].aliases == ["customer_"]
    v.table.item(1, 1).setText("Amount")                      # Amt also answers to Amount
    v.table.item(1, 0).setText("Amount")
    v.table.removeRow(2)
    assert [t.name for t in v._targets()] == ["Customer", "Amount"]
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    p = v.plan
    assert p.total_rows == 3 and v.unit_table.visible_count() == 2 and not any(
        x.exists() for x in p.output_paths)
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert v.review_files.count() == 2
    out = rd.read_table(v.result.paths[1])
    assert out.columns == ["Customer", "Amount"] and out["Customer"].to_list() == ["c"]
    v.reset()
    assert v.page == 0 and not v.files and v.table.rowCount() == 0


def test_combined_mode_options(win, qapp, tmp_path):
    v = to_configure(win, qapp, tmp_path)
    v.mode.setCurrentIndex(v.mode.findData("combined"))
    assert v.add_file_col.isEnabled()
    v.add_file_col.setChecked(True)
    v.out_name.setText("everything")
    o = v.collect_options()
    assert o.output_mode == "combined" and o.add_source_file and o.output_name == "everything"
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert len(v.plan.output_paths) == 1
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert rd.read_table(v.result.paths[0]).height == 3


def test_save_load_delete_mapping(win, qapp, tmp_path):
    v = to_configure(win, qapp, tmp_path)
    v.save_mapping("std")
    assert v.saved_box.findData("std") >= 0
    v.table.setRowCount(0)
    v.load_saved()
    assert [t.name for t in v._targets()] == ["Customer", "Amt", "Amount"]
    assert v.ctx.templates.get("mapping", "std", mark_used=False).config["targets"][0]["name"] == "Customer"
    with pytest.raises(ValueError):
        v.table.setRowCount(0)
        v.save_mapping("x")
    v.table.setRowCount(0)
    v.add_target()
    with pytest.raises(ValueError):
        v.save_mapping("y")
    v.load_saved()
    v.delete_saved()
    assert v.saved_box.findData("std") < 0


def test_move_and_errors(win, qapp, tmp_path):
    v = to_configure(win, qapp, tmp_path)
    v.table.selectRow(0)
    v.move(1)
    assert [t.name for t in v._targets()][:2] == ["Amt", "Customer"]
    v.table.item(0, 3).setCheckState(Qt.CheckState.Checked)
    assert v._targets()[0].required
    v.table.setRowCount(0)
    v.go_next()                                               # empty mapping stays on Configure
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    v.add_target(TargetColumn("Customer", ["Cust"]))
    assert v.table.rowCount() == 1


def test_no_files_cannot_proceed(win):
    v = win._views["column_mapping"]
    assert not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 0
    v.add_files(["/x/a.xlsx", "/x/a.xlsx", "/x/b.zip"])
    assert v.files == ["/x/a.xlsx"]
    v.file_list.item(0).setSelected(True)
    v._remove_selected()
    assert v.files == []
