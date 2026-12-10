"""Participant and cohort explorer. All scientific queries use the shared API."""

import json
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.source_policy import public_manifest_records
from .workers import OperationWorker
from .widgets import TableInspector, label, wrapped, json_view


class ParticipantsPage(QWidget):
    """Explore availability, save cohorts, and manage participant indexes."""

    busy_changed = Signal(bool)
    index_changed = Signal()

    def __init__(self, application):
        """Set up the explorer and maintenance tabs for the current runtime."""
        super().__init__()
        self.application = application
        self.worker = None
        self.cohort = None
        self._callback = None
        self._catalog_baseline = application.catalog.fingerprint
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.addWidget(label("Participants", "heading"))
        layout.addWidget(
            wrapped(
                "Explore observed HBN membership and construct reproducible cohorts. "
                "Unknown coverage is not evidence that data are absent.",
                "muted",
            )
        )
        self.status = wrapped("", "muted")
        layout.addWidget(self.status)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._explorer()
        self._maintenance()
        self.refresh()

    @property
    def busy(self):
        """Report whether an operation is using this page's worker."""
        return self.worker is not None

    def _explorer(self):
        """Build the cohort criteria form and participant results table."""
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("NDAR…")
        form.addRow("Participant ID", self.query)
        self.required = QLineEdit()
        self.required.setPlaceholderText("e.g. t1w, bids_eeg")
        self.type_picker = QComboBox()
        self.type_picker.addItem("Add a required data type…", None)
        for row in self.application.catalog.section("data_types"):
            self.type_picker.addItem(f"{row['id']} · {row['modality']}", row["id"])
        self.type_picker.activated.connect(self.add_type)
        row = QHBoxLayout()
        row.addWidget(self.required, 2)
        row.addWidget(self.type_picker, 1)
        form.addRow("Require all data types", row)
        self.acquisition_type = QComboBox()
        self.acquisition_type.addItem("Any acquisition", None)
        for dtype in ("t1w", "t2w", "bold", "dwi", "native_eeg", "bids_eeg"):
            self.acquisition_type.addItem(dtype, dtype)
        self.task = QLineEdit()
        self.task.setPlaceholderText("Exact task entity, e.g. rest")
        self.release = QLineEdit()
        self.release.setPlaceholderText("Release membership (optional)")
        row = QHBoxLayout()
        for field in (self.acquisition_type, self.task, self.release):
            row.addWidget(field)
        form.addRow("Acquisition / release", row)
        self.resources = QLineEdit()
        self.resources.setPlaceholderText("Catalog resource IDs, comma separated")
        form.addRow("Resource membership", self.resources)
        self.variables = QLineEdit()
        self.variables.setPlaceholderText("resource:column, resource:column")
        form.addRow("Non-missing variables", self.variables)
        self.age = QLineEdit()
        self.age.setPlaceholderText("e.g. 8, 18")
        self.age_source = QLineEdit()
        self.age_source.setPlaceholderText("Explicit resource ID for age in years")
        row = QHBoxLayout()
        row.addWidget(self.age, 1)
        row.addWidget(self.age_source, 2)
        form.addRow("Age / age source", row)
        self.sex = QLineEdit()
        self.site = QLineEdit()
        self.attribute_source = QLineEdit()
        self.sex.setPlaceholderText("Sex (source code)")
        self.site.setPlaceholderText("Site (source code)")
        self.attribute_source.setPlaceholderText("Attribute resource ID")
        row = QHBoxLayout()
        for field in (self.sex, self.site, self.attribute_source):
            row.addWidget(field)
        form.addRow("Optional attributes", row)
        layout.addLayout(form)
        controls = QHBoxLayout()
        self.private = QCheckBox("Include authorized local index")
        self.private.toggled.connect(lambda _: self.refresh())
        controls.addWidget(self.private)
        self.reported = QCheckBox("Accept reported availability flags")
        controls.addWidget(self.reported)
        self.search_button = QPushButton("Select cohort")
        self.search_button.clicked.connect(self.search)
        controls.addWidget(self.search_button)
        self.save_button = QPushButton("Save cohort…")
        self.save_button.clicked.connect(self.save_cohort)
        controls.addWidget(self.save_button)
        self.load_button = QPushButton("Open cohort…")
        self.load_button.clicked.connect(self.load_cohort)
        controls.addWidget(self.load_button)
        self.export_button = QPushButton("Export availability…")
        self.export_button.clicked.connect(self.export_availability)
        controls.addWidget(self.export_button)
        layout.addLayout(controls)
        self.result = wrapped("No cohort selected.", "muted")
        layout.addWidget(self.result)
        self.table = TableInspector(
            (
                ("id", "Participant"),
                ("mri", "MRI"),
                ("eeg", "EEG"),
                ("derivatives", "Derivatives"),
                ("clinical", "Clinical"),
                ("types", "Observed types"),
            ),
            resolver=self.inspect,
        )
        layout.addWidget(self.table, 1)
        self.tabs.addTab(page, "Explorer & cohorts")

    def _maintenance(self):
        """Build controls for index creation, release installation, and history."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(
            wrapped(
                "Build from applied catalog manifests; raw recordings are not downloaded. "
                "A public-source candidate is not an approved public release.",
                "muted",
            )
        )
        row = QHBoxLayout()
        self.target = QComboBox()
        self._populate_manifest_targets()
        row.addWidget(self.target, 1)
        self.discover = QCheckBox("Discover upstream first")
        row.addWidget(self.discover)
        self.tables = QCheckBox("Include public participant tables")
        row.addWidget(self.tables)
        self.build_button = QPushButton("Build index")
        self.build_button.clicked.connect(self.build)
        row.addWidget(self.build_button)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.local_button = QPushButton("Index local specification…")
        self.local_button.clicked.connect(self.index_local)
        row.addWidget(self.local_button)
        self.import_button = QPushButton("Import reviewed release…")
        self.import_button.clicked.connect(self.import_release)
        row.addWidget(self.import_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.release_url = QLineEdit(self.application.settings.index_manifest_url)
        self.release_url.setPlaceholderText("Trusted HTTPS URL of a published index manifest")
        row.addWidget(self.release_url, 1)
        self.check_button = QPushButton("Check release")
        self.check_button.clicked.connect(self.check_release)
        row.addWidget(self.check_button)
        self.install_button = QPushButton("Install release")
        self.install_button.clicked.connect(self.install_release)
        row.addWidget(self.install_button)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.history = QComboBox()
        row.addWidget(self.history, 1)
        self.restore_button = QPushButton("Restore snapshot")
        self.restore_button.clicked.connect(self.restore)
        row.addWidget(self.restore_button)
        layout.addLayout(row)
        self.coverage = TableInspector(
            (
                ("record_id", "Resource"),
                ("status", "Coverage"),
                ("files", "Files"),
                ("linked_files", "Linked files"),
                ("typed_files", "Typed files"),
            )
        )
        layout.addWidget(self.coverage, 1)
        self.report = json_view()
        self.report.setMaximumHeight(145)
        layout.addWidget(self.report)
        self.tabs.addTab(page, "Index & coverage")

    @staticmethod
    def comma_values(field):
        """Read a comma-separated form field and skip blank entries."""
        return [v.strip() for v in field.text().split(",") if v.strip()]

    def add_type(self, *_):
        """Add the selected data type to the cohort requirements."""
        dtype = self.type_picker.currentData()
        if dtype:
            current = self.comma_values(self.required)
            if dtype not in current:
                self.required.setText(", ".join([*current, dtype]))
        self.type_picker.setCurrentIndex(0)

    def _populate_manifest_targets(self):
        """List the public sources supported by the current catalog."""
        self.target.clear()
        self.target.addItem("All cached supported manifests", None)
        for record in public_manifest_records(self.application.catalog):
            self.target.addItem(record["id"], record["id"])

    def refresh_status(self):
        """Show active index sizes and whether they use the current catalog snapshot."""
        status = self.application.participants.status(include_private=self.private.isChecked())
        if not status:
            self.status.setText(
                "No participant index installed. Build from catalog manifests or import a reviewed release."
            )
        else:
            self.status.setText(
                "  |  ".join(
                    f"{s['scope']}: {s['participants']:,} participants · {s['snapshot'][:10]}"
                    + (" · older catalog snapshot" if not s["catalog_is_current"] else "")
                    for s in status
                )
            )
        return status

    def refresh(self):
        """Reload coverage and history and clear stale cohort results."""
        if self._catalog_baseline != self.application.catalog.fingerprint:
            self._catalog_baseline = self.application.catalog.fingerprint
            self.type_picker.clear()
            self.type_picker.addItem("Add a required data type…", None)
            for row in self.application.catalog.section("data_types"):
                self.type_picker.addItem(f"{row['id']} · {row['modality']}", row["id"])
            self._populate_manifest_targets()
        status = self.refresh_status()
        self.coverage.set_rows(
            [dict(row, index_scope=s["scope"]) for s in status for row in s["coverage"]]
        )
        index = self.application.participants
        self.history.clear()
        scopes = (
            ("public_candidate", "private") if self.private.isChecked() else ("public_candidate",)
        )
        for scope in scopes:
            history = index.snapshot_history(scope)
            for snapshot in history["history"]:
                active = " (active)" if snapshot == history["active"] else ""
                self.history.addItem(f"{scope} · {snapshot[:16]}{active}", (scope, snapshot))
        self.restore_button.setEnabled(self.history.count() > 0)
        self.cohort = None
        self.table.set_rows([])
        self.result.setText("Select a cohort to inspect participant availability.")
        self.save_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def inspect(self, row):
        """Show the selected participant's evidence from the cohort's snapshots."""
        if self.cohort is None:
            return row
        detail = self.application.participants.participant(
            row["id"], snapshots=self.cohort.snapshots
        )
        # Avoid serializing enormous per-participant manifests into a widget.
        for field in ("files", "variables", "acquisitions"):
            detail[field + "_count"] = len(detail[field])
            detail[field] = detail[field][:100]
        detail["description"] = (
            "First 100 files, variables and acquisitions; use CLI/API for complete details."
        )
        return detail

    def search(self):
        """Read cohort criteria and run the index query in the background."""
        if self.busy:
            return
        try:
            criteria = {
                "participant": self.query.text().strip() or None,
                "require": self.comma_values(self.required),
                "records": self.comma_values(self.resources),
                "variables": [v.split(":", 1) for v in self.comma_values(self.variables)],
                "age": [float(v) for v in self.comma_values(self.age)] or None,
                "age_source": self.age_source.text().strip() or None,
                "sex": self.sex.text().strip() or None,
                "site": self.site.text().strip() or None,
                "attribute_source": self.attribute_source.text().strip() or None,
                "include_private": self.private.isChecked(),
                "allow_reported": self.reported.isChecked(),
                "release": self.release.text().strip() or None,
            }
            dtype = self.acquisition_type.currentData()
            task = self.task.text().strip()
            if task and not dtype:
                raise ValueError("Choose an acquisition data type for the task filter")
            criteria["acquisitions"] = (
                [{"data_type": dtype, **({"task": task} if task else {})}] if dtype else []
            )
        except ValueError as exc:
            self.failed(str(exc))
            return
        index = self.application.participants

        def query(progress, cancelled):
            cohort = index.select(**criteria)
            return cohort, cohort.availability()

        self.start(query, self.show_cohort)

    def show_cohort(self, result):
        """Display the result and enable actions that need a pinned cohort."""
        self.cohort, availability = result
        self.refresh_status()
        groups = {
            "mri": {"t1w", "t2w", "bold", "dwi", "fmap"},
            "eeg": {"native_eeg", "bids_eeg", "eeg_downsampled", "eeg_zarr"},
            "derivatives": {
                "freesurfer_stats",
                "freesurfer_surfaces",
                "func_timeseries",
                "func_connectivity",
                "dwi_preproc",
                "tractography",
                "tract_profiles",
            },
            "clinical": {"phenotype", "diagnoses"},
        }
        rows = []
        for pid, available in availability.items():
            row = {"id": pid, "types": list(available)}
            for group, types in groups.items():
                row[group] = ", ".join(sorted(types & available.keys())) or "Unknown"
            rows.append(row)
        self.table.set_rows(rows)
        self.result.setText(
            f"{self.cohort.count():,} participants · pinned index snapshot(s): "
            + ", ".join(v[:12] for v in self.cohort.snapshots.values())
        )
        self.save_button.setEnabled(bool(self.cohort.snapshots))
        self.export_button.setEnabled(bool(self.cohort.snapshots))

    def save_cohort(self):
        """Save the current selection so it can be reopened or used for downloads."""
        if self.cohort is None:
            return
        from ..research.access import access_gaps
        from .provider_access import show_access_review

        cohort = self.cohort
        rows = access_gaps(self.application, participants=cohort.participant_ids, cohort=cohort)
        if not show_access_review(
            self,
            self.application,
            rows,
            title="Review cohort coverage",
            summary=f"Save this cohort of {cohort.count():,} participants?",
            participants=cohort.participant_ids,
        ):
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save local cohort", "", "JSON (*.json)")
        if path:
            try:
                self.cohort.save(Path(path))
            except OSError as exc:
                self.failed(str(exc))

    def export_availability(self):
        """Write the cohort's observed availability as a local CSV."""
        if self.cohort is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export local availability matrix", "", "CSV (*.csv)"
        )
        if path:
            cohort = self.cohort
            self.start(
                lambda progress, cancelled: cohort.export_availability(path),
                lambda result: self.refresh_status(),
            )

    def load_cohort(self):
        """Reopen a saved cohort using the snapshots referenced in its file."""
        path, _ = QFileDialog.getOpenFileName(self, "Open local cohort", "", "JSON (*.json)")
        if path:
            index = self.application.participants

            def load(progress, cancelled):
                cohort = index.load_cohort(path)
                return cohort, cohort.availability()

            self.start(load, self.show_cohort)

    def start(self, operation, callback, *, cancellable=False):
        """Run an index operation off the UI thread and disable conflicting actions."""
        if self.busy:
            return
        self._callback = callback
        self.worker = OperationWorker(operation)
        self.worker.completed.connect(self.completed)
        self.worker.failed.connect(self.failed)
        self.worker.progress.connect(lambda text: self.status.setText(f"Indexing {text}…"))
        self.worker.finished.connect(self.finished)
        self._enable_actions(False)
        self.cancel_button.setEnabled(cancellable)
        self.status.setText("Working…")
        self.busy_changed.emit(True)
        self.worker.start()

    def _enable_actions(self, enabled):
        """Toggle controls while respecting the current cohort and history."""
        for button in (
            self.search_button,
            self.save_button,
            self.load_button,
            self.export_button,
            self.build_button,
            self.local_button,
            self.import_button,
            self.check_button,
            self.install_button,
            self.restore_button,
        ):
            button.setEnabled(enabled)
        self.save_button.setEnabled(
            enabled and self.cohort is not None and bool(self.cohort.snapshots)
        )
        self.export_button.setEnabled(
            enabled and self.cohort is not None and bool(self.cohort.snapshots)
        )
        self.restore_button.setEnabled(enabled and self.history.count() > 0)
        self.private.setEnabled(enabled)

    def completed(self, result):
        """Pass a worker result to the handler for the current operation."""
        try:
            self._callback(result)
        except Exception as exc:
            self.failed(str(exc))

    def failed(self, message):
        """Display the error in the status area and details panel."""
        self.status.setText(f"Operation failed: {message}")
        self.report.setPlainText(message)

    def finished(self):
        """Release the worker and re-enable the participant actions."""
        self.worker.deleteLater()
        self.worker = None
        self._enable_actions(True)
        self.cancel_button.setEnabled(False)

        self.busy_changed.emit(False)

    def cancel(self):
        """Request cancellation at the next checkpoint of the current operation."""
        if self.worker:
            self.worker.requestInterruption()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling at the next safe checkpoint…")

    def built(self, result):
        """Refresh coverage and notify the rest of the window after an index change."""
        if result.get("scope") == "private":
            self.private.setChecked(True)
        self.refresh()
        self.report.setPlainText(json.dumps(result, indent=2))
        self.index_changed.emit()

    def build(self):
        """Confirm any coverage change and start the selected public index build."""
        app = self.application
        index = app.participants
        target = self.target.currentData()
        targets = [target] if target else None
        discover = self.discover.isChecked()
        tables = self.tables.isChecked()
        if targets and index.snapshots().get("public_candidate"):
            if (
                QMessageBox.question(
                    self,
                    "Build subset index",
                    "The active index will contain only this resource. The old snapshot remains available. Continue?",
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        if discover and targets is None:
            if (
                QMessageBox.question(
                    self,
                    "Discover all manifests",
                    "This may enumerate several large, overlapping S3 collections. Continue?",
                )
                != QMessageBox.StandardButton.Yes
            ):
                return

        def build(progress, cancelled):
            snapshot, errors = app.build_participant_index(
                targets=targets,
                discover=discover,
                participant_tables=tables,
                progress=progress,
                cancelled=cancelled,
            )
            return {"snapshot": snapshot, "discovery_errors": errors}

        self.start(build, self.built, cancellable=True)

    def index_local(self):
        """Choose an authorized local specification and build a private index."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose local indexing specification", "", "JSON (*.json)"
        )
        if (
            not path
            or QMessageBox.question(
                self,
                "Authorized research data",
                "Confirm you are authorized to process these local research files. The index remains private.",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        index = self.application.participants

        def build(progress, cancelled):
            from ..participants.indexing import load_local_specifications

            specs = load_local_specifications(path)
            return {
                "snapshot": index.index_local(specs, progress=progress, cancelled=cancelled),
                "scope": "private",
            }

        self.start(build, self.built, cancellable=True)

    def import_release(self):
        """Install a reviewed index from a local release manifest."""
        from ..participants.distribution import import_index

        path, _ = QFileDialog.getOpenFileName(
            self, "Select trusted reviewed index manifest", "", "JSON (*.json)"
        )
        if path:
            index = self.application.participants
            self.start(
                lambda progress, cancelled: {"snapshot": import_index(index, path)}, self.built
            )

    def check_release(self):
        """Check a configured release manifest and display its update status."""
        from ..participants.distribution import check_release

        url = self.release_url.text().strip()
        index = self.application.participants

        def checked(result):
            self.report.setPlainText(json.dumps(result, indent=2))
            self.status.setText(
                "A different index snapshot is available."
                if result["update_available"]
                else "This index snapshot is already active."
            )

        self.start(lambda progress, cancelled: check_release(index, url), checked)

    def install_release(self):
        """Retrieve and verify a release from the selected publisher."""
        from ..participants.distribution import install_release

        if (
            QMessageBox.question(
                self,
                "Trust release publisher",
                "Install this publisher’s reviewed index? Checksums do not authenticate the publisher.",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        index = self.application.participants
        url = self.release_url.text().strip()
        self.start(
            lambda progress, cancelled: {
                "snapshot": install_release(index, url, cancelled=cancelled)
            },
            self.built,
            cancellable=True,
        )

    def restore(self):
        """Activate the selected historical snapshot in its original scope."""
        selected = self.history.currentData()
        if selected:
            scope, snapshot = selected
            index = self.application.participants

            def restore(progress, cancelled):
                index.restore(scope, snapshot)
                return {"snapshot": snapshot, "scope": scope}

            self.start(restore, self.built)
