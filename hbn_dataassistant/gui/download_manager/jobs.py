"""Download history and byte formatting for the desktop manager."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic
from typing import Callable

from ...research.storage import format_bytes
from ...research.transfer_progress import TransferProgress


PHASES = {
    "started": "Preparing",
    "checking": "Checking local file",
    "connecting": "Connecting",
    "receiving": "Downloading",
    "repository": "Retrieving from DataLad",
    "copying": "Copying local file",
    "saved": "Downloaded",
    "reused": "Reused",
}


def byte_progress(received, expected):
    """Describe byte counts without implying a percentage for an unknown total."""
    if expected is None:
        return f"{format_bytes(received)} received · size unknown"
    return f"{format_bytes(received)} of {format_bytes(expected)}"


def time_remaining(seconds):
    """Use a readable estimate without suggesting second-by-second precision."""
    if seconds < 60:
        return f"{max(1, round(seconds))} sec"
    minutes = round(seconds / 60)
    hours, leftover = divmod(minutes, 60)
    return f"{hours} hr {leftover} min" if hours else f"{minutes} min"


def waiting_files(files):
    """Show the reviewed file list before transfer progress is available."""
    return [
        {"path": path, "status": "Waiting", "bytes": format_bytes(size) if size is not None else "—"}
        for path, size in files
    ]


@dataclass
class DownloadJob:
    """One transfer visible for the rest of the desktop session."""

    title: str
    destination: Path
    retry: Callable | None = None
    status: str = "Preparing"
    detail: str = ""
    last: TransferProgress | None = None
    files: list[dict] = field(default_factory=list)
    updated_at: float = 0
    study: bool = False
    setup: Callable | None = None
    output: Path | None = None

    def update(self, event):
        """Apply one file update and return the changed row index."""
        self.last = event
        self.updated_at = monotonic()
        self.status = PHASES[event.phase] if event.phase not in {"saved", "reused"} else "Preparing next file"
        if event.phase == "started":
            self.destination = event.destination
            self.files = waiting_files(event.files)
        elif event.file_index is not None:
            row = self.files[event.file_index]
            row["status"] = PHASES[event.phase]
            row["bytes"] = (
                format_bytes(event.file_bytes) if event.phase in {"saved", "reused"}
                else byte_progress(event.file_bytes, event.file_size)
            )
            if event.files_done == event.total_files:
                self.status = "Finishing"
        return event.file_index

    def finish(self, status, detail):
        """Retain verified progress after discarding an unfinished temporary file."""
        self.status = status
        self.detail = detail
        event = self.last
        if (status == "Complete" or event is None or event.file_index is None
                or event.phase in {"saved", "reused"}):
            return
        self.files[event.file_index].update(
            status=status,
            bytes=format_bytes(event.file_size) if event.file_size is not None else "Size unknown",
        )
        self.last = replace(
            event, file_bytes=0, bytes_ready=event.bytes_ready - event.file_bytes,
            bytes_per_second=None, seconds_remaining=None,
        )
