"""Browse curated resources and their resolved metadata."""

import json
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from .widgets import TableInspector, json_view, label, wrapped


class CatalogPage(QWidget):
    """Browse curated resources, release notes, and supporting documentation."""

    def __init__(self, catalog, parent=None):
        """Set up the catalog views and wire the resource search controls."""
        super().__init__(parent)
        self.setObjectName("page")
        self.catalog = catalog
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(12)
        layout.addWidget(label("Catalog", "heading"))
        layout.addWidget(
            wrapped(
                "Healthy Brain Network · curated source registry and retrieval metadata", "muted"
            )
        )
        cards = QHBoxLayout()
        self.metrics = {}
        for key, title in (
            ("records", "Resources"),
            ("data_types", "Data types"),
            ("named_file_locators", "Named file locators"),
            ("documented_instruments", "LORIS export names"),
        ):
            card = QFrame()
            card.setObjectName("card")
            content = QVBoxLayout(card)
            content.setContentsMargins(12, 9, 12, 9)
            metric = label("—", "metric")
            content.addWidget(metric)
            content.addWidget(wrapped(title, "muted"))
            self.metrics[key] = metric
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        self.notice = wrapped("", "muted")
        layout.addWidget(self.notice)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        resource_tab = QWidget()
        resource_layout = QVBoxLayout(resource_tab)
        resource_layout.setContentsMargins(10, 10, 10, 10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, IDs, descriptions, URLs…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search catalog resources")
        searchbar = QHBoxLayout()
        searchbar.addWidget(self.search, 1)
        reset = QPushButton("Clear filters")
        reset.clicked.connect(self.reset_filters)
        searchbar.addWidget(reset)
        resource_layout.addLayout(searchbar)
        filters = QGridLayout()
        self.filters = {}
        for i, (field, title) in enumerate(
            (
                ("category", "Category"),
                ("provider", "Provider"),
                ("access", "Access"),
                ("kind", "Kind"),
            )
        ):
            combo = QComboBox()
            combo.setAccessibleName(title)
            self.filters[field] = combo
            filters.addWidget(label(title, "muted"), 0, i)
            filters.addWidget(combo, 1, i)
            combo.currentIndexChanged.connect(self.refresh_results)
        resource_layout.addLayout(filters)
        self.result_count = label("", "muted")
        resource_layout.addWidget(self.result_count)
        self.resources = TableInspector(
            (
                ("name", "Resource"),
                ("category", "Category"),
                ("provider", "Provider"),
                ("access", "Access"),
                ("kind", "Kind"),
                ("verification", "Verification"),
            ),
            resolver=lambda row: self.catalog.resolve(row["id"]),
        )
        resource_layout.addWidget(self.resources, 1)
        self.tabs.addTab(resource_tab, "Resources")
        self.types = TableInspector(
            (
                ("id", "Data type"),
                ("modality", "Modality"),
                ("stage", "Stage"),
                ("grain", "Granularity"),
                ("formats", "Formats"),
            )
        )
        self.tabs.addTab(self.types, "Data types")
        self.releases = TableInspector(
            (
                ("release", "Release"),
                ("portal_table_date", "Portal date"),
                ("notes_source", "Notes source"),
            ),
            resolver=lambda row: {
                **row,
                "source_url": self.catalog.section("sources")[row["notes_source"]],
            },
        )
        self.tabs.addTab(self.releases, "Releases")
        self.sources = TableInspector((("id", "Source ID"), ("url", "URL")))
        self.tabs.addTab(self.sources, "Sources")
        contracts_tab = QWidget()
        contracts_layout = QVBoxLayout(contracts_tab)
        self.section_choice = QComboBox()
        for section in (
            "completeness",
            "source_conflicts",
            "study_metadata",
            "tasks",
            "identity_and_merge",
            "processing_contract",
            "retrieval_policy",
            "phenotype_instrument_reconciliation",
            "routes",
            "access_profiles",
            "smoke_test_record_ids",
        ):
            self.section_choice.addItem(section.replace("_", " ").capitalize(), section)
        self.contracts_json = json_view()
        contracts_layout.addWidget(self.section_choice)
        contracts_layout.addWidget(self.contracts_json, 1)
        self.tabs.addTab(contracts_tab, "Metadata & contracts")
        self.section_choice.currentIndexChanged.connect(self.refresh_section)
        self.search.textChanged.connect(self.refresh_results)
        self.set_catalog(catalog)

    def set_catalog(self, catalog):
        """Replace the catalog and reload the filters and section views."""
        self.catalog = catalog
        for key, widget in self.metrics.items():
            widget.setText(f"{getattr(catalog.summary, key):,}")
        coverage = catalog.section("completeness")
        self.notice.setText(
            f"Catalog {catalog.summary.version} · Offline validation passed. "
            f"File inventory: {coverage['live_inventory'].replace('_', ' ')}; "
            f"variable registry: {coverage['variable_registry'].replace('_', ' ')}; "
            f"live downloads: {coverage['live_downloads'].replace('_', ' ')}."
        )
        for field, combo in self.filters.items():
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("All", None)
                for value in catalog.values(field):
                    combo.addItem(value.replace("_", " "), value)
                # Avoid wide dropdown values imposing a large minimum window width.
                combo.setMinimumContentsLength(8)
                combo.setSizeAdjustPolicy(
                    QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
                )
        with QSignalBlocker(self.search):
            self.search.clear()
        self.refresh_results()
        self.types.set_rows(catalog.section("data_types"))
        self.releases.set_rows(catalog.section("releases"))
        self.sources.set_rows(
            [{"id": key, "url": value} for key, value in catalog.section("sources").items()]
        )
        self.refresh_section()

    def refresh_results(self, *_):
        """Refresh the resource table from the current search and dropdowns."""
        records = self.catalog.search(
            self.search.text(), **{key: combo.currentData() for key, combo in self.filters.items()}
        )
        self.resources.set_rows(records)
        self.result_count.setText(
            f"{len(records):,} of {self.catalog.summary.records:,} source records"
        )

    def reset_filters(self):
        """Clear resource filters and show the full catalog again."""
        with QSignalBlocker(self.search):
            self.search.clear()
        for combo in self.filters.values():
            with QSignalBlocker(combo):
                combo.setCurrentIndex(0)
        self.refresh_results()

    def refresh_section(self, *_):
        """Display the selected catalog section as a table or structured text."""
        self.contracts_json.setPlainText(
            json.dumps(
                self.catalog.section(self.section_choice.currentData()),
                indent=2,
                ensure_ascii=False,
            )
        )
