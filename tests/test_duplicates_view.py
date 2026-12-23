import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.duplicates_view import DuplicatesView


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
    w.navigate("remove_duplicates")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def ready(win, qapp, tmp_path, rows=None):
    p = tmp_path / "d.xlsx"
    df = pl.DataFrame(rows or {"id": [1, 2, 3, 4], "email": ["a@x", "A@X", "b@x", "a@x"]})
    wr.write_workbook({"S": df}, p, policy="overwrite")
    v = win._views["remove_duplicates"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: v.page == 1 and not v.busy and v.col_list.count() > 0, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def tick(v, name):
    for i in range(v.col_list.count()):
        if v.col_list.item(i).text() == name:
            v.col_list.item(i).setCheckState(Qt.CheckState.Checked)


def test_registered(win):
    assert isinstance(win._views["remove_duplicates"], DuplicatesView)


def test_configure_controls(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    assert v.next_btn.isEnabled() and v.collect_options().key_columns is None
    tick(v, "email")
    assert v.collect_options().key_columns == ["email"]
    v._tick_all(True)
    assert len(v.collect_options().key_columns) == 2
    v.mode.setCurrentIndex(v.mode.findData("mark"))
    assert not v.write_dups.isEnabled() and not v.layout_box.isEnabled()
    v.mode.setCurrentIndex(v.mode.findData("remove"))
    v.out_format.setCurrentIndex(v.out_format.findData("csv"))
    assert not v.layout_box.model().item(1).isEnabled()


def test_full_flow(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    tick(v, "email")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert (v.plan.kept_rows, v.plan.removed_rows) == (2, 2) and v.next_btn.isEnabled()
    assert not (tmp_path / "out").exists()
    assert v.group_table.visible_count() == 1 and v.out_table.visible_count() == 2
    assert v.group_table.proxy.index(0, 1).data() == "3"
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert v.review_table.visible_count() == 2
    cleaned = rd.read_table(v.result.files[0].path)
    assert cleaned["id"].to_list() == [1, 3]
    v.reset()
    assert v.page == 0 and v.col_list.count() == 0


def test_no_duplicates_blocks_export(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    tick(v, "id")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert not v.plan.can_run and not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 2


def test_mark_mode_flow(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    tick(v, "email")
    v.mode.setCurrentIndex(v.mode.findData("mark"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    df = rd.read_table(v.result.files[0].path)
    assert df.height == 4 and "Duplicate Status" in df.columns


def test_invalid_options_stay_on_configure(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    v.out_dir.setText("")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
