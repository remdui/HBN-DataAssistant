"""Browse HBN resources by modality, access, and search terms."""

import re

from PySide6.QtCore import QSignalBlocker, QSortFilterProxyModel, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..models import RecordTableModel
from ..widgets import label, wrapped
from .details import ResourceDetails
from .presentation import catalog_row, human_label, matches_access
from .taxonomy import matches_query, resource_topics, topic_matches
from .topics import TopicTree
from .reference import CatalogReference
from ...participant_archive.service import observed_resource_labels


class ResourceOrder(QSortFilterProxyModel):
    """Sort numbered release names in reading order."""

    def lessThan(self, left, right):
        def key(index):
            parts = re.split(r"([0-9]+)", index.data().casefold())
            return tuple(int(part) if i % 2 else part for i, part in enumerate(parts))

        return key(left) < key(right)


class ResourceResults(QTableView):
    """Show only the columns needed to scan a list of resources."""

    changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.records = RecordTableModel(
            (("name", "Resource"), ("type_label", "Data type"), ("access_label", "Access")), self
        )
        self.proxy = ResourceOrder(self)
        self.proxy.setSourceModel(self.records)
        self.proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.setModel(self.proxy)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(38)
        self.setShowGrid(False)
        self.setWordWrap(False)
        header = self.horizontalHeader()
        header.setMinimumSectionSize(76)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.resizeSection(1, 142)
        header.resizeSection(2, 148)
        self.selectionModel().currentRowChanged.connect(self._selection)

    def resizeEvent(self, event):
        """Give names more space in narrow windows. Access remains in the details."""
        self.setColumnHidden(1, event.size().width() < 325)
        self.setColumnHidden(2, event.size().width() < 500)
        super().resizeEvent(event)
        self.scrollTo(self.currentIndex())

    def set_rows(self, rows):
        """Keep the current resource selected whenever it still matches."""
        current = self.records.record(self.proxy.mapToSource(self.currentIndex()))
        record_id = current["id"] if current else None
        self.records.set_rows(rows)
        selected = self.proxy.index(0, 0)
        for i, record in enumerate(rows):
            if record["id"] == record_id:
                selected = self.proxy.mapFromSource(self.records.index(i, 0))
                break
        self.setCurrentIndex(selected)
        if selected.isValid():
            self.scrollTo(selected)
        else:
            self.changed.emit(None)

    def select_resource(self, record_id):
        """Highlight a resource that is already present in these results."""
        for index in range(self.proxy.rowCount()):
            row = self.proxy.index(index, 0)
            if self.records.record(self.proxy.mapToSource(row))["id"] == record_id:
                self.setCurrentIndex(row)
                self.scrollTo(row)
                return True
        return False

    def _selection(self, current, previous):
        """Publish the complete selected row, independently of sorting."""
        self.changed.emit(self.records.record(self.proxy.mapToSource(current)))


