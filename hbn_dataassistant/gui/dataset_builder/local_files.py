"""Review the download and export files created by the desktop app."""

from pathlib import Path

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
        self.delete_button = QPushButton("Delete selected files…")
        self.delete_button.clicked.connect(self.delete_selected)
        buttons.addButton(self.delete_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.table.selectionModel().currentRowChanged.connect(
            lambda current, _: self.delete_button.setEnabled(current.isValid())
        )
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
        self.delete_button.setEnabled(False)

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
