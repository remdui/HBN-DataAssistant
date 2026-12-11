"""Export selected research data with explicit join and provenance rules."""

from dataclasses import asdict
import json
from pathlib import Path
import shutil
import tempfile

from ..core.files import sha256
from ..core.provenance import now
from .coverage import COVERAGE_COLUMNS, input_coverage
from .file_inventory import INVENTORY_COLUMNS, file_inventory
from .filters import Filter, rules_by_table
from .storage import available_bytes, require_space
from .tables import write_csv, write_table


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


def _merge(tables, ids):
    """Build one row per selected participant after checking each input's row grain."""
    result = {pid: {"participant_id": pid} for pid in sorted(ids)}
    columns = ["participant_id"]
    for name, (fields, rows) in tables.items():
        seen = set()
        columns.extend(f"{name}.{field}" for field in fields if field != "participant_id")
        for row in rows:
            pid = row["participant_id"]
            if pid in seen:
                raise ValueError(
                    f"{name} has repeated rows for a selected participant. Export separate tables or resolve visit selection first."
                )
            seen.add(pid)
            result[pid].update(
                {f"{name}.{field}": row.get(field) for field in fields if field != "participant_id"}
            )
    return columns, list(result.values())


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


def _output_size(ids, tables, merged, provenance, coverage, inventory):
    counter = _ByteCounter()
    write_csv(counter, ("participant_id",), ({"participant_id": pid} for pid in ids))
    write_csv(counter, COVERAGE_COLUMNS, coverage)
    for fields, rows in (merged,) if merged else tables.values():
        write_csv(counter, fields, rows)
    copied = [row for row in inventory if row["exported_path"]]
    if inventory:
        write_csv(counter, INVENTORY_COLUMNS, inventory)
    file_bytes = sum(row["size_bytes"] for row in copied)
    metadata_bytes = len(_provenance_json(provenance).encode("utf-8"))
    return counter.size + file_bytes + metadata_bytes, 4096 * (len(copied) + len(tables) + 4)


def _provenance(data, ids, tables, merged, criteria, access_report, matching_rows):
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
        "join": "participant_id; no visit matching",
        "notice": "Local research dataset. Check source licenses and access restrictions before sharing.",
    }
    if access_report is not None:
        document["access_coverage"] = access_report
    return document


def _provenance_json(document):
    """Serialize provenance exactly as it is written to disk."""
    return json.dumps(document, indent=2) + "\n"


def estimate_export(
    data, participants, destination, *, merge=False, copy_files=True,
    columns=None, criteria=None, access_report=None, matching_rows=False, file_layout="participant",
):
    """Estimate the selected CSVs, copied files, and output overhead before exporting."""
    ids = set(participants)
    tables = _selected_tables(data, ids, columns, criteria, matching_rows)
    merged = _merge(tables, ids) if merge and tables else None
    provenance = _provenance(data, ids, tables, merged, criteria, access_report, matching_rows)
    coverage = input_coverage(data, ids, tables=tables)
    inventory = list(file_inventory(data, ids, copy_files=copy_files, layout=file_layout))
    size, overhead = _output_size(ids, tables, merged, provenance, coverage, inventory)
    return {
        "output_bytes": size,
        "estimated_overhead_bytes": overhead,
        "available_bytes": available_bytes(destination),
        "input_coverage": coverage,
        "imaging_files": len(inventory),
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
    tables = _selected_tables(data, ids, columns, criteria, matching_rows)
    merged = _merge(tables, ids) if merge and tables else None
    provenance = _provenance(data, ids, tables, merged, criteria, access_report, matching_rows)
    coverage = input_coverage(data, ids, tables=tables)
    inventory = list(file_inventory(data, ids, copy_files=copy_files, layout=file_layout))
    size, overhead = _output_size(ids, tables, merged, provenance, coverage, inventory)
    require_space(destination, size + overhead)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".hbn-export-", dir=destination.parent))
    try:
        write_table(stage / "input_coverage.csv", COVERAGE_COLUMNS, coverage)
        if inventory:
            write_table(stage / "file_inventory.csv", INVENTORY_COLUMNS, inventory)
        write_table(
            stage / "participants.csv",
            ("participant_id",),
            ({"participant_id": pid} for pid in sorted(ids)),
        )
        if merged:
            write_table(stage / "measurements.csv", *merged)
        else:
            for name, (fields, rows) in tables.items():
                if cancelled():
                    raise InterruptedError("Export cancelled")
                write_table(stage / f"{name}.csv", fields, rows)
        manifest = (
            _copy_selected_files(inventory, stage, progress, cancelled) if copy_files else []
        )
        if cancelled():
            raise InterruptedError("Export cancelled")
        provenance["files"] = manifest
        (stage / "provenance.json").write_text(
            _provenance_json(provenance), encoding="utf-8"
        )
        if destination.exists():
            raise FileExistsError(destination)
        stage.rename(destination)
        return destination
    finally:
        if stage.exists():
            shutil.rmtree(stage)
