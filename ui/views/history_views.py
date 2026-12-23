"""Dashboard sub-views: Recent Files, Processing History, Favorites, Recent Projects."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QMessageBox, QPushButton

from ui.components.card import PageHeader
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.views.base import BaseView
from ui.views.formatting import fmt_datetime, fmt_duration, fmt_size, operation_label


def reveal_in_file_manager(path: str) -> None:
    """Open the folder containing `path` (selects the file on Windows)."""
    p = Path(path)
    try:
        if sys.platform.startswith("win"):
            if p.exists():
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                os.startfile(str(p.parent))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p.parent)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent)])
    except OSError:
        pass


class RecentFilesView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Recent Files", "Files you opened or dropped into ExcelWorks."))
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search recent files…")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 1)
        self.btn_fav = QPushButton("Add to favorites")
        self.btn_show = QPushButton("Show in folder")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton("Clear list")
        for b in (self.btn_fav, self.btn_show, self.btn_remove, self.btn_clear):
            bar.addWidget(b)
        self.root.addLayout(bar)
        self.drop = FileDropZone("Drop files here to add them")
        self.drop.setMaximumHeight(120)
        self.drop.files_selected.connect(self._add)
        self.root.addWidget(self.drop)
        self.table = DataTable([("name", "File"), ("type", "Type"), ("size", "Size"), ("last", "Last opened"),
                                ("count", "Opened"), ("path", "Location")])
        self.root.addWidget(self.table, 1)

        self.search.textChanged.connect(self.table.set_search)
        self.btn_fav.clicked.connect(self._favorite)
        self.btn_show.clicked.connect(self._show)
        self.btn_remove.clicked.connect(self._remove)
        self.btn_clear.clicked.connect(self._clear)

    def _add(self, paths: list[str]) -> None:
        self.host.register_files(paths)
        self.refresh()

    def refresh(self) -> None:
        self.table.set_rows([
            {"name": Path(f.path).name, "type": f.file_type.upper(), "size": fmt_size(f.size_bytes),
             "last": fmt_datetime(f.last_opened_at), "count": f.open_count, "path": f.path,
             "missing": not os.path.exists(f.path)}
            for f in self.ctx.history.recent_files(200)])

    def _selected_path(self) -> str | None:
        rec = self.table.selected_record()
        return rec["path"] if rec else None

    def _favorite(self) -> None:
        path = self._selected_path()
        if path:
            self.ctx.history.add_favorite("file", path, Path(path).name)
            self.host.notify("Added to favorites.", "success")

    def _show(self) -> None:
        path = self._selected_path()
        if path:
            reveal_in_file_manager(path)

    def _remove(self) -> None:
        path = self._selected_path()
        if path:
            self.ctx.history.remove_recent_file(path)
            self.refresh()

    def _clear(self) -> None:
        if QMessageBox.question(self, "Clear recent files", "Remove all entries from the recent files list?\n"
                                "Your files on disk are not touched.") == QMessageBox.StandardButton.Yes:
            self.ctx.history.clear_recent_files()
            self.refresh()


class HistoryView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Processing History", "Every operation that was run, newest first."))
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search history…")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 1)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_clear = QPushButton("Clear history")
        self.btn_clear.setObjectName("Danger")
        bar.addWidget(self.btn_refresh)
        bar.addWidget(self.btn_clear)
        self.root.addLayout(bar)
        self.table = DataTable([("operation", "Operation"), ("status", "Status"), ("started", "Started"),
                                ("duration", "Duration"), ("records", "Records"), ("inputs", "Inputs"),
                                ("outputs", "Outputs"), ("error", "Error")])
        self.root.addWidget(self.table, 1)
        self.search.textChanged.connect(self.table.set_search)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_clear.clicked.connect(self._clear)

    def refresh(self) -> None:
        self.table.set_rows([
            {"operation": operation_label(j.operation), "status": j.status.capitalize(),
             "started": fmt_datetime(j.started_at), "duration": fmt_duration(j.duration_ms),
             "records": f"{j.records_processed:,}", "inputs": len(j.input_files),
             "outputs": len(j.output_files), "error": j.error or ""}
            for j in self.ctx.history.recent_jobs(1000)])

    def _clear(self) -> None:
        if QMessageBox.question(self, "Clear history", "Delete the processing history?\n"
                                "The audit log is kept.") == QMessageBox.StandardButton.Yes:
            self.ctx.history.clear_history()
            self.refresh()


class FavoritesView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader("Favorites", "Pinned files and operations."))
        bar = QHBoxLayout()
        self.btn_open = QPushButton("Open")
        self.btn_remove = QPushButton("Remove")
        bar.addStretch(1)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_remove)
        self.root.addLayout(bar)
        self.table = DataTable([("label", "Name"), ("kind", "Kind"), ("ref", "Reference"), ("added", "Added")])
        self.root.addWidget(self.table, 1)
        self.btn_open.clicked.connect(self._open)
        self.btn_remove.clicked.connect(self._remove)
        self.table.doubleClicked.connect(lambda _: self._open())

    def refresh(self) -> None:
        self.table.set_rows([
            {"label": f.label, "kind": f.kind.capitalize(), "ref": f.ref, "added": fmt_datetime(f.created_at),
             "_kind": f.kind}
            for f in self.ctx.history.favorites()])

    def _open(self) -> None:
        rec = self.table.selected_record()
        if not rec:
            return
        if rec["_kind"] == "operation":
            self.host.navigate(rec["ref"])
        elif rec["_kind"] == "file":
            if os.path.exists(rec["ref"]):
                self.host.register_files([rec["ref"]])
                self.host.notify("File selected. Choose an operation from the sidebar to process it.", "info")
            else:
                self.host.notify("That file no longer exists.", "warning")

    def _remove(self) -> None:
        rec = self.table.selected_record()
        if rec:
            self.ctx.history.remove_favorite(rec["_kind"], rec["ref"])
            self.refresh()


class RecentProjectsView(BaseView):
    """A 'project' in ExcelWorks is a saved template/workflow; this lists the latest ones."""

    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        self.root.addWidget(PageHeader(
            "Recent Projects", "Saved mappings, validations, reconciliations, workflows and other templates you used recently."))
        self.table = DataTable([("name", "Name"), ("kind", "Type"), ("description", "Description"),
                                ("updated", "Updated"), ("used", "Last used")])
        self.root.addWidget(self.table, 1)

    def refresh(self) -> None:
        self.table.set_rows([
            {"name": t.name, "kind": t.kind.capitalize(), "description": t.description,
             "updated": fmt_datetime(t.updated_at), "used": fmt_datetime(t.last_used_at) or "never"}
            for t in self.ctx.templates.recently_used(200)])
