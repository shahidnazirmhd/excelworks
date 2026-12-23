"""Light/dark themes (Fluent-inspired). One palette dict per mode -> generated QSS."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

PALETTES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#F3F3F3", "surface": "#FFFFFF", "surface_alt": "#F9F9F9",
        "sidebar": "#FFFFFF", "border": "#E1E1E1", "text": "#1B1B1B", "text_muted": "#6B6B6B",
        "accent": "#0F6CBD", "accent_hover": "#115EA3", "accent_text": "#FFFFFF",
        "accent_soft": "#E5F1FB", "hover": "#F0F0F0", "selected": "#E5F1FB",
        "success": "#107C10", "warning": "#9D5D00", "danger": "#C42B1C", "header": "#FFFFFF",
        "toast_bg": "#323232", "toast_text": "#FFFFFF",
    },
    "dark": {
        "bg": "#1C1C1C", "surface": "#2B2B2B", "surface_alt": "#242424",
        "sidebar": "#232323", "border": "#3C3C3C", "text": "#F2F2F2", "text_muted": "#A6A6A6",
        "accent": "#4CA3F0", "accent_hover": "#6BB5F4", "accent_text": "#0B0B0B",
        "accent_soft": "#1F3347", "hover": "#363636", "selected": "#1F3347",
        "success": "#6CCB5F", "warning": "#FCE100", "danger": "#FF99A4", "header": "#242424",
        "toast_bg": "#F2F2F2", "toast_text": "#1B1B1B",
    },
}

_current = "light"
_scale = 100
TEXT_SIZES = {90: "Small", 100: "Normal", 115: "Large", 130: "Extra large"}


def current_theme() -> str:
    return _current


def current_scale() -> int:
    return _scale


def build_qss(p: dict[str, str], scale: int = 100) -> str:
    """The style sheet; every font size and the input height grow with the text size setting (accessibility)."""
    qss = _build_qss(p)
    if scale == 100:
        return qss
    qss = re.sub(r"font-size:\s*(\d+)px", lambda m: f"font-size: {round(int(m.group(1)) * scale / 100)}px", qss)
    return qss.replace("min-height: 22px", f"min-height: {round(22 * scale / 100)}px")


def palette(name: str | None = None) -> dict[str, str]:
    return PALETTES[name or _current]


def _build_qss(p: dict[str, str]) -> str:
    return f"""
