"""Workflow Builder: chain operations (with their saved settings) into a workflow and save it."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from app.constants import find_item
from core import workflow_engine as we
from ui.components.flow_layout import FlowLayout
from ui.components.card import Card, PageHeader
from ui.components.data_table import DataTable
from ui.views.base import BaseView

# the screen whose "Save these settings" button creates the settings of an operation
SCREEN_OF = {"data_standardization": "standardization"}


def _combo(pairs) -> QComboBox:
    box = QComboBox()
    for key, label in pairs:
        box.addItem(label, key)
    return box


class WorkflowBuilderView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Workflow Builder",
                                       "Chain operations into a workflow you can save and run again on new files."))
        self.steps: list[we.WorkflowStep] = []
        self.loaded_name = ""
        self._records: dict = {}

        head = Card()
        top = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Workflow name, for example Monthly branch report")
        self.description = QLineEdit()
        self.description.setPlaceholderText("What this workflow is for (optional)")
        top.addWidget(self.name, 2)
        top.addWidget(self.description, 3)
        head.body.addLayout(top)
        load = QHBoxLayout()
        self.saved = _combo([("", "— open a saved workflow —")])
        self.load_btn = QPushButton("Open")
        self.new_btn = QPushButton("New workflow")
        load.addWidget(self.saved, 1)
        load.addWidget(self.load_btn)
        load.addWidget(self.new_btn)
        head.body.addLayout(load)
        self.root.addWidget(head)

        add = Card()
        row = QHBoxLayout()
        self.operation = _combo(list(we.operations().items()))
        self.template = _combo([])
        self.refresh_btn = QPushButton("Refresh")
        self.open_op_btn = QPushButton("Open this operation…")
        self.add_btn = QPushButton("Add step ↓")
        for w, stretch in ((self.operation, 2), (self.template, 2)):
            row.addWidget(w, stretch)
        row.setSpacing(8)
        add.body.addLayout(row)
        flow = FlowLayout()
        for b in (self.refresh_btn, self.open_op_btn, self.add_btn):
            flow.addWidget(b)
        add.body.addLayout(flow)
        self.hint = QLabel("")
        self.hint.setObjectName("Muted")
        self.hint.setWordWrap(True)
        add.body.addWidget(self.hint)
        self.root.addWidget(add)

        self.table = DataTable([("n", "Step"), ("operation", "Operation"), ("template", "Saved settings"),
                                ("note", "Note")])
        self.table.setSortingEnabled(False)
        self.table.proxy.sort(-1)                          # keep the steps in workflow order, whatever the header did
        self.root.addWidget(self.table, 1)

        buttons = FlowLayout()
        self.up_btn = QPushButton("Move up")
        self.down_btn = QPushButton("Move down")
        self.remove_btn = QPushButton("Remove step")
        self.clear_btn = QPushButton("Remove all")
        self.save_btn = QPushButton("Save workflow")
        self.save_btn.setObjectName("Primary")
        for b in (self.up_btn, self.down_btn, self.remove_btn, self.clear_btn):
            buttons.addWidget(b)
        buttons.addWidget(self.save_btn)
        self.root.addLayout(buttons)

        self.operation.currentIndexChanged.connect(self.reload_templates)
        self.refresh_btn.clicked.connect(self.refresh)
        self.open_op_btn.clicked.connect(self._open_operation)
        self.add_btn.clicked.connect(self.add_clicked)
        self.up_btn.clicked.connect(lambda: self.move(-1))
        self.down_btn.clicked.connect(lambda: self.move(1))
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn.clicked.connect(self.clear_steps)
        self.save_btn.clicked.connect(self.save_clicked)
        self.load_btn.clicked.connect(lambda: self.load(self.saved.currentData()))
        self.new_btn.clicked.connect(self.new_workflow)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.reload_templates()
        self._reload_saved()
        pending = getattr(self.ctx, "workflow_to_edit", None)
        if pending:
            self.ctx.workflow_to_edit = None
            self.load(pending)

    def _reload_saved(self) -> None:
        keep = self.saved.currentData()
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItem("— open a saved workflow —", "")
        for r in self.ctx.templates.list("workflow"):
            self.saved.addItem(r.name, r.name)
        self.saved.setCurrentIndex(max(0, self.saved.findData(keep)))
        self.saved.blockSignals(False)

    def reload_templates(self, *_a) -> None:
        if not hasattr(self, "template"):
            return
        op = self.operation.currentData()
        keep = self.template.currentData()
        try:
            records = self.ctx.templates.list(op) if op else []
        except Exception:                                  # noqa: BLE001
            records = []
        self._records = {r.name: r for r in records}
        self.template.blockSignals(True)
        self.template.clear()
        for r in records:
            self.template.addItem(r.name, r.name)
        if keep in self._records:
            self.template.setCurrentIndex(self.template.findData(keep))
        self.template.blockSignals(False)
        label = we.label_of(op)
        self.hint.setText("" if records else f"No saved settings for {label} yet. Open the operation, configure it on a "
                          "sample file and press its 'Save these settings…' button.")
        self._update_buttons()

    # ------------------------------------------------------------------ steps
    def _redraw(self) -> None:
        self.table.set_rows([{"n": i + 1, "operation": s.label, "template": s.template or "(unnamed)",
                              "note": "" if i == 0 else "Works on the result of the previous step"}
                             for i, s in enumerate(self.steps)])
        self._update_buttons()

    def _selected_index(self) -> int | None:
        rec = self.table.selected_record()
        return None if rec is None else int(rec["n"]) - 1

    def _update_buttons(self) -> None:
        i = self._selected_index()
        n = len(self.steps)
        self.up_btn.setEnabled(i is not None and i > 0)
        self.down_btn.setEnabled(i is not None and i < n - 1)
        self.remove_btn.setEnabled(i is not None)
        self.clear_btn.setEnabled(n > 0)
        self.add_btn.setEnabled(self.template.count() > 0)
        self.save_btn.setEnabled(n > 0)

    def add_step(self, operation: str, template_name: str) -> bool:
        rec = self.ctx.templates.get(operation, template_name, mark_used=False)
        if rec is None:
            self.host.notify("Those saved settings no longer exist.", "error")
            return False
        if len(self.steps) >= we.MAX_STEPS:
            self.host.notify(f"A workflow can have at most {we.MAX_STEPS} steps.", "warning")
            return False
        self.steps.append(we.WorkflowStep(operation, dict(rec.config), rec.name))
        self._redraw()
        return True

    def add_clicked(self) -> None:
        if self.template.currentData():
            self.add_step(self.operation.currentData(), self.template.currentData())

    def move(self, delta: int) -> None:
        i = self._selected_index()
        if i is None or not 0 <= i + delta < len(self.steps):
            return
        self.steps[i], self.steps[i + delta] = self.steps[i + delta], self.steps[i]
        self._redraw()
        self.table.selectRow(i + delta)

    def remove_selected(self) -> None:
        i = self._selected_index()
        if i is not None:
            del self.steps[i]
            self._redraw()

    def clear_steps(self) -> None:
        self.steps = []
        self._redraw()

    def _open_operation(self) -> None:
        op = self.operation.currentData()
        screen = SCREEN_OF.get(op, op)
        if find_item(screen):
            self.host.navigate(screen)

    # ------------------------------------------------------------------ save / load
    def current_workflow(self) -> we.Workflow:
        return we.Workflow(self.name.text().strip(), list(self.steps), self.description.text().strip())

    def save_workflow(self, replace: bool = False) -> str:
        """Validate and store the workflow. Raises ValueError (readable) when it cannot be saved, or when a different
        workflow with this name exists and `replace` is False."""
        wf = self.current_workflow()
        we.validate_workflow(wf)
        exists = self.ctx.templates.get("workflow", wf.name, mark_used=False) is not None
        if exists and wf.name != self.loaded_name and not replace:
            raise FileExistsError(f"A workflow named '{wf.name}' already exists.")
        self.ctx.templates.save("workflow", wf.name, wf.to_config(), wf.description)
        self.loaded_name = wf.name
        self._reload_saved()
        self.saved.setCurrentIndex(self.saved.findData(wf.name))
        return wf.name

    def save_clicked(self) -> None:
        try:
            name = self.save_workflow()
        except FileExistsError as exc:
            if QMessageBox.question(self, "Replace workflow", f"{exc}\nReplace it?") != QMessageBox.StandardButton.Yes:
                return
            name = self.save_workflow(replace=True)
        except ValueError as exc:
            self.host.notify(str(exc), "error")
            return
        self.host.notify(f"Workflow '{name}' saved. Run it from Saved Workflows.", "success")

    def load(self, name: str | None) -> bool:
        if not name:
            return False
        rec = self.ctx.templates.get("workflow", name, mark_used=False)
        if rec is None:
            self.host.notify("That workflow no longer exists.", "error")
            return False
        try:
            wf = we.Workflow.from_config(rec.name, rec.config, rec.description)
        except ValueError as exc:
            self.host.notify(str(exc), "error")
            return False
        self.steps = wf.steps
        self.name.setText(wf.name)
        self.description.setText(wf.description)
        self.loaded_name = wf.name
        self._redraw()
        return True

    def new_workflow(self) -> None:
        self.steps = []
        self.loaded_name = ""
        self.name.clear()
        self.description.clear()
        self._redraw()
