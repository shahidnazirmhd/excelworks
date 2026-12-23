import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.compare_view import CompareView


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
    w.navigate("compare_excel")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


OLD = pl.DataFrame({"id": [1, 2, 3], "name": ["a", "b", "c"], "amt": [1, 2, 3]})
NEW = pl.DataFrame({"id": [2, 3, 4], "name": ["b", "C!", "d"], "amt": [2, 3, 4]})


def loaded(win, qapp, tmp_path, new=NEW):
    old_p, new_p = tmp_path / "old.xlsx", tmp_path / "new.xlsx"
    wr.write_workbook({"S": OLD}, old_p, policy="overwrite")
    wr.write_workbook({"S": new}, new_p, policy="overwrite")
    v = win._views["compare_excel"]
    v._choose("old", [str(old_p)])
    assert wait_for(lambda: v.old and not v.busy, qapp)
    assert not v.next_btn.isEnabled()
    v._choose("new", [str(new_p)])
    assert wait_for(lambda: v.new and not v.busy and v.common, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered(win):
    assert isinstance(win._views["compare_excel"], CompareView)


def test_full_flow(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    assert v.next_btn.isEnabled() and v.common == ["id", "name", "amt"]
    v.go_next()
    assert v.page == 1 and v._checked(v.key_list) == ["id"]
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    p = v.plan
    assert (p.counts["added"], p.counts["deleted"], p.counts["modified"]) == (1, 1, 1)
    assert not (tmp_path / "out").exists() and v.stat_table.visible_count() == 6
    assert v.tabs.isTabVisible(0) and not v.tabs.isTabVisible(4) and v.next_btn.isEnabled()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert rd.read_table(v.result.path, "Modified")["New Value"].to_list() == ["C!"]
    v.reset()
    assert v.page == 0 and v.old is None


def test_needs_key_and_columns_option(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    v.go_next()
    v.key_list.item(0).setCheckState(Qt.CheckState.Unchecked)
    v.go_next()
    assert v.page == 1
    v.key_list.item(0).setCheckState(Qt.CheckState.Checked)
    v.all_columns.setChecked(False)
    with pytest.raises(ValueError):
        v.collect_options()
    v.col_list.item(2).setCheckState(Qt.CheckState.Checked)
    assert v.collect_options().columns == ["amt"]
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.counts["modified"] == 0


def test_duplicate_key_error_stays_and_no_common_columns(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path, new=pl.DataFrame({"id": [1, 1], "name": ["x", "y"], "amt": [1, 2]}))
    v.go_next()
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    v.dups.setCurrentIndex(v.dups.findData("first"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    v.reset()
    v._choose("old", [str(tmp_path / "old.xlsx")])
    other = tmp_path / "other.xlsx"
    wr.write_workbook({"S": pl.DataFrame({"zzz": [1]})}, other, policy="overwrite")
    v._choose("new", [str(other)])
    assert wait_for(lambda: v.new and not v.busy, qapp)
    assert not v.next_btn.isEnabled() and not v.common
    v.go_next()
    assert v.page == 0


def test_conflict_blocks_report(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "compare_old_vs_new.xlsx").write_bytes(b"x")
    v.overwrite.setCurrentIndex(v.overwrite.findData("error"))
    v.go_next()
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.conflict and not v.next_btn.isEnabled()
