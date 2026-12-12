"""Save a reviewed GUI selection as a study plan for scripted reruns."""

from dataclasses import asdict
import json
from pathlib import Path

from jsonschema import ValidationError

from ..core.provenance import digest
from ..core.validation import validator


def table_fingerprints(data):
    """Fingerprint each table’s checksums and documented transformations."""
    return {name: digest(table.provenance) for name, table in data.tables.items()}


def _preprocessing(data):
    """Include steps the shared study runner can reproduce from a JSON plan."""
    steps = []
    for name, table in data.tables.items():
        for step in table.provenance.get("preprocessing", ()):
            if step["name"] != "numeric_columns":
                raise ValueError(f"{name}: custom preprocessing must be saved as a new input table first.")
            steps.append({"operation": "numeric_columns", "input": name, **step["parameters"]})
    return steps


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
    suffix = ".zip" if output.get("container") == "zip" else ""
    plan = {
        "inputs": inputs,
        "selection": {
            "pinned_participants": list(selection.participant_ids),
            **{key: criteria[key] for key in ("require", "require_types", "filters") if key in criteria},
        },
        "cohort_origin": {key: criteria[key] for key in ("cohort_snapshots", "cohort_criteria") if criteria.get(key)},
        "table_fingerprints": table_fingerprints(selection.data),
        "export": {
            **{name: value for name, value in output.items() if value is not None},
            "destination": path.stem + "-dataset" + suffix,
        },
    }
    if steps := _preprocessing(selection.data):
        plan["preprocessing"] = steps
    try:
        validator("study_plan").validate(plan)
    except ValidationError as exc:
        raise ValueError(f"Cannot save this study plan: {exc.message}") from exc
    content = json.dumps(plan, indent=2) + "\n"
    stream = path.open("x", encoding="utf-8")
    try:
        with stream:
            stream.write(content)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path
