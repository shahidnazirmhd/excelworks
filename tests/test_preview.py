import datetime as dt
import time
from decimal import Decimal

import polars as pl
import pytest
from PySide6.QtCore import QCoreApplication, QItemSelectionModel, Qt
from PySide6.QtTest import QAbstractItemModelTester, QTest

from core import excel_writer as wr
from core.job import JobContext
from core.preview_engine import (DEFAULT_MAX_ROWS, InvalidRule, PreviewEngine, column_filter_expr, format_value,
                                 kind_of, load_preview)
from ui.components.preview_table import MAX_CACHED_BLOCKS, PreviewTable, PreviewTableModel
from workers.base_worker import JobResult
from workers.processing_worker import JobManager


@pytest.fixture
def df():
    return pl.DataFrame({
        "id": [1, 2, 3, 4, 5],
        "name": ["Bob", "alice", "Carl", None, "bob"],
        "amt": [10.5, None, 3.0, 7.25, 100.0],
        "day": [dt.date(2024, 1, 5), dt.date(2024, 2, 1), None, dt.date(2023, 12, 31), dt.date(2024, 1, 20)],
        "ok": [True, False, None, True, True],
    })


@pytest.fixture
def engine(df):
    return PreviewEngine(df)


def ids(e, n=100):
    return e.row_ids(0, n)


# ----------------------------------------------------------------------------- formatting / metadata
def test_column_info_kinds_and_badges(engine):
    kinds = {c.name: c.kind for c in engine.columns}
    assert kinds == {"id": "int", "name": "text", "amt": "float", "day": "date", "ok": "bool"}
    assert engine.columns[0].badge == "123" and engine.columns[1].label == "text"
    assert engine.columns[2].numeric and not engine.columns[1].numeric
    assert kind_of(pl.Datetime("us")) == "datetime" and kind_of(pl.Time) == "time"
    assert kind_of(pl.Duration("us")) == "duration" and kind_of(pl.List(pl.Int64)) == "other"
    assert kind_of(pl.Decimal(10, 2)) == "float" and kind_of(pl.UInt8) == "int"


def test_format_value():
    assert format_value(None) == "" and format_value(True) == "TRUE" and format_value(False) == "FALSE"
    assert format_value(0.1 + 0.2) == "0.3" and format_value(1e20) == "1e+20" and format_value(5) == "5"
    assert format_value(float("nan")) == "NaN" and format_value(float("inf")) == "inf"
    assert format_value(float("-inf")) == "-inf"
    assert format_value(Decimal("1.50")) == "1.50"
    assert format_value(dt.datetime(2024, 1, 5, 3, 4, 5)) == "2024-01-05 03:04:05"
    assert format_value(dt.date(2024, 1, 5)) == "2024-01-05" and format_value(dt.time(1, 2, 3)) == "01:02:03"
    assert format_value("a\nb\r\nc") == "a↵b↵c"
    long = format_value("x" * 1000)
    assert len(long) == 300 and long.endswith("…")


# ----------------------------------------------------------------------------- paging
def test_pages_without_filter_are_identity(engine):
    assert engine.row_count == 5 and engine.total_rows == 5 and not engine.is_filtered
    p = engine.page(1, 2)
    assert p.row_ids == [1, 2] and len(p) == 2 and p.offset == 1
    assert p.text[0] == ["2", "alice", "", "2024-02-01", "FALSE"]
    assert p.values[1][1] == "Carl"
    assert engine.page(4, 50).row_ids == [4]               # clipped to the end
    assert engine.page(5, 10).row_ids == [] and engine.page(99, 1).values == []
    assert engine.page(-3, 2).row_ids == [0, 1]            # negative offsets are clamped


def test_empty_frame_engine():
    e = PreviewEngine(pl.DataFrame({"a": [], "b": []}, schema={"a": pl.Int64, "b": pl.String}))
    assert e.row_count == 0 and e.page(0, 10).values == [] and e.column_count == 2
    e.set_search("x")
    assert e.row_count == 0


