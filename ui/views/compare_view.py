"""Compare Excel: choose OLD and NEW files, pick key columns, preview the differences, write a report."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTabWidget, QVBoxLayout,
                               QWidget)

from core import compare_engine as ce
from core.excel_reader import list_sheets
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.table_op_view import POLICIES, combo, peek_columns_with_header

DUPS = [("error", "Stop and tell me"), ("first", "Use the first record"), ("last", "Use the last record")]
STAT_COLS = [("category", "Result"), ("count", "Records"), ("note", "Note")]
TABS = [("Added", "Added (new file only)"), ("Deleted", "Deleted (old file only)"),
        ("Modified", "Changed cells"), ("Modified Rows", "Modified records"), ("Unchanged", "Unchanged")]


def _both_columns(old: str, old_sheet: str, new: str, new_sheet: str, header: bool):
    return (peek_columns_with_header(old, old_sheet, header), peek_columns_with_header(new, new_sheet, header))


class CompareView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Compare Excel",
                         "Find added, deleted and modified records between an old and a new worksheet.")
        self.old: str | None = None
        self.new: str | None = None
        self.common: list[str] = []
        self.plan: ce.ComparePlan | None = None
        self.result: ce.CompareResult | None = None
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
        self.old_drop = FileDropZone("1. Drop the OLD (original) file")
        self.new_drop = FileDropZone("2. Drop the NEW (updated) file")
        self.old_label, self.new_label = QLabel("No old file selected"), QLabel("No new file selected")
        for drop, which in ((self.old_drop, "old"), (self.new_drop, "new")):
            drop.files_selected.connect(lambda paths, w=which: self._choose(w, paths))
            drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        for lab in (self.old_label, self.new_label):
            lab.setObjectName("Muted")
        for w in (self.old_drop, self.old_label, self.new_drop, self.new_label):
            lay.addWidget(w)
        lay.addStretch(1)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        card = Card()
        form = QFormLayout()
        self.old_sheet, self.new_sheet = QComboBox(), QComboBox()
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        for w in (self.old_sheet, self.new_sheet):
            w.currentIndexChanged.connect(self._reload_columns)
        self.has_header.toggled.connect(self._reload_columns)
        self.key_list = QListWidget()
        self.key_list.setMaximumHeight(100)
        self.all_columns = QCheckBox("Compare all other columns that both files have")
        self.all_columns.setChecked(True)
        self.col_list = QListWidget()
        self.col_list.setMaximumHeight(100)
        self.all_columns.toggled.connect(lambda on: self.col_list.setEnabled(not on))
        self.col_list.setEnabled(False)
        self.trim = QCheckBox("Ignore spaces at the start and end")
        self.trim.setChecked(True)
        self.ignore_case = QCheckBox("Ignore upper/lower case")
        self.blank_empty = QCheckBox("Treat an empty cell and a blank text as the same")
        self.blank_empty.setChecked(True)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setDecimals(6)
        self.tolerance.setRange(0, 1e12)
        self.tolerance.setToolTip("Numbers that differ by no more than this are equal")
        self.dups = combo(DUPS)
        self.unchanged = QCheckBox("Also list the unchanged records in the report")
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("Leave empty: compare_<old>_vs_<new>")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = combo(POLICIES)
        form.addRow("Old worksheet", self.old_sheet)
        form.addRow("New worksheet", self.new_sheet)
        form.addRow("", self.has_header)
        form.addRow("Key columns (tick one or more)", self.key_list)
        form.addRow("", self.all_columns)
        form.addRow("Or only these columns", self.col_list)
        form.addRow("", self.trim)
        form.addRow("", self.ignore_case)
        form.addRow("", self.blank_empty)
        form.addRow("Number tolerance", self.tolerance)
        form.addRow("A key appears twice", self.dups)
        form.addRow("", self.unchanged)
        form.addRow("Report file name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If the file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        lay.addStretch(1)
        self.add_page(page, 1)

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.stat_table = DataTable(STAT_COLS)
        self.stat_table.setMinimumHeight(200)
        self.tabs = QTabWidget()
        self.previews: dict[str, PreviewTable] = {}
        for key, label in TABS:
            self.previews[key] = PreviewTable()
            self.tabs.addTab(self.previews[key], label)
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.stat_table, 1)
        lay.addWidget(self.tabs, 3)
        lay.addWidget(QLabel("Nothing is written until you click Create report. The files are never changed."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Writing the report… you can cancel at any time; the file only appears when complete.")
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
        self.again_btn = QPushButton("Compare other files")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_warnings)
        lay.addStretch(1)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ select
    def _choose(self, which: str, paths: list[str]) -> None:
        path = paths[0]
        if path.lower().endswith(".zip"):
            self.host.notify("Extract the ZIP first: this compares one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, plain=True, text="Reading worksheets…",
                            on_done=lambda sheets, w=which, p=path: self._file_ready(w, p, sheets))

    def _file_ready(self, which: str, path: str, sheets) -> None:
        box, label = (self.old_sheet, self.old_label) if which == "old" else (self.new_sheet, self.new_label)
        setattr(self, which, path)
        self.plan = None
        label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        box.blockSignals(True)
        box.clear()
        for s in sheets:
            box.addItem(s.name, s.name)
        box.blockSignals(False)
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self._reload_columns()

    def _reload_columns(self, *_a) -> None:
        if not (self.old and self.new and self.old_sheet.count() and self.new_sheet.count()):
            self.update_nav()
            return
        old, new = self.old, self.new
        self.plan = None

        def done(cols):
            if (self.old, self.new) != (old, new):
                return
            oc, nc = cols
            lows = {c.strip().lower() for c in oc}
            self.common = [c for c in nc if c.strip().lower() in lows]
            for lst in (self.key_list, self.col_list):
                lst.clear()
                for c in self.common:
                    item = QListWidgetItem(c)
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    lst.addItem(item)
            if self.key_list.count():
                self.key_list.item(0).setCheckState(Qt.CheckState.Checked)
            self.update_nav()

        self.run_background(_both_columns, old, self.old_sheet.currentData(), new, self.new_sheet.currentData(),
                            self.has_header.isChecked(), plain=True, on_done=done, text="Reading columns…")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def _checked(self, lst: QListWidget) -> list[str]:
        return [lst.item(i).text() for i in range(lst.count()) if lst.item(i).checkState() == Qt.CheckState.Checked]

    def collect_options(self) -> ce.CompareOptions:
        keys = self._checked(self.key_list)
        if not keys:
            raise ValueError("Tick at least one key column.")
        columns = None
        if not self.all_columns.isChecked():
            columns = self._checked(self.col_list)
            if not columns:
                raise ValueError("Tick the columns to compare, or choose to compare all columns.")
        return ce.CompareOptions(
            keys=keys, columns=columns, old_sheet=self.old_sheet.currentData(), new_sheet=self.new_sheet.currentData(),
            has_header=self.has_header.isChecked(), trim=self.trim.isChecked(), ignore_case=self.ignore_case.isChecked(),
            blank_equals_empty=self.blank_empty.isChecked(), tolerance=self.tolerance.value(),
            duplicate_keys=self.dups.currentData(), include_unchanged=self.unchanged.isChecked(),
            output_dir=self.out_dir.text().strip(), output_name=self.out_name.text().strip(),
            overwrite=self.overwrite.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Compare →", 2: "Create report", 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.old and self.new and self.common) and not self.busy)
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and self.plan.can_run and not self.busy)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            if self.old and self.new and not self.common:
                self.report_error("The two worksheets have no column names in common, so they cannot be compared.")
            return bool(self.old and self.new and self.common)
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(ce.plan_job, self.old, self.new, opts, text="Comparing…", on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.stat_table.set_rows(p.stat_rows())
        self.stat_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        for i, (key, label) in enumerate(TABS):
            frame = p.previews.get(key)
            self.tabs.setTabVisible(i, frame is not None)
            if frame is not None:
                shown = f"{label} ({p.counts.get(key.lower().replace(' ', '_'), frame.height):,})" \
                    if key in ("Added", "Deleted") else label
                self.tabs.setTabText(i, shown)
                self.previews[key].set_engine(PreviewEngine.from_frame(frame, title=key))
        self.tabs.setCurrentIndex(0)
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("compare_excel", ce.execute_compare, plan, input_files=[str(p) for p in plan.sources],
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
        self.old = self.new = self.plan = self.result = None
        self.common = []
        self.old_label.setText("No old file selected")
        self.new_label.setText("No new file selected")
        for w in (self.old_sheet, self.new_sheet, self.key_list, self.col_list):
            w.clear()
        for p in self.previews.values():
            p.set_engine(None)
        self.show_page(0)
