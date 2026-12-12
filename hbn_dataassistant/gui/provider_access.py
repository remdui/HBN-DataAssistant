"""Provider credentials and access review dialogs for the desktop app."""

from urllib.parse import urlencode

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..providers.nitrc import LOGIN, PROJECT_ACCESS, REGISTER, _release_url
from ..research.access import LORIS, NITRC, access_gaps, registered_loris_inputs
from .widgets import label, wrapped
from .workers import OperationWorker

LORIS_URL = "https://data.healthybrainnetwork.org/main.php"
DUA_URL = "https://redcap.link/HBN_DUA"

STATUS = {
    "signed_out": "NITRC signed out",
    "credentials_rejected": "NITRC sign-in was not accepted",
    "project_unconfirmed": "NITRC signed in · access checked per release",
    "project_confirmed": "NITRC project access confirmed",
    "unavailable": "NITRC sign-in could not be verified.",
}
REASONS = {
    "nitrc_sign_in_required": "Sign in to NITRC to check this release",
    "nitrc_project_access_unconfirmed": "NITRC project access unconfirmed",
    "nitrc_provider_unavailable": "NITRC session could not be verified",
    "nitrc_browser_verification_required": "NITRC is requesting browser verification",
    "use_nitrc_browser": "Download through NITRC and add the local files",
    "release_inventory_not_checked": "Release inventory has not been checked",
    "cohort_members_not_listed": "Some selected participants are outside the verified release listing",
    "clinical_export_required": "Approved LORIS CSV export needed",
    "clinical_measure_unshared": "Not shared in Release 11",
    "clinical_table_not_in_selected_inputs": "Registered local table is outside the export inputs",
    "clinical_rows_missing_in_loaded_table": "Some selected participants have no loaded rows",
    "local_csv_registered_check_instruments": "Local CSV registered · check the instrument coverage",
    "local_csv_loaded_check_instruments": "Local CSV loaded · check the instrument coverage",
    "no_indexed_files_for_scope": "No files observed for this selection in the pinned index",
    "cohort_members_without_indexed_files": "Some selected participants have no observed files in the pinned index",
    "cohort_members_without_planned_files": "Some selected participants have no files in this download",
}


def open_provider(url):
    QDesktopServices.openUrl(QUrl(url))


def nitrc_status_message(status):
    """Prefer the provider's specific connectivity or session notice."""
    return status.notice or STATUS[status.state]


