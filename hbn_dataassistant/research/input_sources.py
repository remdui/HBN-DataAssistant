"""Connect HBN catalog resources to the study input readers they support."""

from pathlib import Path

from ..core.source_policy import has_public_manifest
from .access import LORIS, NITRC
from .bids_events import EVENT_DOWNLOAD_SUFFIXES, EVENT_SUFFIX, offers_event_tables
from .download_plan import is_downloadable_table, is_public_file
from .rbc import offers_precomputed_tables
from .tables import identifier_column, read_columns
from .workspace import Input


def import_kinds(record):
    """Offer import options only for cataloged HBN data with a compatible reader."""
    if record["category"] == "competition":
        return ()
    if record["access"] == LORIS:
        return ("table",) if record["kind"] == "assessment" or record["id"] == "loris" else ()
    if is_downloadable_table(record):
        return ("table",)
    if offers_precomputed_tables(record):
        return "rbc", "files"
    if "freesurfer_stats" in record.get("data_type_ids", ()) and (
        is_public_file(record) or has_public_manifest(record)
    ):
        return "freesurfer", "files"
    if record["access"] == NITRC and record["route"] == "nitrc_release":
        return ("files",)
    if offers_event_tables(record):
        return "files", "bids_events"
    if record.get("data_type_ids") and has_public_manifest(record):
        return ("files",)
    return ()


def is_event_download(request):
    """Identify a download limited to BIDS events and their JSON definitions."""
    paths = [file.path for file in request.files]
    return any(path.endswith(EVENT_SUFFIX) for path in paths) and all(
        path.endswith(EVENT_DOWNLOAD_SUFFIXES) for path in paths
    )


def attach_download(workspace, request, destination, kind):
    """Add a completed acquisition when the catalog and file establish its input format."""
    if not kind:
        return None
    path = Path(destination)
    identifier = ""
    if kind == "table":
        path /= request.files[0].path
        try:
            identifier = identifier_column(read_columns(path))
        except ValueError:
            return None
    elif kind == "files" and not request.participants:
        return None
    existing = workspace.inputs()
    for item in existing:
        if item.record_id == request.record_id and Path(item.path) == path.resolve() and item.kind == kind:
            return item
    names = {item.name.casefold() for item in existing}
    base = request.record_id.replace(".", "_")
    name = base
    suffix = 2
    while name.casefold() in names:
        name = f"{base}_{suffix}"
        suffix += 1
    item = Input(name, request.record_id, str(path), kind, request.version, identifier)
    workspace.register(item)
    return item
