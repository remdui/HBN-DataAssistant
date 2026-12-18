"""Track app-created files so researchers can remove a specific dataset."""

import json
from hashlib import file_digest
from pathlib import Path
from zipfile import ZipFile, BadZipFile

from ..core.files import atomic_json, registry_write, safe_relative, sha256


class LocalDatasets:
    """Keep the original file list and provenance receipt for each managed dataset."""

    def __init__(self, runtime_dir, *, workspace=None):
        self.registry = Path(runtime_dir) / "local-datasets.json"
        self.workspace = workspace

    def entries(self):
        """Return the recorded downloads and exports without scanning the drive."""
        return json.loads(self.registry.read_text(encoding="utf-8")) if self.registry.exists() else {}

    def record(self, root, name, *, downloaded=False, participants=()):
        """Record a completed download or a newly created export."""
        root = Path(root).resolve()
        with registry_write(self.registry):
            self._record(root, name, downloaded, tuple(sorted(set(participants))))

    def _record(self, root, name, downloaded, participants):
        if root.is_file() and not downloaded:
            self._record_zip(root, name, participants)
            return
        marker = ".hbn-download.json" if downloaded else "provenance.json"
        receipt = root / marker
        if downloaded:
            relative = list(json.loads(receipt.read_text(encoding="utf-8"))["files"])
        else:
            relative = [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]
            relative.remove(marker)
        paths = [*relative, marker]
        stats = {path: self._file(root, path).stat() for path in paths}
        entries = self.entries()
        entries[str(root)] = {
            "name": name,
            "kind": "Download" if downloaded else "Export",
            "files": {
                path: [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
                for path, stat in stats.items()
            },
            "marker": marker,
            "receipt_sha256": sha256(receipt),
            "size": sum(stat.st_size for stat in stats.values()),
            "participants": participants,
        }
        atomic_json(self.registry, entries)

    @staticmethod
    def _zip_receipt(path):
        try:
            with ZipFile(path) as archive, archive.open("provenance.json") as receipt:
                return file_digest(receipt, "sha256").hexdigest()
        except (BadZipFile, KeyError) as exc:
            raise ValueError(f"Dataset ZIP receipt is missing or unreadable: {path}") from exc

    @staticmethod
    def _identity(path):
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]

    def _record_zip(self, path, name, participants):
        identity = self._identity(path)
        entries = self.entries()
        entries[str(path)] = {
            "name": name, "kind": "Export", "container": "zip", "size": identity[2],
            "identity": identity, "receipt_sha256": self._zip_receipt(path),
            "participants": participants,
        }
        atomic_json(self.registry, entries)

    def _delete_zip(self, path, entry):
        if path.is_symlink() or (path.exists() and (
            self._identity(path) != entry["identity"] or self._zip_receipt(path) != entry["receipt_sha256"]
        )):
            raise ValueError(f"The dataset ZIP changed since it was recorded: {path}")
        path.unlink(missing_ok=True)

    @staticmethod
    def _file(root, relative):
        """Resolve only a recorded ordinary file inside the original directory."""
        safe_relative(relative)
        path = root / relative
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f"The recorded file path changed: {path}")
        return path

    def recorded_file(self, root, entry, relative):
        """Return a still-present file whose identity matches the local registry."""
        expected = entry["files"].get(relative)
        if expected is None:
            return None
        try:
            path = self._file(root, relative)
            return path if self._identity(path) == expected else None
        except (OSError, ValueError):
            return None

    def read_receipt(self, root, entry):
        """Read the recorded receipt without opening or trusting replaced files."""
        if entry.get("container") == "zip":
            if root.is_symlink() or self._identity(root) != entry["identity"]:
                raise ValueError(f"{root.name}: the recorded ZIP changed.")
            if self._zip_receipt(root) != entry["receipt_sha256"]:
                raise ValueError(f"{root.name}: the recorded ZIP receipt changed.")
            with ZipFile(root) as archive, archive.open("provenance.json") as receipt:
                return json.load(receipt)
        marker = self.recorded_file(root, entry, entry["marker"])
        if marker is None or sha256(marker) != entry["receipt_sha256"]:
            raise ValueError(f"{root.name}: the recorded receipt is missing or changed.")
        return json.loads(marker.read_text(encoding="utf-8"))

    def delete(self, root):
        """Delete the recorded files and remove empty directories below the dataset root."""
        root = Path(root).expanduser().absolute()
        if root.is_symlink():
            raise ValueError(f"The recorded dataset path changed: {root}")
        with registry_write(self.registry):
            # Accept alternate spellings of a path, but keep recorded paths
            # intact so the file identity checks can detect replaced directories.
            if str(root) not in self.entries():
                root = root.resolve()
            return self._delete(root)

    def _delete(self, root):
        entries = self.entries()
        entry = entries[str(root)]
        if entry.get("container") == "zip":
            self._delete_zip(root, entry)
            removed = {root}
        else:
            removed = self._delete_folder(root, entry)
        if self.workspace is not None:
            for item in self.workspace.inputs():
                source = Path(item.path)
                if source == root or any(source == file or source in file.parents for file in removed):
                    self.workspace.remove(item.name)
        del entries[str(root)]
        atomic_json(self.registry, entries)
        return removed

    def _delete_folder(self, root, entry):
        """Check each receipt and file identity before deleting any file."""
        files = {path: self._file(root, path) for path in entry["files"]}
        marker = files[entry["marker"]]
        if marker.is_file() and sha256(marker) != entry["receipt_sha256"]:
            raise ValueError("The dataset receipt changed. Review the files in their folder.")
        for path, file in files.items():
            if file.is_file():
                stat = file.stat()
                if not marker.is_file() or entry["files"][path] != [
                    stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
                ]:
                    raise ValueError(f"A file changed since the dataset was recorded: {file}")
        ordered = [file for file in files.values() if file != marker] + [marker]
        folders = {parent for file in ordered for parent in file.parents if root in parent.parents}
        for file in ordered:
            file.unlink(missing_ok=True)
        for folder in sorted(folders | {root}, key=lambda path: len(path.parts), reverse=True):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        return set(ordered)
