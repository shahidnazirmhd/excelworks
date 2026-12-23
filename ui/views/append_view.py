"""Append Data: pick a base file, add the files to append, configure, preview, write a new file."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QVBoxLayout, QWidget)

from core import append_engine as ae
from ui.components.card import Card
from ui.components.file_drop import FileDropZone
from ui.views.table_op_view import TableOpView, combo

SHEET_MODES = [("first", "First worksheet of each file"), ("all", "All worksheets of each file"),
               ("names", "Worksheets with these names")]
MATCH = [("name", "Same column name (ignores case and extra spaces)"), ("position", "Same column position")]
EXTRA = [("drop", "Leave them out (and tell me)"), ("add", "Add them as new columns on the right"),
         ("stop", "Stop with an error")]


class AppendView(TableOpView):
    ENGINE = ae
    OPERATION = "append_data"
    ACTION = "Append"
    AUTO_ADVANCE = False
    STAT_COLS = [("source", "File / worksheet"), ("rows", "Rows"), ("appended", "Appended"),
                 ("skipped", "Skipped duplicates"), ("note", "Note")]

    def __init__(self, ctx, host):
        self.append_files: list[str] = []
        super().__init__(ctx, host, "Append Data",
                         "Add the rows of other files below a base worksheet and save the result as a new file.")

    # ------------------------------------------------------------------ select
    def _build_select(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.drop = FileDropZone("1. Drop the BASE file (the rows stay on top)")
        self.drop.files_selected.connect(self._files_chosen)
        self.drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_label = QLabel("No base file selected")
        self.file_label.setObjectName("Muted")
        self.append_drop = FileDropZone("2. Drop the files to append (several allowed)")
        self.append_drop.files_selected.connect(self.add_files)
        self.append_drop.files_rejected.connect(
            lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.count_label = QLabel("No files to append")
        self.count_label.setObjectName("Muted")
        row = QHBoxLayout()
        for text, slot in (("Move up", lambda: self._move(-1)), ("Move down", lambda: self._move(1)),
                           ("Remove selected", self._remove_selected), ("Clear list", self.clear_files)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addWidget(self.drop)
        lay.addWidget(self.file_label)
        lay.addWidget(self.append_drop)
        lay.addWidget(QLabel("Files are appended in this order:"))
        lay.addWidget(self.file_list, 1)
        lay.addLayout(row)
        lay.addWidget(self.count_label)
        self.add_page(page, 0)

    def ready_to_configure(self) -> bool:
        return bool(self.source) and bool(self.append_files) and bool(self.columns)

    def add_files(self, paths: list[str]) -> None:
        known = {p.lower() for p in self.append_files}
        added = []
        for p in paths:
            if p.lower() not in known and not p.lower().endswith(".zip"):
                added.append(p)
                known.add(p.lower())
        if len(added) < len(paths):
            self.host.notify("ZIP archives and files already in the list were ignored.", "info")
        self.append_files += added
        if added:
            self.host.register_files(added)
        self._refresh_list()

    def _refresh_list(self) -> None:
        self.file_list.clear()
        self.file_list.addItems([f"{i}.  {Path(p).name}      ({Path(p).parent})"
                                 for i, p in enumerate(self.append_files, 1)])
        self.count_label.setText(f"{len(self.append_files)} file(s) to append" if self.append_files
                                 else "No files to append")
        self.update_nav()

    def _remove_selected(self) -> None:
        rows = {self.file_list.row(i) for i in self.file_list.selectedItems()}
        self.append_files = [p for i, p in enumerate(self.append_files) if i not in rows]
        self._refresh_list()

    def clear_files(self) -> None:
        self.append_files = []
        self._refresh_list()

    def _move(self, delta: int) -> None:
        rows = sorted(self.file_list.row(i) for i in self.file_list.selectedItems())
        if len(rows) != 1:
            return
        r, t = rows[0], rows[0] + delta
        if 0 <= t < len(self.append_files):
            self.append_files[r], self.append_files[t] = self.append_files[t], self.append_files[r]
            self._refresh_list()
            self.file_list.setCurrentRow(t)

    def _files_chosen(self, paths: list[str]) -> None:
        self.columns = []
        super()._files_chosen(paths[:1])

    def _source_ready(self, path: str, sheets) -> None:
        super()._source_ready(path, sheets)
        self.file_label.setText(f"Base: {path}  —  {len(sheets)} worksheet(s)")

    # ------------------------------------------------------------------ options
    def build_options(self) -> QWidget:
        card = Card()
        form = QFormLayout()
        self.sheet_mode = combo(SHEET_MODES)
        self.sheet_names = QLineEdit()
        self.sheet_names.setPlaceholderText("e.g. Sales, Data   (separate names with commas)")
        self.match = combo(MATCH)
        self.extra = combo(EXTRA)
        self.skip_dups = QCheckBox("Leave out appended rows that are already in the base (identical rows)")
        self.add_source = QCheckBox("Add a column showing where each row came from")
        self.source_name = QLineEdit("Source")
        self.skip_bad = QCheckBox("Skip unreadable files and report them instead of stopping")
        self.sheet_mode.currentIndexChanged.connect(self._mode_changed)
        self.add_source.toggled.connect(self._mode_changed)
        form.addRow("Read from appended files", self.sheet_mode)
        form.addRow("Worksheet names", self.sheet_names)
        form.addRow("Match columns by", self.match)
        form.addRow("Columns the base lacks", self.extra)
        form.addRow("", self.skip_dups)
        form.addRow("", self.add_source)
        form.addRow("Source column name", self.source_name)
        form.addRow("", self.skip_bad)
        card.body.addLayout(form)
        self._mode_changed()
        return card

    def _mode_changed(self) -> None:
        self.sheet_names.setEnabled(self.sheet_mode.currentData() == "names")
        self.source_name.setEnabled(self.add_source.isChecked())

    def make_options(self) -> ae.AppendOptions:
        if not self.append_files:
            raise ValueError("Add at least one file to append.")
        return ae.AppendOptions(
            append_files=list(self.append_files), append_sheets=self.sheet_mode.currentData(),
            append_sheet_names=[n.strip() for n in self.sheet_names.text().split(",") if n.strip()],
            match=self.match.currentData(), extra_columns=self.extra.currentData(),
            skip_duplicates=self.skip_dups.isChecked(),
            source_column=self.source_name.text().strip() if self.add_source.isChecked() else "",
            skip_bad_files=self.skip_bad.isChecked())

    def reset_options(self) -> None:
        self.append_files = []
        self._refresh_list()
        self.file_label.setText("No base file selected")
        self.sheet_names.clear()
        self.skip_dups.setChecked(False)
        self.add_source.setChecked(False)
        self.skip_bad.setChecked(False)
