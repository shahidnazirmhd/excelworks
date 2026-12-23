"""Base class and host protocol for workspace views."""
from __future__ import annotations

from typing import Protocol

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from app.context import AppContext


class ViewHost(Protocol):
    """What a view may ask of the main window (keeps views decoupled from MainWindow)."""
    def navigate(self, item_id: str) -> None: ...
    def open_help(self, topic_id: str | None = None) -> None: ...
    def notify(self, message: str, kind: str = "info") -> None: ...
    def set_theme(self, name: str) -> None: ...
    def register_files(self, paths: list[str]) -> None: ...


class BaseView(QWidget):
    #: Plain screens scroll as a whole when the window is small instead of squeezing their fields. Screens that
    #: arrange their own scrolling (operation pages) switch this off.
    SCROLLS = True

    def __init__(self, ctx: AppContext, host: ViewHost, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.host = host
        if self.SCROLLS:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.content = QWidget()
            self.scroll.setWidget(self.content)
            outer.addWidget(self.scroll)
            self.root = QVBoxLayout(self.content)
        else:
            self.root = QVBoxLayout(self)
        self.root.setContentsMargins(28, 22, 28, 22)
        self.root.setSpacing(12)

    def refresh(self) -> None:
        """Reload data. Called every time the view is shown."""

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self.refresh()
