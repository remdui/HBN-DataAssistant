"""Plan public file acquisition from catalog records and saved cohorts."""

from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from ..core.distributions import preferred_sources
from ..core.files import safe_relative
from ..core.identity import path_identity
from ..core.provenance import digest
from ..core.source_policy import PUBLIC_ACCESS, has_public_manifest
from ..providers.http import HTTPClient
from ..providers.nemar import published_member, published_member_url
from ..providers.repository import published_file
from ..providers.inventories import INVENTORY_ADAPTERS
from ..providers.urls import is_public_https, is_public_s3_bucket, public_locator_url
from .bids import shared_metadata
from .bids_events import EVENT_DOWNLOAD_SUFFIXES, is_event_context


@dataclass(frozen=True)
class Location:
    """A provider location for one file, with its source revision and use terms."""

    record_id: str
    version: str
    locator: dict
    etag: str | None = None
    repository_url: str | None = None
    access: str = "public"
    commercial_use: str = "unknown"


@dataclass(frozen=True)
class DownloadFile:
    """One local destination and the source locations allowed to fill it."""

    path: str
    size: int | None
    checksum: str | None
    locations: tuple[Location, ...]


@dataclass(frozen=True)
class DownloadPlan:
    """The source, cohort, and exact files selected before any transfer."""

    record_id: str
    version: str
    files: tuple[DownloadFile, ...]
    snapshots: dict
    participants: tuple[str, ...]
    requested_participants: int = 0

    def summary(self):
        """Report transfer size and coverage without exposing participant IDs."""
        return {
            "record_id": self.record_id,
            "version": self.version,
            "participants": len(self.participants),
            "requested_participants": self.requested_participants,
            "files": len(self.files),
            "known_bytes": sum(f.size or 0 for f in self.files),
            "unknown_sizes": sum(f.size is None for f in self.files),
            "verified_alternatives": sum(len(f.locations) - 1 for f in self.files),
            "sources": sorted({loc.record_id for file in self.files for loc in file.locations}),
        }


def _location(catalog, row):
    """Resolve the repository URL only for locators that store a commit."""
    url = catalog.get(row["record_id"])["url"] if row["locator"]["kind"] == "repository" else None
    return Location(
        row["record_id"],
        row["version"],
        row["locator"],
        row["detail"].get("etag"),
        url,
        row["access"],
        row["commercial_use"],
    )


def _is_public_manifest_file(row):
    """Limit cohort downloads to retrievable public files from observed manifests."""
    return (
        row["index_scope"] in ("public_candidate", "bundled")
        and row["access"] in PUBLIC_ACCESS
        and row["locator"]["kind"] in ("s3", "http", "repository")
        and row["evidence_type"] == "manifest_path"
    )


def _plan_file(catalog, row, candidates, priority):
    """Attach mirrors that match the file and its recorded commercial-use terms."""
    safe_relative(row["path"])
    locations = [_location(catalog, row)]
    for candidate in sorted(candidates, key=lambda item: priority.index(item["record_id"])):
        if (
            candidate["size_bytes"] == row["size_bytes"]
            and candidate["path"] == row["path"]
            and candidate["commercial_use"] == row["commercial_use"]
        ):
            location = _location(catalog, candidate)
            if location not in locations:
                locations.append(location)
    return DownloadFile(
        row["path"], row["size_bytes"], row["detail"].get("sha256"), tuple(locations)
    )


def plan(index, cohort, record_id, *, suffixes=()):
    """Select all participant-associated files in one source revision, including companions.

    A missing primary manifest is not evidence that an unverified mirror is an
    equivalent substitute. Shared participant tables are handled separately.
    """
    catalog = index.repository.catalog
    priority = preferred_sources(catalog, record_id)
    related = set(priority) | {record_id}
    chosen, alternatives, represented = {}, {}, set()
    suffixes = tuple(suffixes)
    for row in cohort.files(record_ids=related):
        if not _is_public_manifest_file(row):
            continue
        if suffixes and not row["path"].endswith(suffixes):
            continue
        if row["record_id"] == record_id:
            chosen[row["id"]] = row
            represented.add(row["participant_id"])
        elif checksum := row["detail"].get("sha256"):
            alternatives.setdefault(checksum, {})[row["id"]] = row
    if not chosen:
        raise ValueError(
            "No downloadable participant files for this source. Discover its manifest or choose a supported distribution."
        )
    versions = {row["version"] for row in chosen.values()}
    if len(versions) != 1:
        raise ValueError(
            "Multiple source revisions selected; pin one participant index snapshot first"
        )
    version = versions.pop()
    scope = next(iter(chosen.values()))["index_scope"]
    record = catalog.get(record_id)
    event_context = suffixes == EVENT_DOWNLOAD_SUFFIXES
    if event_context or not suffixes and record["category"] in {"mri_bids", "eeg_bids", "eye_tracking"}:
        context = [
            row for row in index.manifest_root_files(record_id, version, scope, cohort.snapshots)
            if _is_public_manifest_file(row) and (
                is_event_context(row["path"]) if event_context else shared_metadata(row["path"])
            )
        ]
        if event_context or any(row["path"] == "dataset_description.json" for row in context):
            chosen.update({row["id"]: row for row in context})
    files = tuple(
        _plan_file(
            catalog, row, alternatives.get(row["detail"].get("sha256"), {}).values(), priority
        )
        for row in sorted(chosen.values(), key=lambda row: row["path"])
    )
    if len({file.path for file in files}) != len(files):
        raise ValueError("Conflicting paths within selected source")
    return DownloadPlan(
        record_id,
        version,
        files,
        dict(cohort.snapshots),
        tuple(sorted(represented)),
        len(cohort.participant_ids),
    )


