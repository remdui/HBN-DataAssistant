"""Adapters for turning catalog collections into provider observations.

An adapter returns metadata and a list of files with a relative path and a
download locator. Discovery handles validation, previews, and snapshots.
"""

from dataclasses import dataclass
from typing import Callable

from . import nemar, repository, s3
from .urls import datalad_repository


@dataclass(frozen=True)
class InventoryAdapter:
    """Bind a catalog route to a provider and say whether to check it by default."""

    provider: str
    observe: Callable[..., tuple[dict, list]]
    check_by_default: bool = False


def _nemar(client, catalog, record, *, inventory, progress, cancelled):
    """Check a NEMAR version using the catalog's pinned manifest location."""
    manifest = catalog.get(record["manifest_record_id"])
    metadata, rows = nemar.discover(
        client, record["dataset_id"], inventory, manifest_url=manifest["url"]
    )
    metadata["curated_version"] = record["version"]
    metadata["differs_from_curated_version"] = metadata["version"] != record["version"]
    if metadata.get("license") and metadata["license"] != record.get("license_reported"):
        metadata["license_review_required"] = True
    return metadata, rows


def _s3(client, catalog, record, *, inventory, progress, cancelled):
    """List a catalog bucket and prefix and forward progress between pages."""

    def report_page(pages, count):
        progress(f"{record['id']}: {pages} pages, {count:,} objects")

    return s3.discover(
        client,
        record["url"],
        inventory,
        cancelled=cancelled,
        progress=report_page if progress else None,
    )


def _git(client, catalog, record, *, inventory, progress, cancelled):
    """Read the commit and optional tree for a catalog repository."""
    datalad_repository(record["url"])
    return repository.discover(client, record["url"], inventory)


INVENTORY_ADAPTERS = {
    "nemar_manifest": InventoryAdapter("nemar", _nemar, check_by_default=True),
    "s3_prefix": InventoryAdapter("s3", _s3),
    "datalad_tree": InventoryAdapter("git", _git),
}
