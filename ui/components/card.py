"""Card, stat card and page header widgets."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(6)


class StatCard(Card):
    def __init__(self, title: str, value: str = "0", subtitle: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._title = QLabel(title)
        self._title.setObjectName("CardTitle")
        self._value = QLabel(value)
        self._value.setObjectName("CardValue")
        self._sub = QLabel(subtitle)
        self._sub.setObjectName("CardSub")
        for w in (self._title, self._value, self._sub):
            self.body.addWidget(w)

    def set_value(self, value: str, subtitle: str | None = None) -> None:
        self._value.setText(value)
        if subtitle is not None:
            self._sub.setText(subtitle)


class PageHeader(QWidget):
    """Title + subtitle block used at the top of every view."""

    def __init__(self, title: str, subtitle: str = "", badge: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        t.setMinimumWidth(80)
        row.addWidget(t)
        if badge:
            b = QLabel(badge)
            b.setObjectName("Badge")
            row.addWidget(b)
        row.addStretch(1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)
        self.help_btn: QPushButton | None = None
        lay.addLayout(row)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("Muted")
            s.setWordWrap(True)
            lay.addWidget(s)

    def set_help(self, callback, tooltip: str = "Open the guide for this screen (F1)") -> None:
        """Add (once) the round "?" button at the right of the title row."""
        if self.help_btn is None:
            btn = QPushButton("?")
            btn.setObjectName("HelpButton")
            btn.setFixedSize(30, 30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setAccessibleName("Help")
            self.actions.addWidget(btn)
            self.help_btn = btn
        else:
            try:
                self.help_btn.clicked.disconnect()
            except RuntimeError:
                pass
        self.help_btn.setToolTip(tooltip)
        self.help_btn.clicked.connect(lambda _checked=False: callback())
