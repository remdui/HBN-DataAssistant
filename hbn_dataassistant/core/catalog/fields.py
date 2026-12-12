"""Published and locally observed schemas for HBN catalog resources."""

from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path

from .load import BUNDLED_CATALOG, read_json
from .assessments import instrument_keys
from ..files import atomic_json
from ...research.download_plan import is_public_file
from ...research.rbc import REGIONAL_STATS_SUFFIX, WHOLE_BRAIN_SUFFIX
from ...research.tables import read_columns

FIELD_MANIFEST = BUNDLED_CATALOG / "catalog_fields.json"


@dataclass(frozen=True)
class FieldSet:
    """Names from one table or instrument, with the scope of the evidence."""

    title: str
    version: str
    evidence: str
    columns: tuple[str, ...]
    source: str = ""
    types: dict = field(default_factory=dict)


@cache
def _published():
    if FIELD_MANIFEST.is_file():
        return read_json(FIELD_MANIFEST)
    return {}


class FieldInventory:
    """Keep schema metadata separate from participant records and from the catalog baseline."""

    def __init__(self, catalog, directory, field_tables, audit=None):
        self.catalog = catalog
        self.directory = Path(directory)
        self.field_tables = field_tables
        self.audit = audit

    def _entries(self, record_id):
        path = self.directory / f"{record_id}.json"
        return read_json(path) if path.is_file() else []

    def for_resource(self, record_id):
        """Return full field lists with independent evidence for each version or table."""
        record = self.catalog.get(record_id)
        published = _published()
        sets = [FieldSet(**entry) for entry in self._entries(record_id)]
        if self.audit:
            sets.extend(self._inspected_fields(record))
        for entry in published.get("tables", {}).get(record_id, ()):
            matches = any(
                tuple(group.columns) == tuple(entry["columns"]) and (
                    group.source == entry["source"] or
                    (group.title == entry["title"] and group.version == entry["version"])
                )
                for group in sets
            )
            if entry["source"] == record["url"] and not matches:
                sets.append(FieldSet(**entry))
        if self.field_tables.supports(record):
            cached = self.field_tables.source_columns(record_id)
            if cached and not any(
                tuple(group.columns) == cached and group.source == record["url"] for group in sets
            ):
                sets.append(FieldSet("Public table", "", "Cached source header", cached, record["url"]))
        for key in dict.fromkeys(name.casefold() for name in instrument_keys(record)):
            if entry := published.get("instruments", {}).get(key):
                sets.append(FieldSet(**entry))
        if record_id == "pheno_dictionary_r11":
            sets.extend(
                FieldSet(**entry)
                for _, entry in sorted(published.get("instruments", {}).items())
                if entry["source"] == record["url"]
            )
        if not sets:
            contract = record.get("data_contract", {})
            documented = tuple(contract.get("documented_columns", ()))
            if documented:
                sets.append(FieldSet(
                    "Catalog documentation", str(record.get("release", "")),
                    "Documented fields", documented, record.get("url", ""),
                ))
        return sets

    def _inspected_fields(self, record):
        if is_public_file(record):
            direct = self.audit.direct_observation(record)
            observations = (direct,) if direct else ()
        else:
            observations = self.audit.store.records(record["id"]).values()
        fields = {}
        for observed in observations:
            for title, columns in observed.get("fields", {}).items():
                fields.setdefault((title, observed["version"]), {}).update(dict.fromkeys(columns))
        return [
            FieldSet(title, version, "Observed file inspection", tuple(columns), record.get("url", ""))
            for (title, version), columns in fields.items()
        ]

    def _record(self, record_id, groups):
        if not groups:
            return
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries = self._entries(record_id)
        found = {(entry["title"], entry["version"], entry["evidence"]): entry for entry in entries}
        for group in groups:
            key = group.title, group.version, group.evidence
            previous = found.get(key, {}).get("columns", ())
            fields = tuple(dict.fromkeys((*previous, *group.columns)))
            found[key] = {**asdict(group), "columns": fields}
        atomic_json(self.directory / f"{record_id}.json", list(found.values()))

    def observe_download(self, request, path, kind):
        """Record original headers from a participant table or downloaded FreeSurfer tables."""
        if kind not in {"table", "rbc"}:
            return
        record = self.catalog.get(request.record_id)
        by_title = {}
        for file in request.files:
            name = Path(file.path).name
            if kind == "table":
                title = "Participant table"
            elif name.endswith(REGIONAL_STATS_SUFFIX):
                title = "FreeSurfer regional surface statistics"
            elif name.endswith(WHOLE_BRAIN_SUFFIX):
                title = "FreeSurfer whole-brain measurements"
            else:
                continue
            fields = read_columns(path / file.path)
            by_title.setdefault(title, {}).update(dict.fromkeys(fields))
        self._record(request.record_id, [
            FieldSet(title, request.version, "Observed download headers", tuple(fields), record.get("url", ""))
            for title, fields in by_title.items()
        ])

    def observe_prepared(self, data):
        """Record every filterable field exposed by the study’s actual table readers."""
        for item in data.inputs:
            if item.name in data.tables:
                self._record(item.record_id, [FieldSet(
                    "Study table", item.version, "Fields in prepared local inputs",
                    data.tables[item.name].columns,
                )])
