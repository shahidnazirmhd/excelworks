"""Remove Duplicates: select a file → choose key columns/options → preview counts → execute → review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core import duplicates_engine as de
from core.excel_reader import list_sheets, peek_columns
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.settings_saver import SettingsSaverMixin

KEEP = [("first", "Keep the first row of each group"), ("last", "Keep the last row of each group"),
        ("none", "Keep none: remove every row that has a duplicate")]
MODES = [("remove", "Remove duplicates (cleaned rows + removed rows)"),
         ("mark", "Only mark duplicates (all rows + a status column)")]
LAYOUTS = [("files", "Separate files"), ("sheets", "Two worksheets in one workbook (XLSX)")]
FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to new names)"),
            ("overwrite", "Replace files with the same name"), ("error", "Stop if a file already exists")]
OUT_COLS = [("output", "Output"), ("file", "File / worksheet"), ("rows", "Rows")]
GROUP_COLS = [("key", "Duplicated key (largest groups first)"), ("rows", "Rows")]


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class DuplicatesView(SettingsSaverMixin, OperationView):
    SETTINGS_OPERATION = "remove_duplicates"

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Remove Duplicates",
                         "Find rows that repeat on the columns you choose, then remove or mark them.")
        self.source: str | None = None
        self.columns: list[str] = []
        self.plan: de.DuplicatesPlan | None = None
        self.result: de.DuplicatesResult | None = None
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
        self.drop = FileDropZone("Drop the Excel or CSV file to check for duplicates")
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
        self.col_list = QListWidget()
        self.col_list.setMaximumHeight(130)
        all_btn, none_btn = QPushButton("Tick all"), QPushButton("Untick all")
        all_btn.clicked.connect(lambda: self._tick_all(True))
        none_btn.clicked.connect(lambda: self._tick_all(False))
        brow = QHBoxLayout()
        brow.addWidget(all_btn)
        brow.addWidget(none_btn)
        brow.addStretch(1)
        self.keep = _combo(KEEP)
        self.case = QCheckBox("Case sensitive (A and a are different)")
        self.trim = QCheckBox("Ignore spaces at the start and end")
        self.trim.setChecked(True)
        self.collapse = QCheckBox("Treat repeated spaces inside the text as one")
        self.skip_blank = QCheckBox("Leave rows with all-blank key cells alone")
        self.mode = _combo(MODES)
        self.write_dups = QCheckBox("Also write the removed rows (with trace columns)")
        self.write_dups.setChecked(True)
        self.layout_box = _combo(LAYOUTS)
        self.out_format = _combo(FORMATS)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("<file name>_cleaned")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = _combo(POLICIES)
        form.addRow("Worksheet", self.sheet)
        form.addRow("", self.has_header)
        form.addRow("Key columns", self.col_list)
        form.addRow("", brow)
        form.addRow("A row is a duplicate when ALL ticked columns are equal. Nothing ticked = all columns.", QLabel(""))
        form.addRow("Which row to keep", self.keep)
        form.addRow("", self.case)
        form.addRow("", self.trim)
        form.addRow("", self.collapse)
        form.addRow("", self.skip_blank)
        form.addRow("What to do", self.mode)
        form.addRow("", self.write_dups)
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
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.out_format.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.group_table = DataTable(GROUP_COLS)
        self.out_table = DataTable(OUT_COLS)
        self.clean_preview = PreviewTable()
        self.dup_preview = PreviewTable()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.clean_preview, "Cleaned rows (sample)")
        self.tabs.addTab(self.dup_preview, "Removed duplicates (sample)")
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.group_table, 1)
        lay.addWidget(self.out_table, 1)
        lay.addWidget(self.tabs, 3)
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
        self.again_btn = QPushButton("Check another file")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addWidget(self.review_table, 1)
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
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItems([s.name for s in sheets])
        self.sheet.blockSignals(False)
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
                item.setCheckState(Qt.CheckState.Unchecked)
                self.col_list.addItem(item)
            if first:
                self.show_page(1)

        self.run_background(peek_columns, src, sheet, plain=True, on_done=done, text="Reading columns…")

    def _tick_all(self, on: bool) -> None:
        for i in range(self.col_list.count()):
            self.col_list.item(i).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _mode_changed(self) -> None:
        remove = self.mode.currentData() == "remove"
        self.write_dups.setEnabled(remove)
        self.layout_box.setEnabled(remove and self.write_dups.isChecked())
        sheets_ok = self.out_format.currentData() == "xlsx"
        self.layout_box.model().item(1).setEnabled(sheets_ok)
        if not sheets_ok and self.layout_box.currentData() == "sheets":
            self.layout_box.setCurrentIndex(0)
        self.out_name.setPlaceholderText("<file name>_cleaned" if remove else "<file name>_marked")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> de.DuplicatesOptions:
        keys = [self.col_list.item(i).text() for i in range(self.col_list.count())
                if self.col_list.item(i).checkState() == Qt.CheckState.Checked]
        return de.DuplicatesOptions(
            key_columns=keys or None, keep=self.keep.currentData(), case_sensitive=self.case.isChecked(),
            trim=self.trim.isChecked(), collapse_spaces=self.collapse.isChecked(),
            skip_blank_keys=self.skip_blank.isChecked(), mode=self.mode.currentData(),
            write_duplicates=self.write_dups.isChecked(), layout=self.layout_box.currentData(),
            sheet=self.sheet.currentText() or None, has_header=self.has_header.isChecked(),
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
            self.run_background(de.plan_job, self.source, self.collect_options(), text="Looking for duplicates…",
                                on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.group_table.set_rows(p.group_rows())
        self.out_table.set_rows(p.to_rows())
        for t in (self.group_table, self.out_table):
            t.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        marked = p.options.mode == "mark"
        self.tabs.setTabText(0, "All rows, marked (sample)" if marked else "Cleaned rows (sample)")
        self.tabs.setTabVisible(1, not marked)
        self.clean_preview.set_engine(PreviewEngine.from_frame(p.sample_cleaned, title="Cleaned rows"))
        self.dup_preview.set_engine(PreviewEngine.from_frame(p.sample_duplicates, title="Removed duplicates"))
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("remove_duplicates", de.execute_duplicates, plan, input_files=[str(plan.source)],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(result.summary)
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        label = {"cleaned": "Cleaned rows", "duplicates": "Removed duplicates", "marked": "All rows, marked",
                 "both": "Cleaned + removed (two worksheets)"}
        self.review_table.set_rows([{"file": Path(f.path).name, "kind": label[f.kind], "rows": f"{f.rows:,}"}
                                    for f in self.result.files])
        self.review_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.host.notify(f"{self.result.removed:,} duplicate row(s) handled.", "success")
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
        self.file_label.setText("No file selected")
        self.col_list.clear()
        self.clean_preview.set_engine(None)
        self.dup_preview.set_engine(None)
        self.show_page(0)
