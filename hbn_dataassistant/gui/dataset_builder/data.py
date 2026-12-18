"""Local input selection and selective acquisition controls."""

import csv
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...research import Input
from ...core.catalog.assessments import assessment_unshared
from ...core.files import safe_relative
from ...core.identity import path_identity
from ...core.provenance import digest
from ...research.access import LORIS, NITRC, access_gaps
from ..provider_access import open_provider, show_access_review
from ...core.source_policy import PUBLIC_TABLE_ID_COLUMNS
from ...research.download_plan import is_downloadable_table, is_public_file, is_public_repository_table
from ...research.input_sources import import_kinds
from ...core.source_policy import has_public_manifest
from ...research.storage import format_bytes
from ...research.tables import TABLE_DELIMITERS, TEXT_ENCODINGS, read_columns
from ...providers.nitrc import LOGIN
from ..catalog.picker import ResourceField
from ..models import RecordTableModel
from .release_picker import ReleasePicker
from .download_options import FREESURFER_ALL, file_choices
from .local_files import LocalFilesDialog
from .columns import ColumnField
from ..widgets import label, wrapped
from ..workers import OperationWorker


def _choose_path(field, directory=False):
    """Open a file or folder picker for a path field."""
    if directory:
        value = QFileDialog.getExistingDirectory(None, "Select directory")
    else:
        value, _ = QFileDialog.getOpenFileName(None, "Select file")
    if value:
        field.setText(value)


def path_picker(field, directory=False):
    """Add a browse button beside an editable path."""
    picker = QWidget()
    row = QHBoxLayout(picker)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(field, 1)
    button = QPushButton("Browse…")
    button.clicked.connect(lambda: _choose_path(field, directory))
    row.addWidget(button)
    return picker


