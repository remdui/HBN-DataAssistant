"""A case view for reviewing one HBN participant."""

from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QPushButton, QTabWidget, QVBoxLayout

from ....research.participant_case import inspect_case_archive
from ...dataset_builder.destination import choose_destination
from ...widgets import label, wrapped
from ...workers import OperationWorker
from .panels import FilesPanel, MeasurementsPanel, SourcesPanel
from .archive import ArchiveContentsDialog


class ParticipantCaseDialog(QDialog):
    """Review local rows and recordings, then export or start a scoped study."""

    def __init__(self, application, case, parent=None):
        super().__init__(parent)
        self.application = application
        self.study = application.study
        self.operation = None
        self.next_action = None
        self.setWindowTitle("Participant case")
        self.resize(990, 680)
        layout = QVBoxLayout(self)
        layout.addWidget(label(case.participant_id, "heading"))
        self.summary = wrapped("", "muted")
        layout.addWidget(self.summary)
        records = {record["id"]: record for record in application.catalog.search()}
        self.tabs = QTabWidget()
        self.measurements = MeasurementsPanel()
        self.local = FilesPanel(records)
        self.sources = SourcesPanel(records)
        self.tabs.addTab(self.measurements, "Measurements")
        self.tabs.addTab(self.local, "Local files")
        self.tabs.addTab(self.sources, "HBN sources")
        layout.addWidget(self.tabs, 1)
        self.sources.catalog.clicked.connect(lambda: self._source_action("catalog"))
        self.sources.download.clicked.connect(lambda: self._source_action("download"))
        self.sources.load.clicked.connect(self._load_values)
        self.local.inspect_archive.connect(self._inspect_archive)
        self.status = wrapped("", "muted")
        self.status.hide()
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        self.issues = QPushButton("Local input issues…")
        self.issues.clicked.connect(self._show_issues)
        footer.addWidget(self.issues)
        footer.addStretch()
        self.dataset = QPushButton("Use in Dataset builder")
        self.dataset.clicked.connect(lambda: self._leave("dataset"))
        footer.addWidget(self.dataset)
        self.export = QPushButton("Export case ZIP…")
        self.export.setObjectName("primary")
        self.export.setToolTip("Save the participant’s tables and file list. Recordings stay in their current locations.")
        self.export.clicked.connect(self._export)
        footer.addWidget(self.export)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self._set_case(case)

    def _set_case(self, case):
        self.case = case
        self.summary.setText(
            f"{len(case.tables):,} measurement tables · {len(case.files):,} local files · "
            f"{len(case.sources):,} HBN resources"
        )
        self.measurements.set_case(case)
        self.local.set_case(case)
        self.sources.set_case(case)
        self.issues.setVisible(bool(case.issues))
        self.issues.setText(f"Local input issues ({len(case.issues):,})…")
        if case.tables:
            self.tabs.setCurrentWidget(self.measurements)
        elif case.files or case.packages:
            self.tabs.setCurrentWidget(self.local)
        else:
            self.tabs.setCurrentWidget(self.sources)

    def _show_issues(self):
        message = QMessageBox(self)
        message.setWindowTitle("Local input issues")
        message.setText("Some registered inputs or package receipts could not be read.")
        message.setDetailedText("\n".join(self.case.issues))
        message.exec()

    def _source_action(self, action):
        if source := self.sources.selected():
            archive = self.sources.selected_archive() if action == "download" else None
            self._leave(action, source["record_id"], archive)

    def _leave(self, action, record_id=None, archive=None):
        self.next_action = action, record_id, archive
        self.accept()

    def _load_values(self):
        if not (source := self.sources.selected()):
            return
        rid = source["record_id"]
        case = self.case

        def load(_progress, cancelled):
            tables = self.application.archive.field_tables
            if not tables.has_values(rid):
                tables.download(rid)
            return self.study.inspect_participant(case.participant_id, cohort=case.cohort, cancelled=cancelled)

        self._start(load, self._public_ready, "Loading a public table…")

    def _public_ready(self, case):
        self._set_case(case)
        self.status.setText("Public table loaded.")

    def _inspect_archive(self, path):
        def finish(case):
            self.case = case
            entries = case.archive_members[str(path)]
            self.status.setText(f"{len(entries):,} participant files in {path.name}.")
            ArchiveContentsDialog(path.name, entries, self).exec()

        self._start(
            lambda _progress, cancelled: inspect_case_archive(self.case, path, cancelled=cancelled),
            finish, "Reading archive contents…",
        )

    def _export(self):
        path = choose_destination(
            self, container="zip", directory=self.application.settings.data_dir,
            name=self.case.participant_id + "-case",
        )
        if path is not None:
            self._start(
                lambda _progress, cancelled: self.study.export_participant(self.case, path, cancelled=cancelled),
                lambda result: self.status.setText(f"Case saved to {result}"),
                "Writing the case ZIP…",
            )

    def _start(self, operation, complete, message):
        if self.operation is not None:
            return
        self.status.setText(message)
        self.status.show()
        self.operation = OperationWorker(operation)
        self.operation.completed.connect(complete)
        self.operation.failed.connect(self.status.setText)
        self.operation.finished.connect(self._finished)
        self._set_working(True)
        self.operation.start()

    def _set_working(self, working):
        for widget in (self.tabs, self.dataset, self.export, self.close_button):
            widget.setEnabled(not working)

    def _finished(self):
        self.operation.deleteLater()
        self.operation = None
        self._set_working(False)

    def reject(self):
        """Keep the dialog alive until any active file operation finishes."""
        if self.operation is None:
            super().reject()
