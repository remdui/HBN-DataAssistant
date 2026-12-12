"""Read participant tables without assuming that rows represent unique people."""

import csv
from dataclasses import dataclass, field
from pathlib import Path

from ..core.identity import normalize
from ..core.files import sha256
from ..core.source_policy import PUBLIC_TABLE_ID_COLUMNS

ID_HEADERS = {
    "participantid", "participants", "participant", "identifier",
    "identifiers", "eid", "subjectid", "id",
}


def identifier_column(fields):
    """Find a single unambiguous HBN identifier in a published table header."""
    candidates = [
        field for field in fields if "".join(c for c in field.lower() if c.isalnum()) in ID_HEADERS
    ]
    if len(candidates) != 1 or len(fields) != len(set(fields)):
        raise ValueError("Participant ID column could not be established for this table.")
    return candidates[0]


@dataclass(frozen=True)
class Table:
    """A local measurement table with validated participant keys and source provenance."""

    columns: tuple[str, ...]
    rows: tuple[dict, ...]
    provenance: dict = field(default_factory=dict)

    @property
    def participants(self):
        """Return the distinct HBN identifiers represented by the rows."""
        return {row["participant_id"] for row in self.rows}


def _delimiter(path: Path) -> str:
    """Keep the header preview and the full import on the same delimiter."""
    return "\t" if path.suffix.lower() == ".tsv" else ","


def read_columns(path: str | Path) -> list[str]:
    """Read the header of a local CSV or TSV without loading any participant rows."""
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return next(csv.reader(stream, delimiter=_delimiter(path)), [])


def read_input_table(item, *, cancelled=lambda: False):
    """Apply the known public table ID policy during import and preparation."""
    return read_table(
        item.path,
        item.id_column,
        item.missing_codes,
        cancelled=cancelled,
        skip_unresolved=PUBLIC_TABLE_ID_COLUMNS.get(item.record_id) == item.id_column,
    )


def read_table(
    path, id_column, missing_codes=(), cancelled=lambda: False, *,
    skip_unresolved=False, headerless_ids=False,
):
    """Normalize HBN IDs and missing codes, retaining repeated rows and recording omissions."""
    path = Path(path)
    missing = {"", *missing_codes}
    checksum = sha256(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(
            stream, delimiter=_delimiter(path), fieldnames=(id_column,) if headerless_ids else None,
        )
        fields = reader.fieldnames or []
        if id_column not in fields or len(set(fields)) != len(fields) or "" in fields:
            raise ValueError(f"Invalid or ambiguous ID column in {path.name}")
        columns = tuple(field for field in fields if field != id_column)
        if "participant_id" in columns:
            raise ValueError("participant_id is reserved for the normalized identifier")
        rows = []
        unresolved = 0
        for number, row in enumerate(reader, 1 if headerless_ids else 2):
            if cancelled():
                raise InterruptedError("Table read cancelled")
            if None in row or None in row.values():
                raise ValueError(f"{path.name}: malformed row {number}")
            pid = normalize(row[id_column])
            if not pid:
                # Count unresolved published labels without guessing their identity.
                if skip_unresolved:
                    unresolved += 1
                    continue
                raise ValueError(
                    f"{path.name}: unresolved identifier at row {number}. Correct or map it before import."
                )
            rows.append(
                {
                    "participant_id": pid,
                    **{
                        field: None if row[field].strip() in missing else row[field].strip()
                        for field in columns
                    },
                }
            )
    if sha256(path) != checksum:
        raise ValueError(f"Table changed while reading: {path.name}")
    if unresolved and not rows:
        raise ValueError(f"{path.name}: no recognized HBN participant IDs.")
    provenance = {"sha256": checksum}
    if unresolved:
        provenance["rows_without_hbn_id"] = unresolved
    return Table(("participant_id", *columns), tuple(rows), provenance)


def write_table(path, columns, rows, *, cancelled=lambda: False):
    """Write the requested fields as UTF-8 CSV in the supplied column order."""
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        write_csv(stream, columns, rows, delimiter=_delimiter(Path(path)), cancelled=cancelled)


def write_csv(stream, columns, rows, *, delimiter=",", cancelled=lambda: False):
    """Use the same delimited representation for estimates and on-disk exports."""
    writer = csv.DictWriter(stream, fieldnames=columns, delimiter=delimiter)
    if cancelled():
        raise InterruptedError("Table write cancelled")
    writer.writeheader()
    for row in rows:
        if cancelled():
            raise InterruptedError("Table write cancelled")
        writer.writerow({column: row.get(column) for column in columns})
