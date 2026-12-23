"""Group and Aggregate: summarise a worksheet by one or more columns."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core import group_engine as ge
from ui.components.card import Card
from ui.components.checklist import CheckList
from ui.views.table_op_view import TableOpView, combo

FUNCS = [("sum", "Sum"), ("average", "Average"), ("median", "Median"), ("min", "Smallest (min)"),
         ("max", "Largest (max)"), ("count", "Count (non-empty)"), ("count_unique", "Count different values"),
         ("first", "First value"), ("last", "Last value"), ("join", "List the different values")]


class AggRow(QWidget):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.column = QComboBox()
        self.column.addItems(columns)
        self.func = combo(FUNCS)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Result column name (optional)")
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        lay.addWidget(self.func, 2)
        lay.addWidget(QLabel("of"))
        lay.addWidget(self.column, 3)
        lay.addWidget(self.name, 3)
        lay.addWidget(rm)

    def to_agg(self) -> ge.Agg:
        return ge.Agg(self.column.currentText(), self.func.currentData(), self.name.text().strip())


class GroupView(TableOpView):
    ENGINE = ge
    OPERATION = "group_aggregate"
    ACTION = "Summarise"
    PROMPT = "Drop the Excel or CSV file to summarise"
    DETAIL_TAB = "Values left out"
    STAT_COLS = [("result", "Result column"), ("function", "Calculation"), ("column", "Of column"),
                 ("unreadable", "Not numbers (left out)"), ("example", "First results")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Group and Aggregate",
                         "Summarise rows by one or more columns: totals, averages, counts, smallest, largest…")

    def build_options(self) -> QWidget:
        self.rows: list[AggRow] = []
        card = Card()
        self.group_list = CheckList(120)
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add calculation")
        add.clicked.connect(lambda: self.add_row())
        self.count_rows = QCheckBox("Add a 'Rows' column with the number of rows in each group")
        self.count_rows.setChecked(True)
        self.ignore_case = QCheckBox("Treat 'north' and 'North ' as the same group")
        self.ignore_case.setChecked(True)
        self.sort = QCheckBox("Sort the groups (otherwise in order of first appearance)")
        self.sort.setChecked(True)
        card.body.addWidget(QLabel("Group by (tick one or more columns; none = one total row)"))
        card.body.addWidget(self.group_list)
        card.body.addWidget(QLabel("Calculations"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        for c in (self.count_rows, self.ignore_case, self.sort):
            card.body.addWidget(c)
        return card

    def add_row(self, column: str | None = None, func: str | None = None) -> AggRow:
        row = AggRow(self.columns, self._remove_row)
        if column and column in self.columns:
            row.column.setCurrentText(column)
        if func:
            row.func.setCurrentIndex(max(0, row.func.findData(func)))
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def _remove_row(self, row: AggRow) -> None:
        self._drop(row)

    def _drop(self, row: AggRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.group_list.set_items(columns, [])
        self.add_row()

    def make_options(self) -> ge.GroupOptions:
        return ge.GroupOptions(group_by=self.group_list.checked(), aggs=[r.to_agg() for r in self.rows],
                               count_rows=self.count_rows.isChecked(), ignore_case=self.ignore_case.isChecked(),
                               trim=self.ignore_case.isChecked(), sort=self.sort.isChecked())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.group_list.clear()
