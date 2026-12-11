"""Track files created by the desktop so researchers can remove one dataset."""

import json
from pathlib import Path

from ..core.files import atomic_json, safe_relative, sha256


class LocalDatasets:
    """Keep the original file list and provenance receipt for each managed dataset."""

    def __init__(self, runtime_dir):
        self.registry = Path(runtime_dir) / "local-datasets.json"

    def entries(self):
        """Return the recorded downloads and exports without scanning the drive."""
        return json.loads(self.registry.read_text(encoding="utf-8")) if self.registry.exists() else {}

    def record(self, root, name, *, downloaded=False):
        """Record a completed download or a newly created export."""
        root = Path(root).resolve()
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
        }
        atomic_json(self.registry, entries)

    @staticmethod
    def _file(root, relative):
        """Resolve only a recorded ordinary file inside the original directory."""
        safe_relative(relative)
        path = root / relative
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f"The recorded file path changed: {path}")
        return path

    def delete(self, root):
        """Delete the recorded files and remove empty directories below the dataset root."""
        entries = self.entries()
        root = Path(root)
        entry = entries[str(root)]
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
        del entries[str(root)]
        atomic_json(self.registry, entries)
        return set(ordered)
