"""Combine Worksheets: edit the worksheets of one workbook (rename, copy, delete, reorder, hide) or combine
several worksheets into one table. Select → Configure → Preview → Execute → Review."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from core import worksheet_engine as we
from core.excel_reader import list_sheets
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView

MODES = [("edit", "Rename, copy, delete, reorder or hide worksheets (new workbook)"),
         ("combine", "Combine several worksheets into one table")]
MATCH = [("name", "Same column name"), ("position", "Same column position")]
COLUMNS = [("union", "Keep all columns"), ("common", "Only columns found in every sheet"),
           ("first", "Only the columns of the first sheet")]
FORMATS = [("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
           ("txt", "Text (.txt)")]
POLICIES = [("rename", "Keep existing files (add a number to the new name)"),
            ("overwrite", "Replace a file with the same name"), ("error", "Stop if the file already exists")]
PLAN_COLS = [("#", "#"), ("name", "Worksheet"), ("source", "From"), ("change", "Change"), ("rows", "Rows"),
             ("visible", "Visible")]
NAME_COL, FROM_COL, ROWS_COL, VIS_COL = 0, 1, 2, 3


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class WorksheetView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Combine Worksheets",
                         "Rename, copy, delete, reorder, extract or combine the worksheets of one workbook.")
        self.source: str | None = None
        self.infos: list = []
        self.plan: we.WorksheetPlan | None = None
        self.result: we.WorksheetResult | None = None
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
        self.drop = FileDropZone("Drop the workbook to work on")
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
        self.mode = _combo(MODES)
        form.addRow("What do you want to do?", self.mode)

        # --- edit panel
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["New name (click to edit)", "From worksheet", "Rows", "Visible"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(NAME_COL, 260)
        self.table.setColumnWidth(FROM_COL, 200)
        self.table.setColumnWidth(ROWS_COL, 90)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(200)
        buttons = QHBoxLayout()
        for text, slot in (("Move up", lambda: self._move(-1)), ("Move down", lambda: self._move(1)),
                           ("Duplicate", self._duplicate), ("Delete", self._delete), ("Reset", self._reset_layout)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch(1)
        edit = QWidget()
        el = QVBoxLayout(edit)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(QLabel("Worksheets of the new workbook, in order. Delete the ones you do not want "
                            "(deleting all but some = extract those worksheets)."))
        el.addWidget(self.table)
        el.addLayout(buttons)

        # --- combine panel
        self.sheet_list = QListWidget()
        self.sheet_list.setMaximumHeight(150)
        self.match = _combo(MATCH)
        self.column_mode = _combo(COLUMNS)
        self.add_sheet_col = QCheckBox("Add a column with the worksheet name")
        self.add_sheet_col.setChecked(True)
        self.combine_format = _combo(FORMATS)
        comb = QWidget()
        cl = QFormLayout(comb)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addRow("Worksheets to combine", self.sheet_list)
        cl.addRow("Match columns by", self.match)
        cl.addRow("Columns not in every sheet", self.column_mode)
        cl.addRow("", self.add_sheet_col)
        cl.addRow("Output format", self.combine_format)

        self.mode_stack = QStackedWidget()
        self.mode_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self.mode_stack.addWidget(edit)
        self.mode_stack.addWidget(comb)
        form.addRow(self.mode_stack)

        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("<file name>_edited   (or _combined)")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = _combo(POLICIES)
        form.addRow("New file name", self.out_name)
        form.addRow("Output folder", drow)
        form.addRow("If the file exists", self.overwrite)
        card.body.addLayout(form)
        lay.addWidget(card)
        lay.addStretch(1)
        self.add_page(page, 1)
        self.mode.currentIndexChanged.connect(lambda: self.mode_stack.setCurrentIndex(self.mode.currentIndex()))

    def _build_preview(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        self.plan_summary = QLabel("")
        self.plan_summary.setObjectName("SectionTitle")
        self.plan_summary.setWordWrap(True)
        self.plan_warnings = QLabel("")
        self.plan_warnings.setWordWrap(True)
        self.plan_table = DataTable(PLAN_COLS)
        lay.addWidget(self.plan_summary)
        lay.addWidget(self.plan_warnings)
        lay.addWidget(self.plan_table, 1)
        lay.addWidget(QLabel("Nothing is written until you click Create. The original file is never changed."))
        self.add_page(page, 2)

    def _build_execute(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        label = QLabel("Working… you can cancel at any time; the new file only appears when it is complete.")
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

    # ------------------------------------------------------------------ select
    def _files_chosen(self, paths: list[str]) -> None:
        if len(paths) > 1:
            self.host.notify("This works on one workbook at a time; using the first file.", "warning")
        path = paths[0]
        if path.lower().endswith(".zip"):
            self.host.notify("Extract the ZIP first: this works on one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, plain=True, text="Reading worksheets…",
                            on_done=lambda sheets, p=path: self._source_ready(p, sheets))

    def _source_ready(self, path: str, sheets) -> None:
        self.source, self.infos, self.plan = path, list(sheets), None
        self.file_label.setText(f"{path}  —  {len(sheets)} worksheet(s)")
        self.host.register_files([path])
        self.sheet_list.clear()
        for s in sheets:
            item = QListWidgetItem(s.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if s.visible else Qt.CheckState.Unchecked)
            self.sheet_list.addItem(item)
        self._reset_layout()
        editable = Path(path).suffix.lower() in (".xlsx", ".xlsm")
        self.mode.model().item(0).setEnabled(editable)
        self.mode.setCurrentIndex(0 if editable else 1)
        if not editable:
            self.host.notify("Editing worksheets needs .xlsx/.xlsm; combining is available for this file.", "info")
        if not self.out_dir.text().strip():
            self.out_dir.setText(str(Path(path).parent))
        self.show_page(1)

    # ------------------------------------------------------------------ edit table
    def _add_row(self, spec: we.SheetSpec, rows: int | None, index: int | None = None) -> None:
        r = self.table.rowCount() if index is None else index
        self.table.insertRow(r)
        name = QTableWidgetItem(spec.name)
        src = QTableWidgetItem(spec.source)
        src.setFlags(src.flags() & ~Qt.ItemFlag.ItemIsEditable)
        src.setData(Qt.ItemDataRole.UserRole, spec.source)
        cnt = QTableWidgetItem("" if rows is None else f"{rows:,}")
        cnt.setFlags(cnt.flags() & ~Qt.ItemFlag.ItemIsEditable)
        vis = QTableWidgetItem()
        vis.setFlags((vis.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
        vis.setCheckState(Qt.CheckState.Checked if spec.visible else Qt.CheckState.Unchecked)
        for c, it in enumerate((name, src, cnt, vis)):
            self.table.setItem(r, c, it)

    def _rows_of(self, source: str) -> int | None:
        info = next((i for i in self.infos if i.name == source), None)
        return None if info is None or info.rows is None else max(info.rows - 1, 0)

    def _reset_layout(self) -> None:
        self.table.setRowCount(0)
        for spec in we.default_layout(self.infos):
            self._add_row(spec, self._rows_of(spec.source))

    def collect_layout(self) -> list[we.SheetSpec]:
        out = []
        for r in range(self.table.rowCount()):
            out.append(we.SheetSpec(self.table.item(r, FROM_COL).data(Qt.ItemDataRole.UserRole),
                                    self.table.item(r, NAME_COL).text().strip(),
                                    self.table.item(r, VIS_COL).checkState() == Qt.CheckState.Checked))
        return out

    def _selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _move(self, delta: int) -> None:
        r = self._selected_row()
        t = r + delta
        if r < 0 or not 0 <= t < self.table.rowCount():
            return
        specs = self.collect_layout()
        specs[r], specs[t] = specs[t], specs[r]
        self._load_layout(specs)
        self.table.selectRow(t)

    def _load_layout(self, specs: list[we.SheetSpec]) -> None:
        self.table.setRowCount(0)
        for s in specs:
            self._add_row(s, self._rows_of(s.source))

    def _duplicate(self) -> None:
        r = self._selected_row()
        if r < 0:
            return
        specs = self.collect_layout()
        base = specs[r]
        new = we.SheetSpec(base.source, we.unique_name(f"{base.name} copy", [s.name for s in specs]), base.visible)
        specs.insert(r + 1, new)
        self._load_layout(specs)
        self.table.selectRow(r + 1)

    def _delete(self) -> None:
        r = self._selected_row()
        if r < 0:
            return
        if self.table.rowCount() <= 1:
            self.host.notify("A workbook needs at least one worksheet.", "warning")
            return
        self.table.removeRow(r)

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> we.WorksheetOptions:
        mode = self.mode.currentData()
        chosen = [self.sheet_list.item(i).text() for i in range(self.sheet_list.count())
                  if self.sheet_list.item(i).checkState() == Qt.CheckState.Checked]
        return we.WorksheetOptions(
            mode=mode, output_dir=self.out_dir.text().strip(), output_name=self.out_name.text().strip(),
            overwrite=self.overwrite.currentData(), layout=self.collect_layout() if mode == "edit" else [],
            combine_sheets=chosen, match=self.match.currentData(), column_mode=self.column_mode.currentData(),
            add_source_sheet=self.add_sheet_col.isChecked(), combine_format=self.combine_format.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Preview →", 2: "Create", 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.source))
        elif self.page == 2:
            ok = self.plan is not None and not self.plan.conflict
            if ok and self.plan.options.mode == "edit" and not self.plan.changed:
                ok = False
            self.next_btn.setEnabled(ok)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.source)
        if index == 1:
            self.table.clearSelection()
            self.run_background(we.plan_job, self.source, self.collect_options(), text="Planning…",
                                on_done=self._plan_ready)
            return False
        if index == 2:
            return self.plan is not None and not self.plan.conflict
        return True

    def _plan_ready(self, result) -> None:
        self.plan = result.data
        self.plan_summary.setText(self.plan.summary())
        self.plan_warnings.setText("\n".join("⚠ " + w for w in self.plan.warnings))
        self.plan_warnings.setVisible(bool(self.plan.warnings))
        self.plan_table.set_rows(self.plan.to_rows())
        self.plan_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)        # keep plan order
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        cfg = plan.options.to_dict()
        self.run_tracked("worksheet_operations", we.execute_worksheets, plan, input_files=[str(plan.source)],
                         config=cfg, on_done=self._executed, on_fail=self._execute_failed,
                         on_cancel=self._execute_cancelled)

    def _executed(self, result) -> None:
        self.result = result.data
        if self.plan:
            self.plan.release()
        self.review_summary.setText(f"{result.summary}\n{self.result.path}")
        self.review_warnings.setText("\n".join("⚠ " + w for w in self.result.warnings))
        self.review_warnings.setVisible(bool(self.result.warnings))
        self.host.notify("New file created.", "success")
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
        self.source, self.plan, self.result, self.infos = None, None, None, []
        self.file_label.setText("No file selected")
        self.table.setRowCount(0)
        self.show_page(0)
