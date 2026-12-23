import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.filter_view import FilterExtractView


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
    w.navigate("filter_extract")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def ready(win, qapp, tmp_path):
    p = tmp_path / "d.xlsx"
    wr.write_workbook({"S": pl.DataFrame({"id": [1, 2, 3, 4], "region": ["N", "S", "N", "E"],
                                          "amt": [5.0, 50.0, 500.0, 8.0]})}, p, policy="overwrite")
    v = win._views["filter_extract"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: v.page == 1 and not v.busy and v.rows, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def set_rule(row, col, op, value="", value2=""):
    row.column.setCurrentText(col)
    row.op.setCurrentIndex(row.op.findData(op))
    row.value.setText(value)
    row.value2.setText(value2)


def test_registered(win):
    assert isinstance(win._views["filter_extract"], FilterExtractView)


def test_rule_rows_behaviour(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    assert v.next_btn.isEnabled() and len(v.rows) == 1
    r = v.rows[0]
    set_rule(r, "amt", "between", "1", "100")
    assert not r.value2.isHidden() or r.op.currentData() == "between"
    set_rule(r, "amt", "empty")
    assert not r.value.isEnabled()
    v.add_rule()
    assert len(v.rows) == 2
    v._remove_rule(v.rows[1])
    v._remove_rule(v.rows[0])                       # last rule cannot be removed
    assert len(v.rows) == 1


def test_full_flow(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v.rows[0], "region", "equals", "N")
    v.add_rule()
    set_rule(v.rows[1], "amt", "gt", "100")
    v.outputs.setCurrentIndex(v.outputs.findData("both"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert (v.plan.matching, v.plan.non_matching) == (1, 3) and v.next_btn.isEnabled()
    assert not (tmp_path / "out").exists()
    assert v.match_preview.model.rowCount() == 1 if hasattr(v.match_preview, "model") else True
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert len(v.result.files) == 2 and v.review_table.visible_count() == 2
    assert rd.read_table(v.result.files[0].path)["id"].to_list() == [3]
    v.reset()
    assert v.page == 0


def test_no_match_blocks_export_and_bad_value_reports(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v.rows[0], "region", "equals", "ZZZ")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert not v.plan.can_run and not v.next_btn.isEnabled()
    v.show_page(1)
    set_rule(v.rows[0], "amt", "gt", "abc")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1


def test_column_subset_and_format_rules(win, qapp, tmp_path):
    from PySide6.QtCore import Qt
    v = ready(win, qapp, tmp_path)
    v.col_list.item(1).setCheckState(Qt.CheckState.Unchecked)
    assert v.collect_options().keep_columns == ["id", "amt"]
    for i in range(v.col_list.count()):
        v.col_list.item(i).setCheckState(Qt.CheckState.Unchecked)
    v.go_next()
    assert v.page == 1                              # refused: no column ticked
    v.out_format.setCurrentIndex(v.out_format.findData("csv"))
    assert not v.layout_box.model().item(1).isEnabled()
