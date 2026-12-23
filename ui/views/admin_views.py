"""Administration views: Settings, Processing Logs, Database Management, About."""
from __future__ import annotations

import platform
import sys
from datetime import datetime

from PySide6.QtCore import qVersion, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QWidget)

import PySide6
from app.runtime_settings import apply_runtime_settings
from core import limits
from ui.theme import TEXT_SIZES
from app.config import APP_NAME, APP_VERSION, app_data_dir, backups_dir, database_path, logs_dir
from database.db_manager import DatabaseError
from services.logging_service import log_file_path, read_log_tail, set_level
from ui.components.card import Card, PageHeader
from ui.components.data_table import DataTable
from ui.views.base import BaseView
from ui.views.formatting import fmt_datetime, fmt_duration, fmt_size, operation_label



class SettingsView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Settings", "Preferences are stored locally in the application database."))
        card = Card()
        form = QFormLayout()
        form.setLabelAlignment(form.labelAlignment())
        form.setVerticalSpacing(12)

        self.theme = QComboBox()
        self.theme.addItems(["Light", "Dark"])
        form.addRow("Theme", self.theme)

        out_row = QHBoxLayout()
        self.output_dir = QLineEdit()
        self.output_dir.setPlaceholderText("Default: Documents/ExcelWorks/Output")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        out_row.addWidget(self.output_dir, 1)
        out_row.addWidget(browse)
        wrapper = QWidget()
        wrapper.setLayout(out_row)
        out_row.setContentsMargins(0, 0, 0, 0)
        form.addRow("Output folder", wrapper)

        self.confirm_overwrite = QCheckBox("Ask before overwriting existing files (recommended)")
        form.addRow("Safety", self.confirm_overwrite)
        self.open_after = QCheckBox("Open the output folder after an operation finishes")
        form.addRow("", self.open_after)

        self.recent_limit = QSpinBox()
        self.recent_limit.setRange(5, 200)
        form.addRow("Recent files to keep", self.recent_limit)

        self.log_level = QComboBox()
        self.log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        form.addRow("Log level", self.log_level)

        self.text_size = QComboBox()
        for pct, name in TEXT_SIZES.items():
            self.text_size.addItem(f"{name} ({pct}%)", pct)
        form.addRow("Text size", self.text_size)
        card.body.addLayout(form)

        perf = QFormLayout()
        perf.setVerticalSpacing(12)
        title = QLabel("Large files and speed")
        title.setObjectName("SectionTitle")
        card.body.addSpacing(8)
        card.body.addWidget(title)
        self.fast_reader = QCheckBox("Use the faster Excel reader when possible (recommended)")
        self.fast_reader.setToolTip("Reads .xlsx files several times faster. Switch off if a file shows wrong values.")
        perf.addRow("Reading", self.fast_reader)
        self.memory_limit = QSpinBox()
        self.memory_limit.setRange(0, 1_048_576)
        self.memory_limit.setSingleStep(256)
        self.memory_limit.setSpecialValueText("Automatic")
        self.memory_limit.setSuffix(" MB")
        self.memory_limit.setToolTip("The most memory one file may use when it is opened completely. "
                                     "Automatic uses the memory that is free right now.")
        perf.addRow("Memory limit per file", self.memory_limit)
        self.memory_info = QLabel("")
        self.memory_info.setObjectName("Muted")
        self.memory_info.setWordWrap(True)
        perf.addRow("", self.memory_info)
        card.body.addLayout(perf)
        buttons = QHBoxLayout()
        save = QPushButton("Save settings")
        save.setObjectName("Primary")
        save.clicked.connect(self._save)
        reset = QPushButton("Reload")
        reset.clicked.connect(self.refresh)
        defaults = QPushButton("Restore display and speed defaults")
        defaults.clicked.connect(self.restore_defaults)
        buttons.addWidget(save)
        buttons.addWidget(reset)
        buttons.addWidget(defaults)
        buttons.addStretch(1)
        card.body.addLayout(buttons)
        self.root.addWidget(card)
        self.root.addStretch(1)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose output folder", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def refresh(self) -> None:
        s = self.ctx.settings
        self.theme.setCurrentText(str(s.get("theme")).capitalize())
        self.output_dir.setText(s.get("output_dir") or "")
        self.confirm_overwrite.setChecked(bool(s.get("confirm_overwrite")))
        self.open_after.setChecked(bool(s.get("open_output_folder_after_run")))
        self.recent_limit.setValue(int(s.get("recent_files_limit")))
        self.log_level.setCurrentText(str(s.get("log_level")))
        self.text_size.setCurrentIndex(max(0, self.text_size.findData(int(s.get("text_scale") or 100))))
        self.fast_reader.setChecked(bool(s.get("fast_xlsx_reader")))
        self.memory_limit.setValue(int(s.get("memory_limit_mb") or 0))
        free = limits.detected_memory()
        self.memory_info.setText(
            f"Free memory on this computer right now: {limits.describe(free)}. A file that needs more than the limit is "
            "refused with a message instead of crashing; Split Excel can cut it into smaller parts."
            if free else "The free memory of this computer could not be detected, so no limit is applied unless you set one.")

    def restore_defaults(self) -> None:
        self.text_size.setCurrentIndex(self.text_size.findData(100))
        self.fast_reader.setChecked(True)
        self.memory_limit.setValue(0)

    def _save(self) -> None:
        s = self.ctx.settings
        theme = self.theme.currentText().lower()
        s.set("output_dir", self.output_dir.text().strip())
        s.set("confirm_overwrite", self.confirm_overwrite.isChecked())
        s.set("open_output_folder_after_run", self.open_after.isChecked())
        s.set("recent_files_limit", self.recent_limit.value())
        s.set("log_level", self.log_level.currentText())
        s.set("fast_xlsx_reader", self.fast_reader.isChecked())
        s.set("memory_limit_mb", self.memory_limit.value())
        apply_runtime_settings(s)
        self.ctx.history.recent_limit = self.recent_limit.value()
        set_level(self.log_level.currentText())
        scale = int(self.text_size.currentData() or 100)
        if scale != int(s.get("text_scale") or 100):
            self.host.set_text_scale(scale)
        if theme != s.get("theme"):
            self.host.set_theme(theme)
        self.host.notify("Settings saved.", "success")


