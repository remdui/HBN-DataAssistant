"""Explicitly reviewed distribution of a public-source participant index.

The manifest is a checksum and review record, not a digital signature or a
legal opinion. Only accept artifacts from a trusted maintainer or repository.
"""

import gzip
import json
from pathlib import Path
import shutil

from ..core.files import atomic_json, sha256
from ..core.source_policy import MANIFEST_ROUTES, PUBLIC_ACCESS
from ..providers.urls import is_public_https
from . import database

MANIFEST_NAME = "hbn-participant-index.manifest.json"
ARCHIVE_NAME = "hbn-participant-index.sqlite3.gz"
BUNDLED_INDEX = Path(__file__).resolve().parents[1] / "resources" / "participant_index"


def install_bundled(index):
    """Initialize a fresh installation from a reviewed packaged release.

    An existing local snapshot always takes precedence. No network request is
    made, and an external catalog with a different baseline is left alone.
    """
    if index.store.active("public_candidate") is not None:
        return None
    manifest_path = BUNDLED_INDEX / MANIFEST_NAME
    if not manifest_path.is_file():
        return None
    if manifest_path.stat().st_size > 16 * 1024**2:
        raise ValueError("Bundled index manifest exceeds size limit")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("catalog_baseline") != index.repository.catalog.fingerprint:
        return None
    return import_index(index, manifest_path)


def _review(db, approvals):
    """Check that explicit approvals match each source observation and its restrictions."""
    info = database.validate(db)
    if info["scope"] != "public_candidate":
        raise ValueError("Private indexes cannot be distributed")
    sources = [dict(r) for r in db.execute("SELECT * FROM sources ORDER BY id")]
    if set(approvals) != {s["id"] for s in sources}:
        raise ValueError("Redistribution review must cover exactly all source IDs in this snapshot")
    for source in sources:
        approval = approvals[source["id"]]
        if approval.get("approved") is not True or not all(
            isinstance(approval.get(key), str) and approval[key].strip()
            for key in ("license", "reference", "reviewer", "reviewed_at", "attribution")
        ):
            raise ValueError(
                "Each source needs an explicit approval, license, reference, attribution, reviewer and review date"
            )
        if approval.get("evidence_id") != source["evidence_id"]:
            raise ValueError("Redistribution review is not for this exact source observation")
        if (
            source["commercial_use"] == "prohibited"
            and approval.get("commercial_use") != "prohibited"
        ):
            raise ValueError("Non-commercial restriction cannot be weakened")
        if approval.get("commercial_use") not in ("prohibited", "unknown", "allowed"):
            raise ValueError("Review must explicitly record commercial-use policy")
    return info, sources


def export_index(index, directory, approvals, *, snapshot=None):
    """Package a reviewed public snapshot with its checksums and source approvals."""
    snapshot = snapshot or index.store.active("public_candidate")
    path = index.store.path("public_candidate", snapshot)
    if sha256(path) != snapshot:
        raise ValueError("Snapshot checksum mismatch")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    archive, manifest = directory / ARCHIVE_NAME, directory / MANIFEST_NAME
    if archive.exists() or manifest.exists():
        raise FileExistsError("Use a new empty release directory")
    with database.connect(path) as db:
        info, sources = _review(db, approvals)
        counts = {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("participants", "files", "sources")
        }
    try:
        with path.open("rb") as source, archive.open("xb") as output:
            with gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0) as compressed:
                shutil.copyfileobj(source, compressed)
        document = {
            "schema_version": database.SCHEMA_VERSION,
            "snapshot": snapshot,
            "catalog_snapshot": info["catalog_snapshot"],
            "catalog_baseline": info["catalog_baseline"],
            "created_at": info["created_at"],
            "counts": counts,
            "coverage": info["coverage"],
            "archive": ARCHIVE_NAME,
            "archive_sha256": sha256(archive),
            "archive_bytes": archive.stat().st_size,
            "database_bytes": path.stat().st_size,
            "approvals": approvals,
            "source_versions": [
                {key: s[key] for key in ("id", "record_id", "version", "evidence_id")}
                for s in sources
            ],
        }
        atomic_json(manifest, document)
        (directory / (ARCHIVE_NAME + ".sha256")).write_text(
            document["archive_sha256"] + "  " + ARCHIVE_NAME + "\n", encoding="utf-8"
        )
    except BaseException:
        archive.unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        raise
    atomic_json(path.parent / (snapshot + ".manifest.json"), document)
    return manifest


