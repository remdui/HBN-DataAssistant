"""Local research inputs and cohort construction, independent of Qt."""

from copy import copy, deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path
import json
import re

from ..core.archives import archive_members
from ..core.files import atomic_json, readable_input_file, registry_write, safe_relative
from ..core.identity import path_identity, normalize, classify
from .bids import raw_bids_version
from .bids_events import read_bids_events
from .file_inventory import StagedFiles
from .tables import TABLE_DELIMITERS, TEXT_ENCODINGS, Table, read_input_table
from .filters import rules_by_table
from .freesurfer import read_freesurfer
from .rbc import read_rbc


@dataclass(frozen=True)
class Input:
    """A registered research file or folder and the information needed to interpret it."""

    name: str
    record_id: str
    path: str
    kind: str
    version: str
    id_column: str = ""
    missing_codes: tuple[str, ...] = ()
    encoding: str = "auto"
    delimiter: str = "auto"

    def __post_init__(self):
        """Validate the input name and preserve an absolute path for later sessions."""
        if self.name.lower() in {
            "participants",
            "measurements",
            "provenance",
            "files",
            "input_coverage",
            "file_inventory",
            "bids_files",
            "columns",
        } or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.name):
            raise ValueError("Input name must use letters, numbers, underscores or hyphens")
        if self.kind not in ("table", "freesurfer", "rbc", "files", "bids_events") or not self.version.strip():
            raise ValueError("Choose an input type and document its dataset version")
        if self.encoding not in TEXT_ENCODINGS or self.delimiter not in TABLE_DELIMITERS:
            raise ValueError("Choose a supported table encoding and delimiter.")
        if self.kind != "table" and (self.encoding, self.delimiter) != ("auto", "auto"):
            raise ValueError("Table encoding and delimiter apply to participant tables.")
        object.__setattr__(self, "path", str(Path(self.path).expanduser().resolve()))
        object.__setattr__(self, "missing_codes", tuple(self.missing_codes))


def participant_files(path, cancelled=lambda: False, *, participant_id=None):
    """Associate paths by GUID, not by arbitrary directory ordering."""
    root = Path(path)
    if not root.is_dir():
        raise ValueError("Raw file inputs must be directories")
    bids = raw_bids_version(root)
    subjects = root / f"sub-{participant_id}" if bids and participant_id else root
    for file in sorted(subjects.rglob("*")):
        if cancelled():
            raise InterruptedError("File scan cancelled")
        relative = file.relative_to(root)
        if (
            any(part.startswith(".") for part in relative.parts)
            or not readable_input_file(root, file)
            or (bids and (len(relative.parts) == 1 or not relative.parts[0].startswith("sub-")))
        ):
            continue
        relative = relative.as_posix()
        safe_relative(relative)
        if root not in file.resolve().parents:
            raise ValueError("File outside input directory")
        identity_path = relative if bids else root.name + "/" + relative
        if (pid := path_identity(identity_path)) and (participant_id is None or pid == participant_id):
            yield pid, relative, file


