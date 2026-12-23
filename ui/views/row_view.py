"""Row Operations: delete, move, insert and reverse rows, preview where every row goes, write a new file."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QPlainTextEdit, QFormLayout, QWidget

from core import row_engine as re_
from ui.components.card import Card
from ui.views.table_op_view import TableOpView


class RowView(TableOpView):
    ENGINE = re_
    OPERATION = "row_ops"
    ACTION = "Apply"
    PROMPT = "Drop the Excel or CSV file to change its rows"
    STAT_COLS = [("change", "Change"), ("rows", "Rows"), ("detail", "Details")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Row Operations",
                         "Delete, move, insert and reverse rows, then save the result as a new file.")

    def build_options(self) -> QWidget:
        card = Card()
        form = QFormLayout()
        card.body.addWidget(QLabel("Use the row numbers you see in Excel (the header is row 1). Everything refers to "
                                   "the ORIGINAL rows."))
        self.delete_rows = QLineEdit()
        self.delete_rows.setPlaceholderText("Rows to delete, e.g. 2-5, 9, 20-   (20- means row 20 to the end)")
        self.delete_blank = QCheckBox("Delete rows where every cell is empty")
        self.moves = QPlainTextEdit()
        self.moves.setPlaceholderText("One move per line: rows > before row\n5-7 > 2      (rows 5 to 7 go before row 2)"
                                      "\n3 > end")
        self.moves.setMaximumHeight(70)
        self.inserts = QPlainTextEdit()
        self.inserts.setPlaceholderText("One per line: before row (or before row : count)\n5       (one blank row before "
                                        "row 5)\n10:3    (three blank rows before row 10)")
        self.inserts.setMaximumHeight(70)
        self.reverse = QCheckBox("Reverse the order of all rows (applied last)")
        form.addRow("Delete rows", self.delete_rows)
        form.addRow("", self.delete_blank)
        form.addRow("Move rows", self.moves)
        form.addRow("Insert blank rows", self.inserts)
        form.addRow("", self.reverse)
        card.body.addLayout(form)
        return card

    def make_options(self) -> re_.RowOptions:
        return re_.RowOptions(delete_rows=self.delete_rows.text().strip(), delete_blank=self.delete_blank.isChecked(),
                              moves=re_.parse_moves(self.moves.toPlainText()),
                              inserts=re_.parse_inserts(self.inserts.toPlainText()), reverse=self.reverse.isChecked())

    def reset_options(self) -> None:
        self.delete_rows.clear()
        self.moves.clear()
        self.inserts.clear()
        self.delete_blank.setChecked(False)
        self.reverse.setChecked(False)
