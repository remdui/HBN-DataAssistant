"""Validated, read-only view of the static HBN source registry."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
import hashlib
import json

from ..source_policy import PUBLIC_ACCESS as PUBLIC_ACCESS
from .assessments import assessment_keywords, matches_release
from .load import BUNDLED_CATALOG, load_catalog


class CatalogError(Exception):
    """Catalog or schema could not be loaded or validated."""


@dataclass(frozen=True)
class CatalogSummary:
    """Counts describing the scope of the curated resource registry."""

    version: str
    records: int
    data_types: int
    named_file_locators: int
    documented_instruments: int
    releases: int
    sources: int
    scope: str

    def as_dict(self) -> dict:
        """Return the counts in a form suitable for the CLI and reports."""
        return asdict(self)


class Catalog:
    """Load once, validate once, then query without mutation or network access.

    Returned dictionaries are independent copies. A record is a source-level
    resource, not necessarily a downloadable file or a participant.
    """

    def __init__(self, directory: str | Path | None = None):
        """Validate the bundled catalog or a researcher-supplied catalog directory."""
        from .. import validation

        self._directory = Path(directory or BUNDLED_CATALOG).expanduser().resolve()
        try:
            path = self._directory / "catalog.json"
            if not path.exists():
                path = self._directory / "data_catalog.json"
            data = load_catalog(path)
            records, types, locators, instruments = validation.check_catalog(data, self._directory)
        except Exception as exc:
            raise CatalogError(f"Catalog validation failed in {self._directory}: {exc}") from exc
        self._data = data
        self.fingerprint = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self._records = records
        self._summary = CatalogSummary(
            data["schema_version"],
            len(records),
            len(types),
            len(locators),
            len(instruments),
            len(data["releases"]),
            len(data["sources"]),
            data["scope"],
        )

    @property
    def sections(self):
        """Return the top-level section names in catalog order."""
        return tuple(self._data)

    @property
    def directory(self) -> Path:
        """Return the directory from which the catalog was loaded."""
        return self._directory

    @property
    def summary(self) -> CatalogSummary:
        """Return the cached counts for the validated catalog."""
        return self._summary

    def section(self, name: str) -> Any:
        """Return a defensive copy of any top-level catalog section."""
        return deepcopy(self._data[name])

    def get(self, record_id: str) -> dict:
        """Return an exact record by its stable ID; raises KeyError if absent."""
        return deepcopy(self._records[record_id])

    def resolve(self, record_id: str) -> dict:
        """Record together with shared routing/access/source definitions."""
        record = self.get(record_id)
        return {
            "record": record,
            "route_definition": self.section("routes")[record["route"]],
            "access_profile": self.section("access_profiles")[record["access"]],
            "source_url": self._data["sources"][record["source"]],
            "data_types": [
                deepcopy(t)
                for t in self._data["data_types"]
                if t["id"] in record.get("data_type_ids", [])
            ],
            "warnings": [
                deepcopy(w)
                for w in self._data["source_conflicts"]
                if w["id"] in record.get("warning_ids", [])
            ],
        }

    def values(self, field: str) -> list[str]:
        """Unique present string values, useful for filters."""
        return sorted(
            {r[field] for r in self._records.values() if isinstance(r.get(field), str)},
            key=str.casefold,
        )

    def search(
        self,
        query: str = "",
        *,
        category: str | None = None,
        provider: str | None = None,
        access: str | None = None,
        kind: str | None = None,
        release: str | None = None,
        data_types=(),
    ) -> list[dict]:
        """Find records matching every query term and the supplied field filters."""
        terms = query.casefold().split()
        filters = {"category": category, "provider": provider, "access": access, "kind": kind}
        required = {data_types} if isinstance(data_types, str) else set(data_types)
        result = []
        for record in self._records.values():
            if any(
                value is not None and record.get(key) != value for key, value in filters.items()
            ):
                continue
            if not matches_release(record, release) or not required.issubset(record.get("data_type_ids", ())):
                continue
            haystack = " ".join(
                str(record.get(k, ""))
                for k in (
                    "id",
                    "name",
                    "description",
                    "category",
                    "provider",
                    "access",
                    "kind",
                    "url",
                    "relative_path",
                    "loris_instrument",
                    "data_type_ids",
                    "verification",
                )
            )
            haystack = (haystack + " " + assessment_keywords(record)).casefold()
            if all(term in haystack for term in terms):
                result.append(deepcopy(record))
        return result

    def self_test(self) -> int:
        """Exercise the offline validator with intentionally invalid fixtures."""
        from .. import validation

        return validation.self_test(self._data, self._directory)

    def primary_file_suffixes(self) -> dict[str, tuple[str, ...]]:
        """Return the catalog's additional primary filename rules by data type."""
        return {
            row["id"]: tuple(row["primary_file_suffixes"])
            for row in self._data["data_types"]
            if "primary_file_suffixes" in row
        }
