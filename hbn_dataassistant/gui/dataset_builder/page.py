"""Dataset builder composition root. Research operations live in the service layer."""

from pathlib import Path

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...research.access import access_gaps, registered_loris_inputs
from ..provider_access import STATUS, show_access_review
from ..workers import OperationWorker
from .data import DataPage
from .filters import FiltersPage
from ..widgets import label, wrapped


class ExportPage(QWidget):
    """Choose columns, table layout, and file copies for a prepared selection."""

    requested = Signal(object, bool, bool, object)

    def __init__(self):
        """Set up export options and keep export disabled until there is a selection."""
        super().__init__()
        layout = QVBoxLayout(self)
        self.summary = wrapped("Load data and apply participant filters first.")
        layout.addWidget(self.summary)
        self.merge = QCheckBox("Merge tables into one row per participant")
        self.copy = QCheckBox("Copy selected participant files into subfolders")
        self.copy.setChecked(True)
        layout.addWidget(self.merge)
        layout.addWidget(self.copy)
        layout.addWidget(
            wrapped(
                "A merged table requires unique participant rows in every input. Repeated visits can be exported as separate tables."
            )
        )
        layout.addWidget(wrapped("Table columns to include"))
        self.columns = QListWidget()
        layout.addWidget(self.columns, 1)
        self.button = QPushButton("Export dataset…")
        self.button.setEnabled(False)
        self.button.clicked.connect(self.choose)
        layout.addWidget(self.button)

    def set_selection(self, data, ids):
        """Refresh available columns and show how many participants will be exported."""
        self.columns.clear()
        if data:
            for name, table in data.tables.items():
                for column in table.columns:
                    if column == "participant_id":
                        continue
                    item = QListWidgetItem(f"{name} · {column}")
                    item.setData(Qt.ItemDataRole.UserRole, (name, column))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked)
                    self.columns.addItem(item)
        self.summary.setText(
            f"{len(ids):,} participants selected."
            if data
            else "Load data and apply participant filters first."
        )
        self.button.setEnabled(bool(ids))

    def choose(self):
        """Choose a new output directory and request the configured export."""
        directory = QFileDialog.getExistingDirectory(self, "Choose export parent directory")
        if not directory:
            return
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "Export dataset", "New folder name:")
        if not ok or not name.strip() or Path(name).name != name or name in (".", ".."):
            return
        columns = {}
        for index in range(self.columns.count()):
            item = self.columns.item(index)
            source, field = item.data(Qt.ItemDataRole.UserRole)
            columns.setdefault(source, [])
            if item.checkState() == Qt.CheckState.Checked:
                columns[source].append(field)
        self.requested.emit(
            Path(directory) / name, self.merge.isChecked(), self.copy.isChecked(), columns
        )


