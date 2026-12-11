"""Install the reviewed SQLite release and track intentional rebuilds."""

import json
from pathlib import Path
from types import SimpleNamespace

from ..core.source_policy import PARTICIPANT_AVAILABILITY_ID_COLUMN, PARTICIPANT_AVAILABILITY_TABLE
from ..participants import distribution

BUNDLED_ARCHIVE = Path(__file__).resolve().parents[1] / "resources" / "participant_archive"
POLICY = Path(__file__).resolve().parents[1] / "resources" / "archive_release.json"
PUBLIC_SEED_RECORDS = (
    "archive_s3",
    *(f"eeg_bids_r{release}" for release in range(1, 12)),
    "eeg_bids_nc",
)
PUBLIC_SEED_TABLE = {
    "record_id": PARTICIPANT_AVAILABILITY_TABLE,
    "id_column": PARTICIPANT_AVAILABILITY_ID_COLUMN,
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


def stage_public_release(archive, directory, *, targets=(), progress=None):
    """Produce a public-only candidate and a source-specific review template."""
    from ..core.files import atomic_json
    from ..participants import ParticipantIndex

    repository = archive.index.repository
    candidate = ParticipantIndex(repository, directory)
    candidate.build(
        targets=targets or PUBLIC_SEED_RECORDS,
        metadata_tables=[PUBLIC_SEED_TABLE],
        progress=progress,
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