def plan_collection(index, snapshots, record_id, *, suffixes=()):
    """Plan a published collection, including files with no participant association."""
    catalog = index.repository.catalog
    suffixes = tuple(suffixes)
    version, rows, ids = index.published_collection(record_id, snapshots, suffixes=suffixes)
    files = tuple(
        _plan_file(catalog, row, (), ())
        for row in rows
        if _is_public_manifest_file(row) and (not suffixes or row["path"].endswith(suffixes))
    )
    if not files:
        raise ValueError("The published file listing has no files matching this selection.")
    if len({file.path for file in files}) != len(files):
        raise ValueError("The published collection has conflicting paths.")
    return DownloadPlan(record_id, version, files, dict(snapshots), ids)


def public_listing(catalog, record, *, progress=None):
    """Read one resource's public manifest without changing the offline archive."""
    if not has_public_manifest(record):
        raise ValueError("This resource does not have a supported public file listing.")
    adapter = INVENTORY_ADAPTERS[record["route"]]
    metadata, rows = adapter.observe(
        HTTPClient(), catalog, record, inventory=True, progress=progress, cancelled=lambda: False,
    )
    if metadata.get("license_review_required") or metadata.get("differs_from_curated_version"):
        raise ValueError("The provider version or license changed. Check the catalog source before downloading.")
    rows.sort(key=lambda row: row["relative_path"])
    version = metadata.get("version") or metadata.get("commit") or "listing-" + digest(rows)[:16]
    return version, metadata, rows


def plan_public_listing(catalog, record, snapshots, *, participants=None, suffixes=(),
                        expected_version=None, repository_files_only=False):
    """Use a selected public listing to plan exact files and retain source provenance."""
    suffixes = tuple(suffixes)
    version, metadata, rows = public_listing(catalog, record)
    if expected_version and version != expected_version:
        raise ValueError("This listing changed since the cohort was selected. Find participants again.")
    if participants is None and not suffixes and metadata.get("submodules") and not repository_files_only:
        raise ValueError("This repository references separate datasets. Select the files listed in this "
                         "repository, choose file types, or choose participants.")
    ids, files = set(), []
    requested = None if participants is None else set(participants)
    paths = {row["relative_path"] for row in rows}
    include_context = (
        not suffixes and record["category"] in {"mri_bids", "eeg_bids", "eye_tracking"}
        and "dataset_description.json" in paths
    )
    event_context = suffixes == EVENT_DOWNLOAD_SUFFIXES
    for row in rows:
        path = row["relative_path"]
        if suffixes and not path.endswith(suffixes):
            continue
        pid = path_identity(path)
        if requested is not None and pid not in requested:
            keep_context = include_context and shared_metadata(path) or event_context and is_event_context(path)
            if not keep_context:
                continue
        if pid:
            ids.add(pid)
        locator = row["locator"]
        url = record["url"] if locator["kind"] == "repository" else None
        commercial = record.get("commercial_use", "unknown")
        location = Location(record["id"], version, locator, row.get("etag"), url, record["access"], commercial)
        files.append(DownloadFile(path, row.get("size_bytes"), row.get("sha256"), (location,)))
    if not files or (requested is not None and not ids):
        raise ValueError("The provider listing contains no files matching this selection.")
    if len({file.path for file in files}) != len(files):
        raise ValueError("The provider listing contains conflicting paths.")
    return DownloadPlan(
        record["id"], version, tuple(files), dict(snapshots), tuple(sorted(ids)), len(requested or ()),
    )


