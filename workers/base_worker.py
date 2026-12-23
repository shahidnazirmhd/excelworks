"""Generic background worker with progress, cancellation and error capture.

Engines in core/ receive a JobContext and stay free of any Qt dependency:

    def split_file(path, options, ctx: JobContext) -> SplitResult:
        for i, chunk in enumerate(chunks):
            ctx.check_cancelled()               # raises OperationCancelled
            ctx.progress(i / total * 100, "Writing part 3 of 10")
"""
from __future__ import annotations

import errno
import logging
import time
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Signal

from core.job import JobContext, JobResult, OperationCancelled  # noqa: F401  (re-exported)

log = logging.getLogger(__name__)


LIBRARY_PREFIXES = ("polars", "openpyxl", "xlsxwriter", "duckdb", "xlrd", "zipfile", "sqlite3", "pandas", "numpy",
                    "pyarrow", "calamine", "python_calamine", "lxml", "xml", "et_xmlfile")


def is_library_error(exc: BaseException) -> bool:
    """Errors raised inside third-party libraries: their text may quote data and means nothing to an end user."""
    mod = type(exc).__module__ or ""
    return mod.split(".")[0] in LIBRARY_PREFIXES


class WorkerSignals(QObject):
    started = Signal()
    progress = Signal(int, str)
    finished = Signal(object, int)      # JobResult (or raw return value), duration_ms
    failed = Signal(str, str, int)      # user message, technical details, duration_ms
    cancelled = Signal(int)             # duration_ms


class BaseWorker(QRunnable):
    """Runs `fn(ctx, *args, **kwargs)` on the global/own QThreadPool."""

    def __init__(self, fn: Callable[..., Any], *args: Any, name: str = "job", **kwargs: Any):
        super().__init__()
        self.setAutoDelete(False)  # keep the signals object alive until the UI has handled them
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.name = name
        self.signals = WorkerSignals()
        self.context = JobContext(lambda p, m: self.signals.progress.emit(p, m))

    def cancel(self) -> None:
        self.context.cancel()

    def run(self) -> None:  # executed in a pool thread
        t0 = time.perf_counter()
        self.signals.started.emit()
        try:
            result = self.fn(self.context, *self.args, **self.kwargs)
        except OperationCancelled:
            self.signals.cancelled.emit(self._elapsed(t0))
            return
        except MemoryError:
            log.exception("Job '%s' ran out of memory", self.name)
            self.signals.failed.emit(
                "The operation ran out of memory. Try a smaller file, split the data first or use CSV.",
                traceback.format_exc(), self._elapsed(t0))
            return
        except Exception as exc:  # noqa: BLE001 - the worker boundary must never leak exceptions
            self._log_failure(exc)
            self.signals.failed.emit(self.describe_error(exc), self.technical_details(exc), self._elapsed(t0))
            return
        self.signals.finished.emit(result, self._elapsed(t0))

    @staticmethod
    def _elapsed(t0: float) -> int:
        return int((time.perf_counter() - t0) * 1000)

    def _log_failure(self, exc: Exception) -> None:
        if is_library_error(exc):
            # library messages can quote cell values: log the kind of error and where it happened, never the text
            log.error("Job '%s' failed: %s\n%s", self.name, type(exc).__name__,
                      "".join(traceback.format_tb(exc.__traceback__)))
        else:
            log.exception("Job '%s' failed", self.name)

    @staticmethod
    def technical_details(exc: Exception) -> str:
        if is_library_error(exc):
            return f"{type(exc).__module__}.{type(exc).__name__}\n" + "".join(traceback.format_tb(exc.__traceback__))
        return "".join(traceback.format_exception(exc))

    @staticmethod
    def describe_error(exc: Exception) -> str:
        if isinstance(exc, PermissionError):
            return "Access was denied. Is the file open in Excel or is the folder read-only?"
        if isinstance(exc, FileNotFoundError):
            return "A required file or folder could not be found."
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            return "The disk is full. Free some space or choose another output folder, then try again."
        if is_library_error(exc):
            return (f"An unexpected problem occurred while processing the data ({type(exc).__name__}). The file may be "
                    "damaged or contain unusual values. Details were written to the log file without any cell contents.")
        message = str(exc).strip()
        return message or exc.__class__.__name__
