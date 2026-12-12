"""Forms for maintaining the HBN participant archive in developer mode."""

from functools import partial

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
    QMessageBox, QSpinBox, QVBoxLayout,
)

from ..dataset_builder.data import path_picker
from ..widgets import wrapped


class ArchiveMaintenanceDialog(QDialog):
    """Choose one archive operation and gather just the options it needs."""

    TASKS = (
        ("update", "Check public sources",
         "Read published listings and small participant tables. Leave resources empty to check all supported sources.",
         ("resources", "tables_only", "refresh", "signed_in")),
        ("rebuild", "Rebuild from local evidence",
         "Rebuild the searchable archive from the source evidence on this computer.", ()),
        ("audit", "Inspect and discard public files",
         "Record sizes, fields and archive contents within a transfer budget.",
         ("resources", "audit_scope", "cohort", "budget", "per_file", "refresh", "authorized")),
        ("inspect", "Inspect a native NITRC release",
         "Enter one release ID. Leave participant IDs empty to resume inspection across the release.",
         ("resources", "participants", "budget", "authorized")),
        ("stage", "Stage an archive release",
         "Prepare a public candidate and a source approval template from the evidence collected here.",
         ("resources", "destination")),
        ("bundle", "Package a reviewed release",
         "Package the candidate with its completed redistribution approvals.",
         ("candidate", "approvals", "destination")),
        ("rebase", "Carry evidence to a revised catalog",
         "Verify that the catalog changes leave the reviewed data sources and access policies intact.",
         ("previous_catalog", "destination")),
    )

    def __init__(self, application, parent=None):
        super().__init__(parent)
        self.application = application
        self.operation = None
        self.setWindowTitle("Participant archive maintenance")
        self.resize(650, 310)
        layout = QVBoxLayout(self)
        self.task = QComboBox()
        for key, name, _, _ in self.TASKS:
            self.task.addItem(name, key)
        layout.addWidget(self.task)
        self.description = wrapped("", "muted")
        layout.addWidget(self.description)
        self.form = QFormLayout()
        self.rows = {}
        self.entries = {}
        self._options()
        layout.addLayout(self.form)
        layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Run")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.task.currentIndexChanged.connect(self._show_options)
        self._show_options()

    def _options(self):
        self._row("resources", "Catalog resource IDs", QLineEdit())
        self._row("participants", "Participant IDs", QLineEdit())
        self.entries["resources"].setPlaceholderText("Separate IDs with a space")
        self.entries["participants"].setPlaceholderText("Separate IDs with a space")
        scope = QComboBox()
        for title, key in (("Specified resources", ""), ("Public tables", "public_tables"),
                           ("All direct public files", "public_files")):
            scope.addItem(title, key)
        self._row("audit_scope", "Files to inspect", scope)
        for key, title, size in (("budget", "Total transfer limit (MiB)", 64),
                                 ("per_file", "Per-file transfer limit (MiB)", 16)):
            spin = QSpinBox()
            spin.setRange(1, 100000)
            spin.setValue(size)
            self._row(key, title, spin)
        for key, title in (
            ("refresh", "Refresh sources already checked"),
            ("tables_only", "Only public filter tables"),
            ("signed_in", "Use my approved NITRC session for native listings"),
            ("authorized", "I am authorized to inspect the selected data."),
        ):
            self._row(key, "", QCheckBox(title))
        for key, title, directory in (
            ("cohort", "Saved cohort (optional)", False), ("candidate", "Candidate folder", True),
            ("approvals", "Completed approvals JSON", False), ("destination", "Output folder", True),
            ("previous_catalog", "Previous catalog folder", True),
        ):
            entry = QLineEdit()
            self._row(key, title, entry, path_picker(entry, directory))

    def _row(self, key, label, widget, row=None):
        self.entries[key] = widget
        self.rows[key] = row if row is not None else widget
        self.form.addRow(label, self.rows[key])

    def _show_options(self):
        _, _, description, visible = self.TASKS[self.task.currentIndex()]
        self.description.setText(description)
        for key, row in self.rows.items():
            self.form.setRowVisible(row, key in visible)

    def accept(self):
        """Validate the form before moving the chosen operation to a worker."""
        try:
            self.operation = self._operation()
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Cannot start maintenance", str(exc))
            return
        super().accept()

    def _operation(self):
        task = self.task.currentData()
        api = self.application.maintenance
        entries = self.entries
        records = entries["resources"].text().replace(",", " ").split()
        budget = entries["budget"].value() * 1024**2
        refresh = entries["refresh"].isChecked()
        if task == "update":
            return partial(api.update_archive, targets=records, refresh=refresh,
                           public_tables=entries["tables_only"].isChecked(),
                           signed_in=entries["signed_in"].isChecked())
        if task == "rebuild":
            return api.rebuild_archive
        if task in {"audit", "inspect"} and not entries["authorized"].isChecked():
            raise ValueError("Confirm that the source terms allow inspection.")
        if task == "audit":
            return self._audit(api, records, budget, refresh)
        if task == "inspect":
            if len(records) != 1:
                raise ValueError("Enter one native NITRC release ID.")
            participants = entries["participants"].text().replace(",", " ").split()
            return partial(api.inspect_release, records[0], participants=participants or None,
                           max_bytes=budget, authorized=True)
        return self._release_operation(api, task, records)

    def _audit(self, api, records, budget, refresh):
        entries = self.entries
        scope = entries["audit_scope"].currentData()
        if not (scope or records):
            raise ValueError("Enter resource IDs or choose a public file group.")
        cohort = entries["cohort"].text().strip()
        return partial(
            api.audit_files, records, authorized=True, refresh=refresh, max_bytes=budget,
            per_file_bytes=entries["per_file"].value() * 1024**2,
            public_tables=scope == "public_tables", public_files=scope == "public_files",
            cohort=self.application.load_cohort(cohort) if cohort else None,
        )

    def _release_operation(self, api, task, records):
        def path(key):
            value = self.entries[key].text().strip()
            if not value:
                raise ValueError("Fill in each folder or file path before running this task.")
            return value

        destination = path("destination")
        if task == "stage":
            return partial(api.stage_release, destination, targets=records)
        if task == "bundle":
            candidate, approvals = path("candidate"), path("approvals")
            return lambda **_: api.bundle_release(candidate, destination, approvals=approvals)
        previous = path("previous_catalog")
        return lambda **_: api.rebase_release(previous, destination)
