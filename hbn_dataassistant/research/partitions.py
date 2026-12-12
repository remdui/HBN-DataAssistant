"""Assign whole participants to reproducible model development and test sets."""

from collections.abc import Mapping
import csv
from pathlib import Path

from ..core.files import sha256
from ..core.identity import normalize
from ..core.provenance import digest


DEFAULT_SEED = 42
DEFAULT_TUNE_PERCENT = 15
DEFAULT_TEST_PERCENT = 15
PARTITION_COLUMNS = ("participant_id", "split")
PARTITIONS = ("train", "tune", "test")


def _integer(value, name, minimum, maximum):
    """Keep percentages and seeds consistent in scripts, plans, and the desktop."""
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be a whole number from {minimum:,} to {maximum:,}.")
    return value


def _holdout_groups(tables, ids, holdout):
    """Require a known, unambiguous group for each participant in a group holdout."""
    if not isinstance(holdout, Mapping) or holdout.keys() != {"input", "column", "value"}:
        raise ValueError("Choose an input, a column, and a group value to hold out.")
    if any(not isinstance(value, str) or not value.strip() for value in holdout.values()):
        raise ValueError("Choose a recorded value for the group to hold out.")
    input_name, field, target = holdout["input"], holdout["column"], holdout["value"].strip()
    table = tables.get(input_name)
    if table is None or field not in table.columns or field == "participant_id":
        raise ValueError("Choose a group column from a loaded input table.")
    values = {pid: set() for pid in ids}
    for row in table.rows:
        if (pid := row["participant_id"]) in values:
            cell = row.get(field)
            values[pid].add(str(cell).strip() if cell is not None else "")
    missing = sum(not groups or "" in groups for groups in values.values())
    conflicting = sum(len(groups - {""}) > 1 for groups in values.values())
    if missing or conflicting:
        raise ValueError(
            f"{input_name} · {field} has missing group values for {missing:,} participants and "
            f"conflicting group values for {conflicting:,}. Choose a field with one known group per participant."
        )
    return {pid for pid, groups in values.items() if target in groups}


def _sample_count(population, percent):
    """Round to a whole person and give each requested split at least one."""
    return max(1, (population * percent + 50) // 100) if percent else 0


def _read_assignments(path):
    """Read one assignment per HBN identifier from a CSV or TSV."""
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    assignments = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        fields = reader.fieldnames or ()
        if not set(PARTITION_COLUMNS) <= set(fields) or len(fields) != len(set(fields)):
            raise ValueError("The assignment file needs unique columns named participant_id and split.")
        for line, row in enumerate(reader, 2):
            pid = normalize(row["participant_id"])
            group = (row["split"] or "").strip()
            if not pid or group not in PARTITIONS or None in row:
                raise ValueError(f"{path.name}: invalid participant or split on row {line}.")
            if pid in assignments:
                raise ValueError(f"{path.name}: participant repeated on row {line}. Each person needs one assignment.")
            assignments[pid] = group
    return assignments


def _reuse_assignments(ids, settings):
    """Apply saved labels to a subset while protecting the original test assignment."""
    if settings.keys() - {"assignment_file", "assignment_sha256"}:
        raise ValueError("A saved assignment file already defines the seed, percentages, and held-out group.")
    if not isinstance(settings["assignment_file"], str) or not settings["assignment_file"].strip():
        raise ValueError("Choose a saved assignment file.")
    path = Path(settings["assignment_file"]).expanduser().resolve()
    if path.suffix.lower() not in {".tsv", ".csv"}:
        raise ValueError("Choose a CSV or TSV assignment file.")
    checksum = sha256(path)
    if "assignment_sha256" in settings and checksum != settings["assignment_sha256"]:
        raise ValueError("The assignment file changed since it was reviewed.")
    assignments = _read_assignments(path)
    if sha256(path) != checksum:
        raise ValueError("The assignment file changed while it was being read.")
    selected = set(ids)
    if missing := selected - assignments.keys():
        raise ValueError(f"The saved assignments are missing {len(missing):,} participants from this selection.")
    split = {name: set() for name in PARTITIONS}
    for pid in selected:
        split[assignments[pid]].add(pid)
    return split, {
        "method": "saved assignments", "assignment_file": path.name, "assignment_sha256": checksum,
        "counts": {name: len(members) for name, members in split.items()},
    }


def participant_split(tables, ids, settings):
    """Return participant sets and the exact options needed to reproduce them."""
    if isinstance(settings, Mapping) and "assignment_file" in settings:
        return _reuse_assignments(ids, settings)
    if not isinstance(settings, Mapping) or settings.keys() - {
        "seed", "tune_percent", "test_percent", "holdout",
    }:
        raise ValueError("Choose valid model split settings.")
    seed = _integer(settings.get("seed", DEFAULT_SEED), "The seed", 0, 2**31 - 1)
    tune = _integer(settings.get("tune_percent", DEFAULT_TUNE_PERCENT), "The tuning percentage", 0, 98)
    ids = set(ids)
    options = {"seed": seed, "tune_percent": tune}
    if "holdout" in settings:
        if "test_percent" in settings:
            raise ValueError("A held-out group determines the test size. Remove the test percentage.")
        holdout = settings["holdout"]
        test = _holdout_groups(tables, ids, holdout)
        if not test:
            raise ValueError("The chosen holdout value has no participants in this cohort.")
        options["holdout"] = {**holdout, "value": holdout["value"].strip()}
        available = ids - test
        test_count = 0
    else:
        test_percent = _integer(settings.get("test_percent", DEFAULT_TEST_PERCENT), "The test percentage", 1, 99)
        if tune + test_percent >= 100:
            raise ValueError("Tuning and test percentages must leave participants for training.")
        options["test_percent"] = test_percent
        test = set()
        available = ids
        test_count = _sample_count(len(ids), test_percent)

    tune_count = _sample_count(len(available), tune)
    if test_count + tune_count >= len(available):
        raise ValueError("This selection is too small for the requested split. Adjust the percentages or cohort.")

    ranked = sorted(available, key=lambda pid: (digest([seed, pid]), pid))
    split = {
        "train": set(ranked[test_count + tune_count:]),
        "tune": set(ranked[test_count:test_count + tune_count]),
        "test": test or set(ranked[:test_count]),
    }
    return split, {
        **options,
        "method": "held-out group" if "holdout" in options else "seeded participant split",
        "algorithm": "SHA-256 ranking v1",
        "counts": {name: len(members) for name, members in split.items()},
    }
