import time

import polars as pl
import pytest

from core import excel_reader as rd
from core import excel_writer as wr
from ui.main_window import MainWindow
from ui.views.reconcile_view import ReconcileView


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
    w.navigate("reconciliation")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


A = pl.DataFrame({"ref": ["A1", "A2", "A3"], "amount": [100.0, 200.0, 300.0]})
B = pl.DataFrame({"ref": ["A1", "A2", "A4"], "Amt": [100.0, 210.0, 5.0]})


def loaded(win, qapp, tmp_path, a=A, b=B):
    pa, pb = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    wr.write_workbook({"S": a}, pa, policy="overwrite")
    wr.write_workbook({"S": b}, pb, policy="overwrite")
    v = win._views["reconciliation"]
    v._choose("a", [str(pa)])
    assert wait_for(lambda: v.src_a and not v.busy, qapp)
    assert not v.next_btn.isEnabled()
    v._choose("b", [str(pb)])
    assert wait_for(lambda: v.src_b and not v.busy and v.columns_ready, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    return v


def test_registered(win):
    assert isinstance(win._views["reconciliation"], ReconcileView)


def test_full_flow(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    assert v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 1
    assert v.keys.values() == (["ref"], ["ref"]) and v.amounts.values()[0] == ["amount"]
    v.amounts.rows[0].b.setCurrentText("Amt")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    c = v.plan.counts
    assert (c["matched"], c["differences"], c["only_a"], c["only_b"]) == (1, 1, 1, 1)
    assert not (tmp_path / "out").exists() and v.stat_table.visible_count() == 5
    assert v.tabs.tabText(1) == "Differences (1)" and v.next_btn.isEnabled()
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert rd.read_table(v.result.path, "Differences")["Differs In"].to_list() == ["amount / Amt"]
    v.reset()
    assert v.page == 0 and v.src_a is None and not v.keys.rows


def test_pairs_and_options(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    v.go_next()
    v.keys.add()
    assert len(v.keys.rows) == 2
    v.keys._remove(v.keys.rows[1])
    v.keys._remove(v.keys.rows[0])                       # last one stays
    assert len(v.keys.rows) == 1
    v.tol.setValue(20)
    v.dups.setCurrentIndex(v.dups.findData("error"))
    o = v.collect_options()
    assert o.tolerance == 20 and o.duplicate_keys == "error" and o.sheet_a == "S"
    v.amounts.rows[0].b.setCurrentText("Amt")
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.counts["differences"] == 0 and v.plan.counts["matched"] == 2


def test_errors_stay_on_configure(win, qapp, tmp_path):
    b = pl.DataFrame({"ref": ["A1", "A1"], "Amt": [1.0, 2.0]})
    v = loaded(win, qapp, tmp_path, b=b)
    v.go_next()
    v.amounts.rows[0].b.setCurrentText("Amt")
    v.dups.setCurrentIndex(v.dups.findData("error"))
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp) and v.page == 1


def test_conflict_blocks_report(win, qapp, tmp_path):
    v = loaded(win, qapp, tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "reconciliation_a_vs_b.xlsx").write_bytes(b"x")
    v.go_next()
    v.amounts.rows[0].b.setCurrentText("Amt")
    v.overwrite.setCurrentIndex(v.overwrite.findData("error"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.conflict and not v.next_btn.isEnabled()
