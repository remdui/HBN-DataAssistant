"""Keep small public HBN tables available for field-based participant filters."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from ..core.files import sha256
from ..core.provenance import digest
from ..core.source_policy import PARTICIPANT_AVAILABILITY_TABLE
from ..research.tables import identifier_column, read_columns, read_table
from ..research.download_plan import is_public_table
from .listings import supports_table, table_listing

PUBLIC_SOURCE_PREFIX = "public:"


class FieldTables:
    """Cache public participant tables locally and retain the original table fingerprint."""

    def __init__(self, catalog, root, audit=None):
        self.catalog = catalog
        self.root = root / "field-tables"
        self.audit = audit

    def records(self):
        """List catalog sources that publish a participant table."""
        return [record for record in self.catalog.search() if self.supports(record)]

    def supports(self, record):
        """Include measured public tables whose participant key could be verified."""
        if supports_table(record):
            return True
        if self.audit and is_public_table(record):
            evidence = self.audit.direct_observation(record) or {}
            return bool(
                evidence.get("participant_list_rows")
                or (evidence.get("hbn_participant_rows") and evidence.get("malformed_rows", 0) == 0)
            )
        return False

    def _record(self, record_id):
        record = self.catalog.get(record_id)
        if not self.supports(record):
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
        record = self._record(record_id)
        return table_listing(record, cache=self.store, headerless_ids=self._is_participant_list(record))

    def _is_participant_list(self, record):
        evidence = self.audit.direct_observation(record) if self.audit else None
        return bool(evidence and evidence.get("participant_list_rows"))

    def fields(self, record_id):
        """Preview inspected columns before the researcher requests the table values."""
        record = self._record(record_id)
        if self._is_participant_list(record):
            return ("participant_id",)
        fields = self.source_columns(record_id)
        if not fields and self.audit:
            evidence = self.audit.direct_observation(record) or {}
            fields = next(iter(evidence.get("fields", {}).values()), ())
        if not fields:
            return ()
        key = identifier_column(fields)
        return tuple("participant_id" if field == key else field for field in fields)

    def source_columns(self, record_id):
        """Return the original public header, before normalizing the participant key."""
        record = self._record(record_id)
        if self._is_participant_list(record):
            return ()
        path = self._path(record)
        return tuple(read_columns(path)) if path.is_file() else ()

    def has_values(self, record_id):
        """Check whether this table is ready for an offline comparison."""
        return self._path(self._record(record_id)).is_file()

    def read(self, record_id, *, participant_id=None, cancelled=lambda: False):
        """Read the source with the same HBN identifier and missing-value checks as study inputs."""
        record = self._record(record_id)
        path = self._path(record)
        if not path.is_file():
            raise ValueError(f"Load the fields for {record_id} before applying its filters.")
        if self._is_participant_list(record):
            return read_table(path, "participant_id", headerless_ids=True,
                              participant_id=participant_id, cancelled=cancelled)
        evidence = self.audit.direct_observation(record) if self.audit else None
        measured_source = evidence and evidence.get("sha256") == sha256(path)
        return read_table(
            path, identifier_column(read_columns(path)),
            skip_unresolved=record_id == PARTICIPANT_AVAILABILITY_TABLE or bool(measured_source),
            participant_id=participant_id, cancelled=cancelled,
        )
