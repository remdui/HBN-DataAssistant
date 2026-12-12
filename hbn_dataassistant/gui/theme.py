"""Palette and widget roles shared by the desktop views."""

from PySide6.QtGui import QColor, QPalette


def apply_theme(app, theme: str) -> None:
    """Apply the shared layout styles with either a light or dark palette."""
    dark = theme == "dark"
    if dark:
        bg, panel, text, muted, border, accent, hover, selected = (
            "#171f24",
            "#202b31",
            "#e7f2ef",
            "#a9bcb7",
            "#3b4b50",
            "#85d6bf",
            "#2d3e42",
            "#284b46",
        )
    else:
        bg, panel, text, muted, border, accent, hover, selected = (
            "#f3f5f2",
            "#ffffff",
            "#172d2c",
            "#4d655f",
            "#d4dfd9",
            "#176451",
            "#edf5f0",
            "#e0f0e8",
        )
    app.setStyle("Fusion")
    palette = QPalette()
    for role, value in {
        "Window": bg,
        "WindowText": text,
        "Base": panel,
        "AlternateBase": bg,
        "Text": text,
        "Button": panel,
        "ButtonText": text,
        "Highlight": selected,
        "HighlightedText": text,
        "PlaceholderText": muted,
        "Link": accent,
        "ToolTipBase": panel,
        "ToolTipText": text,
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    app.setPalette(palette)
    app.setStyleSheet(
        f"""
        QWidget {{ font-size: 13px; }}
        QFrame#sidebar {{ background: #122c2a; }}
        QLabel#brand {{ color: #b6e4d3; font-size: 26px; font-weight: 750; }}
        QLabel#brandSubtitle {{ color: #ffffff; font-size: 15px; font-weight: 650; }}
        QLabel#sidebarNote {{ color: #bad1c9; padding-left: 4px; }}
        QLabel#heading {{ font-size: 31px; font-weight: 720; }}
        QLabel#detailTitle {{ font-size: 23px; font-weight: 700; }}
        QLabel#subheading {{ font-size: 17px; font-weight: 650; }}
        QLabel#eyebrow {{ color: {accent}; font-weight: 650; }}
        QLabel#muted {{ color: {muted}; }}
        QFrame#card, QFrame#inspector, QScrollArea#resourceDetails {{
            background: {panel}; border: 1px solid {border}; border-radius: 9px;
        }}
        QWidget#detailPanel {{ background: {panel}; }}
        QPushButton, QToolButton {{
            background: {panel}; border: 1px solid {border}; border-radius: 6px; padding: 8px 12px;
        }}
        QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
        QPushButton:focus, QToolButton:focus {{ border: 1px solid {accent}; }}
        QPushButton:disabled {{ color: {muted}; background: {bg}; }}
        QPushButton#primary {{
            background: {accent}; color: {'#102c24' if dark else '#ffffff'};
            border-color: {accent}; font-weight: 650;
        }}
        QPushButton#primary:focus {{ border: 2px solid {text}; }}
        QPushButton#primary:disabled {{ background: {bg}; color: {muted}; border-color: {border}; }}
        QPushButton#nav {{
            color: #e4eee9; text-align: left; padding: 11px 12px;
            background: transparent; border: 1px solid transparent;
        }}
        QPushButton#nav:hover {{ background: #203d38; }}
        QPushButton#nav:checked {{ background: #31574e; color: #ffffff; font-weight: 650; }}
        QPushButton#nav:focus {{ border-color: #b6e4d3; }}
        QPushButton#category {{ border-color: transparent; padding: 7px 12px; }}
        QPushButton#category:checked {{ background: {selected}; color: {accent}; font-weight: 650; }}
        QPushButton#category:focus {{ border-color: {accent}; }}
        QLineEdit, QComboBox {{
            background: {panel}; border: 1px solid {border}; border-radius: 6px;
            padding: 7px 9px; min-height: 19px;
        }}
        QComboBox {{ padding-right: 22px; }}
        QLineEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
        QTableView, QTreeWidget, QListWidget, QPlainTextEdit, QTextBrowser {{
            background: {panel}; border: 1px solid {border}; border-radius: 6px;
            selection-background-color: {selected}; selection-color: {text};
        }}
        QTableView {{ gridline-color: {border}; alternate-background-color: {bg}; }}
        QTreeWidget::item {{ min-height: 28px; }}
        QListWidget#guideContents::item {{ padding: 4px 8px; min-height: 20px; }}
        QListWidget#downloadHistory::item {{ padding: 5px 8px; border-bottom: 1px solid {border}; }}
        QProgressBar#downloadProgress {{ background: {panel}; border: 1px solid {border}; border-radius: 4px; }}
        QProgressBar#downloadProgress::chunk {{ background: {accent}; border-radius: 3px; }}
        QTableView::item {{ padding-left: 9px; }}
        QHeaderView::section {{
            background: {bg}; color: {muted}; padding: 8px;
            border: none; border-bottom: 1px solid {border}; font-weight: 650;
        }}
        QTabWidget::pane {{ border: 1px solid {border}; border-radius: 7px; background: {panel}; }}
        QTabBar::tab {{
            padding: 8px 13px; color: {muted}; border: 1px solid transparent;
            border-radius: 6px; margin-right: 4px; margin-bottom: 4px;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ background: {selected}; color: {accent}; font-weight: 650; }}
        QSplitter::handle {{ background: transparent; width: 10px; }}
        QStatusBar {{ background: {bg}; color: {muted}; }}
    """
    )