def is_public_file(record):
    """Check whether one catalog record supplies an anonymous file locator."""
    if record["access"] not in PUBLIC_ACCESS:
        return False
    member = published_member(record)
    if member is not None and not member["path"]:
        return False
    parts = urlsplit(record.get("url", ""))
    if record["route"] == "s3_object":
        return (
            record["kind"] == "s3_object"
            and parts.scheme == "s3"
            and is_public_s3_bucket(parts.netloc)
        )
    return (
        record["kind"] == "file"
        and record["route"] in ("http_file", "manifest_member")
        and is_public_https(record.get("url", ""))
    )


def is_public_table(record):
    """Recognize CSV and TSV files that can be downloaded directly."""
    return is_public_file(record) and urlsplit(record["url"]).path.lower().endswith(
        (".csv", ".tsv")
    )


def is_public_repository_table(record):
    """Recognize cataloged CSV or TSV members of public repositories."""
    return (
        record["access"] in PUBLIC_ACCESS
        and record["route"] == "repository_member"
        and record.get("relative_path", "").lower().endswith((".csv", ".tsv"))
    )


def is_downloadable_table(record):
    """Include published tables whose download is resolved from Git."""
    return is_public_table(record) or is_public_repository_table(record)


def repository_table_plan(catalog, record_id):
    """Plan a shared table at the current, exact public repository revision."""
    record = catalog.get(record_id)
    parent = catalog.get(record["parent_id"])
    if not is_public_repository_table(record) or not has_public_manifest(parent):
        raise ValueError("Select a published table from a cataloged public repository.")
    version, size, locator = published_file(HTTPClient(), parent["url"], record["relative_path"])
    location = Location(record_id, version, locator, access=record["access"])
    file = DownloadFile(record["relative_path"], size, None, (location,))
    return DownloadPlan(record_id, version, (file,), {}, ())


def table_plan(catalog, record_id):
    """Prepare a download that must resolve to a directly listed CSV or TSV."""
    if not is_public_table(catalog.get(record_id)):
        raise ValueError("Select a public, directly downloadable table")
    return direct_file_plan(catalog, record_id)


def shared_file_plan(catalog, record_id, cohort):
    """Report observed cohort coverage while keeping the shared download intact."""
    direct = direct_file_plan(catalog, record_id)
    table = is_public_table(catalog.get(record_id))
    kinds = ("metadata_table", "public_table_row") if table else ("public_archive",)
    rows = [
        row
        for row in cohort.files(record_ids=(record_id,))
        if row["evidence_type"] in kinds
        and row["locator"] == direct.files[0].locations[0].locator
    ]
    local = [row for row in rows if row["index_scope"] == "private"]
    if local:
        rows = local
    if not table:
        if rows or any(source["record_id"] == record_id and source["origin"] == "public_archive"
                       for source in cohort.index.sources(snapshots=cohort.snapshots)):
            return replace(
                direct, snapshots=cohort.snapshots,
                participants=tuple(sorted({row["participant_id"] for row in rows})),
                requested_participants=cohort.count(),
            )
        return direct
    if not rows or len({row["id"] for row in rows}) != 1:
        return direct
    observed = rows[0]
    file = replace(
        direct.files[0], size=observed["size_bytes"], checksum=observed["detail"]["sha256"]
    )
    return replace(
        direct,
        files=(file,),
        snapshots=cohort.snapshots,
        participants=tuple(sorted({row["participant_id"] for row in rows})),
        requested_participants=cohort.count(),
    )


def direct_file_plan(catalog, record_id):
    """Plan a single public file download without a participant index."""
    record = catalog.get(record_id)
    if not is_public_file(record):
        raise ValueError("Select a public, directly downloadable file")
    url = record["url"]
    if member := published_member(record):
        url = published_member_url(record, member)
    parts = urlsplit(url)
    name = parts.path.rsplit("/", 1)[-1]
    safe_relative(name)
    locator = {"kind": "http", "url": url}
    if parts.scheme == "s3":
        if parts.query or parts.fragment:
            raise ValueError("Expected an unqualified S3 object URL")
        locator = {"kind": "s3", "bucket": parts.netloc, "key": parts.path.removeprefix("/")}
    public_locator_url(locator)
    version = record.get("version") or "url-" + digest(url)[:16]
    file = DownloadFile(
        name, None, None, (Location(record_id, version, locator, access=record["access"]),)
    )
    return DownloadPlan(record_id, version, (file,), {}, ())


def download_records(catalog):
    """List resources supported by the direct or cohort download workflow."""
    return [
        record
        for record in catalog.search()
        if is_public_file(record) or is_public_repository_table(record) or has_public_manifest(record)
    ]
