"""'Save these settings' for operation screens that are not built on TableOpView (Filter, Duplicates, Replace).

The saved settings can then be used as a step of a workflow (Workflow Builder). Anything that belongs to one particular
file (worksheet, output folder, file name) is left out.
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QPushButton

FILE_SPECIFIC = ("sheet", "sheets", "output_dir", "output_name")


class SettingsSaverMixin:
    SETTINGS_OPERATION = ""

    def add_save_settings_button(self, layout) -> None:
        self.save_settings_btn = QPushButton("Save these settings for workflows…")
        self.save_settings_btn.setToolTip("Keep the settings above under a name, so the Workflow Builder can use them "
                                          "as a step.")
        self.save_settings_btn.clicked.connect(self._save_settings_clicked)
        row = QHBoxLayout()
        row.addWidget(self.save_settings_btn)
        row.addStretch(1)
        layout.addLayout(row)

    def settings_dict(self) -> dict:
        d = self.collect_options().to_dict()
        for key in FILE_SPECIFIC:
            d.pop(key, None)
        return d

    def save_settings(self, name: str) -> None:
        self.ctx.templates.save(self.SETTINGS_OPERATION, name, self.settings_dict(),
                                description="Saved from the screen for workflows")

    def _save_settings_clicked(self) -> None:
        try:
            self.settings_dict()
        except ValueError as exc:
            self.report_error(str(exc))
            return
        name, ok = QInputDialog.getText(self, "Save settings", "Name for these settings:")
        if not ok or not name.strip():
            return
        try:
            self.save_settings(name.strip())
        except ValueError as exc:
            self.report_error(str(exc))
            return
        self.host.notify(f"Settings saved as '{name.strip()}'. Use them in the Workflow Builder.", "success")
