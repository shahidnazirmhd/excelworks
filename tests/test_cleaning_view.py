import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.cleaning_view import CleaningView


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
    w.navigate("data_cleaning")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DF = pl.DataFrame({"name": ["  Ann  ", "n/a", "Bob"], "city": [" x ", "y", "z"], "n": [1, 2, 3]})


def load(win, qapp, tmp_path, df=DF):
    p = tmp_path / "c.xlsx"
    wr.write_workbook({"Data": df}, p, policy="overwrite")
    v = win._views["data_cleaning"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered(win):
    assert isinstance(win._views["data_cleaning"], CleaningView)


def test_full_flow(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    assert v.page == 1 and v.col_list.count() == 3
    v.case.setCurrentIndex(v.case.findData("upper"))
    o = v.collect_options()
    assert o.case == "upper" and o.columns is None and "N/A" in o.null_tokens
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.changed and not (tmp_path / "out").exists() and v.stat_table.visible_count() >= 5
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path)
    assert out["name"].to_list() == ["ANN", None, "BOB"] and out["city"].to_list() == ["X", "Y", "Z"]
    v.reset()
    assert v.page == 0 and v.col_list.count() == 0


def test_column_scope_errors_and_clean_data(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.all_text.setChecked(False)
    assert v.col_list.isEnabled()
    with pytest.raises(ValueError):
        v.make_options()
    v.col_list.item(1).setCheckState(Qt.CheckState.Checked)
    assert v.make_options().columns == ["city"]
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan._result["name"].to_list()[0] == "  Ann  " and v.plan._result["city"].to_list()[0] == "x"
    v.go_back()
    v.go_back()
    v.reset()
    v2 = load(win, qapp, tmp_path, pl.DataFrame({"a": ["x", "y"]}))
    v2.go_next()
    assert wait_for(lambda: v2.page == 2 and not v2.busy, qapp)
    assert not v2.plan.can_run and not v2.next_btn.isEnabled()
