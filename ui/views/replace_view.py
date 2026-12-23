"""Find and Replace: select a file → set rules → preview every change → execute → review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core import replace_engine as re_
from core.excel_reader import list_sheets, peek_columns
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.settings_saver import SettingsSaverMixin

FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to the new name)"),
            ("overwrite", "Replace a file with the same name"), ("error", "Stop if the file already exists")]
RULE_COLS = [("#", "#"), ("rule", "Rule"), ("cells", "Cells changed"), ("occurrences", "Occurrences")]
COL_COLS = [("sheet", "Worksheet"), ("column", "Column"), ("cells", "Cells changed")]


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class RuleRow(QWidget):
    """find → replace with options."""

    def __init__(self, on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find")
        self.replace = QLineEdit()
        self.replace.setPlaceholderText("Replace with")
        self.pattern = QCheckBox("Pattern")
        self.pattern.setToolTip("Regular expression. Use $1 or \\1 for groups and $$ for a dollar sign.")
        self.whole = QCheckBox("Whole cell")
        self.whole.setToolTip("Replace only when the entire cell matches. Empty 'Find' + whole cell fills empty cells.")
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Match case")
        remove = QPushButton("✕")
        remove.setFixedWidth(32)
        remove.setToolTip("Remove this rule")
        remove.clicked.connect(lambda: on_remove(self))
        lay.addWidget(self.find, 3)
        lay.addWidget(self.replace, 3)
        for w in (self.pattern, self.whole, self.case, remove):
            lay.addWidget(w)

    def to_rule(self) -> re_.ReplaceRule:
        return re_.ReplaceRule(self.find.text(), self.replace.text(), self.pattern.isChecked(),
                               self.whole.isChecked(), self.case.isChecked())


class ReplaceView(SettingsSaverMixin, OperationView):
    SETTINGS_OPERATION = "find_replace"

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Find and Replace",
                         "Replace text in chosen columns and worksheets and save the result as a new file.")
        self.source: str | None = None
        self.columns: list[str] = []
        self.rows: list[RuleRow] = []
        self.plan: re_.ReplacePlan | None = None
        self.result: re_.ReplaceResult | None = None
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
        self.drop = FileDropZone("Drop the Excel or CSV file to search")
        self.drop.files_selected.connect(self._files_chosen)
        self.drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_label = QLabel("No file selected")
        self.file_label.setObjectName("Muted")
        lay.addWidget(self.drop)
        lay.addWidget(self.file_label)
        lay.addStretch(1)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        card = Card()
        form = QFormLayout()
        self.rules_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rules_box)
        self.add_rule_btn = QPushButton("+ Add rule")
        self.add_rule_btn.clicked.connect(lambda: self.add_rule())
        form.addRow(QLabel("Rules are applied in order. Matching ignores case unless 'Aa' is ticked."))
        form.addRow(holder)
        form.addRow("", self.add_rule_btn)
        self.sheet_list = QListWidget()
        self.sheet_list.setMaximumHeight(100)
        self.all_columns = QCheckBox("Search all text columns")
        self.all_columns.setChecked(True)
        self.numbers_dates = QCheckBox("Also search numbers and dates")
        self.col_list = QListWidget()
        self.col_list.setMaximumHeight(120)
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.out_format = _combo(FORMATS)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("<file name>_replaced")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = _combo(POLICIES)
        form.addRow("Worksheets to process", self.sheet_list)
        form.addRow("", self.has_header)
        form.addRow("Columns", self.all_columns)
        form.addRow("", self.numbers_dates)
        form.addRow("Or only these columns", self.col_list)
        form.addRow("Output format", self.out_format)
        form.addRow("New file name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If the file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        self.add_save_settings_button(lay)
        lay.addStretch(1)
        self.add_page(page, 1)
        self.all_columns.toggled.connect(self._columns_toggled)
        self.sheet_list.itemChanged.connect(lambda _i: self._reload_columns())
        self._columns_toggled()

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.rule_table = DataTable(RULE_COLS)
        self.col_table = DataTable(COL_COLS)
        self.changes_preview = PreviewTable()
        self.truncated_label = QLabel("")
        self.truncated_label.setObjectName("Muted")
        tabs = QTabWidget()
        tabs.addTab(self.changes_preview, "Every change (before → after)")
        tabs.addTab(self.col_table, "Changes per column")
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.rule_table, 1)
        lay.addWidget(tabs, 4)
        lay.addWidget(self.truncated_label)
        lay.addWidget(QLabel("Nothing is written until you click Replace. The original file is never changed."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Writing the new file… you can cancel at any time; the file only appears when complete.")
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
        self.again_btn = QPushButton("Work on another file")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addStretch(1)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ select / columns
    def _files_chosen(self, paths: list[str]) -> None:
        if len(paths) > 1:
            self.host.notify("This works on one file at a time; using the first one.", "warning")
        path = paths[0]
        if path.lower().endswith(".zip"):
            self.host.notify("Extract the ZIP first: this works on one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, plain=True, text="Reading worksheets…",
                            on_done=lambda sheets, p=path: self._source_ready(p, sheets))

    def _source_ready(self, path: str, sheets) -> None:
        self.source, self.plan = path, None
        self.file_label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        self.sheet_list.blockSignals(True)
        self.sheet_list.clear()
        for i, s in enumerate(sheets):
            item = QListWidgetItem(s.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if i == 0 else Qt.CheckState.Unchecked)
            self.sheet_list.addItem(item)
        self.sheet_list.blockSignals(False)
        for r in list(self.rows):
            self._drop_row(r)
        self.add_rule()
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self._reload_columns(show_next=True)

    def _checked_sheets(self) -> list[str]:
        return [self.sheet_list.item(i).text() for i in range(self.sheet_list.count())
                if self.sheet_list.item(i).checkState() == Qt.CheckState.Checked]

    def _reload_columns(self, show_next: bool = False) -> None:
        sheets = self._checked_sheets()
        if not self.source or not sheets:
            return
        src = self.source

        def done(cols):
            if self.source != src:
                return
            self.columns = cols
            self.col_list.clear()
            for c in cols:
                item = QListWidgetItem(c)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.col_list.addItem(item)
            if show_next:
                self.show_page(1)

        self.run_background(self._column_union, src, sheets, plain=True, on_done=done, text="Reading columns…")

    @staticmethod
    def _column_union(src: str, sheets: list[str]) -> list[str]:
        out: list[str] = []
        for s in sheets:
            for c in peek_columns(src, s):
                if str(c) not in out:
                    out.append(str(c))
        return out

    def _columns_toggled(self) -> None:
        self.col_list.setEnabled(not self.all_columns.isChecked())
        self.numbers_dates.setEnabled(self.all_columns.isChecked())

    # ------------------------------------------------------------------ rules
    def add_rule(self) -> None:
        row = RuleRow(self._remove_rule)
        self.rows.append(row)
        self.rules_box.addWidget(row)

    def _remove_rule(self, row: RuleRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify("Keep at least one rule.", "warning")
            return
        self._drop_row(row)

    def _drop_row(self, row: RuleRow) -> None:
        self.rows.remove(row)
        self.rules_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> re_.ReplaceOptions:
        sheets = self._checked_sheets()
        if not sheets:
            raise ValueError("Tick at least one worksheet.")
        columns = None
        if not self.all_columns.isChecked():
            columns = [self.col_list.item(i).text() for i in range(self.col_list.count())
                       if self.col_list.item(i).checkState() == Qt.CheckState.Checked]
            if not columns:
                raise ValueError("Tick at least one column, or choose 'Search all text columns'.")
        rules = [r.to_rule() for r in self.rows if r.find.text() or r.whole.isChecked()]
        if not rules:
            raise ValueError("Enter the text to find in at least one rule.")
        return re_.ReplaceOptions(
            rules=rules, columns=columns,
            search_numbers_dates=self.numbers_dates.isChecked() and self.all_columns.isChecked(), sheets=sheets,
            has_header=self.has_header.isChecked(), output_format=self.out_format.currentData(),
            output_dir=self.out_dir.text().strip(), output_name=self.out_name.text().strip(),
            overwrite=self.overwrite.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Replace", 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.source))
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and self.plan.can_run)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.source)
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(re_.plan_job, self.source, opts, text="Searching…", on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.rule_table.set_rows(p.rule_rows())
        self.col_table.set_rows(p.column_rows())
        for t in (self.rule_table, self.col_table):
            t.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.changes_preview.set_engine(PreviewEngine.from_frame(p.changes, title="Changes"))
        self.truncated_label.setText(f"Showing the first {p.changes.height:,} changes; all {p.cells_changed:,} "
                                     "will be applied." if p.changes_truncated else "")
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("find_replace", re_.execute_replace, plan, input_files=[str(plan.source)],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(f"{result.summary}\n{self.result.path}")
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        self.host.notify(f"{self.result.cells_changed:,} cell(s) replaced.", "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Cancelled. No file was created.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        if self.result:
            reveal_in_file_manager(self.result.path)

    def reset(self) -> None:
        self.source, self.plan, self.result, self.columns = None, None, None, []
        for r in list(self.rows):
            self._drop_row(r)
        self.file_label.setText("No file selected")
        self.col_list.clear()
        self.sheet_list.clear()
        self.changes_preview.set_engine(None)
        self.show_page(0)
