"""Text Transformation: an ordered list of text steps (trim, case, replace, remove, pad, extract, split, merge)."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from core import textops_engine as te
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

OPS = [("trim", "Trim spaces"), ("case", "Change case"), ("replace", "Find and replace"),
       ("remove", "Remove characters"), ("pad", "Pad to a width"), ("extract", "Extract part of the text"),
       ("split", "Split into columns"), ("merge", "Merge columns")]
MODES = {
    "trim": [("edges", "At the start and end"), ("all", "Also inside (one space between words)")],
    "case": [("upper", "UPPER CASE"), ("lower", "lower case"), ("title", "Title Case"), ("sentence", "Sentence case")],
    "remove": [("digits", "Digits"), ("letters", "Letters"), ("punctuation", "Punctuation"), ("spaces", "Spaces"),
               ("control", "Hidden control characters"), ("chars", "These characters…")],
    "pad": [("left", "Add at the start (007)"), ("right", "Add at the end")],
    "extract": [("first", "First N characters"), ("last", "Last N characters"), ("before", "Text before a delimiter"),
                ("after", "Text after a delimiter"), ("between", "Text between two markers"),
                ("regex", "Pattern (regex)"), ("digits", "Digits only"), ("letters", "Letters only"),
                ("email", "E-mail address")],
}
# which widgets each (op, mode) shows: (text label, text2 label, number label, flags)
FLAGS = ("regex", "case", "from_end", "if_missing", "keep", "skip")


def layout_for(op: str, mode: str) -> dict:
    d = {"mode": op in MODES, "text": None, "text2": None, "number": None, "names": False, "columns": False,
         "flags": {}}
    if op == "replace":
        d.update(text="Find", text2="Replace with")
        d["flags"] = {"regex": "Pattern (regex)", "case": "Match case"}
    elif op == "remove" and mode == "chars":
        d["text"] = "Characters"
    elif op == "pad":
        d.update(text="Pad character", number="Width")
    elif op == "extract":
        if mode in ("first", "last"):
            d["number"] = "Characters"
        elif mode in ("before", "after"):
            d["text"] = "Delimiter"
            d["flags"]["from_end"] = "Use the last one"
        elif mode == "between":
            d.update(text="From", text2="To")
        elif mode == "regex":
            d["text"] = "Pattern"
        d["flags"]["if_missing"] = "Keep the whole value if not found"
    elif op == "split":
        d.update(text="Delimiter", number="Parts (0 = automatic)", names=True)
        d["flags"]["keep"] = "Keep the original column"
    elif op == "merge":
        d.update(text="Separator", columns=True)
        d["flags"] = {"skip": "Leave out empty values", "keep": "Keep the original columns"}
    return d


class StepRow(QFrame):
    def __init__(self, columns: list[str], on_remove, on_move):
        super().__init__()
        self.setObjectName("Card")
        self.columns = columns
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        top, mid = QHBoxLayout(), QHBoxLayout()
        self.number = QLabel("1.")
        self.op = combo(OPS)
        self.mode = QComboBox()
        self.column = QComboBox()
        self.column.setEditable(True)
        self.column.addItems(columns)
        self.column.setToolTip("Pick a column, or type the name of a column an earlier step creates.")
        self.merge_btn = QToolButton()
        self.merge_btn.setText("Columns…")
        self.merge_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self)
        self.merge_btn.setMenu(self.menu)
        self.merge_actions = []
        for c in columns:
            act = self.menu.addAction(c)
            act.setCheckable(True)
            act.toggled.connect(self._merge_label)
            self.merge_actions.append(act)
        up, down, rm = QPushButton("↑"), QPushButton("↓"), QPushButton("✕")
        for b in (up, down, rm):
            b.setFixedWidth(32)
        up.clicked.connect(lambda: on_move(self, -1))
        down.clicked.connect(lambda: on_move(self, 1))
        rm.clicked.connect(lambda: on_remove(self))
        self.target = QLineEdit()
        self.target.setPlaceholderText("Result column (empty = change in place)")
        top.addWidget(self.number)
        top.addWidget(self.op, 2)
        top.addWidget(self.column, 3)
        top.addWidget(self.merge_btn, 2)
        top.addWidget(self.mode, 3)
        top.addWidget(up)
        top.addWidget(down)
        top.addWidget(rm)
        self.l1, self.l2, self.ln = QLabel(), QLabel(), QLabel()
        self.text, self.text2 = QLineEdit(), QLineEdit()
        self.num = QSpinBox()
        self.num.setRange(0, 10000)
        self.names = QLineEdit()
        self.names.setPlaceholderText("New column names, comma separated (optional)")
        self.checks = {k: QCheckBox() for k in FLAGS}
        self.checks["skip"].setChecked(True)
        self.checks["keep"].setChecked(True)
        for w in (self.l1, self.text, self.l2, self.text2, self.ln, self.num, self.names, *self.checks.values(),
                  self.target):
            mid.addWidget(w, 1 if isinstance(w, QLineEdit) else 0)
        outer.addLayout(top)
        outer.addLayout(mid)
        self.op.currentIndexChanged.connect(self._op_changed)
        self.mode.currentIndexChanged.connect(self._refresh)
        self._op_changed()

    def _merge_label(self, *_a) -> None:
        n = len(self.checked_columns())
        self.merge_btn.setText(f"Columns… ({n})" if n else "Columns…")

    def checked_columns(self) -> list[str]:
        return [a.text() for a in self.merge_actions if a.isChecked()]

    def _op_changed(self) -> None:
        op = self.op.currentData()
        self.mode.blockSignals(True)
        self.mode.clear()
        for key, label in MODES.get(op, []):
            self.mode.addItem(label, key)
        self.mode.blockSignals(False)
        self._refresh()

    def _refresh(self) -> None:
        op, mode = self.op.currentData(), self.mode.currentData() or ""
        lay = layout_for(op, mode)
        self.mode.setVisible(lay["mode"])
        self.column.setVisible(not lay["columns"])
        self.merge_btn.setVisible(lay["columns"])
        for lab, edit, key in ((self.l1, self.text, "text"), (self.l2, self.text2, "text2")):
            lab.setVisible(lay[key] is not None)
            edit.setVisible(lay[key] is not None)
            lab.setText(lay[key] or "")
        self.ln.setVisible(lay["number"] is not None)
        self.num.setVisible(lay["number"] is not None)
        self.ln.setText(lay["number"] or "")
        self.names.setVisible(lay["names"])
        for k, box in self.checks.items():
            box.setVisible(k in lay["flags"])
            box.setText(lay["flags"].get(k, ""))
        self.target.setPlaceholderText("New column name (required)" if lay["columns"] else
                                       "New columns are named automatically" if op == "split" else
                                       "Result column (empty = change in place)")
        self.target.setVisible(op != "split")

    def to_step(self) -> te.TextStep:
        op = self.op.currentData()
        c = self.checks
        return te.TextStep(
            op=op, column="" if op == "merge" else self.column.currentText().strip(),
            target=self.target.text().strip() if op != "split" else "", mode=self.mode.currentData() or "",
            text=self.text.text(), text2=self.text2.text(), number=self.num.value(),
            columns=self.checked_columns() if op == "merge" else [],
            names=[n.strip() for n in self.names.text().split(",") if n.strip()],
            regex=c["regex"].isChecked(), case_sensitive=c["case"].isChecked(),
            keep_original=c["keep"].isChecked(), skip_empty=c["skip"].isChecked(),
            if_missing="keep" if c["if_missing"].isChecked() else "blank", from_end=c["from_end"].isChecked())


class TextOpsView(TableOpView):
    ENGINE = te
    OPERATION = "text_transform"
    ACTION = "Transform"
    PROMPT = "Drop the Excel or CSV file whose text you want to transform"
    DETAIL_TAB = "Changed cells"
    STAT_COLS = [("step", "Step"), ("column", "Column"), ("result", "Result"), ("changed", "Cells changed / filled"),
                 ("examples", "Examples")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Text Transformation",
                         "Trim, change case, replace, pad, extract, split and merge text. Steps run in order.")

    def build_options(self) -> QWidget:
        self.rows: list[StepRow] = []
        card = Card()
        self.rows_box = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.rows_box)
        add = QPushButton("+ Add step")
        add.clicked.connect(lambda: self.add_row())
        card.body.addWidget(QLabel("Steps (each step sees the result of the one before)"))
        card.body.addWidget(holder)
        card.body.addWidget(add)
        return card

    def add_row(self, op: str | None = None, column: str | None = None) -> StepRow:
        row = StepRow(self.columns, self._remove_row, self._move_row)
        if op:
            row.op.setCurrentIndex(max(0, row.op.findData(op)))
        if column:
            row.column.setCurrentText(column)
        self.rows.append(row)
        self.rows_box.addWidget(row)
        self._renumber()
        return row

    def _renumber(self) -> None:
        for i, r in enumerate(self.rows, 1):
            r.number.setText(f"{i}.")

    def _remove_row(self, row: StepRow) -> None:
        if len(self.rows) <= 1:
            self.host.notify("Keep at least one step.", "warning")
            return
        self._drop(row)
        self._renumber()

    def _move_row(self, row: StepRow, delta: int) -> None:
        i = self.rows.index(row)
        j = i + delta
        if not 0 <= j < len(self.rows):
            return
        self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
        for r in self.rows:
            self.rows_box.removeWidget(r)
        for r in self.rows:
            self.rows_box.addWidget(r)
        self._renumber()

    def _drop(self, row: StepRow) -> None:
        self.rows.remove(row)
        self.rows_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()

    def columns_changed(self, columns: list[str]) -> None:
        for r in list(self.rows):
            self._drop(r)
        self.add_row()

    def make_options(self) -> te.TextOpsOptions:
        if not self.rows:
            raise ValueError("Add at least one step.")
        return te.TextOpsOptions(steps=[r.to_step() for r in self.rows])

    def reset_options(self) -> None:
        for r in list(self.rows):
            self._drop(r)
