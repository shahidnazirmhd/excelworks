"""Data Import and Export: convert many spreadsheets / text files between XLSX, CSV, TSV and TXT."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from core import import_export_engine as ie
from ui.components.card import Card
from ui.views.multi_file_view import FORMATS, MultiFileView, combo

SHEET_MODES = [("first", "The first worksheet"), ("named", "One worksheet, by name"),
               ("all", "All worksheets (one file per worksheet for text output)")]
IN_ENCODINGS = [("auto", "Detect automatically"), ("utf-8", "UTF-8"), ("utf-8-sig", "UTF-8 with BOM"),
                ("cp1252", "Windows-1252 (Western Europe)"), ("latin-1", "Latin-1"), ("utf-16", "UTF-16")]
OUT_ENCODINGS = [("utf-8-sig", "UTF-8 with BOM (best for Excel)"), ("utf-8", "UTF-8"),
                 ("cp1252", "Windows-1252"), ("utf-16", "UTF-16")]
IN_DELIMS = [("auto", "Detect automatically"), (",", "Comma ,"), (";", "Semicolon ;"), ("\t", "Tab"), ("|", "Pipe |")]
OUT_DELIMS = [("", "The usual one for the format"), (",", "Comma ,"), (";", "Semicolon ;"), ("\t", "Tab"),
              ("|", "Pipe |")]


class ImportExportView(MultiFileView):
    ENGINE = ie
    OPERATION = "import_export"
    ACTION = "Convert"
    PROMPT = "Drop the files to convert (Excel, CSV, TSV, TXT or ZIP — several allowed)"
    PLAN_COLS = [("file", "File"), ("kind", "Type"), ("sheets", "Worksheets"), ("rows", "Rows (estimate)"),
                 ("outputs", "New file(s)"), ("status", "Status")]
    RESULT_COLS = [("source", "File"), ("sheet", "Worksheet"), ("output", "New file"), ("rows", "Rows"),
                   ("status", "Result"), ("message", "Message")]

    def __init__(self, ctx, host):
        super().__init__(ctx, host, "Data Import and Export",
                         "Convert files between Excel, CSV, TSV and text — with the encoding and delimiter you need.")

    def default_output_folder(self) -> str:
        return "converted"

    def build_settings(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        card = Card()
        form = QFormLayout()
        self.out_format = combo(FORMATS)
        self.out_format.setCurrentIndex(self.out_format.findData("csv"))
        self.sheet_mode = combo(SHEET_MODES)
        self.sheet_name = QLineEdit()
        self.sheet_name.setPlaceholderText("Worksheet name")
        self.has_header = QCheckBox("First row contains column headers")
        self.has_header.setChecked(True)
        self.keep_text = QCheckBox("Keep every value as text (never turn text into numbers or dates)")
        self.in_encoding = combo(IN_ENCODINGS)
        self.in_delim = combo(IN_DELIMS)
        self.out_encoding = combo(OUT_ENCODINGS)
        self.out_delim = combo(OUT_DELIMS)
        self.on_error = combo([("continue", "Skip a file with a problem and report it"),
                               ("stop", "Stop at the first problem")])
        self.out_format.currentIndexChanged.connect(self._refresh)
        self.sheet_mode.currentIndexChanged.connect(self._refresh)
        form.addRow("Convert to", self.out_format)
        form.addRow("Worksheets of Excel files", self.sheet_mode)
        form.addRow("   worksheet name", self.sheet_name)
        form.addRow("", self.has_header)
        form.addRow("", self.keep_text)
        form.addRow("Text files: encoding", self.in_encoding)
        form.addRow("Text files: delimiter", self.in_delim)
        form.addRow("New text file: encoding", self.out_encoding)
        form.addRow("New text file: delimiter", self.out_delim)
        form.addRow("On a problem", self.on_error)
        card.body.addLayout(form)
        lay.addWidget(card)
        hint = QLabel("Large files are converted in pieces, so they do not have to fit in memory. Values are "
                      "converted; formatting, formulas and macros are not.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        self._refresh()
        return wrap

    def _refresh(self) -> None:
        text_out = self.out_format.currentData() != "xlsx"
        self.sheet_name.setEnabled(self.sheet_mode.currentData() == "named")
        self.out_encoding.setEnabled(text_out)
        self.out_delim.setEnabled(text_out)

    def make_options(self) -> ie.ConvertOptions:
        return ie.ConvertOptions(
            output_format=self.out_format.currentData(), sheet_mode=self.sheet_mode.currentData(),
            sheet=self.sheet_name.text().strip(), has_header=self.has_header.isChecked(),
            input_encoding=self.in_encoding.currentData(), input_delimiter=self.in_delim.currentData(),
            output_encoding=self.out_encoding.currentData(), output_delimiter=self.out_delim.currentData(),
            keep_text=self.keep_text.isChecked(), on_error=self.on_error.currentData())

    def plan_rows(self, plan) -> list[dict]:
        return [{"file": i.display, "kind": i.kind.upper(), "sheets": ", ".join(i.sheets),
                 "rows": "" if i.rows is None else f"{i.rows:,}",
                 "outputs": ", ".join(p.name for p in i.outputs),
                 "status": i.status if not i.message else f"{i.status}: {i.message}"} for i in plan.items]

    def result_rows(self, data) -> list[dict]:
        from pathlib import Path
        return [{"source": f.source, "sheet": f.sheet, "output": Path(f.output).name if f.output else "",
                 "rows": f.rows, "status": f.status, "message": f.message} for f in data.files]

    def reset_settings(self) -> None:
        self.sheet_name.clear()