class ResearchPage(QWidget):
    """Guide researchers through loading data, selecting participants, and exporting."""

    busy_changed = Signal(bool)
    provider_settings_requested = Signal()

    def __init__(self, application):
        """Connect the data, filters, and export tabs to the workspace services."""
        super().__init__()
        self.application = application
        self.worker = None
        self.data = None
        self.selected = None
        self.study = application.study
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.addWidget(label("Dataset builder", "heading"))
        layout.addWidget(
            wrapped("Acquire data, select participants and create a research dataset.", "muted")
        )
        access_row = QHBoxLayout()
        self.access_status = wrapped("", "muted")
        access_row.addWidget(self.access_status, 1)
        details = QPushButton("Data access details…")
        details.clicked.connect(
            lambda: show_access_review(
                self,
                self.application,
                import_resource=lambda rid: self.data_page.add(record_id=rid),
            )
        )
        access_row.addWidget(details)
        settings = QPushButton("Provider access")
        settings.clicked.connect(self.provider_settings_requested.emit)
        access_row.addWidget(settings)
        layout.addLayout(access_row)
        self.refresh_access()
        self.tabs = QTabWidget()
        self.data_page = DataPage(application)
        self.filters = FiltersPage(self.study)
        self.filters.set_inputs(self.application.workspace.inputs())
        self.exports = ExportPage()
        self.tabs.addTab(self.data_page, "1. Data")
        self.tabs.addTab(self.filters, "2. Filters")
        self.tabs.addTab(self.exports, "3. Export")
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.status = wrapped("Ready", "muted")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.status, 1)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.data_page.changed.connect(self.invalidate)
        self.data_page.download_requested.connect(self.download)
        self.filters.prepare_requested.connect(self.prepare)
        self.filters.selection_changed.connect(self.selection)
        self.exports.requested.connect(self.export)

    def refresh_access(self):
        local = len(registered_loris_inputs(self.application))
        self.access_status.setText(
            f"{STATUS[self.application.nitrc.status.state]} · LORIS local exports: {local:,}"
        )

    @property
    def busy(self):
        """Report whether a load, transfer, or export is still running."""
        return self.worker is not None

    def invalidate(self):
        """Clear the prepared data and selection when registrations change."""
        self.data = None
        self.selected = None
        self.filters.reset()
        self.filters.set_inputs(self.application.workspace.inputs())
        self.exports.set_selection(None, ())

    def prepare(self):
        """Load selected local data without blocking the UI."""
        names = self.filters.selected_inputs()
        self._start(
            lambda progress, cancelled: self.study.prepare(
                names=names, progress=progress, cancelled=cancelled
            ),
            self.prepared,
        )

    def prepared(self, data):
        """Display the loaded inputs and enable participant filtering."""
        self.data = data
        self.filters.load(data)
        self.status.setText("Local data loaded.")

    def selection(self, result):
        """Pass the current selection to the export tab."""
        self.selected = result
        self.exports.set_selection(self.data, result.participant_ids if result else ())

    def download(self, request, destination, kind):
        """Execute a confirmed download in the background."""
        self._start(
            lambda progress, cancelled: self.study.transfer(
                request, destination, authorized=True, progress=progress, cancelled=cancelled
            ),
            lambda path: self.downloaded(request, path, kind),
        )

    def downloaded(self, request, path, kind):
        """Offer to register a completed download when it is a supported input."""
        self.status.setText(f"Download complete: {path}")
        if kind:
            self.data_page.add(request=request, destination=path, kind=kind)

    def export(self, destination, merge, copy, columns):
        """Write the selected files and tables using the shared export service."""
        selection = self.selected
        if selection is None:
            return
        rows = access_gaps(
            self.application, participants=selection.participant_ids, prepared=selection.data
        )
        if not show_access_review(
            self,
            self.application,
            rows,
            title="Review export coverage",
            summary=f"Export {len(selection.participant_ids):,} participants to {destination}?",
            participants=selection.participant_ids,
        ):
            return
        self._start(
            lambda progress, cancelled: self.study.save(
                selection,
                destination,
                merge=merge,
                copy_files=copy,
                columns=columns,
                access_report=rows,
                progress=progress,
                cancelled=cancelled,
            ),
            lambda path: self.status.setText(f"Dataset exported: {path}"),
        )

    def _start(self, operation, callback):
        """Start one research operation and connect progress and completion signals."""
        if self.busy:
            return
        self.worker = OperationWorker(operation)
        self._callback = callback
        self.worker.completed.connect(self.completed)
        self.worker.failed.connect(self.failed)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self.finished)
        self.tabs.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.status.setText("Working…")
        self.busy_changed.emit(True)
        self.worker.start()

    def completed(self, result):
        """Send a completed operation's result to its handler."""
        try:
            self._callback(result)
        except (ValueError, KeyError, OSError) as exc:
            self.failed(str(exc))

    def failed(self, message):
        """Show a research operation's error in the status area."""
        self.status.setText("Operation failed: " + message)
        QMessageBox.warning(self, "Operation failed", message)

    def cancel(self):
        """Request cancellation of the running research operation."""
        if self.worker:
            self.worker.requestInterruption()
            self.status.setText("Cancelling at the next safe checkpoint…")

    def finished(self):
        """Release the worker and restore the page controls."""
        self.worker.deleteLater()
        self.worker = None
        self.tabs.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.busy_changed.emit(False)