class ProviderAccess(QWidget):
    changed = Signal()
    import_requested = Signal()

    def __init__(self, application, parent=None):
        super().__init__(parent)
        self.application = application
        self.session = application.nitrc
        self.worker = None
        layout = QVBoxLayout(self)
        layout.addWidget(label("Provider access", "subheading"))
        self.status = wrapped("")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.sign_in_button = QPushButton("Sign in to NITRC…")
        self.retry_button = QPushButton("Retry NITRC connection")
        self.browser_button = QPushButton("Open NITRC in browser")
        self.sign_out_button = QPushButton("Sign out")
        for button, callback in (
            (self.sign_in_button, self.sign_in),
            (self.retry_button, lambda: self.start(self.session.restore)),
            (self.browser_button, lambda: open_provider(LOGIN)),
            (self.sign_out_button, lambda: self.start(self.session.sign_out)),
            (QPushButton("Register"), lambda: open_provider(REGISTER)),
            (QPushButton("Request project access"), lambda: open_provider(PROJECT_ACCESS)),
        ):
            button.clicked.connect(callback)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.clinical = wrapped("")
        layout.addWidget(self.clinical)
        buttons = QHBoxLayout()
        for title, action in (
            ("Open LORIS", lambda: open_provider(LORIS_URL)),
            ("Request LORIS access", lambda: open_provider(DUA_URL)),
            ("Import approved CSV…", self.import_requested.emit),
        ):
            button = QPushButton(title)
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.refresh()

    @property
    def busy(self):
        return self.worker is not None

    def sign_in(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Sign in to NITRC")
        form = QFormLayout(dialog)
        username, password = QLineEdit(), QLineEdit()
        password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Login name", username)
        form.addRow("Password", password)
        browser = QPushButton("Open NITRC in browser")
        browser.clicked.connect(lambda: open_provider(LOGIN))
        form.addRow(browser)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            login_name, secret = username.text(), password.text()
            password.clear()
            self.start(lambda: self.session.sign_in(login_name, secret))

    def start(self, action):
        if self.busy:
            return
        self.worker = OperationWorker(lambda _progress, _cancelled: action())
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(self.finished)
        self.refresh()
        self.worker.start()

    def failed(self, message):
        QMessageBox.warning(self, "Provider access", message)

    def finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.refresh()
        self.changed.emit()

    def refresh(self):
        status = self.session.status
        message = nitrc_status_message(status)
        if status.state in ("project_confirmed", "project_unconfirmed"):
            message += (
                " · session remembered"
                if status.remembered
                else " · session ends when the app closes"
            )
        if status.state == "signed_out" and status.remembered:
            message += " · retry sign-out to clear the saved session"
        elif status.state == "unavailable" and status.remembered:
            message += " Your saved sign-in is still available."
        self.status.setText("Checking NITRC access…" if self.busy else message)
        self.sign_in_button.setVisible(not status.browser_required)
        self.sign_in_button.setEnabled(not self.busy)
        self.browser_button.setVisible(status.browser_required)
        self.retry_button.setVisible(status.state == "unavailable" and status.remembered)
        self.retry_button.setEnabled(not self.busy)
        self.sign_out_button.setEnabled(
            not self.busy and (status.remembered or status.state != "signed_out")
        )
        imported = []
        for item in registered_loris_inputs(self.application):
            record = self.application.catalog.get(item.record_id)
            imported.append(record.get("loris_instrument") or record["name"])
        self.clinical.setText(
            "LORIS local exports · " + ", ".join(sorted(set(imported)))
            if imported
            else "LORIS · no approved CSVs registered"
        )


def show_access_review(
    parent,
    application,
    rows=None,
    *,
    title="HBN data access",
    summary="",
    participants=None,
    import_resource=None,
    confirm_label="Continue",
):
    """Show aggregate coverage and offer provider or local import actions."""
    rows = access_gaps(application) if rows is None else rows

    class AccessDialog(QDialog):
        def done(self, result):
            if getattr(self, "worker", None) is None:
                super().done(result)

    dialog = AccessDialog(parent)
    dialog.setWindowTitle(title)
    width, height = (1020, 500) if rows else (440, 150)
    dialog.resize(width, height)
    if not rows:
        dialog.setMinimumWidth(width)
    layout = QVBoxLayout(dialog)
    if summary:
        description = wrapped(summary)
        margins = layout.contentsMargins()
        text_width = width - margins.left() - margins.right()
        description.setMinimumHeight(description.heightForWidth(text_width))
        layout.addWidget(description)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        if summary
        else QDialogButtonBox.StandardButton.Close
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if summary:
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(confirm_label)
    if not rows:
        layout.addWidget(wrapped("No access gaps found for the selected data."))
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted
    layout.addWidget(
        wrapped(
            "Counts apply to the listed source. Other distributions can contain overlapping data."
        )
    )
    table = QTableWidget(len(rows), 4, dialog)
    table.setHorizontalHeaderLabels(
        ("Resource", "Access and coverage", "Observed count", "Release total")
    )
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    table.horizontalHeader().setStretchLastSection(True)

    def set_row(index):
        row = rows[index]
        resource = f"{row['name']} · {row['record_id']}"
        if row["instrument"]:
            resource += f" · {row['instrument']}"
        count, total = row["observed_cohort_participants"], row["cohort_participants"]
        listing = row["observed_listing_participants"]
        if total is not None:
            observed = (
                "Cohort count unknown" if count is None else f"{count:,} of {total:,} in cohort"
            )
        else:
            observed = "Unknown" if listing is None else f"{listing:,} observed in listing"
        source = row["observed_count_source"]
        if source and (count is not None or listing is not None):
            label = "Loaded table" if source == "loaded_local_table" else source.replace("_", " ")
            observed += "\n" + label
        reported = row["provider_reported_release_participants"]
        for col, value in enumerate(
            (
                resource,
                REASONS[row["reason"]],
                observed,
                "—" if reported is None else f"{reported:,}",
            )
        ):
            table.setItem(index, col, QTableWidgetItem(value))

    for index in range(len(rows)):
        set_row(index)
    for col, width in enumerate((300, 330, 155, 140)):
        table.setColumnWidth(col, width)
    table.resizeRowsToContents()
    layout.addWidget(table)

    def record_at(index):
        return application.catalog.get(rows[index]["record_id"]) if index >= 0 else None

    def open_selected():
        record = record_at(table.currentRow())
        if record is None:
            return
        if record["access"] == NITRC:
            try:
                target = _release_url(record)
            except ValueError:
                QMessageBox.warning(dialog, "NITRC release", "This release URL is unsupported.")
            else:
                open_provider(LOGIN + "?" + urlencode({"return_to": target}))
        elif record["access"] == LORIS:
            open_provider(LORIS_URL)

    def check_listing():
        index = table.currentRow()
        record = record_at(index)
        if record is None or getattr(dialog, "worker", None) is not None:
            return

        def update_count():
            listed = application.nitrc.public_membership[record["id"]]
            row = rows[index]
            if row["observed_count_source"] == "verified_nitrc_listing":
                return
            row["observed_listing_participants"] = len(listed)
            row["observed_cohort_participants"] = (
                len(listed.intersection(participants)) if participants is not None else None
            )
            row["observed_count_source"] = "public_nitrc_archive_listing"
            set_row(index)
            table.resizeRowToContents(index)

        def finish():
            dialog.worker.deleteLater()
            dialog.worker = None
            check.setText("Check selected release listing")
            update_provider_button(table.currentRow())

        dialog.worker = OperationWorker(
            lambda _progress, _cancelled: application.nitrc.observe_public_membership(record)
        )
        queued = Qt.ConnectionType.QueuedConnection
        dialog.worker.completed.connect(update_count, queued)
        dialog.worker.failed.connect(
            lambda message: QMessageBox.warning(dialog, "NITRC listing", message), queued
        )
        dialog.worker.finished.connect(finish, queued)
        check.setEnabled(False)
        import_button.setEnabled(False)
        check.setText("Checking listing…")
        dialog.worker.start()

    actions = QHBoxLayout()
    provider = QPushButton("Open selected resource in provider")
    check = QPushButton("Check selected release listing")
    import_button = QPushButton("Import approved LORIS CSV…")
    import_button.setEnabled(False)

    def import_selected():
        record = record_at(table.currentRow())
        if record is not None:
            dialog.accept()
            import_resource(record["id"])

    if import_resource is not None:
        import_button.clicked.connect(import_selected)
        actions.addWidget(import_button)
    provider.setEnabled(False)
    check.setEnabled(False)

    def update_provider_button(index, *_):
        record = record_at(index)
        supported = record is not None and record["access"] in (NITRC, LORIS)
        provider.setEnabled(supported)
        import_button.setEnabled(
            record is not None
            and record["access"] == LORIS
            and getattr(dialog, "worker", None) is None
        )
        check.setEnabled(
            record is not None
            and record["access"] == NITRC
            and getattr(dialog, "worker", None) is None
        )

    table.currentCellChanged.connect(update_provider_button)
    provider.clicked.connect(open_selected)
    check.clicked.connect(check_listing)
    actions.addWidget(provider)
    actions.addWidget(check)
    layout.addLayout(actions)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted
