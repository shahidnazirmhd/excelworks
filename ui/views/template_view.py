"""Template Management: list, search, rename, describe, duplicate, delete, export and import saved settings."""
from __future__ import annotations

import json

from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter)
from PySide6.QtCore import Qt

from app.constants import find_item
from core import template_io as tio
from core.batch_engine import OPERATIONS as BATCH_OPERATIONS
from ui.components.flow_layout import FlowLayout
from ui.components.card import PageHeader
from ui.components.data_table import DataTable
from ui.views.base import BaseView
from ui.views.formatting import fmt_datetime, operation_label

DEDICATED_LABELS = {"mapping": "Column Mapping", "validation": "Validation rules",
                    "reconciliation": "Reconciliation", "workflow": "Workflow"}
KIND_TO_SCREEN = {"data_standardization": "standardization", "mapping": "column_mapping", "workflow": "saved_workflows"}
MAX_DETAIL_CHARS = 20000


def type_label(kind: str) -> str:
    if kind in BATCH_OPERATIONS:
        return BATCH_OPERATIONS[kind].label
    return DEDICATED_LABELS.get(kind) or operation_label(kind)


class TemplateView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Template Management",
                                       "Your saved settings: mappings, rules and operation settings for batch processing."))
        bar = QHBoxLayout()
        self.kind_filter = QComboBox()
        self.kind_filter.setMinimumWidth(220)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name, description or type…")
        self.search.setClearButtonEnabled(True)
        self.count = QLabel("")
        self.count.setObjectName("Muted")
        bar.addWidget(self.kind_filter)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count)
        self.root.addLayout(bar)

        self.table = DataTable([("name", "Name"), ("type", "Type"), ("description", "Description"),
                                ("updated", "Saved"), ("used", "Last used")])
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a template to see its settings.")
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.root.addWidget(split, 1)

        buttons = FlowLayout()
        self.btns: dict[str, QPushButton] = {}
        for key, label, slot in (("rename", "Rename…", self.rename_clicked), ("describe", "Edit description…", self.describe_clicked),
                                 ("duplicate", "Duplicate", self.duplicate_clicked), ("delete", "Delete", self.delete_clicked),
                                 ("open", "Open operation", self.open_clicked),
                                 ("export", "Export selected…", self.export_selected_clicked),
                                 ("export_all", "Export all shown…", self.export_all_clicked),
                                 ("import", "Import…", self.import_clicked)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            self.btns[key] = b
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.root.addLayout(buttons)

        self.kind_filter.currentIndexChanged.connect(self.reload)
        self.search.textChanged.connect(self.reload)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self._records: dict[tuple[str, str], object] = {}
        self._loading = False
        self.reload()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.reload()

    def _fill_kinds(self) -> None:
        keep = self.kind_filter.currentData()
        kinds = sorted({t.kind for t in self.ctx.templates.list_all()}, key=type_label)
        self.kind_filter.blockSignals(True)
        self.kind_filter.clear()
        self.kind_filter.addItem("All types", "")
        for k in kinds:
            self.kind_filter.addItem(type_label(k), k)
        i = self.kind_filter.findData(keep)
        self.kind_filter.setCurrentIndex(max(0, i))
        self.kind_filter.blockSignals(False)

    def reload(self, *_args) -> None:
        if getattr(self, "_loading", False):
            return
        self._loading = True
        try:
            self._fill_kinds()
            records = self.ctx.templates.list_all(self.kind_filter.currentData() or None, self.search.text())
        finally:
            self._loading = False
        self._records = {(r.kind, r.name): r for r in records}
        self.table.set_rows([{"kind": r.kind, "name": r.name, "type": type_label(r.kind), "description": r.description,
                              "updated": fmt_datetime(r.updated_at), "used": fmt_datetime(r.last_used_at)}
                             for r in records])
        total = len(self.ctx.templates.list_all())
        self.count.setText(f"{len(records)} of {total} template(s)")
        self._selection_changed()

    def selected(self):
        rec = self.table.selected_record()
        return self._records.get((rec["kind"], rec["name"])) if rec else None

    def _selection_changed(self) -> None:
        rec = self.selected()
        has = rec is not None
        for key in ("rename", "describe", "duplicate", "delete", "export"):
            self.btns[key].setEnabled(has)
        self.btns["open"].setEnabled(has and self._screen_for(rec.kind) is not None)
        self.btns["export_all"].setEnabled(bool(self._records))
        if rec is None:
            self.detail.setPlainText("")
            return
        text = json.dumps(rec.config, indent=2, ensure_ascii=False, default=str)
        if len(text) > MAX_DETAIL_CHARS:
            text = text[:MAX_DETAIL_CHARS] + "\n… (shortened)"
        self.detail.setPlainText(text)

    @staticmethod
    def _screen_for(kind: str) -> str | None:
        screen = KIND_TO_SCREEN.get(kind, kind)
        return screen if find_item(screen) else None

    # ------------------------------------------------------------------ actions (the *_clicked methods only ask)
    def _fail(self, exc: Exception) -> None:
        self.host.notify(str(exc), "error")

    def do_rename(self, kind: str, old: str, new: str) -> bool:
        try:
            self.ctx.templates.rename(kind, old, new)
        except ValueError as exc:
            self._fail(exc)
            return False
        self.reload()
        self.host.notify(f"Renamed to '{new.strip()}'.", "success")
        return True

    def rename_clicked(self) -> None:
        rec = self.selected()
        if rec is None:
            return
        new, ok = QInputDialog.getText(self, "Rename template", "New name:", text=rec.name)
        if ok and new.strip():
            self.do_rename(rec.kind, rec.name, new)

    def do_describe(self, kind: str, name: str, text: str) -> bool:
        try:
            self.ctx.templates.set_description(kind, name, text)
        except ValueError as exc:
            self._fail(exc)
            return False
        self.reload()
        return True

    def describe_clicked(self) -> None:
        rec = self.selected()
        if rec is None:
            return
        text, ok = QInputDialog.getText(self, "Description", "What are these settings for?", text=rec.description)
        if ok:
            self.do_describe(rec.kind, rec.name, text)

    def duplicate_clicked(self) -> None:
        rec = self.selected()
        if rec is None:
            return
        try:
            new = self.ctx.templates.duplicate(rec.kind, rec.name)
        except ValueError as exc:
            self._fail(exc)
            return
        self.reload()
        self.host.notify(f"Created '{new}'.", "success")

    def do_delete(self, kind: str, name: str) -> None:
        self.ctx.templates.delete(kind, name)
        self.reload()
        self.host.notify(f"Deleted '{name}'.", "success")

    def delete_clicked(self) -> None:
        rec = self.selected()
        if rec is None:
            return
        if QMessageBox.question(self, "Delete template", f"Delete '{rec.name}' ({type_label(rec.kind)})?\n"
                                "This cannot be undone. Files you already created are not affected."
                                ) == QMessageBox.StandardButton.Yes:
            self.do_delete(rec.kind, rec.name)

    def open_clicked(self) -> None:
        rec = self.selected()
        screen = self._screen_for(rec.kind) if rec else None
        if screen:
            self.host.navigate(screen)

    def do_export(self, records: list, path: str) -> bool:
        try:
            n = tio.write_file(path, records)
        except tio.TemplateFileError as exc:
            self._fail(exc)
            return False
        self.host.notify(f"Exported {n} template(s).", "success")
        return True

    def export_selected_clicked(self) -> None:
        rec = self.selected()
        if rec is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export template", f"{rec.name}.json", "Template files (*.json)")
        if path:
            self.do_export([rec], path)

    def export_all_clicked(self) -> None:
        records = list(self._records.values())
        path, _ = QFileDialog.getSaveFileName(self, "Export templates", "excelworks-templates.json",
                                              "Template files (*.json)")
        if path and records:
            self.do_export(records, path)

    def do_import(self, path: str, policy: str = "rename") -> dict | None:
        try:
            parsed = tio.read_file(path)
            counts = self.ctx.templates.import_items(parsed.items, policy)
        except (tio.TemplateFileError, ValueError) as exc:
            self._fail(exc)
            return None
        counts["invalid"] = len(parsed.skipped)
        self.reload()
        msg = ", ".join(f"{v} {k}" for k, v in counts.items() if v) or "nothing to import"
        self.host.notify(f"Import finished: {msg}.", "warning" if parsed.skipped else "success")
        if parsed.skipped:
            QMessageBox.information(self, "Templates that were not imported", "\n".join(parsed.skipped[:20]))
        return counts

    def import_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import templates", "", "Template files (*.json)")
        if not path:
            return
        try:
            parsed = tio.read_file(path)
        except tio.TemplateFileError as exc:
            self._fail(exc)
            return
        clash = [i for i in parsed.items if self.ctx.templates.get(i.kind, i.name, mark_used=False) is not None]
        policy = "rename"
        if clash:
            box = QMessageBox(self)
            box.setWindowTitle("Templates with the same name")
            box.setText(f"{len(clash)} template(s) already exist with the same name. What should happen?")
            keep = box.addButton("Keep both", QMessageBox.ButtonRole.AcceptRole)
            repl = box.addButton("Replace mine", QMessageBox.ButtonRole.DestructiveRole)
            skip = box.addButton("Skip them", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            policy = "overwrite" if clicked is repl else "skip" if clicked is skip else "rename"
        self.do_import(path, policy)
