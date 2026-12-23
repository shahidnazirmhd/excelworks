"""The 6-step operation workflow indicator used by every operation view."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from app.constants import OPERATION_STEPS


class WorkflowStepper(QWidget):
    def __init__(self, steps: tuple[str, ...] = OPERATION_STEPS, parent: QWidget | None = None):
        super().__init__(parent)
        self._dots: list[QLabel] = []
        self._names: list[QLabel] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        for i, name in enumerate(steps, start=1):
            dot = QLabel(str(i))
            dot.setObjectName("StepDot")
            dot.setFixedSize(22, 22)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label = QLabel(name)
            label.setObjectName("Muted")
            lay.addWidget(dot)
            lay.addWidget(label)
            if i < len(steps):
                line = QLabel("—")
                line.setObjectName("Muted")
                lay.addWidget(line)
            self._dots.append(dot)
            self._names.append(label)
        lay.addStretch(1)
        self._lines = [lay.itemAt(i).widget() for i in range(lay.count()) if lay.itemAt(i).widget()
                       and lay.itemAt(i).widget().text() == "—"]
        self._full_width = lay.sizeHint().width()
        self._index = 0
        self._compact = False
        self.set_current(0)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - small windows / large text: only the current step keeps its name
        return QSize(220, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        compact = self.width() < self._full_width
        if compact != self._compact:
            self._compact = compact
            self._apply_compact()

    def _apply_compact(self) -> None:
        for i, label in enumerate(self._names):
            label.setVisible(not self._compact or i == self._index)
        for line in self._lines:
            line.setVisible(not self._compact)

    def set_current(self, index: int) -> None:
        """Highlight step `index` (0-based); earlier steps show as done."""
        self._index = index
        self._apply_compact()
        for i, dot in enumerate(self._dots):
            dot.setProperty("active", "true" if i == index else "false")
            dot.setProperty("done", "true" if i < index else "false")
            dot.style().unpolish(dot)
            dot.style().polish(dot)