# ----------------------------------------------------------------------------- search
def test_search_is_case_insensitive_and_literal(engine):
    engine.set_search("BOB")
    assert ids(engine) == [0, 4] and engine.is_filtered
    engine.set_search(".")                                  # literal dot, NOT a regex wildcard
    assert ids(engine) == [0, 2, 3, 4]
    engine.set_search("(")
    assert engine.row_count == 0                            # regex metacharacters must not blow up
    engine.set_search("2024-01")                            # dates match through their text form
    assert ids(engine) == [0, 4]
    engine.set_search("")
    assert engine.row_count == 5 and not engine.is_filtered


def test_search_scope_columns(engine):
    engine.set_search("10", columns=["amt"])
    assert ids(engine) == [0, 4]                            # 10.5 and 100.0
    engine.set_search("bob", columns=["id", "amt"])
    assert engine.row_count == 0
    engine.set_search("bob", columns=[])
    assert engine.row_count == 0
    engine.set_search("bob", columns=None)
    assert ids(engine) == [0, 4]


# ----------------------------------------------------------------------------- column filters
@pytest.mark.parametrize("column,text,expected", [
    ("name", "ob", [0, 4]),
    ("name", "=bob", [0, 4]),
    ("name", "!=bob", [1, 2, 3]),                 # empty counts as "not equal"
    ("name", "empty", [3]),
    ("name", "nonempty", [0, 1, 2, 4]),
    ("name", ">bob", [2]),                        # text compares lowercase lexicographically
    ("amt", ">5", [0, 3, 4]),
    ("amt", ">=7.25", [0, 3, 4]),
    ("amt", "<=7.25", [2, 3]),                    # empty values never satisfy a comparison
    ("amt", "<3", []),
    ("amt", "=3", [2]),
    ("amt", "!=3", [0, 1, 3, 4]),
    ("amt", "empty", [1]),
    ("day", ">=2024-01-20", [1, 4]),
    ("day", "<2024-01-01", [3]),
    ("day", "=2024-01-05", [0]),
    ("day", "2024-02", [1]),                      # plain text on a date = contains on its text form
    ("ok", "=yes", [0, 3, 4]),
    ("ok", "=false", [1]),
    ("id", ">=4", [3, 4]),
    ("id", "1,0", []),
])
def test_column_filters(engine, column, text, expected):
    engine.set_column_filter(column, text)
    assert ids(engine) == expected


def test_filters_combine_with_and_and_with_search(engine):
    engine.set_column_filter("amt", ">5")
    engine.set_column_filter("name", "ob")
    assert ids(engine) == [0, 4]
    engine.set_column_filter("ok", "=false")
    assert engine.row_count == 0
    engine.set_column_filter("ok", "")                       # blank removes just that filter
    assert ids(engine) == [0, 4] and set(engine.filters) == {"amt", "name"}
    engine.set_search("10")
    assert ids(engine) == [0, 4]
    engine.set_search("100")
    assert ids(engine) == [4]
    engine.clear_filters()
    assert engine.row_count == 5 and engine.filters == {} and engine.search_text == ""


def test_bad_filter_input_raises_and_keeps_state(engine):
    engine.set_column_filter("amt", ">5")
    for col, text in (("amt", "=abc"), ("day", "=notadate"), ("ok", "=maybe")):
        with pytest.raises(ValueError):
            engine.set_column_filter(col, text)
    with pytest.raises(ValueError, match="Unknown column"):
        engine.set_column_filter("nope", "x")
    assert engine.filters == {"amt": ">5"} and ids(engine) == [0, 3, 4]
    assert column_filter_expr(engine.columns[0], "   ") is None


def test_datetime_filter_accepts_date_or_datetime():
    e = PreviewEngine(pl.DataFrame({"t": [dt.datetime(2024, 1, 5, 10), dt.datetime(2024, 1, 6, 9)]}))
    e.set_column_filter("t", ">=2024-01-06")
    assert e.row_ids(0, 5) == [1]
    e.set_column_filter("t", "<2024-01-05 11:00:00")
    assert e.row_ids(0, 5) == [0]
    e.set_column_filter("t", "<2024-01-05 09:00:00")
    assert e.row_ids(0, 5) == []


# ----------------------------------------------------------------------------- sorting
def test_sort_text_is_case_insensitive_stable_nulls_last(engine):
    engine.set_sort([("name", False)])
    assert ids(engine) == [1, 0, 4, 2, 3]
    engine.set_sort([("name", True)])
    assert ids(engine) == [2, 0, 4, 1, 3]                    # empty still last, ties keep source order
    assert engine.sort_keys == [("name", True)]


