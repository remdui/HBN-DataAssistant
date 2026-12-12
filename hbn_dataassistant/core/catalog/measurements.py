"""Find documented measures and show how their values can be used."""

from dataclasses import dataclass

from .assessments import assessment_keywords, assessment_unshared, instrument_keys
from .fields import _published
from ...participant_archive.field_tables import PUBLIC_SOURCE_PREFIX
from ...research.access import LORIS
from ...research.tables import read_input_columns


@dataclass(frozen=True)
class MeasurementSource:
    """One public table, approved local input, or published instrument definition."""

    title: str
    record_id: str
    state: str
    fields: tuple[str, ...] = ()
    source: str = ""
    keywords: str = ""

    def match(self, query):
        """Return the matching fields, or None when neither table nor field matches."""
        words = query.casefold().split()
        title = f"{self.title} {self.keywords}".casefold()
        if not words:
            return self.fields
        direct = tuple(field for field in self.fields if all(word in field.casefold() for word in words))
        if direct:
            return direct
        matching = tuple(
            field for field in self.fields
            if all(word in title or word in field.casefold() for word in words)
        )
        return matching if matching or all(word in title for word in words) else None


def measurement_sources(inventory, inputs):
    """Combine documented schemas and accessible values without reading clinical rows."""
    records = {record["id"]: record for record in inventory.catalog.search()}
    published = _published().get("instruments", {})
    mapped = set()
    for item in inputs:
        if item.kind == "files":
            continue
        if item.kind == "table":
            try:
                fields = tuple(field for field in read_input_columns(item) if field != item.id_column)
            except (OSError, UnicodeError, ValueError):
                continue
        else:
            fields = tuple(dict.fromkeys(
                field for group in inventory.for_resource(item.record_id)
                if group.evidence == "Fields in prepared local inputs" and group.version == item.version
                for field in group.columns if field != "participant_id"
            ))
        record = records[item.record_id]
        yield MeasurementSource(item.name, item.record_id, "Local input", fields, item.name,
                                keywords=f"{record['name']} {assessment_keywords(record)}")

    for record in records.values():
        rid = record["id"]
        if inventory.field_tables.supports(record):
            try:
                fields = inventory.field_tables.fields(rid)
            except (OSError, UnicodeError, ValueError):
                fields = ()
            ready = inventory.field_tables.has_values(rid)
            yield MeasurementSource(
                record["name"], rid, "Ready offline" if ready else "Public table",
                tuple(field for field in fields if field != "participant_id"),
                PUBLIC_SOURCE_PREFIX + rid,
            )
        elif record["access"] == LORIS and record["kind"] == "assessment":
            keys = tuple(dict.fromkeys(name.casefold() for name in instrument_keys(record)))
            mapped.update(keys)
            fields = tuple(dict.fromkeys(
                field for key in keys for field in published.get(key, {}).get("columns", ())
            ))
            yield MeasurementSource(
                record["name"], rid,
                "Not shared in Release 11" if assessment_unshared(record) else "LORIS export needed",
                fields, keywords=assessment_keywords(record),
            )
        elif rid != "pheno_dictionary_r11":
            fields = tuple(dict.fromkeys(
                field for group in inventory.for_resource(rid) for field in group.columns
            ))
            if fields:
                yield MeasurementSource(record["name"], rid, "View source", fields)

    if "loris" in records:
        for key, entry in published.items():
            if key not in mapped:
                yield MeasurementSource(
                    entry["title"], "loris", "LORIS export needed", tuple(entry["columns"]),
                    keywords=key,
                )
