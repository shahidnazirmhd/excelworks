"""Partial Key Lookup and Join: find each main key inside the text of a lookup column and join those rows."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QWidget)

from core import partial_lookup_engine as pe
from core.excel_reader import list_sheets
from ui.components.card import Card
from ui.components.checklist import CheckList
from ui.views.table_op_view import TableOpView, combo, peek_columns_with_header

JOINS = [("left", "Keep every main row and add the matching lookup columns"),
         ("inner", "Keep only main rows that were found"),
         ("anti", "Keep only main rows that were NOT found")]
DUPS = [("first", "Use the first lookup row that contains the key"),
        ("last", "Use the last lookup row that contains the key"),
        ("all", "Keep every match (one result row for each)"), ("error", "Stop and tell me")]


def _peek(path: str, sheet: str | None, header: bool):
    sheets = [s.name for s in list_sheets(path)]
    chosen = sheet if sheet in sheets else sheets[0]
    return sheets, chosen, peek_columns_with_header(path, chosen, header)


class PartialLookupView(TableOpView):
    ENGINE = pe
    OPERATION = "partial_lookup"
    ACTION = "Join"
    PROMPT = "Drop the MAIN Excel or CSV file (the one with the keys)"
    DETAIL_TAB = "Not found"
    STAT_COLS = [("item", "Item"), ("value", "Count"), ("note", "Note")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Partial Key Lookup and Join",
                         "Find each key inside longer text in a second file and join the matching rows.")

    def build_options(self) -> QWidget:
        self.lookup_path = ""
        self.lookup_columns: list[str] = []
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
        self.main_key = QComboBox()
        self.search_col = QComboBox()
        self.bring = CheckList(120)
        self.join_type = combo(JOINS)
        self.duplicates = combo(DUPS)
        self.min_len = QSpinBox()
        self.min_len.setRange(1, 50)
        self.min_len.setValue(1)
        self.min_len.setToolTip("Keys shorter than this are not searched. Raise it if short keys such as 1 or 7 "
                                "would match too many rows.")
        self.ignore_case = QCheckBox("Ignore capital letters and spaces around keys")
        self.ignore_case.setChecked(True)
        self.status = QCheckBox("Add a 'Lookup status' column (Found / Not found)")
        self.suffix = QLineEdit(" (lookup)")
        keys = QFormLayout()
        keys.addRow("Main key column (the value to look for)", self.main_key)
        keys.addRow("Lookup column to search in (text that contains the key)", self.search_col)
        form = QFormLayout()
        form.addRow("Join type", self.join_type)
        form.addRow("Key found in more than one lookup row", self.duplicates)
        form.addRow("Shortest key to search for (characters)", self.min_len)
        form.addRow("Suffix for a brought column whose name already exists", self.suffix)
        note = QLabel("A key matches only as a whole: 1245 is found in “Order 1245 by Ahmed” and “ORD-1245”, "
                      "but not in 12450, 91245 or A1245.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        card.body.addWidget(QLabel("Lookup file"))
        card.body.addLayout(row)
        card.body.addWidget(self.lookup_sheet)
        card.body.addWidget(self.lookup_header)
        card.body.addLayout(keys)
        card.body.addWidget(note)
        card.body.addWidget(QLabel("Lookup columns to bring in (none ticked = all)"))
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
        self.run_background(_peek, self.lookup_path, self.lookup_sheet.currentText(), self.lookup_header.isChecked(),
                            plain=True, text="Reading columns…",
                            on_done=lambda r: self._set_lookup_columns(r[2]))

    def _set_lookup_columns(self, cols: list[str]) -> None:
        self.lookup_columns = [str(c) for c in cols]
        current = self.search_col.currentText()
        self.search_col.clear()
        self.search_col.addItems(self.lookup_columns)
        if current in self.lookup_columns:
            self.search_col.setCurrentText(current)
        self.bring.set_items(self.lookup_columns, [])

    def columns_changed(self, columns: list[str]) -> None:
        current = self.main_key.currentText()
        self.main_key.clear()
        self.main_key.addItems(columns)
        if current in columns:
            self.main_key.setCurrentText(current)

    # ---- hooks
    def make_options(self) -> pe.PartialLookupOptions:
        if not self.lookup_path:
            raise ValueError("Choose the lookup file.")
        return pe.PartialLookupOptions(
            lookup_file=self.lookup_path, lookup_sheet=self.lookup_sheet.currentText() or None,
            lookup_has_header=self.lookup_header.isChecked(), main_key=self.main_key.currentText(),
            search_column=self.search_col.currentText(), bring=self.bring.checked(),
            join_type=self.join_type.currentData(), duplicates=self.duplicates.currentData(),
            ignore_case=self.ignore_case.isChecked(), trim=self.ignore_case.isChecked(),
            min_key_length=self.min_len.value(), suffix=self.suffix.text() or " (lookup)",
            status_column=self.status.isChecked())

    def reset_options(self) -> None:
        self.lookup_path = ""
        self.lookup_columns = []
        self.lookup_edit.clear()
        self.lookup_sheet.clear()
        self.search_col.clear()
        self.bring.clear()
