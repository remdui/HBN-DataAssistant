"""Choose participants from a published source listing."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from ..widgets import wrapped
from ..workers import OperationWorker
from ...participants import Cohort


class ReleasePicker(QDialog):
    """Load the listing in the background and keep selections across searches."""

    def __init__(self, study, record_id, parent=None, *, selected=(), load=None):
        super().__init__(parent)
        self.setWindowTitle("Choose participants")
        self.resize(510, 540)
        self.selected = set(selected)
        self.ids = ()
        self.cohort = None
        layout = QVBoxLayout(self)
        layout.addWidget(wrapped("Search for IDs and tick the participants you need. Selections stay checked between searches."))
        self.status = wrapped("Checking the participant list…", "muted")
        layout.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a participant ID")
        self.search.textChanged.connect(self._show_matches)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemChanged.connect(self._change_selection)
        layout.addWidget(self.list, 1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Use selected participants")
        self.confirm.setEnabled(False)
        layout.addWidget(self.buttons)
        self.worker = OperationWorker(
            lambda _progress, _cancelled: load() if load is not None else study.release_participants(record_id)
        )
        self.worker.completed.connect(self._load)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(self._finished)
        QTimer.singleShot(0, self.worker.start)

    def done(self, result):
        """Keep the worker alive until the release check returns."""
        if self.worker is None:
            super().done(result)

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.confirm.setEnabled(bool(self.selected and self.ids))

    def _load(self, participants):
        if isinstance(participants, Cohort):
            self.cohort = participants
            participants = participants.participant_ids
        self.ids = participants
        self.selected.intersection_update(participants)
        self._show_matches()
        if not participants:
            self.status.setText("This source has no listed participant IDs.")

    def _show_matches(self):
        query = self.search.text().strip().casefold()
        self.list.clear()
        for pid in self.ids:
            if query not in pid.casefold():
                continue
            item = QListWidgetItem(pid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if pid in self.selected else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        if self.ids:
            self._show_count()

    def _change_selection(self, item):
        if item.checkState() == Qt.CheckState.Checked:
            self.selected.add(item.text())
        else:
            self.selected.discard(item.text())
        self._show_count()

    def _show_count(self):
        self.status.setText(
            f"{len(self.selected):,} selected · {len(self.ids):,} participants in this source"
        )
        self.confirm.setEnabled(self.worker is None and bool(self.selected))
