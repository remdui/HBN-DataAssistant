"""Review the download and export files created by the desktop app."""

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QPushButton, QTableView, QVBoxLayout

from ...research.storage import format_bytes
from ..models import RecordTableModel
from ..widgets import wrapped


class LocalFilesDialog(QDialog):
    """Delete a selected app-created dataset after confirming the path."""

    def __init__(self, library, parent=None, *, guard=None):
        super().__init__(parent)
        self.library = library
        self.guard = guard
        self.changed = False
        self.setWindowTitle("Local downloads and exports")
        self.resize(810, 410)
        layout = QVBoxLayout(self)
        self.summary = wrapped("")
        layout.addWidget(self.summary)
        self.model = RecordTableModel(
            (("name", "Dataset"), ("kind", "Type"), ("size_label", "Size"), ("path", "Location"))
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.resizeSection(0, 285)
        header.resizeSection(1, 84)
        header.resizeSection(2, 88)
        header.setStretchLastSection(True)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.open_button = QPushButton("Open folder")
        self.open_button.clicked.connect(self.open_folder)
        buttons.addButton(self.open_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.table.doubleClicked.connect(self.open_folder)
        self.delete_button = QPushButton("Delete selected files…")
        self.delete_button.clicked.connect(self.delete_selected)
        buttons.addButton(self.delete_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.table.selectionModel().currentRowChanged.connect(self._selection_changed)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        """Update the list after deleting a dataset."""
        rows = [
            {**entry, "path": path, "size_label": format_bytes(entry["size"])}
            for path, entry in self.library.entries().items()
        ]
        self.model.set_rows(rows)
        self.summary.setText(
            "Files created by HBN DataAssistant." if rows else "No downloads or exports recorded."
        )
        self._selection_changed(self.table.currentIndex())

    def _selection_changed(self, current, previous=None):
        row = self.model.record(current)
        self.open_button.setEnabled(bool(row and Path(row["path"]).exists()))
        self.delete_button.setEnabled(row is not None)

    def open_folder(self):
        """Open the dataset directory or the folder containing its ZIP export."""
        row = self.model.record(self.table.currentIndex())
        if row is None:
            return
        path = Path(row["path"])
        if not path.exists():
            QMessageBox.information(self, "Files not found", f"The recorded location is missing.\n\n{path}")
            self.open_button.setEnabled(False)
            return
        folder = path if path.is_dir() else path.parent
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.information(self, "Could not open folder", str(folder))

    def delete_selected(self):
        """Confirm the precise location, then forget any affected input registrations."""
        row = self.model.record(self.table.currentIndex())
        if row is None:
            return
        path = Path(row["path"])
        if self.guard and (job := self.guard(path)):
            QMessageBox.information(self, "Files in use", f"{job} is using this location.")
            return
        if QMessageBox.question(
            self, "Delete local dataset?", f"Delete the files recorded for {row['name']}?\n\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.library.delete(path)
            self.changed = True
            self.refresh()
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Could not delete the dataset", str(exc))
