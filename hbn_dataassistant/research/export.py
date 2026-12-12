"""Export selected research data with explicit join and provenance rules."""

from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path

from ..core.provenance import now
from .bids import BIDS_COLUMNS, export_metadata, export_participants, pipeline_inputs
from .column_guide import COLUMN_GUIDE, column_guide
from .coverage import COVERAGE_COLUMNS, input_coverage
from .file_inventory import INVENTORY_COLUMNS, file_inventory, published_locations
from .export_package import ExportPackage
from .output_formats import native_table_size, spss_names, validate_format
from .partitions import PARTITION_COLUMNS, participant_split
from .references import REFERENCE_COLUMNS, source_references
from .filters import Filter, rules_by_table
from .storage import available_bytes, require_space, volume_directory
from .tables import write_csv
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


def _copy_selected_files(inventory, package, progress):
    """Copy selected files and collect checksums for the export provenance."""
    manifest = []
    for item in inventory:
        checksum, size = package.copy(item["exported_path"], item["source_path"])
        manifest.append({
            "input": item["input"],
            "participant_id": item["participant_id"],
            "path": item["exported_path"],
            "sha256": checksum,
            "size_bytes": size,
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


def _output_size(contents, container, destination, cancelled):
    counter = _ByteCounter()
    scratch = 0
    near = volume_directory(destination)
    for name, (fields, rows) in contents.tables.items():
        suffix = Path(name).suffix
        start = counter.size
        if suffix in {".csv", ".tsv"}:
            write_csv(counter, fields, rows, delimiter="\t" if suffix == ".tsv" else ",", cancelled=cancelled)
        else:
            counter.size += native_table_size(Path(name).name, fields, rows, near=near, cancelled=cancelled)
        scratch = max(scratch, counter.size - start)
    copied = [row for row in contents.inventory if row["exported_path"]]
    file_bytes = sum(row["size_bytes"] for row in copied)
    metadata_bytes = len(_provenance_json(contents.provenance).encode("utf-8"))
    overhead = 4096 * (len(copied) + len(contents.tables) + 2)
    if container == "zip":
        paths = [*contents.tables, *(row["exported_path"] for row in copied)]
        overhead += scratch + sum(256 + 2 * len(name.encode("utf-8")) for name in paths)
    return counter.size + file_bytes + metadata_bytes, overhead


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


def _participant_table(ids, inventory, file_layout):
    """Make the cohort roster easy to link to the per-file inventory."""
    counts = Counter(row["participant_id"] for row in inventory)
    fields = ("participant_id",)
    if inventory:
        fields += ("file_count",)
    grouped = file_layout == "participant" and any(row["exported_path"] for row in inventory)
    if grouped:
        fields += ("files_directory",)
    rows = [
        {"participant_id": pid, "file_count": counts[pid],
         "files_directory": f"files/{pid}" if grouped and counts[pid] else None}
        for pid in sorted(ids)
    ]
    return fields, rows


def _analysis_tables(reports, tables, merged, ids, inventory, file_layout, table_format):
    """Name selected tables consistently and record any SPSS-safe variable names."""
    participants = _participant_table(ids, inventory, file_layout)
    chosen = {"participants": participants}
    chosen.update({"measurements": merged} if merged else tables)
    mapping = []
    outputs = {}
    for name, table in chosen.items():
        filename = f"{name}.{table_format}"
        if filename in reports:
            filename = f"tables/{filename}"
        reports[filename] = table
        names = spss_names(table[0]) if table_format == "sav" else {}
        outputs[name] = filename, names
        mapping.extend(
            {"table": filename, "source_column": field, "output_column": new}
            for field, new in names.items()
        )
    if mapping:
        reports["spss_variables.tsv"] = (("table", "source_column", "output_column"), mapping)
    return outputs


def validate_output(table_format, container, destination):
    """Check that the requested writer and package destination are usable."""
    validate_format(table_format)
    if container not in {"folder", "zip"}:
        raise ValueError("Choose a folder or ZIP export.")
    if container == "zip" and Path(destination).suffix.lower() != ".zip":
        raise ValueError("Use a .zip filename for a ZIP dataset.")


def _add_split_reports(data, ids, tables, settings, reports, provenance):
    """Write reusable participant assignments and per-input counts for each split."""
    split, details = participant_split(data.tables, ids, settings)
    assignments = {pid: name for name, members in split.items() for pid in members}
    reports["participant_splits.tsv"] = (
        PARTITION_COLUMNS, [{"participant_id": pid, "split": name} for pid, name in sorted(assignments.items())]
    )
    reports["split_coverage.tsv"] = (
        ("split", *COVERAGE_COLUMNS),
        [
            {"split": name, **row}
            for name, members in split.items()
            if members
            for row in input_coverage(data, members, tables=tables)
        ],
    )
    provenance["model_split"] = details


def _prepare_output(
    data, ids, *, merge, copy_files, columns, criteria, access_report,
    matching_rows, file_layout, join_keys, field_resolver, reference_resolver, table_format, container,
    model_split,
):
    tables = _selected_tables(data, ids, columns, criteria, matching_rows)
    merged = _merge(data, tables, ids, merge, join_keys)
    provenance = _provenance(data, ids, tables, merged, criteria, access_report, matching_rows, join_keys)
    inventory = list(file_inventory(data, ids, copy_files=copy_files, layout=file_layout))
    reports = {
        "input_coverage.csv": (COVERAGE_COLUMNS, input_coverage(data, ids, tables=tables)),
    }
    if model_split is not None:
        _add_split_reports(data, ids, tables, model_split, reports, provenance)
    if reference_resolver:
        references = list(source_references(data.inputs, reference_resolver))
        if references:
            reports["references.tsv"] = (REFERENCE_COLUMNS, references)
    analysis = _analysis_tables(reports, tables, merged, ids, inventory, file_layout, table_format)
    if inventory:
        bids = list(pipeline_inputs(data, inventory, preserve_layout=file_layout == "source"))
        inventory.extend(export_metadata(bids))
        reports["file_inventory.csv"] = (
            INVENTORY_COLUMNS, list(published_locations(inventory, data.staged_files))
        )
        if bids:
            reports["bids_files.tsv"] = (BIDS_COLUMNS, list(published_locations(bids, data.staged_files)))
            reports.update(export_participants(bids))
    if tables:
        reports["columns.csv"] = (COLUMN_GUIDE, list(
            column_guide(data.inputs, tables, analysis, merged, join_keys, field_resolver)
        ))
    provenance["output"] = {
        "table_format": table_format, "table_files": [filename for filename, _ in analysis.values()],
        "container": container,
        "file_layout": file_layout if copy_files else "original_paths",
    }
    return ExportContents(reports, provenance, inventory)


def estimate_export(
    data, participants, destination, *, merge=False, copy_files=True,
    columns=None, criteria=None, access_report=None, matching_rows=False, file_layout="participant",
    join_keys=None, field_resolver=None, reference_resolver=None, table_format="csv", container="folder",
    model_split=None, cancelled=lambda: False,
):
    """Estimate output tables, copied files, and the space needed for packaging."""
    validate_output(table_format, container, destination)
    contents = _prepare_output(
        data, set(participants), merge=merge, copy_files=copy_files, columns=columns,
        criteria=criteria, access_report=access_report, matching_rows=matching_rows,
        file_layout=file_layout, join_keys=join_keys, field_resolver=field_resolver,
        reference_resolver=reference_resolver,
        table_format=table_format, container=container, model_split=model_split,
    )
    size, overhead = _output_size(contents, container, destination, cancelled)
    result = {
        "output_bytes": size,
        "estimated_overhead_bytes": overhead,
        "available_bytes": available_bytes(destination),
        "input_coverage": contents.tables["input_coverage.csv"][1],
        "imaging_files": len(contents.inventory),
        "bids_files": len(contents.tables.get("bids_files.tsv", ((), ()))[1]),
    }
    if model_split is not None:
        result["model_split"] = contents.provenance["model_split"]
    return result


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
    table_format="csv",
    container="folder",
    model_split=None,
    progress=None,
    cancelled=lambda: False,
):
    """Write a new folder or ZIP. Never overwrite an earlier dataset."""
    destination = Path(destination).expanduser().resolve()
    validate_output(table_format, container, destination)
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
        table_format=table_format, container=container, model_split=model_split,
    )
    size, overhead = _output_size(contents, container, destination, cancelled)
    require_space(destination, size + overhead)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ExportPackage(destination, container, cancelled) as package:
        for name, (fields, rows) in contents.tables.items():
            package.table(name, fields, rows)
        if copy_files:
            contents.provenance["files"] = _copy_selected_files(contents.inventory, package, progress)
        package.text("provenance.json", _provenance_json(contents.provenance))
        return package.publish()
