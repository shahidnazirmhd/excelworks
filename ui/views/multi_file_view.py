"""Base view for screens that work on MANY files with one configuration (Import/Export, Batch Files).

Select → Configure → Preview → Execute → Review. Subclasses supply:

  ENGINE / OPERATION / ACTION / PROMPT        engine module (plan_job + execute_job), history id, final button label
  PLAN_COLS / RESULT_COLS                     (key, label) columns of the per-file tables
  build_settings()                            widget with the screen's own settings (created once)
  make_options()                              the engine options (raises ValueError with a readable message)
  plan_args(files, options)                   arguments for ENGINE.plan_job after the JobContext
  plan_rows(plan) / plan_sample(plan)         rows of the per-file table / DataFrame for the sample preview
  result_rows(data)                           rows of the result table
  reset_settings()                            clear the screen's own settings
"""
from __future__ import annotations

import os
from pathlib import Path

import polars as pl
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from core.excel_reader import KIND_BY_EXT
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView

POLICIES = [("rename", "Keep existing files (add a number to the new name)"),
            ("overwrite", "Replace a file with the same name"), ("error", "Stop if a file already exists")]
FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]


def combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


def scan_folder(folder: str, recursive: bool, kinds=None) -> list[str]:
    """Supported spreadsheet / text files of a folder (never temp files such as ~$book.xlsx), sorted by name."""
    kinds = kinds or [e for e in KIND_BY_EXT if e != ".zip"]
    found: list[str] = []
    if recursive:
        for root, _dirs, names in os.walk(folder):
            found.extend(os.path.join(root, n) for n in names)
    else:
        found = [os.path.join(folder, n) for n in os.listdir(folder)]
    ok = [f for f in found if Path(f).suffix.lower() in kinds and not Path(f).name.startswith(("~$", "."))
          and os.path.isfile(f)]
    return sorted(ok, key=lambda f: f.lower())


