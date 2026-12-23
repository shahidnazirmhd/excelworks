"""Saved Workflows: run a saved workflow on new files."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
                               QWidget)

from core import workflow_engine as we
from ui.components.card import Card
from ui.views.multi_file_view import MultiFileView, combo

FORMAT_CHOICES = [("", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"), ("tsv", "Tab separated (.tsv)"),
                  ("txt", "Text (.txt)")]


class SavedWorkflowsView(MultiFileView):
    ENGINE = we
    OPERATION = "saved_workflows"
    ACTION = "Run workflow"
    PROMPT = "Drop the files to run the workflow on (Excel, CSV, TSV or TXT — several allowed)"
    SAMPLE_TITLE = "Final result for the file the workflow was tested on (first rows)"
    PLAN_COLS = [("file", "File"), ("sheet", "Worksheet"), ("status", "Status")]
    RESULT_COLS = [("file", "File"), ("status", "Result"), ("rows", "Rows out"), ("output", "New file"),
                   ("message", "Message")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Saved Workflows",
                         "Run a saved chain of operations on new files and get one result file per input.")

    def default_output_folder(self) -> str:
        return "workflow output"

    # ------------------------------------------------------------------ settings page
    def build_settings(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        card = Card()
        form = QFormLayout()
        self.workflow = combo([])
        self.refresh_btn = QPushButton("Refresh")
        self.edit_btn = QPushButton("Edit in Workflow Builder")
        self.build_btn = QPushButton("Open Workflow Builder")
        wrow = QHBoxLayout()
        wrow.addWidget(self.workflow, 1)
        wrow.addWidget(self.refresh_btn)
        wrow.addWidget(self.edit_btn)
        self.steps_label = QLabel("")
        self.steps_label.setWordWrap(True)
        self.steps_label.setObjectName("Muted")
        self.sheet = QLineEdit()
        self.sheet.setPlaceholderText("Leave empty to use the first worksheet of every file")
        self.out_format = combo(FORMAT_CHOICES)
        self.on_error = combo([("continue", "Skip a file with a problem and report it"),
                               ("stop", "Stop at the first problem")])
        self.report = QCheckBox("Write a workflow report (an Excel file with the result of every file and step)")
        self.report.setChecked(True)
        form.addRow("Workflow", wrow)
        form.addRow("", self.steps_label)
        form.addRow("Worksheet", self.sheet)
        form.addRow("Output format", self.out_format)
        form.addRow("On a problem", self.on_error)
        form.addRow("", self.report)
        card.body.addLayout(form)
        lay.addWidget(card)
        hint = QLabel("Each file goes through every step in order; the result of a step is the input of the next. Only the "
                      "final file is written. Create workflows in the Workflow Builder.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addWidget(self.build_btn)
        lay.addStretch(1)
        self.refresh_btn.clicked.connect(self.reload_workflows)
        self.workflow.currentIndexChanged.connect(self._workflow_changed)
        self.edit_btn.clicked.connect(self._edit)
        self.build_btn.clicked.connect(lambda: self.host.navigate("workflow_builder"))
        self._records: dict = {}
        self.reload_workflows()
        return wrap

    def refresh(self) -> None:
        self.reload_workflows()

    def reload_workflows(self, *_a) -> None:
        if not hasattr(self, "workflow"):
            return
        keep = self.workflow.currentData()
        try:
            records = self.ctx.templates.list("workflow")
        except Exception:                                  # noqa: BLE001
            records = []
        self._records = {r.name: r for r in records}
        self.workflow.blockSignals(True)
        self.workflow.clear()
        for r in records:
            self.workflow.addItem(r.name, r.name)
        if keep in self._records:
            self.workflow.setCurrentIndex(self.workflow.findData(keep))
        self.workflow.blockSignals(False)
        self._workflow_changed()

    def _workflow_changed(self, *_a) -> None:
        rec = self._records.get(self.workflow.currentData())
        self.edit_btn.setEnabled(rec is not None)
        if rec is None:
            self.steps_label.setText("No saved workflows yet. Build one in the Workflow Builder.")
            return
        try:
            wf = we.Workflow.from_config(rec.name, rec.config, rec.description)
        except we.WorkflowConfigError as exc:
            self.steps_label.setText(str(exc))
            return
        text = "  →  ".join(f"{i}. {s.label}" for i, s in enumerate(wf.steps, 1))
        self.steps_label.setText((wf.description + "\n" if wf.description else "") + text)

    def _edit(self) -> None:
        name = self.workflow.currentData()
        if name:
            self.ctx.workflow_to_edit = name
            self.host.navigate("workflow_builder")

    def selected_workflow(self) -> we.Workflow:
        rec = self._records.get(self.workflow.currentData())
        if rec is None:
            raise we.WorkflowConfigError("Choose a saved workflow. If there is none, build one in the Workflow Builder.")
        rec = self.ctx.templates.get("workflow", rec.name) or rec            # marks it as used
        return we.Workflow.from_config(rec.name, rec.config, rec.description)

    def make_options(self) -> we.RunOptions:
        self.selected_workflow()                                              # validates that one is chosen
        return we.RunOptions(sheet=self.sheet.text().strip(), output_format=self.out_format.currentData(),
                             on_error=self.on_error.currentData(), write_report=self.report.isChecked())

    def plan_args(self, files, options) -> tuple:
        return (files, self.selected_workflow(), options)

    # ------------------------------------------------------------------ tables
    def plan_rows(self, plan) -> list[dict]:
        return [{"file": i.source.name, "sheet": i.sheet, "status": i.status if not i.message
                 else f"{i.status}: {i.message}"} for i in plan.items]

    def result_rows(self, data) -> list[dict]:
        return [{"file": Path(f.source).name, "status": f.status, "rows": f.rows_out,
                 "output": Path(f.output).name if f.output else "", "message": f.message} for f in data.files]

    def reset_settings(self) -> None:
        self.sheet.clear()
        self.reload_workflows()
