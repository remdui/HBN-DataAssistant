"""Main window and GUI composition root; delegates use cases to Application."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from .. import __version__
from ..core.catalog import CatalogError
from ..core.settings import SettingsError
from ..project_info import APP_NAME
from .about import AboutDialog
from .catalog.browser import CatalogPage
from .catalog.presentation import resource_action
from .settings_page import SettingsPage
from .provider_access import ProviderAccess
from .updates_page import UpdatesPage
from .participant_browser.page import ParticipantsPage
from .dataset_builder.page import ResearchPage
from .documentation import DocumentationPage
from .theme import apply_theme
from .widgets import label, wrapped


class MainWindow(QMainWindow):
    """Coordinate the catalog, participant explorer, dataset builder, and settings."""

    PAGES = {"catalog": 0, "participants": 1, "dataset": 2, "settings": 3, "documentation": 4}

    def __init__(self, application, *, developer_mode=None):
        """Assemble the desktop interface around the shared application services."""
        super().__init__()
        self.application = application
        self.pending_download = None
        if developer_mode is not None:
            application.developer_mode = developer_mode
        developer_mode = self.developer_mode = application.developer_mode
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 860)
        self.setMinimumSize(920, 640)
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()
        self.catalog_page = CatalogPage(
            application.catalog,
            resolver=lambda row: self.application.resolve(row["id"]),
            field_resolver=lambda rid: self.application.field_inventory.for_resource(rid),
            file_evidence=lambda row: self.application.file_audit.catalog_observation(row),
            timeline=lambda rid: self.application.guide.timeline(rid),
            filterable=self._has_filter_table,
            browse=application.browse_resources,
            developer_mode=developer_mode,
        )
        self.provider_access = ProviderAccess(application)
        self.settings_page = SettingsPage(
            application.settings, application.store.path, provider_access=self.provider_access,
            developer_mode=developer_mode,
        )
        self.updates_page = UpdatesPage(application) if developer_mode else None
        self.documentation = DocumentationPage(
            application.guide, field_resolver=lambda rid: self.application.field_inventory.for_resource(rid),
            browse=application.browse_resources,
        )
        self.participants_page = ParticipantsPage(application, developer_mode=developer_mode)
        self.catalog_page.set_archive_coverage(self.participants_page.report.get("coverage", ()))
        self.research_page = ResearchPage(application)
        self.provider_access.changed.connect(self.research_page.refresh_access)
        self.provider_access.changed.connect(self.catalog_page.refresh_visibility)
        data_page = self.research_page.data_page
        for signal in (data_page.changed, data_page.inputs_added):
            signal.connect(self.catalog_page.refresh_visibility)
            signal.connect(self.provider_access.refresh)
            signal.connect(self.research_page.refresh_access)
        data_page.changed.connect(self.participants_page.refresh_local)
        data_page.inputs_added.connect(lambda: self.participants_page.refresh_local(invalidate=False))
        data_page.find_participants_requested.connect(self.find_download_participants)
        self.research_page.data_page.nitrc_requested.connect(self.sign_in_for_download)
        self.provider_access.import_requested.connect(self.import_loris)
        QTimer.singleShot(0, lambda: self.provider_access.start(application.nitrc.restore))
        if self.updates_page is not None:
            self.catalog_page.reference.tabs.addTab(self.updates_page, "Updates")
            self.updates_page.busy_changed.connect(self._refresh_operation_controls)
            self.updates_page.snapshot_changed.connect(self.snapshot_changed)
        self.catalog_page.action_requested.connect(self.open_resource)
        self.catalog_page.guide_requested.connect(self.open_resource_guide)
        self.catalog_page.participants_requested.connect(self.find_resource_participants)
        self.documentation.navigate.connect(self.open_page)
        self.documentation.catalog_requested.connect(self.open_catalog_record)
        self.documentation.download_requested.connect(self.open_resource)
        self.participants_page.help_requested.connect(self.open_guide_topic)
        self.participants_page.access_requested.connect(self.open_resource)
        self.participants_page.catalog_requested.connect(self.open_catalog_record)
        self.research_page.help_requested.connect(self.open_guide_topic)
        self.participants_page.busy_changed.connect(self._refresh_operation_controls)
        self.research_page.busy_changed.connect(self._refresh_operation_controls)
        self.participants_page.index_changed.connect(self.index_changed)
        self.participants_page.use_requested.connect(self.open_cohort)
        self.participants_page.case_requested.connect(self.open_case_study)
        self.stack.addWidget(self.catalog_page)
        self.stack.addWidget(self.participants_page)
        self.stack.addWidget(self.research_page)
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setWidget(self.settings_page)
        self.stack.addWidget(settings_scroll)
        self.stack.addWidget(self.documentation)
        layout.addWidget(self._navigation())
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.settings_page.save_requested.connect(self.apply_settings)
        self.settings_page.reload_requested.connect(self.reload_catalog)
        self.update_status()
        if self.updates_page is not None and application.settings.check_on_startup:
            self.catalog_page.reference.tabs.setCurrentWidget(self.updates_page)
            self.catalog_page.reference.show()
            QTimer.singleShot(0, self.updates_page.check)

    def _navigation(self):
        """Keep study tools and research guidance within reach."""
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(184)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(14, 24, 14, 18)
        navigation.setSpacing(7)
        navigation.addWidget(label("HBN", "brand"))
        navigation.addWidget(label("DataAssistant", "brandSubtitle"))
        navigation.addSpacing(25)
        self.nav_group = QButtonGroup(self)
        for key, name in (
            ("catalog", "Catalog"), ("participants", "Participants"),
            ("dataset", "Dataset builder"), ("documentation", "Documentation"), ("settings", "Settings"),
        ):
            button = QPushButton(name)
            button.setObjectName("nav")
            button.setCheckable(True)
            self.nav_group.addButton(button, self.PAGES[key])
            navigation.addWidget(button)
        self.nav_group.button(0).setChecked(True)
        self.nav_group.idClicked.connect(self._show_page)
        navigation.addStretch()
        self.downloads_button = QPushButton("Downloads")
        self.downloads_button.setObjectName("nav")
        self.downloads_button.clicked.connect(self.research_page.download_manager.show_manager)
        self.research_page.downloads.counts_changed.connect(self.downloads_changed)
        navigation.addWidget(self.downloads_button)
        self.about_button = QPushButton("About")
        self.about_button.setObjectName("nav")
        self.about_button.clicked.connect(self.open_about)
        navigation.addWidget(self.about_button)
        return sidebar

    def open_about(self):
        """Show project information without leaving the current workspace page."""
        AboutDialog(self.application.catalog.summary.version, self).exec()

    def _show_page(self, index):
        """Refresh catalog evidence and provider status on navigation."""
        if index == 0:
            details = self.catalog_page.details
            details.show_record(details.record)
        if index == 3:
            self.provider_access.refresh()
        self.stack.setCurrentIndex(index)

    def open_page(self, key):
        """Route a guide action to its workspace page."""
        if key in self.PAGES:
            self.nav_group.button(self.PAGES[key]).click()

    def open_catalog_record(self, record_id):
        """Return to the exact resource from its documentation."""
        self.open_page("catalog")
        self.catalog_page.show_resource(record_id)

    def _has_filter_table(self, record):
        return self.application.archive.field_tables.supports(record) or any(
            item.record_id == record["id"] and item.kind != "files"
            for item in self.application.workspace.inputs()
        )

    def find_resource_participants(self, record_id):
        """Start a field search or require evidence from the selected resource."""
        if self.participants_page.busy:
            return
        self.pending_download = None
        self.open_page("participants")
        record = self.application.catalog.get(record_id)
        if self._has_filter_table(record):
            self.participants_page.find_field(record_id=record_id)
        else:
            self.participants_page.add_resource_requirement(record_id)

    def find_download_participants(self, record_id, file_choice, destination):
        """Start a filtered participant search and keep the download choices."""
        self.pending_download = record_id, file_choice, destination
        self.open_page("participants")
        self.participants_page.add_resource_requirement(record_id)

    def open_resource_guide(self, record_id):
        """Read a catalog resource's sources and citations inside the app."""
        self.documentation.open_resource(record_id)
        self.open_page("documentation")

    def open_guide_topic(self, key):
        """Open context-sensitive help without losing study selections."""
        self.documentation.open_topic(key)
        self.open_page("documentation")

    def open_resource(self, record_id):
        """Open a browser result in its existing download or local import form."""
        if self.research_page.busy or self.participants_page.busy or self._maintenance_busy():
            return
        record = self.application.catalog.get(record_id)
        if not resource_action(record):
            return
        self.pending_download = None
        self.nav_group.button(2).click()
        self.research_page.tabs.setCurrentWidget(self.research_page.data_page)
        page = self.research_page.data_page
        page.download(record_id=record_id)

    def sign_in_for_download(self):
        """Use the same in-app NITRC sign-in for a selected catalog release."""
        self.provider_access.sign_in()

    def open_cohort(self, cohort):
        """Bring the selected participants back to the requested download source."""
        pending, self.pending_download = self.pending_download, None
        self.open_case_study(cohort)
        page = self.research_page.data_page
        if pending is None:
            page.download()
        else:
            record_id, file_choice, destination = pending
            page.download(record_id=record_id, file_choice=file_choice, destination=destination)

    def open_case_study(self, cohort, record_id=None, archive=None):
        """Open a scoped study or review a specific source for that participant."""
        self.open_page("dataset")
        self.research_page.set_cohort(cohort)
        if archive is not None:
            self.research_page.data_page.download(record_id=record_id, archive=archive)
        elif record_id is not None:
            self.research_page.data_page.download(record_id=record_id)

    def import_loris(self):
        self.nav_group.button(2).click()
        self.research_page.tabs.setCurrentWidget(self.research_page.data_page)
        self.research_page.data_page.add(loris=True)

    def update_status(self):
        """Keep snapshot identifiers available in the status bar tooltip."""
        self.statusBar().showMessage("Local workspace")
        self.statusBar().setToolTip(
            f"Catalog {self.application.catalog.summary.version} · "
            f"Snapshot {self.application.repository.active[:12]}"
        )

    def downloads_changed(self, active, queued):
        """Show active and waiting downloads from any workspace page."""
        count = active + queued
        self.downloads_button.setText(f"Downloads ({count})" if count else "Downloads")
        self.downloads_button.setToolTip(f"{active} active · {queued} queued" if count else "")
        self._refresh_operation_controls()

    def _refresh_operation_controls(self):
        """Keep workspace changes guarded while leaving browsing available."""
        maintenance = self._maintenance_busy()
        participants = self.participants_page.busy
        research = self.research_page.busy
        downloads = self.research_page.downloads.busy
        self.settings_page.setEnabled(not (maintenance or participants or research or downloads))
        self.participants_page.setEnabled(not (maintenance or research))
        self.research_page.setEnabled(not (maintenance or participants))
        self.research_page.download_manager.add.setEnabled(not (maintenance or participants or research))
        if self.updates_page is not None:
            self.updates_page.setEnabled(not (participants or research or downloads))

    def _maintenance_busy(self):
        return self.updates_page is not None and self.updates_page.busy

    def _refresh_maintenance(self):
        if self.updates_page is not None:
            self.updates_page.refresh()

    def index_changed(self):
        """Refresh the status after the participant index changes."""
        self._refresh_maintenance()
        self.catalog_page.set_archive_coverage(self.participants_page.report.get("coverage", ()))
        self.update_status()

    def snapshot_changed(self):
        """Refresh participant coverage after a catalog snapshot change."""
        self.participants_page.refresh()
        self.catalog_page.refresh_results()
        self.update_status()

    def apply_settings(self, settings):
        """Apply edits and refresh the views that depend on the catalog or theme."""
        previous = self.application.settings
        try:
            self.application.apply_settings(settings)
        except (CatalogError, SettingsError, OSError) as exc:
            QMessageBox.critical(self, "Settings not applied", str(exc))
            return
        if settings.theme != previous.theme:
            apply_theme(QApplication.instance(), settings.theme)
        if (settings.data_dir, settings.catalog_dir) != (previous.data_dir, previous.catalog_dir):
            self.research_page.invalidate()
            self._refresh_catalog_and_archive()
        else:
            self.catalog_page.refresh_visibility()
        self.settings_page.set_settings(settings)
        self.settings_page.status.setText("Settings saved.")
        self.update_status()

    def reload_catalog(self):
        """Reload the catalog and update its dependent pages."""
        if not self.developer_mode:
            return
        try:
            self.application.reload_catalog()
        except CatalogError as exc:
            QMessageBox.critical(
                self,
                "Catalog reload failed",
                f"The previous validated catalog remains active.\n\n{exc}",
            )
            return
        self.research_page.invalidate()
        self._refresh_catalog_and_archive()
        self.settings_page.status.setText(
            "Active catalog reloaded and validated. Unsaved fields have not been applied."
        )
        self.update_status()

    def _refresh_catalog_and_archive(self):
        """Refresh pages when their catalog or storage changes."""
        self.pending_download = None
        self.research_page.set_cohort(None)
        self.research_page.data_page.refresh()
        self.catalog_page.set_catalog(self.application.catalog)
        self.documentation.set_guide(self.application.guide)
        self._refresh_maintenance()
        self.participants_page.refresh()
        self.catalog_page.set_archive_coverage(self.participants_page.report.get("coverage", ()))
        QTimer.singleShot(0, self.participants_page.prepare_archive)

    def closeEvent(self, event):
        """Keep the window open until active workers have finished."""
        if self.research_page.downloads.busy:
            self.research_page.download_manager.show_manager()
            QMessageBox.information(
                self, "Downloads in progress",
                "Let downloads finish, or remove queued jobs and stop the active job before closing.",
            )
            event.ignore()
            return
        if (
            self._maintenance_busy()
            or self.participants_page.busy
            or self.research_page.busy
            or self.provider_access.busy
        ):
            QMessageBox.information(
                self,
                "Operation running",
                "Cancel the current operation or allow it to finish before closing.",
            )
            event.ignore()
        else:
            super().closeEvent(event)


def launch(application, *, developer_mode=None) -> int:
    """Start the Qt application and return its event loop exit code."""
    app = QApplication.instance() or QApplication([])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    apply_theme(app, application.settings.theme)
    window = MainWindow(application, developer_mode=developer_mode)
    window.show()
    QTimer.singleShot(0, window.participants_page.prepare_archive)
    return app.exec()
