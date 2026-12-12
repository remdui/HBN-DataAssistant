"""Readable resource details. Full catalog metadata is available on request."""

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..widgets import label, show_json, wrapped
from ...core.catalog.assessments import protocol_facts
from ...core.source_policy import has_public_manifest
from ...providers.nemar import published_member
from ...research.storage import format_bytes
from .fields import FieldsDialog
from .presentation import resource_action, type_label


class ResourceDetails(QScrollArea):
    """Show the facts needed to decide whether to use a selected resource."""

    action_requested = Signal(str)
    guide_requested = Signal(str)
    participants_requested = Signal(str)

    def __init__(self, resolver, parent=None, *, field_resolver=None, file_evidence=None,
                 timeline=None, filterable=None):
        super().__init__(parent)
        self.resolver = resolver
        self.timeline = timeline
        self.field_resolver = field_resolver
        self.file_evidence = file_evidence
        self.filterable = filterable
        self.record = None
        self.setWidgetResizable(True)
        self.setObjectName("resourceDetails")
        panel = QWidget()
        panel.setObjectName("detailPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 19, 18, 18)
        layout.setSpacing(12)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.kind = label("", "eyebrow")
        self.title = wrapped("Resource details", "detailTitle")
        self.description = wrapped("", "muted")
        for widget in (self.kind, self.title, self.description):
            layout.addWidget(widget)
        self.facts = QWidget()
        form = QGridLayout(self.facts)
        form.setContentsMargins(0, 8, 0, 8)
        form.setVerticalSpacing(6)
        form.setColumnStretch(1, 1)
        self.values = {}
        self.fact_labels = {}
        for row, name in enumerate((
            "File size",
            "Access",
            "Provider",
            "Release",
            "Dates",
            "Measurements",
            "Fields",
            "File format",
            "Contents",
            "Archive evidence",
            "Assessment protocol",
        )):
            self.values[name] = wrapped("")
            self.fact_labels[name] = label(name, "muted")
            form.addWidget(self.fact_labels[name], row, 0, Qt.AlignmentFlag.AlignTop)
            form.addWidget(self.values[name], row, 1)
        self.action = QPushButton()
        self.action.setObjectName("primary")
        self.action.clicked.connect(self._use_resource)
        layout.addWidget(self.action)
        self.participants = QPushButton("Find participants…")
        self.participants.clicked.connect(self._find_participants)
        layout.addWidget(self.participants)
        self.guide = QPushButton("Documentation and citations")
        self.guide.clicked.connect(self._open_guide)
        layout.addWidget(self.guide)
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
        self.fields_button = QPushButton("Browse fields…")
        self.fields_button.clicked.connect(self._show_fields)
        layout.addWidget(self.fields_button)
        layout.addStretch()
        self.setWidget(panel)
        self.show_record(None)

    def show_record(self, record):
        """Refresh facts and actions for the current result."""
        self.record = record
        self.facts.setVisible(record is not None)
        self.metadata.setVisible(record is not None)
        self.source.setVisible(record is not None)
        self.guide.setVisible(record is not None)
        self.action.hide()
        self.participants.hide()
        self.fields_button.hide()
        if record is None:
            self.kind.clear()
            self.title.setText("No matching resources")
            self.description.setText("Try a different search or clear the filters.")
            return
        self.kind.setText(record["type_label"])
        self.title.setText(record["name"])
        member = published_member(record)
        description = record.get("description", "")
        if member is not None and not member["path"]:
            description = "The published dataset manifest has no copy of this document."
        self.description.setText(description)
        field_sets = self.field_resolver(record["id"]) if self.field_resolver else ()
        if len(field_sets) == 1:
            field_summary = f"{len(field_sets[0].columns):,} recorded"
        elif record["id"] == "pheno_dictionary_r11" and field_sets:
            field_summary = f"{len(field_sets):,} instrument dictionaries"
        elif field_sets:
            field_summary = f"{len(field_sets):,} field lists"
        else:
            field_summary = "No field list recorded"
        self.fields_button.setVisible(bool(field_sets))
        observation = self.file_evidence(record) if self.file_evidence else None
        if observation and observation.get("header_present") is False:
            field_summary = "No column header in the source"
            if count := observation.get("participant_list_rows"):
                field_summary = f"{count:,} participant IDs in a list without a header"
        size, size_note = self._size_fact(observation)
        self.values["File size"].setToolTip(size_note)
        dates = self.timeline(record["id"]) if self.timeline else ()
        date_labels = {
            "HBN data cutoff": "HBN cutoff",
            "HBN release announcement": "HBN announced",
            "NEMAR version published": "NEMAR published",
            "Parent NEMAR version published": "NEMAR parent",
            "Provider file last modified": "File modified",
        }
        dates_text = [f"{date_labels.get(entry.label, entry.label)} · {entry.date}" for entry in dates]
        self.values["Dates"].setToolTip("\n".join(f"{entry.label} · {entry.date}" for entry in dates))
        if observation and observation.get("checked_at"):
            dates_text.append(f"File checked by the app · {observation['checked_at'][:10]}")
        formats = observation.get("formats", {}) if observation else {}
        contents = ", ".join(f"{count:,} {kind.lstrip('.').upper()}" for kind, count in sorted(formats.items()))
        if observation and "unpacked_bytes" in observation:
            scope = "Listed files" if observation["member_scan_complete"] else "Files scanned so far"
            contents += f"\n{scope} · {format_bytes(observation['unpacked_bytes'])} unpacked"
            skipped = observation.get("headers_skipped", 0) + observation.get("header_failures", 0)
            if skipped:
                contents += f"\n{skipped:,} table headers unchecked"
            if headerless := observation.get("headerless_tables"):
                noun = "file starts" if headerless == 1 else "files start"
                contents += f"\n{headerless:,} {noun} with participant IDs"
        protocol = "\n".join(f"{label} · {value}" for label, value in protocol_facts(record))
        for name, value in (("File size", size), ("Contents", contents), ("Assessment protocol", protocol)):
            self.values[name].setVisible(bool(value))
            self.fact_labels[name].setVisible(bool(value))
        facts = {
            "Access": record["access_label"],
            "Provider": record["provider_label"],
            "Release": str(record.get("release") or record.get("version") or "—"),
            "Dates": "\n".join(dates_text) or "No date recorded",
            "Measurements": ", ".join(map(type_label, record.get("data_type_ids", ()))) or "—",
            "Fields": field_summary,
            "File format": ", ".join(record.get("formats", ())) or "—",
            "File size": size,
            "Contents": contents,
            "Archive evidence": record.get("archive_evidence") or "No participant evidence in this installation",
            "Assessment protocol": protocol,
        }
        for key, text in facts.items():
            self.values[key].setText(text)
        if title := resource_action(record):
            self.action.setText(title)
            self.action.show()
        if record.get("archive_evidence") or (self.filterable and self.filterable(record)):
            self.participants.setText("Find participants…")
            self.participants.show()
        elif has_public_manifest(record):
            self.participants.setText("Check participant availability…")
            self.participants.show()
        self.source.setEnabled(
            bool(record.get("url") or record.get("target_url") or record.get("source"))
        )

    @staticmethod
    def _size_fact(observation):
        if not observation:
            return "", ""
        size = format_bytes(observation["size_bytes"])
        if observation.get("evidence") == "git_annex":
            size += f" · {observation['known_files']:,} of {observation['git_files']:,} listed files"
            source = "Git files and annex keys" if observation.get("regular_sizes") else "Git annex keys"
            note = f"From {source} at revision {observation['commit'][:12]}"
            if observation["submodules"]:
                note += ". Submodule contents are separate."
        elif observation.get("sha256"):
            note = "Measured from the download"
        elif observation.get("evidence") == "http_archive_directory":
            note = "Verified from the provider's ZIP byte ranges"
        else:
            note = "Reported by the provider"
        if observed := observation.get("checked_at"):
            note += f" · {observed[:10]}"
        return size, note

    def _use_resource(self):
        """Hand the selected resource to the dataset builder."""
        self.action_requested.emit(self.record["id"])

    def _find_participants(self):
        self.participants_requested.emit(self.record["id"])

    def _open_guide(self):
        """Open the research notes for the exact resource selected."""
        self.guide_requested.emit(self.record["id"])

    def _show_fields(self):
        """Browse published and observed field names for the current resource."""
        groups = self.field_resolver(self.record["id"]) if self.field_resolver else ()
        FieldsDialog(self.record, groups, self).exec()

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
