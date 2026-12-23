"""Column Mapping: choose files, define (or load) the target layout, preview per file, write mapped files."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from core import mapping_engine as me
from core.excel_reader import list_sheets
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.table_op_view import FORMATS, POLICIES, combo, peek_columns_with_header

SHEETS = [("first", "First worksheet of each file"), ("all", "All visible worksheets")]
MODES = [("separate", "One mapped file per input file"), ("combined", "One combined file with all rows")]
UNMAPPED = [("drop", "Leave them out"), ("keep", "Keep them after the target columns")]
ON_ERROR = [("skip", "Skip unreadable files and report them"), ("stop", "Stop at the first problem")]
STAT_COLS = [("file", "File"), ("sheet", "Worksheet"), ("rows", "Rows"), ("mapped", "Targets found"),
             ("blank", "Blank targets"), ("unmapped", "Unmapped columns"), ("note", "Note")]


def first_sheet_columns(files: list[str], header: bool) -> list[list[str]]:
    """Columns of the first worksheet of every readable file (unreadable files are ignored)."""
    out = []
    for f in files:
        try:
            sheets = list_sheets(f)
            out.append([str(c) for c in peek_columns_with_header(f, sheets[0].name, header)])
        except Exception:                                   # noqa: BLE001 - one bad file must not stop suggestions
            continue
    return out


class MappingView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Column Mapping",
                         "Rename and standardise the columns of many files to one target layout.")
        self.files: list[str] = []
        self.plan: me.MappingPlan | None = None
        self.result: me.MappingResult | None = None
        self._build_select()
        self._build_configure()
        self._build_preview()
        self._build_execute()
        self._build_review()
        self.show_page(0)
        self.refresh_saved()

    # ------------------------------------------------------------------ pages
    def _build_select(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.drop = FileDropZone("Drop the files to map (several allowed)")
        self.drop.files_selected.connect(self.add_files)
        self.drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.count_label = QLabel("No files selected")
        self.count_label.setObjectName("Muted")
        row = QHBoxLayout()
        for text, slot in (("Remove selected", self._remove_selected), ("Clear list", self.clear_files)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addWidget(self.drop)
        lay.addWidget(self.file_list, 1)
        lay.addLayout(row)
        lay.addWidget(self.count_label)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        card = Card()
        card.body.addWidget(QLabel("Target columns, in output order. Aliases are other names for the same column "
                                   "(comma separated)."))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Target column", "Aliases", "Fill with when missing", "Required"])
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 200)
        self.table.setColumnWidth(1, 330)
        self.table.setColumnWidth(2, 170)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(170)
        row1 = QHBoxLayout()
        for text, slot in (("Suggest from the files", self.suggest), ("+ Add target", lambda: self.add_target()),
                           ("Remove", self.remove_target), ("Move up", lambda: self.move(-1)),
                           ("Move down", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row1.addWidget(b)
        row1.addStretch(1)
        row2 = QHBoxLayout()
        self.saved_box = QComboBox()
        self.saved_box.setMinimumWidth(200)
        for text, slot in (("Load", self.load_saved), ("Save as…", self.ask_save), ("Delete", self.delete_saved),
                           ("Import file…", self.import_file), ("Export file…", self.export_file)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            if text == "Load":
                row2.addWidget(QLabel("Saved mappings"))
                row2.addWidget(self.saved_box)
            row2.addWidget(b)
        row2.addStretch(1)
        card.body.addWidget(self.table, 1)
        card.body.addLayout(row1)
        card.body.addLayout(row2)
        lay.addWidget(card, 2)
        opts = Card()
        form = QFormLayout()
        self.loose = QCheckBox("Ignore case, extra spaces and the characters _ - . / when matching names")
        self.loose.setChecked(True)
        self.unmapped = combo(UNMAPPED)
        self.sheets = combo(SHEETS)
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.mode = combo(MODES)
        self.add_file_col = QCheckBox("Add a column with the source file name")
        self.file_col = QLineEdit("Source File")
        self.add_sheet_col = QCheckBox("Add a column with the worksheet name")
        self.sheet_col = QLineEdit("Source Sheet")
        self.on_error = combo(ON_ERROR)
        self.out_format = combo(FORMATS)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("Combined file name (default: mapped_combined)")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = combo(POLICIES)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        form.addRow("", self.loose)
        form.addRow("Other columns", self.unmapped)
        form.addRow("Worksheets", self.sheets)
        form.addRow("", self.has_header)
        form.addRow("Output", self.mode)
        form.addRow("", self.add_file_col)
        form.addRow("File column name", self.file_col)
        form.addRow("", self.add_sheet_col)
        form.addRow("Worksheet column name", self.sheet_col)
        form.addRow("Problem files", self.on_error)
        form.addRow("Output format", self.out_format)
        form.addRow("Combined file name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If a file exists", self.overwrite)
        opts.body.addLayout(form)
        lay.addWidget(opts, 3)
        self.add_page(page, 1)
        self._mode_changed()

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.unit_table = DataTable(STAT_COLS)
        self.unit_table.setMinimumHeight(160)
        self.matrix_preview = PreviewTable()
        self.mapped_preview = PreviewTable()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.matrix_preview, "Which column goes where")
        self.tabs.addTab(self.mapped_preview, "Mapped data (first file, first rows)")
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.unit_table, 1)
        lay.addWidget(self.tabs, 2)
        lay.addWidget(QLabel("Nothing is written until you click Map columns. The original files are never changed."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Mapping and writing… you can cancel at any time; files created so far are removed again.")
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
        self.review_files = QListWidget()
        self.review_warnings = QLabel("")
        self.review_warnings.setWordWrap(True)
        buttons = QHBoxLayout()
        self.open_btn = QPushButton("Open output folder")
        self.open_btn.clicked.connect(self._open_folder)
        self.again_btn = QPushButton("Map other files")
        self.again_btn.clicked.connect(self.reset)
        buttons.addWidget(self.open_btn)
        buttons.addWidget(self.again_btn)
        buttons.addStretch(1)
        lay.addWidget(self.review_summary)
        lay.addWidget(self.review_files, 1)
        lay.addWidget(self.review_warnings)
        lay.addLayout(buttons)
        self.add_page(page, 4)

    # ------------------------------------------------------------------ files
    def add_files(self, paths: list[str]) -> None:
        known = {p.lower() for p in self.files}
        added = []
        for p in paths:
            if p.lower() not in known and not p.lower().endswith(".zip"):
                added.append(p)
                known.add(p.lower())
        if len(added) < len(paths):
            self.host.notify("ZIP archives and files already in the list were ignored.", "info")
        self.files += added
        self.plan = None
        if added:
            self.host.register_files(added)
            if not self.out_dir.text().strip():
                self.out_dir.setText(str(Path(added[0]).parent))
        self._refresh_list()

    def _refresh_list(self) -> None:
        self.file_list.clear()
        self.file_list.addItems([f"{i}.  {Path(p).name}      ({Path(p).parent})" for i, p in enumerate(self.files, 1)])
        self.count_label.setText(f"{len(self.files)} file(s) selected" if self.files else "No files selected")
        self.update_nav()

    def _remove_selected(self) -> None:
        rows = {self.file_list.row(i) for i in self.file_list.selectedItems()}
        self.files = [p for i, p in enumerate(self.files) if i not in rows]
        self.plan = None
        self._refresh_list()

    def clear_files(self) -> None:
        self.files = []
        self.plan = None
        self._refresh_list()

    # ------------------------------------------------------------------ mapping table
    def add_target(self, target: me.TargetColumn | None = None) -> None:
        tg = target or me.TargetColumn("")
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, text in enumerate((tg.name, ", ".join(tg.aliases), tg.default)):
            self.table.setItem(r, c, QTableWidgetItem(text))
        req = QTableWidgetItem()
        req.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        req.setCheckState(Qt.CheckState.Checked if tg.required else Qt.CheckState.Unchecked)
        self.table.setItem(r, 3, req)

    def _targets(self) -> list[me.TargetColumn]:
        out = []
        for r in range(self.table.rowCount()):
            aliases = [a.strip() for a in self.table.item(r, 1).text().split(",") if a.strip()]
            out.append(me.TargetColumn(self.table.item(r, 0).text().strip(), aliases, self.table.item(r, 2).text(),
                                       self.table.item(r, 3).checkState() == Qt.CheckState.Checked))
        return out

    def definition(self) -> me.MappingDefinition:
        return me.MappingDefinition(self._targets(), self.loose.isChecked(), self.unmapped.currentData())

    def set_definition(self, m: me.MappingDefinition) -> None:
        self.table.setRowCount(0)
        for tg in m.targets:
            self.add_target(tg)
        self.loose.setChecked(m.loose_match)
        self.unmapped.setCurrentIndex(max(0, self.unmapped.findData(m.unmapped)))
        self.plan = None

    def remove_target(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def move(self, delta: int) -> None:
        r = self.table.currentRow()
        targets = self._targets()
        if r < 0 or not 0 <= r + delta < len(targets):
            return
        targets[r], targets[r + delta] = targets[r + delta], targets[r]
        self.set_definition(me.MappingDefinition(targets, self.loose.isChecked(), self.unmapped.currentData()))
        self.table.selectRow(r + delta)

    def suggest(self, then_show: bool = False) -> None:
        if not self.files:
            self.host.notify("Add files first.", "warning")
            return

        def done(lists):
            if not lists:
                self.report_error("None of the files could be read, so no mapping can be suggested.")
                return
            self.set_definition(me.suggest_mapping(lists, self.loose.isChecked()))
            if then_show:
                self.show_page(1)

        self.run_background(first_sheet_columns, list(self.files), self.has_header.isChecked(), plain=True,
                            on_done=done, text="Reading column names…")

    # ------------------------------------------------------------------ saved mappings
    def refresh_saved(self) -> None:
        self.saved_box.clear()
        for rec in self.ctx.templates.list("mapping"):
            self.saved_box.addItem(rec.name, rec.name)

    def save_mapping(self, name: str) -> None:
        m = self.definition()
        me.validate_mapping(m)
        self.ctx.templates.save("mapping", name, m.to_dict(), description=f"{len(m.targets)} target columns")
        self.refresh_saved()
        self.saved_box.setCurrentIndex(max(0, self.saved_box.findData(name.strip())))

    def ask_save(self) -> None:
        name, ok = QInputDialog.getText(self, "Save mapping", "Name for this mapping:", text=self.saved_box.currentText())
        if ok and name.strip():
            try:
                self.save_mapping(name)
                self.host.notify(f"Mapping '{name.strip()}' saved.", "success")
            except ValueError as exc:
                self.report_error(str(exc))

    def load_saved(self) -> None:
        name = self.saved_box.currentData()
        rec = self.ctx.templates.get("mapping", name) if name else None
        if rec is None:
            self.host.notify("There is no saved mapping selected.", "warning")
            return
        self.set_definition(me.MappingDefinition.from_dict(rec.config))
        self.host.notify(f"Mapping '{name}' loaded.", "info")

    def delete_saved(self) -> None:
        name = self.saved_box.currentData()
        if name:
            self.ctx.templates.delete("mapping", name)
            self.refresh_saved()

    def import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import a mapping", "", "Mapping files (*.json)")
        if path:
            try:
                self.set_definition(me.load_mapping_file(path))
            except ValueError as exc:
                self.report_error(str(exc))

    def export_file(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export the mapping", "mapping.json", "Mapping files (*.json)")
        if path:
            try:
                me.save_mapping_file(path, self.definition())
                self.host.notify("Mapping exported.", "success")
            except ValueError as exc:
                self.report_error(str(exc))

    # ------------------------------------------------------------------ options
    def _mode_changed(self) -> None:
        combined = self.mode.currentData() == "combined"
        for w in (self.add_file_col, self.file_col, self.add_sheet_col, self.sheet_col, self.out_name):
            w.setEnabled(combined)

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> me.MappingOptions:
        if not self.files:
            raise ValueError("Add at least one file to map.")
        return me.MappingOptions(
            files=list(self.files), mapping=self.definition(), sheets=self.sheets.currentData(),
            has_header=self.has_header.isChecked(), output_mode=self.mode.currentData(),
            output_format=self.out_format.currentData(), output_dir=self.out_dir.text().strip(),
            output_name=self.out_name.text().strip(), overwrite=self.overwrite.currentData(),
            add_source_file=self.add_file_col.isChecked(), source_file_column=self.file_col.text(),
            add_source_sheet=self.add_sheet_col.isChecked(), source_sheet_column=self.sheet_col.text(),
            on_error=self.on_error.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Map columns", 3: "Working…", 4: "Done"}[index])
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

    def can_leave(self, index: int) -> bool:
        if index == 0:
            if not self.files:
                return False
            if self.table.rowCount() == 0:           # first visit: start from a suggestion
                self.suggest(then_show=True)
                return False
            return True
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(me.plan_job, opts, text="Mapping…", on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and self.plan.can_run
        return True

    def _plan_ready(self, result) -> None:
        self.plan = p = result.data
        self.plan_summary.setText(p.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in p.warnings))
        self.plan_warnings.setVisible(bool(p.warnings))
        self.unit_table.set_rows(p.units)
        self.unit_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.matrix_preview.set_engine(PreviewEngine.from_frame(p.matrix, title="Matrix"))
        self.mapped_preview.set_engine(PreviewEngine.from_frame(p.preview, title="Mapped"))
        self.tabs.setCurrentIndex(0)
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("column_mapping", me.execute_mapping, plan, input_files=[str(p) for p in plan.sources],
                         config=plan.options.to_dict(), on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        self.review_summary.setText(f"{result.summary}\n{self.result.rows:,} row(s) written")
        self.review_files.clear()
        self.review_files.addItems(self.result.paths)
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        self.host.notify(f"{len(self.result.paths)} file(s) created", "success")
        self.show_page(4)

    def _execute_failed(self, message: str) -> None:
        self.host.notify(message, "error")
        self.show_page(1)

    def _execute_cancelled(self) -> None:
        self.host.notify("Cancelled. Files created so far were removed.", "warning")
        self.show_page(2)

    def _open_folder(self) -> None:
        if self.result and self.result.paths:
            reveal_in_file_manager(self.result.paths[0])

    def reset(self) -> None:
        self.files, self.plan, self.result = [], None, None
        self.table.setRowCount(0)
        self.matrix_preview.set_engine(None)
        self.mapped_preview.set_engine(None)
        self._refresh_list()
        self.show_page(0)
