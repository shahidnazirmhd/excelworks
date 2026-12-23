"""Accessibility helpers: screen-reader names for form fields and keyboard access to their labels."""
from __future__ import annotations

from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QFormLayout, QLabel, QLayout, QLineEdit,
                               QPlainTextEdit, QSpinBox, QWidget)

FIELDS = (QLineEdit, QComboBox, QSpinBox, QPlainTextEdit)


def _first_field(item) -> QWidget | None:
    if item is None:
        return None
    w = item.widget()
    if w is not None:
        if isinstance(w, FIELDS):
            return w
        for c in w.findChildren(QWidget):
            if isinstance(c, FIELDS):
                return c
        return None
    lay = item.layout()
    if lay is not None:
        for i in range(lay.count()):
            f = _first_field(lay.itemAt(i))
            if f is not None:
                return f
    return None

COMBO_MIN_WIDTH = 160


def make_combos_shrinkable(root: QWidget) -> int:
    """Let drop-downs with long entries shrink in narrow windows instead of forcing the screen wider."""
    n = 0
    for box in root.findChildren(QComboBox):
        if box.minimumSizeHint().width() > COMBO_MIN_WIDTH and box.minimumWidth() == 0:
            box.setMinimumWidth(COMBO_MIN_WIDTH)
            n += 1
    return n


def label_inputs(root: QWidget) -> int:
    """Name every input of a form row after its label and make the label its buddy (Alt+letter / click focuses the
    field). Returns the number of fields named. Safe to call repeatedly."""
    named = 0
    for form in root.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            label_item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            field_item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
            label = label_item.widget() if label_item is not None else None
            field = _first_field(field_item)
            if field is None:
                continue
            text = label.text().replace("&", "").strip().rstrip(":") if isinstance(label, QLabel) else ""
            if text and not field.accessibleName():
                field.setAccessibleName(text)
                named += 1
            if isinstance(label, QLabel) and label.buddy() is None:
                label.setBuddy(field)
    for btn in root.findChildren(QAbstractButton):
        if not btn.accessibleName() and not btn.text().strip() and btn.toolTip():
            btn.setAccessibleName(btn.toolTip())
            named += 1
    for box in root.findChildren(QCheckBox):
        if not box.accessibleDescription() and box.toolTip():
            box.setAccessibleDescription(box.toolTip())
    return named


# What an empty list says, per screen: tells the user what to do next instead of showing a blank box.
EMPTY_TEXT: dict[str, dict[str, str]] = {
    "recent_files": {"table": "No files yet. Drop spreadsheets above, or open one in any operation."},
    "history": {"table": "Nothing has been processed yet. Finished operations are listed here."},
    "favorites": {"table": "No favorites yet. Use the star in the header to pin a screen or file."},
    "recent_projects": {"table": "No saved settings yet. Save mappings, rules or workflows and they appear here."},
    "template_mgmt": {"table": "No saved settings found. Use 'Save these settings' on an operation screen."},
    "workflow_builder": {"table": "No steps yet. Choose an operation and saved settings above, then press Add step."},
    "batch_jobs": {"table": "No jobs yet. Press New job… to automate a batch or a workflow.",
                   "history": "No runs yet. Select a job and press Run selected."},
    "scheduled_tasks": {"table": "No jobs yet. Create one in Batch Jobs, then schedule it here.",
                        "history": "Nothing has run on a schedule yet."},
    "database": {"table": "Press Refresh to list the tables."},
}


def apply_empty_states(view_id: str, view: QWidget) -> int:
    from ui.components.data_table import DataTable
    n = 0
    for attr, text in EMPTY_TEXT.get(view_id, {}).items():
        table = getattr(view, attr, None)
        if isinstance(table, DataTable):
            table.set_empty_text(text)
            n += 1
    return n
