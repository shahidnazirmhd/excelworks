import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.dateops_view import DateOpsView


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
    w.navigate("date_transform")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DF = pl.DataFrame({"start": ["2024-01-31", "2024-03-15"], "end": ["2024-02-29", "2024-04-15"]})


def load(win, qapp, tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF}, p, policy="overwrite")
    v = win._views["date_transform"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered_and_help(win):
    from app.help_content import HELP
    assert isinstance(win._views["date_transform"], DateOpsView) and "date_transform" in HELP


def test_row_widgets_follow_operation(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    r = v.rows[0]
    r.op.setCurrentIndex(r.op.findData("diff"))
    assert not r.column2.isHidden() and not r.unit.isHidden() and r.part.isHidden()
    r.today.setChecked(True)
    assert r.column2.isHidden() and r.to_step().use_today
    r.op.setCurrentIndex(r.op.findData("format"))
    assert not r.fmt.isHidden() and r.custom.isHidden()
    r.fmt.setCurrentIndex(r.fmt.findData(""))
    r.custom.setText("%d/%m/%y")
    assert not r.custom.isHidden() and r.to_step().format == "%d/%m/%y"


def test_full_flow(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    r = v.rows[0]
    r.op.setCurrentIndex(r.op.findData("diff"))
    r.column.setCurrentText("start")
    r.column2.setCurrentText("end")
    r.unit.setCurrentIndex(r.unit.findData("months"))
    r2 = v.add_row("extract", "end")
    r2.part.setCurrentIndex(r2.part.findData("weekday_name"))
    opts = v.collect_options()
    assert [s.op for s in opts.steps] == ["diff", "extract"] and opts.steps[0].unit == "months"
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run and v.stat_table.visible_count() == 2
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path, "Data")
    assert out["Months from start to end"].to_list() == [1, 1]
    assert out["end weekday name"].to_list() == ["Thursday", "Monday"]


def test_move_remove(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.add_row("add", "end")
    v._move_row(v.rows[1], -1)
    assert v.rows[0].op.currentData() == "add" and v.rows[0].number.text() == "1."
    v._remove_row(v.rows[0])
    assert len(v.rows) == 1


def test_bad_settings_stay_on_page(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.rows[0].op.setCurrentIndex(v.rows[0].op.findData("add"))
    v.rows[0].amount.setValue(0)
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None
