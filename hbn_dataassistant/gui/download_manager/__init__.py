"""Follow, stop, and retry transfers without leaving the research workspace."""

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QSplitter,
    QTableView, QVBoxLayout, QWidget,
)

from ...research.storage import format_bytes
from ..models import RecordTableModel
from ..widgets import label, wrapped
from .jobs import DownloadJob, PHASES, byte_progress, time_remaining


class DownloadManager(QDialog):
    """A modeless view of active and previous downloads in this session."""

    stop_requested = Signal()
    activity_changed = Signal(bool)

    def __init__(self, source_name, parent=None):
        super().__init__(parent)
        self.source_name = source_name
        self.jobs = []
        self.active = None
        self.stopping = False
        self.setWindowTitle("Downloads")
        self.resize(990, 615)
        layout = QVBoxLayout(self)
        layout.addWidget(label("Downloads", "heading"))
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        self.history = QListWidget()
        self.history.setObjectName("downloadHistory")
        self.history.setAccessibleName("Download history")
        self.history.setMinimumWidth(200)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history.currentRowChanged.connect(self._select)
        splitter.addWidget(self.history)

        panel = QWidget()
        right = QVBoxLayout(panel)
        self.title = wrapped("No downloads yet", "subheading")
        right.addWidget(self.title)
        self.destination = wrapped("", "muted")
        self.destination.setTextFormat(Qt.TextFormat.PlainText)
        self.destination.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        right.addWidget(self.destination)
        self.detail = wrapped("", "muted")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        right.addWidget(self.detail)
        self.overall, self.overall_bar = self._progress_row(right, "Overall progress")
        self.current, self.current_bar = self._progress_row(right, "Current file progress")
        self.rate = wrapped("", "muted")
        right.addWidget(self.rate)
        self.files = RecordTableModel(
            (("path", "File"), ("status", "Status"), ("bytes", "Size or progress")), self,
        )
        grid = QTableView()
        grid.setAccessibleName("Download files")
        grid.setModel(self.files)
        grid.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        grid.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        grid.verticalHeader().hide()
        grid.verticalHeader().setDefaultSectionSize(27)
        grid.setAlternatingRowColors(True)
        grid.horizontalHeader().setStretchLastSection(True)
        grid.setColumnWidth(0, 330)
        grid.setColumnWidth(1, 150)
        right.addWidget(grid, 1)
        splitter.addWidget(panel)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([225, 735])

        actions = QHBoxLayout()
        self.folder = QPushButton("Open download folder")
        self.folder.clicked.connect(self._open_folder)
        actions.addWidget(self.folder)
        actions.addStretch()
        self.retry = QPushButton("Retry")
        self.retry.clicked.connect(self._retry)
        actions.addWidget(self.retry)
        self.stop = QPushButton("Stop download")
        self.stop.clicked.connect(self.stop_requested.emit)
        actions.addWidget(self.stop)
        close = QPushButton("Close")
        close.setToolTip("Hide this window and keep transfers running")
        close.clicked.connect(self.hide)
        actions.addWidget(close)
        layout.addLayout(actions)
        timer = QTimer(self)
        timer.timeout.connect(self._refresh_rate)
        timer.start(1000)
        self._select()

    @staticmethod
    def _progress_row(layout, name):
        label_widget = QLabel()
        label_widget.setTextFormat(Qt.TextFormat.PlainText)
        label_widget.setWordWrap(True)
        bar = QProgressBar()
        bar.setObjectName("downloadProgress")
        bar.setAccessibleName(name)
        bar.setTextVisible(False)
        bar.setFixedHeight(12)
        layout.addWidget(label_widget)
        layout.addWidget(bar)
        return label_widget, bar

    def show_manager(self):
        """Show the manager without blocking the main window."""
        self.show()
        self.raise_()
        self.activateWindow()

    def begin(self, title, destination, retry=None):
        """Start tracking a confirmed download or a saved plan with downloads."""
        self.stopping = False
        self._add(DownloadJob(title, Path(destination), retry))
        self.activity_changed.emit(True)
        self.show_manager()

    def _add(self, job):
        self.jobs.append(job)
        self.active = len(self.jobs) - 1
        item = QListWidgetItem(self._caption(job))
        item.setSizeHint(QSize(0, 49))
        self.history.addItem(item)
        self.history.setCurrentRow(self.active)

    def update(self, event):
        """Update the active job or add the next source used by a saved plan."""
        if self.active is None:
            return
        job = self.jobs[self.active]
        if event.phase == "started":
            if job.last is not None:
                job.status = "Complete"
                self._refresh_caption(self.active)
                job = DownloadJob(self.source_name(event.record_id), event.destination)
                self._add(job)
            else:
                job.title = self.source_name(event.record_id)
        changed = job.update(event)
        if self.stopping:
            job.status = "Stopping…"
        self._refresh_caption(self.active)
        if self.history.currentRow() == self.active:
            if event.phase == "started":
                self.files.set_rows(job.files)
            elif changed is not None:
                self.files.dataChanged.emit(self.files.index(changed, 0), self.files.index(changed, 2))
            self._render(job)

    def request_stop(self):
        """Show that cancellation is waiting for the current I/O to finish."""
        if self.active is not None:
            self.stopping = True
            job = self.jobs[self.active]
            job.status = "Stopping…"
            self._refresh_caption(self.active)
            if self._selected() is job:
                self._render(job)

    def finish(self, status, detail=""):
        """Retain the result and offer a retry for an interrupted direct download."""
        if self.active is None:
            return
        index = self.active
        job = self.jobs[index]
        self.active = None
        self.stopping = False
        job.finish(status, detail)
        self._refresh_caption(index)
        self._select()
        self.activity_changed.emit(False)

    @staticmethod
    def _caption(job):
        return f"{job.title}\n{job.status}"

    def _refresh_caption(self, index):
        item = self.history.item(index)
        job = self.jobs[index]
        item.setText(self._caption(job))
        item.setToolTip(f"{self._caption(job)}\n{job.destination}")

    def _selected(self):
        index = self.history.currentRow()
        return self.jobs[index] if 0 <= index < len(self.jobs) else None

    def _select(self):
        job = self._selected()
        self.files.set_rows(job.files if job else [])
        self._render(job)

    @staticmethod
    def _bar(bar, received, expected, *, active, done):
        if expected is None and active:
            bar.setRange(0, 0)
            return
        bar.setRange(0, 1000)
        fraction = min(999, received * 1000 // expected) if expected else 0
        bar.setValue(1000 if done else fraction)

    def _render(self, job):
        self.title.setText(job.title if job else "No downloads yet")
        active = job is not None and self.active == self.history.currentRow()
        event = job.last if job else None
        location = str(job.destination) if job else ""
        if event and event.temporary:
            location = f"Temporary input · {location}" if job.destination.is_dir() else "Temporary input removed"
        self.destination.setText(location)
        self.detail.setText((job.detail or job.status) if job else "")
        self.folder.setEnabled(bool(job and job.destination.is_dir()))
        self.retry.setVisible(bool(job and job.retry and job.status in {"Stopped", "Failed"}))
        self.retry.setEnabled(self.active is None)
        self.stop.setVisible(active)
        self.stop.setEnabled(active and not self.stopping)
        self.stop.setText("Stop study" if active and job.retry is None else "Stop download")
        if event is None:
            self.overall.setText("Preparing files…" if active else "")
            self.current.setText("")
            self.rate.setText("")
            self.overall_bar.setVisible(active)
            self.current_bar.hide()
            self._bar(self.overall_bar, 0, None, active=active, done=False)
            return
        noun = "file" if event.total_files == 1 else "files"
        count = f"{event.files_done:,} of {event.total_files:,} {noun} verified"
        reuse = f" · {event.reused_files:,} reused" if event.reused_files else ""
        self.overall.setText(f"{count}{reuse} · {byte_progress(event.bytes_ready, event.total_bytes)}")
        self.overall_bar.show()
        self._bar(self.overall_bar, event.bytes_ready, event.total_bytes, active=active,
                  done=event.files_done == event.total_files)
        self._render_current(job, event, active)
        self._refresh_rate()

    def _render_current(self, job, event, active):
        current = active and event.file_index is not None and event.files_done < event.total_files
        self.current_bar.setVisible(current)
        self.current.setText(f"{job.files[event.file_index]['path']} · {byte_progress(event.file_bytes, event.file_size)}"
                             if current else "")
        expected = None if event.phase == "repository" else event.file_size
        self._bar(self.current_bar, event.file_bytes, expected, active=active,
                  done=event.phase in {"saved", "reused"})

    def _refresh_rate(self):
        job = self._selected()
        active = job is not None and self.active == self.history.currentRow()
        event = job.last if active and not self.stopping else None
        if event and event.phase == "receiving" and monotonic() - job.updated_at > 4:
            rate = "Waiting for data…"
        elif event and event.bytes_per_second:
            rate = f"{format_bytes(int(event.bytes_per_second))}/s"
            if event.seconds_remaining is not None:
                rate += f" · About {time_remaining(event.seconds_remaining)} left"
        elif event and event.phase == "repository":
            rate = "DataLad reports completion when the file is ready."
        else:
            rate = ""
        self.rate.setText(rate)

    def _retry(self):
        if job := self._selected():
            if self.active is None and job.retry:
                job.retry()

    def _open_folder(self):
        if (job := self._selected()) and job.destination.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.destination)))
