"""Sort Data: choose sort levels, preview the order change, write a new file."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from core import sort_engine as se
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

MODES = [("auto", "Automatic"), ("text", "Text"), ("natural", "Text, numbers inside (file2 before file10)"),
         ("number", "Number (reads 1,250 or $40)"), ("date", "Date (reads 2024-03-31 or 31/03/2024)")]
ORDERS = [(False, "A → Z / low → high"), (True, "Z → A / high → low")]
BLANKS = [(True, "Blanks last"), (False, "Blanks first")]


class SortKeyRow(QWidget):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.column = QComboBox()
        self.column.addItems(columns)
        self.mode = combo(MODES)
        self.order = combo(ORDERS)
        self.blanks = combo(BLANKS)
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Match case (text)")
        remove = QPushButton("✕")
        remove.setFixedWidth(32)
        remove.clicked.connect(lambda: on_remove(self))
        lay.addWidget(self.column, 3)
        lay.addWidget(self.mode, 3)
        lay.addWidget(self.order, 2)
        lay.addWidget(self.blanks, 2)
        lay.addWidget(self.case)
        lay.addWidget(remove)

    def to_key(self) -> se.SortKey:
        return se.SortKey(self.column.currentText(), self.order.currentData(), self.mode.currentData(),
                          self.case.isChecked(), self.blanks.currentData())


class SortView(TableOpView):
    ENGINE = se
    OPERATION = "sort_data"
    ACTION = "Sort"
    PROMPT = "Drop the Excel or CSV file to sort"
    STAT_COLS = [("key", "#"), ("column", "Column"), ("how", "Compare as"), ("order", "Order"),
                 ("blanks", "Blanks"), ("note", "Note")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Sort Data",
                         "Sort a worksheet by one or more columns and save the result as a new file.")

    def build_options(self) -> QWidget:
        self.key_rows: list[SortKeyRow] = []
        card = Card()
        self.keys_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.keys_box)
        add = QPushButton("+ Add sort level")
        add.clicked.connect(lambda: self.add_key())
        self.original_row = QCheckBox("Add an 'Original Row' column so the old order can be restored")
        card.body.addWidget(QLabel("Sort by (the first level is the most important). Equal rows keep their order."))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addWidget(self.original_row)
        return card

    def add_key(self, column: str | None = None) -> SortKeyRow:
        row = SortKeyRow(self.columns, self._remove_key)
        if column and column in self.columns:
            row.column.setCurrentText(column)
        self.key_rows.append(row)
        self.keys_box.addWidget(row)
        return row

    def _remove_key(self, row: SortKeyRow) -> None:
        if len(self.key_rows) <= 1:
            self.host.notify("Keep at least one sort level.", "warning")
            return
        self._drop(row)

    def _drop(self, row: SortKeyRow) -> None:
        self.key_rows.remove(row)
        self.keys_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.key_rows):
            self._drop(r)
        self.add_key()

    def make_options(self) -> se.SortOptions:
        if not self.key_rows:
            raise ValueError("Add at least one sort level.")
        return se.SortOptions(keys=[r.to_key() for r in self.key_rows], add_original_row=self.original_row.isChecked())

    def reset_options(self) -> None:
        for r in list(self.key_rows):
            self._drop(r)
        self.original_row.setChecked(False)
