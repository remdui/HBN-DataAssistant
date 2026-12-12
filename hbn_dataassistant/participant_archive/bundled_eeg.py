"""Extend the reviewed participant release with public 100 Hz EEG availability."""

import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from ..core.identity import path_identity
from ..core.provenance import canonical, digest, now
from ..core.source_policy import PUBLIC_ACCESS
from ..participants import ParticipantIndex, database, distribution
from ..participants.indexing import IndexBuilder
from ..research.download_plan import direct_file_plan
from .audit.store import file_key
from .release import BUNDLED_ARCHIVE

CHALLENGE_SOURCE = "https://eeg2025.github.io/data/"
EEG_RECORD = re.compile(r"eeg_bdf_r([1-9][0-9]*)_(mini|full)")


def _matching_participants(db, release, members):
    """Include BDF recordings whose IDs also appear in the reviewed NEMAR release."""
    known = {
        row[0] for row in db.execute(
            "SELECT DISTINCT e.participant_id FROM evidence e "
            "JOIN files f ON f.id=e.file_id JOIN sources s ON s.id=f.source_id "
            "WHERE s.record_id=?", (f"eeg_bids_r{release}",),
        )
    }
    recorded = {
        pid for name, _, measurement in members
        if measurement == "eeg_downsampled" and name.lower().endswith(".bdf")
        and (pid := path_identity(name)) is not None
    }
    return recorded & known, len(recorded - known)


def _remove_previous(db, record_id):
    """Replace old versions of this directory evidence when the source changes."""
    for row in db.execute("SELECT id FROM sources WHERE record_id=? AND origin='public_archive'", (record_id,)).fetchall():
        sid = row[0]
        db.execute("DELETE FROM evidence WHERE file_id IN (SELECT id FROM files WHERE source_id=?)", (sid,))
        db.execute("DELETE FROM files WHERE source_id=?", (sid,))
        db.execute("DELETE FROM identifiers WHERE source_id=?", (sid,))
        db.execute("DELETE FROM sources WHERE id=?", (sid,))


def _add_archive(app, db, builder, record, release, reviewer):
    """Record the shared ZIP's provenance and a participant link for each verified recording."""
    rid = record["id"]
    if record["access"] not in PUBLIC_ACCESS:
        raise ValueError(f"{rid} is outside the public release review")
    file, = direct_file_plan(app.catalog, rid).files
    observed = app.file_audit.direct_observation(record) or {}
    members = app.file_audit.store.members(rid, file_key(file))
    if not observed.get("member_scan_complete") or not members or len(members) != observed["members"]:
        raise ValueError(f"{rid} needs a complete ZIP directory inspection")
    revision = observed.get("sha256") or observed.get("etag") or observed.get("last_modified")
    if not revision:
        raise ValueError(f"{rid} needs a versioned archive observation")
    matches, excluded = _matching_participants(db, release, members)
    if not matches:
        raise ValueError(f"No participant matches to the reviewed NEMAR release for {rid}")
    version = "archive-" + digest([file.locations[0].locator, revision])[:24]
    evidence_id = digest([version, members])
    _remove_previous(db, rid)
    sid = builder._source(
        db, record, record["provider"], version, evidence_id, "indexed_archive_directory",
        "public_archive", {"source": CHALLENGE_SOURCE, "observed_at": observed["checked_at"],
                           "member_count": len(members), "unmatched_participants": excluded},
    )
    fid = builder._file(db, sid, file.path, file.locations[0].locator, observed["size_bytes"], "archive")
    for pid in sorted(matches):
        builder._participant(db, sid, pid, pid, "public_archive_guid")
        builder._evidence(db, pid, fid, "eeg_downsampled", "public_archive", "file_observed")
    approval = {
        "approved": True, "evidence_id": evidence_id, "license": "CC-BY-SA-4.0",
        "reference": CHALLENGE_SOURCE, "reviewer": reviewer, "reviewed_at": now(),
        "attribution": "Healthy Brain Network, Shirazi et al., and the EEG Foundation Challenge",
        "commercial_use": "unknown",
    }
    return sid, approval, {
        "record_id": rid, "status": "indexed_archive_directory", "files": 1, "linked_files": 1,
        "participants": len(matches), "unmatched_participants": excluded,
    }


def publish(app, destination, reviewer, *, previous=BUNDLED_ARCHIVE):
    """Preserve existing approvals and package the newly reviewed public ZIP links."""
    manifest_path = previous / distribution.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    approvals = manifest["approvals"]
    with TemporaryDirectory(prefix="hbn-public-eeg-", dir=app.settings.data_dir) as work:
        index = ParticipantIndex(app.repository, Path(work))
        fingerprint = distribution.import_index(index, manifest_path, activate=False)
        builder = IndexBuilder(app.repository, index.store)
        with index.store.staging("public_candidate") as path:
            shutil.copyfile(index.store.path("public_candidate", fingerprint), path)
            with database.connect(path, readonly=False) as db:
                status = database.metadata(db)["coverage"]
                added = []
                for record in app.catalog.search():
                    if not (match := EEG_RECORD.fullmatch(record["id"])):
                        continue
                    sid, approval, coverage = _add_archive(app, db, builder, record, match[1], reviewer)
                    approvals[sid] = approval
                    added.append(coverage)
                replaced = {row["record_id"] for row in added}
                status = [row for row in status if row["record_id"] not in replaced] + added
                approvals = {row[0]: approvals[row[0]] for row in db.execute("SELECT id FROM sources")}
                for key, value in (("coverage", status), ("created_at", now())):
                    db.execute("UPDATE metadata SET value=? WHERE key=?", (canonical(value), key))
            snapshot = index.store.publish("public_candidate", path, activate=False)
        distribution.export_index(index, destination, approvals, snapshot=snapshot)
    return added
