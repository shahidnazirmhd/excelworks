"""Dashboard overview: stats, quick start, recent files and latest activity."""
from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ui.components.card import Card, PageHeader, StatCard
from ui.components.data_table import DataTable
from ui.components.file_drop import FileDropZone
from ui.views.base import BaseView
from ui.views.formatting import fmt_datetime, fmt_duration, fmt_size, operation_label

QUICK_ACTIONS = [
    ("split_excel", "Split a file"),
    ("merge_excel", "Merge files"),
    ("compare_excel", "Compare two files"),
    ("column_mapping", "Map columns"),
]


class OverviewView(BaseView):
    def __init__(self, ctx, host):
        super().__init__(ctx, host)
        # The whole dashboard scrolls on small windows.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(14)
        scroll.setWidget(content)
        self.root.addWidget(scroll)

        lay.addWidget(PageHeader("Overview", "Everything ExcelWorks has processed on this computer. All data stays local."))

        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_jobs = StatCard("Operations run")
        self.card_success = StatCard("Success rate")
        self.card_files = StatCard("Files processed")
        self.card_records = StatCard("Records processed")
        for i, c in enumerate((self.card_jobs, self.card_success, self.card_files, self.card_records)):
            grid.addWidget(c, 0, i)
            grid.setColumnStretch(i, 1)
        lay.addLayout(grid)

        # Quick start
        quick = Card()
        t = QLabel("Quick start")
        t.setObjectName("SectionTitle")
        quick.body.addWidget(t)
        self.drop = FileDropZone("Drop files here to add them to Recent Files")
        self.drop.files_selected.connect(self._on_files)
        self.drop.files_rejected.connect(lambda bad: self.host.notify(
            f"{len(bad)} item(s) skipped: unsupported file type.", "warning"))
        quick.body.addWidget(self.drop)
        row = QHBoxLayout()
        for item_id, label in QUICK_ACTIONS:
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, i=item_id: self.host.navigate(i))
            row.addWidget(b)
        row.addStretch(1)
        quick.body.addLayout(row)
        lay.addWidget(quick)

        # Recent files + activity side by side
        split = QHBoxLayout()
        split.setSpacing(12)
        self.recent_table = DataTable([("name", "File"), ("size", "Size"), ("last", "Last opened")])
        self.recent_table.setMinimumHeight(220)
        self.activity_table = DataTable(
            [("operation", "Operation"), ("status", "Status"), ("started", "Started"), ("duration", "Duration")])
        self.activity_table.setMinimumHeight(220)
        for title, table, link in (("Recent files", self.recent_table, "recent_files"),
                                   ("Latest activity", self.activity_table, "history")):
            card = Card()
            head = QHBoxLayout()
            lbl = QLabel(title)
            lbl.setObjectName("SectionTitle")
            head.addWidget(lbl)
            head.addStretch(1)
            more = QPushButton("View all")
            more.clicked.connect(lambda _=False, i=link: self.host.navigate(i))
            head.addWidget(more)
            card.body.addLayout(head)
            card.body.addWidget(table)
            split.addWidget(card, 1)
        lay.addLayout(split)

    def _on_files(self, paths: list[str]) -> None:
        self.host.register_files(paths)
        self.refresh()

    def refresh(self) -> None:
        s = self.ctx.history.stats()
        self.card_jobs.set_value(f"{s['total_jobs']:,}", f"{s['failed_jobs']} failed")
        self.card_success.set_value(f"{s['success_rate']}%" if s["total_jobs"] else "—",
                                    f"avg {fmt_duration(s['avg_duration_ms'])}" if s["total_jobs"] else "no runs yet")
        self.card_files.set_value(f"{s['files_processed']:,}")
        self.card_records.set_value(f"{s['records']:,}")

        self.recent_table.set_rows([
            {"name": f.path.replace("\\", "/").rsplit("/", 1)[-1], "size": fmt_size(f.size_bytes),
             "last": fmt_datetime(f.last_opened_at)}
            for f in self.ctx.history.recent_files(8)])
        self.activity_table.set_rows([
            {"operation": operation_label(j.operation), "status": j.status.capitalize(),
             "started": fmt_datetime(j.started_at), "duration": fmt_duration(j.duration_ms)}
            for j in self.ctx.history.recent_jobs(8)])
