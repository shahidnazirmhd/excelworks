"""Shown for modules scheduled for a later phase. Honest about status; shows the shared workflow."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from app.constants import NavItem
from ui.components.card import Card, PageHeader
from ui.components.stepper import WorkflowStepper
from ui.views.base import BaseView


class UpcomingModuleView(BaseView):
    def __init__(self, ctx, host, item: NavItem, category_label: str):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader(item.label, item.description, badge=f"Planned for Phase {item.phase}"))
        self.root.addWidget(WorkflowStepper())
        card = Card()
        title = QLabel("This module is not implemented yet")
        title.setObjectName("SectionTitle")
        text = QLabel(
            f"{item.label} belongs to “{category_label}” and is scheduled for Phase {item.phase} of development. "
            "The navigation entry, history/audit logging and background worker framework it will use are "
            "already in place."
        )
        text.setWordWrap(True)
        card.body.addWidget(title)
        card.body.addWidget(text)
        self.root.addWidget(card)
        self.root.addStretch(1)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
