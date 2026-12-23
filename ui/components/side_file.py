"""A second-file picker (file, worksheet, header row) that reports the file's columns; used by screens that compare or
look up against another workbook (Master Data Comparison, Standardization mapping file)."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout,
                               QWidget)

from core.excel_reader import list_sheets
from ui.views.table_op_view import peek_columns_with_header


def peek(path: str, sheet: str | None, header: bool):
    sheets = [s.name for s in list_sheets(path)]
    chosen = sheet if sheet in sheets else sheets[0]
    return sheets, chosen, peek_columns_with_header(path, chosen, header)


class SideFileBox(QWidget):
    columns_ready = Signal(list)

    def __init__(self, view, placeholder: str = "Choose the file…", title: str = "Choose a file"):
        super().__init__()
        self.view = view
        self.title = title
        self.path = ""
        self.columns: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.edit.setReadOnly(True)
        self.edit.setPlaceholderText(placeholder)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(browse)
        self.sheet = QComboBox()
        self.sheet.currentIndexChanged.connect(self._reload)
        self.header = QCheckBox("First row contains column headers")
        self.header.setChecked(True)
        self.header.toggled.connect(self._reload)
        lay.addLayout(row)
        lay.addWidget(self.sheet)
        lay.addWidget(self.header)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.title, self.path or "",
                                              "Spreadsheets (*.xlsx *.xlsm *.xls *.csv *.tsv *.txt)")
        if path:
            self.set_file(path)

    def set_file(self, path: str) -> None:
        self.view.run_background(peek, path, None, self.header.isChecked(), plain=True, text="Reading the file…",
                                 on_done=lambda r, p=path: self._ready(p, *r))

    def _ready(self, path: str, sheets: list[str], chosen: str, cols: list[str]) -> None:
        self.path = path
        self.edit.setText(path)
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItems(sheets)
        self.sheet.setCurrentText(chosen)
        self.sheet.blockSignals(False)
        self._set_columns(cols)

    def _reload(self, *_a) -> None:
        if self.path and self.sheet.count():
            self.view.run_background(peek, self.path, self.sheet.currentText(), self.header.isChecked(), plain=True,
                                     text="Reading columns…", on_done=lambda r: self._set_columns(r[2]))

    def _set_columns(self, cols: list[str]) -> None:
        self.columns = [str(c) for c in cols]
        self.columns_ready.emit(self.columns)

    def clear(self) -> None:
        self.path = ""
        self.columns = []
        self.edit.clear()
        self.sheet.clear()

    def sheet_name(self) -> str | None:
        return self.sheet.currentText() or None