class LogsView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Processing Logs", "The audit trail of operations and the technical application log."))
        self.tabs = QTabWidget()
        audit = QWidget()
        from PySide6.QtWidgets import QVBoxLayout
        a = QVBoxLayout(audit)
        a.setContentsMargins(0, 10, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search audit trail…")
        self.search.setClearButtonEnabled(True)
        a.addWidget(self.search)
        self.audit_table = DataTable([("timestamp", "Time"), ("operation", "Operation"), ("status", "Status"),
                                      ("duration", "Duration"), ("records", "Records"), ("inputs", "Input files"),
                                      ("outputs", "Output files"), ("error", "Error details")])
        a.addWidget(self.audit_table)
        self.search.textChanged.connect(self.audit_table.set_search)

        app_log = QWidget()
        l = QVBoxLayout(app_log)
        l.setContentsMargins(0, 10, 0, 0)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        l.addWidget(self.log_text)
        row = QHBoxLayout()
        self.log_path = QLabel("")
        self.log_path.setObjectName("Muted")
        btn = QPushButton("Refresh")
        btn.clicked.connect(self.refresh)
        row.addWidget(self.log_path, 1)
        row.addWidget(btn)
        l.addLayout(row)

        self.tabs.addTab(audit, "Audit trail")
        self.tabs.addTab(app_log, "Application log")
        self.root.addWidget(self.tabs, 1)

    def refresh(self) -> None:
        import json
        rows = []
        for e in self.ctx.history.audit_entries(1000):
            rows.append({
                "timestamp": fmt_datetime(e["timestamp"]), "operation": operation_label(e["operation"]),
                "status": e["status"].capitalize(), "duration": fmt_duration(e["duration_ms"]),
                "records": f"{e['records']:,}", "inputs": len(json.loads(e["input_files"] or "[]")),
                "outputs": len(json.loads(e["output_files"] or "[]")), "error": e["error_details"] or ""})
        self.audit_table.set_rows(rows)
        self.log_text.setPlainText(read_log_tail(500))
        self.log_text.verticalScrollBar().setValue(self.log_text.verticalScrollBar().maximum())
        self.log_path.setText(str(log_file_path()))


class DatabaseView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Database Management",
                                       "The local database stores settings, templates and history – never your spreadsheet data."))
        info = Card()
        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(self.info_label.textInteractionFlags().TextSelectableByMouse)
        info.body.addWidget(self.info_label)
        row = QHBoxLayout()
        self.btn_backup = QPushButton("Create backup…")
        self.btn_backup.setObjectName("Primary")
        self.btn_restore = QPushButton("Restore from backup…")
        self.btn_check = QPushButton("Check integrity")
        self.btn_vacuum = QPushButton("Compact (vacuum)")
        for b in (self.btn_backup, self.btn_restore, self.btn_check, self.btn_vacuum):
            row.addWidget(b)
        row.addStretch(1)
        info.body.addLayout(row)
        self.root.addWidget(info)
        self.table = DataTable([("table", "Table"), ("rows", "Rows")])
        self.root.addWidget(self.table, 1)

        self.btn_backup.clicked.connect(self._backup)
        self.btn_restore.clicked.connect(self._restore)
        self.btn_check.clicked.connect(self._check)
        self.btn_vacuum.clicked.connect(self._vacuum)

    def refresh(self) -> None:
        db = self.ctx.db
        self.info_label.setText(
            f"<b>Location:</b> {db.path}<br><b>Size:</b> {fmt_size(db.file_size())}"
            f" &nbsp;•&nbsp; <b>Schema version:</b> {db.current_version()}"
            f"<br><b>Backups folder:</b> {backups_dir()}")
        self.table.set_rows([{"table": t, "rows": f"{n:,}"} for t, n in db.table_counts().items()])

    def _backup(self) -> None:
        default = str(backups_dir() / f"excelworks-{datetime.now():%Y%m%d-%H%M%S}.db")
        path, _ = QFileDialog.getSaveFileName(self, "Create backup", default, "ExcelWorks database (*.db)")
        if not path:
            return
        try:
            self.ctx.db.backup(path)
            self.host.notify(f"Backup created: {path}", "success")
        except DatabaseError as exc:
            self.host.notify(str(exc), "error")

    def _restore(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Restore backup", str(backups_dir()),
                                              "ExcelWorks database (*.db *.bak);;All files (*)")
        if not path:
            return
        if QMessageBox.warning(
                self, "Restore backup",
                "This replaces ALL current settings, templates and history with the backup.\n"
                "A safety copy of the current database is created first.\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.ctx.db.restore(path)
            self.host.notify("Database restored. Restart ExcelWorks to apply all restored settings.", "success")
            self.refresh()
        except DatabaseError as exc:
            self.host.notify(str(exc), "error")

    def _check(self) -> None:
        ok = self.ctx.db.integrity_check()
        self.host.notify("Database integrity check passed." if ok else "Integrity check FAILED – restore a backup.",
                         "success" if ok else "error")

    def _vacuum(self) -> None:
        try:
            self.ctx.db.vacuum()
            self.host.notify("Database compacted.", "success")
            self.refresh()
        except DatabaseError as exc:
            self.host.notify(str(exc), "error")


class AboutView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader(f"{APP_NAME}", "Enterprise Excel utility suite for Windows. Fully offline."))
        card = Card()
        text = QLabel(
            f"<b>Version:</b> {APP_VERSION}<br>"
            "<b>Project Creator:</b> Shahid Nazir<br>"
            "<b>AI-Assisted Development:</b> Claude<br>"
            "<b>GitHub:</b> <a href='https://github.com/shahidnazirmhd'>@shahidnazirmhd</a><br>"
            f"<b>Python:</b> {sys.version.split()[0]} &nbsp;•&nbsp; "
            f"<b>PySide6:</b> {PySide6.__version__} (Qt {qVersion()})<br>"
            f"<b>Platform:</b> {platform.platform()}<br><br>"

            f"<b>Application data:</b> {app_data_dir()}<br>"
            f"<b>Database:</b> {database_path()}<br>"
            f"<b>Logs:</b> {logs_dir()}<br><br>"

            "Files are processed locally. ExcelWorks never uploads your data.<br><br>"

            "<b>Shortcuts</b><br>"
            "Ctrl+K – search operations &nbsp; "
            "Ctrl+B – toggle sidebar &nbsp; "
            "Ctrl+T – toggle theme<br>"

            "Ctrl+H – processing history &nbsp; "
            "Ctrl+, – settings &nbsp; "
            "F1 – this page &nbsp; Ctrl+Q – quit<br>"

            "Tab / Shift+Tab – move between fields &nbsp; "
            "Enter – open the selected row of a list<br><br>"
        )
        text.setTextFormat(Qt.TextFormat.RichText)
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        text.setWordWrap(True)

        card.body.addWidget(text)
        self.root.addWidget(card)
        self.root.addStretch(1)
