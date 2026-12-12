"""Settings editor; application controller owns persistence and validation."""

from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from ..core.settings import SettingsError
from .widgets import label, wrapped


class SettingsPage(QWidget):
    """Edit the runtime paths, appearance, and update preferences."""

    save_requested = Signal(object)
    reload_requested = Signal()

    def __init__(self, settings, config_file, parent=None, *, provider_access=None, developer_mode=False):
        """Construct settings controls and load the current values."""
        super().__init__(parent)
        self.developer_mode = developer_mode
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(14)
        layout.addWidget(label("Settings", "heading"))
        layout.addWidget(wrapped("Storage, appearance and provider access.", "muted"))
        panel = QFrame()
        panel.setObjectName("card")
        form = QVBoxLayout(panel)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(10)
        form.addWidget(label("Storage", "subheading"))
        self.data_path = self._path_field(
            form, "Research data folder", "Downloads and the offline participant archive are stored here."
        )
        form.addSpacing(8)
        form.addWidget(label("Appearance", "subheading"))
        self.theme = QComboBox()
        self.theme.setAccessibleName("Color theme")
        self.theme.addItem("Light", "light")
        self.theme.addItem("Dark", "dark")
        self.theme.setMaximumWidth(250)
        form.addWidget(self.theme)
        form.addSpacing(8)
        form.addWidget(label("Dataset visibility", "subheading"))
        self.show_loris = QCheckBox("Show LORIS datasets without an imported table")
        self.show_nitrc = QCheckBox("Show NITRC datasets before project access is confirmed")
        self.show_nitrc.setToolTip("Confirmed releases and registered local downloads stay visible.")
        form.addWidget(self.show_loris)
        form.addWidget(self.show_nitrc)
        layout.addWidget(panel)
        if provider_access is not None:
            layout.addWidget(provider_access)
        if developer_mode:
            advanced_button = QPushButton("Catalog maintenance settings")
            advanced_button.setCheckable(True)
            layout.addWidget(advanced_button)
            advanced = self._catalog_options(config_file)
            advanced_button.toggled.connect(advanced.setVisible)
            advanced.hide()
            layout.addWidget(advanced)
        buttons = QHBoxLayout()
        save = QPushButton("Save settings")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        revert = QPushButton("Reset edits")
        revert.clicked.connect(lambda: self.set_settings(self._active))
        buttons.addStretch(1)
        buttons.addWidget(revert)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.status = wrapped("", "muted")
        layout.addWidget(self.status)
        layout.addStretch(1)
        self.set_settings(settings)

    def _catalog_options(self, config_file):
        """Keep catalog paths and update settings available for maintainers."""
        panel = QFrame()
        panel.setObjectName("card")
        form = QVBoxLayout(panel)
        form.setContentsMargins(18, 14, 18, 14)
        self.catalog_path = self._path_field(
            form, "Catalog folder", "Choose a folder containing catalog.json."
        )
        self.startup_check = QCheckBox("Check for catalog updates on startup")
        form.addWidget(self.startup_check)
        form.addWidget(
            wrapped(f"Workspace files are stored in {Path(config_file).parent}", "muted")
        )
        reload = QPushButton("Reload catalog")
        reload.clicked.connect(self.reload_requested)
        form.addWidget(reload)
        return panel

    def _path_field(self, layout, title, description):
        """Add a folder input with an adjacent browse button."""
        layout.addWidget(label(title))
        if description:
            layout.addWidget(wrapped(description, "muted"))
        row = QHBoxLayout()
        edit = QLineEdit()
        edit.setAccessibleName(title)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self._browse(edit))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)
        return edit

    def _browse(self, edit):
        """Choose an existing folder for the selected settings field."""
        directory = QFileDialog.getExistingDirectory(
            self, "Choose directory", edit.text() or str(Path.home())
        )
        if directory:
            edit.setText(directory)

    def set_settings(self, settings):
        """Display the application's current validated settings."""
        self._active = settings
        self.data_path.setText(str(settings.data_dir))
        self.theme.setCurrentIndex(self.theme.findData(settings.theme))
        self.show_loris.setChecked(settings.show_unavailable_loris)
        self.show_nitrc.setChecked(settings.show_unavailable_nitrc)
        if self.developer_mode:
            self.catalog_path.setText(str(settings.catalog_dir))
            self.startup_check.setChecked(settings.check_on_startup)

    def _save(self):
        """Read and validate edits before passing them to the application."""
        data_dir = self.data_path.text().strip()
        catalog_dir = self.catalog_path.text().strip() if self.developer_mode else self._active.catalog_dir
        if not data_dir or not catalog_dir:
            QMessageBox.warning(self, "Invalid settings", "Enter a folder path.")
            return
        check_on_startup = (
            self.startup_check.isChecked() if self.developer_mode else self._active.check_on_startup
        )
        try:
            settings = replace(
                self._active, catalog_dir=Path(catalog_dir), data_dir=Path(data_dir),
                theme=self.theme.currentData(),
                check_on_startup=check_on_startup,
                show_unavailable_loris=self.show_loris.isChecked(),
                show_unavailable_nitrc=self.show_nitrc.isChecked(),
            )
        except (SettingsError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Invalid settings", str(exc))
            return
        self.save_requested.emit(settings)
