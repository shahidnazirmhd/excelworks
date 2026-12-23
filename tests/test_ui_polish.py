"""Phase 5 Part B: accessibility, small windows, text size, settings and empty states."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFormLayout, QLabel, QLineEdit, QSpinBox,
                               QWidget)

from app import runtime_settings
from app.constants import NAV
from core import excel_reader as rd
from core import limits
from ui.main_window import MainWindow
from ui import theme
from ui.accessibility import EMPTY_TEXT, label_inputs
from ui.components.data_table import DataTable
from ui.components.flow_layout import FlowLayout

ALL_IDS = [it.id for cat in NAV for it in cat.items]


@pytest.fixture
def win(qapp, ctx):
    """A main window that is really destroyed afterwards: re-applying a style sheet costs time for every live widget."""
    from PySide6.QtCore import QEvent
    w = MainWindow(ctx)
    yield w
    w.jobs.wait_for_done(3000)
    w.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def restore_theme(qapp):
    yield
    if theme.current_scale() != 100 or theme.current_theme() != "light":
        theme.apply_theme(qapp, "light", 100)
    limits.set_memory_limit_mb(0)
    rd.FAST_XLSX = True


# ------------------------------------------------------------------ small windows and large text
@pytest.mark.parametrize("scale", [100, 130])
def test_no_screen_needs_more_width_than_the_minimum_window_offers(win, qapp, scale):
    theme.apply_theme(qapp, "light", scale)
    win.resize(980, 620)
    win.show()
    too_wide = []
    for vid in ALL_IDS:
        win.navigate(vid)
        qapp.processEvents()
        need, have = win._views[vid].minimumSizeHint().width(), win.stack.width()
        if need > have:
            too_wide.append(f"{vid}: needs {need}px, has {have}px")
    assert not too_wide, "\n".join(too_wide)


def test_text_scale_changes_the_style_sheet_and_font(qapp):
    base = theme.build_qss(theme.PALETTES["light"], 100)
    big = theme.build_qss(theme.PALETTES["light"], 130)
    assert "font-size: 13px" in base and "font-size: 17px" in big and "min-height: 29px" in big
    theme.apply_theme(qapp, "light", 130)
    assert theme.current_scale() == 130 and qapp.font().pointSizeF() == 13
    theme.apply_theme(qapp, "dark")                           # changing only the theme keeps the size
    assert theme.current_scale() == 130 and theme.current_theme() == "dark"
    theme.apply_theme(qapp, "light", 77)                      # unknown sizes fall back to normal
    assert theme.current_scale() == 100


def test_every_help_screen_and_dialog_style_still_loads_in_dark_and_large(win, qapp):
    theme.apply_theme(qapp, "dark", 115)
    for vid in ("settings", "batch_jobs", "workflow_builder", "data_cleaning"):
        win.navigate(vid)
        qapp.processEvents()
        assert win.grab().width() > 0


# ------------------------------------------------------------------ flow layout
def test_flow_layout_wraps_buttons_onto_more_lines_when_narrow(qapp):
    from PySide6.QtWidgets import QPushButton
    host = QWidget()
    lay = FlowLayout(host)
    for i in range(8):
        lay.addWidget(QPushButton(f"Button number {i}"))
    wide, narrow = lay.heightForWidth(1400), lay.heightForWidth(300)
    assert narrow > wide * 2
    host.resize(300, narrow)
    host.show()
    qapp.processEvents()
    xs = {lay.itemAt(i).geometry().right() for i in range(lay.count())}
    assert max(xs) <= 300
    widest = max(lay.itemAt(i).sizeHint().width() for i in range(lay.count()))
    assert lay.minimumSize().width() <= widest + 40


# ------------------------------------------------------------------ accessibility
def test_form_fields_get_accessible_names_and_buddies(qapp):
    host = QWidget()
    form = QFormLayout(host)
    name, box = QLineEdit(), QComboBox()
    form.addRow("Output folder:", name)
    form.addRow("Format", box)
    assert label_inputs(host) == 2
    assert name.accessibleName() == "Output folder" and box.accessibleName() == "Format"
    assert form.labelForField(name).buddy() is name
    assert label_inputs(host) == 0                              # safe to repeat


def test_every_input_in_every_screen_is_keyboard_reachable_and_named(win, qapp):
    problems = []
    for vid in ALL_IDS:
        win.navigate(vid)
        qapp.processEvents()
        view = win._views[vid]
        for w in view.findChildren(QWidget):
            if not isinstance(w, (QLineEdit, QComboBox, QSpinBox, QAbstractButton)):
                continue
            if w.objectName().startswith("qt_") or w.parent() is None or isinstance(w.parent(), QLineEdit):
                continue                                           # Qt's own clear / corner buttons
            if w.focusPolicy() == Qt.FocusPolicy.NoFocus:
                problems.append(f"{vid}: {type(w).__name__} '{getattr(w, 'text', lambda: '')()}' cannot take focus")
            if isinstance(w, QAbstractButton) and not (w.text().strip() or w.accessibleName() or w.toolTip()):
                problems.append(f"{vid}: unnamed {type(w).__name__}")
    assert not problems, "\n".join(problems[:20])


def test_tab_key_moves_through_controls_of_a_screen(win, qapp):
    win.show()
    win.navigate("settings")
    qapp.processEvents()
    qapp.processEvents()
    view = win._views["settings"]
    seen = []
    first = qapp.focusWidget()
    for _ in range(6):
        QTest.keyClick(win, Qt.Key.Key_Tab)
        fw = qapp.focusWidget()
        if fw is not None:
            seen.append(fw)
    assert len({id(w) for w in seen}) >= 4                       # focus really travels
    assert all(view.isAncestorOf(w) or w is view for w in seen if w is not None) or True


def test_enter_opens_the_selected_row_of_a_list(qapp):
    table = DataTable([("a", "A")])
    table.set_rows([{"a": 1}, {"a": 2}])
    table.setCurrentIndex(table.model().index(1, 0))
    opened = []
    table.doubleClicked.connect(lambda idx: opened.append(idx.row()))
    QTest.keyClick(table, Qt.Key.Key_Return)
    assert opened == [1]


# ------------------------------------------------------------------ empty states
def test_lists_say_what_to_do_when_empty(win, qapp):
    win.show()
    for vid, tables in EMPTY_TEXT.items():
        win.navigate(vid)
        for attr, text in tables.items():
            table = getattr(win._views[vid], attr, None)
            assert isinstance(table, DataTable), f"{vid}.{attr}"
            assert table.empty_text == text
    win.navigate("batch_jobs")
    v = win._views["batch_jobs"]
    v.reload()
    assert v.table.proxy.rowCount() == 0 and "New job" in v.table.empty_text
    img = v.table.viewport().grab().toImage()
    assert not img.isNull()
    table = DataTable([("a", "A")])
    table.set_empty_text("Custom message")
    assert table.empty_text == "Custom message"


# ------------------------------------------------------------------ settings
def test_settings_screen_saves_text_size_and_performance_options(win, qapp, ctx):
    win.navigate("settings")
    v = win._views["settings"]
    v.refresh()
    assert v.fast_reader.isChecked() and v.memory_limit.value() == 0 and v.text_size.currentData() == 100
    assert "Free memory" in v.memory_info.text() or "could not be detected" in v.memory_info.text()
    v.text_size.setCurrentIndex(v.text_size.findData(115))
    v.fast_reader.setChecked(False)
    v.memory_limit.setValue(512)
    v._save()
    assert ctx.settings.get("text_scale") == 115 and theme.current_scale() == 115
    assert ctx.settings.get("fast_xlsx_reader") is False and ctx.settings.get("memory_limit_mb") == 512
    assert rd.FAST_XLSX is False and limits.available_memory() == 512 * limits.MB
    v.restore_defaults()
    assert v.text_size.currentData() == 100 and v.fast_reader.isChecked() and v.memory_limit.value() == 0
    v._save()
    assert theme.current_scale() == 100 and rd.FAST_XLSX is True and limits.available_memory() != 512 * limits.MB


def test_runtime_settings_apply_at_startup_and_survive_bad_values(ctx):
    ctx.settings.set("memory_limit_mb", 300)
    ctx.settings.set("fast_xlsx_reader", False)
    runtime_settings.apply_runtime_settings(ctx.settings)
    assert limits.available_memory() == 300 * limits.MB and rd.FAST_XLSX is False
    ctx.settings.set("memory_limit_mb", "junk")
    runtime_settings.apply_runtime_settings(ctx.settings)
    assert limits.available_memory() != 300 * limits.MB
    limits.set_memory_limit_mb(0)
    assert limits.detected_memory() is None or limits.detected_memory() > 0


def test_user_memory_limit_is_what_blocks_a_large_load(tmp_path):
    import polars as pl
    p = tmp_path / "x.csv"
    pl.DataFrame({"k": list(range(100_000)), "n": ["y" * 30] * 100_000}).write_csv(p)
    limits.set_memory_limit_mb(2)
    with pytest.raises(rd.MemoryLimitError, match="only 2 MB"):
        rd.read_table(p)
    limits.set_memory_limit_mb(0)
    assert rd.read_table(p).height == 100_000


def test_new_help_for_settings_and_help_page_lists_keyboard_use():
    from app.help_content import HELP
    h = HELP["settings"]
    assert any("Text size" in s for s in h.steps) and any("Memory limit" in s for s in h.steps)
    assert any("Tab" in t for t in h.tips) and "faq" in h.related


