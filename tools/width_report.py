"""Find which widget makes a screen too wide.  Usage: python tools\\width_report.py master_data 130

Prints the chain of widgets from the screen down to the widest one (by minimum size hint), so the culprit
for 'needs 734px, has 708px' is visible.  Uses a throw-away data folder.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen") if "--show" not in sys.argv else None
os.environ["EXCELWORKS_HOME"] = tempfile.mkdtemp(prefix="ew_width_")


def describe(w) -> str:
    text = ""
    for attr in ("text", "title", "placeholderText"):
        fn = getattr(w, attr, None)
        if callable(fn):
            try:
                text = str(fn())[:50]
            except Exception:  # noqa: BLE001
                text = ""
            if text:
                break
    return f"{type(w).__name__} min={w.minimumSizeHint().width()} fixedMin={w.minimumWidth()} {text!r}"


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    view_id = args[0] if args else "master_data"
    scale = int(args[1]) if len(args) > 1 else 130
    from PySide6.QtWidgets import QApplication, QWidget
    from app.context import AppContext
    from ui import theme
    from ui.main_window import MainWindow
    app = QApplication([])
    win = MainWindow(AppContext.create())
    theme.apply_theme(app, "light", scale)
    win.resize(980, 620)
    win.show()
    win.navigate(view_id)
    app.processEvents()
    view = win._views[view_id]
    print(f"font: {app.font().family()} {app.font().pointSizeF()}pt   window stack: {win.stack.width()}px")
    print(f"{view_id}: needs {view.minimumSizeHint().width()}px")
    node = view
    depth = 0
    while True:
        print("  " * depth + describe(node))
        kids = [c for c in node.findChildren(QWidget) if c.parent() is node]
        kids = [c for c in kids if c.isVisibleTo(view)]
        if not kids:
            break
        node = max(kids, key=lambda c: c.minimumSizeHint().width())
        depth += 1
        if depth > 14:
            break
    print("\nWidgets needing more than 600px:")
    for c in view.findChildren(QWidget):
        if c.isVisibleTo(view) and c.minimumSizeHint().width() > 600:
            print("  " + describe(c))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
