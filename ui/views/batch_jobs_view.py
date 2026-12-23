"""Batch Jobs: saved jobs (a batch or a workflow + where its files come from), a run queue and the run history."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from core import automation_engine as ae
from core import batch_engine as be
from services.automation_service import AutomationJob
from ui.components.flow_layout import FlowLayout
from ui.components.card import Card, PageHeader
from ui.components.data_table import DataTable
from ui.views.base import BaseView
from ui.views.formatting import fmt_datetime
from ui.views.multi_file_view import combo

FORMATS = [("", "As saved / Excel workbook"), ("xlsx", "Excel workbook (.xlsx)"), ("csv", "CSV (.csv)"),
           ("tsv", "Tab separated (.tsv)"), ("txt", "Text (.txt)")]
STATUS_TEXT = {"success": "Succeeded", "partial": "Some files failed", "failed": "Failed", "skipped": "Nothing to do",
               "checked": "Checked", "cancelled": "Cancelled", "": "Not run yet"}
TRIGGER_TEXT = {"manual": "Run by you", "scheduled": "Schedule", "missed": "Schedule (late)", "check": "Check only"}


class JobEditorDialog(QDialog):
    """Create or edit a job. `spec()` returns the JobSpec; accepting validates it first."""

    def __init__(self, ctx, name: str = "", spec: ae.JobSpec | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Job" if not name else f"Edit job: {name}")
        self.resize(720, 640)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.name = QLineEdit(name)
        self.name.setPlaceholderText("For example: Monthly branch files")
        self.kind = combo(list(ae.KINDS.items()))
        self.operation = combo([(op.id, op.label) for op in be.OPERATIONS.values()])
        self.template = combo([])
        self.workflow = combo([])
        self.input_mode = combo([("folder", "All matching files in a folder"), ("files", "A fixed list of files")])
        self.folder = QLineEdit()
        self.folder_btn = QPushButton("Browse…")
        self.recursive = QCheckBox("Include subfolders")
        self.patterns = QLineEdit(ae.DEFAULT_PATTERNS)
        self.only_new = QCheckBox("Only files that were not processed before (or changed since)")
        self.only_new.setChecked(True)
        self.min_age = QSpinBox()
        self.min_age.setRange(0, 86400)
        self.min_age.setValue(10)
        self.min_age.setSuffix(" seconds")
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.setMinimumHeight(90)
        self.add_files_btn = QPushButton("Add files…")
        self.remove_files_btn = QPushButton("Remove selected")
        self.out_dir = QLineEdit()
        self.out_btn = QPushButton("Browse…")
        self.sheet = QLineEdit()
        self.sheet.setPlaceholderText("Empty = the first worksheet of every file")
        self.out_format = combo(FORMATS)
        self.overwrite = combo([("rename", "Add a number to the name"), ("overwrite", "Replace the existing file"),
                                ("error", "Report a problem")])
        self.on_error = combo([("continue", "Skip a file with a problem and report it"),
                               ("stop", "Stop at the first problem")])
        self.report = QCheckBox("Write a report (an Excel file with the result of every file)")
        self.report.setChecked(True)
        self.refresh_btn = QPushButton("Refresh saved settings")
        self.message = QLabel("")
        self.message.setObjectName("Muted")
        self.message.setWordWrap(True)

        def row(*widgets) -> QHBoxLayout:
            r = QHBoxLayout()
            for i, w in enumerate(widgets):
                r.addWidget(w, 1 if i == 0 else 0)
            return r

        self._rows: dict[str, tuple] = {}

        def add(key: str, label: str, content) -> None:
            lab = QLabel(label)
            form.addRow(lab, content)
            self._rows[key] = (lab, content)

        add("name", "Job name", self.name)
        add("kind", "What the job runs", self.kind)
        add("operation", "Operation", self.operation)
        add("template", "Saved settings", row(self.template, self.refresh_btn))
        add("workflow", "Saved workflow", self.workflow)
        add("input_mode", "Files come from", self.input_mode)
        add("folder", "Input folder", row(self.folder, self.folder_btn))
        add("recursive", "", self.recursive)
        add("patterns", "File name patterns", self.patterns)
        add("only_new", "", self.only_new)
        add("min_age", "Skip files changed in the last", self.min_age)
        add("files", "Files", self.files)
        add("file_btns", "", row(self.add_files_btn, self.remove_files_btn))
        add("out_dir", "Output folder", row(self.out_dir, self.out_btn))
        add("sheet", "Worksheet", self.sheet)
        add("out_format", "Output format", self.out_format)
        add("overwrite", "If a result file exists", self.overwrite)
        add("on_error", "On a problem", self.on_error)
        add("report", "", self.report)
        form.addRow("", self.message)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self.kind.currentIndexChanged.connect(self._layout_changed)
        self.input_mode.currentIndexChanged.connect(self._layout_changed)
        self.operation.currentIndexChanged.connect(self.reload_choices)
        self.refresh_btn.clicked.connect(self.reload_choices)
        self.folder_btn.clicked.connect(self._browse_folder)
        self.out_btn.clicked.connect(self._browse_out)
        self.add_files_btn.clicked.connect(self._add_files)
        self.remove_files_btn.clicked.connect(self._remove_files)
        self.reload_choices()
        if spec is not None:
            self.load_spec(spec)
        self._layout_changed()

    # ------------------------------------------------------------------ helpers
    def _show(self, key: str, visible: bool) -> None:
        for w in self._rows[key]:
            if isinstance(w, QHBoxLayout):
                for i in range(w.count()):
                    item = w.itemAt(i).widget()
                    if item:
                        item.setVisible(visible)
            else:
                w.setVisible(visible)

    def _layout_changed(self, *_a) -> None:
        wf = self.kind.currentData() == "workflow"
        folder = self.input_mode.currentData() == "folder"
        for key, vis in (("operation", not wf), ("template", not wf), ("workflow", wf), ("folder", folder),
                         ("recursive", folder), ("patterns", folder), ("only_new", True), ("min_age", folder),
                         ("files", not folder), ("file_btns", not folder)):
            self._show(key, vis)
        self.only_new.setText("Only files that were not processed before (or changed since)")

    def reload_choices(self, *_a) -> None:
        keep_t, keep_w = self.template.currentData(), self.workflow.currentData()
        op = self.operation.currentData()
        try:
            templates = self.ctx.templates.list(op) if op else []
            workflows = self.ctx.templates.list("workflow")
        except Exception:                                   # noqa: BLE001
            templates, workflows = [], []
        self.template.clear()
        for r in templates:
            self.template.addItem(r.name, r.name)
        self.workflow.clear()
        for r in workflows:
            self.workflow.addItem(r.name, r.name)
        for box, keep in ((self.template, keep_t), (self.workflow, keep_w)):
            i = box.findData(keep)
            if i >= 0:
                box.setCurrentIndex(i)
        self.message.setText("" if templates or workflows else
                             "There are no saved settings or workflows yet. Use 'Save these settings' on an operation "
                             "screen, or build a workflow in the Workflow Builder.")

    def _browse_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose the input folder", self.folder.text())
        if d:
            self.folder.setText(d)

    def _browse_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose files", "",
                                                "Spreadsheets (*.xlsx *.xlsm *.xls *.csv *.tsv *.txt)")
        self.add_file_paths(paths)

    def add_file_paths(self, paths) -> None:
        have = {self.files.item(i).text().lower() for i in range(self.files.count())}
        for p in paths:
            if p.lower() not in have:
                have.add(p.lower())
                self.files.addItem(p)

    def _remove_files(self) -> None:
        for item in self.files.selectedItems():
            self.files.takeItem(self.files.row(item))

    # ------------------------------------------------------------------ values
    def load_spec(self, s: ae.JobSpec) -> None:
        self.kind.setCurrentIndex(max(0, self.kind.findData(s.kind)))
        self.operation.setCurrentIndex(max(0, self.operation.findData(s.operation or "data_cleaning")))
        self.reload_choices()
        for box, value in ((self.template, s.template), (self.workflow, s.workflow)):
            if box.findData(value) < 0 and value:                    # keep a missing reference visible
                box.addItem(f"{value} (not found)", value)
            box.setCurrentIndex(max(0, box.findData(value)))
        self.input_mode.setCurrentIndex(max(0, self.input_mode.findData(s.input_mode)))
        self.folder.setText(s.folder)
        self.recursive.setChecked(s.recursive)
        self.patterns.setText(s.patterns)
        self.only_new.setChecked(s.only_new)
        self.min_age.setValue(int(s.min_age_seconds))
        self.files.clear()
        self.files.addItems(s.files)
        self.out_dir.setText(s.output_dir)
        self.sheet.setText(s.sheet)
        self.out_format.setCurrentIndex(max(0, self.out_format.findData(s.output_format)))
        self.overwrite.setCurrentIndex(max(0, self.overwrite.findData(s.overwrite)))
        self.on_error.setCurrentIndex(max(0, self.on_error.findData(s.on_error)))
        self.report.setChecked(s.write_report)
        self._layout_changed()

    def spec(self) -> ae.JobSpec:
        wf = self.kind.currentData() == "workflow"
        return ae.JobSpec(
            kind=self.kind.currentData(), operation="" if wf else (self.operation.currentData() or ""),
            template="" if wf else (self.template.currentData() or ""),
            workflow=(self.workflow.currentData() or "") if wf else "",
            input_mode=self.input_mode.currentData(), folder=self.folder.text().strip(),
            recursive=self.recursive.isChecked(), patterns=self.patterns.text().strip() or ae.DEFAULT_PATTERNS,
            files=[self.files.item(i).text() for i in range(self.files.count())],
            only_new=self.only_new.isChecked(), min_age_seconds=self.min_age.value(),
            output_dir=self.out_dir.text().strip(), sheet=self.sheet.text().strip(),
            output_format=self.out_format.currentData(), overwrite=self.overwrite.currentData(),
            on_error=self.on_error.currentData(), write_report=self.report.isChecked())

    def _accept(self) -> None:
        try:
            ae.validate_name(self.name.text())
            ae.validate_spec(self.spec())
        except ae.AutomationConfigError as exc:
            self.message.setText(f"⚠ {exc}")
            return
        self.accept()


class BatchJobsView(BaseView):
    SCROLLS = False

    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Batch Jobs", "Saved jobs that run a batch or a workflow on a folder of files. "
                                                     "Run them yourself, queue several, or schedule them."))
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self.root.addWidget(scroll, 1)
        self.runner = host.automation
        self.jobs: list[AutomationJob] = []
        self._runs: dict = {}

        card = Card()
        self.table = DataTable([("name", "Job"), ("kind", "Type"), ("what", "Runs"), ("input", "Files"),
                                ("schedule", "Schedule"), ("last", "Last run"), ("status", "Last result")])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setMinimumHeight(190)
        card.body.addWidget(self.table)
        row = FlowLayout()
        self.new_btn = QPushButton("New job…")
        self.edit_btn = QPushButton("Edit…")
        self.dup_btn = QPushButton("Duplicate")
        self.delete_btn = QPushButton("Delete")
        self.forget_btn = QPushButton("Forget processed files")
        self.forget_btn.setToolTip("The next run will process every file in the folder again.")
        for b in (self.new_btn, self.edit_btn, self.dup_btn, self.delete_btn, self.forget_btn):
            row.addWidget(b)
        card.body.addLayout(row)
        row2 = FlowLayout()
        self.run_btn = QPushButton("Run selected")
        self.run_btn.setObjectName("Primary")
        self.check_btn = QPushButton("Check selected (nothing is written)")
        self.cancel_btn = QPushButton("Cancel running job")
        self.clear_btn = QPushButton("Clear waiting jobs")
        for b in (self.run_btn, self.check_btn, self.cancel_btn, self.clear_btn):
            row2.addWidget(b)
        card.body.addLayout(row2)
        self.queue_label = QLabel("")
        self.queue_label.setObjectName("Muted")
        self.queue_label.setWordWrap(True)
        card.body.addWidget(self.queue_label)
        lay.addWidget(card)

        hist = Card()
        top = FlowLayout()
        title = QLabel("Run history")
        title.setObjectName("CardTitle")
        self.h_status = combo([("", "Any result")] + [(k, v) for k, v in STATUS_TEXT.items() if k])
        self.h_search = QLineEdit()
        self.h_search.setPlaceholderText("Search job names and messages…")
        self.h_search.setClearButtonEnabled(True)
        self.h_selected = QCheckBox("Only the selected job")
        self.clear_hist_btn = QPushButton("Clear run history")
        top.addWidget(title)
        for w in (self.h_selected, self.h_status, self.h_search, self.clear_hist_btn):
            top.addWidget(w)
        hist.body.addLayout(top)
        self.history = DataTable([("started", "Started"), ("job", "Job"), ("trigger", "Started by"),
                                  ("status", "Result"), ("files", "Files"), ("message", "Details")])
        self.history.setMinimumHeight(190)
        hist.body.addWidget(self.history)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setObjectName("Muted")
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hist.body.addWidget(self.detail)
        lay.addWidget(hist, 1)

        self.new_btn.clicked.connect(self.new_clicked)
        self.edit_btn.clicked.connect(self.edit_clicked)
        self.dup_btn.clicked.connect(self.duplicate_selected)
        self.delete_btn.clicked.connect(self.delete_clicked)
        self.forget_btn.clicked.connect(self.forget_selected)
        self.run_btn.clicked.connect(lambda: self.run_selected())
        self.check_btn.clicked.connect(lambda: self.run_selected(dry_run=True))
        self.cancel_btn.clicked.connect(self.runner.cancel_current)
        self.clear_btn.clicked.connect(self.runner.clear_queue)
        self.clear_hist_btn.clicked.connect(self.clear_history_clicked)
        self.table.doubleClicked.connect(lambda *_: self.edit_clicked())
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.history.selectionModel().selectionChanged.connect(lambda *_: self._show_detail())
        for w in (self.h_status, self.h_selected):
            (w.currentIndexChanged if hasattr(w, "currentIndexChanged") else w.toggled).connect(self.reload_history)
        self.h_search.textChanged.connect(self.reload_history)
        self.runner.queue_changed.connect(self._queue_changed)
        self.runner.run_finished.connect(self._run_finished)
        self.runner.progress.connect(self._progress)
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.reload()

    def reload(self) -> None:
        keep = self.selected_ids()
        self.jobs = self.ctx.automation.list_jobs()
        rows = []
        for j in self.jobs:
            rows.append({"id": j.id, "name": j.name, "kind": "Workflow" if j.kind == "workflow" else "Batch",
                         "what": j.spec.what, "input": j.spec.source_text,
                         "schedule": j.schedule.describe() if j.scheduled else "Not scheduled",
                         "last": fmt_datetime(j.last_run_at), "status": STATUS_TEXT.get(j.last_status, j.last_status)})
        self.table.set_rows(rows)
        if keep:
            for r in range(self.table.model().rowCount()):
                rec = self.table.record_model.row_at(self.table.proxy.mapToSource(self.table.model().index(r, 0)).row())
                if rec["id"] in keep:
                    self.table.selectionModel().select(
                        self.table.model().index(r, 0),
                        self.table.selectionModel().SelectionFlag.Select | self.table.selectionModel().SelectionFlag.Rows)
        self._queue_changed()
        self.reload_history()
        self._update_buttons()

    def selected_ids(self) -> list[int]:
        ids = []
        for idx in self.table.selectionModel().selectedRows():
            ids.append(self.table.record_model.row_at(self.table.proxy.mapToSource(idx).row())["id"])
        return ids

    def reload_history(self, *_a) -> None:
        sel = self.selected_ids()
        job_id = sel[0] if self.h_selected.isChecked() and len(sel) == 1 else None
        runs = self.ctx.automation.runs(job_id=job_id, status=self.h_status.currentData() or "",
                                        search=self.h_search.text())
        self._runs = {r.id: r for r in runs}
        self.history.set_rows([{
            "id": r.id, "started": fmt_datetime(r.started_at), "job": r.job_name,
            "trigger": TRIGGER_TEXT.get(r.trigger, r.trigger), "status": STATUS_TEXT.get(r.status, r.status),
            "files": f"{r.files_done}/{r.files_total}" + (f" ({r.files_failed} failed)" if r.files_failed else "")
            if r.files_total else "", "message": r.error or r.summary} for r in runs])
        self._show_detail()

    def _show_detail(self) -> None:
        rec = self.history.selected_record()
        r = self._runs.get(rec["id"]) if rec else None
        if r is None:
            self.detail.setText("Select a run to see its full message and report.")
            return
        parts = [r.error or r.summary or "No message."]
        if r.report_path:
            parts.append(f"Report: {r.report_path}")
        self.detail.setText("\n".join(parts))

    # ------------------------------------------------------------------ editing
    def _selection_changed(self) -> None:
        self._update_buttons()
        if self.h_selected.isChecked():
            self.reload_history()

    def _update_buttons(self) -> None:
        n = len(self.selected_ids())
        for b in (self.run_btn, self.check_btn):
            b.setEnabled(n > 0)
        for b in (self.edit_btn, self.dup_btn, self.forget_btn):
            b.setEnabled(n == 1)
        self.delete_btn.setEnabled(n > 0)
        self.cancel_btn.setEnabled(self.runner.busy)
        self.clear_btn.setEnabled(bool(self.runner.queue))

    def save_job(self, name: str, spec: ae.JobSpec, job_id: int | None = None) -> int:
        jid = self.ctx.automation.save_job(name, spec, job_id)
        self.reload()
        return jid

    def new_clicked(self) -> None:
        self._edit_dialog(None)

    def edit_clicked(self) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            self._edit_dialog(self.ctx.automation.get(ids[0]))

    def _edit_dialog(self, job: AutomationJob | None) -> None:
        dlg = JobEditorDialog(self.ctx, job.name if job else "", job.spec if job else None, self)
        if job is None:
            dlg.name.setFocus()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.save_job(dlg.name.text(), dlg.spec(), job.id if job else None)
        except ae.AutomationConfigError as exc:
            self.host.notify(str(exc), "error")
            return
        self.host.notify(f"Job '{dlg.name.text().strip()}' saved.", "success")

    def duplicate_selected(self) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            try:
                self.ctx.automation.duplicate(ids[0])
            except ae.AutomationConfigError as exc:
                self.host.notify(str(exc), "error")
            self.reload()

    def delete_selected(self) -> int:
        ids = self.selected_ids()
        for i in ids:
            if self.runner.is_queued(i):
                self.host.notify("A job that is running or waiting cannot be deleted. Cancel it first.", "warning")
                continue
            self.ctx.automation.delete_job(i)
        self.reload()
        return len(ids)

    def delete_clicked(self) -> None:
        ids = self.selected_ids()
        if ids and QMessageBox.question(self, "Delete jobs", f"Delete {len(ids)} job(s)? The run history is kept."
                                        ) == QMessageBox.StandardButton.Yes:
            self.delete_selected()

    def forget_selected(self) -> int:
        ids = self.selected_ids()
        n = 0
        for i in ids:
            n += self.ctx.automation.clear_seen(i)
        self.host.notify(f"{n} processed file(s) forgotten. The next run processes the whole folder again.", "info")
        return n

    def clear_history_clicked(self) -> None:
        if QMessageBox.question(self, "Clear run history", "Delete the list of runs? The audit log is not affected."
                                ) == QMessageBox.StandardButton.Yes:
            self.ctx.automation.clear_runs()
            self.reload_history()

    # ------------------------------------------------------------------ running
    def run_selected(self, dry_run: bool = False) -> int:
        """Queue the selected jobs, in the order of the list. Returns how many were queued."""
        queued = 0
        for i in self.selected_ids():
            if self.runner.enqueue(i, "manual", dry_run):
                queued += 1
        if not queued and self.selected_ids():
            self.host.notify("Those jobs are already running or waiting.", "warning")
        self._queue_changed()
        return queued

    def _queue_changed(self) -> None:
        cur = self.runner.current
        parts = []
        if cur:
            parts.append(f"Running: {cur.name}" + (" (check only)" if cur.dry_run else ""))
        if self.runner.queue:
            parts.append("Waiting: " + ", ".join(q.name for q in self.runner.queue))
        self.queue_label.setText("   •   ".join(parts) if parts else "Nothing is running or waiting.")
        self._update_buttons()

    def _progress(self, pct: int, message: str) -> None:
        cur = self.runner.current
        if cur:
            self.queue_label.setText(f"Running: {cur.name} — {pct}% {message}")

    def _run_finished(self, run_id: int, status: str) -> None:
        self.reload()
        kind = {"success": "success", "partial": "warning", "failed": "error"}.get(status, "info")
        self.host.notify(f"Job finished: {STATUS_TEXT.get(status, status)}.", kind)