def test_sort_numbers_dates_multi_key(engine):
    engine.set_sort([("amt", False)])
    assert ids(engine) == [2, 3, 0, 4, 1]
    engine.set_sort([("day", True)])
    assert ids(engine) == [1, 4, 0, 3, 2]
    engine.set_sort([("ok", False), ("amt", True)])
    assert ids(engine) == [1, 4, 0, 3, 2]
    engine.set_sort(None)
    assert ids(engine) == [0, 1, 2, 3, 4] and engine.sort_keys == []
    with pytest.raises(ValueError):
        engine.set_sort([("missing", False)])


def test_sort_with_filter_and_paging_stay_consistent(engine):
    engine.set_column_filter("amt", ">5")
    engine.set_sort([("amt", True)])
    assert ids(engine) == [4, 0, 3] and engine.row_count == 3 and engine.total_rows == 5
    p = engine.page(0, 2)
    assert p.row_ids == [4, 0] and [r[2] for r in p.values] == [100.0, 10.5]
    p2 = engine.page(2, 5)
    assert p2.row_ids == [3] and p2.values[0][1] is None
    assert engine.view_frame()["id"].to_list() == [5, 1, 4]


# ----------------------------------------------------------------------------- invalid rules
def test_invalid_rules_and_mapping_through_sort(engine):
    engine.set_invalid_rules([InvalidRule.empty("name"), InvalidRule.numeric_range("amt", minimum=5)])
    assert engine.invalid_row_count() == 2                  # row2 (amt 3.0 < 5) and row3 (name empty); a missing amt is not "out of range"
    flat = engine.page(0, 10).invalid
    assert flat == {(3, 1): "Value is required", (2, 2): "Value must be between 5 and inf"}
    engine.set_sort([("name", False)])                      # order [1, 0, 4, 2, 3]; row3 is now at position 4
    p = engine.page(3, 2)
    assert p.row_ids == [2, 3]
    assert p.invalid == {(0, 2): "Value must be between 5 and inf", (1, 1): "Value is required"}
    engine.set_invalid_rules([])
    assert engine.invalid_row_count() == 0 and engine.page(0, 5).invalid == {}


def test_other_rule_kinds():
    df = pl.DataFrame({"code": ["AB-1", "ab1", None, "ZZ-9"], "num": ["1", "x", " 3 ", None],
                       "qty": [1, -5, 10, None]})
    e = PreviewEngine(df)
    e.set_invalid_rules([
        InvalidRule.pattern("code", r"^[A-Z]{2}-\d$", "Bad code"),
        InvalidRule.not_numeric("num"),
        InvalidRule.numeric_range("qty", 0, 5, "Out of range"),
        InvalidRule.custom("code", pl.col("code").str.starts_with("Z").fill_null(False), "Starts with Z"),
    ])
    inv = e.page(0, 10).invalid
    assert inv[(1, 0)] == "Bad code" and (0, 0) not in inv and (2, 0) not in inv   # null is not "bad pattern"
    assert inv[(3, 0)] == "Starts with Z"
    assert inv[(1, 1)] == "Value is not a number" and (2, 1) not in inv and (3, 1) not in inv
    assert inv[(1, 2)] == "Out of range" and inv[(2, 2)] == "Out of range" and (3, 2) not in inv
    with pytest.raises(ValueError):
        e.set_invalid_rules([InvalidRule.empty("missing")])


# ----------------------------------------------------------------------------- misc engine API
def test_rows_for_ids_and_view_frame(engine, df):
    got = engine.rows_for_ids([4, 0, 99, -1, 4])
    assert got["id"].to_list() == [1, 5]                    # ascending source order, ignoring invalid ids
    assert engine.rows_for_ids([]).height == 0
    assert engine.view_frame().equals(df)
    engine.set_column_filter("name", "ob")
    assert engine.view_frame()["id"].to_list() == [1, 5]


def test_suggested_width_is_bounded(engine):
    for i in range(engine.column_count):
        assert 80 <= engine.suggested_width(i) <= 360
    wide = PreviewEngine(pl.DataFrame({"x" * 80: ["y" * 500]}))
    assert wide.suggested_width(0) == 360


