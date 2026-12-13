"""Publish a dataset folder or a ZIP with one staged copy of its recordings."""

from hashlib import sha256
from pathlib import Path
import os
import tempfile
from zipfile import ZipFile, ZIP_STORED

from ..core.files import safe_relative
from .output_formats import write_output_table


class ExportPackage:
    """Stage outputs beside their destination and clean up on failure or cancellation."""

    def __init__(self, destination, container, cancelled):
        self.destination = destination
        self.container = container
        self.cancelled = cancelled
        self.archive = None
        self.stage = None

    def __enter__(self):
        self.stage = tempfile.TemporaryDirectory(prefix=".hbn-export-", dir=self.destination.parent)
        self.root = Path(self.stage.name)
        self.output = self.root / ("dataset.zip" if self.container == "zip" else "dataset")
        try:
            if self.container == "zip":
                self.archive = ZipFile(self.output, "w", compression=ZIP_STORED)
            else:
                self.output.mkdir()
        except BaseException:
            self.stage.cleanup()
            raise
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if self.archive:
                self.archive.close()
        finally:
            self.stage.cleanup()

    def _target(self, name):
        safe_relative(name)
        path = self.output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def check_cancelled(self):
        if self.cancelled():
            raise InterruptedError("Export cancelled")

    def table(self, name, columns, rows):
        """Write an individual table. A ZIP needs scratch space for only this table."""
        self.check_cancelled()
        if self.archive is None:
            write_output_table(self._target(name), columns, rows, cancelled=self.cancelled)
        else:
            path = self.root / ("table" + Path(name).suffix)
            write_output_table(path, columns, rows, cancelled=self.cancelled)
            self.archive.write(path, name)
            path.unlink()

    def text(self, name, content):
        """Store package metadata in UTF-8."""
        if self.archive is None:
            self._target(name).write_text(content, encoding="utf-8", newline="\n")
        else:
            self.archive.writestr(name, content.encode("utf-8"))

    def copy(self, name, source):
        """Stream a recording once while generating its checksum and byte count."""
        safe_relative(name)
        self.check_cancelled()
        checksum = sha256()
        size = 0
        target = self.archive.open(name, "w", force_zip64=True) if self.archive else self._target(name).open("wb")
        with target, Path(source).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                self.check_cancelled()
                target.write(chunk)
                checksum.update(chunk)
                size += len(chunk)
        return checksum.hexdigest(), size

    def publish(self):
        """Close the ZIP directory before making the finished output visible."""
        self.check_cancelled()
        if self.archive:
            self.archive.close()
            self._publish_zip()
        else:
            if self.destination.exists():
                raise FileExistsError(self.destination)
            self.output.rename(self.destination)
        return self.destination

    def _publish_zip(self):
        """Publish atomically with an exclusive reservation on any writable volume."""
        with self.destination.open("xb") as reserved:
            identity = os.fstat(reserved.fileno())
        try:
            self.output.replace(self.destination)
        except OSError:
            if self.destination.exists() and self.destination.stat() == identity:
                self.destination.unlink()
            raise
