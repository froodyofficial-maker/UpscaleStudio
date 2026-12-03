"""Dark theme."""

ACCENT = "#7C5CFF"
ACCENT_HOVER = "#8F74FF"
BG = "#121318"
PANEL = "#1B1D24"
PANEL_2 = "#23262F"
BORDER = "#2E323D"
TEXT = "#E8E9EE"
MUTED = "#9096A6"
DANGER = "#FF5C6C"
SUCCESS = "#3DD68C"

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QDialog, #Page {{ background: {BG}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}

#Sidebar {{ background: #0D0E12; border-right: 1px solid {BORDER}; }}
#Brand {{ font-size: 13pt; font-weight: 700; padding: 18px 16px 4px 16px; }}
#BrandSub {{ color: {MUTED}; font-size: 8.5pt; padding: 0 16px 14px 16px; }}
QPushButton#Nav {{
    text-align: left; padding: 10px 16px; margin: 2px 10px; border-radius: 8px;
    background: transparent; border: none; font-size: 10.5pt; color: {MUTED};
}}
QPushButton#Nav:hover {{ background: {PANEL}; color: {TEXT}; }}
QPushButton#Nav:checked {{ background: {PANEL_2}; color: {TEXT}; font-weight: 600; }}
#SideFoot {{ color: {MUTED}; font-size: 8pt; padding: 12px 16px; }}

#H1 {{ font-size: 17pt; font-weight: 700; }}
#H2 {{ font-size: 10.5pt; font-weight: 600; margin-top: 4px; }}
#Muted {{ color: {MUTED}; }}
#Small {{ color: {MUTED}; font-size: 8.5pt; }}
#Warn {{ color: #FFC857; }}
#Error {{ color: {DANGER}; }}

#Card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; }}
#DropZone {{ background: {PANEL}; border: 2px dashed {BORDER}; border-radius: 12px; }}
#DropZone[hover="true"] {{ border-color: {ACCENT}; background: #1F1C2E; }}
#Thumb {{ background: #000; border-radius: 8px; }}

QPushButton {{
    background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px;
}}
QPushButton:hover {{ border-color: #454B5A; background: #2A2E38; }}
QPushButton:pressed {{ background: #1F222A; }}
QPushButton:disabled {{ color: #5B6070; background: #1A1C22; border-color: #24272F; }}
QPushButton#Primary {{
    background: {ACCENT}; border: none; color: white; font-weight: 600; padding: 11px 18px; font-size: 11pt;
}}
QPushButton#Primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#Primary:disabled {{ background: #3B3557; color: #8D88A8; }}
QPushButton#Danger {{ color: {DANGER}; }}
QPushButton#Danger:hover {{ border-color: {DANGER}; }}
QPushButton#Seg {{ padding: 10px 0; font-weight: 600; font-size: 10.5pt; border-radius: 8px; }}
QPushButton#Seg:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QPushButton#Icon {{ padding: 5px 8px; border-radius: 6px; }}

QRadioButton#StyleOption {{ font-weight: 600; font-size: 10.5pt; spacing: 8px; }}
#StyleCard {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 10px; }}
#StyleCard[checked="true"] {{ border: 1px solid {ACCENT}; background: #221F33; }}

QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 6px 8px;
    selection-background-color: {ACCENT};
}}
QComboBox:hover, QLineEdit:hover {{ border-color: #454B5A; }}
QComboBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}

QProgressBar {{
    background: {PANEL_2}; border: none; border-radius: 6px; height: 12px; text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {ACCENT}, stop:1 #4FC3F7); border-radius: 6px; }}

QSlider::groove:horizontal {{ height: 5px; background: {PANEL_2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 13px; height: 13px; margin: -5px 0; border-radius: 6px; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3A3F4B; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #3A3F4B; border-radius: 4px; min-width: 30px; }}

QListView#Grid {{ background: transparent; border: none; outline: none; }}
QSplitter::handle {{ background: {BG}; width: 6px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; top: -1px; }}
QTabBar::tab {{ background: {PANEL}; padding: 8px 16px; border: 1px solid {BORDER}; border-bottom: none;
               border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 2px; color: {MUTED}; }}
QTabBar::tab:selected {{ background: {PANEL_2}; color: {TEXT}; }}
QMenu {{ background: {PANEL_2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMessageBox QLabel {{ min-width: 280px; }}
QPlainTextEdit {{ background: #0D0E12; border: 1px solid {BORDER}; border-radius: 8px; font-family: Consolas, monospace; font-size: 8.5pt; }}
"""


def apply_palette(app) -> None:
    """Dark palette so Fusion draws radio buttons, checkboxes, etc. to match."""
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    c = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: PANEL_2,
        QPalette.AlternateBase: PANEL, QPalette.Text: TEXT, QPalette.Button: PANEL_2,
        QPalette.ButtonText: TEXT, QPalette.Highlight: ACCENT, QPalette.HighlightedText: "#FFFFFF",
        QPalette.ToolTipBase: PANEL_2, QPalette.ToolTipText: TEXT, QPalette.PlaceholderText: MUTED,
        QPalette.Light: "#3A3F4B", QPalette.Midlight: "#2E323D", QPalette.Mid: "#23262F",
        QPalette.Dark: "#0D0E12", QPalette.Shadow: "#000000", QPalette.Link: ACCENT_HOVER,
    }
    for role, col in c.items():
        pal.setColor(role, QColor(col))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#5B6070"))
    app.setPalette(pal)
