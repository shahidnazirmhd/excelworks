"""File Batch Processing: apply one saved configuration of an operation to many files."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
                               QWidget)

from core import batch_engine as be
from ui.components.card import Card
from ui.views.multi_file_view import MultiFileView, combo

FORMAT_CHOICES = [("", "As saved in the settings"), ("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"),
                  ("tsv", "Tab separated (.tsv)"), ("txt", "Text (.txt)")]


class BatchFilesView(MultiFileView):
    ENGINE = be
    OPERATION = "batch_files"
    ACTION = "Process all files"
    PROMPT = "Drop the files to process (Excel, CSV, TSV or TXT — several allowed)"
    SAMPLE_TITLE = "Result for the first file that was tested (first rows)"
    PLAN_COLS = [("file", "File"), ("sheet", "Worksheet"), ("rows", "Rows (estimate)"), ("status", "Status")]
    RESULT_COLS = [("file", "File"), ("status", "Result"), ("rows_in", "Rows in"), ("rows_out", "Rows out"),
                   ("output", "New file"), ("message", "Message")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "File Batch Processing",
                         "Run the same saved settings over many files and get a report of what happened to each.")

    def default_output_folder(self) -> str:
        return "batch output"

    # ------------------------------------------------------------------ settings page
    def build_settings(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        card = Card()
        form = QFormLayout()
        self.operation = combo([(op.id, op.label) for op in be.OPERATIONS.values()])
        self.template = combo([])
        self.refresh_btn = QPushButton("Refresh")
        self.open_op_btn = QPushButton("Open this operation…")
        trow = QHBoxLayout()
        trow.addWidget(self.template, 1)
        trow.addWidget(self.refresh_btn)
        trow.addWidget(self.open_op_btn)
        self.template_info = QLabel("")
        self.template_info.setObjectName("Muted")
        self.template_info.setWordWrap(True)
        self.sheet = QLineEdit()
        self.sheet.setPlaceholderText("Leave empty to use the first worksheet of every file")
        self.out_format = combo(FORMAT_CHOICES)
        self.on_error = combo([("continue", "Skip a file with a problem and report it"),
                               ("stop", "Stop at the first problem")])
        self.report = QCheckBox("Write a batch report (an Excel file listing the result for every file)")
        self.report.setChecked(True)
        self.operation.currentIndexChanged.connect(self.reload_templates)
        self.template.currentIndexChanged.connect(self._template_changed)
        self.refresh_btn.clicked.connect(self.reload_templates)
        self.open_op_btn.clicked.connect(lambda: self.host.navigate(self.operation.currentData()))
        form.addRow("Operation", self.operation)
        form.addRow("Saved settings", trow)
        form.addRow("", self.template_info)
        form.addRow("Worksheet", self.sheet)
        form.addRow("Output format", self.out_format)
        form.addRow("On a problem", self.on_error)
        form.addRow("", self.report)
        card.body.addLayout(form)
        lay.addWidget(card)
        hint = QLabel("Saved settings come from the operation screens: configure the operation once on a sample file, "
                      "press 'Save these settings for batch processing…', then choose them here.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        self._records: dict = {}
        self.reload_templates()
        return wrap

    def refresh(self) -> None:
        self.reload_templates()

    def reload_templates(self, *_args) -> None:
        if not hasattr(self, "template"):
            return
        op = self.operation.currentData()
        keep = self.template.currentData()
        try:
            records = self.ctx.templates.list(op) if op else []
        except Exception:                                  # noqa: BLE001 - the screen still works without a database
            records = []
        self._records = {r.name: r for r in records}
        self.template.blockSignals(True)
        self.template.clear()
        for r in records:
            self.template.addItem(r.name, r.name)
        if keep in self._records:
            self.template.setCurrentIndex(self.template.findData(keep))
        self.template.blockSignals(False)
        self._template_changed()

    def _template_changed(self, *_args) -> None:
        rec = self._records.get(self.template.currentData())
        label = be.OPERATIONS[self.operation.currentData()].label
        if rec is None:
            self.template_info.setText(f"No saved settings for {label} yet. Open the operation, configure it on a "
                                       "sample file and press 'Save these settings for batch processing…'.")
        else:
            self.template_info.setText(f"Saved {rec.updated_at[:16].replace('T', ' ')}"
                                       + (f" • last used {rec.last_used_at[:16].replace('T', ' ')}"
                                          if rec.last_used_at else ""))

    def make_options(self) -> be.BatchOptions:
        name = self.template.currentData()
        rec = self.ctx.templates.get(self.operation.currentData(), name) if name else None
        if rec is None:
            raise be.BatchConfigError("Choose saved settings. If there are none, save them from the operation screen "
                                      "first ('Save these settings for batch processing…').")
        return be.BatchOptions(operation=self.operation.currentData(), settings=rec.config, template=rec.name,
                               sheet=self.sheet.text().strip(), output_format=self.out_format.currentData(),
                               on_error=self.on_error.currentData(), write_report=self.report.isChecked())

    def reset_settings(self) -> None:
        self.sheet.clear()
        self.reload_templates()

    # ------------------------------------------------------------------ tables
    def plan_rows(self, plan) -> list[dict]:
        return [{"file": i.source.name, "sheet": i.sheet, "rows": "" if i.rows is None else f"{i.rows:,}",
                 "status": i.status if not i.message else f"{i.status}: {i.message}"} for i in plan.items]

    def result_rows(self, data) -> list[dict]:
        return [{"file": Path(f.source).name, "status": f.status, "rows_in": f.rows_in, "rows_out": f.rows_out,
                 "output": Path(f.output).name if f.output else "", "message": f.message} for f in data.files]
