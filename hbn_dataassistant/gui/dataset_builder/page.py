"""Dataset builder composition root. Research operations live in the service layer."""

import csv
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...research.access import registered_loris_inputs
from ...research.storage import format_bytes
from ..download_manager import DownloadManager
from ..provider_access import nitrc_status_message, show_access_review
from ..workers import OperationWorker
from .data import DataPage
from .filters import FiltersPage
from .export_page import ExportPage
from .study_plan import choose_plan, review_plan
from .model_split import describe_split
from .primary_table import describe_join
from .table_preview import PREVIEW_ROWS, TablePreviewDialog
from ..widgets import label, wrapped


class ResearchPage(QWidget):
    """Guide researchers through loading data, selecting participants, and exporting."""

    busy_changed = Signal(bool)
    help_requested = Signal(str)

    def __init__(self, application):
        """Connect the data, filters, and export tabs to the workspace services."""
        super().__init__()
        self.application = application
        self.worker = None
        self.data = None
        self.selected = None
        self.study = application.study
        self.download_manager = DownloadManager(lambda rid: self.application.catalog.get(rid)["name"], self)
        self.download_manager.stop_requested.connect(self.cancel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        title = QHBoxLayout()
        title.addWidget(label("Dataset builder", "heading"), 1)
        self.run_plan_button = QPushButton("Run saved study plan…")
        self.run_plan_button.clicked.connect(self.open_plan)
        title.addWidget(self.run_plan_button)
        help_button = QPushButton("Help building a dataset")
        help_button.clicked.connect(lambda: self.help_requested.emit("exports"))
        title.addWidget(help_button)
        layout.addLayout(title)
        layout.addWidget(wrapped("Bring your inputs together and export a study dataset.", "muted"))
        access_row = QHBoxLayout()
        self.access_status = wrapped("", "muted")
        access_row.addWidget(self.access_status, 1)
        details = QPushButton("Access details…")
        details.clicked.connect(
            lambda: show_access_review(
                self,
                self.application,
                import_resource=lambda rid: self.data_page.add(record_id=rid, loris=True),
            )
        )
        access_row.addWidget(details)
        layout.addLayout(access_row)
        cohort_row = QHBoxLayout()
        self.cohort_note = wrapped("", "eyebrow")
        self.clear_cohort = QPushButton("Clear cohort")
        self.clear_cohort.clicked.connect(lambda: self.set_cohort(None))
        cohort_row.addWidget(self.cohort_note, 1)
        cohort_row.addWidget(self.clear_cohort)
        self.cohort_note.hide()
        self.clear_cohort.hide()
        layout.addLayout(cohort_row)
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
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.status, 1)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.data_page.changed.connect(self.invalidate)
        self.data_page.continue_requested.connect(lambda: self.tabs.setCurrentWidget(self.filters))
        self.filters.continue_requested.connect(lambda: self.tabs.setCurrentWidget(self.exports))
        self.data_page.download_requested.connect(self.download)
        self.filters.prepare_requested.connect(self.prepare)
        self.filters.selection_changed.connect(self.selection)
        self.filters.download_requested.connect(self.download_for_selection)
        self.filters.numeric_requested.connect(self.convert_numeric)
        self.filters.recode_requested.connect(self.recode_column)
        self.exports.requested.connect(self.export)
        self.exports.plan_requested.connect(self.save_plan)
        self.exports.preview_requested.connect(self.preview_table)

    def set_cohort(self, cohort):
        """Share a participant selection with downloads and local filtering."""
        self.data_page.cohort = cohort
        self.cohort_note.setVisible(cohort is not None)
        self.clear_cohort.setVisible(cohort is not None)
        if cohort is not None:
            count = cohort.count()
            noun = "participant" if count == 1 else "participants"
            self.cohort_note.setText(f"Using cohort · {count:,} {noun}")
            self.tabs.setCurrentWidget(self.data_page)
        self.filters.set_cohort(cohort)

    def refresh_access(self):
        local = len(registered_loris_inputs(self.application))
        nitrc = nitrc_status_message(self.application.nitrc.status)
        self.access_status.setText(f"{nitrc} · LORIS local exports: {local:,}")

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
            lambda progress, cancelled: self._prepare_inputs(names, progress, cancelled),
            lambda result: self.prepared(*result),
        )

    def _prepare_inputs(self, names, progress, cancelled):
        data = self.study.prepare(names=names, progress=progress, cancelled=cancelled)
        try:
            self.application.field_inventory.observe_prepared(data)
        except (OSError, ValueError) as exc:
            return data, str(exc)
        return data, ""

    def prepared(self, data, field_error=""):
        """Display the loaded inputs and enable participant filtering."""
        self.data = data
        self.filters.load(data)
        if field_error:
            self.status.setText(f"HBN inputs ready. Could not record catalog fields: {field_error}")
        else:
            omitted = sum(table.provenance.get("rows_without_hbn_id", 0) for table in data.tables.values())
            note = f" Rows with unresolved participant IDs omitted: {omitted:,}." if omitted else ""
            self.status.setText("HBN inputs ready." + note)

    def convert_numeric(self, name, column, decimal="."):
        """Prepare one measurement column with the same converter as scripted studies."""
        from ...research.preprocessing import numeric_columns

        data = self.data
        if data is not None:
            self._start(
                lambda _progress, cancelled: numeric_columns(
                    data, name, (column,), decimal=decimal, cancelled=cancelled
                ),
                self._numeric_ready,
            )

    def _numeric_ready(self, data):
        self.data = data
        self.filters.set_preprocessed(data)
        self.status.setText("Measurement converted to numbers for this study.")

    def recode_column(self, name, column, options):
        """Create a derived column without editing the original assessment codes."""
        from ...research.preprocessing import recode_values

        data = self.data
        if data is not None:
            self._start(
                lambda _progress, cancelled: recode_values(data, name, column, **options, cancelled=cancelled),
                lambda result: self._recoded_ready(result, options["output"]),
            )

    def _recoded_ready(self, data, column):
        self.data = data
        self.filters.set_preprocessed(data, column=column)
        self.status.setText(f"Added {column}.")

    def selection(self, result):
        """Pass the current selection to the export tab."""
        self.selected = result
        self.exports.set_selection(
            self.data,
            result.participant_ids if result else (),
            filtered_tables=bool(result and result.criteria.get("filters")),
        )

    def download_for_selection(self):
        """Use a cohort found in approved local files to identify additional downloads."""
        if self.selected is None or not self.selected.participant_ids:
            return
        self.set_cohort(self.application.archive.for_local_selection(self.selected))
        self.data_page.download()

    def download(self, request, destination, kind):
        """Execute a confirmed download in the background."""
        self._start(
            lambda progress, cancelled, transfers: self._download(
                request, destination, kind, progress, cancelled, transfers
            ),
            lambda result: self.downloaded(request, result[0], kind, result[1]),
            download=(self.application.catalog.get(request.record_id)["name"], destination,
                      lambda: self.download(request, destination, kind)),
        )

    def _download(self, request, destination, kind, progress, cancelled, transfers):
        path = self.study.transfer(
            request, destination, authorized=True, progress=progress, cancelled=cancelled, remember=True,
            transfer_progress=transfers,
        )
        try:
            self.application.field_inventory.observe_download(request, path, kind)
        except (OSError, ValueError, csv.Error) as exc:
            return path, str(exc)
        return path, ""

    def downloaded(self, request, path, kind, field_error=""):
        """Offer to register a completed download when it is a supported input."""
        self.status.setText(f"Download complete: {path}")
        if self.data_page.use_download(request, path, kind):
            self.status.setText(f"Download added to the study: {path}")
        if field_error:
            self.status.setText(f"Download complete. Could not record catalog fields: {field_error}")

    def export(self, destination, options):
        """Write the selected files and tables using the shared export service."""
        selection = self.selected
        if selection is None:
            return
        self._start(
            lambda _progress, cancelled: self._export_estimate(selection, destination, options, cancelled),
            lambda result: self._review_export(selection, destination, options, *result),
        )

    def _export_estimate(self, selection, destination, options, cancelled):
        access = self.study.export_access_gaps(selection)
        return access, self.study.estimate_export(
            selection, destination, access_report=access, cancelled=cancelled, **options
        )

    def preview_table(self, name, options):
        """Build a bounded sample using the current participants, filters, and layout."""
        if (selection := self.selected) is None:
            return
        self._start(
            lambda _progress, cancelled: self.study.analysis_table(
                selection, name=name, limit=PREVIEW_ROWS, cancelled=cancelled, **options
            ),
            lambda table: self._show_table_preview(name or "Joined measurements", table),
        )

    def _show_table_preview(self, title, table):
        self.status.setText("Table preview ready.")
        TablePreviewDialog(title, table, self).exec()

    def save_plan(self, path, options):
        """Save the current cohort, inputs and output settings for a scripted rerun."""
        if self.selected is None:
            return
        try:
            self.study.save_plan(self.selected, path, **options)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save study plan", str(exc))
        else:
            self.status.setText(f"Study plan saved to {path}.")

    def open_plan(self):
        """Review a previous study with a new output folder."""
        if self.busy or not (selection := choose_plan(self, self.application.settings.data_dir)):
            return
        path, destination = selection
        self._start(
            lambda _progress, cancelled: self.study.preview_plan(path, destination, cancelled=cancelled),
            lambda result: self._review_saved_plan(path, *result),
        )

    def _review_saved_plan(self, path, plan, report):
        if review_plan(self, path, plan, report, self.application.guide):
            def execute(progress, cancelled, transfers=None):
                return self.study.run_plan(
                    plan, authorized=True, progress=progress, cancelled=cancelled,
                    transfer_progress=transfers,
                )

            download = (path.stem, plan.destination.parent, None) if plan.transfers else None
            self._start(execute, self._saved_plan_completed, download=download)
        else:
            self.status.setText("Study plan review closed.")

    def _saved_plan_completed(self, result):
        """Show the completed study path."""
        self.exported(Path(result["export"]))

    def _review_export(self, selection, destination, options, rows, space):
        """Show expected output size and destination capacity before creating a dataset."""
        count = len(selection.participant_ids)
        noun = "participant" if count == 1 else "participants"
        needed = space["output_bytes"] + space["estimated_overhead_bytes"]
        summary = (
            f"Export {count:,} {noun} to {destination}?\n\n"
            f"Estimated file size · {format_bytes(space['output_bytes'])}\n"
            f"Disk space budget · {format_bytes(needed)}\n"
            f"Free space at destination · {format_bytes(space['available_bytes'])}"
        )
        if options["matching_rows"]:
            summary += "\nOnly matching assessment rows will be kept in the filtered tables."
        if options.get("join_keys"):
            summary += "\nAssessment rows will be matched using the chosen observation keys."
        if space.get("join_coverage"):
            summary += "\n\n" + describe_join(space["join_coverage"])
        if space.get("model_split"):
            summary += "\n" + describe_split(space["model_split"])
        incomplete = sum(row["participants_without_data"] > 0 for row in space["input_coverage"])
        if incomplete:
            summary += f"\nInputs missing data for some selected participants: {incomplete:,}."
        if space["imaging_files"]:
            count = space["imaging_files"]
            summary += f"\nFiles listed in the inventory · {count:,}"
        if space["bids_files"]:
            summary += f"\nRecordings listed for BIDS pipelines · {space['bids_files']:,}"
        if needed > space["available_bytes"]:
            QMessageBox.warning(self, "Insufficient disk space", summary)
            return
        if not show_access_review(
            self,
            self.application,
            rows,
            title="Review export coverage",
            summary=summary,
            participants=selection.participant_ids,
            confirm_label="Export dataset",
        ):
            return
        self._start(
            lambda progress, cancelled: self.study.save(
                selection,
                destination,
                **options,
                access_report=rows,
                progress=progress,
                cancelled=cancelled,
            ),
            self.exported,
        )

    def exported(self, path):
        """Show where the new dataset was saved."""
        self.status.setText(f"Dataset exported: {path}")

    def _start(self, operation, callback, *, download=None):
        """Start one research operation and connect progress and completion signals."""
        if self.busy:
            return
        if download is None:
            worker = OperationWorker(operation)
        else:
            worker = OperationWorker(lambda progress, cancelled: operation(
                progress, cancelled, worker.transfer_progress.emit
            ))
            worker.transfer_progress.connect(self.download_manager.update)
        self.worker = worker
        self._callback = callback
        self._completed = ()
        self.worker.completed.connect(self.completed)
        self.worker.failed.connect(self.failed)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self.finished)
        self.tabs.setEnabled(False)
        self.run_plan_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.status.setText("Working…")
        self.busy_changed.emit(True)
        if download is not None:
            self.download_manager.begin(*download)
        self.worker.start()

    def completed(self, result):
        """Hold the result until the worker has released its controls."""
        self._completed = (result,)

    def failed(self, message):
        """Show a research operation's error in the status area."""
        if self.download_manager.active is not None:
            state = "Stopped" if self.worker.was_interrupted else "Failed"
            self.download_manager.finish(state, message)
            self.status.setText(f"{state} · {message}")
            return
        self.status.setText("Operation failed: " + message)
        QMessageBox.warning(self, "Operation failed", message)

    def cancel(self):
        """Request cancellation of the running research operation."""
        if self.worker:
            self.worker.requestInterruption()
            self.download_manager.request_stop()
            self.status.setText("Cancelling at the next safe checkpoint…")

    def finished(self):
        """Release the worker and restore the page controls."""
        self.worker.deleteLater()
        self.worker = None
        self.tabs.setEnabled(True)
        self.run_plan_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.busy_changed.emit(False)
        callback, completed = self._callback, self._completed
        if completed:
            self.download_manager.finish("Complete")
            try:
                callback(*completed)
            except (ValueError, KeyError, OSError) as exc:
                self.failed(str(exc))