class MultiFileView(OperationView):
    ENGINE = None
    OPERATION = ""
    ACTION = "Run"
    PROMPT = "Drop the files here (several allowed)"
    PLAN_COLS: list[tuple[str, str]] = []
    RESULT_COLS: list[tuple[str, str]] = []
    SAMPLE_TITLE = "Sample (first rows of the first file)"

    def __init__(self, ctx, host, title: str, subtitle: str):
        super().__init__(ctx, host, title, subtitle)
        self.files: list[str] = []
        self.plan = None
        self.result = None
        self._build_select()
        self._build_configure()
        self._build_preview()
        self._build_execute()
        self._build_review()
        self.show_page(0)

    # ------------------------------------------------------------------ hooks
    def build_settings(self) -> QWidget:
        raise NotImplementedError

    def make_options(self):
        raise NotImplementedError

    def plan_args(self, files: list[str], options) -> tuple:
        return (files, options)

    def plan_rows(self, plan) -> list[dict]:
        return []

    def plan_sample(self, plan) -> pl.DataFrame | None:
        return getattr(plan, "preview", None)

    def result_rows(self, data) -> list[dict]:
        return []

    def reset_settings(self) -> None:
        pass

    def files_changed(self) -> None:
        pass

    # ------------------------------------------------------------------ pages
    def _build_select(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.drop = FileDropZone(self.PROMPT)
        self.drop.files_selected.connect(self.add_files)
        self.drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.count_label = QLabel("No files chosen")
        self.count_label.setObjectName("Muted")
        self.subfolders = QCheckBox("Include subfolders when adding a folder")
        row = QHBoxLayout()
        folder_btn = QPushButton("Add folder…")
        folder_btn.clicked.connect(self._browse_folder)
        remove_btn = QPushButton("Remove selected")
        remove_btn.clicked.connect(self.remove_selected)
        clear_btn = QPushButton("Clear list")
        clear_btn.clicked.connect(self.clear_files)
        for b in (folder_btn, remove_btn, clear_btn):
            row.addWidget(b)
        row.addWidget(self.subfolders)
        row.addStretch(1)
        lay.addWidget(self.drop)
        lay.addWidget(self.file_list, 1)
        lay.addLayout(row)
        lay.addWidget(self.count_label)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(self.build_settings(), 1)
        card = Card()
        form = QFormLayout()
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = combo(POLICIES)
        form.addRow("Output folder", drow)
        form.addRow("If a file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        self.add_page(page, 1)

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.plan_table = DataTable(self.PLAN_COLS)
        self.sample = PreviewTable()
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.plan_table, 2)
        lay.addWidget(QLabel(self.SAMPLE_TITLE))
        lay.addWidget(self.sample, 2)
        lay.addWidget(QLabel(f"Nothing is written until you click {self.ACTION}. The original files are never changed."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Working through the files… you can cancel at any time. Each new file only appears when it is "
                       "complete; files already finished stay in the output folder.")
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
        self.result_table = DataTable(self.RESULT_COLS)
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.clicked.connect(self._open_folder)
        self.again_btn = QPushButton("Start again")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addWidget(self.result_table, 1)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ files
    def add_files(self, paths: list[str]) -> None:
        have = {f.lower() for f in self.files}
        added = 0
        for p in paths:
            if p.lower() not in have:
                have.add(p.lower())
                self.files.append(p)
                self.file_list.addItem(QListWidgetItem(p))
                added += 1
        if added:
            self.host.register_files(paths)
            if not self.out_dir.text().strip():
                self.out_dir.setText(str(Path(self.files[0]).parent / self.default_output_folder()))
        self._files_updated()

    def default_output_folder(self) -> str:
        return "output"

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder with the files")
        if folder:
            self.add_folder(folder)

    def add_folder(self, folder: str) -> int:
        try:
            found = scan_folder(folder, self.subfolders.isChecked())
        except OSError as exc:
            self.host.notify(f"The folder could not be read: {exc.strerror or exc}", "error")
            return 0
        if not found:
            self.host.notify("That folder has no spreadsheet or text files.", "warning")
            return 0
        self.add_files(found)
        return len(found)

    def remove_selected(self) -> None:
        drop = {i.text().lower() for i in self.file_list.selectedItems()}
        self.files = [f for f in self.files if f.lower() not in drop]
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._files_updated()

    def clear_files(self) -> None:
        self.files = []
        self.file_list.clear()
        self._files_updated()

    def _files_updated(self) -> None:
        self.plan = None
        n = len(self.files)
        self.count_label.setText(f"{n:,} file(s) chosen" if n else "No files chosen")
        self.files_changed()
        self.update_nav()

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: self.ACTION, 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.files) and not self.busy)
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and self.plan.can_run and not self.busy)

    def collect_options(self):
        o = self.make_options()
        o.output_dir = self.out_dir.text().strip()
        o.overwrite = self.overwrite.currentData()
        return o

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.files)
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(self.ENGINE.plan_job, *self.plan_args(list(self.files), opts),
                                text="Checking the files…", on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary)
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.plan_table.set_rows(self.plan_rows(p))
        sample = self.plan_sample(p)
        self.sample.set_engine(PreviewEngine.from_frame(sample, title="Sample") if sample is not None else None)
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def input_files(self) -> list[str]:
        return [str(f) for f in self.files]

    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked(self.OPERATION, self.ENGINE.execute_job, plan, input_files=self.input_files(),
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result
        data = result.data
        self.review_summary.setText(result.summary)
        warnings = list(getattr(data, "warnings", []))
        self.review_warnings.setText("\n".join("⚠ " + w for w in warnings[:20]))
        self.review_warnings.setVisible(bool(warnings))
        self.result_table.set_rows(self.result_rows(data))
        self.host.notify(result.summary, "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Cancelled. Files already finished stay in the output folder.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        folder = self.out_dir.text().strip()
        if self.result and self.result.output_files:
            reveal_in_file_manager(self.result.output_files[0])
        elif folder:
            reveal_in_file_manager(folder)

    def reset(self) -> None:
        self.plan = self.result = None
        self.files = []
        self.file_list.clear()
        self.plan_table.set_rows([])
        self.result_table.set_rows([])
        self.sample.set_engine(None)
        self.reset_settings()
        self.count_label.setText("No files chosen")
        self.show_page(0)
