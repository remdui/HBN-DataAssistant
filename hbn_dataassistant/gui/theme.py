"""Small semantic stylesheet; no platform-specific layout assumptions."""

from PySide6.QtGui import QColor, QPalette


def apply_theme(app, theme: str) -> None:
    """Apply the selected palette and shared widget styles."""
    dark = theme == "dark"
    bg, panel, text, muted, border, accent, hover, selected = (
        ("#161e28", "#202b39", "#e6edf5", "#a5b4c6", "#39495b", "#7cbbe5", "#2c3b4e", "#334b64")
        if dark
        else (
            "#f4f6f9",
            "#ffffff",
            "#182b3e",
            "#53677b",
            "#d8e0e9",
            "#245f91",
            "#e9f1f8",
            "#dcebf7",
        )
    )
    app.setStyle("Fusion")
    palette = QPalette()
    for role, value in (
        (QPalette.ColorRole.Window, bg),
        (QPalette.ColorRole.WindowText, text),
        (QPalette.ColorRole.Base, panel),
        (QPalette.ColorRole.AlternateBase, bg),
        (QPalette.ColorRole.Text, text),
        (QPalette.ColorRole.Button, panel),
        (QPalette.ColorRole.ButtonText, text),
        (QPalette.ColorRole.Highlight, selected),
        (QPalette.ColorRole.HighlightedText, text),
        (QPalette.ColorRole.PlaceholderText, muted),
        (QPalette.ColorRole.Link, accent),
        (QPalette.ColorRole.ToolTipBase, panel),
        (QPalette.ColorRole.ToolTipText, text),
    ):
        palette.setColor(role, QColor(value))
    app.setPalette(palette)
    app.setStyleSheet(
        f"""
        QWidget {{ color: {text}; font-size: 13px; }}
        QMainWindow, QWidget#page {{ background: {bg}; }}
        QFrame#sidebar, QFrame#card, QFrame#inspector {{ background: {panel}; border: 1px solid {border}; border-radius: 8px; }}
        QFrame#sidebar {{ border-radius: 0px; }}
        QLabel#brand {{ font-size: 18px; font-weight: 700; }}
        QLabel#heading {{ font-size: 25px; font-weight: 700; }}
        QLabel#subheading {{ font-size: 15px; font-weight: 600; }}
        QLabel#muted {{ color: {muted}; }}
        QLabel#metric {{ color: {accent}; font-size: 25px; font-weight: 700; }}
        QPushButton {{ background: {panel}; border: 1px solid {border}; border-radius: 5px; padding: 8px 13px; }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:disabled {{ color: {muted}; background: {bg}; }}
        QPushButton#primary {{ background: {accent}; color: {'#142333' if dark else '#ffffff'}; border-color: {accent}; font-weight: 600; }}
        QPushButton#nav {{ text-align: left; padding: 12px; border: 1px solid transparent; font-weight: 600; }}
        QPushButton#nav:checked {{ background: {selected}; color: {text}; border: 1px solid {border}; }}
        QLineEdit, QComboBox {{ background: {panel}; border: 1px solid {border}; border-radius: 5px; padding: 7px; min-height: 18px; }}
        QLineEdit:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
        QTableView, QPlainTextEdit, QTextBrowser {{ background: {panel}; border: 1px solid {border}; border-radius: 4px; selection-background-color: {selected}; selection-color: {text}; }}
        QTableView {{ gridline-color: {border}; alternate-background-color: {bg}; }}
        QHeaderView::section {{ background: {bg}; color: {muted}; padding: 8px; border: 0; border-bottom: 1px solid {border}; font-weight: 600; }}
        QTabWidget::pane {{ border: 1px solid {border}; background: {panel}; }}
        QTabBar::tab {{ padding: 9px 14px; color: {muted}; }}
        QTabBar::tab:selected {{ border-bottom: 2px solid {accent}; color: {text}; font-weight: 600; }}
        QSplitter::handle {{ background: {bg}; width: 7px; }}
        QStatusBar {{ background: {panel}; color: {muted}; }}
    """
    )
