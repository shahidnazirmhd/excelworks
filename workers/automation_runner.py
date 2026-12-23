"""Runs automation jobs one after another in the background and fires scheduled jobs while ExcelWorks is open.

The queue lives here (UI thread); the work itself goes through the JobManager, so every run also appears in History and
the audit log under the operation 'automation_job'. Only one job runs at a time.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

from app.context import AppContext
from core import automation_engine as ae
from core.job import JobContext, JobResult
from services.automation_service import AutomationJob
from workers.processing_worker import JobManager

log = logging.getLogger(__name__)

OPERATION = "automation_job"
TICK_MS = 30_000


@dataclass
class QueueItem:
    job_id: int
    name: str
    trigger: str                 # manual | scheduled | missed | check
    dry_run: bool = False
    now: dt.datetime | None = None     # the time a scheduled run was due; the schedule moves on from here


def _work(ctx: JobContext, spec: ae.JobSpec, lookup, seen, dry_run: bool) -> JobResult:
    outcome = ae.run_job(ctx, spec, lookup, seen, dry_run)
    return JobResult(records=outcome.done, output_files=outcome.outputs, summary=outcome.summary, data=outcome)


class AutomationRunner(QObject):
    queue_changed = Signal()
    run_finished = Signal(int, str)            # run id, status
    progress = Signal(int, str)

    def __init__(self, ctx: AppContext, jobs: JobManager, parent: QObject | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.jobs = jobs
        self.queue: list[QueueItem] = []
        self.current: QueueItem | None = None
        self._history_id: int | None = None
        self._started_at = ""
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        jobs.job_finished.connect(self._on_finished)
        jobs.job_failed.connect(self._on_failed)
        jobs.job_cancelled.connect(self._on_cancelled)
        jobs.job_progress.connect(self._on_progress)

    # ------------------------------------------------------------------ scheduler
    def start_scheduler(self, interval_ms: int = TICK_MS) -> None:
        self._timer.start(interval_ms)

    def stop_scheduler(self) -> None:
        self._timer.stop()

    @property
    def scheduler_running(self) -> bool:
        return self._timer.isActive()

    def tick(self, now: dt.datetime | None = None) -> int:
        """Queue every job that is due. A run missed for a long time (the PC slept, the app was closed) is only run
        when the job asks for catch-up; otherwise it is recorded as skipped and the schedule moves on."""
        now = now or dt.datetime.now()
        added = 0
        try:
            due = self.ctx.automation.due_jobs(now)
        except Exception:                                   # noqa: BLE001 - the timer must never raise
            log.exception("Could not read the schedule")
            return 0
        for job in due:
            nxt = ae.from_iso(job.next_run_at)
            late = nxt is not None and now - nxt > ae.MISSED_AFTER
            if late and not job.schedule.catch_up:
                self.ctx.automation.record_run(job.id, job.name, job.kind, "missed", "skipped", ae.iso(now) or "",
                                               summary="Missed while ExcelWorks was closed or the computer was asleep.",
                                               now=now)
                self.run_finished.emit(0, "skipped")
                continue
            if self.enqueue(job.id, "missed" if late else "scheduled", now=now):
                added += 1
            else:
                self.ctx.automation.advance_schedule(job.id, now)      # already queued or running: skip this time
        return added

    # ------------------------------------------------------------------ queue
    def is_queued(self, job_id: int) -> bool:
        return (self.current is not None and self.current.job_id == job_id) or any(q.job_id == job_id for q in self.queue)

    def enqueue(self, job_id: int, trigger: str = "manual", dry_run: bool = False, now: dt.datetime | None = None) -> bool:
        job = self.ctx.automation.get(job_id)
        if job is None or self.is_queued(job_id):
            return False
        self.queue.append(QueueItem(job_id, job.name, "check" if dry_run else trigger, dry_run, now))
        self.queue_changed.emit()
        self._start_next()
        return True

    def clear_queue(self) -> int:
        n = len(self.queue)
        for item in self.queue:
            if item.trigger in ("scheduled", "missed"):
                self.ctx.automation.advance_schedule(item.job_id)
        self.queue.clear()
        self.queue_changed.emit()
        return n

    def cancel_current(self) -> None:
        if self._history_id is not None:
            self.jobs.cancel(self._history_id)

    @property
    def busy(self) -> bool:
        return self.current is not None

    def _start_next(self) -> None:
        while self.current is None and self.queue:
            item = self.queue.pop(0)
            job = self.ctx.automation.get(item.job_id)
            if job is None:
                continue
            self.current = item
            self._started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            tmpl = self.ctx.templates

            def lookup(kind: str, name: str):
                rec = tmpl.get(kind, name)
                return rec.config if rec else None

            seen = self.ctx.automation.seen(job.id) if job.spec.only_new else {}
            self._history_id = self.jobs.submit(
                OPERATION, _work, job.spec, lookup, seen, item.dry_run,
                config={"job": job.name, "kind": job.kind, "trigger": item.trigger, "check_only": item.dry_run})
        self.queue_changed.emit()

    # ------------------------------------------------------------------ results
    def _mine(self, history_id: int) -> QueueItem | None:
        return self.current if self.current is not None and history_id == self._history_id else None

    def _finish(self, item: QueueItem, status: str, **kw) -> None:
        try:
            run_id = self.ctx.automation.record_run(item.job_id, item.name, self._kind(item), item.trigger, status,
                                                    self._started_at, now=item.now, **kw)
        except Exception:                                   # noqa: BLE001
            log.exception("Could not record the run of a job")
            run_id = 0
        self.current, self._history_id = None, None
        self.run_finished.emit(run_id, status)
        self._start_next()

    def _kind(self, item: QueueItem) -> str:
        job = self.ctx.automation.get(item.job_id)
        return job.kind if job else "batch"

    def _on_finished(self, history_id: int, operation: str, result) -> None:
        item = self._mine(history_id)
        if item is None:
            return
        out: ae.RunOutcome = result.data
        if not item.dry_run:
            try:
                self.ctx.automation.mark_seen(item.job_id, out.processed)
            except Exception:                               # noqa: BLE001
                log.exception("Could not remember the processed files")
        self._finish(item, out.status, files_total=out.total, files_done=out.done, files_failed=out.failed,
                     summary=out.summary, report_path=out.report)

    def _on_failed(self, history_id: int, operation: str, message: str) -> None:
        item = self._mine(history_id)
        if item is not None:
            self._finish(item, "failed", summary="", error=message)

    def _on_cancelled(self, history_id: int, operation: str) -> None:
        item = self._mine(history_id)
        if item is not None:
            self._finish(item, "cancelled", summary="Cancelled by the user.")

    def _on_progress(self, history_id: int, pct: int, message: str) -> None:
        if self._mine(history_id) is not None:
            self.progress.emit(pct, message)
