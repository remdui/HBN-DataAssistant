"""Install the reviewed SQLite release and track intentional rebuilds."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..core.source_policy import PARTICIPANT_AVAILABILITY_ID_COLUMN, PARTICIPANT_AVAILABILITY_TABLE
from ..participants import distribution

BUNDLED_ARCHIVE = Path(__file__).resolve().parents[1] / "resources" / "participant_archive"
POLICY = Path(__file__).resolve().parents[1] / "resources" / "archive_release.json"
PUBLIC_SEED_TABLE = {
    "record_id": PARTICIPANT_AVAILABILITY_TABLE,
    "id_column": PARTICIPANT_AVAILABILITY_ID_COLUMN,
    "availability_columns": {
        "phenotype": {"column": "Pheno_collected", "positive_values": [1]},
    },
    "availability_counts": {
        "t1w": r"MRI\..+_T1w",
        "t2w": r"MRI\..+_T2w",
        "bold": r"MRI\..+_bold",
        "dwi": r"MRI\..+_dwi",
        "fmap": r"MRI\..+_epi",
        "mti": r"MRI\.MT-(?:off|on)_PD",
    },
    "commercial_use": {
        "column": "Commercial_Use",
        "values": {"Yes": "allowed", "No": "prohibited"},
    },
}


def generation():
    """Read the knowledge generation independently of the software version."""
    document = json.loads(POLICY.read_text(encoding="utf-8"))
    value = document["knowledge_generation"]
    if type(value) is not int or value < 1:
        raise ValueError("Invalid archive generation in the software release.")
    return value


def install_seed(index, active):
    """Verify an included snapshot before returning its immutable storage address."""
    manifest = BUNDLED_ARCHIVE / distribution.MANIFEST_NAME
    if not manifest.is_file():
        return active
    document = json.loads(manifest.read_text(encoding="utf-8"))
    if document["catalog_baseline"] != index.repository.catalog.fingerprint:
        return None
    if active == document["snapshot"]:
        index.snapshot_path("bundled", active)
        return active
    seed = SimpleNamespace(repository=index.repository, store=index.bundled_store)
    return distribution.import_index(seed, manifest, activate=False)


def stage_public_release(archive, directory, *, targets=(), progress=None, cancelled=lambda: False):
    """Produce a public-only candidate and a source-specific review template."""
    from ..core.files import atomic_json
    from ..participants import ParticipantIndex

    repository = archive.index.repository
    candidate = ParticipantIndex(repository, directory)
    candidate.build(
        targets=targets or None,
        participant_tables=True,
        metadata_tables=[PUBLIC_SEED_TABLE],
        progress=progress,
        cancelled=cancelled,
    )
    path = directory / "review-template.json"
    atomic_json(path, distribution.review_template(candidate))
    return {"review_template": str(path), "sources": len(candidate.sources())}


def bundle_public_release(archive, candidate, output, approvals):
    """Generate the hashed release files only after the exact sources have been reviewed."""
    from ..participants import ParticipantIndex

    index = ParticipantIndex(archive.index.repository, candidate)
    manifest = distribution.export_index(
        index, output, json.loads(approvals.read_text(encoding="utf-8"))
    )
    return {"manifest": str(manifest)}


def rebase_reviewed_release(archive, previous_catalog, output):
    """Keep approved observations when a catalog edit leaves their sources intact."""
    from ..core.catalog import Catalog
    from ..core.provenance import canonical
    from ..core.repository import CatalogRepository
    from ..participants import ParticipantIndex, database

    before = Catalog(previous_catalog)
    after = archive.catalog
    manifest_path = BUNDLED_ARCHIVE / distribution.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    _check_source_definitions(before, after, manifest)
    parent = archive.root.parent
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="archive-release-", dir=parent) as temporary:
        root = Path(temporary)
        old = ParticipantIndex(CatalogRepository(root / "old.sqlite3", before), root / "old")
        version = distribution.import_index(old, manifest_path, activate=False)
        updated = ParticipantIndex(CatalogRepository(root / "new.sqlite3", after), root / "new")
        with updated.store.staging("public_candidate") as path:
            shutil.copyfile(old.store.path("public_candidate", version), path)
            with database.connect(path, readonly=False) as db:
                db.execute(
                    "UPDATE metadata SET value=? WHERE key='catalog_baseline'",
                    (canonical(after.fingerprint),),
                )
            snapshot = updated.store.publish("public_candidate", path)
        return {"manifest": str(distribution.export_index(
            updated, output, manifest["approvals"], snapshot=snapshot,
        ))}


def _check_source_definitions(before, after, manifest):
    """Require the reviewed records, file routes, and access policies to agree."""
    if before.fingerprint != manifest["catalog_baseline"]:
        raise ValueError("The previous catalog must match the installed bundled release.")
    for section in ("routes", "access_profiles", "data_types"):
        if before.section(section) != after.section(section):
            raise ValueError(f"{section} changed. Build a new candidate and review it.")
    for rid in sorted({source["record_id"] for source in manifest["source_versions"]}):
        record = before.get(rid)
        if record != after.get(rid):
            raise ValueError(f"{rid} changed. Build a new candidate and review it.")
        if before.section("sources")[record["source"]] != after.section("sources")[record["source"]]:
            raise ValueError(f"The documentation source for {rid} changed.")
        if (member := record.get("manifest_record_id")) and before.get(member) != after.get(member):
            raise ValueError(f"The pinned manifest for {rid} changed.")
