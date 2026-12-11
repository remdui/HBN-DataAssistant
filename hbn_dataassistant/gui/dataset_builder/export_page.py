"""Choose the exported columns, table layout, and participant files."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets import wrapped


class ExportPage(QWidget):
    """Choose columns, table layout, and file copies for a prepared selection."""

    requested = Signal(object, object)
    plan_requested = Signal(object, object)

    def __init__(self):
        """Set up export options and keep export disabled until there is a selection."""
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        self.summary = wrapped("Load data and apply participant filters first.", "subheading")
        layout.addWidget(self.summary)
        self.merge = QCheckBox("Merge tables into one row per participant")
        self.copy = QCheckBox("Copy selected imaging files into the export")
        self.copy.setChecked(True)
        layout.addWidget(self.copy)
        self.preserve_paths = QCheckBox("Keep each input’s original folder layout")
        self.preserve_paths.setChecked(True)
        self.copy.toggled.connect(self.preserve_paths.setEnabled)
        layout.addWidget(self.preserve_paths)
        self.file_note = wrapped("The file inventory includes references to the original files.", "muted")
        layout.addWidget(self.file_note)
        self.table_options = QWidget()
        table_layout = QVBoxLayout(self.table_options)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.addWidget(self.merge)
        self.matching_rows = QCheckBox("Keep only assessment rows that pass the table filters")
        self.matching_rows.setToolTip(
            "Applies to tables filtered in Dataset builder. Other tables keep all rows for the selected people."
        )
        table_layout.addWidget(self.matching_rows)
        table_layout.addWidget(
            wrapped(
                "A merged table requires unique participant rows in every input. Repeated visits can be exported as separate tables."
            )
        )
        table_layout.addWidget(wrapped("Table columns to include"))
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search output columns")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_columns)
        row.addWidget(self.search, 1)
        for caption, checked in (("Select shown", True), ("Clear shown", False)):
            action = QPushButton(caption)
            action.clicked.connect(lambda _checked=False, enabled=checked: self.check_shown(enabled))
            row.addWidget(action)
        table_layout.addLayout(row)
        self.columns = QListWidget()
        self._column_layout = ()
        table_layout.addWidget(self.columns, 1)
        layout.addWidget(self.table_options, 1)
        self.file_space = QWidget()
        layout.addWidget(self.file_space, 1)
        self.button = QPushButton("Export dataset…")
        self.button.setEnabled(False)
        self.button.clicked.connect(self.choose)
        self.button.setObjectName("primary")
        actions = QHBoxLayout()
        self.plan = QPushButton("Save study plan…")
        self.plan.setToolTip("Reuse these inputs, filters, and export options from the command line or Python.")
        self.plan.clicked.connect(self.choose_plan)
        actions.addWidget(self.plan)
        actions.addStretch()
        actions.addWidget(self.button)
        layout.addLayout(actions)
        self.set_selection(None, ())

    def set_selection(self, data, ids, *, filtered_tables=False):
        """Refresh available columns and show how many participants will be exported."""
        has_tables = bool(data and data.tables)
        self.table_options.setVisible(has_tables)
        self.matching_rows.setVisible(bool(filtered_tables))
        self.file_space.setVisible(not has_tables)
        has_files = bool(data and data.files)
        self.copy.setVisible(has_files)
        self.preserve_paths.setVisible(has_files)
        self.file_note.setVisible(has_files)
        if has_tables:
            self._set_columns(data.tables)
        count = len(ids)
        noun = "participant" if count == 1 else "participants"
        self.summary.setText(
            f"{count:,} {noun} selected."
            if data
            else "Load data and apply participant filters first."
        )
        self.button.setEnabled(bool(ids))
        self.plan.setEnabled(bool(ids))

    def _set_columns(self, tables):
        """Retain chosen export fields when refining or reloading a cohort."""
        layout = tuple((name, table.columns) for name, table in tables.items())
        if layout == self._column_layout:
            return
        excluded = {
            item.data(Qt.ItemDataRole.UserRole)
            for index in range(self.columns.count())
            if (item := self.columns.item(index)).checkState() != Qt.CheckState.Checked
        }
        self._column_layout = layout
        self.columns.clear()
        for name, columns in layout:
            for column in columns:
                if column == "participant_id":
                    continue
                item = QListWidgetItem(f"{name} · {column}")
                item.setData(Qt.ItemDataRole.UserRole, (name, column))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Unchecked if (name, column) in excluded else Qt.CheckState.Checked
                )
                self.columns.addItem(item)
        self.filter_columns()

    def filter_columns(self):
        """Find fields by table name, atlas, region or measurement."""
        terms = self.search.text().casefold().split()
        for index in range(self.columns.count()):
            item = self.columns.item(index)
            item.setHidden(not all(term in item.text().casefold() for term in terms))

    def check_shown(self, checked):
        """Change only the visible subset of columns."""
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for index in range(self.columns.count()):
            item = self.columns.item(index)
            if not item.isHidden():
                item.setCheckState(state)

    def choose(self):
        """Choose a new output directory and request the configured export."""
        directory = QFileDialog.getExistingDirectory(self, "Choose export parent directory")
        if not directory:
            return
        name, ok = QInputDialog.getText(self, "Export dataset", "New folder name:")
        if not ok or not name.strip() or Path(name).name != name or name in (".", ".."):
            return
        self.requested.emit(Path(directory) / name, self.options())

    def options(self):
        """Return the export settings currently shown in the form."""
        columns = {}
        count = self.columns.count() if not self.table_options.isHidden() else 0
        for index in range(count):
            item = self.columns.item(index)
            source, field = item.data(Qt.ItemDataRole.UserRole)
            columns.setdefault(source, [])
            if item.checkState() == Qt.CheckState.Checked:
                columns[source].append(field)
        return {
            "merge": self.merge.isChecked(),
            "copy_files": self.copy.isChecked(),
            "columns": columns,
            "matching_rows": not self.matching_rows.isHidden() and self.matching_rows.isChecked(),
            "file_layout": "source" if self.preserve_paths.isChecked() else "participant",
        }

    def choose_plan(self):
        """Select a file for the reproducible local study recipe."""
        name, _ = QFileDialog.getSaveFileName(self, "Save study plan", "study.json", "Study plan (*.json)")
        if name:
            path = Path(name)
            self.plan_requested.emit(path if path.suffix else path.with_suffix(".json"), self.options())
