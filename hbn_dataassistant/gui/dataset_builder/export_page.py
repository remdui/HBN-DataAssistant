"""Choose the exported columns, table layout, and participant files."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets import wrapped


class ExportPage(QWidget):
    """Choose columns, table layout, and file copies for a prepared selection."""

    requested = Signal(object, bool, bool, object)

    def __init__(self):
        """Set up export options and keep export disabled until there is a selection."""
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        self.summary = wrapped("Load data and apply participant filters first.", "subheading")
        layout.addWidget(self.summary)
        self.merge = QCheckBox("Merge tables into one row per participant")
        self.copy = QCheckBox("Copy selected participant files into subfolders")
        self.copy.setChecked(True)
        layout.addWidget(self.merge)
        layout.addWidget(self.copy)
        layout.addWidget(
            wrapped(
                "A merged table requires unique participant rows in every input. Repeated visits can be exported as separate tables."
            )
        )
        layout.addWidget(wrapped("Table columns to include"))
        self.columns = QListWidget()
        layout.addWidget(self.columns, 1)
        self.button = QPushButton("Export dataset…")
        self.button.setEnabled(False)
        self.button.clicked.connect(self.choose)
        self.button.setObjectName("primary")
        layout.addWidget(self.button, alignment=Qt.AlignmentFlag.AlignRight)

    def set_selection(self, data, ids):
        """Refresh available columns and show how many participants will be exported."""
        self.columns.clear()
        self.merge.setEnabled(bool(data and data.tables))
        self.copy.setEnabled(bool(data and data.files))
        if data:
            for name, table in data.tables.items():
                for column in table.columns:
                    if column == "participant_id":
                        continue
                    item = QListWidgetItem(f"{name} · {column}")
                    item.setData(Qt.ItemDataRole.UserRole, (name, column))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked)
                    self.columns.addItem(item)
        self.summary.setText(
            f"{len(ids):,} participants selected."
            if data
            else "Load data and apply participant filters first."
        )
        self.button.setEnabled(bool(ids))

    def choose(self):
        """Choose a new output directory and request the configured export."""
        directory = QFileDialog.getExistingDirectory(self, "Choose export parent directory")
        if not directory:
            return
        name, ok = QInputDialog.getText(self, "Export dataset", "New folder name:")
        if not ok or not name.strip() or Path(name).name != name or name in (".", ".."):
            return
        columns = {}
        for index in range(self.columns.count()):
            item = self.columns.item(index)
            source, field = item.data(Qt.ItemDataRole.UserRole)
            columns.setdefault(source, [])
            if item.checkState() == Qt.CheckState.Checked:
                columns[source].append(field)
        self.requested.emit(
            Path(directory) / name, self.merge.isChecked(), self.copy.isChecked(), columns
        )
