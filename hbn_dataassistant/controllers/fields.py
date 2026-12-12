"""Published and locally available fields used to build participant filters."""

from ..core.catalog.measurements import measurement_sources
from ..participant_archive.field_tables import PUBLIC_SOURCE_PREFIX
from ..research.field_values import profile_field


class ParticipantFields:
    """Find a field, check its observed values, and construct a filter from its source."""

    def __init__(self, application):
        self.application = application

    def search(self, query="", *, record_id=None):
        """Return matching measures, their field names and their access state."""
        inventory = self.application.field_inventory
        if record_id is not None:
            inventory.catalog.get(record_id)
        return [
            {"title": source.title, "record_id": source.record_id, "state": source.state,
             "source": source.source or None, "fields": fields}
            for source in self.sources(record_id=record_id)
            if (fields := source.match(query)) is not None
        ]

    def sources(self, *, record_id=None):
        """Iterate measured field sources and their documented access requirements."""
        sources = measurement_sources(
            self.application.field_inventory, self.application.workspace.inputs(),
        )
        return (source for source in sources if record_id is None or source.record_id == record_id)

    def load(self, record_id):
        """Fetch a supported public filter table and return its parsed data."""
        tables = self.application.archive.field_tables
        if not tables.has_values(record_id):
            tables.download(record_id)
        return tables.read(record_id)

    def describe(self, source, column, *, load_public=False):
        """Return observed types, choices and ranges for one field's original codes."""
        if source.startswith(PUBLIC_SOURCE_PREFIX):
            record_id = source.removeprefix(PUBLIC_SOURCE_PREFIX)
            tables = self.application.archive.field_tables
            table = self.load(record_id) if load_public else tables.read(record_id)
        else:
            data = self.application.study.prepare(names=(source,))
            if source not in data.tables:
                raise ValueError(f"{source} has no participant table.")
            record_id = next(item.record_id for item in data.inputs if item.name == source)
            table = data.tables[source]
        if column not in table.columns:
            raise ValueError(f"Unknown field: {source}.{column}")
        return profile_field(table, column, record_id)
