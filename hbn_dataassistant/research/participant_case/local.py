"""Find the files and rows that actually belong to one person on this computer."""

import csv
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from ...core.archives import archive_members
from ...core.identity import normalize, path_identity
from ..bids_events import read_bids_events
from ..download_plan import is_downloadable_table
from ..freesurfer import read_freesurfer
from ..rbc import read_rbc
from ..tables import Table, identifier_column, read_columns, read_input_table, read_table
from ..workspace import participant_files
from .model import CaseFile, CasePackage, CaseTable, LocalCaseData

_READ_ERRORS = (OSError, ValueError, KeyError, BadZipFile)


def _check_cancelled(cancelled):
    if cancelled():
        raise InterruptedError("Participant review cancelled")


def _input_table(item, pid, cancelled):
    """Reuse the study readers with the participant selected at input time."""
    options = {"participant_id": pid, "cancelled": cancelled}
    if item.kind == "table":
        return read_input_table(item, **options)
    if item.kind == "freesurfer":
        return read_freesurfer(item.path, **options)
    if item.kind == "bids_events":
        return read_bids_events(item.path, item.missing_codes, **options)
    return read_rbc(item.path, item.missing_codes, **options)


def _study_input(local, item, pid, cancelled):
    source = Path(item.path)
    if not source.exists():
        raise FileNotFoundError(f"{source.name} is no longer at its registered path.")
    if item.kind != "files":
        table = _input_table(item, pid, cancelled)
        if table.rows:
            local.tables.append(CaseTable(item.name, item.record_id, item.version, "Study input", table, source))
        if table.rows and source.is_file():
            local.files[source] = CaseFile(source, item.record_id, item.version, "Table row", source.name)
    if source.is_dir():
        for _, relative, path in participant_files(source, cancelled, participant_id=pid):
            local.files[path] = CaseFile(path, item.record_id, item.version, "Participant in path", relative)


def _cached_tables(local, field_tables, pid, cancelled):
    for record in field_tables.records():
        _check_cancelled(cancelled)
        rid = record["id"]
        if not field_tables.has_values(rid):
            continue
        try:
            table = field_tables.read(rid, participant_id=pid, cancelled=cancelled)
        except InterruptedError:
            raise
        except _READ_ERRORS as exc:
            local.issues.append(f"{record['name']} · {exc}")
            continue
        if not table.rows:
            continue
        checksum = table.provenance.get("sha256")
        if any(item.record_id == rid and item.table.provenance.get("sha256") == checksum for item in local.tables):
            continue
        local.tables.append(CaseTable(record["name"], rid, str(record.get("release") or ""),
                                      "Cached public table", table))


def _download_table(local, record, version, path, pid, cancelled):
    if any(item.path == path for item in local.tables):
        return True
    column = identifier_column(read_columns(path))
    table = read_table(path, column, skip_unresolved=True, participant_id=pid, cancelled=cancelled)
    if not table.rows:
        return False
    local.tables.append(CaseTable(record["name"], record["id"], version, "Download", table, path))
    return True


def _download(local, app, root, entry, receipt, pid, cancelled):
    """Link an exact path, a shared table row, or a ZIP member to the participant."""
    record = app.catalog.get(receipt["record_id"])
    version = receipt["version"]
    found = pid in receipt.get("participants", ())
    for relative in receipt["files"]:
        _check_cancelled(cancelled)
        name = Path(relative)
        owner = path_identity(relative)
        shared_table = is_downloadable_table(record) and name.suffix.casefold() in {".csv", ".tsv"}
        shared_zip = owner is None and name.suffix.casefold() == ".zip"
        if owner != pid and not (shared_table or shared_zip or root / relative in local.files):
            continue
        path = app.datasets.recorded_file(root, entry, relative)
        if path is None:
            continue
        member = ""
        if path in local.files:
            evidence = local.files[path].evidence
        elif owner == pid:
            evidence = "Participant in path"
        elif shared_table:
            if not _download_table(local, record, version, path, pid, cancelled):
                continue
            evidence = "Table row"
        elif shared_zip:
            member = next((name for name, _ in archive_members(path, cancelled) if path_identity(name) == pid), "")
            if not member:
                continue
            evidence = "Participant in ZIP"
        else:
            continue
        local.files[path] = CaseFile(path, record["id"], version, evidence, relative, member)
        found = True
    if found:
        local.packages.append(CasePackage(entry["name"], "Download", root, "Download includes participant", record["id"]))


