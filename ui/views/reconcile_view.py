"""Excel Reconciliation: sources A and B, key and amount column pairs, tolerance, preview, report."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from core import reconcile_engine as re_
from core.excel_reader import list_sheets
from core.preview_engine import PreviewEngine
from ui.components.card import Card
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.components.preview_table import PreviewTable
from ui.views.history_views import reveal_in_file_manager
from ui.views.operation_base import OperationView
from ui.views.table_op_view import POLICIES, combo, peek_columns_with_header

DUPS = [("sum", "Add up their amounts (e.g. split payments)"), ("error", "Stop and tell me")]
STAT_COLS = [("category", "Result"), ("count", "Keys"), ("amount", "Amount"), ("note", "Note")]
TABS = [("Matched", "Matched"), ("Differences", "Differences"), ("Only in A", "Only in A"),
        ("Only in B", "Only in B")]


class PairRow(QWidget):
    """One A column ↔ B column pair."""

    def __init__(self, cols_a: list[str], cols_b: list[str], on_remove):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        self.a, self.b = QComboBox(), QComboBox()
        self.a.addItems(cols_a)
        self.b.addItems(cols_b)
        remove = QPushButton("✕")
        remove.setFixedWidth(32)
        remove.clicked.connect(lambda: on_remove(self))
        lay.addWidget(QLabel("A"))
        lay.addWidget(self.a, 1)
        lay.addWidget(QLabel("↔  B"))
        lay.addWidget(self.b, 1)
        lay.addWidget(remove)


class PairList(QWidget):
    def __init__(self, host, what: str):
        super().__init__()
        self.host, self.what = host, what
        self.cols_a: list[str] = []
        self.cols_b: list[str] = []
        self.rows: list[PairRow] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.box = QVBoxLayout()
        add = QPushButton(f"+ Add {what}")
        add.clicked.connect(lambda: self.add())
        lay.addLayout(self.box)
        lay.addWidget(add)

    def set_columns(self, a: list[str], b: list[str], preselect: str | None) -> None:
        self.cols_a, self.cols_b = a, b
        for r in list(self.rows):
            self._drop(r)
        row = self.add()
        if preselect and preselect in a:
            row.a.setCurrentText(preselect)
            lows = {c.lower(): c for c in b}
            if preselect.lower() in lows:
                row.b.setCurrentText(lows[preselect.lower()])

    def add(self) -> PairRow:
        row = PairRow(self.cols_a, self.cols_b, self._remove)
        self.rows.append(row)
        self.box.addWidget(row)
        return row

    def _remove(self, row: PairRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify(f"Keep at least one {self.what}.", "warning")
            return
        self._drop(row)

    def _drop(self, row: PairRow) -> None:
        self.rows.remove(row)
        self.box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def values(self) -> tuple[list[str], list[str]]:
        return [r.a.currentText() for r in self.rows], [r.b.currentText() for r in self.rows]


def _both_columns(a: str, sa: str, b: str, sb: str, header: bool):
    return peek_columns_with_header(a, sa, header), peek_columns_with_header(b, sb, header)


class ReconcileView(OperationView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Excel Reconciliation",
                         "Match two sources on keys and compare their amounts with a tolerance.")
        self.src_a: str | None = None
        self.src_b: str | None = None
        self.columns_ready = False
        self.plan: re_.ReconcilePlan | None = None
        self.result: re_.ReconcileResult | None = None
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
        self.drop_a = FileDropZone("1. Drop source A (e.g. your ledger)")
        self.drop_b = FileDropZone("2. Drop source B (e.g. the bank statement)")
        self.label_a, self.label_b = QLabel("No file for A"), QLabel("No file for B")
        for drop, which in ((self.drop_a, "a"), (self.drop_b, "b")):
            drop.files_selected.connect(lambda paths, w=which: self._choose(w, paths))
            drop.files_rejected.connect(lambda bad: self.host.notify("Unsupported file type ignored.", "warning"))
        for lab in (self.label_a, self.label_b):
            lab.setObjectName("Muted")
        for w in (self.drop_a, self.label_a, self.drop_b, self.label_b):
            lay.addWidget(w)
        lay.addStretch(1)
        self.add_page(page, 0)

    def _build_configure(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        card = Card()
        form = QFormLayout()
        self.sheet_a, self.sheet_b = QComboBox(), QComboBox()
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        for w in (self.sheet_a, self.sheet_b):
            w.currentIndexChanged.connect(self._reload_columns)
        self.has_header.toggled.connect(self._reload_columns)
        self.keys = PairList(self.host, "key pair")
        self.amounts = PairList(self.host, "amount pair")
        self.tol = QDoubleSpinBox()
        self.tol.setDecimals(4)
        self.tol.setRange(0, 1e12)
        self.tol.setValue(0.01)
        self.tol_pct = QDoubleSpinBox()
        self.tol_pct.setDecimals(4)
        self.tol_pct.setRange(0, 100)
        self.tol_pct.setSuffix(" %")
        self.dups = combo(DUPS)
        self.trim = QCheckBox("Ignore spaces at the start and end of keys")
        self.trim.setChecked(True)
        self.ignore_case = QCheckBox("Ignore upper/lower case in keys")
        self.ignore_case.setChecked(True)
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("Leave empty: reconciliation_<A>_vs_<B>")
        self.out_dir = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(browse)
        self.overwrite = combo(POLICIES)
        form.addRow("Worksheet of A", self.sheet_a)
        form.addRow("Worksheet of B", self.sheet_b)
        form.addRow("", self.has_header)
        form.addRow("Key columns", self.keys)
        form.addRow("Amount columns", self.amounts)
        form.addRow("Tolerance (amount)", self.tol)
        form.addRow("Tolerance (percent)", self.tol_pct)
        form.addRow("Same key on several records", self.dups)
        form.addRow("", self.trim)
        form.addRow("", self.ignore_case)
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
        self.again_btn = QPushButton("Reconcile other files")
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
            self.host.notify("Extract the ZIP first: this works on one workbook at a time.", "warning")
            return
        self.run_background(list_sheets, path, plain=True, text="Reading worksheets…",
                            on_done=lambda sheets, w=which, p=path: self._file_ready(w, p, sheets))

    def _file_ready(self, which: str, path: str, sheets) -> None:
        box, label = (self.sheet_a, self.label_a) if which == "a" else (self.sheet_b, self.label_b)
        setattr(self, f"src_{which}", path)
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
        self.columns_ready = False
        if not (self.src_a and self.src_b and self.sheet_a.count() and self.sheet_b.count()):
            self.update_nav()
            return
        a, b = self.src_a, self.src_b
        self.plan = None

        def done(cols):
            if (self.src_a, self.src_b) != (a, b):
                return
            ca, cb = cols
            self.keys.set_columns(ca, cb, next((c for c in ca if c.lower() in {x.lower() for x in cb}), None))
            amount_guess = next((c for c in ca if "amount" in c.lower() or "amt" in c.lower()), None)
            self.amounts.set_columns(ca, cb, amount_guess)
            self.columns_ready = bool(ca and cb)
            self.update_nav()

        self.run_background(_both_columns, a, self.sheet_a.currentData(), b, self.sheet_b.currentData(),
                            self.has_header.isChecked(), plain=True, on_done=done, text="Reading columns…")

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if folder:
            self.out_dir.setText(folder)

    def collect_options(self) -> re_.ReconcileOptions:
        ka, kb = self.keys.values()
        aa, ab = self.amounts.values()
        if not ka or not aa:
            raise ValueError("Choose at least one key pair and one amount pair.")
        return re_.ReconcileOptions(
            keys_a=ka, keys_b=kb, amounts_a=aa, amounts_b=ab, sheet_a=self.sheet_a.currentData(),
            sheet_b=self.sheet_b.currentData(), has_header=self.has_header.isChecked(), trim=self.trim.isChecked(),
            ignore_case=self.ignore_case.isChecked(), tolerance=self.tol.value(), tolerance_pct=self.tol_pct.value(),
            duplicate_keys=self.dups.currentData(), output_dir=self.out_dir.text().strip(),
            output_name=self.out_name.text().strip(), overwrite=self.overwrite.currentData())

    # ------------------------------------------------------------------ navigation
    def on_enter(self, index: int) -> None:
        self.next_btn.setText({0: "Next →", 1: "Reconcile →", 2: "Create report", 3: "Working…", 4: "Done"}[index])
        self.next_btn.setVisible(index in (0, 1, 2))
        self.back_btn.setVisible(index in (1, 2))
        self.update_nav()
        if index == 3:
            self._start_execute()

    def update_nav(self) -> None:
        if self.page == 0:
            self.next_btn.setEnabled(bool(self.src_a and self.src_b and self.columns_ready) and not self.busy)
        elif self.page == 2:
            self.next_btn.setEnabled(self.plan is not None and self.plan.can_run and not self.busy)

    def can_leave(self, index: int) -> bool:
        if index == 0:
            return bool(self.src_a and self.src_b and self.columns_ready)
        if index == 1:
            try:
                opts = self.collect_options()
            except ValueError as exc:
                self.report_error(str(exc))
                return False
            self.run_background(re_.plan_job, self.src_a, self.src_b, opts, text="Reconciling…",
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
        self.stat_table.set_rows(p.stat_rows())
        self.stat_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        c = p.counts
        counts = {"Matched": c["matched"], "Differences": c["differences"], "Only in A": c["only_a"],
                  "Only in B": c["only_b"]}
        for i, (key, label) in enumerate(TABS):
            self.tabs.setTabText(i, f"{label} ({counts[key]:,})")
            self.previews[key].set_engine(PreviewEngine.from_frame(p.previews[key], title=key))
        self.tabs.setCurrentIndex(1 if c["differences"] else 0)
        self.show_page(2)

    # ------------------------------------------------------------------ execute / review
    def _start_execute(self) -> None:
        plan = self.plan
        self.run_tracked("reconciliation", re_.execute_reconcile, plan, input_files=[str(p) for p in plan.sources],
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
        self.src_a = self.src_b = self.plan = self.result = None
        self.columns_ready = False
        self.label_a.setText("No file for A")
        self.label_b.setText("No file for B")
        for w in (self.sheet_a, self.sheet_b):
            w.clear()
        for r in list(self.keys.rows):
            self.keys._drop(r)
        for r in list(self.amounts.rows):
            self.amounts._drop(r)
        for p in self.previews.values():
            p.set_engine(None)
        self.show_page(0)