class InputDialog(QDialog):
    """Collect the file, version, and column information needed to register an input."""

    def __init__(self, application, parent=None):
        """Set up the form for an existing local HBN input."""
        super().__init__(parent)
        self.application = application
        self.setWindowTitle("Import HBN files")
        self.resize(690, 390)
        layout = QVBoxLayout(self)
        layout.addWidget(
            wrapped(
                "Choose the HBN resource that supplied these files."
            )
        )
        form = QFormLayout()
        self.name = QLineEdit()
        self.source = ResourceField(
            application.catalog, [row for row in application.catalog.search() if import_kinds(row)]
        )
        self.version = QLineEdit()
        self.kind = QComboBox()
        self.path = QLineEdit()
        path_row = QHBoxLayout()
        path_row.addWidget(self.path, 1)
        self.path_buttons = []
        for title, directory in (("File…", False), ("Folder…", True)):
            button = QPushButton(title)
            button.clicked.connect(
                lambda checked=False, directory=directory: self.choose_input(directory)
            )
            path_row.addWidget(button)
            self.path_buttons.append(button)
        self.identifier = ColumnField("Choose ID column…")
        self.path.editingFinished.connect(self.refresh_columns)
        self.encoding = QComboBox()
        for value, label in TEXT_ENCODINGS.items():
            self.encoding.addItem(label, value)
        self.delimiter = QComboBox()
        for value, label in TABLE_DELIMITERS.items():
            self.delimiter.addItem(label, value)
        self.table_note = wrapped("", "muted")
        self.missing = QLineEdit()
        self.missing.setPlaceholderText("Optional comma-separated codes for all columns")
        self.authorized = QCheckBox("I am authorized to use these data.")
        form.addRow("Input name", self.name)
        form.addRow("Catalog resource", self.source)
        form.addRow("Release or version", self.version)
        form.addRow("Data type", self.kind)
        form.addRow("Local path", path_row)
        form.addRow("Text encoding", self.encoding)
        form.addRow("Field delimiter", self.delimiter)
        form.addRow("Participant ID column", self.identifier)
        form.addRow(self.table_note)
        form.addRow("Missing value codes", self.missing)
        layout.addLayout(form)
        layout.addWidget(self.authorized)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.kind.currentIndexChanged.connect(self.update_fields)
        self.source.changed.connect(self.update_version)
        self.encoding.currentIndexChanged.connect(self.refresh_columns)
        self.delimiter.currentIndexChanged.connect(self.refresh_columns)
        self.form = form
        self.update_fields()
        self.update_version()

    def choose_input(self, directory):
        """Let the researcher choose a file or directory for the selected input type."""
        _choose_path(self.path, directory)
        self.refresh_columns()

    def update_version(self):
        """Set the reader options and release from the selected HBN source."""
        rid = self.source.record_id
        self.kind.clear()
        if rid:
            record = self.application.catalog.get(rid)
            self.version.setText(str(record.get("version") or record.get("release") or ""))
            labels = {
                "table": "Participant table (CSV / TSV)",
                "files": "Participant file folder",
                "freesurfer": "FreeSurfer statistics",
                "rbc": "RBC FreeSurfer tables",
                "bids_events": "BIDS task event tables",
            }
            for kind in import_kinds(record):
                self.kind.addItem(labels[kind], kind)
        self.kind.setEnabled(self.kind.count() > 1)
        self.update_fields()

    def refresh_columns(self):
        """Offer the actual table headers as possible participant ID columns."""
        path = Path(self.path.text()).expanduser()
        columns = []
        issue = ""
        if self.kind.currentData() == "table" and path.is_file():
            try:
                columns = read_columns(
                    path, encoding=self.encoding.currentData(), delimiter=self.delimiter.currentData()
                )
                if len(columns) < 2:
                    issue = "Only one header was found. Check the delimiter if the file has several columns."
            except (OSError, ValueError, csv.Error) as exc:
                issue = str(exc)
        preferred = PUBLIC_TABLE_ID_COLUMNS.get(self.source.record_id, "participant_id")
        self.identifier.set_columns(columns, preferred=preferred)
        self.table_note.setText(issue)
        self.form.setRowVisible(self.table_note, bool(issue))

    def update_fields(self):
        """Enable the controls that apply to the selected input type."""
        table = self.kind.currentData() == "table"
        self.path_buttons[0].setEnabled(self.kind.currentData() not in {"files", None})
        self.path_buttons[1].setEnabled(not table and self.kind.currentData() is not None)
        for widget in (self.encoding, self.delimiter, self.identifier):
            self.form.setRowVisible(widget, table)
        self.missing.setEnabled(table or self.kind.currentData() in {"rbc", "bids_events"})
        self.refresh_columns()

    def edit_table(self, item):
        """Open an existing table’s version, identifier column and missing-code settings."""
        self.setWindowTitle("Edit table setup")
        self.source.select(item.record_id)
        self.source.setEnabled(False)
        self.name.setText(item.name)
        self.name.setReadOnly(True)
        self.path.setText(item.path)
        self.path.setReadOnly(True)
        for button in self.path_buttons:
            button.setEnabled(False)
        self.kind.setEnabled(False)
        self.version.setText(item.version)
        self.missing.setText(", ".join(item.missing_codes))
        self.encoding.setCurrentIndex(self.encoding.findData(item.encoding))
        self.delimiter.setCurrentIndex(self.delimiter.findData(item.delimiter))
        self.refresh_columns()
        self.identifier.select(item.id_column)
        self.authorized.setChecked(True)

    def item(self):
        """Validate the form and construct the workspace input registration."""
        if not self.authorized.isChecked():
            raise ValueError("Confirm authorization before registering data")
        if not self.source.record_id:
            raise ValueError("Choose the catalog resource for this input.")
        if not self.path.text().strip():
            raise ValueError("Choose the HBN file or folder to import.")
        if self.kind.currentData() == "files" and not Path(self.path.text()).expanduser().is_dir():
            raise ValueError("Choose the folder containing the HBN participant files.")
        if self.kind.currentData() == "table" and not self.identifier.value:
            raise ValueError("Choose the participant ID column from the table.")
        return Input(
            self.name.text().strip(),
            self.source.record_id,
            self.path.text().strip(),
            self.kind.currentData(),
            self.version.text().strip(),
            self.identifier.value,
            tuple(value.strip() for value in self.missing.text().split(",") if value.strip()),
            encoding=self.encoding.currentData() if self.kind.currentData() == "table" else "auto",
            delimiter=self.delimiter.currentData() if self.kind.currentData() == "table" else "auto",
        )


