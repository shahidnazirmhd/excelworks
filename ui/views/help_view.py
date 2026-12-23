"""Help & Guide screen: topic tree with search on the left, the selected guide page on the right."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QSplitter, QTextBrowser, QTreeWidget, QTreeWidgetItem,
                               QWidget)

from app.help_content import HELP, search, topic_for, topics_by_group
from ui.components.card import PageHeader
from ui.views.base import BaseView

_ID = Qt.ItemDataRole.UserRole


class HelpView(BaseView):
    SCROLLS = False

    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Help & Guide", "How each screen works, with an example."))
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search the guide…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._fill)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.currentItemChanged.connect(self._on_item)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QVBoxLayout
        col = QVBoxLayout()
        col.addWidget(self.search_box)
        col.addWidget(self.tree, 1)
        ll.addLayout(col)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(self.browser)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 700])
        self.root.addWidget(split, 1)
        self.current_topic = ""
        self._fill()
        self.show_topic("getting_started")

    def _fill(self) -> None:
        wanted = {t.id for t in search(self.search_box.text())}
        keep = self.current_topic
        self.tree.blockSignals(True)
        self.tree.clear()
        for group, topics in topics_by_group():
            shown = [t for t in topics if t.id in wanted]
            if not shown:
                continue
            parent = QTreeWidgetItem([group])
            parent.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(parent)
            for t in shown:
                child = QTreeWidgetItem([t.title])
                child.setData(0, _ID, t.id)
                parent.addChild(child)
            parent.setExpanded(True)
        self.tree.blockSignals(False)
        if keep:
            self._select(keep)

    def _select(self, topic_id: str) -> None:
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            for j in range(parent.childCount()):
                if parent.child(j).data(0, _ID) == topic_id:
                    self.tree.setCurrentItem(parent.child(j))
        self.tree.blockSignals(False)

    def _on_item(self, item, _prev=None) -> None:
        tid = item.data(0, _ID) if item else None
        if tid:
            self._render(tid)

    def _render(self, topic_id: str) -> None:
        self.current_topic = topic_id
        self.browser.setHtml(HELP[topic_id].to_html())

    def show_topic(self, view_id: str) -> None:
        """Open the guide page for a screen id (or a general topic id)."""
        tid = topic_for(view_id)
        if self.search_box.text():
            self.search_box.clear()
        self._render(tid)
        self._select(tid)
