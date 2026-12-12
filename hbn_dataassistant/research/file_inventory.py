"""Describe selected recordings and companion files for downstream analysis."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..core.files import safe_relative
from ..core.identity import entities

INVENTORY_COLUMNS = (
    "participant_id", "input", "resource", "version", "session", "task", "acquisition",
    "run", "echo", "direction", "recording", "part", "split", "source_folder",
    "source_relative_path", "source_path", "exported_path", "size_bytes",
)


@dataclass(frozen=True)
class StagedFiles:
    """Keep enough information to describe a temporary input after cleanup."""

    root: Path
    bids_version: str | None
    sizes: dict[Path, int] | None


def published_locations(rows, staged_files):
    """Remove scratch locations from reports without changing the copy instructions."""
    for row in rows:
        if row["input"] in staged_files:
            row = {**row, "source_path": None}
            if "bids_root" in row:
                row["bids_root"] = None
        yield row


def file_inventory(data, participants, *, copy_files, layout):
    """Keep the original file identity and plan where an optional copy will live."""
    if layout not in {"participant", "source"}:
        raise ValueError("Choose a participant or source-relative file layout.")
    inputs = {item.name: item for item in data.inputs}
    for name, files in data.files.items():
        item = inputs[name]
        stage = data.staged_files.get(name)
        for participant, relative, source in files:
            if participant not in participants:
                continue
            safe_relative(relative)
            acquisition = entities(relative)
            exported = None
            if copy_files:
                folder = f"files/{name}" if layout == "source" else f"files/{participant}/{name}"
                exported = f"{folder}/{relative}"
            size = _file_size(source, stage, copy_files)
            yield {
                "participant_id": participant,
                "input": name,
                "resource": item.record_id,
                "version": item.version,
                "session": acquisition.get("ses"),
                "task": acquisition.get("task"),
                "acquisition": acquisition.get("acq"),
                "run": acquisition.get("run"),
                "echo": acquisition.get("echo"),
                "direction": acquisition.get("dir"),
                "recording": acquisition.get("recording"),
                "part": acquisition.get("part"),
                "split": acquisition.get("split"),
                "source_folder": PurePosixPath(relative).parent.as_posix(),
                "source_relative_path": relative,
                "source_path": str(source) if size is not None else None,
                "exported_path": exported,
                "size_bytes": size,
            }


def _file_size(source, stage, copy_files):
    if stage and stage.sizes is not None:
        return stage.sizes[source]
    try:
        return source.stat().st_size
    except FileNotFoundError:
        if copy_files:
            raise
        return None
