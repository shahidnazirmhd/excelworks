"""Shared wizard for operation views: Select → Configure → Preview → Execute → Review (→ Export).

Subclasses add pages with `add_page(widget, stepper_index)` and implement `on_enter(page_index)` /
`can_leave(page_index)`. Heavy work never runs in the UI thread:
  * `run_background()` – short helper jobs (read sheet names, build a plan); not written to history.
  * `run_tracked()`    – the real operation, submitted to the JobManager so it appears in history/audit.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QThreadPool
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
                               QWidget)

from ui.components.card import PageHeader
from ui.components.stepper import WorkflowStepper
from ui.views.base import BaseView
from workers.base_worker import BaseWorker


class OperationView(BaseView):
    SCROLLS = False

    def __init__(self, ctx, host, title: str, subtitle: str):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader(title, subtitle))
        self.stepper = WorkflowStepper()
        self.root.addWidget(self.stepper)
        self.pages = QStackedWidget()
        self.root.addWidget(self.pages, 1)
        self._stepper_index: list[int] = []
        self._bg: dict[int, BaseWorker] = {}
        self._job_id: int | None = None
        self._job_handlers: dict[str, Callable] | None = None
        self._connected_jobs = None

        bar = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(220)
        self.progress.hide()
        self.back_btn = QPushButton("← Back")
        self.cancel_btn = QPushButton("Cancel")
        self.next_btn = QPushButton("Next →")
        self.next_btn.setObjectName("Primary")
        self.back_btn.clicked.connect(self.go_back)
        self.next_btn.clicked.connect(self.go_next)
        self.cancel_btn.clicked.connect(self.cancel_running)
        self.cancel_btn.hide()
        bar.addWidget(self.status, 1)
        bar.addWidget(self.progress)
        bar.addWidget(self.cancel_btn)
        bar.addWidget(self.back_btn)
        bar.addWidget(self.next_btn)
        self.root.addLayout(bar)

    # -- pages -----------------------------------------------------------------------------------
    def add_page(self, widget: QWidget, stepper_index: int) -> int:
        """Every page scrolls when the window is too small, instead of squeezing its fields until they overlap.

        `widgetResizable` still lets the page fill the available space (tables keep growing with the window); the
        page's minimum size is respected, and a vertical scroll bar appears only when needed.
        """
        self._stepper_index.append(stepper_index)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(widget)
        scroll.page = widget
        return self.pages.addWidget(scroll)

    @property
    def page(self) -> int:
        return self.pages.currentIndex()

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        self.stepper.set_current(self._stepper_index[index])
        self.back_btn.setEnabled(index > 0 and not self.busy)
        self.next_btn.setEnabled(not self.busy)       # pages refine this in update_nav()
        self.on_enter(index)

    def go_next(self) -> None:
        if self.busy or not self.can_leave(self.page):
            return
        if self.page + 1 < self.pages.count():
            self.show_page(self.page + 1)

    def go_back(self) -> None:
        if not self.busy and self.page > 0:
            self.show_page(self.page - 1)

    def on_enter(self, index: int) -> None: ...

    def can_leave(self, index: int) -> bool:
        return True

    # -- busy state --------------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return bool(self._bg) or self._job_id is not None

    def set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            self.progress.setValue(0)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(True)
        self.next_btn.setEnabled(not busy)
        self.back_btn.setEnabled(not busy and self.page > 0)
        self.status.setText(text)
        if not busy:
            self.update_nav()

    def update_nav(self) -> None:
        """Subclass hook: set the enabled state of Next/Back for the current page when idle."""

    def set_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(pct)
        self.status.setText(msg)

    # -- background helpers -----------------------------------------------------------------------
    def run_background(self, fn: Callable[..., Any], *args: Any, on_done: Callable[[Any], None],
                       on_fail: Callable[[str], None] | None = None, text: str = "Working…",
                       plain: bool = False) -> None:
        """`plain=True` runs a function that does not take a JobContext first argument."""
        name = getattr(fn, "__name__", "job")
        target = (lambda _ctx, *a: fn(*a)) if plain else fn
        worker = BaseWorker(target, *args, name=name)
        key = id(worker)
        self._bg[key] = worker
        self.set_busy(True, text)
        s = worker.signals
        s.progress.connect(lambda p, m: self.set_progress(p, m))

        def finish():
            self._bg.pop(key, None)
            self.set_busy(self.busy, self.status.text() if self.busy else "")

        def done(result, _ms):
            finish()
            on_done(result)

        def fail(msg, _details, _ms):
            finish()
            (on_fail or self.report_error)(msg)

        def cancelled(_ms):
            finish()
            self.status.setText("Cancelled")

        s.finished.connect(done)
        s.failed.connect(fail)
        s.cancelled.connect(cancelled)
        QThreadPool.globalInstance().start(worker)

    def run_tracked(self, operation: str, fn: Callable[..., Any], *args: Any, input_files: list[str],
                    config: dict, on_done: Callable[[Any], None], on_fail: Callable[[str], None],
                    on_cancel: Callable[[], None]) -> None:
        jobs = getattr(self.host, "jobs", None)
        if jobs is None:
            raise RuntimeError("The main window has no job manager.")
        self._disconnect_jobs()
        self._connected_jobs = jobs
        self._job_id = jobs.submit(operation, fn, *args, input_files=input_files, config=config)
        self.set_busy(True, "Starting…")
        jid = self._job_id

        def prog(j, p, m):
            if j == jid:
                self.set_progress(p, m)

        def end(kind, payload=None):
            self._disconnect_jobs()
            self._job_id = None
            self.set_busy(False)
            {"done": on_done, "fail": on_fail}.get(kind, lambda _p: on_cancel())(payload)

        self._job_handlers = {
            "progress": prog,
            "finished": lambda j, op, r: end("done", r) if j == jid else None,
            "failed": lambda j, op, m: end("fail", m) if j == jid else None,
            "cancelled": lambda j, op: end("cancel") if j == jid else None,
        }
        jobs.job_progress.connect(prog)
        jobs.job_finished.connect(self._job_handlers["finished"])
        jobs.job_failed.connect(self._job_handlers["failed"])
        jobs.job_cancelled.connect(self._job_handlers["cancelled"])

    def _disconnect_jobs(self) -> None:
        jobs, h = self._connected_jobs, self._job_handlers
        if jobs is not None and h:
            for sig, key in ((jobs.job_progress, "progress"), (jobs.job_finished, "finished"),
                             (jobs.job_failed, "failed"), (jobs.job_cancelled, "cancelled")):
                try:
                    sig.disconnect(h[key])
                except (RuntimeError, TypeError):
                    pass
        self._connected_jobs = self._job_handlers = None

    def cancel_running(self) -> None:
        self.status.setText("Cancelling…")
        self.cancel_btn.setEnabled(False)
        if self._job_id is not None and self._connected_jobs is not None:
            self._connected_jobs.cancel(self._job_id)
        for worker in list(self._bg.values()):
            worker.cancel()

    def report_error(self, message: str) -> None:
        self.status.setText("")
        self.host.notify(message, "error")

