"""Export a portable set of case tables and links to the original recordings."""

from dataclasses import asdict
import json
from pathlib import Path
import re

from ...core.identity import entities
from ...core.provenance import now
from ..export import ExportContents, estimate_package_size
from ..export_package import ExportPackage
from ..storage import require_space


def _table_exports(case):
    used = set()
    for item in case.tables:
        name = re.sub(r"[^a-z0-9]+", "-", item.name.casefold()).strip("-")[:65] or "observations"
        stem = name
        number = 2
        while name in used:
            name = f"{stem}-{number}"
            number += 1
        used.add(name)
        yield f"tables/{name}.csv", item


def _reports(case):
    pid = case.participant_id
    resources = [
        {"participant_id": pid, "resource": source["record_id"], "name": source["name"], "access": source["access"],
         "local": source["local"], **evidence}
        for source in case.sources
        for evidence in source["evidence"] or ({},)
    ]
    files = []
    for file in case.files:
        labels = entities(file.member or file.relative_path)
        files.append({
            "participant_id": pid, "resource": file.record_id, "version": file.version,
            "path": str(file.path), "member": file.member, "evidence": file.evidence,
            **{field: labels.get(field) for field in ("ses", "task", "run")},
        })
    packages = [{"participant_id": pid, **asdict(item), "path": str(item.path)} for item in case.packages]
    reports = {
        "participants.tsv": (("participant_id",), [{"participant_id": pid}]),
        "availability.tsv": (("participant_id", "resource", "name", "access", "local", "version",
                              "path", "measurement", "state", "evidence", "role"), resources),
        "local_files.tsv": (("participant_id", "resource", "version", "path", "member", "evidence", "ses", "task", "run"), files),
        "local_packages.tsv": (("participant_id", "name", "kind", "path", "evidence", "record_id"), packages),
    }
    if case.archive_members:
        reports["archive_members.tsv"] = (
            ("participant_id", "archive", "member", "size_bytes"),
            [{"participant_id": pid, "archive": path, **member}
             for path, members in case.archive_members.items() for member in members],
        )
    return reports


def export_case(case, destination, *, cancelled=lambda: False):
    """Save only this participant's rows, evidence, and file references to a ZIP."""
    destination = Path(destination).expanduser().resolve()
    if destination.suffix.lower() != ".zip":
        raise ValueError("Use a .zip filename for the participant case.")
    if destination.exists():
        raise FileExistsError(destination)
    reports = _reports(case)
    sources = {}
    for name, item in _table_exports(case):
        reports[name] = (item.table.columns, item.table.rows)
        sources[name] = {
            "record_id": item.record_id, "version": item.version, "origin": item.origin,
            "original_path": str(item.path) if item.path else None, "table": item.table.provenance,
        }
    provenance = {
        "kind": "participant_case", "created_at": now(), "participant_id": case.participant_id,
        "snapshots": case.cohort.snapshots, "tables": sources, "local_input_issue_count": len(case.issues),
        "output": {"table_files": [*sources, "participants.tsv"]},
        "notice": "Local research dataset. Review source terms and participant permissions before sharing.",
    }
    size, overhead = estimate_package_size(ExportContents(reports, provenance, []), "zip", destination, cancelled)
    require_space(destination, size + overhead)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ExportPackage(destination, "zip", cancelled) as package:
        for name, (columns, rows) in reports.items():
            package.table(name, columns, rows)
        package.text("provenance.json", json.dumps(provenance, indent=2) + "\n")
        return package.publish()
