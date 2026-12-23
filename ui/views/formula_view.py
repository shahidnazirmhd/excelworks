"""Formula Operations: calculated columns, conditional values, rounding, percentages and running totals."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from core import formula_engine as fe
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

OPS = [("expression", "Formula"), ("condition", "If … then … otherwise"), ("round", "Round"),
       ("percent", "Percentage"), ("running", "Running total")]
ROUND = [("round", "Round (half up, like Excel)"), ("floor", "Round down (floor)"), ("ceiling", "Round up (ceiling)"),
         ("truncate", "Cut off decimals (truncate)")]
PERCENT = [("of_total", "Share of the column total"), ("of_column", "Column as % of another column"),
           ("change", "% change from one column to another")]
RUNNING = [("sum", "Running sum"), ("count", "Running count"), ("average", "Running average"),
           ("min", "Running minimum"), ("max", "Running maximum")]
OPERATORS = [("=", "equals"), ("<>", "does not equal"), (">", "greater than"), (">=", "greater or equal"),
             ("<", "less than"), ("<=", "less or equal"), ("contains", "contains"), ("begins", "begins with"),
             ("ends", "ends with"), ("empty", "is empty"), ("not_empty", "is not empty")]


def _col_box(columns: list[str], editable: bool = True, blank: bool = False) -> QComboBox:
    box = QComboBox()
    box.setEditable(editable)
    if blank:
        box.addItem("")
    box.addItems(columns)
    return box


class RuleRow(QWidget):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.column = _col_box(columns)
        self.operator = combo(OPERATORS)
        self.value = QLineEdit()
        self.value.setPlaceholderText('Value (number, text, [Column] or "7" as text)')
        self.result = QLineEdit()
        self.result.setPlaceholderText("Then (value or [Column])")
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        for w, st in ((QLabel("If"), 0), (self.column, 2), (self.operator, 2), (self.value, 2),
                      (QLabel("then"), 0), (self.result, 2), (rm, 0)):
            lay.addWidget(w, st)
        self.operator.currentIndexChanged.connect(
            lambda: self.value.setVisible(self.operator.currentData() not in ("empty", "not_empty")))

    def to_rule(self) -> fe.Rule:
        return fe.Rule(self.column.currentText().strip(), self.operator.currentData(), self.value.text(),
                       self.result.text())


class FormulaStepRow(QFrame):
    def __init__(self, columns: list[str], on_remove, on_move):
        super().__init__()
        self.setObjectName("Card")
        self.columns = columns
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        top, mid = QHBoxLayout(), QHBoxLayout()
        self.number = QLabel("1.")
        self.op = combo(OPS)
        self.mode = QComboBox()
        self.column = _col_box(columns)
        self.column.setToolTip("Pick a column, or type the name of a column an earlier step creates.")
        self.column2 = _col_box(columns)
        if len(columns) > 1:
            self.column2.setCurrentIndex(1)
        self.group = _col_box(columns, blank=True)
        self.group.setToolTip("Restart the running total for every value of this column (optional).")
        up, down, rm = QPushButton("↑"), QPushButton("↓"), QPushButton("✕")
        for b in (up, down, rm):
            b.setFixedWidth(32)
        up.clicked.connect(lambda: on_move(self, -1))
        down.clicked.connect(lambda: on_move(self, 1))
        rm.clicked.connect(lambda: on_remove(self))
        self.target = QLineEdit()
        self.formula = QLineEdit()
        self.formula.setPlaceholderText("e.g. [Price] * [Qty] * (1 + [Tax] / 100)   or   IF([Score] >= 50, \"Pass\", \"Fail\")")
        self.insert_btn = QToolButton()
        self.insert_btn.setText("Insert column ▾")
        self.insert_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        for c in columns:
            menu.addAction(c, lambda c=c: self.formula.insert(f"[{c}]"))
        self.insert_btn.setMenu(menu)
        self.digits = QSpinBox()
        self.digits.setRange(-10, 15)
        self.digits.setValue(2)
        self.digits_label = QLabel("Decimals")
        self.round_pct = QCheckBox("Round to")
        self.round_pct.setChecked(True)
        self.rules_box = QVBoxLayout()
        self.rules: list[RuleRow] = []
        self.add_rule_btn = QPushButton("+ Add rule")
        self.add_rule_btn.clicked.connect(lambda: self.add_rule())
        self.else_value = QLineEdit()
        self.else_value.setPlaceholderText("Otherwise (value or [Column]; empty = leave blank)")
        for w, st in ((self.number, 0), (self.op, 2), (self.mode, 3), (self.column, 3), (self.column2, 3),
                      (self.group, 2)):
            top.addWidget(w, st)
        for b in (up, down, rm):
            top.addWidget(b)
        for w, st in ((self.insert_btn, 0), (self.formula, 5), (self.round_pct, 0), (self.digits_label, 0),
                      (self.digits, 0), (self.target, 2)):
            mid.addWidget(w, st)
        outer.addLayout(top)
        outer.addLayout(mid)
        outer.addLayout(self.rules_box)
        rules_row = QHBoxLayout()
        rules_row.addWidget(self.add_rule_btn)
        rules_row.addWidget(self.else_value, 1)
        self.rules_holder = QWidget()
        self.rules_holder.setLayout(rules_row)
        outer.addWidget(self.rules_holder)
        self.op.currentIndexChanged.connect(self._op_changed)
        self.mode.currentIndexChanged.connect(self._refresh)
        self.round_pct.toggled.connect(self._refresh)
        self._op_changed()

    def add_rule(self) -> RuleRow:
        r = RuleRow(self.columns, self._remove_rule)
        self.rules.append(r)
        self.rules_box.addWidget(r)
        return r

    def _remove_rule(self, r: RuleRow) -> None:
        if len(self.rules) > 1:
            self.rules.remove(r)
            self.rules_box.removeWidget(r)
            r.setParent(None)
            r.deleteLater()

    def _op_changed(self) -> None:
        op = self.op.currentData()
        self.mode.blockSignals(True)
        self.mode.clear()
        for key, label in {"round": ROUND, "percent": PERCENT, "running": RUNNING}.get(op, []):
            self.mode.addItem(label, key)
        self.mode.blockSignals(False)
        if op == "round":
            self.digits.setValue(0)
        elif op == "percent":
            self.digits.setValue(2)
        if op == "condition" and not self.rules:
            self.add_rule()
        self._refresh()

    def _refresh(self) -> None:
        op, mode = self.op.currentData(), self.mode.currentData()
        self.mode.setVisible(op in ("round", "percent", "running"))
        self.column.setVisible(op in ("round", "percent", "running"))
        self.column2.setVisible(op == "percent" and mode != "of_total")
        self.group.setVisible(op == "running")
        self.insert_btn.setVisible(op == "expression")
        self.formula.setVisible(op == "expression")
        self.round_pct.setVisible(op == "percent")
        self.digits.setVisible(op in ("round", "percent"))
        self.digits.setEnabled(op != "percent" or self.round_pct.isChecked())
        self.digits_label.setVisible(op in ("round", "percent"))
        self.digits_label.setText("digits (negative = tens, hundreds)" if op == "round" else "decimals")
        self.rules_holder.setVisible(op == "condition")
        for r in self.rules:
            r.setVisible(op == "condition")
        self.target.setPlaceholderText({
            "expression": "New column name (required)", "condition": "New column name (required)",
            "round": "Result column (empty = change in place)"}.get(op, "Result column (empty = automatic name)"))

    def to_step(self) -> fe.FormulaStep:
        op = self.op.currentData()
        digits = self.digits.value()
        if op == "percent" and not self.round_pct.isChecked():
            digits = -1
        return fe.FormulaStep(
            op=op, target=self.target.text().strip(), formula=self.formula.text(),
            column=self.column.currentText().strip() if op in ("round", "percent", "running") else "",
            column2=self.column2.currentText().strip() if op == "percent" else "",
            mode=self.mode.currentData() or "", digits=digits,
            group_by=self.group.currentText().strip() if op == "running" else "",
            rules=[r.to_rule() for r in self.rules] if op == "condition" else [],
            else_value=self.else_value.text() if op == "condition" else "")


class FormulaView(TableOpView):
    ENGINE = fe
    OPERATION = "formula_ops"
    ACTION = "Calculate"
    PROMPT = "Drop the Excel or CSV file to calculate on"
    DETAIL_TAB = "Changed cells and problems"
    STAT_COLS = [("step", "Step"), ("result", "Result"), ("formula", "Formula / mode"),
                 ("changed", "Cells changed / filled"), ("problems", "Problems"), ("examples", "Examples")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Formula Operations",
                         "Calculated columns, conditional values, rounding, percentages and running totals.")

    def build_options(self) -> QWidget:
        self.rows: list[FormulaStepRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add step")
        add.clicked.connect(lambda: self.add_row())
        self.on_error = combo([("blank", "Give an empty result (and list them)"), ("stop", "Do not create the file")])
        row = QHBoxLayout()
        row.addWidget(QLabel("Values that cannot be calculated (text, division by zero)"))
        row.addWidget(self.on_error, 1)
        card.body.addWidget(QLabel("Steps (each step sees the columns created by the steps before it)"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addLayout(row)
        return card

    def add_row(self, op: str | None = None, column: str | None = None) -> FormulaStepRow:
        row = FormulaStepRow(self.columns, self._remove_row, self._move_row)
        if op:
            row.op.setCurrentIndex(max(0, row.op.findData(op)))
        if column:
            row.column.setCurrentText(column)
        self.rows.append(row)
        self.rows_box.addWidget(row)
        self._renumber()
        return row

    def _renumber(self) -> None:
        for i, r in enumerate(self.rows, 1):
            r.number.setText(f"{i}.")

    def _remove_row(self, row: FormulaStepRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify("Keep at least one step.", "warning")
            return
        self._drop(row)
        self._renumber()

    def _move_row(self, row: FormulaStepRow, delta: int) -> None:
        i = self.rows.index(row)
        j = i + delta
        if not 0 <= j < len(self.rows):
            return
        self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
        for r in self.rows:
            self.rows_box.removeWidget(r)
        for r in self.rows:
            self.rows_box.addWidget(r)
        self._renumber()

    def _drop(self, row: FormulaStepRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> fe.FormulaOptions:
        if not self.rows:
            raise ValueError("Add at least one step.")
        return fe.FormulaOptions(steps=[r.to_step() for r in self.rows], on_error=self.on_error.currentData())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
