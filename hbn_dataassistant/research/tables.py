"""Read participant tables without assuming that rows represent unique people."""

from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from contextlib import contextmanager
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
TEXT_ENCODINGS = {
    "auto": "Automatic · UTF-8 or Unicode marker",
    "utf-8": "UTF-8",
    "utf-16": "UTF-16 with marker",
    "windows-1252": "Windows-1252",
    "latin-1": "Latin-1",
}
TABLE_DELIMITERS = {"auto": "From file extension", "comma": "Comma", "tab": "Tab", "semicolon": "Semicolon"}
SEPARATORS = {"comma": ",", "tab": "\t", "semicolon": ";"}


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

    def as_columns(self) -> dict[str, list]:
        """Return ordered column vectors with Python values and None for missing cells."""
        return {field: [row.get(field) for row in self.rows] for field in self.columns}

    def to_pandas(self):
        """Build a pandas DataFrame with nullable numeric columns and exact text codes."""
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError("Install hbn-dataassistant[analysis] to use Table.to_pandas().") from exc
        frame = pd.DataFrame({
            field: pd.Series(values, dtype=_pandas_dtype(values))
            for field, values in self.as_columns().items()
        })
        frame.attrs.update(self.provenance)
        return frame


def _pandas_dtype(values):
    """Keep mixed columns and integers outside the safe numeric range as Python values."""
    types = {type(value) for value in values if value is not None}
    if types == {str}:
        return "string"
    if types == {bool}:
        return "boolean"
    if types == {int} and all(value is None or -(2**63) <= value < 2**63 for value in values):
        return "Int64"
    if float in types and types <= {int, float} and all(
        type(value) is not int or abs(value) <= 2**53 for value in values
    ):
        return "Float64"
    return "object"


def _delimiter(path: Path) -> str:
    """Keep the header preview and the full import on the same delimiter."""
    return "\t" if path.suffix.lower() == ".tsv" else ","


@contextmanager
def _open_table(path, encoding):
    """Use a Unicode marker when present and require an explicit legacy encoding."""
    if encoding not in TEXT_ENCODINGS:
        raise ValueError(f"Unknown text encoding: {encoding}")
    codec = "utf-8-sig" if encoding in {"auto", "utf-8"} else encoding
    if encoding == "auto":
        with path.open("rb") as stream:
            if stream.read(2) in (BOM_UTF16_LE, BOM_UTF16_BE):
                codec = "utf-16"
    try:
        with path.open(encoding=codec, newline="") as stream:
            yield stream, codec
    except UnicodeError as exc:
        raise UnicodeError(f"{path.name}: cannot read this text as {codec}. Choose the file's text encoding.") from exc


def _input_delimiter(path, delimiter):
    """Resolve the same separator for header previews and complete reads."""
    if delimiter == "auto":
        return _delimiter(path)
    if delimiter not in SEPARATORS:
        raise ValueError(f"Unknown table delimiter: {delimiter}")
    return SEPARATORS[delimiter]


def read_columns(path: str | Path, *, encoding="auto", delimiter="auto") -> list[str]:
    """Read the header of a local CSV or TSV without loading any participant rows."""
    path = Path(path)
    with _open_table(path, encoding) as (stream, _):
        return next(csv.reader(stream, delimiter=_input_delimiter(path, delimiter)), [])


def read_input_columns(item):
    """Read the headers using the registered file interpretation."""
    return read_columns(item.path, encoding=item.encoding, delimiter=item.delimiter)


def read_input_table(item, *, participant_id=None, cancelled=lambda: False):
    """Apply the known public table ID policy during import and preparation."""
    return read_table(
        item.path,
        item.id_column,
        item.missing_codes,
        cancelled=cancelled,
        skip_unresolved=PUBLIC_TABLE_ID_COLUMNS.get(item.record_id) == item.id_column,
        encoding=item.encoding,
        delimiter=item.delimiter,
        participant_id=participant_id,
    )


def read_table(
    path, id_column, missing_codes=(), cancelled=lambda: False, *,
    skip_unresolved=False, headerless_ids=False, encoding="auto", delimiter="auto", participant_id=None,
):
    """Normalize HBN IDs and missing codes, retaining repeated rows and recording omissions."""
    path = Path(path)
    missing = {"", *missing_codes}
    checksum = sha256(path)
    separator = _input_delimiter(path, delimiter)
    with _open_table(path, encoding) as (stream, codec):
        reader = csv.DictReader(
            stream, delimiter=separator, fieldnames=(id_column,) if headerless_ids else None,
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
            if participant_id is not None and pid != participant_id:
                continue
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
    if unresolved and not rows and participant_id is None:
        raise ValueError(f"{path.name}: no recognized HBN participant IDs.")
    provenance = {"sha256": checksum}
    if encoding != "auto" or delimiter != "auto" or codec != "utf-8-sig":
        provenance["table_reading"] = {"encoding": codec, "separator": separator}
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
