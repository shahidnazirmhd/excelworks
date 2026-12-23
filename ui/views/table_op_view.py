"""Base view for the single-table operations (Append Data, Sort Data, Column Operations, Row Operations).

Select → Configure → Preview → Execute → Review. Subclasses only supply the operation-specific settings:

  ENGINE / OPERATION / ACTION / STAT_COLS     which engine module (needs plan_job + execute_job), the history id, the
                                              label of the final button and the columns of the plan's stats table
  build_options()                             widget with the operation's own settings (created once)
  make_options()                              returns the engine options (common fields are filled in by the base)
  columns_changed(columns)                    the worksheet or header setting changed: refresh column pickers
  reset_options()                             clear the operation's own settings
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core.batch_engine import OPERATIONS as BATCH_OPERATIONS
from core.excel_reader import list_sheets, read_table
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView

FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to the new name)"),
            ("overwrite", "Replace a file with the same name"), ("error", "Stop if the file already exists")]


def combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


def peek_columns_with_header(path: str, sheet: str | None, has_header: bool) -> list[str]:
    return read_table(path, sheet, has_header=has_header, max_rows=5).columns


class TableOpView(OperationView):
    ENGINE = None
    OPERATION = ""
    ACTION = "Run"
    PROMPT = "Drop the Excel or CSV file"
    STAT_COLS: list[tuple[str, str]] = []
    AUTO_ADVANCE = True            # leave the Select page as soon as the file is read
    DETAIL_TAB = "Where every row goes"

    def __init__(self, ctx, host, title: str, subtitle: str):
        super().__init__(ctx, host, title, subtitle)
        self.source: str | None = None
        self.columns: list[str] = []
        self.plan = None
        self.result = None
        self.sheet_count = 0
        self._build_select()
        self._build_configure()
        self._build_preview()
        self._build_execute()
        self._build_review()
        self.show_page(0)

    # ------------------------------------------------------------------ hooks
    def build_options(self) -> QWidget:
        raise NotImplementedError

    def make_options(self):
        raise NotImplementedError

    def columns_changed(self, columns: list[str]) -> None:
        pass

    def reset_options(self) -> None:
        pass

    # ------------------------------------------------------------------ pages
    def _build_select(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.drop = FileDropZone(self.PROMPT)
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
        top = Card()
        form = QFormLayout()
        self.sheet_box = QComboBox()
        self.sheet_box.currentIndexChanged.connect(self._sheet_changed)
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.has_header.toggled.connect(self._sheet_changed)
        form.addRow("Worksheet", self.sheet_box)
        form.addRow("", self.has_header)
        top.body.addLayout(form)
        lay.addWidget(top)
        lay.addWidget(self.build_options(), 1)
        bottom = Card()
        out = QFormLayout()
        self.keep_others = QCheckBox("Also copy the other worksheets (values only)")
        self.out_format = combo(FORMATS)
        self.out_format.currentIndexChanged.connect(self._format_changed)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("Leave empty to add a suffix to the source file name")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = combo(POLICIES)
        out.addRow("", self.keep_others)
        out.addRow("Output format", self.out_format)
        out.addRow("New file name", self.out_name)
        out.addRow("Output folder", drow)
        out.addRow("If the file exists", self.overwrite)
        bottom.body.addLayout(out)
        lay.addWidget(bottom)
        self.save_settings_btn = QPushButton("Save these settings for batch processing…")
        self.save_settings_btn.setToolTip("Keep the settings above under a name, so File Batch Processing can apply "
                                          "them to many files.")
        self.save_settings_btn.clicked.connect(self._save_settings_clicked)
        self.save_settings_btn.setVisible(self.OPERATION in BATCH_OPERATIONS)
        srow = QHBoxLayout()
        srow.addWidget(self.save_settings_btn)
        srow.addStretch(1)
        lay.addLayout(srow)
        self.add_page(page, 1)

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.stat_table = DataTable(self.STAT_COLS)
        self.after_preview = PreviewTable()
        self.before_preview = PreviewTable()
        self.detail_preview = PreviewTable()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.after_preview, "Result (first rows)")
        self.tabs.addTab(self.before_preview, "Before (first rows)")
        self.tabs.addTab(self.detail_preview, self.DETAIL_TAB)
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.stat_table, 1)
        lay.addWidget(self.tabs, 3)
        lay.addWidget(QLabel(f"Nothing is written until you click {self.ACTION}. The original file is never changed."))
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

    # ------------------------------------------------------------------ source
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
        self.sheet_count = len(sheets)
        self.file_label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        self.sheet_box.blockSignals(True)
        self.sheet_box.clear()
        for s in sheets:
            self.sheet_box.addItem(s.name, s.name)
        self.sheet_box.blockSignals(False)
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self._format_changed()
        self._load_columns(advance=self.AUTO_ADVANCE)

    def _sheet_changed(self, *_args) -> None:
        if self.source and self.sheet_box.count():
            self.plan = None
            self._load_columns(advance=False)

    def _load_columns(self, advance: bool) -> None:
        src, sheet, header = self.source, self.sheet_box.currentData(), self.has_header.isChecked()

        def done(cols):
            if self.source != src:
                return
            self.columns = [str(c) for c in cols]
            self.columns_changed(self.columns)
            if advance:
                self.show_page(1)
            self.update_nav()

        self.run_background(peek_columns_with_header, src, sheet, header, plain=True, on_done=done,
                            text="Reading columns…")

    def _format_changed(self) -> None:
        self.keep_others.setEnabled(self.out_format.currentData() == "xlsx" and self.sheet_count > 1)
        if not self.keep_others.isEnabled():
            self.keep_others.setChecked(False)

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self):
        o = self.make_options()
        o.sheet = self.sheet_box.currentData()
        o.has_header = self.has_header.isChecked()
        o.keep_other_sheets = self.keep_others.isChecked()
        o.output_format = self.out_format.currentData()
        o.output_name = self.out_name.text().strip()
        o.output_dir = self.out_dir.text().strip()
        o.overwrite = self.overwrite.currentData()
        return o

    # ------------------------------------------------------------------ saved settings (for File Batch Processing)
    def settings_dict(self) -> dict:
        """The operation's settings without anything that belongs to one particular file."""
        d = self.make_options().to_dict()
        for key in ("sheet", "output_dir", "output_name"):
            d.pop(key, None)
        d["has_header"] = self.has_header.isChecked()
        d["output_format"] = self.out_format.currentData()
        d["overwrite"] = self.overwrite.currentData()
        return d

    def save_settings(self, name: str) -> None:
        """Store the current settings under `name` (replaces settings with the same name)."""
        self.ctx.templates.save(self.OPERATION, name, self.settings_dict(),
                                description="Saved from the screen for batch processing")

    def _save_settings_clicked(self) -> None:
        try:
            self.settings_dict()
        except ValueError as exc:
            self.report_error(str(exc))
            return
        name, ok = QInputDialog.getText(self, "Save settings", "Name for these settings:")
        if not ok or not name.strip():
            return
        try:
            self.save_settings(name.strip())
        except ValueError as exc:
            self.report_error(str(exc))
            return
        self.host.notify(f"Settings saved as '{name.strip()}'. Use them in File Batch Processing.", "success")

    # ------------------------------------------------------------------ navigation
    def ready_to_configure(self) -> bool:
        return bool(self.source)

    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: self.ACTION, 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(self.ready_to_configure() and not self.busy)
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and self.plan.can_run and not self.busy)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return self.ready_to_configure()
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(self.ENGINE.plan_job, self.primary_source(), opts, text="Working out the result…",
                                on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def primary_source(self) -> str:
        return self.source

    def input_files(self) -> list[str]:
        return [str(p) for p in self.plan.sources]

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary)
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.stat_table.set_rows(p.stats)
        self.stat_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.after_preview.set_engine(PreviewEngine.from_frame(p.preview, title="Result"))
        self.before_preview.set_engine(PreviewEngine.from_frame(p.before, title="Before"))
        has_detail = p.detail is not None
        self.tabs.setTabVisible(2, has_detail)
        if has_detail:
            self.detail_preview.set_engine(PreviewEngine.from_frame(p.detail, title="Rows"))
        self.tabs.setCurrentIndex(0)
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked(self.OPERATION, self.ENGINE.execute_job, plan, input_files=self.input_files(),
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(f"{result.summary}\n{self.result.path}")
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        self.host.notify(f"Saved {Path(self.result.path).name}", "success")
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
        self.sheet_count = 0
        self.file_label.setText("No file selected")
        self.sheet_box.clear()
        self.before_preview.set_engine(None)
        self.after_preview.set_engine(None)
        self.detail_preview.set_engine(None)
        self.reset_options()
        self.show_page(0)
