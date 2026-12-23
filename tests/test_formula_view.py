import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.formula_view import FormulaView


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
    w.navigate("formula_ops")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


DF = pl.DataFrame({"price": [10.0, 20.0, 30.0], "qty": [1, 2, 3], "score": [40, 60, 80]})


def load(win, qapp, tmp_path):
    p = tmp_path / "t.xlsx"
    wr.write_workbook({"Data": DF}, p, policy="overwrite")
    v = win._views["formula_ops"]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered_and_help(win):
    from app.help_content import HELP
    assert isinstance(win._views["formula_ops"], FormulaView) and "formula_ops" in HELP


def test_row_widgets_follow_operation(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    r = v.rows[0]
    assert not r.formula.isHidden() and r.rules_holder.isHidden()
    r.op.setCurrentIndex(r.op.findData("condition"))
    assert r.formula.isHidden() and not r.rules_holder.isHidden() and len(r.rules) == 1
    r.op.setCurrentIndex(r.op.findData("percent"))
    assert not r.mode.isHidden() and r.column2.isHidden()
    r.mode.setCurrentIndex(r.mode.findData("of_column"))
    assert not r.column2.isHidden()
    r.round_pct.setChecked(False)
    assert r.to_step().digits == -1
    r.op.setCurrentIndex(r.op.findData("running"))
    assert not r.group.isHidden() and r.to_step().mode == "sum"


def test_full_flow(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    r = v.rows[0]
    r.target.setText("total")
    r.formula.setText("[price] * [qty]")
    r2 = v.add_row("condition")
    r2.target.setText("grade")
    rule = r2.rules[0]
    rule.column.setCurrentText("score")
    rule.operator.setCurrentIndex(rule.operator.findData(">="))
    rule.value.setText("50")
    rule.result.setText("Pass")
    r2.else_value.setText("Fail")
    r3 = v.add_row("running", "total")
    steps = v.collect_options().steps
    assert [s.op for s in steps] == ["expression", "condition", "running"] and steps[1].rules[0].value == "50"
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run and v.stat_table.visible_count() == 3 and not (tmp_path / "out").exists()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    out = rd.read_table(v.result.path, "Data")
    assert out["total"].to_list() == [10, 40, 90] and out["grade"].to_list() == ["Fail", "Pass", "Pass"]
    assert out["total running sum"].to_list() == [10, 50, 140]


def test_bad_formula_reports_and_stays(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.rows[0].target.setText("x")
    v.rows[0].formula.setText("[price] +")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None


def test_move_remove(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path)
    v.add_row("round", "price")
    v._move_row(v.rows[1], -1)
    assert v.rows[0].op.currentData() == "round" and v.rows[0].number.text() == "1."
    v._remove_row(v.rows[0])
    assert len(v.rows) == 1
