"""Simple table model/view for small metadata lists (history, logs, recent files).

The high-volume spreadsheet preview (virtual scrolling, paging) is a separate model built
in Phase 2; this one is for lists of at most a few thousand rows.
"""
from __future__ import annotations

from typing import Any, Callable, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView


class RecordTableModel(QAbstractTableModel):
    def __init__(self, columns: Sequence[tuple[str, str]], parent=None,
                 formatters: dict[str, Callable[[Any], str]] | None = None):
        """columns: sequence of (key, header). formatters: key -> value-to-text function."""
        super().__init__(parent)
        self._columns = list(columns)
        self._rows: list[dict[str, Any]] = []
        self._formatters = formatters or {}

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def row_at(self, row: int) -> dict[str, Any]:
        return self._rows[row]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._columns)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._columns[section][1]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        key = self._columns[index.column()][0]
        value = self._rows[index.row()].get(key)
        if role == Qt.ItemDataRole.DisplayRole:
            fmt = self._formatters.get(key)
            if fmt:
                return fmt(value)
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.UserRole:
            return value
        if role == Qt.ItemDataRole.ToolTipRole:
            return "" if value is None else str(value)
        return None


class DataTable(QTableView):
    """Sortable, searchable read-only table."""

    def __init__(self, columns: Sequence[tuple[str, str]], formatters=None, parent=None):
        super().__init__(parent)
        self.record_model = RecordTableModel(columns, self, formatters)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.record_model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.setModel(self.proxy)
        self.setAlternatingRowColors(True)
        self.setSortingEnabled(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.setShowGrid(False)
        self.empty_text = "Nothing to show yet."
        self.setAccessibleName("Table")

    def set_empty_text(self, text: str) -> None:
        """The message shown in the middle of the table while it has no rows (an 'empty state')."""
        self.empty_text = text
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.proxy.rowCount() == 0 and self.empty_text:
            p = QPainter(self.viewport())
            p.setPen(QColor(self.palette().color(self.palette().ColorRole.PlaceholderText)))
            rect = self.viewport().rect().adjusted(16, 24, -16, -8)
            p.drawText(rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                       self.empty_text)
            p.end()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        """Enter opens the selected row, like a double click (keyboard users)."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.doubleClicked.emit(self.currentIndex())
            return
        super().keyPressEvent(event)

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.record_model.set_rows(rows)
        self.resizeColumnsToContents()
        for c in range(self.record_model.columnCount()):
            self.setColumnWidth(c, min(max(self.columnWidth(c) + 16, 90), 420))

    def set_search(self, text: str) -> None:
        self.proxy.setFilterFixedString(text)

    def selected_record(self) -> dict[str, Any] | None:
        idx = self.currentIndex()
        if not idx.isValid():
            return None
        return self.record_model.row_at(self.proxy.mapToSource(idx).row())

    def visible_count(self) -> int:
        return self.proxy.rowCount()
