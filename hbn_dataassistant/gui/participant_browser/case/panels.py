"""Show measurements, files already on disk, and HBN's source evidence."""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLineEdit, QListWidget, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QTableView, QVBoxLayout, QWidget,
)

from ....core.identity import entities
from ....core.source_policy import PUBLIC_ACCESS
from ...catalog.presentation import human_label, resource_access_label, resource_action, type_label
from ...models import RecordTableModel
from ...widgets import label, wrapped


def _table(columns, widths):
    """Build a compact read-only table with a resizable last column."""
    view = QTableView()
    model = RecordTableModel(columns, view)
    view.setModel(model)
    view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
    view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(28)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    view.horizontalHeader().setStretchLastSection(True)
    for index, width in enumerate(widths):
        view.setColumnWidth(index, width)
    return view, model


def _show_folder(parent, path):
    """Open the containing directory through the operating system."""
    path = Path(path)
    if not path.exists():
        QMessageBox.information(parent, "File unavailable", "This item is no longer at its recorded location.")
        return
    folder = path if path.is_dir() else path.parent
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
        QMessageBox.information(parent, "Could not open folder", str(folder))


def _folder_row(button, description=None):
    row = QHBoxLayout()
    if description is not None:
        row.addWidget(description, 1)
    else:
        row.addStretch()
    row.addWidget(button)
    return row


