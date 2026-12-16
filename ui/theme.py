"""Zamonaviy qorong'i mavzu (Fusion + palitra + QSS)."""

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

BG = "#111317"
SURFACE = "#171a1f"
SURFACE_2 = "#1e2228"
BORDER = "#2a2f37"
TEXT = "#e6e8eb"
MUTED = "#8b949e"
ACCENT = "#3b82f6"
GREEN = "#16a34a"
RED = "#dc2626"

QSS = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 13px; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {ACCENT}; padding: 4px 6px; }}

#Panel {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; }}
#Sidebar {{ background: {SURFACE}; border-left: 1px solid {BORDER}; }}
#SidebarScroll, #SidebarViewport, #SidebarInner {{ background: {SURFACE}; border: none; }}

QLabel#Muted {{ color: {MUTED}; background: transparent; }}
QLabel#Error {{ color: #f87171; background: transparent; }}
QLabel#Title {{ font-size: 15px; font-weight: 600; background: transparent; }}

QPushButton {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 4px 10px;
}}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: #262b33; }}
QPushButton:disabled {{ color: #5b636d; border-color: #23272e; }}
QPushButton#Accent {{ background: {GREEN}; border: none; color: white; font-weight: 600; padding: 5px 16px; }}
QPushButton#Accent:hover {{ background: #22c55e; }}
QPushButton#Accent:disabled {{ background: #1a2e22; color: #5f7466; }}
QPushButton#Danger {{ background: {RED}; border: none; color: white; font-weight: 600; padding: 5px 16px; }}
QPushButton#Danger:hover {{ background: #ef4444; }}

QComboBox, QLineEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 3px 7px;
    selection-background-color: {ACCENT};
}}
QComboBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox:disabled, QLineEdit:disabled {{ color: #5b636d; background: {SURFACE}; border-color: #1f232a; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}

QToolButton#SideButton {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 12px;
    min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px;
}}
QToolButton#SideButton:hover {{ border-color: {ACCENT}; background: #232831; }}
QToolButton#SideButton:pressed {{ background: {ACCENT}; }}
QToolButton#SideButton:checked {{ background: #1e3a5f; border-color: {ACCENT}; }}
QToolButton#SideButton[role="record"]:checked {{ background: #7f1d1d; border-color: #ef4444; }}
QToolButton#SideButton:disabled {{ background: {SURFACE}; border-color: #1c2026; }}
QFrame#SideSep {{ background: {BORDER}; border: none; margin: 2px 6px; }}

QToolButton#SideButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#Chip {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 3px 9px; color: {MUTED};
}}
QToolButton#Chip:hover {{ border-color: {ACCENT}; color: {TEXT}; }}
QToolButton#Chip:checked {{ background: #1e3a5f; border-color: {ACCENT}; color: #ffffff; }}
QToolButton#Chip::menu-indicator {{ image: none; width: 0; }}
#WifiBox {{ background: transparent; }}
#WifiBox QLabel {{ background: transparent; }}

#TvRemote {{ background: {SURFACE}; border-top: 1px solid {BORDER}; }}
QToolButton#RemoteButton, QToolButton#RemoteOk {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 0;
    font-weight: 600; font-size: 12px;
}}
QToolButton#RemoteButton:hover, QToolButton#RemoteOk:hover {{ border-color: {ACCENT}; background: #232831; }}
QToolButton#RemoteButton:pressed, QToolButton#RemoteOk:pressed {{ background: {ACCENT}; }}
QToolButton#RemoteOk {{ background: #1e3a5f; border-color: {ACCENT}; color: #ffffff; }}

#TvList {{ background: transparent; }}
#TvRow {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; }}
#TvRow QLabel {{ background: transparent; }}
QLabel#TvIcon {{ font-size: 18px; }}
QLabel#TvBadge {{ background: transparent; }}
QLabel#Step {{ color: {MUTED}; background: transparent; padding: 3px 0; }}
QLabel#HelpCard {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; padding: 10px 14px;
                   color: {TEXT}; }}
QLabel#Problem {{ background: #3b1215; border: 1px solid #7f1d1d; border-radius: 8px; padding: 7px 10px;
                  color: #fca5a5; }}
QToolButton#Disclosure {{ background: transparent; border: none; color: #7dd3fc; padding: 2px 0; font-weight: 600; }}
QToolButton#Disclosure:hover {{ color: #bae6fd; }}
QToolButton#SidebarHandle {{
    background: {SURFACE}; border: none; border-left: 1px solid {BORDER}; color: {MUTED};
    font-size: 15px; font-weight: 600; padding: 0;
}}
QToolButton#SidebarHandle:hover {{ background: #232831; color: {TEXT}; border-left-color: {ACCENT}; }}

QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 22px 7px 26px; border-radius: 6px; background: transparent; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::item:disabled {{ color: #5b636d; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}

QCheckBox {{ background: transparent; spacing: 6px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {BORDER};
                        background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}

QPushButton:checked {{ background: #92400e; border-color: #f59e0b; }}
QSpinBox, QDoubleSpinBox {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px;
                            padding: 4px 8px; }}
QPlainTextEdit {{ selection-background-color: {ACCENT}; }}

QStatusBar {{ background: #0d0f12; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {MUTED}; background: transparent; padding: 0 6px; }}
QStatusBar::item {{ border: none; }}
QLabel#StatusDot {{ color: #5b636d; font-size: 11px; padding: 0 0 0 8px; }}
QLabel#StatusDot[state="on"] {{ color: #22c55e; }}
QLabel#StatusDot[state="busy"] {{ color: #f59e0b; }}
QLabel#StatusDot[state="error"] {{ color: #ef4444; }}
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: SURFACE_2, QPalette.ColorRole.AlternateBase: SURFACE,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: SURFACE_2,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.ToolTipBase: SURFACE_2,
        QPalette.ColorRole.ToolTipText: TEXT, QPalette.ColorRole.PlaceholderText: MUTED,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
