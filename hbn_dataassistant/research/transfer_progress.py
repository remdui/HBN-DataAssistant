"""Track the bytes and files in one reviewed download plan."""

from dataclasses import dataclass
from pathlib import Path
from time import monotonic


@dataclass(frozen=True)
class TransferProgress:
    """A download update suitable for publishing to a UI or a script."""

    destination: Path
    record_id: str
    phase: str
    file_index: int | None
    file_bytes: int
    file_size: int | None
    files_done: int
    total_files: int
    total_bytes: int | None
    bytes_ready: int
    reused_files: int
    bytes_per_second: float | None = None
    seconds_remaining: float | None = None
    files: tuple[tuple[str, int | None], ...] = ()
    temporary: bool = False


class TransferTracker:
    """Count verified files separately from bytes received for the current attempt."""

    def __init__(self, plan, destination, reusable, notify):
        self.notify = notify
        self.destination = destination
        self.record_id = plan.record_id
        self.files = tuple((file.path, file.size) for file in plan.files)
        self.sizes = [size for _, size in self.files]
        self.unknown = sum(size is None for size in self.sizes)
        self.total = sum(size or 0 for size in self.sizes)
        self.saved = 0
        self.done = 0
        self.reused = 0
        self.reusable = set(reusable)
        self.pending_reuse_bytes = sum(size or 0 for path, size in self.files if path in self.reusable)
        self.index = None
        self.current = 0
        self.started_at = 0.0
        self.last_update = 0.0

    def start(self):
        """Publish the file list once, before verification or downloading."""
        self._emit("started", files=self.files)

    def select(self, index, *, verify):
        """Select the next file and distinguish checksum verification from transport."""
        self.index = index
        self.current = 0
        self._emit("checking" if verify else "connecting")

    def attempt(self):
        """Reset the current-file bytes when starting or retrying a source."""
        self.current = 0
        self.started_at = monotonic()
        self.last_update = 0.0
        self.size(self.files[self.index][1])
        self._emit("connecting")

    def size(self, size):
        """Use a trustworthy HTTP length or a verified local byte count."""
        previous = self.sizes[self.index]
        self.unknown += (size is None) - (previous is None)
        self.sizes[self.index] = size
        self.total += (size or 0) - (previous or 0)

    def receiving(self, size):
        """Publish the actual response size when available."""
        if size is not None:
            self.size(size)
        self._emit("receiving")

    def advanced(self, size, *, copying=False):
        """Track written bytes and keep UI updates bounded during fast transfers."""
        expected = self.sizes[self.index]
        if expected is not None and size > expected:
            self.size(None)
        self.current = size
        now = monotonic()
        if now - self.last_update >= 0.2:
            elapsed = now - self.started_at
            speed = size / elapsed if elapsed >= 0.5 and size and not copying else None
            self.last_update = now
            self._emit("copying" if copying else "receiving", speed=speed)

    def phase(self, phase):
        """Report a step without network byte measurements."""
        self._emit(phase)

    def finished(self, size, *, reused=False):
        """Count a file only after its checksum and receipt have been verified."""
        if reused:
            self.pending_reuse_bytes -= self.sizes[self.index] or 0
            self.reused += 1
        self.size(size)
        self.current = size
        self.done += 1
        self.saved += size
        self._emit("reused" if reused else "saved", settled=True)

    def _emit(self, phase, *, files=(), speed=None, settled=False):
        ready = self.saved + (0 if settled else self.current)
        total = None if self.unknown else self.total
        remaining = None if total is None else max(0, total - ready - self.pending_reuse_bytes)
        self.notify(TransferProgress(
            destination=self.destination, record_id=self.record_id, phase=phase, file_index=self.index,
            file_bytes=self.current, file_size=None if self.index is None else self.sizes[self.index],
            files_done=self.done, total_files=len(self.files), total_bytes=total, bytes_ready=ready,
            reused_files=self.reused, bytes_per_second=speed,
            seconds_remaining=remaining / speed if speed and remaining is not None else None,
            files=files,
        ))
