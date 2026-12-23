"""JobManager: runs workers, records every job in history/audit, and exposes UI signals.

Views never create threads themselves:

    manager.submit("split_excel", split_file, path, options,
                   input_files=[path], config=options.to_dict())
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QObject, QThreadPool, Signal

from app.constants import STATUS_CANCELLED, STATUS_FAILED, STATUS_SUCCESS
from services.history_service import HistoryService
from workers.base_worker import BaseWorker, JobResult

log = logging.getLogger(__name__)


class JobManager(QObject):
    job_started = Signal(int, str)                 # job id, operation
    job_progress = Signal(int, int, str)           # job id, percent, message
    job_finished = Signal(int, str, object)        # job id, operation, result
    job_failed = Signal(int, str, str)             # job id, operation, user message
    job_cancelled = Signal(int, str)               # job id, operation
    active_changed = Signal(int)                   # number of running jobs

    def __init__(self, history: HistoryService, max_threads: int | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.history = history
        self.pool = QThreadPool(self)
        if max_threads:
            self.pool.setMaxThreadCount(max_threads)
        self._workers: dict[int, tuple[BaseWorker, str]] = {}

    @property
    def active_count(self) -> int:
        return len(self._workers)

    def submit(self, operation: str, fn: Callable[..., Any], *args: Any,
               input_files: list[str] | None = None, config: dict | None = None, **kwargs: Any) -> int:
        job_id = self.history.start_job(operation, input_files or [], config)
        worker = BaseWorker(fn, *args, name=operation, **kwargs)
        self._workers[job_id] = (worker, operation)

        s = worker.signals
        s.progress.connect(lambda pct, msg, j=job_id: self.job_progress.emit(j, pct, msg))
        s.finished.connect(lambda result, ms, j=job_id: self._on_finished(j, result, ms))
        s.failed.connect(lambda msg, details, ms, j=job_id: self._on_failed(j, msg, details, ms))
        s.cancelled.connect(lambda ms, j=job_id: self._on_cancelled(j, ms))

        self.job_started.emit(job_id, operation)
        self.active_changed.emit(self.active_count)
        self.pool.start(worker)
        return job_id

    def cancel(self, job_id: int) -> None:
        entry = self._workers.get(job_id)
        if entry:
            entry[0].cancel()

    def cancel_all(self) -> None:
        for worker, _ in list(self._workers.values()):
            worker.cancel()

    def wait_for_done(self, timeout_ms: int = 5000) -> bool:
        return self.pool.waitForDone(timeout_ms)

    # -- slots (always executed in the UI thread: signals are queued across threads) --------
    def _release(self, job_id: int) -> str:
        _, operation = self._workers.pop(job_id, (None, "unknown"))
        self.active_changed.emit(self.active_count)
        return operation

    def _on_finished(self, job_id: int, result: Any, ms: int) -> None:
        operation = self._release(job_id)
        records, outputs, summary = 0, [], ""
        if isinstance(result, JobResult):
            records, outputs, summary = result.records, result.output_files, result.summary
        self._safe_finish(job_id, STATUS_SUCCESS, ms, records, outputs, None, summary)
        self.job_finished.emit(job_id, operation, result)

    def _on_failed(self, job_id: int, message: str, details: str, ms: int) -> None:
        operation = self._release(job_id)
        self._safe_finish(job_id, STATUS_FAILED, ms, 0, [], message, "")
        self.job_failed.emit(job_id, operation, message)

    def _on_cancelled(self, job_id: int, ms: int) -> None:
        operation = self._release(job_id)
        self._safe_finish(job_id, STATUS_CANCELLED, ms, 0, [], "Cancelled by user", "")
        self.job_cancelled.emit(job_id, operation)

    def _safe_finish(self, job_id: int, status: str, ms: int, records: int, outputs: list[str],
                     error: str | None, summary: str) -> None:
        try:
            self.history.finish_job(job_id, status, ms, records, outputs, error, summary)
        except Exception:  # noqa: BLE001 - history problems must never break the UI
            log.exception("Could not record job %s in history", job_id)
