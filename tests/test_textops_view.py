import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.textops_view import TextOpsView, layout_for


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
    w.navigate("text_transform")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DF = pl.DataFrame({"full": ["Smith, John", "Doe, Jane"], "code": ["7", "42"]})


def load(win, qapp, tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF}, p, policy="overwrite")
    v = win._views["text_transform"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered_and_help_topic(win):
    from app.help_content import HELP
    assert isinstance(win._views["text_transform"], TextOpsView) and "text_transform" in HELP


def test_layout_rules():
    assert layout_for("split", "")["names"] and layout_for("merge", "")["columns"]
    assert layout_for("extract", "between")["text2"] == "To"
    assert layout_for("trim", "edges")["text"] is None


def test_full_flow(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    assert v.page == 1 and len(v.rows) == 1
    r = v.rows[0]
    r.op.setCurrentIndex(r.op.findData("split"))
    r.column.setCurrentText("full")
    r.text.setText(",")
    r.num.setValue(2)
    r.names.setText("Last, First")
    r.checks["keep"].setChecked(False)
    r2 = v.add_row("pad", "code")
    r2.text.setText("0")
    r2.num.setValue(4)
    steps = v.collect_options().steps
    assert [s.op for s in steps] == ["split", "pad"] and steps[0].names == ["Last", "First"] and not steps[0].keep_original
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run and v.tabs.isTabVisible(2) and v.stat_table.visible_count() == 2
    assert not (tmp_path / "out").exists()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path, "Data")
    assert out.columns == ["Last", "First", "code"] and out["code"].to_list() == ["0007", "0042"]


def test_move_remove_and_merge_selection(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.add_row("merge")
    v.rows[1].merge_actions[0].setChecked(True)
    v.rows[1].merge_actions[1].setChecked(True)
    assert v.rows[1].to_step().columns == ["full", "code"]
    v._move_row(v.rows[1], -1)
    assert v.rows[0].op.currentData() == "merge" and v.rows[0].number.text() == "1."
    v._remove_row(v.rows[0])
    assert len(v.rows) == 1


def test_bad_settings_report_error_and_stay(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.rows[0].op.setCurrentIndex(v.rows[0].op.findData("replace"))     # empty "Find"
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None