def test_from_file_csv_truncation_and_xlsx(tmp_path):
    csv_path = tmp_path / "big.csv"
    csv_path.write_text("n,s\n" + "\n".join(f"{i},v{i}" for i in range(50)) + "\n", encoding="utf-8")
    e = PreviewEngine.from_file(csv_path, max_rows=20)
    assert e.truncated and e.total_rows == 20 and e.source_rows == 50 and e.title == "big.csv"
    full = PreviewEngine.from_file(csv_path)
    assert not full.truncated and full.total_rows == 50 and full.source_rows == 50
    exact = PreviewEngine.from_file(csv_path, max_rows=50)
    assert not exact.truncated and exact.total_rows == 50
    x = wr.write_table(pl.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}), tmp_path / "t.xlsx").path
    ex = PreviewEngine.from_file(x)
    assert ex.page(0, 3).text[2] == ["3", "z"]
    assert DEFAULT_MAX_ROWS == 1_000_000


def test_load_preview_job_function(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("a\n1\n2\n", encoding="utf-8")
    seen = []
    res = load_preview(JobContext(lambda pct, msg: seen.append(pct)), p)
    assert isinstance(res, JobResult) and res.records == 2 and res.data.total_rows == 2
    assert seen[-1] == 100 and "a.csv" in res.summary
    small = load_preview(JobContext(), p, max_rows=1)
    assert small.data.truncated and "first 1" in small.summary


def test_million_rows_stay_fast():
    n = 1_000_000
    big = PreviewEngine(pl.DataFrame({"i": range(n), "s": [f"Name{i % 977}" for i in range(n)]}))
    t0 = time.perf_counter()
    big.set_search("name12")
    big.set_sort([("s", True)])
    p = big.page(5000, 50)
    elapsed = time.perf_counter() - t0
    assert big.row_count == 11264 and len(p) == 50
    assert elapsed < 5, f"search+sort+page took {elapsed:.1f}s"


# ----------------------------------------------------------------------------- Qt model
def test_model_passes_qt_model_tester(qapp, engine):
    model = PreviewTableModel(engine, block_size=2)
    QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Fatal)
    for r in range(model.rowCount()):
        for c in range(model.columnCount()):
            model.data(model.index(r, c))
    model.sort(1, Qt.SortOrder.AscendingOrder)
    model.sort(-1)
    model.set_engine(None)
    assert model.rowCount() == 0 and model.columnCount() == 0
    assert model.data(model.index(0, 0)) is None


def test_model_roles_and_headers(qapp, engine):
    model = PreviewTableModel(engine)
    D = Qt.ItemDataRole
    assert model.data(model.index(0, 1), D.DisplayRole) == "Bob"
    assert model.data(model.index(1, 2), D.DisplayRole) == ""                 # empty cell
    assert model.data(model.index(0, 2), D.UserRole) == 10.5                  # raw value
    right = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    assert model.data(model.index(0, 2), D.TextAlignmentRole) == right
    assert model.data(model.index(0, 1), D.TextAlignmentRole) != right
    assert model.headerData(2, Qt.Orientation.Horizontal, D.DisplayRole) == "amt\n1.2 · decimal"
    assert "Type: decimal" in model.headerData(2, Qt.Orientation.Horizontal, D.ToolTipRole)
    assert model.headerData(0, Qt.Orientation.Vertical, D.DisplayRole) == "1"
    assert model.headerData(99, Qt.Orientation.Horizontal, D.DisplayRole) is None
    assert model.data(model.index(0, 0), D.EditRole) is None
    assert not (model.flags(model.index(0, 0)) & Qt.ItemFlag.ItemIsEditable)


def test_model_fetches_blocks_lazily_with_lru(qapp):
    big = PreviewEngine(pl.DataFrame({"a": range(10_000)}))
    model = PreviewTableModel(big, block_size=50)
    assert model.rowCount() == 10_000 and model.fetch_count == 0              # nothing fetched until painted
    assert model.data(model.index(0, 0)) == "0" and model.fetch_count == 1
    assert model.data(model.index(49, 0)) == "49" and model.fetch_count == 1  # same block, cached
    assert model.data(model.index(9_999, 0)) == "9999" and model.fetch_count == 2
    for block in range(1, MAX_CACHED_BLOCKS + 3):                              # overflow the cache
        model.data(model.index(block * 50, 0))
    before = model.fetch_count
    model.data(model.index(0, 0))                                              # evicted -> fetched again
    assert model.fetch_count == before + 1
    assert model.headerData(7_000, Qt.Orientation.Vertical, Qt.ItemDataRole.DisplayRole) == "7001"


