"""Merge Excel: add files → configure → preview the merge plan → execute → review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout,
                               QWidget)

from core import merge_engine as me
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.views.formatting import fmt_size
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView

SHEET_MODES = [("first", "First worksheet of each file"), ("all", "All worksheets of each file"),
               ("names", "Worksheets with these names")]
MATCH_MODES = [("name", "Same column name (ignores case and extra spaces)"), ("position", "Same column position")]
COLUMN_MODES = [("union", "Keep all columns (blank where missing)"), ("common", "Only columns found in every sheet"),
                ("first", "Only the columns of the first sheet")]
FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to the new name)"),
            ("overwrite", "Replace a file with the same name"), ("error", "Stop if the file already exists")]
SOURCE_COLS = [("file", "File"), ("sheet", "Sheet"), ("rows", "Rows"), ("columns", "Columns"),
               ("status", "Status"), ("note", "Note")]
COLUMN_COLS = [("#", "#"), ("name", "Output column"), ("found", "Found in"), ("type", "Type"), ("note", "Note")]


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


def parse_column_map(text: str) -> dict[str, str]:
    """'old name = new name' per line. Raises ValueError with a readable message for a bad line."""
    out: dict[str, str] = {}
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if "=" not in line:
            raise ValueError(f"Line {n} of the column names: write it as  old name = new name")
        old, new = (part.strip() for part in line.split("=", 1))
        if not old or not new:
            raise ValueError(f"Line {n} of the column names has an empty name.")
        out[old] = new
    return out


class MergeExcelView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Merge Excel", "Combine many files and worksheets into one table.")
        self.files: list[str] = []
        self.plan: me.MergePlan | None = None
        self.result: me.MergeResult | None = None
        self._build_select()
        self._build_configure()
        self._build_preview()
        self._build_execute()
        self._build_review()
        self.show_page(0)

    # ------------------------------------------------------------------ pages
    def _build_select(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.drop = FileDropZone("Drop the files to merge (several allowed, ZIP archives too)")
        self.drop.files_selected.connect(self.add_files)
        self.drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.count_label = QLabel("")
        self.count_label.setObjectName("Muted")
        row = QHBoxLayout()
        for text, slot in (("Move up", lambda: self._move(-1)), ("Move down", lambda: self._move(1)),
                           ("Remove selected", self._remove_selected), ("Clear list", self.clear_files)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addWidget(self.drop)
        lay.addWidget(QLabel("Files are merged in this order:"))
        lay.addWidget(self.file_list, 1)
        lay.addLayout(row)
        lay.addWidget(self.count_label)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        card = Card()
        form = QFormLayout()
        self.sheet_mode = _combo(SHEET_MODES)
        self.sheet_names = QLineEdit()
        self.sheet_names.setPlaceholderText("e.g. Sales, Data   (separate names with commas)")
        self.include_hidden = QCheckBox("Include hidden worksheets")
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.match = _combo(MATCH_MODES)
        self.column_mode = _combo(COLUMN_MODES)
        self.column_map = QPlainTextEdit()
        self.column_map.setPlaceholderText("Optional: treat different names as the same column, one per line\n"
                                           "Cust = Customer\nAmt = Amount")
        self.column_map.setMaximumHeight(80)
        self.add_file_col = QCheckBox("Add a column with the source file name")
        self.add_file_col.setChecked(True)
        self.file_col_name = QLineEdit("Source File")
        self.add_sheet_col = QCheckBox("Add a column with the worksheet name")
        self.sheet_col_name = QLineEdit("Source Sheet")
        self.cols_first = QCheckBox("Put the added columns first")
        self.on_error = _combo([("skip", "Skip unreadable files and report them"), ("stop", "Stop at the first problem")])
        self.out_format = _combo(FORMATS)
        self.out_name = QLineEdit("merged")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = _combo(POLICIES)
        self.sheet_mode.currentIndexChanged.connect(self._sheet_mode_changed)
        form.addRow("Worksheets", self.sheet_mode)
        form.addRow("Sheet names", self.sheet_names)
        form.addRow("", self.include_hidden)
        form.addRow("", self.has_header)
        form.addRow("Match columns by", self.match)
        form.addRow("Columns not in every sheet", self.column_mode)
        form.addRow("Column names", self.column_map)
        form.addRow("", self.add_file_col)
        form.addRow("   column name", self.file_col_name)
        form.addRow("", self.add_sheet_col)
        form.addRow("   column name", self.sheet_col_name)
        form.addRow("", self.cols_first)
        form.addRow("Unreadable files", self.on_error)
        form.addRow("Output format", self.out_format)
        form.addRow("File name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If the file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        lay.addStretch(1)
        self.add_page(page, 1)
        self._sheet_mode_changed()

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.source_table = DataTable(SOURCE_COLS)
        self.column_table = DataTable(COLUMN_COLS)
        tabs = QTabWidget()
        tabs.addTab(self.source_table, "Files and worksheets")
        tabs.addTab(self.column_table, "Resulting columns")
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(tabs, 1)
        lay.addWidget(QLabel("Nothing is written until you click Merge now."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Merging… you can cancel at any time; the output file only appears when it is complete.")
        label.setWordWrap(True)
        lay.addWidget(label)
        lay.addStretch(1)
        self.add_page(page, 3)

    def _build_review(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.review_summary = QLabel("")
        self.review_summary.setObjectName("SectionTitle")
        self.review_summary.setWordWrap(True)
        self.review_warnings = QLabel("")
        self.review_warnings.setWordWrap(True)
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.clicked.connect(self._open_folder)
        self.again_btn = QPushButton("Merge other files")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addStretch(1)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ file list
    def add_files(self, paths: list[str]) -> None:
        known = {p.lower() for p in self.files}
        added = [p for p in paths if p.lower() not in known]
        self.files += added
        if len(added) < len(paths):
            self.host.notify("Files that were already in the list were ignored.", "info")
        if added:
            self.host.register_files(added)
        if added and not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(self.files[0]).parent))
        self._refresh_list()

    def _refresh_list(self) -> None:
        self.file_list.clear()
        self.file_list.addItems([f"{i}.  {Path(p).name}      ({Path(p).parent})" for i, p in enumerate(self.files, 1)])
        self.count_label.setText(f"{len(self.files)} file(s) selected" if self.files else "No files selected")
        self.update_nav()

    def _remove_selected(self) -> None:
        rows = {self.file_list.row(i) for i in self.file_list.selectedItems()}
        self.files = [p for i, p in enumerate(self.files) if i not in rows]
        self._refresh_list()

    def clear_files(self) -> None:
        self.files = []
        self._refresh_list()

    def _move(self, delta: int) -> None:
        rows = sorted(self.file_list.row(i) for i in self.file_list.selectedItems())
        if len(rows) != 1:
            return
        r, t = rows[0], rows[0] + delta
        if 0 <= t < len(self.files):
            self.files[r], self.files[t] = self.files[t], self.files[r]
            self._refresh_list()
            self.file_list.setCurrentRow(t)

    # ------------------------------------------------------------------ configure
    def _sheet_mode_changed(self) -> None:
        self.sheet_names.setEnabled(self.sheet_mode.currentData() == "names")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> me.MergeOptions:
        return me.MergeOptions(
            output_dir=self.out_dir.text().strip(), output_name=self.out_name.text().strip(),
            output_format=self.out_format.currentData(), sheet_mode=self.sheet_mode.currentData(),
            sheet_names=[n.strip() for n in self.sheet_names.text().split(",") if n.strip()],
            include_hidden=self.include_hidden.isChecked(), match=self.match.currentData(),
            column_mode=self.column_mode.currentData(), column_map=parse_column_map(self.column_map.toPlainText()),
            has_header=self.has_header.isChecked(), add_source_file=self.add_file_col.isChecked(),
            source_file_column=self.file_col_name.text(), add_source_sheet=self.add_sheet_col.isChecked(),
            source_sheet_column=self.sheet_col_name.text(), source_columns_first=self.cols_first.isChecked(),
            on_error=self.on_error.currentData(), overwrite=self.overwrite.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Merge now", 3: "Merging…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.files))
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and not self.plan.conflict)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.files)
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(me.plan_job, list(self.files), opts, text="Reading the files…",
                                on_done=self._plan_ready)
            return False                         # moves on by itself once the plan is ready
        if index == 2:
            return self.plan is not None and not self.plan.conflict
        return True

    def _plan_ready(self, result) -> None:
        self.plan = result.data
        self.plan_summary.setText(self.plan.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in self.plan.warnings))
        self.plan_warnings.setVisible(bool(self.plan.warnings))
        self.source_table.set_rows(self.plan.source_rows())
        self.column_table.set_rows(self.plan.column_rows())
        from PySide6.QtCore import Qt
        for t in (self.source_table, self.column_table):
            t.sortByColumn(-1, Qt.SortOrder.AscendingOrder)       # keep plan order
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("merge_excel", me.execute_merge, plan, input_files=[s.path for s in plan.specs],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(f"{result.summary}\n{self.result.path}")
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        self.host.notify(f"Merged {self.result.sheets_merged} sheet(s) into one file.", "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Merge cancelled. No file was created.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        if self.result:
            reveal_in_file_manager(self.result.path)

    def reset(self) -> None:
        self.files, self.plan, self.result = [], None, None
        self._refresh_list()
        self.show_page(0)
