"""Choose the exported columns, table layout, and participant files."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets import wrapped
from ...research.output_formats import FORMATS, available, validate_format
from ...research.table_join import validate_join
from .destination import choose_destination
from .join import ObservationJoinDialog
from .model_split import ModelSplitDialog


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
        settings = QHBoxLayout()
        format_choice = QFormLayout()
        self.table_format = QComboBox()
        for key, (title, _) in FORMATS.items():
            self.table_format.addItem(title if available(key) else title + " · optional install", key)
        self.container = QComboBox()
        self.container.addItem("Folder", "folder")
        self.container.addItem("ZIP file", "zip")
        format_choice.addRow("Table format", self.table_format)
        package_choice = QFormLayout()
        package_choice.addRow("Save as", self.container)
        settings.addLayout(format_choice, 2)
        settings.addLayout(package_choice, 1)
        layout.addLayout(settings)
        self.join_keys = None
        self.model_split = None
        self.table_layout = QComboBox()
        self.table_layout.setAccessibleName("Table layout")
        self.table_layout.addItem("Separate tables", "separate")
        self.table_layout.addItem("Merge by participant", "participant")
        self.table_layout.addItem("Merge by visit or informant", "observations")
        self.table_layout.currentIndexChanged.connect(self._layout_changed)
        self.files = QWidget()
        configuration = QFormLayout(self.files)
        configuration.setContentsMargins(0, 0, 0, 0)
        self.recordings = QComboBox()
        self.recordings.addItem("Copy with source layout", "source")
        self.recordings.addItem("Copy into participant folders", "participant")
        self.recordings.addItem("List original files only", "original_paths")
        configuration.addRow("Recordings", self.recordings)
        self.file_note = wrapped("", "muted")
        self.recordings.currentIndexChanged.connect(self._file_layout_changed)
        self._file_layout_changed()
        configuration.addRow(self.file_note)
        layout.addWidget(self.files)
        self.table_options = QWidget()
        table_layout = QVBoxLayout(self.table_options)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_row = QHBoxLayout()
        table_row.addWidget(self.table_layout, 1)
        self.configure_join = QPushButton("Choose observation keys…")
        self.configure_join.clicked.connect(self._choose_join)
        table_row.addWidget(self.configure_join)
        table_layout.addLayout(table_row)
        self.matching_rows = QCheckBox("Keep only assessment rows that pass the table filters")
        self.matching_rows.setToolTip(
            "Applies to tables filtered in Dataset builder. Other tables keep all rows for the selected people."
        )
        table_layout.addWidget(self.matching_rows)
        self.join_help = wrapped("", "muted")
        table_layout.addWidget(self.join_help)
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
        self.split_button = QPushButton("Model split…")
        self.split_button.setToolTip("Keep repeated recordings and assessments together during model evaluation.")
        self.split_button.clicked.connect(self._choose_split)
        actions.addWidget(self.split_button)
        actions.addStretch()
        actions.addWidget(self.button)
        layout.addLayout(actions)
        self._layout_changed()
        self.set_selection(None, ())

    def set_selection(self, data, ids, *, filtered_tables=False):
        """Refresh available columns and show how many participants will be exported."""
        self.data = data
        self.ids = ids
        has_tables = bool(data and data.tables)
        self.table_options.setVisible(has_tables)
        self.matching_rows.setVisible(bool(filtered_tables))
        self.file_space.setVisible(not has_tables)
        has_files = bool(data and data.files)
        self.files.setVisible(has_files)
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
        self.split_button.setEnabled(bool(ids))

    def _choose_split(self):
        dialog = ModelSplitDialog(self.data, self.ids, self.model_split, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.model_split = dialog.settings
            self.split_button.setText("Model split set…" if self.model_split is not None else "Model split…")

    def _file_layout_changed(self):
        messages = {
            "source": "Use for BIDS or FreeSurfer. Copies keep original names and folders.",
            "participant": "Use for reviewing cases. Each participant folder keeps the source’s session and run paths.",
            "original_paths": "Use when the original files will stay in place. The export includes their paths.",
        }
        self.file_note.setText(messages[self.recordings.currentData()])

    def _layout_changed(self):
        mode = self.table_layout.currentData()
        self.configure_join.setVisible(mode == "observations")
        messages = {
            "separate": "Keep each table’s visits and respondent rows.",
            "participant": "Use this for tables with one row per participant.",
            "observations": "Match corresponding fields such as visit, session, or respondent.",
        }
        self.join_help.setText(messages[mode])

    def _choose_join(self):
        dialog = ObservationJoinDialog(dict(self._column_layout), self.join_keys, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.join_keys = dialog.mapping
            self.configure_join.setText("Edit observation keys…")

    def _set_columns(self, tables):
        """Retain chosen export fields when refining or reloading a cohort."""
        layout = tuple((name, table.columns) for name, table in tables.items())
        if layout == self._column_layout:
            return
        if self.join_keys is not None:
            try:
                validate_join(dict(layout), self.join_keys)
            except ValueError:
                self.join_keys = None
                self.configure_join.setText("Choose observation keys…")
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
        options = self._checked_options()
        if options is None:
            return
        destination = choose_destination(self, container=options["container"])
        if destination is not None:
            self.requested.emit(destination, options)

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
        mode = self.table_layout.currentData() if count else "separate"
        file_mode = self.recordings.currentData()
        options = {
            "merge": mode != "separate",
            "copy_files": file_mode != "original_paths",
            "columns": columns,
            "matching_rows": not self.matching_rows.isHidden() and self.matching_rows.isChecked(),
            "file_layout": file_mode if file_mode != "original_paths" else "source",
            "table_format": self.table_format.currentData(),
            "container": self.container.currentData(),
        }
        if mode == "observations":
            if self.join_keys is None:
                raise ValueError("Choose observation keys for the merged tables.")
            options["join_keys"] = self.join_keys
        if self.model_split is not None:
            options["model_split"] = self.model_split
        return options

    def _checked_options(self):
        try:
            options = self.options()
            validate_format(options["table_format"])
            return options
        except ValueError as exc:
            QMessageBox.warning(self, "Check export settings", str(exc))
            return None

    def choose_plan(self):
        """Select a file for the reproducible local study recipe."""
        options = self._checked_options()
        if options is None:
            return
        name, _ = QFileDialog.getSaveFileName(self, "Save study plan", "study.json", "Study plan (*.json)")
        if name:
            path = Path(name)
            self.plan_requested.emit(path if path.suffix else path.with_suffix(".json"), options)
