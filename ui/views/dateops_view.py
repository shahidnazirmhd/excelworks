"""Date Transformation: reformat dates, extract parts, add or subtract time, and calculate differences."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from core import dateops_engine as de
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

OPS = [("format", "Reformat as text"), ("extract", "Extract a part"), ("add", "Add or subtract time"),
       ("diff", "Difference between dates")]
FORMATS = [("%Y-%m-%d", "2024-03-31"), ("%d/%m/%Y", "31/03/2024"), ("%m/%d/%Y", "03/31/2024"),
           ("%d-%b-%Y", "31-Mar-2024"), ("%B %d, %Y", "March 31, 2024"), ("%d.%m.%Y", "31.03.2024"),
           ("%Y-%m-%d %H:%M", "2024-03-31 14:30"), ("%b %Y", "Mar 2024"), ("%Y%m%d", "20240331"),
           ("", "Other layout…")]
PARTS = [("year", "Year"), ("month", "Month number"), ("month_name", "Month name"), ("day", "Day of month"),
         ("weekday", "Weekday number (Mon = 1)"), ("weekday_name", "Weekday name"), ("quarter", "Quarter"),
         ("year_quarter", "Year and quarter (2024-Q1)"), ("year_month", "Year and month (2024-03)"),
         ("week", "ISO week number"), ("day_of_year", "Day of year"), ("hour", "Hour"), ("minute", "Minute")]
UNITS = [("days", "days"), ("weeks", "weeks"), ("months", "months"), ("years", "years"), ("hours", "hours"),
         ("minutes", "minutes")]


class DateStepRow(QFrame):
    def __init__(self, columns: list[str], on_remove, on_move):
        super().__init__()
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        top, mid = QHBoxLayout(), QHBoxLayout()
        self.number = QLabel("1.")
        self.op = combo(OPS)
        self.column = QComboBox()
        self.column.setEditable(True)
        self.column.addItems(columns)
        self.column.setToolTip("Pick a column, or type the name of a column an earlier step creates.")
        self.column2 = QComboBox()
        self.column2.setEditable(True)
        self.column2.addItems(columns)
        if len(columns) > 1:
            self.column2.setCurrentIndex(1)
        self.today = QCheckBox("Up to today")
        self.fmt = combo(FORMATS)
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("e.g. %d/%m/%Y %H:%M")
        self.part = combo(PARTS)
        self.amount = QSpinBox()
        self.amount.setRange(-100000, 100000)
        self.amount.setValue(1)
        self.unit = combo(UNITS)
        self.label1 = QLabel("")
        up, down, rm = QPushButton("↑"), QPushButton("↓"), QPushButton("✕")
        for b in (up, down, rm):
            b.setFixedWidth(32)
        up.clicked.connect(lambda: on_move(self, -1))
        down.clicked.connect(lambda: on_move(self, 1))
        rm.clicked.connect(lambda: on_remove(self))
        self.target = QLineEdit()
        for w, stretch in ((self.number, 0), (self.op, 2), (self.column, 3)):
            top.addWidget(w, stretch)
        top.addWidget(self.label1)
        top.addWidget(self.column2, 3)
        top.addWidget(self.today)
        for b in (up, down, rm):
            top.addWidget(b)
        for w in (self.fmt, self.custom, self.part, self.amount, self.unit, self.target):
            mid.addWidget(w, 1 if isinstance(w, (QLineEdit, QComboBox)) else 0)
        outer.addLayout(top)
        outer.addLayout(mid)
        self.op.currentIndexChanged.connect(self._refresh)
        self.fmt.currentIndexChanged.connect(self._refresh)
        self.today.toggled.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        op = self.op.currentData()
        self.fmt.setVisible(op == "format")
        self.custom.setVisible(op == "format" and self.fmt.currentData() == "")
        self.part.setVisible(op == "extract")
        self.amount.setVisible(op == "add")
        self.unit.setVisible(op in ("add", "diff"))
        self.label1.setVisible(op == "diff")
        self.label1.setText("to")
        self.column2.setVisible(op == "diff" and not self.today.isChecked())
        self.today.setVisible(op == "diff")
        self.target.setPlaceholderText("Result column (empty = change in place)" if op in ("format", "add")
                                       else "Result column (empty = automatic name)")

    def to_step(self) -> de.DateStep:
        op = self.op.currentData()
        fmt = self.fmt.currentData() or self.custom.text().strip()
        return de.DateStep(op=op, column=self.column.currentText().strip(),
                           column2=self.column2.currentText().strip() if op == "diff" else "",
                           target=self.target.text().strip(), part=self.part.currentData(), format=fmt,
                           amount=self.amount.value(), unit=self.unit.currentData(),
                           use_today=op == "diff" and self.today.isChecked())


class DateOpsView(TableOpView):
    ENGINE = de
    OPERATION = "date_transform"
    ACTION = "Transform"
    PROMPT = "Drop the Excel or CSV file whose dates you want to transform"
    DETAIL_TAB = "Changed cells and problems"
    STAT_COLS = [("step", "Step"), ("column", "Column"), ("result", "Result"), ("changed", "Cells changed / filled"),
                 ("problems", "Not dates"), ("examples", "Examples")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Date Transformation",
                         "Reformat dates, extract year/month/weekday…, add or subtract time and measure differences.")

    def build_options(self) -> QWidget:
        self.rows: list[DateStepRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add step")
        add.clicked.connect(lambda: self.add_row())
        form = QFormLayout()
        self.input_format = QLineEdit()
        self.input_format.setPlaceholderText("Leave empty to recognise common layouts, or e.g. %d/%m/%Y")
        self.day_first = QCheckBox("03/04/2024 means 3 April (day first)")
        self.day_first.setChecked(True)
        self.on_error = combo([("blank", "Give an empty result (and list them)"), ("stop", "Do not create the file")])
        form.addRow("Date layout in the file", self.input_format)
        form.addRow("", self.day_first)
        form.addRow("Values that are not dates", self.on_error)
        card.body.addWidget(QLabel("Steps (each step sees the result of the one before)"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addLayout(form)
        return card

    def add_row(self, op: str | None = None, column: str | None = None) -> DateStepRow:
        row = DateStepRow(self.columns, self._remove_row, self._move_row)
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

    def _remove_row(self, row: DateStepRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify("Keep at least one step.", "warning")
            return
        self._drop(row)
        self._renumber()

    def _move_row(self, row: DateStepRow, delta: int) -> None:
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

    def _drop(self, row: DateStepRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> de.DateOpsOptions:
        if not self.rows:
            raise ValueError("Add at least one step.")
        return de.DateOpsOptions(steps=[r.to_step() for r in self.rows], input_format=self.input_format.text().strip(),
                                 day_first=self.day_first.isChecked(), on_error=self.on_error.currentData())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
