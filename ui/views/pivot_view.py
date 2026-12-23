"""Pivot and Unpivot: turn values into columns, or columns into rows."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from core import pivot_engine as pe
from ui.components.card import Card
from ui.components.checklist import CheckList
from ui.views.table_op_view import TableOpView, combo

MODES = [("pivot", "Pivot: values of a column become new columns"),
         ("unpivot", "Unpivot: several columns become rows")]
FUNCS = [("sum", "Sum"), ("count", "Count"), ("average", "Average"), ("min", "Smallest (min)"),
         ("max", "Largest (max)"), ("first", "First value")]


class PivotView(TableOpView):
    ENGINE = pe
    OPERATION = "pivot_unpivot"
    ACTION = "Reshape"
    PROMPT = "Drop the Excel or CSV file to pivot or unpivot"
    DETAIL_TAB = "Details"
    STAT_COLS = [("item", "Item"), ("value", "Value")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Pivot and Unpivot", "Reshape a worksheet: rows to columns, or columns to rows.")

    def build_options(self) -> QWidget:
        card = Card()
        self.mode = combo(MODES)
        card.body.addWidget(self.mode)
        # ---- pivot panel
        self.pivot_panel = QWidget()
        pl_ = QVBoxLayout(self.pivot_panel)
        pl_.setContentsMargins(0, 0, 0, 0)
        self.index_list = CheckList(110)
        self.pivot_col = QComboBox()
        self.value_col = QComboBox()
        self.func = combo(FUNCS)
        self.fill = QLineEdit()
        self.fill.setPlaceholderText("Empty, or e.g. 0")
        self.totals = QCheckBox("Add a Total column and a Total row (sum and count)")
        self.sort_cols = QCheckBox("Sort the new columns (otherwise in order of first appearance)")
        self.sort_cols.setChecked(True)
        form = QFormLayout()
        form.addRow("Column whose values become headers", self.pivot_col)
        form.addRow("Value column", self.value_col)
        form.addRow("Calculation", self.func)
        form.addRow("Where there is nothing", self.fill)
        pl_.addWidget(QLabel("Row columns (tick one or more; they stay as rows)"))
        pl_.addWidget(self.index_list)
        pl_.addLayout(form)
        pl_.addWidget(self.totals)
        pl_.addWidget(self.sort_cols)
        # ---- unpivot panel
        self.unpivot_panel = QWidget()
        ul = QVBoxLayout(self.unpivot_panel)
        ul.setContentsMargins(0, 0, 0, 0)
        self.id_list = CheckList(100)
        self.val_list = CheckList(100)
        self.var_name = QLineEdit("Attribute")
        self.val_name = QLineEdit("Value")
        self.drop_empty = QCheckBox("Leave out rows whose value is empty")
        self.drop_empty.setChecked(True)
        uform = QFormLayout()
        uform.addRow("Name of the column for the old headers", self.var_name)
        uform.addRow("Name of the column for the values", self.val_name)
        ul.addWidget(QLabel("Columns to keep on every row (ids)"))
        ul.addWidget(self.id_list)
        ul.addWidget(QLabel("Columns to turn into rows"))
        ul.addWidget(self.val_list)
        ul.addLayout(uform)
        ul.addWidget(self.drop_empty)
        card.body.addWidget(self.pivot_panel)
        card.body.addWidget(self.unpivot_panel)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        return card

    def _mode_changed(self) -> None:
        pivot = self.mode.currentData() == "pivot"
        self.pivot_panel.setVisible(pivot)
        self.unpivot_panel.setVisible(not pivot)

    def columns_changed(self, columns: list[str]) -> None:
        self.index_list.set_items(columns, [])
        self.id_list.set_items(columns, [])
        self.val_list.set_items(columns, [])
        for box in (self.pivot_col, self.value_col):
            box.clear()
            box.addItems(columns)
        if len(columns) > 1:
            self.pivot_col.setCurrentIndex(1)
        if len(columns) > 2:
            self.value_col.setCurrentIndex(2)

    def make_options(self) -> pe.PivotOptions:
        if self.mode.currentData() == "pivot":
            return pe.PivotOptions(mode="pivot", index=self.index_list.checked(),
                                   pivot_column=self.pivot_col.currentText(), value_column=self.value_col.currentText(),
                                   func=self.func.currentData(), fill_value=self.fill.text(),
                                   totals=self.totals.isChecked(), sort_columns=self.sort_cols.isChecked())
        return pe.PivotOptions(mode="unpivot", id_columns=self.id_list.checked(), value_columns=self.val_list.checked(),
                               variable_name=self.var_name.text().strip(), value_name=self.val_name.text().strip(),
                               drop_empty=self.drop_empty.isChecked())

    def reset_options(self) -> None:
        for w in (self.index_list, self.id_list, self.val_list):
            w.clear()
