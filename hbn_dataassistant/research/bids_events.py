"""Read HBN BIDS event tables without loading the associated recordings."""

import csv
from pathlib import Path

from ..core.files import readable_input_file, sha256
from ..core.identity import entities, path_identity
from ..core.source_policy import has_public_manifest
from .bids import shared_metadata
from .field_values import number
from .tables import Table


EVENT_SUFFIX = "_events.tsv"
EVENT_DOWNLOAD_SUFFIXES = (EVENT_SUFFIX, "_events.json", "dataset_description.json")
EVENT_SOURCE = (
    "participant_id", "bids_session", "bids_task", "bids_acquisition", "bids_run",
    "bids_recording", "source_file", "event_number",
)


def offers_event_tables(record):
    """Recognize HBN collections that provide BIDS event files."""
    return has_public_manifest(record) and (
        "eeg_events" in record.get("data_type_ids", ()) or record["category"] == "mri_bids"
    )


def is_event_context(path):
    """Keep dataset and inherited event definitions with an events-only download."""
    return path == "dataset_description.json" or path.endswith("_events.json") and shared_metadata(path)


def _read_events(path, relative, participant, missing, cancelled):
    """Keep the original event codes and parse the two BIDS timing columns."""
    labels = entities(relative)
    if "task" not in labels:
        raise ValueError(f"{path.name}: use an event filename with a BIDS task and consistent session label.")
    context = {
        "participant_id": participant,
        "bids_session": labels.get("ses"),
        "bids_task": labels["task"],
        "bids_acquisition": labels.get("acq"),
        "bids_run": labels.get("run"),
        "bids_recording": labels.get("recording"),
        "source_file": relative,
    }
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        header = reader.fieldnames or ()
        if (len(header) != len(set(header)) or "" in header
                or set(header) & set(EVENT_SOURCE) or not {"onset", "duration"} <= set(header)):
            raise ValueError(f"{path.name}: event columns need unique names, onset, and duration.")
        rows = []
        for event, row in enumerate(reader, 1):
            if cancelled():
                raise InterruptedError("Event table loading cancelled")
            if None in row or None in row.values():
                raise ValueError(f"{path.name}: malformed event {event}.")
            values = {name: None if value.strip() in missing else value.strip() for name, value in row.items()}
            for timing in ("onset", "duration"):
                if values[timing] is not None:
                    value = number(values[timing])
                    if value is None or timing == "duration" and value < 0:
                        raise ValueError(f"{path.name}: invalid {timing} for event {event}.")
                    values[timing] = value
            rows.append({**context, "event_number": event, **values})
    return header, rows


def read_bids_events(path, missing_codes=(), *, participant_id=None, cancelled=lambda: False):
    """Stack participant event files, retaining BIDS labels and file checksums."""
    source = Path(path)
    root = source.parent if source.is_file() else source
    files = [source] if source.is_file() else sorted(root.rglob(f"*{EVENT_SUFFIX}"))
    columns = dict.fromkeys(EVENT_SOURCE)
    missing = {"", "n/a", *missing_codes}
    checksums, sidecars, rows = {}, {}, []
    if source.is_dir():
        sidecars.update({
            file.name: sha256(file)
            for file in sorted(root.iterdir())
            if is_event_context(file.name) and readable_input_file(root, file)
        })
    for file in files:
        if cancelled():
            raise InterruptedError("Event table loading cancelled")
        if not file.name.endswith(EVENT_SUFFIX) or not readable_input_file(root, file):
            continue
        relative = file.relative_to(root).as_posix()
        if any(part.startswith(".") for part in file.relative_to(root).parts):
            continue
        participant = path_identity(relative)
        if participant is None:
            if source.is_file() or file.name.startswith("sub-"):
                raise ValueError(f"{file.name}: no clear HBN participant identifier in the event path.")
            # A shared task file cannot identify one participant.
            continue
        if participant_id is not None and participant != participant_id:
            continue
        checksum = sha256(file)
        header, events = _read_events(file, relative, participant, missing, cancelled)
        if sha256(file) != checksum:
            raise ValueError(f"{file.name}: event table changed while reading.")
        checksums[relative] = checksum
        sidecar = file.with_suffix(".json")
        if readable_input_file(root, sidecar):
            sidecars[sidecar.relative_to(root).as_posix()] = sha256(sidecar)
        columns.update(dict.fromkeys(header))
        rows.extend(events)
    if not checksums and participant_id is None:
        raise ValueError("Choose HBN participant files ending in _events.tsv or a folder containing them.")
    return Table(tuple(columns), tuple(rows), {"source_sha256": checksums, "event_sidecars_sha256": sidecars})
