import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own application data directory."""
    monkeypatch.setenv("EXCELWORKS_HOME", str(tmp_path / "appdata"))
    return tmp_path


@pytest.fixture
def ctx(tmp_path):
    from app.context import AppContext
    return AppContext.create(tmp_path / "test.db")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def destroy_main_windows():
    """Main windows hold dozens of widgets each; left alive they make every later style sheet change slow."""
    yield
    try:
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is None:
        return
    for w in app.topLevelWidgets():
        if type(w).__name__ == "MainWindow":
            w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
