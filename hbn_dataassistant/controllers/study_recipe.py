"""Save a reviewed GUI selection as a study plan for scripted reruns."""

from dataclasses import asdict
import json
from pathlib import Path

from ..core.provenance import digest
from ..core.validation import validator


def table_fingerprints(data):
    """Fingerprint each table’s checksums and documented transformations."""
    return {name: digest(table.provenance) for name, table in data.tables.items()}


def write_recipe(selection, path, output):
    """Save local inputs, cohort membership, filters, and export choices as JSON."""
    if not selection.participant_ids:
        raise ValueError("Select participants before saving a study plan.")
    path = Path(path).expanduser().resolve()
    inputs = []
    for item in selection.data.inputs:
        fields = asdict(item)
        if not item.id_column:
            fields.pop("id_column")
        fields["missing_codes"] = list(item.missing_codes)
        inputs.append(fields)
    criteria = selection.criteria
    plan = {
        "inputs": inputs,
        "selection": {
            "pinned_participants": list(selection.participant_ids),
            **{key: criteria[key] for key in ("require", "require_types", "filters") if key in criteria},
        },
        "cohort_origin": {key: criteria[key] for key in ("cohort_snapshots", "cohort_criteria") if criteria.get(key)},
        "table_fingerprints": table_fingerprints(selection.data),
        "export": {**output, "destination": path.stem + "-dataset"},
    }
    validator("study_plan").validate(plan)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(plan, stream, indent=2)
        stream.write("\n")
    return path
