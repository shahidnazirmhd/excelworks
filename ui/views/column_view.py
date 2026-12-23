"""Column Operations: keep/remove, rename, reorder and add columns, preview, write a new file."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from core import column_engine as ce
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

NEW_KINDS = [("blank", "Empty column"), ("fixed", "Same text in every row"), ("copy", "Copy of a column"),
             ("row_number", "Row numbers (1, 2, 3 …)"), ("join", "Join columns (comma separated names)")]
HINTS = {"blank": "", "fixed": "Text to put in every row", "copy": "Column to copy",
         "row_number": "First number (default 1)", "join": "Columns to join, e.g. First, Last"}
KIND_TEXT = {"existing": "", "blank": "new: empty", "fixed": "new: fixed text", "copy": "new: copy",
             "row_number": "new: row numbers", "join": "new: joined"}


class ColumnView(TableOpView):
    ENGINE = ce
    OPERATION = "column_ops"
    ACTION = "Apply"
    PROMPT = "Drop the Excel or CSV file to change its columns"
    STAT_COLS = [("#", "#"), ("name", "Output column"), ("action", "Action"), ("detail", "Details")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Column Operations",
                         "Remove, rename, reorder and add columns, then save the result as a new file.")

    # ------------------------------------------------------------------ ui
    def build_options(self) -> QWidget:
        self.specs: list[ce.ColumnSpec] = []        # one per table row, same order
        card = Card()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Keep", "Output name (double-click to rename)", "Source"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 320)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(190)
        buttons = QHBoxLayout()
        for text, slot in (("Move up", lambda: self.move_row(-1)), ("Move down", lambda: self.move_row(1)),
                           ("Remove new column", self.remove_new)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch(1)
        add = QHBoxLayout()
        self.new_kind = combo(NEW_KINDS)
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("New column name")
        self.new_value = QLineEdit()
        self.new_sep = QLineEdit(" ")
        self.new_sep.setMaximumWidth(60)
        self.new_sep.setToolTip("Separator used when joining")
        self.new_kind.currentIndexChanged.connect(self._kind_changed)
        add_btn = QPushButton("+ Add column")
        add_btn.clicked.connect(self.add_new)
        add.addWidget(self.new_kind, 2)
        add.addWidget(self.new_name, 2)
        add.addWidget(self.new_value, 3)
        add.addWidget(self.new_sep)
        add.addWidget(add_btn)
        card.body.addWidget(QLabel("Untick a column to remove it. New columns are added below the selected row "
                                   "(or at the end)."))
        card.body.addWidget(self.table, 1)
        card.body.addLayout(buttons)
        card.body.addWidget(QLabel("Add a new column"))
        card.body.addLayout(add)
        self._kind_changed()
        return card

    def _kind_changed(self) -> None:
        kind = self.new_kind.currentData()
        self.new_value.setEnabled(kind != "blank")
        self.new_value.setPlaceholderText(HINTS[kind])
        self.new_sep.setEnabled(kind == "join")

    def _fill_row(self, row: int, spec: ce.ColumnSpec, keep: bool = True) -> None:
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        check.setCheckState(Qt.CheckState.Checked if keep else Qt.CheckState.Unchecked)
        name = QTableWidgetItem(spec.name)
        name.setFlags(Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        src = QTableWidgetItem(spec.source if spec.kind == "existing" else KIND_TEXT[spec.kind])
        src.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        for c, item in enumerate((check, name, src)):
            self.table.setItem(row, c, item)

    def columns_changed(self, columns: list[str]) -> None:
        self.specs = ce.identity_layout(columns)
        self.table.setRowCount(len(self.specs))
        for i, s in enumerate(self.specs):
            self._fill_row(i, s)

    def _sync_names(self) -> None:
        for i, s in enumerate(self.specs):
            s.name = self.table.item(i, 1).text()

    def _swap_rows(self, a: int, b: int) -> None:
        self._sync_names()
        keeps = [self.table.item(i, 0).checkState() == Qt.CheckState.Checked for i in range(len(self.specs))]
        self.specs[a], self.specs[b] = self.specs[b], self.specs[a]
        keeps[a], keeps[b] = keeps[b], keeps[a]
        for i, s in enumerate(self.specs):
            self._fill_row(i, s, keeps[i])

    def move_row(self, delta: int) -> None:
        r = self.table.currentRow()
        if r < 0 or not 0 <= r + delta < len(self.specs):
            return
        self._swap_rows(r, r + delta)
        self.table.selectRow(r + delta)

    def add_new(self) -> None:
        kind = self.new_kind.currentData()
        name = self.new_name.text().strip()
        if not name:
            self.host.notify("Give the new column a name.", "warning")
            return
        value = self.new_value.text()
        spec = ce.ColumnSpec(name, kind, value=value if kind in ("fixed", "row_number") else "",
                             source=value.strip() if kind == "copy" else "",
                             sources=[s.strip() for s in value.split(",") if s.strip()] if kind == "join" else [],
                             separator=self.new_sep.text())
        self._sync_names()
        keeps = [self.table.item(i, 0).checkState() == Qt.CheckState.Checked for i in range(len(self.specs))]
        pos = self.table.currentRow() + 1 if self.table.currentRow() >= 0 else len(self.specs)
        self.specs.insert(pos, spec)
        keeps.insert(pos, True)
        self.table.setRowCount(len(self.specs))
        for i, s in enumerate(self.specs):
            self._fill_row(i, s, keeps[i])
        self.table.selectRow(pos)
        self.new_name.clear()
        self.new_value.clear()

    def remove_new(self) -> None:
        r = self.table.currentRow()
        if r < 0 or self.specs[r].kind == "existing":
            self.host.notify("Select a new column to remove it. Untick an existing column to remove it from the "
                             "result.", "info")
            return
        self._sync_names()
        keeps = [self.table.item(i, 0).checkState() == Qt.CheckState.Checked for i in range(len(self.specs))]
        del self.specs[r], keeps[r]
        self.table.setRowCount(len(self.specs))
        for i, s in enumerate(self.specs):
            self._fill_row(i, s, keeps[i])

    # ------------------------------------------------------------------ options
    def current_layout(self) -> list[ce.ColumnSpec]:
        self._sync_names()
        out = []
        for i, s in enumerate(self.specs):
            if self.table.item(i, 0).checkState() == Qt.CheckState.Checked:
                out.append(ce.ColumnSpec(s.name, s.kind, s.source, s.value, list(s.sources), s.separator))
        return out

    def make_options(self) -> ce.ColumnOptions:
        layout = self.current_layout()
        if not layout:
            raise ValueError("Keep or add at least one column.")
        return ce.ColumnOptions(layout=layout)

    def reset_options(self) -> None:
        self.specs = []
        self.table.setRowCount(0)
        self.new_name.clear()
        self.new_value.clear()
