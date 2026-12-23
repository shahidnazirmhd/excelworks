"""Main application window: header, sidebar, workspace, status bar, notifications."""
from __future__ import annotations

import logging

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QResizeEvent
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from app.config import APP_NAME
from app.constants import find_item
from app.context import AppContext
from ui.components.toast import ToastManager
from ui.icons import icon
from ui.sidebar import Sidebar
from ui.accessibility import apply_empty_states, label_inputs, make_combos_shrinkable
from ui.theme import apply_theme, current_scale, current_theme, palette
from ui.views.base import BaseView
from ui.views.formatting import operation_label
from ui.views.registry import create_view
from workers.automation_runner import AutomationRunner
from workers.processing_worker import JobManager

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.jobs = JobManager(ctx.history, parent=self)
        self.automation = AutomationRunner(ctx, self.jobs, parent=self)
        self._views: dict[str, BaseView] = {}
        self._current_id = ""
        self._active_job_id: int | None = None

        self.setWindowTitle(APP_NAME)
        self.resize(1360, 840)
        self.setMinimumSize(980, 620)
        self.setAcceptDrops(False)

        self._build_ui()
        self._build_shortcuts()
        self._connect_jobs()
        self.toasts = ToastManager(self.centralWidget())
        self._restore_geometry()
        self.navigate("overview")

    # ------------------------------------------------------------------ construction
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("Workspace")
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = Sidebar()
        self.sidebar.navigate.connect(self.navigate)
        outer.addWidget(self.sidebar)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self._build_header())
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        outer.addLayout(right, 1)
        self.setCentralWidget(central)

        # status bar
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.status_message = QLabel("Ready")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(220)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.progress_text = QLabel("")
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self._cancel_active)
        self.jobs_label = QLabel("")
        sb.addWidget(self.status_message, 1)
        sb.addPermanentWidget(self.progress_text)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.cancel_btn)
        sb.addPermanentWidget(self.jobs_label)
        sb.addPermanentWidget(QLabel("•"))

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(54)
        lay = QHBoxLayout(header)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(10)

        self.menu_btn = QToolButton()
        self.menu_btn.setToolTip("Toggle sidebar (Ctrl+B)")
        self.menu_btn.clicked.connect(self.toggle_sidebar)
        lay.addWidget(self.menu_btn)

        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(0, 6, 0, 6)
        self.crumb = QLabel("")
        self.crumb.setObjectName("HeaderCrumb")
        self.title = QLabel("")
        self.title.setObjectName("HeaderTitle")
        col.addWidget(self.crumb)
        col.addWidget(self.title)
        lay.addLayout(col)
        lay.addStretch(1)

        self.fav_btn = QToolButton()
        self.fav_btn.setToolTip("Pin this operation to Favorites")
        self.fav_btn.clicked.connect(self._toggle_favorite)
        self.theme_btn = QToolButton()
        self.theme_btn.setToolTip("Switch light/dark theme (Ctrl+T)")
        self.theme_btn.clicked.connect(self.toggle_theme)
        self.bell_btn = QToolButton()
        self.bell_btn.setToolTip("Processing history (Ctrl+H)")
        self.bell_btn.clicked.connect(lambda: self.navigate("history"))
        for b in (self.fav_btn, self.theme_btn, self.bell_btn):
            lay.addWidget(b)
        self._refresh_header_icons()
        return header

    def _build_shortcuts(self) -> None:
        def add(seq: str, slot) -> None:
            act = QAction(self)
            act.setShortcut(QKeySequence(seq))
            act.triggered.connect(slot)
            self.addAction(act)

        add("Ctrl+K", self.sidebar.focus_search)
        add("Ctrl+B", self.toggle_sidebar)
        add("Ctrl+T", self.toggle_theme)
        add("Ctrl+H", lambda: self.navigate("history"))
        add("Ctrl+,", lambda: self.navigate("settings"))
        add("F1", lambda: self.open_help())
        add("Ctrl+Q", self.close)

    def _connect_jobs(self) -> None:
        j = self.jobs
        j.job_started.connect(self._on_job_started)
        j.job_progress.connect(self._on_job_progress)
        j.job_finished.connect(self._on_job_finished)
        j.job_failed.connect(self._on_job_failed)
        j.job_cancelled.connect(self._on_job_cancelled)
        j.active_changed.connect(self._on_active_changed)

    # ------------------------------------------------------------------ ViewHost API
    def navigate(self, item_id: str) -> None:
        found = find_item(item_id)
        if not found:
            log.warning("navigate: unknown id %s", item_id)
            return
        category, item = found
        view = self._views.get(item_id)
        if view is None:
            view = create_view(item_id, self.ctx, self)
            label_inputs(view)
            make_combos_shrinkable(view)
            apply_empty_states(item_id, view)
            self._views[item_id] = view
            self.stack.addWidget(view)
        self.stack.setCurrentWidget(view)
        self._current_id = item_id
        self.crumb.setText(category.label)
        self.title.setText(item.label)
        self.sidebar.select(item_id)
        self.status_message.setText(item.description)
        self._refresh_header_icons()
        QTimer.singleShot(0, lambda v=view: self._focus_content(v))

    def _focus_content(self, view: QWidget) -> None:
        """After switching screens, keyboard focus moves into the screen so Tab starts at its first control."""
        if self.stack.currentWidget() is view and not self.sidebar.search.hasFocus():
            view.setFocus(Qt.FocusReason.TabFocusReason)
            view.focusNextChild()

    def open_help(self, topic_id: str | None = None) -> None:
        """Open the Help & Guide on a topic (default: the screen currently shown)."""
        topic = topic_id or getattr(self, "_current_id", None) or "getting_started"
        if topic == "help":
            topic = "getting_started"
        self.navigate("help")
        view = self._views.get("help")
        if view is not None:
            view.show_topic(topic)

    def notify(self, message: str, kind: str = "info") -> None:
        self.toasts.show(message, kind)
        self.status_message.setText(message)

    def register_files(self, paths: list[str]) -> None:
        for p in paths:
            self.ctx.history.add_recent_file(p)
        self.notify(f"{len(paths)} file(s) added to Recent Files.", "success")

    def set_text_scale(self, percent: int) -> None:
        apply_theme(QApplication.instance(), current_theme(), percent)
        self.ctx.settings.set("text_scale", current_scale())

    def set_theme(self, name: str) -> None:
        apply_theme(QApplication.instance(), name)
        self.ctx.settings.set("theme", name)
        self.sidebar.refresh_icons()
        self._refresh_header_icons()

    # ------------------------------------------------------------------ actions
    def toggle_theme(self) -> None:
        self.set_theme("dark" if current_theme() == "light" else "light")

    def toggle_sidebar(self) -> None:
        visible = not self.sidebar.isVisible()
        self.sidebar.setVisible(visible)
        self.ctx.settings.set("sidebar_collapsed", not visible)

    def _toggle_favorite(self) -> None:
        if not self._current_id:
            return
        label = operation_label(self._current_id)
        h = self.ctx.history
        if h.is_favorite("operation", self._current_id):
            h.remove_favorite("operation", self._current_id)
            self.notify(f"Removed “{label}” from Favorites.")
        else:
            h.add_favorite("operation", self._current_id, label)
            self.notify(f"Pinned “{label}” to Favorites.", "success")
        self._refresh_header_icons()

    def _refresh_header_icons(self) -> None:
        c = palette()["text"]
        self.menu_btn.setIcon(icon("menu", c))
        self.theme_btn.setIcon(icon("sun" if current_theme() == "dark" else "moon", c))
        self.bell_btn.setIcon(icon("bell", c))
        pinned = bool(self._current_id) and self.ctx.history.is_favorite("operation", self._current_id)
        self.fav_btn.setIcon(icon("star", palette()["accent"] if pinned else c))

    # ------------------------------------------------------------------ jobs / status bar
    def _on_job_started(self, job_id: int, operation: str) -> None:
        self._active_job_id = job_id
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_btn.show()
        self.progress_text.setText(operation_label(operation))

    def _on_job_progress(self, job_id: int, pct: int, message: str) -> None:
        if job_id == self._active_job_id:
            self.progress.setValue(pct)
            self.progress_text.setText(message)

    def _end_job_ui(self) -> None:
        if self.jobs.active_count == 0:
            self.progress.hide()
            self.cancel_btn.hide()
            self.progress_text.setText("")
            self._active_job_id = None

    def _on_job_finished(self, job_id: int, operation: str, result) -> None:
        self._end_job_ui()
        self.notify(f"{operation_label(operation)} finished successfully.", "success")

    def _on_job_failed(self, job_id: int, operation: str, message: str) -> None:
        self._end_job_ui()
        self.notify(f"{operation_label(operation)} failed: {message}", "error")

    def _on_job_cancelled(self, job_id: int, operation: str) -> None:
        self._end_job_ui()
        self.notify(f"{operation_label(operation)} was cancelled.", "warning")

    def _on_active_changed(self, count: int) -> None:
        self.jobs_label.setText(f"{count} running" if count else "")

    def _cancel_active(self) -> None:
        if self._active_job_id is not None:
            self.jobs.cancel(self._active_job_id)
            self.progress_text.setText("Cancelling…")

    # ------------------------------------------------------------------ window lifecycle
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toasts"):
            self.toasts.reposition()

    def _restore_geometry(self) -> None:
        raw = self.ctx.settings.get("window_geometry")
        if raw:
            self.restoreGeometry(QByteArray.fromBase64(str(raw).encode("ascii")))
        if self.ctx.settings.get("sidebar_collapsed"):
            self.sidebar.setVisible(False)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        was_running = self.automation.scheduler_running
        self.automation.stop_scheduler()
        queued = len(self.automation.queue)
        if self.jobs.active_count or queued:
            answer = QMessageBox.question(
                self, "Operation in progress",
                "An operation or a queued job is still running. Cancel it and exit?")
            if answer != QMessageBox.StandardButton.Yes:
                if was_running:
                    self.automation.start_scheduler()
                event.ignore()
                return
            self.automation.clear_queue()
            self.jobs.cancel_all()
            self.jobs.wait_for_done(5000)
        try:
            self.ctx.settings.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))
        except Exception:  # noqa: BLE001
            log.warning("Could not save window geometry", exc_info=True)
        event.accept()