class CatalogPage(QWidget):
    """A search-first view of recordings, measurements, and study resources."""

    action_requested = Signal(str)
    guide_requested = Signal(str)
    participants_requested = Signal(str)

    def __init__(self, catalog, resolver, parent=None, *, field_resolver=None, file_evidence=None, timeline=None,
                 filterable=None, browse=None, developer_mode=False):
        super().__init__(parent)
        self.archive_coverage = {}
        self.browse = browse
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(14)
        title = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(3)
        heading.addWidget(label("Catalog", "heading"))
        heading.addWidget(wrapped("Find recordings, measurements and assessments.", "muted"))
        title.addLayout(heading, 1)
        reference_button = QPushButton("Catalog reference…" if not developer_mode else "Catalog maintenance…")
        title.addWidget(reference_button)
        layout.addLayout(title)
        self.reference = CatalogReference(catalog, self)
        reference_button.clicked.connect(self.reference.show)

        layout.addWidget(self._search_panel())
        self.results = ResourceResults()
        self.details = ResourceDetails(
            resolver, field_resolver=field_resolver, file_evidence=file_evidence, timeline=timeline,
            filterable=filterable,
        )
        self.details.setMinimumWidth(255)
        self.results.changed.connect(self.details.show_record)
        self.details.action_requested.connect(self.action_requested)
        self.details.guide_requested.connect(self.guide_requested)
        self.details.participants_requested.connect(self.participants_requested)
        body = QHBoxLayout()
        body.setSpacing(12)
        self.topics = TopicTree()
        self.topics.setMinimumWidth(195)
        self.topics.setMaximumWidth(228)
        self.topics.changed.connect(self.refresh_results)
        body.addWidget(self.topics, 1)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.results)
        splitter.addWidget(self.details)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([650, 330])
        body.addWidget(splitter, 4)
        layout.addLayout(body, 1)
        self.set_catalog(catalog)

    def _search_panel(self):
        """Group the main search and the optional narrowing controls."""
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setAccessibleName("Search catalog")
        self.search.setPlaceholderText("Search resources")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_results)
        tools.addWidget(self.search, 1)
        self.release = QComboBox()
        self.release.setAccessibleName("Release")
        self.release.currentIndexChanged.connect(self.refresh_results)
        tools.addWidget(self.release)
        self.access = QComboBox()
        self.access.setAccessibleName("Access")
        for text, value in (
            ("Any access", None),
            ("Public", "public"),
            ("Other access terms", "restricted"),
        ):
            self.access.addItem(text, value)
        self.access.currentIndexChanged.connect(self.refresh_results)
        tools.addWidget(self.access)
        more = QPushButton("More filters")
        more.setCheckable(True)
        tools.addWidget(more)
        clear = QPushButton("Reset")
        clear.clicked.connect(self.reset_filters)
        tools.addWidget(clear)
        layout.addLayout(tools)
        self.extra_filters = QWidget()
        extra = QHBoxLayout(self.extra_filters)
        extra.setContentsMargins(0, 0, 0, 0)
        self.provider = self._combo("Provider", extra)
        self.kind = self._combo("Resource format", extra)
        self.observed = QCheckBox("Observed in participant archive")
        self.observed.setEnabled(False)
        self.observed.toggled.connect(self.refresh_results)
        extra.addWidget(self.observed)
        extra.addStretch(1)
        self.extra_filters.hide()
        more.toggled.connect(self.extra_filters.setVisible)
        layout.addWidget(self.extra_filters)
        self.result_count = label("", "muted")
        layout.addWidget(self.result_count)
        return panel

    def _combo(self, title, layout):
        """Create a labelled secondary filter with an accessible name."""
        combo = QComboBox()
        combo.setAccessibleName(title)
        combo.currentIndexChanged.connect(self.refresh_results)
        layout.addWidget(label(title, "muted"))
        layout.addWidget(combo)
        return combo

    def set_catalog(self, catalog):
        """Update catalog metadata without leaving the browser."""
        self.catalog = catalog
        self.types = {row["id"]: row for row in catalog.section("data_types")}
        self.entries = {
            record["id"]: (catalog_row(record, self.types), resource_topics(record, self.types))
            for record in catalog.search()
        }
        with QSignalBlocker(self.release):
            self.release.clear()
            self.release.addItem("Any release", None)
            for row in reversed(catalog.section("releases")):
                self.release.addItem(f"Release {row['release']}", str(row["release"]))
        for field, combo in (("provider", self.provider), ("kind", self.kind)):
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("Any", None)
                for value in catalog.values(field):
                    combo.addItem(
                        value.upper() if field == "provider" else human_label(value), value
                    )
        self._refresh_topics()
        self.reference.set_catalog(catalog)
        self.reset_filters()

    def refresh_results(self, *_):
        """Filter resources before translating the displayed rows."""
        path = self.topics.current_path()
        release = self.release.currentData()
        access = self.access.currentData()
        records = []
        for record in (self.browse or self.catalog.search)(
            provider=self.provider.currentData(), kind=self.kind.currentData(), release=release,
        ):
            entry, memberships = self.entries[record["id"]]
            evidence = self.archive_coverage.get(record["id"])
            if self.observed.isChecked() and evidence is None:
                continue
            if not topic_matches(path, memberships) or not matches_query(
                entry, memberships, self.search.text()
            ):
                continue
            if matches_access(record, access):
                records.append({**entry, "archive_evidence": evidence})
        self.results.set_rows(records)
        count = f"{len(records):,} {'resource' if len(records) == 1 else 'resources'}"
        if self.observed.isChecked():
            count += " · With participant evidence"
        self.result_count.setText(count)

    def _refresh_topics(self):
        path = self.topics.current_path()
        with QSignalBlocker(self.topics):
            self.topics.set_topics(
                topic for record in (self.browse or self.catalog.search)()
                for topic in self.entries[record["id"]][1]
            )
            if path:
                self.topics.select_topic(path)

    def refresh_visibility(self):
        """Apply changes to access or import status to the resource groups and rows."""
        self._refresh_topics()
        self.refresh_results()

    def reset_filters(self):
        """Return to the full catalog without intermediate refreshes."""
        with QSignalBlocker(self.search), QSignalBlocker(self.release), QSignalBlocker(self.access):
            self.search.clear()
            self.release.setCurrentIndex(0)
            self.access.setCurrentIndex(0)
        with (
            QSignalBlocker(self.provider),
            QSignalBlocker(self.kind),
            QSignalBlocker(self.observed),
        ):
            self.provider.setCurrentIndex(0)
            self.kind.setCurrentIndex(0)
            self.observed.setChecked(False)
        with QSignalBlocker(self.topics):
            self.topics.select_all()
        self.refresh_results()

    def show_resource(self, record_id):
        """Show a linked resource alongside the other data in its group."""
        if record_id not in self.entries:
            return
        if self.topics.current_path() and self.results.select_resource(record_id):
            return
        if not self.results.select_resource(record_id):
            self.reset_filters()
        _, memberships = self.entries[record_id]
        if memberships:
            self.topics.select_topic(memberships[0])
        self.results.select_resource(record_id)

    def set_archive_coverage(self, coverage):
        """Let the catalog narrow resources to sources with observed participant evidence."""
        self.archive_coverage = observed_resource_labels(coverage)
        self.observed.setEnabled(bool(self.archive_coverage))
        self.refresh_results()
