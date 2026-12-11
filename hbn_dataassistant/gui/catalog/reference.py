"""Secondary catalog reference and update tools."""

import json

from PySide6.QtWidgets import QComboBox, QDialog, QTabWidget, QVBoxLayout, QWidget

from ..widgets import TableInspector, json_view


class CatalogReference(QDialog):
    """Keep reference tables and maintenance available beside the browser."""

    def __init__(self, catalog, parent=None):
        super().__init__(parent)
        self.catalog = catalog
        self.setWindowTitle("Catalog reference")
        self.resize(1050, 670)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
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
        self.tabs.addTab(contracts_tab, "Technical notes")
        self.section_choice.currentIndexChanged.connect(self.refresh_section)
        self.set_catalog(catalog)

    def set_catalog(self, catalog):
        """Refresh reference material after a catalog change."""
        self.catalog = catalog
        self.types.set_rows(catalog.section("data_types"))
        self.releases.set_rows(catalog.section("releases"))
        self.sources.set_rows(
            [{"id": key, "url": value} for key, value in catalog.section("sources").items()]
        )
        self.refresh_section()

    def refresh_section(self, *_):
        """Display the selected catalog section as a table or structured text."""
        self.contracts_json.setPlainText(
            json.dumps(
                self.catalog.section(self.section_choice.currentData()),
                indent=2,
                ensure_ascii=False,
            )
        )