class Workspace:
    """Manage the local input registry and load data for a research session."""

    def __init__(self, application):
        """Use the input registry associated with the application's runtime."""
        self.application = application
        self.path = application.runtime_dir / "workspace.json"

    def inputs(self):
        """Read current input registrations without loading the measurements."""
        if not self.path.exists():
            return []
        return [Input(**row) for row in json.loads(self.path.read_text(encoding="utf-8"))]

    def register(self, item):
        """Register an existing authorized local input; no copying or uploading."""
        self._check_input(item)
        # Fail before saving a malformed table. Directory scans are deferred.
        if item.kind == "table":
            read_input_table(item)
        with registry_write(self.path):
            items = self.inputs()
            if any(other.name.casefold() == item.name.casefold() for other in items):
                raise ValueError("An input with this name already exists")
            atomic_json(self.path, [asdict(other) for other in [*items, item]])

    def _check_input(self, item):
        """Check the input's source and path before registration or preparation."""
        record = self.application.catalog.get(item.record_id)
        if record["category"] == "competition":
            raise ValueError(
                "Competition data need a verified HBN identifier mapping before registration"
            )
        if not Path(item.path).exists():
            raise FileNotFoundError(item.path)
        return record

    def remove(self, name):
        """Remove a registration while leaving the source data in place."""
        with registry_write(self.path):
            atomic_json(self.path, [asdict(item) for item in self.inputs() if item.name != name])

    def update_table(self, item):
        """Validate revised table settings before replacing the registered input."""
        with registry_write(self.path):
            self._update_table(item)

    def _update_table(self, item):
        inputs = self.inputs()
        current = next((source for source in inputs if source.name == item.name), None)
        if current is None or current.kind != "table" or item.kind != "table":
            raise ValueError("Choose a registered participant table.")
        if (item.path, item.record_id) != (current.path, current.record_id):
            raise ValueError("Register a new input to change the source table.")
        self._check_input(item)
        read_input_table(item)
        atomic_json(self.path, [asdict(item if source == current else source) for source in inputs])

    def selected_inputs(self, names=None):
        """Resolve registered names without reading any measurement files."""
        items = self.inputs()
        if names is not None:
            wanted = set(names)
            if wanted - {item.name for item in items}:
                raise ValueError("Unknown workspace input")
            items = [item for item in items if item.name in wanted]
        return tuple(items)

    def prepare(self, names=None, *, progress=None, cancelled=lambda: False):
        """Read selected inputs and make them available for filtering."""
        return self.prepare_inputs(self.selected_inputs(names), progress=progress, cancelled=cancelled)

    def prepare_inputs(self, items, *, progress=None, cancelled=lambda: False):
        """Load explicit inputs for a study without modifying the workspace registry."""
        items = tuple(items)
        if len({item.name.lower() for item in items}) != len(items):
            raise ValueError("Study input names must be unique")
        records = {item.name: self._check_input(item) for item in items}
        allowed = {name: record.get("data_type_ids", ()) for name, record in records.items()}
        return ResearchData(
            items,
            allowed=allowed,
            archive_inputs={
                name for name, record in records.items() if record["route"] == "nitrc_release"
            },
            primary_suffixes=self.application.catalog.primary_file_suffixes(),
            progress=progress,
            cancelled=cancelled,
        )


