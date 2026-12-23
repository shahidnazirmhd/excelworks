import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.typeconv_view import TypeConvView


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
    w.navigate("type_conversion")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DF = pl.DataFrame({"amt": ["1,000.5", "x", "(5)"], "flag": ["yes", "no", "maybe"], "id": ["1", "2", "3"]})


def load(win, qapp, tmp_path, df=DF):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": df}, p, policy="overwrite")
    v = win._views["type_conversion"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered(win):
    assert isinstance(win._views["type_conversion"], TypeConvView)


def test_full_flow_with_problems(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    assert v.page == 1 and len(v.rows) == 1
    v.rows[0].column.setCurrentText("amt")
    v.rows[0].to.setCurrentIndex(v.rows[0].to.findData("decimal"))
    v.add_row("flag", "boolean")
    assert [c.to for c in v.collect_options().conversions] == ["decimal", "boolean"]
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.detail.height == 2 and v.tabs.isTabVisible(2) and v.tabs.tabText(2) == "Values that could not be converted"
    assert v.stat_table.visible_count() == 2 and not (tmp_path / "out").exists()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path, "Data")
    assert out["amt"].to_list() == [1000.5, None, -5.0]
    assert [s.name for s in rd.list_sheets(v.result.path)] == ["Data", "Conversion problems"]
    v.reset()
    assert v.page == 0 and not v.rows


def test_stop_on_problems_blocks_and_rows(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.rows[0].column.setCurrentText("amt")
    v.rows[0].to.setCurrentIndex(v.rows[0].to.findData("decimal"))
    v.on_error.setCurrentIndex(v.on_error.findData("stop"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.blocked and not v.next_btn.isEnabled()
    v.go_back()
    v._remove_row(v.rows[0])                              # the last row stays
    assert len(v.rows) == 1
    v.add_row("flag", "text")
    v._remove_row(v.rows[1])
    assert len(v.rows) == 1


def test_bad_settings_stay_on_configure(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.thousands.setText(".")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
    v.thousands.setText(",")
    v.date_format.setText("nonsense")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1
