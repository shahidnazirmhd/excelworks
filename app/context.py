"""AppContext: the single object that wires services together and is passed to the UI."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import database_path
from database.db_manager import DatabaseManager
from app.runtime_settings import apply_runtime_settings
from services.automation_service import AutomationService
from services.history_service import HistoryService
from services.settings_service import SettingsService
from services.template_service import TemplateService


@dataclass
class AppContext:
    db: DatabaseManager
    settings: SettingsService
    history: HistoryService
    templates: TemplateService
    automation: AutomationService | None = None
    workflow_to_edit: str | None = None      # hand-off: Saved Workflows -> Workflow Builder

    @classmethod
    def create(cls, db_path: Path | str | None = None) -> "AppContext":
        db = DatabaseManager(db_path or database_path())
        db.initialize()
        settings = SettingsService(db)
        apply_runtime_settings(settings)
        history = HistoryService(db, recent_limit=int(settings.get("recent_files_limit") or 30))
        return cls(db=db, settings=settings, history=history, templates=TemplateService(db),
                   automation=AutomationService(db))
