"""Run confirmed downloads in order independently of the study editor."""

from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from ..workers import OperationWorker
from .jobs import DownloadJob, waiting_files


def overlaps(path, other):
    """Check equal, parent, and child locations before writing or deleting data."""
    path = Path(path).expanduser().resolve()
    other = Path(other).expanduser().resolve()
    return path == other or path in other.parents or other in path.parents


@dataclass(frozen=True)
class DownloadTask:
    """An approved operation and the local paths it will use."""

    title: str
    destination: Path
    run: Callable
    completed: Callable
    writes: tuple[Path, ...]
    reads: tuple[Path, ...] = ()
    retryable: bool = True
    study: bool = False
    files: tuple[tuple[str, int | None], ...] = ()


class DownloadQueue(QObject):
    """Own one transfer worker and a FIFO queue of approved jobs."""

    counts_changed = Signal(int, int)
    notice = Signal(str)

    def __init__(self, view, foreground_paths, parent=None):
        super().__init__(parent)
        self.view = view
        self.foreground_paths = foreground_paths
        self.pending = deque()
        self.current = None
        self.worker = None
        self.result = None
        self.error = None
        view.stop_requested.connect(self.stop)
        view.remove_requested.connect(self.remove)

    @property
    def busy(self):
        """Keep workspace changes guarded while jobs are active or waiting."""
        return self.current is not None or bool(self.pending)

    def _tasks(self):
        if self.current is not None:
            yield self.current[0]
        yield from (task for task, _ in self.pending)

    def conflict(self, path, *, include_inputs=False):
        """Return the job using a destination or protecting an input path."""
        for task in self._tasks():
            protected = (*task.writes, *task.reads) if include_inputs else task.writes
            if any(overlaps(path, other) for other in protected):
                return task.title
        return None

    def enqueue(self, task):
        """Reserve destinations and queue the exact request that was reviewed."""
        for path in task.writes:
            if title := self.conflict(path, include_inputs=True):
                return f"{title} is already using that location. Choose another destination."
        for path in task.reads:
            if title := self.conflict(path):
                return f"{title} is writing to a study input. Wait for that job to finish."
        writes, reads = self.foreground_paths()
        if (any(overlaps(path, other) for path in task.writes for other in (*writes, *reads))
                or any(overlaps(path, other) for path in task.reads for other in writes)):
            return "The study editor is using that location. Choose another destination or wait."
        idle = not self.busy
        retry = (lambda: self._retry(task)) if task.retryable else None
        job = DownloadJob(
            task.title, task.destination, retry=retry, status="Queued",
            study=task.study, files=waiting_files(task.files),
        )
        self.pending.append((task, job))
        self.view.add_queued(job)
        self._emit_counts()
        if idle:
            self.view.show_manager()
            self._start_next()
        return None

    def _retry(self, task):
        if error := self.enqueue(task):
            self.view.show_notice(error)
            self.notice.emit(error)

    def remove(self, job):
        """Remove a waiting job before it has opened any files."""
        for task, waiting in self.pending:
            if waiting is job:
                self.pending.remove((task, waiting))
                self.view.remove_queued(job)
                self._emit_counts()
                return

    def stop(self):
        """Stop the active operation and keep the remaining jobs waiting to run."""
        if self.worker is not None:
            self.worker.requestInterruption()
            self.view.request_stop()

    def _emit_counts(self):
        self.counts_changed.emit(int(self.current is not None), len(self.pending))

    def _start_next(self):
        if self.current is not None or not self.pending:
            return
        self.current = task, job = self.pending.popleft()
        self.result = self.error = None
        self.view.activate(job)
        worker = OperationWorker(lambda progress, cancelled: task.run(
            progress, cancelled, worker.transfer_progress.emit
        ))
        self.worker = worker
        worker.progress.connect(self.view.show_stage)
        worker.transfer_progress.connect(self.view.update)
        worker.completed.connect(self._completed)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._finished)
        self._emit_counts()
        worker.start()

    def _completed(self, result):
        self.result = result

    def _failed(self, message):
        self.error = message

    def _finished(self):
        task, _ = self.current
        worker = self.worker
        try:
            self._report_result(task, worker)
        finally:
            self.current = self.worker = None
            worker.deleteLater()
            self._emit_counts()
            QTimer.singleShot(0, self._start_next)

    def _report_result(self, task, worker):
        if self.error is not None:
            state = "Stopped" if worker.was_interrupted else "Failed"
            self.view.finish(state, self.error)
            self.notice.emit(f"{task.title} · {state}. See Downloads.")
            return
        try:
            detail = task.completed(self.result)
        except (OSError, ValueError, KeyError) as error:
            detail = f"Files saved. Could not refresh the workspace: {error}"
        self.view.finish("Complete", detail, output=task.destination if task.study else None)
        self.notice.emit(detail or f"{task.title} · Complete.")
