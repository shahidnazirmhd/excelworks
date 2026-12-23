"""A small list of checkable column names."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem


class CheckList(QListWidget):
    def __init__(self, max_height: int = 130):
        super().__init__()
        self.setMaximumHeight(max_height)

    def set_items(self, names: list[str], checked: list[str] | None = None) -> None:
        keep = set(checked if checked is not None else self.checked())
        self.clear()
        for n in names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in keep else Qt.CheckState.Unchecked)
            self.addItem(it)

    def checked(self) -> list[str]:
        return [self.item(i).text() for i in range(self.count())
                if self.item(i).checkState() == Qt.CheckState.Checked]

    def set_checked(self, names: list[str]) -> None:
        want = set(names)
        for i in range(self.count()):
            self.item(i).setCheckState(Qt.CheckState.Checked if self.item(i).text() in want
                                       else Qt.CheckState.Unchecked)
