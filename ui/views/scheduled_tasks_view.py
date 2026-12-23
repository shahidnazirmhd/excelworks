"""Scheduled Tasks: run saved jobs automatically (once, every N minutes, daily or on chosen weekdays) while ExcelWorks
is open."""
from __future__ import annotations

import datetime as dt

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout,
                               QSpinBox, QWidget)

from core import automation_engine as ae
from services.automation_service import AutomationJob
from ui.components.flow_layout import FlowLayout
from ui.components.card import Card, PageHeader
from ui.components.data_table import DataTable
from ui.views.base import BaseView
from ui.views.batch_jobs_view import STATUS_TEXT, TRIGGER_TEXT
from ui.views.formatting import fmt_datetime
from ui.views.multi_file_view import combo


class ScheduledTasksView(BaseView):
    SCROLLS = False

    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Scheduled Tasks", "Run saved jobs automatically while ExcelWorks is open. "
                                                          "Create the jobs in Batch Jobs first."))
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
        self._loading = False

        status = Card()
        row = QHBoxLayout()
        self.state_label = QLabel("")
        self.state_label.setWordWrap(True)
        self.toggle_btn = QPushButton("")
        self.tick_btn = QPushButton("Run due jobs now")
        self.tick_btn.setToolTip("Check the schedule immediately instead of waiting for the next check.")
        row.addWidget(self.state_label, 1)
        row.addWidget(self.toggle_btn)
        row.addWidget(self.tick_btn)
        status.body.addLayout(row)
        lay.addWidget(status)

        card = Card()
        self.table = DataTable([("name", "Job"), ("schedule", "Schedule"), ("on", "Switched"), ("next", "Next run"),
                                ("last", "Last run"), ("status", "Last result")])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(170)
        card.body.addWidget(self.table)
        lay.addWidget(card)

        edit = Card()
        self.job_label = QLabel("Select a job above to set its schedule.")
        self.job_label.setObjectName("CardTitle")
        edit.body.addWidget(self.job_label)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.kind = combo(list(ae.SCHEDULE_TYPES.items()))
        self.at = QLineEdit()
        self.at.setPlaceholderText("YYYY-MM-DD HH:MM")
        self.every = QSpinBox()
        self.every.setRange(ae.MIN_INTERVAL, ae.MAX_INTERVAL)
        self.every.setValue(60)
        self.every.setSuffix(" minutes")
        self.time = QLineEdit("08:00")
        self.time.setPlaceholderText("HH:MM")
        self.days_box = QWidget()
        dl = QHBoxLayout(self.days_box)
        dl.setContentsMargins(0, 0, 0, 0)
        self.days = []
        for i, name in enumerate(ae.WEEKDAYS):
            cb = QCheckBox(name)
            cb.setChecked(i < 5)
            cb.toggled.connect(self._preview)
            self.days.append(cb)
            dl.addWidget(cb)
        dl.addStretch(1)
        self.catch_up = QCheckBox("Run a missed job once when ExcelWorks is open again")
        self.catch_up.setToolTip("A run is missed when ExcelWorks was closed or the computer asleep at its time.")
        self.enabled = QCheckBox("Switch this schedule on")
        self.enabled.setChecked(True)
        self.next_label = QLabel("")
        self.next_label.setObjectName("Muted")
        self.next_label.setWordWrap(True)
        self._form_rows = {
            "at": ("Date and time", self.at), "every": ("Repeat every", self.every), "time": ("Time of day", self.time),
            "days": ("Weekdays", self.days_box)}
        form.addRow("Run", self.kind)
        self._labels = {}
        for key, (label, widget) in self._form_rows.items():
            lab = QLabel(label)
            self._labels[key] = lab
            form.addRow(lab, widget)
        form.addRow("", self.catch_up)
        form.addRow("", self.enabled)
        form.addRow("", self.next_label)
        edit.body.addLayout(form)
        btns = FlowLayout()
        self.save_btn = QPushButton("Save schedule")
        self.save_btn.setObjectName("Primary")
        self.off_btn = QPushButton("Switch off")
        self.run_btn = QPushButton("Run this job now")
        self.open_btn = QPushButton("Open Batch Jobs")
        for b in (self.save_btn, self.off_btn, self.run_btn, self.open_btn):
            btns.addWidget(b)
        edit.body.addLayout(btns)
        lay.addWidget(edit)

        hist = Card()
        t = QLabel("Scheduled runs")
        t.setObjectName("CardTitle")
        hist.body.addWidget(t)
        self.history = DataTable([("started", "Started"), ("job", "Job"), ("trigger", "Started by"),
                                  ("status", "Result"), ("message", "Details")])
        self.history.setMinimumHeight(150)
        hist.body.addWidget(self.history)
        lay.addWidget(hist, 1)

        self.kind.currentIndexChanged.connect(self._kind_changed)
        for w in (self.at, self.time):
            w.textChanged.connect(self._preview)
        self.every.valueChanged.connect(self._preview)
        self.enabled.toggled.connect(self._preview)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selected_changed())
        self.save_btn.clicked.connect(self.save_clicked)
        self.off_btn.clicked.connect(self.switch_off)
        self.run_btn.clicked.connect(self.run_now)
        self.open_btn.clicked.connect(lambda: self.host.navigate("batch_jobs"))
        self.toggle_btn.clicked.connect(self.toggle_scheduler)
        self.tick_btn.clicked.connect(lambda: self.run_due())
        self.runner.run_finished.connect(lambda *_: self.reload())
        self._kind_changed()
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.reload()

    def reload(self) -> None:
        keep = self.selected_job().id if self.selected_job() else None
        self.jobs = self.ctx.automation.list_jobs()
        self.table.set_rows([{
            "id": j.id, "name": j.name, "schedule": j.schedule.describe() if j.schedule.type != "manual" else "Not scheduled",
            "on": "On" if j.scheduled else "Off", "next": fmt_datetime(j.next_run_at) if j.scheduled else "",
            "last": fmt_datetime(j.last_run_at), "status": STATUS_TEXT.get(j.last_status, j.last_status)}
            for j in self.jobs])
        if keep is not None:
            self.select_job(keep)
        runs = self.ctx.automation.runs(trigger="scheduled", limit=200)
        self.history.set_rows([{"started": fmt_datetime(r.started_at), "job": r.job_name,
                                "trigger": TRIGGER_TEXT.get(r.trigger, r.trigger),
                                "status": STATUS_TEXT.get(r.status, r.status), "message": r.error or r.summary}
                               for r in runs])
        self._state()

    def _state(self) -> None:
        on = self.runner.scheduler_running
        n = sum(1 for j in self.jobs if j.scheduled)
        self.state_label.setText(
            (f"Scheduler is ON: {n} job(s) scheduled. The schedule is checked every 30 seconds while ExcelWorks is open."
             if on else "Scheduler is PAUSED: no job starts by itself until you resume it.")
            + "  Jobs do not run when ExcelWorks is closed.")
        self.toggle_btn.setText("Pause scheduler" if on else "Resume scheduler")

    def toggle_scheduler(self) -> None:
        if self.runner.scheduler_running:
            self.runner.stop_scheduler()
        else:
            self.runner.start_scheduler()
        self._state()

    def run_due(self, now: dt.datetime | None = None) -> int:
        n = self.runner.tick(now)
        self.host.notify(f"{n} job(s) started." if n else "No job is due right now.", "info")
        self.reload()
        return n

    # ------------------------------------------------------------------ selection / form
    def selected_job(self) -> AutomationJob | None:
        rec = self.table.selected_record()
        if rec is None:
            return None
        return next((j for j in self.jobs if j.id == rec["id"]), None)

    def select_job(self, job_id: int) -> None:
        for r in range(self.table.model().rowCount()):
            rec = self.table.record_model.row_at(self.table.proxy.mapToSource(self.table.model().index(r, 0)).row())
            if rec["id"] == job_id:
                self.table.selectRow(r)
                return

    def _selected_changed(self) -> None:
        job = self.selected_job()
        self.save_btn.setEnabled(job is not None)
        self.off_btn.setEnabled(job is not None and job.scheduled)
        self.run_btn.setEnabled(job is not None)
        if job is None:
            self.job_label.setText("Select a job above to set its schedule.")
            return
        self.job_label.setText(f"Schedule for: {job.name}")
        self._loading = True
        s = job.schedule
        self.kind.setCurrentIndex(max(0, self.kind.findData(s.type)))
        self.at.setText(s.at)
        self.every.setValue(s.every_minutes if ae.MIN_INTERVAL <= s.every_minutes <= ae.MAX_INTERVAL else 60)
        self.time.setText(s.time)
        for i, cb in enumerate(self.days):
            cb.setChecked(i in s.days)
        self.catch_up.setChecked(s.catch_up)
        self.enabled.setChecked(job.enabled or s.type == "manual")
        self._loading = False
        self._kind_changed()

    def _kind_changed(self, *_a) -> None:
        kind = self.kind.currentData()
        visible = {"at": kind == "once", "every": kind == "interval", "time": kind in ("daily", "weekly"),
                   "days": kind == "weekly"}
        for key, vis in visible.items():
            self._labels[key].setVisible(vis)
            self._form_rows[key][1].setVisible(vis)
        self.catch_up.setVisible(kind != "manual")
        self.enabled.setVisible(kind != "manual")
        self._preview()

    def schedule_from_form(self) -> ae.Schedule:
        return ae.Schedule(type=self.kind.currentData(), at=self.at.text().strip(), every_minutes=self.every.value(),
                           time=self.time.text().strip(), days=[i for i, cb in enumerate(self.days) if cb.isChecked()],
                           catch_up=self.catch_up.isChecked())

    def _preview(self, *_a) -> None:
        if self._loading:
            return
        s = self.schedule_from_form()
        try:
            nxt = s.next_run(dt.datetime.now())
        except ae.AutomationConfigError as exc:
            self.next_label.setText(f"⚠ {exc}")
            return
        if s.type == "manual":
            self.next_label.setText("The job only runs when you start it in Batch Jobs.")
        else:
            self.next_label.setText(f"{s.describe()}. Next run: {fmt_datetime(ae.iso(nxt)) if nxt else 'none (that time has passed)'}.")

    # ------------------------------------------------------------------ actions
    def save_schedule(self, job_id: int, schedule: ae.Schedule, enabled: bool = True,
                      now: dt.datetime | None = None) -> str | None:
        nxt = self.ctx.automation.set_schedule(job_id, schedule, enabled, now)
        self.reload()
        return nxt

    def save_clicked(self) -> None:
        job = self.selected_job()
        if job is None:
            return
        try:
            nxt = self.save_schedule(job.id, self.schedule_from_form(), self.enabled.isChecked())
        except ae.AutomationConfigError as exc:
            self.host.notify(str(exc), "error")
            return
        self.host.notify(f"Schedule saved. Next run: {fmt_datetime(nxt)}." if nxt else "Schedule saved: manual only.",
                         "success")

    def switch_off(self) -> None:
        job = self.selected_job()
        if job:
            self.save_schedule(job.id, job.schedule, False)
            self.host.notify(f"'{job.name}' will no longer run by itself.", "info")

    def run_now(self) -> bool:
        job = self.selected_job()
        if job is None:
            return False
        ok = self.runner.enqueue(job.id, "manual")
        self.host.notify("Job started." if ok else "That job is already running or waiting.", "info" if ok else "warning")
        return ok
