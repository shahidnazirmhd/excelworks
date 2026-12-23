"""Non-blocking notifications that fade out on their own (no modal dialogs for routine feedback)."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from ui.theme import palette

_KIND_ICON = {"info": "ℹ", "success": "✔", "warning": "⚠", "error": "✖"}


class Toast(QFrame):
    def __init__(self, parent: QWidget, message: str, kind: str = "info", timeout_ms: int = 4000):
        super().__init__(parent)
        self.setObjectName("Toast")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(10)
        colour = {"success": "success", "warning": "warning", "error": "danger"}.get(kind, "accent")
        mark = QLabel(_KIND_ICON.get(kind, "ℹ"))
        mark.setStyleSheet(f"color: {palette()[colour]}; font-weight: 700; background: transparent;")
        text = QLabel(message)
        text.setWordWrap(True)
        text.setMaximumWidth(380)
        lay.addWidget(mark)
        lay.addWidget(text)
        self.adjustSize()
        QTimer.singleShot(timeout_ms, self.close_toast)

    def close_toast(self) -> None:
        self.hide()
        self.deleteLater()


class ToastManager:
    """Stacks toasts in the bottom-right corner of a host widget."""

    def __init__(self, host: QWidget):
        self.host = host
        self._toasts: list[Toast] = []

    def show(self, message: str, kind: str = "info", timeout_ms: int = 4000) -> Toast:
        toast = Toast(self.host, message, kind, timeout_ms)
        toast.destroyed.connect(lambda _=None, t=toast: self._forget(t))
        self._toasts.append(toast)
        toast.show()
        toast.raise_()
        self.reposition()
        return toast

    def _forget(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        self.reposition()

    def reposition(self) -> None:
        try:
            self.host.height()
        except RuntimeError:  # host window already destroyed (application shutting down)
            return
        margin, gap = 18, 8
        y = self.host.height() - margin - 28  # leave room for the status bar
        for toast in reversed(self._toasts):
            toast.adjustSize()
            y -= toast.height()
            toast.move(self.host.width() - toast.width() - margin, y)
            y -= gap
