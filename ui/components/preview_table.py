"""Large-data preview: a lazily paged Qt model plus a ready-to-use widget.

`PreviewTableModel` reports the TRUE row count (so the scrollbar is real: virtual scrolling) but
only fetches the 256-row blocks that are actually painted, keeping a small LRU cache of blocks.
All data work happens in `core.preview_engine.PreviewEngine`; this module only presents it.

Search/filter/sort run in the UI thread. They take milliseconds for hundreds of thousands of rows
and well under a second for a million; the search box is debounced so typing stays smooth.
Selection is cleared when the view changes (the rows on screen are different rows).
"""
from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu,
                               QPushButton, QTableView, QVBoxLayout, QWidget)

from core.preview_engine import InvalidRule, Page, PreviewEngine
from ui.theme import palette

BLOCK_SIZE = 256
MAX_CACHED_BLOCKS = 24
SEARCH_DEBOUNCE_MS = 250


# --------------------------------------------------------------------------- model
class PreviewTableModel(QAbstractTableModel):
    def __init__(self, engine: PreviewEngine | None = None, parent=None, block_size: int = BLOCK_SIZE):
        super().__init__(parent)
        self._engine = engine
        self._block = max(1, block_size)
        self._cache: OrderedDict[int, Page] = OrderedDict()
        self.fetch_count = 0          # number of blocks fetched from the engine (used by tests/diagnostics)

    # -- engine management ---------------------------------------------------------------
    @property
    def engine(self) -> PreviewEngine | None:
        return self._engine

    def set_engine(self, engine: PreviewEngine | None) -> None:
        self.beginResetModel()
        self._engine = engine
        self._cache.clear()
        self.endResetModel()

    def refresh_view(self) -> None:
        """Call after the engine's search/filter/sort/rules changed."""
        self.beginResetModel()
        self._cache.clear()
        self.endResetModel()

    # -- paging --------------------------------------------------------------------------
    def _page_for(self, row: int) -> tuple[Page, int]:
        block = row // self._block
        page = self._cache.get(block)
        if page is None:
            page = self._engine.page(block * self._block, self._block)
            self.fetch_count += 1
            self._cache[block] = page
            while len(self._cache) > MAX_CACHED_BLOCKS:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(block)
        return page, row - block * self._block

    def row_id(self, row: int) -> int:
        """0-based source row number shown at view position `row`."""
        page, r = self._page_for(row)
        return page.row_ids[r]

    # -- QAbstractTableModel -------------------------------------------------------------
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() or self._engine is None else self._engine.row_count

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() or self._engine is None else self._engine.column_count

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self._engine is None:
            return None
        row, col = index.row(), index.column()
        if row >= self._engine.row_count:
            return None
        page, r = self._page_for(row)
        if r >= len(page):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return page.text[r][col]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            numeric = self._engine.columns[col].numeric
            h = Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft
            return int(h | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.BackgroundRole:
            if (r, col) in page.invalid:
                colour = QColor(palette()["danger"])
                colour.setAlpha(48)
                return colour
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            message = page.invalid.get((r, col))
            full = page.text[r][col]
            if message:
                return f"{message}\n{full}" if full else message
            return full if len(full) > 40 else None
        if role == Qt.ItemDataRole.UserRole:
            return page.values[r][col]
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if self._engine is None:
            return None
        if orientation == Qt.Orientation.Horizontal:
            if not 0 <= section < self._engine.column_count:
                return None
            info = self._engine.columns[section]
            if role == Qt.ItemDataRole.DisplayRole:
                return f"{info.name}\n{info.badge} · {info.label}"
            if role == Qt.ItemDataRole.ToolTipRole:
                return f"{info.name}\nType: {info.label} ({info.dtype})"
            return None
        if role == Qt.ItemDataRole.DisplayRole and 0 <= section < self._engine.row_count:
            return str(self.row_id(section) + 1)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if self._engine is None:
            return
        if column < 0:
            self._engine.set_sort([])
        else:
            self._engine.set_sort([(self._engine.columns[column].name, order == Qt.SortOrder.DescendingOrder)])
        self.refresh_view()


# --------------------------------------------------------------------------- widget
class PreviewTable(QWidget):
    """Search box, column chooser, table and status line around a PreviewTableModel."""

    selection_count_changed = Signal(int)
    view_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.model = PreviewTableModel(parent=self)
        self._message = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search visible columns…")
        self.search.setClearButtonEnabled(True)
        self.columns_button = QPushButton("Columns ▾")
        self.columns_button.setToolTip("Show or hide columns")
        self.columns_menu = QMenu(self.columns_button)
        self.columns_button.setMenu(self.columns_menu)
        self.clear_button = QPushButton("Clear filters")
        self.clear_button.setEnabled(False)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.columns_button)
        bar.addWidget(self.clear_button)
        root.addLayout(bar)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        vh = self.table.verticalHeader()
        vh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)        # no per-row size queries: keeps 1M rows fast
        vh.setDefaultSectionSize(26)
        vh.setMinimumWidth(48)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setMinimumHeight(46)
        hh.setStretchLastSection(False)
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)         # BEFORE enabling sorting: no automatic sort
        self.table.setSortingEnabled(True)
        root.addWidget(self.table, 1)

        self.status = QLabel("")
        self.status.setObjectName("Muted")
        root.addWidget(self.status)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._timer.timeout.connect(self.apply_search)
        self.search.textChanged.connect(lambda _t: self._timer.start())
        self.clear_button.clicked.connect(self.clear_filters)
        hh.customContextMenuRequested.connect(self._header_menu)
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.model.modelReset.connect(self._after_reset)
        self._update_status()

    # -- engine --------------------------------------------------------------------------
    @property
    def engine(self) -> PreviewEngine | None:
        return self.model.engine

    def set_engine(self, engine: PreviewEngine | None) -> None:
        self._timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._message = ""
        hh = self.table.horizontalHeader()
        hh.blockSignals(True)
        hh.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        hh.blockSignals(False)
        self.model.set_engine(engine)
        if engine is not None:
            for i in range(engine.column_count):
                self.table.setColumnWidth(i, engine.suggested_width(i))
                self.table.setColumnHidden(i, False)
        self._rebuild_columns_menu()
        self._update_status()

    def set_loading(self, text: str = "Loading preview…") -> None:
        self.set_engine(None)
        self._message = text
        self._update_status()

    # -- search / filters ----------------------------------------------------------------
    def visible_columns(self) -> list[str]:
        e = self.engine
        if e is None:
            return []
        return [c.name for i, c in enumerate(e.columns) if not self.table.isColumnHidden(i)]

    def set_search_text(self, text: str, immediate: bool = True) -> None:
        self.search.blockSignals(True)
        self.search.setText(text)
        self.search.blockSignals(False)
        if immediate:
            self._timer.stop()
            self.apply_search()
        else:
            self._timer.start()

    def apply_search(self) -> None:
        e = self.engine
        if e is None:
            return
        visible = self.visible_columns()
        scope = None if len(visible) == e.column_count else visible
        e.set_search(self.search.text(), scope)
        self._view_changed()

    def set_column_filter(self, column: str, text: str) -> bool:
        """Apply a column filter; returns False (and shows why in the status line) if the text is invalid."""
        e = self.engine
        if e is None:
            return False
        try:
            e.set_column_filter(column, text)
        except ValueError as exc:
            self._message = str(exc)
            self._update_status()
            return False
        self._message = ""
        self._view_changed()
        return True

    def clear_filters(self) -> None:
        e = self.engine
        if e is None:
            return
        self._timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        e.clear_filters()
        self._message = ""
        self._view_changed()

    def set_invalid_rules(self, rules: list[InvalidRule]) -> None:
        e = self.engine
        if e is None:
            return
        e.set_invalid_rules(rules)
        self.model.refresh_view()
        self._update_status()

    def _view_changed(self) -> None:
        self.model.refresh_view()
        self.view_changed.emit()

    def _after_reset(self) -> None:
        self.selection_count_changed.emit(0)
        self._update_status()

    # -- columns -------------------------------------------------------------------------
    def set_column_visible(self, column: str, visible: bool) -> None:
        e = self.engine
        if e is None:
            return
        self.table.setColumnHidden(e.column_index(column), not visible)
        self._sync_column_actions()
        if self.search.text().strip():
            self.apply_search()        # search scope = visible columns

    def _rebuild_columns_menu(self) -> None:
        self.columns_menu.clear()
        e = self.engine
        if e is None:
            return
        show_all = QAction("Show all columns", self.columns_menu)
        show_all.triggered.connect(self.show_all_columns)
        self.columns_menu.addAction(show_all)
        self.columns_menu.addSeparator()
        for info in e.columns:
            act = QAction(f"{info.name}   ({info.label})", self.columns_menu)
            act.setCheckable(True)
            act.setChecked(True)
            act.setData(info.name)
            act.toggled.connect(lambda checked, n=info.name: self.set_column_visible(n, checked))
            self.columns_menu.addAction(act)

    def _sync_column_actions(self) -> None:
        for act in self.columns_menu.actions():
            name = act.data()
            if name is not None and self.engine is not None:
                hidden = self.table.isColumnHidden(self.engine.column_index(name))
                if act.isChecked() == hidden:
                    act.blockSignals(True)
                    act.setChecked(not hidden)
                    act.blockSignals(False)

    def show_all_columns(self) -> None:
        e = self.engine
        if e is None:
            return
        for i in range(e.column_count):
            self.table.setColumnHidden(i, False)
        self._sync_column_actions()
        if self.search.text().strip():
            self.apply_search()

    def _header_menu(self, pos: QPoint) -> None:
        e = self.engine
        if e is None:
            return
        col = self.table.horizontalHeader().logicalIndexAt(pos)
        if col < 0:
            return
        name = e.columns[col].name
        menu = QMenu(self)
        menu.addAction("Sort ascending", lambda: self.sort_by(name, False))
        menu.addAction("Sort descending", lambda: self.sort_by(name, True))
        menu.addAction("Clear sorting", lambda: self.sort_by(None))
        menu.addSeparator()
        menu.addAction("Filter this column…", lambda: self._ask_filter(name))
        if name in e.filters:
            menu.addAction(f"Remove filter ({e.filters[name]})", lambda: self.set_column_filter(name, ""))
        menu.addSeparator()
        menu.addAction("Hide column", lambda: self.set_column_visible(name, False))
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _ask_filter(self, name: str) -> None:
        current = self.engine.filters.get(name, "") if self.engine else ""
        text, ok = QInputDialog.getText(
            self, "Filter column", f"Filter “{name}”\nText = contains. Operators: =  !=  >  >=  <  <=  empty  nonempty",
            text=current)
        if ok:
            self.set_column_filter(name, text)

    def sort_by(self, column: str | None, descending: bool = False) -> None:
        e = self.engine
        if e is None:
            return
        hh = self.table.horizontalHeader()
        hh.blockSignals(True)
        if column is None:
            hh.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        else:
            hh.setSortIndicator(e.column_index(column),
                                Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder)
        hh.blockSignals(False)
        e.set_sort([] if column is None else [(column, descending)])
        self._view_changed()

    # -- selection -----------------------------------------------------------------------
    def _selected_spans(self) -> list[tuple[int, int]]:
        sel = self.table.selectionModel()
        if sel is None:
            return []
        spans = sorted((r.top(), r.bottom()) for r in sel.selection())
        merged: list[list[int]] = []
        for top, bottom in spans:
            if merged and top <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], bottom)
            else:
                merged.append([top, bottom])
        return [(a, b) for a, b in merged]

    def selected_row_count(self) -> int:
        return sum(b - a + 1 for a, b in self._selected_spans())

    def selected_row_ids(self, limit: int = 200_000) -> list[int]:
        """0-based SOURCE row numbers of the selected rows (at most `limit`)."""
        e = self.engine
        ids: list[int] = []
        if e is None:
            return ids
        for a, b in self._selected_spans():
            ids.extend(e.row_ids(a, min(b - a + 1, limit - len(ids))))
            if len(ids) >= limit:
                break
        return ids

    def _on_selection(self, *_args) -> None:
        self.selection_count_changed.emit(self.selected_row_count())
        self._update_status()

    # -- status --------------------------------------------------------------------------
    def status_text(self) -> str:
        e = self.engine
        if e is None:
            return self._message
        parts = [f"{e.row_count:,} rows" if not e.is_filtered else f"{e.row_count:,} of {e.total_rows:,} rows",
                 f"{e.column_count:,} columns"]
        selected = self.selected_row_count()
        if selected:
            parts.append(f"{selected:,} selected")
        if e.invalid_rules:
            parts.append(f"{e.invalid_row_count():,} rows with invalid values")
        if e.truncated:
            parts.append(f"preview limited to the first {e.total_rows:,} of about {e.source_rows:,} rows")
        text = "  •  ".join(parts)
        return f"{text}\n{self._message}" if self._message else text

    def _update_status(self) -> None:
        self.status.setText(self.status_text())
        e = self.engine
        self.clear_button.setEnabled(bool(e and e.is_filtered))