class DownloadDialog(QDialog):
    """Choose data to download and review the transfer before it starts."""

    def __init__(self, application, parent=None, *, cohort=None, downloads=None):
        """Set up the source, cohort, and download destination controls."""
        super().__init__(parent)
        self.application = application
        self.downloads = downloads
        self.setWindowTitle("Download HBN data")
        self.resize(680, 330)
        self.request = None
        self.next_action = ""
        self.plan_worker = None
        self.plan_review = None
        self.plan_error = ""
        self.release_ids = ()
        self.picked_cohort = None
        self.picked_listing = None
        self.active_cohort = cohort
        self.case_archive = None
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        form = QFormLayout()
        self.coverage = (
            cohort.index.records_for(cohort.participant_ids, cohort.snapshots)
            if cohort and cohort.criteria.get("archive_selection")
            else {}
        )
        if cohort:
            for record_id in cohort.criteria.get("live_resource_versions", ()):
                self.coverage[record_id] = cohort.count()
        records = application.browse_resources()
        self.source_records = records
        self.matched_records = [record for record in records if record["id"] in self.coverage]
        self.source = ResourceField(application.catalog, records)
        self.observed_only = QCheckBox("Show only resources observed for these participants")
        self.observed_only.setVisible(bool(self.matched_records))
        self.observed_only.toggled.connect(self._change_source_scope)
        self.cohort = QLineEdit()
        self.cohort.setPlaceholderText("Choose a participant selection saved from the Participants page")
        self.scope = QComboBox()
        self.scope.setAccessibleName("Participants")
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self.destination = QLineEdit(str(application.settings.data_dir / "downloads"))
        self.destination.textChanged.connect(self.destination.setToolTip)
        self.contents = QComboBox()
        self.contents.setAccessibleName("Files to download")
        self.contents.currentIndexChanged.connect(self._content_changed)
        self.contents_note = wrapped("", "muted")
        self.suggested_destination = ""
        self.terms = QCheckBox("I have checked the source access and use conditions.")
        self.source_note = wrapped("", "muted")
        form.addRow("Data resource", self.source)
        form.addRow("Files to download", self.contents)
        form.addRow("", self.contents_note)
        form.addRow("Participants", self.scope)
        form.addRow("", self.source_note)
        self.cohort_picker = path_picker(self.cohort)
        form.addRow("Saved selection", self.cohort_picker)
        participant_actions = QHBoxLayout()
        self.release_picker = QPushButton("Choose IDs…")
        self.release_picker.clicked.connect(self._choose_release_participants)
        participant_actions.addWidget(self.release_picker)
        self.criteria_button = QPushButton("Find participants by criteria…")
        self.criteria_button.clicked.connect(self._find_participants)
        participant_actions.addWidget(self.criteria_button)
        participant_actions.addStretch()
        form.addRow("", participant_actions)
        self.destination_picker = path_picker(self.destination, True)
        form.addRow("Destination folder", self.destination_picker)
        self.form = form
        layout.addLayout(form)
        layout.addWidget(self.observed_only)
        layout.addWidget(self.terms)
        self.plan_status = wrapped("Checking available files and download sizes…", "muted")
        self.plan_status.hide()
        layout.addWidget(self.plan_status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.review_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.review_button.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.source.changed.connect(self.update_source)
        self.update_source()

    def _change_source_scope(self, observed_only):
        self.source.set_records(self.matched_records if observed_only else self.source_records)

    def _action(self, record):
        """Find the next usable step for this resource and account state."""
        if record["access"] == LORIS:
            if assessment_unshared(record):
                return "", "Unavailable", "The HBN assessment inventory lists this measure as unshared in Release 11."
            return "loris", "Access and import…", "LORIS access and an approved export are required."
        if record["access"] == NITRC and self.application.nitrc.supports_release(record):
            status = self.application.nitrc.status
            if status.browser_required:
                return "nitrc_browser", "Open NITRC in browser…", status.notice
            if self.application.nitrc.signed_in or record["id"] in self.coverage:
                return "download", "Review download", ""
            return "nitrc", "Sign in to NITRC…", "This release requires NITRC project access."
        if is_public_file(record) or is_public_repository_table(record) or has_public_manifest(record):
            return "download", "Review download", ""
        if record.get("url") and record["access"] not in {"unavailable", "not_available"}:
            return "provider", "Open provider…", "This resource is supplied by its provider."
        return "", "Unavailable", "The catalog lists this resource for reference."

    def update_source(self):
        """Set up file and participant choices for the selected resource."""
        self.release_ids = ()
        self.picked_cohort = None
        self.picked_listing = None
        self.release_picker.hide()
        self.criteria_button.hide()
        self.form.setRowVisible(self.scope, False)
        self.form.setRowVisible(self.cohort_picker, False)
        self.cohort_picker.setEnabled(False)
        with QSignalBlocker(self.scope), QSignalBlocker(self.contents):
            self.scope.clear()
            self.contents.clear()
        self.form.setRowVisible(self.contents, False)
        self.form.setRowVisible(self.contents_note, False)
        self.suggested_destination = ""
        rid = self.source.record_id
        if not rid:
            self.form.setRowVisible(self.destination_picker, False)
            self.review_button.setText("Review download")
            self.review_button.setEnabled(False)
            self.terms.hide()
            self.source_note.hide()
            return
        record = self.application.catalog.get(rid)
        action, caption, status = self._action(record)
        self.review_button.setEnabled(bool(action))
        self.review_button.setText(caption)
        self.form.setRowVisible(self.destination_picker, action == "download")
        self.terms.setVisible(action == "download")
        self.terms.setChecked(False)
        if action != "download":
            self.source_note.setText(status)
            self.source_note.show()
            return
        if is_public_file(record) or is_public_repository_table(record):
            self._describe_shared_file(record)
        else:
            self._set_file_choices(record)
            self._set_participant_choices(record)
        self._content_changed()

    def _describe_shared_file(self, record):
        """Explain how a shared table or ZIP relates to the study selection."""
        profile = self.application.guide.for_resource(record["id"])
        notes = [profile.access_note, profile.license_note]
        if self.active_cohort and is_downloadable_table(record):
            notes.append("This file is shared. In Filters you can keep rows for your selected participants.")
        if self.active_cohort and "eeg_downsampled" in record.get("data_type_ids", ()):
            notes.append("The transfer includes the whole ZIP. Review shows coverage for your selected participants.")
        self.source_note.setText("\n".join(line for line in notes if line))
        self.source_note.setVisible(any(notes))

    def _set_file_choices(self, record):
        """Show the file groups that the resource actually publishes."""
        with QSignalBlocker(self.contents):
            for choice in file_choices(record):
                self.contents.addItem(choice.label, choice)
        self.form.setRowVisible(self.contents, True)

    def _content_changed(self):
        """Describe the files and suggest a destination specific to their contents."""
        choice = self.contents.currentData()
        self.contents_note.setText(choice.description if choice else "")
        self.form.setRowVisible(self.contents_note, choice is not None)
        rid = self.source.record_id
        if rid:
            suffix = choice.folder_suffix if choice else ""
            destination = str(self.application.settings.data_dir / "downloads" / (rid + suffix))
            if not self.suggested_destination or self.destination.text() == self.suggested_destination:
                self.destination.setText(destination)
                self.destination.setCursorPosition(0)
            self.suggested_destination = destination

    def _set_participant_choices(self, record):
        """Offer the participant selection methods available for this source."""
        native = record["access"] == NITRC
        with QSignalBlocker(self.scope):
            if self.active_cohort:
                count = self.active_cohort.count()
                noun = "participant" if count == 1 else "participants"
                self.scope.addItem(f"Current selection · {count:,} {noun}", "current")
            if not native or self.application.nitrc.signed_in:
                self.scope.addItem("Everyone with these files", "full")
                self.scope.addItem("Choose participant IDs", "release" if native else "picked")
            self.scope.addItem("Use a saved selection", "saved")
        self.form.setRowVisible(self.scope, True)
        self.criteria_button.setVisible(has_public_manifest(record))
        self._scope_changed()

    def _scope_changed(self):
        """Explain whose files are included and prompt for any missing selection."""
        mode = self.scope.currentData()
        self.cohort_picker.setEnabled(mode == "saved")
        self.form.setRowVisible(self.cohort_picker, mode == "saved")
        selecting = mode in {"release", "picked"}
        self.release_picker.setVisible(selecting)
        count = len(self.release_ids)
        if mode == "picked":
            count = self.picked_cohort.count() if self.picked_cohort else 0
        self.release_picker.setText(f"Change selection · {count:,} selected" if count else "Choose IDs…")
        if mode is not None:
            self.review_button.setEnabled(not selecting or count > 0)
        messages = {
            "saved": "Choose a selection saved from the Participants page. A saved group is also called a cohort.",
            "release": "Choose IDs from this release.",
            "picked": "Choose IDs from the published participant list. Review shows coverage for the files you picked.",
            "full": "Review shows how many participants and files are included, and the space they need.",
            "current": "Use the group selected in Participants.",
        }
        note = messages.get(mode, "")
        if mode == "current" and self.source.record_id in self.coverage:
            found = self.coverage[self.source.record_id]
            count = self.active_cohort.count()
            noun = "participant" if count == 1 else "participants"
            note = f"Files listed for {found:,} of {count:,} selected {noun}."
        self.source_note.setText(note)
        self.source_note.setVisible(bool(note))

    def _choose_release_participants(self):
        """Pick IDs from the provider listing and retain its revision for review."""
        record_id = self.source.record_id
        public = self.scope.currentData() == "picked"
        selected = self.release_ids
        load = None
        if public:
            selected = self.picked_cohort.participant_ids if self.picked_cohort else ()
            preview = self.picked_listing
            load = lambda: preview or self.application.archive.select(records=(record_id,), check_listings=True)
        dialog = ReleasePicker(
            self.application.study, record_id, self, selected=selected, load=load,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            ids = tuple(sorted(dialog.selected))
            if public:
                self.picked_listing = dialog.cohort
                self.picked_cohort = replace(dialog.cohort, participant_ids=ids)
            else:
                self.release_ids = ids
            self._scope_changed()

    def _find_participants(self):
        """Continue in Participants with filters and keep the download choices."""
        self.next_action = "find_participants"
        super().accept()

    def restore_choices(self, file_choice, destination):
        """Restore the file group and destination after a participant search."""
        for index in range(self.contents.count()):
            if self.contents.itemData(index) == file_choice:
                self.contents.setCurrentIndex(index)
                break
        if destination is not None:
            self.destination.setText(destination)
            self.destination.setCursorPosition(0)

    @property
    def input_kind(self):
        """Choose the study reader for the files reviewed in this form."""
        if choice := self.contents.currentData():
            return choice.kind
        record = self.application.catalog.get(self.request.record_id)
        return "table" if is_downloadable_table(record) else ""

    def accept(self):
        """Validate the form before checking the release and its sizes in the background."""
        if self.plan_worker is not None:
            return
        try:
            record_id = self.source.record_id
            if not record_id:
                raise ValueError("Choose a data resource")
            action, _, _ = self._action(self.application.catalog.get(record_id))
            if action != "download":
                if action:
                    self.next_action = action
                    super().accept()
                return
            if not self.terms.isChecked():
                raise ValueError("Confirm the source conditions before downloading")
            if not self.destination.text().strip():
                raise ValueError("Choose the destination folder")
            destination = Path(self.destination.text()).expanduser().resolve()
            if self.downloads and (title := self.downloads.conflict(destination, include_inputs=True)):
                raise ValueError(f"{title} is already using that location. Choose another destination.")
            record = self.application.catalog.get(record_id)
            direct = is_public_file(record) or is_public_repository_table(record)
            mode = None if direct else self.scope.currentData()
            cohort_path = self.cohort.text().strip() if mode == "saved" else None
            cohort = None
            if mode == "saved":
                if not cohort_path:
                    raise ValueError("Choose a participant selection saved from the Participants page.")
                cohort = self.application.load_cohort(cohort_path)
            elif mode == "picked":
                cohort = self.picked_cohort
                if cohort is None:
                    raise ValueError("Choose at least one participant ID.")
            elif (mode == "current" or is_downloadable_table(record)
                  or (direct and "eeg_downsampled" in record.get("data_type_ids", ()))):
                cohort = self.active_cohort
            elif mode == "release" and not self.release_ids:
                raise ValueError("Choose participants from this release.")
        except (ValueError, KeyError, OSError) as exc:
            QMessageBox.warning(self, "Cannot plan download", str(exc))
            return
        ids = self.release_ids if mode == "release" else None
        choice = self.contents.currentData()
        features_only = bool(choice and choice.kind == "rbc")
        events_only = bool(choice and choice.kind == "bids_events")
        self.plan_review = None
        self.plan_error = ""
        self.plan_worker = OperationWorker(
            lambda _progress, _cancelled: self._plan(
                record_id, cohort, ids, features_only, destination,
                full_collection=mode == "full", events_only=events_only,
                suffixes=choice.suffixes if choice else (),
                repository_files_only=bool(mode == "full" and choice and choice.repository_only),
            )
        )
        self.plan_worker.completed.connect(self._plan_completed)
        self.plan_worker.failed.connect(self._plan_failed)
        self.plan_worker.finished.connect(self._show_download_review)
        self.setEnabled(False)
        self.plan_status.show()
        self.plan_worker.start()

    def done(self, result):
        """Keep the worker attached to the dialog until the check finishes."""
        if self.plan_worker is None:
            super().done(result)

    def use_case_archive(self, path):
        """Scope this review and its destination to one listed participant archive."""
        safe_relative(path)
        if not self.active_cohort or self.active_cohort.count() != 1 or self.scope.currentData() != "current":
            raise ValueError("Choose a single participant before reviewing an archive.")
        self.case_archive = path
        self.source.setEnabled(False)
        self.observed_only.hide()
        self.form.setRowVisible(self.scope, False)
        self.form.setRowVisible(self.contents, False)
        self.form.setRowVisible(self.contents_note, False)
        self.criteria_button.hide()
        self.source_note.setText(f"One listed archive · {Path(path).name}")
        base = self.application.settings.data_dir / "downloads" / self.source.record_id
        pid, = self.active_cohort.participant_ids
        self.destination.setText(str(base / f"{pid}-{digest(path)[:10]}"))
        self.destination.setCursorPosition(0)

    def _plan(self, record_id, cohort, ids, features_only, destination, *,
              full_collection=False, events_only=False, suffixes=(), repository_files_only=False):
        """Build the plan and coverage report without accessing UI controls."""
        request = self.application.study.plan_download(
            record_id, cohort=cohort, participant_ids=ids, features_only=features_only,
            full_collection=full_collection,
            events_only=events_only,
            suffixes=(self.case_archive,) if self.case_archive is not None else suffixes,
            repository_files_only=repository_files_only,
        )
        if self.case_archive is not None and tuple(file.path for file in request.files) != (self.case_archive,):
            raise ValueError("The exact archive could not be confirmed in the current listing.")
        participants = cohort.participant_ids if cohort else ids
        rows = access_gaps(
            self.application, record_ids=(record_id,), cohort=cohort, participants=participants,
            download_plan=request,
        )
        space = self.application.study.estimate_download(request, destination, probe_sizes=True)
        return request, rows, participants, space

    def _plan_completed(self, review):
        self.plan_review = review

    def _plan_failed(self, message):
        self.plan_error = message

    def _show_download_review(self):
        """Restore the form controls and ask for approval after planning completes."""
        self.plan_worker.deleteLater()
        self.plan_worker = None
        self.setEnabled(True)
        self.plan_status.hide()
        if self.plan_review is None:
            QMessageBox.warning(self, "Cannot plan download", self.plan_error)
            return
        self.request, rows, participants, space = self.plan_review
        record = self.application.catalog.get(self.request.record_id)
        if space["known_download_bytes"] > space["available_bytes"]:
            summary = self._transfer_summary(space, confirm=False)
            summary += "\n\nChoose a drive with more free space or narrow the file or participant selection."
            QMessageBox.warning(self, "Insufficient disk space", summary)
            return
        if record["access"] == NITRC and not self.application.nitrc.signed_in:
            reply = QMessageBox.question(
                self,
                "Download estimate",
                self._transfer_summary(space, confirm=False)
                + "\n\nSign in to NITRC to download this release?",
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.next_action = "nitrc"
                super().accept()
            return
        waiting = bool(self.downloads and self.downloads.busy)
        if show_access_review(
            self,
            self.application,
            rows,
            title="Confirm download",
            summary=self._transfer_summary(space),
            participants=participants,
            confirm_label="Queue download" if waiting else (
                "Use existing files" if self._reuse_all(space) else "Download"
            ),
        ):
            super().accept()

    def _transfer_summary(self, space, *, confirm=True):
        """Show expected transfer size and how much of a selected cohort is covered."""
        summary = self.request.summary()
        count = summary["files"]
        lines = []
        if self.case_archive is not None:
            lines.append("Participant archive")
        elif choice := self.contents.currentData():
            lines.append(choice.label)
        lines.append(f"{count:,} {'file' if count == 1 else 'files'}")
        size = space["known_download_bytes"]
        unknown = space["unknown_download_files"]
        if unknown:
            transfer = f"at least {format_bytes(size)}" if size else "total unknown"
        else:
            transfer = format_bytes(size)
        lines.append(f"Estimated transfer: {transfer}")
        lines.append(f"Free space at destination: {format_bytes(space['available_bytes'])}")
        if space["reusable_files"]:
            lines.append(f"Files with a local receipt: {space['reusable_files']:,}")
        if unknown:
            noun = "file" if unknown == 1 else "files"
            lines.append(f"{unknown:,} {noun} with an unknown size. The transfer may be larger.")
        if summary["requested_participants"]:
            record = self.application.catalog.get(self.request.record_id)
            coverage = "Matching participant rows" if is_downloadable_table(record) else "Participants with files"
            lines.append(
                f"{coverage}: {summary['participants']:,} of {summary['requested_participants']:,}"
            )
        elif summary["participants"]:
            lines.append(f"HBN participants identified: {summary['participants']:,}")
            if self.request.record_id == "rbc_freesurfer":
                unlinked = sum(
                    item.path.endswith(FREESURFER_ALL.suffixes) and not path_identity(item.path)
                    for item in self.request.files
                )
                if unlinked:
                    lines.append(f"Also includes {unlinked:,} files with unmapped participant IDs.")
        sources = [self.application.catalog.get(rid)["name"] for rid in summary["sources"]]
        lines.append(" · ".join(sources))
        if confirm:
            action = "Use existing files in" if self._reuse_all(space) else "Download to"
            lines.extend(("", f"{action} {self.destination.text()}?"))
            if self.downloads and self.downloads.busy:
                lines.append("This job will start after the earlier jobs.")
        return "\n".join(lines)

    def _reuse_all(self, space):
        return bool(self.request.files) and space["reusable_files"] == len(self.request.files)


class DataPage(QWidget):
    """Show registered workspace inputs and provide import and download actions."""

    changed = Signal()
    inputs_added = Signal()
    continue_requested = Signal()
    download_requested = Signal(object, object, str)
    nitrc_requested = Signal()
    find_participants_requested = Signal(str, object, str)

    def __init__(self, application, *, downloads=None):
        """Set up the input list and its editing controls."""
        super().__init__()
        self.application = application
        self.downloads = downloads
        self.cohort = None
        self.local_datasets = application.datasets
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(12)
        actions = QHBoxLayout()
        download = QPushButton("Download HBN data…")
        download.setObjectName("primary")
        download.clicked.connect(self.download)
        actions.addWidget(download)
        imported = QPushButton("Import HBN files…")
        menu = QMenu(imported)
        menu.addAction("Approved LORIS table…", lambda: self.add(loris=True))
        menu.addAction("Existing HBN files…", lambda: self.add())
        imported.setMenu(menu)
        actions.addWidget(imported)
        local = QPushButton("Downloads and exports…")
        local.clicked.connect(self.open_local_files)
        actions.addWidget(local)
        actions.addStretch()
        self.edit_button = QPushButton("Edit table setup…")
        self.edit_button.clicked.connect(self.edit)
        actions.addWidget(self.edit_button)
        self.remove_button = QPushButton("Remove from study")
        self.remove_button.setToolTip("Keep the original files on disk.")
        self.remove_button.clicked.connect(self.remove)
        actions.addWidget(self.remove_button)
        layout.addLayout(actions)
        self.empty = self._empty_state()
        layout.addWidget(self.empty, 1)
        self.model = RecordTableModel(
            (
                ("source_label", "HBN resource"),
                ("name", "Study name"),
                ("kind", "Type"),
            ),
            self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().resizeSection(1, 150)
        self.table.horizontalHeader().resizeSection(2, 145)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.selectionModel().currentRowChanged.connect(self._selection_changed)
        layout.addWidget(self.table, 1)
        self.input_details = wrapped("", "muted")
        layout.addWidget(self.input_details)
        self.continue_button = QPushButton("Continue to filters")
        self.continue_button.setObjectName("primary")
        self.continue_button.clicked.connect(self.continue_requested)
        layout.addWidget(self.continue_button, alignment=Qt.AlignmentFlag.AlignRight)
        self.refresh()

    def _empty_state(self):
        """Show the two ways to start when the workspace has no inputs."""
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addStretch()
        layout.addWidget(
            label("Add data to your study", "subheading"), alignment=Qt.AlignmentFlag.AlignHCenter
        )
        hint = wrapped(
            "Download HBN data or import an approved HBN export for this study.", "muted"
        )
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)
        layout.addStretch()
        return card

    def _selection_changed(self, current, previous):
        """Enable actions appropriate to the selected registration."""
        row = self.model.record(current)
        self.remove_button.setEnabled(row is not None)
        self.edit_button.setEnabled(bool(row and row["input_kind"] == "table"))
        self.remove_button.setVisible(row is not None)
        self.edit_button.setVisible(bool(row and row["input_kind"] == "table"))
        self.input_details.setVisible(row is not None)
        if row:
            self.input_details.setText(f"{row['version']} · {row['path']}")

    def refresh(self):
        """Reload the registrations displayed in the input table."""
        inputs = self.application.workspace.inputs()
        labels = {
            "table": "Participant table",
            "files": "Participant files",
            "rbc": "RBC tables",
            "bids_events": "BIDS event tables",
            "freesurfer": "FreeSurfer statistics",
        }
        source_names = {record["id"]: record["name"] for record in self.application.catalog.search()}
        self.model.set_rows([
            {
                **asdict(item), "kind": labels[item.kind], "input_kind": item.kind,
                "source_label": source_names.get(item.record_id, item.record_id),
            }
            for item in inputs
        ])
        self.table.setVisible(bool(inputs))
        self.empty.setVisible(not inputs)
        self.continue_button.setVisible(bool(inputs))
        self._selection_changed(self.table.currentIndex(), None)

    def edit(self):
        """Change interpretation of a registered CSV without moving or copying it."""
        row = self.model.record(self.table.currentIndex())
        if row is None:
            return
        item = next(item for item in self.application.workspace.inputs() if item.name == row["name"])
        dialog = InputDialog(self.application, self)
        dialog.edit_table(item)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.application.workspace.update_table(dialog.item())
                self.refresh()
                self.changed.emit()
            except (ValueError, KeyError, OSError) as exc:
                QMessageBox.warning(self, "Table setup unchanged", str(exc))

    def add(
        self,
        checked=False,
        *,
        request=None,
        destination=None,
        kind=None,
        loris=False,
        record_id=None,
    ):
        """Return whether a local input was registered, with setup from a download if given."""
        dialog = InputDialog(self.application, self)
        if loris:
            dialog.setWindowTitle("Import approved LORIS CSV")
            dialog.source.set_records([
                row for row in self.application.catalog.search(access=LORIS) if import_kinds(row)
            ])
            dialog.source.select("loris")
            dialog.kind.setCurrentIndex(dialog.kind.findData("table"))
            dialog.kind.setEnabled(False)
        if record_id is not None:
            record = self.application.catalog.get(record_id)
            dialog.source.select(record_id)
            dialog.kind.setCurrentIndex(
                dialog.kind.findData("table" if record["access"] == LORIS else "files")
            )
        if request is not None:
            dialog.source.select(request.record_id)
            dialog.name.setText(request.record_id.replace(".", "_"))
            dialog.version.setText(request.version)
            dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
            dialog.path.setText(
                str(destination / request.files[0].path if kind == "table" else destination)
            )
            dialog.refresh_columns()
            dialog.authorized.setChecked(True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            self.application.workspace.register(dialog.item())
        except (ValueError, KeyError, OSError) as exc:
            QMessageBox.warning(self, "Input not registered", str(exc))
            return False
        self.refresh()
        (self.inputs_added if request is not None else self.changed).emit()
        return True

    def remove(self):
        """Remove the selected registration and refresh the input list."""
        row = self.model.record(self.table.currentIndex())
        if row:
            self.application.workspace.remove(row["name"])
            self.refresh()
            self.changed.emit()

    def open_local_files(self):
        """Manage app-created files independently of imported research inputs."""
        guard = None if self.downloads is None else lambda path: self.downloads.conflict(path, include_inputs=True)
        dialog = LocalFilesDialog(self.local_datasets, self, guard=guard)
        dialog.exec()
        if dialog.changed:
            self.refresh()
            self.changed.emit()

    def download(
        self, checked=False, *, record_id=None, archive=None, file_choice=None,
        destination=None, participant_selection=None,
    ):
        """Open the download form and send the confirmed plan to the dataset builder."""
        if not self.isEnabled():
            return
        cohort = self.cohort if participant_selection is None else participant_selection
        dialog = DownloadDialog(self.application, self, cohort=cohort, downloads=self.downloads)
        if record_id is not None:
            if not dialog.source.select(record_id):
                QMessageBox.information(
                    self, "Download unavailable", "This resource cannot be downloaded here."
                )
                return
        dialog.restore_choices(file_choice, destination)
        if archive is not None:
            try:
                dialog.use_case_archive(archive)
            except ValueError as exc:
                QMessageBox.warning(self, "Cannot review archive", str(exc))
                return
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if dialog.next_action == "find_participants":
                self.find_participants_requested.emit(
                    dialog.source.record_id, dialog.contents.currentData(), dialog.destination.text(),
                )
                return
            if dialog.next_action:
                self._open_access_action(dialog.next_action, dialog.source.record_id)
                return
            self.download_requested.emit(
                dialog.request, Path(dialog.destination.text()).expanduser().resolve(), dialog.input_kind,
            )

    def _open_access_action(self, action, record_id):
        """Ask for the account or approved input required by the selected resource."""
        if action == "nitrc":
            self.nitrc_requested.emit()
        elif action == "nitrc_browser":
            open_provider(LOGIN)
        elif action == "provider":
            open_provider(self.application.catalog.get(record_id)["url"])
        elif action == "loris":
            decision = QMessageBox(self)
            decision.setWindowTitle("LORIS access and import")
            decision.setText("Obtain an approved export of this assessment in LORIS.")
            provider = decision.addButton("Open LORIS", QMessageBox.ButtonRole.ActionRole)
            imported = decision.addButton("Import approved CSV…", QMessageBox.ButtonRole.AcceptRole)
            decision.addButton(QMessageBox.StandardButton.Cancel)
            decision.exec()
            if decision.clickedButton() is imported:
                self.add(loris=True, record_id=record_id)
            elif decision.clickedButton() is provider:
                open_provider(self.application.catalog.get("loris")["url"])
