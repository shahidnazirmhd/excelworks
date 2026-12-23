"""Lookup and Join: bring columns from a second worksheet into the main worksheet by matching keys."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from core import lookup_engine as le
from core.excel_reader import list_sheets
from ui.components.card import Card
from ui.components.checklist import CheckList
from ui.views.table_op_view import TableOpView, combo, peek_columns_with_header

JOINS = [("left", "Keep every main row and add the matching lookup columns (VLOOKUP)"),
         ("inner", "Keep only main rows that were found"),
         ("full", "Keep every main row and add lookup rows that matched nothing"),
         ("anti", "Keep only main rows that were NOT found")]
DUPS = [("first", "Use the first matching lookup row"), ("last", "Use the last matching lookup row"),
        ("all", "Keep every match (one result row for each)"), ("error", "Stop and tell me")]


class KeyRow(QWidget):
    def __init__(self, main_cols: list[str], lookup_cols: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.main = QComboBox()
        self.main.addItems(main_cols)
        self.lookup = QComboBox()
        self.lookup.addItems(lookup_cols)
        rm = QPushButton("✕")
        rm.setFixedWidth(32)
        rm.clicked.connect(lambda: on_remove(self))
        lay.addWidget(QLabel("Main column"))
        lay.addWidget(self.main, 1)
        lay.addWidget(QLabel("matches lookup column"))
        lay.addWidget(self.lookup, 1)
        lay.addWidget(rm)

    def set_lookup_columns(self, cols: list[str]) -> None:
        cur = self.lookup.currentText()
        self.lookup.clear()
        self.lookup.addItems(cols)
        if cur in cols:
            self.lookup.setCurrentText(cur)

    def to_pair(self) -> le.KeyPair:
        return le.KeyPair(self.main.currentText(), self.lookup.currentText())


def _peek(path: str, sheet: str | None, header: bool):
    sheets = [s.name for s in list_sheets(path)]
    chosen = sheet if sheet in sheets else sheets[0]
    return sheets, chosen, peek_columns_with_header(path, chosen, header)


class LookupView(TableOpView):
    ENGINE = le
    OPERATION = "lookup_join"
    ACTION = "Join"
    PROMPT = "Drop the MAIN Excel or CSV file (the one you want to add columns to)"
    DETAIL_TAB = "Main rows not found"
    STAT_COLS = [("item", "Item"), ("value", "Count"), ("note", "Note")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Lookup and Join",
                         "Bring columns from a second file into your main file by matching key columns.")

    def build_options(self) -> QWidget:
        self.lookup_path = ""
        self.lookup_columns: list[str] = []
        self.key_rows: list[KeyRow] = []
        card = Card()
        self.lookup_edit = QLineEdit()
        self.lookup_edit.setReadOnly(True)
        self.lookup_edit.setPlaceholderText("Choose the lookup file…")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_lookup)
        row = QHBoxLayout()
        row.addWidget(self.lookup_edit, 1)
        row.addWidget(browse)
        self.lookup_sheet = QComboBox()
        self.lookup_sheet.currentIndexChanged.connect(self._lookup_sheet_changed)
        self.lookup_header = QCheckBox("First row of the lookup sheet contains column headers")
        self.lookup_header.setChecked(True)
        self.lookup_header.toggled.connect(self._lookup_sheet_changed)
        self.keys_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.keys_box)
        add_key = QPushButton("+ Add key pair")
        add_key.clicked.connect(lambda: self.add_key())
        self.bring = CheckList(120)
        self.join_type = combo(JOINS)
        self.duplicates = combo(DUPS)
        self.ignore_case = QCheckBox("Ignore capital letters and spaces around keys")
        self.ignore_case.setChecked(True)
        self.status = QCheckBox("Add a 'Lookup status' column (Found / Not found)")
        self.suffix = QLineEdit(" (lookup)")
        form = QFormLayout()
        form.addRow("Join type", self.join_type)
        form.addRow("Lookup key appears more than once", self.duplicates)
        form.addRow("Suffix for a brought column whose name already exists", self.suffix)
        card.body.addWidget(QLabel("Lookup file"))
        card.body.addLayout(row)
        card.body.addWidget(self.lookup_sheet)
        card.body.addWidget(self.lookup_header)
        card.body.addWidget(QLabel("Key columns (all pairs must match)"))
        card.body.addWidget(holder)
        card.body.addWidget(add_key)
        card.body.addWidget(QLabel("Lookup columns to bring in (none ticked = all except the keys)"))
        card.body.addWidget(self.bring)
        card.body.addLayout(form)
        card.body.addWidget(self.ignore_case)
        card.body.addWidget(self.status)
        return card

    # ---- lookup source
    def _browse_lookup(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose the lookup file", self.lookup_path or "",
                                              "Spreadsheets (*.xlsx *.xlsm *.xls *.csv *.tsv *.txt)")
        if path:
            self.set_lookup(path)

    def set_lookup(self, path: str) -> None:
        self.run_background(_peek, path, None, self.lookup_header.isChecked(), plain=True, text="Reading lookup file…",
                            on_done=lambda r, p=path: self._lookup_ready(p, *r))

    def _lookup_ready(self, path: str, sheets: list[str], chosen: str, cols: list[str]) -> None:
        self.lookup_path = path
        self.lookup_edit.setText(path)
        self.lookup_sheet.blockSignals(True)
        self.lookup_sheet.clear()
        self.lookup_sheet.addItems(sheets)
        self.lookup_sheet.setCurrentText(chosen)
        self.lookup_sheet.blockSignals(False)
        self._set_lookup_columns(cols)

    def _lookup_sheet_changed(self, *_a) -> None:
        if not self.lookup_path or not self.lookup_sheet.count():
            return
        path, sheet = self.lookup_path, self.lookup_sheet.currentText()
        self.run_background(_peek, path, sheet, self.lookup_header.isChecked(), plain=True, text="Reading columns…",
                            on_done=lambda r: self._set_lookup_columns(r[2]))

    def _set_lookup_columns(self, cols: list[str]) -> None:
        self.lookup_columns = [str(c) for c in cols]
        self.bring.set_items(self.lookup_columns, [])
        for r in self.key_rows:
            r.set_lookup_columns(self.lookup_columns)

    # ---- keys
    def add_key(self, main: str | None = None, lookup: str | None = None) -> KeyRow:
        row = KeyRow(self.columns, self.lookup_columns, self._remove_key)
        if main and main in self.columns:
            row.main.setCurrentText(main)
        if lookup and lookup in self.lookup_columns:
            row.lookup.setCurrentText(lookup)
        self.key_rows.append(row)
        self.keys_box.addWidget(row)
        return row

    def _remove_key(self, row: KeyRow) -> None:
        if len(self.key_rows) > 1:
            self._drop_key(row)

    def _drop_key(self, row: KeyRow) -> None:
        self.key_rows.remove(row)
        self.keys_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.key_rows):
            self._drop_key(r)
        self.add_key()

    # ---- hooks
    def make_options(self) -> le.LookupOptions:
        if not self.lookup_path:
            raise ValueError("Choose the lookup file.")
        return le.LookupOptions(
            lookup_file=self.lookup_path, lookup_sheet=self.lookup_sheet.currentText() or None,
            lookup_has_header=self.lookup_header.isChecked(), keys=[r.to_pair() for r in self.key_rows],
            bring=self.bring.checked(), join_type=self.join_type.currentData(),
            duplicates=self.duplicates.currentData(), ignore_case=self.ignore_case.isChecked(),
            trim=self.ignore_case.isChecked(), suffix=self.suffix.text() or " (lookup)",
            status_column=self.status.isChecked())

    def reset_options(self) -> None:
        for r in list(self.key_rows):
            self._drop_key(r)
        self.lookup_path = ""
        self.lookup_columns = []
        self.lookup_edit.clear()
        self.lookup_sheet.clear()
        self.bring.clear()