def test_model_row_ids_follow_sort_and_sort_minus_one_clears(qapp, engine):
    model = PreviewTableModel(engine)
    model.sort(1, Qt.SortOrder.AscendingOrder)
    assert [model.row_id(r) for r in range(5)] == [1, 0, 4, 2, 3]
    assert model.headerData(0, Qt.Orientation.Vertical, Qt.ItemDataRole.DisplayRole) == "2"
    model.sort(2, Qt.SortOrder.DescendingOrder)
    assert model.data(model.index(0, 2)) == "100"
    model.sort(-1)
    assert [model.row_id(r) for r in range(5)] == [0, 1, 2, 3, 4]


def test_model_resets_signal_views(qapp, engine):
    model = PreviewTableModel(engine)
    resets = []
    model.modelReset.connect(lambda: resets.append(1))
    engine.set_search("bob")
    model.refresh_view()
    assert resets == [1] and model.rowCount() == 2
    model.set_engine(engine)
    assert resets == [1, 1]


# ----------------------------------------------------------------------------- widget
@pytest.fixture
def widget(qapp, engine):
    w = PreviewTable()
    w.resize(900, 400)
    w.show()
    w.set_engine(engine)
    yield w
    w.close()


def test_widget_initial_state_has_no_accidental_sort(widget, engine):
    assert engine.sort_keys == [] and widget.model.rowCount() == 5
    assert widget.table.horizontalHeader().sortIndicatorSection() == -1
    assert widget.status_text() == "5 rows  •  5 columns"
    assert not widget.clear_button.isEnabled()
    assert widget.table.columnWidth(1) == engine.suggested_width(1)


def test_widget_search_filters_and_status(widget):
    widget.set_search_text("bob")
    assert widget.model.rowCount() == 2 and widget.clear_button.isEnabled()
    assert widget.status_text() == "2 of 5 rows  •  5 columns"
    widget.clear_filters()
    assert widget.model.rowCount() == 5 and widget.search.text() == "" and not widget.clear_button.isEnabled()


def test_widget_search_is_debounced(widget):
    widget.search.setText("alice")                          # user typing: not applied immediately
    assert widget.model.rowCount() == 5
    QTest.qWait(450)
    assert widget.model.rowCount() == 1


def test_search_scope_follows_visible_columns(widget):
    assert widget.visible_columns() == ["id", "name", "amt", "day", "ok"]
    widget.set_column_visible("name", False)
    widget.set_search_text("bob")
    assert widget.model.rowCount() == 0                     # "bob" only exists in the hidden column
    widget.set_column_visible("name", True)                 # showing the column re-runs the search
    assert widget.model.rowCount() == 2
    widget.set_column_visible("amt", False)
    assert widget.table.isColumnHidden(2)
    widget.show_all_columns()
    assert widget.visible_columns() == ["id", "name", "amt", "day", "ok"]


def test_columns_menu_toggles_columns(widget):
    actions = [a for a in widget.columns_menu.actions() if a.data() is not None]
    assert [a.data() for a in actions] == ["id", "name", "amt", "day", "ok"]
    actions[1].setChecked(False)
    assert widget.table.isColumnHidden(1) and "name" not in widget.visible_columns()
    widget.show_all_columns()
    assert actions[1].isChecked() and not widget.table.isColumnHidden(1)


def test_widget_column_filter_valid_and_invalid(widget):
    assert widget.set_column_filter("amt", ">5") is True
    assert widget.model.rowCount() == 3 and widget.clear_button.isEnabled()
    assert widget.set_column_filter("amt", "=abc") is False
    assert widget.model.rowCount() == 3                     # unchanged
    assert "not a number" in widget.status_text()
    assert widget.set_column_filter("amt", "") is True
    assert widget.model.rowCount() == 5 and "not a number" not in widget.status_text()


