"""Export a lightweight cohort table with separate archive evidence and values."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from ..research.tables import write_csv

DATASET_KINDS = {
    "dataset", "dataset_component", "datalad_repository", "s3_prefix", "s3_object", "query_export",
}


def _public_values(field_tables, columns, participants, load_public, cancelled):
    """Keep repeated values only where the source agrees for that participant."""
    output = {}
    for record_id, fields in columns.items():
        if cancelled():
            raise InterruptedError("Participant export cancelled")
        if load_public and not field_tables.has_values(record_id):
            field_tables.download(record_id)
        table = field_tables.read(record_id)
        if set(fields) - set(table.columns):
            raise ValueError(f"Unknown export column for {record_id}")
        values = {field: {} for field in fields}
        for row in table.rows:
            pid = row["participant_id"]
            if pid in participants:
                for field in fields:
                    if row[field] is not None:
                        values[field].setdefault(pid, set()).add(row[field])
        for field in fields:
            output[f"{record_id}:{field}"] = {
                pid: next(iter(cells)) for pid, cells in values[field].items() if len(cells) == 1
            }
    return output


def export_participants(
    archive, path, *, cohort=None, measurements=False, reported_measurements=False, resources=False,
    columns=None, zero_for_unknown=False, load_public=False, cancelled=lambda: False,
):
    """Write all participants or a saved cohort to CSV or TSV, keeping unknowns blank by default."""
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() not in {".csv", ".tsv"}:
        raise ValueError("Choose CSV or TSV for participant export")
    cohort = cohort if cohort is not None else archive.select()
    ids = set(cohort.participant_ids)
    if not ids:
        raise ValueError("There are no participants to export")
    values = _public_values(archive.field_tables, columns or {}, ids, load_public, cancelled)
    presence = {}
    if measurements or reported_measurements:
        available = cohort.availability()
        for item in archive.catalog.section("data_types"):
            key = item["id"]
            if measurements:
                presence[f"measurement:{key}"] = {
                    pid for pid, data in available.items()
                    if any(state != "reported_available" for state in data.get(key, ()))
                }
            if reported_measurements:
                presence[f"measurement_reported:{key}"] = {
                    pid for pid, data in available.items() if "reported_available" in data.get(key, ())
                }
    if resources:
        by_resource = cohort.index.record_members(ids, cohort.snapshots, observed_only=True)
        table_ids = {record["id"] for record in archive.field_tables.records()}
        for record in archive.catalog.search():
            key = record["id"]
            data_resource = record["kind"] in DATASET_KINDS or record.get("data_type_ids")
            if data_resource or key in table_ids or key in by_resource:
                presence[f"dataset:{key}"] = by_resource.get(key, set())

    unknown = 0 if zero_for_unknown else None
    def rows():
        for pid in sorted(ids):
            if cancelled():
                raise InterruptedError("Participant export cancelled")
            yield {
                "participant_id": pid,
                **{column: cells.get(pid) for column, cells in values.items()},
                **{column: 1 if pid in members else unknown for column, members in presence.items()},
            }

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            write_csv(stream, ("participant_id", *values, *presence), rows(),
                      delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path