def _saved_rows(stream, relative, pid, cancelled):
    """Read only this participant's rows from a table already written by the app."""
    reader = csv.DictReader(stream, delimiter="\t" if relative.endswith(".tsv") else ",")
    columns = tuple(reader.fieldnames or ())
    if "participant_id" not in columns:
        return Table((), ())
    rows = []
    for row in reader:
        _check_cancelled(cancelled)
        if normalize(row["participant_id"]) == pid:
            rows.append({field: row.get(field) or None for field in columns})
    return Table(columns, tuple(rows), {"package_table": relative})


def _export_tables(datasets, root, entry, paths, pid, cancelled):
    if entry.get("container") == "zip":
        with ZipFile(root) as archive:
            names = set(archive.namelist())
            for relative in paths:
                if relative in names:
                    with archive.open(relative) as stream:
                        yield relative, _saved_rows(TextIOWrapper(stream, encoding="utf-8-sig"), relative, pid, cancelled)
    else:
        for relative in paths:
            if path := datasets.recorded_file(root, entry, relative):
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    yield relative, _saved_rows(stream, relative, pid, cancelled)


def _saved_study(local, app, root, entry, receipt, pid, cancelled):
    """Read older delimited rosters and newer saved exports from recorded locations."""
    found = pid in entry.get("participants", ())
    # Case ZIPs are snapshots of this view. Reopening the case should not
    # multiply its tables with another copy from each earlier case export.
    if receipt.get("kind") == "participant_case":
        if found:
            local.packages.append(CasePackage(entry["name"], "Case export", root, "Export includes participant"))
        return
    paths = [name for name in receipt.get("output", {}).get("table_files", ())
             if name.endswith((".csv", ".tsv"))]
    for relative, table in _export_tables(app.datasets, root, entry, paths, pid, cancelled):
        if not table.rows:
            continue
        found = True
        if Path(relative).stem != "participants":
            local.tables.append(CaseTable(Path(relative).stem, "", "", f"Export · {entry['name']}", table, root))
    for file in receipt.get("files", ()):
        if file.get("participant_id") != pid:
            continue
        found = True
        relative = file["path"]
        if entry.get("container") != "zip" and (path := app.datasets.recorded_file(root, entry, relative)):
            local.files.setdefault(path, CaseFile(path, "", "", "Copied for participant", relative))
    if found:
        local.packages.append(CasePackage(entry["name"], "Export", root, "Export includes participant"))


def find_local_data(app, pid, cancelled):
    """Read this case from known inputs and receipts, without walking the data drive."""
    local = LocalCaseData()
    for item in app.workspace.inputs():
        _check_cancelled(cancelled)
        try:
            _study_input(local, item, pid, cancelled)
        except InterruptedError:
            raise
        except _READ_ERRORS as exc:
            local.issues.append(f"{item.name} · {exc}")
    _cached_tables(local, app.archive.field_tables, pid, cancelled)
    datasets = app.datasets
    for name, entry in datasets.entries().items():
        _check_cancelled(cancelled)
        root = Path(name)
        try:
            receipt = datasets.read_receipt(root, entry)
            inspect = _download if entry["kind"] == "Download" else _saved_study
            inspect(local, app, root, entry, receipt, pid, cancelled)
        except InterruptedError:
            raise
        except _READ_ERRORS as exc:
            local.issues.append(f"{entry['name']} · {exc}")
    return local