def test_widget_sort_by_header_and_api(widget, engine):
    widget.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)       # what a header click does
    assert engine.sort_keys == [("name", False)]
    assert widget.model.row_id(0) == 1
    widget.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    assert engine.sort_keys == [("name", True)] and widget.model.row_id(0) == 2
    widget.sort_by("amt", False)
    assert widget.model.row_id(0) == 2 and widget.table.horizontalHeader().sortIndicatorSection() == 2
    widget.sort_by(None)
    assert engine.sort_keys == [] and widget.table.horizontalHeader().sortIndicatorSection() == -1


def test_widget_selection_counts_and_source_ids(widget):
    sm = widget.table.selectionModel()
    counts = []
    widget.selection_count_changed.connect(counts.append)
    widget.sort_by("amt", True)                              # view order: ids 4,0,3,2,1
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    sm.select(widget.model.index(0, 0), flags)
    sm.select(widget.model.index(1, 0), flags)
    sm.select(widget.model.index(3, 0), flags)
    assert widget.selected_row_count() == 3 and counts[-1] == 3
    assert widget.selected_row_ids() == [4, 0, 2]            # SOURCE row numbers, in view order
    assert "3 selected" in widget.status_text()
    widget.set_search_text("bob")                            # changing the view clears the selection
    assert widget.selected_row_count() == 0 and counts[-1] == 0


def test_select_all_on_large_view_is_cheap(qapp):
    w = PreviewTable()
    w.resize(600, 300)
    w.show()
    w.set_engine(PreviewEngine(pl.DataFrame({"a": range(200_000), "b": ["x"] * 200_000})))
    t0 = time.perf_counter()
    w.table.selectAll()
    assert w.selected_row_count() == 200_000
    assert len(w.selected_row_ids(limit=1000)) == 1000
    assert time.perf_counter() - t0 < 3
    w.close()


def test_widget_highlights_invalid_cells(widget):
    widget.set_invalid_rules([InvalidRule.empty("name"), InvalidRule.numeric_range("amt", minimum=5)])
    D = Qt.ItemDataRole
    bad = widget.model.index(3, 1)
    assert widget.model.data(bad, D.BackgroundRole) is not None
    assert widget.model.data(bad, D.ToolTipRole) == "Value is required"
    assert widget.model.data(widget.model.index(0, 1), D.BackgroundRole) is None
    assert widget.model.data(widget.model.index(2, 2), D.BackgroundRole) is not None
    assert "2 rows with invalid values" in widget.status_text()


def test_widget_truncated_notice_and_loading_states(qapp, tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("a\n" + "\n".join(str(i) for i in range(30)) + "\n", encoding="utf-8")
    w = PreviewTable()
    w.set_loading()
    assert w.status_text() == "Loading preview…" and w.model.rowCount() == 0
    w.set_engine(PreviewEngine.from_file(p, max_rows=10))
    assert "preview limited to the first 10 of about 30 rows" in w.status_text()
    w.set_engine(None)
    assert w.model.rowCount() == 0 and w.visible_columns() == [] and w.columns_menu.actions() == []
    w.set_column_filter("a", "1")                           # harmless without data
    w.clear_filters()
    w.close()


def test_set_engine_resets_previous_state(widget):
    widget.set_search_text("bob")
    widget.set_column_visible("name", False)
    widget.sort_by("amt", True)
    widget.set_engine(PreviewEngine(pl.DataFrame({"z": [1, 2, 3]})))
    assert widget.search.text() == "" and widget.model.rowCount() == 3
    assert widget.visible_columns() == ["z"]
    assert widget.table.horizontalHeader().sortIndicatorSection() == -1


# ----------------------------------------------------------------------------- background loading
def test_preview_loads_through_job_manager(qapp, ctx, tmp_path):
    p = wr.write_table(pl.DataFrame({"n": list(range(500)), "s": ["v"] * 500}), tmp_path / "j.xlsx").path
    mgr = JobManager(ctx.history)
    got = []
    mgr.job_finished.connect(lambda jid, op, result: got.append(result))
    mgr.submit("preview", load_preview, p, input_files=[str(p)])
    end = time.time() + 20
    while mgr.active_count and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    mgr.wait_for_done(2000)
    QCoreApplication.processEvents()
    assert len(got) == 1 and isinstance(got[0], JobResult)
    w = PreviewTable()
    w.set_engine(got[0].data)
    assert w.model.rowCount() == 500 and w.model.data(w.model.index(499, 0)) == "499"
    assert ctx.history.stats()["records"] == 500
    w.close()
