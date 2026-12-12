"""Assemble a participant review from pinned HBN evidence and the local workspace."""

from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from ...core.archives import archive_members
from ...core.identity import normalize, path_identity
from ...participants import Cohort
from ..tables import Table
from .local import find_local_data
from .model import CaseTable, ParticipantCase, ParticipantCaseNotFound


def _narrow_cohort(app, participant_id, cohort):
    """Keep the original snapshots while scoping subsequent actions to one ID."""
    pid = normalize(participant_id)
    if pid is None:
        raise ValueError("Enter a valid HBN participant ID.")
    if cohort is not None:
        if pid not in cohort.participant_ids:
            raise ValueError("The participant is outside this cohort.")
        return replace(cohort, participant_ids=(pid,), criteria={**cohort.criteria, "manual_subset": True})
    archive = app.archive
    archive.initialize()
    index = archive.index
    return Cohort(index, (pid,), index.snapshots(include_private=True), {"archive_selection": True})


def _archive_tables(detail, records):
    """Keep values from different releases and source rows separate."""
    versions = defaultdict(dict)
    for attribute in detail.get("attributes", ()):
        key = attribute["record_id"], attribute["version"], attribute["index_scope"]
        row_key = attribute["file_id"], attribute["row_number"]
        row = versions[key].setdefault(row_key, {"participant_id": detail["id"]})
        if attribute["name"] != "participant_id":
            row[attribute["name"]] = attribute["value"]
    for (rid, version, scope), observations in versions.items():
        rows = tuple(observations.values())
        columns = tuple(dict.fromkeys(field for row in rows for field in row))
        provenance = {"index_scope": scope, "source_rows": [
            {"file_id": file_id, "row": number} for file_id, number in observations
        ]}
        name = records.get(rid, {}).get("name", rid)
        yield CaseTable(name, rid, version, "Offline archive", Table(columns, rows, provenance))


def _sources(cohort, archive, local, records, loadable_tables):
    """Group available evidence without equating metadata or a listing with a file."""
    entries = defaultdict(dict)
    local_records = {item.record_id for item in (*local.tables, *local.files.values(), *local.packages)
                     if item.record_id}
    cached = {item.record_id for item in local.tables}
    for item in archive.get("files", ()):
        key = tuple(item[field] for field in ("version", "path", "data_type", "state", "evidence_type"))
        entries[item["record_id"]][key] = {
            "version": item["version"], "path": item["path"], "measurement": item["data_type"],
            "state": item["state"], "evidence": item["evidence_type"], "role": item["role"],
        }
    for rid, version in cohort.criteria.get("live_resource_versions", {}).items():
        if not entries[rid]:
            entries[rid][(version,)] = {
                "version": version, "path": "", "measurement": "", "state": "listed",
                "evidence": "public_listing", "role": "",
            }
    for attribute in archive.get("attributes", ()):
        entries.setdefault(attribute["record_id"], {})
    for rid in sorted(entries.keys() | local_records, key=lambda rid: records.get(rid, {}).get("name", rid).casefold()):
        record = records.get(rid, {})
        yield {
            "record_id": rid, "name": record.get("name", rid), "access": record.get("access", ""),
            "evidence": tuple(entries[rid].values()), "local": rid in local_records,
            "can_load_values": rid in loadable_tables and rid not in cached,
        }


def inspect_participant(app, participant_id, *, cohort=None, cancelled=lambda: False):
    """Read one case offline. A case may also be known only from local data."""
    scope = _narrow_cohort(app, participant_id, cohort)
    pid, = scope.participant_ids
    try:
        archived = scope.index.participant(pid, snapshots=scope.snapshots)
    except KeyError:
        archived = {"id": pid, "snapshots": scope.snapshots, "availability": {}}
    local = find_local_data(app, pid, cancelled)
    records = {record["id"]: record for record in app.catalog.search()}
    local_tables = tuple(local.tables)
    tables = local_tables + tuple(_archive_tables(archived, records))
    field_tables = app.archive.field_tables
    loadable = {record["id"] for record in field_tables.records() if not field_tables.has_values(record["id"])}
    sources = tuple(_sources(scope, archived, local, records, loadable))
    if cohort is None and not ("files" in archived or sources or local.files or local.packages or tables):
        raise ParticipantCaseNotFound("This participant was not found in the archive or local workspace.")
    return ParticipantCase(scope, archived, sources, tables, tuple(local.files.values()),
                           tuple(local.packages), tuple(local.issues))


def inspect_case_archive(case, path, *, cancelled=lambda: False):
    """List this participant's archive members without extracting the archive."""
    file = next((item for item in case.files if item.path == Path(path) and item.is_archive), None)
    if file is None:
        raise ValueError("Choose an archive from this participant's local files.")
    pid = case.participant_id
    owned = path_identity(file.relative_path) == pid
    entries = tuple(
        {"member": name, "size_bytes": size}
        for name, size in archive_members(file.path, cancelled)
        if path_identity(f"{pid}/{name}" if owned else name) == pid
    )
    return replace(case, archive_members={**case.archive_members, str(file.path): entries})
