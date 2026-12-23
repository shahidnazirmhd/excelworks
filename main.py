"""ExcelWorks entry point."""
from __future__ import annotations

import logging
import sys


def _set_app_icon(app) -> None:
    """Window, taskbar and dialog icon (the .exe file icon is embedded separately by PyInstaller)."""
    from PySide6.QtGui import QIcon

    from app.config import app_icon_path
    if sys.platform == "win32":
        try:      # own taskbar identity, so Windows shows our icon instead of grouping us under python.exe
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ExcelWorks.Desktop.1")
        except Exception:  # noqa: BLE001 - cosmetic only
            pass
    path = app_icon_path()
    if path is not None:
        app.setWindowIcon(QIcon(str(path)))


def main() -> int:
    if "--smoke-test" in sys.argv:                 # self test of a packaged build (see app/smoke.py)
        from app.smoke import run
        i = sys.argv.index("--smoke-test")
        arg = sys.argv[i + 1] if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("-") else None
        return run(arg)
    if "--version" in sys.argv:
        from app.config import APP_VERSION
        print(APP_VERSION)
        return 0
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.config import APP_NAME, APP_VERSION, ORGANIZATION
    from app.context import AppContext
    from database.db_manager import DatabaseError
    from services.logging_service import install_excepthook, setup_logging

    log_path = setup_logging()
    install_excepthook()
    log = logging.getLogger("main")
    log.info("Starting %s %s (log: %s)", APP_NAME, APP_VERSION, log_path)

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    # sharp text and correct sizes at 125% / 150% Windows scaling instead of rounding to 100% / 200%
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(ORGANIZATION)
    _set_app_icon(app)

    try:
        ctx = AppContext.create()
    except DatabaseError as exc:
        log.exception("Database initialisation failed")
        QMessageBox.critical(None, APP_NAME, f"ExcelWorks could not open its database.\n\n{exc}\n\nLog: {log_path}")
        return 1

    from services.logging_service import set_level
    from ui.main_window import MainWindow
    from ui.theme import apply_theme

    set_level(str(ctx.settings.get("log_level")))
    apply_theme(app, str(ctx.settings.get("theme")), int(ctx.settings.get("text_scale") or 100))
    from PySide6.QtCore import QTimer
    window = MainWindow(ctx)
    window.show()
    window.automation.start_scheduler()            # scheduled jobs run only while the app is open
    QTimer.singleShot(3000, window.automation.tick)  # catch up on anything due while it was closed
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
