"""Split Excel: select a file → configure → preview the planned files → execute → review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from core import split_engine as se
from core.excel_reader import FileReadError, list_sheets, peek_columns
from core.preview_engine import load_preview
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.formatting import fmt_size
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView

MODE_LABELS = [("rows", "Number of rows per file"), ("parts", "Number of files (equal parts)"),
               ("size", "Target file size"), ("values", "Unique values of one or more columns"),
               ("sheets", "Worksheets (one file per sheet)")]
FORMAT_LABELS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
                 ("txt", "Text (.txt)")]
POLICY_LABELS = [("rename", "Keep existing files (add a number to new names)"),
                 ("overwrite", "Replace files with the same name"), ("error", "Stop if a file already exists")]
PLAN_COLUMNS = [("#", "#"), ("file", "File"), ("rows", "Rows"), ("content", "Content"), ("size", "Est. size"),
                ("status", "Status")]


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class SplitExcelView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Split Excel", "Split a file by rows, sheets, column values or size.")
        self.source: str | None = None
        self.sheet_names: list[str] = []
        self.plan: se.SplitPlan | None = None
        self.result: se.SplitResult | None = None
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
        self.drop = FileDropZone("Drop the Excel or CSV file to split")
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
        self.mode = _combo(MODE_LABELS)
        self.sheet = QComboBox()
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        form.addRow("Split by", self.mode)
        form.addRow("Worksheet", self.sheet)
        form.addRow("", self.has_header)

        self.mode_stack = QStackedWidget()
        self.mode_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self.rows_spin = QSpinBox(); self.rows_spin.setRange(1, 10_000_000); self.rows_spin.setValue(10_000)
        self.parts_spin = QSpinBox(); self.parts_spin.setRange(1, 10_000); self.parts_spin.setValue(2)
        self.size_spin = QDoubleSpinBox(); self.size_spin.setRange(0.01, 10_000); self.size_spin.setValue(5.0)
        self.size_spin.setSuffix(" MB")
        self.col_list = QListWidget(); self.col_list.setMaximumHeight(130)
        self.sort_values = QCheckBox("Sort files by value (default: order of first appearance)")
        vals = QWidget(); vl = QVBoxLayout(vals); vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(QLabel("Tick one or more columns:")); vl.addWidget(self.col_list); vl.addWidget(self.sort_values)
        self.sheet_list = QListWidget(); self.sheet_list.setMaximumHeight(130)
        self.sheets_per_file = QSpinBox(); self.sheets_per_file.setRange(1, 1000)
        self.preserve = QCheckBox("Keep original formatting (slower, .xlsx/.xlsm only)")
        sh = QWidget(); sl = QFormLayout(sh); sl.setContentsMargins(0, 0, 0, 0)
        sl.addRow("Worksheets", self.sheet_list); sl.addRow("Worksheets per file", self.sheets_per_file)
        sl.addRow("", self.preserve)
        for label, w in (("Rows per file", self.rows_spin), ("Number of files", self.parts_spin),
                         ("Target size per file", self.size_spin)):
            holder = QWidget(); hl = QFormLayout(holder); hl.setContentsMargins(0, 0, 0, 0); hl.addRow(label, w)
            self.mode_stack.addWidget(holder)
        self.mode_stack.addWidget(vals)
        self.mode_stack.addWidget(sh)
        form.addRow(self.mode_stack)

        self.out_format = _combo(FORMAT_LABELS)
        self.naming = QLineEdit()
        self.naming_hint = QLabel(""); self.naming_hint.setObjectName("Muted"); self.naming_hint.setWordWrap(True)
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…"); browse.clicked.connect(self._browse_output)
        row = QHBoxLayout(); row.addWidget(self.out_dir, 1); row.addWidget(browse)
        self.subfolder = QCheckBox("Put the files in their own folder (<name>_split)")
        self.subfolder.setChecked(True)
        self.overwrite = _combo(POLICY_LABELS)
        self.max_files = QSpinBox()
        self.max_files.setRange(1, se.MAX_FILES_CEILING)
        self.max_files.setValue(500)
        self.max_files.setGroupSeparatorShown(True)
        self.max_files.setToolTip("Safety limit: the split is refused if it would create more files than this.")
        form.addRow("Output format", self.out_format)
        form.addRow("File names", self.naming)
        form.addRow("", self.naming_hint)
        form.addRow("Output folder", row)
        form.addRow("", self.subfolder)
        form.addRow("If a file exists", self.overwrite)
        form.addRow("Maximum number of files", self.max_files)
        card.body.addLayout(form)
        lay.addWidget(card)
        lay.addStretch(1)
        self.add_page(page, 1)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.sheet.currentIndexChanged.connect(self._sheet_changed)
        self._mode_changed()

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel(""); self.plan_summary.setObjectName("SectionTitle")
        self.plan_warnings = QLabel(""); self.plan_warnings.setWordWrap(True)
        self.plan_table = DataTable(PLAN_COLUMNS)
        self.data_preview = PreviewTable()
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(QLabel("Files that will be created (nothing is written until you click Split now):"))
        lay.addWidget(self.plan_table, 3)
        lay.addWidget(QLabel("Data preview:"))
        lay.addWidget(self.data_preview, 3)
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.exec_label = QLabel("Splitting… you can cancel at any time; nothing partial is left behind.")
        self.exec_label.setWordWrap(True)
        lay.addWidget(self.exec_label)
        lay.addStretch(1)
        self.add_page(page, 3)

    def _build_review(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.review_summary = QLabel(""); self.review_summary.setObjectName("SectionTitle")
        self.review_summary.setWordWrap(True)
        self.review_warnings = QLabel(""); self.review_warnings.setWordWrap(True)
        self.review_table = DataTable([("file", "File"), ("rows", "Rows"), ("size", "Size"), ("label", "Content")])
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Open output folder"); self.open_btn.clicked.connect(self._open_folder)
        self.again_btn = QPushButton("Split another file"); self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn); buttons.addWidget(self.again_btn); buttons.addStretch(1)
        lay.addWidget(self.review_summary); lay.addWidget(self.review_warnings)
        lay.addWidget(self.review_table, 1); lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ select
    def _files_chosen(self, paths: list[str]) -> None:
        if len(paths) > 1:
            self.host.notify("Split works on one file at a time; using the first one.", "warning")
        path = paths[0]
        if path.lower().endswith(".zip"):
            self.host.notify("Extract the ZIP first: Split works on one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, text="Reading worksheets…", plain=True,
                            on_done=lambda sheets, p=path: self._source_ready(p, sheets))

    def _source_ready(self, path: str, sheets) -> None:
        self.source = path
        self.plan = None
        self.sheet_names = [s.name for s in sheets]
        self.file_label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItems(self.sheet_names)
        self.sheet.blockSignals(False)
        self.sheet_list.clear()
        for n in self.sheet_names:
            item = QListWidgetItem(n)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.sheet_list.addItem(item)
        text_file = Path(path).suffix.lower() in (".csv", ".tsv", ".txt")
        model = self.mode.model()
        sheets_row = self.mode.findData("sheets")
        model.item(sheets_row).setEnabled(not text_file)
        if text_file and self.mode.currentData() == "sheets":
            self.mode.setCurrentIndex(0)
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self._sheet_changed()
        self.show_page(1)

    def _sheet_changed(self) -> None:
        if not self.source or not self.sheet.currentText():
            return
        src, name = self.source, self.sheet.currentText()

        def fill(cols):
            if self.source != src:
                return
            self.col_list.clear()
            for c in cols:
                item = QListWidgetItem(str(c))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.col_list.addItem(item)
        self.run_background(peek_columns, src, name, on_done=fill, on_fail=lambda m: fill([]),
                            text="Reading columns…", plain=True)

    # ------------------------------------------------------------------ configure
    def _mode_changed(self) -> None:
        mode = self.mode.currentData()
        self.mode_stack.setCurrentIndex([m for m, _ in MODE_LABELS].index(mode))
        self.sheet.setEnabled(mode != "sheets")
        self.naming.setPlaceholderText(se.DEFAULT_PATTERNS[mode])
        tokens = ", ".join("{" + t + "}" for t in se.pattern_tokens(mode, 2))
        self.naming_hint.setText(f"Leave blank for the default. Placeholders: {tokens}. Example: {{name}}_{{n:03d}}")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> se.SplitOptions:
        chosen_cols = [self.col_list.item(i).text() for i in range(self.col_list.count())
                       if self.col_list.item(i).checkState() == Qt.CheckState.Checked]
        chosen_sheets = [self.sheet_list.item(i).text() for i in range(self.sheet_list.count())
                         if self.sheet_list.item(i).checkState() == Qt.CheckState.Checked]
        return se.SplitOptions(
            mode=self.mode.currentData(), output_dir=self.out_dir.text().strip(), sheet=self.sheet.currentText() or None,
            rows_per_file=self.rows_spin.value(), parts=self.parts_spin.value(), target_mb=self.size_spin.value(),
            columns=chosen_cols, sort_values=self.sort_values.isChecked(), sheets=chosen_sheets or None,
            sheets_per_file=self.sheets_per_file.value(), preserve_formatting=self.preserve.isChecked(),
            output_format=self.out_format.currentData(), naming=self.naming.text(),
            use_subfolder=self.subfolder.isChecked(), overwrite=self.overwrite.currentData(),
            has_header=self.has_header.isChecked(), max_files=self.max_files.value())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Split now", 3: "Splitting…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.source))
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and not self.plan.conflicts)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.source)
        if index == 1:
            self._start_plan()
            return False                     # moves on by itself once the plan is ready
        if index == 2:
            return self.plan is not None and not self.plan.conflicts
        return True

    def _start_plan(self) -> None:
        opts = self.collect_options()
        self.run_background(se.plan_job, self.source, opts, text="Planning…", on_done=self._plan_ready)
        self.run_background(load_preview, self.source, self.sheet.currentText() or None, 20_000,
                            text="Planning…", on_done=lambda r: self.data_preview.set_engine(r.data),
                            on_fail=lambda m: self.data_preview.set_loading("Preview unavailable: " + m))
        self.data_preview.set_loading()

    def _plan_ready(self, result) -> None:
        self.plan = result.data
        self.plan_summary.setText(self.plan.summary())
        warn = list(self.plan.warnings)
        self.plan_warnings.setText("\n".join("⚠ " + w for w in warn))
        self.plan_warnings.setVisible(bool(warn))
        self.plan_table.set_rows(self.plan.to_rows())
        self.plan_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)     # keep plan order
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("split_excel", se.execute_split, plan, input_files=[plan.source.as_posix()],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(result.summary)
        warns = self.result.warnings
        self.review_warnings.setText("\n".join("⚠ " + w for w in warns))
        self.review_warnings.setVisible(bool(warns))
        self.review_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.review_table.set_rows([{"file": Path(o.path).name, "rows": f"{o.rows:,}", "size": fmt_size(o.bytes),
                                     "label": o.label} for o in self.result.files])
        self.host.notify(f"Created {len(self.result.files)} file(s).", "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Split cancelled. No files were created.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        if self.result and self.result.files:
            reveal_in_file_manager(self.result.files[0].path)

    def reset(self) -> None:
        self.source, self.plan, self.result = None, None, None
        self.file_label.setText("No file selected")
        self.data_preview.set_engine(None)
        self.show_page(0)
