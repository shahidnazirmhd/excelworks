import time

import polars as pl
import pytest
from PySide6.QtWidgets import QApplication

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
    w.navigate("split_excel")
    yield w
    w.jobs.wait_for_done(3000)
    w.close()


def make_src(tmp_path, n=50):
    df = pl.DataFrame({"id": list(range(n)), "region": ["N", "S"] * (n // 2)})
    p = tmp_path / "src.xlsx"
    wr.write_workbook({"Data": df}, p, policy="overwrite")
    return p


def test_registered_not_placeholder(win):
    from ui.views.split_view import SplitExcelView
    assert isinstance(win._views["split_excel"], SplitExcelView)


def test_full_wizard_flow(win, qapp, tmp_path):
    v = win._views["split_excel"]
    src = make_src(tmp_path)
    v._files_chosen([str(src)])
    assert wait_for(lambda: v.page == 1 and not v.busy and v.col_list.count() == 2, qapp)
    assert v.out_dir.text() == str(tmp_path)
    v.out_dir.setText(str(tmp_path / "out"))
    v.rows_spin.setValue(20)
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.file_count == 3 and v.plan_table.visible_count() == 3
    shown = [v.plan_table.proxy.index(r, 1).data() for r in range(3)]
    assert shown == ["src_part001.xlsx", "src_part002.xlsx", "src_part003.xlsx"]
    assert not (tmp_path / "out").exists()                      # preview writes nothing
    assert v.data_preview.engine is not None and v.data_preview.engine.total_rows == 50
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    assert len(v.result.files) == 3 and v.review_table.visible_count() == 3
    assert len(list((tmp_path / "out" / "src_split").iterdir())) == 3
    jobs = win.ctx.history.recent_jobs(5) if hasattr(win.ctx.history, "recent_jobs") else None
    if jobs is not None:
        assert any(j.operation == "split_excel" for j in jobs)
    v.reset()
    assert v.page == 0 and v.source is None


def test_values_mode_and_conflict_blocks_split(win, qapp, tmp_path):
    v = win._views["split_excel"]
    src = make_src(tmp_path)
    v._files_chosen([str(src)])
    assert wait_for(lambda: v.page == 1 and v.col_list.count() == 2 and not v.busy, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    v.mode.setCurrentIndex(v.mode.findData("values"))
    v.col_list.item(1).setCheckState(v.col_list.item(1).checkState().Checked)
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert [r["file"] for r in v.plan.to_rows()] == ["src_N.xlsx", "src_S.xlsx"]
    v.go_next()
    assert wait_for(lambda: v.page == 4, qapp)
    # same settings with "stop if exists": the plan has conflicts, so Split now stays disabled
    v.reset()
    v._files_chosen([str(src)])
    assert wait_for(lambda: v.page == 1 and v.col_list.count() == 2 and not v.busy, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    v.mode.setCurrentIndex(v.mode.findData("values"))
    v.col_list.item(1).setCheckState(v.col_list.item(1).checkState().Checked)
    v.overwrite.setCurrentIndex(v.overwrite.findData("error"))
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.conflicts and not v.next_btn.isEnabled()
    v.go_next()
    assert v.page == 2


def test_invalid_options_report_error_and_stay(win, qapp, tmp_path):
    v = win._views["split_excel"]
    v._files_chosen([str(make_src(tmp_path))])
    assert wait_for(lambda: v.page == 1 and not v.busy, qapp)
    v.out_dir.setText(str(tmp_path / "out"))
    v.naming.setText("{bogus}")
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1 and not (tmp_path / "out").exists()


def test_csv_source_disables_sheets_mode(win, qapp, tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("a,b\n1,2\n3,4\n")
    v = win._views["split_excel"]
    v._files_chosen([str(f)])
    assert wait_for(lambda: v.page == 1 and not v.busy, qapp)
    assert not v.mode.model().item(v.mode.findData("sheets")).isEnabled()


def test_max_files_option_lifts_the_500_limit(win, qapp, tmp_path):
    v = win._views["split_excel"]
    df = pl.DataFrame({"id": list(range(600)), "k": [f"k{i}" for i in range(600)]})
    src = tmp_path / "many.xlsx"
    wr.write_workbook({"Data": df}, src, policy="overwrite")
    v._files_chosen([str(src)])
    assert wait_for(lambda: v.page == 1 and v.col_list.count() == 2 and not v.busy, qapp)
    assert v.max_files.value() == 500 and v.max_files.maximum() >= 10_000
    v.out_dir.setText(str(tmp_path / "out"))
    v.mode.setCurrentIndex(v.mode.findData("values"))
    v.col_list.item(1).setCheckState(v.col_list.item(1).checkState().Checked)
    v.go_next()
    assert wait_for(lambda: not v.busy, qapp)
    assert v.page == 1                                    # refused: 600 > 500
    v.max_files.setValue(1000)
    v.go_next()
    assert wait_for(lambda: v.page == 2 and not v.busy, qapp)
    assert v.plan.file_count == 600


def test_light_theme_lists_and_tables_are_not_dark(win, qapp, tmp_path):
    from PySide6.QtGui import QColor, QPalette
    from ui.theme import apply_theme
    # simulate a Windows dark system palette leaking in, then apply the light theme
    dark = QPalette()
    for role in (QPalette.ColorRole.Base, QPalette.ColorRole.Window, QPalette.ColorRole.Button):
        dark.setColor(role, QColor("#202020"))
    qapp.setPalette(dark)
    apply_theme(qapp, "light")
    v = win._views["split_excel"]
    v.col_list.addItem("Asset Code")
    v.show_page(1)
    win.resize(1000, 800)
    win.show()
    qapp.processEvents()
    img = v.col_list.viewport().grab().toImage()
    assert QColor(img.pixel(img.width() - 5, img.height() - 5)).lightness() > 200
    assert v.col_list.palette().color(QPalette.ColorRole.Base).lightness() > 200
    hdr = v.data_preview.table.horizontalHeader() if hasattr(v.data_preview, "table") else None
    if hdr is not None:
        assert hdr.palette().color(QPalette.ColorRole.Window).lightness() > 200
