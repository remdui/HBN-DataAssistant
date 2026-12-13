"""Choose what to include in a lightweight participant export."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from ..widgets import wrapped


class ParticipantExportDialog(QDialog):
    """Choose a cohort, availability indicators, and fields from public tables."""

    def __init__(self, field_tables, archive_count, cohort, parent=None, *, search_pending=False):
        super().__init__(parent)
        self.setWindowTitle("Export participant table")
        self.resize(650, 550)
        self.field_tables = field_tables
        self.archive_count = archive_count
        self.selected_fields = {}
        self.available_fields = ()
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.scope = QComboBox()
        if cohort is not None:
            self.scope.addItem(f"Current results ({cohort.count():,})", cohort)
        if search_pending:
            self.scope.addItem("Run the search first to export its results")
            self.scope.model().item(0).setEnabled(False)
        self.scope.addItem(f"Everyone in the archive ({archive_count:,})", None)
        form.addRow("Participants", self.scope)
        layout.addLayout(form)
        layout.addWidget(self._availability())
        layout.addWidget(self._fields(), 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setText("Save table…")
        self.scope.currentIndexChanged.connect(lambda: save.setEnabled(self._has_participants()))
        save.setEnabled(self._has_participants())
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._show_fields()

    def _has_participants(self):
        if not self.scope.model().item(self.scope.currentIndex()).isEnabled():
            return False
        cohort = self.scope.currentData()
        return bool(self.archive_count if cohort is None else cohort.count())

    def _availability(self):
        group = QGroupBox("Availability columns")
        layout = QGridLayout(group)
        self.measurements = QCheckBox("Observed measurements")
        self.reported = QCheckBox("Measurements reported by HBN")
        self.resources = QCheckBox("Dataset membership")
        availability = (self.measurements, self.reported, self.resources)
        self.zeros = QCheckBox("Use 0 for unknown availability")
        self.zeros.setEnabled(False)
        for checkbox in availability:
            checkbox.toggled.connect(self._update_zeros)
        layout.addWidget(self.measurements, 0, 0)
        layout.addWidget(self.reported, 0, 1)
        layout.addWidget(self.resources, 1, 0)
        layout.addWidget(self.zeros, 1, 1)
        layout.addWidget(wrapped(
            "A 1 means evidence was found. Blank or 0 means evidence was unavailable.", "muted",
        ), 2, 0, 1, 2)
        return group

    def _update_zeros(self):
        self.zeros.setEnabled(any(box.isChecked() for box in (self.measurements, self.reported, self.resources)))

    def _fields(self):
        group = QGroupBox("Optional fields from public HBN tables")
        layout = QVBoxLayout(group)
        self.source = QComboBox()
        self.source.setAccessibleName("Public HBN table")
        for record in self.field_tables.records():
            self.source.addItem(record["name"], record["id"])
        self.search = QLineEdit()
        self.search.setAccessibleName("Find fields")
        self.search.setPlaceholderText("Find fields, for example Age or Sex")
        self.fields = QListWidget()
        self.fields.setAccessibleName("Fields to export")
        self.fields.setMinimumHeight(135)
        self.field_status = wrapped("", "muted")
        for widget in (self.source, self.search, self.fields, self.field_status):
            layout.addWidget(widget)
        self.source.currentIndexChanged.connect(self._show_fields)
        self.search.textChanged.connect(self._filter_fields)
        self.fields.itemChanged.connect(self._remember_field)
        return group

    def _show_fields(self):
        record = self.source.currentData()
        try:
            fields = self.field_tables.fields(record) if record is not None else ()
            self.available_fields = tuple(field for field in fields if field != "participant_id")
        except (OSError, ValueError):
            self.available_fields = ()
        self._filter_fields()

    def _filter_fields(self):
        terms = self.search.text().casefold().split()
        selected = self.selected_fields.get(self.source.currentData(), {})
        self.fields.clear()
        for name in sorted(self.available_fields, key=lambda field: field not in selected):
            if all(term in name.casefold() for term in terms):
                item = QListWidgetItem(name)
                item.setCheckState(Qt.CheckState.Checked if name in selected else Qt.CheckState.Unchecked)
                self.fields.addItem(item)
        self._show_field_status()

    def _remember_field(self, item):
        selected = self.selected_fields.setdefault(self.source.currentData(), {})
        if item.checkState() == Qt.CheckState.Checked:
            selected[item.text()] = None
        else:
            selected.pop(item.text(), None)
        self._show_field_status()

    def _show_field_status(self):
        count = sum(map(len, self.selected_fields.values()))
        note = "Selected public tables are loaded if needed. Conflicting repeated values are left blank."
        if not self.available_fields:
            note = "This table has no verified fields available to select."
        noun = "field" if count == 1 else "fields"
        self.field_status.setText(f"{count:,} {noun} selected. {note}")

    def options(self):
        """Return the chosen export scope and columns."""
        return {
            "cohort": self.scope.currentData(),
            "measurements": self.measurements.isChecked(),
            "reported_measurements": self.reported.isChecked(),
            "resources": self.resources.isChecked(),
            "zero_for_unknown": self.zeros.isEnabled() and self.zeros.isChecked(),
            "columns": {source: tuple(fields) for source, fields in self.selected_fields.items() if fields},
            "load_public": True,
        }