class MeasurementsPanel(QWidget):
    """Inspect one observation at a time, including fields in very wide tables."""

    def __init__(self):
        super().__init__()
        self.tables = ()
        outer = QHBoxLayout(self)
        sources = QVBoxLayout()
        sources.addWidget(label("Tables", "subheading"))
        self.sources = QListWidget()
        self.sources.setAccessibleName("Participant measurement tables")
        self.sources.setMinimumWidth(225)
        self.sources.setMaximumWidth(300)
        self.sources.currentRowChanged.connect(self._select)
        sources.addWidget(self.sources, 1)
        outer.addLayout(sources)
        details = QVBoxLayout()
        self.title = wrapped("", "subheading")
        details.addWidget(self.title)
        self.caption = wrapped("", "muted")
        details.addWidget(self.caption)
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search fields or values")
        self.search.setAccessibleName("Search participant fields or values")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._show_row)
        controls.addWidget(self.search, 1)
        self.row_label = label("Observation")
        controls.addWidget(self.row_label)
        self.row = QSpinBox()
        self.row.setAccessibleName("Observation number")
        self.row.valueChanged.connect(self._show_row)
        controls.addWidget(self.row)
        details.addLayout(controls)
        self.grid, self.model = _table((("field", "Field"), ("value", "Value")), (250,))
        self.grid.setAccessibleName("Participant observation")
        self.grid.doubleClicked.connect(self._view_value)
        details.addWidget(self.grid, 1)
        self.folder = QPushButton("Open containing folder")
        self.folder.clicked.connect(self._open_source)
        details.addLayout(_folder_row(self.folder))
        outer.addLayout(details, 1)

    def set_case(self, case):
        """Show the available source tables in their original observation order."""
        self.tables = case.tables
        self.sources.clear()
        for item in self.tables:
            self.sources.addItem(item.name)
            self.sources.item(self.sources.count() - 1).setToolTip(
                " · ".join(filter(None, (item.name, item.origin, item.version)))
            )
        self.sources.setCurrentRow(0)
        self._select(self.sources.currentRow())

    def _selected(self):
        index = self.sources.currentRow()
        return self.tables[index] if 0 <= index < len(self.tables) else None

    def _select(self, _index):
        item = self._selected()
        if item is None:
            self.title.setText("No measurement rows on this computer")
            self.caption.setText("Check HBN sources for public tables or access requirements.")
            self.row_label.hide()
            self.row.hide()
            self.search.setEnabled(False)
            self.folder.hide()
            self.model.set_rows([])
            return
        count = len(item.table.rows)
        self.title.setText(item.name)
        self.caption.setText(" · ".join(filter(None, (item.origin, item.version or None, f"{count:,} rows"))))
        self.search.setEnabled(True)
        self.row_label.setVisible(count > 1)
        self.row.setVisible(count > 1)
        self.row.setRange(1, count)
        self.row.setValue(1)
        self.row.setSuffix(f" of {count:,}")
        self.folder.setVisible(item.path is not None)
        self._show_row()

    def _show_row(self):
        item = self._selected()
        if item is None or not 1 <= self.row.value() <= len(item.table.rows):
            return
        row = item.table.rows[self.row.value() - 1]
        terms = self.search.text().casefold().split()
        self.model.set_rows([
            {"field": field, "value": "—" if row.get(field) is None else row[field]}
            for field in item.table.columns if field != "participant_id"
            and all(term in f"{field} {row.get(field, '')}".casefold() for term in terms)
        ])

    def _open_source(self):
        if (item := self._selected()) and item.path:
            _show_folder(self, item.path)

    def _view_value(self, index):
        if (row := self.model.record(index)) is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Measurement value")
        dialog.resize(585, 330)
        layout = QVBoxLayout(dialog)
        heading = wrapped(row["field"], "subheading")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(heading)
        value = QPlainTextEdit(str(row["value"]))
        value.setAccessibleName("Measurement value")
        value.setReadOnly(True)
        layout.addWidget(value, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()


class FilesPanel(QWidget):
    """Show participant-linked paths and the downloads or exports that contain them."""

    inspect_archive = Signal(object)

    def __init__(self, records):
        super().__init__()
        self.records = records
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search local files by name, source, or session")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.rows = []
        layout.addWidget(self.search)
        self.files, self.file_model = _table(
            (("name", "File"), ("source", "Resource"), ("session", "Session"), ("evidence", "Matched by")),
            (280, 270, 75),
        )
        self.files.setAccessibleName("Participant files on disk")
        layout.addWidget(self.files, 2)
        self.path = wrapped("", "muted")
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.file_folder = QPushButton("Open containing folder")
        self.file_folder.clicked.connect(lambda: self._open(self.files, self.file_model))
        self.archive_button = QPushButton("View archive contents…")
        self.archive_button.clicked.connect(self._inspect)
        actions = _folder_row(self.file_folder, self.path)
        actions.insertWidget(1, self.archive_button)
        layout.addLayout(actions)
        self.files.selectionModel().selectionChanged.connect(self._file_changed)
        layout.addWidget(label("Downloads and exports", "subheading"))
        self.packages, self.package_model = _table(
            (("name", "Name"), ("kind", "Type"), ("path", "Location")), (265, 100),
        )
        self.packages.setAccessibleName("Downloads and exports containing the participant")
        layout.addWidget(self.packages, 1)
        self.package_folder = QPushButton("Open package location")
        self.package_folder.clicked.connect(lambda: self._open(self.packages, self.package_model))
        self.packages.selectionModel().selectionChanged.connect(self._package_changed)
        layout.addLayout(_folder_row(self.package_folder))

    def set_case(self, case):
        """Show only local items linked by recorded evidence."""
        self.rows = [
            {"name": file.path.name, "source": self.records.get(file.record_id, {}).get("name", file.record_id),
             "session": entities(file.member or file.relative_path).get("ses"), "path": file.path,
             "evidence": "File or folder name" if file.evidence == "Participant in path" else file.evidence,
             "member": file.member, "archive": file.is_archive}
            for file in case.files
        ]
        self._filter()
        self.package_model.set_rows([
            {"name": item.name, "kind": item.kind, "path": item.path} for item in case.packages
        ])
        if case.packages:
            self.packages.selectRow(0)
        self._package_changed()

    def _filter(self):
        terms = self.search.text().casefold().split()
        matches = [row for row in self.rows if all(
            word in " ".join(str(value) for value in row.values()).casefold() for word in terms
        )]
        self.file_model.set_rows(matches)
        if matches:
            self.files.selectRow(0)
        self._file_changed()

    def _file_changed(self):
        row = self.file_model.record(self.files.currentIndex())
        self.file_folder.setEnabled(bool(row))
        self.archive_button.setVisible(bool(row and row["archive"]))
        self.path.setText((row["member"] or str(row["path"])) if row else "No matching local files.")
        self.path.setToolTip(str(row["path"]) if row else "")

    def _package_changed(self):
        self.package_folder.setEnabled(bool(self.package_model.record(self.packages.currentIndex())))

    def _inspect(self):
        if row := self.file_model.record(self.files.currentIndex()):
            self.inspect_archive.emit(row["path"])

    def _open(self, view, model):
        if row := model.record(view.currentIndex()):
            _show_folder(self, row["path"])


def _evidence_label(row):
    """Show the difference between recorded measurements and reported coverage."""
    state = row["state"]
    if state == "reported_available":
        return "Reported by HBN"
    return {
        "metadata_table": "Participant metadata",
        "public_table_row": "Participant row",
        "release_archive": "Archive listed",
        "archive_member": "File in archive",
        "manifest_path": "File listed",
        "public_listing": "Participant listed",
    }.get(row["evidence"], human_label(row["evidence"]))


class SourcesPanel(QWidget):
    """Group published evidence by resource and offer its next available action."""

    def __init__(self, records):
        super().__init__()
        self.records = records
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped(
            "These sources have evidence for this participant. An HBN report or archive listing may cover only part of a resource."
        ))
        self.grid, self.model = _table(
            (("name", "HBN resource"), ("access_label", "Access"), ("local_label", "On this computer")),
            (340, 210),
        )
        self.grid.setAccessibleName("HBN resources for this participant")
        layout.addWidget(self.grid, 2)
        self.details, self.detail_model = _table(
            (("path", "Listed file"), ("measurement", "Measurement"), ("version", "Version"), ("label", "Evidence")),
            (270, 165, 100),
        )
        self.details.setAccessibleName("Evidence for the selected HBN resource")
        layout.addWidget(self.details, 2)
        actions = QHBoxLayout()
        self.catalog = QPushButton("View in Catalog")
        self.load = QPushButton("Load public table…")
        self.download = QPushButton("Review download…")
        actions.addWidget(self.catalog)
        actions.addWidget(self.load)
        actions.addStretch()
        actions.addWidget(self.download)
        layout.addLayout(actions)
        self.grid.selectionModel().selectionChanged.connect(self._select)
        self.details.selectionModel().selectionChanged.connect(self._download_action)

    def set_case(self, case):
        """Refresh the list after loading a public table."""
        self.model.set_rows([
            {**source, "access_label": resource_access_label(self.records[source["record_id"]])
             if source["record_id"] in self.records else "",
             "local_label": "Local records" if source["local"] else ""}
            for source in case.sources
        ])
        if case.sources:
            self.grid.selectRow(0)
        self._select()

    def selected(self):
        """Return the source selected in the top table."""
        return self.model.record(self.grid.currentIndex())

    def selected_archive(self):
        """Return the path when the highlighted row is an exact public archive."""
        source = self.selected() or {}
        row = self.detail_model.record(self.details.currentIndex()) or {}
        if (source.get("access") in PUBLIC_ACCESS and row.get("evidence") == "manifest_path"
                and row.get("role") == "archive"):
            return row["path"]
        return None

    def _select(self):
        source = self.selected() or {}
        self.detail_model.set_rows([
            {**row, "path": row["path"] or "Provider listing",
             "measurement": type_label(row["measurement"]) if row["measurement"] else "",
             "label": _evidence_label(row)}
            for row in source.get("evidence", ())
        ])
        record = self.records.get(source.get("record_id"))
        self.catalog.setEnabled(bool(record))
        self.load.setEnabled(bool(source.get("can_load_values")))
        self._download_action()

    def _download_action(self):
        record = self.records.get((self.selected() or {}).get("record_id"))
        action = resource_action(record) if record else ""
        self.download.setEnabled(bool(action))
        if self.selected_archive():
            action = "Review this archive…"
        self.download.setText(action if action.startswith(("View access", "Review this")) else "Review download…")
