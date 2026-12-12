"""Use source BIDS metadata and create a manifest for downstream pipelines."""

from collections import defaultdict
import csv
import json
from pathlib import Path, PurePosixPath
import re

from ..core.files import readable_input_file
from ..core.identity import entities, normalize

BIDS_COLUMNS = (
    "participant_id", "input", "resource", "version", "bids_root", "bids_version",
    "subject", "session", "task", "acquisition", "run", "recording", "echo", "direction",
    "part", "split", "datatype", "suffix", "extension", "source_relative_path", "source_path",
    "exported_bids_root", "exported_path",
)

ROOT_DOCUMENTS = frozenset({
    "dataset_description.json", "participants.json", "README", "README.md",
    "LICENSE", "LICENSE.txt", "CHANGES", "CHANGES.md",
})
INHERITED = re.compile(
    r"(?:(?:task|acq|ce|rec|dir|run|mod|echo|recording|flip|inv|mt|part|split)-[A-Za-z0-9]+_)*"
    r"(?:T1w|T2w|FLAIR|bold|sbref|dwi|epi|phasediff|magnitude[12]?|fieldmap|eeg|events|"
    r"channels|electrodes|coordsystem|physio|stim|beh|eyetrack)\.(?:json|tsv|bval|bvec)\Z"
)
EXTENSIONS = {
    "anat": (".nii.gz", ".nii"), "func": (".nii.gz", ".nii"),
    "dwi": (".nii.gz", ".nii"), "fmap": (".nii.gz", ".nii"),
    "eeg": (".vhdr", ".set", ".edf", ".bdf", ".fif"),
    "beh": (".tsv.gz", ".tsv"),
}
MRI_SUFFIXES = {
    "anat": {"T1w", "T2w", "FLAIR", "T2star", "T2starw", "PDw", "inplaneT1", "inplaneT2", "UNIT1"},
    "func": {"bold", "sbref"}, "dwi": {"dwi", "sbref"},
    "fmap": {"epi", "phasediff", "phase1", "phase2", "magnitude", "magnitude1", "magnitude2", "fieldmap"},
}


def shared_metadata(path):
    """Keep dataset and inherited metadata at the root of a pinned BIDS listing."""
    return path in ROOT_DOCUMENTS or bool(INHERITED.fullmatch(path))


def raw_bids_version(root):
    """Read the identity of an existing local raw BIDS dataset."""
    description = root / "dataset_description.json"
    try:
        if not readable_input_file(root, description) or description.stat().st_size > 64 * 1024:
            return None
        data = json.loads(description.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("DatasetType", "raw") != "raw":
        return None
    version = data.get("BIDSVersion")
    if data.get("Name") and isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", version):
        return version
    return None


def _recording(relative, participant):
    """Recognize a primary HBN BIDS acquisition using its original label and layout."""
    path = PurePosixPath(relative)
    if len(path.parts) not in (3, 4):
        return None
    subject = path.parts[0]
    datatype = path.parent.name
    if not subject.startswith("sub-") or normalize(subject) != participant:
        return None
    if not path.name.startswith(subject + "_"):
        return None
    extension = next((ext for ext in EXTENSIONS.get(datatype, ()) if path.name.endswith(ext)), None)
    if extension is None:
        return None
    labels = entities(relative)
    if len(path.parts) == 4:
        session = labels.get("ses")
        if not session or path.parts[1] != "ses-" + session or f"_ses-{session}_" not in path.name:
            return None
    elif labels.get("ses"):
        return None
    stem = path.name.removesuffix(extension)
    suffix = stem.rsplit("_", 1)[-1]
    if suffix not in MRI_SUFFIXES.get(datatype, {datatype}):
        return None
    return {
        "subject": subject.removeprefix("sub-"), "session": labels.get("ses"),
        "task": labels.get("task"), "acquisition": labels.get("acq"),
        "run": labels.get("run"), "recording": labels.get("recording"),
        "echo": labels.get("echo"), "direction": labels.get("dir"),
        "part": labels.get("part"), "split": labels.get("split"),
        "datatype": datatype, "suffix": suffix, "extension": extension,
    }


def pipeline_inputs(data, inventory, *, preserve_layout):
    """List primary recordings and identify copies that retain the source BIDS layout."""
    roots = {item.name: Path(item.path) for item in data.inputs if item.kind == "files"}
    roots.update({name: stage.root for name, stage in data.staged_files.items()})
    versions = {
        name: data.staged_files[name].bids_version if name in data.staged_files else raw_bids_version(root)
        for name, root in roots.items()
    }
    for row in inventory:
        name = row["input"]
        relative = row["source_relative_path"]
        root = roots[name]
        if not versions[name] or row["source_path"] != str(root / relative):
            continue
        recording = _recording(relative, row["participant_id"])
        if recording:
            copied = preserve_layout and row["exported_path"]
            yield {
                **{field: row[field] for field in ("participant_id", "input", "resource", "version", "source_path")},
                "source_relative_path": relative, "bids_root": str(root), "bids_version": versions[name], **recording,
                "exported_bids_root": f"files/{name}" if copied else None,
                "exported_path": row["exported_path"] if copied else None,
            }


def export_metadata(recordings):
    """Copy shared metadata once per selected BIDS root, excluding full-cohort tables."""
    roots = {
        row["exported_bids_root"]: row for row in recordings if row["exported_bids_root"]
    }
    for copied_root, row in roots.items():
        root = Path(row["bids_root"])
        for path in sorted(root.iterdir()):
            if shared_metadata(path.name) and readable_input_file(root, path):
                yield {
                    **{field: row[field] for field in ("input", "resource", "version")},
                    "participant_id": None,
                    "source_relative_path": path.name,
                    "source_path": str(path),
                    "exported_path": f"{copied_root}/{path.name}",
                    "size_bytes": path.stat().st_size,
                }


def export_participants(recordings):
    """Keep the original BIDS metadata for participants copied to each root."""
    subjects = defaultdict(set)
    for row in recordings:
        if root := row["exported_bids_root"]:
            subjects[(root, row["bids_root"])].add(f"sub-{row['subject']}")
    for (root, source), labels in sorted(subjects.items()):
        yield f"{root}/participants.tsv", _participant_rows(Path(source), labels)


def _participant_rows(root, labels):
    """Read selected subject rows and use BIDS missing values for absent metadata."""
    path = root / "participants.tsv"
    if not readable_input_file(root, path):
        return ("participant_id",), [{"participant_id": label} for label in sorted(labels)]

    selected = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        header = reader.fieldnames or []
        if "participant_id" not in header or "" in header or len(set(header)) != len(header):
            raise ValueError(f"{path}: participants table needs unique fields including participant_id.")
        fields = ("participant_id", *(field for field in header if field != "participant_id"))
        for row in reader:
            label = row["participant_id"]
            if label not in labels:
                continue
            if label in selected or None in row or None in row.values():
                raise ValueError(f"{path}: invalid or repeated metadata for a selected participant.")
            selected[label] = row
    missing = dict.fromkeys(fields[1:], "n/a")
    return fields, [
        selected.get(label, {**missing, "participant_id": label}) for label in sorted(labels)
    ]
