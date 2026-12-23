import time

import polars as pl
import pytest
from PySide6.QtCore import Qt

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.replace_view import ReplaceView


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
    w.navigate("find_replace")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def ready(win, qapp, tmp_path, sheets=None):
    p = tmp_path / "r.xlsx"
    sheets = sheets or {"S": pl.DataFrame({"id": [1, 2, 3], "name": ["foo bar", "FOO", "baz"]}),
                        "T": pl.DataFrame({"name": ["foo"]})}
    wr.write_workbook(sheets, p, policy="overwrite")
    v = win._views["find_replace"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: v.page == 1 and not v.busy and v.col_list.count() > 0, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def set_rule(v, find, repl="", **flags):
    row = v.rows[0]
    row.find.setText(find)
    row.replace.setText(repl)
    row.pattern.setChecked(flags.get("pattern", False))
    row.whole.setChecked(flags.get("whole", False))
    row.case.setChecked(flags.get("case", False))


def test_registered(win):
    assert isinstance(win._views["find_replace"], ReplaceView)


def test_rules_and_options(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    assert len(v.rows) == 1 and v._checked_sheets() == ["S"]
    v.add_rule()
    assert len(v.rows) == 2
    v._remove_rule(v.rows[1])
    v._remove_rule(v.rows[0])  # last rule is kept
    assert len(v.rows) == 1
    set_rule(v, "foo", "X", whole=True, case=True)
    o = v.collect_options()
    assert o.columns is None and o.sheets == ["S"]
    r = o.rules[0]
    assert (r.find, r.replace, r.whole_cell, r.case_sensitive, r.pattern) == ("foo", "X", True, True, False)
    v.all_columns.setChecked(False)
    with pytest.raises(ValueError):
        v.collect_options()
    v.col_list.item(v.columns.index("name")).setCheckState(Qt.CheckState.Checked)
    assert v.collect_options().columns == ["name"]


def test_full_flow(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v, "foo", "qux")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.cells_changed == 2 and v.next_btn.isEnabled()
    assert not (tmp_path / "out").exists()
    assert v.rule_table.visible_count() == 1 and v.col_table.visible_count() == 1
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    df = rd.read_table(v.result.path)
    assert df["name"].to_list() == ["qux bar", "qux", "baz"]
    v.reset()
    assert v.page == 0 and v.col_list.count() == 0


def test_nothing_to_replace_blocks_export(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v, "zzz", "y")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert not v.plan.can_run and not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 2


def test_invalid_regex_stays_on_configure(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v, "(", "y", pattern=True)
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1


def test_conflict_blocks_export(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "r_replaced.xlsx").write_bytes(b"x")
    set_rule(v, "foo", "q")
    v.overwrite.setCurrentIndex(v.overwrite.findData("error"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.conflict and not v.next_btn.isEnabled()


def test_sheet_selection(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    v.sheet_list.item(1).setCheckState(Qt.CheckState.Checked)
    assert wait_for(lambda: not v.busy, qapp)
    set_rule(v, "foo", "q")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.cells_changed == 3 and v.col_table.visible_count() == 2


def test_blank_rules_are_ignored(win, qapp, tmp_path):
    v = ready(win, qapp, tmp_path)
    set_rule(v, "foo", "q")
    v.add_rule()
    assert len(v.collect_options().rules) == 1
    set_rule(v, "")
    with pytest.raises(ValueError):
        v.collect_options()
