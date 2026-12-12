"""Save a reviewed GUI selection as a study plan for scripted reruns."""

from dataclasses import asdict
import json
from pathlib import Path

from jsonschema import ValidationError

from ..core.provenance import digest
from ..core.files import readable_input_file
from ..core.validation import validator
from ..research.bids import raw_bids_version, shared_metadata
from ..research.anchor_join import validate_anchor_join
from ..research.partitions import participant_split
from ..research.preprocessing import PREPARATION_OPERATIONS


def table_fingerprints(data):
    """Fingerprint each table’s checksums and documented transformations."""
    return {name: digest(table.provenance) for name, table in data.tables.items()}


def file_fingerprints(data, participants, *, cancelled=lambda: False):
    """Detect changes to selected recording paths, sizes, and modification times."""
    ids = set(participants)
    roots = {item.name: Path(item.path) for item in data.inputs if item.kind == "files"}
    result = {}
    for name, files in data.files.items():
        sources = {relative: path for pid, relative, path in files if pid in ids}
        root = roots[name]
        if sources and raw_bids_version(root):
            sources.update({
                path.name: path for path in root.iterdir()
                if (shared_metadata(path.name) or path.name == "participants.tsv")
                and readable_input_file(root, path)
            })
        inventory = []
        for relative, path in sorted(sources.items()):
            if cancelled():
                raise InterruptedError("Recording inventory check cancelled.")
            if not readable_input_file(root, path):
                raise ValueError(f"{name}: reload the study input before saving or running the plan.")
            details = path.stat()
            inventory.append((relative, details.st_size, details.st_mtime_ns))
        result[name] = digest(inventory)
    return result


def _preprocessing(data):
    """Include steps the shared study runner can reproduce from a JSON plan."""
    steps = []
    for name, table in data.tables.items():
        for step in table.provenance.get("preprocessing", ()):
            if step["name"] not in PREPARATION_OPERATIONS:
                raise ValueError(f"{name}: custom preprocessing must be saved as a new input table first.")
            steps.append({"operation": step["name"], "input": name, **step["parameters"]})
    return steps


def write_recipe(selection, path, output):
    """Save local inputs, cohort membership, filters, and export choices as JSON."""
    if not selection.participant_ids:
        raise ValueError("Select participants before saving a study plan.")
    if (join := output.get("anchor_join")) is not None:
        validate_anchor_join(
            {name: table.columns for name, table in selection.data.tables.items()}, join,
            merge=output.get("merge", False), join_keys=output.get("join_keys"),
        )
    if (settings := output.get("model_split")) is not None:
        _, details = participant_split(selection.data.tables, selection.participant_ids, settings)
        if "assignment_file" in settings:
            output = {
                **output, "model_split": {
                    "assignment_file": str(Path(settings["assignment_file"]).expanduser().resolve()),
                    "assignment_sha256": details["assignment_sha256"],
                },
            }
    path = Path(path).expanduser().resolve()
    inputs = []
    for item in selection.data.inputs:
        fields = asdict(item)
        if not item.id_column:
            fields.pop("id_column")
        for field in ("encoding", "delimiter"):
            if fields[field] == "auto":
                fields.pop(field)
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
    if selection.data.files:
        plan["file_fingerprints"] = file_fingerprints(selection.data, selection.participant_ids)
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
