"""Data Validation: rule-based checks with a problem report."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core import validation_engine as ve
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

CHECKS = [("required", "Must not be empty"), ("unique", "Must be unique"), ("type", "Must be a certain type"),
          ("range", "Number between …"), ("length", "Text length between …"), ("list", "Must be one of a list"),
          ("pattern", "Must match a pattern (regex)"), ("date_range", "Date between …"),
          ("compare", "Compare with another column")]
TYPES = [("number", "a number"), ("whole_number", "a whole number"), ("date", "a date"), ("email", "an e-mail address")]
OPS = [(">=", "is greater or equal to"), (">", "is greater than"), ("<=", "is less or equal to"), ("<", "is less than"),
       ("=", "equals"), ("<>", "does not equal")]
OUTPUTS = [("flag", "All rows, with a Validation column"), ("valid", "Only rows without problems"),
           ("invalid", "Only rows with problems")]


class RuleRow(QWidget):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.column = QComboBox()
        self.column.addItems(columns)
        self.check = combo(CHECKS)
        self.type = combo(TYPES)
        self.op = combo(OPS)
        self.column2 = QComboBox()
        self.column2.addItems(columns)
        self.v1, self.v2 = QLineEdit(), QLineEdit()
        self.message = QLineEdit()
        self.message.setPlaceholderText("Own message (optional)")
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        for w, st in ((self.column, 3), (self.check, 3), (self.type, 2), (self.op, 2), (self.column2, 3), (self.v1, 2),
                      (self.v2, 2), (self.message, 3), (rm, 0)):
            lay.addWidget(w, st)
        self.check.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        c = self.check.currentData()
        self.type.setVisible(c == "type")
        self.op.setVisible(c == "compare")
        self.column2.setVisible(c == "compare")
        two = c in ("range", "length", "date_range")
        self.v1.setVisible(c in ("range", "length", "date_range", "list", "pattern"))
        self.v2.setVisible(two)
        self.v1.setPlaceholderText({"range": "Minimum", "length": "Minimum", "date_range": "Earliest (2024-01-01)",
                                    "list": "Allowed values: A; B; C", "pattern": "Pattern, e.g. ^[A-Z]{3}\\d+$"}.get(c, ""))
        self.v2.setPlaceholderText({"range": "Maximum", "length": "Maximum", "date_range": "Latest"}.get(c, ""))

    def to_rule(self) -> ve.ValRule:
        c = self.check.currentData()
        value = {"type": self.type.currentData(), "compare": self.op.currentData()}.get(c, self.v1.text())
        return ve.ValRule(self.column.currentText(), c, value, self.v2.text() if c in ("range", "length", "date_range") else "",
                          self.column2.currentText() if c == "compare" else "", self.message.text().strip())


class ValidationView(TableOpView):
    ENGINE = ve
    OPERATION = "data_validation"
    ACTION = "Validate"
    PROMPT = "Drop the Excel or CSV file to validate"
    DETAIL_TAB = "Problems"
    STAT_COLS = [("rule", "Rule"), ("column", "Column"), ("problem", "Problem"), ("failed", "Rows failed"),
                 ("example", "Example")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Data Validation", "Check every cell against your rules and get a list of problems.")

    def build_options(self) -> QWidget:
        self.rows: list[RuleRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add rule")
        add.clicked.connect(lambda: self.add_row())
        self.output = combo(OUTPUTS)
        self.vcol = QLineEdit("Validation")
        self.day_first = QCheckBox("03/04/2024 means 3 April (day first)")
        self.day_first.setChecked(True)
        form = QFormLayout()
        form.addRow("Result", self.output)
        form.addRow("Name of the result column", self.vcol)
        card.body.addWidget(QLabel("Rules (empty cells pass every rule except 'must not be empty' and 'unique')"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addLayout(form)
        card.body.addWidget(self.day_first)
        return card

    def add_row(self, column: str | None = None, check: str | None = None) -> RuleRow:
        row = RuleRow(self.columns, self._remove_row)
        if column and column in self.columns:
            row.column.setCurrentText(column)
        if check:
            row.check.setCurrentIndex(max(0, row.check.findData(check)))
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def _remove_row(self, row: RuleRow) -> None:
        if len(self.rows) > 1:
            self._drop(row)

    def _drop(self, row: RuleRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> ve.ValidationOptions:
        return ve.ValidationOptions(rules=[r.to_rule() for r in self.rows], output=self.output.currentData(),
                                    validation_column=self.vcol.text().strip(), day_first=self.day_first.isChecked())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
