"""Settings editor; application controller owns persistence and validation."""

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
from ..core.settings import Settings, SettingsError
from .widgets import label, wrapped


class SettingsPage(QWidget):
    """Edit the runtime paths, appearance, and update preferences."""

    save_requested = Signal(object)
    reload_requested = Signal()

    def __init__(self, settings, config_file, parent=None, *, provider_access=None):
        """Construct settings controls and load the current values."""
        super().__init__(parent)
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(14)
        layout.addWidget(label("Settings", "heading"))
        layout.addWidget(wrapped("Local configuration for HBN-DataAssistant.", "muted"))
        panel = QFrame()
        panel.setObjectName("card")
        form = QVBoxLayout(panel)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(10)
        form.addWidget(label("Storage", "subheading"))
        self.catalog_path = self._path_field(
            form,
            "Catalog directory",
            "Contains catalog.json (legacy data_catalog.json is also supported). Schemas are bundled with the application.",
        )
        self.data_path = self._path_field(
            form,
            "Data directory",
            "Reserved for future downloads and derived data. No data will be downloaded or created in this version.",
        )
        form.addSpacing(8)
        form.addWidget(label("Appearance", "subheading"))
        self.theme = QComboBox()
        self.theme.setAccessibleName("Color theme")
        self.theme.addItem("Light", "light")
        self.theme.addItem("Dark", "dark")
        self.theme.setMaximumWidth(250)
        form.addWidget(self.theme)
        self.startup_check = QCheckBox("Check public catalog updates on startup")
        form.addWidget(self.startup_check)
        form.addWidget(wrapped("Optional; changes are not applied automatically.", "muted"))
        form.addWidget(label("Participant index release URL"))
        self.index_url = QLineEdit()
        self.index_url.setPlaceholderText("Optional trusted HTTPS manifest URL")
        form.addWidget(self.index_url)
        form.addWidget(
            wrapped(
                "Used for manual release checks in Participants. A bundled reviewed index is installed on first use, if available.",
                "muted",
            )
        )
        form.addSpacing(8)
        form.addWidget(wrapped(f"Runtime directory: {Path(config_file).parent}", "muted"))
        form.addWidget(
            wrapped(
                "To change this directory, restart with --runtime-dir or set HBN_RUNTIME_DIR.",
                "muted",
            )
        )
        layout.addWidget(panel)
        if provider_access is not None:
            layout.addWidget(provider_access)
        buttons = QHBoxLayout()
        save = QPushButton("Validate & save settings")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        reload = QPushButton("Reload active catalog")
        reload.clicked.connect(self.reload_requested.emit)
        revert = QPushButton("Revert unsaved changes")
        revert.clicked.connect(lambda: self.set_settings(self._active))
        buttons.addWidget(save)
        buttons.addWidget(reload)
        buttons.addWidget(revert)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.status = wrapped("Changes are applied only after successful validation.", "muted")
        layout.addWidget(self.status)
        layout.addStretch(1)
        self.set_settings(settings)

    def _path_field(self, layout, title, description):
        """Add a folder input with an adjacent browse button."""
        layout.addWidget(label(title))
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
        self.catalog_path.setText(str(settings.catalog_dir))
        self.data_path.setText(str(settings.data_dir))
        self.theme.setCurrentIndex(self.theme.findData(settings.theme))
        self.startup_check.setChecked(settings.check_on_startup)
        self.index_url.setText(settings.index_manifest_url)

    def _save(self):
        """Read and validate edits before passing them to the application."""
        if not self.catalog_path.text().strip() or not self.data_path.text().strip():
            QMessageBox.warning(self, "Invalid settings", "Both directories must be specified.")
            return
        try:
            settings = Settings(
                Path(self.catalog_path.text().strip()),
                Path(self.data_path.text().strip()),
                self.theme.currentData(),
                self.startup_check.isChecked(),
                self.index_url.text().strip(),
            )
        except (SettingsError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Invalid settings", str(exc))
            return
        self.save_requested.emit(settings)
