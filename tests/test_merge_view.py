import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.merge_view import MergeExcelView, parse_column_map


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
    w.navigate("merge_excel")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def files(tmp_path):
    a = tmp_path / "a.xlsx"
    wr.write_workbook({"S": pl.DataFrame({"id": [1, 2], "Cust": ["x", "y"]})}, a, policy="overwrite")
    b = tmp_path / "b.csv"
    b.write_text("id,Customer\n3,z\n")
    return str(a), str(b)


def test_registered_and_column_map_parser():
    assert parse_column_map("Cust = Customer\n\n a=b ") == {"Cust": "Customer", "a": "b"}
    for bad in ("nonsense", "a =", "= b"):
        with pytest.raises(ValueError):
            parse_column_map(bad)


def test_registered(win):
    assert isinstance(win._views["merge_excel"], MergeExcelView)


def test_file_list_management(win, tmp_path):
    v = win._views["merge_excel"]
    a, b = files(tmp_path)
    v.add_files([a, b])
    v.add_files([a])
    assert v.files == [a, b] and v.next_btn.isEnabled()
    v.file_list.setCurrentRow(1)
    v._move(-1)
    assert v.files == [b, a]
    v.file_list.setCurrentRow(0)
    v._remove_selected()
    assert v.files == [a]
    v.clear_files()
    assert v.files == [] and not v.next_btn.isEnabled()


def test_full_flow(win, qapp, tmp_path):
    v = win._views["merge_excel"]
    a, b = files(tmp_path)
    v.add_files([a, b])
    assert v.out_dir.text() == str(tmp_path)
    v.go_next()
    assert v.page == 1
    v.out_dir.setText(str(tmp_path / "out"))
    v.column_map.setPlainText("cust = Customer")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.total_rows == 3 and not (tmp_path / "out").exists()
    assert v.source_table.visible_count() == 2 and v.column_table.visible_count() == 3
    assert v.column_table.proxy.index(0, 1).data() == "id"       # plan order kept
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path)
    assert out["Customer"].to_list() == ["x", "y", "z"] and out["Source File"].to_list() == ["a.xlsx", "a.xlsx", "b.csv"]
    v.reset()
    assert v.page == 0 and v.files == []


def test_bad_options_and_conflict_block(win, qapp, tmp_path):
    v = win._views["merge_excel"]
    a, b = files(tmp_path)
    v.add_files([a, b])
    v.go_next()
    v.out_dir.setText(str(tmp_path / "out"))
    v.column_map.setPlainText("garbage")
    v.go_next()
    assert v.page == 1 and not v.busy
    v.column_map.setPlainText("")
    v.out_name.setText("   ")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    v.out_name.setText("m")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    v.back_btn.setVisible(True)
    v.show_page(1)
    v.overwrite.setCurrentIndex(v.overwrite.findData("error"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.conflict and not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 2
