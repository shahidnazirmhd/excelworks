import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow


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
    yield w
    w.jobs.wait_for_done(3000)
    w.close()
    w.deleteLater()                                   # live windows slow every later style sheet change
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


SALES = pl.DataFrame({"region": ["N", "n", "S", "S"], "month": ["Jan", "Feb", "Jan", "Jan"], "amt": [10, 20, 30, 40]})


def load(win, qapp, tmp_path, view_id, df=SALES, name="t.xlsx"):
    p = tmp_path / name
    wr.write_workbook({"Data": df}, p, policy="overwrite")
    win.navigate(view_id)
    v = win._views[view_id]
    v._files_chosen([str(p)])
    assert wait_for(lambda: not v.busy and v.columns, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def run_to_end(v, qapp):
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.can_run and not v.plan.blocked
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    return rd.read_table(v.result.path, "Data")


def test_all_three_registered_with_help(win):
    from app.help_content import HELP
    for vid in ("group_aggregate", "pivot_unpivot", "lookup_join"):
        win.navigate(vid)
        assert vid in HELP and vid in win._views


def test_group_view_flow(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "group_aggregate")
    v.group_list.set_checked(["region"])
    r = v.rows[0]
    r.column.setCurrentText("amt")
    r.func.setCurrentIndex(r.func.findData("sum"))
    v.add_row("amt", "average").name.setText("Avg")
    opts = v.collect_options()
    assert opts.group_by == ["region"] and [a.func for a in opts.aggs] == ["sum", "average"] and opts.aggs[1].name == "Avg"
    out = run_to_end(v, qapp)
    assert out.columns == ["region", "Rows", "Sum of amt", "Avg"] and out["Sum of amt"].to_list() == [30, 70]
    v._remove_row(v.rows[1])
    assert len(v.rows) == 1


def test_group_view_needs_a_calculation(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "group_aggregate")
    v.count_rows.setChecked(False)
    v._remove_row(v.rows[0])
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None


def test_pivot_view_pivot_and_unpivot(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "pivot_unpivot")
    assert not v.pivot_panel.isHidden() and v.unpivot_panel.isHidden()
    v.index_list.set_checked(["region"])
    v.pivot_col.setCurrentText("month")
    v.value_col.setCurrentText("amt")
    v.totals.setChecked(True)
    out = run_to_end(v, qapp)
    assert out.columns == ["region", "Feb", "Jan", "Total"] and out["Total"].to_list()[-1] == 100
    v.mode.setCurrentIndex(v.mode.findData("unpivot"))
    assert v.pivot_panel.isHidden() and not v.unpivot_panel.isHidden()
    v.id_list.set_checked(["region"])
    v.val_list.set_checked(["month", "amt"])
    o = v.make_options()
    assert o.mode == "unpivot" and o.id_columns == ["region"] and o.value_columns == ["month", "amt"]


def test_pivot_view_bad_choice_stays(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "pivot_unpivot")
    v.go_next()                                           # no index column ticked
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and v.plan is None


def test_lookup_view_flow(win, qapp, tmp_path):
    main = pl.DataFrame({"id": ["1", "2", "3"], "qty": [5, 6, 7]})
    look = pl.DataFrame({"code": ["1", "2"], "city": ["Paris", "Rome"]})
    lp = tmp_path / "lookup.xlsx"
    wr.write_workbook({"Data": look}, lp, policy="overwrite")
    v = load(win, qapp, tmp_path, "lookup_join", df=main, name="main.xlsx")
    with pytest.raises(ValueError):
        v.make_options()                                  # no lookup file yet
    v.set_lookup(str(lp))
    assert wait_for(lambda: v.lookup_columns == ["code", "city"], qapp)
    assert v.lookup_sheet.currentText() == "Data" and v.bring.count() == 2
    key = v.key_rows[0]
    key.main.setCurrentText("id")
    key.lookup.setCurrentText("code")
    v.bring.set_checked(["city"])
    v.status.setChecked(True)
    o = v.collect_options()
    assert o.keys[0].main == "id" and o.bring == ["city"] and o.status_column
    out = run_to_end(v, qapp)
    assert out["city"].to_list() == [ "Paris", "Rome", None] and out["Lookup status"][-1] == "Not found"
    assert v.plan.detail.height == 1
    assert rd.read_table(lp, "Data").columns == ["code", "city"]


def test_lookup_view_key_rows_add_remove(win, qapp, tmp_path):
    v = load(win, qapp, tmp_path, "lookup_join")
    v.add_key()
    assert len(v.key_rows) == 2
    v._remove_key(v.key_rows[1])
    v._remove_key(v.key_rows[0])                          # the last pair cannot be removed
    assert len(v.key_rows) == 1
