import time

import openpyxl
import pytest
from PySide6.QtCore import Qt

from ui.main_window import MainWindow
from ui.views.worksheet_view import WorksheetView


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
    w.navigate("combine_sheets")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def book(tmp_path):
    p = tmp_path / "b.xlsx"
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "Jan"
    a.append(["id", "v"]); a.append([1, 2])
    wb.create_sheet("Feb").append(["id", "v"])
    wb["Feb"].append([3, 4])
    wb.create_sheet("Notes")["A1"] = "n"
    wb.save(p)
    return str(p)


def ready(win, qapp, tmp_path):
    v = win._views["combine_sheets"]
    v._files_chosen([book(tmp_path)])
    assert wait_for(lambda: v.page == 1 and not v.busy, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def names(v):
    return [v.table.item(r, 0).text() for r in range(v.table.rowCount())]


def test_registered(win):
    assert isinstance(win._views["combine_sheets"], WorksheetView)


def test_edit_table_operations(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    assert names(v) == ["Jan", "Feb", "Notes"]
    assert v.next_btn.isEnabled()                 # Preview must be clickable on the configure page
    v.table.selectRow(0)
    v._move(1)
    assert names(v) == ["Feb", "Jan", "Notes"]
    v.table.selectRow(1)
    v._duplicate()
    assert names(v) == ["Feb", "Jan", "Jan copy", "Notes"]
    v.table.selectRow(3)
    v._delete()
    assert names(v) == ["Feb", "Jan", "Jan copy"]
    v._reset_layout()
    assert names(v) == ["Jan", "Feb", "Notes"]
    for _ in range(2):
        v.table.selectRow(0)
        v._delete()
    v.table.selectRow(0)
    v._delete()
    assert v.table.rowCount() == 1            # the last worksheet cannot be deleted


def test_edit_flow_creates_file(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    v.table.item(0, 0).setText("January")
    v.table.selectRow(2)
    v._delete()
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert not (tmp_path / "out").exists()
    changes = [v.plan_table.proxy.index(r, 3).data() for r in range(v.plan_table.visible_count())]
    assert changes[:2] == ["Renamed", "Unchanged"] and "Removed" in changes
    assert v.next_btn.isEnabled()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert openpyxl.load_workbook(v.result.path).sheetnames == ["January", "Feb"]


def test_unchanged_layout_cannot_be_created(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert not v.plan.changed and not v.next_btn.isEnabled()


def test_invalid_name_stays_on_configure(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    v.table.item(0, 0).setText("bad/name")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1


def test_combine_flow(win, qapp, tmp_path):
    from core import excel_reader as rd
    v = ready(win, qapp, tmp_path)
    v.mode.setCurrentIndex(1)
    v.sheet_list.item(2).setCheckState(Qt.CheckState.Unchecked)
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    df = rd.read_table(v.result.path)
    assert df["id"].to_list() == [1, 3] and df["Source Sheet"].to_list() == ["Jan", "Feb"]


def test_csv_source_only_offers_combine(win, qapp, tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("a\n1\n")
    v = win._views["combine_sheets"]
    v._files_chosen([str(f)])
    assert wait_for(lambda: v.page == 1 and not v.busy, qapp)
    assert v.mode.currentIndex() == 1 and not v.mode.model().item(0).isEnabled()
