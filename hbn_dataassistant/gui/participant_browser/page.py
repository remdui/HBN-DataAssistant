"""Find participants in the offline HBN archive or start from local study data."""

from pathlib import Path
from dataclasses import replace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..catalog.presentation import type_label
from ..condition_labels import describe_condition
from ..models import RecordTableModel
from ..widgets import label, wrapped
from ..workers import OperationWorker
from ...participant_archive.listings import PUBLIC_AGE_SOURCE
from .conditions import AgeDialog, ConditionDialog
from .types import MeasurementDialog


class ParticipantsPage(QWidget):
    """Keep availability criteria separate from the data chosen for download."""

    use_requested = Signal(object)
    local_requested = Signal()
    busy_changed = Signal(bool)
    index_changed = Signal()

    def __init__(self, application):
        super().__init__()
        self.application = application
        self.worker = None
        self.cohort = None
        self.required = set()
        self.filters = []
        self.age = None
        self.report = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        title = QHBoxLayout()
        heading = QVBoxLayout()
        heading.addWidget(label("Participants", "heading"))
        heading.addWidget(
            wrapped("Find participants across HBN, then choose the data you need.", "muted")
        )
        title.addLayout(heading, 1)
        title.addWidget(self._button("Start from local data…", self.local_requested.emit))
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
        layout.addWidget(self.rules)
        self.remove_condition = self._button("Remove selected condition", self.remove_rule)
        self.remove_condition.hide()
        layout.addWidget(self.remove_condition)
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
        self.save = self._button("Save cohort…", self.save_cohort)
        self.narrow = self._button("Keep selected rows", self.keep_selected_rows)
        self.narrow.setEnabled(False)
        self.table.selectionModel().selectionChanged.connect(self._update_row_selection)
        self.use = self._button("Choose data to download…", self.use_cohort, primary=True)
        self.cancel = self._button("Cancel update", self.cancel_update)
        self.cancel.hide()
        action.addWidget(self.save)
        action.addWidget(self.narrow)
        action.addWidget(self.cancel)
        action.addStretch()
        action.addWidget(self.use)
        layout.addLayout(action)
        self.participant.textChanged.connect(self._criteria_changed)
        self.mri.toggled.connect(self._criteria_changed)
        self.eeg.toggled.connect(self._criteria_changed)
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
        self.update = self._button("Update archive…", self.update_archive)
        row.addWidget(self.coverage)
        row.addWidget(self.update)
        return row

    def _criteria(self):
        criteria = QVBoxLayout()
        row = QHBoxLayout()
        self.participant = QLineEdit()
        self.participant.setPlaceholderText("Participant ID (optional)")
        self.participant.returnPressed.connect(self.search)
        row.addWidget(self.participant, 1)
        self.mri = QCheckBox("Has MRI")
        self.eeg = QCheckBox("Has EEG")
        row.addWidget(self.mri)
        row.addWidget(self.eeg)
        self.search_button = self._button("Find participants", self.search, primary=True)
        row.addWidget(self.search_button)
        criteria.addLayout(row)
        row = QHBoxLayout()
        self.age_button = self._button("Age range…", self.choose_age)
        row.addWidget(self.age_button)
        self.measurements = self._button("Measurements…", self.choose_measurements)
        self.add_condition = self._button("Add table condition…", self.choose_condition)
        row.addWidget(self.measurements)
        row.addWidget(self.add_condition)
        self.clear = self._button("Clear filters", self.clear_filters)
        row.addStretch()
        row.addWidget(self.clear)
        criteria.addLayout(row)
        return criteria

    def refresh(self):
        """Refresh coverage and clear results when the active evidence changes."""
        archive = self.application.archive
        self.report = archive.status() if archive.root.is_dir() else {}
        count = self.report.get("participants", 0)
        self.status.setText(
            f"{count:,} participant IDs in the offline archive"
            if count
            else "The offline archive is empty. Update it to collect source listings."
        )
        self.search_button.setEnabled(bool(count))
        self.coverage.setEnabled(bool(self.report))
        self.age_button.setEnabled(
            any(
                row["record_id"] == PUBLIC_AGE_SOURCE and row["status"] == "metadata_table"
                for row in self.report.get("coverage", ())
            )
        )
        self.age_button.setToolTip(
            "" if self.age_button.isEnabled() else "Update the archive to add the public age table."
        )
        self.cohort = None
        self.model.set_rows([])
        self.save.setEnabled(False)
        self.use.setEnabled(False)
        self.result.setText(
            "Choose what participants should have, then find matches." if count else ""
        )
        self.refresh_local()

    def refresh_local(self):
        """Enable table conditions when the workspace has approved tables."""
        self.add_condition.setEnabled(
            any(item.kind == "table" for item in self.application.workspace.inputs())
        )
        self.add_condition.setToolTip(
            "" if self.add_condition.isEnabled() else "Add an approved local participant table first."
        )

    def choose_measurements(self):
        """Let researchers narrow a modality to particular scans or measurements."""
        dialog = MeasurementDialog(
            self.application.catalog.section("data_types"), self.required, self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.required = dialog.selected
            self.measurements.setText(
                f"Measurements ({len(self.required)})…" if self.required else "Measurements…"
            )
            self._criteria_changed()

    def choose_condition(self):
        """Add a condition on an approved local participant table."""
        tables = [item for item in self.application.workspace.inputs() if item.kind == "table"]
        dialog = ConditionDialog(tables, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            rule = dialog.rule
            self.filters.append(rule)
            self.rules.addItem(describe_condition(rule))
            self.rules.show()
            self.rules.setCurrentRow(len(self.filters) - 1)
            self.remove_condition.show()
            self._criteria_changed()

    def remove_rule(self):
        """Remove one table condition without clearing the rest of the search."""
        row = self.rules.currentRow()
        if row >= 0:
            self.filters.pop(row)
            self.rules.takeItem(row)
            self.rules.setVisible(bool(self.filters))
            self.remove_condition.setVisible(bool(self.filters))
            self._criteria_changed()

    def choose_age(self):
        """Filter by the age recorded in the public participant table."""
        dialog = AgeDialog(self.age, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.age = dialog.years
            self.age_button.setText(f"Age {self.age[0]:g}–{self.age[1]:g}…")
            self._criteria_changed()

    def clear_filters(self):
        """Return to the initial participant search."""
        self.participant.clear()
        self.mri.setChecked(False)
        self.eeg.setChecked(False)
        self.filters.clear()
        self.age = None
        self.age_button.setText("Age range…")
        self.required.clear()
        self.rules.clear()
        self.rules.hide()
        self.remove_condition.hide()
        self.measurements.setText("Measurements…")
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
            "age": self.age,
            "participant": self.participant.text().strip(),
            "require": tuple(self.required),
            "modalities": tuple(
                name for name, box in (("MRI", self.mri), ("EEG", self.eeg)) if box.isChecked()
            ),
            "filters": tuple(self.filters),
        }

        def find(_progress, _cancelled):
            cohort = archive.select(**criteria)
            availability = cohort.availability()
            for modality in ("MRI", "EEG"):
                for pid in cohort.index.release_members(modality, cohort.snapshots):
                    if pid in availability:
                        availability[pid][modality + " archive"] = ["membership_only"]
            return cohort, availability

        self.start(find, self.show_cohort)

    def show_cohort(self, result):
        """Display matched IDs and measurements read from their source evidence."""
        self.cohort, availability = result
        self.model.set_rows(
            [
                {
                    "id": pid,
                    "measurements": ", ".join(
                        item if item.endswith(" archive") else type_label(item)
                        for item in availability.get(pid, {})
                    )
                    or "No measurement files observed",
                }
                for pid in self.cohort.participant_ids
            ]
        )
        count = self.cohort.count()
        matched = f"{count:,} matching {'participant' if count == 1 else 'participants'}"
        self.result.setText(
            f"{matched} · Double-click a row to see its source files." if count else matched
        )
        self.save.setEnabled(bool(count))
        self.use.setEnabled(bool(count))
        self._update_row_selection()

    def _update_row_selection(self):
        rows = self.table.selectionModel().selectedRows()
        self.narrow.setEnabled(bool(self.cohort and 0 < len(rows) < self.cohort.count()))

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
        name, _ = QFileDialog.getSaveFileName(self, "Save cohort", "", "JSON (*.json)")
        if name and self.cohort:
            try:
                self.cohort.save(Path(name))
            except OSError as exc:
                QMessageBox.warning(self, "Could not save cohort", str(exc))

    def inspect(self, index):
        """Show the source entries that establish availability for one participant."""
        row = self.model.record(index)
        if row and self.cohort:
            files = self.cohort.index.files([row["id"]], snapshots=self.cohort.snapshots)
            rows = [
                {
                    "source": self.application.catalog.get(item["record_id"])["name"],
                    "path": item["path"],
                    "measurement": (
                        type_label(item["data_type"]) if item["data_type"] else "Archive membership"
                    ),
                }
                for item in files
            ]
            self._show_table(
                row["id"],
                (("source", "Resource"), ("path", "File"), ("measurement", "Evidence")),
                rows,
            )

    def show_coverage(self):
        """Show which sources were checked and where coverage is incomplete."""
        statuses = {
            "release_archive": "Archive listing checked",
            "metadata_table": "Participant rows read",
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
        """Check published listings in the background without downloading scans."""
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Update the offline archive")
        dialog.setText(
            "Read HBN’s published file listings and small participant tables. "
            "A full recheck can take time for large collections."
        )
        missing = dialog.addButton("Check missing sources", QMessageBox.ButtonRole.AcceptRole)
        all_sources = dialog.addButton("Recheck all sources", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(missing)
        dialog.exec()
        selected = dialog.clickedButton()
        if selected not in (missing, all_sources):
            return
        archive = self.application.archive
        refresh = selected == all_sources
        self.start(
            lambda progress, cancelled: archive.update(
                refresh=refresh, progress=progress, cancelled=cancelled
            ),
            self._updated,
            updating=True,
        )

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
        self.worker.progress.connect(self.result.setText)
        self.worker.completed.connect(callback)
        self.worker.failed.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.query_controls.setEnabled(False)
        self.update.setEnabled(False)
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

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.query_controls.setEnabled(True)
        self.update.setEnabled(True)
        self.search_button.setEnabled(bool(self.report.get("participants")))
        selected = bool(self.cohort and self.cohort.participant_ids)
        self.save.setEnabled(selected)
        self.use.setEnabled(selected)
        self.cancel.hide()
        self.busy_changed.emit(False)
