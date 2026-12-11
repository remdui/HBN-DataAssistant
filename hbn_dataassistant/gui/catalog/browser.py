"""Browse HBN resources by modality, access, and search terms."""

import re

from PySide6.QtCore import QSignalBlocker, QSortFilterProxyModel, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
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
from .presentation import GROUPS, catalog_row, human_label, matches_access, resource_groups
from .reference import CatalogReference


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
        self.setColumnHidden(2, event.size().width() < 500)
        super().resizeEvent(event)

    def set_rows(self, rows):
        """Keep the current resource selected whenever it still matches."""
        current = self.records.record(self.proxy.mapToSource(self.currentIndex()))
        record_id = current["id"] if current else None
        self.records.set_rows(rows)
        first = self.proxy.index(0, 0)
        for i, record in enumerate(rows):
            if record["id"] == record_id:
                first = self.proxy.mapFromSource(self.records.index(i, 0))
                break
        self.setCurrentIndex(first)
        if not first.isValid():
            self.changed.emit(None)

    def _selection(self, current, previous):
        """Publish the complete selected row, independently of sorting."""
        self.changed.emit(self.records.record(self.proxy.mapToSource(current)))


class CatalogPage(QWidget):
    """A search-first view of recordings, measurements, and study resources."""

    action_requested = Signal(str)

    def __init__(self, catalog, resolver, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(14)
        title = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(3)
        heading.addWidget(label("Catalog", "heading"))
        heading.addWidget(wrapped("Find recordings, measurements and assessments.", "muted"))
        title.addLayout(heading, 1)
        reference_button = QPushButton("Reference and updates…")
        title.addWidget(reference_button)
        layout.addLayout(title)
        self.reference = CatalogReference(catalog, self)
        reference_button.clicked.connect(self.reference.show)

        layout.addWidget(self._search_panel())
        self.results = ResourceResults()
        self.details = ResourceDetails(resolver)
        self.details.setMinimumWidth(255)
        self.results.changed.connect(self.details.show_record)
        self.details.action_requested.connect(self.action_requested)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.results)
        splitter.addWidget(self.details)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([650, 330])
        layout.addWidget(splitter, 1)
        self.set_catalog(catalog)

    def _search_panel(self):
        """Group the main search and the optional narrowing controls."""
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        groups = QHBoxLayout()
        groups.setSpacing(5)
        self.group = QButtonGroup(self)
        for i, text in enumerate(GROUPS):
            button = QPushButton(text)
            button.setObjectName("category")
            button.setCheckable(True)
            self.group.addButton(button, i)
            groups.addWidget(button)
        groups.addStretch()
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self._change_group)
        self.data_type = QComboBox()
        self.data_type.setAccessibleName("Data type")
        self.data_type.setMinimumContentsLength(12)
        self.data_type.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.data_type.currentIndexChanged.connect(self.refresh_results)
        groups.addWidget(self.data_type)
        layout.addLayout(groups)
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
            record["id"]: (catalog_row(record, self.types), resource_groups(record, self.types))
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
        self.reference.set_catalog(catalog)
        self.reset_filters()

    def _change_group(self, *_):
        """Offer the subtypes present in the selected data group."""
        group = GROUPS[self.group.checkedId()]
        choices = {
            entry["type_label"]
            for entry, memberships in self.entries.values()
            if group == GROUPS[0] or group in memberships
        }
        with QSignalBlocker(self.data_type):
            self.data_type.clear()
            self.data_type.addItem("Any data type", None)
            for choice in sorted(choices):
                self.data_type.addItem(choice, choice)
        self.refresh_results()

    def refresh_results(self, *_):
        """Filter resources before translating the displayed rows."""
        group = GROUPS[self.group.checkedId()]
        release = self.release.currentData()
        access = self.access.currentData()
        data_type = self.data_type.currentData()
        records = []
        for record in self.catalog.search(
            self.search.text(), provider=self.provider.currentData(), kind=self.kind.currentData()
        ):
            entry, memberships = self.entries[record["id"]]
            if group != GROUPS[0] and group not in memberships:
                continue
            if data_type is not None and entry["type_label"] != data_type:
                continue
            if release is not None and str(record.get("release")) != release:
                continue
            if matches_access(record, access):
                records.append(entry)
        self.results.set_rows(records)
        self.result_count.setText(f"{len(records):,} resources")

    def reset_filters(self):
        """Return to the full catalog without intermediate refreshes."""
        with QSignalBlocker(self.search), QSignalBlocker(self.release), QSignalBlocker(self.access):
            self.search.clear()
            self.release.setCurrentIndex(0)
            self.access.setCurrentIndex(0)
        with QSignalBlocker(self.provider), QSignalBlocker(self.kind):
            self.provider.setCurrentIndex(0)
            self.kind.setCurrentIndex(0)
        self.group.button(0).setChecked(True)
        self._change_group()
