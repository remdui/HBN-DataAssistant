"""Source observations passed between discovery and the local catalog store."""

from dataclasses import dataclass, field

from .provenance import digest, now


@dataclass(frozen=True)
class Observation:
    """Metadata and optional file inventory returned by one provider check."""

    target: str
    provider: str
    record_id: str | None
    source: str
    metadata: dict
    files: list = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        """Identify the observed content independently of when it was checked."""
        return digest(
            [self.target, self.provider, self.record_id, self.source, self.metadata, self.files]
        )

    @property
    def version(self) -> str:
        """Use a provider revision when available or identify the exact listing."""
        return (
            self.metadata.get("version")
            or self.metadata.get("commit")
            or "listing-" + digest(self.files)
        )


@dataclass
class CheckResult:
    """A preview of source changes relative to one local catalog snapshot."""

    base_snapshot: str
    baseline: str
    observations: list[Observation] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    checked_at: str = field(default_factory=now)


def file_record(catalog, record_id: str, version: str, row: dict, timestamp: str) -> dict:
    """Attach the catalog identity and use conditions to an observed file."""
    resource = catalog.get(record_id)
    access = catalog.section("access_profiles")[resource["access"]]
    restricted = "prohibited" in (resource.get("commercial_use"), access.get("commercial_use"))
    return {
        **row,
        "file_id": digest([record_id, version, row["relative_path"]]),
        "record_id": record_id,
        "version_or_snapshot": version,
        "discovered_at": timestamp,
        "status": "discovered",
        "dua_required": access["dua_required"],
        "commercial_use": "prohibited" if restricted else "unknown",
    }
