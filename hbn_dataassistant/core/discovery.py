"""Check public sources and prepare a preview for the local catalog."""

from dataclasses import dataclass
from functools import partial
from typing import Callable
from urllib.error import HTTPError

from ..providers import portal
from ..providers.inventories import INVENTORY_ADAPTERS
from ..providers.http import HTTPClient, NITRC_WILDCARD_MODE
from . import validation
from .observations import CheckResult as CheckResult, Observation, file_record
from .source_policy import MANIFEST_ROUTES


DOCUMENTATION_SOURCES = ("portal", "phenotype", "pheno_protocol", "releases", "open_science")


def supported_targets(catalog) -> list[str]:
    """List the catalog records and documentation pages with discovery adapters."""
    return [
        "portal",
        *("source:" + key for key in DOCUMENTATION_SOURCES),
        *(record["id"] for record in catalog.search() if record["route"] in MANIFEST_ROUTES),
    ]


@dataclass(frozen=True)
class _SourceCheck:
    """One provider request and the information needed to record its result."""

    target: str
    provider: str
    record_id: str | None
    url: str
    fetch: Callable[[], tuple[dict, list]]


class Discovery:
    """Gather public observations without writing to the local catalog."""

    def __init__(self, catalog, client=None):
        """Use the supplied metadata client, or create the public HTTP client."""
        self.catalog = catalog
        self.client = client if client is not None else HTTPClient()

    def check(self, snapshot, *, inventory=False, targets=None, progress=None, cancelled=None):
        """Check release information by default and enumerate files on request.

        Inventory observations have separate keys so a metadata-only check
        leaves previously collected file lists available.
        """
        result = CheckResult(snapshot, self.catalog.fingerprint)
        wanted = set(targets or ())
        cancelled = cancelled or (lambda: False)
        checks = list(self._source_checks(wanted, inventory, progress, cancelled))
        unsupported = wanted - {check.record_id or check.target for check in checks}
        for target in unsupported:
            result.errors[target] = "No public discovery adapter for this target"

        schema = validation.validator("file_inventory") if inventory else None
        for check in checks:
            if cancelled():
                raise InterruptedError("Discovery cancelled; no changes applied")
            if progress:
                progress(check.target)
            try:
                observation = self._observe(check, schema, result.checked_at)
            except InterruptedError:
                raise
            except Exception as exc:
                # A failed check leaves the previous observation available.
                message = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else str(exc)
                result.errors[check.target] = f"{type(exc).__name__}: {message[:300]}"
            else:
                result.observations.append(observation)
        if cancelled():
            raise InterruptedError("Discovery cancelled; no changes applied")
        return result

    def _source_checks(self, wanted, inventory, progress, cancelled):
        """Choose lightweight defaults and run large listings only when selected."""
        sources = self.catalog.section("sources")
        if not wanted or "portal" in wanted:
            url = sources["imaging"]
            yield _SourceCheck(
                "portal", "hbn", None, url, partial(portal.discover, self.client, url)
            )
        for key in DOCUMENTATION_SOURCES:
            target = "source:" + key
            if target in wanted:
                url = sources[key]
                fetch = partial(portal.discover_links, self.client, url)
                yield _SourceCheck(target, "hbn", None, url, fetch)

        for record in self.catalog.search():
            record_id = record["id"]
            adapter = INVENTORY_ADAPTERS.get(record["route"])
            if adapter is None or not (
                record_id in wanted or (not wanted and adapter.check_by_default)
            ):
                continue
            target = record_id + (":files" if inventory else "")
            fetch = partial(
                adapter.observe,
                self.client,
                self.catalog,
                record,
                inventory=inventory,
                progress=progress,
                cancelled=cancelled,
            )
            yield _SourceCheck(target, adapter.provider, record_id, record["url"], fetch)

    def _observe(self, check, schema, checked_at):
        """Validate one provider response before adding it to the preview."""
        metadata, files = check.fetch()
        self._annotate(check, metadata)
        files = sorted(files, key=lambda row: row["relative_path"])
        if len({row["relative_path"] for row in files}) != len(files):
            raise ValueError("Duplicate file paths in upstream inventory")
        observation = Observation(
            check.target, check.provider, check.record_id, check.url, metadata, files
        )
        # Calculate the ID now so non-finite numbers are caught before preview or storage.
        _ = observation.fingerprint
        if files:
            version = observation.version
            for row in files:
                schema.validate(
                    file_record(self.catalog, check.record_id, version, row, checked_at)
                )
        return observation

    def _annotate(self, check, metadata):
        """Mark observations that may need a change to the curated catalog."""
        if (
            check.provider == "hbn"
            and getattr(self.client, "last_tls_mode", None) == NITRC_WILDCARD_MODE
        ):
            metadata["tls_verification"] = NITRC_WILDCARD_MODE
        if check.target.startswith("source:"):
            known = set(self.catalog.section("sources").values())
            known.update(record.get("url") for record in self.catalog.search())
            metadata["unregistered_links"] = sorted(set(metadata["links"]) - known)
        elif check.target == "portal":
            known = {row["release"] for row in self.catalog.section("releases")}
            metadata["new_release_candidates"] = sorted(set(metadata["releases"]) - known)

    def file_record(self, rid, version, row, timestamp):
        """Build a catalog inventory record from an adapter's file metadata."""
        return file_record(self.catalog, rid, version, row, timestamp)
