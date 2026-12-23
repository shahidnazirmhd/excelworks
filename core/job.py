"""Qt-free job primitives shared by every engine (progress, cancellation, result).

workers/base_worker.py re-exports these names, so existing imports keep working.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable


class OperationCancelled(Exception):
    """Raised inside an engine when the user cancels the job."""


@dataclass
class JobResult:
    """Standard return value of an engine so the UI/history can treat all jobs uniformly."""
    records: int = 0
    output_files: list[str] = field(default_factory=list)
    summary: str = ""
    data: Any = None  # engine-specific payload (e.g. warnings, per-file details)


class JobContext:
    """Thread-safe handle given to engine functions."""

    def __init__(self, on_progress: Callable[[int, str], None] | None = None):
        self._cancel = threading.Event()
        self._on_progress = on_progress or (lambda pct, msg: None)

    def child(self, on_progress: Callable[[int, str], None] | None = None) -> "JobContext":
        """A context with its own progress callback that is cancelled together with this one."""
        c = JobContext(on_progress)
        c._cancel = self._cancel
        return c

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise OperationCancelled()

    def progress(self, percent: float, message: str = "") -> None:
        self._on_progress(max(0, min(100, int(percent))), message)