* {{ font-family: "Segoe UI Variable", "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }}
QMainWindow, QWidget#Workspace, QStackedWidget {{ background: {p['bg']}; color: {p['text']}; }}
QWidget {{ color: {p['text']}; }}
QToolTip {{ background: {p['surface']}; color: {p['text']}; border: 1px solid {p['border']}; padding: 4px 6px; }}

/* header / status */
QFrame#Header {{ background: {p['header']}; border-bottom: 1px solid {p['border']}; }}
QLabel#HeaderTitle {{ font-size: 17px; font-weight: 600; }}
QLabel#HeaderCrumb {{ color: {p['text_muted']}; }}
QStatusBar {{ background: {p['header']}; border-top: 1px solid {p['border']}; color: {p['text_muted']}; }}
QStatusBar QLabel {{ color: {p['text_muted']}; }}

/* sidebar */
QFrame#Sidebar {{ background: {p['sidebar']}; border-right: 1px solid {p['border']}; }}
QLabel#Brand {{ font-size: 16px; font-weight: 700; color: {p['accent']}; }}
QTreeWidget#NavTree {{ background: transparent; border: none; outline: 0; show-decoration-selected: 0; }}
QTreeWidget#NavTree::item {{ padding: 6px 6px; border-radius: 6px; margin: 1px 6px; }}
QTreeWidget#NavTree::item:hover {{ background: {p['hover']}; }}
QTreeWidget#NavTree::item:selected {{ background: {p['selected']}; color: {p['accent']}; }}
QTreeWidget#NavTree::branch, QTreeWidget#NavTree::branch:selected, QTreeWidget#NavTree::branch:hover {{ background: transparent; }}

/* cards */
QFrame#Card {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 8px; }}
QLabel#CardTitle {{ color: {p['text_muted']}; font-size: 12px; }}
QLabel#CardValue {{ font-size: 26px; font-weight: 600; }}
QLabel#SectionTitle {{ font-size: 15px; font-weight: 600; }}
QLabel#Muted, QLabel#CardSub {{ color: {p['text_muted']}; }}
QLabel#PageTitle {{ font-size: 22px; font-weight: 600; }}
QLabel#Badge {{ background: {p['accent_soft']}; color: {p['accent']}; border-radius: 9px; padding: 2px 10px; font-weight: 600; }}

/* inputs */
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
    background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 6px; padding: 5px 8px;
    min-height: 22px;
    selection-background-color: {p['accent']}; selection-color: {p['accent_text']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 1px solid {p['accent']}; }}
QComboBox QAbstractItemView {{ background: {p['surface']}; border: 1px solid {p['border']}; selection-background-color: {p['selected']}; selection-color: {p['text']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox:focus {{ color: {p['accent']}; }}
QPushButton:focus {{ border: 1px solid {p['accent']}; }}
QToolButton:focus {{ border: 1px solid {p['accent']}; }}
QTableView:focus, QListWidget:focus, QTreeWidget:focus {{ border: 1px solid {p['accent']}; }}

/* buttons */
QPushButton {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ background: {p['hover']}; }}
QPushButton:disabled {{ color: {p['text_muted']}; }}
QPushButton#Primary {{ background: {p['accent']}; color: {p['accent_text']}; border: 1px solid {p['accent']}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {p['accent_hover']}; }}
QPushButton#Danger {{ color: {p['danger']}; }}
QPushButton#HelpButton {{ border-radius: 15px; padding: 0; font-weight: bold; font-size: 15px; color: {p['accent']}; border: 1px solid {p['accent']}; }}
QPushButton#HelpButton:hover {{ background: {p['hover']}; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 6px; }}
QToolButton:hover {{ background: {p['hover']}; }}

/* tables */
QTableView {{ background: {p['surface']}; alternate-background-color: {p['surface_alt']}; border: 1px solid {p['border']};
    border-radius: 6px; gridline-color: {p['border']}; selection-background-color: {p['selected']}; selection-color: {p['text']}; }}
QHeaderView::section {{ background: {p['surface_alt']}; color: {p['text_muted']}; border: none; border-bottom: 1px solid {p['border']};
    border-right: 1px solid {p['border']}; padding: 6px 8px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p['surface_alt']}; border: none; }}

QHeaderView {{ background: {p['surface_alt']}; border: none; }}
QListWidget, QListView, QTreeView, QTreeWidget {{ background: {p['surface']}; color: {p['text']}; border: 1px solid {p['border']};
    border-radius: 6px; outline: 0; alternate-background-color: {p['surface_alt']}; }}
QListWidget::item, QListView::item {{ padding: 4px 6px; }}
QListWidget::item:hover, QListView::item:hover {{ background: {p['hover']}; }}
QListWidget::item:selected, QListView::item:selected {{ background: {p['selected']}; color: {p['text']}; }}
QAbstractScrollArea {{ background: {p['surface']}; color: {p['text']}; }}
QTabWidget::pane {{ border: 1px solid {p['border']}; border-radius: 6px; background: {p['surface']}; top: -1px; }}
QTabBar::tab {{ background: {p['surface_alt']}; color: {p['text_muted']}; border: 1px solid {p['border']}; padding: 6px 14px;
    border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {p['surface']}; color: {p['text']}; border-bottom-color: {p['surface']}; }}

/* progress / scroll */
QProgressBar {{ background: {p['border']}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p['accent']}; border-radius: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['border']}; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {p['text_muted']}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['border']}; border-radius: 4px; min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollArea > QWidget > QScrollBar {{ background: transparent; }}

/* drop zone, stepper, toast */
QFrame#DropZone {{ background: {p['surface']}; border: 2px dashed {p['border']}; border-radius: 10px; }}
QFrame#DropZone[dragging="true"] {{ border-color: {p['accent']}; background: {p['accent_soft']}; }}
QLabel#StepDot {{ background: {p['border']}; color: {p['text']}; border-radius: 11px; font-weight: 600; }}
QLabel#StepDot[active="true"] {{ background: {p['accent']}; color: {p['accent_text']}; }}
QLabel#StepDot[done="true"] {{ background: {p['success']}; color: {p['accent_text']}; }}
QFrame#Toast {{ background: {p['toast_bg']}; border-radius: 8px; }}
QFrame#Toast QLabel {{ color: {p['toast_text']}; }}
QMenu {{ background: {p['surface']}; border: 1px solid {p['border']}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p['selected']}; color: {p['text']}; }}
"""


def apply_theme(app: QApplication, name: str, scale: int | None = None) -> None:
    global _current, _scale
    _current = name if name in PALETTES else "light"
    if scale is not None:
        _scale = scale if scale in TEXT_SIZES else 100
    font = QFont("Segoe UI", 10)
    font.setPointSizeF(10 * _scale / 100)
    app.setFont(font)
    app.setStyle("Fusion")
    app.setPalette(_qpalette(PALETTES[_current]))     # do not inherit the operating system's (dark) colours
    app.setStyleSheet(build_qss(PALETTES[_current], _scale))


def _qpalette(p: dict[str, str]) -> QPalette:
    """Explicit palette so widgets without a QSS rule never pick up the Windows dark/light setting."""
    pal = QPalette()
    mapping = {
        QPalette.ColorRole.Window: p["bg"], QPalette.ColorRole.WindowText: p["text"],
        QPalette.ColorRole.Base: p["surface"], QPalette.ColorRole.AlternateBase: p["surface_alt"],
        QPalette.ColorRole.Text: p["text"], QPalette.ColorRole.Button: p["surface"],
        QPalette.ColorRole.ButtonText: p["text"], QPalette.ColorRole.ToolTipBase: p["surface"],
        QPalette.ColorRole.ToolTipText: p["text"], QPalette.ColorRole.Highlight: p["accent"],
        QPalette.ColorRole.HighlightedText: p["accent_text"], QPalette.ColorRole.PlaceholderText: p["text_muted"],
        QPalette.ColorRole.Link: p["accent"], QPalette.ColorRole.BrightText: p["danger"],
    }
    for role, colour in mapping.items():
        pal.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(p["text_muted"]))
    return pal
