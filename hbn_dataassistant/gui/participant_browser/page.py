"""Find participants in the offline HBN archive or start from local study data."""

from pathlib import Path
from dataclasses import replace

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..catalog.presentation import type_label
from ..catalog.picker import ResourcePicker
from ..condition_labels import describe_condition
from ..models import RecordTableModel
from ..widgets import label, show_json, wrapped
from ..workers import OperationWorker
from ...participant_archive.field_tables import PUBLIC_SOURCE_PREFIX
from ...participant_archive.service import observed_resource_labels
from ...core.source_policy import has_public_manifest
from ...core.identity import normalize
from ...research.participant_case.model import ParticipantCaseNotFound
from .case import ParticipantCaseDialog
from .conditions import ConditionDialog
from .export import ParticipantExportDialog
from .measurements import MeasurementFieldsDialog
from .types import MODALITY_NAMES, MeasurementDialog


class ParticipantsPage(QWidget):
    """Keep availability criteria separate from the data chosen for download."""

    use_requested = Signal(object)
    busy_changed = Signal(bool)
    index_changed = Signal()
    help_requested = Signal(str)
    access_requested = Signal(str)
    catalog_requested = Signal(str)
    case_requested = Signal(object, object, object)

    def __init__(self, application, *, developer_mode=False):
        super().__init__()
        self.application = application
        self.developer_mode = developer_mode
        self.worker = None
        self.cohort = None
        self.required = set()
        self.records = set()
        self.modalities = set()
        self.include_reported = True
        self.measurement_counts = None
        self.filters = []
        self.report = {}
        self.maintenance_report = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        title = QHBoxLayout()
        heading = QVBoxLayout()
        heading.addWidget(label("Participants", "heading"))
        heading.addWidget(
            wrapped("Find participants across HBN, then choose the data you need.", "muted")
        )
        title.addLayout(heading, 1)
        self.export_table = self._button("Export table…", self.open_export)
        title.addWidget(self.export_table)
        title.addWidget(self._button("Help finding participants", lambda: self.help_requested.emit("releases")))
        layout.addLayout(title)
        layout.addLayout(self._archive_controls())
        self.query_controls = QWidget()
        query = self._criteria()
        query.setContentsMargins(0, 0, 0, 0)
        self.query_controls.setLayout(query)
        layout.addWidget(self.query_controls)
        self.rules = QListWidget()
        self.rules.setMaximumHeight(84)
        self.rules.hide()
        self.rules.itemDoubleClicked.connect(self.edit_rule)
        layout.addWidget(self.rules)
        self.remove_condition = self._button("Remove filter", self.remove_rule)
        self.remove_condition.hide()
        self.filter_actions.insertWidget(1, self.remove_condition)
        self.result = wrapped("", "muted")
        layout.addWidget(self.result)
        self.model, self.table = self._table(
            (("id", "Participant ID"), ("measurements", "Observed measurements"))
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 170)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.doubleClicked.connect(self.inspect)
        layout.addWidget(self.table, 1)
        action = QHBoxLayout()
        self.save = self._button("Save selection…", self.save_cohort)
        self.open_case = self._button("Open participant…", self.inspect_selected)
        self.open_case.setEnabled(False)
        self.narrow = self._button("Keep selected participants", self.keep_selected_rows)
        self.narrow.setEnabled(False)
        self.table.selectionModel().selectionChanged.connect(self._update_row_selection)
        self.use = self._button("Choose HBN data…", self.use_cohort, primary=True)
        self.cancel = self._button("Cancel update", self.cancel_update)
        self.cancel.hide()
        action.addWidget(self.save)
        action.addWidget(self.open_case)
        action.addWidget(self.narrow)
        action.addWidget(self.cancel)
        action.addStretch()
        action.addWidget(self.use)
        layout.addLayout(action)
        self.participant.textChanged.connect(self._criteria_changed)
        self.refresh()

    @property
    def busy(self):
        return self.worker is not None

    @staticmethod
    def _button(text, callback, *, primary=False):
        button = QPushButton(text)
        if primary:
            button.setObjectName("primary")
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _table(columns):
        model = RecordTableModel(columns)
        table = QTableView()
        table.setModel(model)
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        return model, table

    def _archive_controls(self):
        row = QHBoxLayout()
        self.status = wrapped("", "muted")
        row.addWidget(self.status, 1)
        self.coverage = self._button("Source coverage…", self.show_coverage)
        self.update = self._button("Archive maintenance…", self.update_archive) if self.developer_mode else None
        row.addWidget(self.coverage)
        if self.update is not None:
            row.addWidget(self.update)
            self.last_report = self._button("Last report…", self.show_maintenance_report)
            self.last_report.hide()
            row.addWidget(self.last_report)
        return row

    def _criteria(self):
        criteria = QVBoxLayout()
        row = QHBoxLayout()
        self.participant = QLineEdit()
        self.participant.setPlaceholderText("Participant ID (optional)")
        self.participant.returnPressed.connect(self.search)
        row.addWidget(self.participant, 1)
        self.search_button = self._button("Find participants", self.search, primary=True)
        row.addWidget(self.search_button)
        criteria.addLayout(row)
        row = QHBoxLayout()
        self.filter_actions = row
        self.add_filter = QPushButton("Add filter…")
        menu = QMenu(self.add_filter)
        menu.addAction("Data availability…", self.choose_measurements)
        menu.addAction("Resource availability…", self.choose_resource)
        menu.addAction("Participant field…", self.find_field)
        self.add_filter.setMenu(menu)
        row.addWidget(self.add_filter)
        self.clear = self._button("Clear filters", self.clear_filters)
        row.addStretch()
        row.addWidget(self.clear)
        criteria.addLayout(row)
        return criteria

    def refresh(self):
        """Refresh coverage and clear results when the active evidence changes."""
        self.measurement_counts = None
        archive = self.application.archive
        self.report = archive.status() if archive.root.is_dir() else {}
        count = self.report.get("participants", 0)
        self.status.setText(
            f"{count:,} participant IDs in the offline archive"
            if count
            else "The offline archive is empty. Published measures are available in the Catalog."
        )
        self.search_button.setEnabled(self._can_search())
        self.export_table.setEnabled(bool(count) and not self.busy)
        self.coverage.setEnabled(bool(self.report))
        self.cohort = None
        self.model.set_rows([])
        self.save.setEnabled(False)
        self.use.setEnabled(False)
        self.result.setText(
            "Choose what participants should have, then find matches." if count else ""
        )

    def refresh_local(self, *, invalidate=True):
        """Refresh search availability and clear results after input edits or removals."""
        self.search_button.setEnabled(not self.busy and self._can_search())
        if invalidate and any(not rule.source.startswith(PUBLIC_SOURCE_PREFIX) for rule in self.filters):
            self._criteria_changed()

    def _can_search(self):
        return bool(self.report.get("participants") or self.application.workspace.inputs()
                    or self.application.datasets.entries())

    def find_field(self, *, record_id=None):
        """Find available and documented measures across the HBN releases."""
        visible = {record["id"] for record in self.application.browse_resources()}
        sources = (source for source in self.application.fields.sources(record_id=record_id)
                   if source.record_id in visible)
        dialog = MeasurementFieldsDialog(sources, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        picked = dialog.selection()
        source, fields = picked["source"], picked["fields"]
        if source.source:
            self.choose_condition(initial=(source.source, fields[0] if len(fields) == 1 else ""))
        elif source.state == "LORIS export needed":
            self.access_requested.emit(source.record_id)
        else:
            self.catalog_requested.emit(source.record_id)

    def add_resource_requirement(self, record_id):
        """Require observed rows or files from the exact selected catalog resource."""
        self.records.add(record_id)
        self.show_filters()
        self._criteria_changed()

    def choose_resource(self):
        """Find a source whose published files or rows can support a cohort filter."""
        observed = observed_resource_labels(self.report.get("coverage", ()))
        records = [
            record for record in self.application.browse_resources()
            if record["id"] in observed or has_public_manifest(record)
        ]
        if self.required:
            matching = [record for record in records if self.required.intersection(record.get("data_type_ids", ()))]
            records = matching or records
        dialog = ResourcePicker(self.application.catalog, records, self)
        dialog.setWindowTitle("Require evidence from an HBN resource")
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected:
            self.add_resource_requirement(dialog.selected)

    def choose_measurements(self):
        """Let researchers narrow a modality to particular scans or measurements."""
        if self.measurement_counts is None:
            self.measurement_counts = (
                self.application.archive.measurement_coverage() if self.report.get("participants") else {}
            )
        dialog = MeasurementDialog(
            self.application.catalog.section("data_types"), self.required, self,
            modalities=self.modalities, coverage=self.measurement_counts,
            include_reported=self.include_reported,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.required = dialog.selected
            self.modalities = dialog.modalities
            self.include_reported = dialog.reported.isChecked()
            self.show_filters()
            self._criteria_changed()

    def choose_condition(self, index=None, *, initial=None):
        """Open the same field picker for public and approved HBN tables."""
        tables = [item for item in self.application.workspace.inputs() if item.kind != "files"]
        dialog = ConditionDialog(
            self.application.archive.field_tables, tables, self,
            study=self.application.study, rule=self.filters[index] if index is not None else None,
            initial=initial,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if index is None:
                self.filters.append(dialog.rule)
            else:
                self.filters[index] = dialog.rule
            self.show_filters()
            self.rules.setCurrentRow(self.rules.count() - 1)
            self._criteria_changed()

    def show_filters(self):
        """Show the active availability requirements and field conditions together."""
        self.rules.clear()
        for key in sorted(self.modalities):
            self._add_filter_row(f"Any {MODALITY_NAMES[key]} data", "modality", key)
        for key in sorted(self.required, key=type_label):
            label = f"{type_label(key)} · observed or reported" if self.include_reported else f"{type_label(key)} · observed"
            self._add_filter_row(label, "measurement", key)
        for rid in sorted(self.records, key=lambda rid: self.application.catalog.get(rid)["name"]):
            name = self.application.catalog.get(rid)["name"]
            self._add_filter_row(f"Listed in {name}", "resource", rid)
        for index, rule in enumerate(self.filters):
            description = describe_condition(rule)
            if rule.source.startswith(PUBLIC_SOURCE_PREFIX):
                record = self.application.catalog.get(rule.source.removeprefix(PUBLIC_SOURCE_PREFIX))
                description = record["name"] + description[len(rule.source):]
            self._add_filter_row(description, "field", index)
        has_filters = self.rules.count() > 0
        self.rules.setVisible(has_filters)
        self.remove_condition.setVisible(has_filters)
        if has_filters:
            self.rules.setCurrentRow(0)

    def _add_filter_row(self, text, kind, value):
        item = QListWidgetItem(text)
        item.setToolTip(text)
        item.setData(Qt.ItemDataRole.UserRole, (kind, value))
        self.rules.addItem(item)

    def edit_rule(self, item):
        """Reopen the field or availability picker for the selected requirement."""
        kind, value = item.data(Qt.ItemDataRole.UserRole)
        if kind == "field":
            self.choose_condition(value)
        elif kind != "resource":
            self.choose_measurements()

    def remove_rule(self):
        """Remove the selected filter while keeping the rest of the query."""
        item = self.rules.currentItem()
        if item is None:
            return
        kind, value = item.data(Qt.ItemDataRole.UserRole)
        if kind == "field":
            self.filters.pop(value)
        elif kind == "resource":
            self.records.discard(value)
        else:
            (self.modalities if kind == "modality" else self.required).discard(value)
        self.show_filters()
        self._criteria_changed()

    def clear_filters(self):
        """Return to the initial participant search."""
        self.participant.clear()
        self.modalities.clear()
        self.filters.clear()
        self.required.clear()
        self.records.clear()
        self.include_reported = True
        self.show_filters()
        self._criteria_changed()

    def _criteria_changed(self):
        if self.cohort is not None:
            self.cohort = None
            self.save.setEnabled(False)
            self.use.setEnabled(False)
            self.model.set_rows([])
            self.result.setText("Filters changed. Find participants again.")

    def search(self):
        """Run the same archive query as the command line."""
        if self.busy or not self.search_button.isEnabled():
            return
        archive = self.application.archive
        criteria = {
            "participant": self.participant.text().strip(),
            "require": tuple(self.required),
            "records": tuple(sorted(self.records)),
            "modalities": tuple(sorted(self.modalities)),
            "include_reported": self.include_reported,
            "filters": tuple(self.filters),
        }

        def find(progress, cancelled):
            cohort = archive.select(**criteria, check_listings=True, progress=progress)
            if not cohort.participant_ids and (case := self._find_local_case(criteria, cancelled)):
                return case.cohort, {case.participant_id: {"Local data": ["local"]}}
            availability = cohort.availability()
            for modality in ("MRI", "EEG"):
                for pid in cohort.index.release_members(modality, cohort.snapshots):
                    if pid in availability:
                        availability[pid][modality + " archive"] = ["membership_only"]
            return cohort, availability

        self.start(find, self.show_cohort)

    def _find_local_case(self, criteria, cancelled):
        """An exact ID can be known from a local recording before it is indexed."""
        pid = normalize(criteria["participant"])
        if pid is None or any(criteria[key] for key in ("require", "records", "modalities", "filters")):
            return None
        try:
            return self.application.study.inspect_participant(pid, cancelled=cancelled)
        except ParticipantCaseNotFound:
            return None

    def show_cohort(self, result):
        """Display matched IDs and measurements read from their source evidence."""
        self.cohort, availability = result
        live = [
            f"{self.application.catalog.get(rid)['name']} listing"
            for rid in self.cohort.criteria.get("live_resource_versions", ())
        ]
        self.model.set_rows(
            [
                {
                    "id": pid,
                    "measurements": ", ".join(
                        [self._evidence_label(item, states)
                         for item, states in availability.get(pid, {}).items()] + live
                    )
                    or "No measurement files observed",
                }
                for pid in self.cohort.participant_ids
            ]
        )
        count = self.cohort.count()
        matched = f"{count:,} matching {'participant' if count == 1 else 'participants'}"
        if not count and self.required and not self.records and self.measurement_counts is not None:
            if missing := self._missing_evidence():
                matched += f" · No {('indexed' if self.include_reported else 'observed')} evidence for {missing}."
                matched += " Use Add filter → Resource availability to check a public listing."
        self.result.setText(
            f"{matched} · Double-click a row to review the participant." if count else matched
        )
        self.save.setEnabled(bool(count))
        self.use.setEnabled(bool(count))
        self._update_row_selection()

    @staticmethod
    def _evidence_label(item, states):
        if item.endswith(" archive"):
            return item
        name = type_label(item)
        return f"{name} (HBN reported)" if set(states) == {"reported_available"} else name

    def _missing_evidence(self):
        counts = self.measurement_counts
        return ", ".join(
            type_label(key) for key in sorted(self.required)
            if not counts.get(key, {}).get("observed")
            and not (self.include_reported and counts.get(key, {}).get("reported_only"))
        )

    def _update_row_selection(self):
        rows = self.table.selectionModel().selectedRows()
        self.narrow.setEnabled(bool(not self.busy and self.cohort and 0 < len(rows) < self.cohort.count()))
        self.open_case.setEnabled(bool(not self.busy and self.cohort and len(rows) == 1))

    def keep_selected_rows(self):
        """Retain a small, explicitly highlighted subset of the search results."""
        if not self.cohort:
            return
        selected = sorted(self.table.selectionModel().selectedRows(), key=lambda row: row.row())
        if not selected:
            return
        rows = [self.model.record(row) for row in selected]
        self.cohort = replace(
            self.cohort,
            participant_ids=tuple(row["id"] for row in rows),
            criteria={**self.cohort.criteria, "manual_subset": True},
        )
        self.model.set_rows(rows)
        self.result.setText(f"{len(rows):,} selected for this cohort.")
        self._update_row_selection()

    def use_cohort(self):
        """Carry the selected participants into the download review."""
        if self.cohort:
            self.use_requested.emit(self.cohort)

    def save_cohort(self):
        """Save the frozen selection and its file evidence for another session."""
        name, _ = QFileDialog.getSaveFileName(self, "Save participant selection", "", "JSON (*.json)")
        if name and self.cohort:
            try:
                self.cohort.save(Path(name))
            except OSError as exc:
                QMessageBox.warning(self, "Could not save participant selection", str(exc))

    def open_export(self):
        """Export the current matches or everyone in the offline archive."""
        archive = self.application.archive
        search_pending = self.cohort is None and bool(
            self.participant.text().strip() or self.required or self.records
            or self.modalities or self.filters
        )
        dialog = ParticipantExportDialog(
            archive.field_tables, self.report.get("participants", 0), self.cohort, self,
            search_pending=search_pending,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        filename, file_format = QFileDialog.getSaveFileName(
            self, "Save participant table", "participants.csv", "CSV (*.csv);;TSV (*.tsv)"
        )
        if not filename:
            return
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix(".tsv" if file_format.startswith("TSV") else ".csv")
            if path.exists() and QMessageBox.question(
                self, "Replace existing file?", f"Replace {path.name}?"
            ) != QMessageBox.StandardButton.Yes:
                return
        options = dialog.options()
        self.start(
            lambda _progress, cancelled: archive.export_participants(path, cancelled=cancelled, **options),
            lambda saved: self.result.setText(f"Participant table saved to {saved}"),
            message="Exporting participant table…",
        )

    def inspect_selected(self):
        """Open the case for the single highlighted participant."""
        selected = self.table.selectionModel().selectedRows()
        if len(selected) == 1:
            self.inspect(selected[0])

    def inspect(self, index):
        """Load the selected participant's case away from the desktop thread."""
        row = self.model.record(index)
        if row and (cohort := self.cohort) and not self.busy:
            message = self.result.text()
            self.start(
                lambda _progress, cancelled: self.application.study.inspect_participant(
                    row["id"], cohort=cohort, cancelled=cancelled
                ),
                lambda case: self._show_case(case, message),
                message="Opening participant case…",
            )

    def _show_case(self, case, message):
        self.result.setText(message)
        dialog = ParticipantCaseDialog(self.application, case, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.next_action:
            action, record_id, archive = dialog.next_action
            if action == "catalog":
                self.catalog_requested.emit(record_id)
            else:
                # None opens the study without opening a download dialog.
                self.case_requested.emit(dialog.case.cohort, record_id, archive)

    def show_coverage(self):
        """Show which sources were checked and where coverage is incomplete."""
        statuses = {
            "release_archive": "Archive listing checked",
            "metadata_table": "Participant rows read",
            "public_table_rows": "Public participant table checked",
            "indexed": "File listing checked",
            "not_discovered": "Awaiting a file listing",
            "not_checked": "Awaiting a source check",
            "no_reader": "Provider or approved local data needed",
            "not_indexed_by_manifest_builder": "Provider or approved local data needed",
        }
        rows = [
            {
                "name": self.application.catalog.get(row["record_id"])["name"],
                "status": statuses.get(row["status"], row["status"].replace("_", " ").capitalize()),
                "detail": row.get("last_error", row.get("latest_check_error", "")),
            }
            for row in self.report.get("coverage", ())
        ]
        self._show_table(
            "Archive source coverage",
            (("name", "Resource"), ("status", "Evidence"), ("detail", "Last check issue")),
            rows,
        )

    def _show_table(self, title, columns, rows):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(870, 470)
        layout = QVBoxLayout(dialog)
        model, table = self._table(columns)
        model.set_rows(rows)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def update_archive(self):
        """Run a developer archive operation in the background."""
        if not self.developer_mode:
            return
        from .maintenance import ArchiveMaintenanceDialog

        dialog = ArchiveMaintenanceDialog(self.application, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.start(
                lambda progress, cancelled: dialog.operation(progress=progress, cancelled=cancelled),
                self._maintenance_completed, updating=True, message="Running archive maintenance…",
            )

    def _maintenance_completed(self, report):
        self.maintenance_report = report
        self.last_report.show()
        self._updated(report)
        self.result.setText("Archive maintenance finished. Open Last report for details.")

    def show_maintenance_report(self):
        """Show the saved report for the latest developer operation in this window."""
        if self.maintenance_report is not None:
            show_json(self, self.maintenance_report)

    def prepare_archive(self):
        """Prepare the bundled archive in the background on first launch or upgrade."""
        archive = self.application.archive
        if archive.needs_initialization():
            self.start(
                lambda progress, cancelled: archive.initialize(
                    progress=progress, cancelled=cancelled
                ),
                self._updated,
                message="Preparing the offline participant archive…",
            )

    def _updated(self, _report):
        self.refresh()
        self.index_changed.emit()

    def start(self, operation, callback, *, updating=False, message=None):
        """Run source checks or participant queries away from the interface."""
        if self.busy:
            return
        self.worker = OperationWorker(operation)
        self._callback = callback
        self._completed = ()
        self.worker.progress.connect(self.result.setText)
        self.worker.completed.connect(self._hold_result)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.query_controls.setEnabled(False)
        self.rules.setEnabled(False)
        self.remove_condition.setEnabled(False)
        self.narrow.setEnabled(False)
        self.open_case.setEnabled(False)
        if self.update is not None:
            self.update.setEnabled(False)
        self.export_table.setEnabled(False)
        self.save.setEnabled(False)
        self.use.setEnabled(False)
        self.cancel.setVisible(updating)
        self.busy_changed.emit(True)
        self.result.setText(
            message or ("Checking HBN sources…" if updating else "Finding participants…")
        )
        self.worker.start()

    def cancel_update(self):
        if self.worker:
            self.worker.requestInterruption()

    def _failed(self, message):
        self.result.setText(message)

    def _hold_result(self, result):
        self._completed = (result,)

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.query_controls.setEnabled(True)
        self.rules.setEnabled(True)
        self.remove_condition.setEnabled(True)
        self._update_row_selection()
        if self.update is not None:
            self.update.setEnabled(True)
        self.export_table.setEnabled(bool(self.report.get("participants")))
        self.search_button.setEnabled(self._can_search())
        selected = bool(self.cohort and self.cohort.participant_ids)
        self.save.setEnabled(selected)
        self.use.setEnabled(selected)
        self.cancel.hide()
        self.busy_changed.emit(False)
        callback, completed = self._callback, self._completed
        if completed:
            callback(*completed)
