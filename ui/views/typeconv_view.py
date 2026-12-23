"""Data Type Conversion: pick columns and target types, preview what converts and what does not, write a new file."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

from core import typeconv_engine as te
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

TARGETS = [("text", "Text"), ("integer", "Whole number"), ("decimal", "Decimal number"), ("date", "Date"),
           ("datetime", "Date and time"), ("boolean", "Yes / No")]
ON_ERROR = [("blank", "Turn them into empty cells (and list them)"), ("stop", "Do not create the file")]


class ConvRow(QWidget):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.column = QComboBox()
        self.column.addItems(columns)
        self.to = combo(TARGETS)
        remove = QPushButton("✕")
        remove.setFixedWidth(32)
        remove.clicked.connect(lambda: on_remove(self))
        lay.addWidget(self.column, 3)
        lay.addWidget(QLabel("→"))
        lay.addWidget(self.to, 2)
        lay.addWidget(remove)

    def to_conversion(self) -> te.Conversion:
        return te.Conversion(self.column.currentText(), self.to.currentData())


class TypeConvView(TableOpView):
    ENGINE = te
    OPERATION = "type_conversion"
    ACTION = "Convert"
    PROMPT = "Drop the Excel or CSV file to convert"
    DETAIL_TAB = "Values that could not be converted"
    STAT_COLS = [("column", "Column"), ("from", "From"), ("to", "To"), ("converted", "Converted"),
                 ("blank", "Empty"), ("failed", "Could not convert"), ("examples", "Examples of problems")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Data Type Conversion",
                         "Convert columns to text, numbers, dates or yes/no and see what could not be converted.")

    def build_options(self) -> QWidget:
        self.rows: list[ConvRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add column")
        add.clicked.connect(lambda: self.add_row())
        form = QFormLayout()
        self.decimal = QLineEdit(".")
        self.decimal.setMaximumWidth(60)
        self.thousands = QLineEdit(",")
        self.thousands.setMaximumWidth(60)
        self.date_format = QLineEdit()
        self.date_format.setPlaceholderText("Leave empty to recognise common layouts, or e.g. %d/%m/%Y")
        self.day_first = QCheckBox("03/04/2024 means 3 April (day first)")
        self.day_first.setChecked(True)
        self.true_values = QLineEdit()
        self.true_values.setPlaceholderText("Extra words for Yes, comma separated (e.g. oui, ja)")
        self.false_values = QLineEdit()
        self.false_values.setPlaceholderText("Extra words for No (e.g. non, nein)")
        self.on_error = combo(ON_ERROR)
        self.problem_sheet = QCheckBox("Add the problem list as a worksheet to the new workbook")
        self.problem_sheet.setChecked(True)
        form.addRow("Decimal separator", self.decimal)
        form.addRow("Thousands separator", self.thousands)
        form.addRow("Date layout", self.date_format)
        form.addRow("", self.day_first)
        form.addRow("Yes words", self.true_values)
        form.addRow("No words", self.false_values)
        form.addRow("Values that cannot be converted", self.on_error)
        form.addRow("", self.problem_sheet)
        card.body.addWidget(QLabel("Columns to convert and their new type"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addLayout(form)
        return card

    def add_row(self, column: str | None = None, to: str | None = None) -> ConvRow:
        row = ConvRow(self.columns, self._remove_row)
        if column and column in self.columns:
            row.column.setCurrentText(column)
        if to:
            row.to.setCurrentIndex(max(0, row.to.findData(to)))
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def _remove_row(self, row: ConvRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify("Keep at least one column to convert.", "warning")
            return
        self._drop(row)

    def _drop(self, row: ConvRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    @staticmethod
    def _words(text: str) -> list[str]:
        return [w.strip() for w in text.split(",") if w.strip()]

    def make_options(self) -> te.TypeConvOptions:
        if not self.rows:
            raise ValueError("Add at least one column to convert.")
        return te.TypeConvOptions(
            conversions=[r.to_conversion() for r in self.rows], decimal_separator=self.decimal.text() or ".",
            thousands_separator=self.thousands.text(), date_format=self.date_format.text().strip(),
            day_first=self.day_first.isChecked(), true_values=self._words(self.true_values.text()),
            false_values=self._words(self.false_values.text()), on_error=self.on_error.currentData(),
            problem_sheet=self.problem_sheet.isChecked())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
