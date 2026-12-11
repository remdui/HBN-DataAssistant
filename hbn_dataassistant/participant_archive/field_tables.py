"""Keep small public HBN tables available for field-based participant filters."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from ..core.provenance import digest
from ..core.source_policy import PARTICIPANT_AVAILABILITY_TABLE
from ..research.tables import identifier_column, read_columns, read_table
from .listings import supports_table, table_listing

PUBLIC_SOURCE_PREFIX = "public:"


class FieldTables:
    """Cache public participant tables locally and retain the original table fingerprint."""

    def __init__(self, catalog, root):
        self.catalog = catalog
        self.root = root / "field-tables"

    def records(self):
        """List catalog sources that publish a participant table."""
        return [record for record in self.catalog.search() if supports_table(record)]

    def _record(self, record_id):
        record = self.catalog.get(record_id)
        if not supports_table(record):
            raise ValueError("Choose a public HBN participant table.")
        return record

    def _path(self, record):
        suffix = Path(urlsplit(record["url"]).path).suffix.lower()
        return self.root / f"{record['id']}-{digest(record['url'])[:12]}{suffix}"

    def store(self, record, raw):
        """Publish a validated source table atomically after a successful source read."""
        path = self._path(record)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def download(self, record_id):
        """Fetch one public table using the archive’s bounded metadata reader."""
        table_listing(self._record(record_id), cache=self.store)

    def fields(self, record_id):
        """Read the fields from cached evidence, or return an empty tuple before loading."""
        fields = self.source_columns(record_id)
        if not fields:
            return ()
        key = identifier_column(fields)
        return tuple("participant_id" if field == key else field for field in fields)

    def source_columns(self, record_id):
        """Return the original public header, before normalizing the participant key."""
        path = self._path(self._record(record_id))
        return tuple(read_columns(path)) if path.is_file() else ()

    def read(self, record_id):
        """Read the source with the same HBN identifier and missing-value checks as study inputs."""
        path = self._path(self._record(record_id))
        if not path.is_file():
            raise ValueError(f"Load the fields for {record_id} before applying its filters.")
        return read_table(
            path, identifier_column(read_columns(path)),
            skip_unresolved=record_id == PARTICIPANT_AVAILABILITY_TABLE,
        )
