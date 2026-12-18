"""Follow, stop, and retry transfers without leaving the research workspace."""

from pathlib import PurePosixPath
from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QSplitter,
    QTableView, QVBoxLayout, QWidget,
)

from ...research.storage import format_bytes
from ..models import RecordTableModel
from ..widgets import label, wrapped
from .jobs import DownloadJob, PHASES, byte_progress, time_remaining


class DownloadFilesModel(RecordTableModel):
    """Show filenames in the grid and the complete relative path on hover."""

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.column() == 0 and role == Qt.ItemDataRole.DisplayRole:
            row = self.record(index)
            if row is not None:
                return PurePosixPath(row["path"]).name
        return super().data(index, role)


class DownloadManager(QDialog):
    """A modeless view of active and previous downloads in this session."""

    stop_requested = Signal()
    remove_requested = Signal(object)
    add_requested = Signal()

    def __init__(self, source_name, parent=None):
        super().__init__(parent)
        self.source_name = source_name
        self.jobs = []
        self.active = None
        self.stopping = False
        self.setWindowTitle("Downloads")
        self.resize(990, 615)
        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        heading.addWidget(label("Downloads", "heading"))
        self.queue_status = label("", "muted")
        heading.addWidget(self.queue_status, 1)
        self.add = QPushButton("Add download…")
        self.add.setObjectName("primary")
        self.add.clicked.connect(self.add_requested.emit)
        heading.addWidget(self.add)
        layout.addLayout(heading)
        self.notice = wrapped("", "muted")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.hide()
        layout.addWidget(self.notice)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        self.history = QListWidget()
        self.history.setObjectName("downloadHistory")
        self.history.setAccessibleName("Download history")
        self.history.setMinimumWidth(225)
        self.history.setWordWrap(True)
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
        self.files = DownloadFilesModel(
            (("path", "File"), ("status", "Status"), ("bytes", "Size or progress")), self,
        )
        grid = self.file_grid = QTableView()
        grid.setAccessibleName("Download files")
        grid.setModel(self.files)
        grid.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        grid.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        grid.setTextElideMode(Qt.TextElideMode.ElideLeft)
        grid.verticalHeader().hide()
        grid.verticalHeader().setDefaultSectionSize(27)
        grid.setAlternatingRowColors(True)
        grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        grid.setColumnWidth(1, 150)
        grid.setColumnWidth(2, 145)
        right.addWidget(grid, 1)
        right.addStretch()
        splitter.addWidget(panel)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([250, 710])

        actions = QHBoxLayout()
        self.folder = QPushButton("Open download folder")
        self.folder.clicked.connect(self._open_folder)
        actions.addWidget(self.folder)
        actions.addStretch()
        self.setup = QPushButton("Set up study input…")
        self.setup.clicked.connect(self._set_up_input)
        actions.addWidget(self.setup)
        self.retry = QPushButton("Retry")
        self.retry.clicked.connect(self._retry)
        actions.addWidget(self.retry)
        self.remove = QPushButton("Remove from queue")
        self.remove.clicked.connect(self._remove_queued)
        actions.addWidget(self.remove)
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

    def set_counts(self, active, queued):
        """Summarize running and waiting jobs independently of the selected row."""
        self.queue_status.setText(f"{active} active · {queued} queued" if active or queued else "")

    def show_notice(self, message):
        """Show a queue validation message without covering the current job."""
        self.notice.setText(message)
        self.notice.setVisible(bool(message))

    def add_queued(self, job):
        """List a confirmed job without interrupting the transfer being viewed."""
        self.show_notice("")
        self._add(job)
        if self.history.currentRow() < 0:
            self.history.setCurrentRow(len(self.jobs) - 1)

    def activate(self, job):
        """Start displaying updates for the next job in the queue."""
        self.stopping = False
        self.active = next(index for index, item in enumerate(self.jobs) if item is job)
        job.status = "Preparing"
        self._refresh_caption(self.active)
        self.history.setCurrentRow(self.active)
        self._select()

    def _add(self, job):
        self.jobs.append(job)
        item = QListWidgetItem(self._caption(job))
        item.setSizeHint(QSize(0, 62))
        item.setToolTip(f"{item.text()}\n{job.destination}")
        self.history.addItem(item)

    def remove_queued(self, job):
        """Keep a visible record of a job removed before it started."""
        index = next(index for index, item in enumerate(self.jobs) if item is job)
        job.finish("Removed", "Removed from the queue before downloading.")
        job.files.clear()
        self._refresh_caption(index)
        self._select()

    def offer_setup(self, callback):
        """Let the researcher map an unfamiliar input when convenient."""
        self.jobs[self.active].setup = callback

    def update(self, event):
        """Update the active job or add the next source used by a saved plan."""
        if self.active is None:
            return
        job = self.jobs[self.active]
        if event.phase == "started":
            if job.last is not None:
                job.status = "Complete"
                self._refresh_caption(self.active)
                job = DownloadJob(self.source_name(event.record_id), event.destination, study=job.study)
                self._add(job)
                self.activate(job)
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

    def finish(self, status, detail="", *, output=None):
        """Retain the result and offer a retry for an interrupted direct download."""
        if self.active is None:
            return
        index = self.active
        job = self.jobs[index]
        self.active = None
        self.stopping = False
        job.finish(status, "Dataset exported" if output else detail)
        job.output = output
        self._refresh_caption(index)
        self._select()

    def show_stage(self, message):
        """Show a saved study's preparation and export work between transfers."""
        if self.active is None or self.stopping:
            return
        job = self.jobs[self.active]
        if job.study and (job.last is None or job.last.files_done == job.last.total_files):
            job.detail = message
            if self._selected() is job:
                self._render(job)

    @staticmethod
    def _caption(job):
        return f"{job.status}\n{job.title}"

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
        location = str(job.output or job.destination) if job else ""
        if event and event.temporary and job.output is None:
            location = f"Temporary input · {location}" if job.destination.is_dir() else "Temporary input removed"
        self.destination.setText(location)
        self.detail.setText((job.detail or job.status) if job else "")
        self.folder.setEnabled(self._folder_path(job) is not None)
        self.folder.setText("Open export folder" if job and job.output else "Open download folder")
        self.file_grid.setVisible(bool(job and job.files))
        self.setup.setVisible(bool(job and job.setup and job.destination.is_dir()))
        self.retry.setVisible(bool(job and job.retry and job.status in {"Stopped", "Failed"}))
        queued = bool(job and job.status == "Queued")
        self.remove.setVisible(queued)
        self.stop.setVisible(active)
        self.stop.setEnabled(active and not self.stopping)
        self.stop.setText("Stop study" if active and job.study else "Stop download")
        if event is None:
            self.overall.setText("Preparing files…" if active else "Starts after earlier jobs." if queued else "")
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
        if (job := self._selected()) and job.retry:
            job.retry()

    def _remove_queued(self):
        if (job := self._selected()) and job.status == "Queued":
            self.remove_requested.emit(job)

    def _set_up_input(self):
        if (job := self._selected()) and job.setup and job.setup():
            job.setup = None
            job.detail = "Download ready in Dataset builder."
            self._select()

    def _open_folder(self):
        if folder := self._folder_path(self._selected()):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    @staticmethod
    def _folder_path(job):
        if job is None:
            return None
        path = job.output or job.destination
        if path.is_dir():
            return path
        if job.output and path.is_file():
            return path.parent
        return None
