"""Data Standardization: make names, codes and formats consistent."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from core import standard_engine as se
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

KINDS = [("mapping", "Replace variants with a standard value"), ("cluster", "Unify spellings (most common wins)"),
         ("name", "Tidy names (Title Case)"), ("code", "Tidy codes (upper case, padded)"),
         ("phone", "Tidy phone numbers (+country code)"), ("email", "Tidy e-mail addresses"),
         ("spaces", "Clean spaces, dashes and quotes")]


class StdRow(QFrame):
    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        self.setObjectName("Card")
        self.mapping_file = ""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        top, mid = QHBoxLayout(), QHBoxLayout()
        self.kind = combo(KINDS)
        self.column = QComboBox()
        self.column.setEditable(True)
        self.column.addItems(columns)
        self.target = QLineEdit()
        self.target.setPlaceholderText("Result column (empty = change in place)")
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        top.addWidget(self.kind, 3)
        top.addWidget(self.column, 3)
        top.addWidget(self.target, 3)
        top.addWidget(rm)
        self.mapping = QPlainTextEdit()
        self.mapping.setPlaceholderText("One rule per line:\nUAE; U.A.E.; United Arab Emirates = AE\nuk; u.k. = GB")
        self.mapping.setMaximumHeight(80)
        self.file_btn = QPushButton("Mapping file…")
        self.file_btn.clicked.connect(self._pick_file)
        self.file_label = QLabel("")
        self.strip = QCheckBox("Remove spaces and punctuation")
        self.strip.setChecked(True)
        self.width = QSpinBox()
        self.width.setRange(0, 100)
        self.width_label = QLabel("Pad to width (0 = no padding)")
        self.pad = QLineEdit("0")
        self.pad.setMaxLength(1)
        self.pad.setFixedWidth(30)
        self.cc_label = QLabel("Country code")
        self.cc = QLineEdit()
        self.cc.setPlaceholderText("e.g. 971")
        for w in (self.mapping, self.file_btn, self.file_label, self.strip, self.width_label, self.width, self.pad,
                  self.cc_label, self.cc):
            mid.addWidget(w, 1 if w is self.mapping else 0)
        outer.addLayout(top)
        outer.addLayout(mid)
        self.kind.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Mapping file (two columns: variant, standard)", "",
                                              "Spreadsheets (*.xlsx *.xlsm *.xls *.csv *.tsv *.txt)")
        if path:
            self.mapping_file = path
            self.file_label.setText(path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])

    def _refresh(self) -> None:
        k = self.kind.currentData()
        for w in (self.mapping, self.file_btn, self.file_label):
            w.setVisible(k == "mapping")
        self.strip.setVisible(k == "code")
        for w in (self.width_label, self.width, self.pad):
            w.setVisible(k == "code")
        self.cc_label.setVisible(k == "phone")
        self.cc.setVisible(k == "phone")

    def to_step(self) -> se.StdStep:
        k = self.kind.currentData()
        return se.StdStep(kind=k, column=self.column.currentText().strip(), target=self.target.text().strip(),
                          mapping=self.mapping.toPlainText() if k == "mapping" else "",
                          mapping_file=self.mapping_file if k == "mapping" else "",
                          strip_separators=self.strip.isChecked(), width=self.width.value(),
                          pad_char=self.pad.text() or "0", country_code=self.cc.text().strip())


class StandardView(TableOpView):
    ENGINE = se
    OPERATION = "data_standardization"
    ACTION = "Standardise"
    PROMPT = "Drop the Excel or CSV file to standardise"
    DETAIL_TAB = "Changed cells"
    STAT_COLS = [("step", "Step"), ("result", "Result"), ("changed", "Cells changed"),
                 ("distinct", "Different changes"), ("example", "Example")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Data Standardization",
                         "Make names, codes, phone numbers and spellings consistent across a worksheet.")

    def build_options(self) -> QWidget:
        self.rows: list[StdRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add step")
        add.clicked.connect(lambda: self.add_row())
        card.body.addWidget(QLabel("Steps (empty cells stay empty)"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        return card

    def add_row(self, kind: str | None = None, column: str | None = None) -> StdRow:
        row = StdRow(self.columns, self._remove_row)
        if kind:
            row.kind.setCurrentIndex(max(0, row.kind.findData(kind)))
        if column:
            row.column.setCurrentText(column)
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def _remove_row(self, row: StdRow) -> None:
        if len(self.rows) > 1:
            self._drop(row)

    def _drop(self, row: StdRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> se.StandardOptions:
        return se.StandardOptions(steps=[r.to_step() for r in self.rows])

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
