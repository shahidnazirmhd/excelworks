"""Left navigation: searchable, collapsible category tree driven by app.constants.NAV."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from app.config import APP_NAME, app_icon_path
from app.constants import NAV
from ui.icons import icon
from ui.theme import palette

ITEM_ID_ROLE = Qt.ItemDataRole.UserRole

LOGO_SIZE = 28          # logical pixels; drawn from the same PNG as the application icon


class Sidebar(QFrame):
    navigate = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(272)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 8)
        lay.setSpacing(8)

        lay.addLayout(self._build_brand())

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search operations  (Ctrl+K)")
        self.search.setClearButtonEnabled(True)
        self.search.setContentsMargins(0, 0, 0, 0)
        box = QVBoxLayout()
        box.setContentsMargins(12, 0, 12, 0)
        box.addWidget(self.search)
        lay.addLayout(box)

        self.tree = QTreeWidget()
        self.tree.setObjectName("NavTree")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setAnimated(True)
        self.tree.setIconSize(self.tree.iconSize().expandedTo(self.tree.iconSize()))
        self.tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.tree, 1)

        self._items: dict[str, QTreeWidgetItem] = {}
        self._categories: dict[str, QTreeWidgetItem] = {}
        self._build()

        self.tree.itemClicked.connect(self._clicked)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_first_match)

    # ------------------------------------------------------------------ construction
    def _build(self) -> None:
        self.tree.clear()
        self._items.clear()
        self._categories.clear()
        colour = palette()["text_muted"]
        for cat in NAV:
            top = QTreeWidgetItem([cat.label])
            top.setIcon(0, icon(cat.icon, colour))
            top.setFlags(Qt.ItemFlag.ItemIsEnabled)
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            self.tree.addTopLevelItem(top)
            self._categories[cat.id] = top
            for it in cat.items:
                child = QTreeWidgetItem([it.label])
                child.setData(0, ITEM_ID_ROLE, it.id)
                child.setToolTip(0, it.description)
                top.addChild(child)
                self._items[it.id] = child
        self._categories["dashboard"].setExpanded(True)

    def refresh_icons(self) -> None:
        colour = palette()["text_muted"]
        for cat in NAV:
            self._categories[cat.id].setIcon(0, icon(cat.icon, colour))

    # ------------------------------------------------------------------ behaviour
    def _clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        item_id = item.data(0, ITEM_ID_ROLE)
        if item_id:
            self.navigate.emit(item_id)
        else:
            item.setExpanded(not item.isExpanded())

    def select(self, item_id: str) -> None:
        item = self._items.get(item_id)
        if item:
            item.parent().setExpanded(True)
            self.tree.setCurrentItem(item)

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for cat in NAV:
            top = self._categories[cat.id]
            any_visible = False
            for it in cat.items:
                match = not needle or needle in it.label.lower() or needle in it.description.lower()
                self._items[it.id].setHidden(not match)
                any_visible = any_visible or match
            top.setHidden(not any_visible)
            if needle:
                top.setExpanded(any_visible)

    def _open_first_match(self) -> None:
        for cat in NAV:
            for it in cat.items:
                if not self._items[it.id].isHidden():
                    self.select(it.id)
                    self.navigate.emit(it.id)
                    return

    def _build_brand(self) -> QHBoxLayout:
        """Application icon + name at the top of the sidebar."""
        row = QHBoxLayout()
        row.setContentsMargins(16, 0, 12, 0)
        row.setSpacing(10)
        path = app_icon_path()
        if path is not None:
            ratio = self.devicePixelRatioF() or 1.0
            pix = QPixmap(str(path)).scaled(int(LOGO_SIZE * ratio), int(LOGO_SIZE * ratio),
                                            Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
            pix.setDevicePixelRatio(ratio)
            logo = QLabel()
            logo.setPixmap(pix)
            logo.setFixedSize(LOGO_SIZE, LOGO_SIZE)
            logo.setAccessibleName(f"{APP_NAME} logo")
            self.logo = logo
            row.addWidget(logo)
        name = QLabel(APP_NAME)
        name.setObjectName("Brand")
        row.addWidget(name)
        row.addStretch(1)
        return row
