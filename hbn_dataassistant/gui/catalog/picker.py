"""Choose a resource using the same families as the catalog browser."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets import wrapped
from .browser import ResourceResults
from .presentation import catalog_row
from .taxonomy import resource_topics, topic_matches
from .topics import TopicTree


class ResourcePicker(QDialog):
    """Show grouped, searchable results within the permitted resources."""

    def __init__(self, catalog, records, parent=None, *, selected=None):
        super().__init__(parent)
        self.setWindowTitle("Choose an HBN resource")
        self.resize(865, 570)
        self.selected = None
        types = {row["id"]: row for row in catalog.section("data_types")}
        self.entries = [
            (catalog_row(record, types), resource_topics(record, types)) for record in records
        ]
        self.topics = TopicTree()
        self.topics.setMinimumWidth(222)
        self.topics.set_topics(topic for _, topics in self.entries for topic in topics)
        self.results = ResourceResults()
        self.results.changed.connect(self._selection)
        self.results.doubleClicked.connect(lambda index: self.accept() if self.selected else None)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search available resources")
        self.search.setPlaceholderText("Search by name, assessment, or resource ID")
        self.search.setClearButtonEnabled(True)
        self.count = wrapped("", "muted")
        self.details = wrapped("", "muted")
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Use resource")
        self.confirm.setObjectName("primary")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._layout()
        self.search.textChanged.connect(self._refresh)
        self.topics.changed.connect(self._refresh)
        self._refresh()
        if selected:
            self.results.select_resource(selected)

    def _layout(self):
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.count)
        row = QHBoxLayout()
        row.addWidget(self.topics, 1)
        row.addWidget(self.results, 3)
        layout.addLayout(row, 1)
        layout.addWidget(self.details)
        layout.addWidget(self.buttons)

    def _refresh(self):
        """Apply the current topic and search without changing catalog data."""
        path = self.topics.current_path()
        terms = self.search.text().casefold().split()
        rows = []
        for record, topics in self.entries:
            if not topic_matches(path, topics):
                continue
            text = " ".join(
                str(record.get(key) or "")
                for key in ("name", "id", "loris_instrument", "description", "type_label")
            ).casefold()
            if all(term in text for term in terms):
                rows.append(record)
        self.results.set_rows(rows)
        self.count.setText(f"{len(rows):,} resources" if rows else "No matching resources")

    def _selection(self, record):
        self.selected = record["id"] if record is not None else None
        self.details.setText(
            f"{record['provider_label']} · {record['access_label']}" if record is not None else ""
        )
        self.confirm.setEnabled(self.selected is not None)


class ResourceField(QWidget):
    """Keep the chosen resource visible without listing hundreds of options inline."""

    changed = Signal()

    def __init__(
        self,
        catalog,
        records=None,
        parent=None,
        *,
        placeholder="No resource selected",
        clearable=False,
    ):
        super().__init__(parent)
        self.catalog = catalog
        self.placeholder = placeholder
        self.record_id = None
        self.name = wrapped(self.placeholder, "muted")
        self.name.setMinimumWidth(125)
        choose = QPushButton("Choose…")
        choose.setAccessibleName("Choose catalog resource")
        choose.clicked.connect(self._choose)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.name, 1)
        row.addWidget(choose)
        self.clear = QPushButton("Reset")
        self.clear.clicked.connect(self.reset)
        self.clear.hide()
        self.clearable = clearable
        row.addWidget(self.clear)
        self.set_records(catalog.search() if records is None else records)

    def set_records(self, records):
        """Limit the available choices for this form."""
        self.records = {record["id"]: record for record in records}
        if self.record_id not in self.records:
            self.reset()

    def reset(self):
        """Return to the form's default scope."""
        self.record_id = None
        self.name.setText(self.placeholder)
        self.name.setToolTip("")
        self.clear.hide()
        self.changed.emit()

    def select(self, record_id):
        """Set a resource chosen earlier in the catalog or another form."""
        record = self.records.get(record_id)
        if record is None:
            return False
        previous = self.record_id
        self.record_id = record_id
        self.name.setText(record["name"])
        self.name.setToolTip(record_id)
        self.clear.setVisible(self.clearable)
        if previous != record_id:
            self.changed.emit()
        return True

    def _choose(self):
        picker = ResourcePicker(self.catalog, self.records.values(), self, selected=self.record_id)
        if picker.exec() == QDialog.DialogCode.Accepted and picker.selected:
            self.select(picker.selected)
