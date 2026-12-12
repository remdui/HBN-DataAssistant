"""Remote discovery runs in a worker; applying a reviewed result is explicit."""

import json
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from ..core.discovery import supported_targets
from .catalog.picker import ResourceField
from .workers import OperationWorker
from .widgets import TableInspector, wrapped, json_view


class UpdatesPage(QWidget):
    """Preview public source observations and manage the local catalog snapshot."""

    busy_changed = Signal(bool)
    snapshot_changed = Signal()

    def __init__(self, application):
        """Build the source controls, change preview, and snapshot history."""
        super().__init__()
        self.application = application
        self.worker = None
        self.report = None
        layout = QVBoxLayout(self)
        self.status = wrapped("", "muted")
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.setAccessibleName("Update scope")
        self.scope.addItem("Portal and NEMAR", None)
        self.scope.addItem("All supported sources", "all")
        self.scope.addItem("One source or collection", "selected")
        controls.addWidget(self.scope, 1)
        self.target = ResourceField(application.catalog, ())
        self.inventory = QCheckBox("Include file inventory")
        controls.addWidget(self.inventory)
        self.check_button = QPushButton("Check for updates")
        self.check_button.clicked.connect(self.check)
        controls.addWidget(self.check_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        controls.addWidget(self.cancel_button)
        self.apply_button = QPushButton("Apply changes")
        self.apply_button.clicked.connect(self.apply)
        self.apply_button.setEnabled(False)
        controls.addWidget(self.apply_button)
        layout.addLayout(controls)
        layout.addWidget(self.target)
        self.target.hide()
        self.scope.currentIndexChanged.connect(
            lambda: self.target.setVisible(self.scope.currentData() == "selected")
        )
        layout.addWidget(
            wrapped(
                "Only public metadata is requested. File inventories can be large. "
                "New release links and licensing changes require scientific review.",
                "muted",
            )
        )
        self.table = TableInspector(
            (
                ("target", "Source / resource"),
                ("provider", "Provider"),
                ("change", "Change"),
                ("file_count", "Files"),
            )
        )
        layout.addWidget(self.table, 1)
        self.detail = json_view()
        self.detail.setMaximumHeight(155)
        layout.addWidget(self.detail)
        history = QHBoxLayout()
        self.snapshots = QComboBox()
        history.addWidget(self.snapshots, 1)
        self.restore_button = QPushButton("Restore snapshot")
        self.restore_button.clicked.connect(self.restore)
        history.addWidget(self.restore_button)
        layout.addLayout(history)
        self.refresh()

    @property
    def busy(self):
        """Report whether a check or snapshot write is running."""
        return self.worker is not None

    def refresh(self):
        """Reload targets, observations, and history from the active catalog."""
        self.report = None
        self.apply_button.setEnabled(False)
        app = self.application
        self.target.catalog = app.catalog
        self.target.set_records(self._source_choices())
        self.snapshots.clear()
        for row in app.repository.history():
            if row["baseline"] == app.catalog.fingerprint:
                self.snapshots.addItem(f"{row['created_at']} · {row['id'][:12]}", row["id"])
        self.snapshots.setCurrentIndex(self.snapshots.findData(app.repository.active))
        self.status.setText(
            f"Active snapshot: {app.repository.active[:16]} · {len(app.repository.observations())} observations"
        )
        self.table.set_rows([{**row, "change": "stored"} for row in app.repository.observations()])
        self.detail.setPlainText(json.dumps(app.repository.status(), indent=2))

    def _source_choices(self):
        """Translate check targets to grouped catalog or documentation records."""
        catalog = self.application.catalog
        labels = {
            "portal": "HBN imaging release table",
            "source:portal": "HBN portal",
            "source:phenotype": "Phenotypic data",
            "source:pheno_protocol": "Phenotypic assessment protocol",
            "source:releases": "Release information",
            "source:open_science": "Open science resources",
        }
        for target in supported_targets(catalog):
            if target == "portal" or target.startswith("source:"):
                yield {
                    "id": target,
                    "name": labels.get(target, target),
                    "category": "documentation",
                    "provider": "hbn",
                    "access": "public",
                    "route": "documentation",
                }
            else:
                yield catalog.get(target)

    def check(self):
        """Start a public source check with the selected scope and inventory mode."""
        if self.busy:
            return
        value = self.scope.currentData()
        targets = None
        if value == "selected":
            if self.target.record_id is None:
                self.status.setText("Choose a source or collection to check.")
                return
            targets = [self.target.record_id]
        if value == "all":
            targets = supported_targets(self.application.catalog)
        if self.inventory.isChecked() and value == "all":
            if (
                QMessageBox.question(
                    self,
                    "Enumerate all inventories",
                    "This may enumerate overlapping large S3 prefixes. Continue?",
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        self.report = None
        self.apply_button.setEnabled(False)
        inventory = self.inventory.isChecked()

        def check_sources(progress, cancelled):
            return self.application.maintenance.check_catalog(
                targets=targets,
                inventory=inventory,
                progress=progress,
                cancelled=cancelled,
            )

        self.worker = OperationWorker(check_sources)
        self.worker.progress.connect(lambda target: self.status.setText(f"Checking {target}…"))
        self.worker.completed.connect(self.checked)
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(self.finished)
        self.start_worker(cancellable=True)

    def start_worker(self, cancellable=False):
        """Start the configured worker and disable controls during its operation."""
        self.check_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.restore_button.setEnabled(False)
        self.target.setEnabled(False)
        self.scope.setEnabled(False)
        self.inventory.setEnabled(False)
        self.cancel_button.setEnabled(cancellable)
        self.busy_changed.emit(True)
        self.worker.start()

    def cancel(self):
        """Request cancellation of the current provider check."""
        if self.worker is not None and self.cancel_button.isEnabled():
            self.worker.requestInterruption()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling after the current request…")

    def checked(self, report):
        """Display the preview and errors so the researcher can review changes."""
        self.report = report
        changes = self.application.repository.changes(report)
        self.table.set_rows(changes)
        self.detail.setPlainText(
            json.dumps(report.errors, indent=2) if report.errors else "No source errors."
        )
        self.status.setText(
            f'{sum(r["change"] != "unchanged" for r in changes)} new or changed observations · '
            f"{len(report.errors)} failed or unsupported targets. Review before applying."
        )

    def failed(self, message):
        """Display the failure without presenting a new result."""
        self.status.setText(f"Operation failed: {message}")

    def finished(self):
        """Restore the controls and enable applying a preview when available."""
        self.worker.deleteLater()
        self.worker = None
        self.check_button.setEnabled(True)
        self.restore_button.setEnabled(True)
        self.target.setEnabled(True)
        self.scope.setEnabled(True)
        self.inventory.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.apply_button.setEnabled(self.report is not None)
        self.busy_changed.emit(False)

    def apply(self):
        """Save the reviewed preview in a background catalog transaction."""
        if self.busy or self.report is None:
            return
        report = self.report
        self.worker = OperationWorker(
            lambda _progress, _cancelled: self.application.maintenance.apply_catalog(report)
        )
        self.worker.completed.connect(self.applied)
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(self.finished)
        self.status.setText("Validating and saving snapshot…")
        self.start_worker()

    def applied(self, snapshot):
        """Refresh the page and notify consumers of the changed snapshot."""
        self.refresh()
        self.snapshot_changed.emit()

    def restore(self):
        """Activate the selected catalog snapshot and reload the displayed state."""
        try:
            self.application.maintenance.restore_catalog(self.snapshots.currentData())
        except Exception as exc:
            QMessageBox.critical(self, "Restore failed", str(exc))
            return
        self.refresh()
        self.snapshot_changed.emit()
