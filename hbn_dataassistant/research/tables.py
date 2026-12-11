"""Read participant tables without assuming that rows represent unique people."""

import csv
from dataclasses import dataclass, field
from pathlib import Path

from ..core.identity import normalize
from ..core.files import sha256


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


def read_table(path, id_column, missing_codes=(), cancelled=lambda: False):
    """Normalize HBN IDs and configured missing codes; retain repeated rows."""
    path = Path(path)
    missing = {"", *missing_codes}
    checksum = sha256(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=_delimiter(path))
        fields = reader.fieldnames or []
        if id_column not in fields or len(set(fields)) != len(fields) or "" in fields:
            raise ValueError(f"Invalid or ambiguous ID column in {path.name}")
        columns = tuple(field for field in fields if field != id_column)
        if "participant_id" in columns:
            raise ValueError("participant_id is reserved for the normalized identifier")
        rows = []
        for number, row in enumerate(reader, 2):
            if cancelled():
                raise InterruptedError("Table read cancelled")
            if None in row or None in row.values():
                raise ValueError(f"{path.name}: malformed row {number}")
            pid = normalize(row[id_column])
            if not pid:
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
    return Table(("participant_id", *columns), tuple(rows), {"sha256": checksum})


def write_table(path, columns, rows):
    """Write the requested fields as UTF-8 CSV in the supplied column order."""
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        write_csv(stream, columns, rows)


def write_csv(stream, columns, rows):
    """Use the same CSV representation for estimates and on-disk exports."""
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows({column: row.get(column) for column in columns} for row in rows)
