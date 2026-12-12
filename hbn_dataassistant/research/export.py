"""Export selected research data with explicit join and provenance rules."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shutil
import tempfile

from ..core.files import sha256
from ..core.provenance import now
from .bids import BIDS_COLUMNS, export_metadata, export_participants, pipeline_inputs
from .column_guide import COLUMN_GUIDE, column_guide
from .coverage import COVERAGE_COLUMNS, input_coverage
from .file_inventory import INVENTORY_COLUMNS, file_inventory
from .references import REFERENCE_COLUMNS, source_references
from .filters import Filter, rules_by_table
from .storage import available_bytes, require_space
from .tables import write_csv, write_table
from .table_join import merge_tables, validate_join


def _table_rows(table, ids, columns, rules):
    """Select requested columns and retain the participant key in every table."""
    unknown = set(columns) - set(table.columns)
    if unknown:
        raise ValueError(f"Unknown export columns: {sorted(unknown)}")
    if len(set(columns)) != len(columns):
        raise ValueError("Duplicate export columns")
    if "participant_id" not in columns:
        columns = ("participant_id", *columns)
    return columns, [
        row for row in table.rows
        if row["participant_id"] in ids and all(rule.matches(row) for rule in rules)
    ]


def _merge(data, tables, ids, merge, join_keys):
    """Check that the requested matching fields exist even when omitted from export columns."""
    if join_keys is not None and not merge:
        raise ValueError("Enable merged output to use observation keys.")
    if not merge or not tables:
        return None
    width = validate_join({name: table.columns for name, table in data.tables.items()}, join_keys)
    return merge_tables(tables, ids, join_keys, width)


def _copy_selected_files(inventory, stage, progress, cancelled):
    """Copy selected files and collect checksums for the export provenance."""
    manifest = []
    for item in inventory:
        if cancelled():
            raise InterruptedError("Export cancelled")
        target = stage / item["exported_path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item["source_path"], target)
        manifest.append({
            "input": item["input"],
            "participant_id": item["participant_id"],
            "path": item["exported_path"],
            "sha256": sha256(target),
            "size_bytes": target.stat().st_size,
        })
        if progress:
            progress(item["source_relative_path"])
    return manifest


def _selected_tables(data, ids, columns, criteria, matching_rows):
    """Apply row filters before dropping any columns used in the conditions."""
    columns = columns or {}
    if set(columns) - set(data.tables):
        raise ValueError("Unknown table in column selection")
    rules = rules_by_table(
        data.tables, (Filter(**rule) for rule in (criteria or {}).get("filters", ()))
    ) if matching_rows else {}
    return {
        name: _table_rows(table, ids, tuple(columns.get(name, table.columns)), rules.get(name, ()))
        for name, table in data.tables.items()
    }


class _ByteCounter:
    """Count serialized UTF-8 bytes without writing or retaining a CSV."""

    def __init__(self):
        self.size = 0

    def write(self, text):
        self.size += len(text.encode("utf-8"))


@dataclass(frozen=True)
class ExportContents:
    """Files and metadata shared by the disk estimate and the final write."""

    tables: dict
    provenance: dict
    inventory: list


def _output_size(contents):
    counter = _ByteCounter()
    for name, (fields, rows) in contents.tables.items():
        write_csv(counter, fields, rows, delimiter="\t" if name.endswith(".tsv") else ",")
    copied = [row for row in contents.inventory if row["exported_path"]]
    file_bytes = sum(row["size_bytes"] for row in copied)
    metadata_bytes = len(_provenance_json(contents.provenance).encode("utf-8"))
    return counter.size + file_bytes + metadata_bytes, 4096 * (
        len(copied) + len(contents.tables) + 2
    )


def _provenance(data, ids, tables, merged, criteria, access_report, matching_rows, join_keys):
    """Build the same metadata for the estimate and the finished dataset."""
    document = {
        "created_at": now(),
        "inputs": [asdict(item) for item in data.inputs],
        "table_provenance": {name: table.provenance for name, table in data.tables.items()},
        "participant_count": len(ids),
        "criteria": criteria or {},
        "merged": bool(merged),
        "assessment_rows": "matching_rows" if matching_rows else "all_rows_for_selected_participants",
        "columns": {name: list(fields) for name, (fields, _) in tables.items()},
        "files": [],
        "join": "participant_id and documented observation keys" if join_keys else "participant_id; no visit matching",
        "notice": "Local research dataset. Check source licenses and access restrictions before sharing.",
    }
    if access_report is not None:
        document["access_coverage"] = access_report
    if join_keys is not None:
        document["observation_keys"] = join_keys
    return document


def _provenance_json(document):
    """Serialize provenance exactly as it is written to disk."""
    return json.dumps(document, indent=2) + "\n"


def _prepare_output(
    data, ids, *, merge, copy_files, columns, criteria, access_report,
    matching_rows, file_layout, join_keys, field_resolver, reference_resolver,
):
    tables = _selected_tables(data, ids, columns, criteria, matching_rows)
    merged = _merge(data, tables, ids, merge, join_keys)
    provenance = _provenance(data, ids, tables, merged, criteria, access_report, matching_rows, join_keys)
    inventory = list(file_inventory(data, ids, copy_files=copy_files, layout=file_layout))
    reports = {
        "participants.csv": (("participant_id",), [{"participant_id": pid} for pid in sorted(ids)]),
        "input_coverage.csv": (COVERAGE_COLUMNS, input_coverage(data, ids, tables=tables)),
    }
    if reference_resolver:
        references = list(source_references(data.inputs, reference_resolver))
        if references:
            reports["references.tsv"] = (REFERENCE_COLUMNS, references)
    if inventory:
        bids = list(pipeline_inputs(data, inventory, preserve_layout=file_layout == "source"))
        inventory.extend(export_metadata(bids))
        reports["file_inventory.csv"] = (INVENTORY_COLUMNS, inventory)
        if bids:
            reports["bids_files.tsv"] = (BIDS_COLUMNS, bids)
            reports.update(export_participants(bids))
    if tables:
        reports["columns.csv"] = (COLUMN_GUIDE, list(
            column_guide(data.inputs, tables, merged, join_keys, field_resolver)
        ))
    if merged:
        reports["measurements.csv"] = merged
    else:
        reports.update({f"{name}.csv": rows for name, rows in tables.items()})
    return ExportContents(reports, provenance, inventory)


def estimate_export(
    data, participants, destination, *, merge=False, copy_files=True,
    columns=None, criteria=None, access_report=None, matching_rows=False, file_layout="participant",
    join_keys=None, field_resolver=None, reference_resolver=None,
):
    """Estimate the selected CSVs, copied files, and output overhead before exporting."""
    contents = _prepare_output(
        data, set(participants), merge=merge, copy_files=copy_files, columns=columns,
        criteria=criteria, access_report=access_report, matching_rows=matching_rows,
        file_layout=file_layout, join_keys=join_keys, field_resolver=field_resolver,
        reference_resolver=reference_resolver,
    )
    size, overhead = _output_size(contents)
    return {
        "output_bytes": size,
        "estimated_overhead_bytes": overhead,
        "available_bytes": available_bytes(destination),
        "input_coverage": contents.tables["input_coverage.csv"][1],
        "imaging_files": len(contents.inventory),
        "bids_files": len(contents.tables.get("bids_files.tsv", ((), ()))[1]),
    }


def export(
    data,
    participants,
    destination,
    *,
    merge=False,
    copy_files=True,
    columns=None,
    criteria=None,
    access_report=None,
    matching_rows=False,
    file_layout="participant",
    join_keys=None,
    field_resolver=None,
    reference_resolver=None,
    progress=None,
    cancelled=lambda: False,
):
    """Write a new directory atomically. Never overwrite an earlier dataset."""
    destination = Path(destination).expanduser().resolve()
    if destination.exists():
        raise FileExistsError(destination)
    ids = set(participants)
    if not ids:
        raise ValueError("No participants selected")
    if ids - set(data.select()):
        raise ValueError("Selection includes participants outside these local inputs")
    contents = _prepare_output(
        data, ids, merge=merge, copy_files=copy_files, columns=columns,
        criteria=criteria, access_report=access_report, matching_rows=matching_rows,
        file_layout=file_layout, join_keys=join_keys, field_resolver=field_resolver,
        reference_resolver=reference_resolver,
    )
    size, overhead = _output_size(contents)
    require_space(destination, size + overhead)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".hbn-export-", dir=destination.parent))
    try:
        for name, (fields, rows) in contents.tables.items():
            if cancelled():
                raise InterruptedError("Export cancelled")
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            write_table(target, fields, rows)
        manifest = (
            _copy_selected_files(contents.inventory, stage, progress, cancelled) if copy_files else []
        )
        if cancelled():
            raise InterruptedError("Export cancelled")
        contents.provenance["files"] = manifest
        (stage / "provenance.json").write_text(
            _provenance_json(contents.provenance), encoding="utf-8"
        )
        if destination.exists():
            raise FileExistsError(destination)
        stage.rename(destination)
        return destination
    finally:
        if stage.exists():
            shutil.rmtree(stage)
