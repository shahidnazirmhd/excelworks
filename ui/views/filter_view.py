"""Filter and Extract: select a file → set rules → preview counts → execute → review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTabWidget, QVBoxLayout,
                               QWidget)

from core import filter_engine as fe
from core.excel_reader import list_sheets, peek_columns
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.settings_saver import SettingsSaverMixin

COMBINE = [("all", "ALL rules must match (AND)"), ("any", "ANY rule may match (OR)")]
OUTPUTS = [("matching", "Matching rows"), ("non_matching", "The other (non-matching) rows"), ("both", "Both")]
LAYOUTS = [("files", "Separate files"), ("sheets", "Two worksheets in one workbook (XLSX)")]
FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to new names)"),
            ("overwrite", "Replace files with the same name"), ("error", "Stop if a file already exists")]
OUT_COLS = [("output", "Output"), ("file", "File / worksheet"), ("rows", "Rows"), ("note", "Note")]
RULE_COLS = [("rule", "Rule"), ("alone", "Rows matching this rule alone"), ("share", "Share")]


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class RuleRow(QWidget):
    """One editable rule: column, condition, value(s), case option, remove button."""

    def __init__(self, columns: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.column = QComboBox()
        self.column.addItems(columns)
        self.op = _combo(fe.OPERATORS.items())
        self.value = QLineEdit()
        self.value.setPlaceholderText("value")
        self.value2 = QLineEdit()
        self.value2.setPlaceholderText("and")
        self.case = QCheckBox("Aa")
        self.case.setToolTip("Case sensitive")
        remove = QPushButton("✕")
        remove.setFixedWidth(32)
        remove.setToolTip("Remove this rule")
        remove.clicked.connect(lambda: on_remove(self))
        for w, stretch in ((self.column, 2), (self.op, 2), (self.value, 3), (self.value2, 2)):
            lay.addWidget(w, stretch)
        lay.addWidget(self.case)
        lay.addWidget(remove)
        self.op.currentIndexChanged.connect(self._op_changed)
        self._op_changed()

    def _op_changed(self) -> None:
        op = self.op.currentData()
        self.value.setEnabled(op not in fe.NO_VALUE)
        self.value2.setVisible(op == "between")

    def set_columns(self, columns: list[str]) -> None:
        current = self.column.currentText()
        self.column.clear()
        self.column.addItems(columns)
        if current in columns:
            self.column.setCurrentText(current)

    def to_rule(self) -> fe.FilterRule:
        return fe.FilterRule(self.column.currentText(), self.op.currentData(), self.value.text(),
                             self.value2.text(), self.case.isChecked())


class FilterExtractView(SettingsSaverMixin, OperationView):
    SETTINGS_OPERATION = "filter_extract"

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Filter and Extract",
                         "Keep the rows that match your rules and export them (and optionally the rest).")
        self.source: str | None = None
        self.columns: list[str] = []
        self.rows: list[RuleRow] = []
        self.plan: fe.FilterPlan | None = None
        self.result: fe.FilterResult | None = None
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
        self.drop = FileDropZone("Drop the Excel or CSV file to filter")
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
        self.sheet = QComboBox()
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.combine = _combo(COMBINE)
        form.addRow("Worksheet", self.sheet)
        form.addRow("", self.has_header)
        form.addRow("Rules", self.combine)
        self.rules_box = QVBoxLayout()
        rules_holder = QWidget()
        rules_holder.setLayout(self.rules_box)
        form.addRow(rules_holder)
        self.add_rule_btn = QPushButton("+ Add rule")
        self.add_rule_btn.clicked.connect(lambda: self.add_rule())
        form.addRow("", self.add_rule_btn)
        self.col_list = QListWidget()
        self.col_list.setMaximumHeight(110)
        form.addRow("Columns to export", self.col_list)
        self.outputs = _combo(OUTPUTS)
        self.layout_box = _combo(LAYOUTS)
        self.out_format = _combo(FORMATS)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("<file name>_filtered")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = _combo(POLICIES)
        form.addRow("Write", self.outputs)
        form.addRow("Layout", self.layout_box)
        form.addRow("Output format", self.out_format)
        form.addRow("File name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If a file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        self.add_save_settings_button(lay)
        lay.addStretch(1)
        self.add_page(page, 1)
        self.sheet.currentIndexChanged.connect(self._sheet_changed)
        self.outputs.currentIndexChanged.connect(self._layout_rules)
        self.layout_box.currentIndexChanged.connect(self._layout_rules)
        self.out_format.currentIndexChanged.connect(self._layout_rules)

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.rule_table = DataTable(RULE_COLS)
        self.out_table = DataTable(OUT_COLS)
        self.match_preview = PreviewTable()
        self.rest_preview = PreviewTable()
        tabs = QTabWidget()
        tabs.addTab(self.match_preview, "Matching rows (sample)")
        tabs.addTab(self.rest_preview, "Non-matching rows (sample)")
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.rule_table, 1)
        lay.addWidget(self.out_table, 1)
        lay.addWidget(tabs, 3)
        lay.addWidget(QLabel("Nothing is written until you click Export."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Exporting… you can cancel at any time; nothing partial is left behind.")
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
        self.review_table = DataTable([("file", "File"), ("kind", "Content"), ("rows", "Rows")])
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.clicked.connect(self._open_folder)
        self.again_btn = QPushButton("Filter another file")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addWidget(self.review_table, 1)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ select
    def _files_chosen(self, paths: list[str]) -> None:
        if len(paths) > 1:
            self.host.notify("Filter works on one file at a time; using the first one.", "warning")
        path = paths[0]
        if path.lower().endswith(".zip"):
            self.host.notify("Extract the ZIP first: Filter works on one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, plain=True, text="Reading worksheets…",
                            on_done=lambda sheets, p=path: self._source_ready(p, sheets))

    def _source_ready(self, path: str, sheets) -> None:
        self.source, self.plan = path, None
        self.file_label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItems([s.name for s in sheets])
        self.sheet.blockSignals(False)
        for r in list(self.rows):
            self._remove_rule(r)
        self.columns = []
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self._load_columns(first=True)

    def _sheet_changed(self) -> None:
        if self.source:
            self._load_columns(first=False)

    def _load_columns(self, first: bool) -> None:
        src, sheet = self.source, self.sheet.currentText() or None

        def done(cols):
            if self.source != src:
                return
            self.columns = [str(c) for c in cols]
            self.col_list.clear()
            for c in self.columns:
                item = QListWidgetItem(c)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                self.col_list.addItem(item)
            if not self.rows:
                self.add_rule()
            for r in self.rows:
                r.set_columns(self.columns)
            if first:
                self.show_page(1)

        self.run_background(peek_columns, src, sheet, plain=True, on_done=done, text="Reading columns…")

    # ------------------------------------------------------------------ rules / options
    def add_rule(self) -> None:
        if not self.columns:
            return
        row = RuleRow(self.columns, self._remove_rule)
        self.rows.append(row)
        self.rules_box.addWidget(row)

    def _remove_rule(self, row: RuleRow) -> None:
        if len(self.rows) <= 1 and self.source:
            self.host.notify("Keep at least one rule.", "warning")
            return
        self.rows.remove(row)
        self.rules_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def _layout_rules(self) -> None:
        sheets_ok = self.out_format.currentData() == "xlsx"
        self.layout_box.model().item(1).setEnabled(sheets_ok)
        if not sheets_ok and self.layout_box.currentData() == "sheets":
            self.layout_box.setCurrentIndex(0)

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> fe.FilterOptions:
        checked = [self.col_list.item(i).text() for i in range(self.col_list.count())
                   if self.col_list.item(i).checkState() == Qt.CheckState.Checked]
        if not checked:
            raise ValueError("Tick at least one column to export.")
        return fe.FilterOptions(
            rules=[r.to_rule() for r in self.rows], combine=self.combine.currentData(),
            sheet=self.sheet.currentText() or None, has_header=self.has_header.isChecked(),
            keep_columns=None if len(checked) == len(self.columns) else checked,
            outputs=self.outputs.currentData(), layout=self.layout_box.currentData(),
            output_format=self.out_format.currentData(), output_dir=self.out_dir.text().strip(),
            output_name=self.out_name.text().strip(), overwrite=self.overwrite.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Export", 3: "Exporting…", 4: "Done"}[index])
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
            self.run_background(fe.plan_job, self.source, opts, text="Applying the rules…", on_done=self._plan_ready)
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
        self.out_table.set_rows(p.to_rows())
        for t in (self.rule_table, self.out_table):
            t.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.match_preview.set_engine(PreviewEngine.from_frame(p.sample_matching, title="Matching rows"))
        self.rest_preview.set_engine(PreviewEngine.from_frame(p.sample_rest, title="Non-matching rows"))
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("filter_extract", fe.execute_filter, plan, input_files=[str(plan.source)],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(result.summary)
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        label = {"matching": "Matching rows", "non_matching": "Non-matching rows", "both": "Matching + non-matching"}
        self.review_table.set_rows([{"file": Path(f.path).name, "kind": label[f.kind], "rows": f"{f.rows:,}"}
                                    for f in self.result.files])
        self.review_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.host.notify(f"Exported {self.result.matching:,} matching rows.", "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Cancelled. No files were created.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        if self.result and self.result.files:
            reveal_in_file_manager(self.result.files[0].path)

    def reset(self) -> None:
        self.source, self.plan, self.result, self.columns = None, None, None, []
        for r in list(self.rows):
            self.rows.remove(r)
            self.rules_box.removeWidget(r)
            r.setParent(None)
        self.file_label.setText("No file selected")
        self.match_preview.set_engine(None)
        self.rest_preview.set_engine(None)
        self.show_page(0)