class ResearchData:
    """A session over selected local sources, with explicit row grain."""

    def __init__(
        self,
        inputs,
        *,
        allowed=None,
        archive_inputs=(),
        primary_suffixes=None,
        progress=None,
        cancelled=lambda: False,
    ):
        """Read input tables and identify local files and data types by participant."""
        self.inputs = tuple(inputs)
        self.tables = {}
        self.files = {}
        self.staged_files = {}
        self.types = {}
        allowed = allowed or {}
        for item in self.inputs:
            if cancelled():
                raise InterruptedError("Input loading cancelled")
            if progress:
                progress(f"Loading {item.name}")
            if item.kind == "table":
                self.tables[item.name] = read_input_table(item, cancelled=cancelled)
            elif item.kind == "freesurfer":
                self.tables[item.name] = read_freesurfer(item.path, cancelled=cancelled)
            elif item.kind == "rbc":
                self.tables[item.name] = read_rbc(
                    item.path, item.missing_codes, cancelled=cancelled
                )
            elif item.kind == "bids_events":
                self.tables[item.name] = read_bids_events(
                    item.path, item.missing_codes, cancelled=cancelled
                )
                if "eeg_events" in allowed.get(item.name, ()):
                    self.types.setdefault("eeg_events", set()).update(self.tables[item.name].participants)
            else:
                self.files[item.name] = tuple(participant_files(item.path, cancelled=cancelled))
                self._load_file_types(
                    item.name,
                    allowed.get(item.name, ()),
                    item.name in archive_inputs,
                    primary_suffixes,
                    cancelled,
                )
            if item.kind in ("rbc", "freesurfer"):
                self.types.setdefault("freesurfer_stats", set()).update(
                    self.tables[item.name].participants
                )

    def remember_staged_files(self, *, copy_files, cancelled):
        """Read file sizes and BIDS versions before an inventory-only input is removed."""
        for item in self.inputs:
            if item.name not in self.files:
                continue
            root = Path(item.path)
            sizes = None
            if not copy_files:
                sizes = {}
                for _, _, path in self.files[item.name]:
                    if cancelled():
                        raise InterruptedError("File inventory cancelled")
                    sizes[path] = path.stat().st_size
            self.staged_files[item.name] = StagedFiles(root, raw_bids_version(root), sizes)

    def _load_file_types(self, name, allowed, inspect_archives, primary_suffixes, cancelled):
        """Recognize MRI and EEG files inside native releases without unpacking them."""
        for participant, relative, path in self.files[name]:
            if cancelled():
                raise InterruptedError("Input loading cancelled")
            dtype, _ = classify(relative, allowed, primary_suffixes=primary_suffixes)
            if dtype:
                self.types.setdefault(dtype, set()).add(participant)
            if inspect_archives and relative.lower().endswith(".tar.gz"):
                for member, _ in archive_members(path, cancelled):
                    if path_identity(f"{participant}/{member}") != participant:
                        continue
                    dtype, _ = classify(member, allowed, primary_suffixes=primary_suffixes)
                    if dtype:
                        self.types.setdefault(dtype, set()).add(participant)

    def membership(self):
        """Return which participants are represented in each loaded input."""
        result = {name: table.participants for name, table in self.tables.items()}
        result.update({name: {pid for pid, _, _ in files} for name, files in self.files.items()})
        return result

    def transform_table(self, name, transform, *, label: str, parameters=None):
        """Return prepared data with a transformed table and documented preprocessing.

        The callback receives a copy of the input Table. It may add or replace
        measurements while keeping the participant keys and row order. Use
        study selection to decide which participants to include.
        """
        original = self.tables[name]
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Record a name or version for the preprocessing step")
        # Keep caller-owned parameters and the loaded data safe from later mutation.
        step = {"name": label, "parameters": deepcopy(parameters or {})}
        json.dumps(step, allow_nan=False)
        transformed = transform(deepcopy(original))
        if not isinstance(transformed, Table):
            raise TypeError("Preprocessing must return a Table")
        columns = set(transformed.columns)
        if (
            "participant_id" not in columns
            or len(columns) != len(transformed.columns)
            or any("participant_id" not in row or not row.keys() <= columns for row in transformed.rows)
        ):
            raise ValueError("Preprocessed rows must match the declared columns")
        if [row["participant_id"] for row in transformed.rows] != [
            row["participant_id"] for row in original.rows
        ]:
            raise ValueError("Preprocessing must preserve participant identifiers and row order")
        provenance = deepcopy(original.provenance)
        provenance["preprocessing"] = [*provenance.get("preprocessing", ()), step]
        updated = copy(self)
        updated.tables = {**self.tables, name: replace(transformed, provenance=provenance)}
        return updated

    def select(self, *, require=(), require_types=(), filters=(), participants=None):
        """Default to all observed local participants; AND selected constraints.

        Rules within a table must hold on the same row. Cross-source rules
        match participants, not necessarily the same visit.
        """
        membership = self.membership()
        selected = set().union(*membership.values())
        if participants is not None:
            ids = [normalize(pid) for pid in participants]
            if None in ids:
                raise ValueError("Unresolved participant in selection")
            selected.intersection_update(ids)
        for name in require:
            selected.intersection_update(membership[name])
        for dtype in require_types:
            selected.intersection_update(self.types.get(dtype, set()))
        for name, rules in rules_by_table(self.tables, filters).items():
            selected.intersection_update(
                row["participant_id"]
                for row in self.tables[name].rows
                if all(rule.matches(row) for rule in rules)
            )
        return tuple(sorted(selected))
