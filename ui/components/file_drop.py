"""Drag-and-drop file zone with multi-file selection and extension validation."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from app.constants import SUPPORTED_INPUT_EXTENSIONS


def filter_supported(paths: list[str]) -> tuple[list[str], list[str]]:
    """Split paths into (supported files, rejected). Folders are expanded one level deep."""
    good, bad = [], []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in SUPPORTED_INPUT_EXTENSIONS:
                    good.append(str(child))
            continue
        if p.is_file() and p.suffix.lower() in SUPPORTED_INPUT_EXTENSIONS and not p.name.startswith("~$"):
            good.append(str(p))
        else:
            bad.append(str(p))
    return list(dict.fromkeys(good)), bad


class FileDropZone(QFrame):
    files_selected = Signal(list)   # list[str] of supported files
    files_rejected = Signal(list)   # list[str] of unsupported paths

    def __init__(self, prompt: str = "Drop Excel or CSV files here", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(110)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = QLabel(prompt)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._hint = QLabel("XLSX, XLSM, XLS, CSV, TSV, TXT or ZIP  •  multiple files allowed")
        self._hint.setObjectName("Muted")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._button = QPushButton("Browse files…")
        self._button.clicked.connect(self.browse)
        lay.addWidget(self._label)
        lay.addWidget(self._hint)
        lay.addWidget(self._button, alignment=Qt.AlignmentFlag.AlignCenter)

    def browse(self) -> None:
        exts = " ".join(f"*{e}" for e in SUPPORTED_INPUT_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(self, "Select files", "", f"Supported files ({exts});;All files (*)")
        if paths:
            self._emit(paths)

    def _emit(self, paths: list[str]) -> None:
        good, bad = filter_supported([os.path.normpath(p) for p in paths])
        if good:
            self.files_selected.emit(good)
        if bad:
            self.files_rejected.emit(bad)

    def _set_dragging(self, on: bool) -> None:
        self.setProperty("dragging", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set_dragging(True)

    def dragLeaveEvent(self, e: QDragLeaveEvent) -> None:
        self._set_dragging(False)

    def dropEvent(self, e: QDropEvent) -> None:
        self._set_dragging(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._emit(paths)
            e.acceptProposedAction()
