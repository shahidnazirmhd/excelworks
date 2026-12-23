"""Audit Reports: processing, quality, validation, reconciliation, duplicate and error reports from the audit trail."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTabWidget, QWidget)

from core import audit_report_engine as ar
from ui.components.card import PageHeader, StatCard
from ui.components.data_table import DataTable
from ui.views.base import BaseView
from ui.views.formatting import operation_label

PERIOD_LABELS = [("all", "All time"), ("today", "Today"), ("7d", "Last 7 days"), ("30d", "Last 30 days"),
                 ("month", "This month"), ("custom", "Custom dates…")]
STATUS_LABELS = [("", "Any result"), ("success", "Succeeded"), ("failed", "Failed"), ("cancelled", "Cancelled")]
KPI_ORDER = ("Runs", "Succeeded", "Failed", "Success rate", "Records processed", "Total time")


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class AuditReportsView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Audit Reports", "Reports built from the audit trail of everything that was run."))
        self.report_kind = _combo(list(ar.REPORTS.items()))
        self.period = _combo(PERIOD_LABELS)
        self.date_from = QLineEdit()
        self.date_from.setPlaceholderText("From YYYY-MM-DD")
        self.date_to = QLineEdit()
        self.date_to.setPlaceholderText("To YYYY-MM-DD")
        self.operation = _combo([("", "All operations")])
        self.status = _combo(STATUS_LABELS)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search summaries, errors, file names…")
        self.search.setClearButtonEnabled(True)
        self.paths = QCheckBox("Include folder paths in exports and the table")
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        for w in (self.report_kind, self.period, self.date_from, self.date_to):
            row1.addWidget(w)
        row1.addStretch(1)
        row2.addWidget(self.operation)
        row2.addWidget(self.status)
        row2.addWidget(self.search, 1)
        row2.addWidget(self.paths)
        self.root.addLayout(row1)
        self.root.addLayout(row2)

        self.kpi_row = QHBoxLayout()
        self.kpi_cards: dict[str, StatCard] = {}
        for name in KPI_ORDER:
            card = StatCard(name, "–")
            self.kpi_cards[name] = card
            self.kpi_row.addWidget(card)
        self.root.addLayout(self.kpi_row)

        self.message = QLabel("")
        self.message.setObjectName("Muted")
        self.message.setWordWrap(True)
        self.tabs = QTabWidget()
        self.table = DataTable([("c", "")])
        self.extra_tables: dict[str, DataTable] = {}
        self.root.addWidget(self.message)
        self.root.addWidget(self.tabs, 1)

        buttons = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.export_xlsx_btn = QPushButton("Export to Excel…")
        self.export_csv_btn = QPushButton("Export to CSV…")
        for b in (self.refresh_btn, self.export_xlsx_btn, self.export_csv_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.root.addLayout(buttons)

        self.report: ar.Report | None = None
        self._loading = False
        for w in (self.report_kind, self.period, self.operation, self.status):
            w.currentIndexChanged.connect(self.rebuild)
        self.paths.toggled.connect(self.rebuild)
        self.search.textChanged.connect(self.rebuild)
        self.date_from.editingFinished.connect(self.rebuild)
        self.date_to.editingFinished.connect(self.rebuild)
        self.refresh_btn.clicked.connect(self.refresh)
        self.export_xlsx_btn.clicked.connect(lambda: self.export_clicked("xlsx"))
        self.export_csv_btn.clicked.connect(lambda: self.export_clicked("csv"))
        self.entries: list[dict] = []
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.entries = self.ctx.history.audit_rows()
        keep = self.operation.currentData()
        ops = sorted({e["operation"] for e in self.entries}, key=operation_label)
        self._loading = True
        self.operation.clear()
        self.operation.addItem("All operations", "")
        for op in ops:
            self.operation.addItem(operation_label(op), op)
        self.operation.setCurrentIndex(max(0, self.operation.findData(keep)))
        self._loading = False
        self.rebuild()

    def filters(self) -> ar.AuditFilter:
        return ar.AuditFilter(period=self.period.currentData(), date_from=self.date_from.text(),
                              date_to=self.date_to.text(), operation=self.operation.currentData() or "",
                              status=self.status.currentData() or "", search=self.search.text(),
                              include_paths=self.paths.isChecked())

    def rebuild(self, *_args) -> None:
        if self._loading:
            return
        custom = self.period.currentData() == "custom"
        self.date_from.setEnabled(custom)
        self.date_to.setEnabled(custom)
        try:
            report = ar.build_report(self.report_kind.currentData(), self.entries, self.filters(), operation_label)
        except ar.AuditReportError as exc:
            self.report = None
            self.message.setText(f"⚠ {exc}")
            self._set_tables(None)
            return
        self.report = report
        self.message.setText("  ".join(report.notes[:1]) if not report.table.height else "")
        shown = dict(report.kpis)
        for name, card in self.kpi_cards.items():
            card.set_value(shown.get(name, "–"))
        self._set_tables(report)

    def _set_tables(self, report: ar.Report | None) -> None:
        """One tab per frame (the report, then its extra sheets); a table is rebuilt because the columns differ."""
        self.tabs.clear()
        frames = {"Report": report.table, **report.extra} if report else {"Report": None}
        self.extra_tables = {}
        for i, (name, df) in enumerate(frames.items()):
            columns = [(c, c) for c in df.columns] if df is not None else [("c", "")]
            table = DataTable(columns)
            table.set_rows([{c: ("" if v is None else v) for c, v in row.items()} for row in df.iter_rows(named=True)]
                           if df is not None else [])
            self.tabs.addTab(table, name)
            if i == 0:
                self.table = table
            else:
                self.extra_tables[name] = table
        self.export_xlsx_btn.setEnabled(report is not None)
        self.export_csv_btn.setEnabled(report is not None)

    # ------------------------------------------------------------------ export
    def do_export(self, path: str, fmt: str | None = None) -> Path | None:
        if self.report is None:
            self.host.notify("Fix the filters first.", "warning")
            return None
        try:
            out = ar.export_report(self.report, path, fmt, self.filters())
        except ar.AuditReportError as exc:
            self.host.notify(str(exc), "error")
            return None
        self.host.notify(f"Report saved: {out.name}", "success")
        return out

    def export_clicked(self, fmt: str) -> None:
        name = ar.REPORTS[self.report_kind.currentData()].replace(" ", "_")
        path, _ = QFileDialog.getSaveFileName(self, "Export report", f"{name}.{fmt}",
                                              "Excel workbook (*.xlsx)" if fmt == "xlsx" else "CSV (*.csv)")
        if path:
            self.do_export(path, fmt)
