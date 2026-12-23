"""Data Cleaning: choose the clean-up steps and columns, preview the changes per step, write a new file."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QWidget

from core import cleaning_engine as ce
from ui.components.card import Card
from ui.views.table_op_view import TableOpView, combo

CASES = [("keep", "Keep as it is"), ("upper", "UPPER CASE"), ("lower", "lower case"), ("title", "Title Case")]


class CleaningView(TableOpView):
    ENGINE = ce
    OPERATION = "data_cleaning"
    ACTION = "Clean"
    PROMPT = "Drop the Excel or CSV file to clean"
    STAT_COLS = [("#", "#"), ("step", "Step"), ("cells", "Changed"), ("note", "Note")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Data Cleaning",
                         "Trim, tidy and fill values, and remove blank rows and columns. Saved as a new file.")

    def build_options(self) -> QWidget:
        card = Card()
        form = QFormLayout()
        self.all_text = QCheckBox("Clean all text columns")
        self.all_text.setChecked(True)
        self.col_list = QListWidget()
        self.col_list.setMaximumHeight(90)
        self.col_list.setEnabled(False)
        self.all_text.toggled.connect(lambda on: self.col_list.setEnabled(not on))
        self.clean_headers = QCheckBox("Tidy the column names (trim, collapse spaces)")
        self.invisible = QCheckBox("Remove invisible characters (no-break and zero-width spaces, control characters)")
        self.invisible.setChecked(True)
        self.punct = QCheckBox("Straighten curly quotes and long dashes")
        self.trim = QCheckBox("Trim spaces at the start and end")
        self.trim.setChecked(True)
        self.collapse = QCheckBox("Collapse repeated spaces")
        self.collapse.setChecked(True)
        self.case = combo(CASES)
        self.blank_null = QCheckBox("Turn blank cells and the placeholders below into empty cells")
        self.blank_null.setChecked(True)
        self.tokens = QLineEdit(", ".join(ce.DEFAULT_TOKENS))
        self.tokens.setToolTip("Cells equal to one of these (any case) become empty. Clear the box for none.")
        self.fill_down = QCheckBox("Fill empty cells with the value above (chosen columns)")
        self.blank_rows = QCheckBox("Remove rows where every cell is empty")
        self.blank_rows.setChecked(True)
        self.blank_cols = QCheckBox("Remove columns that are completely empty")
        form.addRow("", self.all_text)
        form.addRow("Or only these columns", self.col_list)
        form.addRow("", self.clean_headers)
        form.addRow("", self.invisible)
        form.addRow("", self.punct)
        form.addRow("", self.trim)
        form.addRow("", self.collapse)
        form.addRow("Letter case", self.case)
        form.addRow("", self.blank_null)
        form.addRow("Placeholders", self.tokens)
        form.addRow("", self.fill_down)
        form.addRow("", self.blank_rows)
        form.addRow("", self.blank_cols)
        card.body.addLayout(form)
        return card

    def columns_changed(self, columns: list[str]) -> None:
        self.col_list.clear()
        for c in columns:
            item = QListWidgetItem(c)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.col_list.addItem(item)

    def make_options(self) -> ce.CleaningOptions:
        columns = None
        if not self.all_text.isChecked():
            columns = [self.col_list.item(i).text() for i in range(self.col_list.count())
                       if self.col_list.item(i).checkState() == Qt.CheckState.Checked]
            if not columns:
                raise ValueError("Tick at least one column, or choose to clean all text columns.")
        return ce.CleaningOptions(
            columns=columns, clean_headers=self.clean_headers.isChecked(), remove_invisible=self.invisible.isChecked(),
            normalize_punctuation=self.punct.isChecked(), trim=self.trim.isChecked(),
            collapse_spaces=self.collapse.isChecked(), case=self.case.currentData(),
            blank_to_null=self.blank_null.isChecked(),
            null_tokens=[x.strip() for x in self.tokens.text().split(",") if x.strip()],
            fill_down=self.fill_down.isChecked(), remove_blank_rows=self.blank_rows.isChecked(),
            remove_blank_columns=self.blank_cols.isChecked())

    def reset_options(self) -> None:
        self.col_list.clear()
        self.all_text.setChecked(True)
