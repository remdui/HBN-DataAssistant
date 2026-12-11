"""Readable resource details. Full catalog metadata is available on request."""

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..widgets import label, show_json, wrapped
from .presentation import resource_action, type_label


class ResourceDetails(QScrollArea):
    """Show the facts needed to decide whether to use a selected resource."""

    action_requested = Signal(str)

    def __init__(self, resolver, parent=None):
        super().__init__(parent)
        self.resolver = resolver
        self.record = None
        self.setWidgetResizable(True)
        self.setObjectName("resourceDetails")
        panel = QWidget()
        panel.setObjectName("detailPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 19, 18, 18)
        layout.setSpacing(12)
        self.kind = label("", "eyebrow")
        self.title = wrapped("Resource details", "detailTitle")
        self.description = wrapped("", "muted")
        for widget in (self.kind, self.title, self.description):
            layout.addWidget(widget)
        self.facts = QWidget()
        form = QFormLayout(self.facts)
        form.setContentsMargins(0, 8, 0, 8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.values = {}
        for name in (
            "Access",
            "Provider",
            "Release",
            "Measurements",
            "File format",
            "Archive evidence",
        ):
            self.values[name] = wrapped("")
            form.addRow(label(name, "muted"), self.values[name])
        self.action = QPushButton()
        self.action.setObjectName("primary")
        self.action.clicked.connect(self._use_resource)
        layout.addWidget(self.action)
        actions = QHBoxLayout()
        self.source = QPushButton("Open source")
        self.source.clicked.connect(self._open_source)
        self.metadata = QPushButton("Details…")
        self.metadata.setAccessibleName("Technical details")
        self.metadata.clicked.connect(self._show_metadata)
        actions.addWidget(self.source)
        actions.addWidget(self.metadata)
        layout.addLayout(actions)
        layout.addWidget(self.facts)
        layout.addStretch()
        self.setWidget(panel)
        self.show_record(None)

    def show_record(self, record):
        """Refresh facts and actions for the current result."""
        self.record = record
        self.facts.setVisible(record is not None)
        self.metadata.setVisible(record is not None)
        self.source.setVisible(record is not None)
        self.action.hide()
        if record is None:
            self.kind.clear()
            self.title.setText("No matching resources")
            self.description.setText("Try a different search or clear the filters.")
            return
        self.kind.setText(record["type_label"])
        self.title.setText(record["name"])
        self.description.setText(record.get("description", ""))
        facts = {
            "Access": record["access_label"],
            "Provider": record["provider_label"],
            "Release": str(record.get("release") or record.get("version") or "—"),
            "Measurements": ", ".join(map(type_label, record.get("data_type_ids", ()))) or "—",
            "File format": ", ".join(record.get("formats", ())) or "—",
            "Archive evidence": record.get("archive_evidence") or "—",
        }
        for key, text in facts.items():
            self.values[key].setText(text)
        if title := resource_action(record):
            self.action.setText(title)
            self.action.show()
        self.source.setEnabled(
            bool(record.get("url") or record.get("target_url") or record.get("source"))
        )

    def _use_resource(self):
        """Hand the selected resource to the dataset builder."""
        self.action_requested.emit(self.record["id"])

    def _open_source(self):
        """Open an HTTPS or HTTP source in the default browser."""
        record = self.record
        detail = self.resolver(record)
        for address in (detail.get("source_url"), record.get("url"), record.get("target_url")):
            url = QUrl(address or "")
            if url.scheme() in {"http", "https"} and url.host():
                QDesktopServices.openUrl(url)
                return

    def _show_metadata(self):
        """Resolve the full record only when it is requested."""
        show_json(self, self.resolver(self.record))
