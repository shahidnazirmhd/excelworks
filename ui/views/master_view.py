"""Master Data Comparison: check values against a master list kept in another file."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core import master_engine as me
from ui.components.card import Card
from ui.components.side_file import SideFileBox
from ui.views.table_op_view import TableOpView, combo

OUTPUTS = [("flag", "All rows, with a check column for each pair"), ("valid", "Only rows where every value is in the master list"),
           ("invalid", "Only rows with a value that is NOT in the master list")]


class CheckRow(QWidget):
    def __init__(self, main_cols: list[str], master_cols: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.main = QComboBox()
        self.main.addItems(main_cols)
        self.master = QComboBox()
        self.master.addItems(master_cols)
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        for w, st in ((QLabel("Column"), 0), (self.main, 1), (QLabel("must exist in master column"), 0),
                      (self.master, 1), (rm, 0)):
            lay.addWidget(w, st)

    def set_master_columns(self, cols: list[str]) -> None:
        cur = self.master.currentText()
        self.master.clear()
        self.master.addItems(cols)
        if cur in cols:
            self.master.setCurrentText(cur)

    def to_check(self) -> me.Check:
        return me.Check(self.main.currentText(), self.master.currentText())


class MasterView(TableOpView):
    ENGINE = me
    OPERATION = "master_data"
    ACTION = "Compare"
    PROMPT = "Drop the Excel or CSV file you want to check"
    DETAIL_TAB = "Values not in master"
    STAT_COLS = [("column", "Column"), ("master", "Master column"), ("values_checked", "Values checked"),
                 ("distinct_missing", "Different values missing"), ("rows_missing", "Rows affected"),
                 ("example", "Example")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Master Data Comparison",
                         "Check that values exist in a master list (customers, products, codes…) kept in another file.")

    def build_options(self) -> QWidget:
        self.rows: list[CheckRow] = []
        card = Card()
        self.master_box = SideFileBox(self, "Choose the master list file…", "Choose the master list file")
        self.master_box.columns_ready.connect(self._master_columns)
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add check")
        add.clicked.connect(lambda: self.add_row())
        self.output = combo(OUTPUTS)
        self.ignore_case = QCheckBox("Ignore capital letters and spaces around values")
        self.ignore_case.setChecked(True)
        self.suggest = QCheckBox("Suggest the closest master value for values that are not found")
        self.suggest.setChecked(True)
        self.unused = QCheckBox("Also list master values that no row uses")
        form = QFormLayout()
        form.addRow("Result", self.output)
        card.body.addWidget(QLabel("Master list file"))
        card.body.addWidget(self.master_box)
        card.body.addWidget(QLabel("Checks"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        card.body.addLayout(form)
        for c in (self.ignore_case, self.suggest, self.unused):
            card.body.addWidget(c)
        return card

    def _master_columns(self, cols: list[str]) -> None:
        for r in self.rows:
            r.set_master_columns(cols)

    def add_row(self, main: str | None = None, master: str | None = None) -> CheckRow:
        row = CheckRow(self.columns, self.master_box.columns, self._remove_row)
        if main and main in self.columns:
            row.main.setCurrentText(main)
        if master and master in self.master_box.columns:
            row.master.setCurrentText(master)
        self.rows.append(row)
        self.rows_box.addWidget(row)
        return row

    def _remove_row(self, row: CheckRow) -> None:
        if len(self.rows) > 1:
            self._drop(row)

    def _drop(self, row: CheckRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> me.MasterOptions:
        if not self.master_box.path:
            raise ValueError("Choose the master list file.")
        return me.MasterOptions(lookup_file=self.master_box.path, lookup_sheet=self.master_box.sheet_name(),
                                lookup_has_header=self.master_box.header.isChecked(),
                                checks=[r.to_check() for r in self.rows], ignore_case=self.ignore_case.isChecked(),
                                trim=self.ignore_case.isChecked(), suggest=self.suggest.isChecked(),
                                list_unused=self.unused.isChecked(), output=self.output.currentData())

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.master_box.clear()
