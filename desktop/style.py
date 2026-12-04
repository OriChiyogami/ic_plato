"""桌面版视觉样式（QSS）。目标是接近网页版的轻盈观感，而不是系统默认控件。

配色与 frontend/src/style.css 保持一致，改一处即可同步。
"""
from __future__ import annotations

BG = "#f5f6fa"
PANEL = "#ffffff"
BORDER = "#e3e6ee"
TEXT = "#1f2937"
MUTED = "#6b7280"
ACCENT = "#0d6e68"
ACCENT_SOFT = "#e5f3ef"
ACCENT_BORDER = "#a8d2c8"
OK = "#047857"
ERR = "#b91c1c"
WARN = "#b45309"

QSS = f"""
* {{ outline: none; }}

QWidget {{
    color: {TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 12px;
}}

QMainWindow, QDialog {{ background: {BG}; }}

/* ---------- 菜单 ---------- */
QMenuBar {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
    padding: 2px 6px;
}}
QMenuBar::item {{ padding: 5px 10px; border-radius: 5px; background: transparent; }}
QMenuBar::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}
QMenu {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}

/* ---------- 工具栏 ---------- */
QToolBar {{
    background: {PANEL};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 6px 10px;
    spacing: 6px;
}}
QToolBar#editorTools {{ background: #f2f7f5; border-bottom: 1px solid #d3e2dc; spacing: 3px; padding: 5px 8px; }}
QLabel#sheetTitle {{ color: #294b45; font-weight: 600; padding: 0 8px 0 2px; }}
QToolBar#editorTools QToolButton:checked {{ background: #d6eae3; color: #145a4e; border: 1px solid #aad0c4; }}
QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 5px 10px;
    color: {TEXT};
}}
QToolButton:hover {{ background: #f4f6fb; border-color: {BORDER}; }}
QToolButton:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT_BORDER}; color: {ACCENT}; }}
QToolButton[kind="card"] {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 8px;
    text-align: left;
    font-size: 12px;
}}
QToolButton[kind="card"]:hover {{ background: #f7f9ff; border-color: {ACCENT_BORDER}; }}
QToolButton[kind="card"]:checked {{
    background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {ACCENT}; font-weight: 600;
}}

/* ---------- 按钮 ---------- */
QPushButton {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 5px 11px;
    min-height: 18px;
}}
QPushButton:hover {{ background: #f6f7fb; border-color: #d6dae6; }}
QPushButton:pressed {{ background: #eef1f8; }}
QPushButton:checked {{
    background: {ACCENT_SOFT}; border-color: {ACCENT_BORDER}; color: {ACCENT};
}}
QPushButton:disabled {{ color: #a1a7b3; background: #f7f8fb; }}
QPushButton[kind="primary"] {{
    background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600;
}}
QPushButton[kind="primary"]:hover {{ background: #0a5954; }}
QPushButton[kind="primary"]:disabled {{ background: #bcd0fb; border-color: #bcd0fb; color: #f8fafc; }}
QPushButton[kind="danger"] {{ color: {ERR}; border-color: #f3c9c9; background: #fffafa; }}
QPushButton[kind="danger"]:hover {{ background: #fef2f2; }}
QPushButton[kind="ghost"] {{ border-color: transparent; background: transparent; color: {MUTED}; }}
QPushButton[kind="ghost"]:hover {{ background: #f2f4fa; color: {TEXT}; }}

/* ---------- 输入 ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: {ACCENT};
    selection-color: white;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QPlainTextEdit:focus {{ border-color: #93c5fd; }}
QLineEdit:disabled, QComboBox:disabled {{ color: #a1a7b3; background: #f7f8fb; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 4px; selection-background-color: {ACCENT_SOFT}; selection-color: {ACCENT};
}}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 14px; border: none; }}

/* ---------- 分组卡片 ---------- */
QGroupBox {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 9px;
    margin-top: 14px;
    padding: 10px 10px 8px 10px;
    font-size: 11px;
    color: {MUTED};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: {TEXT};
    font-weight: 600;
}}

/* ---------- 停靠面板 ---------- */
QDockWidget {{ color: {MUTED}; titlebar-close-icon: none; }}
QDockWidget::title {{
    background: {PANEL};
    border-bottom: 1px solid {BORDER};
    padding: 7px 10px;
    text-align: left;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1px;
}}

/* ---------- 标签页 ---------- */
QTabWidget::pane {{ border: none; background: {PANEL}; }}
QTabBar::tab {{
    background: transparent;
    color: {MUTED};
    padding: 8px 16px;
    border: none;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{
    color: {ACCENT};
    border-bottom: 2px solid {ACCENT};
    font-weight: 600;
}}

/* ---------- 列表 / 表格 ---------- */
QListWidget, QTreeWidget {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 3px;
}}
QListWidget::item {{ padding: 4px 6px; border-radius: 5px; }}
QListWidget::item:hover {{ background: #f6f7fb; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}

QTableWidget {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 7px;
    gridline-color: #f1f3f8;
}}
QTableWidget::item {{ padding: 2px 4px; }}
QTableWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QHeaderView::section {{
    background: {PANEL};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 5px 6px;
    font-size: 11px;
}}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #d5d9e4; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #c2c7d6; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #d5d9e4; border-radius: 4px; min-width: 24px; }}

/* ---------- 其它 ---------- */
QStatusBar {{
    background: {PANEL};
    border-top: 1px solid {BORDER};
    color: {MUTED};
    font-size: 11px;
}}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QScrollArea {{ border: none; background: {PANEL}; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid #c8cede; background: white;
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QToolTip {{
    background: #1e293b; color: white; border: none; border-radius: 5px; padding: 5px 8px;
}}
"""
