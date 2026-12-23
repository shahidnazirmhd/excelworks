import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow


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
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DATA = pl.DataFrame({"id": [1, 2, 3, 4], "name": ["bob", "Alice", "carol", "dave"], "score": [5, 9, 7, 1]})


def load(win, qapp, tmp_path, view_id, name="t.xlsx"):
    win.navigate(view_id)
    p = tmp_path / name
    wr.write_workbook({"Data": DATA, "Other": pl.DataFrame({"q": [1]})}, p, policy="overwrite")
    v = win._views[view_id]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v, p


def preview(v, qapp):
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)


def execute(v, qapp):
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)


def test_all_registered(win):
    from ui.views.append_view import AppendView
    from ui.views.column_view import ColumnView
    from ui.views.row_view import RowView
    from ui.views.sort_view import SortView
    for vid, cls in [("append_data", AppendView), ("sort_data", SortView), ("column_ops", ColumnView),
                     ("row_ops", RowView)]:
        win.navigate(vid)
        assert isinstance(win._views[vid], cls)


# ---------------------------------------------------------------- sort
def test_sort_flow(win, qapp, tmp_path):
    v, p = load(win, qapp, tmp_path, "sort_data")
    assert v.page == 1 and len(v.key_rows) == 1 and v.columns == ["id", "name", "score"]
    v.key_rows[0].column.setCurrentText("score")
    v.key_rows[0].order.setCurrentIndex(v.key_rows[0].order.findData(True))
    v.add_key("name")
    assert len(v.key_rows) == 2
    v._remove_key(v.key_rows[1])
    o = v.collect_options()
    assert o.keys[0].column == "score" and o.keys[0].descending and o.sheet == "Data"
    preview(v, qapp)
    assert v.plan.changed and not (tmp_path / "out").exists() and v.stat_table.visible_count() == 1
    assert not v.tabs.isTabVisible(2)
    execute(v, qapp)
    assert rd.read_table(v.result.path)["id"].to_list() == [2, 3, 1, 4]
    v.reset()
    assert v.page == 0 and not v.key_rows


def test_sort_already_sorted_blocks(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "sort_data")
    v.key_rows[0].column.setCurrentText("id")
    preview(v, qapp)
    assert not v.plan.can_run and not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 2


def test_sort_bad_sheet_header_toggle_reloads_columns(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "sort_data")
    v.sheet_box.setCurrentIndex(1)
    assert wait_for(lambda: not v.busy and v.columns == ["q"], qapp)
    assert v.key_rows[0].column.currentText() == "q"
    assert not v.keep_others.isChecked() or v.keep_others.isEnabled()


# ---------------------------------------------------------------- columns
def test_column_flow(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "column_ops")
    assert v.table.rowCount() == 3
    v.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)           # remove id
    v.table.item(1, 1).setText("Full Name")                              # rename
    v.table.selectRow(1)
    v.move_row(1)                                                        # score before Full Name
    v.table.selectRow(1)
    v.new_kind.setCurrentIndex(v.new_kind.findData("fixed"))
    v.new_name.setText("Status")
    v.new_value.setText("open")
    v.add_new()
    names = [s.name for s in v.current_layout()]
    assert names == ["score", "Status", "Full Name"]
    preview(v, qapp)
    assert v.plan.changed and v.plan.cols_out == 3
    execute(v, qapp)
    out = rd.read_table(v.result.path)
    assert "Full Name" in out.columns and "id" not in out.columns and out["Status"].to_list() == ["open"] * 4


def test_column_unchanged_blocks_and_errors(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "column_ops")
    preview(v, qapp)
    assert not v.plan.can_run
    v.go_back()
    v.table.item(0, 1).setText("name")                                   # duplicate of "name"
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    for i in range(3):
        v.table.item(i, 0).setCheckState(Qt.CheckState.Unchecked)
    with pytest.raises(ValueError):
        v.make_options()
    v.new_name.setText("")
    v.add_new()                                                          # warns, adds nothing
    assert len(v.specs) == 3


# ---------------------------------------------------------------- rows
def test_row_flow(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "row_ops")
    v.delete_rows.setText("2")
    v.moves.setPlainText("5 > 3")
    v.inserts.setPlainText("5:1")
    preview(v, qapp)
    assert v.plan.rows_out == 4 and v.tabs.isTabVisible(2) and v.stat_table.visible_count() == 3
    execute(v, qapp)
    assert rd.read_table(v.result.path)["id"].to_list() == [None, 4, 2, 3]


def test_row_invalid_input_stays(win, qapp, tmp_path):
    v, _ = load(win, qapp, tmp_path, "row_ops")
    v.delete_rows.setText("2-99")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    v.delete_rows.setText("")
    v.inserts.setPlainText("zz")
    v.go_next()
    assert v.page == 1
    v.inserts.setPlainText("")
    preview(v, qapp)                                                     # nothing to do: plan blocks Export
    assert not v.plan.can_run


# ---------------------------------------------------------------- append
def test_append_flow(win, qapp, tmp_path):
    win.navigate("append_data")
    base = tmp_path / "base.xlsx"
    wr.write_workbook({"Data": DATA}, base, policy="overwrite")
    other = tmp_path / "more.xlsx"
    wr.write_workbook({"S": pl.DataFrame({"SCORE": [3], "id": [5], "name": ["eve"]})}, other, policy="overwrite")
    v = win._views["append_data"]
    v._files_chosen([str(base)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    assert v.page == 0 and not v.next_btn.isEnabled()                    # needs files to append
    v.add_files([str(other), str(other)])
    assert v.file_list.count() == 1 and v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 1
    v.out_dir.setText(str(tmp_path / "out"))
    v.add_source.setChecked(True)
    preview(v, qapp)
    assert v.plan.rows_out == 5 and v.stat_table.visible_count() == 2 and not (tmp_path / "out").exists()
    execute(v, qapp)
    out = rd.read_table(v.result.path)
    assert out["id"].to_list() == [1, 2, 3, 4, 5] and out["Source"].to_list()[-1] == "more.xlsx"
    v.reset()
    assert v.page == 0 and v.file_list.count() == 0


def test_append_list_controls(win, qapp, tmp_path):
    win.navigate("append_data")
    v = win._views["append_data"]
    v.add_files(["/x/a.xlsx", "/x/b.xlsx", "/x/c.zip"])
    assert v.append_files == ["/x/a.xlsx", "/x/b.xlsx"]
    v.file_list.setCurrentRow(1)
    v.file_list.item(1).setSelected(True)
    v._move(-1)
    assert v.append_files == ["/x/b.xlsx", "/x/a.xlsx"]
    v.clear_files()
    assert v.append_files == []
    v.sheet_mode.setCurrentIndex(v.sheet_mode.findData("names"))
    assert v.sheet_names.isEnabled()