def import_index(index, manifest_path, *, max_bytes=8 * 1024**3, activate=True):
    """Install a reviewed public snapshot, without touching private databases."""
    manifest_path = Path(manifest_path)
    if manifest_path.stat().st_size > 16 * 1024**2:
        raise ValueError("Index manifest exceeds size limit")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("schema_version") != database.SCHEMA_VERSION
        or manifest.get("archive") != ARCHIVE_NAME
    ):
        raise ValueError("Incompatible participant index release")
    if manifest["catalog_baseline"] != index.repository.catalog.fingerprint:
        raise ValueError(
            "Index uses a different curated catalog; update the software/catalog first"
        )
    length = manifest["database_bytes"]
    archive = manifest_path.parent / ARCHIVE_NAME
    if (
        not isinstance(length, int)
        or not 0 < length <= max_bytes
        or archive.stat().st_size > max_bytes
    ):
        raise ValueError("Index exceeds configured size limit")
    if (
        archive.stat().st_size != manifest["archive_bytes"]
        or sha256(archive) != manifest["archive_sha256"]
    ):
        raise ValueError("Compressed index checksum mismatch")
    with index.store.staging("public_candidate") as path:
        total = 0
        with gzip.open(archive, "rb") as stream, path.open("wb") as output:
            while block := stream.read(1024**2):
                total += len(block)
                if total > length:
                    raise ValueError("Index expands beyond declared size")
                output.write(block)
        if total != length or sha256(path) != manifest["snapshot"]:
            raise ValueError("Uncompressed index checksum mismatch")
        with database.connect(path) as db:
            info, sources = _review(db, manifest["approvals"])
            if (
                info["catalog_baseline"] != manifest["catalog_baseline"]
                or info["catalog_snapshot"] != manifest["catalog_snapshot"]
            ):
                raise ValueError("Index provenance mismatch")
            counts = {
                table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("participants", "files", "sources")
            }
            if counts != manifest["counts"]:
                raise ValueError("Index count mismatch")
            if (
                manifest["source_versions"]
                != [
                    {key: s[key] for key in ("id", "record_id", "version", "evidence_id")}
                    for s in sources
                ]
                or manifest["coverage"] != info["coverage"]
            ):
                raise ValueError("Index source provenance mismatch")
            for source in sources:
                record = index.repository.catalog.get(source["record_id"])
                if record["access"] != source["access"] or record["access"] not in PUBLIC_ACCESS:
                    raise ValueError("Index source access policy differs from curated catalog")
                if source["origin"] == "manifest" and record["route"] not in MANIFEST_ROUTES:
                    raise ValueError("Unsupported public manifest source")
                if source["origin"] == "public_table" and record["route"] not in MANIFEST_ROUTES | {
                    "http_file"
                }:
                    raise ValueError("Unsupported public participant table source")
                profile = index.repository.catalog.section("access_profiles")[record["access"]]
                if (
                    "prohibited" in (record.get("commercial_use"), profile.get("commercial_use"))
                    and source["commercial_use"] != "prohibited"
                ):
                    raise ValueError("Index weakens a curated commercial-use restriction")
        snapshot = index.store.publish("public_candidate", path, activate=activate)
        # Retain attribution and the license review beside the installed DB.
        atomic_json(
            index.store.folder("public_candidate") / (snapshot + ".manifest.json"), manifest
        )
        return snapshot


def check_release(index, url, *, client=None):
    """Check a trusted release manifest without transferring the database."""
    from ..providers.http import HTTPClient

    if not is_public_https(url):
        raise ValueError("Release manifest must be an anonymous HTTPS URL")
    client = client or HTTPClient(max_bytes=16 * 1024**2)
    manifest = client.json(url)
    if (
        manifest.get("schema_version") != database.SCHEMA_VERSION
        or manifest.get("archive") != ARCHIVE_NAME
    ):
        raise ValueError("Incompatible participant index release")
    if manifest.get("catalog_baseline") != index.repository.catalog.fingerprint:
        raise ValueError("Release requires a different curated catalog")
    snapshot = manifest.get("snapshot", "")
    if len(snapshot) != 64 or any(c not in "0123456789abcdef" for c in snapshot):
        raise ValueError("Invalid release snapshot identifier")
    return {
        "manifest": manifest,
        "update_available": snapshot != index.store.active("public_candidate"),
        "already_installed": snapshot in index.store.history("public_candidate"),
    }


def install_release(index, url, *, max_bytes=8 * 1024**3, cancelled=None):
    """Fetch an explicitly selected release and verify it before activation.

    Trust in the manifest URL is the user's responsibility. Hashes protect
    against corruption, not a malicious publisher controlling both files.
    """
    import tempfile
    from urllib.parse import urljoin
    from urllib.request import Request
    from ..providers.http import PUBLIC_HEADERS, public_opener

    cancelled = cancelled or (lambda: False)
    result = check_release(index, url)
    manifest = result["manifest"]
    size = manifest.get("archive_bytes")
    if not isinstance(size, int) or not 0 < size <= max_bytes:
        raise ValueError("Compressed release exceeds size limit")
    if (
        not isinstance(manifest.get("database_bytes"), int)
        or not 0 < manifest["database_bytes"] <= max_bytes
    ):
        raise ValueError("Uncompressed release exceeds size limit")
    with tempfile.TemporaryDirectory(prefix="hbn-index-") as folder:
        directory = Path(folder)
        atomic_json(directory / MANIFEST_NAME, manifest)
        request = Request(urljoin(url, ARCHIVE_NAME), headers=PUBLIC_HEADERS)
        with (
            public_opener().open(request, timeout=30) as response,
            (directory / ARCHIVE_NAME).open("wb") as output,
        ):
            total = 0
            while block := response.read(1024**2):
                if cancelled():
                    raise InterruptedError("Index download cancelled")
                total += len(block)
                if total > size:
                    raise ValueError("Downloaded index exceeds declared size")
                output.write(block)
        if cancelled():
            raise InterruptedError("Index download cancelled")
        return import_index(index, directory / MANIFEST_NAME, max_bytes=max_bytes)


def review_template(index):
    """Prepare an approval form for the exact sources in the active public index."""
    return {
        source["id"]: {
            "approved": False,
            "evidence_id": source["evidence_id"],
            "license": "",
            "reference": "",
            "reviewer": "",
            "reviewed_at": "",
            "attribution": "",
            "commercial_use": source["commercial_use"],
        }
        for source in index.sources()
    }
