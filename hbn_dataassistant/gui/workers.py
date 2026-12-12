"""Run research work away from the Qt event loop."""

from PySide6.QtCore import QThread, Signal


class OperationWorker(QThread):
    """Run an operation that accepts progress and cancellation callbacks."""

    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(str)
    transfer_progress = Signal(object)

    def __init__(self, operation):
        """Store a callable to run with the worker's progress and cancellation callbacks."""
        super().__init__()
        self.operation = operation
        self.was_interrupted = False

    def run(self):
        """Return the result or report an error through queued Qt signals."""
        try:
            result = self.operation(self.progress.emit, self.isInterruptionRequested)
        except Exception as exc:
            self.was_interrupted = isinstance(exc, InterruptedError)
            self.failed.emit(str(exc))
        else:
            self.completed.emit(result)
